"""Analysis > Export parts list: the risers and the gating parts of the panels as a page.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern of
:mod:`mrfoundry.app.main_window_gating_page`. The page is
:func:`mrfoundry.report.parts_page.render_parts_page`, in English as the project report. It shows
what the panels "Risers" and "Gating system" hold at the moment of the export, saved to a file or
not.

Only complete lists are exported, as with File > Export STEP: a page without one of the parts, or
with a gap in a size, could be taken for the whole list by somebody who does not see the window. The
refusal names what is not complete.

The volume of a riser is that of its cylinders (:func:`mrfoundry.app.riser_rows.riser_volume_m3`).
The volume of a gating part is that of its solid, which a background job builds, because that loads
OCP. A part whose solid cannot be built is on the page with the reason in place of the volume. The
file is written on the GUI thread after the job, because a PDF has to be made there.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMessageBox

from mrfoundry.app.cli_gating import _same_file
from mrfoundry.app.cli_project_edit import _mold_top_text
from mrfoundry.app.error_texts import log_error, show_error_dialog
from mrfoundry.app.file_suffix import file_stem
from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingPart,
    GatingParts,
    IngatePart,
    RunnerPart,
    SpruePart,
    Vector3,
)
from mrfoundry.app.main_window_gating_page import _check_output as _check_as_gating_page
from mrfoundry.app.main_window_gating_page import _reason as _reason_of_gating_page
from mrfoundry.app.main_window_report import REPORT_SUFFIX
from mrfoundry.app.model_unit import unit_was_assumed
from mrfoundry.app.report_export import render_pdf_bytes, report_format, write_report_bytes
from mrfoundry.app.riser_rows import riser_volume_m3, unit_axis
from mrfoundry.core.risers import RiserSpec
from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY, build_versions
from mrfoundry.report.parts_page import ListedPart, ListedRiser, PartVolume, render_parts_page

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.workflow import StageReporter

__all__ = [
    "JOB_EXPORT_PARTS",
    "add_export_action",
    "export_parts_page",
    "export_parts_page_dialog",
    "retranslate_export_action",
    "update_export_action",
]

_log = logging.getLogger(__name__)

JOB_EXPORT_PARTS: Final = "export_parts"
"""The page of the parts is made (a kind of job, ``MainWindow.job_finished``)."""

_NAME_SUFFIX: Final = "-parts"
"""Added to the project name in the suggested file name, so that it is not that of the report."""

_SECTION_NOTE: Final = (
    "the width is that of the base, the wide side of the section. A draft makes the section "
    "narrower along the direction of the height. "
)


class _OutputIsListFileError(ValueError):
    """The output is a file the risers or the gating parts were opened from or saved to."""


# -- the menu entry ----------------------------------------------------------------------


def add_export_action(window: MainWindow) -> None:
    """Add the entry to the Analysis menu, and keep it in line with the panels."""
    action = window.export_parts_action = QAction(window)
    action.triggered.connect(lambda _checked=False: window.export_parts_page_dialog())
    window.analysis_menu.addAction(action)
    # Its tool tip says why it is disabled: not every style shows the status tip of such an entry.
    window.analysis_menu.setToolTipsVisible(True)

    def update() -> None:
        update_export_action(window)

    window.riser_panel.drawing_changed.connect(update)
    window.gating_parts_panel.parts_changed.connect(update)
    # No signal tells that a gating part without any value was added or deleted.
    window.analysis_menu.aboutToShow.connect(update)


def retranslate_export_action(window: MainWindow) -> None:
    """Set the texts of the entry in the current language."""
    window.export_parts_action.setText(
        QCoreApplication.translate("MainWindow", "Export parts &list...")
    )
    _show_tip(window)


def update_export_action(window: MainWindow) -> None:
    """Enable the entry while a project is open, a list has an entry and no job runs."""
    if window._closed:
        return
    window.export_parts_action.setEnabled(_can_export(window))
    _show_tip(window)


def _has_entries(window: MainWindow) -> bool:
    """Whether a panel holds something, complete or not: an incomplete list gets a message."""
    return bool(window.riser_panel.forms or window.gating_parts_panel.forms)


def _can_export(window: MainWindow) -> bool:
    return (
        window._project_path is not None
        and window._import_result is not None
        and not window.is_busy
        and _has_entries(window)
    )


def _show_tip(window: MainWindow) -> None:
    """Say what the entry does, or why it is not available."""
    if window._project_path is None:
        tip = QCoreApplication.translate(
            "MainWindow", "Not available: the parts list needs an open project"
        )
    elif not _has_entries(window):
        tip = QCoreApplication.translate(
            "MainWindow",
            "Not available: the panels Risers and Gating system are both empty",
        )
    else:
        tip = QCoreApplication.translate(
            "MainWindow",
            "Write the risers and the parts of the gating system with their sizes, positions and "
            "volumes to an HTML or PDF file",
        )
    window.export_parts_action.setStatusTip(tip)
    window.export_parts_action.setToolTip(tip)


# -- the export --------------------------------------------------------------------------


def export_parts_page_dialog(window: MainWindow) -> bool:
    """Ask for an HTML or PDF file and write the lists of both panels to it.

    Returns whether the job started: ``False`` without an entry in a list, while a job runs, when a
    riser or a part is not complete (a message names it), and when the dialog gives no file to write
    (``MainWindow._ask_save_path``).
    """
    project = window._project_path
    if project is None or not _can_export(window) or _refuse_incomplete(window):
        return False
    suggested = project.with_name(file_stem(project) + _NAME_SUFFIX + REPORT_SUFFIX)
    output = window._ask_save_path(
        QCoreApplication.translate("MainWindow", "Export parts list"),
        suggested,
        window.report_file_filters(),
        lambda chosen, selected_filter: window.report_output_path(
            chosen, selected_filter, suggested.name
        ),
        partial(_show_error, window),
    )
    return output is not None and window.export_parts_page(output)


def export_parts_page(window: MainWindow, output: Path) -> bool:
    """Write the lists of both panels to ``output``; return whether the job started.

    The format follows the suffix of ``output`` (``.pdf`` is PDF, anything else HTML). An existing
    file is replaced, which the file dialog has confirmed, but never a project or the file of the
    risers, of the gating parts or of the gating inputs. After an error, which is shown, the old
    file is still there. The page has the lists of this moment, also when they change during the
    job.
    """
    if not _can_export(window) or _refuse_incomplete(window):
        return False
    try:
        _check_output(window, output)
    except Exception as error:
        _show_error(window, output, error)
        return False
    for_print = report_format(output) == "pdf"
    return window._start_job(
        JOB_EXPORT_PARTS,
        _page_job(window, for_print=for_print),
        on_success=partial(_write, window, output, for_print),
        on_failure=partial(_show_error, window, output),
    )


def _refuse_incomplete(window: MainWindow) -> bool:
    """Whether a riser or a part is not complete; the message then names it."""
    panels = (window.riser_panel, window.gating_parts_panel)
    texts = [panel.status_text() for panel in panels if not panel.is_complete]
    if not texts:
        return False
    texts.append(
        QCoreApplication.translate(
            "MainWindow",
            "The parts list is exported only when every riser and every part of the gating system "
            "is complete.",
        )
    )
    QMessageBox.warning(
        window,
        QCoreApplication.translate("MainWindow", "Cannot export parts list"),
        "\n\n".join(texts),
    )
    return True


def _page_job(window: MainWindow, *, for_print: bool) -> partial[str]:
    """What makes the page in the background, with everything it needs from the window."""
    loaded, imported = window._loaded_project, window._import_result
    assert loaded is not None
    assert imported is not None
    reference = loaded.project.casting_model
    assert reference is not None
    orientation = window.mold_orientation
    versions = build_versions()
    render = partial(
        render_parts_page,
        project_name=loaded.project.name,
        model_path=reference.path,
        model_sha256=imported.sha256,
        model_length_unit=imported.source_unit,
        model_scale_to_m=imported.scale_to_m,
        model_unit_assumed=unit_was_assumed(loaded, imported),
        mold_top=None if orientation is None else _mold_top_text(orientation),
        listed_at=datetime.now(UTC),
        build_commit=versions[BUILD_COMMIT_KEY],
        app_version=versions[APP_VERSION_KEY],
        for_print=for_print,
    )
    return partial(
        _make_page, render, window.riser_panel.riser_specs(), window.gating_parts_panel.parts()
    )


def _make_page(
    render: partial[str],
    specs: Sequence[RiserSpec],
    parts: GatingParts,
    _report_stage: StageReporter,
) -> str:
    """Build the solids of ``parts`` for their volumes and return the page (background thread)."""
    return render([ListedRiser(spec, _riser_volume(spec)) for spec in specs], _listed(parts))


def _write(window: MainWindow, output: Path, for_print: bool, page: object) -> None:
    """Write the page of the job, on the GUI thread: see ``main_window_report`` about a PDF."""
    assert isinstance(page, str)
    try:
        _check_output(window, output)  # again: a list may have been saved there meanwhile
        content = (
            render_pdf_bytes(page, subject="the PDF file") if for_print else page.encode("utf-8")
        )
        write_report_bytes(output, content, error_prefix="")
    except Exception as error:
        window._job_handler_failed = True
        _show_error(window, output, error)
        return
    window._job_done_message = QCoreApplication.translate(
        "MainWindow", "Parts list written: {file}"
    ).format(file=output.name)


# -- the rows ----------------------------------------------------------------------------


def _riser_volume(spec: RiserSpec) -> PartVolume:
    volume_m3 = riser_volume_m3(spec)
    if not (math.isfinite(volume_m3) and volume_m3 > 0.0):
        return PartVolume(None, "the sizes are far outside those of a riser")
    return PartVolume(volume_m3)


def _part_volume(part: GatingPart) -> PartVolume:
    # Imported here: it loads OCP (about a second), which is why this runs in the job.
    from mrfoundry.app.step_export import gating_part_volume_m3

    try:
        return PartVolume(gating_part_volume_m3(part))
    except (ValueError, RuntimeError) as error:
        log_error(_log, f"the solid of the {part.kind} for the parts list", error)
        return PartVolume(None, f"the solid cannot be built ({error})")


def _listed(parts: GatingParts) -> list[ListedPart]:
    """The rows of the gating parts, in the order of the panel."""
    listed = []
    if parts.sprue is not None:
        listed.append(_listed_sprue(parts.sprue))
    if parts.runner is not None:
        listed.append(_listed_runner(parts.runner))
    listed += [_listed_ingate(number, part) for number, part in enumerate(parts.ingates, start=1)]
    if parts.filter is not None:
        listed.append(_listed_filter(parts.filter))
    return listed


def _listed_sprue(part: SpruePart) -> ListedPart:
    return ListedPart(
        name="Sprue",
        lengths_m=[
            ("Diameter at the top", part.top_d_m),
            ("Diameter at the bottom", part.bottom_d_m),
            ("Height along the axis", part.height_m),
        ],
        points_m=[("Center of the bottom", part.bottom_m)],
        directions=[("Axis from the bottom to the top", _unit(part.axis))],
        volume=_part_volume(part),
    )


def _listed_runner(part: RunnerPart) -> ListedPart:
    return ListedPart(
        name="Runner",
        lengths_m=[("Width of the base", part.width_m), ("Height", part.height_m)],
        angles_rad=[("Draft of each side", part.draft_angle_rad)],
        points_m=[
            (f"Point {number} of the line", point_m)
            for number, point_m in enumerate(part.points_m, start=1)
        ],
        directions=[("Direction of the height", _unit(part.up))],
        volume=_part_volume(part),
        note="Runner: " + _SECTION_NOTE + "The line runs in the middle of the base.",
    )


def _listed_ingate(number: int, part: IngatePart) -> ListedPart:
    return ListedPart(
        name=f"Ingate {number}",
        lengths_m=[
            ("Width of the base", part.width_m),
            ("Height", part.height_m),
            ("Length inside the runner", part.runner_overlap_m),
            ("Length inside the casting", part.casting_overlap_m),
        ],
        angles_rad=[("Draft of each side", part.draft_angle_rad)],
        points_m=[
            ("Point on the runner", part.runner_point_m),
            ("Point on the casting", part.casting_point_m),
        ],
        directions=[("Direction of the height", _unit(part.up))],
        volume=_part_volume(part),
        note="Ingate: "
        + _SECTION_NOTE
        + "Both points are in the middle of the base. The ingate goes past them "
        "by the lengths inside the runner and the casting, which its volume includes. Only the "
        "part of the direction of the height that is perpendicular to the ingate counts.",
    )


def _listed_filter(part: FilterPart) -> ListedPart:
    return ListedPart(
        name="Filter",
        lengths_m=[
            ("Width of the face", part.face_width_m),
            ("Height of the face", part.face_height_m),
            ("Thickness", part.thickness_m),
        ],
        points_m=[("Center of the box", part.center_m)],
        directions=[
            ("Direction of the metal", _unit(part.direction)),
            ("Direction of the face height", _unit(part.up)),
        ],
        volume=_part_volume(part),
        note="Filter: the volume is that of the whole box. Nothing is cut out of the runner "
        "around it. Only the part of the direction of the face height that is perpendicular to the "
        "direction of the metal counts.",
    )


def _unit(vector: Vector3) -> Vector3:
    """``vector`` with length 1; the panel accepts a direction of any length but zero."""
    unit = unit_axis(vector)
    assert unit is not None  # the panel holds no complete part with a zero vector
    return unit


# -- errors ------------------------------------------------------------------------------


def _check_output(window: MainWindow, output: Path) -> None:
    """Refuse to replace a project or a file of one of the lists, also through a link."""
    _check_as_gating_page(window, output)
    for path in (window.riser_panel.path, window.gating_parts_panel.path):
        if path is not None and _same_file(output, path):
            raise _OutputIsListFileError(
                f"the output must differ from the file of a list: {output}"
            )


def _show_error(window: MainWindow, output: Path, error: BaseException) -> None:
    log_error(_log, f"parts list {output.name}", error)
    if isinstance(error, _OutputIsListFileError):
        reason = QCoreApplication.translate(
            "MainWindow",
            "The output file must differ from the file of the risers and from the file of the "
            "gating system.",
        )
    else:
        reason = _reason_of_gating_page(output, error)
    text = QCoreApplication.translate(
        "MainWindow", "The parts list {name} could not be written:\n{reason}"
    ).format(name=output.name, reason=reason)
    show_error_dialog(
        window,
        QCoreApplication.translate("MainWindow", "Cannot export parts list"),
        text,
        error,
    )
