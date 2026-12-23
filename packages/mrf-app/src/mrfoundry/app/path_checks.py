"""Path checks that tell a missing path from one that cannot be checked.

``Path.exists``, ``Path.is_file`` and ``Path.is_dir`` raise an ``OSError`` on Python 3.13 when
the system cannot tell, for example for a file in a folder without access. From Python 3.14 on
they return ``False`` for every error, so such a path looks like a missing one. The functions
here behave as Python 3.13 does on every version: a path below a file, a symbolic link that
loops or has no target, and a path no file can have (such as one with a NUL character) do not
exist; every other error is raised, for example no access to the folder, a name that is too
long or a network share that does not answer.

This module imports only the standard library and does not import Qt.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

__all__ = ["path_exists", "path_is_dir", "path_is_file"]

_MISSING_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
"""Errors of ``stat`` that mean "does not exist"."""

_MISSING_WINDOWS_ERRORS = frozenset({21, 123, 1921})
"""The same for ``OSError.winerror``, which can come with an ``errno`` not in the set above.

ERROR_NOT_READY (a drive without a disk), ERROR_INVALID_NAME and ERROR_CANT_RESOLVE_FILENAME
(a link that loops). Both sets are the errors ``pathlib`` ignores on Python 3.13.
"""


def path_exists(path: Path) -> bool:
    """Whether ``path`` exists; raise ``OSError`` when that cannot be checked."""
    return _status(path) is not None


def path_is_file(path: Path) -> bool:
    """Whether ``path`` is a regular file or a link to one; raise as :func:`path_exists`."""
    status = _status(path)
    return status is not None and stat.S_ISREG(status.st_mode)


def path_is_dir(path: Path) -> bool:
    """Whether ``path`` is a folder or a link to one; raise as :func:`path_exists`."""
    status = _status(path)
    return status is not None and stat.S_ISDIR(status.st_mode)


def _status(path: Path) -> os.stat_result | None:
    """The status of ``path``, or ``None`` when it does not exist."""
    try:
        return path.stat()
    except OSError as error:
        if (
            error.errno in _MISSING_ERRNOS
            or getattr(error, "winerror", None) in _MISSING_WINDOWS_ERRORS
        ):
            return None
        raise
    except ValueError:  # the path cannot be passed to the system
        return None
