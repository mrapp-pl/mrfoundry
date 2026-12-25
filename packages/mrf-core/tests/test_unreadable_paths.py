"""Folders and files of a profile that cannot be read are errors that name them.

Issue #1962: a folder that cannot be listed is not an empty one. Issue #1884: a folder that
cannot be checked is not a missing one, also on Python 3.14, where ``Path.exists``, ``is_file``
and ``is_dir`` return ``False`` for every error. Issue #1793: an integer with too many digits
and a file name that is not UTF-8 are errors that name the file.

The refusals are simulated (the superuser and Windows do not follow chmod); the tests with
chmod run for a normal user. The profiles are the fictitious fixtures.
"""

import errno
import os
import shutil
import stat
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from mrfoundry.core.constants import ConstantsLoadError, load_constants, load_constants_file
from mrfoundry.core.materials import (
    MaterialLoadError,
    load_material_file,
    load_materials,
    material_files,
    unloaded_layer_paths,
)
from mrfoundry.core.materials_check import check_materials
from mrfoundry.core.path_checks import PathReadError
from mrfoundry.core.profile import (
    ProfileLoadError,
    canonical_file_hash,
    load_manifest,
    load_profile,
    profile_content_hash,
    profile_data_files,
    read_profile_refs,
    unexpected_profile_paths,
)
from mrfoundry.core.profile_check import CheckReport, check_profile, main, release_profile

REPO_ROOT = Path(__file__).resolve().parents[3]
PROFILES = REPO_ROOT / "tests" / "fixtures" / "profiles"
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"
PUBLIC_CONSTANTS = REPO_ROOT / "data" / "constants"
PUBLIC_REFS = REPO_ROOT / "docs" / "theory" / "refs.bib"

CANNOT_LIST = "cannot list directory: "
CANNOT_CHECK = "cannot check whether it is a directory: "

Refuse = Callable[[Path], None]


def _is_below(path: Path, folders: set[Path]) -> bool:
    return not folders.isdisjoint((path, *path.parents))


@pytest.fixture
def refuse_listing(monkeypatch: pytest.MonkeyPatch) -> Refuse:
    """Make a folder as after ``chmod 0``: it cannot be listed and nothing in it looked up."""
    refused: set[Path] = set()
    scandir, path_stat = os.scandir, Path.stat

    def refusing_scandir(path: Path) -> object:
        if _is_below(Path(path), refused):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return scandir(path)

    def refusing_stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if _is_below(path.parent, refused):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return path_stat(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(os, "scandir", refusing_scandir)
    monkeypatch.setattr(Path, "stat", refusing_stat)
    return refused.add


@pytest.fixture
def refuse_check(monkeypatch: pytest.MonkeyPatch) -> Refuse:
    """Simulate the checks of Python 3.14; the function returned makes a path uncheckable."""
    refused: set[Path] = set()
    path_stat = Path.stat

    def refusing_stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path in refused:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return path_stat(path, follow_symlinks=follow_symlinks)

    def mode(path: Path, follow_symlinks: bool = True) -> int:
        try:
            return path.stat(follow_symlinks=follow_symlinks).st_mode
        except (OSError, ValueError):
            return 0

    def exists(path: Path, *, follow_symlinks: bool = True) -> bool:
        return mode(path, follow_symlinks) != 0

    monkeypatch.setattr(Path, "stat", refusing_stat)
    monkeypatch.setattr(Path, "exists", exists)
    monkeypatch.setattr(Path, "is_file", lambda path: stat.S_ISREG(mode(path)))
    monkeypatch.setattr(Path, "is_dir", lambda path: stat.S_ISDIR(mode(path)))
    monkeypatch.setattr(Path, "is_symlink", lambda path: stat.S_ISLNK(mode(path, False)))
    return refused.add


def copy_profile(name: str, target: Path) -> Path:
    shutil.copytree(PROFILES / name, target)
    return target


@pytest.fixture
def draft(tmp_path: Path) -> Path:
    return copy_profile("fictitious_foundry_b", tmp_path / "b")


@pytest.fixture
def released(tmp_path: Path) -> Path:
    return copy_profile("fictitious_foundry_a", tmp_path / "a")


def check(profile: Path, constants_dir: Path = PUBLIC_CONSTANTS) -> CheckReport:
    return check_profile(
        profile, PUBLIC_REFS, public_materials_dir=PUBLIC_MATERIALS, constants_dir=constants_dir
    )


def denied(path: Path, message: str) -> str:
    error = PermissionError(errno.EACCES, "Permission denied", str(path))
    return f"{path}: {message}{error}"


# ---------------------------------------------------------------------------
# A folder that cannot be listed (#1962)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["fictitious_foundry_a", "fictitious_foundry_b"])
@pytest.mark.parametrize(
    "relative", ["process", "measurements", "catalogs/sleeves", "catalogs", "materials"]
)
def test_a_folder_of_a_profile_that_cannot_be_listed_is_one_error(
    tmp_path: Path, refuse_listing: Refuse, name: str, relative: str
) -> None:
    profile = copy_profile(name, tmp_path / "profile")
    folder = profile / relative
    folder.mkdir(exist_ok=True)
    refuse_listing(folder)

    with pytest.raises(ProfileLoadError) as info:
        load_profile(profile, public_materials_dir=PUBLIC_MATERIALS)
    assert str(info.value) == denied(folder, CANNOT_LIST)
    with pytest.raises(ProfileLoadError) as info:
        profile_content_hash(profile)
    assert str(info.value) == denied(folder, CANNOT_LIST)
    # Not also: the content changed after release, or an entry of the folder is missing.
    assert check(profile).errors == [denied(folder, CANNOT_LIST)]


@pytest.mark.parametrize("relative", ["stray", "stray/deep", "process/nested", "materials/nested"])
def test_a_folder_that_could_hide_a_misplaced_file_is_one_error(
    draft: Path, refuse_listing: Refuse, relative: str
) -> None:
    folder = draft / relative
    folder.mkdir(parents=True)
    (folder / "misplaced.toml").write_text("", encoding="utf-8")
    refuse_listing(folder)

    with pytest.raises(ProfileLoadError) as info:
        load_profile(draft, public_materials_dir=PUBLIC_MATERIALS)
    assert str(info.value) == denied(folder, CANNOT_LIST)
    with pytest.raises(ProfileLoadError) as info:
        profile_content_hash(draft)
    assert str(info.value) == denied(folder, CANNOT_LIST)
    assert check(draft).errors == [denied(folder, CANNOT_LIST)]


def test_the_checker_goes_on_with_the_other_folders(draft: Path, refuse_listing: Refuse) -> None:
    refuse_listing(draft / "catalogs" / "sleeves")
    refuse_listing(draft / "stray")
    (draft / "stray").mkdir()
    (draft / "misplaced.toml").write_text("", encoding="utf-8")
    broken = draft / "process" / "broken.toml"
    broken.write_text("garbage = [", encoding="utf-8")

    errors = check(draft).errors
    assert denied(draft / "catalogs" / "sleeves", CANNOT_LIST) in errors
    assert denied(draft / "stray", CANNOT_LIST) in errors
    assert any(error.startswith(f"{draft / 'misplaced.toml'}: ") for error in errors)
    assert any(error.startswith(f"{broken}: invalid TOML") for error in errors)
    assert len(errors) == 4


def test_the_listing_functions_name_the_folder(draft: Path, refuse_listing: Refuse) -> None:
    refuse_listing(draft / "process")
    refuse_listing(draft / "materials")
    for find in (profile_data_files, unexpected_profile_paths):
        with pytest.raises(ProfileLoadError) as info:
            find(draft)
        assert info.value.path == draft / "process"
    for find_materials in (material_files, unloaded_layer_paths):
        # An OSError, so that a caller that handles only those reports it as before.
        with pytest.raises(PathReadError) as listing:
            find_materials(draft / "materials")
        assert listing.value.path == draft / "materials"


@pytest.mark.parametrize("name", ["process", "catalogs"])
def test_a_linked_folder_that_cannot_be_listed_is_reported_once(
    tmp_path: Path, draft: Path, refuse_listing: Refuse, name: str
) -> None:
    """A linked section is searched too (#2220), so it can fail to be listed there."""
    folder = draft / name
    folder.rename(tmp_path / "elsewhere")
    try:
        folder.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    except (OSError, NotImplementedError) as error:  # Windows without the privilege
        pytest.skip(f"symbolic links cannot be created: {error}")
    refuse_listing(folder)
    with pytest.raises(ProfileLoadError) as info:
        unexpected_profile_paths(draft)
    assert str(info.value) == denied(folder, CANNOT_LIST)
    assert [error for error in check(draft).errors if str(folder) in error] == [
        denied(folder, CANNOT_LIST)
    ]


def test_a_profile_with_an_unlisted_folder_is_not_released(
    draft: Path, refuse_listing: Refuse
) -> None:
    before = (draft / "profile.toml").read_bytes()
    refuse_listing(draft / "process")
    report = release_profile(draft, PUBLIC_REFS, public_materials_dir=PUBLIC_MATERIALS)
    assert denied(draft / "process", CANNOT_LIST) in report.errors
    assert (draft / "profile.toml").read_bytes() == before


def test_a_materials_folder_that_cannot_be_listed_is_an_error(
    draft: Path, refuse_listing: Refuse
) -> None:
    materials = draft / "materials"
    refuse_listing(materials)
    with pytest.raises(MaterialLoadError) as info:
        load_materials(PUBLIC_MATERIALS, materials)
    assert str(info.value) == denied(materials, CANNOT_LIST)
    for public_dir in (PUBLIC_MATERIALS, None):  # merged with the public layer, and alone
        report = check_materials(materials, PUBLIC_REFS, public_layer=False, public_dir=public_dir)
        assert report.errors == [denied(materials, CANNOT_LIST)]


def test_a_constants_folder_that_cannot_be_listed_is_an_error(
    tmp_path: Path, draft: Path, refuse_listing: Refuse
) -> None:
    constants = tmp_path / "constants"
    constants.mkdir()
    assert len(load_constants(constants)) == 0
    refuse_listing(constants)
    with pytest.raises(ConstantsLoadError) as info:
        load_constants(constants)
    assert str(info.value) == denied(constants, CANNOT_LIST)
    assert check(draft, constants).errors == [denied(constants, CANNOT_LIST)]


# ---------------------------------------------------------------------------
# A path that cannot be checked, with the methods of Python 3.14 (#1884)
# ---------------------------------------------------------------------------


def test_a_profile_folder_that_cannot_be_checked_does_not_look_missing(
    draft: Path, refuse_check: Refuse
) -> None:
    refuse_check(draft)
    with pytest.raises(ProfileLoadError) as info:
        load_manifest(draft)
    assert str(info.value) == denied(draft, CANNOT_CHECK)
    assert check(draft).errors == [denied(draft, CANNOT_CHECK)]


@pytest.mark.parametrize("relative", ["process", "catalogs/sleeves", "materials"])
def test_a_section_that_cannot_be_checked_is_not_left_out(
    draft: Path, refuse_check: Refuse, relative: str
) -> None:
    folder = draft / relative
    refuse_check(folder)
    with pytest.raises(ProfileLoadError) as info:
        load_profile(draft, public_materials_dir=PUBLIC_MATERIALS)
    assert str(info.value) == denied(folder, CANNOT_CHECK)
    with pytest.raises(ProfileLoadError) as info:
        profile_content_hash(draft)
    assert str(info.value) == denied(folder, CANNOT_CHECK)
    assert check(draft).errors == [denied(folder, CANNOT_CHECK)]


def test_a_manifest_that_cannot_be_checked_is_one_error(draft: Path, refuse_check: Refuse) -> None:
    refuse_check(draft / "profile.toml")
    assert check(draft).errors == [denied(draft / "profile.toml", "cannot read file: ")]


def test_a_refs_bib_that_cannot_be_checked_is_not_left_out(
    released: Path, refuse_check: Refuse
) -> None:
    refs = released / "refs.bib"
    assert refs.exists()
    refuse_check(refs)
    expected = denied(refs, "cannot read BibTeX file: ")
    with pytest.raises(ProfileLoadError) as info:
        read_profile_refs(released)
    assert str(info.value) == expected
    for omit in (False, True):
        with pytest.raises(ProfileLoadError) as info:
            profile_content_hash(released, omit_refs_not_a_regular_file=omit)
        assert str(info.value) == expected
    assert check(released).errors == [expected]


def test_a_material_file_that_cannot_be_checked_is_one_error(
    draft: Path, refuse_check: Refuse
) -> None:
    # As in a materials folder that can be listed but not entered (chmod 444).
    materials = draft / "materials"
    path = min(materials.glob("*.toml"))
    refuse_check(path)
    expected = denied(path, "cannot read file: ")
    assert check(draft).errors == [expected]
    report = check_materials(
        materials, PUBLIC_REFS, public_layer=False, public_dir=PUBLIC_MATERIALS
    )
    assert report.errors == [expected]
    with pytest.raises(MaterialLoadError) as info:
        load_materials(PUBLIC_MATERIALS, materials)
    assert str(info.value) == expected


def test_a_misnamed_material_file_that_cannot_be_checked_is_reported_as_misnamed(
    draft: Path, refuse_check: Refuse
) -> None:
    path = draft / "materials" / "STEEL.TOML"
    path.write_text("", encoding="utf-8")
    refuse_check(path)
    problems: list[PathReadError] = []
    assert unloaded_layer_paths(draft / "materials", on_error=problems.append) == (path,)
    assert problems == []


def test_a_dataset_that_cannot_be_checked_does_not_look_missing(
    released: Path, refuse_check: Refuse
) -> None:
    (dataset,) = (released / "measurements").glob("*.toml")
    refuse_check(dataset)
    errors = check(released).errors
    assert denied(dataset, "cannot read file: ") in errors
    assert not [error for error in errors if "does not exist" in error]


@pytest.mark.parametrize("kind", ["materials", "constants"])
def test_a_layer_that_cannot_be_checked_does_not_look_missing(
    tmp_path: Path, refuse_check: Refuse, kind: str
) -> None:
    refuse_check(tmp_path)
    if kind == "constants":
        with pytest.raises(ConstantsLoadError) as constants_info:
            load_constants(tmp_path)
        assert str(constants_info.value) == denied(tmp_path, CANNOT_CHECK)
        return
    with pytest.raises(MaterialLoadError) as info:
        load_materials(PUBLIC_MATERIALS, tmp_path)
    assert str(info.value) == denied(tmp_path, CANNOT_CHECK)
    assert check_materials(tmp_path, PUBLIC_REFS).errors == [denied(tmp_path, CANNOT_CHECK)]


# ---------------------------------------------------------------------------
# The same with real permissions
# ---------------------------------------------------------------------------


@pytest.fixture
def close() -> Iterator[Refuse]:
    """``chmod 0`` for a folder, undone at the end of the test."""
    if sys.platform == "win32" or os.geteuid() == 0:  # mypy knows sys.platform, not os.name
        pytest.skip("Windows and the superuser do not follow chmod")
    closed: list[Path] = []

    def close_folder(folder: Path) -> None:
        folder.chmod(0)
        closed.append(folder)

    yield close_folder
    for folder in closed:
        folder.chmod(0o700)


@pytest.mark.parametrize("relative", ["process", "catalogs", "materials", "stray"])
def test_a_closed_folder_is_one_error(
    draft: Path, close: Refuse, capsys: pytest.CaptureFixture[str], relative: str
) -> None:
    folder = draft / relative
    folder.mkdir(exist_ok=True)
    close(folder)
    with pytest.raises(ProfileLoadError) as info:
        load_profile(draft, public_materials_dir=PUBLIC_MATERIALS)
    assert str(info.value) == denied(folder, CANNOT_LIST)
    assert main(["--path", str(draft)], root=REPO_ROOT) == 1
    lines = capsys.readouterr().err.splitlines()
    errors = [line for line in lines if line.startswith("error: ")]
    assert errors == [f"error: {denied(folder, CANNOT_LIST)}"]


def test_a_profile_in_a_closed_folder_does_not_look_missing(draft: Path, close: Refuse) -> None:
    close(draft.parent)
    assert check(draft).errors == [denied(draft, CANNOT_CHECK)]


# ---------------------------------------------------------------------------
# Errors that did not name the file (#1793)
# ---------------------------------------------------------------------------

_TOO_MANY_DIGITS = "9" * (sys.int_info.default_max_str_digits + 1)
_TOO_MANY_HEX_DIGITS = "0x" + "f" * (sys.int_info.default_max_str_digits + 1)


def test_an_integer_with_too_many_digits_is_an_error_that_names_the_file(tmp_path: Path) -> None:
    path = tmp_path / "long.toml"
    path.write_text(f"x = {_TOO_MANY_DIGITS}\n", encoding="utf-8")
    loaders: tuple[tuple[Callable[[Path], object], type[Exception]], ...] = (
        (load_constants_file, ConstantsLoadError),
        (load_material_file, MaterialLoadError),
        (canonical_file_hash, ProfileLoadError),
    )
    for load, error_type in loaders:
        with pytest.raises(error_type) as info:
            load(path)
        assert str(info.value).startswith(f"{path}: invalid TOML value: Exceeds the limit")
        assert isinstance(info.value.__cause__, ValueError)


@pytest.mark.parametrize("digits", [_TOO_MANY_DIGITS, _TOO_MANY_HEX_DIGITS])
def test_a_profile_with_a_too_long_integer_names_the_file(draft: Path, digits: str) -> None:
    path = draft / "process" / "long.toml"
    path.write_text(f"x = {digits}\n", encoding="utf-8")
    message = f"{path}: invalid TOML value: Exceeds the limit"
    with pytest.raises(ProfileLoadError) as info:
        profile_content_hash(draft)
    assert str(info.value).startswith(message)
    errors = check(draft).errors
    assert [error for error in errors if error.startswith(message)]
    assert all(error.startswith(f"{path}: ") for error in errors)


@pytest.mark.skipif(sys.platform != "linux", reason="other systems refuse such a file name")
def test_a_file_name_that_is_not_utf8_is_an_error_that_names_the_file(draft: Path) -> None:
    source = next((draft / "process").glob("*.toml"))
    path = draft / "process" / os.fsdecode(b"bad\xff.toml")
    source.rename(path)
    expected = f"{path}: the file name is not valid UTF-8, so it has no content hash; rename it"
    with pytest.raises(ProfileLoadError) as info:
        load_profile(draft, public_materials_dir=PUBLIC_MATERIALS)
    assert str(info.value) == expected
    with pytest.raises(ProfileLoadError) as info:
        profile_content_hash(draft)
    assert str(info.value) == expected
    assert check(draft).errors == [expected]
