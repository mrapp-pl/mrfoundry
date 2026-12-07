"""Tests for ``tools/bundle_metadata.py`` (uv_cache.json out of the bundle)."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bundle_metadata.py"

CACHE_ROW = "mrf_app-0.0.0.dist-info/uv_cache.json,sha256=xyz,194\r\n"
RECORD = (
    "mrf_app/__init__.py,sha256=abc,10\r\n"
    "mrf_app-0.0.0.dist-info/METADATA,sha256=def,20\r\n"
    + CACHE_ROW
    + "mrf_app-0.0.0.dist-info/RECORD,,\r\n"
)


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bundle_metadata", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("mrf_app-0.0.0.dist-info/uv_cache.json", True),
        ("_internal\\mrf_mesh-0.0.0.dist-info\\uv_cache.json", True),
        ("mrf_app-0.0.0.dist-info/METADATA", False),
        ("uv_cache.json", False),
        ("other/uv_cache.json", False),
    ],
)
def test_is_uv_cache(tool: ModuleType, name: str, expected: bool) -> None:
    assert tool.is_uv_cache(name) is expected


def test_record_loses_only_the_uv_cache_row(tool: ModuleType) -> None:
    assert tool.record_without_uv_cache(RECORD) == RECORD.replace(CACHE_ROW, "")


def test_record_without_uv_cache_is_unchanged(tool: ModuleType) -> None:
    text = "a/b.py,sha256=1,2\n"
    assert tool.record_without_uv_cache(text) == text


def test_without_uv_cache_drops_file_and_rewrites_record(tool: ModuleType, tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    record = src / "RECORD"
    record.write_bytes(RECORD.encode())
    cache = src / "uv_cache.json"
    cache.write_text("{}")
    meta = src / "METADATA"
    meta.write_text("m")
    toc = [
        ("mrf_app-0.0.0.dist-info/uv_cache.json", str(cache), "DATA"),
        ("mrf_app-0.0.0.dist-info/RECORD", str(record), "DATA"),
        ("mrf_app-0.0.0.dist-info/METADATA", str(meta), "DATA"),
    ]
    out = tool.without_uv_cache(toc, tmp_path / "work")
    assert [e[0] for e in out] == [
        "mrf_app-0.0.0.dist-info/RECORD",
        "mrf_app-0.0.0.dist-info/METADATA",
    ]
    assert out[0][2] == "DATA"
    assert b"uv_cache" not in Path(out[0][1]).read_bytes()
    assert out[1][1] == str(meta)
    assert record.read_bytes() == RECORD.encode()  # the installed file is not touched


def test_find_uv_cache(tool: ModuleType, tmp_path: Path) -> None:
    folder = tmp_path / "_internal" / "p-1.dist-info"
    folder.mkdir(parents=True)
    (folder / "uv_cache.json").write_text("{}")
    (folder / "METADATA").write_text("m")
    assert tool.find_uv_cache(tmp_path) == ["_internal/p-1.dist-info/uv_cache.json"]
