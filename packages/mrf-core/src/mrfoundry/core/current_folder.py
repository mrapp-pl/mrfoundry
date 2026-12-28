"""The current folder while a child process starts, also when that folder was deleted.

``multiprocessing`` with ``spawn`` asks for the current folder to pass it to the child, and fails
when it was deleted (#2802, #2813). :class:`FolderForStart` gives the program another one for that
moment. The current folder belongs to the whole program, so everything that starts a child process
must use this one class with its one lock: with two locks, one start could take the program out of
the folder that the other start needs.

:func:`current_folder` and :func:`absolute_path` never see the folder of such a moment.

This module imports only the standard library, because every child process loads it.
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Any, Final

__all__ = ["FolderForStart", "absolute_path", "current_folder"]

_FALLBACK_FOLDER: Final = os.sep
"""The current folder of a child whose parent's one was deleted. It always exists (POSIX), and only
an administrator can put a file there that the child would import or take for another one."""

_CURRENT_FOLDER_LOCK = threading.Lock()
"""Held while a start may have moved the program to that folder."""


class FolderForStart:
    """Gives this program a current folder while the ``with`` block starts a child process.

    If the current folder was deleted, :data:`_FALLBACK_FOLDER` takes its place, for all threads of
    the program. Afterwards the program is back in the deleted folder, where a relative path names
    no file; in any other folder it could name a wrong one. An ``os.chdir`` of another thread
    during the block is undone with it.

    The block must be short. If the arguments of the child can be large, make this object the first
    of them: the program then goes back when the object is pickled. ``spawn`` has asked for the
    folder by then, and what follows (the other arguments, on POSIX the new process too) can take
    seconds. The child gets ``None`` for the object.

    The folder never changes on Windows, which does not delete the current folder of a program.
    """

    def __init__(self) -> None:
        self._active = False
        self._deleted: int | None = None  # a descriptor of the deleted folder

    def __enter__(self) -> FolderForStart:
        _CURRENT_FOLDER_LOCK.acquire()
        self._active = True
        try:
            self._leave_a_deleted_folder()
        except BaseException:
            self._end()
            raise
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._end()

    def __reduce__(self) -> tuple[Any, ...]:
        self._end()
        return type(None), ()

    def _leave_a_deleted_folder(self) -> None:
        if sys.platform == "win32":  # it has no ``fchdir`` either
            return
        try:
            os.getcwd()
        except FileNotFoundError:
            # ``O_PATH`` (Linux) needs no permission to read the folder.
            self._deleted = os.open(".", getattr(os, "O_PATH", os.O_RDONLY))
            os.chdir(_FALLBACK_FOLDER)

    def _end(self) -> None:
        if not self._active:
            return
        self._active = False
        try:
            deleted, self._deleted = self._deleted, None
            if sys.platform != "win32" and deleted is not None:
                try:
                    os.fchdir(deleted)
                finally:
                    os.close(deleted)
        finally:
            _CURRENT_FOLDER_LOCK.release()


def current_folder() -> str | None:
    """The current folder, never the one that a start uses for a moment.

    ``None`` if the system cannot name it, as a rule because it was deleted.
    """
    with _CURRENT_FOLDER_LOCK:
        try:
            return os.getcwd()
        except OSError:
            return None


def absolute_path(path: Path) -> Path:
    """``path.absolute()``, but never against the folder that a start uses for a moment.

    Raises:
        FileNotFoundError: ``path`` is relative and the current folder was deleted.
    """
    with _CURRENT_FOLDER_LOCK:
        return path.absolute()
