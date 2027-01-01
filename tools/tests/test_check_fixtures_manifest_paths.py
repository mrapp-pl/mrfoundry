"""``tools/check_fixtures_manifest.py`` refuses a row whose file is outside the directory."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_fixtures_manifest.py"
OUTSIDE = "path must be relative and inside the fixtures directory"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_fixtures_manifest", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fixtures(tmp_path: Path, row: str) -> Path:
    """A fixtures directory ``g`` with ``a.stl`` listed, plus ``out/x.stl`` beside it."""
    directory = tmp_path / "g"
    (directory / "sub").mkdir(parents=True)
    (directory / "a.stl").write_bytes(b"solid a")
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x.stl").write_bytes(b"other")
    (directory / "MANIFEST.csv").write_text(
        f"file,license,sha256\na.stl,CC0,{_sha(b'solid a')}\n{row}\n", encoding="utf-8"
    )
    return directory


def test_parent_part_is_refused(tmp_path: Path) -> None:
    directory = _fixtures(tmp_path, f"../out/x.stl,CC0,{_sha(b'other')}")
    assert tool.check(directory) == [f"MANIFEST.csv:3 (../out/x.stl): {OUTSIDE}"]
    assert tool.main([str(directory)]) == 1


def test_parent_part_inside_the_path_is_refused(tmp_path: Path) -> None:
    directory = _fixtures(tmp_path, f"sub/../../out/x.stl,CC0,{_sha(b'other')}")
    assert tool.check(directory) == [f"MANIFEST.csv:3 (sub/../../out/x.stl): {OUTSIDE}"]


def test_absolute_path_is_refused(tmp_path: Path) -> None:
    outside = (tmp_path / "out" / "x.stl").as_posix()
    directory = _fixtures(tmp_path, f"{outside},CC0,{_sha(b'other')}")
    assert tool.check(directory) == [f"MANIFEST.csv:3 ({outside}): {OUTSIDE}"]
    assert tool.main([str(directory)]) == 1


def test_absolute_path_to_a_listed_file_is_reported_as_such(tmp_path: Path) -> None:
    # Before the fix the row passed and only "a.stl: no row" hid the real problem.
    directory = _fixtures(tmp_path, "")
    absolute = (directory / "a.stl").as_posix()
    (directory / "MANIFEST.csv").write_text(
        f"file,license,sha256\n{absolute},CC0,{_sha(b'solid a')}\n", encoding="utf-8"
    )
    assert tool.check(directory) == [
        f"MANIFEST.csv:2 ({absolute}): {OUTSIDE}",
        "a.stl: no row in MANIFEST.csv",
    ]


@pytest.mark.parametrize("name", ["sub\\a.stl", "..\\out\\x.stl", "C:/out/x.stl", "C:x.stl"])
def test_backslash_or_windows_drive_is_refused(tmp_path: Path, name: str) -> None:
    directory = _fixtures(tmp_path, f"{name},CC0,{_sha(b'other')}")
    assert tool.check(directory) == [f"MANIFEST.csv:3 ({name}): {OUTSIDE}"]
    assert tool.main([str(directory)]) == 1


@pytest.mark.parametrize("name", ["a.stl", "sub/b.stl", "sub/..b.stl", "x..y.stl"])
def test_relative_paths_inside_the_directory_are_accepted(name: str) -> None:
    assert tool.is_inside_path(name)


def test_file_in_a_subdirectory_passes(tmp_path: Path) -> None:
    directory = _fixtures(tmp_path, f"sub/b.stl,CC0,{_sha(b'b')}")
    (directory / "sub" / "b.stl").write_bytes(b"b")
    assert tool.check(directory) == []
