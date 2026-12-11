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


# Every Qt6*.dll of the PySide6 6.12.1 wheels (Essentials, Addons, Pdf, WebEngine) whose
# sources at the matching Qt tag offer no LGPL (SPDX headers and licenseRule.json; per-module
# table in the PR that added this list). Each one must be flagged.
GPL_ONLY_SHIPPED_DLLS = {
    "Qt6CanvasPainter.dll": "Qt Canvas Painter",
    "Qt6Charts.dll": "Qt Charts",
    "Qt6ChartsQml.dll": "Qt Charts",
    "Qt6DataVisualization.dll": "Qt Data Visualization",
    "Qt6DataVisualizationQml.dll": "Qt Data Visualization",
    "Qt6Designer.dll": "Qt Designer",
    "Qt6DesignerComponents.dll": "Qt Designer",
    "Qt6Graphs.dll": "Qt Graphs",
    "Qt6Graphs2DImpl.dll": "Qt Graphs",
    "Qt6GraphsWidgets.dll": "Qt Graphs",
    "Qt6HttpServer.dll": "Qt HTTP Server",
    "Qt6Lottie.dll": "Qt Lottie Animation",
    "Qt6LottieVectorImageGenerator.dll": "Qt Lottie Animation",
    "Qt6LottieVectorImageHelpers.dll": "Qt Lottie Animation",
    "Qt6NetworkAuth.dll": "Qt Network Authorization",
    "Qt6QmlCompiler.dll": "Qt Qml Compiler",
    "Qt6Quick3D.dll": "Qt Quick 3D",
    "Qt6Quick3DAssetImport.dll": "Qt Quick 3D",
    "Qt6Quick3DAssetUtils.dll": "Qt Quick 3D",
    "Qt6Quick3DEffects.dll": "Qt Quick 3D",
    "Qt6Quick3DGlslParser.dll": "Qt Quick 3D",
    "Qt6Quick3DHelpers.dll": "Qt Quick 3D",
    "Qt6Quick3DHelpersImpl.dll": "Qt Quick 3D",
    "Qt6Quick3DIblBaker.dll": "Qt Quick 3D",
    "Qt6Quick3DParticleEffects.dll": "Qt Quick 3D",
    "Qt6Quick3DParticles.dll": "Qt Quick 3D",
    "Qt6Quick3DRuntimeRender.dll": "Qt Quick 3D",
    "Qt6Quick3DUtils.dll": "Qt Quick 3D",
    "Qt6Quick3DXr.dll": "Qt Quick 3D",
    "Qt6Quick3DPhysics.dll": "Qt Quick 3D Physics",
    "Qt6Quick3DPhysicsHelpers.dll": "Qt Quick 3D Physics",
    "Qt6QuickTimeline.dll": "Qt Quick Timeline",
    "Qt6QuickTimelineBlendTrees.dll": "Qt Quick Timeline",
    "Qt6VirtualKeyboard.dll": "Qt Virtual Keyboard",
    "Qt6VirtualKeyboardQml.dll": "Qt Virtual Keyboard",
    "Qt6VirtualKeyboardSettings.dll": "Qt Virtual Keyboard",
    # Python bindings of the modules not on the licensing page.
    "QtCharts.pyd": "Qt Charts",
    "QtDesigner.pyd": "Qt Designer",
}

# Shipped Qt libraries whose sources offer LGPL-3.0-only (BSD-3-Clause for ActiveQt): none
# may be flagged. Qt6Quick3DSpatialAudio.dll (qtmultimedia, LGPL) is left out on purpose: its
# name starts with the Quick 3D stem, so it is flagged. Harmless: the app does not use it.
LGPL_SHIPPED_FILES = [
    "Qt6Concurrent.dll",
    "Qt6Core.dll",
    "Qt6DBus.dll",
    "Qt6Gui.dll",
    "Qt6Network.dll",
    "Qt6OpenGL.dll",
    "Qt6OpenGLWidgets.dll",
    "Qt6PrintSupport.dll",
    "Qt6Sql.dll",
    "Qt6Test.dll",
    "Qt6Widgets.dll",
    "Qt6Xml.dll",
    "Qt63DCore.dll",
    "Qt63DQuickScene3D.dll",
    "Qt6Bluetooth.dll",
    "Qt6Nfc.dll",
    "Qt6Help.dll",
    "Qt6UiTools.dll",
    "Qt6LabsStyleKit.dll",
    "Qt6Location.dll",
    "Qt6Multimedia.dll",
    "Qt6SpatialAudio.dll",
    "Qt6Positioning.dll",
    "Qt6Qml.dll",
    "Qt6QmlDesignSupport.dll",
    "Qt6Quick.dll",
    "Qt6QuickControls2Native.dll",
    "Qt6QuickShapesDesignHelpers.dll",
    "Qt6QuickVectorImageGenerator.dll",
    "Qt6RemoteObjects.dll",
    "Qt6Scxml.dll",
    "Qt6Sensors.dll",
    "Qt6SerialBus.dll",
    "Qt6SerialPort.dll",
    "Qt6ShaderTools.dll",
    "Qt6Svg.dll",
    "Qt6TextToSpeech.dll",
    "Qt6WebChannel.dll",
    "Qt6WebSockets.dll",
    "Qt6WebView.dll",
    "Qt6Pdf.dll",
    "Qt6WebEngineCore.dll",
    "QtAxContainer.pyd",
    "QtUiTools.pyd",
]


@pytest.mark.parametrize(("name", "module"), GPL_ONLY_SHIPPED_DLLS.items())
def test_every_shipped_gpl_only_library_is_flagged(
    tool: ModuleType, name: str, module: str
) -> None:
    assert tool.gpl_only_module(name) == module
    assert tool.gpl_only_module_in_path(f"_internal/PySide6/{name}") == module


@pytest.mark.parametrize("name", LGPL_SHIPPED_FILES)
def test_shipped_lgpl_libraries_are_not_flagged(tool: ModuleType, name: str) -> None:
    assert tool.gpl_only_module_in_path(f"_internal/PySide6/{name}") is None


GPL_ONLY_PATHS = {
    # Plugins named without "qt" + module stem.
    "_internal/PySide6/plugins/assetimporters/assimp.dll": "Qt Quick 3D",
    "_internal/PySide6/plugins/qmltooling/qmldbg_quick3dprofiler.dll": "Qt Quick 3D",
    "_internal/PySide6/plugins/vectorimageformats/qlottievectorimage.dll": "Qt Lottie Animation",
    # QML folders of GPL-only modules, any file type; PyInstaller destination names use "\\".
    "PySide6/qml/QtCharts/qtchartsqml2plugin.dll": "Qt Charts",
    "PySide6\\qml\\QtDataVisualization\\qmldir": "Qt Data Visualization",
    "PySide6/qml/QtDataVisualization/datavisualizationqmlplugin.dll": "Qt Data Visualization",
    "PySide6/qml/QtGraphs/graphsplugin.dll": "Qt Graphs",
    "PySide6/qml/QtGraphs2D/impl/qtgraphs2dimplplugin.dll": "Qt Graphs",
    "PySide6/qml/QtQuick3D/qquick3dplugin.dll": "Qt Quick 3D",
    "PySide6/qml/QtQuick3D/Physics/qquick3dphysicsplugin.dll": "Qt Quick 3D",
    "PySide6/qml/QtQuick/VirtualKeyboard/virtualkeyboardplugin.dll": "Qt Virtual Keyboard",
    "_internal/PySide6/qml/QtQuick/VirtualKeyboard/Styles/Builtin/qmldir": "Qt Virtual Keyboard",
    "PySide6/qml/QtQuick/Timeline/qmldir": "Qt Quick Timeline",
}

NOT_GPL_PATHS = [
    # VTK, pulled in by pyvista: "Charts" in the name is not Qt Charts.
    "_internal/vtkmodules/vtkChartsCore.pyd",
    "_internal/vtkChartsCore-9.5.dll",
    # LGPL Qt Designer plugins (qttools src/designer/src/plugins/) and LGPL QML modules with
    # Qt Design Studio "designer" folders.
    "PySide6/plugins/designer/qquickwidget.dll",
    "PySide6/qml/QtQuick/Controls/designer/qmldir",
    "PySide6/qml/QtQuick/Controls/Windows/qtquickcontrols2windowsstyleplugin.dll",
    "PySide6/qml/QtQuick/Scene3D/qtquickscene3dplugin.dll",
    "PySide6/qml/Qt3D/Render/quick3drenderplugin.dll",
    "PySide6/qml/QtQuick/qmldir",
    "PySide6/plugins/sceneparsers/assimpsceneimport.dll",
    # "assimp.dll" outside the Quick 3D plugin folder is not Qt's.
    "_internal/assimp.dll",
    # A folder named like a QML module outside PySide6/qml.
    "_internal/somepackage/QtCharts/readme.txt",
]


@pytest.mark.parametrize(("path", "module"), GPL_ONLY_PATHS.items())
def test_gpl_only_paths_are_flagged(tool: ModuleType, path: str, module: str) -> None:
    assert tool.gpl_only_module_in_path(path) == module


@pytest.mark.parametrize("path", NOT_GPL_PATHS)
def test_other_paths_are_not_flagged(tool: ModuleType, path: str) -> None:
    assert tool.gpl_only_module_in_path(path) is None


def test_bundle_with_gpl_only_qml_folder_fails(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _touch(tmp_path, "_internal/PySide6/qml/QtCharts/qmldir")
    _touch(tmp_path, "_internal/PySide6/plugins/vectorimageformats/qlottievectorimage.dll")
    _touch(tmp_path, "_internal/PySide6/qml/QtQuick/qmldir")
    assert tool.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "::error::2 file(s)" in out
    assert "_internal/PySide6/qml/QtCharts/qmldir  (Qt Charts)" in out


def _linux_name(windows_name: str) -> str:
    """Name of the same file in the Linux PySide6 6.12.1 wheel."""
    if windows_name.endswith(".pyd"):
        return windows_name.removesuffix(".pyd") + ".abi3.so"  # QtCharts.abi3.so
    return "lib" + windows_name.removesuffix(".dll") + ".so.6"  # libQt6Charts.so.6


@pytest.mark.parametrize(("name", "module"), GPL_ONLY_SHIPPED_DLLS.items())
def test_every_shipped_gpl_only_library_is_flagged_on_linux(
    tool: ModuleType, name: str, module: str
) -> None:
    linux = _linux_name(name)
    folder = "PySide6" if linux.endswith(".abi3.so") else "PySide6/Qt/lib"
    assert tool.gpl_only_module(linux) == module
    assert tool.gpl_only_module_in_path(f"_internal/{folder}/{linux}") == module


@pytest.mark.parametrize("name", [n for n in LGPL_SHIPPED_FILES if n != "QtAxContainer.pyd"])
def test_shipped_lgpl_libraries_are_not_flagged_on_linux(tool: ModuleType, name: str) -> None:
    # QtAxContainer (ActiveQt) is Windows only.
    linux = _linux_name(name)
    folder = "PySide6" if linux.endswith(".abi3.so") else "PySide6/Qt/lib"
    assert tool.gpl_only_module_in_path(f"_internal/{folder}/{linux}") is None


# Names as in the Linux PySide6 6.12.1 wheel (PySide6/Qt/{lib,plugins,qml}/).
GPL_ONLY_LINUX_PATHS = {
    "_internal/PySide6/Qt/lib/libQt6Charts.so.6": "Qt Charts",
    "_internal/PySide6/Qt/lib/libQt6Charts.so.6.12.1": "Qt Charts",
    "_internal/PySide6/Qt/lib/libQt6WaylandCompositor.so.6": "Qt Wayland Compositor",
    "_internal/PySide6/Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so": (
        "Qt Virtual Keyboard"
    ),
    "_internal/PySide6/Qt/plugins/assetimporters/libassimp.so": "Qt Quick 3D",
    "_internal/PySide6/Qt/plugins/qmltooling/libqmldbg_quick3dprofiler.so": "Qt Quick 3D",
    "_internal/PySide6/Qt/plugins/vectorimageformats/libqlottievectorimage.so": (
        "Qt Lottie Animation"
    ),
    "_internal/PySide6/Qt/qml/QtCharts/libqtchartsqml2plugin.so": "Qt Charts",
    "_internal/PySide6/Qt/qml/QtCharts/qmldir": "Qt Charts",
    "_internal/PySide6/Qt/qml/QtGraphs/libgraphsplugin.so": "Qt Graphs",
    "_internal/PySide6/Qt/qml/QtQuick/VirtualKeyboard/libqtvkbplugin.so": "Qt Virtual Keyboard",
    "_internal/PySide6/Qt/qml/QtQuick/Timeline/qmldir": "Qt Quick Timeline",
}

NOT_GPL_LINUX_PATHS = [
    "_internal/PySide6/Qt/lib/libQt6Core.so.6",
    "_internal/PySide6/Qt/lib/libQt6FFmpegStub-crypto.so.3",
    "_internal/PySide6/Qt/lib/libQt6WaylandClient.so.6",
    "_internal/PySide6/Qt/plugins/designer/libqquickwidget.so",
    "_internal/PySide6/Qt/plugins/platforminputcontexts/libcomposeplatforminputcontextplugin.so",
    "_internal/PySide6/Qt/plugins/qmltooling/libqmldbg_quickprofiler.so",
    "_internal/PySide6/Qt/qml/QtQuick/Controls/designer/qmldir",
    "_internal/PySide6/Qt/qml/QtQuick/qmldir",
    "_internal/PySide6/QtCharts.pyi",
    "_internal/libassimp.so",
    "_internal/vtkmodules/libvtkChartsCore.so",
    "_internal/vtkmodules/vtkChartsCore.cpython-313-x86_64-linux-gnu.so",
    "_internal/somepackage/Qt/qml/QtCharts/qmldir",
]


@pytest.mark.parametrize(("path", "module"), GPL_ONLY_LINUX_PATHS.items())
def test_gpl_only_linux_paths_are_flagged(tool: ModuleType, path: str, module: str) -> None:
    assert tool.gpl_only_module_in_path(path) == module


@pytest.mark.parametrize("path", NOT_GPL_LINUX_PATHS)
def test_other_linux_paths_are_not_flagged(tool: ModuleType, path: str) -> None:
    assert tool.gpl_only_module_in_path(path) is None


def test_linux_bundle_with_gpl_only_modules_fails(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The fake Linux bundle of issue #737; the check printed OK for it before.
    for rel in [
        "PySide6/Qt/lib/libQt6Core.so.6",
        "PySide6/Qt/lib/libQt6Charts.so.6",
        "PySide6/Qt/lib/libQt6VirtualKeyboard.so.6",
        "PySide6/Qt/lib/libQt6DataVisualization.so.6",
        "PySide6/Qt/qml/QtCharts/libqtchartsqml2plugin.so",
        "PySide6/Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so",
    ]:
        _touch(tmp_path, f"_internal/{rel}")
    assert tool.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "::error::5 file(s)" in out
    assert "_internal/PySide6/Qt/lib/libQt6Charts.so.6  (Qt Charts)" in out
    assert "libQt6Core" not in out


def test_spec_filters_with_the_shared_rule() -> None:
    spec = (TOOL.parents[1] / "installer" / "mrfoundry.spec").read_text(encoding="utf-8")
    assert '"check_qt_gpl_only.py"' in spec
    assert "_gpl_tool.gpl_only_module_in_path(e[0])" in spec
