"""Archive layout of a ``.mrcast`` file and checks on entry names."""

import re

from mrfoundry.project.errors import UnsafeArchiveError

PROJECT_JSON = "project.json"
PROVENANCE_JSON = "provenance.json"
INPUT_DIR = "input/"
CAD_DIR = "cad/"
RESULTS_DIR = "results/"
DATA_DIRS = (INPUT_DIR, CAD_DIR, RESULTS_DIR)
"""Directories that hold data files (the imported model, exported solids, analysis results)."""

_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


def validate_member_name(name: str) -> None:
    """Reject archive entry names that could escape the extraction directory.

    Raises:
        UnsafeArchiveError: The name is empty, absolute, uses backslashes, contains a
            NUL character or a colon (a drive letter such as ``input/D:evil.stl``, or an
            NTFS alternate data stream such as ``cad/a.step:stream``), or contains an
            empty, ``.`` or ``..`` path component.
    """
    if not name:
        raise UnsafeArchiveError("empty archive entry name")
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
    parts = name.removesuffix("/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise UnsafeArchiveError(
            f"archive entry {name!r} contains an empty, '.' or '..' path component"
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
