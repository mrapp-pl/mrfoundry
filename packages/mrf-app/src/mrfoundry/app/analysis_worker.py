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

import logging
from dataclasses import dataclass, replace
from pathlib import Path

from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.app.background_jobs import Job, JobWorker, RegistrySource
from mrfoundry.app.child_jobs import (
    ChildJob,
    flat_walls_of,
    model_analysis_in_child,
    project_analysis_in_child,
    require_same_model,
)
from mrfoundry.app.cli_analysis import analysis_threads
from mrfoundry.app.flat_walls_text import FlatWallsText
from mrfoundry.app.report_export import ProjectReplacedError, read_project_once
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import AnalysisRecord, LoadedProject, load_project, save_project
from mrfoundry.workflow import (
    CastingModelAnalysis,
    DistanceAnalysisRun,
    ProjectMismatchError,
    StageReporter,
    analyze_casting_model,
    merge_stored_analyses,
    run_distance_analysis,
)

__all__ = [
    "AnalysisJob",
    "AnalysisWorker",
    "ModelAnalysis",
    "ProjectAnalysis",
    "analyze_model",
    "analyze_project",
    "model_analysis_job",
    "project_analysis_job",
]

_log = logging.getLogger(__name__)

AnalysisJob = Job
"""An analysis job: takes the stage reporter, returns the result."""

AnalysisWorker = JobWorker
"""The background thread that runs an analysis job (the window's shared job worker)."""


@dataclass(frozen=True, eq=False)
class ProjectAnalysis:
    """An analysis stored in a project, and the project as saved with it.

    Attributes:
        run: The workflow's result: the stored record and the analysis in memory.
        loaded: The project read back after the analysis was saved, with ``put_back`` in it.
        put_back: The analyses the window held but the file had lost, because another program
            had replaced it by an older state.
        put_back_error: Why ``put_back`` could not be written, so that only ``loaded`` holds
            them and not the file; ``None`` when they are in the file.
        flat_walls: The figures about the flat walls on the grid, which the project does not hold;
            ``None`` if they could not be calculated.
    """

    run: DistanceAnalysisRun
    loaded: LoadedProject
    put_back: tuple[AnalysisRecord, ...] = ()
    put_back_error: Exception | None = None
    flat_walls: FlatWallsText | None = None


@dataclass(frozen=True, eq=False)
class ModelAnalysis:
    """An analysis of a model without a project.

    Attributes:
        result: The workflow's result.
        flat_walls: As in :class:`ProjectAnalysis`.
    """

    result: CastingModelAnalysis
    flat_walls: FlatWallsText | None = None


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
    back, as for save and exports. Analyses of ``held`` that the file lacks are then put back.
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
    return _read_back(project, held, run, flat_walls_of(run.analysis, _log.warning))


def _read_back(
    project: Path,
    held: LoadedProject,
    run: DistanceAnalysisRun,
    flat_walls: FlatWallsText | None,
) -> ProjectAnalysis:
    """Read the project after ``run`` was stored, and put back analyses the file has lost.

    There is no file lock: another program may have replaced the file by an older state while the
    window had it open. ``mrfoundry.workflow.merge_stored_analyses`` adds the analyses that only
    ``held`` has, as File > Save does; the settings stay those of the file. Nothing is written
    when none is missing. The analysis of ``run`` is in the file before this second write, so
    neither an error nor the end of the program during that write can lose it.
    """
    loaded = load_project(project)
    require_same_model(loaded, held)
    # ``held`` as its own base: it has no unsaved settings, so every setting is the file's.
    merged = merge_stored_analyses(loaded, held, held)
    stored = loaded.project.analyses
    put_back = tuple(record for record in merged.project.analyses if record not in stored)
    if not put_back:
        return ProjectAnalysis(run=run, loaded=loaded, flat_walls=flat_walls)
    # The merge prefers the versions of ``held``, but the ones of the new analysis are newer.
    versions = {**merged.provenance.tool_versions, **loaded.provenance.tool_versions}
    provenance = merged.provenance.model_copy(update={"tool_versions": versions})
    merged = replace(merged, provenance=provenance)
    put_back_error: Exception | None = None
    try:
        save_project(merged.project, project, merged.files, provenance=provenance)
    except Exception as error:  # whatever fails, the new analysis is stored and must be shown
        put_back_error = error
    else:
        _log.warning(
            "analysis: earlier analyses missing from %s, stored again: %d",
            project.name,
            len(put_back),
        )
    return ProjectAnalysis(
        run=run,
        loaded=merged,
        put_back=put_back,
        put_back_error=put_back_error,
        flat_walls=flat_walls,
    )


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
    here and not in the child, and analyses of ``held`` that the file lacks are put back. After an
    error, :attr:`ChildJob.stored` tells whether the analysis is in the file.
    """

    def finish(run: DistanceAnalysisRun, flat_walls: FlatWallsText | None) -> ProjectAnalysis:
        # The path the child saved to: a relative ``project`` could name another file by now.
        return _read_back(run.project_path, held, run, flat_walls)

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
) -> ModelAnalysis:
    """Analyze a surface mesh without a project; nothing is stored.

    ``threads`` is as in :func:`analyze_project`.
    """
    result = analyze_casting_model(
        mesh,
        resolution.spacing_m,
        thinnest_wall_m=resolution.thinnest_wall_m,
        parallel=analysis_threads() if threads is None else threads,
        report_stage=report_stage,
    )
    return ModelAnalysis(result, flat_walls_of(result.analysis, _log.warning))


def model_analysis_job(
    mesh: SurfaceMesh, resolution: AnalysisResolution, *, threads: int | None = None
) -> ChildJob[ModelAnalysis]:
    """:func:`analyze_model` in a child process."""
    return model_analysis_in_child(
        mesh,
        resolution.spacing_m,
        resolution.thinnest_wall_m,
        analysis_threads() if threads is None else threads,
        ModelAnalysis,
    )
