"""Links, line numbers and CSV errors in ``tools/check_fixtures_manifest.py`` (issue #2398)."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_fixtures_manifest.py"
HEADER = "file,license,sha256\n"
SHA = hashlib.sha256(b"x").hexdigest()
ROW = f"a.stl,MIT,{SHA}\n"
NO_TARGET = "link without a target"
TO_DIRECTORY = "link to a directory; add the files themselves"

needs_links = pytest.mark.skipif(sys.platform == "win32", reason="symbolic links on Windows")


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_fixtures_manifest", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def _fixtures(tmp_path: Path, manifest: str | None) -> Path:
    """A fixtures directory ``m`` with ``a.stl``, and ``ext/c.stl`` beside it."""
    directory = tmp_path / "m"
    directory.mkdir()
    (directory / "a.stl").write_bytes(b"x")
    (tmp_path / "ext").mkdir()
    (tmp_path / "ext" / "c.stl").write_bytes(b"x")
    if manifest is not None:
        (directory / "MANIFEST.csv").write_text(manifest, encoding="utf-8", newline="")
    return directory


@needs_links
@pytest.mark.parametrize("row", ["", f"b.stl,MIT,{SHA}\n"], ids=["no row", "row"])
@pytest.mark.parametrize(
    ("target", "problem"),
    [("nowhere", NO_TARGET), ("b.stl", NO_TARGET), ("../ext", TO_DIRECTORY)],
    ids=["dangling", "loop", "directory"],
)
def test_bad_link_is_one_problem(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    target: str,
    problem: str,
    row: str,
) -> None:
    directory = _fixtures(tmp_path, HEADER + ROW + row)
    (directory / "b.stl").symlink_to(target)
    assert tool.main([str(directory)]) == 1
    assert capsys.readouterr().err == f"b.stl: {problem}\n"


@needs_links
def test_bad_link_is_reported_next_to_a_missing_manifest(tmp_path: Path) -> None:
    directory = _fixtures(tmp_path, None)
    (directory / "b.stl").symlink_to("nowhere")
    assert tool.check(directory) == [
        f"b.stl: {NO_TARGET}",
        "MANIFEST.csv is missing but fixtures exist: a.stl",
    ]


@needs_links
def test_manifest_that_is_a_dangling_link_is_a_problem(tmp_path: Path) -> None:
    (tmp_path / "MANIFEST.csv").symlink_to("nowhere")
    assert tool.check(tmp_path) == [f"MANIFEST.csv: {NO_TARGET}"]


@needs_links
def test_link_to_a_file_needs_a_row_and_passes_with_one(tmp_path: Path) -> None:
    directory = _fixtures(tmp_path, HEADER + ROW)
    (directory / "b.stl").symlink_to("../ext/c.stl")
    assert tool.check(directory) == ["b.stl: no row in MANIFEST.csv"]
    with (directory / "MANIFEST.csv").open("a", encoding="utf-8") as handle:
        handle.write(f"b.stl,MIT,{SHA}\n")
    assert tool.check(directory) == []


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["LF", "CRLF"])
def test_line_number_counts_blank_lines(tmp_path: Path, newline: str) -> None:
    text = f"{HEADER}\n\na.stl,TODO,{SHA}\n\nghost.stl,MIT,{SHA}\n"
    directory = _fixtures(tmp_path, text.replace("\n", newline))
    assert tool.check(directory) == [
        "MANIFEST.csv:4 (a.stl): license is empty or a TODO",
        "MANIFEST.csv:6 (ghost.stl): file does not exist",
    ]


def test_line_number_is_the_first_line_of_a_row_that_spans_several(tmp_path: Path) -> None:
    text = f'{HEADER}\na.stl,"TODO\nask\n",{SHA}\nghost.stl,"MIT,{SHA}\nb.stl,MIT,{SHA}\n'
    directory = _fixtures(tmp_path, text)
    assert tool.check(directory) == [
        "MANIFEST.csv:3 (a.stl): license is empty or a TODO",
        "MANIFEST.csv:6 (ghost.stl): sha256 is not 64 hex digits",
        "MANIFEST.csv:6 (ghost.stl): file does not exist",
    ]


@pytest.mark.parametrize(
    ("start", "line"),
    [
        (f'{HEADER}a.stl,"MIT,{SHA}\n', 2),
        (f'{HEADER}{ROW}\n\nb.stl,"MIT\n', 5),
        ('file,"license\n', 1),
    ],
    ids=["first row", "after blank lines", "header"],
)
def test_unclosed_quote_in_a_large_file_is_one_problem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], start: str, line: int
) -> None:
    limit = csv.field_size_limit()
    directory = _fixtures(tmp_path, start + "y" * (limit + 1) + "\n")
    assert tool.main([str(directory)]) == 1
    assert capsys.readouterr().err == (
        f"MANIFEST.csv: not readable as CSV from line {line} on "
        f"(field larger than field limit ({limit})); look for a quote that is not closed\n"
    )
