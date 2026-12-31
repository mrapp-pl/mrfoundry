"""The parts of the gating system in the main window (needs Qt).

Every input is fictitious: round numbers that are easy to follow, not values of a real alloy or
foundry, and source keys that name no real source.
"""

import dataclasses
import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDockWidget, QFileDialog, QMainWindow, QMessageBox

from mrfoundry.app.gating_input_file import GatingInputFile, write_gating_input_file
from mrfoundry.app.gating_part_form import PartForm
from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingParts,
    IngatePart,
    PartKind,
    RunnerPart,
    SpruePart,
)
from mrfoundry.app.gating_parts_file import read_gating_parts_file, write_gating_parts_file
from mrfoundry.app.gating_rows import GatingQuantity, gating_rows
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.window_geometry import WINDOW_STATE_SETTINGS_KEY, WINDOW_STATE_VERSION
from mrfoundry.cad.gating_parts import (
    FilterGeometry,
    IngateGeometry,
    RunnerGeometry,
    SprueGeometry,
    gating_solids,
)
from mrfoundry.workflow import (
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    VelocityLimitInput,
)

pytestmark = pytest.mark.gui

needs_3d = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)

_BUTTONS = QMessageBox.StandardButton
_JOB_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_SETTLE_PASSES = 20
_USABLE_VIEW_PX = 400
_DEFAULT_WINDOW_WIDTH_PX = 1280
_UP = (0.0, 0.0, 1.0)

_PARTS = GatingParts(
    sprue=SpruePart(
        top_d_m=0.04, bottom_d_m=0.03, height_m=0.12, bottom_m=(0.1, -0.08, 0.02), axis=_UP
    ),
    runner=RunnerPart(
        points_m=((0.02, -0.08, 0.0), (0.18, -0.08, 0.0), (0.18, -0.02, 0.0)),
        up=_UP,
        width_m=0.03,
        height_m=0.02,
        draft_angle_rad=0.2,
    ),
    ingates=(
        IngatePart(
            runner_point_m=(0.05, -0.066, 0.0),
            casting_point_m=(0.06, 0.0, 0.0),
            runner_overlap_m=0.005,
            casting_overlap_m=0.002,
            up=_UP,
            width_m=0.03,
            height_m=0.008,
            draft_angle_rad=0.1,
        ),
    ),
    filter=FilterPart(
        face_width_m=0.04,
        face_height_m=0.03,
        thickness_m=0.015,
        center_m=(0.07, -0.08, 0.01),
        direction=(1.0, 0.0, 0.0),
        up=_UP,
    ),
)
_INPUTS = GatingInputs(
    gate_level_m=0.0,
    metal_level_m=0.2,
    density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
    density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000",)),
    gating_mass_kg=5.0,
    loss_coefficient=LossCoefficientInput(
        value=0.5, source_keys=("FakeMu2000",), effective_head_method="fill_profile"
    ),
    gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
    mold_class="sand",
    pour_time=ManualPourTime(pour_time_s=8.0),
    gating_ratio=GatingRatioInput(
        ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
    ),
    velocity_limit=VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.5, ("FakeLimit2000",)), verified=True
    ),
    ingates=(IngateInput((0.06, 0.0, 0.0)),),
)


class _Session:
    """One window on settings of its own, with a box to open and dialogs that answer."""

    def __init__(self, app: QApplication, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.folder = folder
        self.answers: list[QMessageBox.StandardButton] = []
        self.questions: list[str] = []
        self.save_to = ""
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (self.save_to, ""))
        self.settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        self.model = folder / "box.stl"
        box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [200.0, 100.0, 100.0]])
        box.export(self.model, file_type="stl")
        self.window: MainWindow
        self.windows: list[MainWindow] = []

    def _question(self, *args: Any) -> QMessageBox.StandardButton:
        self.questions.append(args[2])
        return self.answers.pop(0)

    def start(self, *, language: str = "en", view_3d: bool = False) -> MainWindow:
        self.window = create_main_window(
            self.app, self.settings, language=language, view_3d=view_3d
        )
        self.windows.append(self.window)
        self.window.show()
        self.settle()
        return self.window

    def new_project(self, name: str) -> Path:
        path = self.folder / f"{name}.mrcast"
        assert self.window.create_project(self.model, "mm", path)
        self.finish_job()
        assert self.window.set_mold_top("+z")
        assert self.window.save_current_project()
        self.finish_job()
        return path

    def open_parts(self, parts: GatingParts = _PARTS) -> Path:
        path = self.folder / "parts.json"
        write_gating_parts_file(path, parts)
        assert self.window.gating_parts_panel.open_file(path)
        self.settle()
        return path

    def change_parts(self) -> None:
        self.window.gating_parts_panel.forms[0].fields["height_m"][0].edit.setText("150")

    def calculate(self, **changes: Any) -> None:
        path = self.folder / "inputs.toml"
        values = {field.name: getattr(_INPUTS, field.name) for field in dataclasses.fields(_INPUTS)}
        write_gating_input_file(GatingInputFile(path=path, **(values | changes)))
        assert self.window.gating_input_panel.load_file(path)
        assert self.window.calculate_gating()
        self.finish_job()

    def finish_job(self) -> None:
        deadline = time.monotonic() + _JOB_TIMEOUT_S
        while self.window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            self.app.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        self.settle()

    def settle(self) -> None:
        for _ in range(_SETTLE_PASSES):
            self.app.processEvents()


@pytest.fixture
def session(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[_Session]:
    started = _Session(qapp, tmp_path, monkeypatch)
    yield started
    try:
        for window in reversed(started.windows):
            window.gating_parts_panel.clear()
            window.gating_input_panel.clear()
            started.answers = [_BUTTONS.Discard]
            dispose_window(qapp, window)
    finally:
        # Translators are installed application-wide: leave the next test in English.
        for window in started.windows:
            window._switcher.set_language("en")


def _form(window: MainWindow, kind: PartKind, number: int = 1) -> PartForm:
    return window.gating_parts_panel.forms_of(kind)[number - 1]


def _drawn(window: MainWindow) -> dict[str, np.ndarray]:
    """The bounds of every part that is in the 3D view, by name."""
    view = window._gating_parts_view
    assert view is not None
    return {
        name: np.array(actor.GetBounds()).reshape(3, 2).T for name, actor in view.actors.items()
    }


def _solid_bounds(parts: GatingParts) -> dict[str, np.ndarray]:
    assert parts.sprue
    assert parts.runner
    assert parts.filter
    solids = gating_solids(
        {
            "sprue": SprueGeometry(**dict(parts.sprue)),
            "runner": RunnerGeometry(**dict(parts.runner)),
            "ingate_1": IngateGeometry(**dict(parts.ingates[0])),
            "filter": FilterGeometry(**dict(parts.filter)),
        }
    )
    bounds = {}
    for name, solid in solids.items():
        box = Bnd_Box()
        box.SetGap(0.0)
        BRepBndLib.AddOptimal_s(solid, box, False, False)
        corners = (box.CornerMin(), box.CornerMax())
        bounds[name] = np.array([[corner.X(), corner.Y(), corner.Z()] for corner in corners])
    return bounds


# -- the 3D view -----------------------------------------------------------------------


@needs_3d
def test_the_parts_are_drawn_where_their_solids_are(session: _Session) -> None:
    window = session.start(view_3d=True)
    session.new_project("first")
    session.open_parts()
    drawn, solids = _drawn(window), _solid_bounds(_PARTS)
    assert drawn.keys() == solids.keys()
    for name, bounds in solids.items():
        np.testing.assert_allclose(drawn[name], bounds, rtol=0.0, atol=1e-7, err_msg=name)


@needs_3d
def test_the_drawing_follows_the_numbers_of_the_panel(session: _Session) -> None:
    window = session.start(view_3d=True)
    session.new_project("first")
    session.open_parts()
    assert window.plotter is not None
    view = window._gating_parts_view
    assert view is not None
    before, camera = view.actors, window.plotter.camera_position
    session.window.gating_parts_panel.clear()
    session.open_parts()
    assert window.plotter.camera_position == camera, "drawing the parts does not move it"
    before = view.actors
    height = _form(window, PartKind.SPRUE).fields["height_m"][0]
    height.edit.setText("150")
    assert _drawn(window)["sprue"][1, 2] == pytest.approx(0.17)
    assert view.actors["runner"] is before["runner"], "it did not change"
    assert window.plotter.camera_position == camera
    height.edit.setText("")
    assert "sprue" not in _drawn(window)
    assert _form(window, PartKind.SPRUE).lines["height_m"].problem_label.text() == (
        "Missing: Height (mm)."
    )
    window.gating_parts_panel.delete_part(2)
    assert _drawn(window).keys() == {"runner", "filter"}


@needs_3d
def test_the_parts_stay_with_the_model_and_go_with_it(session: _Session) -> None:
    window = session.start(view_3d=True)
    second = session.new_project("second")
    session.new_project("first")
    window.gating_parts_action.trigger()
    session.open_parts()
    names = _drawn(window).keys()
    window.gating_parts_panel.close()
    session.settle()
    assert _drawn(window).keys() == names, "a closed panel keeps its parts"
    assert window.save_project_as(session.folder / "other.mrcast")
    session.finish_job()
    assert _drawn(window).keys() == names
    assert window._surface_mesh is not None
    window.show_surface(window._surface_mesh)  # draws the model anew and removes everything else
    assert not _drawn(window)
    window._update_actions()
    assert _drawn(window).keys() == names
    assert window.open_recent_project(second)
    session.finish_job()
    assert window.gating_parts_panel.forms == []
    assert not _drawn(window)
    assert session.questions == [], "the file has the parts"


@needs_3d
def test_a_part_can_not_be_picked(session: _Session) -> None:
    window = session.start(view_3d=True)
    session.new_project("first")
    session.open_parts()
    view = window._gating_parts_view
    assert view is not None
    assert view.actors
    assert not any(actor.GetPickable() for actor in view.actors.values())


def test_a_part_too_far_from_the_casting_is_not_given_to_the_view(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    session.open_parts()
    height = _form(window, PartKind.SPRUE).fields["height_m"][0].edit
    assert "sprue" in window.gating_parts_panel.shapes()
    height.setText("20000")
    assert "sprue" not in window.gating_parts_panel.shapes()


# -- areas -----------------------------------------------------------------------------


def _areas(window: MainWindow, kind: PartKind, number: int = 1) -> list[str]:
    label = _form(window, kind, number).area_label
    return [] if label.isHidden() else label.text().splitlines()


def test_the_areas_are_those_of_the_part_and_of_the_calculation(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    session.open_parts()
    panel = window.gating_parts_panel
    assert panel.calculation_label.text() == (
        "No calculated areas: there is no gating calculation."
    )
    assert _areas(window, PartKind.SPRUE) == [
        "Area at the bottom from the entered sizes: 7.069 cm²"
    ]
    session.calculate()
    result = window.gating_result_panel.result
    assert result is not None
    rows = gating_rows(result.value)
    texts = {row.quantity: row.cell.text for row in rows.rows}
    assert panel.calculation_label.text() == ""
    difference_cm2 = 7.069 - float(texts[GatingQuantity.SPRUE_BOTTOM_AREA])
    assert _areas(window, PartKind.SPRUE) == [
        "Area at the bottom from the entered sizes: 7.069 cm²",
        f"Sprue bottom area of the calculation: {texts[GatingQuantity.SPRUE_BOTTOM_AREA]} cm²",
        f"Entered sizes minus calculation: {difference_cm2:+.4g} cm²",
    ]
    assert _PARTS.runner is not None
    runner_cm2 = 1e4 * RunnerGeometry(**dict(_PARTS.runner)).section_area_m2()
    assert _areas(window, PartKind.RUNNER)[:2] == [
        f"Section area from the entered sizes: {runner_cm2:.4g} cm²",
        f"Runner area of the calculation: {texts[GatingQuantity.RUNNER_AREA]} cm²",
    ]
    assert _areas(window, PartKind.INGATE)[1] == (
        f"Area of ingate 1 of the calculation: {rows.ingates[0].area.text} cm²"
    )
    panel.add_part(PartKind.INGATE)
    assert _areas(window, PartKind.INGATE, 2) == ["The calculation gives no area for ingate 2."]
    assert _areas(window, PartKind.FILTER) == []
    assert panel.parts() == _PARTS, "no size changes by itself"


def test_each_ingate_stands_beside_the_one_with_its_number(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    session.open_parts(_PARTS.model_copy(update={"ingates": _PARTS.ingates * 2}))
    points = ((0.06, 0.0, 0.0), (0.15, 0.0, 0.0))
    areas_m2 = (5e-4, 7e-4)
    session.calculate(
        ingates=tuple(
            IngateInput(point, area_m2=area) for point, area in zip(points, areas_m2, strict=True)
        )
    )
    assert _areas(window, PartKind.INGATE, 1)[1].endswith(": 5 cm²")
    assert _areas(window, PartKind.INGATE, 2)[1].endswith(": 7 cm²")


def test_an_entered_ingate_area_is_not_called_calculated(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    session.open_parts()
    session.calculate(ingates=(IngateInput((0.06, 0.0, 0.0), area_m2=5e-4),))
    assert _areas(window, PartKind.INGATE)[1] == (
        "Area of ingate 1 entered in the panel Gating inputs: 5 cm²"
    )


@pytest.mark.parametrize("change", ["input", "mold top"])
def test_an_outdated_calculation_is_not_shown(session: _Session, change: str) -> None:
    window = session.start()
    session.new_project("first")
    session.open_parts()
    session.calculate()
    assert len(_areas(window, PartKind.RUNNER)) == 3
    if change == "input":
        window.gating_input_panel.gating_mass.edit.setText("6")
    else:
        assert window.set_mold_top("-z")
    assert len(_areas(window, PartKind.RUNNER)) == 1
    assert window.gating_parts_panel.calculation_label.text().startswith(
        "The gating calculation is outdated"
    )


def test_the_point_comes_from_the_gating_inputs(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    session.open_parts()
    button = _form(window, PartKind.INGATE).take_point_button
    assert not button.isEnabled()
    window.gating_input_panel.set_ingate_point(1, (0.123, 0.0, 0.01))
    assert button.isEnabled()
    assert window.gating_parts_panel.parts() == _PARTS
    button.click()
    assert window.gating_parts_panel.parts().ingates[0].casting_point_m == (0.123, 0.0, 0.01)


# -- unsaved parts, the panel and the window -------------------------------------------


def test_the_action_needs_a_model(session: _Session) -> None:
    window = session.start()
    assert not window.gating_parts_action.isEnabled()
    assert window.load_model(session.model, "mm")
    session.finish_job()
    assert window.gating_parts_action.isEnabled()


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_panel_leaves_a_usable_3d_view_and_cuts_nothing(
    session: _Session, language: str
) -> None:
    window = session.start(language=language)
    session.new_project("first")
    window.gating_parts_action.trigger()
    session.open_parts()
    view, body = window.centralWidget(), window.gating_parts_panel.scroll_area.widget()
    assert view is not None
    assert body is not None
    missing_px = max(0, _DEFAULT_WINDOW_WIDTH_PX - window.width())
    assert window.gating_parts_panel.isVisible()
    assert view.width() + missing_px >= _USABLE_VIEW_PX
    assert body.width() <= window.gating_parts_panel.scroll_area.viewport().width()


def test_another_project_asks_about_unsaved_parts_and_empties_the_panel(
    session: _Session,
) -> None:
    window = session.start()
    second = session.new_project("second")
    session.new_project("first")
    session.open_parts()
    session.change_parts()
    panel = window.gating_parts_panel
    session.answers = [_BUTTONS.Cancel]
    assert not window.open_recent_project(second)
    assert len(panel.forms) == 4
    session.answers = [_BUTTONS.Discard]
    assert window.open_recent_project(second)
    add = panel.add_buttons[PartKind.INGATE]  # there can always be one more
    assert not add.isEnabled(), "a part added now would be lost without a question"
    session.finish_job()
    assert window.project_path == second
    assert panel.forms == []
    assert add.isEnabled()
    question = "The parts of the gating system have unsaved changes. Save them?"
    assert session.questions == [question] * 2


def test_parts_typed_while_the_project_is_saved_are_asked_about(session: _Session) -> None:
    window = session.start()
    second = session.new_project("second")
    first = session.new_project("first")
    session.open_parts()
    assert window.set_mold_top("-z")
    session.answers = [_BUTTONS.Save, _BUTTONS.Cancel]
    assert window.open_recent_project(second)
    assert window.is_busy
    session.change_parts()
    session.finish_job()
    assert window.project_path == first
    assert len(window.gating_parts_panel.forms) == 4
    assert session.questions[-1].startswith("The parts of the gating system have unsaved")


def test_saving_a_model_as_a_project_keeps_its_parts(session: _Session) -> None:
    window = session.start()
    assert window.load_model(session.model, "mm")
    session.finish_job()
    session.open_parts()
    session.change_parts()
    typed = window.gating_parts_panel.parts()
    assert window.save_project_as(session.folder / "new.mrcast")
    session.finish_job()
    assert window.project_path == session.folder / "new.mrcast"
    assert window.gating_parts_panel.parts() == typed


def test_the_parts_never_replace_the_open_project(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = session.start()
    path = session.new_project("first")
    session.open_parts()
    window._project_path = other = session.folder / "project.json"  # whatever its name
    other.write_bytes(path.read_bytes())
    errors: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    assert not window.gating_parts_panel.save_file(other)
    window._project_path = path
    assert other.read_bytes() == path.read_bytes()
    assert len(errors) == 1


def test_closing_the_window_offers_to_save_the_parts(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    path = session.open_parts()
    session.change_parts()
    typed = window.gating_parts_panel.parts()
    session.answers = [_BUTTONS.Cancel]
    assert not window.close()
    assert window.isVisible()
    session.save_to = str(path)
    session.answers = [_BUTTONS.Save]
    assert window.close()
    assert read_gating_parts_file(path) == typed


def test_a_covered_field_gets_no_keys(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    window.risers_action.trigger()
    window.gating_parts_action.trigger()
    session.open_parts()
    field = _form(window, PartKind.SPRUE).fields["height_m"][0].edit
    field.setFocus()
    window.riser_panel.raise_()  # as a click on its tab does
    session.settle()
    focused = window.focusWidget()
    assert focused is not None
    QTest.keyClicks(focused, "7")
    assert field.text() == "120"


@pytest.mark.parametrize("unknown", [("gatingPartsPanel",), ("riserPanel", "gatingPartsPanel")])
def test_a_dock_layout_from_before_the_panel_makes_it_a_tab(
    session: _Session, unknown: tuple[str, ...]
) -> None:
    window = session.start()
    window.close()
    older = QMainWindow()  # the window as it was before it had the panel
    for dock in window.panel_view_actions:
        if dock.objectName() not in unknown:
            same = QDockWidget(older)
            same.setObjectName(dock.objectName())
            older.addDockWidget(window.dockWidgetArea(dock), same)
    session.settings.setValue(WINDOW_STATE_SETTINGS_KEY, older.saveState(WINDOW_STATE_VERSION))
    window = session.start()
    for panel in (window.gating_result_panel, window.riser_panel, window.gating_parts_panel):
        panel.show()
    session.settle()
    assert window.gating_parts_panel in window.tabifiedDockWidgets(window.riser_panel)
