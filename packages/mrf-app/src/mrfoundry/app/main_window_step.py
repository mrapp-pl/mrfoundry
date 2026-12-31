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
from collections.abc import Sequence
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox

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
from mrfoundry.core.risers import RiserSpec
from mrfoundry.project import CAD_DIR, LoadedProject

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_log = logging.getLogger(__name__)

STEP_EXPORT_SUFFIX: Final = ".step"
"""File name suffix added to an exported STEP file that has none of the STEP suffixes."""
STEP_EXPORT_NAME_SUFFIX: Final = "-export"
"""Added to the project name in the suggested STEP file name, so that the suggestion is not
the source CAD model, which often sits next to the project under the same stem."""

STEP_RISERS_NAME_SUFFIX: Final = "-with-risers"
STEP_RISERS_ONLY_NAME_SUFFIX: Final = "-risers"
"""As :data:`STEP_EXPORT_NAME_SUFFIX`, for the casting with its risers and for the risers alone, so
that no suggestion is the file of another export."""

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


def casting_solid(window: "MainWindow") -> str | None:
    """Return the archive path of the solid made from the STEP casting model, if it is stored.

    ``cad/`` may hold other solids, also in a project from an STL file: ``mrf risers`` stores risers
    there. They are not the casting, so risers must not be fused with them.
    """
    loaded = window._loaded_project
    model = None if loaded is None else loaded.project.casting_model
    if loaded is None or model is None or not _is_step(model.path):
        return None
    name = f"{CAD_DIR}{PurePosixPath(model.path).name}"
    return name if name in loaded.cad_files else None


def _is_step(name: str) -> bool:
    return PurePosixPath(name).suffix.lower() in STEP_SUFFIXES


def update_step_action(window: "MainWindow") -> None:
    """Enable File > Export STEP when there is a solid or a complete riser to write.

    The panel tells every change of its complete risers (``RiserPanel.risers_changed``), but not
    that a riser without its values was added. So such a riser alone does not enable the action.
    """
    window.export_step_action.setEnabled(
        window._loaded_project is not None
        and not window.is_busy
        and (window.has_step_solid or bool(window.riser_panel.riser_specs()))
    )


def export_step_dialog(window: "MainWindow") -> bool:
    """Ask for a STEP file and write the solid of the open project to it.

    When the panel Risers holds risers, the user is asked first whether the file gets them too. For
    a project without a solid of the casting it gets the risers alone, and the question says why.
    The risers are those of the panel at this moment, saved to a file or not.

    Returns whether the export job started: ``False`` without a solid and a complete riser, when the
    user cancels, when a riser to export is not complete (a message names it), when the dialog
    gives no file to write (``MainWindow._ask_save_path``) or while another job runs.
    """
    path = window._project_path
    specs = window.riser_panel.riser_specs()
    if path is None or window.is_busy or not (window.has_step_solid or specs):
        return False
    suggested = window.step_suggested_path(path)
    risers: tuple[RiserSpec, ...] = ()
    if specs or not window.riser_panel.is_complete:
        with_risers = _ask_about_risers(window)
        if with_risers is None:
            return False
        if with_risers:
            if not window.riser_panel.is_complete:
                _show_risers_not_complete(window)
                return False
            risers = specs
            fused = casting_solid(window) is not None
            ending = STEP_RISERS_NAME_SUFFIX if fused else STEP_RISERS_ONLY_NAME_SUFFIX
            suggested = path.with_name(file_stem(path) + ending + STEP_EXPORT_SUFFIX)
    schemas: list[StepSchema] = []

    def finalize(chosen: Path, selected_filter: str) -> Path:
        schemas.append(window.step_schema_for_filter(selected_filter))
        return window.step_output_path(chosen)

    output = window._ask_save_path(
        QCoreApplication.translate("MainWindow", "Export STEP"),
        suggested,
        window.step_file_filters(),
        finalize,
        partial(_show_step_export_error, window),
    )
    return output is not None and window.export_step(output, schemas[-1], risers)


def _ask_about_risers(window: "MainWindow") -> bool | None:
    """Ask whether the file gets the risers of the panel; ``None`` when the user cancels.

    Without a solid of the casting the file gets the risers alone, and the question says why. The
    only other choice is then a solid of another kind that the project holds, if there is one.
    """
    if casting_solid(window) is None:
        question = _no_solid_text(window)
        with_text = QCoreApplication.translate("MainWindow", "Export the risers alone")
        without_text = QCoreApplication.translate("MainWindow", "Export the stored solid")
    else:
        question = QCoreApplication.translate(
            "MainWindow",
            "Export the casting with the risers of the panel Risers? They are fused with the "
            "casting into one solid.",
        )
        with_text = QCoreApplication.translate("MainWindow", "With risers")
        without_text = QCoreApplication.translate("MainWindow", "Without risers")
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Question)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setWindowTitle(QCoreApplication.translate("MainWindow", "Export STEP"))
    box.setText(f"{question}\n\n{window.riser_panel.status_text()}")
    with_button = box.addButton(with_text, QMessageBox.ButtonRole.AcceptRole)
    without_button = None
    if window.has_step_solid:
        without_button = box.addButton(without_text, QMessageBox.ButtonRole.ActionRole)
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setEscapeButton(cancel_button)
    box.setDefaultButton(with_button)
    box.exec()
    clicked = box.clickedButton()
    if clicked is with_button:
        return True
    return False if without_button is not None and clicked is without_button else None


def _no_solid_text(window: "MainWindow") -> str:
    """Say why the file gets the risers alone: the open project has no solid of the casting."""
    loaded = window._loaded_project
    model = None if loaded is None else loaded.project.casting_model
    if model is not None and _is_step(model.path):
        return QCoreApplication.translate(
            "MainWindow",
            "The project does not hold the solid of its STEP model, so the file will hold the "
            "risers alone, without the casting.",
        )
    return QCoreApplication.translate(
        "MainWindow",
        "The casting model is not a STEP file, so the project holds only its surface and not its "
        "solid. The file will hold the risers alone, without the casting.",
    )


def _show_risers_not_complete(window: "MainWindow") -> None:
    """Say that nothing is written, and which risers of the panel are not complete."""
    needed = QCoreApplication.translate(
        "MainWindow", "The risers are exported only when every riser is complete."
    )
    QMessageBox.warning(
        window,
        QCoreApplication.translate("MainWindow", "Cannot export STEP"),
        f"{window.riser_panel.status_text()}\n\n{needed}",
    )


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


def export_step(
    window: "MainWindow",
    output: Path,
    schema: StepSchema = "AP214",
    risers: Sequence[RiserSpec] = (),
) -> bool:
    """Write the solid of the open project to the STEP file ``output`` in a background job.

    This is ``mrf export-step`` with ``schema`` (``"AP214"`` or ``"AP242"``): the solid is
    read from the project file as saved, checked and written. The suffix ``.step`` is
    added when ``output`` has none of the STEP suffixes. The file dialog has already
    confirmed overwriting an existing file. Errors are shown in a message box; so is a
    project file replaced by another program after it was loaded (nothing is written).
    With ``risers`` this is ``mrf risers -o``: they are fused with the solid of the casting
    (:func:`casting_solid`), or written alone (``--risers-only``) when the project has none.
    Returns whether the job started: ``False`` without a solid and risers or while another job runs.
    """
    path = window._project_path
    held = window._loaded_project
    casting = casting_solid(window)
    if path is None or held is None or window.is_busy or not (window.has_step_solid or risers):
        return False
    output = window.step_output_path(output)
    job = partial(background_jobs.export_step, path, held, output, schema)
    if risers:
        job = partial(job, risers=tuple(risers), casting=casting)
    return window._start_job(
        JOB_EXPORT_STEP,
        job,
        on_success=partial(_on_step_written, window, output, len(risers), casting is not None),
        on_failure=partial(_show_step_export_error, window, output, project=path),
    )


def _on_step_written(
    window: "MainWindow", output: Path, risers: int, fused: bool, on_disk: object
) -> None:
    """Say that ``output`` is written, with how many ``risers`` and whether they are ``fused``.

    ``on_disk`` is the project that the export has read.
    """
    assert isinstance(on_disk, LoadedProject)
    note_file_read(window, on_disk)
    if not risers:
        text = QCoreApplication.translate("MainWindow", "STEP file written: {file}")
    elif fused:
        text = QCoreApplication.translate(
            "MainWindow", "STEP file written: {file} (risers: {count}, fused with the casting)"
        )
    else:
        text = QCoreApplication.translate(
            "MainWindow", "STEP file written: {file} (risers: {count}, without the casting)"
        )
    window._job_done_message = text.format(file=output.name, count=risers)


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
