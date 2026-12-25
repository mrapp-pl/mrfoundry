"""Jobs that run the distance-field analysis of ``mrfoundry.workflow`` in the background.

The window never computes an analysis itself. With a project open it runs
:func:`mrfoundry.workflow.run_distance_analysis`, the function behind ``mrf analyze``, which
stores the entry and the results file in the project; for a model without a project it runs
:func:`mrfoundry.workflow.analyze_casting_model`, the same analysis without persistence.
The jobs run in :class:`mrfoundry.app.background_jobs.JobWorker`, the window's background
thread, which keeps the window responsive; :data:`AnalysisWorker` is that worker.

:func:`project_analysis_job` and :func:`model_analysis_job` give the same two jobs with the same
results, but run them in a child process, where they can be canceled (:mod:`.child_jobs`).
The window starts these two.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.app.background_jobs import Job, JobWorker, RegistrySource
from mrfoundry.app.child_jobs import (
    ChildJob,
    model_analysis_in_child,
    project_analysis_in_child,
    require_same_model,
)
from mrfoundry.app.cli_analysis import analysis_threads
from mrfoundry.app.report_export import ProjectReplacedError, read_project_once
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import LoadedProject, load_project
from mrfoundry.workflow import (
    CastingModelAnalysis,
    DistanceAnalysisRun,
    ProjectMismatchError,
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
    "model_analysis_job",
    "project_analysis_job",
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


def analyze_project(
    project: Path,
    held: LoadedProject,
    registry: RegistrySource,
    resolution: AnalysisResolution,
    report_stage: StageReporter,
    *,
    threads: int | None = None,
) -> ProjectAnalysis:
    """Run and store the analysis of a project's casting model, then read the project back.

    ``resolution`` carries ``--spacing-mm`` and ``--thinnest-wall-mm`` of ``mrf analyze``;
    :data:`~mrfoundry.app.analysis_resolution.AUTOMATIC` is the call without options. The
    distance field is stored. ``registry`` is called here, in the background thread.
    ``threads`` is the number of threads, ``None`` for all available
    (:func:`~mrfoundry.app.cli_analysis.analysis_threads`); the result does not depend on it.

    ``held`` is the project the window shows; the file must hold the same casting model
    (:class:`~mrfoundry.app.report_export.ProjectReplacedError` otherwise), checked before
    the analysis starts, by the workflow right before it saves, and again on the project read
    back, as for save and exports.
    """
    require_same_model(read_project_once(project)[0], held)
    try:
        run = run_distance_analysis(
            project,
            resolution.spacing_m,
            registry=registry(),
            thinnest_wall_m=resolution.thinnest_wall_m,
            parallel=analysis_threads() if threads is None else threads,
            report_stage=report_stage,
        )
    except ProjectMismatchError as error:
        raise ProjectReplacedError(str(error)) from error
    loaded = load_project(project)
    require_same_model(loaded, held)
    return ProjectAnalysis(run=run, loaded=loaded)


def project_analysis_job(
    project: Path,
    held: LoadedProject,
    resolution: AnalysisResolution,
    *,
    threads: int | None = None,
) -> ChildJob[ProjectAnalysis]:
    """:func:`analyze_project` in a child process, which builds its own reader registry.

    A canceled job has left the project file unchanged. The cancel is refused from the stage
    ``STAGE_RESULTS_FILE`` on, in which the child stores the analysis. The project is read back
    here and not in the child. After an error, :attr:`ChildJob.stored` tells whether the analysis
    is in the file.
    """

    def finish(run: DistanceAnalysisRun) -> ProjectAnalysis:
        # The path the child saved to: a relative ``project`` could name another file by now.
        loaded = load_project(run.project_path)
        require_same_model(loaded, held)
        return ProjectAnalysis(run=run, loaded=loaded)

    return project_analysis_in_child(
        project,
        held,
        resolution.spacing_m,
        resolution.thinnest_wall_m,
        analysis_threads() if threads is None else threads,
        finish,
    )


def analyze_model(
    mesh: SurfaceMesh,
    resolution: AnalysisResolution,
    report_stage: StageReporter,
    *,
    threads: int | None = None,
) -> CastingModelAnalysis:
    """Analyze a surface mesh without a project; nothing is stored.

    ``threads`` is as in :func:`analyze_project`.
    """
    return analyze_casting_model(
        mesh,
        resolution.spacing_m,
        thinnest_wall_m=resolution.thinnest_wall_m,
        parallel=analysis_threads() if threads is None else threads,
        report_stage=report_stage,
    )


def model_analysis_job(
    mesh: SurfaceMesh, resolution: AnalysisResolution, *, threads: int | None = None
) -> ChildJob[CastingModelAnalysis]:
    """:func:`analyze_model` in a child process."""
    return model_analysis_in_child(
        mesh,
        resolution.spacing_m,
        resolution.thinnest_wall_m,
        analysis_threads() if threads is None else threads,
    )
