"""Background job: hot spots and feeding zones of the analysis the window shows.

The job runs :func:`mrfoundry.workflow.analyze_hot_spots` (ADR 0011, proposed), the step that
follows the distance-field analysis, through :class:`~mrfoundry.app.background_jobs.JobWorker`
like the other jobs of the window: a plain function without Qt that gets its inputs bound with
:func:`functools.partial` plus a stage reporter, and returns its result. Nothing is stored:
the ``.mrcast`` schema has no place for zones yet.

Two entry points differ only in where the distance field comes from:

* :func:`analyze_shown_feeding_zones` takes the field of the
  :class:`~mrfoundry.app.field_analysis.ShownAnalysis` and the surface mesh the window holds;
* :func:`analyze_stored_feeding_zones` reads the field a project stored
  (``mrfoundry.workflow.load_distance_field``) and takes the mesh from the import of the
  project's casting model (:class:`~mrfoundry.app.background_jobs.OpenedProject`).

The stored field is float32 converted to float64, so its zones can differ from those of the
field in memory; the tests record how.

``analyze_hot_spots`` checks the mesh only against the bounding box of the field: it raises
``ValueError`` when a voxel inside the solid has its center more than half a voxel edge
outside the bounding box of the mesh. The job lets that error pass, and
:class:`~mrfoundry.app.background_jobs.JobWorker` reports it as a failure (not as a result).
Another mesh that encloses the solid voxels raises nothing: the job returns zones whose cooling
areas come from that mesh, and only the warnings of the result point at it, above all the
voxel-volume warning (quantity
:data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_QUANTITY`). All quantities are SI;
the stages are ``STAGE_HOT_SPOTS`` and ``STAGE_ZONE_MODULI`` of ``mrfoundry.workflow``.
"""

from __future__ import annotations

from mrfoundry.app.background_jobs import OpenedProject
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import AnalysisRecord
from mrfoundry.workflow import (
    FeedingZoneAnalysis,
    StageReporter,
    analyze_hot_spots,
    load_distance_field,
)

__all__ = ["analyze_shown_feeding_zones", "analyze_stored_feeding_zones"]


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
        ValueError: A voxel inside the solid lies outside the bounding box of ``mesh``, or
            the threshold is invalid. Another mesh that encloses the solid voxels is not an
            error; the voxel-volume warning of the result points at it (module docstring).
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
        ValueError: The stored field is incomplete, a voxel inside the solid lies outside
            the bounding box of the mesh, or the threshold is invalid. Another mesh that
            encloses the solid voxels is not an error; the voxel-volume warning of the result
            points at it (module docstring).
        KeyError: The results file is not in the project.
    """
    field = load_distance_field(opened.loaded, record)
    return analyze_hot_spots(
        field, opened.result.mesh, min_prominence_m=min_prominence_m, report_stage=report_stage
    )
