"""The workflow steps panel shows the state of the eleven steps of the open project.

The projects are made in ``tmp_path`` with the ``mrf`` command called in-process (import,
set-mold, analyze), then opened in the window; no model files are committed.
"""

import io
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest

from mrfoundry.app.workflow_status import StepState, WorkflowStep
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CastingModelRef,
    LoadedProject,
    Project,
    Provenance,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.workflow_steps_panel import WorkflowStepsPanel

pytestmark = pytest.mark.gui

_REASON_COLUMN = 2
_TAB_PRESSES = 6
_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BLOCK_M = np.array([0.12, 0.08, 0.04])

_MOLD_TOP_NOT_SET = "The parting plane needs the mold top of step 2 first."
_MODEL_NOT_STEP = "The model is not a STEP file, so the project has no solid to export."
_STEP_SOLID_NOT_STORED = "The solid of the STEP model was not stored when the project was made."
_REASONS = {
    WorkflowStep.ALLOY_AND_MOLD: "No alloy is set in the project.",
    WorkflowStep.MESH: (
        "A generated mesh is not saved in the project file, so its state is unknown."
    ),
    WorkflowStep.RISERS: (
        "The list of risers is not saved in the project file, so its state is unknown."
    ),
    WorkflowStep.GATING: (
        "A gating calculation is not saved in the project file, so its state is unknown."
    ),
    WorkflowStep.YIELD: "The yield for the entered gating mass and riser volumes is not saved.",
    WorkflowStep.REPORT: "A report is not saved in the project file, so its state is unknown.",
}
_NAMES = [
    "1. Import",
    "2. Orientation",
    "3. Parting",
    "4. Alloy and mold",
    "5. Mesh",
    "6. Modulus analysis",
    "7. Risers",
    "8. Gating system",
    "9. Yield",
    "10. STEP",
    "11. Report",
]


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make() -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en")
        # As in test_app_projects.py: the Windows CI runners cannot create the VTK OpenGL
        # context, so there the tests check the unshown window.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        for window in windows:
            window.set_language("en")
            dispose_window(qapp, window)


@pytest.fixture
def window(make_window: Callable[[], "MainWindow"]) -> "MainWindow":
    return make_window()


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job (open, save, analysis) has ended."""
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _mrf(*args: str) -> None:
    from mrfoundry.app import cli

    with redirect_stdout(io.StringIO()):
        assert cli.main(list(args)) == cli.EXIT_OK, args


def _block_project(tmp_path: Path) -> Path:
    """A project with an STL block (corner at the origin), made by ``mrf import``."""
    import trimesh

    block = trimesh.creation.box(extents=_BLOCK_M)
    vertices = np.asarray(block.vertices) + _BLOCK_M / 2
    stl = tmp_path / "block.stl"
    trimesh.Trimesh(vertices, block.faces, process=False).export(stl, file_type="stl")
    path = tmp_path / "block.mrcast"
    _mrf("import", str(stl), "--unit", "m", "-o", str(path))
    return path


def _open(window: "MainWindow", project: Path) -> "WorkflowStepsPanel":
    assert window.open_project(project)
    _finish_job(window)
    assert window.project_path == project
    return window.workflow_steps_panel


def _states(panel: "WorkflowStepsPanel") -> dict[WorkflowStep, StepState]:
    return {status.step: status.state for status in panel.statuses}


def _done(panel: "WorkflowStepsPanel") -> set[int]:
    return {int(step) for step, state in _states(panel).items() if state is StepState.DONE}


def test_stored_model_orientation_and_analysis_are_done(
    window: "MainWindow", tmp_path: Path
) -> None:
    project = _block_project(tmp_path)
    _mrf("set-mold", str(project), "--top", "+z", "--parting-height", "20")
    _mrf("analyze", str(project))

    panel = _open(window, project)

    assert panel.isVisibleTo(window)
    assert panel.windowTitle() == "Workflow steps"
    assert _done(panel) == {1, 2, 3, 6}
    assert [panel.row_texts(step)[0] for step in WorkflowStep] == _NAMES
    for step in (1, 2, 3, 6):
        assert panel.row_texts(WorkflowStep(step))[1:] == ["Done", ""]
    assert panel.row_texts(WorkflowStep.ALLOY_AND_MOLD)[1:] == [
        "Not set",
        _REASONS[WorkflowStep.ALLOY_AND_MOLD],
    ]
    assert panel.row_texts(WorkflowStep.RISERS)[1:] == [
        "Not tracked",
        _REASONS[WorkflowStep.RISERS],
    ]
    # An STL project holds no STEP solid, and never will.
    assert panel.row_texts(WorkflowStep.STEP_EXPORT)[1:] == ["Not set", _MODEL_NOT_STEP]
    for step in (
        WorkflowStep.MESH,
        WorkflowStep.GATING,
        WorkflowStep.YIELD,
        WorkflowStep.REPORT,
    ):
        assert panel.row_texts(step)[1:] == ["Not tracked", _REASONS[step]]
    item = panel.steps_list.topLevelItem(int(WorkflowStep.RISERS) - 1)
    assert item is not None
    assert item.toolTip(0) == _REASONS[WorkflowStep.RISERS]


def test_panel_follows_changes_without_reopening(window: "MainWindow", tmp_path: Path) -> None:
    project = _block_project(tmp_path)
    panel = _open(window, project)
    assert _done(panel) == {1}
    assert panel.row_texts(WorkflowStep.PARTING)[1:] == ["Not set", _MOLD_TOP_NOT_SET]

    window.mold_top_actions["+z"].trigger()
    assert window.is_modified
    assert _done(panel) == {1, 2}
    assert panel.row_texts(WorkflowStep.ORIENTATION)[1] == "Done"
    # With a mold top, the parting plane can be set: no reason any more.
    assert panel.row_texts(WorkflowStep.PARTING)[1:] == ["Not set", ""]

    assert window.set_parting_plane(0.02)
    assert _done(panel) == {1, 2, 3}
    assert panel.row_texts(WorkflowStep.PARTING)[1] == "Done"

    assert window.set_parting_plane(None)  # removing the plane is a change too
    assert _done(panel) == {1, 2}
    assert panel.row_texts(WorkflowStep.PARTING)[1] == "Not set"

    # An analysis stored by the command while the window is open shows after File > Save,
    # which merges it into the open project.
    _mrf("analyze", str(project))
    assert _done(panel) == {1, 2}
    window.save_project_action.trigger()
    _finish_job(window)
    assert not window.is_modified
    assert _done(panel) == {1, 2, 6}
    assert panel.row_texts(WorkflowStep.MODULUS_ANALYSIS)[1] == "Done"


def test_analysis_in_the_window_makes_step_6_done(window: "MainWindow", tmp_path: Path) -> None:
    panel = _open(window, _block_project(tmp_path))
    assert _done(panel) == {1}

    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    _finish_job(window)
    assert finished == [True]
    assert _done(panel) == {1, 6}
    assert panel.row_texts(WorkflowStep.MODULUS_ANALYSIS)[1] == "Done"


def test_new_project_and_another_project_replace_the_steps(
    window: "MainWindow", tmp_path: Path
) -> None:
    full = _block_project(tmp_path)
    _mrf("set-mold", str(full), "--top", "+z")
    bare_dir = tmp_path / "bare"
    bare_dir.mkdir()
    bare = _block_project(bare_dir)

    panel = _open(window, full)
    assert _done(panel) == {1, 2}
    _open(window, bare)
    assert _done(panel) == {1}

    created = tmp_path / "created.mrcast"
    assert window.create_project(bare_dir / "block.stl", "m", created)
    _finish_job(window)
    assert window.project_path == created
    assert _done(panel) == {1}
    assert panel.isVisibleTo(window)


def test_hidden_without_a_project(window: "MainWindow", tmp_path: Path) -> None:
    panel = window.workflow_steps_panel
    assert not panel.isVisibleTo(window)
    assert _done(panel) == set()

    project = _block_project(tmp_path)
    _open(window, project)
    assert panel.isVisibleTo(window)

    assert window.load_model(tmp_path / "block.stl", "m")  # a model without a project
    _finish_job(window)
    assert window.loaded_project is None
    assert not panel.isVisibleTo(window)
    assert _done(panel) == set()


def test_polish_texts_after_switching(window: "MainWindow", tmp_path: Path) -> None:
    project = _block_project(tmp_path)
    _mrf("set-mold", str(project), "--top", "+z")
    panel = _open(window, project)

    window.set_language("pl")

    assert panel.windowTitle() == "Kroki pracy"
    assert panel.row_texts(WorkflowStep.ORIENTATION) == ["2. Orientacja", "Zrobione", ""]
    assert panel.row_texts(WorkflowStep.ALLOY_AND_MOLD) == [
        "4. Stop i forma",
        "Nie ustawiono",
        "W projekcie nie ustawiono stopu.",
    ]
    assert panel.row_texts(WorkflowStep.MESH) == [
        "5. Siatka",
        "Nieśledzone",
        "Wygenerowana siatka nie jest zapisywana w pliku projektu, więc jej stan jest nieznany.",
    ]
    assert panel.row_texts(WorkflowStep.GATING) == [
        "8. Układ wlewowy",
        "Nieśledzone",
        "Obliczenie układu wlewowego nie jest zapisywane w projekcie, więc stan jest nieznany.",
    ]
    assert panel.row_texts(WorkflowStep.YIELD) == [
        "9. Uzysk",
        "Nieśledzone",
        "Uzysk dla podanej masy układu wlewowego i objętości nadlewów nie jest zapisywany.",
    ]

    window.set_language("en")
    assert panel.row_texts(WorkflowStep.ORIENTATION) == ["2. Orientation", "Done", ""]


def test_the_steps_list_is_in_the_tab_chain_and_the_arrow_keys_move_between_steps(
    window: "MainWindow", qapp: "QApplication"
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    steps = window.workflow_steps_panel.steps_list
    policy = steps.focusPolicy()
    assert policy & Qt.FocusPolicy.TabFocus == Qt.FocusPolicy.TabFocus

    first = steps.topLevelItem(0)
    second = steps.topLevelItem(1)
    assert first is not None
    assert second is not None
    steps.setCurrentItem(first)
    window.workflow_steps_panel.show()  # a hidden list cannot take the focus from the 3D view
    steps.setFocus()
    QTest.keyClick(steps, Qt.Key.Key_Down)
    qapp.processEvents()
    assert steps.currentItem() is second
    QTest.keyClick(steps, Qt.Key.Key_Up)
    assert steps.currentItem() is first
    # Moving between steps selects nothing.
    assert steps.selectedItems() == []


def test_the_tab_key_reaches_the_steps_list(qapp: "QApplication") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit, QMainWindow

    from mrfoundry.app.workflow_steps_panel import WorkflowStepsPanel

    host = QMainWindow()
    try:
        field = QLineEdit(host)
        host.setCentralWidget(field)
        panel = WorkflowStepsPanel(host)
        host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, panel)
        host.show()
        field.setFocus()
        qapp.processEvents()
        # Not qapp.focusWidget(), which also needs the window to be active: not guaranteed on
        # Windows CI. Tab moves the focus inside the window either way.
        assert host.focusWidget() is field
        reached = []
        for _press in range(_TAB_PRESSES):
            widget = host.focusWidget()
            assert widget is not None
            QTest.keyClick(widget, Qt.Key.Key_Tab)
            qapp.processEvents()
            reached.append(host.focusWidget())
        assert panel.steps_list in reached
    finally:
        host.close()
        host.deleteLater()


def test_the_steps_list_is_named_after_the_panel_in_both_languages(
    window: "MainWindow", qapp: "QApplication"
) -> None:
    panel = window.workflow_steps_panel
    assert panel.steps_list.accessibleName() == "Workflow steps"
    assert panel.steps_list.accessibleName() == panel.windowTitle()

    window.set_language("pl")
    qapp.processEvents()
    assert panel.steps_list.accessibleName() == "Kroki pracy"
    assert panel.steps_list.accessibleName() == panel.windowTitle()

    window.set_language("en")
    assert panel.steps_list.accessibleName() == "Workflow steps"


def _step_model_without_solid() -> LoadedProject:
    """A project made from a STEP model whose solid was not stored under ``cad/``."""
    model = CastingModelRef(path="input/part.step", original_units="mm", scale_to_m=1.0e-3)
    now = datetime(2026, 12, 11, tzinfo=UTC)
    project = Project(name="p", casting_model=model, created_at=now, modified_at=now)
    return LoadedProject(project=project, provenance=Provenance())


def test_a_step_model_without_a_solid_shows_why_step_10_is_not_set(
    window: "MainWindow",
) -> None:
    panel = window.workflow_steps_panel
    panel.set_project(_step_model_without_solid())

    assert panel.row_texts(WorkflowStep.STEP_EXPORT)[1:] == ["Not set", _STEP_SOLID_NOT_STORED]
    assert panel.row_texts(WorkflowStep.PARTING)[1:] == ["Not set", _MOLD_TOP_NOT_SET]
    item = panel.steps_list.topLevelItem(int(WorkflowStep.STEP_EXPORT) - 1)
    assert item is not None
    assert item.toolTip(_REASON_COLUMN) == _STEP_SOLID_NOT_STORED


def test_polish_texts_of_the_step_3_and_step_10_reasons(
    window: "MainWindow", tmp_path: Path
) -> None:
    panel = _open(window, _block_project(tmp_path))
    window.set_language("pl")

    assert panel.row_texts(WorkflowStep.PARTING) == [
        "3. Podział formy",
        "Nie ustawiono",
        "Płaszczyzna podziału wymaga najpierw góry formy z kroku 2.",
    ]
    assert panel.row_texts(WorkflowStep.STEP_EXPORT)[1:] == [
        "Nie ustawiono",
        "Model nie jest plikiem STEP, więc projekt nie ma bryły do eksportu.",
    ]

    panel.set_project(_step_model_without_solid())
    assert panel.row_texts(WorkflowStep.STEP_EXPORT)[1:] == [
        "Nie ustawiono",
        "Bryła modelu STEP nie została zapisana przy tworzeniu projektu.",
    ]


def test_a_stale_analysis_shows_why_step_6_is_not_set(window: "MainWindow") -> None:
    now = datetime(2026, 12, 22, tzinfo=UTC)
    analysis = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="1",
        created_at=now,
        input_model=AnalysisInputRef(
            path="input/old.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1.0e-3
        ),
        grid={},
        spacing_m=(0.001, 0.001, 0.001),
        max_distance_m=0.005,
        min_voxels_across_wall=4.0,
    )
    model = CastingModelRef(path="input/new.stl", original_units="mm", scale_to_m=1.0e-3)
    project = Project(
        name="p", casting_model=model, created_at=now, modified_at=now, analyses=[analysis]
    )
    panel = window.workflow_steps_panel
    panel.set_project(LoadedProject(project=project, provenance=Provenance()))

    assert panel.row_texts(WorkflowStep.MODULUS_ANALYSIS)[1:] == [
        "Not set",
        "No stored analysis fits the current model and modulus method; run the analysis again.",
    ]
    window.set_language("pl")
    assert panel.row_texts(WorkflowStep.MODULUS_ANALYSIS)[1:] == [
        "Nie ustawiono",
        "Żadna zapisana analiza nie pasuje do obecnego modelu i metody modułu; "
        "uruchom analizę ponownie.",
    ]
