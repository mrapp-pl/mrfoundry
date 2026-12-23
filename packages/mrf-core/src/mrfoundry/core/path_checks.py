"""Look up and list paths without taking one that cannot be read for a missing or empty one.

Two families of ``pathlib`` methods hide an error of the system, so data would be left out
without notice (rule 11):

- ``Path.exists``, ``Path.is_file`` and ``Path.is_dir`` raise an ``OSError`` on Python 3.13 when
  the system cannot tell, for example for a file in a folder without access, but return
  ``False`` for every error from Python 3.14 on. :func:`path_exists`, :func:`path_is_file` and
  :func:`path_is_dir` behave as Python 3.13 does on every version: a path below a file, a
  symbolic link that loops or has no target, and a path no file can have (such as one with a
  NUL character) do not exist; every other error is raised.
- ``Path.glob`` and ``Path.rglob`` skip a folder they may not list. :func:`list_directory` and
  :func:`walk_directory` report it.

The functions that report give a :class:`PathReadError` with the path it is about: they raise
it, or pass it to ``on_error`` and go on, so that a checker can list every problem. This module
imports only the standard library.
"""

import errno
import os
import stat
from collections.abc import Callable
from pathlib import Path

__all__ = [
    "PathReadError",
    "PathReadErrorHandler",
    "directory_problem",
    "is_directory",
    "list_directory",
    "missing_directory_message",
    "path_exists",
    "path_is_dir",
    "path_is_file",
    "walk_directory",
]

_MISSING_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
"""Errors of ``stat`` that mean "does not exist"."""

_MISSING_WINDOWS_ERRORS = frozenset({21, 123, 1921})
"""The same for ``OSError.winerror``, which can come with an ``errno`` not in the set above.

ERROR_NOT_READY (a drive without a disk), ERROR_INVALID_NAME and ERROR_CANT_RESOLVE_FILENAME
(a link that loops). Both sets are the errors ``pathlib`` ignores on Python 3.13.
"""


class PathReadError(OSError):
    """A directory cannot be listed, or the system cannot tell what a path is.

    ``path`` is that directory or path, ``message`` the reason. The error of the system is the
    ``__cause__``.
    """

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


PathReadErrorHandler = Callable[[PathReadError], None]
"""Takes a :class:`PathReadError`; it may raise its own error or return to go on."""


def path_exists(path: Path, *, follow_symlinks: bool = True) -> bool:
    """Whether ``path`` exists; raise ``OSError`` when that cannot be checked.

    With ``follow_symlinks=False`` a symbolic link exists whatever it points to.
    """
    return _status(path, follow_symlinks=follow_symlinks) is not None


def path_is_file(path: Path) -> bool:
    """Whether ``path`` is a regular file or a link to one; raise as :func:`path_exists`."""
    status = _status(path)
    return status is not None and stat.S_ISREG(status.st_mode)


def path_is_dir(path: Path) -> bool:
    """Whether ``path`` is a directory or a link to one; raise as :func:`path_exists`."""
    status = _status(path)
    return status is not None and stat.S_ISDIR(status.st_mode)


def _status(path: Path, *, follow_symlinks: bool = True) -> os.stat_result | None:
    """The status of ``path``, or ``None`` when it does not exist."""
    try:
        return path.stat(follow_symlinks=follow_symlinks)
    except OSError as error:
        if (
            error.errno in _MISSING_ERRNOS
            or getattr(error, "winerror", None) in _MISSING_WINDOWS_ERRORS
        ):
            return None
        raise
    except ValueError:  # the path cannot be passed to the system
        return None


def _cannot_check_message(error: OSError) -> str:
    return f"cannot check whether it is a directory: {error}"


def is_directory(path: Path, *, on_error: PathReadErrorHandler | None = None) -> bool:
    """:func:`path_is_dir` that reports a path it cannot check as a :class:`PathReadError`.

    Such a path counts as no directory when ``on_error`` returns.

    Raises:
        PathReadError: if ``path`` cannot be checked and there is no ``on_error``.
    """
    try:
        return path_is_dir(path)
    except OSError as error:
        _report(PathReadError(path, _cannot_check_message(error)), error, on_error)
        return False


def list_directory(
    directory: Path, *, on_error: PathReadErrorHandler | None = None
) -> tuple[Path, ...]:
    """The entries of ``directory``, sorted; none when ``on_error`` returns.

    Raises:
        PathReadError: if ``directory`` cannot be listed and there is no ``on_error``.
    """
    return tuple(sorted(path for path, _ in _entries(directory, on_error)))


def walk_directory(
    directory: Path,
    *,
    skip: frozenset[str] = frozenset(),
    on_error: PathReadErrorHandler | None = None,
) -> tuple[Path, ...]:
    """Everything below ``directory`` at any depth, sorted, as ``Path.rglob("*")`` finds it.

    A symbolic link to a directory is an entry but is not followed. The entries of
    ``directory`` itself named in ``skip`` are left out with everything below them.

    Raises:
        PathReadError: if a directory cannot be listed and there is no ``on_error``. When
            ``on_error`` returns, the other directories are still listed.
    """
    found: list[Path] = []
    pending = [directory]
    while pending:
        folder = pending.pop()
        for path, is_folder in _entries(folder, on_error):
            if folder == directory and path.name in skip:
                continue
            found.append(path)
            if is_folder:
                pending.append(path)
    return tuple(sorted(found))


def _entries(directory: Path, on_error: PathReadErrorHandler | None) -> list[tuple[Path, bool]]:
    """``(path, whether it is a directory and not a link)`` for each entry of ``directory``."""
    try:
        with os.scandir(directory) as entries:
            return [
                (directory / entry.name, entry.is_dir(follow_symlinks=False)) for entry in entries
            ]
    except OSError as error:
        _report(PathReadError(directory, f"cannot list directory: {error}"), error, on_error)
        return []


def _report(problem: PathReadError, cause: OSError, on_error: PathReadErrorHandler | None) -> None:
    problem.__cause__ = cause
    if on_error is None:
        raise problem
    on_error(problem)


def missing_directory_message(path: Path, kind: str) -> str:
    """Say why ``path``, which is not a directory, cannot be used as the ``kind`` directory.

    ``kind`` names the data the directory should hold (``"constants"``, ``"materials"`` or
    ``"profile"``). A path that exists, for example a regular file, is told apart from a
    missing one (also a dangling or looping symbolic link) and from one that cannot be checked.
    """
    try:
        exists = path_exists(path)
    except OSError as error:
        return _cannot_check_message(error)
    if exists:
        return f"{kind} path is not a directory"
    return f"{kind} directory does not exist"


def directory_problem(path: Path, kind: str) -> str | None:
    """Why ``path`` cannot be used as the ``kind`` directory; ``None`` if it is a directory.

    ``kind`` is as in :func:`missing_directory_message`. Whether the directory can be listed is
    not checked here.
    """
    try:
        if path_is_dir(path):
            return None
    except OSError as error:
        return _cannot_check_message(error)
    return missing_directory_message(path, kind)
