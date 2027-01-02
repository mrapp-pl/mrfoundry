"""Texts of the title bar, the status bar and the 3D view of the main window.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_save_as` and :mod:`mrfoundry.app.main_window_help`:
module-level functions that take the window as their first argument, ``MainWindow`` imported
only for type checking, one-line members in ``MainWindow`` that call the functions here, and
translated texts in the ``MainWindow`` context as literal
``QCoreApplication.translate("MainWindow", "...")`` calls.

The functions only build the texts from the state of the window; ``MainWindow`` and the modules
of its other blocks show them. ``APP_NAME`` and ``format_elapsed``, defined in
:mod:`mrfoundry.app.main_window`, are looked up there when a function runs, because that module
imports this one. So are the ``JOB_*`` keys of :mod:`mrfoundry.app.main_window_project`, which
``main_window`` re-exports.
"""

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication

from mrfoundry.app import main_window_solidification
from mrfoundry.app.analysis_version_text import analyzed_in_another_size, listed_warnings
from mrfoundry.app.feeding_zone_extras_job import (
    STAGE_FEEDING_ROUTES,
    STAGE_HOT_SPOT_CONVERGENCE,
)
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.field_panel import format_spacing_mm
from mrfoundry.app.main_window_analysis import JOB_ANALYSIS, AnalysisFailure
from mrfoundry.app.main_window_chill_bodies import JOB_CHILL_BODIES
from mrfoundry.app.main_window_gating import JOB_GATING
from mrfoundry.app.main_window_gating_bodies import JOB_GATING_BODIES
from mrfoundry.app.main_window_parts_page import JOB_EXPORT_PARTS
from mrfoundry.app.main_window_report import JOB_EXPORT_REPORT
from mrfoundry.app.main_window_riser_bodies import JOB_RISER_BODIES
from mrfoundry.app.main_window_riser_proposals import JOB_PROPOSE_RISERS
from mrfoundry.app.main_window_save_as import JOB_SAVE_PROJECT_AS
from mrfoundry.app.main_window_step import JOB_EXPORT_STEP
from mrfoundry.app.main_window_zones import (
    JOB_FEEDING_ROUTES,
    JOB_HOT_SPOT_CONVERGENCE,
    JOB_HOT_SPOTS,
)
from mrfoundry.app.opengl import REQUIRED_OPENGL_VERSION
from mrfoundry.app.project_panel import DATE_TIME_FORMAT, format_analysis_time
from mrfoundry.workflow import (
    STAGE_DISTANCE_FIELD,
    STAGE_GRID_GENERATION,
    STAGE_HOT_SPOTS,
    STAGE_MODEL_IMPORT,
    STAGE_MODULUS,
    STAGE_RESULTS_FILE,
    STAGE_ZONE_MODULI,
)

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow


def window_title(window: "MainWindow") -> str:
    """Return the window title: the project file name and the product name.

    The file name starts with ``*`` while the project has unsaved changes.
    """
    from mrfoundry.app import main_window  # imported here: it imports this module

    if window._project_path is None:
        return main_window.APP_NAME
    marker = "*" if window._modified else ""
    return f"{marker}{window._project_path.name} - {main_window.APP_NAME}"


def stage_text(window: "MainWindow", stage: str) -> str:
    """Return the status bar message of an analysis stage (a workflow ``STAGE_*`` key)."""
    texts = {
        STAGE_MODEL_IMPORT: QCoreApplication.translate(
            "MainWindow", "Analyzing: reading the casting model of the project..."
        ),
        STAGE_GRID_GENERATION: QCoreApplication.translate(
            "MainWindow", "Analyzing: generating the voxel grid..."
        ),
        STAGE_DISTANCE_FIELD: QCoreApplication.translate(
            "MainWindow", "Analyzing: computing the distance field..."
        ),
        STAGE_MODULUS: QCoreApplication.translate(
            "MainWindow", "Analyzing: computing the solidification modulus..."
        ),
        STAGE_RESULTS_FILE: QCoreApplication.translate(
            "MainWindow", "Analyzing: saving the results in the project..."
        ),
        STAGE_HOT_SPOTS: QCoreApplication.translate("MainWindow", "Finding hot spots..."),
        STAGE_ZONE_MODULI: QCoreApplication.translate(
            "MainWindow", "Computing the moduli of the feeding zones..."
        ),
        STAGE_HOT_SPOT_CONVERGENCE: QCoreApplication.translate(
            "MainWindow", "Checking convergence: finding the hot spots at h and h/2..."
        ),
        STAGE_FEEDING_ROUTES: QCoreApplication.translate(
            "MainWindow", "Finding the feeding routes..."
        ),
    }
    return texts.get(stage, QCoreApplication.translate("MainWindow", "Analyzing..."))


def job_text(window: "MainWindow", kind: str) -> str:
    """Return the status bar message while a background job of ``kind`` runs."""
    from mrfoundry.app import main_window  # imported here: it imports this module

    texts = {
        main_window.JOB_IMPORT: QCoreApplication.translate(
            "MainWindow", "Opening the casting model..."
        ),
        main_window.JOB_CREATE_PROJECT: QCoreApplication.translate(
            "MainWindow", "Creating the project..."
        ),
        main_window.JOB_OPEN_PROJECT: QCoreApplication.translate(
            "MainWindow", "Opening the project..."
        ),
        main_window.JOB_SAVE_PROJECT: QCoreApplication.translate(
            "MainWindow", "Saving the project..."
        ),
        JOB_SAVE_PROJECT_AS: QCoreApplication.translate("MainWindow", "Saving the project..."),
        JOB_GATING: QCoreApplication.translate("MainWindow", "Calculating the gating system..."),
        JOB_EXPORT_REPORT: QCoreApplication.translate("MainWindow", "Exporting the report..."),
        JOB_EXPORT_STEP: QCoreApplication.translate("MainWindow", "Exporting the STEP file..."),
        JOB_EXPORT_PARTS: QCoreApplication.translate("MainWindow", "Exporting the parts list..."),
        JOB_RISER_BODIES: QCoreApplication.translate(
            "MainWindow", "Building the models of the risers..."
        ),
        JOB_GATING_BODIES: QCoreApplication.translate(
            "MainWindow", "Building the models of the gating system..."
        ),
        JOB_CHILL_BODIES: QCoreApplication.translate(
            "MainWindow", "Building the models of the chills..."
        ),
        JOB_PROPOSE_RISERS: QCoreApplication.translate("MainWindow", "Proposing risers..."),
    }
    return texts.get(kind, QCoreApplication.translate("MainWindow", "Working..."))


def job_canceled_text(window: "MainWindow", kind: str) -> str:
    """Return the status bar message after the background job of ``kind`` was canceled."""
    texts = {
        JOB_ANALYSIS: QCoreApplication.translate("MainWindow", "The analysis was canceled."),
        JOB_HOT_SPOTS: QCoreApplication.translate(
            "MainWindow", "Finding the hot spots was canceled."
        ),
        JOB_HOT_SPOT_CONVERGENCE: QCoreApplication.translate(
            "MainWindow", "The convergence check was canceled."
        ),
    }
    return texts.get(kind, QCoreApplication.translate("MainWindow", "The operation was canceled."))


def job_message(window: "MainWindow") -> str | None:
    """Return the message of the running job without its elapsed time, if a job runs."""
    if window._job_status_kind is not None and window._job_canceling:
        return QCoreApplication.translate("MainWindow", "Canceling...")
    if window._job_status_kind is not None and window._job_cancel_refused:
        return QCoreApplication.translate(
            "MainWindow", "Too late to cancel: the result is being saved or is ready."
        )
    if window._job_status_kind in (
        JOB_ANALYSIS,
        JOB_HOT_SPOTS,
        JOB_HOT_SPOT_CONVERGENCE,
        JOB_FEEDING_ROUTES,
    ):
        return window.stage_text(window._job_stage or "")
    if window._job_status_kind is not None:
        return window.job_text(window._job_status_kind)
    return None


def _analysis_failure_text(failure: AnalysisFailure) -> str:
    """Return the status bar sentence about the last analysis, which ended with an error."""
    texts = {
        AnalysisFailure.NOT_FINISHED: QCoreApplication.translate(
            "MainWindow", "The analysis failed."
        ),
        AnalysisFailure.NOT_STORED: QCoreApplication.translate(
            "MainWindow", "The analysis finished, but it was not stored."
        ),
        AnalysisFailure.MAYBE_STORED: QCoreApplication.translate(
            "MainWindow", "The analysis finished, but it is not known whether it was stored."
        ),
        AnalysisFailure.STORED_NOT_SHOWN: QCoreApplication.translate(
            "MainWindow", "The new analysis is stored in the project, but it is not shown."
        ),
        AnalysisFailure.PROJECT_REPLACED: QCoreApplication.translate(
            "MainWindow", "No new analysis: the project file now holds another casting model."
        ),
    }
    return texts[failure]


def _shown_analysis_text(window: "MainWindow", shown: ShownAnalysis) -> str:
    """Return the status bar sentence about the analysis ``shown`` on the screen.

    After a later analysis that ended with an error, it says that this is the earlier one. It
    counts the warnings that the Distance field panel lists (issue #2861).
    """
    earlier = window._analysis_failure is not None
    spacing = format_spacing_mm(shown.spacing_m, decimal_point=window.decimal_point())
    imported = window._import_result
    warnings = listed_warnings(
        shown.warnings,
        shown.record,
        () if imported is None else imported.warnings,
        analyzed_in_another_size(shown.record, imported),
    )
    count = len(warnings)
    if window._shown_is_stored and shown.created_at is not None:
        text = (
            QCoreApplication.translate(
                "MainWindow",
                "The window shows the earlier stored analysis of {date}: voxel spacing "
                "{spacing} mm, warnings: {count}.",
            )
            if earlier
            else QCoreApplication.translate(
                "MainWindow",
                "Stored analysis of {date}. Voxel spacing {spacing} mm, warnings: {count}.",
            )
        )
        date = format_analysis_time(shown.created_at, DATE_TIME_FORMAT)
        return text.format(date=date, spacing=spacing, count=count)
    text = (
        QCoreApplication.translate(
            "MainWindow",
            "The window shows the earlier analysis: voxel spacing {spacing} mm, warnings: {count}.",
        )
        if earlier
        else QCoreApplication.translate(
            "MainWindow", "Distance field ready. Voxel spacing {spacing} mm, warnings: {count}."
        )
    )
    return text.format(spacing=spacing, count=count)


def status_text(window: "MainWindow") -> str:
    """Return the status bar message for the current state."""
    message = window._job_message()
    if message is not None:
        return window._with_elapsed_time(message)
    busy = main_window_solidification.busy_text(window)
    if busy:
        return busy
    parts: list[str] = []
    shown = window._shown
    result = window._import_result
    failure = window._analysis_failure
    if failure is not None:
        parts.append(_analysis_failure_text(failure))
    if shown is not None:
        parts.append(_shown_analysis_text(window, shown))
        if shown.overwritten:
            parts.append(
                QCoreApplication.translate("MainWindow", "Not stored in the project.")
                if failure is None
                else QCoreApplication.translate(
                    "MainWindow", "The earlier analysis is not stored in the project."
                )
            )
        if window.plotter is None:
            parts.append(
                QCoreApplication.translate(
                    "MainWindow", "The 3D view is not available, so no slice is shown."
                )
            )
    elif window._loaded_project is not None:
        parts.append(
            QCoreApplication.translate("MainWindow", "Project: {name}.").format(
                name=window._loaded_project.project.name
            )
        )
    elif result is not None:
        parts.append(
            QCoreApplication.translate("MainWindow", "Casting model: {name}.").format(
                name=result.source_path.name
            )
        )
    else:
        parts.append(QCoreApplication.translate("MainWindow", "Ready. Showing a demo solid."))
        return " ".join(parts)
    if shown is None and result is not None and result.warnings:
        parts.append(
            QCoreApplication.translate(
                "MainWindow", "Import warnings: {count}, see the Casting model panel."
            ).format(count=len(result.warnings))
        )
    if window._loaded_project is None:
        parts.append(
            QCoreApplication.translate(
                "MainWindow", "Without a project, analysis results are not saved."
            )
        )
    return " ".join(parts)


def with_elapsed_time(window: "MainWindow", message: str) -> str:
    """Return ``message`` of the running job followed by its elapsed time."""
    from mrfoundry.app import main_window  # imported here: it imports this module

    if window._job_started_s is None:
        return message
    elapsed = main_window.format_elapsed(window._clock() - window._job_started_s)
    return QCoreApplication.translate("MainWindow", "{message} Elapsed time: {elapsed}").format(
        message=message, elapsed=elapsed
    )


def legend_title(window: "MainWindow") -> str:
    """Return the title of the color legend; its unit is millimeters."""
    return QCoreApplication.translate("MainWindow", "Distance to the surface [mm]")


def view_unavailable_text(window: "MainWindow") -> str:
    """Return the message shown in place of the 3D view when OpenGL is not usable."""
    return QCoreApplication.translate(
        "MainWindow",
        "The 3D view is not available: this computer does not support OpenGL {version}. "
        "Install or update the graphics card driver.",
    ).format(version=REQUIRED_OPENGL_VERSION)
