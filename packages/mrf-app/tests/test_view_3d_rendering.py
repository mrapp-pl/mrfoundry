"""Every change of the 3D view is followed by a ``render()`` of the app (issue #2734).

pyvistaqt up to 0.14.1 repaints the view five times a second, which hides a change without a
``render()``; later versions do not. Two kinds of tests look for such a change:

* the window tests change the view through each ``render()`` of the app and compare the scene
  with the scene at the last ``render()``. They replace ``render()`` and stop the timer, so
  they need no OpenGL and give the same answer with every version of pyvistaqt;
* the source test finds each function that changes the view with one of ``_CHANGING_CALLS`` and
  does not call ``render()`` after it. Each one must be in ``_RENDERED_BY_CALLER``, with the code
  that renders then. It does not see other calls, a ``return`` before the ``render()``, or a new
  caller of a listed function: whoever adds such a caller must render.
"""

import ast
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
import trimesh

import mrfoundry.app
from mrfoundry.app import cli
from mrfoundry.app.analysis_resolution import AnalysisResolution

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow, View3D

Changes = Callable[[str], AbstractContextManager[None]]
"""The ``changes`` fixture: the block it opens must change the scene and render it last."""

_BOX_M = (0.10, 0.08, 0.05)
_COARSE = AnalysisResolution(spacing_mm=5.0)
_JOB_TIMEOUT_S = 120.0


# -- the window --------------------------------------------------------------------------


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    """A window with an open project: a box with the mold top +Z and a parting plane."""
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    shown = create_main_window(qapp, settings, language="en", view_3d=True)
    # The Windows CI runners cannot create the VTK OpenGL context: there it is not shown.
    if sys.platform != "win32":
        shown.show()
    assert shown.open_project(_project(tmp_path, "box"))
    _finish_job(shown)
    yield shown
    shown.set_language("en")
    shown._modified = False  # closing must not ask whether to save the changes of a test
    dispose_window(qapp, shown)


def _project(folder: Path, name: str) -> Path:
    stl = folder / f"{name}.stl"
    trimesh.creation.box(extents=_BOX_M).export(stl, file_type="stl")
    path = folder / f"{name}.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    assert cli.main(["set-mold", str(path), "--top=+z", "--parting-height=0"]) == cli.EXIT_OK
    return path


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _JOB_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)
    QApplication.processEvents()


def _scene(view: "View3D") -> tuple[object, ...]:
    """The drawn objects with the time of their last change, the camera and the stereo mode."""
    props = view.renderer.GetViewProps()
    render_window = view.render_window
    assert render_window is not None
    return (
        tuple(
            (prop.GetAddressAsString(""), prop.GetMTime(), prop.GetRedrawMTime())
            for prop in (props.GetItemAsObject(n) for n in range(props.GetNumberOfItems()))
        ),
        view.renderer.GetActiveCamera().GetMTime(),
        bool(render_window.GetStereoRender()),
    )


@pytest.fixture
def view(window: "MainWindow") -> "View3D":
    from mrfoundry.app.main_window import View3D

    assert isinstance(window.plotter, View3D)
    return window.plotter


@pytest.fixture
def changes(view: "View3D", monkeypatch: pytest.MonkeyPatch) -> Changes:
    view.render_timer.stop()  # it would render for the app
    rendered: list[tuple[object, ...]] = []
    monkeypatch.setattr(view, "render", lambda: rendered.append(_scene(view)))

    @contextmanager
    def changes(what: str) -> Iterator[None]:
        before = _scene(view)
        rendered.clear()
        yield
        after = _scene(view)
        assert after != before, f"{what}: the 3D view did not change"
        assert rendered, f"{what}: no render()"
        assert rendered[-1] == after, f"{what}: the 3D view changed after the last render()"

    return changes


@pytest.mark.gui
def test_a_change_without_a_render_is_noticed(view: "View3D", changes: Changes) -> None:
    import pyvista as pv

    actor = view.add_mesh(pv.Sphere(), render=False)
    with pytest.raises(AssertionError, match=r"no render\(\)"), changes("a color"):
        actor.prop.color = "red"

    def render_too_early() -> None:
        view.render()
        actor.SetVisibility(False)

    with pytest.raises(AssertionError, match="after the last"), changes("a hidden actor"):
        render_too_early()


@pytest.mark.gui
def test_the_camera_and_the_display_of_the_model(window: "MainWindow", changes: Changes) -> None:
    from mrfoundry.app import main_window_camera

    for name, action in window.camera_actions.items():
        if name != "zoom_to_point_action":  # needs the mouse cursor, see below
            with changes(name):
                action.trigger()
    with changes("zoom to a point"):
        main_window_camera._move_camera(
            window,
            lambda pose: main_window_camera.pose_at_point(
                pose, np.array(_BOX_M) / 2, diagonal_m=0.1
            ),
        )
    with changes("reset view"):
        window.reset_view_action.trigger()
    for name, action in window.display_actions.items():
        for state in ("on", "off"):
            with changes(f"{name} {state}"):
                action.trigger()


@pytest.mark.gui
def test_the_mold_top_and_the_parting_plane(window: "MainWindow", changes: Changes) -> None:
    from mrfoundry.app import main_window_mold

    with changes("another parting plane"):
        assert window.set_parting_plane(0.01)
    with changes("no parting plane"):
        assert window.set_parting_plane(None)
    with changes("a parting plane"):
        assert window.set_parting_plane(0.0)
    with changes("another mold top"):
        assert window.set_mold_top("+x")
    window._loaded_project = None  # as when the file has lost its mold top
    with changes("no mold top"):
        main_window_mold.show_mold_top(window, turn_view=False)


@pytest.mark.gui
def test_opening_a_model_and_a_project(
    window: "MainWindow", changes: Changes, tmp_path: Path
) -> None:
    other = _project(tmp_path, "other")
    with changes("open a project"):
        assert window.open_project(other)
        _finish_job(window)
    with changes("open a model without a mold top"):
        assert window.load_model(tmp_path / "other.stl", "m")
        _finish_job(window)


@pytest.mark.gui
def test_the_distance_field_and_the_hot_spots(window: "MainWindow", changes: Changes) -> None:
    from mrfoundry.app.hot_spot_markers import hot_spot_markers

    with changes("analyze"):
        assert window.start_analysis(_COARSE)
        _finish_job(window)
    assert window.slice_actor is not None
    with changes("another slice"):
        window._on_slice_changed(0, 0)
    with changes("fit the legend"):
        window._refit_legend_labels()
    with changes("another language"):
        window.set_language("pl")
    with changes("hot spots"):
        assert window.find_hot_spots()
        _finish_job(window)
    markers = window._zone_markers
    assert markers is not None
    assert markers.zones
    # On its own: in the window the panel of the zones also makes the view fit again.
    analysis = window.feeding_zone_panel.analysis
    assert analysis is not None
    with changes("draw the markers"):
        markers.show(hot_spot_markers(analysis))
    with changes("choose a zone"):
        window._on_zone_selected(markers.zones[0])
    with changes("hide the markers"):
        window._on_markers_visible(False)
    with changes("show the markers"):
        window._on_markers_visible(True)
    with changes("analyze again, which removes the markers"):
        assert window.start_analysis(_COARSE)
        _finish_job(window)
    assert window._zone_markers is None
    assert window._surface_mesh is not None
    with changes("another model, which removes the field"):
        window.show_surface(window._surface_mesh)
    assert window.slice_actor is None


@pytest.mark.gui
def test_the_ingate_markers(window: "MainWindow", view: "View3D", changes: Changes) -> None:
    from mrfoundry.app.ingate_picking import IngatePicker

    assert window._model_actor is not None
    x_m, y_m, z_m = (0.5 * size_m for size_m in _BOX_M)
    picker = IngatePicker(view, window._model_actor)
    with changes("points of a list"):
        picker.set_points([(x_m, 0.0, 0.0), (0.0, y_m, 0.0)])
    with changes("add a point"):
        picker._add_point((0.0, 0.0, z_m))
    with changes("move a point"):
        picker._move_point(0, (x_m, 0.01, 0.0))
    with changes("select a point"):
        picker._select(1)
    with changes("move the camera, which resizes the markers"):
        window.camera_actions["zoom_in_action"].trigger()
    with changes("delete a point"):
        picker.delete_point(0)
    with changes("no points"):
        picker.set_points([])
    picker.set_points([(x_m, 0.0, 0.0)])
    assert window._surface_mesh is not None
    with changes("another model, which removes the markers"):
        window.show_surface(window._surface_mesh)
    assert picker.is_removed


@pytest.mark.gui
def test_the_risers(window: "MainWindow", view: "View3D", changes: Changes) -> None:
    from mrfoundry.app.riser_picking import RiserPicker
    from mrfoundry.core.risers import RiserDimensions, RiserPlacement, RiserSpec

    assert window._model_actor is not None
    top_m = 0.5 * _BOX_M[2]
    spec = RiserSpec(
        id="riser_1",
        kind="open",
        dimensions=RiserDimensions(body_d_m=0.02, body_h_m=0.03, neck=None),
        placement=RiserPlacement(base_m=(0.0, 0.0, top_m), axis=(0.0, 0.0, 1.0)),
    )
    picker = RiserPicker(view, window._model_actor)
    with changes("the mark of a riser without a size"):
        picker.show_risers([(0.0, 0.0, top_m)], [None], None)
    with changes("a riser with its sizes"):
        picker.show_risers([(0.0, 0.0, top_m)], [spec], None)
    with changes("another place"):
        picker.show_risers([(0.01, 0.0, top_m)], [spec], None)
    with changes("the selected riser"):
        picker.show_risers([(0.01, 0.0, top_m)], [spec], 1)
    with changes("no riser"):
        picker.show_risers([], [], None)


@pytest.mark.gui
def test_the_parts_of_the_gating_system(window: "MainWindow", changes: Changes) -> None:
    from mrfoundry.app.gating_part_record import PartKind

    panel = window.gating_parts_panel
    panel.add_part(PartKind.SPRUE)
    [form] = panel.forms
    for name, text in (("top_d_m", "20"), ("bottom_d_m", "10"), ("bottom_m", "0")):
        for entry in form.fields[name]:
            entry.edit.setText(text)
    height = form.fields["height_m"][0].edit
    with changes("a complete part"):
        height.setText("50")
    with changes("another size"):
        height.setText("60")
    with changes("a missing size"):
        height.setText("")
    height.setText("50")
    with changes("no parts"):
        panel.clear()


@pytest.mark.gui
def test_the_chills(window: "MainWindow", changes: Changes) -> None:
    panel = window.chill_panel
    panel.add_chill("cylinder")
    [form] = panel.forms
    form.material.edit.setText("fake_iron")
    form.numbers["diameter_m"][0].edit.setText("20")
    for name in ("contact_m", "out"):
        for entry, text in zip(form.numbers[name], ("0", "0", "1"), strict=True):
            entry.edit.setText(text)
    length = form.numbers["length_m"][0].edit
    with changes("a complete chill"):
        length.setText("50")
    with changes("another size"):
        length.setText("60")
    with changes("another place"):
        form.numbers["contact_m"][0].edit.setText("5")
    with changes("start the placing"):
        form.place_button.click()
    with changes("end the placing"):
        form.place_button.click()
    with changes("a missing size"):
        length.setText("")
    with changes("no chills"):
        panel.clear()


@pytest.mark.gui
def test_placing_a_part_of_the_gating_system(window: "MainWindow", changes: Changes) -> None:
    from mrfoundry.app.gating_part_record import PartKind

    panel = window.gating_parts_panel
    panel.add_part(PartKind.INGATE)
    [form] = panel.forms
    with changes("the mark of a point"):
        form.set_vector("casting_point_m", (0.0, 0.0, 0.5 * _BOX_M[2]), ".")
    with changes("another place"):
        form.set_vector("casting_point_m", (0.01, 0.0, 0.5 * _BOX_M[2]), ".")
    with changes("start the placing"):
        form.place_button.click()
    with changes("end the placing"):
        form.place_button.click()
    with changes("no parts"):
        panel.clear()


@pytest.mark.gui
def test_the_time_series(view: "View3D", changes: Changes) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries, TimeSeriesView
    from mrfoundry.mesh import VoxelGrid

    mask = np.ones((3, 2, 2), dtype=bool)
    source = InMemoryTimeSeries(
        quantity="fill_fraction",
        unit="1",
        grid=VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(0.01, 0.01, 0.01)),
        times_s=[0.0, 0.5],
        frames=[np.zeros(mask.shape), np.ones(mask.shape)],
    )
    with changes("the first frame"):
        player = TimeSeriesView(source, view)
    with changes("the next frame"):
        player.set_frame(1)
    with changes("fit the legend"):
        player._refit_legend()
    with changes("another language"):
        player.retranslate_ui()
    with changes("a section"):
        player.section_combo.setCurrentIndex(1)
    with changes("another layer"):
        player.section_slider.setValue(1)
    with changes("the outline"):
        player.outline_check.setChecked(True)
    with changes("another frame of the section"):
        player.set_frame(0)
    with changes("no section"):
        player.section_combo.setCurrentIndex(0)
    with changes("clear"):
        player.clear()


# -- the source --------------------------------------------------------------------------

_CHANGING_CALLS = frozenset(
    {
        *("add_actor", "add_axes", "add_mesh", "add_point_labels"),
        *("AddActor", "RemoveActor", "add_points", "add_text", "add_volume", "show_grid"),
        *("clear_actors", "remove_actor", "remove_scalar_bar"),
        *("SetVisibility", "VisibilityOn", "VisibilityOff", "SetOpacity", "SetColor"),
        *("SetTitle", "SetLabelFormat", "Modified", "set_background"),
        *("SetPosition", "SetOrientation", "SetScale"),
        *("SetRepresentationToSurface", "SetRepresentationToWireframe", "SetStereoRender"),
        *("SetFocalPoint", "SetViewUp", "SetViewAngle", "Azimuth", "Elevation", "Roll", "Zoom"),
        *("ResetCamera", "ResetCameraClippingRange", "SetClippingRange"),
        *("reset_camera", "view_isometric", "view_vector"),
    }
)
"""Methods of pyvista and VTK that change the scene. The app uses many of them; the others are
the usual next ones."""
_CHANGED_OWNERS = ("actor", "camera", "prop")
"""Setting an attribute of a variable or attribute with such a name changes the scene too."""
_RENDERED_BY_CALLER = {
    "chill_picking.ChillPicker._draw": "show_chills at its end",
    "chill_picking.ChillPicker._new_body": "show_chills, after _draw",
    "chill_picking.ChillPicker._resize_spheres": "whoever moves the camera; show_chills, after "
    "_draw",
    "feeding_zone_view.ZoneMarkerView._add_chosen_label": "highlight",
    "feeding_zone_view.ZoneMarkerView._remove_chosen_label": "highlight; the callers of clear",
    "feeding_zone_view.ZoneMarkerView.clear": "show, also of the new markers in "
    "_on_hot_spots_succeeded; show_slice after clear_feeding_zones in "
    "show_analysis; show_standard_view after clear_field in MainWindow.show_surface",
    "gating_part_view.GatingPartsView._add": "show, at its end",
    "ingate_picking.IngatePicker.set_points": "_select at its end",
    "ingate_picking.IngatePicker.delete_point": "_select, before the signals",
    "ingate_picking.IngatePicker._new_sphere": "_select in set_points and _add_point",
    "ingate_picking.IngatePicker._resize_spheres": "whoever moves the camera; _move_point",
    "ingate_picking.IngatePicker._fit_again": "whoever fits the view",
    "ingate_picking.IngatePicker._keep_markers_unclipped": "_select in set_points and _add_point; "
    "_move_point",
    "ingate_picking.IngatePicker._update_labels": "_select in set_points, _add_point and "
    "delete_point; _move_point; the callers of remove",
    "ingate_picking.IngatePicker.remove": "MainWindow.show_surface, which removed the model; "
    "nothing in close_gating, because the window closes",
    "last_places_page.LastPlaceMarkers.show": "SolidificationResultsWindow._show_last_places",
    "last_places_page.LastPlaceMarkers.set_visible": "SolidificationResultsWindow._show_markers",
    "last_places_page._disc": "the caller of LastPlaceMarkers.show",
    "last_places_page._label": "the caller of LastPlaceMarkers.show",
    "main_window.MainWindow.__init__": "show_surface",
    "riser_picking.RiserPicker._draw": "show_risers at its end",
    "riser_picking.RiserPicker._new_solid": "show_risers, after _draw",
    "riser_picking.RiserPicker._resize_spheres": "whoever moves the camera; show_risers, after "
    "_draw",
    "main_window.MainWindow.show_surface": "show_standard_view at its end",
    "main_window.MainWindow.reset_view": "reset_camera of pyvista, which renders by default",
    "main_window_analysis.remove_slice": "show_slice; show_standard_view after clear_field in "
    "MainWindow.show_surface",
    "main_window_analysis.add_legend_labels": "show_slice; refit_legend_labels",
    "main_window_display.apply_model_display": "_set_model_display; show_standard_view in "
    "MainWindow.show_surface",
    "time_series_view.TimeSeriesView._add_section_actors": "_draw, through _draw_section",
    "time_series_view.TimeSeriesView._cut": "_draw, through _draw_section; the render that calls "
    "_follow_camera at its start",
    "time_series_view.TimeSeriesView._draw_section": "_draw",
    "time_series_view.TimeSeriesView._remove_legend_labels": "clear; the callers of _fit_legend",
    "time_series_view.TimeSeriesView._fit_legend": "_draw; _refit_legend; retranslate_ui",
    "view_pictures.ViewCopy.__init__": "ViewCopy.picture, whose screenshot renders",
}
"""Functions that change the view without a ``render()`` of their own, and what renders then."""


def _nodes_of(function: ast.AST) -> Iterator[ast.AST]:
    """The nodes of ``function`` without those of the functions and classes inside it."""
    for child in ast.iter_child_nodes(function):
        if not isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield child
            yield from _nodes_of(child)


def _last_name(node: ast.AST) -> str:
    return getattr(node, "attr", getattr(node, "id", ""))


def _functions(tree: ast.AST, prefix: str) -> Iterator[tuple[str, ast.AST]]:
    for child in ast.iter_child_nodes(tree):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            name = f"{prefix}.{child.name}"
            if not isinstance(child, ast.ClassDef):
                yield name, child
            yield from _functions(child, name)
        else:
            yield from _functions(child, prefix)


def _changes_without_render(source: str, module: str) -> set[str]:
    """Return the functions of ``source`` that change the 3D view and do not render after it."""
    found = set()
    for name, function in _functions(ast.parse(source), module):
        nodes = list(_nodes_of(function))
        calls = [
            (node.func.attr, node.lineno)
            for node in nodes
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        ]
        changed = [line for call, line in calls if call in _CHANGING_CALLS]
        changed += [
            node.lineno
            for node in nodes
            if isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and _last_name(node.value).endswith(_CHANGED_OWNERS)
        ]
        rendered = [line for call, line in calls if call == "render"]
        if changed and max(changed) > max(rendered, default=0):
            found.add(name)
    return found


def test_every_function_that_changes_the_view_renders_or_says_who_does() -> None:
    folder = Path(mrfoundry.app.__file__).parent
    found = set()
    for path in sorted(folder.rglob("*.py")):
        found |= _changes_without_render(path.read_text(encoding="utf-8"), path.stem)
    # A new name here needs a render(), or an entry that says which caller renders after it.
    assert found == set(_RENDERED_BY_CALLER)


def test_the_source_check_finds_a_change_without_a_render() -> None:
    source = """
class View:
    def hide(self):
        self._actor.SetVisibility(False)

    def paint(self):
        self._actor.prop.color = "red"

    def render_too_early(self):
        self._plotter.render()
        self._actor.SetVisibility(True)

    def show(self):
        self._actor.SetVisibility(True)
        self._plotter.render()
"""
    assert _changes_without_render(source, "m") == {
        "m.View.hide",
        "m.View.paint",
        "m.View.render_too_early",
    }
