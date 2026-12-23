"""Coverage gaps (round 3, L9) for ``tools/check_fixtures_manifest.py``: LFS pointers."""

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
HEADER = "file,license,sha256\n"
OID = "ab" * 32
LFS_POINTER = (
    f"version https://git-lfs.github.com/spec/v1\noid sha256:{OID}\nsize 12345\n"
).encode("ascii")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(directory: Path, body: str, header: str = HEADER) -> None:
    (directory / "MANIFEST.csv").write_text(header + body, encoding="utf-8")


def test_lfs_pointer_digest_is_the_oid_not_the_pointer_hash(tmp_path: Path) -> None:
    path = tmp_path / "big.stl"
    path.write_bytes(LFS_POINTER)
    assert tool.file_sha256(path) == OID
    assert tool.file_sha256(path) != _sha(LFS_POINTER)


def test_lfs_pointer_in_the_manifest_passes(tmp_path: Path) -> None:
    (tmp_path / "big.stl").write_bytes(LFS_POINTER)
    _manifest(tmp_path, f"big.stl,CC0-1.0,{OID}\n")
    assert tool.check(tmp_path) == []


def test_lfs_magic_without_an_oid_line_is_hashed_as_plain_bytes(tmp_path: Path) -> None:
    data = b"version https://git-lfs.github.com/spec/v1\nsize 1\n"
    path = tmp_path / "odd.stl"
    path.write_bytes(data)
    assert tool.file_sha256(path) == _sha(data)


def test_long_file_that_starts_with_the_lfs_magic_is_hashed_as_bytes(tmp_path: Path) -> None:
    # The pointer rule applies only to small files (under 1024 bytes); a real file is hashed.
    data = b"version https://git-lfs.github.com/spec/v1\n" + b"x" * 2000
    path = tmp_path / "real.stl"
    path.write_bytes(data)
    assert tool.file_sha256(path) == _sha(data)


def test_plain_file_digest_is_sha256_of_its_content(tmp_path: Path) -> None:
    path = tmp_path / "a.stl"
    path.write_bytes(b"solid a")
    assert tool.file_sha256(path) == _sha(b"solid a")


def test_row_with_an_empty_file_name_is_reported_and_skipped(tmp_path: Path) -> None:
    (tmp_path / "a.stl").write_bytes(b"x")
    _manifest(tmp_path, f",MIT,{_sha(b'x')}\na.stl,MIT,{_sha(b'x')}\n")
    problems = tool.check(tmp_path)
    assert problems == ["MANIFEST.csv:2 (?): empty file name"]


def test_manifest_without_a_required_column_stops_at_that_error(tmp_path: Path) -> None:
    (tmp_path / "a.stl").write_bytes(b"x")
    (tmp_path / "MANIFEST.csv").write_text("file,license\na.stl,MIT\n", encoding="utf-8")
    assert tool.check(tmp_path) == ["MANIFEST.csv: missing column(s): sha256"]


def test_directory_with_only_a_manifest_passes(tmp_path: Path) -> None:
    _manifest(tmp_path, "")
    assert tool.check(tmp_path) == []


def test_path_that_is_a_file_and_not_a_directory_passes(tmp_path: Path) -> None:
    path = tmp_path / "file.txt"
    path.write_text("x", encoding="utf-8")
    assert tool.check(path) == []


def test_main_returns_one_and_prints_each_problem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "a.stl").write_bytes(b"x")
    assert tool.main([str(tmp_path)]) == 1
    assert "MANIFEST.csv is missing but fixtures exist: a.stl" in capsys.readouterr().err
    assert tool.main([str(tmp_path / "absent")]) == 0
