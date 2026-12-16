"""Entry names that differ only in letter case are rejected (issue #432).

``input/A.stl`` and ``input/a.stl`` are two ZIP entries but one file on a
case-insensitive file system (Windows, the default macOS volume). The same holds
for names that differ only in Unicode normalization (NFC or NFD, issue #754).
"""

import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.project import (
    CastingModelRef,
    Project,
    UnsafeArchiveError,
    load_project,
    save_project,
)
from mrfoundry.project.paths import validate_member_names_distinct_case

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
MODEL_PATH = "input/A.stl"


def _project() -> Project:
    return Project(
        name="Case test",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=0.001),
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )


def test_loading_an_archive_with_names_that_differ_only_in_case_is_rejected(
    tmp_path: Path,
) -> None:
    path = tmp_path / "part.mrcast"
    save_project(_project(), path, {MODEL_PATH: b"solid upper"})
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("input/a.stl", b"solid lower")

    with pytest.raises(UnsafeArchiveError, match="differ only in letter case"):
        load_project(path)


def test_saving_files_that_differ_only_in_case_is_rejected_without_a_temporary_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "part.mrcast"
    files = {MODEL_PATH: b"solid upper", "input/a.stl": b"solid lower"}

    with pytest.raises(UnsafeArchiveError, match="differ only in letter case"):
        save_project(_project(), path, files)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("input/A.stl", "input/a.stl"),
        ("cad/Part.STEP", "cad/part.step"),
        ("results/DISTANCE_field_001.npz", "results/distance_field_001.npz"),
        # str.casefold, not str.lower: "ß" folds to "ss".
        ("input/Straße.stl", "input/STRASSE.stl"),
    ],
)
def test_names_equal_after_case_folding_are_rejected(first: str, second: str) -> None:
    with pytest.raises(UnsafeArchiveError, match="differ only in letter case"):
        validate_member_names_distinct_case([first, second])


# Issue #1127: full case folding maps "ß" to "ss", so these two names are refused as
# one. Whether Windows and the default macOS volume fold them together is not settled
# (TODO(source)); the comparison is kept on purpose either way, since a needless
# refusal is safer than one entry overwriting the other on extraction.
ESZETT_NAME = "input/straße.stl"
DOUBLE_S_NAME = "input/strasse.stl"


@pytest.mark.parametrize(
    ("first", "second"), [(ESZETT_NAME, DOUBLE_S_NAME), (DOUBLE_S_NAME, ESZETT_NAME)]
)
def test_eszett_and_double_s_names_collide(first: str, second: str) -> None:
    with pytest.raises(UnsafeArchiveError, match="differ only in letter case") as err:
        validate_member_names_distinct_case([first, second])

    assert repr(first) in str(err.value)
    assert repr(second) in str(err.value)


def test_saving_eszett_and_double_s_names_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "part.mrcast"
    files = {ESZETT_NAME: b"solid eszett", DOUBLE_S_NAME: b"solid double s"}

    with pytest.raises(UnsafeArchiveError, match="differ only in letter case"):
        save_project(_project(), path, files)

    assert list(tmp_path.iterdir()) == []


def test_names_that_differ_in_more_than_case_are_accepted() -> None:
    validate_member_names_distinct_case(
        ["project.json", "provenance.json", "input/a.stl", "input/b.stl", "cad/a.stl"]
    )


def test_names_that_differ_in_more_than_case_still_load(tmp_path: Path) -> None:
    path = tmp_path / "part.mrcast"
    files = {MODEL_PATH: b"solid upper", "cad/a.step": b"step"}
    save_project(_project(), path, files)

    assert load_project(path).files == files


# Issue #754: the default macOS volume (APFS, HFS+) treats the NFC and NFD forms of a
# name as one file, for example "é" as U+00E9 and as "e" followed by U+0301.
NFC_CAD_NAME = "cad/\u00e9.step"
NFD_CAD_NAME = "cad/e\u0301.step"


def test_saving_files_that_differ_only_in_unicode_normalization_is_rejected(
    tmp_path: Path,
) -> None:
    path = tmp_path / "part.mrcast"
    files = {MODEL_PATH: b"solid", NFC_CAD_NAME: b"nfc", NFD_CAD_NAME: b"nfd"}

    with pytest.raises(UnsafeArchiveError, match="differ only in Unicode normalization") as err:
        save_project(_project(), path, files)

    assert repr(NFC_CAD_NAME) in str(err.value)
    assert repr(NFD_CAD_NAME) in str(err.value)
    assert list(tmp_path.iterdir()) == []


def test_loading_an_archive_with_names_that_differ_only_in_unicode_normalization_is_rejected(
    tmp_path: Path,
) -> None:
    path = tmp_path / "part.mrcast"
    save_project(_project(), path, {MODEL_PATH: b"solid", NFC_CAD_NAME: b"nfc"})
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(NFD_CAD_NAME, b"nfd")

    with pytest.raises(UnsafeArchiveError, match="differ only in Unicode normalization") as err:
        load_project(path)

    assert repr(NFC_CAD_NAME) in str(err.value)
    assert repr(NFD_CAD_NAME) in str(err.value)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (NFC_CAD_NAME, NFD_CAD_NAME),
        (NFD_CAD_NAME, NFC_CAD_NAME),
        # Normalization and letter case together: "É" (U+00C9) and "e" + U+0301.
        ("cad/\u00c9.step", NFD_CAD_NAME),
        # Same letter case, although str.casefold alone already equates them:
        # "ǰ" (U+01F0) and "j" + U+030C.
        ("cad/\u01f0.step", "cad/j\u030c.step"),
        # Canonical caseless match with U+0345 (combining Greek ypogegrammeni).
        ("cad/\u1fb4\u0301.step", "cad/\u03ac\u0301\u03b9.step"),
        # A normalized directory component, not only the file name.
        ("cad/\u00e9/part.step", "cad/e\u0301/part.step"),
    ],
)
def test_names_equal_after_nfc_and_case_folding_are_rejected(first: str, second: str) -> None:
    with pytest.raises(UnsafeArchiveError, match="differ only in Unicode normalization"):
        validate_member_names_distinct_case([first, second])


@pytest.mark.parametrize("name", [NFC_CAD_NAME, NFD_CAD_NAME])
def test_a_single_name_in_either_normalization_form_still_loads(tmp_path: Path, name: str) -> None:
    path = tmp_path / "part.mrcast"
    files = {MODEL_PATH: b"solid", name: b"step"}
    save_project(_project(), path, files)

    assert load_project(path).files == files
