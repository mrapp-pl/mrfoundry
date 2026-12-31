"""Report export of the main window: File > Export report (HTML or PDF).

This is the first block of :mod:`mrfoundry.app.main_window` moved to its own module, and it
sets the pattern for the next ones:

- The code is made of module-level functions that take the window as their first argument
  (``window: MainWindow``), not of mixin classes. ``MainWindow`` is imported only for type
  checking, so there is no import cycle at run time, and mypy still checks every attribute
  of the window the functions use.
- ``MainWindow`` keeps its public methods (``report_file_filters``, ``report_output_path``,
  ``export_report_dialog``, ``export_report``) as one-line methods that call the functions
  here, so tests, tools and menu actions are unchanged. Private helpers of the block live
  only here and are called directly
  (``partial(_show_export_error, window, output, project=path)``).
- Inside the functions the window's own methods are still called through the window
  (``window.export_report(...)``, ``window._start_job(...)``), so a call reaches the same
  method as before the move.
- Translated texts keep the ``MainWindow`` translation context: every text is a literal
  ``QCoreApplication.translate("MainWindow", "...")`` call (what ``self.tr`` gave in the
  window), which ``pyside6-lupdate`` reads, so the ``.ts`` files do not change.
- Constants of the block move with it and are re-exported from ``main_window``.

File > Export report with gating calculation is the same export with the gating calculation that the
window shows, which no project stores (:mod:`mrfoundry.app.gating_report`). The export remembers the
request of that calculation from the start. When the window shows another one or none by the time
the report is made, for example after a save that took over a mold top from the file, the export is
refused (:func:`_refuse_outdated_gating`).

The report is rendered from the project file as saved by a background job
(:mod:`mrfoundry.app.background_jobs`); a PDF is then made from the HTML on the GUI thread
(:func:`_write_report_pdf`).
"""

import logging
import os
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final
from zipfile import BadZipFile

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox

from mrfoundry.app import background_jobs
from mrfoundry.app.cli_gating import _same_file
from mrfoundry.app.error_texts import (
    describe_error,
    describe_write_error,
    log_error,
    show_error_dialog,
)
from mrfoundry.app.file_suffix import file_stem, file_suffix
from mrfoundry.app.gating_report import GatingOutdatedError, window_gating
from mrfoundry.app.main_window_analysis import named_analyses
from mrfoundry.app.main_window_settings import changed_settings, conflict_text
from mrfoundry.app.main_window_unsaved import (
    holds_earlier_analyses,
    is_stored,
    missing_analyses,
    note_file_error,
    note_file_read,
    only_analyses_in_doubt,
    save_as_button_text,
    save_as_question,
    save_is_refused,
    with_earlier_analyses_note,
)
from mrfoundry.app.path_checks import path_is_file
from mrfoundry.app.report_export import GatingSource, report_format, write_report_bytes
from mrfoundry.project import AnalysisRecord, LoadedProject
from mrfoundry.project.errors import ProjectFileError
from mrfoundry.workflow import MoldSetting, ProjectSetting, SettingConflict

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.main_window_gating import GatingRequest

_log = logging.getLogger(__name__)

REPORT_SUFFIX: Final = ".html"
"""File name suffix of an HTML report."""
REPORT_HTM_SUFFIX: Final = ".htm"
"""The other file name suffix of an HTML report."""
REPORT_PDF_SUFFIX: Final = ".pdf"
"""File name suffix of a PDF report."""

JOB_EXPORT_REPORT: Final = "export_report"
"""File > Export report (a kind of background job, see ``MainWindow.job_finished``)."""


def report_file_filters(window: "MainWindow") -> list[str]:
    """Return the file dialog filters of report files."""
    return [
        QCoreApplication.translate("MainWindow", "HTML reports (*.html)"),
        QCoreApplication.translate("MainWindow", "PDF files (*.pdf)"),
    ]


def report_output_path(
    window: "MainWindow", target: Path, selected_filter: str, suggested_name: str | None = None
) -> Path:
    """Return the path to write for ``target`` and the filter the user selected.

    The format follows the suffix of the name (``report_format``), except that the
    selected filter decides in two cases: a name without a report suffix (none, or
    another one such as ``raport.v2``) gets the suffix of the filter appended, and the
    suggested name (``suggested_name``, which carries the HTML suffix) left unchanged
    while the PDF filter is selected gets ``.pdf`` in place of ``.html``. A suffix the
    user typed is kept: typing ``a.pdf`` under the HTML filter writes a PDF.
    """
    pdf = selected_filter == window.report_file_filters()[1]
    wanted = REPORT_PDF_SUFFIX if pdf else REPORT_SUFFIX
    suffix = file_suffix(target).lower()
    if suffix in (REPORT_SUFFIX, REPORT_HTM_SUFFIX, REPORT_PDF_SUFFIX):
        if pdf and suffix == REPORT_SUFFIX and target.name == suggested_name:
            return target.with_name(file_stem(target) + wanted)
        return target
    return target.with_name(target.name + wanted)


class _OutputIsInputFileError(ValueError):
    """The report would replace the file of the gating inputs."""


def export_report_with_gating_dialog(window: "MainWindow") -> bool:
    """Do what :func:`export_report_dialog` does, with the shown gating calculation in the report.

    Returns ``False`` without a shown calculation; the menu entry is disabled then.
    """
    gating = window._gating.shown  # before a typed parting height is committed, which may end it
    return gating is not None and export_report_dialog(window, gating=gating)


def export_report_dialog(window: "MainWindow", *, gating: "GatingRequest | None" = None) -> bool:
    """Ask for an HTML or PDF file and write the report of the open project to it.

    The report is rendered from the project file as saved. Analyses are stored when they
    finish. When the window knows that another program overwrote the one shown
    (``ShownAnalysis.overwritten``; a file changed later is noticed only when the report is
    written, see :func:`_tell_report_differs`), the user is asked first whether to go on
    without it (:func:`_ask_export_without_shown_analysis`). Edits that are not saved yet (mold
    top, parting plane, alloy) would be missing too, and so would earlier analyses that the file may
    lack (``MainWindow._file_may_lack_analyses``). With either, or both, the user is asked one
    question next: save and export, export the saved version, or cancel
    (see :func:`_ask_export_with_unsaved_changes`). When the file holds another casting model or
    cannot be read as a project, a save would be refused: the question then offers File > Save as,
    and this function starts again with the new file. Saving runs as a background job and the
    export starts once it has succeeded (``then`` of ``MainWindow.save_current_project``);
    when the save fails, its error dialog shows and nothing is exported. The file is
    asked for after that question, so a cancelled file dialog saves nothing. The format
    follows the suffix of the chosen name, or the selected filter when the name has
    none. A value typed into the parting plane spin box but not confirmed yet is committed
    first, so it counts as an unsaved change. Returns whether the export job (or the save
    before it) started.

    ``gating`` is the request of the gating calculation to have in the report. The question about
    unsaved changes then says that the calculation is that of the window.
    """
    window.parting_plane_panel.commit_pending_input()
    path = window._project_path
    if path is None or window._loaded_project is None or window.is_busy:
        return False
    if _refuse_outdated_gating(window, gating):
        return False
    if (
        window._shown is not None
        and window._shown.overwritten
        and not _ask_export_without_shown_analysis(window, path)
    ):
        return False
    save_first = False
    if window._could_lose_changes:
        answer = _ask_export_with_unsaved_changes(window, path, with_gating=gating is not None)
        if answer is None:
            return False
        if answer and save_is_refused(window):
            # The report is then made from the new file, so its name is suggested from that one.
            return window._save_as_then(partial(export_report_dialog, window, gating=gating))
        save_first = answer
    suggested = path.with_name(file_stem(path) + REPORT_SUFFIX)
    output = window._ask_save_path(
        QCoreApplication.translate("MainWindow", "Export report"),
        suggested,
        window.report_file_filters(),
        lambda chosen, selected_filter: window.report_output_path(
            chosen, selected_filter, suggested.name
        ),
        partial(_show_export_error, window),
    )
    if output is None:
        return False
    if save_first:
        return window.save_current_project(
            then=partial(window.export_report, output, gating=gating)
        )
    return window.export_report(output, gating=gating)


def _refuse_outdated_gating(window: "MainWindow", gating: "GatingRequest | None") -> bool:
    """Whether the window no longer shows the calculation ``gating``; the user is told then."""
    if gating is None or window._gating.shown == gating:
        return False
    show_error_dialog(
        window,
        QCoreApplication.translate("MainWindow", "Cannot export report"),
        QCoreApplication.translate(
            "MainWindow",
            "The gating calculation does not belong to the project any more: an input, the model, "
            "the mold top or the parting plane has changed since. No report was written. Calculate "
            "the gating system again, then export again.",
        ),
        GatingOutdatedError(
            "the window no longer shows the gating calculation chosen for the report"
        ),
    )
    return True


def ask_to_go_on(window: "MainWindow", title: str, text: str, go_on: str) -> bool:
    """Warn with ``text`` and return whether the user chose the button ``go_on``.

    Cancel is the default button and the answer of Esc.
    """
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Warning)
    # A file name may contain "<": never read it as rich text.
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setWindowTitle(title)
    box.setText(text)
    go_on_button = box.addButton(go_on, QMessageBox.ButtonRole.AcceptRole)
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setEscapeButton(cancel_button)
    box.setDefaultButton(cancel_button)
    box.exec()
    return box.clickedButton() is go_on_button


def _ask_export_without_shown_analysis(window: "MainWindow", path: Path) -> bool:
    """Ask whether to export the report of ``path`` although it lacks the analysis shown."""
    return ask_to_go_on(
        window,
        QCoreApplication.translate("MainWindow", "Analysis not in the report"),
        QCoreApplication.translate(
            "MainWindow",
            "The analysis shown in the window is not stored in the project {name}, so the report "
            "will not contain it. The report shows only the analyses stored in the project.\n"
            "To get this analysis into the report, cancel and run it again first.",
        ).format(name=path.name),
        QCoreApplication.translate("MainWindow", "Export without this analysis"),
    )


def _ask_export_with_unsaved_changes(
    window: "MainWindow", path: Path, *, with_gating: bool = False
) -> bool | None:
    """Ask what to do before a report export with what the file ``path`` does not, or may not, hold.

    That is the unsaved changes, earlier analyses that the file may lack, or both. Returns
    ``True`` to save and export, ``False`` to export the saved version, ``None`` to cancel. When
    the file holds another casting model or cannot be read as a project, ``True`` means to save the
    project to another file. ``with_gating`` tells that the report gets the shown gating
    calculation: it is made with the settings of the window, whatever the answer.
    """
    save_text = QCoreApplication.translate("MainWindow", "Save and export")
    if save_is_refused(window):
        text = save_as_question(window, path)
        save_text = save_as_button_text()
    elif not only_analyses_in_doubt(window):
        text = QCoreApplication.translate(
            "MainWindow",
            "The project {name} has unsaved changes that the report would not show. "
            "Save them before exporting?",
        ).format(name=path.name)
        text = with_earlier_analyses_note(window, text)
    else:
        text = QCoreApplication.translate(
            "MainWindow",
            "The project file {name} may no longer hold all earlier analyses listed in this "
            "window. The report would not show the missing ones. Save the project before "
            "exporting?",
        ).format(name=path.name)
    if with_gating:
        note = QCoreApplication.translate(
            "MainWindow",
            "The report will also show the gating calculation of this window. It was made with the "
            "mold top and the parting plane of this window, also when the project file has others.",
        )
        text = f"{text}\n\n{note}"
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Question)
    # A file name may contain "<": never read it as rich text.
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setWindowTitle(QCoreApplication.translate("MainWindow", "Unsaved changes"))
    box.setText(text)
    save_button = box.addButton(save_text, QMessageBox.ButtonRole.AcceptRole)
    saved_button = None
    if not save_is_refused(window):  # that export would be refused
        saved_button = box.addButton(
            QCoreApplication.translate("MainWindow", "Export saved version"),
            QMessageBox.ButtonRole.ActionRole,
        )
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setEscapeButton(cancel_button)
    box.setDefaultButton(save_button)
    box.exec()
    clicked = box.clickedButton()
    if clicked is save_button:
        return True
    if saved_button is not None and clicked is saved_button:
        return False
    return None


def _gating_source(window: "MainWindow", gating: "GatingRequest") -> GatingSource:
    """What gives the job the shown calculation, whose request is ``gating``."""
    result, imported = window.gating_result_panel.result, window._import_result
    assert result is not None
    assert imported is not None
    return partial(
        window_gating,
        request=gating,
        result=result,
        imported=imported,
        saved=window._saved_project,
    )


def export_report(
    window: "MainWindow", output: Path, *, gating: "GatingRequest | None" = None
) -> bool:
    """Write the report of the open project to ``output`` in a background job.

    The format follows the suffix of ``output`` (``.pdf`` is PDF, anything else HTML).
    The file dialog has already confirmed overwriting an existing file. Errors are shown
    in a message box, and so is what the written report has otherwise than the window
    (:func:`_tell_report_differs`). Returns whether the job started: ``False`` without a project or
    while another job runs.

    ``gating`` is the request of the gating calculation to have in the report. The export is refused
    when the window does not show that calculation any more, and when ``output`` is the file of the
    gating inputs.
    """
    path = window._project_path
    held = window._loaded_project
    if path is None or held is None or window.is_busy:
        return False
    if _refuse_outdated_gating(window, gating):
        return False
    source = None
    if gating is not None:
        try:
            inputs = window.gating_input_panel.path
            if inputs is not None and _same_file(output, inputs):
                raise _OutputIsInputFileError(
                    f"the report must differ from the file of the gating inputs: {output}"
                )
        except (OSError, _OutputIsInputFileError) as error:
            _show_export_error(window, output, error)
            return False
        source = _gating_source(window, gating)
    if report_format(output) == "pdf":
        return window._start_job(
            JOB_EXPORT_REPORT,
            partial(background_jobs.render_report_pdf_source, path, held, output, gating=source),
            on_success=partial(_write_report_pdf, window),
            on_failure=partial(_show_export_error, window, output, project=path),
        )
    return window._start_job(
        JOB_EXPORT_REPORT,
        partial(background_jobs.export_report, path, held, output, gating=source),
        on_success=partial(_on_report_written, window),
        on_failure=partial(_show_export_error, window, output, project=path),
    )


def _write_report_pdf(window: "MainWindow", result: object) -> None:
    """Convert the report HTML from the background job to a PDF, on the GUI thread.

    The job (a QThread) only reads the project and renders the HTML, which needs no Qt.
    The PDF itself is written here, not in the thread: the Qt documentation states that
    all functions of QTextDocument and QPainter are reentrant
    (https://doc.qt.io/qt-6/qtextdocument.html, https://doc.qt.io/qt-6/qpainter.html),
    but the pages of QPdfWriter and QPagedPaintDevice
    (https://doc.qt.io/qt-6/qpdfwriter.html) say nothing about threads, and the font
    database behind the text layout belongs to the GUI application. Without a documented
    guarantee the PDF is made on the GUI thread (a short, bounded step after the slow
    project read).
    """
    assert isinstance(result, background_jobs.RenderedReport)
    try:
        from mrfoundry.app.report_pdf import html_to_pdf_bytes

        write_report_bytes(result.output, html_to_pdf_bytes(result.html))
    except Exception as error:
        # The thread's part succeeded, the job as a whole did not: job_finished says so.
        window._job_handler_failed = True
        note_file_read(window, result.loaded)
        _show_export_error(window, result.output, error)
        return
    _on_report_written(window, result)


def _on_report_written(window: "MainWindow", report: object) -> None:
    """Say in the status bar that the report is written, and in a message what it has otherwise."""
    assert isinstance(report, background_jobs.RenderedReport)
    window._job_done_message = QCoreApplication.translate(
        "MainWindow", "Report written: {file}"
    ).format(file=report.output.name)
    settings = _settings_changed_in_file(window, report.loaded)
    lacks_analysis = _lacks_shown_analysis(window, report.loaded)
    others = _other_missing_analyses(window, report.loaded, lacks_shown=lacks_analysis)
    note_file_read(window, report.loaded)
    if settings or lacks_analysis or others:
        _tell_report_differs(
            window, report.output, settings, lacks_analysis=lacks_analysis, others=others
        )


def _settings_changed_in_file(
    window: "MainWindow", loaded: LoadedProject
) -> tuple[SettingConflict, ...]:
    """Return the settings that another program gave another value than the window shows.

    ``loaded`` is the project file as read for the report. A setting that still has the value the
    window last read or wrote differs only by an unsaved change of the user, who was asked about
    that before the export, so it is left out.
    """
    by_others = {change.setting for change in changed_settings(window._saved_project, loaded)}
    return tuple(
        SettingConflict(change.setting, held=change.before, on_disk=change.now)
        for change in changed_settings(window._loaded_project, loaded)
        if change.setting in by_others
    )


def _lacks_shown_analysis(window: "MainWindow", loaded: LoadedProject) -> bool:
    """Whether the analysis shown is missing in ``loaded`` and the user was not asked about that.

    An analysis known to be overwritten was the subject of
    :func:`_ask_export_without_shown_analysis`.
    """
    shown = window._shown
    if shown is None or shown.record is None or shown.overwritten:
        return False
    return not is_stored(shown.record, loaded)


def _other_missing_analyses(
    window: "MainWindow", loaded: LoadedProject, *, lacks_shown: bool
) -> tuple[AnalysisRecord, ...]:
    """Return the analyses listed but not shown that ``loaded`` lacks, if the user was not asked.

    When the window already knew that the file may lack analyses, the question before the export
    said that the report would not show them (:func:`_ask_export_with_unsaved_changes`). They are
    still named when the message names the missing analysis shown (``lacks_shown``): it would
    otherwise read as if only that one were missing.
    """
    if window._file_may_lack_analyses and not lacks_shown:
        return ()
    shown = window._shown.record if window._shown is not None else None
    return tuple(record for record in missing_analyses(window, loaded) if record != shown)


def _can_be_set_again(setting: SettingConflict) -> bool:
    """Whether the window has a command that sets its value of ``setting`` again.

    It has none that changes the project name, or that clears a mold top or an alloy.
    """
    return setting.setting is not ProjectSetting.NAME and setting.held not in (None, MoldSetting())


def _tell_report_differs(
    window: "MainWindow",
    output: Path,
    settings: tuple[SettingConflict, ...],
    *,
    lacks_analysis: bool,
    others: tuple[AnalysisRecord, ...],
) -> None:
    """Say what the report ``output``, made from the project file, has otherwise than the window.

    ``lacks_analysis`` tells that it lacks the analysis shown; ``others`` are listed, not shown.

    The window keeps what it shows: an export does not change the open project.
    """
    path = window._project_path
    assert path is not None  # a report is made of an open project, which no job closes
    _log.warning(
        "another program changed %s, the report %s differs from the window: %s",
        path.name,
        output.name,
        ", ".join(
            [
                *(item.setting.value for item in settings),
                *(["analysis"] if lacks_analysis or others else []),
            ]
        ),
    )
    parts = [
        QCoreApplication.translate(
            "MainWindow",
            "Another program changed the project file {name} while it was open here. The report "
            "{report} was made from the file, so it differs from this window.",
        ).format(name=path.name, report=output.name)
    ]
    if settings:
        parts.append(
            QCoreApplication.translate(
                "MainWindow", "The report has the values of the file for these settings:"
            )
        )
        parts.extend(conflict_text(window, setting) for setting in settings)
        parts.append(
            QCoreApplication.translate(
                "MainWindow",
                "The window keeps its values. File > Save takes over a setting changed only in the "
                "file, and asks about one changed both in this window and in the file.",
            )
        )
    if any(_can_be_set_again(setting) for setting in settings):
        parts.append(
            QCoreApplication.translate(
                "MainWindow",
                "To get the mold top, parting plane or alloy of this window into the report, use "
                "File > Save, set it again if the save took over the value of the file, save, and "
                "export the report again.",
            )
        )
    if lacks_analysis:
        parts.append(
            QCoreApplication.translate(
                "MainWindow",
                "The report does not contain the analysis shown in the window, because it is no "
                "longer in the file. To get it into the report, use File > Save, which stores it "
                "again, and then export the report again.",
            )
        )
    if others:
        parts.append(
            QCoreApplication.translate(
                "MainWindow",
                "The report does not contain these analyses, which are listed in the window but "
                "not shown, because they are no longer in the file:\n{analyses}\nTo get them into "
                "the report, use File > Save, which stores them again, and then export the report "
                "again.",
            ).format(analyses=named_analyses(window, others))
        )
    box = QMessageBox(
        QMessageBox.Icon.Warning,
        QCoreApplication.translate("MainWindow", "Report differs from the window"),
        "\n\n".join(parts),
        QMessageBox.StandardButton.Ok,
        window,
    )
    # A project name, alloy id or file name may contain "<": never read it as rich text.
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.exec()
    box.deleteLater()


def is_project_read_error(project: Path, error: BaseException) -> bool:
    """Whether ``error`` of an export job came from reading the project file ``project``.

    An export job checks and reads the project file before it writes the output. These
    errors are about the project, not about the output:

    - a :class:`~mrfoundry.project.errors.ProjectFileError` (or a
      :class:`zipfile.BadZipFile`) from loading the file;
    - an :class:`OSError` whose ``filename`` is ``project`` (the file cannot be read);
    - a :class:`FileNotFoundError` without a ``filename`` while ``project`` is no file:
      ``check_report_arguments`` and ``check_step_arguments`` raise it for a missing
      project. A missing output folder gives an error that names the output
      (``write_report_bytes``), so it stays an output error. A project that cannot be
      checked is no file here either: this function is called while an error is being
      reported, so it must not raise another one.
    """
    if isinstance(error, (ProjectFileError, BadZipFile)):
        return True
    if isinstance(error, OSError) and error.filename is not None:
        if not isinstance(error.filename, (str, bytes, os.PathLike)):
            return False
        return Path(os.fsdecode(error.filename)) == project
    if not isinstance(error, FileNotFoundError):
        return False
    try:
        return not path_is_file(project)
    except OSError:
        return True


def _write_error_reason(window: "MainWindow", output: Path, error: BaseException) -> str:
    if isinstance(error, GatingOutdatedError):
        return QCoreApplication.translate(
            "MainWindow",
            "Another program changed the mold top or the parting plane in the project file, so the "
            "gating calculation of this window does not belong to it any more. Use File > Save, "
            "which takes over the change or asks about it, calculate the gating system again, then "
            "export again.",
        )
    if isinstance(error, _OutputIsInputFileError):
        return QCoreApplication.translate(
            "MainWindow", "The output file must differ from the file of the gating inputs."
        )
    return describe_write_error(error, output, window_holds_analyses=holds_earlier_analyses(window))


def _show_export_error(
    window: "MainWindow", output: Path, error: BaseException, *, project: Path | None = None
) -> None:
    """Show why the report ``output`` was not written.

    ``project`` is the project file the job read. When ``error`` came from reading it
    (:func:`is_project_read_error`), the text names the project, not the report.
    """
    note_file_error(window, error)
    if project is not None and is_project_read_error(project, error):
        log_error(_log, f"project {project.name}", error)
        text = QCoreApplication.translate(
            "MainWindow", "The project {name} could not be opened:\n{reason}"
        ).format(name=project.name, reason=describe_error(error))
    else:
        log_error(_log, f"report {output.name}", error)
        text = QCoreApplication.translate(
            "MainWindow", "The report {name} could not be written:\n{reason}"
        ).format(name=output.name, reason=_write_error_reason(window, output, error))
    show_error_dialog(
        window, QCoreApplication.translate("MainWindow", "Cannot export report"), text, error
    )
