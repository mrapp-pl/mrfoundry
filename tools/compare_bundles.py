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
or holds no file, or when the output directory cannot be created.

A file name that is not valid Unicode (bytes that are not UTF-8 on Linux, an unpaired surrogate
on Windows) is written to both reports with the bad parts as backslash escapes, for example
``bad\\xff.dll``; a literal backslash in a name is written doubled.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

JSON_NAME = "bundle-comparison.json"
MARKDOWN_NAME = "bundle-comparison.md"
NO_SUFFIX = "(no extension)"
CHUNK = 1 << 20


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
class Comparison:
    identical: list[str]
    different: list[Difference]
    missing: dict[str, FileInfo]  # only in A
    extra: dict[str, FileInfo]  # only in B

    @property
    def is_identical(self) -> bool:
        return not (self.different or self.missing or self.extra)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def scan(root: Path) -> dict[str, FileInfo]:
    """Regular files under ``root``: relative POSIX path -> SHA-256 and size."""
    files: dict[str, FileInfo] = {}
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            path = Path(dirpath) / name
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            files[rel] = FileInfo(sha256=sha256_of(path), size=path.stat().st_size)
    return files


def has_file(root: Path) -> bool:
    """Whether ``root`` holds at least one regular file (the files that ``scan`` counts)."""
    for dirpath, _dirs, names in os.walk(root):
        if any((Path(dirpath) / name).is_file() for name in names):
            return True
    return False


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
    files_a = scan(root_a)
    files_b = scan(root_b)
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
    return Comparison(
        identical=identical,
        different=different,
        missing={rel: files_a[rel] for rel in sorted(files_a.keys() - files_b.keys())},
        extra={rel: files_b[rel] for rel in sorted(files_b.keys() - files_a.keys())},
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
        if not bundle.is_dir():
            print(f"error: {bundle} is not a directory", file=sys.stderr)
            return 2
        if not has_file(bundle):
            print(f"error: {bundle} holds no file", file=sys.stderr)
            return 2
    try:
        args.output.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"error: cannot create {args.output}: {exc.strerror}", file=sys.stderr)
        return 2
    result = compare(args.bundle_a, args.bundle_b)
    (args.output / JSON_NAME).write_text(render_json(result), encoding="utf-8")
    (args.output / MARKDOWN_NAME).write_text(render_markdown(result), encoding="utf-8")
    print(
        f"identical {len(result.identical)}, different {len(result.different)}, "
        f"only in A {len(result.missing)}, only in B {len(result.extra)}; "
        f"report in {printable(args.output)}"
    )
    return 1 if args.fail_on_diff and not result.is_identical else 0


if __name__ == "__main__":
    sys.exit(main())
