"""Encoding of ``MANIFEST.csv`` in ``tools/check_fixtures_manifest.py``: non-UTF-8 and BOM."""

from __future__ import annotations

import codecs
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
CONTENT = b"x"
DIGEST = hashlib.sha256(CONTENT).hexdigest()
NOT_UTF8 = "MANIFEST.csv: not UTF-8 text; save it with UTF-8 encoding"


def _fixture(directory: Path, manifest: bytes) -> None:
    (directory / "a.stl").write_bytes(CONTENT)
    (directory / "MANIFEST.csv").write_bytes(manifest)


def test_non_utf8_manifest_gives_one_problem(tmp_path: Path) -> None:
    _fixture(tmp_path, b"file,license,sha256\na.stl,CC0 \xff," + DIGEST.encode() + b"\n")
    assert tool.check(tmp_path) == [NOT_UTF8]


def test_non_utf8_byte_after_many_rows_is_still_reported(tmp_path: Path) -> None:
    rows = b"".join(f"f{i}.stl,MIT,{DIGEST}\n".encode() for i in range(5000))
    _fixture(tmp_path, b"file,license,sha256\n" + rows + b"a.stl,caf\xe9," + DIGEST.encode())
    assert tool.check(tmp_path) == [NOT_UTF8]


def test_main_reports_a_non_utf8_manifest_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fixture(tmp_path, b"file,license,sha256\na.stl,CC0 \xff," + DIGEST.encode() + b"\n")
    assert tool.main([str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.err == NOT_UTF8 + "\n"
    assert captured.out == ""


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_manifest_with_a_utf8_bom_reads_like_one_without(tmp_path: Path, newline: bytes) -> None:
    body = newline.join([b"file,license,sha256", b"a.stl,CC0," + DIGEST.encode(), b""])
    _fixture(tmp_path, body)
    assert tool.check(tmp_path) == []
    _fixture(tmp_path, codecs.BOM_UTF8 + body)
    assert tool.check(tmp_path) == []


def test_manifest_with_a_utf8_bom_still_reports_real_problems(tmp_path: Path) -> None:
    _fixture(tmp_path, codecs.BOM_UTF8 + b"file,license,sha256\na.stl,TODO," + b"0" * 64 + b"\n")
    assert tool.check(tmp_path) == [
        "MANIFEST.csv:2 (a.stl): license is empty or a TODO",
        "MANIFEST.csv:2 (a.stl): sha256 does not match the file",
    ]


def test_non_ascii_utf8_license_is_accepted(tmp_path: Path) -> None:
    _fixture(
        tmp_path,
        f"file,license,sha256\na.stl,CC-BY-4.0 © Example Author,{DIGEST}\n".encode(),
    )
    assert tool.check(tmp_path) == []
