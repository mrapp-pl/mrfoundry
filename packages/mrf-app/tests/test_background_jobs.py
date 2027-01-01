"""Model import, project open, project save and report export run as background jobs.

Each job's slow step is replaced by a fake that blocks until the GUI thread releases it, as
``test_field_preview.py`` does for the analysis: while it blocks, a ``QTimer`` must keep
ticking (the event loop runs), the conflicting actions must be disabled, and no second job
may start. A failing job shows the same warning dialog as before the operations moved to
the background. The models are generated in ``tmp_path``; no CAD files are committed.
"""

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BLOCK_TIMEOUT_S = 30.0
_TIMER_INTERVAL_MS = 1
_MIN_TICKS = 3
"""Timer ticks that must pass while a job blocks (a test limit, not a physical value)."""
# describe_error of an OSError in the English UI.
_OS_ERROR_TEXT = "A file operation failed (disk, permissions, or the file is in use)."


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    # Without the 3D view, so the window can be shown on every CI runner; the jobs are the
    # same with the view.
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    created.show()
    qapp.processEvents()
    yield created
    created.set_language("en")
    dispose_window(qapp, created)


def _wait_until(condition: Callable[[], bool]) -> bool:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not condition():
        if time.monotonic() > deadline:
            return False
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)
    return True


def _stl_file(path: Path) -> Path:
    import trimesh

    trimesh.creation.box(extents=[100.0, 80.0, 50.0]).export(path, file_type="stl")
    return path


def _new_project(window: "MainWindow", tmp_path: Path) -> Path:
    project = tmp_path / "block.mrcast"
    assert window.create_project(_stl_file(tmp_path / "block.stl"), "mm", project)
    assert _wait_until(lambda: not window.is_busy), "the project was not created"
    assert window.project_path == project
    return project


@dataclass(frozen=True)
class _Operation:
    """A window operation that runs as a background job, and how the tests drive it."""

    kind: str
    """The job's kind, as :attr:`MainWindow.job_finished` reports it."""
    slow_step: str
    """The function of ``mrfoundry.app.background_jobs`` that the fakes replace."""
    status: str
    """The status bar message while the job runs."""
    error_title: str
    """The title of the warning dialog when the job fails."""
    error_text: str
    """The start of the dialog's text when the job fails (``{name}``: the file name)."""
    needs_project: bool
    start: Callable[["MainWindow", Path], bool]
    """Start the operation (with the project, if any, at ``tmp_path / "block.mrcast"``)."""
    error_file: str
    """The file name the error dialog names."""


def _start_import(window: "MainWindow", tmp_path: Path) -> bool:
    return window.load_model(_stl_file(tmp_path / "part.stl"), "mm")


def _start_create(window: "MainWindow", tmp_path: Path) -> bool:
    return window.create_project(_stl_file(tmp_path / "part.stl"), "mm", tmp_path / "new")


def _start_open(window: "MainWindow", tmp_path: Path) -> bool:
    return window.open_project(tmp_path / "block.mrcast")


def _start_save(window: "MainWindow", _tmp_path: Path) -> bool:
    window.save_project_action.trigger()
    return window.is_busy


def _start_export(window: "MainWindow", tmp_path: Path) -> bool:
    return window.export_report(tmp_path / "report.html")


_OPERATIONS = {
    "import": _Operation(
        kind="import",
        slow_step="import_casting_model",
        status="Opening the casting model...",
        error_title="Cannot open model",
        error_text="The file {name} could not be opened as a casting model:\n",
        needs_project=False,
        start=_start_import,
        error_file="part.stl",
    ),
    "create": _Operation(
        kind="create_project",
        slow_step="import_casting_model",
        status="Creating the project...",
        error_title="Cannot open model",
        error_text="The file {name} could not be opened as a casting model:\n",
        needs_project=False,
        start=_start_create,
        error_file="part.stl",
    ),
    "open": _Operation(
        kind="open_project",
        slow_step="import_casting_model_from_project",
        status="Opening the project...",
        error_title="Cannot open project",
        error_text="The project {name} could not be opened:\n",
        needs_project=True,
        start=_start_open,
        error_file="block.mrcast",
    ),
    "save": _Operation(
        kind="save_project",
        slow_step="write_project",
        status="Saving the project...",
        error_title="Cannot save project",
        error_text="The project {name} could not be saved:\n",
        needs_project=True,
        start=_start_save,
        error_file="block.mrcast",
    ),
    "export": _Operation(
        kind="export_report",
        slow_step="write_report_bytes",
        status="Exporting the report...",
        error_title="Cannot export report",
        error_text="The report {name} could not be written:\n",
        needs_project=True,
        start=_start_export,
        error_file="report.html",
    ),
}


def _conflicting_actions_enabled(window: "MainWindow") -> list[bool]:
    return [
        action.isEnabled()
        for action in (
            window.new_project_action,
            window.open_project_action,
            window.save_project_action,
            window.export_report_action,
            window.open_model_action,
            window.analyze_action,
            window.quit_action,
        )
    ]


@pytest.mark.parametrize("name", list(_OPERATIONS))
def test_the_event_loop_runs_while_the_job_blocks(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from PySide6.QtCore import QTimer

    from mrfoundry.app import background_jobs

    operation = _OPERATIONS[name]
    if operation.needs_project:
        _new_project(window, tmp_path)
    real_step = getattr(background_jobs, operation.slow_step)
    released_by_gui = threading.Event()
    job_started = threading.Event()

    def blocking_step(*args: object, **kwargs: object) -> object:
        job_started.set()
        # Only the GUI thread's event loop can release this; a blocked GUI would time out.
        assert released_by_gui.wait(_BLOCK_TIMEOUT_S)
        return real_step(*args, **kwargs)

    monkeypatch.setattr(background_jobs, operation.slow_step, blocking_step)
    finished: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, ok: finished.append((kind, ok)))
    ticks: list[int] = []
    timer = QTimer()
    timer.setInterval(_TIMER_INTERVAL_MS)
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start()
    try:
        assert operation.start(window, tmp_path)
        assert window.is_busy
        assert not any(_conflicting_actions_enabled(window))
        assert not window.project_panel.analyses_list.isEnabled()
        assert not window.progress_bar.isHidden()
        # The job's message, followed by its elapsed time (see test_job_elapsed_time.py).
        message = window.statusBar().currentMessage()
        assert message.startswith(f"{operation.status} Elapsed time: "), message
        assert not window.start_analysis(), "a second job must not start"
        assert not window.load_model(tmp_path / "other.stl", "mm")
        assert _wait_until(job_started.is_set)
        ticks.clear()
        assert _wait_until(lambda: len(ticks) >= _MIN_TICKS), "the event loop stalled"
        assert window.is_busy
        assert not finished
        released_by_gui.set()
        assert _wait_until(lambda: not window.is_busy)
    finally:
        released_by_gui.set()
        timer.stop()
    assert finished == [(operation.kind, True)]
    # Everything is enabled again; Save and Export need a project (not after Open model).
    has_project = window.loaded_project is not None
    assert has_project == (name != "import")
    assert _conflicting_actions_enabled(window) == [
        True,
        True,
        has_project,
        has_project,
        True,
        True,
        True,
    ]
    assert window.project_panel.analyses_list.isEnabled()
    assert window.progress_bar.isHidden()
    message = window.statusBar().currentMessage()
    assert not message.startswith(operation.status), message
    assert "Elapsed time" not in message, message


@pytest.mark.parametrize("name", list(_OPERATIONS))
def test_a_failing_job_shows_the_warning_and_enables_the_actions(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import background_jobs

    operation = _OPERATIONS[name]
    if operation.needs_project:
        _new_project(window, tmp_path)
    before = _conflicting_actions_enabled(window)
    reason = "the disk is full"

    def failing_step(*_args: object, **_kwargs: object) -> object:
        raise OSError(reason)

    monkeypatch.setattr(background_jobs, operation.slow_step, failing_step)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    finished: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, ok: finished.append((kind, ok)))

    assert operation.start(window, tmp_path)
    assert _wait_until(lambda: not window.is_busy)

    assert finished == [(operation.kind, False)]
    # The dialog shows the translated text of the exception, not its English message.
    expected = operation.error_text.format(name=operation.error_file) + _OS_ERROR_TEXT
    assert shown == [(operation.error_title, expected)]
    assert reason not in shown[0][1]
    assert _conflicting_actions_enabled(window) == before
    assert window.progress_bar.isHidden()


def test_a_project_that_cannot_be_written_shows_the_project_warning(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import background_jobs

    def failing_write(*_args: object, **_kwargs: object) -> None:
        raise OSError("the disk is full")

    monkeypatch.setattr(background_jobs, "create_project_from_import", failing_write)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )

    assert _start_create(window, tmp_path)
    assert _wait_until(lambda: not window.is_busy)

    assert shown == [
        ("Cannot save project", "The project new.mrcast could not be saved:\n" + _OS_ERROR_TEXT)
    ]
    assert window.project_path is None


def test_closing_is_refused_while_a_save_runs(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import background_jobs
    from mrfoundry.project import load_project
    from mrfoundry.project import save_project as real_write

    project = _new_project(window, tmp_path)
    project.unlink()
    released = threading.Event()

    def slow_write(*args: object, **kwargs: object) -> None:
        assert released.wait(_BLOCK_TIMEOUT_S)
        real_write(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(background_jobs, "write_project", slow_write)
    try:
        window.save_project_action.trigger()
        assert window.is_busy
        assert not window.close()
        assert window.isVisible()
        assert window.statusBar().currentMessage() == window.close_refused_text()
    finally:
        released.set()
    assert _wait_until(lambda: not window.is_busy)
    assert load_project(project).project.casting_model is not None
    assert window.close()


def test_closing_during_a_failing_save_keeps_the_window_and_the_changes(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import background_jobs

    _new_project(window, tmp_path)
    window._set_modified(True)
    released = threading.Event()

    def slow_failing_write(*_args: object, **_kwargs: object) -> None:
        assert released.wait(_BLOCK_TIMEOUT_S)
        raise PermissionError("the file is locked")

    monkeypatch.setattr(background_jobs, "write_project", slow_failing_write)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Save)
    try:
        # X, answer "Save": the save starts and the window waits for it.
        assert not window.close()
        assert window.is_busy
        # X again while the save is still running: refused.
        assert not window.close()
        assert window.statusBar().currentMessage() == window.close_refused_text()
    finally:
        released.set()
    assert _wait_until(lambda: not window.is_busy)

    assert len(shown) == 1
    assert "Access to the file was denied." in shown[0][1]
    assert window.isVisible()
    assert window.is_modified
    # Leave the window the way the fixture's teardown expects (it would ask again).
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
    assert window.close()


def test_a_save_that_failed_quickly_still_keeps_the_window_open(
    qapp: "QApplication",
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import background_jobs

    _new_project(window, tmp_path)
    window._set_modified(True)

    def failing_write(*_args: object, **_kwargs: object) -> None:
        raise OSError("the disk is full")

    monkeypatch.setattr(background_jobs, "write_project", failing_write)
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.windowTitle()))
    finished: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, ok: finished.append((kind, ok)))

    window.save_project_action.trigger()
    worker = window._worker
    assert worker is not None
    assert worker.wait(int(_WAIT_TIMEOUT_S * 1000))
    # The thread has ended but its error is still queued for the GUI thread: the window
    # refuses to close, so the error dialog is shown and the changes are not lost.
    assert not window.close()
    assert _wait_until(lambda: not window.is_busy)

    assert len(shown) == 1
    assert finished == [("save_project", False)]
    assert window.isVisible()
    assert window.is_modified
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
    assert window.close()


def test_closing_is_refused_while_another_job_runs(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import background_jobs
    from mrfoundry.workflow import import_casting_model as real_import

    released = threading.Event()

    def blocking_import(*args: object, **kwargs: object) -> object:
        assert released.wait(_BLOCK_TIMEOUT_S)
        return real_import(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(background_jobs, "import_casting_model", blocking_import)
    try:
        assert _start_import(window, tmp_path)
        assert not window.quit_action.isEnabled()
        # The window's close button: refused at once, with a message; the GUI is not blocked.
        assert not window.close()
        assert window.isVisible()
        assert window.statusBar().currentMessage() == window.close_refused_text()
        assert window.is_busy
    finally:
        released.set()
    assert _wait_until(lambda: not window.is_busy)
    assert window.import_result is not None
    assert window.close()


@pytest.mark.parametrize("kind", ["import", "analysis"])
@pytest.mark.usefixtures("child_jobs_in_thread")
def test_actions_stay_disabled_while_the_error_dialog_is_open(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import background_jobs, child_jobs

    def failing_step(*_args: object, **_kwargs: object) -> object:
        raise ValueError("cannot do it")

    if kind == "import":
        monkeypatch.setattr(background_jobs, "import_casting_model", failing_step)
    else:
        monkeypatch.setattr(child_jobs, "analyze_casting_model", failing_step)
    finished: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda job, ok: finished.append((job, ok)))
    analyses: list[bool] = []
    window.analysis_finished.connect(analyses.append)
    during: list[tuple[bool, bool, list[tuple[str, bool]], list[bool]]] = []

    def modal_warning(_box: object) -> None:
        # As a real modal dialog does: run a nested event loop while it is open, here until
        # the job's thread has ended and its "finished" signal had time to arrive.
        worker = window._worker
        assert worker is not None
        loop = QEventLoop()
        spins: list[int] = []

        def tick() -> None:
            if worker.isFinished():
                spins.append(1)
                if len(spins) > _MIN_TICKS * 10:
                    loop.quit()

        timer = QTimer()
        timer.setInterval(_TIMER_INTERVAL_MS)
        timer.timeout.connect(tick)
        timer.start()
        loop.exec()
        timer.stop()
        enabled = window.open_model_action.isEnabled()
        during.append((window.is_busy, enabled, list(finished), list(analyses)))

    monkeypatch.setattr(QMessageBox, "exec", modal_warning)

    if kind == "import":
        assert _start_import(window, tmp_path)
    else:
        assert window.start_analysis()
    assert _wait_until(lambda: not window.is_busy)

    # While the dialog was open the job counted as running; it ended when the dialog closed.
    assert during == [(True, False, [], [])]
    job = "import" if kind == "import" else "analysis"
    assert finished == [(job, False)]
    assert analyses == ([False] if kind == "analysis" else [])
    assert window.open_model_action.isEnabled()
