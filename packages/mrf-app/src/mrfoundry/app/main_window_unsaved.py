"""What only the main window holds: unsaved changes, and analyses that the project file lacks.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_report`. It imports no other module of the window except
:mod:`mrfoundry.app.main_window_settings`, so the modules that read or write the project file can
all use it.

Three members of the window say what is known about its project file; reading, saving or replacing
the project clears them:

- ``_file_may_lack_analyses``: the file lacks, or may lack, analyses that the window lists. The
  window then asks before it drops them.
- ``_file_holds_another_model``: another program replaced the file by a project of another casting
  model.
- ``_file_is_no_project``: something is there under the name of the file, but it cannot be read as a
  project: a damaged file, one of a newer version, or a folder.

With one of the last two File > Save is refused (:func:`save_is_refused`), so the questions offer
File > Save as.
"""

import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox

from mrfoundry.app.cli_gating import _same_file
from mrfoundry.app.main_window_settings import changed_settings
from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.app.report_export import ProjectReplacedError
from mrfoundry.project import (
    AnalysisRecord,
    ArchiveTooLargeError,
    LoadedProject,
    ProjectFileError,
)
from mrfoundry.workflow import (
    AnalysisTooLargeToStoreError,
    ProjectMismatchError,
    SettingConflictError,
    check_same_model,
)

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
    The same goes for a file that cannot be read as a project, and the dialog then advises that.
    """
    loaded = window._loaded_project
    return loaded is not None and bool(loaded.project.analyses)


def save_is_refused(window: "MainWindow") -> bool:
    """Whether File > Save would not write the project file, as far as the window knows.

    It never overwrites another casting model, nor anything that it cannot read as a project.
    """
    return window._file_holds_another_model or window._file_is_no_project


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
    window._file_is_no_project = False
    if missing_analyses(window, on_disk):
        window._file_may_lack_analyses = True
        return
    if window._modified and only_analyses_in_doubt(window):
        window._set_modified(False)  # a failed save had marked them (mark_analyses_unsaved)
    window._file_may_lack_analyses = False


def note_file_error(window: "MainWindow", error: BaseException) -> None:
    """Remember what ``error`` of a job that used the project file says about the analyses.

    When the file holds another casting model, cannot be read as a project or is gone, only the
    window holds the analyses it lists, as far as it can tell. Any other error says nothing about
    them, for example that the file cannot be reached.
    """
    another_model = no_project = False
    if isinstance(error, (ProjectReplacedError, ProjectMismatchError)):
        another_model = True
    elif isinstance(error, SettingConflictError):
        # Found by comparing two states of one model.
        window._file_holds_another_model = window._file_is_no_project = False
        return
    elif _found_no_project(window, error):
        no_project = True
    elif not (isinstance(error, FileNotFoundError) and _project_file_is_gone(window)):
        return
    window._file_holds_another_model = another_model
    window._file_is_no_project = no_project
    if holds_earlier_analyses(window):
        window._file_may_lack_analyses = True


def note_open_error(window: "MainWindow", path: Path, error: BaseException) -> None:
    """Remember what ``error`` of opening the project ``path`` says about the analyses.

    Only when ``path`` is the file of the open project, which the window keeps after the error.
    """
    if is_open_project(window, path):
        note_file_error(window, error)


def reopening_drops_analyses(window: "MainWindow", path: Path, on_disk: LoadedProject) -> bool:
    """Whether taking ``on_disk``, just read from ``path``, would drop analyses of the window.

    Only when ``path`` is the file of the open project. The window then also remembers what the
    file says about them, so the questions fit and come again after Cancel.
    """
    held = window._loaded_project
    if held is None or not missing_analyses(window, on_disk) or not is_open_project(window, path):
        return False
    try:
        check_same_model(on_disk, held)
    except ProjectMismatchError as error:
        note_file_error(window, error)
    else:
        note_file_read(window, on_disk)
    return True


def is_open_project(window: "MainWindow", path: Path) -> bool:
    """Whether ``path`` names the file of the open project, also when that file is gone."""
    held = window._project_path
    if held is None:
        return False
    try:
        return path == held or _same_file(path, held)
    except OSError:  # one of them cannot be checked
        return False


def _found_no_project(window: "MainWindow", error: BaseException) -> bool:
    """Whether ``error`` tells that what has the name of the project file is no readable project.

    Two errors about a size can be about a project that was to be written, not about the file.
    """
    if isinstance(error, AnalysisTooLargeToStoreError):
        return False
    if isinstance(error, ArchiveTooLargeError):
        return _project_file_is_too_large(window, error)
    if isinstance(error, ProjectFileError):
        return True
    # The reader names a folder; the exports report it as a missing file. The path of the error
    # can be another one, such as the report file.
    return isinstance(error, (IsADirectoryError, FileNotFoundError)) and _is_no_file(window)


def _project_file_is_too_large(window: "MainWindow", error: ArchiveTooLargeError) -> bool:
    """Whether the project file itself is over the size limit of ``error``."""
    path = window._project_path
    if path is None or error.limit_bytes is None:
        return False
    try:
        with zipfile.ZipFile(path) as archive:
            return sum(entry.file_size for entry in archive.infolist()) > error.limit_bytes
    except (OSError, ValueError, NotImplementedError, zipfile.BadZipFile):
        return False


def _is_no_file(window: "MainWindow") -> bool:
    """Whether something else than a file, such as a folder, has the name of the project file."""
    path = window._project_path
    if path is None:
        return False
    try:
        return path_exists(path) and not path_is_file(path)
    except OSError:
        return False


def _project_file_is_gone(window: "MainWindow") -> bool:
    """Whether the project file is missing; the missing file of an error can be another one."""
    path = window._project_path
    if path is None:
        return False
    try:
        return not path_exists(path)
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


def save_as_question(window: "MainWindow", path: Path) -> str:
    """Return the question about saving when a save to the file ``path`` would be refused."""
    if window._file_is_no_project:
        if only_analyses_in_doubt(window):
            text = QCoreApplication.translate(
                "MainWindow",
                "The project file {name} can no longer be read as a project, so perhaps only this "
                "window still holds the analyses it lists. Save the project under another name to "
                "keep them?",
            )
        else:
            text = QCoreApplication.translate(
                "MainWindow",
                "The project {name} has unsaved changes, and its file can no longer be read as a "
                "project. Save the project under another name to keep the changes?",
            )
    elif only_analyses_in_doubt(window):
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
    """Ask "Unsaved changes" when a save to the file ``path`` would be refused.

    ``Save`` means here to go on with File > Save as, and the button says so.
    """
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Question)
    # A file name may contain "<": never read it as rich text.
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setWindowTitle(QCoreApplication.translate("MainWindow", "Unsaved changes"))
    box.setText(save_as_question(window, path))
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
