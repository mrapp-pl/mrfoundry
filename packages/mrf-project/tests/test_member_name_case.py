"""Entry names that differ only in letter case are rejected (issue #432).

``input/A.stl`` and ``input/a.stl`` are two ZIP entries but one file on a
case-insensitive file system (Windows, the default macOS volume).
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


def test_names_that_differ_in_more_than_case_are_accepted() -> None:
    validate_member_names_distinct_case(
        ["project.json", "provenance.json", "input/a.stl", "input/b.stl", "cad/a.stl"]
    )


def test_names_that_differ_in_more_than_case_still_load(tmp_path: Path) -> None:
    path = tmp_path / "part.mrcast"
    files = {MODEL_PATH: b"solid upper", "cad/a.step": b"step"}
    save_project(_project(), path, files)

    assert load_project(path).files == files
