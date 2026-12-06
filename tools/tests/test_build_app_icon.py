"""Tests for ``tools/build_app_icon.py``."""

import importlib.util
import shutil
import struct
import zlib
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "build_app_icon.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_app_icon", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png(width: int, height: int) -> bytes:
    """A minimal valid PNG of the given size (one transparent black pixel row per line)."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    pixels = zlib.compress(b"".join(b"\x00" + b"\x00" * 4 * width for _ in range(height)))
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


def test_committed_icon_files_are_complete() -> None:
    tool = _load_tool()
    assert tool.main(["--check"]) == 0


def test_ico_round_trip_keeps_sizes_and_images() -> None:
    tool = _load_tool()
    images = [_png(16, 16), _png(48, 48), _png(256, 256)]
    data = tool.ico_bytes(images)
    assert tool.ico_sizes(data) == [16, 48, 256]
    # The last image ends the file; 256 px is stored as 0 in the directory entry.
    assert data.endswith(images[-1])
    assert data[6 + 2 * 16] == 0


def test_ico_rejects_non_square_images() -> None:
    tool = _load_tool()
    with pytest.raises(ValueError, match="square"):
        tool.ico_bytes([_png(16, 32)])


def test_png_size_rejects_other_files() -> None:
    tool = _load_tool()
    with pytest.raises(ValueError, match="PNG"):
        tool.png_size(b"GIF89a" + b"\x00" * 30)


def test_build_writes_every_size(tmp_path: Path) -> None:
    tool = _load_tool()
    shutil.copy(tool.RESOURCES_DIR / tool.SVG_NAME, tmp_path)
    written = tool.build(tmp_path)
    assert len(written) == len(tool.ICON_SIZES) + 1
    assert tool.check(tmp_path) == []


def test_check_reports_a_missing_and_a_wrong_size_image(tmp_path: Path) -> None:
    tool = _load_tool()
    shutil.copytree(tool.RESOURCES_DIR, tmp_path, dirs_exist_ok=True)
    (tmp_path / tool.png_name(16)).unlink()
    (tmp_path / tool.png_name(32)).write_bytes(_png(31, 31))
    problems = tool.check(tmp_path)
    assert len(problems) == 2
    assert "missing" in problems[0]
    assert "31x31" in problems[1]
