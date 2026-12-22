"""Guard for ``tests/fixtures/geometry/``: every fixture file needs a row in ``MANIFEST.csv``.

PLAN.md ("tests/fixtures/geometry/ STL/STEP (Git LFS) + MANIFEST.csv with license") requires a
license per geometry fixture. Columns checked (the CI rule agreed in the P5 backlog item is
"each file has a row with a license and a SHA-256"):

* ``file``    path relative to the fixtures directory (forward slashes); an absolute path, a
  Windows drive (``C:``), a ``..`` part or a backslash is refused (symbolic links are
  followed and not checked); the path is normalized before the duplicate and missing-row
  checks, so ``./a.stl``, ``a//b.stl`` and ``a.stl/`` name ``a.stl``, ``a/b.stl`` and ``a.stl``;
* ``license`` non-empty, not a ``TODO`` placeholder;
* ``sha256``  64 hex digits; must equal the SHA-256 of the file content. For a Git LFS pointer
  file (checkout without LFS) the ``oid sha256:`` of the pointer is used instead.

Any further columns are ignored (TODO(source): PLAN.md does not define source/author columns).
The manifest must be UTF-8 text; a leading UTF-8 byte order mark (as written by spreadsheet
programs) is accepted and ignored.
An absent or empty fixtures directory passes.

Usage: uv run python tools/check_fixtures_manifest.py [DIR]
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = REPO_ROOT / "tests" / "fixtures" / "geometry"
MANIFEST_NAME = "MANIFEST.csv"
REQUIRED_COLUMNS = ("file", "license", "sha256")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_LFS_OID = re.compile(rb"^oid sha256:([0-9a-f]{64})$", re.MULTILINE)
_LFS_MAGIC = b"version https://git-lfs.github.com/spec/"


def file_sha256(path: Path) -> str:
    """SHA-256 of the file content, or the ``oid`` of a Git LFS pointer file."""
    data = path.read_bytes()
    if data.startswith(_LFS_MAGIC) and len(data) < 1024:
        match = _LFS_OID.search(data)
        if match:
            return match.group(1).decode("ascii")
    return hashlib.sha256(data).hexdigest()


def is_inside_path(name: str) -> bool:
    """True if ``name`` is a relative forward-slash path that cannot leave the directory."""
    if "\\" in name or PureWindowsPath(name).drive:
        return False
    path = PurePosixPath(name)
    return not path.is_absolute() and ".." not in path.parts


def check(directory: Path) -> list[str]:
    """Return a list of problems (empty when the directory is consistent)."""
    if not directory.is_dir():
        return []
    manifest = directory / MANIFEST_NAME
    files = sorted(
        p.relative_to(directory).as_posix()
        for p in directory.rglob("*")
        if p.is_file() and p != manifest
    )
    if not manifest.is_file():
        if files:
            return [f"{MANIFEST_NAME} is missing but fixtures exist: {', '.join(files)}"]
        return []

    try:
        # ``utf-8-sig`` drops a leading byte order mark, so the first header stays ``file``.
        text = manifest.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        return [f"{MANIFEST_NAME}: not UTF-8 text; save it with UTF-8 encoding"]

    problems: list[str] = []
    with io.StringIO(text, newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            return [f"{MANIFEST_NAME}: missing column(s): {', '.join(missing)}"]
        seen: set[str] = set()
        for number, row in enumerate(reader, start=2):
            name = (row["file"] or "").strip()
            where = f"{MANIFEST_NAME}:{number} ({name or '?'})"
            if not name:
                problems.append(f"{where}: empty file name")
                continue
            if not is_inside_path(name):
                problems.append(f"{where}: path must be relative and inside the fixtures directory")
                continue
            # Fold ``./`` and ``//`` so the row matches the listed file name.
            relative = PurePosixPath(name).as_posix()
            if relative in seen:
                problems.append(f"{where}: duplicate row")
            seen.add(relative)
            license_text = (row["license"] or "").strip()
            if not license_text or license_text.upper().startswith("TODO"):
                problems.append(f"{where}: license is empty or a TODO")
            digest = (row["sha256"] or "").strip().lower()
            valid = _SHA256.fullmatch(digest) is not None
            if not valid:
                problems.append(f"{where}: sha256 is not 64 hex digits")
            path = directory / relative
            if not path.is_file():
                problems.append(f"{where}: file does not exist")
            elif valid and file_sha256(path) != digest:
                problems.append(f"{where}: sha256 does not match the file")
    problems.extend(f"{name}: no row in {MANIFEST_NAME}" for name in files if name not in seen)
    return problems


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    directory = Path(args[0]) if args else DEFAULT_DIR
    problems = check(directory)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
