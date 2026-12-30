"""The Casting model panel says that the length unit of a project's model was assumed.

``mrf import`` records in the import step that it assumed millimeters for an STL file without
``--unit``. The app always asks for the unit of an STL file. Both read a STEP file that declares no
length unit in millimeters. The models are generated boxes (no CAD files are committed).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import trimesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.app import cli
from mrfoundry.cad import write_step

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_JOB_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001

_ASSUMED = "Length unit: mm, assumed"
_ASSUMED_PL = "Jednostka długości: mm, przyjęta domyślnie"
_GIVEN = "Length unit of the file: mm"
_STEP_ASSUMED = "the model file declares no length unit; millimeters were assumed"
_STEP_REQUESTED = "the model file declares no length unit; the requested unit 'mm' was used"
_GIVEN_PL = "Jednostka długości pliku: mm"


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en", view_3d=False)
    main_window.show()
    yield main_window
    main_window.set_language("en")
    dispose_window(qapp, main_window)


@pytest.fixture
def model(tmp_path: Path) -> Path:
    path = tmp_path / "box.stl"
    trimesh.creation.box(extents=(60.0, 40.0, 15.0)).export(path, file_type="stl")
    return path


@pytest.fixture
def step_model(tmp_path: Path) -> Path:
    """A STEP box without the units of its representation context."""
    path = tmp_path / "block.step"
    write_step(BRepPrimAPI_MakeBox(0.06, 0.04, 0.015).Shape(), path)
    text, count = re.subn(
        r"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT\(\(#\d+\)\)\s*"
        r"GLOBAL_UNIT_ASSIGNED_CONTEXT\s*\(\(#\d+,#\d+,#\d+\)\)",
        "",
        path.read_text(encoding="latin-1"),
    )
    assert count == 1
    path.write_text(text, encoding="latin-1", newline="")
    return path


def _import(model: Path, *options: str) -> Path:
    """Write the project of ``model`` with ``mrf import``, over an existing one."""
    project = model.with_suffix(".mrcast")
    command = ["import", str(model), "-o", str(project), "--force", *options]
    assert cli.main(command) == cli.EXIT_OK
    return project


def _finish_job(qapp: QApplication, window: MainWindow) -> None:
    deadline = time.monotonic() + _JOB_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        qapp.processEvents()
        time.sleep(_POLL_INTERVAL_S)
    qapp.processEvents()


def _open(qapp: QApplication, window: MainWindow, project: Path) -> None:
    assert window.open_project(project)
    _finish_job(qapp, window)


def _unit_line(window: MainWindow) -> str:
    """The line of the shown text after the file name and the format."""
    return window.model_panel.info_label.full_text().splitlines()[2]


def test_an_opened_project_says_that_its_unit_was_assumed(
    qapp: QApplication, window: MainWindow, model: Path
) -> None:
    _open(qapp, window, _import(model))
    assert _unit_line(window) == _ASSUMED
    window.set_language("pl")
    assert _unit_line(window) == _ASSUMED_PL
    window.set_language("en")
    assert _unit_line(window) == _ASSUMED


def test_a_project_with_a_given_unit_is_shown_as_before(
    qapp: QApplication, window: MainWindow, model: Path
) -> None:
    _open(qapp, window, _import(model, "--unit", "mm"))
    assert _unit_line(window) == _GIVEN
    window.set_language("pl")
    assert _unit_line(window) == _GIVEN_PL


def test_the_mark_goes_with_the_project(
    qapp: QApplication, window: MainWindow, model: Path
) -> None:
    """A model opened after the project has the unit that the user chose in the dialog."""
    _open(qapp, window, _import(model))
    assert window.load_model(model, "mm")
    _finish_job(qapp, window)
    assert window.loaded_project is None
    assert _unit_line(window) == _GIVEN


def test_a_save_takes_over_a_unit_confirmed_by_another_import(
    qapp: QApplication, window: MainWindow, model: Path
) -> None:
    """The saved project has the newer import step, and its gating page says ``mm``."""
    project = _import(model)
    _open(qapp, window, project)
    assert _unit_line(window) == _ASSUMED
    _import(model, "--unit", "mm")
    assert window.save_current_project()
    _finish_job(qapp, window)
    assert _unit_line(window) == _GIVEN


def test_a_step_file_without_a_unit_is_assumed_with_and_without_a_project(
    qapp: QApplication, window: MainWindow, step_model: Path, tmp_path: Path
) -> None:
    """The text stays the same when the opened model becomes a project and is opened again."""

    def check() -> None:
        assert _unit_line(window) == _ASSUMED
        assert window.model_panel.warnings_label.toolTip() == plain_tool_tip(_STEP_ASSUMED)

    from mrfoundry.app.side_panel import plain_tool_tip

    assert window.load_model(step_model)
    _finish_job(qapp, window)
    assert window.loaded_project is None
    check()
    project = tmp_path / "made.mrcast"
    assert window.create_project(step_model, None, project)
    _finish_job(qapp, window)
    assert window.loaded_project is not None
    check()
    _open(qapp, window, project)
    check()
    _open(qapp, window, _import(step_model))
    check()


def test_the_tooltip_follows_a_newer_import_of_a_step_file(
    qapp: QApplication, window: MainWindow, step_model: Path
) -> None:
    """The save keeps the read model and takes over the import step with the requested unit."""
    from mrfoundry.app.side_panel import plain_tool_tip

    _open(qapp, window, _import(step_model))
    assert window.model_panel.warnings_label.toolTip() == plain_tool_tip(_STEP_ASSUMED)
    _import(step_model, "--unit", "mm")
    assert window.save_current_project()
    _finish_job(qapp, window)
    assert _unit_line(window) == _GIVEN
    assert window.model_panel.warnings_label.toolTip() == plain_tool_tip(_STEP_REQUESTED)


def test_a_requested_unit_of_a_step_file_is_not_called_assumed(
    qapp: QApplication, window: MainWindow, step_model: Path
) -> None:
    from mrfoundry.app.side_panel import plain_tool_tip

    _open(qapp, window, _import(step_model, "--unit", "mm"))
    assert _unit_line(window) == _GIVEN
    assert window.model_panel.warnings_label.toolTip() == plain_tool_tip(_STEP_REQUESTED)
