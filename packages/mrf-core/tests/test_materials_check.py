"""Tests for the materials checker (mrfoundry.core.materials_check, tools/check_materials.py).

All TOML and BibTeX files are fixtures written to ``tmp_path``. The materials, values and keys
are fictitious, made up for the tests.
"""

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from mrfoundry.core.materials import Origin
from mrfoundry.core.materials_check import (
    PUBLIC_LAYER_ORIGINS,
    check_materials,
    check_materials_with_keys,
    main,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

GOOD = """
id = "example_fictitious_alloy"
kind = "alloy"
family = "other"
description = "Fictitious alloy for tests, not a real material."

[[properties]]
property = "liquidus_temperature_k"
value = 1000.0
unit = "K"
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fixture2000", page = "1" }
valid_range = { min = 900.0, max = 1100.0, unit = "K" }
"""

# A fictitious foundry measurement: valid, but it cites no source.
NO_SOURCE = (
    GOOD.replace("example_fictitious_alloy", "example_fictitious_measured")
    .replace('origin = "literature"', 'origin = "foundry_measurement"')
    .replace(
        'source = { bibtex_key = "Fixture2000", page = "1" }',
        'method = "fictitious"\ninstrument = "fictitious"\ndate = "2026-01-01"\n'
        'sample_reference = "fixture"',
    )
)
LICENSED = (
    GOOD.replace("example_fictitious_alloy", "example_fictitious_calphad")
    .replace('origin = "literature"', 'origin = "calphad"')
    .replace(
        'source = { bibtex_key = "Fixture2000", page = "1" }',
        'software = "fictitious"\nsoftware_version = "0"\ndatabase = "fictitious"\n'
        'database_version = "0"\nlicense = "ODbL-1.0"\ncomposition_reference = "fixture"',
    )
)
TODO = GOOD.replace("example_fictitious_alloy", "example_fictitious_todo").replace(
    'source = { bibtex_key = "Fixture2000", page = "1" }', 'source = "TODO(source)"'
)
TODO_PAGE = GOOD.replace('page = "1"', 'page = "TODO(source)"')
UNKNOWN_KEY = GOOD.replace("example_fictitious_alloy", "example_fictitious_other").replace(
    "Fixture2000", "Unknown1999"
)
NON_SI = GOOD.replace('unit = "K"\ndescription', 'unit = "degC"\ndescription')

# A fictitious laboratory measurement that cites a source: still not for the public layer.
LAB_WITH_SOURCE = (
    GOOD.replace("example_fictitious_alloy", "example_fictitious_lab")
    .replace('origin = "literature"', 'origin = "lab_measurement"')
    .replace(
        "valid_range = {",
        'method = "fictitious"\nlaboratory = "fictitious"\ninstrument = "fictitious"\n'
        'date = "2026-01-01"\nvalid_range = {',
    )
)
# A fictitious interface between GOOD and a mold that only some tests provide.
INTERFACE = """
id = "example_fictitious_interface"
kind = "interface"
alloy_id = "example_fictitious_alloy"
mold_id = "example_fictitious_sand"
description = "Fictitious."

[[properties]]
property = "heat_transfer_coefficient_w_per_m2_k"
value = 100.0
unit = "W/(m2*K)"
description = "Fictitious, a calibrated parameter."
confidence = "low"
origin = "default"
reason = "fictitious"
source = { bibtex_key = "Fixture2000", page = "6" }
valid_range = { min = 50.0, max = 1000.0, unit = "W/(m2*K)" }
"""
MOLD = """
id = "example_fictitious_sand"
kind = "mold"
description = "Fictitious."

[[properties]]
property = "moisture_mass_fraction"
value = 0.1
unit = "1"
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = { bibtex_key = "Fixture2000", page = "7" }
valid_range = { min = 0.0, max = 1.0, unit = "1" }
"""

BIB = "% fixture bibliography\n@book{Fixture2000,\n  title = {Fixture},\n}\n"


def named(*texts: str) -> dict[str, str]:
    """Files named after their material id, as every layer requires."""
    return {f"{tomllib.loads(text)['id']}.toml": text for text in texts}


def make_repo(root: Path, files: dict[str, str]) -> tuple[Path, Path]:
    materials = root / "data" / "materials"
    materials.mkdir(parents=True)
    (materials / "README.md").write_text("not a material file\n", encoding="utf-8")
    for name, text in files.items():
        (materials / name).write_text(text, encoding="utf-8")
    bib = root / "docs" / "theory" / "refs.bib"
    bib.parent.mkdir(parents=True)
    bib.write_text(BIB, encoding="utf-8")
    return materials, bib


def test_good_sample_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_repo(tmp_path, named(GOOD))
    assert main([], root=tmp_path) == 0
    assert "OK: 1 material(s) with 1 entry in 1 file(s)" in capsys.readouterr().out


def test_empty_directory_passes(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, {})
    report = check_materials(materials, bib)
    assert report.ok
    assert report.file_count == 0


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (UNKNOWN_KEY, "'Unknown1999' is not in"),
        (NON_SI, "must be given in 'K'"),
        (NO_SOURCE, "public layer needs a source"),
        (LICENSED, "data license 'ODbL-1.0' is not accepted"),
        (TODO, "source is TODO(source)"),
        (TODO_PAGE, "instead of a placeholder page"),
        (NO_SOURCE, "origin 'foundry_measurement' is a measurement"),
        (LAB_WITH_SOURCE, "origin 'lab_measurement' is a measurement"),
    ],
)
def test_bad_sample_fails(tmp_path: Path, text: str, message: str) -> None:
    materials, bib = make_repo(tmp_path, named(text))
    report = check_materials(materials, bib)
    assert not report.ok
    assert any(message in error for error in report.errors), report.errors


def test_user_layer_allows_measurements_and_licenses(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(NO_SOURCE, LICENSED))
    assert not check_materials(materials, bib).ok
    assert check_materials(materials, bib, public_layer=False).ok
    assert main(["--path", str(materials), "--user-layer"], root=tmp_path) == 0


def test_all_problems_are_reported(tmp_path: Path) -> None:
    materials, bib = make_repo(
        tmp_path, {**named(UNKNOWN_KEY, TODO), "example_fictitious_alloy.toml": NON_SI}
    )
    report = check_materials(materials, bib)
    assert len(report.errors) == 3


def test_duplicate_id_across_files_fails(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, {"a.toml": GOOD, "b.toml": GOOD})
    report = check_materials(materials, bib)
    assert any("already defined" in error for error in report.errors)


def test_allow_todo_downgrades_to_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_repo(tmp_path, named(TODO))
    assert main(["--allow-todo"], root=tmp_path) == 0
    assert "warning:" in capsys.readouterr().out


def test_missing_directory_fails(tmp_path: Path) -> None:
    report = check_materials(tmp_path / "missing", tmp_path / "refs.bib")
    assert not report.ok


def test_a_directory_that_is_missing_or_a_file_is_named_as_such(tmp_path: Path) -> None:
    _, bib = make_repo(tmp_path, {})
    path = tmp_path / "materials"

    def errors() -> list[list[str]]:
        return [
            check_materials(path, bib).errors,
            check_materials_with_keys(path, bib, frozenset()).errors,
        ]

    assert errors() == [[f"{path}: materials directory does not exist"]] * 2
    path.write_text("", encoding="utf-8")
    assert errors() == [[f"{path}: materials path is not a directory"]] * 2


def test_missing_bib_fails(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(GOOD))
    bib.unlink()
    report = check_materials(materials, bib)
    assert any("cannot read BibTeX file" in error for error in report.errors)


# Not valid UTF-8: a UTF-16 byte order mark in front of an entry.
NOT_UTF8_BIB = b"\xff\xfe@misc{x,}"


def make_unreadable(bib: Path, kind: str) -> None:
    """Replace ``bib`` by bytes that are not UTF-8, or by a directory."""
    bib.unlink()
    if kind == "not_utf8":
        bib.write_bytes(NOT_UTF8_BIB)
    else:
        bib.mkdir()


@pytest.mark.parametrize("kind", ["not_utf8", "directory"])
def test_an_unreadable_bib_is_one_error_and_skips_key_checks(tmp_path: Path, kind: str) -> None:
    materials, bib = make_repo(tmp_path, named(GOOD, UNKNOWN_KEY))
    make_unreadable(bib, kind)
    report = check_materials(materials, bib)
    assert len(report.errors) == 1, report.errors
    assert report.errors[0].startswith(f"{bib}: cannot read BibTeX file: ")
    assert report.material_count == 2


@pytest.mark.parametrize("kind", ["not_utf8", "directory"])
def test_main_prints_an_unreadable_bib_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    _, bib = make_repo(tmp_path, named(GOOD))
    make_unreadable(bib, kind)
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if str(bib) in line]
    assert len(lines) == 1, err
    assert lines[0].startswith(f"error: {bib}: cannot read BibTeX file: ")


# Issue #570: an entry on line 2 that is never closed hides Fixture2000 after it.
UNCLOSED_BIB = "% fixture bibliography\n@book{Unclosed1999,\n  title = {x},\n" + BIB
UNCLOSED_LINE = (
    "line 2: BibTeX entry @book{Unclosed1999 is never closed (add its closing '}'), "
    "so any entry after it is ignored"
)


def test_an_unclosed_entry_is_reported_next_to_the_keys_it_hides(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(GOOD))
    bib.write_text(UNCLOSED_BIB, encoding="utf-8")
    report = check_materials(materials, bib)
    assert report.errors[0] == f"{bib}: {UNCLOSED_LINE}", report.errors
    assert len(report.errors) == 2, report.errors
    assert "bibtex_key 'Fixture2000' is not in" in report.errors[1]


def test_main_prints_an_unclosed_entry_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, bib = make_repo(tmp_path, named(GOOD, UNKNOWN_KEY))
    bib.write_text(UNCLOSED_BIB, encoding="utf-8")
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.startswith(f"error: {bib}:")]
    assert lines == [f"error: {bib}: {UNCLOSED_LINE}"], err
    assert "'Fixture2000' is not in" in err


def test_tool_script_on_repository() -> None:
    completed = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "check_materials.py")],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, completed.stderr
    assert "check_materials: OK" in completed.stdout


def test_file_name_must_be_the_material_id(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, {"a.toml": GOOD})
    report = check_materials(materials, bib)
    assert report.errors == [
        f"{materials / 'a.toml'}: the file of material 'example_fictitious_alloy' must be named "
        "'example_fictitious_alloy.toml'"
    ]


def test_a_misnamed_file_of_a_user_layer_checked_alone_is_an_error(tmp_path: Path) -> None:
    # Without a public layer the layers are not merged, so the loader does not see the file.
    materials, bib = make_repo(tmp_path, {"a.toml": GOOD})
    report = check_materials(materials, bib, public_layer=False)
    assert len(report.errors) == 1, report.errors
    assert "must be named 'example_fictitious_alloy.toml'" in report.errors[0]


def test_the_checks_are_strict_unless_asked_otherwise(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(TODO, NO_SOURCE))
    report = check_materials_with_keys(materials, bib, frozenset({"Fixture2000"}))
    assert report.warnings == []
    assert any("source is TODO(source)" in error for error in report.errors)
    assert any("public layer needs a source" in error for error in report.errors)


def test_interface_pair_must_exist_in_the_public_layer(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(GOOD, INTERFACE))
    report = check_materials(materials, bib)
    assert any("mold_id 'example_fictitious_sand' is not a" in e for e in report.errors)

    (materials / "example_fictitious_sand.toml").write_text(MOLD, encoding="utf-8")
    assert check_materials(materials, bib).ok


def test_user_layer_is_checked_on_top_of_the_public_layer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    public, bib = make_repo(tmp_path, named(GOOD, MOLD))
    user = tmp_path / "user"
    user.mkdir()
    # The user interface pairs two public materials: fine with the public layer.
    (user / "example_fictitious_interface.toml").write_text(INTERFACE, encoding="utf-8")
    assert check_materials(user, bib, public_layer=False, public_dir=public).ok
    assert main(["--path", str(user), "--user-layer"], root=tmp_path) == 0

    alone = check_materials(user, bib, public_layer=False)
    assert alone.ok
    assert any("layering and interface pairs were not checked" in w for w in alone.warnings)

    # A user file that changes the public family does not merge.
    changed = GOOD.replace('family = "other"', 'family = "aluminum"')
    (user / "example_fictitious_alloy.toml").write_text(changed, encoding="utf-8")
    report = check_materials(user, bib, public_layer=False, public_dir=public)
    assert any("family" in e and "differs from the public layer" in e for e in report.errors)
    capsys.readouterr()
    assert main(["--path", str(user), "--user-layer"], root=tmp_path) == 1
    assert "differs from the public layer" in capsys.readouterr().err


def test_files_that_would_not_load_are_reported(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(GOOD))
    (materials / "STEEL.TOML").write_text(GOOD, encoding="utf-8")
    (materials / "sub").mkdir()
    (materials / "sub" / "example_fictitious_alloy.toml").write_text(GOOD, encoding="utf-8")
    (materials / "notes").mkdir()
    (materials / "notes" / "notes.txt").write_text("Not material data.\n", encoding="utf-8")
    report = check_materials(materials, bib)
    unloaded = [e for e in report.errors if "looks like material data but is not" in e]
    assert unloaded == [
        f"{materials / name}: looks like material data but is not a material file of this layer: "
        "material files must lie directly in the layer directory and end in '.toml' (lowercase)"
        for name in ("STEEL.TOML", "sub")
    ]


# A fictitious sleeve material from a fictitious vendor document, cited by a profile's own key.
VENDOR_MOLD = MOLD.replace("example_fictitious_sand", "example_fictitious_sleeve").replace(
    'origin = "default"\nreason = "fictitious"\n'
    'source = { bibtex_key = "Fixture2000", page = "7" }',
    'origin = "vendor_document"\nmanufacturer = "fictitious"\ndocument_title = "fictitious"\n'
    'date = "2026-01-01"\nsource = { bibtex_key = "fixture_vendor", page = "2" }',
)


def test_vendor_documents_are_not_public_and_may_cite_extra_keys(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(VENDOR_MOLD))
    report = check_materials(materials, bib)
    assert any("origin 'vendor_document' is foundry data" in error for error in report.errors)
    assert any("'fixture_vendor' is not in" in error for error in report.errors)

    report = check_materials(
        materials, bib, public_layer=False, extra_bibtex_keys=frozenset({"fixture_vendor"})
    )
    assert report.errors == []


# Issue #646: a material file that is not valid UTF-8 or starts with a UTF-8 byte order mark is
# one error, and the other files are still checked.
GOOD_CP1250 = GOOD.replace("Fictitious alloy for tests,", "Fictitious alloy at 20 °C,").encode(
    "cp1250"
)
GOOD_WITH_BOM = b"\xef\xbb\xbf" + GOOD.encode("utf-8")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (GOOD_CP1250, "not valid UTF-8 (invalid start byte at byte "),
        (GOOD_WITH_BOM, "starts with a UTF-8 byte order mark (BOM); save the file as UTF-8"),
    ],
    ids=["cp1250", "bom"],
)
def test_a_badly_encoded_file_is_one_error_and_the_rest_is_checked(
    tmp_path: Path, data: bytes, message: str
) -> None:
    assert GOOD.encode("cp1250") != GOOD_CP1250  # the degree sign is in it
    materials, bib = make_repo(tmp_path, named(UNKNOWN_KEY))
    bad = materials / "example_fictitious_alloy.toml"
    bad.write_bytes(data)
    report = check_materials(materials, bib)
    assert report.file_count == 2
    assert report.material_count == 1
    assert len(report.errors) == 2, report.errors
    assert report.errors[0].startswith(f"{bad}: {message}")
    assert "'Unknown1999' is not in" in report.errors[1]


@pytest.mark.parametrize("data", [GOOD_CP1250, GOOD_WITH_BOM], ids=["cp1250", "bom"])
def test_a_badly_encoded_user_layer_file_is_one_error(tmp_path: Path, data: bytes) -> None:
    public, bib = make_repo(tmp_path, named(GOOD))
    user = tmp_path / "user"
    user.mkdir()
    (user / "example_fictitious_alloy.toml").write_bytes(data)
    (user / "example_fictitious_other.toml").write_text(UNKNOWN_KEY, encoding="utf-8")
    report = check_materials(user, bib, public_layer=False, public_dir=public)
    assert [error.split(": ", 1)[0] for error in report.errors] == [
        str(user / "example_fictitious_alloy.toml"),
        str(user / "example_fictitious_other.toml"),
    ], report.errors


def test_main_prints_a_badly_encoded_file_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    materials, _ = make_repo(tmp_path, named(UNKNOWN_KEY))
    (materials / "example_fictitious_alloy.toml").write_bytes(GOOD_CP1250)
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    assert f"error: {materials / 'example_fictitious_alloy.toml'}: not valid UTF-8" in err
    assert "Unknown1999" in err
    assert "check_materials: FAILED: " in err
    assert "2 error(s)" in err


# Issue #720, decision 6: CALPHAD data stays in user layers until the license question is
# settled, whatever license the database declares.
CALPHAD_PERMISSIVE = LICENSED.replace('license = "ODbL-1.0"', 'license = "CC-BY-4.0"').replace(
    "composition_reference",
    'source = { bibtex_key = "Fixture2000", page = "1" }\ncomposition_reference',
)


def test_calphad_is_not_a_public_layer_origin(tmp_path: Path) -> None:
    assert Origin.CALPHAD not in PUBLIC_LAYER_ORIGINS
    materials, bib = make_repo(tmp_path, named(CALPHAD_PERMISSIVE))
    report = check_materials(materials, bib)
    assert not report.ok
    assert any("origin 'calphad'" in error for error in report.errors), report.errors
    assert any("user layer" in error for error in report.errors), report.errors
    # It stays allowed in a user layer.
    assert check_materials(materials, bib, public_layer=False).ok


# Issue #720, decision 5: a composition whose mass fractions sum above 1 is a warning, never an
# error.
COMPOSITION = """
[[properties]]
property = "composition"
element = "{element}"
value = {value}
unit = "1"
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = {{ bibtex_key = "Fixture2000", page = "2" }}
valid_range = {{ min = 0.0, max = 1.0, unit = "1" }}
"""


def test_composition_sum_above_one_is_a_warning(tmp_path: Path) -> None:
    text = GOOD + COMPOSITION.format(element="Fe", value=0.9)
    text += COMPOSITION.format(element="C", value=0.9)
    materials, bib = make_repo(tmp_path, named(text))
    report = check_materials(materials, bib)
    assert report.ok, report.errors
    assert len(report.warnings) == 1, report.warnings
    assert "example_fictitious_alloy" in report.warnings[0]
    assert "1.8" in report.warnings[0]


def test_user_layer_composition_sum_is_checked_merged(tmp_path: Path) -> None:
    public = GOOD + COMPOSITION.format(element="Fe", value=0.97)
    materials, bib = make_repo(tmp_path, named(public))
    user = tmp_path / "user"
    user.mkdir()
    header = GOOD[: GOOD.index("[[properties]]")]
    (user / "example_fictitious_alloy.toml").write_text(
        header + COMPOSITION.format(element="C", value=0.3), encoding="utf-8"
    )
    report = check_materials(user, bib, public_layer=False, public_dir=materials)
    assert report.ok, report.errors
    assert len(report.warnings) == 1, report.warnings
    assert "1.27" in report.warnings[0]

    # With 0.03 carbon the merged sum is 0.97 + 0.03 = 1, which is not above 1.
    (user / "example_fictitious_alloy.toml").write_text(
        header + COMPOSITION.format(element="C", value=0.03), encoding="utf-8"
    )
    report = check_materials(user, bib, public_layer=False, public_dir=materials)
    assert (report.errors, report.warnings) == ([], [])


def test_a_public_composition_is_not_reported_for_the_user_layer(tmp_path: Path) -> None:
    # The public fractions sum to 1.8 and the user overrides only the liquidus: the sum comes
    # from the public file alone and is reported where that file is checked.
    fractions = "".join(COMPOSITION.format(element=name, value=0.9) for name in ("Fe", "C"))
    materials, bib = make_repo(tmp_path, named(GOOD + fractions))
    user = tmp_path / "user"
    user.mkdir()
    (user / "example_fictitious_alloy.toml").write_text(GOOD, encoding="utf-8")
    report = check_materials(user, bib, public_layer=False, public_dir=materials)
    assert (report.errors, report.warnings) == ([], [])


# A fictitious alloy that freezes at one temperature (ADR 0014 section 1, issue #2177).
MELTING_ALLOY = GOOD.replace(
    'real material."', 'real material."\nthermal_model = "cp_latent"'
).replace("liquidus_temperature_k", "melting_temperature_k")
CP_LATENT_WITHOUT_RELEASE = MELTING_ALLOY.replace("melting_temperature_k", "liquidus_temperature_k")
SOLID_FRACTION = """
[[tables]]
property = "solid_fraction"
basis = "mass"
unit = "1"
temperature_k = [900.0, 1000.0]
values = [1.0, 0.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fixture2000", page = "1" }
"""


def test_a_melting_temperature_passes_and_is_not_combined_with_a_table(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(MELTING_ALLOY))
    report = check_materials(materials, bib)
    assert (report.errors, report.warnings) == ([], [])

    path = materials / "example_fictitious_alloy.toml"
    path.write_text(MELTING_ALLOY + SOLID_FRACTION, encoding="utf-8")
    report = check_materials(materials, bib)
    assert len(report.errors) == 1, report.errors
    assert "either melting_temperature_k or a solid_fraction table" in report.errors[0]


def test_cp_latent_alloy_that_does_not_say_where_it_freezes_is_a_warning(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(CP_LATENT_WITHOUT_RELEASE))
    report = check_materials(materials, bib)
    assert report.ok, report.errors
    assert len(report.warnings) == 1, report.warnings
    assert "example_fictitious_alloy" in report.warnings[0]
    assert "neither melting_temperature_k nor a solid_fraction table" in report.warnings[0]

    path = materials / "example_fictitious_alloy.toml"
    path.write_text(CP_LATENT_WITHOUT_RELEASE + SOLID_FRACTION, encoding="utf-8")
    assert check_materials(materials, bib).warnings == []


def test_only_a_cp_latent_alloy_is_asked_where_it_freezes(tmp_path: Path) -> None:
    # An enthalpy table already holds the latent heat, at the temperatures where it is released.
    enthalpy = (
        GOOD.replace(
            'real material."',
            'real material."\nthermal_model = "enthalpy"\nreference_temperature_k = 300.0',
        )
        + """
[[tables]]
property = "enthalpy_j_per_kg"
unit = "J/kg"
temperature_k = [300.0, 1000.0]
values = [0.0, 7.0e5]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fixture2000", page = "1" }
"""
    )
    materials, bib = make_repo(tmp_path, named(enthalpy))
    report = check_materials(materials, bib)
    assert (report.errors, report.warnings) == ([], [])

    # An alloy without thermal data declares no model, so there is no latent heat to place.
    path = materials / "example_fictitious_alloy.toml"
    path.write_text(GOOD, encoding="utf-8")
    report = check_materials(materials, bib)
    assert (report.errors, report.warnings) == ([], [])


def test_where_an_alloy_freezes_is_checked_after_merging_the_layers(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, named(MELTING_ALLOY))
    user = tmp_path / "user"
    user.mkdir()
    # The user layer adds only a liquidus; the public layer has the melting temperature.
    path = user / "example_fictitious_alloy.toml"
    path.write_text(CP_LATENT_WITHOUT_RELEASE, encoding="utf-8")
    report = check_materials(user, bib, public_layer=False, public_dir=materials)
    assert (report.errors, report.warnings) == ([], [])

    # Neither layer says it: one warning for the merged alloy.
    public_path = materials / "example_fictitious_alloy.toml"
    public_path.write_text(CP_LATENT_WITHOUT_RELEASE, encoding="utf-8")
    report = check_materials(user, bib, public_layer=False, public_dir=materials)
    assert report.ok, report.errors
    assert len(report.warnings) == 1, report.warnings

    # Also when only some entries of the merged alloy come from the user layer.
    solidus = CP_LATENT_WITHOUT_RELEASE.replace("liquidus_temperature_k", "solidus_temperature_k")
    path.write_text(solidus, encoding="utf-8")
    report = check_materials(user, bib, public_layer=False, public_dir=materials)
    assert report.ok, report.errors
    assert len(report.warnings) == 1, report.warnings
    assert "neither melting_temperature_k nor a solid_fraction table" in report.warnings[0]

    # A public alloy the user layer does not touch is not the user's to complete.
    path.unlink()
    assert check_materials(user, bib, public_layer=False, public_dir=materials).warnings == []
