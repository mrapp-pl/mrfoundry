"""The questions and the save of the sheet that the windows of the simulation share.

:mod:`mrfoundry.app.solidification_dialog` has one run and
:mod:`mrfoundry.app.solidification_list_window` a list of them. Both save the sheet of a run with
:func:`save_sheet` and ask with :func:`may_replace` and :func:`may_open_changed`. The texts are in
the ``SolidificationDialog`` context.
"""

from __future__ import annotations

import errno
import logging
import os
from pathlib import Path
from typing import Final

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from mrfoundry.app.error_texts import log_error, plain_box_text, show_error_dialog
from mrfoundry.app.file_suffix import file_stem, file_suffix
from mrfoundry.app.path_checks import path_is_dir
from mrfoundry.app.solidification_dialog_texts import sheet_error_reason
from mrfoundry.app.solidification_job import SolidificationEstimate, SolidificationOutcome
from mrfoundry.app.solidification_sheet import write_solidification_sheet

__all__ = ["may_open_changed", "may_replace", "save_sheet"]

_log = logging.getLogger(__name__)

_SHEET_NAME_END: Final = "-sheet"
"""Added to the name of the results file, so that the sheet does not get the name of the report."""
_HTML_SUFFIX: Final = ".html"
_PDF_SUFFIX: Final = ".pdf"
_SHEET_SUFFIXES: Final = (_HTML_SUFFIX, ".htm", _PDF_SUFFIX)


def may_replace(parent: QWidget, path: Path) -> bool:
    """Ask whether the file ``path`` may be replaced."""
    answer = QMessageBox.question(
        parent,
        QCoreApplication.translate("SolidificationDialog", "Replace file"),
        plain_box_text(
            QCoreApplication.translate(
                "SolidificationDialog",
                "{name} already exists in the folder {folder}. Do you want to replace it?",
            ).format(name=path.name, folder=path.parent)
        ),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


def may_open_changed(parent: QWidget, results: Path) -> bool:
    """Ask whether to open a results file that was changed after the run that wrote it."""
    answer = QMessageBox.question(
        parent,
        QCoreApplication.translate("SolidificationDialog", "Results file changed"),
        plain_box_text(
            QCoreApplication.translate(
                "SolidificationDialog",
                "The results file {name} was changed after this simulation. It may hold "
                "another simulation than the one that this window shows. Open it anyway?",
            ).format(name=results.name)
        ),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.Yes,  # it only opens a file
    )
    return answer == QMessageBox.StandardButton.Yes


def save_sheet(
    parent: QWidget, outcome: SolidificationOutcome, estimate: SolidificationEstimate
) -> Path | None:
    """Ask for an HTML or PDF file and write the sheet of a run to it; an error is shown.

    Returns the file, or ``None`` when none was written. Asks before a file is replaced, once it is
    known that it may be: the files of the run never are.
    """
    output = _ask_sheet_path(parent, outcome)
    if output is None:
        return None
    try:
        try:
            write_solidification_sheet(outcome, estimate, output)
        except FileExistsError:
            if path_is_dir(output):
                reason = os.strerror(errno.EISDIR)
                raise IsADirectoryError(errno.EISDIR, reason, str(output)) from None
            if not may_replace(parent, output):
                return None
            write_solidification_sheet(outcome, estimate, output, overwrite=True)
    except Exception as error:
        _show_sheet_error(parent, output, error)
        return None
    return output


def _ask_sheet_path(parent: QWidget, outcome: SolidificationOutcome) -> Path | None:
    """The file to write, with a suffix that tells its format; ``None`` when canceled.

    The system dialog does not ask about a file that exists: :func:`save_sheet` does.
    """
    results = outcome.results or outcome.requested_results
    suggested = results.with_name(file_stem(results) + _SHEET_NAME_END + _HTML_SUFFIX)
    filters = (
        QCoreApplication.translate("SolidificationDialog", "HTML files (*.html)"),
        QCoreApplication.translate("SolidificationDialog", "PDF files (*.pdf)"),
    )
    name, selected = QFileDialog.getSaveFileName(
        parent,
        QCoreApplication.translate("SolidificationDialog", "Save the sheet of the simulation"),
        str(suggested),
        ";;".join(filters),
        options=QFileDialog.Option.DontConfirmOverwrite,
    )
    if not name:
        return None
    path, is_pdf = Path(name), selected == filters[1]
    if file_suffix(path).lower() not in _SHEET_SUFFIXES:
        return path.with_name(path.name + (_PDF_SUFFIX if is_pdf else _HTML_SUFFIX))
    if is_pdf and path.name == suggested.name:  # only the type was changed
        return path.with_name(file_stem(path) + _PDF_SUFFIX)
    return path


def _show_sheet_error(parent: QWidget, output: Path, error: Exception) -> None:
    log_error(_log, f"sheet of the solidification simulation {output.name}", error)
    text = QCoreApplication.translate(
        "SolidificationDialog", "The sheet {name} could not be written:\n{reason}"
    ).format(name=output.name, reason=sheet_error_reason(error))
    title = QCoreApplication.translate("SolidificationDialog", "Cannot save the sheet")
    show_error_dialog(parent, title, text, error)
