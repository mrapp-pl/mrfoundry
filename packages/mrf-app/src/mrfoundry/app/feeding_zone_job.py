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

A mesh that is not the one of the field makes ``analyze_hot_spots`` raise ``ValueError``; the
job lets it pass, and :class:`~mrfoundry.app.background_jobs.JobWorker` reports it as a failure
(not as a result). All quantities are SI; the stages are ``STAGE_HOT_SPOTS`` and
``STAGE_ZONE_MODULI`` of ``mrfoundry.workflow``.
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
        ValueError: ``mesh`` is not the mesh of the field, or the threshold is invalid.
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
        ValueError: The stored field is incomplete, or the mesh is not the mesh of the field.
        KeyError: The results file is not in the project.
    """
    field = load_distance_field(opened.loaded, record)
    return analyze_hot_spots(
        field, opened.result.mesh, min_prominence_m=min_prominence_m, report_stage=report_stage
    )
