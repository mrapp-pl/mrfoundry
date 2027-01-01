"""Background job: hot spots and feeding zones of the analysis the window shows.

The job runs :func:`mrfoundry.workflow.analyze_hot_spots` (ADR 0011, proposed), the step that
follows the distance-field analysis, through :class:`~mrfoundry.app.background_jobs.JobWorker`
like the other jobs of the window: a plain function without Qt that gets its inputs bound with
:func:`functools.partial` plus a stage reporter, and returns its result. Nothing is stored
yet: the ``.mrcast`` schema 4 has a place for zones, which no step fills.

Two entry points differ only in where the distance field comes from:

* :func:`analyze_shown_feeding_zones` takes the field of the
  :class:`~mrfoundry.app.field_analysis.ShownAnalysis` and the surface mesh the window holds;
* :func:`analyze_stored_feeding_zones` reads the field a project stored
  (``mrfoundry.workflow.load_distance_field``) and takes the mesh from the import of the
  project's casting model (:class:`~mrfoundry.app.background_jobs.OpenedProject`).

The stored field is float32 converted to float64, so its zones can differ from those of the
field in memory; the tests record how.

``analyze_hot_spots`` checks only that the voxels inside the solid lie within the bounding
box of the mesh: it raises ``ValueError`` when a voxel inside the solid has its center more
than half a voxel edge outside that box along an axis. The job lets that error pass, and
:class:`~mrfoundry.app.background_jobs.JobWorker` reports it as a failure (not as a result).
Another mesh whose bounding box holds the solid voxels raises nothing: the job returns zones
whose cooling areas come from that mesh, and only warnings of the result can point at it. The
voxel-volume warning (quantity
:data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_QUANTITY`) appears when the volume
the mesh encloses differs from the voxel volume of the zones by more than
:data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_RTOL`; a mesh that is not
watertight, or encloses no positive volume, gives the warning
:data:`~mrfoundry.workflow.ZONE_REFERENCE_VOLUME_QUANTITY` instead; the unattributed-surface
warning (:data:`~mrfoundry.analysis.modulus.MODULUS_UNATTRIBUTED_SURFACE_QUANTITY`, or
:data:`~mrfoundry.analysis.modulus.MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY` when the
triangles are not consistently oriented, or
:data:`~mrfoundry.analysis.modulus.MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY` where the surface
has no metal on either side) can come too, that about walls that the grid does not resolve
(:data:`~mrfoundry.analysis.modulus.MODULUS_UNRESOLVED_WALLS_QUANTITY`), and the one that the
volume is counted in whole voxels because the mesh is of another solid
(:data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_COUNTED_QUANTITIES`). A mesh close enough
to the one of the field can pass without any warning.

:func:`shown_feeding_zones_job` is the first of the two in a child process, where it can be canceled
(:mod:`mrfoundry.app.child_jobs`), and :func:`hot_spot_convergence_job` is the same for the
convergence check of :mod:`mrfoundry.app.feeding_zone_extras_job`.
:func:`compared_convergence_job` is that check when there are feeding routes to compare with
those at h/2. The window starts these three.

All quantities are SI; the stages are ``STAGE_HOT_SPOTS`` and ``STAGE_ZONE_MODULI`` of
``mrfoundry.workflow``.
"""

from __future__ import annotations

from mrfoundry.analysis.feeding import FeedingAnalysis
from mrfoundry.analysis.feeding_convergence import FeedingRouteComparison
from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence
from mrfoundry.app.background_jobs import OpenedProject
from mrfoundry.app.child_jobs import (
    ChildJob,
    compared_convergence_in_child,
    convergence_in_child,
    feeding_zones_in_child,
)
from mrfoundry.app.cli_analysis import analysis_threads
from mrfoundry.app.feeding_zone_extras_job import STAGE_HOT_SPOT_CONVERGENCE
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import AnalysisRecord
from mrfoundry.workflow import (
    FeedingZoneAnalysis,
    StageReporter,
    analyze_hot_spots,
    load_distance_field,
)

__all__ = [
    "analyze_shown_feeding_zones",
    "analyze_stored_feeding_zones",
    "compared_convergence_job",
    "hot_spot_convergence_job",
    "shown_feeding_zones_job",
]


def analyze_shown_feeding_zones(
    shown: ShownAnalysis,
    mesh: SurfaceMesh,
    min_prominence_m: float | None,
    report_stage: StageReporter,
) -> FeedingZoneAnalysis:
    """Find the hot spots and feeding zones in the distance field of ``shown``.

    ``mesh`` is the surface mesh the field was computed from. ``min_prominence_m`` is the
    prominence threshold in meters, or ``None`` for the default of the analysis.

    Raises:
        ValueError: The grid has no voxel inside the solid, a voxel inside the solid lies
            outside the bounding box of ``mesh``, or the threshold is invalid. Another mesh
            whose bounding box holds the solid voxels is not an error; only warnings of the
            result can point at it (module docstring).
    """
    return analyze_hot_spots(
        shown.field, mesh, min_prominence_m=min_prominence_m, report_stage=report_stage
    )


def analyze_stored_feeding_zones(
    opened: OpenedProject,
    record: AnalysisRecord,
    min_prominence_m: float | None,
    report_stage: StageReporter,
) -> FeedingZoneAnalysis:
    """Find the hot spots and feeding zones in the distance field a project stored.

    ``record`` is an analysis of ``opened.loaded``; its field is read back from the results
    file and the mesh is that of ``opened.result``.

    Raises:
        ValueError: The stored field is incomplete, the grid has no voxel inside the solid,
            a voxel inside the solid lies outside the bounding box of the mesh, or the
            threshold is invalid. Another mesh whose bounding box holds the solid voxels is
            not an error; only warnings of the result can point at it (module docstring).
        KeyError: The results file is not in the project.
    """
    field = load_distance_field(opened.loaded, record)
    return analyze_hot_spots(
        field, opened.result.mesh, min_prominence_m=min_prominence_m, report_stage=report_stage
    )


def shown_feeding_zones_job(
    shown: ShownAnalysis, mesh: SurfaceMesh, min_prominence_m: float | None
) -> ChildJob[FeedingZoneAnalysis]:
    """:func:`analyze_shown_feeding_zones` in a child process."""
    return feeding_zones_in_child(shown.field, mesh, min_prominence_m)


def hot_spot_convergence_job(
    shown: ShownAnalysis,
    mesh: SurfaceMesh,
    min_prominence_m: float | None,
    *,
    threads: int | None = None,
) -> ChildJob[HotSpotConvergence]:
    """``run_hot_spot_convergence`` of the module ``feeding_zone_extras_job`` in a child process."""
    return convergence_in_child(
        mesh,
        shown.spacing_m,
        min_prominence_m,
        analysis_threads() if threads is None else threads,
        STAGE_HOT_SPOT_CONVERGENCE,
    )


def compared_convergence_job(
    shown: ShownAnalysis,
    mesh: SurfaceMesh,
    min_prominence_m: float | None,
    routes: FeedingAnalysis,
    *,
    threads: int | None = None,
) -> ChildJob[tuple[HotSpotConvergence, FeedingRouteComparison]]:
    """:func:`hot_spot_convergence_job` that also compares ``routes`` with those at h/2."""
    return compared_convergence_in_child(
        mesh,
        shown.spacing_m,
        min_prominence_m,
        analysis_threads() if threads is None else threads,
        STAGE_HOT_SPOT_CONVERGENCE,
        routes,
    )
