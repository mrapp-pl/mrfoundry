"""Workspace-wide pytest configuration.

Tests that need Qt are skipped when the machine cannot run them. There are three skip paths:

- Tests marked ``gui`` are skipped at collection when no usable Qt platform is available:
  PySide6 is not installed, or a Linux machine has none of ``DISPLAY``, ``WAYLAND_DISPLAY``
  and ``QT_QPA_PLATFORM`` set to a non-empty value (set ``QT_QPA_PLATFORM=offscreen`` to
  run them headless). The reason comes from ``_gui_skip_reason``.
- The ``qapp`` fixture skips any test that requests it in the same case, with the same
  reason, whether or not the test is marked ``gui``.
- The ``pdf_fonts`` fixture skips a test that renders a PDF when the Qt platform has no
  fonts (``QT_QPA_PLATFORM=offscreen`` on Windows); it requests ``qapp``, so it also skips
  without a usable Qt platform.

It also holds the fixtures shared by the test packages, such as ``qapp``, ``pdf_fonts`` and
``dispose_window``.
"""

import gc
import importlib.util
import logging
import os
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, cast

import pytest

if TYPE_CHECKING:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication, QWidget


def _gui_skip_reason() -> str | None:
    """Return why GUI tests cannot run here, or ``None`` when they can."""
    if importlib.util.find_spec("PySide6") is None:
        return "PySide6 is not installed"
    if sys.platform.startswith("linux") and not any(
        os.environ.get(name) for name in ("QT_QPA_PLATFORM", "DISPLAY", "WAYLAND_DISPLAY")
    ):
        return "no display: set QT_QPA_PLATFORM=offscreen or DISPLAY to run GUI tests"
    return None


def _qt_application() -> "QCoreApplication | None":
    """Return the process-wide Qt application, creating it on first use.

    Qt allows one application object per process and ``QApplication`` cannot replace an
    existing ``QCoreApplication``, so every test goes through here instead of creating its own.
    Without a usable Qt platform a plain ``QCoreApplication`` is enough (the GUI tests are
    skipped); with PySide6 missing there is none.
    """
    if importlib.util.find_spec("PySide6") is None:
        return None
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication.instance()
    if app is None:
        if _gui_skip_reason() is None:
            from PySide6.QtWidgets import QApplication

            app = QApplication([])
        else:
            app = QCoreApplication([])
    return app


def _in_app_package(path: Path, rootpath: Path) -> bool:
    """Whether a test file lives in ``packages/mrf-app`` (by its workspace-relative path)."""
    try:
        return path.relative_to(rootpath).parts[:2] == ("packages", "mrf-app")
    except ValueError:
        return False


@pytest.fixture(scope="session")
def qapp() -> "QApplication":
    """The session-wide ``QApplication`` shared by all Qt tests.

    Without a usable Qt platform the test is skipped with the reason of
    :func:`_gui_skip_reason`, like a test marked ``gui``, so a test that needs a
    ``QApplication`` but lacks the marker is skipped instead of erroring at setup.
    """
    reason = _gui_skip_reason()
    if reason is not None:
        pytest.skip(reason)
    from PySide6.QtWidgets import QApplication

    app = _qt_application()
    assert isinstance(app, QApplication)
    return app


@pytest.fixture(scope="session", autouse=True)
def _qt_application_first(request: pytest.FixtureRequest) -> None:
    """Create the Qt application before any test of the app package runs.

    The first application object decides its type for the whole process; creating it here,
    once, makes the result independent of the order and the selection of the test files (a
    test that needed a ``QCoreApplication`` used to make a later ``qapp`` fail).
    """
    if any(_in_app_package(item.path, request.config.rootpath) for item in request.session.items):
        _qt_application()


@pytest.fixture(autouse=True)
def _no_unexpected_modal_dialog(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail, instead of hang, when a test opens a modal dialog nobody answers.

    The ``QMessageBox`` static methods, the ``QFileDialog`` getters (``getOpenFileName``,
    ``getOpenFileNames``, ``getSaveFileName``, ``getExistingDirectory`` and their ``*Url``
    variants), the ``QInputDialog`` getters (``getText``, ``getMultiLineText``, ``getInt``,
    ``getDouble``, ``getItem``), ``QMessageBox.exec`` and ``QDialog.exec`` raise an
    ``AssertionError`` naming the call. Other modal APIs (``QColorDialog``/``QFontDialog``
    getters, ``QDialog.open``) are not guarded. A test that expects a dialog patches the
    method itself (``monkeypatch.setattr``): its patch is applied after this autouse
    fixture and replaces the guard, and it is undone before the guard is.
    """
    if "gui" not in request.keywords and not _in_app_package(request.path, request.config.rootpath):
        yield
        return
    from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

    def refuse_static(owner: type, kind: str) -> Callable[..., NoReturn]:
        def refuse(*args: object, **kwargs: object) -> NoReturn:
            shown = [arg for arg in (*args, *kwargs.values()) if isinstance(arg, str)]
            raise AssertionError(f"unexpected modal dialog: {owner.__name__}.{kind} {shown}")

        return refuse

    def refuse_exec(self: QDialog, *_args: object) -> NoReturn:
        raise AssertionError(
            f"unexpected modal dialog: {type(self).__name__} {self.windowTitle()!r}"
        )

    guarded: dict[type, tuple[str, ...]] = {
        QMessageBox: ("warning", "critical", "information", "question", "about", "aboutQt"),
        QFileDialog: (
            "getOpenFileName",
            "getOpenFileNames",
            "getSaveFileName",
            "getExistingDirectory",
            "getOpenFileUrl",
            "getOpenFileUrls",
            "getSaveFileUrl",
            "getExistingDirectoryUrl",
        ),
        QInputDialog: ("getText", "getMultiLineText", "getInt", "getDouble", "getItem"),
    }
    with pytest.MonkeyPatch.context() as guard:
        for owner, kinds in guarded.items():
            for kind in kinds:
                guard.setattr(owner, kind, staticmethod(refuse_static(owner, kind)))
        guard.setattr(QDialog, "exec", refuse_exec)
        guard.setattr(QMessageBox, "exec", refuse_exec)
        yield


def _fail_on_held_modifier() -> None:
    """Fail when Qt takes a keyboard modifier as held, and release it first.

    Qt keeps the modifiers of the last key or mouse event of ``QTest``. After
    ``QTest.keyClick`` with Ctrl+Shift, ``QApplication.keyboardModifiers()`` stays at Shift, and
    the later tests of the process then select table rows as if a user held Shift. The release
    comes before the failure, so only the test that left the modifier fails.

    Nothing happens without a ``QApplication``: a machine without a usable Qt platform has a
    plain ``QCoreApplication`` or none, and may not be able to import ``QtWidgets`` at all.
    """
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget

    if not isinstance(QApplication.instance(), QApplication):
        return
    held = QApplication.keyboardModifiers()
    if held == Qt.KeyboardModifier.NoModifier:
        return
    # A key event without modifiers resets the state; the widget only has to receive it.
    QTest.keyRelease(QWidget(), Qt.Key.Key_Shift)
    pytest.fail(
        f"the test left a keyboard modifier held: {held.name}. Send "
        "QTest.keyRelease(widget, Qt.Key.Key_Shift) after the event that uses the modifier."
    )


@pytest.fixture(autouse=True)
def _no_held_modifier() -> Iterator[None]:
    """Fail the test that leaves a keyboard modifier held (an error at its teardown)."""
    yield
    _fail_on_held_modifier()


@pytest.fixture
def pdf_fonts(qapp: "QApplication") -> None:
    """Skip a test that renders a PDF when this Qt platform has no fonts.

    The PDF report refuses to render without fonts (``PdfFontsMissingError``). Qt's
    ``offscreen`` platform on Windows has none, so those runs skip with this reason; the
    native CI (Windows without ``QT_QPA_PLATFORM``, and Linux with its installed fonts) runs
    the tests. Use it with ``@pytest.mark.usefixtures("pdf_fonts")``.
    """
    from PySide6.QtGui import QFontDatabase

    if not QFontDatabase.families():
        pytest.skip(
            "no fonts on this Qt platform: the PDF report needs fonts "
            "(QT_QPA_PLATFORM=offscreen on Windows has none); runs on native CI"
        )


_DISPOSE_JOB_WAIT_S = 30.0
"""How long ``dispose_window`` waits for a window's background job (a test limit)."""
_DISPOSE_POLL_INTERVAL_S = 0.001
"""Pause between the event-loop passes while ``dispose_window`` waits (a test limit)."""


def _running_job(window: "QWidget") -> str | None:
    """Return the kind of the background job ``window`` runs, or ``None`` when it runs none.

    Only a ``MainWindow`` runs jobs (``is_busy``); any other widget runs none.
    """
    if not getattr(window, "is_busy", False):
        return None
    kind = getattr(window, "_worker_kind", None)
    return str(kind) if kind is not None else "unknown"


def _wait_for_job(qapp: "QApplication", window: "QWidget") -> str | None:
    """Run the event loop until ``window``'s job has finished or the wait limit has passed.

    Return the kind of the job that still runs after the limit, or ``None``. The job's end
    reaches the window as a queued signal, so the events must be processed while waiting.
    """
    deadline = time.monotonic() + _DISPOSE_JOB_WAIT_S
    while (job := _running_job(window)) is not None:
        if time.monotonic() > deadline:
            return job
        qapp.processEvents()
        time.sleep(_DISPOSE_POLL_INTERVAL_S)
    return None


def _dispose_window(qapp: "QApplication", window: "QWidget") -> None:
    """Close ``window``, delete it, and run the pending events and the deferred delete.

    A window whose background job still runs is not deleted: the job's thread would keep
    running with its signals connected to the deleted window. The job is waited for (at most
    ``_DISPOSE_JOB_WAIT_S``), and so is a job that closing the window starts; if it still runs
    then, the test fails with a message naming the job and the window is left alive.
    """
    from PySide6.QtCore import QEvent
    from shiboken6 import isValid

    if not isValid(window):
        return
    job = _wait_for_job(qapp, window)
    if job is None and not window.close():
        # Closing can start a job itself: the save of unsaved changes.
        job = _wait_for_job(qapp, window)
    if job is not None:
        pytest.fail(
            f"dispose_window: the window's background job {job!r} still runs after "
            f"{_DISPOSE_JOB_WAIT_S:g} s; the window is not deleted under a running job"
        )
    window.deleteLater()
    qapp.processEvents()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    gc.collect()


@pytest.fixture
def dispose_window() -> Callable[["QApplication", "QWidget"], None]:
    """The teardown ``dispose_window(qapp, window)`` for fixtures that create a ``MainWindow``.

    ``close()`` alone only hides the window: the Qt object, its widgets and its VTK plotter
    stay alive until the process ends, so every test of a window-heavy file added to the
    resident set (``test_app_projects.py`` needed about 5.3 GB, #244). ``dispose_window`` also
    schedules the deletion and delivers the deferred-delete event, which a plain
    ``processEvents`` does not do outside an event loop. A fixture, like ``qapp``, so the test
    modules get it without importing a helper module through ``sys.path``.

    A ``MainWindow`` refuses to close while a background job runs, so ``dispose_window``
    first waits for the job (at most ``_DISPOSE_JOB_WAIT_S``, running the event loop). A job
    that closing the window starts (the save of unsaved changes) is waited for in the same
    way, with a limit of its own. If a job still runs after its limit, the test fails with a
    message naming the job instead of deleting the window under the job's thread (#1623); the
    window is then left alive.
    """
    return _dispose_window


@pytest.fixture
def child_jobs_in_thread(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the child process jobs of the window in its worker thread instead.

    A test can then replace a function that such a job calls, in
    :mod:`mrfoundry.app.child_jobs`; a child process would import the real one. Everything around
    the job stays real, but once it runs it cannot be canceled: ``cancel`` returns ``False`` then,
    as for a job that ends anyway.

    It also saves the start of a process for every job, which takes longer than most jobs of the
    tests. A file that is about what the window shows uses it for all its tests; a test there that
    needs the process, for example to cancel a job, is marked ``real_child_process``.
    """
    if request.node.get_closest_marker("real_child_process") is not None:
        return
    from mrfoundry.app import child_jobs, solidification_job, solidification_preview

    class Report:
        def __init__(self, job: child_jobs.ChildJob[Any], report_stage: Callable[[str], None]):
            self._job, self._report_stage = job, report_stage

        def __call__(self, stage: str) -> None:
            self._report_stage(stage)

        def warning(self, text: str) -> None:
            logging.getLogger("mrfoundry.app.solver_process").warning("%s", text)

        def wait_for_go_ahead(self) -> None:
            self._job._save_allowed = True

        def temporary_path(self, _path: str) -> None:
            """Only for the parent of a killed child process, which removes what is left."""

    class Process:
        def cancel(self) -> bool:
            return False

    def run(job: child_jobs.ChildJob[Any], report_stage: Callable[[str], None]) -> Any:
        job._process = cast(Any, Process())
        return job._job(Report(job, report_stage), *job._args)

    monkeypatch.setattr(child_jobs.ChildJob, "_run", run)
    # It adds an audit hook, which would stay for the whole test run.
    for module in (child_jobs, solidification_job, solidification_preview):
        monkeypatch.setattr(module, "_name_temporary_paths", lambda _report, _project: None)
    # A job sets it for its process.
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    reason = _gui_skip_reason()
    if reason is None:
        return
    skip_gui = pytest.mark.skip(reason=reason)
    for item in items:
        if "gui" in item.keywords:
            item.add_marker(skip_gui)
