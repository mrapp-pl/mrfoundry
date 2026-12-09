"""One walk through the caster's workflow steps in the main window, without the 3D view.

``test_walk_through_the_implemented_steps`` goes through the path the window implements today,
using only public methods and widgets of :class:`~mrfoundry.app.main_window.MainWindow`: a new
project from a small STEP solid and the model panel, the mold top, the parting plane, the
distance-field analysis, the hot spots, the STEP export and the report export.

Every step the window does not offer yet is a separate test marked
``xfail(strict=True)``: when the step is built, its test passes, the strict xfail turns that
into a failure, and the marker has to go. Each reason names the code that holds the gap.
``raises=AssertionError`` together with :func:`_require` keeps a failed setup step in such a
test (a broken import, project creation, mold top or parting plane) from counting as the
expected failure: those steps fail through ``pytest.fail``, which is not an AssertionError, so
only the final check of the missing feature can be the expected failure. An error dialog
during setup is recorded by ``errors_shown`` instead of raising the AssertionError of the
root ``conftest.py`` guard, and ``_require`` turns it into a failure as well.

The other GUI tests check these steps one at a time (``test_app_projects.py``,
``test_app_step_cad.py``); ``test_step_report_end_to_end.py`` walks a similar path through
the command line. The STEP model is generated in ``tmp_path``; no CAD file is committed.
"""

import gc
import time
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
# A coarse explicit voxel edge keeps the walk short; the solid is 100 x 80 x 90 mm.
_SPACING_MM = 4.0
_NOT_CHECKED_YET = "Undercuts are not checked yet."


@pytest.fixture
def window(qapp: "QApplication", tmp_path: Path) -> Iterator["MainWindow"]:
    """A main window without the 3D view, deleted (not only closed) after the test."""
    from PySide6.QtCore import QEvent, QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield created
    # A test that fails half-way leaves unsaved changes or a running job: answer the modal
    # "Unsaved changes" question with Discard and let the job end before closing.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        _finish_job(created)
        created.set_language("en")
        created.close()
        created.deleteLater()
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapp.processEvents()
    del created
    gc.collect()


@pytest.fixture
def errors_shown(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Warnings and error dialogs, recorded instead of shown (they would block the run)."""
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text, *_rest: shown.append((title, text))
    )
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    return shown


def _require(condition: bool, what: str) -> None:
    """Fail the test, not as an AssertionError, when a setup step did not work."""
    if not condition:
        pytest.fail(f"setup step failed: {what}")


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job (and any job it chains) has ended."""
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        _require(time.monotonic() < deadline, "the background job did not finish")
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _step_model(tmp_path: Path) -> Path:
    from mrfoundry.cad import make_box_with_cylinder, write_step

    model = tmp_path / "housing.step"
    write_step(make_box_with_cylinder(), model)
    return model


def _new_project(window: "MainWindow", tmp_path: Path) -> Path:
    """Workflow step 1: a new project from a STEP model."""
    project = tmp_path / "housing.mrcast"
    _require(window.create_project(_step_model(tmp_path), None, project), "create_project")
    _finish_job(window)
    _require(window.project_path == project, "the new project is open")
    return project


def _action_texts(window: "MainWindow") -> list[str]:
    """The texts of every action of the window, without mnemonics, in lower case."""
    from PySide6.QtGui import QAction

    return [action.text().replace("&", "").lower() for action in window.findChildren(QAction)]


def test_walk_through_the_implemented_steps(
    window: "MainWindow", tmp_path: Path, errors_shown: list[tuple[str, str]]
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    # Step 1: model import into a new project; the model panel describes the solid.
    project = _new_project(window, tmp_path)
    assert project.is_file()
    assert not window.model_panel.isHidden()
    info = window.model_panel.info_text()
    assert "File: housing.step" in info
    assert "Format: STEP" in info
    assert "Watertight: yes" in info
    assert "Volume: " in info
    assert "not available" not in info

    # Step 2: the mold top, chosen from the Orientation menu.
    assert window.set_mold_top("+z")
    orientation = window.mold_orientation
    assert orientation is not None
    assert orientation.axis == "+z"
    assert window.mold_top_actions["+z"].isChecked()

    # Step 3: a flat parting plane at mid-height of the model.
    plane_range = window.parting_plane_range_m()
    assert plane_range is not None
    low_m, high_m = plane_range
    assert low_m < high_m
    mid_m = (low_m + high_m) / 2
    assert window.set_parting_plane(mid_m)
    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(mid_m)
    assert window.is_modified

    # The distance-field analysis saves the project first, then analyzes and stores it.
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    # The save job starts the analysis job from its end handler, so is_busy stays True from
    # one to the other and a single wait covers both.
    _finish_job(window)
    assert finished == [True]
    assert not window.is_modified
    assert window.shown_analysis is not None
    assert not window.field_panel.isHidden()

    # Hot spots and feeding zones of the shown analysis.
    assert window.find_hot_spots_action.isEnabled()
    assert window.find_hot_spots()
    _finish_job(window)
    zones = window.feeding_zone_panel.analysis
    assert zones is not None
    assert len(zones.zones) >= 1
    assert not window.feeding_zone_panel.isHidden()

    # STEP export of the stored solid.
    assert window.export_step_action.isEnabled()
    step_out = tmp_path / "housing-export.step"
    assert window.export_step(step_out)
    _finish_job(window)
    assert step_out.is_file()
    assert step_out.read_bytes().startswith(b"ISO-10303-21;")

    # The report of the project, with the parting plane in it.
    report = tmp_path / "housing-report.html"
    assert window.export_report(report)
    _finish_job(window)
    assert report.is_file()
    page = report.read_text(encoding="utf-8")
    assert "Parting plane" in page
    # The row label is always there; the value shows that the plane reached the project.
    assert "flat, " in page
    assert "from the model origin along the mold top direction" in page

    assert errors_shown == []


# -- steps the window does not offer yet ------------------------------------------------


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "no orientation proposals: the Orientation menu lists only the six axis choices "
        "and Reset view "
        "(packages/mrf-app/src/mrfoundry/app/main_window.py, MainWindow.__init__, "
        "TODO(orientation-proposal))"
    ),
)
def test_orientation_menu_proposes_orientations(
    window: "MainWindow", tmp_path: Path, errors_shown: list[tuple[str, str]]
) -> None:
    _new_project(window, tmp_path)
    _require(errors_shown == [], f"no error dialog during setup: {errors_shown}")
    # Reset view, below the axis choices, is not a proposal either.
    other_actions = {*window.mold_top_actions.values(), window.reset_view_action}
    proposals = [
        action
        for action in window.orientation_menu.actions()
        if action not in other_actions and not action.isSeparator()
    ]
    assert proposals


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "no undercut check: the parting plane panel always says undercuts are not checked "
        "(packages/mrf-app/src/mrfoundry/app/parting_plane_panel.py, PartingPlanePanel.hint_text, "
        "TODO(undercut-check, A))"
    ),
)
def test_parting_plane_is_checked_for_undercuts(
    window: "MainWindow", tmp_path: Path, errors_shown: list[tuple[str, str]]
) -> None:
    _new_project(window, tmp_path)
    _require(window.set_mold_top("+z"), "set_mold_top")
    plane_range = window.parting_plane_range_m()
    _require(plane_range is not None, "parting_plane_range_m")
    assert plane_range is not None  # for mypy; _require has checked it
    _require(window.set_parting_plane(sum(plane_range) / 2), "set_parting_plane")
    _require(errors_shown == [], f"no error dialog during setup: {errors_shown}")
    assert window.parting_plane_panel.hint_text() != _NOT_CHECKED_YET


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "no alloy selection: the menu bar holds File, Analysis, Orientation, Language and "
        "Help, and none has an alloy action "
        "(packages/mrf-app/src/mrfoundry/app/main_window.py, MainWindow.__init__ menu bar)"
    ),
)
def test_window_offers_an_alloy_selection(window: "MainWindow") -> None:
    assert any("alloy" in text for text in _action_texts(window))


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "no riser action: the window only computes feeding routes for riser zones the user "
        "selects (packages/mrf-app/src/mrfoundry/app/main_window.py, MainWindow.__init__ menu bar; "
        "packages/mrf-app/src/mrfoundry/app/feeding_zone_panel.py, FeedingZonePanel.risers_text)"
    ),
)
def test_window_offers_a_riser_action(window: "MainWindow") -> None:
    assert any("riser" in text for text in _action_texts(window))


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "no mass in the model panel: it needs alloy densities "
        "(packages/mrf-app/src/mrfoundry/app/model_panel.py, ModelPanel.info_text, TODO(source))"
    ),
)
def test_model_panel_shows_the_mass(
    window: "MainWindow", tmp_path: Path, errors_shown: list[tuple[str, str]]
) -> None:
    _new_project(window, tmp_path)
    _require(errors_shown == [], f"no error dialog during setup: {errors_shown}")
    assert "Mass" in window.model_panel.info_text()
