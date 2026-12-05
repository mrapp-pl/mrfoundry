"""Background thread that runs the distance-field analysis of ``mrfoundry.workflow``.

The window never computes an analysis itself. With a project open it runs
:func:`mrfoundry.workflow.run_distance_analysis`, the function behind ``mrf analyze``, which
stores the entry and the results file in the project; for a model without a project it runs
:func:`mrfoundry.workflow.analyze_casting_model`, the same analysis without persistence.
The thread keeps the window responsive; its signals are delivered to the GUI thread
through queued connections.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.project import LoadedProject, ProjectFileError, load_project
from mrfoundry.workflow import (
    CastingModelAnalysis,
    DistanceAnalysisRun,
    StageReporter,
    analyze_casting_model,
    run_distance_analysis,
)

__all__ = [
    "AnalysisJob",
    "AnalysisWorker",
    "ProjectAnalysis",
    "analyze_model",
    "analyze_project",
]

_log = logging.getLogger(__name__)

AnalysisJob = Callable[[StageReporter], object]
"""A job of :class:`AnalysisWorker`: takes the stage reporter, returns the result."""


@dataclass(frozen=True, eq=False)
class ProjectAnalysis:
    """An analysis stored in a project, and the project as saved with it.

    Attributes:
        run: The workflow's result: the stored record and the analysis in memory.
        loaded: The project read back after the analysis was saved.
    """

    run: DistanceAnalysisRun
    loaded: LoadedProject


def _threads() -> int:
    return os.cpu_count() or 1


def analyze_project(
    project: Path,
    registry: ReaderRegistry,
    resolution: AnalysisResolution,
    report_stage: StageReporter,
) -> ProjectAnalysis:
    """Run and store the analysis of a project's casting model, then read the project back.

    ``resolution`` carries ``--spacing-mm`` and ``--thinnest-wall-mm`` of ``mrf analyze``;
    :data:`~mrfoundry.app.analysis_resolution.AUTOMATIC` is the call without options. The
    distance field is stored.
    """
    run = run_distance_analysis(
        project,
        resolution.spacing_m,
        registry=registry,
        thinnest_wall_m=resolution.thinnest_wall_m,
        parallel=_threads(),
        report_stage=report_stage,
    )
    return ProjectAnalysis(run=run, loaded=load_project(project))


def analyze_model(
    mesh: SurfaceMesh, resolution: AnalysisResolution, report_stage: StageReporter
) -> CastingModelAnalysis:
    """Analyze a surface mesh without a project; nothing is stored."""
    return analyze_casting_model(
        mesh,
        resolution.spacing_m,
        thinnest_wall_m=resolution.thinnest_wall_m,
        parallel=_threads(),
        report_stage=report_stage,
    )


class AnalysisWorker(QThread):
    """Run one analysis job in a background thread."""

    stage_changed = Signal(str)
    """The analysis entered a new stage (a ``mrfoundry.workflow`` ``STAGE_*`` key)."""
    succeeded = Signal(object)
    """The analysis finished; the argument is the job's result."""
    failed = Signal(str)
    """The analysis failed; the argument is the (English) technical reason."""

    def __init__(self, job: AnalysisJob) -> None:
        super().__init__()
        self._job = job

    def run(self) -> None:
        try:
            result = self._job(self.stage_changed.emit)
        except (
            OSError,
            ValueError,
            RuntimeError,
            MemoryError,
            KeyError,
            ModelImportError,
            ProjectFileError,
        ) as error:
            self.failed.emit(str(error) or type(error).__name__)
            return
        except Exception as error:
            # Anything else must not escape QThread.run: the window would never learn that
            # the analysis ended, and a windowed build would show no traceback.
            _log.exception("analysis job failed unexpectedly")
            detail = f"{type(error).__name__}: {error}" if str(error) else type(error).__name__
            self.failed.emit(detail)
            return
        self.succeeded.emit(result)
