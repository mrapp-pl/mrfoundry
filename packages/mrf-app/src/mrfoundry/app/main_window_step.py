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
from PySide6.QtWidgets import QDialog, QMessageBox

from mrfoundry.app import background_jobs
from mrfoundry.app.background_jobs import StepSchema, StepWithGating
from mrfoundry.app.error_texts import (
    describe_error,
    describe_write_error,
    gating_part_name,
    log_error,
    show_error_dialog,
)
from mrfoundry.app.file_suffix import file_stem, file_suffix
from mrfoundry.app.gating_part_record import GatingParts
from mrfoundry.app.main_window_report import is_project_read_error
from mrfoundry.app.main_window_unsaved import (
    holds_earlier_analyses,
    note_file_error,
    note_file_read,
)
from mrfoundry.app.model_readers import STEP_SUFFIXES
from mrfoundry.app.step_contents_dialog import StepContentsDialog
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
STEP_GATING_NAME_SUFFIX: Final = "-gating"
STEP_RISERS_GATING_NAME_SUFFIX: Final = "-risers-and-gating"
"""The same with the parts of the gating system, after ``-with`` when the file has the casting."""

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
    """Enable File > Export STEP when there is a solid, a complete riser or a complete part.

    The panels tell every change of what is complete (``RiserPanel.risers_changed``,
    ``GatingPartsPanel.parts_changed``), but not that a riser or a part without its values was
    added. So such a one alone does not enable the action.
    """
    window.export_step_action.setEnabled(
        window._loaded_project is not None
        and not window.is_busy
        and (
            window.has_step_solid
            or bool(window.riser_panel.riser_specs())
            or not window.gating_parts_panel.parts().is_empty
        )
    )


def export_step_dialog(window: "MainWindow") -> bool:
    """Ask for a STEP file and write the solid of the open project to it.

    When the panel Risers or the panel Gating system holds something, the user is asked first
    whether the file gets that too. For a project without a solid of the casting it gets only what
    is added, and the question says why. What is written is what the panels hold at this moment,
    saved to a file or not.

    Returns whether the export job started: ``False`` without anything complete to write, when the
    user cancels, when a riser or a part to export is not complete (a message names it), when the
    dialog gives no file to write (``MainWindow._ask_save_path``) or while another job runs.
    """
    path = window._project_path
    specs = window.riser_panel.riser_specs()
    parts = window.gating_parts_panel.parts()
    if path is None or window.is_busy or not (window.has_step_solid or specs or not parts.is_empty):
        return False
    has_risers = bool(specs) or not window.riser_panel.is_complete
    with_risers: bool | None = False
    with_gating = False
    if window.gating_parts_panel.forms:
        contents = _ask_about_contents(window, has_risers)
        if contents is None:
            return False
        with_risers, with_gating = contents
    elif has_risers:
        with_risers = _ask_about_risers(window)
        if with_risers is None:
            return False
    if with_risers and not window.riser_panel.is_complete:
        _show_risers_not_complete(window)
        return False
    if with_gating and not window.gating_parts_panel.is_complete:
        _show_gating_not_complete(window)
        return False
    risers = specs if with_risers else ()
    gating = parts if with_gating else None
    suggested = window.step_suggested_path(path)
    ending = _name_ending(bool(risers), gating is not None, casting_solid(window) is not None)
    if ending:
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
    return output is not None and window.export_step(output, schemas[-1], risers, gating)


def _name_ending(risers: bool, gating: bool, casting: bool) -> str:
    """What the suggested file name gets for the added bodies; empty without any."""
    if not gating:
        if not risers:
            return ""
        return STEP_RISERS_NAME_SUFFIX if casting else STEP_RISERS_ONLY_NAME_SUFFIX
    added = STEP_RISERS_GATING_NAME_SUFFIX if risers else STEP_GATING_NAME_SUFFIX
    return f"-with{added}" if casting else added


def _ask_about_contents(window: "MainWindow", has_risers: bool) -> tuple[bool, bool] | None:
    """Ask whether the file gets the risers and the gating system; ``None`` when canceled."""
    dialog = StepContentsDialog(
        window,
        no_casting="" if casting_solid(window) is not None else _no_casting_text(window),
        risers=window.riser_panel.status_text() if has_risers else None,
        gating=window.gating_parts_panel.status_text(),
        has_solid=window.has_step_solid,
    )
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.with_risers, dialog.with_gating
    finally:
        dialog.deleteLater()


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


def _no_casting_text(window: "MainWindow") -> str:
    """As :func:`_no_solid_text`, for a file that can get the gating system too."""
    loaded = window._loaded_project
    model = None if loaded is None else loaded.project.casting_model
    if model is not None and _is_step(model.path):
        return QCoreApplication.translate(
            "MainWindow",
            "The project does not hold the solid of its STEP model, so the file will not hold the "
            "casting. What should it hold?",
        )
    return QCoreApplication.translate(
        "MainWindow",
        "The casting model is not a STEP file, so the project holds only its surface and not its "
        "solid. The file will not hold the casting. What should it hold?",
    )


def _show_gating_not_complete(window: "MainWindow") -> None:
    """Say that nothing is written, and which parts of the gating system are not complete."""
    needed = QCoreApplication.translate(
        "MainWindow", "The gating system is exported only when every part is complete."
    )
    QMessageBox.warning(
        window,
        QCoreApplication.translate("MainWindow", "Cannot export STEP"),
        f"{window.gating_parts_panel.status_text()}\n\n{needed}",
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
    gating: GatingParts | None = None,
) -> bool:
    """Write the solid of the open project to the STEP file ``output`` in a background job.

    This is ``mrf export-step`` with ``schema`` (``"AP214"`` or ``"AP242"``): the solid is
    read from the project file as saved, checked and written. The suffix ``.step`` is
    added when ``output`` has none of the STEP suffixes. The file dialog has already
    confirmed overwriting an existing file. Errors are shown in a message box; so is a
    project file replaced by another program after it was loaded (nothing is written).
    With ``risers`` this is ``mrf risers -o``: they are fused with the solid of the casting
    (:func:`casting_solid`), or written alone (``--risers-only``) when the project has none.
    The parts ``gating`` are written beside them, each as a separate solid; a message after the
    export says so.
    Returns whether the job started: ``False`` without anything to write or while another job runs.
    """
    path = window._project_path
    held = window._loaded_project
    casting = casting_solid(window)
    if path is None or held is None or window.is_busy:
        return False
    if not (window.has_step_solid or risers or gating is not None):
        return False
    output = window.step_output_path(output)
    job = partial(background_jobs.export_step, path, held, output, schema)
    if risers or gating is not None:
        job = partial(job, risers=tuple(risers), casting=casting, gating=gating)
    return window._start_job(
        JOB_EXPORT_STEP,
        job,
        on_success=partial(
            _on_step_written, window, output, len(risers), casting is not None, gating
        ),
        on_failure=partial(_show_step_export_error, window, output, project=path),
    )


def _on_step_written(
    window: "MainWindow",
    output: Path,
    risers: int,
    fused: bool,
    gating: GatingParts | None,
    result: object,
) -> None:
    """Say that ``output`` is written, with how many ``risers`` and whether they are ``fused``.

    That is, whether the file has the casting. What it says about the parts ``gating`` is too long
    for the status bar and stands in a message. ``result`` is what the job returned.
    """
    groups: tuple[tuple[str, ...], ...] = ()
    if isinstance(result, StepWithGating):
        on_disk, groups = result.project, result.groups
    else:
        assert isinstance(result, LoadedProject)
        on_disk = result
    note_file_read(window, on_disk)
    if gating is not None:
        window._job_done_message = QCoreApplication.translate(
            "MainWindow",
            "STEP file written: {file} (parts of the gating system: {count}, separate solids)",
        ).format(file=output.name, count=_part_count(gating))
        _show_gating_written(window, output, risers, fused, gating, groups)
        return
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


def _part_count(gating: GatingParts) -> int:
    single = (gating.sprue, gating.runner, gating.filter)
    return len(gating.ingates) + sum(part is not None for part in single)


def _show_gating_written(
    window: "MainWindow",
    output: Path,
    risers: int,
    casting: bool,
    gating: GatingParts,
    groups: tuple[tuple[str, ...], ...],
) -> None:
    """Say what ``output`` holds: which bodies are fused, and what was not cut or not checked.

    Several ``groups`` of connected parts have a gap between them, which is a warning.
    """
    if casting and risers:
        holds = QCoreApplication.translate(
            "MainWindow",
            "{file} holds the casting fused with the risers (risers: {risers}) and the gating "
            "system (parts: {count}).",
        )
    elif casting:
        holds = QCoreApplication.translate(
            "MainWindow", "{file} holds the casting and the gating system (parts: {count})."
        )
    elif risers:
        holds = QCoreApplication.translate(
            "MainWindow",
            "{file} holds the risers (risers: {risers}) and the gating system (parts: {count}), "
            "without the casting.",
        )
    else:
        holds = QCoreApplication.translate(
            "MainWindow",
            "{file} holds the gating system (parts: {count}), without the casting.",
        )
    texts = [holds.format(file=output.name, risers=risers, count=_part_count(gating))]
    has_gap = len(groups) > 1
    if has_gap:
        listed = "; ".join(f"({', '.join(map(gating_part_name, group))})" for group in groups)
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "Not all parts are connected. These groups do not touch each other, or only along "
                "a line or at a point: {groups}. Check the points and the sizes in the panel "
                "Gating system.",
            ).format(groups=listed)
        )
    texts.append(
        QCoreApplication.translate(
            "MainWindow",
            "Each part of the gating system is a separate solid, not fused with anything. Where "
            "two solids overlap, both hold the common volume, so the sum of the volumes counts it "
            "twice.",
        )
    )
    if gating.filter is not None and gating.runner is not None:
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "The filter is a box, and nothing is cut out of the runner around it.",
            )
        )
    if not casting:
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "It was not checked whether the gating system touches the casting, because the "
                "project does not hold the solid of the casting.",
            )
        )
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Warning if has_gap else QMessageBox.Icon.Information)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setWindowTitle(QCoreApplication.translate("MainWindow", "Export STEP"))
    box.setText("\n\n".join(texts))
    box.exec()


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
