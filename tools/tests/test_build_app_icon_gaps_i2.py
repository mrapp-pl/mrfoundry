"""Tests for ``tools/build_app_icon.py`` (I2): the ICO reader, the SVG renderer, the checks and
the command line, on copies of the icon folder so that the committed files are not touched."""

from __future__ import annotations

import importlib.util
import shutil
import struct
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "build_app_icon.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_app_icon_i2", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def _png(width: int, height: int) -> bytes:
    """A PNG of the given size with only the header chunks the tool reads."""
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    pixels = zlib.compress(b"".join(b"\x00" + b"\x00" * 4 * width for _ in range(height)))
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


@pytest.fixture
def icons(tmp_path: Path) -> Path:
    """A copy of the committed icon folder (SVG, PNGs, ICO) in the test's temporary directory."""
    folder = tmp_path / "resources"
    shutil.copytree(tool.RESOURCES_DIR, folder)
    return folder


def test_ico_sizes_rejects_a_file_that_is_not_an_icon() -> None:
    with pytest.raises(ValueError, match="not an icon file"):
        tool.ico_sizes(b"\x00" * 6)


def test_ico_sizes_rejects_a_directory_entry_that_does_not_match_its_image() -> None:
    data = bytearray(tool.ico_bytes([_png(16, 16)]))
    data[6] = 32  # the width in the directory entry of image 0 now says 32 px
    with pytest.raises(ValueError, match="entry 0 does not match"):
        tool.ico_sizes(bytes(data))


def test_render_png_has_the_requested_size(tmp_path: Path) -> None:
    image = tool.render_png(tool.RESOURCES_DIR / tool.SVG_NAME, 64)
    assert tool.png_size(image) == (64, 64)


def test_render_png_rejects_a_file_that_is_not_svg(tmp_path: Path) -> None:
    bad = tmp_path / "bad.svg"
    bad.write_bytes(b"this is not an svg document")
    with pytest.raises(ValueError, match="not a valid SVG"):
        tool.render_png(bad, 16)


def test_check_reports_a_missing_svg(icons: Path) -> None:
    (icons / tool.SVG_NAME).unlink()
    assert tool.check(icons) == [f"{icons / tool.SVG_NAME}: missing"]


def test_check_reports_a_png_that_is_not_a_png(icons: Path) -> None:
    path = icons / tool.png_name(24)
    path.write_bytes(b"garbage")
    assert tool.check(icons) == [f"{path}: not a PNG image"]


def test_check_reports_a_missing_ico(icons: Path) -> None:
    (icons / tool.ICO_NAME).unlink()
    assert tool.check(icons) == [f"{icons / tool.ICO_NAME}: missing (run tools/build_app_icon.py)"]


def test_check_reports_an_ico_that_cannot_be_read(icons: Path) -> None:
    ico = icons / tool.ICO_NAME
    ico.write_bytes(b"junk")  # shorter than the header: struct.error inside ico_sizes
    (problem,) = tool.check(icons)
    assert problem.startswith(f"{ico}: ")
    assert "buffer" in problem


def test_check_reports_an_ico_with_the_wrong_sizes(icons: Path) -> None:
    ico = icons / tool.ICO_NAME
    ico.write_bytes(tool.ico_bytes([_png(16, 16)]))
    (problem,) = tool.check(icons)
    assert problem == f"{ico}: sizes [16], expected {list(tool.ICON_SIZES)}"


def test_main_builds_every_file_and_reports_each(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "only-svg"
    folder.mkdir()
    shutil.copy(tool.RESOURCES_DIR / tool.SVG_NAME, folder)
    assert tool.main(["--resources", str(folder)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == len(tool.ICON_SIZES) + 1
    assert all(line.startswith("wrote ") for line in lines)
    assert lines[-1] == f"wrote {folder / tool.ICO_NAME}"
    assert tool.check(folder) == []


def test_main_check_fails_on_an_empty_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert tool.main(["--check", "--resources", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    # the SVG, nine PNG files and the ICO file are each one problem
    assert len(captured.err.splitlines()) == len(tool.ICON_SIZES) + 2
    assert f"{tmp_path / tool.SVG_NAME}: missing" in captured.err
