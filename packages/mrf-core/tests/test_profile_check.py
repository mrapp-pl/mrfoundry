"""Tests for the foundry profile checker (mrfoundry.core.profile_check, tools/check_profile.py).

The profiles are the fictitious fixtures of ``tests/fixtures/profiles/`` and copies of them
changed here; every value, name and key is made up for the tests.
"""

import math
import os
import shutil
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.core import materials_check, profile_check
from mrfoundry.core.bibtex import BibtexParse, bibtex_read_error, load_bibtex
from mrfoundry.core.materials import AlloyFamily
from mrfoundry.core.profile import (
    PourRecord,
    ProfileQuery,
    ProfileResolver,
    canonical_file_hash,
    load_profile,
    profile_content_hash,
    unexpected_profile_path_message,
)
from mrfoundry.core.profile_check import check_profile, main, pour_mismatches, release_profile

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
PROFILE_A = FIXTURES / "fictitious_foundry_a"
PROFILE_B = FIXTURES / "fictitious_foundry_b"
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"
PUBLIC_BIB = REPO_ROOT / "docs" / "theory" / "refs.bib"
IN_SECTION_NOT_LOADED = (
    "is in a profile section but is not loaded "
    "(a data file there is named <name>.toml, with the suffix in lowercase)"
)

FIXTURE_BIB = "@book{Fixture2000,\n  title = {Fixture},\n}\n"


def check(profile: Path, **options: object) -> list[str]:
    report = check_profile(
        profile,
        PUBLIC_BIB,
        public_materials_dir=PUBLIC_MATERIALS,
        **options,  # type: ignore[arg-type]
    )
    return report.errors


def copy_profile(source: Path, target: Path, *, draft: bool = True) -> Path:
    shutil.copytree(source, target)
    if draft:
        edit(target / "profile.toml", 'status = "released"', 'status = "draft"', must=False)
    return target


def edit(path: Path, old: str, new: str, *, must: bool = True) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text or not must, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_fixture_profiles_pass() -> None:
    report = check_profile(
        PROFILE_A,
        PUBLIC_BIB,
        public_materials_dir=PUBLIC_MATERIALS,
        constants_dir=REPO_ROOT / "data" / "constants",
    )
    assert report.errors == []
    assert report.warnings == []
    assert report.manifest is not None
    assert report.manifest.status == "released"
    assert report.file_count == 14
    draft = check_profile(PROFILE_B, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert draft.ok
    assert any("is a draft" in warning for warning in draft.warnings)
    # Same wording as `mrf profile show`: the resolver warns on every resolved value.
    assert any(
        "every parameter, preset and table value resolved with it carries a warning" in warning
        for warning in draft.warnings
    )


LOSS = Path("process") / "loss_coefficient.toml"
POURS = Path("measurements") / "a_pours_fictitious.toml"
EQUIPMENT = Path("process") / "equipment.toml"


@pytest.mark.parametrize(
    ("file", "old", "new", "message"),
    [
        (POURS, "55.0", "56.0", "has canonical hash"),
        (LOSS, "measurements/a_pours", "process/a_pours", "must be a path in measurements/"),
        (LOSS, "measurements/a_pours", "measurements/missing", "does not exist"),
        (LOSS, "a_sqrt_mass_stopper_to_riser", "a_ladle_1", "is not a pour_time_method record"),
        (LOSS, 'mold_type = "a_green_sand"', 'mold_type = "a_ladle_1"', "is not a mold record"),
        (
            LOSS,
            'mold_type = "a_green_sand"',
            'mold_type = "a_green_sand", mold = "permanent"',
            "is a sand mold, but applies_to says permanent",
        ),
        (
            Path("process") / "pouring_temperature.toml",
            'alloy_id = "fictitious_steel_a"',
            'alloy_id = "fictitious_steel_a", alloy_family = "aluminum"',
            "is cast_steel, but applies_to says aluminum",
        ),
        (
            Path("process") / "pouring_temperature.toml",
            'alloy_id = "fictitious_steel_a"',
            'alloy_id = "fictitious_green_sand_a"',
            "is of kind 'mold', not alloy",
        ),
        (EQUIPMENT, '"fictitious_green_sand_a"', '"fictitious_steel_a"', "not mold"),
        (EQUIPMENT, '"fictitious_green_sand_a"', '"unknown_sand"', "'unknown_sand' is not loaded"),
        (
            Path("catalogs") / "sleeves" / "fictitious_vendor_a.toml",
            '"fictitious_sleeve_a"',
            '"fictitious_steel_a"',
            "is of kind 'alloy', not mold",
        ),
        (POURS, 'ladle = "a_ladle_1"', 'ladle = "a_basin_1"', "ladle 'a_basin_1' is not a ladle"),
        (POURS, 'basin = "a_basin_1"', 'basin = "missing"', "basin 'missing' is not a basin"),
        (POURS, 'filter = "a_filter_1"', 'filter = "a_ladle_1"', "is not a filter record"),
        (POURS, 'alloy_id = "fictitious_steel_a"', 'alloy_id = "nobody"', "is not loaded"),
        (
            Path("process") / "pour_time.toml",
            'table = "mass_time_chart"',
            'table = "missing_chart"',
            "is not a table of this profile",
        ),
        (
            Path("process") / "pour_time.toml",
            'x_quantity = "mass_kg"',
            'x_quantity = "h_eff_m"',
            "must be a table over mass_kg in 's'",
        ),
        (
            Path("process") / "pour_time.toml",
            'y_unit = "s"',
            'y_unit = "kg"',
            "must be a table over mass_kg in 's'",
        ),
        (LOSS, "sample_count = 2", "sample_count = 3", "sample_count 3 is above the 2 pour(s)"),
        (
            LOSS,
            'entry_id = "a_loss_coefficient_steel"\n',
            'entry_id = "a_loss_coefficient_steel"\nsource = "TODO(source)"\n',
            "source is TODO(source)",
        ),
        (
            Path("catalogs") / "filters" / "fictitious_vendor_a.toml",
            "Fixture2026a",
            "Fixture2000",
            "of a vendor document is not in the profile's refs.bib",
        ),
        (
            Path("process") / "riser_practice.toml",
            'reason = "FICTITIOUS test fixture value."\n',
            'reason = "FICTITIOUS test fixture value."\n'
            'source = { bibtex_key = "UnknownKey1999", page = "1" }\n',
            "'UnknownKey1999' is neither in the public refs.bib",
        ),
        (
            Path("process") / "riser_practice.toml",
            "min = 100.0, max = inf",
            "min = 90.0, max = inf",
            "overlapping mass_range_kg within one key set",
        ),
        (
            LOSS,
            'applies_to = { alloy_family = "cast_steel", system',
            'applies_to = { alloy_family = "cast_steel", '
            "mass_range_kg = { min = 0.0, max = 1.0 } }\n"
            'xapplies_to = { alloy_family = "cast_steel", system',
            "xapplies_to",
        ),
        (
            Path("process") / "pouring_temperature.toml",
            'entry_id = "a_pouring_temperature_steel_a"',
            'entry_id = "a_ladle_1"',
            "entry id is already used",
        ),
        (
            Path("process") / "pouring_temperature.toml",
            'id = "pouring_temperature_target_k"',
            'id = "loss_coefficient"',
            "is in 'K' here but in '1'",
        ),
        (
            Path("materials") / "fictitious_sleeve_a.toml",
            "Fixture2026a",
            "UnknownVendor",
            "'UnknownVendor' is not in",
        ),
    ],
)
def test_broken_profiles_fail(tmp_path: Path, file: Path, old: str, new: str, message: str) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(profile / file, old, new)
    errors = check(profile)
    assert any(message in error for error in errors), errors


def test_a_calibrated_parameter_with_high_confidence_fails(tmp_path: Path) -> None:
    # The ceiling of foundry_calibration is medium until a criterion on sample count and
    # spread is set (issue #1056).
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(
        profile / LOSS,
        'confidence = "medium"\norigin = "foundry_calibration"',
        'confidence = "high"\norigin = "foundry_calibration"',
    )
    message = "confidence 'high' is above the ceiling 'medium' for origin 'foundry_calibration'"
    errors = check(profile)
    assert any(message in error for error in errors), errors


SECOND_CHART = """
[[tables]]
id = "mass_time_chart"
entry_id = "a_mass_time_chart_aluminum"
x_quantity = "h_eff_m"
x = [0.1, 0.2]
y = [1.0, 2.0]
y_unit = "kg"
applies_to = { alloy_family = "aluminum" }
description = "FICTITIOUS second chart with other axes."
confidence = "low"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test fixture value."
"""


def test_tables_of_one_id_share_their_axes(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    chart = profile / "process" / "pour_time.toml"
    chart.write_text(chart.read_text(encoding="utf-8") + SECOND_CHART, encoding="utf-8")
    errors = check(profile)
    assert any(
        "table mass_time_chart is over h_eff_m in 'kg' here but over mass_kg in 's' in "
        "'a_mass_time_chart_steel'" in error
        for error in errors
    ), errors
    assert any("every chart table 'mass_time_chart' must be" in error for error in errors), errors


SECOND_CHART_METHOD = """
[[records]]
kind = "pour_time_method"
id = "a_chart_stopper_to_full"
method = "chart"
start_event = "FICTITIOUS: the ladle stopper opens"
stop_event = "FICTITIOUS: the mold is full"
mass_basis = "{basis}"
table = "mass_time_chart"
description = "FICTITIOUS second chart method of foundry A."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test fixture value."
"""


@pytest.mark.parametrize(("basis", "fails"), [("gross_poured", True), ("casting", False)])
def test_methods_of_one_chart_share_their_mass_basis(
    tmp_path: Path, basis: str, fails: bool
) -> None:
    # A chart is valid for one mass basis; the resolver enforces it (ADR 0016, ADR 0017).
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    path = profile / "process" / "pour_time.toml"
    text = path.read_text(encoding="utf-8") + SECOND_CHART_METHOD.format(basis=basis)
    path.write_text(text, encoding="utf-8")
    errors = check(profile)
    expected = (
        f"{path}: a_chart_stopper_to_full: chart table 'mass_time_chart' is also named by "
        "a_chart_stopper_to_riser with mass_basis 'casting', but this method has "
        "mass_basis 'gross_poured'; the methods of one chart need one mass_basis"
    )
    assert errors == ([expected] if fails else []), errors


def test_vendor_documents_in_materials_cite_the_profile_refs(tmp_path: Path) -> None:
    bib = tmp_path / "public.bib"
    bib.write_text(FIXTURE_BIB, encoding="utf-8")
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(profile / "materials" / "fictitious_sleeve_a.toml", "Fixture2026a", "Fixture2000")
    report = check_profile(profile, bib, public_materials_dir=PUBLIC_MATERIALS)
    assert any(
        "fictitious_sleeve_a: density_solid_kg_per_m3" in error
        and "bibtex_key 'Fixture2000' of a vendor document is not in the profile's refs.bib"
        in error
        for error in report.errors
    ), report.errors


THIRD_LOSS = """
[[parameters]]
id = "loss_coefficient"
entry_id = "b_loss_coefficient_both"
value = 0.355
unit = "1"
valid_range = { min = 0.3, max = 0.4, unit = "1" }
applies_to = { system = "unpressurized", filter = "none" }
description = "FICTITIOUS loss coefficient that is more specific than both others."
confidence = "low"
origin = "foundry_practice"
author = "FB"
date = "2026-12-02"
reason = "FICTITIOUS test fixture value."
"""


def test_a_third_entry_can_resolve_a_pair(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    loss = profile / LOSS
    edit(
        loss,
        'applies_to = { alloy_family = "cast_steel" }',
        'applies_to = { system = "unpressurized" }',
    )
    edit(
        loss,
        'entry_id = "b_loss_coefficient_any"',
        'entry_id = "b_loss_coefficient_any"\napplies_to = { filter = "none" }',
    )
    assert any("neither is more specific" in error for error in check(profile))
    loss.write_text(loss.read_text(encoding="utf-8") + THIRD_LOSS, encoding="utf-8")
    assert check(profile) == []
    resolver = ProfileResolver(load_profile(profile, public_materials_dir=PUBLIC_MATERIALS))
    query = ProfileQuery(system="unpressurized", filter="none")
    resolved = resolver.parameter("loss_coefficient", query, unit="1")
    assert resolved is not None
    assert resolved.result.value == 0.355


def test_ambiguous_entries_are_errors(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    edit(
        profile / LOSS,
        'applies_to = { alloy_family = "cast_steel" }',
        'applies_to = { system = "unpressurized" }',
    )
    edit(
        profile / LOSS,
        'entry_id = "b_loss_coefficient_any"',
        'entry_id = "b_loss_coefficient_any"\napplies_to = { filter = "none" }',
    )
    errors = check(profile)
    assert any(
        "entries 'b_loss_coefficient_steel' and 'b_loss_coefficient_any': a query can match both"
        in error
        for error in errors
    ), errors


def test_todo_source_may_be_allowed(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    edit(
        profile / Path("process") / "riser_practice.toml",
        'entry_id = "b_riser_margin"\n',
        'entry_id = "b_riser_margin"\nsource = "TODO(source)"\n',
    )
    assert any("TODO(source)" in error for error in check(profile))
    report = check_profile(
        profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS, allow_todo=True
    )
    assert report.ok
    assert any("TODO(source)" in warning for warning in report.warnings)


def test_released_profile_must_match_its_hash(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=False)
    edit(profile / "process" / "equipment.toml", "111.0", "112.0")
    assert any("does not match its content_hash" in error for error in check(profile))


def test_stale_hash_of_a_draft_is_a_warning(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(profile / "process" / "equipment.toml", "111.0", "112.0")
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.ok
    assert any("content_hash is stale" in warning for warning in report.warnings)


def test_public_constant_unit_must_match(tmp_path: Path) -> None:
    constants = tmp_path / "constants"
    constants.mkdir()
    (constants / "fictitious.toml").write_text(
        '[[constants]]\nid = "loss_coefficient"\nvalue = 1.0\nunit = "m"\n'
        'description = "FICTITIOUS."\nconfidence = "low"\n'
        'source = { bibtex_key = "Fixture2000", page = "1" }\n'
        'valid_range = { min = 0.0, max = 2.0, unit = "m" }\n',
        encoding="utf-8",
    )
    errors = check(PROFILE_B, constants_dir=constants)
    assert any("the public constant of that id is in 'm'" in error for error in errors), errors
    (constants / "broken.toml").write_text("not toml [", encoding="utf-8")
    assert any("invalid TOML" in error for error in check(PROFILE_B, constants_dir=constants))


def test_a_missing_constants_dir_is_one_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A mistyped --constants-dir must not skip the unit check silently (issue #1422).
    missing = tmp_path / "consts"
    expected = f"{missing}: constants directory does not exist"
    assert check(PROFILE_A, constants_dir=missing) == [expected]
    assert main(["--path", str(PROFILE_A), "--constants-dir", str(missing)], root=REPO_ROOT) == 1
    err = capsys.readouterr().err
    assert [line for line in err.splitlines() if str(missing) in line] == [f"error: {expected}"]


def test_a_constants_dir_that_is_a_file_is_an_error(tmp_path: Path) -> None:
    file = tmp_path / "constants.toml"
    file.write_text("", encoding="utf-8")
    assert check(PROFILE_A, constants_dir=file) == [f"{file}: constants path is not a directory"]


def test_a_placeholder_page_is_an_error(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    path = profile / "catalogs" / "sleeves" / "fictitious_vendor_a.toml"
    edit(path, 'page = "1"', 'page = "TODO(source)"')
    errors = check(profile, allow_todo=True)
    assert any(
        error.startswith(f"{path}: ") and "instead of a placeholder page" in error
        for error in errors
    ), errors


def test_unloadable_parts_are_all_reported(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    (profile / "stray.toml").write_text("x = 1\n", encoding="utf-8")
    edit(profile / "process" / "equipment.toml", "333.0", "-1.0")
    edit(profile / "profile.toml", "schema_version = 1", "schema_version = 9")
    edit(profile / "materials" / "fictitious_steel_b.toml", 'kind = "alloy"', 'kind = "metal"')
    errors = check(profile)
    for message in (
        "stray.toml: looks like profile data",
        "must be above 0",
        "unknown schema_version 9",
        "kind",
    ):
        assert any(message in error for error in errors), (message, errors)


def test_a_directory_without_profile_toml_is_one_error_and_is_not_walked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wrong --path (a home directory, a repository) is not walked file by file (#710)."""
    (tmp_path / "process").mkdir()
    (tmp_path / "process" / "broken.toml").write_text("not toml [", encoding="utf-8")
    (tmp_path / "stray.toml").write_text("x = 1\n", encoding="utf-8")

    def must_not_walk(directory: Path) -> tuple[Any, ...]:
        raise AssertionError(f"walked {directory}")

    monkeypatch.setattr(profile_check, "unexpected_profile_paths", must_not_walk)
    monkeypatch.setattr(profile_check, "profile_data_files", must_not_walk)
    errors = check(tmp_path)
    assert len(errors) == 1, errors
    assert errors[0].startswith(f"{tmp_path / 'profile.toml'}: cannot read file: ")


@pytest.mark.parametrize("section", ["process", "catalogs", "catalogs/sleeves"])
def test_misplaced_files_in_a_linked_section_are_reported(tmp_path: Path, section: str) -> None:
    """The errors are those of a real directory, with the paths in the profile (#2220)."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    folder = profile / section
    (folder / "sub").mkdir()
    for path in (folder / "EXTRA.TOML", folder / "sub" / "more.toml"):
        path.write_text("# fictitious\n", encoding="utf-8")
    before = check(profile)
    assert [error for error in before if error.startswith(str(folder))] == [
        f"{path}: {unexpected_profile_path_message(profile, path)}"
        for path in (folder / "EXTRA.TOML", folder / "sub" / "more.toml")
    ]
    folder.rename(tmp_path / "elsewhere")
    try:
        folder.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    except (OSError, NotImplementedError) as error:  # Windows without the privilege
        pytest.skip(f"symbolic links cannot be created: {error}")
    assert check(profile) == before


def test_a_section_file_named_only_toml_is_reported(tmp_path: Path) -> None:
    """``Path(".toml").suffix`` is empty; the file is neither loaded nor hashed (#710)."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    before = profile_content_hash(profile)
    bare = profile / "process" / ".toml"
    shutil.copy(profile / LOSS, bare)
    edit(bare, "0.122", "0.199")
    assert check(profile) == [f"{bare}: {IN_SECTION_NOT_LOADED}"]
    assert profile_content_hash(profile) == before


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
@pytest.mark.parametrize(
    ("relative", "message"),
    [
        ("process/extra.toml", "not a regular file"),
        ("materials/extra.toml", "not a regular file"),
        ("stray.toml", "looks like profile data but is not in a profile section"),
    ],
)
def test_a_named_pipe_toml_file_is_one_error_and_is_not_opened(
    tmp_path: Path, relative: str, message: str
) -> None:
    """Opening a named pipe would wait for a writer forever, so it is not opened (#710)."""
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    pipe = profile / relative
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(pipe)
    reports: list[profile_check.CheckReport] = []
    worker = threading.Thread(
        target=lambda: reports.append(
            check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
        ),
        daemon=True,
    )
    worker.start()
    worker.join(timeout=60)
    assert not worker.is_alive(), "check_profile hangs on a named pipe"
    assert [error for error in reports[0].errors if str(pipe) in error] == [f"{pipe}: {message}"], (
        reports[0].errors
    )


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
def test_a_named_pipe_dataset_is_one_error_not_a_missing_file(tmp_path: Path) -> None:
    """The pipe exists; its parameter does not call it missing as well (#710)."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    pipe = profile / POURS
    pipe.unlink()
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(pipe)
    reports: list[profile_check.CheckReport] = []
    worker = threading.Thread(
        target=lambda: reports.append(
            check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
        ),
        daemon=True,
    )
    worker.start()
    worker.join(timeout=60)
    assert not worker.is_alive(), "check_profile hangs on a named pipe dataset"
    errors = reports[0].errors
    assert [error for error in errors if POURS.name in error] == [f"{pipe}: not a regular file"], (
        errors
    )


def test_the_record_index_is_built_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every record reference looks up one index, so the check grows linearly (#710)."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    first_pour = (profile / POURS).read_text(encoding="utf-8").split("[[records]]")[1]
    pour_count = 3000
    (profile / "measurements" / "many_pours_fictitious.toml").write_text(
        "".join(
            "[[records]]" + first_pour.replace('"a_pour_001"', f'"a_extra_pour_{index:04d}"')
            for index in range(pour_count)
        ),
        encoding="utf-8",
    )
    builds: list[int] = []
    build = profile_check._records_by_id

    def counting_build(files: Any) -> dict[str, object]:
        records = build(files)
        builds.append(len(records))
        return records

    monkeypatch.setattr(profile_check, "_records_by_id", counting_build)
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.ok, report.errors[:5]
    assert report.entry_count > pour_count
    assert len(builds) == 1
    assert builds[0] > pour_count


def test_a_file_in_place_of_a_directory_is_named_as_such(tmp_path: Path) -> None:
    file = tmp_path / "part.mrcast"
    file.write_bytes(b"a file")
    assert check(file) == [f"{file}: profile path is not a directory"]
    report = check_profile(PROFILE_B, PUBLIC_BIB, public_materials_dir=file)
    assert [error for error in report.errors if str(file) in error] == [
        f"{file}: materials path is not a directory"
    ]


def test_missing_directory_and_bib(tmp_path: Path) -> None:
    assert check(tmp_path / "missing") == [
        f"{tmp_path / 'missing'}: profile directory does not exist"
    ]
    report = check_profile(
        PROFILE_B, tmp_path / "missing.bib", public_materials_dir=PUBLIC_MATERIALS
    )
    assert any("cannot read BibTeX file" in error for error in report.errors)


@pytest.mark.parametrize("profile", [PROFILE_A, PROFILE_B])
def test_a_missing_bib_is_reported_once(tmp_path: Path, profile: Path) -> None:
    """The profile and its materials/ share the public BibTeX file: one error, not two."""
    bib = tmp_path / "missing.bib"
    copy = copy_profile(profile, tmp_path / "p")
    for report in (
        check_profile(profile, bib, public_materials_dir=PUBLIC_MATERIALS),
        release_profile(copy, bib, public_materials_dir=PUBLIC_MATERIALS),
    ):
        bib_errors = [error for error in report.errors if str(bib) in error]
        assert len(bib_errors) == 1, report.errors
        assert "cannot read BibTeX file" in bib_errors[0]


def test_the_public_bib_is_read_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The profile and its materials/ are checked against one read of the public BibTeX file."""
    reads: list[Path] = []

    def counting_load(path: Path) -> BibtexParse:
        reads.append(path)
        return load_bibtex(path)

    monkeypatch.setattr(profile_check, "load_bibtex", counting_load)
    monkeypatch.setattr(materials_check, "load_bibtex", counting_load)
    report = check_profile(PROFILE_A, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.ok, report.errors
    assert reads == [PUBLIC_BIB]


def test_a_missing_bib_adds_no_unknown_key_errors(tmp_path: Path) -> None:
    """A key the public BibTeX file would hold is not reported when that file cannot be read."""
    bib = tmp_path / "public.bib"
    bib.write_text(FIXTURE_BIB, encoding="utf-8")
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    edit(
        profile / "process" / "riser_practice.toml",
        'reason = "FICTITIOUS test fixture value."\n',
        'reason = "FICTITIOUS test fixture value."\n'
        'source = { bibtex_key = "Fixture2000", page = "1" }\n',
    )
    assert check_profile(profile, bib, public_materials_dir=PUBLIC_MATERIALS).errors == []
    missing = tmp_path / "missing.bib"
    errors = check_profile(profile, missing, public_materials_dir=PUBLIC_MATERIALS).errors
    assert len(errors) == 1, errors
    assert errors[0].startswith(f"{missing}: cannot read BibTeX file")


# Not valid UTF-8: a UTF-16 byte order mark in front of an entry.
NOT_UTF8_BIB = b"\xff\xfe@misc{x,}"


def make_unreadable(bib: Path, kind: str) -> None:
    """Put bytes that are not UTF-8, a directory or a dangling symbolic link at ``bib``.

    A file already there is replaced.
    """
    bib.unlink(missing_ok=True)
    if kind == "not_utf8":
        bib.write_bytes(NOT_UTF8_BIB)
    elif kind == "directory":
        bib.mkdir()
    else:
        bib.symlink_to(bib.parent / "no_such_file.bib")


# A dangling symbolic link cannot be read either; symbolic links may need privileges on Windows.
DANGLING_SYMLINK = pytest.param(
    "dangling_symlink",
    marks=pytest.mark.skipif(sys.platform == "win32", reason="symbolic links on Windows"),
)


@pytest.mark.parametrize("kind", ["not_utf8", "directory"])
def test_an_unreadable_public_bib_is_one_error_and_skips_key_checks(
    tmp_path: Path, kind: str
) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    edit(
        profile / "process" / "riser_practice.toml",
        'reason = "FICTITIOUS test fixture value."\n',
        'reason = "FICTITIOUS test fixture value."\n'
        'source = { bibtex_key = "Fixture2000", page = "1" }\n',
    )
    bib = tmp_path / "public.bib"
    make_unreadable(bib, kind)
    errors = check_profile(profile, bib, public_materials_dir=PUBLIC_MATERIALS).errors
    assert len(errors) == 1, errors
    assert errors[0].startswith(f"{bib}: cannot read BibTeX file: ")


@pytest.mark.parametrize("kind", ["not_utf8", "directory"])
@pytest.mark.parametrize("profile", [PROFILE_A, PROFILE_B])
def test_an_unreadable_public_bib_is_reported_once(
    tmp_path: Path, profile: Path, kind: str
) -> None:
    """The profile and its materials/ share the public BibTeX file: one error, not two."""
    bib = tmp_path / "public.bib"
    make_unreadable(bib, kind)
    copy = copy_profile(profile, tmp_path / "p")
    for report in (
        check_profile(profile, bib, public_materials_dir=PUBLIC_MATERIALS),
        release_profile(copy, bib, public_materials_dir=PUBLIC_MATERIALS),
    ):
        bib_errors = [error for error in report.errors if str(bib) in error]
        assert len(bib_errors) == 1, report.errors
        assert bib_errors[0].startswith(f"{bib}: cannot read BibTeX file: ")


@pytest.mark.parametrize("kind", ["not_utf8", "directory", DANGLING_SYMLINK])
def test_an_unreadable_profile_refs_bib_is_one_error_and_skips_key_checks(
    tmp_path: Path, kind: str
) -> None:
    """Profile A cites its refs.bib from entries and materials/; none of that is reported."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    make_unreadable(refs, kind)
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert len(report.errors) == 1, report.errors
    assert report.errors[0].startswith(f"{refs}: cannot read BibTeX file: ")
    assert report.file_count == 14
    stale = [warning for warning in report.warnings if "content_hash is stale" in warning]
    # Bytes that are not UTF-8 cannot be hashed, so the hash is not compared. A refs.bib that
    # is not a regular file is left out of the hash, which then differs as it did before.
    assert len(stale) == (0 if kind == "not_utf8" else 1), report.warnings


@pytest.mark.parametrize("kind", ["directory", DANGLING_SYMLINK])
def test_a_released_profile_whose_refs_bib_is_not_a_file_does_not_match_its_hash(
    tmp_path: Path, kind: str
) -> None:
    """The content hash leaves out a refs.bib that is not a regular file, as before."""
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=False)
    refs = profile / "refs.bib"
    make_unreadable(refs, kind)
    errors = check(profile)
    assert len(errors) == 2, errors
    assert errors[0].startswith(f"{refs}: cannot read BibTeX file: ")
    assert "does not match its content_hash" in errors[1]


def test_a_released_profile_whose_refs_bib_is_not_utf8_skips_the_hash(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=False)
    refs = profile / "refs.bib"
    make_unreadable(refs, "not_utf8")
    errors = check(profile)
    assert len(errors) == 1, errors
    assert errors[0].startswith(f"{refs}: cannot read BibTeX file: not valid UTF-8 (")


@pytest.mark.parametrize("draft", [True, False])
def test_a_refs_bib_that_cannot_be_opened_is_one_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, draft: bool
) -> None:
    """A regular refs.bib that cannot be opened (permission denied) is reported once, and the
    content hash, which covers it, is not compared."""
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=draft)
    refs = profile / "refs.bib"
    denied = PermissionError(13, "Permission denied", str(refs))
    read_text = Path.read_text

    def read_text_denied(path: Path, *args: Any, **kwargs: Any) -> str:
        if path == refs:
            raise denied
        return read_text(path, *args, **kwargs)

    # Monkeypatched: a root user, as in some containers, could read a file without permissions.
    monkeypatch.setattr(Path, "read_text", read_text_denied)
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.errors == [bibtex_read_error(refs, denied)]
    assert not [warning for warning in report.warnings if "content_hash" in warning]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
def test_a_named_pipe_refs_bib_is_one_error_and_is_not_opened(tmp_path: Path) -> None:
    """Opening a named pipe would wait for a writer forever, so it is not opened."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    refs.unlink()
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(refs)
    reports: list[profile_check.CheckReport] = []
    worker = threading.Thread(
        target=lambda: reports.append(
            check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
        ),
        daemon=True,
    )
    worker.start()
    worker.join(timeout=60)
    assert not worker.is_alive(), "check_profile hangs on a named pipe refs.bib"
    assert reports[0].errors == [f"{refs}: cannot read BibTeX file: not a regular file"]


@pytest.mark.parametrize("kind", ["not_utf8", "directory", DANGLING_SYMLINK])
def test_an_unreadable_profile_refs_bib_blocks_a_release(tmp_path: Path, kind: str) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    make_unreadable(refs, kind)
    before = (profile / "profile.toml").read_text(encoding="utf-8")
    report = release_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert len(report.errors) == 2, report.errors
    assert report.errors[0].startswith(f"{refs}: cannot read BibTeX file: ")
    assert report.errors[1] == f"{profile}: not released: the check failed"
    assert (profile / "profile.toml").read_text(encoding="utf-8") == before


@pytest.mark.parametrize("kind", ["not_utf8", "directory"])
def test_main_prints_each_unreadable_bib_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    bib = tmp_path / "public.bib"
    make_unreadable(bib, kind)
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    make_unreadable(refs, kind)
    argv = ["--path", str(profile), "--bib", str(bib)]
    assert main([*argv, "--public-materials", str(PUBLIC_MATERIALS)], root=REPO_ROOT) == 1
    err = capsys.readouterr().err
    for path in (bib, refs):
        lines = [line for line in err.splitlines() if f"error: {path}:" in line]
        assert len(lines) == 1, err
        assert lines[0].startswith(f"error: {path}: cannot read BibTeX file: ")
    assert "2 error(s)" in err


# Issue #570: an entry on line 2 that is never closed hides every entry after it.
UNCLOSED_ENTRY = "% fictitious\n@manual{Unclosed1999,\n  title = {x},\n"


def unclosed_line(path: Path) -> str:
    """The one error line the checker reports for ``path`` starting with ``UNCLOSED_ENTRY``."""
    return (
        f"{path}: line 2: BibTeX entry @manual{{Unclosed1999 is never closed (add its closing "
        "'}'), so any entry after it is ignored"
    )


def make_unclosed(bib: Path, text: str) -> None:
    bib.write_text(UNCLOSED_ENTRY + text, encoding="utf-8")


@pytest.mark.parametrize("profile", [PROFILE_A, PROFILE_B])
def test_an_unclosed_public_bib_is_reported_once(tmp_path: Path, profile: Path) -> None:
    """The profile and its materials/ share the public BibTeX file: one error, not two."""
    bib = tmp_path / "public.bib"
    make_unclosed(bib, PUBLIC_BIB.read_text(encoding="utf-8"))
    copy = copy_profile(profile, tmp_path / "p")
    for report in (
        check_profile(profile, bib, public_materials_dir=PUBLIC_MATERIALS),
        release_profile(copy, bib, public_materials_dir=PUBLIC_MATERIALS),
    ):
        bib_errors = [error for error in report.errors if error.startswith(f"{bib}:")]
        assert bib_errors == [unclosed_line(bib)], report.errors


def test_an_unclosed_public_bib_is_reported_next_to_the_keys_it_hides(tmp_path: Path) -> None:
    bib = tmp_path / "public.bib"
    make_unclosed(bib, FIXTURE_BIB)
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    edit(
        profile / "process" / "riser_practice.toml",
        'reason = "FICTITIOUS test fixture value."\n',
        'reason = "FICTITIOUS test fixture value."\n'
        'source = { bibtex_key = "Fixture2000", page = "1" }\n',
    )
    errors = check_profile(profile, bib, public_materials_dir=PUBLIC_MATERIALS).errors
    assert errors[0] == unclosed_line(bib), errors
    assert len(errors) == 2, errors
    assert "bibtex_key 'Fixture2000' is neither in the public refs.bib" in errors[1]


@pytest.mark.parametrize("draft", [True, False])
def test_an_unclosed_profile_refs_bib_is_one_error_and_skips_key_checks(
    tmp_path: Path, draft: bool
) -> None:
    """Like an unreadable refs.bib: one error, no key checked against it, no hash compared."""
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=draft)
    refs = profile / "refs.bib"
    make_unclosed(refs, refs.read_text(encoding="utf-8"))
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.errors == [unclosed_line(refs)]
    assert report.file_count == 14
    assert not [warning for warning in report.warnings if "content_hash" in warning]


def test_an_unclosed_profile_refs_bib_blocks_a_release(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    make_unclosed(refs, refs.read_text(encoding="utf-8"))
    before = (profile / "profile.toml").read_text(encoding="utf-8")
    report = release_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.errors == [unclosed_line(refs), f"{profile}: not released: the check failed"]
    assert (profile / "profile.toml").read_text(encoding="utf-8") == before


def test_main_prints_each_unclosed_bib_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bib = tmp_path / "public.bib"
    make_unclosed(bib, PUBLIC_BIB.read_text(encoding="utf-8"))
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    make_unclosed(refs, refs.read_text(encoding="utf-8"))
    argv = ["--path", str(profile), "--bib", str(bib)]
    assert main([*argv, "--public-materials", str(PUBLIC_MATERIALS)], root=REPO_ROOT) == 1
    err = capsys.readouterr().err
    for path in (bib, refs):
        lines = [line for line in err.splitlines() if line.startswith(f"error: {path}:")]
        assert lines == [f"error: {unclosed_line(path)}"], err


@pytest.mark.parametrize("with_materials", [True, False])
def test_missing_public_materials_are_reported_once(tmp_path: Path, with_materials: bool) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    if not with_materials:
        shutil.rmtree(profile / "materials")
    missing = tmp_path / "no_materials"
    for bib in (PUBLIC_BIB, tmp_path / "missing.bib"):
        report = check_profile(profile, bib, public_materials_dir=missing)
        materials_errors = [error for error in report.errors if str(missing) in error]
        assert materials_errors == [f"{missing}: materials directory does not exist"]
        assert len(report.errors) == len(set(report.errors)), report.errors


# ---------------------------------------------------------------------------
# Release
# ---------------------------------------------------------------------------


def release(profile: Path) -> list[str]:
    report = release_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    return report.errors


def test_release_writes_the_hash_and_status(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(profile / "process" / "equipment.toml", "111.0", "112.0")
    manifest = profile / "profile.toml"
    edit(manifest, "revision = 2\n", "revision = 3\n")
    assert any("changelog has no entry for revision 3" in error for error in release(profile))
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + '\n[[changelog]]\nrevision = 3\ndate = "2026-12-09"\nauthor = "FX"\n'
        'summary = "FICTITIOUS third revision."\n',
        encoding="utf-8",
    )
    report = release_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.errors == []
    assert report.warnings == []
    loaded = load_profile(profile, public_materials_dir=PUBLIC_MATERIALS)
    assert not loaded.is_draft
    assert loaded.manifest.content_hash == profile_content_hash(profile)
    text = manifest.read_text(encoding="utf-8")
    assert text.startswith("# FICTITIOUS foundry profile")
    assert text.count(f'content_hash = "{loaded.content_hash}"') == 2
    assert text.endswith(
        f'revision = 3\ncontent_hash = "{loaded.content_hash}"\ndate = "2026-12-09"\n'
        'author = "FX"\nsummary = "FICTITIOUS third revision."\n'
    )
    assert release(profile) == []
    assert manifest.read_text(encoding="utf-8") == text


def test_changed_content_is_not_released_under_the_same_revision(tmp_path: Path) -> None:
    # Otherwise profile:fictitious_foundry_a@r2#a_loss_coefficient_steel would name 0.155 now
    # where it named 0.111 before.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(profile / LOSS, "value = 0.111", "value = 0.155")
    manifest = profile / "profile.toml"
    before = manifest.read_text(encoding="utf-8")
    errors = release(profile)
    assert any(
        "not released: revision 2 was released with content hash" in error for error in errors
    ), errors
    assert manifest.read_text(encoding="utf-8") == before
    edit(manifest, "revision = 2\nstatus", "revision = 3\nstatus")
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + '\n[[changelog]]\nrevision = 3\ndate = "2026-12-09"\nauthor = "FX"\n'
        'summary = "FICTITIOUS third revision: new loss coefficient."\n',
        encoding="utf-8",
    )
    assert release(profile) == []
    loaded = load_profile(profile, public_materials_dir=PUBLIC_MATERIALS)
    assert (loaded.revision, loaded.is_draft) == (3, False)
    entry = loaded.manifest.changelog_entry(3)
    assert entry is not None
    assert entry.content_hash == loaded.content_hash
    old = loaded.manifest.changelog_entry(2)
    assert old is not None
    assert old.content_hash is not None
    assert old.content_hash != loaded.content_hash


def test_release_needs_a_changelog_table(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    manifest = profile / "profile.toml"
    edit(
        manifest,
        "authors = [",
        'changelog = [{ revision = 1, date = "2026-12-09", author = "FX", summary = "S." }]\n'
        "authors = [",
    )
    errors = release(profile)
    assert any("is not a [[changelog]] table" in error for error in errors), errors


def test_release_inserts_a_missing_hash_line(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    manifest = profile / "profile.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + '\n[[changelog]]\nrevision = 1\ndate = "2026-12-09"\nauthor = "FX"\n'
        'summary = "FICTITIOUS."\n',
        encoding="utf-8",
    )
    assert release(profile) == []
    lines = manifest.read_text(encoding="utf-8").splitlines()
    status = lines.index('status = "released"')
    assert lines[status + 1].startswith('content_hash = "')
    assert not load_profile(profile, public_materials_dir=PUBLIC_MATERIALS).is_draft


def third_revision(target: Path) -> Path:
    """A draft copy of profile A at revision 3, with a changelog entry for it."""
    profile = copy_profile(PROFILE_A, target)
    manifest = profile / "profile.toml"
    edit(manifest, "revision = 2\n", "revision = 3\n")
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + '\n[[changelog]]\nrevision = 3\ndate = "2026-12-09"\nauthor = "FX"\n'
        'summary = "FICTITIOUS third revision."\n',
        encoding="utf-8",
    )
    return profile


@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize("key", ["status", "content_hash", "revision", "changelog"])
def test_release_replaces_a_quoted_key(tmp_path: Path, key: str, quote: str) -> None:
    # "content_hash" = "..." is valid TOML: a second content_hash line broke the file (#1422).
    profile = third_revision(tmp_path / "a")
    manifest = profile / "profile.toml"
    text = manifest.read_text(encoding="utf-8")
    quoted = f"{quote}{key}{quote}"
    text = text.replace(f"\n{key} = ", f"\n{quoted} = ").replace(f"[[{key}]]", f"[[{quoted}]]")
    assert quoted in text
    manifest.write_text(text, encoding="utf-8")
    assert release(profile) == []
    loaded = load_profile(profile, public_materials_dir=PUBLIC_MATERIALS)
    assert (loaded.revision, loaded.is_draft) == (3, False)
    entry = loaded.manifest.changelog_entry(3)
    assert entry is not None
    assert entry.content_hash == loaded.content_hash == profile_content_hash(profile)
    old = loaded.manifest.changelog_entry(2)
    assert old is not None
    assert old.content_hash != loaded.content_hash


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # A key spelled with an escape: the text edit would add a second content_hash.
        ("content_hash = ", '"content\\u005fhash" = '),
        # A line of a multi-line string that looks like the status line.
        (
            'name = "Fictitious Foundry A (test fixture)"\n',
            'name = """Fictitious\nstatus = \'x\'\nFoundry A"""\n',
        ),
    ],
)
def test_a_manifest_that_cannot_be_edited_is_left_unchanged(
    tmp_path: Path, old: str, new: str, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = third_revision(tmp_path / "a")
    manifest = profile / "profile.toml"
    edit(manifest, old, new)
    before = manifest.read_bytes()
    assert check(profile) == []
    (error,) = release(profile)
    assert error.startswith(f"{manifest}: not released: ")
    assert "\n" not in error
    assert manifest.read_bytes() == before
    assert main(["--path", str(profile), "--release"], root=REPO_ROOT) == 1
    assert f"error: {error}\n" in capsys.readouterr().err
    assert manifest.read_bytes() == before


def test_failing_profile_is_not_released(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(profile / POURS, "55.0", "56.0")
    before = (profile / "profile.toml").read_text(encoding="utf-8")
    assert any("not released: the check failed" in error for error in release(profile))
    assert (profile / "profile.toml").read_text(encoding="utf-8") == before


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def make_root(root: Path) -> None:
    (root / "data" / "materials").mkdir(parents=True)
    (root / "data" / "constants").mkdir(parents=True)
    (root / "docs" / "theory").mkdir(parents=True)
    (root / "docs" / "theory" / "refs.bib").write_text(FIXTURE_BIB, encoding="utf-8")


def test_main_checks_and_releases(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "repo"
    make_root(root)
    assert main(["--path", str(PROFILE_A)], root=root) == 0
    assert "check_profile: OK: profile 'fictitious_foundry_a' r2 (released)" in (
        capsys.readouterr().out
    )
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    assert main(["--path", str(profile), "--release"], root=root) == 0
    assert "(released), released," in capsys.readouterr().out
    edit(profile / POURS, "55.0", "56.0")
    assert main(["--path", str(profile)], root=root) == 1
    assert "check_profile: FAILED" in capsys.readouterr().err
    with pytest.raises(SystemExit) as excinfo:
        main(["--path", str(profile), "--release", "--allow-todo"], root=root)
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit):
        main([], root=root)


def test_main_prints_a_missing_bib_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bib = tmp_path / "missing.bib"
    argv = ["--path", str(PROFILE_A), "--bib", str(bib)]
    assert main([*argv, "--public-materials", str(PUBLIC_MATERIALS)], root=REPO_ROOT) == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if str(bib) in line]
    assert len(lines) == 1, err
    assert lines[0].startswith(f"error: {bib}: cannot read BibTeX file")


# ---------------------------------------------------------------------------
# Files that are not valid UTF-8 or start with a byte order mark (issue #646)
# ---------------------------------------------------------------------------

UTF8_BOM = b"\xef\xbb\xbf"
SPOILED_MESSAGES = {
    "cp1250": "not valid UTF-8 (invalid start byte at byte ",
    "bom": "starts with a UTF-8 byte order mark (BOM); save the file as UTF-8 without BOM",
    "invalid_toml": "invalid TOML: ",
}


def spoil(path: Path, how: str) -> None:
    """Save ``path`` as Windows-1250 (with a degree sign), with a BOM, or as invalid TOML."""
    text = path.read_text(encoding="utf-8")
    if how == "cp1250":
        path.write_bytes(("# FICTITIOUS, at 20 °C\n" + text).encode("cp1250"))
    elif how == "bom":
        path.write_bytes(UTF8_BOM + text.encode("utf-8"))
    else:
        path.write_text("broken [\n" + text, encoding="utf-8")


def errors_naming(errors: list[str], path: Path) -> list[str]:
    """The errors that name ``path``: at their start or after another location."""
    return [error for error in errors if error.startswith(f"{path}: ") or f" {path}: " in error]


@pytest.mark.parametrize("how", sorted(SPOILED_MESSAGES))
def test_a_bad_data_file_and_a_bad_material_are_one_error_each(tmp_path: Path, how: str) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    bad_data = profile / EQUIPMENT
    bad_material = profile / "materials" / "fictitious_steel_b.toml"
    spoil(bad_data, how)
    spoil(bad_material, how)
    # A schema error in another file is still found.
    riser = profile / "process" / "riser_practice.toml"
    edit(riser, 'origin = "foundry_practice"', 'origin = "fictitious_origin"')
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    for path in (bad_data, bad_material):
        named = errors_naming(report.errors, path)
        assert len(named) == 1, report.errors
        assert named[0].startswith(f"{path}: {SPOILED_MESSAGES[how]}"), named
    riser_errors = errors_naming(report.errors, riser)
    assert len(riser_errors) == 1, report.errors
    assert "origin" in riser_errors[0]
    assert report.file_count == 8


@pytest.mark.parametrize("how", sorted(SPOILED_MESSAGES))
def test_a_bad_manifest_is_one_error_and_the_rest_is_checked(tmp_path: Path, how: str) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    spoil(profile / "profile.toml", how)
    edit(profile / EQUIPMENT, "333.0", "-1.0")
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.manifest is None
    named = errors_naming(report.errors, profile / "profile.toml")
    assert len(named) == 1, report.errors
    assert named[0].startswith(f"{profile / 'profile.toml'}: {SPOILED_MESSAGES[how]}")
    assert any("must be above 0" in error for error in report.errors), report.errors


@pytest.mark.parametrize("how", sorted(SPOILED_MESSAGES))
def test_a_bad_dataset_file_is_one_error(tmp_path: Path, how: str) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    spoil(profile / POURS, how)
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    named = errors_naming(report.errors, profile / POURS)
    assert len(named) == 1, report.errors
    assert named[0].startswith(f"{profile / POURS}: {SPOILED_MESSAGES[how]}")


def test_main_prints_a_badly_encoded_file_once_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    spoil(profile / EQUIPMENT, "cp1250")
    argv = ["--path", str(profile), "--public-materials", str(PUBLIC_MATERIALS)]
    assert main(argv, root=REPO_ROOT) == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if f"{profile / EQUIPMENT}: " in line]
    assert len(lines) == 1, err
    assert lines[0].startswith(f"error: {profile / EQUIPMENT}: not valid UTF-8"), err
    assert "Traceback" not in err


def test_a_bad_dataset_outside_the_section_keeps_its_parameter_location(tmp_path: Path) -> None:
    # Only a section data file is reported once by its loader; a dataset in a subdirectory of
    # measurements/ is not loaded, so the parameter that points to it still reports it.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    nested = Path("measurements") / "sub" / POURS.name
    (profile / nested).parent.mkdir()
    (profile / POURS).rename(profile / nested)
    edit(profile / "process" / "loss_coefficient.toml", POURS.as_posix(), nested.as_posix())
    spoil(profile / nested, "cp1250")
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    named = errors_naming(report.errors, profile / nested)
    assert len(named) == 2, report.errors
    assert any(
        error.startswith(f"{profile / nested}: looks like profile data but is not in a profile")
        for error in named
    ), named
    assert any(
        f": dataset: {profile / nested}: not valid UTF-8 (invalid start byte at byte " in error
        for error in named
    ), named


# ---------------------------------------------------------------------------
# A calibrated parameter and the pours of its dataset (issue #709)
# ---------------------------------------------------------------------------

CALIBRATED = "a_loss_coefficient_steel_green_sand_filtered"
POUR_TIME = Path("process") / "pour_time.toml"


def rehash_dataset(profile: Path) -> None:
    """Point the calibrated loss coefficient at the edited pours (the hash check passes)."""
    loss = profile / LOSS
    text = loss.read_text(encoding="utf-8")
    old = text.split('hash = "', 1)[1].split('"', 1)[0]
    loss.write_text(text.replace(old, canonical_file_hash(profile / POURS)), encoding="utf-8")


def edit_pour(profile: Path, pour_id: str, old: str, new: str) -> None:
    """Replace ``old`` in the pour ``pour_id`` only, then rehash the dataset."""
    path = profile / POURS
    head, rest = path.read_text(encoding="utf-8").split(f'id = "{pour_id}"\n', 1)
    body, sep, tail = rest.partition("[[records]]")
    assert old in body, old
    path.write_text(
        f'{head}id = "{pour_id}"\n{body.replace(old, new, 1)}{sep}{tail}', encoding="utf-8"
    )
    rehash_dataset(profile)


def calibrated_where(profile: Path) -> str:
    return f"{profile / LOSS}: {CALIBRATED}"


def sample_count_error(profile: Path, agreeing: int) -> str:
    return (
        f"{calibrated_where(profile)}: sample_count 2 is above the {agreeing} pour(s) in dataset "
        f"{POURS.as_posix()!r} that use its pour_time_definition and agree with its applies_to"
    )


def check_notes(profile: Path) -> tuple[list[str], list[str]]:
    """The errors and the notes of a check."""
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    return report.errors, report.notes


def skipped_note(where: str, total: int, skipped: list[tuple[str, str]]) -> str:
    """The note that lists the pours of the dataset left out of the parameter at ``where``."""
    pours = "; ".join(f"pour {pour_id} {reason}" for pour_id, reason in skipped)
    return (
        f"{where}: left {len(skipped)} of the {total} pour(s) in dataset {POURS.as_posix()!r} "
        f"out of its calibration and sample_count: {pours}"
    )


def add_alloy(profile: Path, alloy_id: str, family: str) -> None:
    source = (profile / "materials" / "fictitious_steel_a.toml").read_text(encoding="utf-8")
    text = source.replace('id = "fictitious_steel_a"', f'id = "{alloy_id}"', 1)
    text = text.replace('family = "cast_steel"', f'family = "{family}"', 1)
    (profile / "materials" / f"{alloy_id}.toml").write_text(text, encoding="utf-8")


def test_rehashed_fixture_still_passes(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit_pour(profile, "a_pour_001", "pour_time_s = 11.1", "pour_time_s = 11.2")
    assert check(profile) == []


def test_the_fixture_dataset_leaves_no_pour_out(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    assert check_notes(profile) == ([], [])


def test_pours_of_another_pour_time_definition_are_left_out(tmp_path: Path) -> None:
    # Issue #981: a pour timed by another method record does not count for the parameter; it
    # is a note, and only too few pours left for sample_count is an error.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    for pour_id in ("a_pour_001", "a_pour_002"):
        edit_pour(
            profile,
            pour_id,
            'pour_time_definition = "a_sqrt_mass_stopper_to_riser"',
            'pour_time_definition = "a_chart_stopper_to_riser"',
        )
    reason = (
        "uses pour_time_definition 'a_chart_stopper_to_riser', not "
        "'a_sqrt_mass_stopper_to_riser' (the value was fitted on pours timed by its own pour "
        "time method record)"
    )
    assert check_notes(profile) == (
        [sample_count_error(profile, 0)],
        [
            skipped_note(
                calibrated_where(profile),
                2,
                [("a_pour_001", reason), ("a_pour_002", reason)],
            )
        ],
    )


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        (
            'system = "unpressurized"',
            'system = "pressurized"',
            "has system 'pressurized', but applies_to says system=unpressurized",
        ),
        (
            'filter = "a_filter_1"\n',
            "",
            "has no filter, but applies_to says filter=required",
        ),
        (
            'alloy_id = "fictitious_steel_a"',
            'alloy_id = "fictitious_aluminum_b"',
            "has alloy_family 'aluminum' (alloy 'fictitious_aluminum_b'), but applies_to says "
            "alloy_family=cast_steel",
        ),
        (
            'mold_type = "a_green_sand"',
            'mold_type = "a_no_bake"',
            "has mold_type 'a_no_bake', but applies_to says mold_type=a_green_sand",
        ),
    ],
)
def test_a_pour_that_does_not_match_applies_to_is_left_out(
    tmp_path: Path, old: str, new: str, problem: str
) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    add_alloy(profile, "fictitious_aluminum_b", "aluminum")
    equipment = profile / EQUIPMENT
    no_bake = equipment.read_text(encoding="utf-8").split("[[records]]")[-1]
    no_bake = no_bake.replace('id = "a_green_sand"', 'id = "a_no_bake"')
    equipment.write_text(
        equipment.read_text(encoding="utf-8") + "\n[[records]]" + no_bake, encoding="utf-8"
    )
    edit_pour(profile, "a_pour_001", old, new)
    assert check_notes(profile) == (
        [sample_count_error(profile, 1)],
        [skipped_note(calibrated_where(profile), 2, [("a_pour_001", problem)])],
    )


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        (
            'alloy_family = "cast_steel", system',
            'alloy_id = "fictitious_steel_a", alloy_family = "cast_steel", system',
            "has alloy_id 'fictitious_steel_c', but applies_to says alloy_id=fictitious_steel_a",
        ),
        (
            'filter = "required"',
            'filter = "none"',
            "has filter 'a_filter_1', but applies_to says filter=none",
        ),
        (
            ', mold_type = "a_green_sand" }',
            ', mold = "permanent" }',
            "has mold 'sand' (mold_type 'a_green_sand'), but applies_to says mold=permanent",
        ),
    ],
)
def test_applies_to_that_matches_no_pour_leaves_too_few(
    tmp_path: Path, old: str, new: str, problem: str
) -> None:
    # Here the parameter changes, so both pours disagree with it.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    add_alloy(profile, "fictitious_steel_c", "cast_steel")
    edit_pour(profile, "a_pour_001", "fictitious_steel_a", "fictitious_steel_c")
    edit_pour(profile, "a_pour_002", "fictitious_steel_a", "fictitious_steel_c")
    if "alloy_id" not in old + new:
        # Only the alloy_id case wants pours of another alloy than its applies_to.
        edit_pour(profile, "a_pour_001", "fictitious_steel_c", "fictitious_steel_a")
        edit_pour(profile, "a_pour_002", "fictitious_steel_c", "fictitious_steel_a")
    edit(profile / LOSS, old, new)
    assert check_notes(profile) == (
        [sample_count_error(profile, 0)],
        [
            skipped_note(
                calibrated_where(profile),
                2,
                [("a_pour_001", problem), ("a_pour_002", problem)],
            )
        ],
    )


@pytest.mark.parametrize(
    ("mass_range", "pour_ids"),
    [
        # The loss coefficient has no mass_basis, so the gross poured mass (66 and 77 kg) is
        # compared, not the casting mass (55 and 60 kg).
        ("{ min = 56.0, max = 1000.0 }", []),
        ("{ min = 70.0, max = 1000.0 }", ["a_pour_001"]),
        ("{ min = 0.0, max = 77.0 }", ["a_pour_002"]),
    ],
)
def test_a_pour_outside_mass_range_kg_is_left_out(
    tmp_path: Path, mass_range: str, pour_ids: list[str]
) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(
        profile / LOSS, 'filter = "required"', f'filter = "required", mass_range_kg = {mass_range}'
    )
    masses = {"a_pour_001": "66.0", "a_pour_002": "77.0"}
    bounds = mass_range.replace("{ min = ", "[").replace(", max = ", ", ").replace(" }", ")")
    skipped = [
        (
            pour_id,
            f"has mass_kg {masses[pour_id]} kg (gross poured mass) outside applies_to "
            f"mass_range_kg {bounds}",
        )
        for pour_id in pour_ids
    ]
    assert check_notes(profile) == (
        [sample_count_error(profile, 2 - len(pour_ids))] if pour_ids else [],
        [skipped_note(calibrated_where(profile), 2, skipped)] if pour_ids else [],
    )


def head_method_warning(profile: Path, stated: str, pours: str, agreeing: int) -> str:
    return (
        f"{calibrated_where(profile)}: effective_head_method is {stated!r}, but {pours}; only "
        f"{agreeing} of the 2 pour(s) of dataset {POURS.as_posix()!r} that agree with the "
        "parameter use it, fewer than sample_count 2 (mu belongs to the method of the effective "
        "head it was calibrated with)"
    )


@pytest.mark.parametrize(
    ("stated", "pour_method", "pours", "agreeing"),
    [
        # Pour 1 gives its heights, pour 2 an effective head with this h_eff_method.
        ("two_heights", "two_heights", None, 2),
        ("two_heights", "fill_profile", "pour a_pour_002 uses 'fill_profile'", 1),
        (
            "fill_profile",
            "FICTITIOUS: read from the drawing",
            "pour a_pour_001 uses 'two_heights' and pour a_pour_002 uses 'other'",
            0,
        ),
        # A mu that states nothing is reported when it is resolved.
        (None, "fill_profile", None, 1),
    ],
)
def test_the_effective_head_method_of_mu_against_its_pours_is_a_warning(
    tmp_path: Path, stated: str | None, pour_method: str, pours: str | None, agreeing: int
) -> None:
    # Issue #1696: never an error, so an existing profile stays valid.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit_pour(profile, "a_pour_002", "FICTITIOUS: read from the drawing", pour_method)
    if stated is not None:
        edit(
            profile / LOSS,
            f'entry_id = "{CALIBRATED}"\n',
            f'entry_id = "{CALIBRATED}"\neffective_head_method = "{stated}"\n',
        )
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.errors == []
    found = [warning for warning in report.warnings if "effective_head_method is" in warning]
    if pours is None:
        assert found == []
    else:
        assert stated is not None
        assert found == [head_method_warning(profile, stated, pours, agreeing)]


def test_a_fill_profile_calibration_uses_a_new_file_with_the_heads_of_its_pours(
    tmp_path: Path,
) -> None:
    # The route in docs/foundry-profile.md: a pour with H, P and C is 'two_heights', so pours
    # used again with the fill-profile head are new records in a new file; the old file stays.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    heights = "sprue_height_m = 0.25\nheight_above_ingate_m = 0.05\ncasting_height_m = 0.1\n"
    text = (profile / POURS).read_text(encoding="utf-8")
    assert heights in text
    text = text.replace(heights, 'h_eff_m = 0.222\nh_eff_method = "fill_profile"\n')
    text = text.replace("FICTITIOUS: read from the drawing", "fill_profile")
    text = text.replace('id = "a_pour_', 'id = "a_fill_profile_pour_')
    new_pours = profile / "measurements" / "a_pours_fill_profile_fictitious.toml"
    new_pours.write_text(text, encoding="utf-8")
    loss = profile / LOSS
    old_hash = canonical_file_hash(profile / POURS)
    edit(loss, POURS.as_posix(), new_pours.relative_to(profile).as_posix())
    edit(loss, old_hash, canonical_file_hash(new_pours))
    edit(
        loss,
        f'entry_id = "{CALIBRATED}"\n',
        f'entry_id = "{CALIBRATED}"\neffective_head_method = "fill_profile"\n',
    )
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.errors == []
    assert not [warning for warning in report.warnings if "effective_head_method is" in warning]


def test_enough_pours_of_the_stated_effective_head_method_give_no_warning(tmp_path: Path) -> None:
    # The calibration of mu may leave a pour out (mu_i outside (0, 1]), so a third pour of
    # another method need not be in the fit.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    pours = profile / POURS
    text = pours.read_text(encoding="utf-8")
    first = text.split("[[records]]")[1]
    third = first.replace("a_pour_001", "a_pour_003")
    pours.write_text(f"{text}\n[[records]]{third}", encoding="utf-8")
    rehash_dataset(profile)
    edit(
        profile / LOSS,
        f'entry_id = "{CALIBRATED}"\n',
        f'entry_id = "{CALIBRATED}"\neffective_head_method = "two_heights"\n',
    )
    report = check_profile(profile, PUBLIC_BIB, public_materials_dir=PUBLIC_MATERIALS)
    assert report.errors == []
    assert not [warning for warning in report.warnings if "effective_head_method is" in warning]


@pytest.mark.parametrize(("steps", "fails"), [(1, False), (8, False), (100, True)])
def test_the_spread_allows_a_few_float_steps(tmp_path: Path, steps: int, fails: bool) -> None:
    # A least-squares s can round a float step or two beyond the per-pour s_i it lies between.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    below = 0.122 - steps * math.ulp(0.122)
    edit(profile / LOSS, "min = 0.115, max = 0.129", f"min = 0.115, max = {below!r}")
    errors = check(profile)
    assert bool(errors) is fails, errors


def test_the_value_must_lie_inside_its_spread(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(profile / LOSS, "min = 0.115, max = 0.129", "min = 0.15, max = 0.19")
    assert check(profile) == [
        f"{calibrated_where(profile)}: value 0.122 is outside its spread [0.15, 0.19] (a mean "
        "or a least-squares fit through the origin lies between the per-pour minimum and "
        "maximum)"
    ]


def domain_error(
    where: str, pour_id: str, value: str, bounds: str, inside: int, agreeing: int = 2
) -> str:
    return (
        f"{where}: pour {pour_id} of dataset {POURS.as_posix()!r} has {value} outside "
        f"input_domain {bounds}; only {inside} of the {agreeing} pour(s) that agree with the "
        "parameter lie inside it, fewer than sample_count 2"
    )


@pytest.mark.parametrize(
    ("old", "new", "errors"),
    [
        (
            "mass_kg = { min = 50.0, max = 80.0 }",
            "mass_kg = { min = 500.0, max = 800.0 }",
            [
                ("a_pour_001", "mass_kg 66.0 kg (gross poured mass)", "[500.0, 800.0] kg", 0),
                ("a_pour_002", "mass_kg 77.0 kg (gross poured mass)", "[500.0, 800.0] kg", 0),
            ],
        ),
        (
            # Without mass_basis the mass is the gross poured mass (ADR 0017 section 6): the
            # casting mass of the second pour, 60 kg, would lie inside.
            "mass_kg = { min = 50.0, max = 80.0 }",
            "mass_kg = { min = 50.0, max = 70.0 }",
            [("a_pour_002", "mass_kg 77.0 kg (gross poured mass)", "[50.0, 70.0] kg", 1)],
        ),
        (
            "h_eff_m = { min = 0.2, max = 0.3 }",
            "h_eff_m = { min = 0.23, max = 0.3 }",
            [("a_pour_002", "h_eff_m 0.222 m", "[0.23, 0.3] m", 1)],
        ),
        (
            "h_eff_m = { min = 0.2, max = 0.3 }",
            "h_eff_m = { min = 0.2, max = 0.3 }, "
            "pouring_temperature_k = { min = 1880.0, max = 1900.0 }",
            [("a_pour_002", "pouring_temperature_k 1877.0 K", "[1880.0, 1900.0] K", 1)],
        ),
    ],
)
def test_the_pours_must_lie_inside_input_domain(
    tmp_path: Path, old: str, new: str, errors: list[tuple[str, str, str, int]]
) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(profile / LOSS, old, new)
    where = calibrated_where(profile)
    assert check(profile) == [domain_error(where, *error) for error in errors]


def add_third_pour(profile: Path, old: str, new: str) -> None:
    """Append a copy of the second pour, as ``a_pour_003`` with ``old`` replaced by ``new``."""
    path = profile / POURS
    third = path.read_text(encoding="utf-8").split("[[records]]")[-1]
    third = third.replace("a_pour_002", "a_pour_003").replace(
        "FICTITIOUS-A-002", "FICTITIOUS-A-003"
    )
    assert old in third, old
    third = third.replace(old, new, 1)
    path.write_text(path.read_text(encoding="utf-8") + "\n[[records]]" + third, encoding="utf-8")
    rehash_dataset(profile)


def test_pours_beyond_sample_count_may_lie_outside_input_domain(tmp_path: Path) -> None:
    # A pour whose mu_i is outside (0, 1] is excluded from the fit, and input_domain is the
    # span of the pours that were kept (ADR 0017 section 6), so the dataset may hold pours
    # outside it as long as sample_count pours lie inside.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    add_third_pour(profile, "gross_poured_mass_kg = 77.0", "gross_poured_mass_kg = 555.0")
    assert check(profile) == []
    edit(profile / LOSS, "sample_count = 2", "sample_count = 3")
    assert check(profile) == [
        domain_error(
            calibrated_where(profile),
            "a_pour_003",
            "mass_kg 555.0 kg (gross poured mass)",
            "[50.0, 80.0] kg",
            2,
            3,
        ).replace("sample_count 2", "sample_count 3")
    ]


SQRT_MASS_CASTING = """
[[records]]
kind = "pour_time_method"
id = "a_sqrt_mass_casting"
method = "sqrt_mass"
start_event = "FICTITIOUS: the ladle stopper opens"
stop_event = "FICTITIOUS: metal shows in the riser"
mass_basis = "casting"
description = "FICTITIOUS pour time method of foundry A, in casting mass."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test fixture value."

[[parameters]]
id = "pour_time_coefficient_s_per_kg0_5"
entry_id = "a_pour_time_coefficient_calibrated"
value = 1.44
unit = "s/kg^0.5"
mass_basis = "casting"
pour_time_definition = "a_sqrt_mass_casting"
valid_range = {{ min = 1.0, max = 2.0, unit = "s/kg^0.5" }}
applies_to = {{ alloy_family = "cast_steel", system = "unpressurized" }}
input_domain = {{ {domain} }}
description = "FICTITIOUS calibrated coefficient s, in casting mass."
confidence = "medium"
origin = "foundry_calibration"
method = "sqrt_mass_least_squares"
dataset = {{ file = "measurements/a_pours_fictitious.toml", hash = "{hash}" }}
sample_count = {sample_count}
spread = {{ std = 0.1, min = 1.4, max = 1.6 }}
date = "2026-12-05"
author = "FA"
"""

S_CALIBRATED = "a_pour_time_coefficient_calibrated"
# The span of the two fixture pours: casting mass 55 and 60 kg, H_eff 0.25 - 0.05^2/(2*0.1)
# = 0.2375 m and 0.222 m.
S_DOMAIN = "mass_kg = { min = 55.0, max = 60.0 }, h_eff_m = { min = 0.222, max = 0.2375 }"
S_FITTED_ON_ALL = "a coefficient in 's/kg^0.5' is fitted on every pour that agrees with it"


def add_calibrated_s(
    profile: Path, *, domain: str = S_DOMAIN, sample_count: int = 2, third: bool = False
) -> str:
    """Add a calibrated s in casting mass on the fixture pours; return its error location."""
    pour_ids = ["a_pour_001", "a_pour_002"] + (["a_pour_003"] if third else [])
    for pour_id in pour_ids:
        edit_pour(profile, pour_id, '"a_sqrt_mass_stopper_to_riser"', '"a_sqrt_mass_casting"')
    edit(profile / LOSS, '"a_sqrt_mass_stopper_to_riser"', '"a_sqrt_mass_casting"')
    block = SQRT_MASS_CASTING.format(
        domain=domain, sample_count=sample_count, hash=canonical_file_hash(profile / POURS)
    )
    path = profile / POUR_TIME
    path.write_text(path.read_text(encoding="utf-8") + block, encoding="utf-8")
    return f"{path}: {S_CALIBRATED}"


def s_outside(where: str, pour_id: str, value: str, bounds: str) -> str:
    return (
        f"{where}: pour {pour_id} of dataset {POURS.as_posix()!r} has {value} outside "
        f"input_domain {bounds}; {S_FITTED_ON_ALL}"
    )


def s_wider(where: str, name: str, bounds: str, span: str) -> str:
    return (
        f"{where}: input_domain {name} {bounds} is wider than {span}, the span of the 2 "
        f"pour(s) in dataset {POURS.as_posix()!r} that agree with the parameter; "
        f"{S_FITTED_ON_ALL}"
    )


def test_a_calibrated_s_on_the_span_of_its_pours_passes(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    add_calibrated_s(profile)
    assert check(profile) == []


def test_a_calibrated_s_allows_a_few_float_steps_at_its_input_domain(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    inner = f"min = {math.nextafter(55.0, math.inf)!r}, max = {math.nextafter(60.0, 0.0)!r}"
    add_calibrated_s(profile, domain=f"mass_kg = {{ {inner} }}")
    assert check(profile) == []


@pytest.mark.parametrize(
    ("domain", "expected"),
    [
        (
            # Casting mass 55 kg of the first pour lies below; its gross poured mass would not.
            "mass_kg = { min = 58.0, max = 66.0 }",
            [
                ("outside", "a_pour_001", "mass_kg 55.0 kg (casting mass)", "[58.0, 66.0] kg"),
                ("wider", "mass_kg", "[58.0, 66.0] kg", "[55.0, 60.0] kg (casting mass)"),
            ],
        ),
        (
            "mass_kg = { min = 50.0, max = 60.0 }",
            [("wider", "mass_kg", "[50.0, 60.0] kg", "[55.0, 60.0] kg (casting mass)")],
        ),
        (
            "mass_kg = { min = 0.001, max = 1000000.0 }, h_eff_m = { min = 0.001, max = 100.0 }",
            [
                ("wider", "mass_kg", "[0.001, 1000000.0] kg", "[55.0, 60.0] kg (casting mass)"),
                ("wider", "h_eff_m", "[0.001, 100.0] m", "[0.222, 0.2375] m"),
            ],
        ),
        (
            "h_eff_m = { min = 0.23, max = 0.2375 }",
            [("outside", "a_pour_002", "h_eff_m 0.222 m", "[0.23, 0.2375] m")],
        ),
    ],
    ids=["narrower_and_wider", "wider", "much_wider", "narrower"],
)
def test_the_input_domain_of_a_calibrated_s_is_the_span_of_its_pours(
    tmp_path: Path, domain: str, expected: list[tuple[str, str, str, str]]
) -> None:
    # s is fitted on every pour of its group (ADR 0017 section 6), so input_domain is exactly
    # their span: no pour lies outside it, and it is no wider than they are.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    where = add_calibrated_s(profile, domain=domain)
    assert check(profile) == [
        s_outside(where, *rest) if kind == "outside" else s_wider(where, *rest)
        for kind, *rest in expected
    ]


def test_a_calibrated_s_counts_every_agreeing_pour(tmp_path: Path) -> None:
    # A third pour of 600 kg casting mass agrees with the parameter, so s was fitted on it
    # too: sample_count 2 and an input_domain that leaves it out are both wrong.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    add_third_pour(
        profile,
        "casting_mass_kg = 60.0\ngross_poured_mass_kg = 77.0",
        "casting_mass_kg = 600.0\ngross_poured_mass_kg = 700.0",
    )
    where = add_calibrated_s(profile, third=True)
    assert check(profile) == [
        f"{where}: sample_count 2 is below the 3 pour(s) in dataset {POURS.as_posix()!r} that "
        f"use its pour_time_definition and agree with its applies_to; {S_FITTED_ON_ALL}",
        s_outside(where, "a_pour_003", "mass_kg 600.0 kg (casting mass)", "[55.0, 60.0] kg"),
    ]


# ---------------------------------------------------------------------------
# One dataset for several parameters (issue #981)
# ---------------------------------------------------------------------------

STOPPER = "'a_sqrt_mass_stopper_to_riser'"
CASTING = "'a_sqrt_mass_casting'"


def timed_by(used: str, fitted: str) -> str:
    return (
        f"uses pour_time_definition {used}, not {fitted} (the value was fitted on pours timed "
        "by its own pour time method record)"
    )


def copy_pour(profile: Path, source_id: str, new_id: str, replace: dict[str, str]) -> None:
    """Append a copy of the pour ``source_id`` as ``new_id``, with ``replace`` applied."""
    path = profile / POURS
    text = path.read_text(encoding="utf-8")
    block = next(b for b in text.split("[[records]]") if f'id = "{source_id}"\n' in b)
    number = source_id.rsplit("_", 1)[1]
    block = block.replace(f'id = "{source_id}"', f'id = "{new_id}"').replace(
        f"FICTITIOUS-A-{number}", f"FICTITIOUS-A-{new_id.rsplit('_', 1)[1]}"
    )
    for old, new in replace.items():
        assert old in block, old
        block = block.replace(old, new, 1)
    path.write_text(f"{text}\n[[records]]{block}", encoding="utf-8")
    rehash_dataset(profile)


def test_one_dataset_serves_a_calibrated_mu_and_a_calibrated_s(tmp_path: Path) -> None:
    # mu was fitted on the two stopper-to-riser pours, s on two pours timed by another method
    # record: each parameter leaves the other's pours out and counts its own two.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    casting = {'"a_sqrt_mass_stopper_to_riser"': '"a_sqrt_mass_casting"'}
    copy_pour(profile, "a_pour_002", "a_pour_003", casting)
    copy_pour(profile, "a_pour_001", "a_pour_004", casting)
    block = SQRT_MASS_CASTING.format(
        domain=S_DOMAIN, sample_count=2, hash=canonical_file_hash(profile / POURS)
    )
    path = profile / POUR_TIME
    path.write_text(path.read_text(encoding="utf-8") + block, encoding="utf-8")
    errors, notes = check_notes(profile)
    assert errors == []
    assert notes == [
        skipped_note(
            calibrated_where(profile),
            4,
            [
                ("a_pour_003", timed_by(CASTING, STOPPER)),
                ("a_pour_004", timed_by(CASTING, STOPPER)),
            ],
        ),
        skipped_note(
            f"{path}: {S_CALIBRATED}",
            4,
            [
                ("a_pour_001", timed_by(STOPPER, CASTING)),
                ("a_pour_002", timed_by(STOPPER, CASTING)),
            ],
        ),
    ]


def test_a_left_out_pour_counts_neither_for_sample_count_nor_input_domain(
    tmp_path: Path,
) -> None:
    # The third pour of 600 kg is pressurized: it does not count for s (unlike in
    # test_a_calibrated_s_counts_every_agreeing_pour), so sample_count 2 and the span of the
    # other two pours are right. It does not count for mu either.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    add_third_pour(
        profile,
        "casting_mass_kg = 60.0\ngross_poured_mass_kg = 77.0",
        "casting_mass_kg = 600.0\ngross_poured_mass_kg = 700.0",
    )
    edit_pour(profile, "a_pour_003", 'system = "unpressurized"', 'system = "pressurized"')
    where = add_calibrated_s(profile, third=True)
    reason = "has system 'pressurized', but applies_to says system=unpressurized"
    assert check_notes(profile) == (
        [],
        [
            skipped_note(calibrated_where(profile), 3, [("a_pour_003", reason)]),
            skipped_note(where, 3, [("a_pour_003", reason)]),
        ],
    )


def test_a_pour_left_out_for_several_reasons_lists_each(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    copy_pour(
        profile,
        "a_pour_002",
        "a_pour_003",
        {
            '"a_sqrt_mass_stopper_to_riser"': '"a_chart_stopper_to_riser"',
            'system = "unpressurized"': 'system = "pressurized"',
        },
    )
    reasons = (
        timed_by("'a_chart_stopper_to_riser'", STOPPER)
        + " and has system 'pressurized', but applies_to says system=unpressurized"
    )
    assert check_notes(profile) == (
        [],
        [skipped_note(calibrated_where(profile), 3, [("a_pour_003", reasons)])],
    )


def test_main_prints_the_left_out_pours_as_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    copy_pour(
        profile, "a_pour_002", "a_pour_003", {'system = "unpressurized"': 'system = "pressurized"'}
    )
    argv = ["--path", str(profile), "--public-materials", str(PUBLIC_MATERIALS)]
    assert main(argv, root=REPO_ROOT) == 0
    out = capsys.readouterr().out
    reason = "has system 'pressurized', but applies_to says system=unpressurized"
    note = skipped_note(calibrated_where(profile), 3, [("a_pour_003", reason)])
    assert f"note: {note}\n" in out, out
    assert "check_profile: OK" in out, out
    # The summary line counts the notes, so it alone shows that pours were left out.
    assert ", 0 error(s), 2 warning(s), 1 note(s)\n" in out, out


def test_check_report_keeps_its_positional_fields() -> None:
    # notes came after the fields CheckReport had before it, so a positional call still
    # fills errors, warnings, file_count, entry_count and manifest as before.
    report = profile_check.CheckReport(["an error"], ["a warning"], 3, 4, None)
    assert report.errors == ["an error"]
    assert report.warnings == ["a warning"]
    assert report.file_count == 3
    assert report.entry_count == 4
    assert report.manifest is None
    assert report.notes == []


def test_pour_mismatches_is_pure_and_empty_for_a_matching_pour() -> None:
    profile = load_profile(PROFILE_A, public_materials_dir=PUBLIC_MATERIALS)
    parameter = next(entry for entry in profile.parameters if entry.entry_key == CALIBRATED)
    pours = [record for record in profile.records if isinstance(record, PourRecord)]
    assert len(pours) == 2
    for pour in pours:
        assert (
            pour_mismatches(parameter, pour, alloy_family=AlloyFamily.CAST_STEEL, mold_class="sand")
            == ()
        )
        # A family or mold class the caller could not look up is not compared.
        assert pour_mismatches(parameter, pour, alloy_family=None, mold_class=None) == ()
    assert pour_mismatches(
        parameter, pours[0], alloy_family=AlloyFamily.ALUMINUM, mold_class="permanent"
    ) == (
        "has alloy_family 'aluminum' (alloy 'fictitious_steel_a'), but applies_to says "
        "alloy_family=cast_steel",
    )


# ---------------------------------------------------------------------------
# A coefficient s and its pour time method record (issue #709)
# ---------------------------------------------------------------------------

S_WHERE = "a_pour_time_coefficient_steel"


@pytest.mark.parametrize(
    ("old", "new", "problems"),
    [
        (
            'mass_basis = "gross_poured"\npour_time_definition',
            'mass_basis = "casting"\npour_time_definition',
            [
                "mass_basis is 'casting', but its pour_time_definition "
                "'a_sqrt_mass_stopper_to_riser' has mass_basis 'gross_poured'"
            ],
        ),
        (
            'pour_time_definition = "a_sqrt_mass_stopper_to_riser"\nvalid_range',
            'pour_time_definition = "a_chart_stopper_to_riser"\nvalid_range',
            [
                "pour_time_definition 'a_chart_stopper_to_riser' has method 'chart'; a "
                "parameter in 's/kg^0.5' needs a 'sqrt_mass' method",
                "mass_basis is 'gross_poured', but its pour_time_definition "
                "'a_chart_stopper_to_riser' has mass_basis 'casting'",
            ],
        ),
        (
            'mass_basis = "gross_poured"\npour_time_definition = "a_sqrt_mass_stopper_to_riser"',
            'mass_basis = "casting"\npour_time_definition = "a_chart_stopper_to_riser"',
            [
                "pour_time_definition 'a_chart_stopper_to_riser' has method 'chart'; a "
                "parameter in 's/kg^0.5' needs a 'sqrt_mass' method",
            ],
        ),
    ],
    ids=["other_mass_basis", "chart_method_other_basis", "chart_method_same_basis"],
)
def test_a_coefficient_s_must_agree_with_its_method_record(
    tmp_path: Path, old: str, new: str, problems: list[str]
) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    path = profile / POUR_TIME
    edit(path, old, new)
    assert check(profile) == [f"{path}: {S_WHERE}: {problem}" for problem in problems]


MANUAL_METHOD = """
[[records]]
kind = "pour_time_method"
id = "a_manual"
method = "manual"
start_event = "FICTITIOUS: the ladle stopper opens"
stop_event = "FICTITIOUS: metal shows in the riser"
description = "FICTITIOUS manual pour time of foundry A."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test fixture value."
"""


def test_a_coefficient_s_needs_a_method_with_a_mass_basis(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    path = profile / POUR_TIME
    path.write_text(path.read_text(encoding="utf-8") + MANUAL_METHOD, encoding="utf-8")
    edit(
        path,
        'pour_time_definition = "a_sqrt_mass_stopper_to_riser"\nvalid_range',
        'pour_time_definition = "a_manual"\nvalid_range',
    )
    assert check(profile) == [
        f"{path}: {S_WHERE}: pour_time_definition 'a_manual' has method 'manual'; a parameter "
        "in 's/kg^0.5' needs a 'sqrt_mass' method",
        f"{path}: {S_WHERE}: mass_basis is 'gross_poured', but its pour_time_definition "
        "'a_manual' states no mass_basis",
    ]


@pytest.mark.parametrize("mass_basis", ["", 'mass_basis = "gross_poured"\n'])
def test_a_coefficient_s_in_another_spelling_of_its_unit_is_refused(
    tmp_path: Path, mass_basis: str
) -> None:
    # The checks of s look for the text 's/kg^0.5': without this error, 's*kg^-0.5' with no
    # mass basis and a chart method passed them all (issue #2218).
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    path = profile / POUR_TIME
    edit(path, 'id = "pour_time_coefficient_s_per_kg0_5"', 'id = "my_s"')
    edit(
        path,
        'mass_basis = "gross_poured"\npour_time_definition = "a_sqrt_mass_stopper_to_riser"',
        f'{mass_basis}pour_time_definition = "a_chart_stopper_to_riser"',
    )
    edit(path, 'unit = "s/kg^0.5"\n', 'unit = "s*kg^-0.5"\n')
    edit(path, 'unit = "s/kg^0.5" }', 'unit = "s*kg^-0.5" }')
    # The file does not load, so entries that name its records get errors of their own.
    (error,) = [error for error in check(profile) if error.startswith(f"{path}: ")]
    assert "unit 's*kg^-0.5' is 's/kg^0.5' in another spelling; write it as 's/kg^0.5'" in error


# ---------------------------------------------------------------------------
# The mass basis of mass ranges and mass input domains (issue #719)
# ---------------------------------------------------------------------------

RISER = Path("process") / "riser_practice.toml"
MU_WHERE = "a_loss_coefficient_steel_green_sand_filtered"


def test_mass_ranges_and_mass_domains_state_their_mass_basis(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    for entry in ("a_riser_margin_light", "a_riser_margin_heavy"):
        edit(
            profile / RISER,
            f'entry_id = "{entry}"\n',
            f'entry_id = "{entry}"\nmass_basis = "casting"\n',
        )
    loss = profile / LOSS
    edit(loss, "sample_count = 2\n", 'sample_count = 2\nmass_basis = "gross_poured"\n')
    assert check(profile) == []
    # The mass of mu is the gross poured mass (ADR 0017 section 6).
    edit(loss, 'mass_basis = "gross_poured"', 'mass_basis = "casting"')
    errors = check(profile)
    assert len(errors) == 1
    assert str(loss) in errors[0]
    assert "the mass of the loss coefficient mu (loss_coefficient) is the gross poured" in errors[0]


def test_mu_keeps_the_gross_poured_mass_whatever_its_pour_time_method(tmp_path: Path) -> None:
    # Only s takes the mass basis of its sqrt_mass method; mu, timed with the same method,
    # stays on the gross poured mass.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    edit(profile / LOSS, "sample_count = 2\n", 'sample_count = 2\nmass_basis = "gross_poured"\n')
    path = profile / POUR_TIME
    edit(
        path,
        'mass_basis = "gross_poured"\ndescription = "FICTITIOUS pour time method',
        'mass_basis = "casting"\ndescription = "FICTITIOUS pour time method',
    )
    assert check(profile) == [
        f"{path}: {S_WHERE}: mass_basis is 'gross_poured', but its pour_time_definition "
        "'a_sqrt_mass_stopper_to_riser' has mass_basis 'casting'"
    ]


@pytest.mark.parametrize(("basis", "fails"), [("gross_poured", True), ("casting", False)])
def test_a_chart_table_states_the_mass_basis_of_its_methods(
    tmp_path: Path, basis: str, fails: bool
) -> None:
    # A chart table with a mass range may state mass_basis; it is that of the pour time methods
    # that name it, or every query that states a basis would fail.
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    path = profile / POUR_TIME
    edit(
        path,
        'applies_to = { alloy_family = "cast_steel" }\ndescription = "FICTITIOUS mass-time chart',
        'applies_to = { alloy_family = "cast_steel", mass_range_kg = { min = 0.0, max = inf } }\n'
        f'mass_basis = "{basis}"\ndescription = "FICTITIOUS mass-time chart',
    )
    expected = (
        f"{path}: a_chart_stopper_to_riser: chart table 'mass_time_chart' "
        "(a_mass_time_chart_steel) states mass_basis 'gross_poured', but this method has "
        "mass_basis 'casting'; a chart table states the mass_basis of its methods"
    )
    assert check(profile) == ([expected] if fails else [])


def test_unexpected_profile_path_message_is_exported() -> None:
    """The shared message helper is public API of the checker (issue #982)."""
    exported = {name: getattr(profile_check, name) for name in profile_check.__all__}
    assert exported.get("unexpected_profile_path_message") is unexpected_profile_path_message


GRADED_TOML = """# FICTITIOUS graded table: a made-up grade, every number made up.
[[graded_tables]]
id = "fictitious_tolerance"
unit = "m"
description = "FICTITIOUS graded table."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2001", page = "1" }
rows = [{ grade = "fx1", dimension_min_m = 0.0, dimension_max_m = 0.01, value = 0.0005 }]
"""


def test_graded_tables_are_checked_like_every_entry(tmp_path: Path) -> None:
    """Issue #711: a graded table in protected/ is checked for its source and id."""
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    (profile / "protected").mkdir()
    path = profile / "protected" / "fictitious.toml"
    path.write_text(GRADED_TOML, encoding="utf-8")
    assert check(profile) == [
        f"{path}: fictitious_tolerance: bibtex_key 'Fictitious2001' is neither in the public "
        "refs.bib nor in the profile's refs.bib"
    ]
    (profile / "refs.bib").write_text(
        "@book{Fictitious2001,\n  title = {Fictitious},\n}\n", encoding="utf-8"
    )
    assert check(profile) == []
    path.write_text(
        GRADED_TOML.replace(
            'source = { bibtex_key = "Fictitious2001", page = "1" }', 'source = "TODO(source)"'
        ),
        encoding="utf-8",
    )
    assert check(profile) == [f"{path}: fictitious_tolerance: source is TODO(source)"]
    (profile / "process" / "graded.toml").write_text(GRADED_TOML, encoding="utf-8")
    assert any("[[graded_tables]] does not belong in process/" in error for error in check(profile))
