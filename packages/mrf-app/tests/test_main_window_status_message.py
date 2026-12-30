"""The status bar does not keep a message that the next change made untrue (needs Qt).

The STL model is generated in ``tmp_path``; no CAD files are committed. The window has no 3D
view: the status bar does not depend on it, except for one sentence about the missing view.
"""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.analysis_resolution import AnalysisResolution

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (100.0, 80.0, 50.0)
_SPACING_MM = 5.0  # a coarse grid keeps the analysis quick
_PROJECT_TEXT = "Project: block."
_SAVED_TEXT = "Project saved: block.mrcast"
_PLANE_REMOVED_TEXT = "The parting plane was removed: place it again for the new mold top."
_FAILED_TEXT = "The analysis failed."


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    """A window with the open project ``block.mrcast``, which has no mold top yet."""
    import trimesh
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en", view_3d=False)
    model = tmp_path / "block.stl"
    trimesh.creation.box(extents=list(_BOX_MM)).export(model, file_type="stl")
    assert main_window.create_project(model, "mm", tmp_path / "block.mrcast")
    _finish_job(main_window)
    yield main_window
    # Deleting a window whose background job still runs aborts the process.
    _finish_job(main_window)
    # The tests leave unsaved changes: answer the modal question on closing with Discard.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        dispose_window(qapp, main_window)


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _save(window: "MainWindow") -> None:
    assert window.save_current_project()
    _finish_job(window)
    assert _message(window) == _SAVED_TEXT


def _message(window: "MainWindow") -> str:
    return window.statusBar().currentMessage()


def test_a_first_mold_top_replaces_the_saved_message(window: "MainWindow") -> None:
    _save(window)
    assert window.set_mold_top("+z")
    assert _message(window) == _PROJECT_TEXT


def test_another_mold_top_without_a_plane_replaces_the_saved_message(
    window: "MainWindow",
) -> None:
    assert window.set_mold_top("+z")
    _save(window)
    assert window.set_mold_top("+x")
    assert _message(window) == _PROJECT_TEXT


def test_placing_the_plane_again_replaces_the_message_about_the_removed_one(
    window: "MainWindow",
) -> None:
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.01)
    assert window.set_mold_top("+x")
    assert _message(window) == _PLANE_REMOVED_TEXT
    window.parting_plane_panel.enabled_check.setChecked(True)
    assert window.parting_plane is not None
    assert _message(window) == _PROJECT_TEXT


def test_a_mold_top_change_after_the_removal_replaces_its_message(window: "MainWindow") -> None:
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.01)
    assert window.set_mold_top("+x")
    assert window.set_mold_top("+y")  # this change removes no plane
    assert _message(window) == _PROJECT_TEXT


@pytest.mark.parametrize("offset_m", [0.02, None], ids=["moved", "removed"])
def test_moving_or_removing_the_plane_replaces_the_saved_message(
    window: "MainWindow", offset_m: float | None
) -> None:
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.01)
    _save(window)
    assert window.set_parting_plane(offset_m)
    assert _message(window) == _PROJECT_TEXT


def test_a_call_that_changes_nothing_keeps_the_message(window: "MainWindow") -> None:
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.01)
    _save(window)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.01)
    assert _message(window) == _SAVED_TEXT


def _fail_an_analysis(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, *, find_zones: bool = False
) -> None:
    """Show an analysis, then let the next one fail; the first one stays shown.

    With ``find_zones`` the feeding zones of the first one are found before the failure and
    zone 1 is chosen as the riser zone.
    """
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import child_jobs

    assert window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    _finish_job(window)
    assert window.shown_analysis is not None
    if find_zones:
        assert window.find_hot_spots()
        _finish_job(window)
        window.feeding_zone_panel.select_zone(1)
        assert window.feeding_zone_panel.selected_zones == (1,)

    def fail(*_args: object, **_kwargs: object) -> None:
        raise ValueError("no analysis")

    monkeypatch.setattr(child_jobs, "run_distance_analysis", fail)
    monkeypatch.setattr(QMessageBox, "exec", lambda _box: 0)
    assert window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    _finish_job(window)
    assert _message(window).startswith(_FAILED_TEXT)
    assert window.shown_analysis is not None


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_found_hot_spots_replace_the_message_about_the_failed_analysis(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    _fail_an_analysis(window, monkeypatch)
    assert window.find_hot_spots()
    _finish_job(window)
    assert window.feeding_zone_panel.analysis is not None
    assert _message(window).startswith("Distance field ready.")


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_failed_hot_spots_keep_the_message_about_the_failed_analysis(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise ValueError("no hot spots")

    _fail_an_analysis(window, monkeypatch)
    monkeypatch.setattr("mrfoundry.app.child_jobs.analyze_hot_spots", fail)
    assert window.find_hot_spots()
    _finish_job(window)
    assert window.feeding_zone_panel.analysis is None
    assert _message(window).startswith(_FAILED_TEXT)


def _start_extra(window: "MainWindow", extra: str) -> None:
    if extra == "convergence":
        assert window.check_hot_spot_convergence()
    else:
        assert window.find_feeding_routes()


def _extra_result(window: "MainWindow", extra: str) -> object:
    panel = window.feeding_zone_panel
    return panel.convergence if extra == "convergence" else panel.routes


_EXTRAS = ["convergence", "routes"]


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("extra", _EXTRAS)
def test_a_finished_zone_check_replaces_the_message_about_the_failed_analysis(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, extra: str
) -> None:
    _fail_an_analysis(window, monkeypatch, find_zones=True)
    _start_extra(window, extra)
    _finish_job(window)
    assert _extra_result(window, extra) is not None
    assert _message(window).startswith("Distance field ready.")


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("extra", _EXTRAS)
def test_a_failed_zone_check_keeps_the_message_about_the_failed_analysis(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, extra: str
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise ValueError("no result")

    _fail_an_analysis(window, monkeypatch, find_zones=True)
    job = (
        "child_jobs.hot_spot_convergence"
        if extra == "convergence"
        else "main_window_zones.run_feeding_routes"
    )
    monkeypatch.setattr(f"mrfoundry.app.{job}", fail)
    _start_extra(window, extra)
    _finish_job(window)
    assert _extra_result(window, extra) is None
    assert _message(window).startswith(_FAILED_TEXT)


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("extra", _EXTRAS)
def test_a_dropped_zone_check_keeps_the_message_about_the_failed_analysis(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, extra: str
) -> None:
    _fail_an_analysis(window, monkeypatch, find_zones=True)
    _start_extra(window, extra)
    window.feeding_zone_panel.set_analysis(None)  # the zones change while the job runs
    _finish_job(window)
    assert _extra_result(window, extra) is None
    assert _message(window).startswith(_FAILED_TEXT)
