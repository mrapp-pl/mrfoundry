"""Create the temporary file of an atomic write with the mode a plain new file gets.

``tempfile.mkstemp`` always creates its file with mode ``0o600``. Code that wants the usual
``0o666 & ~umask`` mode used to read the umask with ``os.umask(0)`` followed by a restore, but
the umask is process-wide: a file another thread creates between the two calls gets mode
``0o666``. :func:`create_temp_file` instead passes ``0o666`` to :func:`os.open`, which "is
masked by the current umask" (Python docs, ``os.open``, ``mode`` argument), so the operating
system applies the umask itself and the process-wide value is never touched.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

__all__ = ["create_temp_file"]

_MAX_ATTEMPTS = 100
_NEW_FILE_MODE = 0o666
# O_BINARY exists only on Windows, where os.open defaults to text mode; O_EXCL makes the
# creation atomic and fails if the name is taken (os.open docs), like mkstemp.
_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)


def create_temp_file(
    directory: str | os.PathLike[str], prefix: str, suffix: str
) -> tuple[int, str]:
    """Create a new empty file with a unique name in ``directory`` and return ``(fd, path)``.

    Like :func:`tempfile.mkstemp` the file is created atomically with ``O_EXCL`` under a random
    name (a collision just retries), opened write-only and binary, and not inherited by child
    processes (:func:`os.open` returns non-inheritable descriptors, PEP 446). Unlike
    ``mkstemp`` its mode is ``0o666`` masked by the umask on POSIX, the mode ``open(path, "x")``
    gives. The caller owns the descriptor and the file.

    Raises:
        FileExistsError: no free name was found after many attempts.
        OSError: the file cannot be created (missing directory, no permission, ...).
    """
    for _ in range(_MAX_ATTEMPTS):
        path = os.fspath(Path(directory) / f"{prefix}{secrets.token_hex(8)}{suffix}")
        try:
            return os.open(path, _FLAGS, _NEW_FILE_MODE), path
        except FileExistsError:
            continue
    raise FileExistsError(f"no unique temporary file name found in {directory}")
