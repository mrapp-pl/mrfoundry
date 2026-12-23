"""Inventory of the native binaries (DLL, .pyd, .so, .dylib) and Qt catalogs in a onedir bundle.

A Linux shared library counts with or without a version after ``.so`` (``libQt6Core.so.6``).

For every native file in the bundle the report lists the path, size, SHA-256 and the Python
distribution that ships it, grouped by that distribution. Facts only: this tool draws no
license conclusion (see issue #30 for what the inventory is for).

The owning distribution comes from the ``RECORD`` files of the installed distributions
(``importlib.metadata``), in this order:

1. ``path``: the path inside the bundle (relative to ``_internal``) is the path listed in a
   ``RECORD`` (PyInstaller keeps the ``site-packages`` layout for package files);
2. ``hash``: the file's SHA-256 equals the hash recorded in a ``RECORD`` (PyInstaller moves
   some DLLs from ``*.libs`` folders to other places);
3. ``name``: exactly one installed distribution lists a file with the same name;
4. otherwise the file has no owner: ``(ambiguous)`` when several distributions match
   (``candidates`` lists them), ``(none)`` when none does (CPython, the MSVC runtime and
   similar components that are not Python distributions).

Distributions named ``mrf-*`` are our own code (the extension module of ``mrf-native``). Their
groups have ``"own": true`` in the JSON file and "(own)" after the name in the Markdown file.

Usage (from the repository root, with the workspace synced as for the build)::

    uv run --no-sync python tools/native_binaries_inventory.py BUNDLE_DIR OUTPUT_DIR

Writes ``OUTPUT_DIR/native-binaries.json`` and ``OUTPUT_DIR/native-binaries.md``. A bundle
without a native binary (an empty or wrong folder; Qt catalogs alone do not count) and an output
folder that cannot be created or written give one ``error:`` line and exit code 1.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import re
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.metadata import distributions
from pathlib import Path

# A Linux shared library may carry a version after ".so" (libQt6Core.so.6, libfoo.so.5.0.0),
# the same form tools/check_qt_gpl_only.py matches.
NATIVE_SUFFIX = re.compile(r"\.(?:dll|pyd|dylib|so(?:\.\d+)*)\Z")
# The one non-binary kind of file listed as well: the Qt message catalogs the bundle keeps
# (PySide6/translations/*.qm). tools/sbom_native.py looks them up here, so that its "not in the
# inventory" warning means a catalog is really absent from the bundle.
QT_TRANSLATIONS_DIR = "/pyside6/translations/"
QT_TRANSLATIONS_SUFFIX = ".qm"
NO_OWNER = "(none)"
AMBIGUOUS = "(ambiguous)"
OWN_PREFIX = "mrf-"  # the workspace packages, as in tools/check_bundle_notices.py
JSON_NAME = "native-binaries.json"
MARKDOWN_NAME = "native-binaries.md"


@dataclass
class DistFiles:
    """What one installed distribution lists in its ``RECORD``."""

    name: str
    version: str
    # relative posix path inside site-packages (lowercased) -> hex SHA-256 or None
    files: dict[str, str | None] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.name} {self.version}"


@dataclass
class Binary:
    path: str  # posix, relative to the bundle directory
    size: int
    sha256: str
    owner: str
    match: str  # "path", "hash", "name" or "none"
    candidates: list[str] = field(default_factory=list)  # only for AMBIGUOUS


def record_hash_to_hex(value: str) -> str | None:
    """``sha256=<urlsafe base64 without padding>`` (RECORD format) -> hex, else ``None``."""
    mode, _, digest = value.partition("=")
    if mode != "sha256" or not digest:
        return None
    try:
        return base64.urlsafe_b64decode(digest + "=" * (-len(digest) % 4)).hex()
    except (binascii.Error, ValueError):
        return None


def installed_distributions() -> list[DistFiles]:
    """The distributions of the current environment with their RECORD entries."""
    found: dict[str, DistFiles] = {}
    for dist in distributions():
        name = dist.metadata["Name"]
        files = dist.files
        if not name or files is None:
            continue
        entry = DistFiles(name=name, version=dist.version)
        for package_path in files:
            if ".." in package_path.parts:  # scripts and data outside site-packages
                continue
            recorded = package_path.hash  # a FileHash; its str() is not the RECORD format
            digest = record_hash_to_hex(f"{recorded.mode}={recorded.value}") if recorded else None
            entry.files[package_path.as_posix().lower()] = digest
        found.setdefault(entry.label.lower(), entry)
    return list(found.values())


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_listed(rel: str) -> bool:
    """True for a native binary or a Qt catalog; ``rel`` is a posix path inside the bundle."""
    rel = rel.lower()
    return NATIVE_SUFFIX.search(rel) is not None or (
        rel.endswith(QT_TRANSLATIONS_SUFFIX) and QT_TRANSLATIONS_DIR in f"/{rel}"
    )


def find_native_files(bundle: Path) -> list[Path]:
    return sorted(
        p for p in bundle.rglob("*") if p.is_file() and is_listed(p.relative_to(bundle).as_posix())
    )


def has_native_binary(bundle: Path) -> bool:
    """True when the bundle holds a native binary; a Qt catalog alone is not one."""
    return any(NATIVE_SUFFIX.search(p.name.lower()) for p in find_native_files(bundle))


def build_inventory(bundle: Path, dists: Iterable[DistFiles]) -> list[Binary]:
    by_path: dict[str, list[str]] = defaultdict(list)
    by_hash: dict[str, list[str]] = defaultdict(list)
    by_name: dict[str, list[str]] = defaultdict(list)
    for dist in dists:
        for rel, digest in dist.files.items():
            if not is_listed(rel):
                continue
            by_path[rel].append(dist.label)
            by_name[rel.rsplit("/", 1)[-1]].append(dist.label)
            if digest:
                by_hash[digest].append(dist.label)
    internal = bundle / "_internal"
    base = internal if internal.is_dir() else bundle
    result = []
    for file in find_native_files(bundle):
        digest = sha256_of(file)
        rel_bundle = file.relative_to(bundle).as_posix()
        try:
            key = file.relative_to(base).as_posix().lower()
        except ValueError:  # next to the exe, outside _internal
            key = rel_bundle.lower()
        binary = Binary(rel_bundle, file.stat().st_size, digest, NO_OWNER, "none")
        for method, owners in (
            ("path", by_path.get(key, [])),
            ("hash", by_hash.get(digest, [])),
            ("name", by_name.get(file.name.lower(), [])),
        ):
            unique = sorted(set(owners))
            if len(unique) == 1:
                binary.owner, binary.match = unique[0], method
                break
            if len(unique) > 1:
                binary.owner, binary.match, binary.candidates = AMBIGUOUS, method, unique
                break
        result.append(binary)
    return result


def is_own(owner: str) -> bool:
    """True when the owner label (``<name> <version>``) is one of our own packages."""
    return owner.lower().replace("_", "-").startswith(OWN_PREFIX)


def group_by_owner(binaries: Iterable[Binary]) -> dict[str, list[Binary]]:
    groups: dict[str, list[Binary]] = defaultdict(list)
    for binary in binaries:
        groups[binary.owner].append(binary)
    return dict(sorted(groups.items(), key=lambda item: (item[0].startswith("("), item[0].lower())))


def render_json(binaries: list[Binary]) -> str:
    groups = group_by_owner(binaries)
    data = {
        "total_files": len(binaries),
        "total_bytes": sum(b.size for b in binaries),
        "groups": [
            {
                "owner": owner,
                "own": is_own(owner),
                "files": [
                    {
                        "path": b.path,
                        "size": b.size,
                        "sha256": b.sha256,
                        "match": b.match,
                        **({"candidates": b.candidates} if b.candidates else {}),
                    }
                    for b in sorted(items, key=lambda b: b.path.lower())
                ],
            }
            for owner, items in groups.items()
        ],
    }
    return json.dumps(data, indent=2) + "\n"


def render_markdown(binaries: list[Binary]) -> str:
    groups = group_by_owner(binaries)
    lines = [
        "# Native binaries in the onedir bundle",
        "",
        f"{len(binaries)} files, {sum(b.size for b in binaries):,} bytes. Owner = the installed",
        "distribution whose RECORD lists the file (match: path, hash or name). Facts only.",
        "",
        "| Owner | Files | Bytes |",
        "| --- | ---: | ---: |",
    ]
    for owner, items in groups.items():
        label = f"{owner} (own)" if is_own(owner) else owner
        lines.append(f"| {label} | {len(items)} | {sum(b.size for b in items):,} |")
    for owner, items in groups.items():
        lines += [
            "",
            f"## {owner} (own)" if is_own(owner) else f"## {owner}",
            "",
            "| File | Size | SHA-256 | Match |",
            "| --- | ---: | --- | --- |",
        ]
        for b in sorted(items, key=lambda b: b.path.lower()):
            match = b.match if not b.candidates else f"{b.match}: {', '.join(b.candidates)}"
            lines.append(f"| `{b.path}` | {b.size:,} | `{b.sha256}` | {match} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("bundle", type=Path, help="onedir bundle directory (dist/mrfoundry)")
    parser.add_argument("output", type=Path, help="directory for the report files")
    args = parser.parse_args(argv)
    if not args.bundle.is_dir():
        print(f"error: {args.bundle} is not a directory", file=sys.stderr)
        return 1
    if not has_native_binary(args.bundle):
        print(f"error: {args.bundle} holds no native binary", file=sys.stderr)
        return 1
    try:  # before the hashing, which takes long on a real bundle
        args.output.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"error: {args.output}: {error.strerror or error}", file=sys.stderr)
        return 1
    binaries = build_inventory(args.bundle, installed_distributions())
    for name, text in (
        (JSON_NAME, render_json(binaries)),
        (MARKDOWN_NAME, render_markdown(binaries)),
    ):
        report = args.output / name
        try:
            report.write_text(text, encoding="utf-8")
        except OSError as error:
            print(f"error: {report}: {error.strerror or error}", file=sys.stderr)
            return 1
    for owner, items in group_by_owner(binaries).items():
        print(f"{owner}: {len(items)} files, {sum(b.size for b in items):,} bytes")
    print(f"{len(binaries)} native files, report in {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
