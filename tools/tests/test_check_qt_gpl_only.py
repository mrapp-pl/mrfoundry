"""Tests for ``tools/check_qt_gpl_only.py`` (fake bundles in ``tmp_path``)."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_qt_gpl_only.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_qt_gpl_only", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _touch(root: Path, rel: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")


ALLOWED = [
    "Qt6Core.dll",
    "Qt6Quick.dll",
    "Qt6QmlWorkerScript.dll",
    "Qt6QmlMeta.dll",
    "Qt6Svg.dll",
    "QtCore.pyd",
    "qwindows.dll",
]
GPL = {
    "Qt6VirtualKeyboard.dll": "Qt Virtual Keyboard",
    "qtvirtualkeyboardplugin.dll": "Qt Virtual Keyboard",
    "QtGraphs.pyd": "Qt Graphs",
    "Qt6Quick3DPhysics.dll": "Qt Quick 3D Physics",
    "Qt6LottieVectorImageHelpers.dll": "Qt Lottie Animation",
    "Qt6HttpServer.dll": "Qt HTTP Server",
    "QT6MQTT.DLL": "Qt MQTT",
    # Not on the licensing page; GPL_ONLY_QT_MODULES_NOT_ON_PAGE.
    "Qt6DataVisualization.dll": "Qt Data Visualization",
    "QtDataVisualization.pyd": "Qt Data Visualization",
    "Qt6DataVisualizationQml.dll": "Qt Data Visualization",
}


@pytest.mark.parametrize("name", ALLOWED)
def test_allowed_files_are_not_flagged(tool: ModuleType, name: str) -> None:
    assert tool.gpl_only_module(name) is None


@pytest.mark.parametrize(("name", "module"), GPL.items())
def test_gpl_only_files_are_flagged(tool: ModuleType, name: str, module: str) -> None:
    assert tool.gpl_only_module(name) == module


def test_non_native_file_is_ignored(tool: ModuleType) -> None:
    assert tool.gpl_only_module("Qt6VirtualKeyboard.txt") is None


def test_clean_bundle_passes(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ALLOWED:
        _touch(tmp_path, f"_internal/PySide6/{name}")
    assert tool.main([str(tmp_path)]) == 0
    assert "OK" in capsys.readouterr().out


def test_bundle_with_gpl_only_module_fails(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _touch(tmp_path, "_internal/PySide6/Qt6Core.dll")
    _touch(tmp_path, "_internal/PySide6/Qt6VirtualKeyboard.dll")
    _touch(tmp_path, "_internal/PySide6/plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll")
    assert tool.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "::error::2 file(s)" in out
    assert "_internal/PySide6/Qt6VirtualKeyboard.dll" in out
    assert tool.QT_LICENSING_URL in out


def test_warn_only_exits_zero_with_warning(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _touch(tmp_path, "_internal/PySide6/Qt6Graphs.dll")
    assert tool.main([str(tmp_path), "--warn-only"]) == 0
    assert "::warning::1 file(s)" in capsys.readouterr().out


def test_missing_bundle_is_an_error(tool: ModuleType, tmp_path: Path) -> None:
    assert tool.main([str(tmp_path / "nope")]) == 1


def test_bundle_with_data_visualization_fails(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The two files CI run 47728953057 bundled before the spec filtered them out.
    _touch(tmp_path, "_internal/PySide6/Qt6Core.dll")
    _touch(tmp_path, "_internal/PySide6/Qt6DataVisualization.dll")
    _touch(tmp_path, "_internal/PySide6/QtDataVisualization.pyd")
    assert tool.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "::error::2 file(s)" in out
    assert "_internal/PySide6/Qt6DataVisualization.dll  (Qt Data Visualization)" in out
    assert "_internal/PySide6/QtDataVisualization.pyd  (Qt Data Visualization)" in out


def test_page_and_extra_lists_do_not_overlap(tool: ModuleType) -> None:
    assert not set(tool.GPL_ONLY_QT_MODULES) & set(tool.GPL_ONLY_QT_MODULES_NOT_ON_PAGE)
