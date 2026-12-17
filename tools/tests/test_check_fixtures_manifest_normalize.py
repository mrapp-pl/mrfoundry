"""``tools/check_fixtures_manifest.py`` normalizes the ``file`` column (issue #1475)."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_fixtures_manifest.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_fixtures_manifest", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()

SHA_X = hashlib.sha256(b"x").hexdigest()


def _fixtures(tmp_path: Path, rows: list[str]) -> Path:
    """A fixtures directory ``m`` with ``a.stl`` and ``sub/b.stl`` (content ``x``)."""
    directory = tmp_path / "m"
    (directory / "sub").mkdir(parents=True)
    (directory / "a.stl").write_bytes(b"x")
    (directory / "sub" / "b.stl").write_bytes(b"x")
    body = "".join(f"{row}\n" for row in rows)
    (directory / "MANIFEST.csv").write_text(f"file,license,sha256\n{body}", encoding="utf-8")
    return directory


@pytest.mark.parametrize(
    ("a_name", "b_name"),
    [
        ("./a.stl", "./sub/b.stl"),
        ("a.stl", "sub//b.stl"),
        ("./a.stl", "sub/./b.stl"),
        ("a.stl/", "sub/b.stl/"),
    ],
)
def test_a_non_normalized_path_counts_as_a_row(tmp_path: Path, a_name: str, b_name: str) -> None:
    directory = _fixtures(tmp_path, [f"{a_name},MIT,{SHA_X}", f"{b_name},MIT,{SHA_X}"])
    assert tool.check(directory) == []
    assert tool.main([str(directory)]) == 0


def test_a_duplicate_with_dot_slash_is_reported(tmp_path: Path) -> None:
    directory = _fixtures(
        tmp_path,
        [f"./a.stl,MIT,{SHA_X}", f"a.stl,MIT,{SHA_X}", f"sub/b.stl,MIT,{SHA_X}"],
    )
    assert tool.check(directory) == ["MANIFEST.csv:3 (a.stl): duplicate row"]
    assert tool.main([str(directory)]) == 1


def test_a_duplicate_with_double_slash_is_reported(tmp_path: Path) -> None:
    directory = _fixtures(
        tmp_path,
        [f"a.stl,MIT,{SHA_X}", f"sub/b.stl,MIT,{SHA_X}", f"sub//b.stl,MIT,{SHA_X}"],
    )
    assert tool.check(directory) == ["MANIFEST.csv:4 (sub//b.stl): duplicate row"]
