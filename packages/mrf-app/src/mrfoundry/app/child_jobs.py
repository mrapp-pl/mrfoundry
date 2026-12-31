"""The long jobs of the window in a child process, where they can be canceled.

The distance-field analysis, the hot spot step and the convergence check run here in a
:class:`~mrfoundry.app.solver_process.SolverProcess`. The window gets a :class:`ChildJob` for each
from :mod:`mrfoundry.app.analysis_worker` and :mod:`mrfoundry.app.feeding_zone_job`, which also
hold the same jobs as plain functions. A :class:`ChildJob` is a job of
:class:`~mrfoundry.app.background_jobs.JobWorker` like those functions, with a
:meth:`~ChildJob.cancel`.

**Canceled means that the project file is unchanged.** Only the analysis of a project writes: the
child asks for the go-ahead before the stage ``STAGE_RESULTS_FILE``, in which it stores the
analysis. A cancel before that ends the child; a cancel after it is refused. When the child is
killed from outside during the save, the file is the old one or the complete new one, never a part
of one, and the parent removes the temporary file of the save.

The functions that run in the child are at module level, because the child imports them by name.
This module therefore loads neither Qt nor PyVista, which the child does not need, nor OCP, which
only the reader registry for the analysis of a project loads.
"""

from __future__ import annotations

import contextlib
import errno
import os
import sys
import tempfile
import threading
import traceback
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from mrfoundry.analysis.distance_analysis import DistanceAnalysis
from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.analysis.feeding import FeedingAnalysis
from mrfoundry.analysis.feeding_convergence import FeedingRouteComparison, compare_feeding_routes
from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence, hot_spot_convergence
from mrfoundry.app.flat_walls_text import FlatWallsText, flat_walls_text
from mrfoundry.app.model_readers import build_reader_registry, close_idle_step_readers
from mrfoundry.app.report_export import ProjectReplacedError, read_project_once
from mrfoundry.app.solver_process import (
    JobCancelledError,
    JobOutOfMemoryError,
    JobReport,
    SolverProcess,
)
from mrfoundry.core.current_folder import absolute_path
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import LoadedProject
from mrfoundry.workflow import (
    STAGE_MODEL_IMPORT,
    STAGE_RESULTS_FILE,
    CastingModelAnalysis,
    DistanceAnalysisRun,
    FeedingZoneAnalysis,
    ProjectMismatchError,
    StageReporter,
    analyze_casting_model,
    analyze_hot_spots,
    check_same_model,
    run_distance_analysis,
)

__all__ = [
    "ChildJob",
    "compared_convergence_in_child",
    "convergence_in_child",
    "feeding_zones_in_child",
    "flat_walls_of",
    "model_analysis_in_child",
    "project_analysis_in_child",
    "require_same_model",
]


class ChildJob[R]:
    """One job of the window that runs in a child process and can be canceled.

    Call it with a stage reporter, once and in a worker thread: it starts the child, passes on
    its stages and returns the result. An error of the job is raised with the type and text it
    has when the job runs in a thread; its ``__cause__`` is then a
    :class:`~mrfoundry.app.solver_process.RemoteTraceback`.

    Args:
        job: The function that runs in the child, at module level: ``job(report, *args)``.
        args: Its further, picklable, arguments.
        finish: Runs in the calling thread on what the child returned and gives the result.
    """

    def __init__(
        self, job: Callable[..., Any], args: tuple[Any, ...], finish: Callable[[Any], R]
    ) -> None:
        self._job = job
        self._args = args
        self._finish = finish
        self._lock = threading.Lock()
        self._started = False
        self._canceled = False
        self._ended = False
        self._save_allowed = False
        self._answered = False
        self._process: SolverProcess[Any] | None = None

    @property
    def save_allowed(self) -> bool:
        """Whether the child was allowed to save; if not, the job has changed no file.

        For an ended job. If it is ``True`` and the job failed, :attr:`stored` tells more.
        """
        return self._save_allowed

    @property
    def stored(self) -> bool:
        """Whether the child gave its result, so what it saves is in the file.

        An error of the call then comes from ``finish``. If this is ``False`` although
        :attr:`save_allowed` is ``True``, the save failed, or, after a
        :class:`~mrfoundry.app.solver_process.SolverProcessError` or a :class:`MemoryError`, it is
        not known whether it did: the child may have ended or failed after the save.
        """
        return self._save_allowed and self._answered

    def __call__(self, report_stage: StageReporter) -> R:
        """Run the job in a child process and return its result.

        Raises:
            JobCancelledError: :meth:`cancel` returned ``True``.
            mrfoundry.app.solver_process.JobCrashedError: The child ended without an answer.
                If that was in the stage ``STAGE_RESULTS_FILE``, the analysis can be in the
                project file already.
            MemoryError: The child ran out of memory.
            RuntimeError: The job was started before.
            Exception: What the job raised.
        """
        with self._lock:
            if self._started:
                raise RuntimeError("the job was started already")
            self._started = True
        try:
            received = self._run(report_stage)
            self._answered = True
        except Exception:
            # The child can have sent an error of its own just before the cancel ended it.
            self._raise_if_canceled()
            raise
        finally:
            with self._lock:
                self._ended = True
                self._process = None
        self._raise_if_canceled()
        return self._finish(received)

    def _run(self, report_stage: StageReporter) -> Any:
        self._raise_if_canceled()
        out_of_memory: BaseException
        with SolverProcess(self._job, self._args) as process:
            with self._lock:
                self._process = process
            self._raise_if_canceled()  # a cancel that came while the process was started
            try:
                return process.wait(report_stage)
            except JobOutOfMemoryError as error:
                # What the job raises in a thread, which the window has a text for.
                out_of_memory = error.__cause__ or MemoryError(str(error))
            finally:
                self._save_allowed = process.final_step_allowed
        raise out_of_memory

    def _raise_if_canceled(self) -> None:
        with self._lock:
            canceled = self._canceled
        if canceled:
            raise JobCancelledError("the computation was cancelled") from None

    def cancel(self) -> bool:
        """Cancel the job, from any thread; return whether it is canceled.

        ``True``: the job gives no result and has changed no file; the call raises
        :class:`~mrfoundry.app.solver_process.JobCancelledError`. ``False``: too late, because
        the job is storing its result or has ended; it goes on as if nobody had canceled.
        """
        with self._lock:
            if self._canceled:
                return True
            if self._ended:
                return False
            # Without a process yet, the calling thread sees the flag before it waits for one.
            self._canceled = self._process is None or self._process.cancel()
            return self._canceled


def require_same_model(loaded: LoadedProject, held: LoadedProject) -> None:
    """Raise :class:`ProjectReplacedError` when ``loaded`` holds another model than ``held``.

    Analyses another program added to the same model are not a mismatch.
    """
    try:
        check_same_model(loaded, held)
    except ProjectMismatchError as error:
        raise ProjectReplacedError(str(error)) from error


def flat_walls_of(analysis: DistanceAnalysis, warn: Callable[[str], None]) -> FlatWallsText | None:
    """The figures about the flat walls on the grid of an analysis that just ran.

    They are only information next to the analysis, which is already calculated and, in a project,
    stored. So an error here must not turn it into a failed one: ``warn`` gets it as a text for the
    log, and there are no figures (``None``).
    """
    mesh = analysis.field.surface_mesh
    if mesh is None:
        return None
    try:
        return flat_walls_text(analysis.grid, mesh, analysis.warnings)
    except MemoryError as error:  # without a traceback, which needs memory too
        warn(f"no comparison of the flat walls with the voxel grid: MemoryError: {error}")
        return None
    except Exception:
        warn(f"no comparison of the flat walls with the voxel grid:\n{traceback.format_exc()}")
        return None


def project_analysis_in_child[R](
    project: Path,
    held: LoadedProject,
    spacing_m: float | None,
    thinnest_wall_m: float | None,
    threads: int,
    finish: Callable[[DistanceAnalysisRun, FlatWallsText | None], R],
) -> ChildJob[R]:
    """``mrfoundry.workflow.run_distance_analysis`` as a job in a child process.

    It is the only job that writes a file. As in ``analysis_worker.analyze_project``, the file must
    hold the casting model of ``held``, checked before the analysis starts and by the workflow
    right before it saves. ``finish`` gets the run and the figures of :func:`flat_walls_of`, and
    reads the project back, from the ``project_path`` of the run.

    A relative ``project`` is taken against the current folder of this moment. If that was deleted,
    the job raises :class:`FileNotFoundError`.
    """
    model = held.project.casting_model
    # The child compares only the model, so the stored fields of the project are not sent.
    files = {name: held.files[name] for name in held.files if model and name == model.path}
    slim = replace(held, files=files)
    with contextlib.suppress(FileNotFoundError):  # no current folder: the child refuses the path
        project = absolute_path(project)
    args = (project, slim, spacing_m, thinnest_wall_m, threads, _temporary_folder())

    def finish_pair(result: tuple[DistanceAnalysisRun, FlatWallsText | None]) -> R:
        return finish(*result)

    return ChildJob(_analyze_and_store_job, args, finish_pair)


def _temporary_folder() -> str | None:
    """The folder this program uses for temporary files, ``None`` if there is no usable one."""
    try:
        return tempfile.gettempdir()
    except OSError:
        return None  # the import of the model reports it


def _analyze_and_store_job(
    report: JobReport,
    project: Path,
    held: LoadedProject,
    spacing_m: float | None,
    thinnest_wall_m: float | None,
    threads: int,
    temporary_folder: str | None,
) -> tuple[DistanceAnalysisRun, FlatWallsText | None]:
    if not project.is_absolute():
        # The current folder of the parent was deleted. In that of this process the path could
        # name another project.
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(project))
    # The folder a thread of the parent uses. Looking for one writes a file to try it, which a
    # cancel at that moment would leave behind.
    tempfile.tempdir = temporary_folder
    _name_temporary_paths(report, project)

    def report_stage(stage: str) -> None:
        if stage != STAGE_MODEL_IMPORT:
            # The model is read, and this process reads no other: free the memory of the reader.
            close_idle_step_readers()
        if stage == STAGE_RESULTS_FILE:
            report.wait_for_go_ahead()
        report(stage)

    require_same_model(read_project_once(project)[0], held)
    try:
        run = run_distance_analysis(
            project,
            spacing_m,
            registry=build_reader_registry(),
            thinnest_wall_m=thinnest_wall_m,
            parallel=threads,
            report_stage=report_stage,
        )
    except ProjectMismatchError as error:
        raise ProjectReplacedError(str(error)) from error
    # After the save, so a cancel is refused meanwhile: the workflow gives the analysis only then.
    # It is short next to the analysis.
    return run, flat_walls_of(run.analysis, report.warning)


def _name_temporary_paths(report: JobReport, project: Path) -> None:
    """Tell the parent every temporary path this process makes, before it is made.

    That is the folder in which the import unpacks the casting model, and the file next to
    ``project`` that becomes the new project file. The libraries choose random names and do not
    tell them, but Python announces both calls to an audit hook. So the parent removes exactly
    the files of this child, and not those of another program that saves the same project. A
    hook stays for the life of the process, so this is only for a child process.
    """
    folder = os.path.dirname(os.path.realpath(project))

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event == "tempfile.mkdtemp":
            report.temporary_path(args[0])
        elif event == "open":
            path, _, flags = args
            exclusive = os.O_CREAT | os.O_EXCL  # a new file, never one that exists
            if (
                isinstance(path, str)
                and flags & exclusive == exclusive
                and os.path.dirname(path) == folder
            ):
                report.temporary_path(path)

    sys.addaudithook(hook)


def model_analysis_in_child[R](
    mesh: SurfaceMesh,
    spacing_m: float | None,
    thinnest_wall_m: float | None,
    threads: int,
    finish: Callable[[CastingModelAnalysis, FlatWallsText | None], R],
) -> ChildJob[R]:
    """``mrfoundry.workflow.analyze_casting_model`` as a job in a child process.

    ``finish`` gets the analysis and the figures of :func:`flat_walls_of`.
    """

    def finish_pair(result: tuple[CastingModelAnalysis, FlatWallsText | None]) -> R:
        analysis, flat_walls = result
        return finish(_with_surface_mesh(analysis, mesh), flat_walls)

    return ChildJob(_analyze_model_job, (mesh, spacing_m, thinnest_wall_m, threads), finish_pair)


def _analyze_model_job(
    report: JobReport,
    mesh: SurfaceMesh,
    spacing_m: float | None,
    thinnest_wall_m: float | None,
    threads: int,
) -> tuple[CastingModelAnalysis, FlatWallsText | None]:
    result = analyze_casting_model(
        mesh, spacing_m, thinnest_wall_m=thinnest_wall_m, parallel=threads, report_stage=report
    )
    return _with_surface_mesh(result, None), flat_walls_of(result.analysis, report.warning)


def _with_surface_mesh(
    result: CastingModelAnalysis, mesh: SurfaceMesh | None
) -> CastingModelAnalysis:
    """``result`` with ``mesh`` as its surface mesh, which the parent has and is not sent back."""
    analysis = result.analysis
    generated = analysis.generated
    return replace(
        result,
        analysis=replace(
            analysis,
            field=replace(analysis.field, surface_mesh=mesh),
            generated=None if generated is None else replace(generated, surface_mesh=mesh),
        ),
    )


def feeding_zones_in_child(
    field: DistanceField, mesh: SurfaceMesh, min_prominence_m: float | None
) -> ChildJob[FeedingZoneAnalysis]:
    """``mrfoundry.workflow.analyze_hot_spots`` as a job in a child process."""

    def finish(result: FeedingZoneAnalysis) -> FeedingZoneAnalysis:
        # As the workflow does for a stored field, which comes without its mesh.
        used = field if field.surface_mesh is not None else replace(field, surface_mesh=mesh)
        return replace(result, hot_spots=replace(result.hot_spots, field=used))

    return ChildJob(_feeding_zones_job, (field, mesh, min_prominence_m), finish)


def _feeding_zones_job(
    report: JobReport, field: DistanceField, mesh: SurfaceMesh, min_prominence_m: float | None
) -> FeedingZoneAnalysis:
    result = analyze_hot_spots(field, mesh, min_prominence_m=min_prominence_m, report_stage=report)
    # The parent has the distance field: a second copy would stay in its memory with the zones.
    without_field = replace(result.hot_spots, field=cast(DistanceField, None))
    return replace(result, hot_spots=without_field)


def convergence_in_child(
    mesh: SurfaceMesh,
    spacing_m: tuple[float, float, float],
    min_prominence_m: float | None,
    threads: int,
    stage: str,
) -> ChildJob[HotSpotConvergence]:
    """``mrfoundry.analysis.hot_spot_convergence`` as a job in a child process.

    ``stage`` is reported once, before the check starts.
    """
    args = (mesh, spacing_m, min_prominence_m, threads, stage)
    return ChildJob(_convergence_job, args, _unchanged)


def _convergence_job(
    report: JobReport,
    mesh: SurfaceMesh,
    spacing_m: tuple[float, float, float],
    min_prominence_m: float | None,
    threads: int,
    stage: str,
) -> HotSpotConvergence:
    report(stage)
    return hot_spot_convergence(
        mesh, spacing_m, min_prominence_m=min_prominence_m, parallel=threads
    )


def _unchanged[T](result: T) -> T:
    return result


def compared_convergence_in_child(
    mesh: SurfaceMesh,
    spacing_m: tuple[float, float, float],
    min_prominence_m: float | None,
    threads: int,
    stage: str,
    routes: FeedingAnalysis,
) -> ChildJob[tuple[HotSpotConvergence, FeedingRouteComparison]]:
    """:func:`convergence_in_child`, and ``routes`` compared with the routes at h/2.

    ``routes`` are the routes at h on the zones that the check is made for. The comparison reads
    the zones and the distances of both grids, which the child has.
    """
    # The comparison takes the distances at h from the check, so those of ``routes`` stay here.
    without_field = replace(routes.analysis, field=cast(DistanceField, None))
    slim = replace(routes, analysis=without_field)
    args = (mesh, spacing_m, min_prominence_m, threads, stage, slim)
    return ChildJob(_compared_convergence_job, args, _unchanged)


def _compared_convergence_job(
    report: JobReport,
    mesh: SurfaceMesh,
    spacing_m: tuple[float, float, float],
    min_prominence_m: float | None,
    threads: int,
    stage: str,
    routes: FeedingAnalysis,
) -> tuple[HotSpotConvergence, FeedingRouteComparison]:
    result = _convergence_job(report, mesh, spacing_m, min_prominence_m, threads, stage)
    # Sent in one message, so the two share the arrays of the grid at h/2.
    return result, compare_feeding_routes(routes, result.comparison)
