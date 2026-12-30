"""Placing the thermocouples of the simulation inputs in the 3D view of the main window.

The clicks are real Qt mouse events on a shown 3D view, so these tests need a VTK OpenGL context and
are skipped on the Windows CI runners, as test_ingate_picking.py. Every value is FICTITIOUS.
"""

from __future__ import annotations

import importlib
import os
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.app import cli
from mrfoundry.app.solidification_input_file import read_solidification_input_file

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow, View3D
    from mrfoundry.app.solidification_input_form import SolidificationInputForm, ThermocoupleRow
    from mrfoundry.app.solidification_input_panel import SolidificationInputPanel
    from mrfoundry.app.thermocouple_picking import ThermocouplePicker

pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(
        sys.platform == "win32" and "CI" in os.environ,
        reason="the Windows CI runners cannot create a VTK OpenGL context",
    ),
]

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
view_helpers = importlib.import_module("test_ingate_picking")

Vector = NDArray[np.float64]

_EDGE_M = 0.04
"""The casting of the bench is a cube with this edge, at the origin."""
_TOP = np.array((0.016, 0.02, _EDGE_M))
_RIGHT = np.array((_EDGE_M, 0.024, 0.02))
_FILE_POINT_M = (0.01, 0.02, 0.03)
_WITH_THERMOCOUPLE = f"""
[[thermocouples]]
name = "from the file"
position_m = {list(_FILE_POINT_M)}
"""


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    return helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    bench: Any,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    shown = create_main_window(qapp, settings, language="en", view_3d=True)
    shown.show()
    _open_project(qapp, shown, bench.project)
    yield shown
    shown.set_language("en")  # the application keeps the last one
    with pytest.MonkeyPatch.context() as patch:
        discard = QMessageBox.StandardButton.Discard
        patch.setattr(QMessageBox, "question", lambda *_args: discard)
        dispose_window(qapp, shown)


def _open_project(qapp: QApplication, window: MainWindow, project: Path) -> None:
    assert window.open_project(project)
    helpers.wait_until(qapp, lambda: not window.is_busy)
    qapp.processEvents()


@pytest.fixture
def view(window: MainWindow) -> View3D:
    from mrfoundry.app.main_window import View3D

    assert isinstance(window.plotter, View3D)
    return window.plotter


@pytest.fixture
def panel(window: MainWindow, bench: Any) -> SolidificationInputPanel:
    """The form with the input file of the bench and one thermocouple that has no point."""
    opened = _open_form(window, bench.inputs)
    _add(opened.form, "T1")
    return opened


@pytest.fixture
def form(panel: SolidificationInputPanel) -> SolidificationInputForm:
    return panel.form


def _open_form(window: MainWindow, inputs: Path) -> SolidificationInputPanel:
    window.solidification_action.trigger()
    dialog = window._solidification.dialog
    assert dialog is not None
    dialog.set_inputs(inputs)
    dialog.edit_inputs()
    assert dialog._input_form is not None
    assert dialog._input_form.isVisible()
    return dialog._input_form


def _add(form: SolidificationInputForm, name: str) -> ThermocoupleRow:
    form.thermocouples.add_button.click()
    row = form.thermocouples.rows[-1]
    row.name.edit.setText(name)
    return row


def _picker(window: MainWindow) -> ThermocouplePicker:
    picker = window._solidification.picker
    assert picker is not None
    return picker


def _is_placing(window: MainWindow) -> bool:
    picker = window._solidification.picker
    return picker is not None and picker.is_active


def _fit(view: View3D) -> None:
    """Without an OpenGL context (offscreen) Qt does not pass the size of the view on."""
    if not view.isValid():
        assert view.render_window is not None
        view.render_window.SetSize(view.width(), view.height())


def _click(view: View3D, place_m: Vector) -> None:
    _fit(view)
    view_helpers._click(view, view_helpers._pixel(view, place_m))


def _click_beside(view: View3D) -> None:
    from PySide6.QtCore import QPoint

    _fit(view)
    view_helpers._click(view, QPoint(2, 2))


def _point(row: ThermocoupleRow) -> Vector:
    assert row.point_m is not None
    return np.array(row.point_m)


def _labels(window: MainWindow) -> list[str]:
    picker = window._solidification.picker
    if picker is None or picker._labels is None:
        return []
    return list(view_helpers._label_numbers(picker))


def test_a_point_below_a_click_is_the_same_in_the_file(
    window: MainWindow, view: View3D, panel: SolidificationInputPanel, bench: Any
) -> None:
    (row,) = panel.form.thermocouples.rows
    row.place_button.click()
    assert _is_placing(window)
    assert row.place_button.isChecked()
    assert "Esc" in panel.form.placing_note.text()

    _click(view, _TOP)

    on_surface = _point(row)
    np.testing.assert_allclose(on_surface, _TOP, atol=view_helpers._pixel_size_m(view))
    assert on_surface[2] == pytest.approx(_EDGE_M, abs=1e-9)
    assert row.depth_below.is_blank

    row.depth_below.edit.setText("10")

    np.testing.assert_allclose(_point(row), on_surface - (0.0, 0.0, 0.01), rtol=0, atol=1e-12)
    assert row.position[2].edit.text() == "30"
    np.testing.assert_allclose(_picker(window).points_m, [_point(row)])
    assert _labels(window) == ["T1"]

    saved = bench.folder / "saved.toml"
    assert panel.save_file(saved)
    (read,) = read_solidification_input_file(saved).thermocouples
    assert read.name == "T1"
    assert read.position_m == row.point_m
    assert "depth" not in saved.read_text("utf-8")
    assert not panel.is_modified


def test_the_depth_goes_against_the_normal_of_the_clicked_side(
    view: View3D, form: SolidificationInputForm
) -> None:
    (row,) = form.thermocouples.rows
    row.depth_below.edit.setText("10")  # before the click: it counts from there
    assert "click next" in row.depth_below.note
    row.place_button.click()

    _click(view, _RIGHT)

    assert row.depth_below.note == ""
    x_m, y_m, z_m = _point(row)
    assert x_m == pytest.approx(_EDGE_M - 0.01, abs=1e-9)
    np.testing.assert_allclose((y_m, z_m), _RIGHT[1:], atol=view_helpers._pixel_size_m(view))


@pytest.mark.parametrize("depth", ["40", "55"])
def test_a_depth_that_leaves_the_metal_is_refused_with_the_name_of_the_row(
    view: View3D, panel: SolidificationInputPanel, depth: str
) -> None:
    form = panel.form
    row = _add(form, "T2")
    row.place_button.click()
    _click(view, _TOP)
    row.depth_below.edit.setText("5")
    assert row.depth_below not in form.problems()

    row.depth_below.edit.setText(depth)

    problem = form.problems()[row.depth_below]
    assert problem.startswith("Thermocouple 2: this depth leaves the metal again.")
    assert "40 mm thick" in problem
    assert row.depth_below.problem == problem
    assert _point(row)[2] == pytest.approx(_EDGE_M, abs=1e-9)  # not that of a depth typed before

    row.depth_below.edit.setText("-1")
    assert form.problems()[row.depth_below] == "Must not be negative."
    row.depth_below.edit.setText("")
    assert row.depth_below not in form.problems()


def test_typed_coordinates_replace_the_place_and_its_depth(
    window: MainWindow, view: View3D, form: SolidificationInputForm
) -> None:
    (row,) = form.thermocouples.rows
    row.place_button.click()
    _click(view, _TOP)
    row.depth_below.edit.setText("10")
    x_m, y_m, _z_m = _point(row)

    row.position[2].edit.setText("25")

    assert row.depth_below.is_blank
    np.testing.assert_allclose(_point(row), (x_m, y_m, 0.025), atol=1e-12)
    np.testing.assert_allclose(_picker(window).points_m, [_point(row)])
    row.depth_below.edit.setText("5")  # there is no place that it could start from
    np.testing.assert_allclose(_point(row), (x_m, y_m, 0.025), atol=1e-12)


def test_another_language_keeps_the_place_and_the_depth(
    window: MainWindow, view: View3D, form: SolidificationInputForm
) -> None:
    (row,) = form.thermocouples.rows
    row.place_button.click()
    _click(view, _TOP)
    row.depth_below.edit.setText("2.5")
    before = _point(row)

    window.set_language("pl")

    assert row.depth_below.edit.text() == "2,5"
    assert row.place is not None
    np.testing.assert_array_equal(_point(row), before)
    row.depth_below.edit.setText("50")
    assert row.depth_below.problem.startswith("Termopara 1: ta głębokość")
    row.depth_below.edit.setText("3,5")
    assert row.position[2].edit.text() == "36,5"


def test_a_click_beside_the_casting_changes_nothing_and_another_one_moves_the_point(
    window: MainWindow, view: View3D, form: SolidificationInputForm
) -> None:
    (row,) = form.thermocouples.rows
    row.place_button.click()
    _click_beside(view)
    assert row.point_m is None
    assert _is_placing(window)

    _click(view, _TOP)
    first = _point(row)
    _click_beside(view)
    np.testing.assert_array_equal(_point(row), first)

    _click(view, _RIGHT)  # the marker of the first click is no obstacle
    assert _point(row)[0] == pytest.approx(_EDGE_M, abs=1e-9)
    assert len(_picker(window).points_m) == 1


def test_a_click_on_a_marker_and_the_delete_key_reach_the_casting_only(
    window: MainWindow, view: View3D, form: SolidificationInputForm
) -> None:
    (first,) = form.thermocouples.rows
    first.place_button.click()
    _click(view, _TOP)
    second = _add(form, "T2")
    second.place_button.click()
    assert not first.place_button.isChecked()

    _click(view, _TOP)

    np.testing.assert_allclose(_point(second), _point(first), atol=1e-9)
    view_helpers._key(view, "Key_Delete")
    assert len(form.thermocouples.rows) == 2
    assert _labels(window) == ["T1", "T2"]


def test_esc_ends_the_placing_and_returns_to_the_depth(
    window: MainWindow, view: View3D, panel: SolidificationInputPanel
) -> None:
    (row,) = panel.form.thermocouples.rows
    row.place_button.click()
    _click(view, _TOP)

    view_helpers._key(view, "Key_Escape")

    assert not _is_placing(window)
    assert not row.place_button.isChecked()
    assert panel.form.placing_note.isHidden()
    assert panel.focusWidget() is row.depth_below.editor
    assert _labels(window) == ["T1"]
    before = _point(row)
    _click(view, _RIGHT)
    np.testing.assert_array_equal(_point(row), before)


def test_a_second_press_of_the_button_ends_the_placing(
    window: MainWindow, form: SolidificationInputForm
) -> None:
    (row,) = form.thermocouples.rows
    row.place_button.click()
    row.place_button.click()
    assert not _is_placing(window)
    assert not row.place_button.isChecked()


def test_a_deleted_row_takes_its_marker_and_the_placing_with_it(
    window: MainWindow, view: View3D, form: SolidificationInputForm
) -> None:
    (first,) = form.thermocouples.rows
    second = _add(form, "T2")
    second.place_button.click()
    _click(view, _TOP)
    first.place_button.click()
    _click(view, _RIGHT)
    assert _labels(window) == ["T1", "T2"]

    first.remove_button.click()

    assert not _is_placing(window)
    assert _labels(window) == ["T2"]
    assert not second.place_button.isChecked()

    second.place_button.click()
    first_left = _point(second)
    form.bodies.rows[0].remove_button.click()  # another list is no reason to end the placing
    assert _is_placing(window)
    np.testing.assert_array_equal(_point(second), first_left)


def test_points_of_a_file_have_markers_until_the_form_closes(
    window: MainWindow, bench: Any
) -> None:
    bench.write(helpers.INPUTS + _WITH_THERMOCOUPLE)
    panel = _open_form(window, bench.inputs)
    (row,) = panel.form.thermocouples.rows
    assert _labels(window) == ["from the file"]
    np.testing.assert_allclose(_picker(window).points_m, [_FILE_POINT_M])
    assert row.depth_below.is_blank
    assert not panel.is_modified

    row.name.edit.setText("Żebro 1")
    assert _labels(window) == ["Żebro 1"]
    row.name.edit.setText("")
    assert _labels(window) == ["1"]
    row.name.edit.setText("from the file")

    row.place_button.click()
    picker = _picker(window)
    assert panel.close()
    assert picker.is_removed
    assert not picker.is_active
    assert window._solidification.picker is None
    assert not row.place_button.isChecked()

    _open_form(window, bench.inputs)
    assert _labels(window) == ["from the file"]


def test_another_file_in_the_form_ends_the_placing(
    window: MainWindow, view: View3D, bench: Any
) -> None:
    bench.write(helpers.INPUTS + _WITH_THERMOCOUPLE)
    panel = _open_form(window, bench.inputs)
    (row,) = panel.form.thermocouples.rows
    row.place_button.click()
    _click(view, _TOP)
    row.depth_below.edit.setText("5")
    assert panel.save_file(bench.folder / "saved.toml")
    other = bench.folder / "other.toml"
    other.write_text((helpers.INPUTS + _WITH_THERMOCOUPLE).replace("from the file", "other"))

    assert panel.open_file(other)

    assert not _is_placing(window)
    assert _labels(window) == ["other"]
    (row,) = panel.form.thermocouples.rows
    assert row.depth_below.is_blank
    assert row.point_m == _FILE_POINT_M


def _plate(bench: Any) -> Path:
    """The project of another casting, 10 mm thick."""
    model, project = bench.folder / "plate.stl", bench.folder / "plate.mrcast"
    trimesh.creation.box(bounds=((0, 0, 0), (40, 40, 10))).export(model)
    assert cli.main(["import", str(model), "-o", str(project), "--unit", "mm"]) == cli.EXIT_OK
    return Path(project)


def test_unsaved_inputs_taken_to_another_casting_lose_their_clicked_places(
    qapp: QApplication,
    window: MainWindow,
    view: View3D,
    panel: SolidificationInputPanel,
    bench: Any,
) -> None:
    (row,) = panel.form.thermocouples.rows
    row.place_button.click()
    _click(view, _TOP)
    row.depth_below.edit.setText("5")
    before = _point(row)
    _open_project(qapp, window, _plate(bench))
    assert not row.place_button.isEnabled()

    _open_form(window, bench.inputs)  # brings the unsaved inputs to the front

    assert row.place_button.isEnabled()
    assert row.place is None
    assert row.depth_below.is_blank
    row.depth_below.edit.setText("15")
    np.testing.assert_array_equal(_point(row), before)


def test_a_file_opened_with_the_button_of_the_form_is_for_the_shown_casting(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    bench.write(helpers.INPUTS + _WITH_THERMOCOUPLE)
    panel = _open_form(window, bench.inputs)
    _open_project(qapp, window, _plate(bench))
    assert not panel.form.thermocouples.rows[0].place_button.isEnabled()

    assert panel.open_file(bench.inputs)

    assert panel.form.thermocouples.rows[0].place_button.isEnabled()
    assert panel.form.placing_note.isHidden()


def test_the_depth_is_no_input_and_goes_when_the_file_opens_again(
    view: View3D, panel: SolidificationInputPanel, bench: Any
) -> None:
    (row,) = panel.form.thermocouples.rows
    row.place_button.click()
    _click(view, _TOP)
    row.depth_below.edit.setText("5")
    saved = bench.folder / "saved.toml"
    assert panel.save_file(saved)

    assert panel.open_file(saved)

    (row,) = panel.form.thermocouples.rows
    assert row.place is None
    assert row.depth_below.is_blank
    row.depth_below.edit.setText("3")
    assert not panel.is_modified


def test_another_casting_in_the_main_window_has_no_markers_and_no_placing(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    bench.write(helpers.INPUTS + _WITH_THERMOCOUPLE)
    panel = _open_form(window, bench.inputs)
    (row,) = panel.form.thermocouples.rows
    row.place_button.click()
    assert _is_placing(window)
    _open_project(qapp, window, _plate(bench))

    assert window._solidification.picker is None
    assert not row.place_button.isEnabled()
    assert not row.place_button.isChecked()
    reason = panel.form.placing_note.text()
    assert "another casting model than the one for which these inputs were opened" in reason
    assert panel.form.placing_note.isVisible()
    assert row.place_button.accessibleDescription() == reason
    window.set_language("pl")
    assert "inny model odlewu" in panel.form.placing_note.text()
    window.set_language("en")

    _open_project(qapp, window, bench.project)

    assert row.place_button.isEnabled()
    assert _labels(window) == ["from the file"]


def test_a_project_file_with_another_model_turns_the_button_off(
    window: MainWindow, form: SolidificationInputForm
) -> None:
    (row,) = form.thermocouples.rows
    assert row.place_button.isEnabled()
    window._file_holds_another_model = True
    window._update_actions()
    assert not row.place_button.isEnabled()
    assert "than the project file that the simulation reads" in form.placing_note.text()


def test_a_running_simulation_locks_the_button_and_keeps_the_markers(
    window: MainWindow, view: View3D, panel: SolidificationInputPanel, monkeypatch: Any
) -> None:
    from mrfoundry.app import main_window_solidification

    (row,) = panel.form.thermocouples.rows
    row.place_button.click()
    _click(view, _TOP)
    monkeypatch.setattr(main_window_solidification, "is_calculating", lambda _window: True)
    main_window_solidification._update_placing(window)

    assert not _is_placing(window)
    assert not row.place_button.isEnabled()
    assert "Please wait" in panel.form.placing_note.text()
    assert _labels(window) == ["T1"]

    monkeypatch.undo()
    panel.set_blocked(True)
    main_window_solidification._update_placing(window)
    assert not row.place_button.isEnabled()
    panel.set_blocked(False)
    assert row.place_button.isEnabled()


def test_only_one_picker_of_the_view_is_in_the_mode(
    window: MainWindow, view: View3D, form: SolidificationInputForm
) -> None:
    (row,) = form.thermocouples.rows
    row.place_button.click()

    window._place_ingates(True)

    assert not _is_placing(window)
    assert not row.place_button.isChecked()
    ingates = window._gating.picker
    assert ingates is not None
    assert ingates.is_active
    _click(view, _TOP)
    assert row.point_m is None

    row.place_button.click()

    assert _is_placing(window)
    assert not ingates.is_active
    assert not window.gating_input_panel.place_button.isChecked()
    before = ingates.points_m
    _click(view, _RIGHT)
    assert row.point_m is not None
    assert ingates.points_m == before


def test_the_marker_of_a_point_in_the_metal_is_seen_through_the_casting(
    window: MainWindow, view: View3D, form: SolidificationInputForm
) -> None:
    import pyvista as pv
    from vtkmodules.vtkCommonCore import reference

    (row,) = form.thermocouples.rows
    row.place_button.click()
    _click(view, _TOP)
    row.depth_below.edit.setText("20")
    (marker,) = _picker(window)._spheres
    # The view draws nothing without an OpenGL context (offscreen), so another one does it.
    plotter = pv.Plotter(off_screen=True, window_size=[200, 200])
    try:
        plotter.add_mesh(pv.Box(bounds=(0.0, _EDGE_M) * 3), color="blue", lighting=False)
        # With an OpenGL context the mapper belongs to the view, so its settings are copied.
        shown = plotter.add_mesh(marker.mapper.dataset.copy(), color="red", lighting=False)
        factor: Any = reference(0.0)
        units: Any = reference(0.0)
        marker.mapper.GetRelativeCoincidentTopologyPolygonOffsetParameters(factor, units)
        shown.mapper.SetResolveCoincidentTopology(marker.mapper.GetResolveCoincidentTopology())
        shown.mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(factor.get(), units.get())
        shown.SetPosition(*marker.GetPosition())
        plotter.show(auto_close=False)
        image = plotter.screenshot(None, return_img=True)
    finally:
        plotter.close()
    assert image is not None
    red = (image[:, :, 0] > 200) & (image[:, :, 2] < 50)
    assert red.any()


def test_a_window_without_a_3d_view_gives_the_reason(
    qapp: QApplication,
    tmp_path: Path,
    bench: Any,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    created.show()
    try:
        _open_project(qapp, created, bench.project)
        bench.write(helpers.INPUTS + _WITH_THERMOCOUPLE)
        panel = _open_form(created, bench.inputs)
        (row,) = panel.form.thermocouples.rows
        assert not row.place_button.isEnabled()
        assert "no 3D view" in panel.form.placing_note.text()
    finally:
        dispose_window(qapp, created)
