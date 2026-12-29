"""Background jobs on demand: grid convergence of the hot spots and feeding routes.

Plain functions for :class:`~mrfoundry.app.background_jobs.JobWorker`, built like the
other jobs of the window: no Qt, no translated text, inputs bound with
:func:`functools.partial` plus a stage reporter. Nothing is stored (the ``.mrcast`` schema
has no place for these results yet); the result stays in memory.

* :func:`run_hot_spot_convergence` runs ``mrfoundry.analysis.hot_spot_convergence`` (ADR 0011,
  "To verify"): the hot spots at spacing h and at h/2 and their comparison. The grid at h/2
  has about eight times as many voxels, so the job runs only when the user asks for it.
  :func:`convergence_cell_limit_error` says before the job whether that grid is over the cell limit.
* :func:`run_feeding_routes` runs ``mrfoundry.analysis.feeding_routes`` (the Heuvers check)
  for the riser zones the caller chose. There is no default: the caller names the zones, and
  a label that is not a zone of the analysis raises ``ValueError`` before any heavy work.
* :func:`run_compared_feeding_routes` does the same and compares the routes with those at h/2
  (``mrfoundry.analysis.feeding_convergence``) when the convergence check was made before.

All quantities are SI. This module is independent of ``feeding_zone_job``.
"""

from __future__ import annotations

from collections.abc import Iterable

from mrfoundry.analysis.convergence import REFINEMENT_FACTOR
from mrfoundry.analysis.feeding import FeedingAnalysis, feeding_routes
from mrfoundry.analysis.feeding_convergence import FeedingRouteComparison, compare_feeding_routes
from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence, hot_spot_convergence
from mrfoundry.analysis.hot_spots import HotSpotAnalysis
from mrfoundry.app.cli_analysis import analysis_threads
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import DEFAULT_ALIGNMENT, MAX_CELLS, CellLimitError, layout_voxel_grid
from mrfoundry.workflow import StageReporter

__all__ = [
    "STAGE_FEEDING_ROUTES",
    "STAGE_HOT_SPOT_CONVERGENCE",
    "convergence_cell_limit_error",
    "run_compared_feeding_routes",
    "run_feeding_routes",
    "run_hot_spot_convergence",
]

STAGE_HOT_SPOT_CONVERGENCE = "hot_spot_convergence"
"""Stage of :func:`run_hot_spot_convergence`: both grids, both hot-spot sets, comparison."""

STAGE_FEEDING_ROUTES = "feeding_routes"
"""Stage of :func:`run_feeding_routes`."""


def convergence_cell_limit_error(
    mesh: SurfaceMesh, spacing_m: tuple[float, float, float]
) -> CellLimitError | None:
    """The error of a convergence check whose grid at h/2 is over the cell limit, else ``None``.

    ``spacing_m`` is the voxel spacing h of the shown analysis. Only the layout of the finer grid is
    calculated, as the grid generator does it for :func:`run_hot_spot_convergence`, so this takes
    well under a second and can come before any question about the cost. Eight times the cells at h
    is not the number at h/2: the empty layers around the solid do not grow with it (issue #3065).
    The text is that of the generator. A grid that cannot be laid out at all gives ``None``: the
    check itself then says why.
    """
    corners_m = mesh.triangles_m.reshape(-1, 3)
    fine_spacing_m = [step / REFINEMENT_FACTOR for step in spacing_m]
    try:
        layout = layout_voxel_grid(
            [corners_m.min(axis=0), corners_m.max(axis=0)], fine_spacing_m, DEFAULT_ALIGNMENT
        )
    except ValueError:
        return None
    if layout.cell_count <= MAX_CELLS:
        return None
    return CellLimitError(
        f"the grid would have {layout.cell_count} cells, more than max_cells={MAX_CELLS}; "
        "use a coarser spacing or raise max_cells"
    )


def run_hot_spot_convergence(
    shown: ShownAnalysis,
    mesh: SurfaceMesh,
    min_prominence_m: float | None,
    report_stage: StageReporter,
    *,
    threads: int | None = None,
) -> HotSpotConvergence:
    """Compare the hot spots of the shown analysis (spacing h) with those at h/2.

    ``mesh`` is the surface mesh the shown field was computed from; h is the voxel spacing
    of ``shown`` and the default grid alignment is used. ``min_prominence_m`` is the
    prominence threshold for both grids, or ``None`` for the default of each grid.
    ``threads`` is the number of threads, ``None`` for all available
    (:func:`~mrfoundry.app.cli_analysis.analysis_threads`); the result does not depend on it.

    Raises:
        ValueError: Invalid spacing or threshold, or an error of the grid generator.
    """
    report_stage(STAGE_HOT_SPOT_CONVERGENCE)
    return hot_spot_convergence(
        mesh,
        shown.spacing_m,
        min_prominence_m=min_prominence_m,
        parallel=analysis_threads() if threads is None else threads,
    )


def run_feeding_routes(
    analysis: HotSpotAnalysis,
    riser_zones: Iterable[int],
    report_stage: StageReporter,
) -> FeedingAnalysis:
    """Feeding routes and the Heuvers check for the riser zones ``riser_zones``.

    ``riser_zones`` has no default; an empty collection leaves every zone unfed.

    Raises:
        ValueError: A riser zone is not a zone label of ``analysis`` (checked first).
        TypeError: A riser zone is not an integer.
    """
    zones = tuple(riser_zones)
    count = len(analysis.hot_spots)
    for zone in zones:
        if isinstance(zone, int) and not isinstance(zone, bool) and not 1 <= zone <= count:
            raise ValueError(
                f"riser zone {zone} is not a zone label of the analysis (1 to {count})"
            )
    report_stage(STAGE_FEEDING_ROUTES)
    return feeding_routes(analysis, zones)


def run_compared_feeding_routes(
    analysis: HotSpotAnalysis,
    riser_zones: Iterable[int],
    convergence: HotSpotConvergence,
    report_stage: StageReporter,
) -> tuple[FeedingAnalysis, FeedingRouteComparison]:
    """:func:`run_feeding_routes` and the comparison of its routes with those at h/2.

    ``convergence`` is the convergence check of the zones of ``analysis``.

    Raises:
        ValueError: As :func:`run_feeding_routes`.
        TypeError: As :func:`run_feeding_routes`.
    """
    routes = run_feeding_routes(analysis, riser_zones, report_stage)
    return routes, compare_feeding_routes(routes, convergence.comparison)
