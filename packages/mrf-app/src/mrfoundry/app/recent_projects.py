"""The list of recently used projects behind File > Open recent.

The list holds the ``.mrcast`` files the user opened, created or saved, newest first, and is
stored in ``QSettings`` under one key, like the language in :mod:`mrfoundry.app.languages`.
The functions here are plain logic over a ``QSettings``; the menu is created by
:mod:`mrfoundry.app.main_window_menus` and filled by :mod:`mrfoundry.app.main_window_recent`.

Paths are stored resolved, and two entries name the same project when their paths are
equal (on Windows also ignoring the letter case, as the file system does), so a project is
listed once. A removed path also matches an entry equal to it as given, as a stored entry
need not equal its own resolution (see :func:`remove_recent_project`). Only a newly added or
removed path is resolved: reading the list does not touch the file system, so a stored
project on an unreachable network drive cannot stall the window.

A stored value that is not a list of paths (for example written by hand or by another
version) is ignored: the list then reads as empty or keeps only its valid entries, and never
raises, not even for a damaged entry that PySide cannot read (see :func:`read_setting`).

A path that is not valid UTF-8 (possible on Linux) is not stored, and a warning names it:
``QSettings`` would silently store the path of another file (see :func:`is_storable_path`).

When a change cannot be written to the settings file (for example a read-only configuration
folder or a full disk), a warning names the file and the key. The functions still return
normally: ``QSettings`` keeps the change in memory for the rest of the session, but it is lost
at the next start. A change written after an earlier failure logs nothing, although the
``QSettings`` object keeps reporting that failure (see :func:`_sync`). A file that cannot be
parsed is not a failure of the write: Qt writes over it, dropping the lines it cannot read.
"""

import logging
import os
from pathlib import Path
from typing import Final

from PySide6.QtCore import QSettings

RECENT_PROJECTS_SETTINGS_KEY: Final = "files/recent_projects"
"""QSettings key that stores the list of recent projects."""

MAX_RECENT_PROJECTS: Final = 8
"""How many projects File > Open recent lists (a user interface choice)."""

_log = logging.getLogger(__name__)


def read_setting(settings: QSettings, key: str) -> object:
    """Return the value stored under ``key``, or ``None`` when it is missing or unreadable.

    PySide raises ``RuntimeError`` for a damaged entry that holds a Python object. Qt reads
    the entries of a section together, so the error of one key can come up at the first read
    of another one, and only there: a second read gives the value of ``key`` itself.
    """
    try:
        return settings.value(key)
    except RuntimeError:
        try:
            return settings.value(key)
        except RuntimeError:
            return None


def is_storable_path(path: Path) -> bool:
    """Tell whether ``QSettings`` keeps ``path`` as it is.

    Python holds each byte of a file name that is not valid UTF-8 as a lone surrogate. Qt
    drops or replaces it without an error, so the stored text would name another file.
    """
    try:
        str(path).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def printable_path(path: Path) -> str:
    """Return ``path`` for a log message, with each lone surrogate written as an escape."""
    return str(path).encode("utf-8", "backslashreplace").decode("utf-8")


def load_recent_projects(settings: QSettings) -> list[Path]:
    """Return the recent projects stored in ``settings``, newest first.

    Entries that are not non-empty strings are skipped, duplicates are kept once (the newest)
    and the list is cut to :data:`MAX_RECENT_PROJECTS`. Whether the files still exist is not
    checked here.
    """
    value = read_setting(settings, RECENT_PROJECTS_SETTINGS_KEY)
    # An INI file reads a list of one string back as that string.
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list):
        return []
    paths = [Path(item).absolute() for item in items if isinstance(item, str) and item.strip()]
    return _unique(paths)[:MAX_RECENT_PROJECTS]


def add_recent_project(settings: QSettings, path: Path) -> list[Path]:
    """Put ``path`` at the top of the recent projects in ``settings``; return the new list.

    The path is stored resolved (see :func:`_resolved` for the exceptions). An earlier entry
    for the same file is removed, and the oldest entries beyond :data:`MAX_RECENT_PROJECTS` are
    dropped. A path that cannot be stored unchanged is left out with a warning, and the other
    entries stay.
    """
    entries = _storable([_resolved(path), *load_recent_projects(settings)])
    paths = _unique(entries)[:MAX_RECENT_PROJECTS]
    _store(settings, paths)
    return paths


def remove_recent_project(settings: QSettings, path: Path) -> list[Path]:
    """Remove ``path`` from the recent projects in ``settings``; return the new list.

    An entry is removed when it names ``path`` as given (made absolute) or resolved. A stored
    entry need not equal its own resolution: its folder can have become a symlink since it
    was added, or a hand-edited entry can hold ``..``. File > Open recent removes a missing
    project with the entry as listed, so that entry must match even when it no longer
    resolves to itself.
    """
    keys = {_key(path.absolute()), _key(_resolved(path))}
    entries = [entry for entry in load_recent_projects(settings) if _key(entry) not in keys]
    paths = _storable(entries)
    _store(settings, paths)
    return paths


def clear_recent_projects(settings: QSettings) -> None:
    """Empty the list of recent projects in ``settings``."""
    settings.remove(RECENT_PROJECTS_SETTINGS_KEY)
    _sync(settings, [])


def _storable(paths: list[Path]) -> list[Path]:
    """Return ``paths`` without those that cannot be stored unchanged; warn about each.

    A stored entry can be one of them too: a relative entry (only written by hand) is made
    absolute with the current directory, whose name need not be valid UTF-8.
    """
    storable: list[Path] = []
    for path in paths:
        if is_storable_path(path):
            storable.append(path)
        else:
            _log.warning(
                "the project %s is not stored in the recent projects (%s): "
                "its path is not valid UTF-8",
                printable_path(path),
                RECENT_PROJECTS_SETTINGS_KEY,
            )
    return storable


def _store(settings: QSettings, paths: list[Path]) -> None:
    if paths:
        settings.setValue(RECENT_PROJECTS_SETTINGS_KEY, [str(path) for path in paths])
    else:
        settings.remove(RECENT_PROJECTS_SETTINGS_KEY)
    _sync(settings, paths)


def _sync(settings: QSettings, paths: list[Path]) -> None:
    """Write ``settings`` to its file; log a warning when ``paths`` did not reach it.

    The status of a ``QSettings`` object keeps its first error for the life of the object, so
    after a temporary failure (for example a full disk that is freed later) it reports the
    error for every later write too. When it is not ``NoError``, fresh settings on the same
    file decide. For an INI file Qt shares the unsaved changes between all ``QSettings``
    objects on one file, and the fresh object tries to write the ones still pending again
    when it is created, so its status tells whether this write reached the file; reading the
    list back cannot tell, as it gives the shared unsaved value. Where nothing is shared (the
    Windows registry writes each value at once), the read-back does: the warning is logged
    when the fresh settings report an error or a different list.
    """
    settings.sync()
    if settings.status() == QSettings.Status.NoError:
        return
    check = QSettings(settings.fileName(), settings.format())
    status = check.status()
    if status == QSettings.Status.NoError and load_recent_projects(check) == paths:
        return
    if status == QSettings.Status.NoError:
        status = settings.status()
    _log.warning(
        "the settings file %s reports %s after saving the recent projects (%s); "
        "the change may be lost at the next start",
        settings.fileName(),
        status.name,
        RECENT_PROJECTS_SETTINGS_KEY,
    )


def _unique(paths: list[Path]) -> list[Path]:
    """Return ``paths`` without later entries that name the same file as an earlier one."""
    seen: set[str] = set()
    unique: list[Path] = []
    for path in paths:
        key = _key(path)
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def _resolved(path: Path) -> Path:
    """Return ``path`` resolved, or only made absolute when it cannot be resolved or stored.

    Resolving fails, for example, on a symlink loop (``OSError`` or ``RuntimeError``) and on
    a path with a NUL character (``ValueError``), which a hand-edited settings file can hold.
    A symlink can resolve to a path that is not valid UTF-8 (see :func:`is_storable_path`); its
    own path names the same file and can be stored.
    """
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return path.absolute()
    return resolved if is_storable_path(resolved) else path.absolute()


def _key(path: Path) -> str:
    """Compare ``path`` (absolute, already resolved when stored) as the file system does."""
    return os.path.normcase(str(path))
