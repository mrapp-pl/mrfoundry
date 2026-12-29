"""The desktop app opens STL and STEP files through the workflow import (ADR 0008).

The model files are generated in ``tmp_path``; no CAD files are committed. The window is
built without the 3D view (as with ``MRF_APP_DISABLE_3D_VIEW=1``), so the tests need no
OpenGL; the import path is the same with the view.
"""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

BOX_M = (0.1, 0.08, 0.05)
CYLINDER_D_M = 0.04
CYLINDER_H_M = 0.04
_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en", view_3d=False)
    yield main_window
    try:
        dispose_window(qapp, main_window)
    finally:
        main_window._switcher.set_language("en")


def _step_file(path: Path) -> Path:
    from mrfoundry.cad import make_box_with_cylinder, write_step

    write_step(make_box_with_cylinder(BOX_M, CYLINDER_D_M, CYLINDER_H_M), path)
    return path


def _stl_file(path: Path) -> Path:
    import trimesh

    block = trimesh.creation.box(extents=[1e3 * size_m for size_m in BOX_M])
    block.export(path, file_type="stl")
    return path


def _open_through_the_dialog(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, path: Path, unit_choice: int = 0
) -> None:
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(path), ""))
    names = window.stl_unit_names()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *_args: (names[unit_choice], True))
    window.open_model_dialog()
    # The import runs as a background job: wait for it as the other GUI tests do.
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the model import did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def test_step_file_opens_through_the_workflow_import(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mrfoundry.workflow import IMPORT_STEP_NAME

    path = _step_file(tmp_path / "housing.step")
    assert window.model_panel.isHidden()
    _open_through_the_dialog(window, monkeypatch, path)

    result = window.import_result
    assert result is not None
    assert result.reader == "step"
    assert result.source_unit == "mm"  # declared in the file, not asked
    assert result.provenance.name == IMPORT_STEP_NAME
    mesh = window.surface_mesh
    assert mesh is result.mesh
    assert mesh.source_unit == "mm"
    assert mesh.provenance == result.provenance
    total_height_m = BOX_M[2] + CYLINDER_H_M
    assert mesh.extent_m == pytest.approx([BOX_M[0], BOX_M[1], total_height_m], rel=1e-6)
    assert window.statusBar().currentMessage() == (
        "Casting model: housing.step. Without a project, analysis results are not saved."
    )
    assert "Format: STEP" in window.model_panel.info_text()


def test_stl_file_opens_in_the_chosen_unit(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = _stl_file(tmp_path / "block.stl")
    _open_through_the_dialog(window, monkeypatch, path, unit_choice=0)  # millimeters

    result = window.import_result
    assert result is not None
    assert result.reader == "stl"
    assert result.source_unit == "mm"
    assert result.warnings == ()
    assert window.surface_mesh is not None
    assert window.surface_mesh.extent_m == pytest.approx(BOX_M, rel=1e-6)


def test_stl_in_inches_matches_the_same_part_in_millimeters(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import trimesh

    from mrfoundry.core.units import LENGTH_UNITS

    millimeters = _stl_file(tmp_path / "block_mm.stl")
    _open_through_the_dialog(window, monkeypatch, millimeters, unit_choice=0)
    reference = window.surface_mesh
    assert reference is not None
    reference_vertices = reference.vertices_m.copy()

    inches = tmp_path / "block_in.stl"
    block = trimesh.creation.box(extents=[1e3 * size_m / 25.4 for size_m in BOX_M])
    block.export(inches, file_type="stl")
    _open_through_the_dialog(window, monkeypatch, inches, unit_choice=LENGTH_UNITS.index("in"))
    result = window.import_result
    assert result is not None
    assert result.source_unit == "in"
    mesh = window.surface_mesh
    assert mesh is not None
    assert mesh is not reference
    assert mesh.extent_m == pytest.approx(BOX_M, rel=1e-5)
    assert mesh.vertices_m == pytest.approx(reference_vertices, abs=1e-6)


def _overlapping_boxes_stl_file(path: Path) -> Path:
    """Two 100 mm boxes overlapping by 50 mm, exported as separate bodies (issue #23)."""
    import trimesh

    first = trimesh.creation.box(bounds=[[0, 0, 0], [100, 100, 100]])
    second = trimesh.creation.box(bounds=[[50, 0, 0], [150, 100, 100]])
    bodies = trimesh.util.concatenate([first, second])
    assert isinstance(bodies, trimesh.Trimesh)
    bodies.export(path, file_type="stl")
    return path


def test_overlapping_bodies_are_reported_in_both_languages(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary
    from mrfoundry.geometry import ImportWarningCode

    path = _overlapping_boxes_stl_file(tmp_path / "bodies.stl")
    _open_through_the_dialog(window, monkeypatch, path, unit_choice=0)  # millimeters
    result = window.import_result
    assert result is not None
    assert [warning.code for warning in result.warnings] == [ImportWarningCode.OVERLAPPING_SHELLS]
    source = (
        "Separate bodies of the model overlap; the analysis uses the union of the bodies, but the"
        " volume of the surface is not that of the union. A body whose normals point inwards can "
        "count as a void and is then cut out of the metal: if a void is meant as a body, reverse "
        "its normals. If a body inside another one is meant as a void, its normals must point "
        "into the void, or it is filled with metal; do not merge it. Merge the other bodies in "
        "CAD if they form one casting."
    )
    assert source in window.model_panel.warnings_text()

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    polish = translator.translate("ModelPanel", source)
    assert polish
    assert polish != source
    try:
        window.set_language("pl")
        assert polish in window.model_panel.warnings_text()
    finally:
        window.set_language("en")


def test_imported_step_model_is_analyzed(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mrfoundry.workflow import analyze_casting_model

    _open_through_the_dialog(window, monkeypatch, _step_file(tmp_path / "part.stp"))
    mesh = window.surface_mesh
    assert mesh is not None
    # What Analyze runs in its worker thread, on the surface mesh the window keeps.
    result = analyze_casting_model(mesh).analysis
    assert result.grid.inside_count > 0
    assert result.max_distance_m > 0.0


def test_model_panel_shows_area_and_volume_of_the_import(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _open_through_the_dialog(window, monkeypatch, _stl_file(tmp_path / "block.stl"))
    text = window.model_panel.info_text()
    from mrfoundry.app.model_panel import format_quantity

    box_x, box_y, box_z = BOX_M
    volume_cm3 = box_x * box_y * box_z * 1e6
    area_cm2 = 2 * (box_x * box_y + box_x * box_z + box_y * box_z) * 1e4
    assert f"Volume: {format_quantity(volume_cm3)} cm³" in text
    assert f"Surface area: {format_quantity(area_cm2)} cm²" in text
    assert "Triangles: 12" in text
    assert "Watertight: yes" in text
    assert "Mass" not in text  # no density source yet


def test_model_panel_withholds_the_volume_of_an_open_surface(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import trimesh

    block = trimesh.creation.box(extents=[1e3 * size_m for size_m in BOX_M])
    block.update_faces(list(range(len(block.faces) - 1)))  # drop one triangle: a hole
    path = tmp_path / "open.stl"
    block.export(path, file_type="stl")
    _open_through_the_dialog(window, monkeypatch, path)

    text = window.model_panel.info_text()
    assert "Watertight: no" in text
    assert "Volume: not available (the surface is not watertight)" in text
    assert "cm³" not in text


def test_model_panel_withholds_the_volume_of_an_inconsistently_oriented_surface(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import trimesh

    from mrfoundry.geometry import ImportWarningCode
    from mrfoundry.project import AnalysisWarning

    block = trimesh.creation.box(extents=[1e3 * size_m for size_m in BOX_M])
    # Half of the area with the opposite winding: the import repairs only a clear minority.
    block.faces[:6] = block.faces[:6, ::-1]
    path = tmp_path / "flipped.stl"
    block.export(path, file_type="stl")
    _open_through_the_dialog(window, monkeypatch, path)

    result = window.import_result
    assert result is not None
    assert ImportWarningCode.INCONSISTENT_WINDING in [w.code for w in result.warnings]
    # The main window gives the Distance field panel the same sentence for a stored warning.
    stored = AnalysisWarning(code="inconsistent_winding", message="raw", quantity="import")
    sentence = window.field_panel.warning_message(stored)
    assert "overlaps between them were not checked" in sentence
    assert sentence in window.model_panel.warnings_text()
    text = window.model_panel.info_text()
    assert "Volume: not available (see the import warnings)" in text
    assert "cm³" not in text


def test_model_panel_gives_the_number_of_triangles_turned_at_import(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import trimesh

    block = trimesh.creation.box(extents=[1e3 * size_m for size_m in BOX_M])
    block.faces[:2] = block.faces[:2, ::-1]
    path = tmp_path / "turned.stl"
    block.export(path, file_type="stl")
    _open_through_the_dialog(window, monkeypatch, path)

    assert "Triangles turned: 2." in window.model_panel.warnings_text()
    assert "Volume: not available" not in window.model_panel.info_text()


def test_model_panel_withholds_the_volume_of_a_model_with_an_inverted_body(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Issue #242, finding 2: a 100 mm cube and a separate 80 mm cube with inward normals;
    # the panel showed the signed volume, 488 cm3, and no warning.
    import trimesh

    from mrfoundry.geometry import ImportWarningCode

    cube = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [100.0, 100.0, 100.0]])
    inverted = trimesh.creation.box(bounds=[[200.0, 0.0, 0.0], [280.0, 80.0, 80.0]])
    inverted = trimesh.Trimesh(inverted.vertices, inverted.faces[:, ::-1], process=False)
    path = tmp_path / "mixed.stl"
    path.write_bytes(trimesh.exchange.stl.export_stl(trimesh.util.concatenate([cube, inverted])))
    _open_through_the_dialog(window, monkeypatch, path)

    result = window.import_result
    assert result is not None
    assert [w.code for w in result.warnings] == [ImportWarningCode.INVERTED]
    text = window.model_panel.info_text()
    assert "Volume: not available (see the import warnings)" in text
    assert "cm³" not in text
    assert "normals point inwards" in window.model_panel.warnings_text()


def test_model_panel_withholds_the_volume_of_overlapping_bodies(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _open_through_the_dialog(
        window, monkeypatch, _overlapping_boxes_stl_file(tmp_path / "bodies.stl")
    )
    text = window.model_panel.info_text()
    assert "Volume: not available (see the import warnings)" in text
    assert "cm³" not in text
