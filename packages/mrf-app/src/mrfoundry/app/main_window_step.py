"""STEP export of the main window: File > Export STEP.

The second block of :mod:`mrfoundry.app.main_window` moved to its own module, following the
pattern set by :mod:`mrfoundry.app.main_window_report`:

- Module-level functions that take the window as their first argument (``window: MainWindow``),
  not mixin classes. ``MainWindow`` is imported only for type checking, so there is no import
  cycle at run time, and mypy still checks every window attribute the functions use.
- ``MainWindow`` keeps its public members (``step_file_filters``, ``step_schema_for_filter``,
  ``has_step_solid``, ``export_step_dialog``, ``step_suggested_path``, ``step_output_path``,
  ``export_step``) as one-line members that call the functions here. Private helpers of the
  block live only here and are called directly.
- Inside the functions the window's own methods are still called through the window
  (``window.export_step(...)``, ``window._start_job(...)``).
- Translated texts keep the ``MainWindow`` translation context: every text is a literal
  ``QCoreApplication.translate("MainWindow", "...")`` call, which ``pyside6-lupdate`` reads, so
  the ``.ts`` files do not change.
- Constants of the block move with it and are re-exported from ``main_window``.
"""

import logging
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication

from mrfoundry.app import background_jobs
from mrfoundry.app.background_jobs import StepSchema
from mrfoundry.app.error_texts import (
    describe_error,
    describe_write_error,
    log_error,
    show_error_dialog,
)
from mrfoundry.app.file_suffix import file_stem, file_suffix
from mrfoundry.app.main_window_report import is_project_read_error
from mrfoundry.app.main_window_unsaved import (
    holds_earlier_analyses,
    note_file_error,
    note_file_read,
)
from mrfoundry.app.model_readers import STEP_SUFFIXES
from mrfoundry.project import LoadedProject

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_log = logging.getLogger(__name__)

STEP_EXPORT_SUFFIX: Final = ".step"
"""File name suffix added to an exported STEP file that has none of the STEP suffixes."""
STEP_EXPORT_NAME_SUFFIX: Final = "-export"
"""Added to the project name in the suggested STEP file name, so that the suggestion is not
the source CAD model, which often sits next to the project under the same stem."""

JOB_EXPORT_STEP: Final = "export_step"
"""File > Export STEP (a kind of background job, see ``MainWindow.job_finished``)."""


def step_file_filters(window: "MainWindow") -> list[str]:
    """Return the file dialog filters of exported STEP files: AP214 (the default), AP242."""
    return [
        QCoreApplication.translate("MainWindow", "STEP AP214 (*.step *.STEP *.stp *.STP)"),
        QCoreApplication.translate("MainWindow", "STEP AP242 (*.step *.STEP *.stp *.STP)"),
    ]


def step_schema_for_filter(window: "MainWindow", selected_filter: str) -> StepSchema:
    """Return the STEP schema of the selected file dialog filter (AP214 when unknown)."""
    return "AP242" if selected_filter == window.step_file_filters()[1] else "AP214"


def has_step_solid(window: "MainWindow") -> bool:
    """Whether the open project holds a STEP solid in its ``cad/`` folder."""
    loaded = window._loaded_project
    return loaded is not None and any(
        PurePosixPath(name).suffix.lower() in STEP_SUFFIXES for name in loaded.cad_files
    )


def export_step_dialog(window: "MainWindow") -> bool:
    """Ask for a STEP file and write the solid of the open project to it.

    Returns whether the export job started: ``False`` without a solid, when the dialog
    gives no file to write (``MainWindow._ask_save_path``) or while another job runs.
    """
    path = window._project_path
    if path is None or not window.has_step_solid or window.is_busy:
        return False
    schemas: list[StepSchema] = []

    def finalize(chosen: Path, selected_filter: str) -> Path:
        schemas.append(window.step_schema_for_filter(selected_filter))
        return window.step_output_path(chosen)

    output = window._ask_save_path(
        QCoreApplication.translate("MainWindow", "Export STEP"),
        window.step_suggested_path(path),
        window.step_file_filters(),
        finalize,
        partial(_show_step_export_error, window),
    )
    return output is not None and window.export_step(output, schemas[-1])


def step_suggested_path(project: Path) -> Path:
    """Return the suggested STEP file for ``project``: ``<project>-export.step``."""
    return project.with_name(file_stem(project) + STEP_EXPORT_NAME_SUFFIX + STEP_EXPORT_SUFFIX)


def step_output_path(target: Path) -> Path:
    """Return ``target`` with ``.step`` added unless it has one of the STEP suffixes.

    The suffix is compared without regard to case. A name that is just one of the STEP
    suffixes (``.step`` or ``.stp``, in any case, also in a folder) is kept as it is, although
    :func:`~mrfoundry.app.file_suffix.file_suffix` of such a dot-file name is empty.
    """
    if file_suffix(target).lower() in STEP_SUFFIXES or target.name.lower() in STEP_SUFFIXES:
        return target
    return target.with_name(target.name + STEP_EXPORT_SUFFIX)


def export_step(window: "MainWindow", output: Path, schema: StepSchema = "AP214") -> bool:
    """Write the solid of the open project to the STEP file ``output`` in a background job.

    This is ``mrf export-step`` with ``schema`` (``"AP214"`` or ``"AP242"``): the solid is
    read from the project file as saved, checked and written. The suffix ``.step`` is
    added when ``output`` has none of the STEP suffixes. The file dialog has already
    confirmed overwriting an existing file. Errors are shown in a message box; so is a
    project file replaced by another program after it was loaded (nothing is written).
    Returns whether the job started: ``False`` without a solid or while another job runs.
    """
    path = window._project_path
    held = window._loaded_project
    if path is None or held is None or not window.has_step_solid or window.is_busy:
        return False
    output = window.step_output_path(output)
    return window._start_job(
        JOB_EXPORT_STEP,
        partial(background_jobs.export_step, path, held, output, schema),
        on_success=partial(_on_step_written, window, output),
        on_failure=partial(_show_step_export_error, window, output, project=path),
    )


def _on_step_written(window: "MainWindow", output: Path, on_disk: object) -> None:
    """Say that ``output`` is written; ``on_disk`` is the project that the export has read."""
    assert isinstance(on_disk, LoadedProject)
    note_file_read(window, on_disk)
    window._job_done_message = QCoreApplication.translate(
        "MainWindow", "STEP file written: {file}"
    ).format(file=output.name)


def _show_step_export_error(
    window: "MainWindow", output: Path, error: BaseException, *, project: Path | None = None
) -> None:
    """Show why the STEP file ``output`` was not written.

    ``project`` is the project file the job read. When ``error`` came from reading it
    (:func:`~mrfoundry.app.main_window_report.is_project_read_error`), the text names the
    project, not the STEP file.
    """
    note_file_error(window, error)
    if project is not None and is_project_read_error(project, error):
        log_error(_log, f"project {project.name}", error)
        text = QCoreApplication.translate(
            "MainWindow", "The project {name} could not be opened:\n{reason}"
        ).format(name=project.name, reason=describe_error(error))
    else:
        log_error(_log, f"STEP file {output.name}", error)
        text = QCoreApplication.translate(
            "MainWindow", "The STEP file {name} could not be written:\n{reason}"
        ).format(
            name=output.name,
            reason=describe_write_error(
                error, output, window_holds_analyses=holds_earlier_analyses(window)
            ),
        )
    show_error_dialog(
        window, QCoreApplication.translate("MainWindow", "Cannot export STEP"), text, error
    )
