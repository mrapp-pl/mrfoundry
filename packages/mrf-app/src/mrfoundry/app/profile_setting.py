"""The foundry profile directory the user works with (ADR 0017), remembered in ``QSettings``.

The directory is stored under one key, like the recent projects in
:mod:`mrfoundry.app.recent_projects`. The functions here are plain logic over a ``QSettings``;
:mod:`mrfoundry.app.main_window_profile` (File > Foundry profile) uses them.

:func:`check_profile_setting` loads the stored directory with
:func:`mrfoundry.core.profile.load_profile`, with the public materials passed explicitly as
``mrf profile`` does (:mod:`mrfoundry.app.cli_profile`), and never raises for a profile that
cannot be loaded: the result names the problem instead, so the window can show it. A draft
profile loads; :attr:`ProfileSettingCheck.is_draft` tells the caller to show a warning.

A stored value that is not a non-empty string (for example written by hand or by another
version) reads as nothing stored, and so does a damaged entry that PySide cannot read (see
:func:`mrfoundry.app.recent_projects.read_setting`). The module imports neither VTK nor any widget.

A path that is not valid UTF-8 (possible on Linux) is not stored, and a warning names it:
``QSettings`` would silently store the path of another directory (see
:func:`mrfoundry.app.recent_projects.is_storable_path`).

When a change cannot be written to the settings file (for example a read-only configuration
folder or a full disk), a warning names the file and the key. The functions still return
normally: ``QSettings`` keeps the change in memory for the rest of the session, but it is lost
at the next start. A change written after an earlier failure logs nothing, although the
``QSettings`` object keeps reporting that failure (see :func:`_sync`). A file that cannot be
parsed is not a failure of the write: Qt writes over it, dropping the lines it cannot read.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from PySide6.QtCore import QSettings

from mrfoundry.app.path_checks import path_exists, path_is_dir
from mrfoundry.app.recent_projects import is_storable_path, printable_path, read_setting
from mrfoundry.core.profile import Profile, ProfileLoadError, load_profile

__all__ = [
    "PROFILE_DIR_SETTINGS_KEY",
    "ProfileProblem",
    "ProfileSettingCheck",
    "check_profile_setting",
    "clear_profile_dir",
    "load_profile_dir",
    "profile_dir_to_store",
    "save_profile_dir",
]

PROFILE_DIR_SETTINGS_KEY: Final = "profile/directory"
"""QSettings key that stores the chosen foundry profile directory."""

_log = logging.getLogger(__name__)


class ProfileProblem(StrEnum):
    """Why the stored profile directory gave no profile."""

    NOT_SET = "not_set"
    """No profile directory is stored."""
    MISSING_DIRECTORY = "missing_directory"
    """The stored path does not exist or cannot be checked (moved, deleted or unreachable)."""
    NOT_A_DIRECTORY = "not_a_directory"
    """The stored path exists but is not a directory (for example the profile's ``.toml`` file)."""
    LOAD_ERROR = "load_error"
    """The directory exists but :func:`~mrfoundry.core.profile.load_profile` failed."""


@dataclass(frozen=True)
class ProfileSettingCheck:
    """The result of :func:`check_profile_setting`.

    Exactly one of ``profile`` and ``problem`` is set. ``message`` explains the problem in
    English (the load error text for :attr:`ProfileProblem.LOAD_ERROR`) and is empty when the
    profile loaded.
    """

    directory: Path | None
    """The stored directory, or ``None`` when nothing is stored."""
    profile: Profile | None = None
    problem: ProfileProblem | None = None
    message: str = ""

    @property
    def ok(self) -> bool:
        """Whether the stored profile loaded."""
        return self.profile is not None

    @property
    def is_draft(self) -> bool:
        """Whether the loaded profile is a draft; ``False`` when no profile loaded."""
        return self.profile is not None and self.profile.is_draft


def load_profile_dir(settings: QSettings) -> Path | None:
    """Return the profile directory stored in ``settings``, or ``None`` when there is none.

    A relative value (only written by hand) is taken relative to the current directory, as in
    :mod:`mrfoundry.app.recent_projects`. Whether the directory still exists is not checked
    here, so reading the setting never touches the file system.
    """
    value = read_setting(settings, PROFILE_DIR_SETTINGS_KEY)
    if not isinstance(value, str) or not value.strip():
        return None
    return Path(value).absolute()


def profile_dir_to_store(path: Path) -> Path | None:
    """Return what :func:`save_profile_dir` stores for ``path``; ``None`` if it cannot be stored."""
    stored = _resolved(path)
    return stored if is_storable_path(stored) else None


def save_profile_dir(settings: QSettings, path: Path) -> Path | None:
    """Store ``path`` as the chosen profile directory in ``settings``; return what was stored.

    The path is stored resolved (absolute when it cannot be resolved or stored that way). It is
    not checked to be a profile: :func:`check_profile_setting` does that. A path that cannot be
    stored unchanged is not stored: a warning is logged, the directory stored before stays, and
    the result is ``None``.
    """
    stored = _resolved(path)
    if not is_storable_path(stored):
        _log.warning(
            "the profile directory %s is not stored (%s): its path is not valid UTF-8",
            printable_path(stored),
            PROFILE_DIR_SETTINGS_KEY,
        )
        return None
    settings.setValue(PROFILE_DIR_SETTINGS_KEY, str(stored))
    _sync(settings, stored)
    return stored


def clear_profile_dir(settings: QSettings) -> None:
    """Forget the chosen profile directory in ``settings``."""
    settings.remove(PROFILE_DIR_SETTINGS_KEY)
    _sync(settings, None)


def check_profile_setting(
    settings: QSettings, *, public_materials_dir: Path
) -> ProfileSettingCheck:
    """Load the profile directory stored in ``settings``.

    ``public_materials_dir`` is the public ``data/materials`` the profile's materials load on
    top of, as for :func:`~mrfoundry.core.profile.load_profile`. Never raises for a missing or
    invalid profile; the result names the problem.
    """
    directory = load_profile_dir(settings)
    if directory is None:
        return ProfileSettingCheck(
            None, problem=ProfileProblem.NOT_SET, message="no profile directory is chosen"
        )
    try:
        is_dir = path_is_dir(directory)
        exists = is_dir or path_exists(directory)
    except OSError as error:  # for example no permission on a parent or an unreachable share
        return ProfileSettingCheck(
            directory, problem=ProfileProblem.MISSING_DIRECTORY, message=str(error)
        )
    if not is_dir:
        if exists:
            return ProfileSettingCheck(
                directory,
                problem=ProfileProblem.NOT_A_DIRECTORY,
                message=f"{directory}: not a directory",
            )
        return ProfileSettingCheck(
            directory,
            problem=ProfileProblem.MISSING_DIRECTORY,
            message=f"{directory}: profile directory does not exist",
        )
    try:
        profile = load_profile(directory, public_materials_dir=public_materials_dir)
    except (ProfileLoadError, OSError, ValueError, RecursionError) as error:
        # ValueError covers a TOML integer with more digits than Python converts and a profile
        # data file whose name is not valid UTF-8, as in ``cli_profile``; a TOML file or a
        # ``refs.bib`` whose content is not UTF-8 is a ProfileLoadError naming the file.
        # RecursionError is only a safety net for a recursion elsewhere: ``mrf-core`` reports a
        # TOML file nested too deeply as its own load error (ProfileLoadError) naming the file
        return ProfileSettingCheck(directory, problem=ProfileProblem.LOAD_ERROR, message=str(error))
    return ProfileSettingCheck(directory, profile=profile)


def _sync(settings: QSettings, stored: Path | None) -> None:
    """Write ``settings`` to its file; log a warning when ``stored`` did not reach it.

    ``stored`` is the directory just saved, or ``None`` after clearing it. The status of a
    ``QSettings`` object keeps its first error for the life of the object, so after a
    temporary failure (for example a full disk that is freed later) it reports the error for
    every later write too. When it is not ``NoError``, fresh settings on the same file decide.
    For an INI file Qt shares the unsaved changes between all ``QSettings`` objects on one
    file, and the fresh object tries to write the ones still pending again when it is
    created, so its status tells whether this write reached the file; reading the directory
    back cannot tell, as it gives the shared unsaved value. Where nothing is shared (the
    Windows registry writes each value at once), the read-back does: the warning is logged
    when the fresh settings report an error or a different directory.
    """
    settings.sync()
    if settings.status() == QSettings.Status.NoError:
        return
    check = QSettings(settings.fileName(), settings.format())
    status = check.status()
    if status == QSettings.Status.NoError and load_profile_dir(check) == stored:
        return
    if status == QSettings.Status.NoError:
        status = settings.status()
    _log.warning(
        "the settings file %s reports %s after saving the profile directory (%s); "
        "the change may be lost at the next start",
        settings.fileName(),
        status.name,
        PROFILE_DIR_SETTINGS_KEY,
    )


def _resolved(path: Path) -> Path:
    """Return ``path`` resolved, or only made absolute when it cannot be resolved or stored.

    Resolving fails, for example, on a symlink loop (``OSError`` or ``RuntimeError``) and on
    a path with a NUL character (``ValueError`` on POSIX). A symlink can resolve to a path that
    is not valid UTF-8; its own path names the same directory and can be stored.
    """
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return path.absolute()
    return resolved if is_storable_path(resolved) else path.absolute()
