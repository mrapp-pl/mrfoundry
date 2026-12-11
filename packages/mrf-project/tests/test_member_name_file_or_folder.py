"""An entry name that is both a file and a folder is rejected (issue #805).

``input/a.stl`` next to ``input/a.stl/b.stl`` are two ZIP entries, but no file system
can extract both: ``input/a.stl`` would have to be a file and a folder at once. The
names are compared after the same case folding, NFC normalization and trailing dot
or space removal as in the letter case check, so ``cad/a`` next to ``cad/A/x.step``
is rejected too.
"""

import unicodedata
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
from mrfoundry.project.paths import validate_member_names_file_or_folder

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
MODEL_PATH = "input/model.stl"

CLASHES = [
    pytest.param("input/a.stl", "input/a.stl/b.stl", id="same-case"),
    pytest.param("cad/a", "cad/A/x.step", id="case-folded"),
]


def _project() -> Project:
    return Project(
        name="File or folder test",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=0.001),
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )


def _both_named(file_name: str, folder_user: str) -> str:
    return f"{file_name!r}.*{folder_user!r}"


@pytest.mark.parametrize(("file_name", "folder_user"), CLASHES)
@pytest.mark.parametrize("folder_first", [False, True])
def test_loading_a_name_that_is_a_file_and_a_folder_is_rejected(
    tmp_path: Path, file_name: str, folder_user: str, folder_first: bool
) -> None:
    path = tmp_path / "part.mrcast"
    save_project(_project(), path, {MODEL_PATH: b"solid model"})
    with zipfile.ZipFile(path, "a") as archive:
        order = [folder_user, file_name] if folder_first else [file_name, folder_user]
        for name in order:
            archive.writestr(name, b"data")

    with pytest.raises(UnsafeArchiveError, match=_both_named(file_name, folder_user)):
        load_project(path)


@pytest.mark.parametrize(("file_name", "folder_user"), CLASHES)
@pytest.mark.parametrize("folder_first", [False, True])
def test_saving_a_name_that_is_a_file_and_a_folder_is_rejected_without_a_temporary_file(
    tmp_path: Path, file_name: str, folder_user: str, folder_first: bool
) -> None:
    path = tmp_path / "part.mrcast"
    order = [folder_user, file_name] if folder_first else [file_name, folder_user]
    files = {MODEL_PATH: b"solid model"} | {name: b"data" for name in order}

    with pytest.raises(UnsafeArchiveError, match=_both_named(file_name, folder_user)):
        save_project(_project(), path, files)

    assert list(tmp_path.iterdir()) == []


def test_loading_a_file_next_to_a_directory_entry_of_the_same_name_is_rejected(
    tmp_path: Path,
) -> None:
    path = tmp_path / "part.mrcast"
    save_project(_project(), path, {MODEL_PATH: b"solid model"})
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("input/a.stl", b"data")
        archive.writestr(zipfile.ZipInfo("input/A.STL/"), b"")

    with pytest.raises(UnsafeArchiveError, match=_both_named("input/a.stl", "input/A.STL/")):
        load_project(path)


@pytest.mark.parametrize(
    ("file_name", "folder_user"),
    [
        pytest.param("cad/a", "cad/a./x.step", id="trailing-dot"),
        pytest.param("cad/a", "cad/a /x.step", id="trailing-space"),
        pytest.param(
            unicodedata.normalize("NFC", "cad/é"),
            unicodedata.normalize("NFD", "cad/É/x.step"),
            id="nfc-nfd",
        ),
        pytest.param("results/x", "results/X/deep/er/r.npz", id="deeper-folder"),
    ],
)
def test_a_folder_that_a_file_system_treats_as_the_file_is_rejected(
    file_name: str, folder_user: str
) -> None:
    with pytest.raises(UnsafeArchiveError, match=_both_named(file_name, folder_user)):
        validate_member_names_file_or_folder([file_name, folder_user])
    with pytest.raises(UnsafeArchiveError, match=_both_named(file_name, folder_user)):
        validate_member_names_file_or_folder([folder_user, file_name])


@pytest.mark.parametrize(
    "names",
    [
        pytest.param(["input/a.stl", "input/a.stl2/b.stl"], id="longer-component"),
        pytest.param(["input/a", "input/ab/c.stl"], id="prefix-of-component"),
        pytest.param(["input/", "input/a.stl", "input/b/", "input/b/c.stl"], id="directories"),
        pytest.param(["cad/x/a.step", "cad/X/b.step"], id="shared-folder-any-case"),
        pytest.param(["input/a.stl", "cad/a.stl/b.step"], id="other-data-directory"),
    ],
)
def test_names_that_are_only_files_or_only_folders_are_accepted(names: list[str]) -> None:
    validate_member_names_file_or_folder(names)


def test_a_file_next_to_a_folder_with_a_similar_name_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "part.mrcast"
    files = {MODEL_PATH: b"solid model", "cad/a.step": b"a", "cad/a/b.step": b"b"}

    save_project(_project(), path, files)

    assert dict(load_project(path).files) == files


def test_a_deep_name_is_checked_in_linear_time() -> None:
    # Near the 65 535-byte name limit; storing every folder prefix as a string would
    # need about 1 GB for one such name (review of issue #805).
    deep_folder = "input/" + "a/" * 32_000
    names = [deep_folder + "x.stl", deep_folder + "y.stl", deep_folder.removesuffix("/")]

    with pytest.raises(UnsafeArchiveError, match="is a file, but archive entry"):
        validate_member_names_file_or_folder(names)
    validate_member_names_file_or_folder(names[:2])
