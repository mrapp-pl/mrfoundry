"""The background job handling of the main window: start, progress, result and end of a job.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_save_as` and :mod:`mrfoundry.app.main_window_step`:
module-level functions that take the window as their first argument, ``MainWindow`` imported
only for type checking, and members in ``MainWindow`` that call the functions here.

- The state of the job (``_worker``, ``_worker_kind``, ``_job_*``, ``_in_job_handler``,
  ``_finish_pending``, ``_elapsed_timer``) stays on the window. One job runs at a time.
- The signals of the ``JobWorker`` are emitted in its thread. They are connected to bound
  methods of the window, a ``QObject`` of the GUI thread, so Qt queues the calls to that
  thread; keep them connected to the window's methods, not to the functions here.
- A job in a child process (:class:`~mrfoundry.app.child_jobs.ChildJob`) can be canceled:
  ``cancel_job_action`` and ``cancel_job_button`` are there only while one runs.
- The functions reach each other through the ``MainWindow`` members, as the other modules do.
- What a job does and what happens with its result is in the module that starts it; the jobs
  themselves are in :mod:`mrfoundry.app.background_jobs`.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QApplication

from mrfoundry.app.background_jobs import Job, JobWorker, ProgressJob, is_progress_fraction
from mrfoundry.app.child_jobs import ChildJob
from mrfoundry.app.main_window_analysis import JOB_ANALYSIS
from mrfoundry.app.main_window_project import JOB_SAVE_PROJECT
from mrfoundry.app.main_window_save_as import JOB_SAVE_PROJECT_AS

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow


def start_job(
    window: "MainWindow",
    kind: str,
    job: Job | ProgressJob,
    *,
    on_success: Callable[[object], None],
    on_failure: Callable[[BaseException], None],
    first_stage: str | None = None,
) -> bool:
    """Run ``job`` in the background thread; return ``False`` when a job already runs.

    ``job`` gets everything it needs as arguments, read here on the GUI thread; it must
    not touch the window. While it runs the conflicting actions are disabled, the
    progress bar is shown and the status bar tells what is going on. ``on_success`` gets
    the job's result and ``on_failure`` the exception it raised, both on the GUI thread;
    then the actions are enabled again and ``MainWindow.job_finished`` is emitted. The progress
    bar is a busy indicator, except while a :class:`ProgressJob` reports a fraction.
    """
    if window.is_busy:
        return False
    worker = JobWorker(job)
    # Bound methods of the window: the signals come from the worker thread and must be
    # queued to the GUI thread.
    worker.stage_changed.connect(window._on_job_stage)
    worker.progress_changed.connect(window._on_job_progress)
    worker.succeeded.connect(window._on_job_succeeded)
    worker.failed.connect(window._on_job_failed)
    worker.canceled.connect(window._on_job_canceled)
    worker.finished.connect(window._on_worker_finished)
    window._worker = worker
    window._worker_kind = kind
    window._job_status_kind = kind
    window._job_stage = first_stage
    window._job_canceling = False
    window._job_cancel_refused = False
    window._job_succeeded = False
    window._job_handler_failed = False
    window._job_done_message = None
    window._finish_pending = False
    window._job_success_handler = on_success
    window._job_failure_handler = on_failure
    window._job_started_s = window._clock()
    window._elapsed_timer.start()
    window._update_actions()
    show_cancel_controls(window, isinstance(job, ChildJob))
    window._show_busy_progress()
    window._update_progress_bar_texts()
    window.progress_bar.show()
    window.statusBar().showMessage(window.status_text())
    worker.start()
    return True


def show_cancel_controls(window: "MainWindow", shown: bool) -> None:
    """Show or hide the menu entry and the status bar button that cancel the running job."""
    if not shown:
        _take_focus_from_cancel_button(window)
    window.cancel_job_action.setEnabled(shown)
    window.cancel_job_action.setVisible(shown)
    window.cancel_job_button.setVisible(shown)


def _take_focus_from_cancel_button(window: "MainWindow") -> None:
    """Move the focus to the 3D view before the cancel button is disabled or hidden.

    Qt would give it to the next widget, where a second press of the space bar does something else.
    """
    view = window.centralWidget()
    # Not hasFocus(): a job can also end while the user is in another window.
    if view is not None and window.focusWidget() is window.cancel_job_button:
        view.setFocus()


def cancel_job(window: "MainWindow") -> bool:
    """Cancel the running job; return whether it is canceled.

    The job ends a moment later, with :func:`on_job_canceled`. It cannot be canceled any more once
    it stores its result or has ended, which the status bar then says; it goes on as before. A job
    that runs in the thread of the window's worker cannot be canceled at all: nothing happens.
    """
    worker = window._worker
    if worker is None or not window.cancel_job_action.isEnabled():
        return False
    if not worker.cancel():
        # The message of the job from now on, so that no later stage or menu tip replaces it.
        window._job_cancel_refused = True
        window._update_progress_bar_texts()
        window.statusBar().showMessage(window.status_text())
        return False
    window._job_canceling = True
    _take_focus_from_cancel_button(window)
    window.cancel_job_action.setEnabled(False)
    window._show_busy_progress()
    window._update_progress_bar_texts()
    window.statusBar().showMessage(window.status_text())
    return True


def job_is_current(window: "MainWindow") -> bool:
    """Whether a signal of the job worker should still be handled.

    Not after the window has closed (the 3D view is gone by then). A window never
    closes while a job runs, so this is only a guard.
    """
    return not window._closed and window._worker is not None


def on_job_stage(window: "MainWindow", stage: str) -> None:
    """Show the message of the stage ``stage`` the running job has reached."""
    if not window._job_is_current() or window._job_status_kind is None or window._job_canceling:
        return
    window._job_stage = stage
    # A new stage starts without a fraction until the job reports one.
    window._show_busy_progress()
    window._update_progress_bar_texts()
    window.statusBar().showMessage(window.status_text())


def on_elapsed_tick(window: "MainWindow") -> None:
    """Show the job's message with its new elapsed time (the timer of :func:`start_job`)."""
    # Not once the job's result has arrived: its handler sets the status bar itself.
    if not window._job_is_current():
        return
    job_message = window._job_message()
    if job_message is None:
        return
    # Another message (a refused drop or close) stays until the job's next stage; an
    # empty bar (a status tip was cleared) shows the job's message again.
    shown = window.statusBar().currentMessage()
    if shown and not shown.startswith(job_message):
        return
    window.statusBar().showMessage(window.status_text())


def drop_elapsed_time(window: "MainWindow") -> None:
    """Show the job's message without its elapsed time: the job's result has arrived.

    Its handler may keep the status bar as it is while a dialog is open; the time must
    not stay there frozen. Another message shown during the job is left alone.
    """
    job_message = window._job_message()
    if job_message is not None and window.statusBar().currentMessage().startswith(job_message):
        window.statusBar().showMessage(job_message)


def on_job_progress(window: "MainWindow", done: int, total: int) -> None:
    """Show ``done`` of ``total`` in the progress bar; ignore a report that is no fraction."""
    if not window._job_is_current() or window._job_status_kind is None:
        return
    if not is_progress_fraction(done, total):
        return
    window.progress_bar.setRange(0, total)
    window.progress_bar.setValue(done)


def update_progress_bar_texts(window: "MainWindow") -> None:
    """Give the progress bar the running job's message as tool tip and description.

    The message is the one the status bar shows, without the elapsed time, so a screen
    reader can tell what runs even while the bar is a busy indicator. It is empty when no
    job runs.
    """
    job_message = window._job_message()
    text = job_message if job_message is not None else ""
    window.progress_bar.setToolTip(text)
    window.progress_bar.setAccessibleDescription(text)


def show_busy_progress(window: "MainWindow") -> None:
    """Turn the progress bar back into a busy indicator (no fraction)."""
    window.progress_bar.setRange(0, 0)


def on_job_succeeded(window: "MainWindow", result: object) -> None:
    """Pass the job's result to its success handler."""
    if not window._job_is_current():
        return
    window._drop_elapsed_time()
    window._job_status_kind = None
    show_cancel_controls(window, False)  # the job has ended; its handler may open a dialog
    window._show_busy_progress()
    handler, window._job_success_handler = window._job_success_handler, None
    window._alert_if_inactive()
    window._in_job_handler = True
    try:
        if handler is not None:
            handler(result)
        window._job_succeeded = not window._job_handler_failed
    finally:
        window._after_job_handler()


def on_job_failed(window: "MainWindow", error: BaseException) -> None:
    """Pass the exception the job raised to its failure handler."""
    if not window._job_is_current():
        return
    window._drop_elapsed_time()
    window._job_status_kind = None
    show_cancel_controls(window, False)  # the job has ended; its handler may open a dialog
    window._show_busy_progress()
    handler, window._job_failure_handler = window._job_failure_handler, None
    window._alert_if_inactive()
    window._in_job_handler = True
    try:
        if handler is not None:
            handler(error)  # may show a modal dialog with its own event loop
    finally:
        window._after_job_handler()


def on_job_canceled(window: "MainWindow") -> None:
    """Say in the status bar that the job was canceled; no handler runs.

    That is no error, and the job has changed nothing: the results shown before stay.
    """
    if not window._job_is_current():
        return
    window._job_status_kind = None
    # finish_job shows it, when the thread has ended.
    window._job_done_message = window.job_canceled_text(window._worker_kind or "")


def after_job_handler(window: "MainWindow") -> None:
    """Finish the job when its thread ended while the result or error handler ran."""
    # The thread may have ended while the handler ran (for example while its error
    # dialog was open): the job is finished only now, after the user saw the result.
    window._in_job_handler = False
    if window._finish_pending:
        window._finish_pending = False
        window._finish_job()


def on_worker_finished(window: "MainWindow") -> None:
    """Finish the job when its thread has ended, or after its handler if that still runs."""
    if not window._job_is_current():
        return
    if window._in_job_handler:
        window._finish_pending = True
        return
    window._finish_job()


def finish_job(window: "MainWindow") -> None:
    """Enable the actions again and emit ``MainWindow.job_finished``; the job's thread ended.

    When the handler left another job in ``MainWindow._retry_job`` (a second attempt, or a save
    before a project is opened again), that starts instead, and the signal is emitted once, when it
    has ended.
    """
    worker, kind = window._worker, window._worker_kind
    window._worker = None
    window._worker_kind = None
    window._elapsed_timer.stop()
    window._job_started_s = None
    window._job_status_kind = None
    window._job_stage = None
    window._job_canceling = False
    window._job_cancel_refused = False
    window._job_success_handler = None
    window._job_failure_handler = None
    message, window._job_done_message = window._job_done_message, None
    window._update_actions()
    window._show_busy_progress()
    window._update_progress_bar_texts()
    window.progress_bar.hide()
    show_cancel_controls(window, False)
    window.statusBar().showMessage(message if message is not None else window.status_text())
    if worker is not None:
        worker.deleteLater()
    then, window._after_save = window._after_save, None
    retry, window._retry_job = window._retry_job, None
    if retry is not None and retry():
        return  # the signals below tell how the second attempt ended
    if kind == JOB_ANALYSIS:
        window.analysis_finished.emit(window._job_succeeded)
    if kind is not None:
        window.job_finished.emit(kind, window._job_succeeded)
    saved = kind in (JOB_SAVE_PROJECT, JOB_SAVE_PROJECT_AS) and window._job_succeeded
    if then is not None and saved:
        then()


def alert_if_inactive(window: "MainWindow") -> None:
    """Flash the taskbar entry when a job ended while the window is not active.

    A long job (analysis, hot spots, import) may end while the user works in another
    program. The result handlers call this when the job's result or error arrives,
    before the handler runs: a failure handler shows a modal error dialog, and the
    user should be told before it, not after it was dismissed. The alert lasts until
    the user activates the window (duration 0). Nothing happens while the window is
    active.
    """
    if not window.isActiveWindow():
        QApplication.alert(window, 0)
