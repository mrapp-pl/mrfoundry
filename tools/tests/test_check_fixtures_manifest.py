"""Tests for ``tools/check_fixtures_manifest.py`` (guard for ``tests/fixtures/geometry/``)."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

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
HEADER = "file,license,sha256\n"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(directory: Path, body: str, header: str = HEADER) -> None:
    (directory / "MANIFEST.csv").write_text(header + body, encoding="utf-8")


def test_absent_and_empty_directory_pass(tmp_path: Path) -> None:
    assert tool.check(tmp_path / "nope") == []
    assert tool.check(tmp_path) == []


def test_current_repository_passes() -> None:
    assert tool.check(tool.DEFAULT_DIR) == []


def test_consistent_manifest_passes(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.stl").write_bytes(b"solid a")
    (tmp_path / "sub" / "b.step").write_bytes(b"STEP")
    _manifest(tmp_path, f"a.stl,CC0-1.0,{_sha(b'solid a')}\nsub/b.step,MIT,{_sha(b'STEP')}\n")
    assert tool.check(tmp_path) == []


def test_file_without_manifest_fails(tmp_path: Path) -> None:
    (tmp_path / "a.stl").write_bytes(b"x")
    assert "MANIFEST.csv is missing" in tool.check(tmp_path)[0]


def test_unlisted_file_fails(tmp_path: Path) -> None:
    (tmp_path / "a.stl").write_bytes(b"x")
    _manifest(tmp_path, "")
    assert tool.check(tmp_path) == ["a.stl: no row in MANIFEST.csv"]


def test_missing_file_wrong_hash_and_bad_license(tmp_path: Path) -> None:
    (tmp_path / "a.stl").write_bytes(b"x")
    _manifest(
        tmp_path,
        f"a.stl,TODO(source),{_sha(b'other')}\nghost.stl,MIT,{_sha(b'x')}\nbad.stl,MIT,xyz\n",
    )
    text = "\n".join(tool.check(tmp_path))
    assert "license is empty or a TODO" in text
    assert "sha256 does not match" in text
    assert "ghost.stl): file does not exist" in text
    assert "bad.stl): sha256 is not 64 hex digits" in text


def test_duplicate_row_and_missing_column(tmp_path: Path) -> None:
    (tmp_path / "a.stl").write_bytes(b"x")
    _manifest(tmp_path, f"a.stl,MIT,{_sha(b'x')}\na.stl,MIT,{_sha(b'x')}\n")
    assert any("duplicate row" in p for p in tool.check(tmp_path))
    _manifest(tmp_path, "a.stl,MIT\n", header="file,license\n")
    assert tool.check(tmp_path) == ["MANIFEST.csv: missing column(s): sha256"]


def test_lfs_pointer_uses_oid(tmp_path: Path) -> None:
    oid = _sha(b"real content")
    pointer = f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize 12\n"
    (tmp_path / "a.stl").write_bytes(pointer.encode("ascii"))
    _manifest(tmp_path, f"a.stl,MIT,{oid}\n")
    assert tool.check(tmp_path) == []


def test_main_exit_codes(tmp_path: Path) -> None:
    assert tool.main([str(tmp_path)]) == 0
    (tmp_path / "a.stl").write_bytes(b"x")
    assert tool.main([str(tmp_path)]) == 1
