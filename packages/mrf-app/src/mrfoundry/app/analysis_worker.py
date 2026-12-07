"""Jobs that run the distance-field analysis of ``mrfoundry.workflow`` in the background.

The window never computes an analysis itself. With a project open it runs
:func:`mrfoundry.workflow.run_distance_analysis`, the function behind ``mrf analyze``, which
stores the entry and the results file in the project; for a model without a project it runs
:func:`mrfoundry.workflow.analyze_casting_model`, the same analysis without persistence.
The jobs run in :class:`mrfoundry.app.background_jobs.JobWorker`, the window's background
thread, which keeps the window responsive; :data:`AnalysisWorker` is that worker.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.app.background_jobs import Job, JobWorker, RegistrySource
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import LoadedProject, load_project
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

AnalysisJob = Job
"""An analysis job: takes the stage reporter, returns the result."""

AnalysisWorker = JobWorker
"""The background thread that runs an analysis job (the window's shared job worker)."""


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
    registry: RegistrySource,
    resolution: AnalysisResolution,
    report_stage: StageReporter,
) -> ProjectAnalysis:
    """Run and store the analysis of a project's casting model, then read the project back.

    ``resolution`` carries ``--spacing-mm`` and ``--thinnest-wall-mm`` of ``mrf analyze``;
    :data:`~mrfoundry.app.analysis_resolution.AUTOMATIC` is the call without options. The
    distance field is stored. ``registry`` is called here, in the background thread.
    """
    run = run_distance_analysis(
        project,
        resolution.spacing_m,
        registry=registry(),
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
