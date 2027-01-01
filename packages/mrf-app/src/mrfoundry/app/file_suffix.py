"""The suffix and the stem of a file name, read the same way on every Python version.

From Python 3.14 on, :attr:`pathlib.PurePath.suffix`, ``stem`` and ``with_suffix`` ignore all
leading dots of a name, so ``..pdf`` has no suffix there; on Python 3.13 its suffix is ``.pdf``
and its stem ``.``. They also differ for a name that ends in a dot. The functions here behave as
Python 3.13 does on every version. Use them for a file the user named.

This module imports only the standard library and does not import Qt.
"""

from __future__ import annotations

from pathlib import PurePath

__all__ = ["file_stem", "file_suffix"]


def file_suffix(path: PurePath) -> str:
    """Return the last suffix of the name of ``path`` with its dot (``.pdf``), or ``""``.

    A name whose only dot is its first character (``.pdf``) and a name that ends in a dot have
    no suffix.
    """
    name = path.name
    dot = name.rfind(".")
    return name[dot:] if 0 < dot < len(name) - 1 else ""


def file_stem(path: PurePath) -> str:
    """Return the name of ``path`` without its last suffix (:func:`file_suffix`)."""
    return path.name.removesuffix(file_suffix(path))
