"""Archive layout of a ``.mrcast`` file and checks on entry names."""

import re
import unicodedata
from collections.abc import Iterable
from typing import NoReturn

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

MAX_PATH_COMPONENT_BYTES = 255
"""Longest ``/``-separated component of an entry name, in UTF-8 bytes.

Common file systems refuse a longer file or folder name, so such an entry could not be
extracted under its own name: ext4 allows 255 bytes per component, and NTFS allows
255 UTF-16 code units. A UTF-8 string never has more UTF-16 code units than bytes, so
the byte limit covers NTFS as well.
"""

_RESERVED_DEVICE_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"{device}{digit}" for device in ("COM", "LPT") for digit in "123456789¹²³"]
)
"""Windows reserved device names, from Microsoft's "Naming Files, Paths, and Namespaces".

The page lists CON, PRN, AUX, NUL, COM1-COM9 and LPT1-LPT9 plus the superscript digit
forms (``¹``, ``²``, ``³``) of COM and LPT. It adds that such a name followed
immediately by an extension (``NUL.txt``, ``NUL.tar.gz``) is equivalent to the bare name.
"""

_WINDOWS_FORBIDDEN_CHARS = frozenset('<>"|?*')
"""Printable characters that Windows forbids in file names, besides ``/``, ``\\`` and ``:``.

Microsoft's "Naming Files, Paths, and Namespaces" lists ``< > : " / \\ | ? *`` and the
characters 1-31; the separators, the colon and the control characters have their own
checks in :func:`validate_member_name`.
"""

_TRAILING_DOT_OR_SPACE = ". "
"""Characters that Windows strips from the end of a path component, so ``a.stl.`` is ``a.stl``."""


def is_reserved_device_name(component: str) -> bool:
    """Whether a path component is a Windows reserved device name (``CON``, ``nul.txt``...)."""
    return component.split(".", 1)[0].rstrip(" ").upper() in _RESERVED_DEVICE_NAMES


def validate_member_name(name: str) -> None:
    """Reject archive entry names that could escape the extraction directory.

    Raises:
        UnsafeArchiveError: The name is empty, absolute, uses backslashes, contains a NUL
            character or a colon (a drive letter such as ``input/D:evil.stl``, or an NTFS
            alternate data stream such as ``cad/a.step:stream``), or contains an empty, ``.`` or
            ``..`` path component. The name is also rejected when it cannot be encoded as UTF-8
            (a lone surrogate), is longer than 65 535 bytes in UTF-8, has a ``/``-separated
            component longer than 255 bytes in UTF-8 (longer than common file systems allow for
            one file name), contains an ASCII control character (below ``0x20``), or has a
            component whose stem (the part before the first dot) is a Windows reserved device
            name such as ``CON``, ``NUL``, ``COM1`` or ``LPT1``, with or without an extension,
            in any letter case. Names that Windows cannot create are rejected too: a name that
            contains one of ``< > " | ? *``, or has a component that ends in a dot or a space
            (``input/a.stl.``), which Windows strips, so the entry would name another file.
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
    if any(char in _WINDOWS_FORBIDDEN_CHARS for char in name):
        raise UnsafeArchiveError(
            f"archive entry {name!r} contains a character that Windows forbids in file names"
        )
    parts = name.removesuffix("/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise UnsafeArchiveError(
            f"archive entry {name!r} contains an empty, '.' or '..' path component"
        )
    for part in parts:
        part_bytes = len(part.encode("utf-8"))
        if part_bytes > MAX_PATH_COMPONENT_BYTES:
            raise UnsafeArchiveError(
                f"archive entry has a path component of {part_bytes} bytes in UTF-8, "
                f"over the limit of {MAX_PATH_COMPONENT_BYTES} bytes per component"
            )
        if is_reserved_device_name(part):
            raise UnsafeArchiveError(
                f"archive entry {name!r} has a component named after a Windows reserved device"
            )
        if part.endswith(tuple(_TRAILING_DOT_OR_SPACE)):
            raise UnsafeArchiveError(
                f"archive entry {name!r} has a path component that ends in a dot or a space"
            )


def _caseless_key(name: str) -> str:
    """The name decomposed (NFD), case folded, and composed to NFC.

    Decomposing before case folding follows Unicode canonical caseless matching; the
    final NFC step gives one key for canonically equivalent names. The case folding
    is full, so ``ß`` becomes ``ss``; see :func:`validate_member_names_distinct_case`
    for why that stricter key is kept.
    """
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", name).casefold())


def _windows_file_key(name: str) -> str:
    """The name as a case-insensitive file system compares it.

    Unicode normalized to NFC, case folded, and with trailing dots and spaces stripped
    from each path component.
    """
    return "/".join(part.rstrip(_TRAILING_DOT_OR_SPACE) for part in _caseless_key(name).split("/"))


def validate_member_names_distinct_case(names: Iterable[str]) -> None:
    """Reject archive entry names that a case-insensitive file system treats as one file.

    ``input/A.stl`` and ``input/a.stl`` are two entries in a ZIP archive but one file on
    a case-insensitive file system (Windows, the default macOS volume), so extracting
    or writing both would overwrite one with the other. Names are compared with
    :meth:`str.casefold`. The default macOS volume (APFS, and HFS+ before it) also
    treats the NFC and NFD forms of a name as one file, for example ``é`` as U+00E9
    and as ``e`` followed by U+0301, so names are compared after Unicode normalization
    to NFC as well. Windows also strips trailing dots and spaces from each path
    component, so ``input/a.stl`` and ``input/a.stl.`` are one file there as well;
    names are compared with those removed too. Names that are exactly equal are not
    reported here; the caller checks exact duplicates on its own. A single name in
    any normalization form is accepted.

    :meth:`str.casefold` is full case folding, which maps ``ß`` to ``ss``, so
    ``straße.stl`` and ``strasse.stl`` are rejected as one name. Whether each file
    system named above also treats them as one file is not settled here
    (TODO(source)). The full case folding is kept on purpose either way: a refusal
    that turns out to be needless is safer than letting one entry overwrite the
    other on extraction.

    Raises:
        UnsafeArchiveError: Two different names are equal after NFC normalization
            and case folding, or after that and removing trailing dots and spaces
            from each component.
    """
    seen: dict[str, str] = {}
    for name in names:
        other = seen.setdefault(_windows_file_key(name), name)
        if other == name:
            continue
        same_after_nfc = unicodedata.normalize("NFC", other) == unicodedata.normalize("NFC", name)
        if not same_after_nfc and other.casefold() == name.casefold():
            raise UnsafeArchiveError(
                f"archive entries {other!r} and {name!r} differ only in letter case"
            )
        if same_after_nfc or _caseless_key(other) == _caseless_key(name):
            raise UnsafeArchiveError(
                f"archive entries {other!r} and {name!r} differ only in Unicode "
                "normalization (and letter case), so the default macOS volume would "
                "treat them as one file"
            )
        raise UnsafeArchiveError(
            f"archive entries {other!r} and {name!r} differ only in trailing dots or "
            "spaces (and letter case or Unicode normalization), so Windows would treat "
            "them as one file"
        )


def validate_member_names_file_or_folder(names: Iterable[str]) -> None:
    """Reject an archive entry name that is a file and also a folder of another entry.

    ``input/a.stl`` and ``input/a.stl/b.stl`` are two entries in a ZIP archive, but no
    file system can extract both: ``input/a.stl`` would have to be a file and a folder
    at once. The same holds for a file entry and a directory entry of the same name
    (``input/a.stl`` and ``input/a.stl/``). Names are compared as
    :func:`validate_member_names_distinct_case` compares them: after Unicode
    normalization to NFC, case folding and removing trailing dots and spaces from each
    path component, so ``cad/a`` and ``cad/A/x.step`` are rejected as well.

    Raises:
        UnsafeArchiveError: A file entry name (one without a trailing ``/``) is equal,
            after that normalization, to a folder of another entry: one of its leading
            path components, or a directory entry. The message names both entries.
    """
    # A tree of normalized path components keeps the work linear in the total name
    # length; storing every folder prefix as its own string would grow with the
    # square of a name's depth, and names may be up to 65 535 bytes long.
    root = _PathNode()
    for name in names:
        parts = _windows_file_key(name.removesuffix("/")).split("/")
        node = root
        for depth, part in enumerate(parts, start=1):
            node = node.children.setdefault(part, _PathNode())
            if depth < len(parts) or name.endswith("/"):
                if node.file_name is not None:
                    _raise_file_and_folder(node.file_name, name)
                if node.folder_user is None:
                    node.folder_user = name
            else:
                if node.folder_user is not None:
                    _raise_file_and_folder(name, node.folder_user)
                if node.file_name is None:
                    node.file_name = name


class _PathNode:
    """One normalized path component in :func:`validate_member_names_file_or_folder`."""

    __slots__ = ("children", "file_name", "folder_user")

    def __init__(self) -> None:
        self.children: dict[str, _PathNode] = {}
        self.file_name: str | None = None
        """The first entry that names this path as a file."""
        self.folder_user: str | None = None
        """The first entry that uses this path as a folder."""


def _raise_file_and_folder(file_name: str, folder_user: str) -> NoReturn:
    raise UnsafeArchiveError(
        f"archive entry {file_name!r} is a file, but archive entry {folder_user!r} uses it "
        "as a folder, so no file system could hold both"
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
