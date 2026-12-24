"""Tests for mrfoundry.core.profile (ADR 0017): models, loader, content hash and resolver.

The profiles under ``tests/fixtures/profiles/`` and every profile written here are fictitious:
no such foundry, product, document or person exists and every number is made up to exercise
the format. None of it may be copied into ``data/`` or into a real profile.
"""

import math
import os
import re
import shutil
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from mrfoundry.core.bibtex import (
    BIBTEX_READ_ERRORS,
    bibtex_problem_error,
    bibtex_read_error,
    bibtex_without_comments,
    load_bibtex,
    load_bibtex_keys,
    parse_bibtex,
)
from mrfoundry.core.constants import BIBTEX_KEY_PATTERN, Confidence, Constant
from mrfoundry.core.materials import AlloyFamily, MaterialKind, Origin
from mrfoundry.core.profile import (
    APPLIES_TO_KEYS,
    AppliesTo,
    GradedTable,
    Manifest,
    MoldRecord,
    Parameter,
    PourRecord,
    PourTimeMethodRecord,
    Preset,
    Profile,
    ProfileFile,
    ProfileLoadError,
    ProfileQuery,
    ProfileResolutionError,
    ProfileResolver,
    ProfileTable,
    ProjectOverride,
    ResolutionLayer,
    Resolved,
    applies_to_conflicts,
    canonical_bibtex,
    canonical_file_hash,
    canonical_json,
    choke_element,
    load_manifest,
    load_profile,
    profile_content_hash,
    profile_data_files,
    profile_source_key,
    read_profile_refs,
    unexpected_profile_paths,
)
from mrfoundry.core.validity import WarningCode

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
PROFILE_A = FIXTURES / "fictitious_foundry_a"
PROFILE_B = FIXTURES / "fictitious_foundry_b"
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"
IN_SECTION_NOT_LOADED = (
    "is in a profile section but is not loaded "
    "(a data file there is named <name>.toml, with the suffix in lowercase)"
)

STEEL_A = "fictitious_steel_a"
CALIBRATED = "a_loss_coefficient_steel_green_sand_filtered"
METHOD_A = "a_sqrt_mass_stopper_to_riser"
CHART_A = "a_chart_stopper_to_riser"


def load(directory: Path) -> Profile:
    return load_profile(directory, public_materials_dir=PUBLIC_MATERIALS)


@pytest.fixture(scope="module")
def profile_a() -> Profile:
    return load(PROFILE_A)


@pytest.fixture(scope="module")
def profile_b() -> Profile:
    return load(PROFILE_B)


def copy_profile(source: Path, target: Path, *, draft: bool = True) -> Path:
    """A writable copy of a fixture profile, as a draft unless ``draft`` is false."""
    shutil.copytree(source, target)
    if draft:
        manifest = target / "profile.toml"
        text = manifest.read_text(encoding="utf-8").replace(
            'status = "released"', 'status = "draft"'
        )
        manifest.write_text(text, encoding="utf-8")
    return target


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def no_head_method(entry_key: str) -> str:
    """The warning of a mu that does not state its effective-head method (#1696)."""
    return (
        f"loss_coefficient ({entry_key}) states no effective_head_method, so it was not checked "
        "that the effective head of the query comes from the method mu was calibrated with"
    )


def steel_query(**inputs: float) -> ProfileQuery:
    """The query of a filtered unpressurized pour of steel A into green sand, timed with
    profile A's sqrt_mass method."""
    return ProfileQuery(
        alloy_id=STEEL_A,
        system="unpressurized",
        filter="required",
        mold_type="a_green_sand",
        pour_time_definition=METHOD_A,
        inputs=inputs,
    )


# ---------------------------------------------------------------------------
# Fixtures and loading
# ---------------------------------------------------------------------------


def test_fixture_profiles_load(profile_a: Profile, profile_b: Profile) -> None:
    assert (profile_a.id, profile_a.revision, profile_a.is_draft) == (
        "fictitious_foundry_a",
        2,
        False,
    )
    assert profile_a.manifest.content_hash == profile_a.content_hash
    assert {record.kind for record in profile_a.records} == {
        "ladle",
        "basin",
        "mold",
        "pour_time_method",
        "pour",
        "sleeve",
        "filter",
        "chill",
    }
    assert profile_a.alloy_family(STEEL_A) is AlloyFamily.CAST_STEEL
    assert profile_a.mold_class("a_green_sand") == "sand"
    assert profile_a.materials["fictitious_sleeve_a"].material.kind is MaterialKind.MOLD
    assert profile_a.bibtex_keys == {"Fixture2026a"}
    assert profile_a.paths[CALIBRATED].name == "loss_coefficient.toml"
    assert profile_b.is_draft
    assert profile_b.manifest.content_hash is None


def test_fixture_values_are_marked_fictitious(profile_a: Profile, profile_b: Profile) -> None:
    for profile in (profile_a, profile_b):
        assert "test fixture" in profile.manifest.name
        for entry in profile.entries:
            assert "FICTITIOUS" in entry.description, entry.entry_key


def test_released_profile_with_changed_content_fails_to_load(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=False)
    edit(profile / "process" / "pouring_temperature.toml", "1888.0", "1887.0")
    with pytest.raises(ProfileLoadError, match="does not match its content_hash"):
        load(profile)
    edit(profile / "profile.toml", 'status = "released"', 'status = "draft"')
    assert load(profile).is_draft


def test_content_hash_ignores_formatting_status_and_changelog(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    before = profile_content_hash(profile)
    assert before == load(PROFILE_A).content_hash
    temperature = profile / "process" / "pouring_temperature.toml"
    edit(temperature, "value = 1888.0", "value   =   1.888e3   # reformatted")
    edit(temperature, 'unit = "K"\n', "")
    edit(temperature, "[[parameters]]\n", '[[parameters]]\nunit = "K"\n')
    edit(profile / "profile.toml", 'summary = "FICTITIOUS first', 'summary = "FICTITIOUS 1st')
    manifest = profile / "profile.toml"
    stale = manifest.read_text(encoding="utf-8").splitlines(keepends=True)
    manifest.write_text(
        "".join(
            f'content_hash = "{"0" * 64}"\n' if line.startswith("content_hash") else line
            for line in stale
        ),
        encoding="utf-8",
    )
    assert profile_content_hash(profile) == before
    edit(temperature, "1.888e3", "1887.0")
    assert profile_content_hash(profile) != before


def test_content_hash_covers_refs_and_materials(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    before = profile_content_hash(profile)
    edit(profile / "refs.bib", "Catalog A}", "Catalog A, second printing}")
    after_refs = profile_content_hash(profile)
    assert after_refs != before
    edit(profile / "materials" / "fictitious_steel_a.toml", "1777.0", "1778.0")
    assert profile_content_hash(profile) != after_refs


def test_content_hash_covers_a_melting_temperature(tmp_path: Path) -> None:
    """The hash covers the optional ``melting_temperature_k`` and its value (issue #2177).

    Profiles without it keep their hash: the released fixture still loads
    (``test_fixture_profiles_load``) with the ``content_hash`` stored before the property existed.
    """
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    alloy = profile / "materials" / "fictitious_isothermal_alloy.toml"
    text = """
id = "fictitious_isothermal_alloy"
kind = "alloy"
family = "other"
description = "FICTITIOUS alloy that freezes at one temperature, test fixture."
thermal_model = "cp_latent"

[[properties]]
property = "melting_temperature_k"
value = 1000.0
unit = "K"
description = "FICTITIOUS."
confidence = "low"
origin = "default"
reason = "fictitious"
source = { bibtex_key = "Fixture2026a", page = "1" }
valid_range = { min = 900.0, max = 1100.0, unit = "K" }
"""
    without = profile_content_hash(profile)
    alloy.write_text(text, encoding="utf-8")
    with_property = profile_content_hash(profile)
    assert with_property != without
    melting = load(profile).materials["fictitious_isothermal_alloy"].scalar("melting_temperature_k")
    assert melting.value == 1000.0
    edit(alloy, "value = 1000.0", "value = 1001.0")
    assert profile_content_hash(profile) not in (without, with_property)


def test_content_hash_ignores_number_notation_and_bib_layout(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=False)
    before = profile_content_hash(profile)
    riser = profile / "process" / "riser_practice.toml"
    edit(
        riser,
        "mass_range_kg = { min = 0.0, max = 100.0 }",
        "mass_range_kg = { min = 0, max = 1e2 }",
    )
    edit(riser, "min = 100.0, max = inf", "min = 100, max = inf")
    refs = profile / "refs.bib"
    edit(refs, "@manual{Fixture2026a,\n  title", "@manual{Fixture2026a,\n\ttitle")
    edit(refs, "  year = {2026},\n}\n", "      year   =   {2026},\n} % after the entry\n% end\n")
    edit(refs, "% FICTITIOUS references", "  % FICTITIOUS, reworded: references")
    assert profile_content_hash(profile) == before
    assert not load(profile).is_draft
    edit(refs, "Catalog A}", "Catalog  B}")
    assert profile_content_hash(profile) != before


def test_content_hash_covers_percent_lines_inside_a_refs_bib_entry(tmp_path: Path) -> None:
    """Inside an entry a ``%`` line is text that BibTeX reads, so it is hashed (#710)."""
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=False)
    before = profile_content_hash(profile)
    edit(profile / "refs.bib", "  year = {2026},", "  % inside the entry\n  year = {2026},")
    assert profile_content_hash(profile) != before
    with pytest.raises(ProfileLoadError, match="does not match its content_hash"):
        load(profile)


def test_canonical_bibtex_changes_whenever_the_parser_reads_a_change() -> None:
    """Only the ``%`` comments outside entries are left out, as the parser skips them (#710)."""
    two_keys = "@misc{A,\n title = {t},\n%}\n@misc{B, title={u}}\n}\n"
    one_key = two_keys.replace("%}", "%")
    assert parse_bibtex(two_keys).keys == {"A", "B"}
    assert parse_bibtex(one_key).keys == {"A"}
    assert canonical_bibtex(two_keys) != canonical_bibtex(one_key)
    field = "@misc{A,\n title = {1 2\n% 3\n},\n}\n"
    assert canonical_bibtex(field) != canonical_bibtex(field.replace("% 3", "% 4"))
    assert canonical_bibtex(field) == "@misc{A, title = {1 2 % 3 }, }"
    # Comments outside entries, whole lines or after an entry, are left out.
    commented = "% head\n@misc{A, t={x}} % tail\n  % line\n@misc{B, t={y}}\n% end"
    assert canonical_bibtex(commented) == "@misc{A, t={x}} @misc{B, t={y}}"
    # Right after "@misc" a comment keeps its "%": the "{" on the next line starts no entry.
    hidden = "@misc % c\n{A, t={x}}\n"
    assert parse_bibtex(hidden).keys == frozenset()
    assert parse_bibtex("@misc\n{A, t={x}}\n").keys == {"A"}
    assert canonical_bibtex(hidden) == "@misc % {A, t={x}}"


@pytest.mark.parametrize(
    "text",
    [
        "% head\n@misc{A, t={x}} % tail\n@misc{B, t={y}}\n% end",
        "@misc{A,\n title = {t},\n%}\n@misc{B, title={u}}\n}\n",
        "@misc % c\n{A, t={x}}\n@book{B,}",
        "@misc%c\n  % d\n{A,}\n@book(B, t = {)})",
        "% only a comment",
        "@comment{% kept} % dropped\n@misc{A, t = {%}}\n@misc{Unclosed,\n% kept\n",
    ],
)
def test_bibtex_without_comments_reads_as_the_text(text: str) -> None:
    stripped = bibtex_without_comments(text)
    assert parse_bibtex(stripped) == parse_bibtex(text)
    assert stripped.count("\n") == text.count("\n")
    assert bibtex_without_comments(stripped) == stripped


def test_canonical_json_and_file_hash(tmp_path: Path) -> None:
    import datetime

    assert canonical_json({"b": 1, "a": [datetime.date(2026, 1, 2), 0.5]}) == (
        '{"a":["2026-01-02",0.5],"b":1}'
    )
    assert (
        canonical_json([100, 100.0, 1e2, -0.0, 0.25, math.inf]) == "[100,100,100,0,0.25,Infinity]"
    )
    assert canonical_bibtex("% c\n@book{K,\n  title = {A  B},\n}\n") == "@book{K, title = {A B}, }"
    first = tmp_path / "first.toml"
    second = tmp_path / "second.toml"
    first.write_text('a = 1.0\nb = "x"\n', encoding="utf-8")
    second.write_text('# comment\nb = "x"\na = 1e0\n', encoding="utf-8")
    assert canonical_file_hash(first) == canonical_file_hash(second)
    assert re.fullmatch(r"[0-9a-f]{64}", canonical_file_hash(first))


def test_source_key_is_a_valid_bibtex_key(profile_a: Profile) -> None:
    key = profile_a.source_key(CALIBRATED)
    assert key == f"profile:fictitious_foundry_a@r2#{CALIBRATED}"
    assert key == profile_source_key("fictitious_foundry_a", 2, CALIBRATED)
    assert re.fullmatch(BIBTEX_KEY_PATTERN, key)


@pytest.mark.parametrize(
    ("relative", "message"),
    [
        ("stray.toml", "not in a profile section"),
        ("catalogs/extra.toml", "not in a profile section"),
        ("process/sub/extra.toml", "not in a profile section"),
        ("process/EXTRA.TOML", "is in a profile section but is not loaded"),
        ("process/extra.Toml", "is in a profile section but is not loaded"),
        ("process/.toml", "is in a profile section but is not loaded"),
        (".toml", "not in a profile section"),
        ("catalogs/sleeves/.TOML", "is in a profile section but is not loaded"),
    ],
)
def test_files_that_would_not_load_are_errors(tmp_path: Path, relative: str, message: str) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    path = profile / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# fictitious\n", encoding="utf-8")
    with pytest.raises(ProfileLoadError, match=message):
        load(profile)


def test_a_section_file_named_only_toml_is_reported_not_skipped(tmp_path: Path) -> None:
    """``Path(".toml").suffix`` is empty, yet the name ends in ``.toml`` (#710)."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    bare = profile / "process" / ".toml"
    shutil.copy(profile / "process" / "loss_coefficient.toml", bare)
    assert bare not in [path for _, path in profile_data_files(profile)]
    assert unexpected_profile_paths(profile) == (bare,)


def link_directory(folder: Path, target: Path) -> None:
    """Move ``folder`` to ``target`` and put a symbolic link in its place; skip if not possible."""
    target.parent.mkdir(parents=True, exist_ok=True)
    folder.rename(target)
    make_link(folder, target)


def make_link(link: Path, target: Path) -> None:
    """Make ``link`` point to the directory ``target``; skip the test where links are refused.

    Windows allows them only with a privilege or in developer mode.
    """
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"symbolic links cannot be created: {error}")


# Files in the sections of profile A that are not loaded, in the order they are reported.
MISPLACED = (
    "catalogs/extra.toml",
    "catalogs/sleeves/EXTRA.TOML",
    "catalogs/sleeves/sub/more.toml",
    "process/.toml",
    "process/EXTRA.TOML",
    "process/sub/more.toml",
)


def add_misplaced(profile: Path) -> tuple[Path, ...]:
    """Write the files of :data:`MISPLACED` to ``profile`` and return their paths."""
    paths = tuple(profile / relative for relative in MISPLACED)
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# fictitious\n", encoding="utf-8")
    return paths


@pytest.mark.parametrize(
    "linked",
    [
        ("process",),
        ("catalogs",),
        ("catalogs/sleeves",),
        ("catalogs/sleeves", "catalogs"),  # a linked section in a linked catalogs/
        ("process", "catalogs/sleeves", "catalogs"),
    ],
    ids="+".join,
)
@pytest.mark.parametrize("inside", [False, True], ids=["outside", "inside"])
def test_misplaced_files_in_a_linked_section_are_reported_as_in_a_directory(
    tmp_path: Path, linked: tuple[str, ...], inside: bool
) -> None:
    """Loading follows a linked section, so the search for misplaced files does too (#2220).

    The target is outside the profile, or in its ``materials/``, which is not searched.
    """
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    misplaced = add_misplaced(profile)
    assert unexpected_profile_paths(profile) == misplaced  # with real directories
    targets = profile / "materials" / "store" if inside else tmp_path / "elsewhere"
    for number, section in enumerate(linked):
        link_directory(profile / section, targets / str(number))
    assert unexpected_profile_paths(profile) == misplaced
    with pytest.raises(ProfileLoadError) as info:
        load(profile)
    assert info.value.path == misplaced[0]


@pytest.mark.parametrize("section", ["process", "catalogs", "catalogs/sleeves"])
def test_a_linked_section_with_only_good_files_loads(tmp_path: Path, section: str) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=False)
    files = profile_data_files(profile)
    link_directory(profile / section, tmp_path / "elsewhere")
    assert unexpected_profile_paths(profile) == ()
    assert profile_data_files(profile) == files
    assert load(profile).manifest.status == "released"  # the content hash still matches


def test_a_link_cycle_in_a_linked_section_ends(tmp_path: Path) -> None:
    """A link below a linked section is not followed, so the search ends (#2220)."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    link_directory(profile / "process", tmp_path / "elsewhere")
    make_link(tmp_path / "elsewhere" / "itself", tmp_path / "elsewhere")
    make_link(tmp_path / "elsewhere" / "profile", profile)
    assert unexpected_profile_paths(profile) == ()
    extra = profile / "process" / "EXTRA.TOML"
    extra.write_text("# fictitious\n", encoding="utf-8")
    assert unexpected_profile_paths(profile) == (extra,)


def test_a_section_linked_to_the_profile_itself_is_searched_once(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    make_link(profile / "protected", profile)
    found = unexpected_profile_paths(profile)
    # Every file below a subdirectory of the profile, once, through the link; the files directly
    # in the profile are files of the section then.
    assert found == tuple(
        sorted(
            profile / "protected" / path.relative_to(PROFILE_B)
            for path in PROFILE_B.rglob("*.toml")
            if path.parent != PROFILE_B
        )
    )


@pytest.mark.parametrize("target", ["measurements", "no_such_directory"])
def test_a_section_link_that_loops_or_dangles_has_no_files(tmp_path: Path, target: str) -> None:
    """Such a link is no directory for the search and for the loading alike."""
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    make_link(profile / "measurements", profile / target)
    assert unexpected_profile_paths(profile) == ()
    assert "measurements" not in [section for section, _ in profile_data_files(profile)]


def _load_in_thread(profile: Path) -> list[str]:
    """The error of loading ``profile`` (none: loaded), failing if the load hangs."""
    errors: list[str] = []

    def load_and_record() -> None:
        try:
            load(profile)
        except ProfileLoadError as error:
            errors.append(str(error))

    worker = threading.Thread(target=load_and_record, daemon=True)
    worker.start()
    worker.join(timeout=60)
    assert not worker.is_alive(), "load_profile hangs on a named pipe"
    return errors


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
@pytest.mark.parametrize(
    ("relative", "message"),
    [
        ("process/extra.toml", "not a regular file"),
        ("profile.toml", "not a regular file"),
        ("materials/extra.toml", "not a regular file"),
        ("stray.toml", "looks like profile data but is not in a profile section"),
        ("process/EXTRA.TOML", IN_SECTION_NOT_LOADED),
    ],
)
def test_a_named_pipe_toml_file_fails_to_load_and_is_not_opened(
    tmp_path: Path, relative: str, message: str
) -> None:
    """Opening a named pipe would wait for a writer forever, so it is not opened (#710)."""
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    pipe = profile / relative
    pipe.unlink(missing_ok=True)
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(pipe)
    assert _load_in_thread(profile) == [f"{pipe}: {message}"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
def test_content_hash_does_not_open_a_named_pipe(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    pipe = profile / "process" / "extra.toml"
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(pipe)
    errors: list[str] = []

    def hash_and_record() -> None:
        try:
            profile_content_hash(profile)
        except ProfileLoadError as error:
            errors.append(str(error))

    worker = threading.Thread(target=hash_and_record, daemon=True)
    worker.start()
    worker.join(timeout=60)
    assert not worker.is_alive(), "profile_content_hash hangs on a named pipe"
    assert errors == [f"{pipe}: not a regular file"]


def test_non_toml_files_are_ignored(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    (profile / "README.md").write_text("notes\n", encoding="utf-8")
    assert load(profile).id == "fictitious_foundry_b"


def test_entries_must_be_in_their_section(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    (profile / "measurements").mkdir()
    shutil.copy(profile / "process" / "equipment.toml", profile / "measurements" / "x.toml")
    with pytest.raises(ProfileLoadError, match="of kind 'ladle' does not belong in measurements/"):
        load(profile)
    (profile / "measurements" / "x.toml").unlink()
    (profile / "catalogs" / "filters").mkdir(parents=True)
    shutil.copy(
        profile / "process" / "riser_practice.toml", profile / "catalogs" / "filters" / "x.toml"
    )
    with pytest.raises(ProfileLoadError, match=re.escape("[[parameters]] does not belong")):
        load(profile)


def test_entry_ids_must_be_unique(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    edit(profile / "process" / "riser_practice.toml", '"b_riser_margin"', '"b_ladle_1"')
    with pytest.raises(ProfileLoadError, match="entry id 'b_ladle_1' is already used"):
        load(profile)


def test_profile_materials_must_load(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    edit(
        profile / "materials" / "fictitious_steel_b.toml",
        'kind = "alloy"',
        'kind = "alloy"\nbogus = 1',
    )
    with pytest.raises(ProfileLoadError, match="bogus"):
        load(profile)


def test_missing_profile_or_manifest(tmp_path: Path) -> None:
    with pytest.raises(ProfileLoadError, match="does not exist"):
        load(tmp_path / "missing")
    with pytest.raises(ProfileLoadError, match="cannot read file"):
        load(tmp_path)


def test_a_file_in_place_of_the_profile_directory(tmp_path: Path) -> None:
    file = tmp_path / "part.mrcast"
    file.write_bytes(b"a file")
    expected = f"{file}: profile path is not a directory"
    with pytest.raises(ProfileLoadError) as manifest_error:
        load_manifest(file)
    assert str(manifest_error.value) == expected
    with pytest.raises(ProfileLoadError) as profile_error:
        load(file)
    assert str(profile_error.value) == expected


# Not valid UTF-8: a UTF-16 byte order mark in front of an entry.
NOT_UTF8_BIB = b"\xff\xfe@misc{x,}"

# A dangling symbolic link cannot be read either; symbolic links may need privileges on Windows.
DANGLING_SYMLINK = pytest.param(
    "dangling_symlink",
    marks=pytest.mark.skipif(sys.platform == "win32", reason="symbolic links on Windows"),
)


def make_unreadable(refs: Path, kind: str) -> None:
    """Put bytes that are not UTF-8, a directory or a dangling symbolic link at ``refs``."""
    refs.unlink(missing_ok=True)
    if kind == "not_utf8":
        refs.write_bytes(NOT_UTF8_BIB)
    elif kind == "directory":
        refs.mkdir()
    else:
        refs.symlink_to(refs.parent / "no_such_file.bib")


def checker_line(refs: Path) -> str:
    """The line the checkers report for an unreadable ``refs`` (``bibtex_read_error``)."""
    try:
        load_bibtex_keys(refs)
    except BIBTEX_READ_ERRORS as error:
        return bibtex_read_error(refs, error)
    pytest.fail(f"{refs} is readable")


@pytest.mark.parametrize("kind", ["not_utf8", "directory", DANGLING_SYMLINK])
@pytest.mark.parametrize("draft", [True, False])
def test_load_reports_an_unreadable_refs_bib_like_the_checkers(
    tmp_path: Path, kind: str, draft: bool
) -> None:
    """Not the raw UnicodeDecodeError, and a directory is not silently taken for no refs.bib.

    A released profile reports the unreadable refs.bib, not a content hash mismatch.
    """
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=draft)
    refs = profile / "refs.bib"
    make_unreadable(refs, kind)
    with pytest.raises(ProfileLoadError) as raised:
        load(profile)
    assert raised.value.path == refs
    assert str(raised.value) == checker_line(refs)


@pytest.mark.parametrize("kind", ["not_utf8", "directory", DANGLING_SYMLINK])
def test_content_hash_reports_an_unreadable_refs_bib_like_the_checkers(
    tmp_path: Path, kind: str
) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    make_unreadable(refs, kind)
    with pytest.raises(ProfileLoadError) as raised:
        profile_content_hash(profile)
    assert raised.value.path == refs
    assert str(raised.value) == checker_line(refs)


@pytest.mark.parametrize("draft", [True, False])
def test_a_refs_bib_that_cannot_be_opened_fails_to_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, draft: bool
) -> None:
    """Permission denied is reported like the other read errors, not as a raw OSError."""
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
    for entry_point in (load, profile_content_hash):
        with pytest.raises(ProfileLoadError) as raised:
            entry_point(profile)
        assert raised.value.path == refs
        assert str(raised.value) == bibtex_read_error(refs, denied)


@pytest.mark.parametrize("draft", [True, False])
def test_an_unclosed_entry_in_refs_bib_is_reported_like_the_checkers(
    tmp_path: Path, draft: bool
) -> None:
    """Issue #570: an entry that is never closed would hide every key after it.

    It is raised like an unreadable refs.bib, by every reader of refs.bib, with the line the
    checkers report (``bibtex_problem_error``).
    """
    profile = copy_profile(PROFILE_A, tmp_path / "a", draft=draft)
    refs = profile / "refs.bib"
    edit(
        refs,
        "@manual{Fixture2026a,",
        "@manual{Unclosed2026,\n  title = {x},\n\n@manual{Fixture2026a,",
    )
    (problem,) = load_bibtex(refs).problems
    assert problem.key == "Unclosed2026"
    for entry_point in (load, profile_content_hash, read_profile_refs):
        with pytest.raises(ProfileLoadError) as raised:
            entry_point(profile)
        assert raised.value.path == refs
        assert str(raised.value) == bibtex_problem_error(refs, problem)


@pytest.mark.parametrize("kind", ["directory", DANGLING_SYMLINK])
def test_content_hash_can_leave_out_a_refs_bib_that_is_not_a_regular_file(
    tmp_path: Path, kind: str
) -> None:
    """What the checker compares a released hash with: as if there were no refs.bib."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    refs.unlink()
    without_refs = profile_content_hash(profile)
    make_unreadable(refs, kind)
    assert profile_content_hash(profile, omit_refs_not_a_regular_file=True) == without_refs


def test_content_hash_cannot_leave_out_a_refs_bib_that_is_not_utf8(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    make_unreadable(refs, "not_utf8")
    with pytest.raises(ProfileLoadError) as raised:
        profile_content_hash(profile, omit_refs_not_a_regular_file=True)
    assert str(raised.value) == checker_line(refs)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
def test_a_named_pipe_refs_bib_fails_to_load_and_is_not_opened(tmp_path: Path) -> None:
    """Opening a named pipe would wait for a writer forever, so it is not opened."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    refs.unlink()
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(refs)
    errors: list[BaseException] = []

    def load_and_record() -> None:
        try:
            load(profile)
        except ProfileLoadError as error:
            errors.append(error)

    worker = threading.Thread(target=load_and_record, daemon=True)
    worker.start()
    worker.join(timeout=60)
    assert not worker.is_alive(), "load_profile hangs on a named pipe refs.bib"
    assert [str(error) for error in errors] == [
        f"{refs}: cannot read BibTeX file: not a regular file"
    ]


def test_read_profile_refs(tmp_path: Path) -> None:
    """The text of a readable refs.bib, or None when the profile has none."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    refs = profile / "refs.bib"
    assert read_profile_refs(profile) == refs.read_text(encoding="utf-8")
    refs.unlink()
    assert read_profile_refs(profile) is None
    assert load(profile).bibtex_keys == frozenset()


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

PRACTICE = {
    "description": "FICTITIOUS.",
    "confidence": "medium",
    "origin": "foundry_practice",
    "author": "FX",
    "date": "2026-12-01",
    "reason": "FICTITIOUS.",
}


def parameter(**changes: object) -> dict[str, object]:
    data: dict[str, object] = {
        "id": "loss_coefficient",
        "value": 0.5,
        "unit": "1",
        "valid_range": {"min": 0.0, "max": 1.0, "unit": "1"},
        **PRACTICE,
    }
    data.update(changes)
    return {key: value for key, value in data.items() if value is not None}


CALIBRATION = {
    "origin": "foundry_calibration",
    "method": "choke_inverse_mean",
    "dataset": {"file": "measurements/x.toml", "hash": "a" * 64},
    "sample_count": 3,
    "spread": {"std": 0.1, "min": 0.4, "max": 0.6},
    "input_domain": {"mass_kg": {"min": 1.0, "max": 2.0}},
    "pour_time_definition": "fictitious_method",
    "reason": None,
}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"value": 2.0}, "outside its own valid_range"),
        ({"value": True}, "must be a number"),
        ({"value": "0.5"}, "must be a number"),
        ({"value": math.nan}, "finite"),
        ({"unit": "mm"}, "not an SI unit"),
        ({"valid_range": {"min": 0.0, "max": 1.0, "unit": "m"}}, "differs from unit"),
        ({"origin": "lab_measurement"}, "describes material properties"),
        ({"origin": "calphad"}, "describes material properties"),
        ({"reason": None}, "needs 'reason'"),
        ({"confidence": "high"}, "above the ceiling 'medium'"),
        ({"date": "01.12.2026"}, "not an ISO 8601 calendar date"),
        ({"description": " "}, "must not be blank"),
        ({"applies_to": {"thickness_range_m": {"min": 0.0, "max": 1.0}}}, "is reserved"),
        ({"applies_to": {"line": "a"}}, "unknown applies_to key(s) line"),
        ({"applies_to": {"filter": "maybe"}}, "filter"),
        ({"applies_to": {"mass_range_kg": {"min": 5.0, "max": 5.0}}}, "must be above min"),
        ({"applies_to": {"mass_range_kg": {"min": -1.0, "max": 5.0}}}, "must not be negative"),
        (
            {"unit": "s/kg^0.5", "valid_range": {"min": 0.0, "max": 1.0, "unit": "s/kg^0.5"}},
            "needs mass_basis",
        ),
        ({"mass_basis": "casting"}, "mass_basis is accepted only"),
        ({"effective_head_method": "drawing"}, "effective_head_method"),
        (
            {"id": "riser_modulus_margin", "effective_head_method": "two_heights"},
            "effective_head_method is accepted only for the loss coefficient mu",
        ),
        ({"sample_count": 3}, "accepted only with origin 'foundry_calibration'"),
        ({"input_domain": {}}, "at least one input"),
        ({"input_domain": {"length_m": {"min": 0.0, "max": 1.0}}}, "unknown input_domain"),
        ({"input_domain": {"mass_kg": {"min": 0.0, "max": 1.0, "unit": "m"}}}, "is in 'kg'"),
        ({**CALIBRATION, "dataset": None}, "needs 'dataset'"),
        ({**CALIBRATION, "pour_time_definition": None}, "needs 'pour_time_definition'"),
        ({**CALIBRATION, "input_domain": None}, "needs 'input_domain'"),
        ({**CALIBRATION, "sample_count": 1}, "greater than or equal to 2"),
        ({**CALIBRATION, "sample_count": 2.0}, "sample_count"),
        ({**CALIBRATION, "spread": {"std": -1.0, "min": 0.0, "max": 1.0}}, "must not be negative"),
        ({**CALIBRATION, "dataset": {"file": "x", "hash": "abc"}}, "hash"),
        (
            {**CALIBRATION, "confidence": "high"},
            "confidence 'high' is above the ceiling 'medium' for origin 'foundry_calibration'",
        ),
    ],
)
def test_invalid_parameters_are_rejected(changes: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        Parameter.model_validate(parameter(**changes))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"value": 2.0}, "value 2.0 is outside its own valid_range [0.0, 1.0]"),
        (
            {"unit": "s", "valid_range": {"min": 0.0, "max": math.inf, "unit": "s"}, "value": -1.0},
            "value -1.0 is outside its own valid_range [0.0, inf] s",
        ),
    ],
    ids=["dimensionless", "dimensional-open"],
)
def test_parameter_outside_its_own_range_message(changes: dict[str, object], message: str) -> None:
    # The range is written by ValidityRange.format_bounds, without the unit "1" (issue #509).
    with pytest.raises(ValidationError) as caught:
        Parameter.model_validate(parameter(**changes))
    assert str(caught.value.errors()[0]["ctx"]["error"]) == message


def test_valid_parameter_forms() -> None:
    calibrated = Parameter.model_validate(parameter(**CALIBRATION, confidence="medium"))
    assert calibrated.origin is Origin.FOUNDRY_CALIBRATION
    assert calibrated.input_domain is not None
    assert calibrated.input_domain["mass_kg"].unit == "kg"
    s = Parameter.model_validate(
        parameter(
            unit="s/kg^0.5",
            mass_basis="gross_poured",
            valid_range={"min": 0.0, "max": 1.0, "unit": "s/kg^0.5"},
        )
    )
    assert s.mass_basis == "gross_poured"
    anything = Parameter.model_validate(parameter(applies_to={"filter": "any"}))
    assert anything.applies_to == AppliesTo()
    assert anything.entry_key == "loss_coefficient"
    vendor = Parameter.model_validate(
        parameter(
            origin="vendor_document",
            manufacturer="Fictitious",
            document_title="Fictitious",
            date="2026-01-01",
            source={"bibtex_key": "FictitiousKey", "page": "1"},
        )
    )
    assert vendor.source_keys == ("FictitiousKey",)


OTHER_S_SPELLINGS = (
    "s*kg^-0.5",
    "s·kg^-0.5",
    "kg^-0.5*s",
    "s1/kg^0.5",
    "s^1/kg^0.5",
    "kg^-0.5/s^-1",
    "1/(s^-1*kg^0.5)",
    "s*kg^0.5/kg",
    "s2/(s*kg^0.5)",
)
"""Unit strings that are s/kg^0.5 written another way (issue #2218)."""

OTHER_UNITS_THAN_S = (
    "1",
    "s",
    "s/kg",
    "s2/kg",
    "s^1.5/kg^0.5",
    "s/kg^1.5",
    "s*kg^0.5",
    "kg^0.5/s",
    "m*s/kg^0.5",
)


def s_spelling_message(unit: str) -> str:
    return f"unit {unit!r} is 's/kg^0.5' in another spelling; write it as 's/kg^0.5'"


@pytest.mark.parametrize("mass_basis", [None, "gross_poured"])
@pytest.mark.parametrize("unit", OTHER_S_SPELLINGS)
def test_a_parameter_refuses_another_spelling_of_the_unit_of_s(
    unit: str, mass_basis: str | None
) -> None:
    with pytest.raises(ValidationError) as caught:
        Parameter.model_validate(
            parameter(
                id="my_s",
                unit=unit,
                valid_range={"min": 0.0, "max": 1.0, "unit": unit},
                mass_basis=mass_basis,
            )
        )
    (error,) = caught.value.errors()
    assert error["loc"] == ("unit",)
    assert str(error["ctx"]["error"]) == s_spelling_message(unit)


@pytest.mark.parametrize("unit", OTHER_UNITS_THAN_S)
def test_a_parameter_in_another_unit_than_s_still_loads(unit: str) -> None:
    loaded = Parameter.model_validate(
        parameter(id="my_value", unit=unit, valid_range={"min": 0.0, "max": 1.0, "unit": unit})
    )
    assert loaded.unit == unit


def test_applies_to_keys_are_the_closed_list() -> None:
    assert set(AppliesTo.model_fields) == set(APPLIES_TO_KEYS)
    full = AppliesTo.model_validate(
        {
            "alloy_id": "x",
            "alloy_family": "cast_steel",
            "mold_type": "y",
            "mold": "sand",
            "system": "pressurized",
            "filter": "none",
            "mass_range_kg": {"min": 1.0, "max": math.inf},
        }
    )
    assert full.keys == set(APPLIES_TO_KEYS)
    assert "mass_range_kg=[1.0, inf)" in full.describe()
    assert AppliesTo().describe() == "any"


@pytest.mark.parametrize(
    ("ratio", "element"),
    [
        ((1.0, 1.1, 1.2), "sprue_bottom"),
        ((1.0, 1.0, 1.0), "sprue_bottom"),
        ((1.2, 1.0, 1.0), "ingate"),
        ((1.6, 1.3, 1.0), "ingate"),
        ((1.2, 1.0, 1.1), "runner"),
    ],
)
def test_choke_element(ratio: tuple[float, float, float], element: str) -> None:
    assert choke_element(ratio) == element


def preset(**changes: object) -> dict[str, object]:
    data: dict[str, object] = {
        "id": "fictitious_preset",
        "ratio": [1.0, 1.1, 1.2],
        "system_type": "unpressurized",
        **PRACTICE,
    }
    data.update(changes)
    return data


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"system_type": "pressurized"}, "a pressurized system needs it at the ingate"),
        ({"ratio": [1.2, 1.1, 1.0]}, "the choke of ratio [1.2, 1.1, 1.0] is the ingate"),
        ({"ratio": [1.2, 1.0, 1.1]}, "is the runner"),
        ({"ratio": [1.0, 1.1]}, "ratio"),
        ({"ratio": [1.0, 0.0, 1.0]}, "must be above 0"),
        ({"applies_to": {"system": "unpressurized"}}, "states its system in system_type"),
        ({"system_type": "semi_pressurized"}, "system_type"),
        ({"origin": "foundry_calibration"}, "accepted on parameters only"),
        # An unpressurized ratio must grow downstream of the sprue bottom (issue #718).
        ({"ratio": [1.0, 1.0, 1.0]}, "an unpressurized system needs a runner and an ingate"),
        ({"ratio": [1.0, 1.0, 2.0]}, "an unpressurized system needs a runner and an ingate"),
        ({"ratio": [1.0, 2.0, 1.0]}, "an unpressurized system needs a runner and an ingate"),
    ],
)
def test_invalid_presets_are_rejected(changes: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        Preset.model_validate(preset(**changes))


def test_presets_of_every_system_type() -> None:
    assert Preset.model_validate(preset()).ratio == (1.0, 1.1, 1.2)
    assert Preset.model_validate(preset(system_type="naturally_pressurized", ratio=[1, 1, 1]))
    assert Preset.model_validate(preset(system_type="naturally_pressurized", ratio=[1, 1, 2]))
    assert Preset.model_validate(preset(system_type="pressurized", ratio=[1.6, 1.3, 1.0]))


POUR: dict[str, object] = {
    "kind": "pour",
    "id": "fictitious_pour",
    "casting_reference": "FICTITIOUS",
    "alloy_id": "fictitious_alloy",
    "casting_mass_kg": 10.0,
    "gross_poured_mass_kg": 12.0,
    "pour_time_s": 5.0,
    "pour_time_definition": "fictitious_method",
    "pouring_temperature_k": 1800.0,
    "sprue_height_m": 0.3,
    "height_above_ingate_m": 0.1,
    "casting_height_m": 0.2,
    "choke_area_m2": 0.001,
    "system": "unpressurized",
    "mold_type": "fictitious_mold",
    "description": "FICTITIOUS.",
    "confidence": "medium",
    "origin": "foundry_measurement",
    "method": "FICTITIOUS",
    "instrument": "FICTITIOUS",
    "date": "2026-01-01",
    "sample_reference": "FICTITIOUS",
    "author": "FX",
}


def record(base: dict[str, object], **changes: object) -> dict[str, object]:
    data = {**base, **changes}
    return {"records": [{key: value for key, value in data.items() if value is not None}]}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"origin": "foundry_practice", "reason": "x"}, "origin must be 'foundry_measurement'"),
        ({"author": None}, "a pour needs 'author'"),
        ({"gross_poured_mass_kg": 9.0}, "must not be below casting_mass_kg"),
        ({"casting_height_m": None}, "give either"),
        ({"h_eff_m": 0.2, "h_eff_method": "x"}, "give either"),
        ({"height_above_ingate_m": 0.3}, "must not exceed casting_height_m"),
        # The metal level below the top of the casting, H < P (issue #718): H_eff <= 0 ...
        (
            {"sprue_height_m": 0.001, "height_above_ingate_m": 0.05, "casting_height_m": 0.1},
            "is below height_above_ingate_m",
        ),
        (
            {"sprue_height_m": 0.05, "height_above_ingate_m": 0.1, "casting_height_m": 0.1},
            "is below height_above_ingate_m",
        ),
        # ... H just below P ...
        (
            {"sprue_height_m": math.nextafter(0.1, 0.0), "height_above_ingate_m": 0.1},
            "the metal level is below the top of the casting",
        ),
        # ... a positive H_eff with P^2 / (2 C) < H < P ...
        (
            {"sprue_height_m": 0.15, "height_above_ingate_m": 0.2, "casting_height_m": 0.2},
            "is below height_above_ingate_m",
        ),
        # ... and an H_eff of about 1e-17 m by cancellation near H = P^2 / (2 C).
        (
            {
                "sprue_height_m": math.nextafter(0.1, 1.0),
                "height_above_ingate_m": 0.2,
                "casting_height_m": 0.2,
            },
            "is below height_above_ingate_m",
        ),
        ({"pour_time_s": 0.0}, "must be above 0"),
        ({"bogus_m": 1.0}, "bogus_m"),
    ],
)
def test_invalid_pours_are_rejected(changes: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        ProfileFile.model_validate(record(POUR, **changes))


def test_effective_head_of_a_pour() -> None:
    # ADR 0016 section 3: H_eff = H for P = 0 and H - C/2 for P = C. Fictitious heights.
    pour = PourRecord.model_validate(POUR)
    assert pour.effective_head_m == pytest.approx(0.3 - 0.1**2 / (2 * 0.2))
    top = PourRecord.model_validate({**POUR, "height_above_ingate_m": 0.0})
    assert top.effective_head_m == 0.3
    bottom = PourRecord.model_validate({**POUR, "height_above_ingate_m": 0.2})
    assert bottom.effective_head_m == pytest.approx(0.3 - 0.2 / 2)


def test_a_pour_with_the_metal_level_at_the_casting_top_is_valid() -> None:
    # H = P = C: the metal level just reaches the top of the casting; H_eff = H - C / 2.
    pour = PourRecord.model_validate(
        {**POUR, "sprue_height_m": 0.2, "height_above_ingate_m": 0.2, "casting_height_m": 0.2}
    )
    assert pour.effective_head_m == pytest.approx(0.1)


def test_pour_with_effective_head() -> None:
    parsed = ProfileFile.model_validate(
        record(
            POUR,
            sprue_height_m=None,
            height_above_ingate_m=None,
            casting_height_m=None,
            h_eff_m=0.2,
            h_eff_method="FICTITIOUS",
        )
    )
    pour = parsed.records[0]
    assert isinstance(pour, PourRecord)
    assert pour.h_eff_m == 0.2
    with pytest.raises(ValueError, match="go together"):
        ProfileFile.model_validate(
            record(
                POUR,
                sprue_height_m=None,
                height_above_ingate_m=None,
                casting_height_m=None,
                h_eff_m=0.2,
            )
        )


@pytest.mark.parametrize(
    ("text", "method"),
    [
        ("two_heights", "two_heights"),
        ("fill_profile", "fill_profile"),
        ("other", "other"),
        # Free text, as every pour written before the closed list has it.
        ("FICTITIOUS: read from the drawing", "other"),
        ("H - P^2 / (2 C)", "other"),
    ],
)
def test_the_effective_head_method_of_a_pour(text: str, method: str) -> None:
    heights = ("sprue_height_m", "height_above_ingate_m", "casting_height_m")
    given = {key: value for key, value in POUR.items() if key not in heights}
    pour = PourRecord.model_validate({**given, "h_eff_m": 0.2, "h_eff_method": text})
    assert pour.h_eff_method == text
    assert pour.effective_head_method == method


def test_a_pour_with_heights_uses_the_two_heights_method() -> None:
    assert PourRecord.model_validate(POUR).effective_head_method == "two_heights"


RECORD_BASE = {"description": "FICTITIOUS.", "confidence": "medium", **PRACTICE}
METHOD = {
    "kind": "pour_time_method",
    "id": "fictitious_method",
    "method": "sqrt_mass",
    "start_event": "start",
    "stop_event": "stop",
    "mass_basis": "casting",
    **RECORD_BASE,
}
SLEEVE = {
    "kind": "sleeve",
    "id": "fictitious_sleeve",
    "manufacturer": "Fictitious",
    "product": "FICTITIOUS",
    "sleeve_type": "insulating",
    "inner_diameter_m": 0.1,
    "height_m": 0.1,
    "wall_thickness_m": 0.01,
    "material_id": "fictitious_sleeve_material",
    **RECORD_BASE,
}
FILTER = {
    "kind": "filter",
    "id": "fictitious_filter",
    "manufacturer": "Fictitious",
    "product": "FICTITIOUS",
    "grade": "FICTITIOUS",
    "shape": "round",
    "diameter_m": 0.05,
    "thickness_m": 0.02,
    **RECORD_BASE,
}
CHILL = {
    "kind": "chill",
    "id": "fictitious_chill",
    "material_id": "fictitious_chill_material",
    "shape": "cylinder",
    "diameter_m": 0.05,
    "length_m": 0.1,
    "manufacturer": "Fictitious",
    **RECORD_BASE,
}
MOLD = {
    "kind": "mold",
    "id": "fictitious_mold",
    "mold_class": "sand",
    "material_id": "fictitious_sand",
    **RECORD_BASE,
}


@pytest.mark.parametrize(
    ("base", "changes", "message"),
    [
        (METHOD, {"mass_basis": None}, "method 'sqrt_mass' needs mass_basis"),
        (METHOD, {"method": "chart"}, "table is required for, and only for, method 'chart'"),
        (METHOD, {"table": "x"}, "table is required for, and only for"),
        (METHOD, {"method": "guess"}, "method"),
        (METHOD, {"start_event": ""}, "must not be blank"),
        (SLEEVE, {"manufacturer": None}, "manufacturer"),
        (SLEEVE, {"sleeve_type": "magic"}, "sleeve_type"),
        (SLEEVE, {"wall_thickness_m": -0.01}, "must be above 0"),
        (FILTER, {"diameter_m": None}, "a round filter has diameter_m"),
        (FILTER, {"shape": "rectangular"}, "a rectangular filter has length_m and width_m"),
        (FILTER, {"length_m": 0.1}, "a round filter has diameter_m, not length_m"),
        (CHILL, {"width_m": 0.1}, "a cylinder chill has diameter_m and length_m"),
        (CHILL, {"shape": "block"}, "a block chill has"),
        (CHILL, {"made_in_house": True}, "give either manufacturer or made_in_house"),
        (CHILL, {"manufacturer": None}, "give either manufacturer or made_in_house"),
        (CHILL, {"manufacturer": None, "made_in_house": 1}, "made_in_house"),
        (MOLD, {"mold_class": "metal"}, "mold_class"),
        (MOLD, {"flask_heights_m": [0.2, 0.0]}, "must be above 0"),
        (MOLD, {"kind": "furnace"}, "furnace"),
        (MOLD, {"origin": "foundry_calibration"}, "accepted on parameters only"),
        (
            MOLD,
            {"origin": "vendor_document", "confidence": "medium", "manufacturer": "x"},
            "needs 'document_title'",
        ),
    ],
)
def test_invalid_records_are_rejected(
    base: dict[str, object], changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        ProfileFile.model_validate(record(base, **changes))


def test_valid_records() -> None:
    parsed = ProfileFile.model_validate(
        {
            "records": [
                METHOD,
                SLEEVE,
                FILTER,
                CHILL,
                {**MOLD, "flask_heights_m": [0.2, 0.3]},
                {**METHOD, "id": "chart", "method": "chart", "table": "t"},
                {**METHOD, "id": "manual", "method": "manual", "mass_basis": None},
                {**METHOD, "id": "handbook", "method": "handbook_fictitious", "mass_basis": None},
            ]
        }
    )
    assert [type(item).__name__ for item in parsed.records][:5] == [
        "PourTimeMethodRecord",
        "SleeveRecord",
        "FilterRecord",
        "ChillRecord",
        "MoldRecord",
    ]
    mold = parsed.records[4]
    assert isinstance(mold, MoldRecord)
    assert mold.flask_heights_m == (0.2, 0.3)


def test_table_entries() -> None:
    table = ProfileTable.model_validate(
        {
            "id": "chart",
            "x_quantity": "mass_kg",
            "x": [1.0, 2.0],
            "y": [3.0, 4.0],
            "y_unit": "s",
            **PRACTICE,
        }
    )
    assert table.table().x_unit == "kg"
    for changes, message in (
        ({"x_quantity": "length_m"}, "unknown x_quantity"),
        ({"x": [2.0, 1.0]}, "strictly increasing"),
        ({"y": [1.0]}, "at least 2"),
        ({"y_unit": "degC"}, "not an SI unit"),
        ({"origin": "foundry_calibration"}, "accepted on parameters only"),
    ):
        data = {
            "id": "chart",
            "x_quantity": "mass_kg",
            "x": [1.0, 2.0],
            "y": [3.0, 4.0],
            "y_unit": "s",
            **PRACTICE,
            **changes,
        }
        with pytest.raises(ValueError, match=re.escape(message)):
            ProfileTable.model_validate(data)


def test_empty_file_is_rejected() -> None:
    with pytest.raises(ValueError, match="at least one entry"):
        ProfileFile.model_validate({})


MANIFEST = {
    "id": "fictitious",
    "name": "Fictitious",
    "schema_version": 1,
    "revision": 1,
    "status": "draft",
    "date": "2026-12-08",
    "authors": ["FX"],
}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"schema_version": 2}, "unknown schema_version 2"),
        ({"schema_version": 1.0}, "schema_version"),
        ({"status": "released"}, "a released profile needs content_hash"),
        (
            {"status": "released", "content_hash": "a" * 64},
            "records its content_hash in the changelog entry of revision 1",
        ),
        (
            {
                "status": "released",
                "content_hash": "a" * 64,
                "changelog": [
                    {
                        "revision": 1,
                        "date": "2026-12-08",
                        "author": "FX",
                        "summary": "s",
                        "content_hash": "b" * 64,
                    }
                ],
            },
            "records its content_hash in the changelog entry of revision 1",
        ),
        ({"status": "final"}, "status"),
        ({"authors": []}, "authors"),
        ({"revision": 0}, "revision"),
        ({"content_hash": "XYZ"}, "content_hash"),
        (
            {"changelog": [{"revision": 2, "date": "2026-12-08", "author": "FX", "summary": "s"}]},
            "above the profile revision",
        ),
        (
            {
                "changelog": [
                    {"revision": 1, "date": "2026-12-08", "author": "FX", "summary": "s"},
                    {"revision": 1, "date": "2026-12-08", "author": "FX", "summary": "t"},
                ]
            },
            "given more than once",
        ),
        ({"extra": 1}, "extra"),
    ],
)
def test_invalid_manifests_are_rejected(changes: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        Manifest.model_validate({**MANIFEST, **changes})


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def test_unknown_ids_in_a_query_are_errors(profile_a: Profile, profile_b: Profile) -> None:
    resolver_a = ProfileResolver(profile_a)
    for query, message in (
        (ProfileQuery(mold_type="no_such_mold"), "'no_such_mold' is not a mold record"),
        (ProfileQuery(mold_type="a_ladle_1"), "'a_ladle_1' is not a mold record"),
        (ProfileQuery(alloy_id="does_not_exist"), "'does_not_exist' is not an alloy"),
        (ProfileQuery(alloy_id="fictitious_green_sand_a"), "is not an alloy"),
        (ProfileQuery(pour_time_definition="a_ladle_1"), "is not a pour time method record"),
    ):
        with pytest.raises(ProfileResolutionError, match=re.escape(message)):
            resolver_a.parameter("loss_coefficient", query, unit="1")
    with pytest.raises(ProfileResolutionError, match="of foundry profile 'fictitious_foundry_b'"):
        ProfileResolver(profile_b).parameter(
            "loss_coefficient", ProfileQuery(alloy_id=STEEL_A), unit="1"
        )
    no_profile = ProfileResolver(None)
    for query in (ProfileQuery(alloy_id=STEEL_A), ProfileQuery(mold_type="a_green_sand")):
        with pytest.raises(ProfileResolutionError, match="the public layer"):
            no_profile.expand(query)
    public = ProfileResolver(None, public_materials=profile_a.materials)
    assert public.expand(ProfileQuery(alloy_id=STEEL_A)).alloy_family is AlloyFamily.CAST_STEEL


def test_query_inputs_must_be_positive() -> None:
    for name in ("mass_kg", "h_eff_m", "pouring_temperature_k"):
        for value in (0.0, -1.0):
            with pytest.raises(ValueError, match="must be above 0"):
                ProfileQuery(inputs={name: value})


def test_mass_basis_and_pour_time_definition_are_checked(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)
    name, unit = "pour_time_coefficient_s_per_kg0_5", "s/kg^0.5"
    steel = ProfileQuery(alloy_id=STEEL_A, pour_time_definition=METHOD_A)
    matching = resolver.parameter(
        name, steel.model_copy(update={"mass_basis": "gross_poured"}), unit=unit
    )
    assert matching is not None
    assert matching.result.value == 1.111
    assert matching.result.warnings == ()
    unknown = resolver.parameter(name, steel, unit=unit)
    assert unknown is not None
    assert [w.code for w in unknown.result.warnings] == [WarningCode.OUT_OF_RANGE]
    assert (
        "mass_basis 'gross_poured'; mass_basis was not given" in unknown.result.warnings[0].message
    )
    with pytest.raises(ProfileResolutionError, match="valid only with mass_basis 'gross_poured'"):
        resolver.parameter(name, steel.model_copy(update={"mass_basis": "casting"}), unit=unit)
    chart_timed = steel_query(mass_kg=60.0, h_eff_m=0.25).model_copy(
        update={"pour_time_definition": "a_chart_stopper_to_riser"}
    )
    with pytest.raises(
        ProfileResolutionError, match=f"valid only with pour_time_definition '{METHOD_A}'"
    ):
        resolver.parameter("loss_coefficient", chart_timed, unit="1")


def test_most_specific_entry_wins(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)
    resolved = resolver.parameter(
        "loss_coefficient", steel_query(mass_kg=60.0, h_eff_m=0.25), unit="1"
    )
    assert resolved is not None
    assert resolved.result.value == 0.122
    # That the query does not say which mass it gives: the mass of mu is the gross poured
    # mass, also for the r2 fixture entry that states no mass_basis (#719). And that the entry
    # does not state its effective-head method (#1696).
    assert [w.message for w in resolved.result.warnings] == [
        "loss_coefficient is valid only with mass_basis 'gross_poured'; mass_basis was not "
        "given, so this was not checked",
        no_head_method(CALIBRATED),
    ]
    assert resolved.result.source_keys == (profile_a.source_key(CALIBRATED),)
    assert resolved.layer is ResolutionLayer.PROFILE
    assert resolved.confidence is Confidence.MEDIUM
    assert isinstance(resolved.entry, Parameter)
    assert resolved.entry.entry_key == CALIBRATED
    assert [(layer, entry.entry_key) for layer, entry in resolved.overridden] == [  # type: ignore[union-attr]
        (ResolutionLayer.PROFILE, "a_loss_coefficient_steel")
    ]


def test_less_specific_entry_applies_when_the_query_says_less(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)
    for query in (
        ProfileQuery(alloy_id=STEEL_A),
        ProfileQuery(alloy_family=AlloyFamily.CAST_STEEL, system="unpressurized"),
        steel_query().model_copy(update={"filter": "none"}),
    ):
        resolved = resolver.parameter("loss_coefficient", query, unit="1")
        assert resolved is not None
        assert resolved.result.value == 0.111
    assert resolver.parameter("loss_coefficient", ProfileQuery(), unit="1") is None
    assert (
        resolver.parameter(
            "loss_coefficient", ProfileQuery(alloy_family=AlloyFamily.ALUMINUM), unit="1"
        )
        is None
    )


def test_implications_fill_family_and_mold_class(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)
    expanded = resolver.expand(ProfileQuery(alloy_id=STEEL_A, mold_type="a_green_sand"))
    assert expanded.alloy_family is AlloyFamily.CAST_STEEL
    assert expanded.mold == "sand"
    with pytest.raises(ProfileResolutionError, match="is cast_steel, not aluminum"):
        resolver.expand(ProfileQuery(alloy_id=STEEL_A, alloy_family=AlloyFamily.ALUMINUM))
    with pytest.raises(ProfileResolutionError, match="is a sand mold, not permanent"):
        resolver.expand(ProfileQuery(mold_type="a_green_sand", mold="permanent"))
    assert resolver.matches(AppliesTo(mold="sand"), ProfileQuery(mold_type="a_green_sand"))


def test_alloy_id_entry(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)
    resolved = resolver.parameter(
        "pouring_temperature_target_k", ProfileQuery(alloy_id=STEEL_A), unit="K"
    )
    assert resolved is not None
    assert resolved.result.value == 1888.0
    assert (
        resolver.parameter(
            "pouring_temperature_target_k",
            ProfileQuery(alloy_family=AlloyFamily.CAST_STEEL),
            unit="K",
        )
        is None
    )


def test_input_domain_gives_out_of_range(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)
    outside = resolver.parameter(
        "loss_coefficient", steel_query(mass_kg=90.0, h_eff_m=0.25), unit="1"
    )
    assert outside is not None
    assert outside.result.value == 0.122
    # The second warning: the query does not give the mass basis of mu (#719). The third: the
    # entry does not state its effective-head method (#1696).
    assert [w.code for w in outside.result.warnings] == [WarningCode.OUT_OF_RANGE] * 3
    assert outside.result.warnings[0].value == 90.0
    assert "input_domain" in outside.result.warnings[0].message
    unknown = resolver.parameter("loss_coefficient", steel_query(mass_kg=60.0), unit="1")
    assert unknown is not None
    assert [w.code for w in unknown.result.warnings] == [WarningCode.OUT_OF_RANGE] * 3
    assert unknown.result.warnings[0].message == (
        "loss_coefficient is valid for h_eff_m in [0.2, 0.3] m; "
        "h_eff_m was not given, so this was not checked"
    )


def test_mass_ranges_select_by_casting_mass(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)

    def margin(mass_kg: float) -> float | None:
        query = ProfileQuery(alloy_id=STEEL_A, inputs={"mass_kg": mass_kg})
        resolved = resolver.parameter("riser_modulus_margin", query, unit="1")
        return None if resolved is None else resolved.result.value

    assert margin(0.5) == 1.11
    assert margin(99.9) == 1.11
    assert margin(100.0) == 1.22
    assert margin(1e6) == 1.22
    assert (
        resolver.parameter("riser_modulus_margin", ProfileQuery(alloy_id=STEEL_A), unit="1") is None
    )


FICTITIOUS_CONSTANT = Constant(
    id="riser_modulus_margin",
    value=1.44,
    unit="1",
    description="FICTITIOUS public constant for tests.",
    confidence=Confidence.MEDIUM,
    source={"bibtex_key": "Fixture2000", "page": "1"},  # type: ignore[arg-type]
    valid_range={"min": 1.0, "max": 2.0, "unit": "1"},  # type: ignore[arg-type]
)


def test_resolution_order(profile_a: Profile) -> None:
    override = ProjectOverride(
        parameter_id="riser_modulus_margin",
        value=1.5,
        unit="1",
        reason="FICTITIOUS engineer's choice.",
        author="FX",
        date="2026-12-08",
        confidence=Confidence.LOW,
    )
    query = ProfileQuery(alloy_id=STEEL_A, inputs={"mass_kg": 10.0})
    constants = {FICTITIOUS_CONSTANT.id: FICTITIOUS_CONSTANT}

    overridden = ProfileResolver(profile_a, constants=constants, overrides=[override]).parameter(
        "riser_modulus_margin", query, unit="1"
    )
    assert overridden is not None
    assert overridden.layer is ResolutionLayer.PROJECT_OVERRIDE
    assert overridden.result.value == 1.5
    assert overridden.result.source_keys == ()
    assert {w.code for w in overridden.result.warnings} == {
        WarningCode.MISSING_SOURCE,
        WarningCode.LOW_CONFIDENCE,
    }
    assert [layer for layer, _ in overridden.overridden] == [
        ResolutionLayer.PROFILE,
        ResolutionLayer.PUBLIC,
    ]

    from_profile = ProfileResolver(profile_a, constants=constants).parameter(
        "riser_modulus_margin", query, unit="1"
    )
    assert from_profile is not None
    assert from_profile.layer is ResolutionLayer.PROFILE
    assert from_profile.overridden == ((ResolutionLayer.PUBLIC, FICTITIOUS_CONSTANT),)

    public = ProfileResolver(profile_a, constants=constants).parameter(
        "riser_modulus_margin", ProfileQuery(), unit="1"
    )
    assert public is not None
    assert public.layer is ResolutionLayer.PUBLIC
    assert public.result.value == 1.44
    assert public.result.source_keys == ("Fixture2000",)
    # The profile has values for the id that need mass_kg: the public value warns (issue #719).
    assert [w.code for w in public.result.warnings] == [WarningCode.OUT_OF_RANGE]
    assert "need mass_kg, which was not given" in public.result.warnings[0].message

    public_query = ProfileQuery(inputs={"mass_kg": 10.0})
    no_profile = ProfileResolver(None, constants=constants).parameter(
        "riser_modulus_margin", public_query, unit="1"
    )
    assert no_profile is not None
    assert no_profile.layer is ResolutionLayer.PUBLIC

    assert ProfileResolver(None).parameter("riser_modulus_margin", public_query, unit="1") is None


# ---------------------------------------------------------------------------
# Mass basis of mass ranges, mass input domains and overrides (issue #719)
# ---------------------------------------------------------------------------

RISER = Path("process") / "riser_practice.toml"
LIGHT, HEAVY = "a_riser_margin_light", "a_riser_margin_heavy"


def with_riser_basis(tmp_path: Path, basis: str) -> Profile:
    """Profile A as a draft whose riser margins (by mass range) state ``mass_basis``."""
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    for entry in (LIGHT, HEAVY):
        edit(
            profile / RISER,
            f'entry_id = "{entry}"\n',
            f'entry_id = "{entry}"\nmass_basis = "{basis}"\n',
        )
    return load(profile)


def margin_query(mass_kg: float, basis: str | None) -> ProfileQuery:
    return ProfileQuery.model_validate(
        {"alloy_id": STEEL_A, "mass_basis": basis, "inputs": {"mass_kg": mass_kg}}
    )


def basis_warnings(resolved: Resolved[Any] | None) -> list[str]:
    assert resolved is not None
    return [w.message for w in resolved.result.warnings if "mass_basis" in w.message]


def test_a_mass_range_is_checked_against_the_query_mass_basis(tmp_path: Path) -> None:
    resolver = ProfileResolver(with_riser_basis(tmp_path, "casting"))
    same = resolver.parameter("riser_modulus_margin", margin_query(95.0, "casting"), unit="1")
    assert same is not None
    assert same.result.value == 1.11
    assert basis_warnings(same) == []
    # The same casting with its gating, 105 kg gross poured: the range is of casting masses.
    with pytest.raises(
        ProfileResolutionError,
        match=re.escape(
            f"riser_modulus_margin ({HEAVY}) is valid only with mass_basis 'casting', but the "
            "query has 'gross_poured'"
        ),
    ):
        resolver.parameter("riser_modulus_margin", margin_query(105.0, "gross_poured"), unit="1")
    unknown = resolver.parameter("riser_modulus_margin", margin_query(95.0, None), unit="1")
    assert basis_warnings(unknown) == [
        "riser_modulus_margin is valid only with mass_basis 'casting'; mass_basis was not "
        "given, so this was not checked"
    ]


def test_an_r2_entry_without_mass_basis_loads_and_warns(profile_a: Profile) -> None:
    # The fixture profiles stay at r2, written before mass_basis was required with a mass
    # range or a mass input_domain: they load, and every value from such an entry says so.
    resolver = ProfileResolver(profile_a)
    margin = resolver.parameter("riser_modulus_margin", margin_query(95.0, "casting"), unit="1")
    assert basis_warnings(margin) == [
        f"riser_modulus_margin ({LIGHT}) has mass_range_kg but states no mass_basis (casting "
        "or gross_poured), so the query's mass basis was not checked against it"
    ]
    assert [w.code for w in margin.result.warnings] == [WarningCode.OUT_OF_RANGE]  # type: ignore[union-attr]
    # The mass of mu is the gross poured mass, so an r2 mu without mass_basis is checked as
    # one that states 'gross_poured', with no warning about a missing basis.
    mu_query = steel_query(mass_kg=60.0, h_eff_m=0.25)
    mu = resolver.parameter(
        "loss_coefficient", mu_query.model_copy(update={"mass_basis": "gross_poured"}), unit="1"
    )
    assert mu is not None
    assert mu.result.value == 0.122
    assert [w.message for w in mu.result.warnings] == [no_head_method(CALIBRATED)]
    with pytest.raises(
        ProfileResolutionError,
        match=re.escape(
            f"loss_coefficient ({CALIBRATED}) is valid only with mass_basis 'gross_poured', but "
            "the query has 'casting'"
        ),
    ):
        resolver.parameter(
            "loss_coefficient", mu_query.model_copy(update={"mass_basis": "casting"}), unit="1"
        )


def test_mass_basis_is_accepted_with_a_mass_range_or_a_mass_input_domain() -> None:
    by_range = Parameter.model_validate(
        parameter(
            id="riser_modulus_margin",
            mass_basis="casting",
            applies_to={"mass_range_kg": {"min": 0.0, "max": 100.0}},
        )
    )
    assert by_range.mass_basis == "casting"
    calibrated = Parameter.model_validate(
        parameter(**CALIBRATION, mass_basis="gross_poured", confidence="medium")
    )
    assert calibrated.mass_basis == "gross_poured"
    domain = {"h_eff_m": {"min": 0.1, "max": 0.2}}
    with pytest.raises(ValueError, match="mass_basis is accepted only"):
        Parameter.model_validate(parameter(mass_basis="casting", input_domain=domain))
    # The mass of mu is the gross poured mass (ADR 0017 section 6).
    with pytest.raises(ValueError, match="the mass of the loss coefficient mu"):
        Parameter.model_validate(parameter(**CALIBRATION, mass_basis="casting"))
    ranged = {"mass_range_kg": {"min": 0.0, "max": 100.0}}
    assert Preset.model_validate(preset(applies_to=ranged, mass_basis="casting")).mass_basis
    with pytest.raises(ValueError, match="mass_basis is accepted only"):
        Preset.model_validate(preset(mass_basis="casting"))
    table = {"id": "t", "x_quantity": "h_eff_m", "x": [1.0, 2.0], "y": [3.0, 4.0], "y_unit": "s"}
    assert ProfileTable.model_validate(
        {**table, **PRACTICE, "applies_to": ranged, "mass_basis": "gross_poured"}
    ).mass_basis
    with pytest.raises(ValueError, match="mass_basis is accepted only"):
        ProfileTable.model_validate({**table, **PRACTICE, "mass_basis": "gross_poured"})


def test_presets_and_tables_with_a_mass_range_check_the_mass_basis(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    process = profile / "process"
    (process / "by_mass.toml").write_text(
        """
[[presets]]
id = "a_ranged_preset"
ratio = [1.0, 2.0, 2.0]
system_type = "unpressurized"
applies_to = { mass_range_kg = { min = 0.0, max = 100.0 } }
mass_basis = "casting"
description = "FICTITIOUS preset by casting mass."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS."

[[presets]]
id = "a_ranged_preset_r2"
ratio = [1.0, 2.0, 2.0]
system_type = "unpressurized"
applies_to = { mass_range_kg = { min = 0.0, max = 100.0 } }
description = "FICTITIOUS preset by mass, no mass_basis."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS."

[[tables]]
id = "a_ranged_table"
x_quantity = "h_eff_m"
x = [0.1, 0.5]
y = [1.0, 2.0]
y_unit = "s"
applies_to = { mass_range_kg = { min = 0.0, max = 100.0 } }
mass_basis = "gross_poured"
description = "FICTITIOUS table by gross poured mass."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS."
""",
        encoding="utf-8",
    )
    resolver = ProfileResolver(load(profile))

    def query(basis: str | None) -> ProfileQuery:
        return ProfileQuery.model_validate(
            {"mass_basis": basis, "inputs": {"mass_kg": 50.0, "h_eff_m": 0.3}}
        )

    assert basis_warnings(resolver.preset("a_ranged_preset", query("casting"))) == []
    with pytest.raises(ProfileResolutionError, match="valid only with mass_basis 'casting'"):
        resolver.preset("a_ranged_preset", query("gross_poured"))
    assert "a_ranged_preset" in {p.id for p in resolver.presets(query("casting"))}
    assert "a_ranged_preset" not in {p.id for p in resolver.presets(query("gross_poured"))}
    assert basis_warnings(resolver.preset("a_ranged_preset_r2", query("casting"))) == [
        "a_ranged_preset_r2 (a_ranged_preset_r2) has mass_range_kg but states no mass_basis "
        "(casting or gross_poured), so the query's mass basis was not checked against it"
    ]
    table = resolver.table_value("a_ranged_table", query("gross_poured"), unit="s")
    assert table is not None
    assert table.result.value == pytest.approx(1.5)
    assert basis_warnings(table) == []
    with pytest.raises(ProfileResolutionError, match="valid only with mass_basis 'gross_poured'"):
        resolver.table_value("a_ranged_table", query("casting"), unit="s")


S_ID, S_UNIT = "pour_time_coefficient_s_per_kg0_5", "s/kg^0.5"


def s_override(**changes: object) -> ProjectOverride:
    data: dict[str, object] = {
        "parameter_id": S_ID,
        "value": 1.15,
        "unit": S_UNIT,
        "reason": "FICTITIOUS engineer's choice.",
        "author": "FX",
        "date": "2026-12-08",
        "confidence": Confidence.MEDIUM,
        "source": {"bibtex_key": "Fixture2000", "page": "2"},
    }
    data.update(changes)
    return ProjectOverride.model_validate(data)


@pytest.mark.parametrize(
    "basis", [{}, {"mass_basis": "gross_poured", "pour_time_definition": METHOD_A}]
)
@pytest.mark.parametrize("unit", OTHER_S_SPELLINGS)
def test_an_override_refuses_another_spelling_of_the_unit_of_s(
    unit: str, basis: dict[str, object]
) -> None:
    with pytest.raises(ValidationError) as caught:
        s_override(unit=unit, **basis)
    (error,) = caught.value.errors()
    assert error["loc"] == ("unit",)
    assert str(error["ctx"]["error"]) == s_spelling_message(unit)


@pytest.mark.parametrize("unit", OTHER_UNITS_THAN_S)
def test_an_override_in_another_unit_than_s_still_loads(unit: str) -> None:
    assert s_override(parameter_id="my_value", unit=unit).unit == unit


def test_an_override_of_s_or_mu_is_checked_like_the_value_it_replaces(
    profile_a: Profile,
) -> None:
    steel = ProfileQuery(alloy_id=STEEL_A, pour_time_definition=METHOD_A)
    casting = steel.model_copy(update={"mass_basis": "casting"})
    # An override of s states its mass basis and pour time definition.
    for missing in ("mass_basis", "pour_time_definition"):
        with pytest.raises(
            ValueError,
            match=re.escape(
                "a project override of the pour time coefficient s (a value in 's/kg^0.5') "
                f"states mass_basis and pour_time_definition; {missing} is missing"
            ),
        ):
            s_override(
                **{"mass_basis": "gross_poured", "pour_time_definition": METHOD_A} | {missing: None}
            )
    stated = s_override(mass_basis="gross_poured", pour_time_definition=METHOD_A)
    resolver = ProfileResolver(profile_a, overrides=[stated])
    with pytest.raises(
        ProfileResolutionError,
        match=re.escape(
            f"{S_ID} (project override) is valid only with mass_basis 'gross_poured', but the "
            "query has 'casting'"
        ),
    ):
        resolver.parameter(S_ID, casting, unit=S_UNIT)
    with pytest.raises(ProfileResolutionError, match="valid only with pour_time_definition"):
        resolver.parameter(
            S_ID,
            steel.model_copy(
                update={"mass_basis": "gross_poured", "pour_time_definition": CHART_A}
            ),
            unit=S_UNIT,
        )
    fine = resolver.parameter(
        S_ID, steel.model_copy(update={"mass_basis": "gross_poured"}), unit=S_UNIT
    )
    assert fine is not None
    assert fine.result.value == 1.15
    assert fine.result.warnings == ()
    # So does an override of the loss coefficient mu.
    with pytest.raises(
        ValueError,
        match=re.escape(
            "a project override of the loss coefficient mu (loss_coefficient) states mass_basis "
            "and pour_time_definition; mass_basis is missing"
        ),
    ):
        s_override(
            parameter_id="loss_coefficient", unit="1", value=0.15, pour_time_definition=METHOD_A
        )
    mu = s_override(
        parameter_id="loss_coefficient",
        unit="1",
        value=0.15,
        mass_basis="gross_poured",
        pour_time_definition=METHOD_A,
    )
    unchecked = ProfileResolver(profile_a, overrides=[mu]).parameter(
        "loss_coefficient", steel_query(), unit="1"
    )
    assert unchecked is not None
    assert [w.message for w in unchecked.result.warnings] == [
        "loss_coefficient is valid only with mass_basis 'gross_poured'; mass_basis was not "
        "given, so this was not checked",
        no_head_method("project override"),
    ]
    # The pour time definition of an override is a pour time method record of the profile, as
    # that of a query is.
    with pytest.raises(
        ProfileResolutionError,
        match=re.escape(
            "the project override of loss_coefficient has pour_time_definition 'a_no_such_method', "
            "which is not a pour time method record of foundry profile 'fictitious_foundry_a' r2"
        ),
    ):
        ProfileResolver(
            profile_a,
            overrides=[mu.model_copy(update={"pour_time_definition": "a_no_such_method"})],
        )
    # The mass of mu is the gross poured mass.
    with pytest.raises(ValueError, match="the mass of the loss coefficient mu"):
        s_override(parameter_id="loss_coefficient", unit="1", value=0.15, mass_basis="casting")
    # Another parameter needs neither.
    other = s_override(parameter_id="riser_modulus_margin", unit="1", value=1.2)
    plain = ProfileResolver(None, overrides=[other]).parameter(
        "riser_modulus_margin", ProfileQuery(), unit="1"
    )
    assert plain is not None
    assert plain.result.warnings == ()


OTHER_METHOD = (
    "loss_coefficient ({key}) is valid only with effective_head_method 'other', which does not "
    "say which method it is, so it was not checked against the effective head of the query"
)
OTHER_THAN_STATED = (
    "loss_coefficient ({key}) is valid only with effective_head_method '{stated}', but the query "
    "has '{given}': the difference between the two methods goes into the choke area"
)


@pytest.mark.parametrize("layer", ["profile", "override"])
@pytest.mark.parametrize(
    ("stated", "given", "message"),
    [
        ("two_heights", "two_heights", None),
        ("fill_profile", "fill_profile", None),
        ("two_heights", "fill_profile", OTHER_THAN_STATED),
        ("fill_profile", "two_heights", OTHER_THAN_STATED),
        ("fill_profile", "other", OTHER_THAN_STATED),
        # Two methods called "other" need not be the same one.
        ("other", "other", OTHER_METHOD),
        ("other", "two_heights", OTHER_METHOD),
        ("other", None, OTHER_METHOD),
        (
            "two_heights",
            None,
            "loss_coefficient is valid only with effective_head_method 'two_heights'; "
            "effective_head_method was not given, so this was not checked",
        ),
        (None, None, no_head_method("{key}")),
        (None, "two_heights", no_head_method("{key}")),
    ],
)
def test_the_effective_head_method_of_mu_is_checked_with_a_warning(
    tmp_path: Path, layer: str, stated: str | None, given: str | None, message: str | None
) -> None:
    # Issue #1696: mu = m / (rho A t sqrt(2 g H_eff)) belongs to the method of its H_eff.
    directory = copy_profile(PROFILE_A, tmp_path / "a", draft=False)
    overrides = []
    key = CALIBRATED
    if layer == "override":
        key = "project override"
        overrides = [
            s_override(
                parameter_id="loss_coefficient",
                unit="1",
                value=0.122,
                mass_basis="gross_poured",
                pour_time_definition=METHOD_A,
                effective_head_method=stated,
            )
        ]
    elif stated is not None:
        directory = copy_profile(PROFILE_A, tmp_path / "stated")
        edit(
            directory / "process" / "loss_coefficient.toml",
            f'entry_id = "{CALIBRATED}"\n',
            f'entry_id = "{CALIBRATED}"\neffective_head_method = "{stated}"\n',
        )
    query = ProfileQuery.model_validate(
        {
            **steel_query(mass_kg=60.0, h_eff_m=0.25).model_dump(),
            "mass_basis": "gross_poured",
            "effective_head_method": given,
        }
    )
    resolved = ProfileResolver(load(directory), overrides=overrides).parameter(
        "loss_coefficient", query, unit="1"
    )
    assert resolved is not None
    assert resolved.result.value == 0.122
    warnings = [w for w in resolved.result.warnings if "is a draft" not in w.message]
    expected = [] if message is None else [message.format(key=key, stated=stated, given=given)]
    assert [w.message for w in warnings] == expected
    assert {w.code for w in warnings} <= {WarningCode.OUT_OF_RANGE}
    assert {w.quantity for w in warnings} <= {"loss_coefficient"}


def test_a_public_mu_does_not_state_its_effective_head_method() -> None:
    constant = FICTITIOUS_CONSTANT.model_copy(update={"id": "loss_coefficient"})
    resolved = ProfileResolver(None, constants={"loss_coefficient": constant}).parameter(
        "loss_coefficient", ProfileQuery(effective_head_method="two_heights"), unit="1"
    )
    assert resolved is not None
    assert resolved.result.warnings[-1].message == no_head_method("public constant")


def test_only_mu_is_checked_for_its_effective_head_method(profile_a: Profile) -> None:
    query = ProfileQuery(
        alloy_id=STEEL_A,
        mass_basis="gross_poured",
        pour_time_definition=METHOD_A,
        effective_head_method="fill_profile",
    )
    resolved = ProfileResolver(profile_a).parameter(S_ID, query, unit=S_UNIT)
    assert resolved is not None
    assert resolved.result.warnings == ()
    with pytest.raises(ValueError, match="effective_head_method is accepted only for the loss"):
        s_override(
            mass_basis="gross_poured",
            pour_time_definition=METHOD_A,
            effective_head_method="two_heights",
        )


def test_the_effective_head_method_leaves_the_content_hash_of_other_profiles() -> None:
    # Issue #1696: the field is additive. The hash is over the TOML as written, so a profile
    # that does not state the method keeps the hash it was released with.
    manifest = load_manifest(PROFILE_A)
    assert manifest.status == "released"
    assert profile_content_hash(PROFILE_A) == manifest.content_hash


def test_an_override_of_s_names_a_sqrt_mass_method_with_its_mass_basis(
    profile_a: Profile,
) -> None:
    # The rules of the profile checker for a parameter in s/kg^0.5 (issue #1581): METHOD_A is a
    # FICTITIOUS sqrt_mass method in gross poured mass, CHART_A a chart method in casting mass.
    method_message = (
        "pour_time_definition 'a_chart_stopper_to_riser' has method 'chart'; a parameter in "
        "'s/kg^0.5' needs a 'sqrt_mass' method"
    )
    other_basis = s_override(mass_basis="casting", pour_time_definition=METHOD_A)
    with pytest.raises(
        ProfileResolutionError,
        match=re.escape(
            f"the project override of {S_ID}: mass_basis is 'casting', but its "
            "pour_time_definition 'a_sqrt_mass_stopper_to_riser' has mass_basis 'gross_poured'"
        ),
    ):
        ProfileResolver(profile_a, overrides=[other_basis])
    chart = s_override(mass_basis="casting", pour_time_definition=CHART_A)
    with pytest.raises(ProfileResolutionError) as raised:
        ProfileResolver(profile_a, overrides=[chart])
    assert str(raised.value) == f"the project override of {S_ID}: {method_message}"
    both = s_override(mass_basis="gross_poured", pour_time_definition=CHART_A)
    with pytest.raises(ProfileResolutionError) as raised:
        ProfileResolver(profile_a, overrides=[both])
    assert str(raised.value) == (
        f"the project override of {S_ID}: {method_message}; mass_basis is 'gross_poured', but "
        "its pour_time_definition 'a_chart_stopper_to_riser' has mass_basis 'casting'"
    )
    # A matching override resolves; mu keeps its own basis, as a profile entry of it does.
    matching = s_override(mass_basis="gross_poured", pour_time_definition=METHOD_A)
    steel = ProfileQuery(alloy_id=STEEL_A, mass_basis="gross_poured", pour_time_definition=METHOD_A)
    fine = ProfileResolver(profile_a, overrides=[matching]).parameter(S_ID, steel, unit=S_UNIT)
    assert fine is not None
    assert fine.layer is ResolutionLayer.PROJECT_OVERRIDE
    mu = s_override(
        parameter_id="loss_coefficient",
        unit="1",
        value=0.15,
        mass_basis="gross_poured",
        pour_time_definition=CHART_A,
    )
    ProfileResolver(profile_a, overrides=[mu])
    # Without a profile there is no record to check against.
    ProfileResolver(None, overrides=[other_basis])


def test_the_public_value_names_the_input_a_profile_entry_needs(profile_a: Profile) -> None:
    constants = {FICTITIOUS_CONSTANT.id: FICTITIOUS_CONSTANT}
    resolver = ProfileResolver(profile_a, constants=constants)
    public = resolver.parameter("riser_modulus_margin", ProfileQuery(alloy_id=STEEL_A), unit="1")
    assert public is not None
    assert public.layer is ResolutionLayer.PUBLIC
    assert public.result.value == 1.44
    assert [w.message for w in public.result.warnings] == [
        "riser_modulus_margin: foundry profile 'fictitious_foundry_a' r2 has values for it "
        f"({LIGHT}, {HEAVY}) that need mass_kg, which was not given; the public value is used"
    ]
    # Entries the query rules out by a key it gives do not apply whatever their mass.
    aluminum = resolver.parameter(
        "riser_modulus_margin", ProfileQuery(alloy_family=AlloyFamily.ALUMINUM), unit="1"
    )
    assert aluminum is not None
    assert aluminum.result.warnings == ()
    # Without a public value there is still nothing (ADR 0012).
    assert (
        ProfileResolver(profile_a).parameter(
            "riser_modulus_margin", ProfileQuery(alloy_id=STEEL_A), unit="1"
        )
        is None
    )


def less_specific_profile(tmp_path: Path) -> Profile:
    """A draft of profile A with a general and more specific entries of one parameter and of
    one table, the more specific ones for mass ranges (every value is fictitious)."""
    target = copy_profile(PROFILE_A, tmp_path / "profile")
    common = (
        'description = "FICTITIOUS."\nconfidence = "medium"\norigin = "foundry_practice"\n'
        'author = "FA"\ndate = "2026-12-01"\nreason = "FICTITIOUS."\n'
    )
    ranged = 'mass_basis = "casting"\napplies_to = { alloy_family = "cast_steel", '
    heavy = "mass_range_kg = { min = 100.0, max = inf } }\n"
    light = "mass_range_kg = { min = 0.0, max = 50.0 } }\n"
    general = 'applies_to = { alloy_family = "cast_steel" }\n'
    text = ""
    for name, value, applies in (
        ("general", 1.2, general),
        ("heavy", 1.5, ranged + heavy),
        ("light", 1.1, ranged + light),
        ("heavy_gravity", 1.6, ranged + 'system = "unpressurized", ' + heavy),
    ):
        text += (
            f'[[parameters]]\nid = "test_margin"\nentry_id = "{name}"\nvalue = {value}\n'
            'unit = "1"\nvalid_range = { min = 1.0, max = 2.0, unit = "1" }\n' + common + applies
        )
        text += (
            f'[[tables]]\nid = "test_table"\nentry_id = "table_{name}"\n'
            'x_quantity = "h_eff_m"\ny_unit = "s"\n'
            f"x = [0.1, 0.3]\ny = [{value}, {value}]\n" + common + applies
        )
    (target / "process" / "test_less_specific.toml").write_text(text, encoding="utf-8")
    return load(target)


STEEL = AlloyFamily.CAST_STEEL


@pytest.mark.parametrize(
    ("query", "entry", "value", "left_out"),
    [
        pytest.param(
            ProfileQuery(alloy_family=STEEL, inputs={"h_eff_m": 0.2}),
            "general",
            1.2,
            ("heavy", "light"),
            id="no mass",
        ),
        pytest.param(
            ProfileQuery(alloy_id=STEEL_A, system="unpressurized", inputs={"h_eff_m": 0.2}),
            "general",
            1.2,
            ("heavy", "light", "heavy_gravity"),
            id="no mass, implied family and a system",
        ),
        pytest.param(
            ProfileQuery(alloy_family=STEEL, system="pressurized", inputs={"h_eff_m": 0.2}),
            "general",
            1.2,
            ("heavy", "light"),
            id="no mass, another key contradicts one entry",
        ),
        pytest.param(
            ProfileQuery(alloy_family=STEEL, inputs={"h_eff_m": 0.2, "mass_kg": 500.0}),
            "heavy",
            1.5,
            (),
            id="mass in the range",
        ),
        pytest.param(
            ProfileQuery(alloy_family=STEEL, inputs={"h_eff_m": 0.2, "mass_kg": 70.0}),
            "general",
            1.2,
            (),
            id="mass outside every range",
        ),
    ],
)
def test_a_less_specific_entry_names_those_left_out_for_the_missing_mass(
    tmp_path: Path, query: ProfileQuery, entry: str, value: float, left_out: tuple[str, ...]
) -> None:
    """Rule 11: the value stays the same, but it says that a more specific one exists (#2219)."""
    resolver = ProfileResolver(less_specific_profile(tmp_path))
    margin = resolver.parameter("test_margin", query, unit="1")
    table = resolver.table_value("test_table", query, unit="s")
    for resolved, quantity, prefix in (
        (margin, "test_margin", ""),
        (table, "test_table", "table_"),
    ):
        assert resolved is not None
        assert resolved.layer is ResolutionLayer.PROFILE
        assert resolved.result.value == value
        assert resolved.result.source_keys[0].endswith(f"#{prefix}{entry}")
        named = ", ".join(prefix + name for name in left_out)
        expected = [
            f"{quantity}: foundry profile 'fictitious_foundry_a' r2 has more specific entries "
            f"for it ({named}) that need mass_kg, which was not given; the less specific entry "
            f"{prefix}{entry} is used"
        ]
        found = [w for w in resolved.result.warnings if "more specific" in w.message]
        assert [w.message for w in found] == (expected if left_out else [])
        assert all(w.code is WarningCode.OUT_OF_RANGE for w in found)
        assert all(w.quantity == quantity for w in found)


def test_an_entry_that_is_not_more_specific_is_not_named_for_the_missing_mass(
    tmp_path: Path,
) -> None:
    """The chosen entry has a key that ``heavy`` lacks, so only ``heavy_gravity``, with that key
    and the mass range, is more specific than it (#2219)."""
    directory = less_specific_profile(tmp_path).directory
    path = directory / "process" / "test_less_specific.toml"
    text = path.read_text(encoding="utf-8")
    general = 'applies_to = { alloy_family = "cast_steel" }\n'
    assert text.count(general) == 2
    text = text.replace(
        general, 'applies_to = { alloy_family = "cast_steel", system = "unpressurized" }\n'
    )
    # Without the light entries, which would conflict with the general ones.
    blocks = re.split(r"(?m)^(?=\[\[)", text)
    kept = [block for block in blocks if "light" not in block]
    assert len(blocks) - len(kept) == 2
    path.write_text("".join(kept), encoding="utf-8")
    profile = load(directory)
    resolver = ProfileResolver(profile)
    for entries in (profile.parameters, profile.tables):
        assert not applies_to_conflicts(entries, resolver.implications)

    query = ProfileQuery(alloy_family=STEEL, system="unpressurized", inputs={"h_eff_m": 0.2})
    for resolved, prefix in (
        (resolver.parameter("test_margin", query, unit="1"), ""),
        (resolver.table_value("test_table", query, unit="s"), "table_"),
    ):
        assert resolved is not None
        assert resolved.result.value == 1.2
        (warning,) = [w for w in resolved.result.warnings if "more specific" in w.message]
        assert f"more specific entries for it ({prefix}heavy_gravity) that" in warning.message


def test_no_missing_mass_warning_for_an_override_or_a_contradicting_key(tmp_path: Path) -> None:
    override = ProjectOverride(
        parameter_id="test_margin",
        value=1.3,
        unit="1",
        reason="FICTITIOUS.",
        author="FX",
        date="2026-12-08",
        confidence=Confidence.MEDIUM,
    )
    profile = less_specific_profile(tmp_path)
    resolved = ProfileResolver(profile, overrides=[override]).parameter(
        "test_margin", ProfileQuery(alloy_family=STEEL), unit="1"
    )
    assert resolved is not None
    assert resolved.layer is ResolutionLayer.PROJECT_OVERRIDE
    assert not [w for w in resolved.result.warnings if "mass_kg" in w.message]

    # With a general entry for every alloy, the steel entries do not apply to aluminum.
    path = profile.directory / "process" / "test_less_specific.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace('applies_to = { alloy_family = "cast_steel" }\n', ""), encoding="utf-8"
    )
    resolver = ProfileResolver(load(profile.directory))
    # Neither do they for a query without an alloy: it lacks more than the mass.
    for family in (AlloyFamily.ALUMINUM, None):
        query = ProfileQuery(alloy_family=family, inputs={"h_eff_m": 0.2})
        for found in (
            resolver.parameter("test_margin", query, unit="1"),
            resolver.table_value("test_table", query, unit="s"),
        ):
            assert found is not None
            assert found.result.value == 1.2
            assert not [w for w in found.result.warnings if "mass_kg" in w.message]


def test_override_with_source_and_duplicate_overrides() -> None:
    override = ProjectOverride(
        parameter_id="loss_coefficient",
        value=0.5,
        unit="1",
        reason="FICTITIOUS.",
        author="FX",
        date="2026-12-08",
        confidence=Confidence.MEDIUM,
        source={"bibtex_key": "Fixture2000", "page": "2"},  # type: ignore[arg-type]
        mass_basis="gross_poured",
        pour_time_definition=METHOD_A,
        effective_head_method="two_heights",
    )
    resolved = ProfileResolver(None, overrides=[override]).parameter(
        "loss_coefficient", ProfileQuery(), unit="1"
    )
    assert resolved is not None
    # No missing_source; the query gives neither the mass basis nor the pour time definition
    # (#719) nor the effective-head method (#1696) the override of mu states, so they were not
    # checked.
    assert [w.code for w in resolved.result.warnings] == [WarningCode.OUT_OF_RANGE] * 3
    assert all("was not checked" in w.message for w in resolved.result.warnings)
    assert resolved.result.source_keys == ("Fixture2000",)
    with pytest.raises(ProfileResolutionError, match="overridden more than once"):
        ProfileResolver(None, overrides=[override, override])


def test_override_outside_the_overridden_range_warns(profile_a: Profile) -> None:
    def override(value: float) -> ProjectOverride:
        return ProjectOverride(
            parameter_id="loss_coefficient",
            value=value,
            unit="1",
            reason="FICTITIOUS.",
            author="FX",
            date="2026-12-08",
            confidence=Confidence.MEDIUM,
            source={"bibtex_key": "Fixture2000", "page": "2"},  # type: ignore[arg-type]
            mass_basis="gross_poured",
            pour_time_definition=METHOD_A,
            effective_head_method="two_heights",
        )

    query = ProfileQuery(
        alloy_id=STEEL_A,
        mass_basis="gross_poured",
        pour_time_definition=METHOD_A,
        effective_head_method="two_heights",
    )
    for value in (5.0, -1.0):
        resolved = ProfileResolver(profile_a, overrides=[override(value)]).parameter(
            "loss_coefficient", query, unit="1"
        )
        assert resolved is not None
        assert resolved.result.value == value
        assert [w.code for w in resolved.result.warnings] == [WarningCode.OUT_OF_RANGE]
        assert "the range is that of the profile value it overrides" in (
            resolved.result.warnings[0].message
        )
    inside = ProfileResolver(profile_a, overrides=[override(0.15)]).parameter(
        "loss_coefficient", query, unit="1"
    )
    assert inside is not None
    assert inside.result.warnings == ()
    constant = FICTITIOUS_CONSTANT.model_copy(update={"id": "loss_coefficient"})
    public = ProfileResolver(
        None, constants={"loss_coefficient": constant}, overrides=[override(5.0)]
    ).parameter("loss_coefficient", ProfileQuery(mass_basis="gross_poured"), unit="1")
    assert public is not None
    assert "public value it overrides" in public.result.warnings[-1].message


def test_unit_must_match(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)
    with pytest.raises(ProfileResolutionError, match="given in '1', but 'K' was asked for"):
        resolver.parameter("loss_coefficient", ProfileQuery(alloy_id=STEEL_A), unit="K")


def test_draft_profile_warns_on_every_result(profile_b: Profile) -> None:
    constants = {FICTITIOUS_CONSTANT.id: FICTITIOUS_CONSTANT}
    resolver = ProfileResolver(profile_b, constants=constants)
    results = [
        resolver.parameter(
            "loss_coefficient", ProfileQuery(alloy_family=AlloyFamily.CAST_STEEL), unit="1"
        ),
        resolver.parameter("riser_modulus_margin", ProfileQuery(), unit="1"),
        resolver.preset("b_naturally_pressurized", ProfileQuery()),
    ]
    resolver_public_only = ProfileResolver(
        profile_b, constants={"x_m": FICTITIOUS_CONSTANT.model_copy(update={"id": "x_m"})}
    )
    results.append(resolver_public_only.parameter("x_m", ProfileQuery(), unit="1"))
    for resolved in results:
        assert resolved is not None
        assert any(
            w.code is WarningCode.LOW_CONFIDENCE and "is a draft" in w.message
            for w in resolved.result.warnings
        ), resolved.id


def test_low_confidence_entry_warns(profile_b: Profile) -> None:
    resolved = ProfileResolver(profile_b).parameter("loss_coefficient", ProfileQuery(), unit="1")
    assert resolved is not None
    assert resolved.result.value == 0.344
    assert resolved.confidence is Confidence.LOW
    assert sum(w.code is WarningCode.LOW_CONFIDENCE for w in resolved.result.warnings) == 2


def test_ambiguous_profile_raises_at_resolution(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    edit(
        profile / "process" / "loss_coefficient.toml",
        'applies_to = { alloy_family = "cast_steel" }',
        'applies_to = { system = "unpressurized" }',
    )
    edit(
        profile / "process" / "loss_coefficient.toml",
        'entry_id = "b_loss_coefficient_any"',
        'entry_id = "b_loss_coefficient_any"\napplies_to = { filter = "none" }',
    )
    resolver = ProfileResolver(load(profile))
    query = ProfileQuery(system="unpressurized", filter="none")
    with pytest.raises(ProfileResolutionError, match="none is more specific"):
        resolver.parameter("loss_coefficient", query, unit="1")


def test_presets(profile_a: Profile, profile_b: Profile) -> None:
    public = Preset.model_validate(preset(id="steel_unpressurized_filtered", ratio=[1.0, 2.0, 2.0]))
    public_only = Preset.model_validate(preset(id="public_only", ratio=[1.0, 2.0, 3.0]))
    resolver = ProfileResolver(profile_a, public_presets=[public, public_only])
    query = ProfileQuery(alloy_id=STEEL_A, filter="required", system="unpressurized")
    resolved = resolver.preset("steel_unpressurized_filtered", query)
    assert resolved is not None
    assert resolved.result.value == (1.0, 1.11, 1.22)
    assert resolved.result.unit == "1"
    assert resolved.result.warnings == ()
    assert resolved.result.source_keys == (profile_a.source_key("steel_unpressurized_filtered"),)
    assert resolved.overridden == ((ResolutionLayer.PUBLIC, public),)
    from_public = resolver.preset("public_only", query)
    assert from_public is not None
    assert from_public.layer is ResolutionLayer.PUBLIC
    assert from_public.result.source_keys == ()
    assert resolver.preset("missing", query) is None

    mismatch = resolver.preset("a_steel_pressurized", query)
    assert mismatch is not None
    assert WarningCode.OUT_OF_RANGE in {w.code for w in mismatch.result.warnings}

    assert [p.id for p in resolver.presets(query)] == [
        "steel_unpressurized_filtered",
        "public_only",
    ]
    pressurized = ProfileQuery(alloy_id=STEEL_A, mold_type="a_green_sand", system="pressurized")
    assert [p.id for p in resolver.presets(pressurized)] == ["a_steel_pressurized"]


def test_table_values(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)

    def chart(**inputs: float) -> ProfileQuery:
        return ProfileQuery(
            alloy_id=STEEL_A, mass_basis="casting", pour_time_definition=CHART_A, inputs=inputs
        )

    inside = resolver.table_value("mass_time_chart", chart(mass_kg=55.0), unit="s")
    assert inside is not None
    assert inside.result.value == pytest.approx(16.5)
    assert inside.result.unit == "s"
    assert inside.confidence is Confidence.LOW
    assert [w.code for w in inside.result.warnings] == [WarningCode.LOW_CONFIDENCE]
    assert inside.result.source_keys == (profile_a.source_key("a_mass_time_chart_steel"),)
    outside = resolver.table_value("mass_time_chart", chart(mass_kg=5.0), unit="s")
    assert outside is not None
    assert outside.result.value is None
    assert outside.result.warnings[0].code is WarningCode.OUT_OF_RANGE
    missing = resolver.table_value("mass_time_chart", chart(), unit="s")
    assert missing is not None
    assert missing.result.value is None
    assert "was not given" in missing.result.warnings[0].message
    assert (
        resolver.table_value("mass_time_chart", ProfileQuery(inputs={"mass_kg": 55.0}), unit="s")
        is None
    )
    assert (
        ProfileResolver(None).table_value(
            "mass_time_chart", ProfileQuery(inputs={"mass_kg": 55.0}), unit="s"
        )
        is None
    )
    with pytest.raises(ProfileResolutionError, match="given in 's', but 'kg' was asked for"):
        resolver.table_value("mass_time_chart", chart(mass_kg=55.0), unit="kg")


def test_chart_table_checks_mass_basis_and_pour_time_definition(profile_a: Profile) -> None:
    # The chart is valid only for the mass basis and pour time definition of the method
    # record that names it, as the coefficient s is (ADR 0016, ADR 0017 section 6, rule 11).
    resolver = ProfileResolver(profile_a)
    query = ProfileQuery(alloy_id=STEEL_A, inputs={"mass_kg": 50.0})
    issue = query.model_copy(
        update={"mass_basis": "gross_poured", "pour_time_definition": METHOD_A}
    )
    with pytest.raises(
        ProfileResolutionError,
        match=(
            "mass_time_chart \\(a_mass_time_chart_steel\\) is valid only with "
            f"pour_time_definition '{CHART_A}', but the query has '{METHOD_A}'"
        ),
    ):
        resolver.table_value("mass_time_chart", issue, unit="s")
    wrong_basis = query.model_copy(
        update={"mass_basis": "gross_poured", "pour_time_definition": CHART_A}
    )
    with pytest.raises(
        ProfileResolutionError,
        match="valid only with mass_basis 'casting', but the query has 'gross_poured'",
    ):
        resolver.table_value("mass_time_chart", wrong_basis, unit="s")
    with pytest.raises(ProfileResolutionError, match="valid only with mass_basis 'casting'"):
        resolver.table_value(
            "mass_time_chart", query.model_copy(update={"mass_basis": "gross_poured"}), unit="s"
        )
    with pytest.raises(ProfileResolutionError, match=f"pour_time_definition '{CHART_A}'"):
        resolver.table_value(
            "mass_time_chart",
            query.model_copy(update={"pour_time_definition": METHOD_A}),
            unit="s",
        )

    matching = resolver.table_value(
        "mass_time_chart",
        query.model_copy(update={"mass_basis": "casting", "pour_time_definition": CHART_A}),
        unit="s",
    )
    assert matching is not None
    assert matching.result.value is not None
    assert [w.code for w in matching.result.warnings] == [WarningCode.LOW_CONFIDENCE]

    unknown = resolver.table_value("mass_time_chart", query, unit="s")
    assert unknown is not None
    assert unknown.result.value == matching.result.value
    out_of_range = [w for w in unknown.result.warnings if w.code is WarningCode.OUT_OF_RANGE]
    assert [w.message for w in out_of_range] == [
        f"mass_time_chart is valid only with pour_time_definition '{CHART_A}'; "
        "pour_time_definition was not given, so this was not checked",
        "mass_time_chart is valid only with mass_basis 'casting'; mass_basis was not given, "
        "so this was not checked",
    ]


SECOND_CHART_METHOD = """
[[records]]
kind = "pour_time_method"
id = "a_chart_stopper_to_full"
method = "chart"
start_event = "FICTITIOUS: the ladle stopper opens"
stop_event = "FICTITIOUS: the mold is full"
mass_basis = "casting"
table = "mass_time_chart"
description = "FICTITIOUS second chart method of foundry A."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test fixture value."
"""


def test_chart_table_named_by_several_methods(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    path = profile / "process" / "pour_time.toml"
    path.write_text(path.read_text(encoding="utf-8") + SECOND_CHART_METHOD, encoding="utf-8")
    resolver = ProfileResolver(load(profile))
    query = ProfileQuery(alloy_id=STEEL_A, mass_basis="casting", inputs={"mass_kg": 50.0})
    for method in (CHART_A, "a_chart_stopper_to_full"):
        resolved = resolver.table_value(
            "mass_time_chart",
            query.model_copy(update={"pour_time_definition": method}),
            unit="s",
        )
        assert resolved is not None
        assert resolved.result.value is not None
        assert all(w.code is not WarningCode.OUT_OF_RANGE for w in resolved.result.warnings)
    with pytest.raises(
        ProfileResolutionError,
        match=(
            f"valid only with pour_time_definition one of '{CHART_A}', "
            "'a_chart_stopper_to_full', but the query has"
        ),
    ):
        resolver.table_value(
            "mass_time_chart",
            query.model_copy(update={"pour_time_definition": METHOD_A}),
            unit="s",
        )
    unknown = resolver.table_value("mass_time_chart", query, unit="s")
    assert unknown is not None
    assert any(
        f"one of '{CHART_A}', 'a_chart_stopper_to_full'; pour_time_definition was not given"
        in w.message
        for w in unknown.result.warnings
    )


def test_a_chart_whose_methods_disagree_on_mass_basis(tmp_path: Path) -> None:
    # A draft may load with two methods of one chart on different mass bases (the checker
    # rejects it). Without a pour_time_definition the basis cannot be decided, so it is not
    # checked and a warning says so instead of accepting either basis (rule 11).
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    path = profile / "process" / "pour_time.toml"
    second = SECOND_CHART_METHOD.replace('mass_basis = "casting"', 'mass_basis = "gross_poured"')
    path.write_text(path.read_text(encoding="utf-8") + second, encoding="utf-8")
    resolver = ProfileResolver(load(profile))
    query = ProfileQuery(alloy_id=STEEL_A, inputs={"mass_kg": 50.0})
    ambiguous = (
        "mass_time_chart is named by pour time methods with different mass_basis "
        "('casting', 'gross_poured'); pour_time_definition was not given, so mass_basis was "
        "not checked"
    )
    for basis in (None, "casting", "gross_poured"):
        resolved = resolver.table_value(
            "mass_time_chart", query.model_copy(update={"mass_basis": basis}), unit="s"
        )
        assert resolved is not None
        assert resolved.result.value is not None
        out_of_range = [
            w.message for w in resolved.result.warnings if w.code is WarningCode.OUT_OF_RANGE
        ]
        assert out_of_range == [
            f"mass_time_chart is valid only with pour_time_definition one of '{CHART_A}', "
            "'a_chart_stopper_to_full'; pour_time_definition was not given, so this was not "
            "checked",
            ambiguous,
        ]
    # A named definition decides the basis.
    with pytest.raises(
        ProfileResolutionError,
        match="valid only with mass_basis 'gross_poured', but the query has 'casting'",
    ):
        resolver.table_value(
            "mass_time_chart",
            query.model_copy(
                update={"mass_basis": "casting", "pour_time_definition": "a_chart_stopper_to_full"}
            ),
            unit="s",
        )


PLAIN_TABLE = """
[[tables]]
id = "plain_table"
entry_id = "a_plain_table_steel"
x_quantity = "mass_kg"
x = [10.0, 100.0]
y = [1.0, 2.0]
y_unit = "s"
applies_to = { alloy_family = "cast_steel" }
description = "FICTITIOUS table that no pour time method names."
confidence = "low"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test fixture value."
"""


def test_a_table_no_method_names_has_no_basis_checks(tmp_path: Path) -> None:
    profile = copy_profile(PROFILE_A, tmp_path / "a")
    path = profile / "process" / "pour_time.toml"
    path.write_text(path.read_text(encoding="utf-8") + PLAIN_TABLE, encoding="utf-8")
    resolver = ProfileResolver(load(profile))
    query = ProfileQuery(
        alloy_id=STEEL_A,
        mass_basis="gross_poured",
        pour_time_definition=METHOD_A,
        inputs={"mass_kg": 50.0},
    )
    resolved = resolver.table_value("plain_table", query, unit="s")
    assert resolved is not None
    assert resolved.result.value is not None
    assert all(w.code is not WarningCode.OUT_OF_RANGE for w in resolved.result.warnings)


def test_records_and_materials(profile_a: Profile) -> None:
    resolver = ProfileResolver(profile_a)
    method = resolver.record("a_sqrt_mass_stopper_to_riser")
    assert isinstance(method, PourTimeMethodRecord)
    assert method.mass_basis == "gross_poured"
    assert [record.id for record in resolver.records("pour")] == ["a_pour_001", "a_pour_002"]
    assert resolver.record("missing") is None
    assert resolver.materials is profile_a.materials
    empty = ProfileResolver(None)
    assert empty.record("a_ladle_1") is None
    assert empty.records("ladle") == ()
    assert empty.materials is None


def test_static_conflicts() -> None:
    def entry(entry_id: str, applies_to: dict[str, object]) -> Parameter:
        return Parameter.model_validate(parameter(entry_id=entry_id, applies_to=applies_to))

    families = {"steel_x": AlloyFamily.CAST_STEEL}
    implications = (families.get, {"green": "sand"}.get)
    cases: list[tuple[list[Parameter], int]] = [
        ([entry("a", {"alloy_family": "cast_steel"}), entry("b", {"alloy_id": "steel_x"})], 0),
        ([entry("a", {"mold": "sand"}), entry("b", {"mold_type": "green"})], 0),
        ([entry("a", {"alloy_family": "aluminum"}), entry("b", {"alloy_id": "steel_x"})], 0),
        ([entry("a", {"system": "pressurized"}), entry("b", {"filter": "none"})], 1),
        ([entry("a", {}), entry("b", {})], 1),
        (
            [
                entry("a", {"mass_range_kg": {"min": 0.0, "max": 10.0}}),
                entry("b", {"mass_range_kg": {"min": 10.0, "max": 20.0}}),
            ],
            0,
        ),
        (
            [
                entry("a", {"mass_range_kg": {"min": 0.0, "max": 10.0}}),
                entry("b", {"mass_range_kg": {"min": 5.0, "max": 20.0}}),
            ],
            1,
        ),
        ([entry("a", {"alloy_family": "aluminum"}), entry("b", {"alloy_family": "cast_steel"})], 0),
    ]
    for entries, count in cases:
        found = applies_to_conflicts(entries, implications)  # type: ignore[arg-type]
        assert len(found) == count, entries
    # A third entry that is more specific than both and matches whenever both match
    # resolves the pair; one that does not cover every such query does not.
    pair = [entry("e1", {"alloy_family": "cast_steel"}), entry("e2", {"mold": "sand"})]
    covered = [*pair, entry("e3", {"alloy_family": "cast_steel", "mold": "sand"})]
    assert applies_to_conflicts(covered, implications) == ()  # type: ignore[arg-type]
    via_ids = [
        entry("e1", {"alloy_id": "steel_x"}),
        entry("e2", {"mold_type": "green"}),
        entry("e3", {"alloy_id": "steel_x", "mold_type": "green"}),
    ]
    assert applies_to_conflicts(via_ids, implications) == ()  # type: ignore[arg-type]
    # A query with only the family and the class matches e1 and e2 below but not e3.
    needs_ids = [*pair, entry("e3", {"alloy_id": "steel_x", "mold_type": "green"})]
    assert len(applies_to_conflicts(needs_ids, implications)) == 1  # type: ignore[arg-type]
    narrower = [
        *pair,
        entry("e3", {"alloy_family": "cast_steel", "mold": "sand", "filter": "none"}),
    ]
    assert len(applies_to_conflicts(narrower, implications)) == 1  # type: ignore[arg-type]
    other_value = [*pair, entry("e3", {"alloy_family": "aluminum", "mold": "sand"})]
    assert len(applies_to_conflicts(other_value, implications)) == 1  # type: ignore[arg-type]
    massed = [
        entry("e1", {"alloy_family": "cast_steel", "mass_range_kg": {"min": 0.0, "max": 10.0}}),
        entry("e2", {"mold": "sand", "mass_range_kg": {"min": 5.0, "max": 20.0}}),
    ]
    wide: dict[str, object] = {
        "alloy_family": "cast_steel",
        "mold": "sand",
        "mass_range_kg": {"min": 5.0, "max": 10.0},
    }
    short = {**wide, "mass_range_kg": {"min": 6.0, "max": 10.0}}
    assert applies_to_conflicts([*massed, entry("e3", wide)], implications) == ()  # type: ignore[arg-type]
    assert len(applies_to_conflicts([*massed, entry("e3", short)], implications)) == 1  # type: ignore[arg-type]
    unmassed = [*pair, entry("e3", short)]
    assert len(applies_to_conflicts(unmassed, implications)) == 1  # type: ignore[arg-type]

    overlap = applies_to_conflicts(cases[6][0], implications)  # type: ignore[arg-type]
    assert overlap[0].message == "overlapping mass_range_kg within one key set"
    other_id = Parameter.model_validate(parameter(id="other", entry_id="c"))
    assert applies_to_conflicts([entry("a", {}), other_id], implications) == ()  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Several foundries (ADR 0017 section 7)
# ---------------------------------------------------------------------------


FOREIGN_IDS: dict[str, dict[str, str]] = {
    "fictitious_foundry_a": {"alloy_id": "fictitious_steel_b", "mold_type": "b_no_bake"},
    "fictitious_foundry_b": {"alloy_id": "fictitious_steel_a", "mold_type": "a_green_sand"},
}
"""Per profile, ids that exist only in the other fixture profile."""


def _queries(profile: Profile) -> Iterator[ProfileQuery]:
    alloys = [None, *(m for m in profile.materials if profile.alloy_family(m) is not None)]
    molds = [None, *(record.id for record in profile.records_of("mold"))]
    methods = [None, *(record.id for record in profile.records_of("pour_time_method"))]
    for alloy_id in alloys:
        for mold_type in molds:
            for system in (None, "unpressurized", "pressurized", "naturally_pressurized"):
                for filter_use in (None, "required", "none"):
                    for mass in (None, 10.0, 60.0, 500.0):
                        for method in methods:
                            inputs = {} if mass is None else {"mass_kg": mass, "h_eff_m": 0.25}
                            yield ProfileResolver(profile).expand(
                                ProfileQuery(
                                    alloy_id=alloy_id,
                                    alloy_family=AlloyFamily.CAST_STEEL
                                    if alloy_id is None
                                    else None,
                                    mold_type=mold_type,
                                    system=system,
                                    filter=filter_use,
                                    pour_time_definition=method,
                                    inputs=inputs,
                                )
                            )


@pytest.mark.parametrize(("own", "other"), [("a", "b"), ("b", "a")])
def test_resolving_under_one_profile_never_returns_the_other(
    profile_a: Profile, profile_b: Profile, own: str, other: str
) -> None:
    profiles = {"a": profile_a, "b": profile_b}
    mine, theirs = profiles[own], profiles[other]
    resolver = ProfileResolver(mine)
    their_values = {entry.value for entry in theirs.parameters} - {
        entry.value for entry in mine.parameters
    }
    their_entries = {entry.entry_key for entry in theirs.entries} - {
        entry.entry_key for entry in mine.entries
    }
    their_materials = set(theirs.materials) - set(mine.materials)
    assert their_values
    assert their_entries
    assert their_materials

    ids = {entry.id for profile in profiles.values() for entry in profile.parameters}
    tables = {table.id for profile in profiles.values() for table in profile.tables}
    presets = {item.id for profile in profiles.values() for item in profile.presets}
    units = {entry.id: entry.unit for profile in profiles.values() for entry in profile.parameters}
    table_units = {t.id: t.y_unit for profile in profiles.values() for t in profile.tables}

    refused: list[str] = []

    def resolve_all(query: ProfileQuery) -> list[Resolved[Any] | None]:
        found: list[Resolved[Any] | None] = []
        for name in ids:
            try:
                found.append(resolver.parameter(name, query, unit=units[name]))
            except ProfileResolutionError as error:
                refused.append(str(error))
        for name in tables:
            try:
                found.append(resolver.table_value(name, query, unit=table_units[name]))
            except ProfileResolutionError as error:
                refused.append(str(error))
        found.extend(resolver.preset(name, query) for name in presets)
        return found

    seen = 0
    for query in _queries(mine):
        for resolved in resolve_all(query):
            if resolved is None:
                continue
            seen += 1
            assert all(theirs.id not in key for key in resolved.result.source_keys)
            assert all(mine.id in key for key in resolved.result.source_keys if "profile:" in key)
            assert resolved.result.value not in their_values
            for item in (resolved.entry, *(entry for _, entry in resolved.overridden)):
                assert any(item is entry for entry in mine.entries)
                assert not any(item is entry for entry in theirs.entries)
        for item in resolver.presets(query):
            assert item in mine.presets
    assert seen > 0
    # Only a pour time definition the query does not use may refuse a value.
    assert all("is valid only with pour_time_definition" in message for message in refused)
    for key, foreign in FOREIGN_IDS[mine.id].items():
        with pytest.raises(ProfileResolutionError, match="is not a"):
            resolver.expand(ProfileQuery.model_validate({key: foreign}))
    for kind in ("ladle", "basin", "mold", "pour_time_method", "pour", "sleeve", "filter", "chill"):
        assert all(record.id not in their_entries for record in resolver.records(kind))
    for record_id in their_entries:
        assert resolver.record(record_id) is None
    assert resolver.materials is not None
    assert not their_materials & set(resolver.materials)


# ---------------------------------------------------------------------------
# Graded tables (issue #711): lookups by grade and half-open dimension range
# ---------------------------------------------------------------------------

GRADED_ROWS = [
    {"grade": "fx1", "dimension_min_m": 0.0, "dimension_max_m": 0.01, "value": 0.0005},
    {"grade": "fx1", "dimension_min_m": 0.01, "dimension_max_m": 0.016, "value": 0.0007},
    {"grade": "fx2", "dimension_min_m": 0.0, "dimension_max_m": 0.01, "value": 0.0009},
    {"grade": "fx2", "dimension_min_m": 0.02, "dimension_max_m": 0.04, "value": 0.0013},
]
"""FICTITIOUS rows of a graded table: two made-up grades, every number made up."""

GRADED_TOML = """# FICTITIOUS graded table: made-up grades, every number made up.
[[graded_tables]]
id = "fictitious_tolerance"
unit = "m"
description = "FICTITIOUS graded table."
confidence = "medium"
origin = "foundry_practice"
author = "FX"
date = "2026-12-01"
reason = "FICTITIOUS test value."
rows = [
  { grade = "fx1", dimension_min_m = 0.0, dimension_max_m = 0.01, value = 0.0005 },
  { grade = "fx1", dimension_min_m = 0.01, dimension_max_m = 0.016, value = 0.0007 },
  { grade = "fx2", dimension_min_m = 0.0, dimension_max_m = 0.01, value = 0.0009 },
  { grade = "fx2", dimension_min_m = 0.02, dimension_max_m = 0.04, value = 0.0013 },
]
"""


def graded(**changes: object) -> dict[str, object]:
    return {"id": "fictitious_tolerance", "unit": "m", "rows": GRADED_ROWS, **PRACTICE, **changes}


def with_graded_table(tmp_path: Path, text: str = GRADED_TOML) -> Path:
    """A draft copy of profile B with ``text`` as ``protected/fictitious.toml``."""
    profile = copy_profile(PROFILE_B, tmp_path / "b")
    (profile / "protected").mkdir()
    (profile / "protected" / "fictitious.toml").write_text(text, encoding="utf-8")
    return profile


def test_a_linear_table_cannot_hold_a_dimension_lookup() -> None:
    """The reproduction of issue #711: a linear table has no dimension axis."""
    with pytest.raises(ValueError, match="unknown x_quantity 'nominal_dimension_m'"):
        ProfileTable.model_validate(
            {
                "id": "chart",
                "x_quantity": "nominal_dimension_m",
                "x": [0.01, 0.016],
                "y": [0.0005, 0.0007],
                "y_unit": "m",
                **PRACTICE,
            }
        )


def test_graded_table_entries() -> None:
    table = GradedTable.model_validate(graded())
    assert table.entry_key == "fictitious_tolerance"
    assert table.grades == ("fx1", "fx2")
    row = table.row("fx1", 0.013)
    assert row is not None
    assert row.value == 0.0007
    assert table.row("fx2", 0.015) is None  # a gap between rows
    assert table.row("fx3", 0.005) is None
    unbounded = [{"grade": "fx1", "dimension_min_m": 0.0, "dimension_max_m": math.inf, "value": 1}]
    assert GradedTable.model_validate(graded(rows=unbounded)).row("fx1", 1e3) is not None
    for changes, message in (
        ({"rows": []}, "at least 1"),
        ({"unit": "degC"}, "not an SI unit"),
        ({"origin": "foundry_calibration"}, "accepted on parameters only"),
        ({"applies_to": {}}, "Extra inputs are not permitted"),
        ({"entry_id": "x"}, "Extra inputs are not permitted"),
        ({"rows": [{**GRADED_ROWS[0], "grade": " "}]}, "must not be blank"),
        ({"rows": [{**GRADED_ROWS[0], "value": math.nan}]}, "must be a finite number"),
        ({"rows": [{**GRADED_ROWS[0], "value": "1"}]}, "must be a number"),
        ({"rows": [{**GRADED_ROWS[0], "dimension_min_m": -0.001}]}, "must not be negative"),
        ({"rows": [{**GRADED_ROWS[0], "dimension_min_m": math.inf}]}, "must be a finite number"),
        (
            {"rows": [{**GRADED_ROWS[0], "dimension_max_m": 0.0}]},
            "dimension_max_m 0.0 m must be above dimension_min_m 0.0 m",
        ),
        (
            {"rows": [{**GRADED_ROWS[0], "dimension_max_m": math.nan}]},
            "dimension_max_m nan m must be above dimension_min_m 0.0 m",
        ),
        (
            {"rows": [*GRADED_ROWS, {**GRADED_ROWS[1], "dimension_min_m": 0.015}]},
            "rows of grade 'fx1' overlap: [0.01, 0.016) m and [0.015, 0.016) m",
        ),
        (
            {"rows": [*GRADED_ROWS, GRADED_ROWS[0]]},
            "rows of grade 'fx1' overlap: [0.0, 0.01) m and [0.0, 0.01) m",
        ),
    ):
        with pytest.raises(ValueError, match=re.escape(message)):
            GradedTable.model_validate(graded(**changes))


def test_graded_tables_belong_in_protected_only(tmp_path: Path) -> None:
    profile = with_graded_table(tmp_path)
    loaded = load(profile)
    assert [table.id for table in loaded.graded_tables] == ["fictitious_tolerance"]
    assert loaded.graded_tables[0] in loaded.entries
    assert loaded.paths["fictitious_tolerance"] == profile / "protected" / "fictitious.toml"
    shutil.copy(profile / "protected" / "fictitious.toml", profile / "process" / "graded.toml")
    with pytest.raises(ProfileLoadError, match=re.escape("[[graded_tables]] does not belong")):
        load(profile)


def test_graded_table_ids_must_be_unique(tmp_path: Path) -> None:
    profile = with_graded_table(tmp_path)
    (profile / "protected" / "second.toml").write_text(GRADED_TOML, encoding="utf-8")
    with pytest.raises(ProfileLoadError, match="entry id 'fictitious_tolerance' is already used"):
        load(profile)


def test_graded_value_is_a_lookup_never_interpolated(tmp_path: Path) -> None:
    profile = load(with_graded_table(tmp_path))
    resolver = ProfileResolver(profile)
    resolved = resolver.graded_value(
        "fictitious_tolerance", grade="fx1", dimension_m=0.013, unit="m"
    )
    assert resolved is not None
    # The row value, not 0.0006 interpolated between the rows.
    assert (resolved.result.value, resolved.result.unit) == (0.0007, "m")
    assert resolved.layer is ResolutionLayer.PROFILE
    assert resolved.entry is profile.graded_tables[0]
    assert resolved.overridden == ()
    assert resolved.result.source_keys == (profile.source_key("fictitious_tolerance"),)
    # Profile B is a draft, so the value warns.
    assert [w.code for w in resolved.result.warnings] == [WarningCode.LOW_CONFIDENCE]
    # Rows are half-open: the lower bound is in the row, the upper bound in the next one.
    for grade, dimension_m, value in (
        ("fx1", 0.0, 0.0005),
        ("fx1", 0.00999, 0.0005),
        ("fx1", 0.01, 0.0007),
        ("fx2", 0.02, 0.0013),
    ):
        found = resolver.graded_value(
            "fictitious_tolerance", grade=grade, dimension_m=dimension_m, unit="m"
        )
        assert found is not None
        assert found.result.value == value, (grade, dimension_m)


@pytest.mark.parametrize(
    ("grade", "dimension_m", "unit", "message"),
    [
        (
            "fx1",
            0.016,
            "m",
            "fictitious_tolerance: dimension 0.016 m of grade 'fx1' is outside every row "
            "([0.0, 0.01) m, [0.01, 0.016) m); a graded table is never extrapolated",
        ),
        (
            "fx2",
            0.015,
            "m",
            "fictitious_tolerance: dimension 0.015 m of grade 'fx2' is outside every row "
            "([0.0, 0.01) m, [0.02, 0.04) m); a graded table is never extrapolated",
        ),
        (
            "fx3",
            0.005,
            "m",
            "fictitious_tolerance: grade 'fx3' is not in the table; its grades are fx1, fx2",
        ),
        ("fx1", -0.001, "m", "dimension_m must be a finite number not below 0, not -0.001"),
        ("fx1", math.nan, "m", "dimension_m must be a finite number not below 0, not nan"),
        ("fx1", math.inf, "m", "dimension_m must be a finite number not below 0, not inf"),
        ("fx1", True, "m", "dimension_m must be a finite number not below 0, not True"),
        # A str is not a number, and an int too large for a float is not a finite one: both
        # are a ProfileResolutionError, not the TypeError or OverflowError of math.isfinite.
        ("fx1", "0.005", "m", "dimension_m must be a finite number not below 0, not '0.005'"),
        pytest.param(
            "fx1",
            10**400,
            "m",
            f"dimension_m must be a finite number not below 0, not {10**400}",
            id="int-too-large-for-a-float",
        ),
        pytest.param(
            "fx1",
            -(10**400),
            "m",
            f"dimension_m must be a finite number not below 0, not {-(10**400)}",
            id="negative-int-too-large-for-a-float",
        ),
        # An int with more digits than Python turns into a str (4300 by default) is not
        # written into the message, as its repr would raise a ValueError.
        pytest.param(
            "fx1",
            10**5000,
            "m",
            "dimension_m must be a finite number not below 0, not an int too large to show",
            id="int-too-large-to-show",
        ),
        (
            "fx1",
            0.005,
            "mm",
            "fictitious_tolerance (fictitious_tolerance) is given in 'm', but 'mm' was asked for",
        ),
    ],
)
def test_graded_value_outside_every_row_or_grade_is_an_error(
    tmp_path: Path, grade: str, dimension_m: float, unit: str, message: str
) -> None:
    resolver = ProfileResolver(load(with_graded_table(tmp_path)))
    with pytest.raises(ProfileResolutionError, match=re.escape(message)):
        resolver.graded_value(
            "fictitious_tolerance", grade=grade, dimension_m=dimension_m, unit=unit
        )


def test_graded_value_without_the_table_is_none(tmp_path: Path, profile_a: Profile) -> None:
    for resolver in (ProfileResolver(None), ProfileResolver(profile_a)):
        assert (
            resolver.graded_value("fictitious_tolerance", grade="fx1", dimension_m=0.005, unit="m")
            is None
        )
    # A linear table of that id is not a graded table, and the other way round.
    resolver = ProfileResolver(load(with_graded_table(tmp_path)))
    assert resolver.table_value("fictitious_tolerance", ProfileQuery(), unit="m") is None


def test_graded_value_carries_the_provenance_warnings(tmp_path: Path) -> None:
    text = GRADED_TOML.replace('confidence = "medium"', 'confidence = "low"').replace(
        'reason = "FICTITIOUS test value."',
        'reason = "FICTITIOUS test value."\nsource = "TODO(source)"',
    )
    profile = load(with_graded_table(tmp_path, text))
    resolved = ProfileResolver(profile).graded_value(
        "fictitious_tolerance", grade="fx2", dimension_m=0.03, unit="m"
    )
    assert resolved is not None
    assert resolved.confidence is Confidence.LOW
    assert sorted(w.code for w in resolved.result.warnings) == sorted(
        [WarningCode.MISSING_SOURCE, WarningCode.LOW_CONFIDENCE, WarningCode.LOW_CONFIDENCE]
    )
