"""What only the main window holds: unsaved changes, and analyses that the project file lacks.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_report`. It imports no other module of the window except
:mod:`mrfoundry.app.main_window_settings`, so the modules that read or write the project file can
all use it.

Two members of the window say what is known about its project file; reading, saving or replacing
the project clears both:

- ``_file_may_lack_analyses``: the file lacks, or may lack, analyses that the window lists. The
  window then asks before it drops them.
- ``_file_holds_another_model``: another program replaced the file by a project of another casting
  model. File > Save is then refused, so the questions offer File > Save as.
"""

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox

from mrfoundry.app.main_window_settings import changed_settings
from mrfoundry.app.path_checks import path_is_file
from mrfoundry.app.report_export import ProjectReplacedError
from mrfoundry.project import AnalysisRecord, LoadedProject
from mrfoundry.workflow import ProjectMismatchError, SettingConflictError

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow


def holds_earlier_analyses(window: "MainWindow") -> bool:
    """Whether the window lists analyses that opening the project again could drop.

    After an analysis whose project was not read back, the window does not know whether the file
    still holds them: another program may have replaced it by an older state. The dialog advises to
    save first: File > Save adds the ones that the file lacks. Until the project is saved or read
    again (``MainWindow._file_may_lack_analyses``), the window asks before it drops them. They are
    marked as an unsaved change only when a save has failed, because normally the file has them.

    When the file holds another casting model (:class:`ProjectReplacedError`, also from the
    exports), it does not hold them, and File > Save is refused: only File > Save as keeps them.
    """
    loaded = window._loaded_project
    return loaded is not None and bool(loaded.project.analyses)


def missing_analyses(window: "MainWindow", on_disk: LoadedProject) -> tuple[AnalysisRecord, ...]:
    """Return the analyses listed in the window that ``on_disk``, just read from the file, lacks."""
    loaded = window._loaded_project
    if loaded is None:
        return ()
    return tuple(record for record in loaded.project.analyses if not is_stored(record, on_disk))


def is_stored(record: AnalysisRecord, on_disk: LoadedProject) -> bool:
    """Whether ``on_disk`` holds the analysis ``record``.

    The name of the results file does not count: another program that merged the project may have
    stored the same analysis under another one.
    """
    return any(
        stored.model_copy(update={"results_file": record.results_file}) == record
        for stored in on_disk.project.analyses
    )


def note_file_read(window: "MainWindow", on_disk: LoadedProject) -> None:
    """Remember what ``on_disk``, just read from the project file, says about the analyses.

    It holds the casting model of the window, which the job that read it has checked. The window
    keeps its own state of the project.
    """
    window._file_holds_another_model = False
    if missing_analyses(window, on_disk):
        window._file_may_lack_analyses = True
        return
    if window._modified and only_analyses_in_doubt(window):
        window._set_modified(False)  # a failed save had marked them (mark_analyses_unsaved)
    window._file_may_lack_analyses = False


def note_file_error(window: "MainWindow", error: BaseException) -> None:
    """Remember what ``error`` of a job that used the project file says about the analyses.

    When the file holds another casting model or is gone, only the window holds the analyses it
    lists. Any other error says nothing about them.
    """
    if isinstance(error, (ProjectReplacedError, ProjectMismatchError)):
        window._file_holds_another_model = True
    elif isinstance(error, SettingConflictError):
        window._file_holds_another_model = False  # found by comparing two states of one model
        return
    elif isinstance(error, FileNotFoundError) and _project_file_is_gone(window):
        window._file_holds_another_model = False
    else:
        return
    if holds_earlier_analyses(window):
        window._file_may_lack_analyses = True


def _project_file_is_gone(window: "MainWindow") -> bool:
    """Whether the project file is missing; the missing file of an error can be another one."""
    path = window._project_path
    if path is None:
        return False
    try:
        return not path_is_file(path)
    except OSError:
        return False


def only_analyses_in_doubt(window: "MainWindow") -> bool:
    """Whether the file may lack earlier analyses while the user has changed no setting.

    ``MainWindow.is_modified`` does not tell: a failed save marks the analyses in doubt as an
    unsaved change too (``main_window_project.mark_analyses_unsaved``).
    """
    loaded = window._loaded_project
    return (
        window._file_may_lack_analyses
        and loaded is not None
        and not changed_settings(window._saved_project, loaded)
    )


def with_earlier_analyses_note(window: "MainWindow", question: str) -> str:
    """Return ``question`` about unsaved changes, with a note when analyses are in doubt as well.

    When only the analyses are in doubt, the question itself is about them, so it gets no note.
    """
    if not window._file_may_lack_analyses or only_analyses_in_doubt(window):
        return question
    note = QCoreApplication.translate(
        "MainWindow",
        "Saving also keeps the earlier analyses listed in this window, should the file no longer "
        "hold them.",
    )
    return f"{question}\n\n{note}"


def other_model_question(window: "MainWindow", path: Path) -> str:
    """Return the question about saving when the file ``path`` holds another casting model."""
    if only_analyses_in_doubt(window):
        text = QCoreApplication.translate(
            "MainWindow",
            "The project file {name} now holds another casting model, so only this window still "
            "holds the analyses it lists. Save the project under another name to keep them?",
        )
    else:
        text = QCoreApplication.translate(
            "MainWindow",
            "The project {name} has unsaved changes, and its file now holds another casting model. "
            "Save the project under another name to keep the changes?",
        )
    return with_earlier_analyses_note(window, text.format(name=path.name))


def save_as_button_text() -> str:
    """Return the text of the button that opens File > Save as from a question."""
    return QCoreApplication.translate("MainWindow", "Save &as...")


def ask_save_as(window: "MainWindow", path: Path) -> QMessageBox.StandardButton:
    """Ask "Unsaved changes" when the file ``path`` holds another casting model.

    File > Save would be refused, so ``Save`` means here to go on with File > Save as, and the
    button says so.
    """
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Question)
    # A file name may contain "<": never read it as rich text.
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setWindowTitle(QCoreApplication.translate("MainWindow", "Unsaved changes"))
    box.setText(other_model_question(window, path))
    save_button = box.addButton(QMessageBox.StandardButton.Save)
    save_button.setText(save_as_button_text())
    discard_button = box.addButton(QMessageBox.StandardButton.Discard)
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setEscapeButton(cancel_button)
    box.setDefaultButton(save_button)
    box.exec()
    clicked = box.clickedButton()
    box.deleteLater()
    if clicked is save_button:
        return QMessageBox.StandardButton.Save
    if clicked is discard_button:
        return QMessageBox.StandardButton.Discard
    return QMessageBox.StandardButton.Cancel
