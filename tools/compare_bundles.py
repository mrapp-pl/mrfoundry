"""Compare two PyInstaller onedir bundles file by file (build reproducibility measurement).

Lists the files that differ, the files only in the first bundle (``missing`` from the second)
and the files only in the second bundle (``extra``), with SHA-256 and size. For differing files
of equal size it also reports how many bytes differ and the offset of the first difference,
which tells a few changed header bytes (a timestamp) from different content. Facts only: the
tool draws no conclusion about causes (see docs/measurements/reproducible-build.md).

Usage (from the repository root)::

    uv run --no-sync python tools/compare_bundles.py BUNDLE_A BUNDLE_B OUTPUT_DIR

Writes ``OUTPUT_DIR/bundle-comparison.json`` and ``OUTPUT_DIR/bundle-comparison.md``. The exit
code is 0 whatever the result (it is a measurement); ``--fail-on-diff`` makes it 1 when the
bundles are not identical. It is 2, before anything is hashed, when a bundle is not a directory
or holds no file, or when the output directory cannot be created. It is also 2 when a folder or
a file in a bundle cannot be read (or is neither a file, a folder nor a link, for example a named
pipe), and when a report file cannot be written: nothing is skipped without a word.

A link to a file counts as a file with the content of its target. A link to a folder and a link
without a target are compared by their target text (the tool does not follow them) and listed in
the reports on their own when they differ. Empty folders are not compared.

A file name that is not valid Unicode (bytes that are not UTF-8 on Linux, an unpaired surrogate
on Windows) is written to both reports with the bad parts as backslash escapes, for example
``bad\\xff.dll``; a literal backslash in a name is written doubled.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import stat
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

JSON_NAME = "bundle-comparison.json"
MARKDOWN_NAME = "bundle-comparison.md"
NO_SUFFIX = "(no extension)"
CHUNK = 1 << 20
# stat() errors that mean "a link without a target": no such entry, or a link back to itself.
# Windows gives the last case (1921, ERROR_CANT_RESOLVE_FILENAME) and a target that is no valid
# name (123, ERROR_INVALID_NAME) as EINVAL, so they are known by their Windows code only.
NO_TARGET_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.ELOOP})
NO_TARGET_WINERRORS = frozenset({123, 1921})


@dataclass(frozen=True)
class FileInfo:
    sha256: str
    size: int


@dataclass(frozen=True)
class Difference:
    path: str
    a: FileInfo
    b: FileInfo
    differing_bytes: int | None  # None when the sizes differ (no byte-wise comparison)
    first_difference_offset: int | None


@dataclass(frozen=True)
class LinkDifference:
    path: str
    target_a: str | None  # None when A has no such link at this path
    target_b: str | None


@dataclass(frozen=True)
class BundleContent:
    files: dict[str, FileInfo]  # relative POSIX path -> SHA-256 and size
    links: dict[str, str]  # links to folders and links without a target: path -> target text


@dataclass(frozen=True)
class Comparison:
    identical: list[str]
    different: list[Difference]
    missing: dict[str, FileInfo]  # only in A
    extra: dict[str, FileInfo]  # only in B
    identical_links: list[str]
    different_links: list[LinkDifference]

    @property
    def is_identical(self) -> bool:
        return not (self.different or self.missing or self.extra or self.different_links)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _raise(error: OSError) -> None:
    raise error


def is_regular_file(path: Path) -> bool:
    """Whether ``path`` is a regular file or a link to one; False for a link to anything else.

    Raises ``OSError`` when that cannot be found out, and for an entry that is neither a file, a
    folder nor a link: such an entry cannot be compared. (``Path.is_file`` says False for these.)
    """
    try:
        mode = path.stat().st_mode
    except OSError as exc:
        no_target = (
            exc.errno in NO_TARGET_ERRNOS or getattr(exc, "winerror", None) in NO_TARGET_WINERRORS
        )
        if no_target and path.is_symlink():
            return False
        raise
    if stat.S_ISREG(mode):
        return True
    if path.is_symlink():
        return False
    raise OSError(errno.EINVAL, "not a file, a folder or a link", str(path))


def entries(root: Path) -> Iterator[tuple[Path, bool]]:
    """Every file and link under ``root``, and whether it counts as a regular file.

    A link to a folder is an entry and is not followed. Raises ``OSError`` for a folder that
    cannot be listed (``os.walk`` alone would skip it).
    """
    for dirpath, dirs, names in os.walk(root, onerror=_raise):
        for name in names:
            path = Path(dirpath) / name
            yield path, is_regular_file(path)
        for name in dirs:
            path = Path(dirpath) / name
            if path.is_symlink():
                yield path, False


def scan(root: Path) -> BundleContent:
    """The regular files and the other links under ``root``."""
    files: dict[str, FileInfo] = {}
    links: dict[str, str] = {}
    for path, is_file in entries(root):
        rel = path.relative_to(root).as_posix()
        if is_file:
            files[rel] = FileInfo(sha256=sha256_of(path), size=path.stat().st_size)
        else:
            links[rel] = os.readlink(path)
    return BundleContent(files, links)


def has_file(root: Path) -> bool:
    """Whether ``root`` holds at least one regular file (the files that ``scan`` counts)."""
    return any(is_file for _path, is_file in entries(root))


def byte_difference(path_a: Path, path_b: Path) -> tuple[int, int | None]:
    """Number of differing bytes of two files of equal size and the first differing offset."""
    count = 0
    first: int | None = None
    offset = 0
    with path_a.open("rb") as fa, path_b.open("rb") as fb:
        while True:
            ca = fa.read(CHUNK)
            cb = fb.read(CHUNK)
            if not ca and not cb:
                break
            if ca != cb:
                for i, (x, y) in enumerate(zip(ca, cb, strict=False)):
                    if x != y:
                        count += 1
                        if first is None:
                            first = offset + i
            offset += len(ca)
    return count, first


def compare(root_a: Path, root_b: Path) -> Comparison:
    content_a = scan(root_a)
    content_b = scan(root_b)
    files_a, files_b = content_a.files, content_b.files
    links_a, links_b = content_a.links, content_b.links
    identical: list[str] = []
    different: list[Difference] = []
    for rel in sorted(files_a.keys() & files_b.keys()):
        a, b = files_a[rel], files_b[rel]
        if a.sha256 == b.sha256:
            identical.append(rel)
        elif a.size == b.size:
            count, first = byte_difference(root_a / rel, root_b / rel)
            different.append(Difference(rel, a, b, count, first))
        else:
            different.append(Difference(rel, a, b, None, None))
    identical_links: list[str] = []
    different_links: list[LinkDifference] = []
    for rel in sorted(links_a.keys() | links_b.keys()):
        target_a, target_b = links_a.get(rel), links_b.get(rel)
        if target_a == target_b:
            identical_links.append(rel)
        else:
            different_links.append(LinkDifference(rel, target_a, target_b))
    return Comparison(
        identical=identical,
        different=different,
        missing={rel: files_a[rel] for rel in sorted(files_a.keys() - files_b.keys())},
        extra={rel: files_b[rel] for rel in sorted(files_b.keys() - files_a.keys())},
        identical_links=identical_links,
        different_links=different_links,
    )


def readable(name: str, *, windows: bool = os.name == "nt") -> str:
    """``name`` as valid Unicode text: undecodable parts become backslash escapes.

    ``os.walk`` keeps a file name that is not valid UTF-8 as lone surrogates, which cannot be
    written as UTF-8: on POSIX ``surrogateescape`` turns the byte ``0xff`` into ``\\udcff``,
    on Windows a name can hold an unpaired UTF-16 surrogate such as ``\\ud800``. On POSIX the
    escaped bytes come back as ``\\xff``; any other lone surrogate (and every one on Windows,
    where no byte was escaped) becomes ``\\udcff``. A literal backslash is doubled so that two
    different names never give the same text (it cannot occur in a Windows name, where it is
    the path separator). Every other name is returned unchanged.
    """
    if not windows:
        try:
            raw = name.encode("utf-8", "surrogateescape")
        except UnicodeEncodeError:
            pass  # a surrogate that surrogateescape did not make
        else:
            # 0x5c never occurs inside a multi-byte UTF-8 sequence.
            return raw.replace(b"\\", b"\\\\").decode("utf-8", "backslashreplace")
    return name.replace("\\", "\\\\").encode("utf-8", "backslashreplace").decode("utf-8")


def printable(path: Path) -> str:
    """``path`` for the summary line, with lone surrogates as backslash escapes."""
    return str(path).encode("utf-8", "backslashreplace").decode("utf-8")


def reason(exc: OSError) -> str:
    return exc.strerror or str(exc)


def suffix_of(rel: str) -> str:
    return readable(Path(rel).suffix.lower()) or NO_SUFFIX


def group_counts(paths: list[str]) -> dict[str, int]:
    groups: dict[str, int] = defaultdict(int)
    for rel in paths:
        groups[suffix_of(rel)] += 1
    return dict(sorted(groups.items(), key=lambda kv: (-kv[1], kv[0])))


def to_json_data(result: Comparison) -> dict[str, object]:
    return {
        "identical_bundles": result.is_identical,
        "counts": {
            "identical": len(result.identical),
            "different": len(result.different),
            "missing": len(result.missing),
            "extra": len(result.extra),
        },
        "different_by_extension": group_counts([d.path for d in result.different]),
        "missing_by_extension": group_counts(list(result.missing)),
        "extra_by_extension": group_counts(list(result.extra)),
        "different": [asdict(d) | {"path": readable(d.path)} for d in result.different],
        "missing": {readable(rel): asdict(info) for rel, info in result.missing.items()},
        "extra": {readable(rel): asdict(info) for rel, info in result.extra.items()},
        "links": {
            "identical": len(result.identical_links),
            "different": [
                {
                    "path": readable(link.path),
                    "target_a": None if link.target_a is None else readable(link.target_a),
                    "target_b": None if link.target_b is None else readable(link.target_b),
                }
                for link in result.different_links
            ],
        },
    }


def render_json(result: Comparison) -> str:
    return json.dumps(to_json_data(result), indent=2) + "\n"


def _only_table(title: str, files: dict[str, FileInfo]) -> list[str]:
    lines = ["", f"## {title} ({len(files)})", ""]
    if not files:
        return [*lines, "None."]
    lines += ["| File | Size | SHA-256 |", "| --- | ---: | --- |"]
    lines += [
        f"| `{readable(rel)}` | {info.size:,} | `{info.sha256}` |" for rel, info in files.items()
    ]
    return lines


def _link_table(links: list[LinkDifference]) -> list[str]:
    def cell(target: str | None) -> str:
        return "(no such link)" if target is None else f"`{readable(target)}`"

    lines = [
        "",
        f"## Different links ({len(links)})",
        "",
        "Links to folders and links without a target, compared by their target text.",
        "",
        "| Link | Target in A | Target in B |",
        "| --- | --- | --- |",
    ]
    return lines + [
        f"| `{readable(link.path)}` | {cell(link.target_a)} | {cell(link.target_b)} |"
        for link in links
    ]


def render_markdown(result: Comparison) -> str:
    total = len(result.identical) + len(result.different)
    lines = [
        "# Bundle comparison",
        "",
        f"Bundles identical: **{'yes' if result.is_identical else 'no'}**.",
        "",
        "| | Files |",
        "| --- | ---: |",
        f"| in both, identical | {len(result.identical)} |",
        f"| in both, different | {len(result.different)} |",
        f"| only in A (missing from B) | {len(result.missing)} |",
        f"| only in B (extra) | {len(result.extra)} |",
        "",
        f"{len(result.different)} of {total} files present in both differ.",
    ]
    if result.identical_links or result.different_links:
        lines += [
            "",
            f"Links to folders and links without a target: {len(result.identical_links)} "
            f"identical, {len(result.different_links)} different.",
        ]
    groups = group_counts([d.path for d in result.different])
    if groups:
        lines += [
            "",
            "Differing files by extension:",
            "",
            "| Extension | Files |",
            "| --- | ---: |",
        ]
        lines += [f"| `{ext}` | {n} |" for ext, n in groups.items()]
    lines += ["", f"## Different files ({len(result.different)})", ""]
    if result.different:
        lines += [
            "| File | Size A | Size B | Differing bytes | First difference at "
            "| SHA-256 A | SHA-256 B |",
            "| --- | ---: | ---: | ---: | ---: | --- | --- |",
        ]
        for d in result.different:
            nbytes = "(sizes differ)" if d.differing_bytes is None else f"{d.differing_bytes:,}"
            first = "" if d.first_difference_offset is None else f"{d.first_difference_offset:,}"
            lines.append(
                f"| `{readable(d.path)}` | {d.a.size:,} | {d.b.size:,} | {nbytes} | {first} "
                f"| `{d.a.sha256}` | `{d.b.sha256}` |"
            )
    else:
        lines.append("None.")
    lines += _only_table("Only in A (missing from B)", result.missing)
    lines += _only_table("Only in B (extra)", result.extra)
    if result.different_links:
        lines += _link_table(result.different_links)
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("bundle_a", type=Path, help="first onedir bundle (dist/mrfoundry)")
    parser.add_argument("bundle_b", type=Path, help="second onedir bundle")
    parser.add_argument("output", type=Path, help="directory for the report files")
    parser.add_argument(
        "--fail-on-diff", action="store_true", help="exit 1 when the bundles are not identical"
    )
    args = parser.parse_args(argv)
    for bundle in (args.bundle_a, args.bundle_b):
        try:
            if not bundle.is_dir():
                print(f"error: {bundle} is not a directory", file=sys.stderr)
                return 2
            if not has_file(bundle):
                print(f"error: {bundle} holds no file", file=sys.stderr)
                return 2
        except OSError as exc:
            print(f"error: cannot read {exc.filename or bundle}: {reason(exc)}", file=sys.stderr)
            return 2
    try:
        args.output.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"error: cannot create {args.output}: {reason(exc)}", file=sys.stderr)
        return 2
    try:
        result = compare(args.bundle_a, args.bundle_b)
    except OSError as exc:
        where = exc.filename or "a bundle file"
        print(f"error: cannot read {where}: {reason(exc)}", file=sys.stderr)
        return 2
    for name, text in ((JSON_NAME, render_json(result)), (MARKDOWN_NAME, render_markdown(result))):
        report = args.output / name
        try:
            report.write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write {report}: {reason(exc)}", file=sys.stderr)
            return 2
    links = f", different links {len(result.different_links)}" if result.different_links else ""
    print(
        f"identical {len(result.identical)}, different {len(result.different)}, "
        f"only in A {len(result.missing)}, only in B {len(result.extra)}{links}; "
        f"report in {printable(args.output)}"
    )
    return 1 if args.fail_on_diff and not result.is_identical else 0


if __name__ == "__main__":
    sys.exit(main())
