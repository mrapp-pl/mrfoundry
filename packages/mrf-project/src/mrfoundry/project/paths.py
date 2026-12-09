"""Archive layout of a ``.mrcast`` file and checks on entry names."""

import re
from collections.abc import Iterable

from mrfoundry.project.errors import UnsafeArchiveError

PROJECT_JSON = "project.json"
PROVENANCE_JSON = "provenance.json"
INPUT_DIR = "input/"
CAD_DIR = "cad/"
RESULTS_DIR = "results/"
DATA_DIRS = (INPUT_DIR, CAD_DIR, RESULTS_DIR)
"""Directories that hold data files (the imported model, exported solids, analysis results)."""

_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")

MAX_MEMBER_NAME_BYTES = 0xFFFF
"""Longest entry name in UTF-8 bytes; the ZIP header stores its length in 16 bits."""

_RESERVED_DEVICE_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"{device}{digit}" for device in ("COM", "LPT") for digit in "123456789¹²³"]
)
"""Windows reserved device names, from Microsoft's "Naming Files, Paths, and Namespaces".

The page lists CON, PRN, AUX, NUL, COM1-COM9 and LPT1-LPT9 plus the superscript digit
forms (``¹``, ``²``, ``³``) of COM and LPT. It adds that such a name followed
immediately by an extension (``NUL.txt``, ``NUL.tar.gz``) is equivalent to the bare name.
"""


def is_reserved_device_name(component: str) -> bool:
    """Whether a path component is a Windows reserved device name (``CON``, ``nul.txt``...)."""
    return component.split(".", 1)[0].rstrip(" ").upper() in _RESERVED_DEVICE_NAMES


def validate_member_name(name: str) -> None:
    """Reject archive entry names that could escape the extraction directory.

    Raises:
        UnsafeArchiveError: The name is empty, absolute, uses backslashes, contains a
            NUL character or a colon (a drive letter such as ``input/D:evil.stl``, or an
            NTFS alternate data stream such as ``cad/a.step:stream``), or contains an
            empty, ``.`` or ``..`` path component. The name is also rejected when it
            cannot be encoded as UTF-8 (a lone surrogate), is longer than 65 535 bytes
            in UTF-8, contains an ASCII control character (below ``0x20``), or has a
            component whose stem (the part before the first dot) is a Windows reserved
            device name such as ``CON``, ``NUL``, ``COM1`` or ``LPT1``, with or
            without an extension, in any letter case.
    """
    if not name:
        raise UnsafeArchiveError("empty archive entry name")
    try:
        encoded = name.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise UnsafeArchiveError(
            f"archive entry {name!r} cannot be encoded as UTF-8 (lone surrogate)"
        ) from exc
    if len(encoded) > MAX_MEMBER_NAME_BYTES:
        raise UnsafeArchiveError(
            f"archive entry name is {len(encoded)} bytes in UTF-8, "
            f"over the limit of {MAX_MEMBER_NAME_BYTES} bytes"
        )
    if "\\" in name:
        raise UnsafeArchiveError(f"archive entry {name!r} uses a backslash path separator")
    if name.startswith("/") or _DRIVE_PREFIX.match(name):
        raise UnsafeArchiveError(f"archive entry {name!r} has an absolute path")
    if "\x00" in name:
        raise UnsafeArchiveError(f"archive entry {name!r} contains a NUL character")
    if ":" in name:
        # On Windows ``D:evil.stl`` is a drive-relative path and ``a:b`` an NTFS stream, so a
        # colon is unsafe in any component, not only at the start of the name.
        raise UnsafeArchiveError(f"archive entry {name!r} contains a colon")
    if any(ord(char) < 0x20 for char in name):
        raise UnsafeArchiveError(f"archive entry {name!r} contains a control character")
    parts = name.removesuffix("/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise UnsafeArchiveError(
            f"archive entry {name!r} contains an empty, '.' or '..' path component"
        )
    for part in parts:
        if is_reserved_device_name(part):
            raise UnsafeArchiveError(
                f"archive entry {name!r} has a component named after a Windows reserved device"
            )


def validate_member_names_distinct_case(names: Iterable[str]) -> None:
    """Reject archive entry names that are equal after case folding.

    ``input/A.stl`` and ``input/a.stl`` are two entries in a ZIP archive but one file on
    a case-insensitive file system (Windows, the default macOS volume), so extracting
    or writing both would overwrite one with the other. Names are compared with
    :meth:`str.casefold`. Names that are exactly equal are not reported here; the
    caller checks exact duplicates on its own.

    Raises:
        UnsafeArchiveError: Two different names are equal after case folding.
    """
    seen: dict[str, str] = {}
    for name in names:
        key = name.casefold()
        other = seen.setdefault(key, name)
        if other != name:
            raise UnsafeArchiveError(
                f"archive entries {other!r} and {name!r} differ only in letter case"
            )


def validate_data_file_name(name: str) -> None:
    """Check that ``name`` is a safe file path under ``input/``, ``cad/`` or ``results/``.

    Raises:
        UnsafeArchiveError: The name is unsafe (see :func:`validate_member_name`).
        ValueError: The name is not a file under one of the data directories.
    """
    validate_member_name(name)
    if name.endswith("/") or not name.startswith(DATA_DIRS):
        msg = f"project file {name!r} must be a file under one of: {', '.join(DATA_DIRS)}"
        raise ValueError(msg)


def validate_cad_file_name(name: str) -> None:
    """Check that ``name`` is a safe file path under ``cad/``.

    ``mrf-project`` treats the content of ``cad/`` as opaque bytes; it does not check
    the file format.

    Raises:
        UnsafeArchiveError: The name is unsafe (see :func:`validate_member_name`).
        ValueError: The name is not a file under ``cad/``.
    """
    validate_member_name(name)
    if name.endswith("/") or not name.startswith(CAD_DIR):
        msg = f"CAD file {name!r} must be a file under '{CAD_DIR}'"
        raise ValueError(msg)
