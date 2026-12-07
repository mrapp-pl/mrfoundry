"""The application icon files are in place and the icon loads every size."""

import importlib.util
import struct
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.app_icon import ICON_SIZES, RESOURCES_DIR, app_icon, icon_image

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

_BUILD_TOOL = Path(__file__).resolve().parents[3] / "tools" / "build_app_icon.py"


def _load_build_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_app_icon", _BUILD_TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png_size(path: Path) -> tuple[int, int]:
    width, height = struct.unpack(">II", path.read_bytes()[16:24])
    return width, height


def test_master_artwork_is_committed() -> None:
    assert (RESOURCES_DIR / "mrfoundry.svg").is_file()


@pytest.mark.parametrize("size", ICON_SIZES)
def test_png_image_has_its_size(size: int) -> None:
    assert _png_size(icon_image(size)) == (size, size)


def test_sizes_match_the_build_tool() -> None:
    tool = _load_build_tool()
    assert tool.ICON_SIZES == ICON_SIZES
    assert tool.RESOURCES_DIR == RESOURCES_DIR


def test_ico_file_holds_every_size() -> None:
    tool = _load_build_tool()
    assert sorted(tool.ico_sizes((RESOURCES_DIR / "mrfoundry.ico").read_bytes())) == sorted(
        ICON_SIZES
    )


@pytest.mark.gui
def test_app_icon_lists_every_size(qapp: "QApplication") -> None:
    icon = app_icon()
    assert not icon.isNull()
    assert sorted(size.width() for size in icon.availableSizes()) == sorted(ICON_SIZES)
