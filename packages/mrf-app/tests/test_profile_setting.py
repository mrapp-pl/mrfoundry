"""The remembered foundry profile directory (:mod:`mrfoundry.app.profile_setting`).

Tested on a temporary ``QSettings`` INI file with the fictitious profiles of
``tests/fixtures/profiles`` that the ``mrf profile`` tests use.
"""

import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from mrfoundry.app.profile_setting import (
    PROFILE_DIR_SETTINGS_KEY,
    ProfileProblem,
    check_profile_setting,
    clear_profile_dir,
    load_profile_dir,
    save_profile_dir,
)
from mrfoundry.core.profile import MANIFEST_FILE, profile_content_hash

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
PROFILE_A = FIXTURES / "fictitious_foundry_a"
PROFILE_B = FIXTURES / "fictitious_foundry_b"
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"


def _settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


def test_nothing_stored(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    assert load_profile_dir(settings) is None
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.directory is None
    assert check.profile is None
    assert check.problem is ProfileProblem.NOT_SET
    assert not check.ok
    assert not check.is_draft


def test_a_value_that_is_not_a_path_reads_as_nothing_stored(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    for value in ("", "   ", 42, ["a", "b"]):
        settings.setValue(PROFILE_DIR_SETTINGS_KEY, value)
        assert load_profile_dir(settings) is None


def test_the_stored_directory_survives_a_new_settings_object(tmp_path: Path) -> None:
    stored = save_profile_dir(_settings(tmp_path), PROFILE_A)
    assert stored == PROFILE_A.resolve()
    assert load_profile_dir(_settings(tmp_path)) == PROFILE_A.resolve()


def test_a_relative_path_is_stored_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(FIXTURES)
    settings = _settings(tmp_path)
    save_profile_dir(settings, Path("fictitious_foundry_a"))
    assert load_profile_dir(settings) == PROFILE_A.resolve()


def test_a_path_with_a_nul_character_is_stored_absolute(tmp_path: Path) -> None:
    # No file system accepts this path. On POSIX resolving it raises ValueError, so the path
    # is only made absolute; on Windows resolving it does not raise and gives the same path.
    nul_dir = tmp_path.resolve() / "a\x00b"
    settings = _settings(tmp_path)
    assert save_profile_dir(settings, nul_dir) == nul_dir
    assert settings.value(PROFILE_DIR_SETTINGS_KEY) == str(nul_dir)
    assert load_profile_dir(_settings(tmp_path)) == nul_dir


def test_a_path_that_is_not_utf8_is_not_stored_and_logs_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # ``os.fsdecode`` makes the lone surrogate U+DCFF of the byte 0xFF, which UTF-8 never
    # holds. The directory is not created, as not every file system accepts such a name.
    directory = tmp_path / "prof\udcff"
    settings = _settings(tmp_path)

    with caplog.at_level("WARNING", logger="mrfoundry.app.profile_setting"):
        assert save_profile_dir(settings, directory) is None

    assert load_profile_dir(settings) is None
    [record] = caplog.records
    message = record.getMessage()
    assert record.levelname == "WARNING"
    assert "prof\\udcff" in message  # the escape, so that a UTF-8 log can hold it
    assert PROFILE_DIR_SETTINGS_KEY in message
    message.encode("utf-8")

    # A directory stored before stays.
    assert save_profile_dir(settings, PROFILE_A) == PROFILE_A.resolve()
    assert save_profile_dir(settings, directory) is None
    assert load_profile_dir(settings) == PROFILE_A.resolve()
    assert load_profile_dir(_settings(tmp_path)) == PROFILE_A.resolve()


@pytest.mark.skipif(sys.platform != "linux", reason="needs a file name that is not UTF-8")
def test_a_symlink_to_a_path_that_is_not_utf8_is_stored_as_given(tmp_path: Path) -> None:
    directory = tmp_path.resolve() / "prof\udcff"
    shutil.copytree(PROFILE_A, directory)
    link = tmp_path.resolve() / "link"
    link.symlink_to(directory, target_is_directory=True)

    assert save_profile_dir(_settings(tmp_path), link) == link

    settings = _settings(tmp_path)
    assert load_profile_dir(settings) == link
    assert check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS).ok


def test_a_path_with_characters_outside_ascii_is_stored(tmp_path: Path) -> None:
    directory = (tmp_path / "wa\u0142 \U0001f600").resolve()
    assert save_profile_dir(_settings(tmp_path), directory) == directory
    assert load_profile_dir(_settings(tmp_path)) == directory


def test_a_stored_valid_profile_loads(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    save_profile_dir(settings, PROFILE_A)
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.ok
    assert check.problem is None
    assert check.message == ""
    assert check.directory == PROFILE_A.resolve()
    assert check.profile is not None
    assert check.profile.id == "fictitious_foundry_a"
    assert not check.is_draft


def test_a_stored_draft_profile_loads_with_the_draft_flag(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    save_profile_dir(settings, PROFILE_B)
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.ok
    assert check.profile is not None
    assert check.profile.id == "fictitious_foundry_b"
    assert check.is_draft


def test_a_stored_directory_that_no_longer_exists(tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    settings = _settings(tmp_path)
    save_profile_dir(settings, profile)
    shutil.rmtree(profile)
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.problem is ProfileProblem.MISSING_DIRECTORY
    assert check.directory == profile.resolve()
    assert check.profile is None
    assert str(profile.resolve()) in check.message
    assert not check.is_draft


def test_a_stored_path_that_is_a_file_is_not_a_directory(tmp_path: Path) -> None:
    file = tmp_path / "profile.toml"
    file.write_text("", encoding="utf-8")
    settings = _settings(tmp_path)
    stored = save_profile_dir(settings, file)
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.problem is ProfileProblem.NOT_A_DIRECTORY
    assert check.profile is None
    assert check.message == f"{stored}: not a directory"
    assert "does not exist" not in check.message


def test_a_stored_path_that_does_not_exist_is_a_missing_directory(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    stored = save_profile_dir(settings, tmp_path / "no_such_profile")
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.problem is ProfileProblem.MISSING_DIRECTORY
    assert check.profile is None
    assert check.message == f"{stored}: profile directory does not exist"


def test_a_stored_directory_that_cannot_be_checked_gives_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    save_profile_dir(settings, PROFILE_A)

    def _denied(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "stat", _denied)
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.problem is ProfileProblem.MISSING_DIRECTORY
    assert check.profile is None
    assert "Permission denied" in check.message


def test_a_stored_directory_that_fails_to_load_gives_the_reason(tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    (profile / MANIFEST_FILE).write_text("this is = not [valid toml", encoding="utf-8")
    settings = _settings(tmp_path)
    save_profile_dir(settings, profile)
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.problem is ProfileProblem.LOAD_ERROR
    assert check.profile is None
    assert check.directory == profile.resolve()
    assert MANIFEST_FILE in check.message
    assert not check.is_draft


def test_a_deeply_nested_manifest_gives_a_load_error(tmp_path: Path) -> None:
    # the TOML parser recurses once per "[", so this exceeds the recursion limit
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    (profile / MANIFEST_FILE).write_text("a = " + "[" * 200_000, encoding="utf-8")
    settings = _settings(tmp_path)
    save_profile_dir(settings, profile)
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.problem is ProfileProblem.LOAD_ERROR
    assert check.profile is None
    assert check.directory == profile.resolve()
    assert check.message


def test_a_released_profile_changed_after_release_gives_the_reason(tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    path = profile / "process" / "pouring_temperature.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("value = 1888.0", "value = 1889.0"), encoding="utf-8")
    assert profile_content_hash(profile) != profile_content_hash(PROFILE_A)
    settings = _settings(tmp_path)
    save_profile_dir(settings, profile)
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.problem is ProfileProblem.LOAD_ERROR
    assert "content_hash" in check.message


def test_a_directory_without_a_manifest_gives_the_reason(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    settings = _settings(tmp_path)
    save_profile_dir(settings, empty)
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.problem is ProfileProblem.LOAD_ERROR
    assert check.message


def test_clear_forgets_the_directory(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    save_profile_dir(settings, PROFILE_A)
    clear_profile_dir(settings)
    assert load_profile_dir(settings) is None
    assert load_profile_dir(_settings(tmp_path)) is None
    check = check_profile_setting(settings, public_materials_dir=PUBLIC_MATERIALS)
    assert check.problem is ProfileProblem.NOT_SET


def _settings_that_cannot_be_written(folder: Path) -> QSettings:
    """Settings that hold :data:`PROFILE_B` in their file, which then cannot be written.

    The file is written and read, then its folder is replaced by a regular file. This fails
    for every user, root included, unlike a read-only folder.
    """
    if folder.is_file():
        folder.unlink()
    folder.mkdir()
    save_profile_dir(_settings(folder), PROFILE_B)
    settings = _settings(folder)
    assert settings.allKeys()  # read the file before its folder goes away
    shutil.rmtree(folder)
    folder.write_bytes(b"")
    return settings


def test_a_settings_file_that_cannot_be_written_logs_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    folder = tmp_path / "config"
    path = folder / "settings.ini"

    # Fresh settings per change: their status keeps the first error, so reusing one object
    # would let a later call log because of an earlier failure.
    changes: list[Callable[[QSettings], object]] = [
        lambda settings: save_profile_dir(settings, PROFILE_A),
        clear_profile_dir,
    ]
    for change in changes:
        settings = _settings_that_cannot_be_written(folder)
        caplog.clear()
        with caplog.at_level("WARNING", logger="mrfoundry.app.profile_setting"):
            change(settings)  # returns normally, so the window keeps working
        [record] = caplog.records
        assert record.levelname == "WARNING"
        assert path.as_posix() in record.getMessage()  # Qt names files with "/"
        assert PROFILE_DIR_SETTINGS_KEY in record.getMessage()
        assert not path.exists()


def test_a_write_after_a_temporary_failure_logs_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """One ``QSettings`` for the session, as in the window: it keeps reporting the failure."""
    folder = tmp_path / "config"
    path = folder / "settings.ini"
    settings = _settings_that_cannot_be_written(folder)
    with caplog.at_level("WARNING", logger="mrfoundry.app.profile_setting"):
        save_profile_dir(settings, PROFILE_A)
    assert len(caplog.records) == 1

    folder.unlink()  # the folder can be written again, e.g. a full disk was freed
    folder.mkdir()
    caplog.clear()
    with caplog.at_level("WARNING", logger="mrfoundry.app.profile_setting"):
        # Fresh settings share the unsaved changes of ``settings``, so read the file itself.
        save_profile_dir(settings, PROFILE_B)
        assert PROFILE_B.name in path.read_text()
        clear_profile_dir(settings)
        assert PROFILE_B.name not in path.read_text()
    assert caplog.records == []

    shutil.rmtree(folder)  # it fails again
    folder.write_bytes(b"")
    with caplog.at_level("WARNING", logger="mrfoundry.app.profile_setting"):
        save_profile_dir(settings, PROFILE_A)
    [record] = caplog.records
    assert path.as_posix() in record.getMessage()
    assert "AccessError" in record.getMessage()


def test_a_settings_file_that_can_be_written_logs_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = _settings(tmp_path)
    with caplog.at_level("WARNING", logger="mrfoundry.app.profile_setting"):
        save_profile_dir(settings, PROFILE_A)
        clear_profile_dir(settings)
    assert caplog.records == []
