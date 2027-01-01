"""Riser proposals in the main window, from the analysis to the list of the risers (needs Qt).

Every input is made up for the tests; none is a recommended value. The sizes themselves are checked
against hand calculations in ``mrf-workflow/tests/test_riser_proposals.py``.
"""

from __future__ import annotations

import dataclasses
import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDockWidget, QMainWindow, QMessageBox

from mrfoundry.analysis.feeding import feeding_routes
from mrfoundry.app import cli, main_window_riser_proposals
from mrfoundry.app.feeding_zone_panel import NO_ZONE
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.riser_file import read_riser_file
from mrfoundry.app.riser_proposal_panel import RiserProposalPanel
from mrfoundry.app.window_geometry import WINDOW_STATE_SETTINGS_KEY, WINDOW_STATE_VERSION
from mrfoundry.core.units import format_significant
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.project import MoldOrientation, load_project, save_project
from mrfoundry.workflow import TOO_COARSE_GRID_REASON

pytestmark = pytest.mark.gui

_JOB_TIMEOUT_S = 60.0
_POLL_INTERVAL_S = 0.001
_VALUES = {
    "--margin": "1.2",
    "--margin-basis": "modulus",
    "--height-to-diameter": "1.5",
    "--cooling-faces": "top",
    "--feed-efficiency": "0.2",
    "--shrinkage": "0.05",
}


@pytest.fixture(scope="module")
def dumbbell(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An analyzed project: cubes of 100 mm and 60 mm joined by a bar of 20 mm x 20 mm."""
    folder = tmp_path_factory.mktemp("proposals")
    boxes = [
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
        ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
        ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
    ]
    model, project = folder / "dumbbell.stl", folder / "dumbbell.mrcast"
    boxes_union_mesh(boxes).export(model)
    assert cli.main(["import", str(model), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "2.5"]) == cli.EXIT_OK
    return project


@pytest.fixture(scope="module")
def upright(dumbbell: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The dumbbell with +z as the mold top."""
    project = tmp_path_factory.mktemp("upright") / "upright.mrcast"
    project.write_bytes(dumbbell.read_bytes())
    assert cli.main(["set-mold", str(project), "--top", "+z"]) == cli.EXIT_OK
    return project


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    shown = create_main_window(qapp, settings, language="en", view_3d=False)
    shown.show()
    yield shown
    shown.set_language("en")
    shown.riser_panel.clear()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        dispose_window(qapp, shown)


def _finish_job(window: MainWindow) -> None:
    deadline = time.monotonic() + _JOB_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)
    for _ in range(5):
        QApplication.processEvents()


def _open_zones(window: MainWindow, project: Path) -> RiserProposalPanel:
    """Open ``project``, show its last analysis and find the hot spots."""
    assert window.open_project(project)
    _finish_job(window)
    if window.shown_analysis is None:
        assert window.show_stored_analysis(len(load_project(project).project.analyses) - 1)
    assert window.find_hot_spots()
    _finish_job(window)
    window.propose_risers_action.trigger()
    return window.riser_proposal_panel


def _cell(panel: RiserProposalPanel, row: int, column: int) -> str:
    item = panel.table.item(row, column)
    assert item is not None
    return item.text()


def _fill_in(panel: RiserProposalPanel) -> None:
    panel.margin.edit.setText("1.2")
    panel.margin_basis.set_choice("modulus")
    panel.cooling_faces.set_choice("top")
    panel.ratio.edit.setText("1.5")
    panel.efficiency.edit.setText("0.2")
    panel.shrinkage.edit.setText("0.05")


def _propose(window: MainWindow) -> None:
    window.riser_proposal_panel.propose_button.click()
    assert window.is_busy
    _finish_job(window)


@pytest.fixture
def proposed(window: MainWindow, dumbbell: Path) -> MainWindow:
    """The window with the two proposals of the dumbbell."""
    _fill_in(_open_zones(window, dumbbell))
    _propose(window)
    assert window.riser_proposal_panel.proposals is not None
    return window


@pytest.fixture
def placed(window: MainWindow, upright: Path) -> MainWindow:
    """The window with two proposals that both have a place: the margin is 1."""
    panel = _open_zones(window, upright)
    _fill_in(panel)
    panel.margin.edit.setText("1")
    _propose(window)
    assert panel.places is not None
    assert all(panel.places.place(zone) for zone in (1, 2))
    return window


def _bases(window: MainWindow) -> list[tuple[float | None, ...]]:
    """The base points in the fields of the list, in millimeters."""
    return [tuple(entry.value for entry in form.base) for form in window.riser_panel.forms]


def _take_all(window: MainWindow) -> None:
    window.riser_proposal_panel.table.selectAll()
    window.riser_proposal_panel.take_button.click()


def test_from_the_analysis_to_two_risers_with_the_sizes_of_the_command(
    window: MainWindow, dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert not window.propose_risers_action.isEnabled()
    panel = _open_zones(window, dumbbell)
    assert panel.isVisible()
    assert not panel.propose_button.isEnabled()  # no value has a default
    _fill_in(panel)
    _propose(window)
    assert window.statusBar().currentMessage() == "Risers proposed: 2, without a size: 0."
    before = dumbbell.read_bytes()
    window.riser_panel.add_riser()  # stays as it is
    _take_all(window)

    capsys.readouterr()
    options = [part for item in _VALUES.items() for part in item]
    assert cli.main(["propose-risers", str(dumbbell), *options]) == cli.EXIT_OK
    printed = capsys.readouterr().out
    diameters = re.findall(r"riser diameter: (\S+) mm", printed)
    heights = re.findall(r"riser height: (\S+) mm", printed)
    assert len(diameters) == len(heights) == 2

    first, *taken = window.riser_panel.forms
    assert first.body_d.is_blank
    assert [form.id.edit.text() for form in taken] == ["riser_2", "riser_3"]
    for form, diameter, height in zip(taken, diameters, heights, strict=True):
        assert form.body_d.value is not None
        assert form.body_h.value is not None
        assert format_significant(form.body_d.value) == diameter
        assert format_significant(form.body_h.value) == height
        # The hot spot is no place on the surface: the rest is for the user.
        assert form.kind.is_blank
        assert all(entry.is_blank for entry in (form.neck_d, form.neck_h, *form.base))
    assert [_cell(panel, row, 2) for row in range(2)] == diameters
    assert window.riser_panel.isVisible()
    assert dumbbell.read_bytes() == before


def test_the_axis_starts_as_for_every_new_riser(proposed: MainWindow) -> None:
    proposed.riser_panel.set_mold_top(None)
    assert proposed.set_mold_top("+z")
    _propose(proposed)
    _take_all(proposed)
    assert [entry.value for entry in proposed.riser_panel.forms[0].axis] == [0.0, 0.0, 1.0]


def test_the_taken_risers_stand_where_the_command_puts_them(
    placed: MainWindow, upright: Path, tmp_path: Path
) -> None:
    before = upright.read_bytes()
    _take_all(placed)
    assert placed.statusBar().currentMessage() == (
        "Added to the panel Risers, at their places on the casting: 2. Choose the kind there."
    )
    forms = placed.riser_panel.forms
    assert all(form.kind.is_blank and form.neck_d.is_blank for form in forms)
    assert all("is the mold top of the project" in form.axis_note.text() for form in forms)
    for form in forms:
        form.kind.set_choice("blind")

    file = tmp_path / "risers.json"
    options = [part for item in (_VALUES | {"--margin": "1"}).items() for part in item]
    command = ["propose-risers", str(upright), *options, "-o", str(file), "--kind", "blind"]
    assert cli.main(command) == cli.EXIT_OK
    expected, taken = read_riser_file(file), placed.riser_panel.riser_specs()
    assert len(expected) == len(taken) == 2
    for riser, other in zip(taken, expected, strict=True):
        assert riser.dimensions.body_d_m == pytest.approx(other.dimensions.body_d_m, rel=1e-12)
        assert riser.dimensions.body_h_m == pytest.approx(other.dimensions.body_h_m, rel=1e-12)
        assert riser.placement.base_m == pytest.approx(other.placement.base_m, rel=1e-12)
        assert riser.placement.axis == other.placement.axis == (0.0, 0.0, 1.0)
    assert upright.read_bytes() == before


def test_without_a_mold_top_a_riser_is_taken_without_a_place(proposed: MainWindow) -> None:
    panel = proposed.riser_proposal_panel
    assert panel.places is None
    assert "when the project has a mold top" in panel.take_note.text()
    assert "lace:" not in _cell(panel, 0, 6)
    _take_all(proposed)
    assert _bases(proposed) == [(None,) * 3] * 2
    assert proposed.statusBar().currentMessage() == (
        "Added to the panel Risers: 2. Choose the kind and place each riser on the casting there."
    )


def test_a_riser_without_a_place_is_taken_with_its_size(window: MainWindow, upright: Path) -> None:
    panel = _open_zones(window, upright)
    _fill_in(panel)
    _propose(window)
    assert "No place: the base is too wide for the flat faces of zone 1" in _cell(panel, 0, 6)
    assert "mm above the hot spot." in _cell(panel, 1, 6)
    _take_all(window)
    first, second = window.riser_panel.forms
    assert first.body_d.value is not None
    assert all(entry.is_blank for entry in first.base)
    assert [entry.value for entry in first.axis] == [0.0, 0.0, 1.0]
    assert second.base_point_m() is not None
    assert "Risers: 2, without a place: 1." in window.statusBar().currentMessage()

    panel.cooling_faces.set_choice("both")
    _propose(window)
    assert all("No place: the riser stands on a neck" in _cell(panel, n, 6) for n in range(2))


def test_another_mold_top_removes_the_proposals(placed: MainWindow) -> None:
    panel = placed.riser_proposal_panel
    panel.table.selectRow(0)
    panel.take_button.click()
    before = _bases(placed)
    panel.table.selectAll()
    assert placed.set_mold_top("-z")
    assert panel.proposals is None
    assert panel.places is None
    assert "the mold top" in panel.state_label.text()
    assert main_window_riser_proposals.take_chosen(placed) == 0

    _propose(placed)
    assert _cell(panel, 0, 5) == "yes"  # the riser taken for the old mold top
    _take_all(placed)
    old, new = _bases(placed)
    assert [old] == before
    assert old[2] == pytest.approx(100.0)
    assert new[2] == pytest.approx(20.0)  # the lower face of the small cube


def test_a_mold_top_changed_during_the_job(
    window: MainWindow, upright: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = _open_zones(window, upright)
    _fill_in(panel)
    panel.propose_button.click()
    assert window.is_busy
    assert not window.set_mold_top("-z")  # the menu is locked, but a project can be read anew
    loaded = window._loaded_project
    assert loaded is not None
    assert loaded.project.casting_model is not None
    casting = loaded.project.casting_model.model_copy(
        update={"mold_orientation": MoldOrientation.from_axis("-z")}
    )
    project = loaded.project.model_copy(update={"casting_model": casting})
    monkeypatch.setattr(window, "_loaded_project", dataclasses.replace(loaded, project=project))
    _finish_job(window)
    assert panel.proposals is None
    assert panel.places is None
    assert "The proposals were removed" in panel.state_label.text()


def test_a_riser_of_the_list_is_not_moved(placed: MainWindow) -> None:
    _take_all(placed)
    moved_m = (0.01, 0.02, 0.1)
    placed.riser_panel.set_base_point(0, moved_m)
    before = _bases(placed)
    _propose(placed)
    _take_all(placed)
    assert _bases(placed) == before
    assert before[0] == pytest.approx((10.0, 20.0, 100.0))


def test_the_second_click_adds_nothing(proposed: MainWindow) -> None:
    panel, risers = proposed.riser_proposal_panel, proposed.riser_panel
    panel.table.selectRow(0)
    panel.take_button.click()
    assert len(risers.forms) == 1
    assert [_cell(panel, row, 5) for row in range(2)] == ["yes", "no"]
    assert not panel.take_button.isEnabled()
    assert main_window_riser_proposals.take_chosen(proposed) == 0

    # Also after the same calculation again, and together with the other one.
    _propose(proposed)
    _take_all(proposed)
    assert len(risers.forms) == 2
    assert not panel.take_button.isEnabled()

    # A riser that the user deleted can be taken again.
    risers.delete_riser(0)
    assert [_cell(panel, row, 5) for row in range(2)] == ["no", "yes"]
    assert panel.take_button.isEnabled()


def test_a_list_opened_from_a_file_is_not_added_again(proposed: MainWindow, tmp_path: Path) -> None:
    _take_all(proposed)
    risers, file = proposed.riser_panel, tmp_path / "risers.json"
    for form in risers.forms:
        form.kind.set_choice("open")
        for entry in (*form.base, *form.axis):
            entry.edit.setText("1")
    assert risers.save_file(file)
    assert risers.open_file(file)
    _propose(proposed)
    panel = proposed.riser_proposal_panel
    assert [_cell(panel, row, 5) for row in range(2)] == ["yes", "yes"]
    _take_all(proposed)
    assert len(risers.forms) == 2


def test_another_size_for_the_same_hot_spot_is_named(proposed: MainWindow) -> None:
    panel = proposed.riser_proposal_panel
    panel.table.selectRow(0)
    panel.take_button.click()
    panel.margin.edit.setText("1.3")
    _propose(proposed)
    assert [_cell(panel, row, 5) for row in range(2)] == ["with another size", "no"]
    panel.table.selectRow(0)
    assert panel.take_button.isEnabled()


def test_the_route_warnings_are_those_of_the_feeding_zones(proposed: MainWindow) -> None:
    proposals = proposed.riser_proposal_panel.proposals
    assert proposals is not None
    routes = feeding_routes(proposals.routes.analysis, [1])
    lines = proposed.feeding_zone_panel.route_warning_lines(routes)
    assert any("Because of the voxel grid the deficit" in line for line in lines)
    changed = dataclasses.replace(proposals, routes=routes)
    proposed.riser_proposal_panel.set_proposals(changed)
    text = proposed.riser_proposal_panel.warnings_label.text()
    assert all(line in text for line in lines)


def test_a_changed_input_removes_the_proposals(proposed: MainWindow) -> None:
    panel = proposed.riser_proposal_panel
    panel.table.selectAll()
    panel.margin.edit.setText("1.20")  # the same number
    assert panel.proposals is not None
    panel.margin.edit.setText("1.3")
    assert panel.proposals is None
    assert panel.table.rowCount() == 0
    assert "The proposals were removed" in panel.state_label.text()
    assert main_window_riser_proposals.take_chosen(proposed) == 0
    assert proposed.riser_panel.forms == []
    _propose(proposed)
    assert panel.proposals is not None
    assert "removed" not in panel.state_label.text()


def test_an_input_changed_during_the_job(window: MainWindow, dumbbell: Path) -> None:
    panel = _open_zones(window, dumbbell)
    _fill_in(panel)
    panel.propose_button.click()
    panel.ratio.edit.setText("2")
    _finish_job(window)
    assert panel.proposals is None
    assert "The proposals were removed" in panel.state_label.text()


def test_new_zones_and_another_analysis_remove_the_proposals(
    proposed: MainWindow, dumbbell: Path
) -> None:
    panel = proposed.riser_proposal_panel
    assert proposed.find_hot_spots()
    _finish_job(proposed)
    assert panel.proposals is None
    assert "The proposals were removed" in panel.state_label.text()

    _propose(proposed)
    assert proposed.show_stored_analysis(0)
    assert panel.proposals is None
    assert panel.isHidden()
    assert not proposed.propose_risers_action.isEnabled()
    assert proposed.find_hot_spots()  # brings the open panel back, with its values
    _finish_job(proposed)
    assert not panel.isHidden()
    assert panel.inputs() is not None


def test_another_model_removes_the_proposals(proposed: MainWindow, tmp_path: Path) -> None:
    _take_all(proposed)
    proposed.riser_panel.clear()
    model = tmp_path / "box.stl"
    boxes_union_mesh([((0.0, 0.0, 0.0), (0.05, 0.05, 0.05))]).export(model)
    assert proposed.load_model(model, "m")
    _finish_job(proposed)
    assert proposed.riser_proposal_panel.proposals is None
    assert proposed.riser_proposal_panel.isHidden()
    assert main_window_riser_proposals.take_chosen(proposed) == 0


def _with_record(project: Path, target: Path, **changes: Any) -> Path:
    """A copy of ``project`` whose analysis has the fields ``changes``."""
    loaded = load_project(project)
    record = loaded.project.analyses[0].model_copy(update=changes)
    changed = loaded.project.model_copy(update={"analyses": [record]})
    save_project(changed, target, loaded.files)
    return target


@pytest.mark.parametrize(
    ("version", "reason"), [("1", "by an older method"), ("999", "Update mrFOUNDRY")]
)
def test_an_analysis_of_another_version_is_refused(
    window: MainWindow, dumbbell: Path, tmp_path: Path, version: str, reason: str
) -> None:
    project = _with_record(dumbbell, tmp_path / "other.mrcast", version=version)
    panel = _open_zones(window, project)
    _fill_in(panel)
    assert not panel.propose_button.isEnabled()
    assert reason in panel.state_label.text()
    assert not main_window_riser_proposals.propose(window)


def test_an_analysis_that_is_not_current_any_more_is_not_taken(
    proposed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert proposed._import_result is not None
    other = dataclasses.replace(proposed._import_result, sha256="0" * 64)
    monkeypatch.setattr(proposed, "_import_result", other)
    proposed.riser_proposal_panel.table.selectAll()
    assert main_window_riser_proposals.take_chosen(proposed) == 0
    assert proposed.riser_panel.forms == []
    assert "from another model" in proposed.riser_proposal_panel.state_label.text()


def test_a_row_highlights_its_zone(proposed: MainWindow, monkeypatch: pytest.MonkeyPatch) -> None:
    class Markers:
        def __init__(self) -> None:
            self.zones: list[int | None] = []

        def highlight(self, zone: int | None) -> None:
            self.zones.append(zone)

        def clear(self) -> None: ...

    markers = Markers()
    monkeypatch.setattr(proposed, "_zone_markers", markers)
    panel = proposed.riser_proposal_panel
    chosen: list[int] = []
    panel.zone_selected.connect(chosen.append)
    panel.table.selectRow(1)
    panel.table.clearSelection()
    assert chosen == [2, NO_ZONE]
    assert markers.zones == [2, None]


def test_a_failure_gives_the_reason(
    window: MainWindow, dumbbell: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    monkeypatch.setattr(
        main_window_riser_proposals,
        "show_error_dialog",
        lambda _window, _title, text, _error: shown.append(text),
    )
    panel = _open_zones(window, dumbbell)
    _fill_in(panel)

    def refuse(*_args: object) -> None:
        raise ValueError(f"no riser can be sized: {TOO_COARSE_GRID_REASON}")

    monkeypatch.setattr(main_window_riser_proposals, "propose_risers", refuse)
    _propose(window)
    monkeypatch.undo()
    assert TOO_COARSE_GRID_REASON in shown[0]
    assert panel.proposals is None


def test_the_panel_in_polish(proposed: MainWindow) -> None:
    proposed.set_language("pl")
    panel = proposed.riser_proposal_panel
    assert panel.windowTitle() == "Propozycje nadlewów"
    assert "," in _cell(panel, 0, 2)
    assert panel.proposals is not None
    assert "zasięg zasilania" in panel.distance_label.text()


def test_an_older_layout_gets_the_panel_as_a_tab(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> None:
    settings = QSettings(str(tmp_path / "old.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    older = QMainWindow()  # the window as it was before it had the panel
    for dock in window.panel_view_actions:
        if dock is not window.riser_proposal_panel:
            same = QDockWidget(older)
            same.setObjectName(dock.objectName())
            older.addDockWidget(window.dockWidgetArea(dock), same)
    dispose_window(qapp, window)
    settings.setValue(WINDOW_STATE_SETTINGS_KEY, older.saveState(WINDOW_STATE_VERSION))
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    try:
        window.show()
        window.feeding_zone_panel.show()
        window.riser_proposal_panel.show()
        qapp.processEvents()
        tabs = window.tabifiedDockWidgets(window.feeding_zone_panel)
        assert window.riser_proposal_panel in tabs
    finally:
        dispose_window(qapp, window)
