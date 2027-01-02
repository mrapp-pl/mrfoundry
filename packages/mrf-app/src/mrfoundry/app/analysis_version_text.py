"""Notice that a stored analysis comes from another version of the distance analysis.

The project keeps the distance field and the version of the analysis that made it
(:data:`~mrfoundry.analysis.distance_analysis.ANALYSIS_VERSION`). The hot spots, necks and feeding
routes are found again with the present methods each time, but in the stored field. A field of an
older version can give other radii: up to version 4 it was measured to the voxel centers outside the
casting and not to its surface (issue #2579). Nothing is calculated again and the stored data stays
as it is; the user is asked to repeat the analysis.

An analysis of a newer version was stored by a later version of the program (issue #2580). Running
it again here would only add a result of an older method, so the user is asked to update the
program.

An analysis can also come from an older voxel grid. Since version 17 of the grid
(:data:`~mrfoundry.mesh.GENERATOR_VERSION`), since version 20 where bodies share an edge, and since
version 24 where bodies touch in an STL file, the import turns single triangles that face the wrong
way; before, the overlap of two bodies of such a model was empty in the grid (issue #2752). Only an
analysis with the import warning about such triangles is concerned. Its stored warnings that come
from those triangles advise to repair the model, which is needless when the import turns them today:
:func:`without_unturned_triangles` leaves them out (issue #2774).

An analysis can also have been calculated in another size (issue #2907): early versions read some
STEP files in millimeters 1000 times too small. :func:`analyzed_in_another_size` compares the voxel
grid of the analysis with the model as it is read today. The import step of the project does not
tell it, because it keeps the old size also after a new analysis.

The warnings of the voxel grid are stored with the analysis and not found again, so an analysis from
before a check of the grid was added can lack one (issue #2678). Its numbers are the same, so
:func:`grid_checks_warnings` says only that, and only when no other notice about the version is
there.

This module does not import Qt, so the ``mrf`` command can use it.
"""

from __future__ import annotations

import weakref
from collections.abc import Iterable
from dataclasses import replace
from typing import TYPE_CHECKING, Final

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION, OLDEST_CURRENT_FIELD_VERSION
from mrfoundry.analysis.feeding import FEEDING_HEUVERS_DEFICIT_QUANTITY, FeedingAnalysis
from mrfoundry.analysis.modulus import (
    MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
    MODULUS_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
    MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    VolumeFallback,
)
from mrfoundry.analysis.stored_analysis import (
    FIRST_TRIANGLE_REPAIR_GRID_VERSION,
    IMPORT_QUANTITY,
    OLDER_CLOSED_GAPS_QUANTITY,
    OtherSize,
    grid_of_another_size,
    predates_grid_checks,
    predates_triangle_repair,
    turned_since_stored,
    without_unturned_triangles,
)
from mrfoundry.app.modulus_text import newer_modulus_version
from mrfoundry.app.wall_text import format_length_mm
from mrfoundry.geometry.surface_mesh import ImportWarning, SurfaceMesh
from mrfoundry.mesh.surface_attribution import SURFACE_BORDER_WIDTH_QUANTITY
from mrfoundry.project import AnalysisRecord, AnalysisWarning

if TYPE_CHECKING:
    from mrfoundry.workflow import FeedingZoneAnalysis, ImportResult

__all__ = [
    "CONVERGENCE_NOTE",
    "FIRST_SURFACE_DISTANCE_VERSION",
    "FIRST_TRIANGLE_REPAIR_GRID_VERSION",
    "GRID_CHECKS_NOTE",
    "GRID_CHECKS_QUANTITY",
    "NEWER_DISTANCE_ANALYSIS_QUANTITY",
    "OLD_DISTANCE_ANALYSIS_QUANTITY",
    "OTHER_SIZE_QUANTITY",
    "PADDING_NOTE",
    "TURNED_CONVERGENCE_NOTE",
    "TURNED_SURFACE_REASON",
    "UNTURNED_TRIANGLES_QUANTITY",
    "OtherSize",
    "advises_padding",
    "analyzed_in_another_size",
    "grid_checks_warnings",
    "lacks_grid_checks",
    "listed_warnings",
    "measured_to_voxel_centers",
    "newer_analysis_version",
    "newer_distance_analysis_warnings",
    "old_distance_analysis_warnings",
    "other_size_text",
    "other_size_warnings",
    "outdated_analysis_version",
    "predates_grid_checks",
    "predates_triangle_repair",
    "surface_turned_since_stored",
    "turned_since_stored",
    "with_current_closed_gaps_advice",
    "with_turned_surface_reason",
    "without_new_analysis_advice",
    "without_other_size_results",
    "without_past_import_warnings",
    "without_unturned_triangles",
]

OLD_DISTANCE_ANALYSIS_QUANTITY: Final = "distance_analysis_version"
"""Quantity of the warning; its value is the stored version and its range starts at the present."""
NEWER_DISTANCE_ANALYSIS_QUANTITY: Final = "newer_distance_analysis_version"
"""Quantity of the warning about a newer version. It has no value: the number of a version that
this program does not know can be too large for one."""
UNTURNED_TRIANGLES_QUANTITY: Final = "stored_before_triangle_repair"
"""Quantity of the warning about a grid of a surface whose triangles were not turned yet. Its value
and range are those of :data:`OLD_DISTANCE_ANALYSIS_QUANTITY` when the version of the analysis is
older too, and it has none otherwise."""
OTHER_SIZE_QUANTITY: Final = "analyzed_in_another_size"
"""Quantity of the warning about an analysis of the model in another size. It has no value."""
GRID_CHECKS_QUANTITY: Final = "stored_before_grid_checks"
"""Quantity of the warning that a check of the voxel grid is newer than the analysis. It has no
value."""
GRID_CHECKS_NOTE: Final = (
    "stored before a check of the voxel grid was added, so a warning can be missing; the missing "
    "check does not change the numbers"
)
"""What :func:`lacks_grid_checks` means for an analysis, without what to do about it."""

CONVERGENCE_NOTE: Final = (
    "the check calculates new distance fields with the current version, so its numbers cannot be "
    "compared with those of the stored field"
)
"""Shown with the convergence check of a field that was :func:`measured_to_voxel_centers`; the
general warning (:func:`old_distance_analysis_warnings`) does not know of the check."""
TURNED_CONVERGENCE_NOTE: Final = (
    "the import now turns triangles that face the wrong way, which it did not do when the analysis "
    "was stored, so the check can be about another shape: do not take its result for the hot "
    "spots, necks and feeding routes of the stored analysis"
)
"""Shown right after a result of the convergence check when :func:`surface_turned_since_stored`:
the check looks at the model as it is read today (issue #2908). The shape is another one where
bodies overlap or touch; turned triangles of a body on its own do not change the voxel grid."""
PADDING_NOTE: Final = (
    "the deficits come from the old distance field, so the padding of the necks can be too small"
)
"""Shown with the advice to pad necks (:func:`advises_padding`) from a field that was
:func:`measured_to_voxel_centers`."""

FIRST_SURFACE_DISTANCE_VERSION: Final = 5
"""The first version of the distance analysis
(:data:`~mrfoundry.analysis.distance_analysis.ANALYSIS_VERSION`) that measured to the surface of the
casting and not to the voxel centers outside it."""

TURNED_SURFACE_REASON: Final = "the triangles were turned after the analysis was stored"
"""Why the volumes are counted in whole voxels when :func:`surface_turned_since_stored`."""
_TURNED_SURFACE_MESSAGE: Final = (
    "the volume V of the modulus V/A is counted in whole voxels, so the modulus of a feeding zone "
    f"can be several percent too large or too small: {TURNED_SURFACE_REASON}"
)

_OTHER_MODEL_ADVICE: Final = "; run the analysis again on this model"
"""The end of the warning of :mod:`mrfoundry.analysis.modulus` that the volume is counted in whole
voxels because the grid was made from another surface."""

_CLOSED_GAPS_MESSAGE: Final = (
    "an older modulus method warned of cooling area in closed gaps between bodies of this model; "
    "gaps no wider than the error of its facets count as contact now, and the current analysis "
    "tells whether wider ones are left: if the bodies touch there, the modulus is too small"
)
"""The warning of :func:`~mrfoundry.analysis.stored_analysis.with_closed_gaps_of_today` for a
project with a current analysis."""

_OTHER_SIZE_QUANTITIES: Final = frozenset(
    {
        MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.OTHER_SOLID],
        MODULUS_VOLUME_DEVIATION_QUANTITY,
        MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
        MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
        MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY,
        MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
        MODULUS_UNRESOLVED_WALLS_QUANTITY,
        MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
        MODULUS_SURFACE_QUANTITY,
        SURFACE_BORDER_WIDTH_QUANTITY,
    }
)
"""Quantities of the warnings that compare the surface of the model with the voxel grid. With a grid
of another size they say nothing about the casting, and a finer voxel spacing does not help."""


def analyzed_in_another_size(
    record: AnalysisRecord | None, imported: ImportResult | None
) -> OtherSize | None:
    """Both sizes when ``record`` was calculated with the model in another size, else ``None``.

    ``imported`` is the model as it is read now. Only an analysis of the same file is compared:
    another model has another size for a good reason, and other warnings are about it.
    """
    if record is None or imported is None or record.input_model.sha256 != imported.sha256:
        return None
    return grid_of_another_size(record, _kept_extent_m(imported.mesh))


_extents_m: weakref.WeakKeyDictionary[SurfaceMesh, tuple[float, float, float]] = (
    weakref.WeakKeyDictionary()
)
"""The sizes :func:`_kept_extent_m` has read, kept as long as their surface.

A surface is immutable and is compared by identity, so a size never goes stale.
"""


def _kept_extent_m(mesh: SurfaceMesh) -> tuple[float, float, float]:
    """``mesh.extent_m``, read once per surface.

    ``extent_m`` goes through all vertices at every read, and the window asks for the size several
    times for each stored analysis whenever it writes its texts (issue #3306).
    """
    kept = _extents_m.get(mesh)
    if kept is None:
        x_m, y_m, z_m = (float(side) for side in mesh.extent_m)
        kept = _extents_m[mesh] = (x_m, y_m, z_m)
    return kept


def other_size_text(size: OtherSize) -> str:
    """What is wrong with an analysis in another size, without what to do about it."""
    grid, model = (
        " x ".join(format_length_mm(side) for side in sides)
        for sides in (size.grid_m, size.model_m)
    )
    return (
        f"calculated with the model in another size: the voxel grid measures {grid} mm, the model "
        f"as it is read today {model} mm; do not use the results"
    )


def other_size_warnings(
    size: OtherSize | None, record: AnalysisRecord | None, current_number: int | None = None
) -> tuple[AnalysisWarning, ...]:
    """The warning for the hot spots found in the field of an analysis in another size, or nothing.

    It stands for :func:`old_distance_analysis_warnings` too: one new analysis is enough, and with
    a wrong size the version no longer matters. ``current_number`` is as there. An analysis of a
    newer version gets no advice here, because :func:`newer_distance_analysis_warnings` gives it.
    """
    if size is None:
        return ()
    message = f"the analysis was {other_size_text(size)}"
    if current_number is not None:
        message += f"; {_use_analysis(current_number)}"
    elif newer_analysis_version(record) is None:
        message += "; run the analysis again (mrf analyze)"
    return (
        AnalysisWarning(code=OTHER_SIZE_QUANTITY, message=message, quantity=OTHER_SIZE_QUANTITY),
    )


def without_past_import_warnings(
    stored: Iterable[AnalysisWarning], current: Iterable[ImportWarning]
) -> tuple[AnalysisWarning, ...]:
    """``stored`` without the import warnings that reading the model now does not give.

    For an analysis in another size: they are about the model in that size.
    """
    codes = {warning.code.value for warning in current}
    return tuple(w for w in stored if w.quantity != IMPORT_QUANTITY or w.code in codes)


def listed_warnings(
    stored: Iterable[AnalysisWarning],
    record: AnalysisRecord | None,
    current: Iterable[ImportWarning],
    other_size: OtherSize | None,
) -> tuple[AnalysisWarning, ...]:
    """The ``stored`` warnings that the window lists and counts for ``record``.

    Without those that a notice about the analysis makes needless
    (:func:`without_unturned_triangles` and, with ``other_size``,
    :func:`without_past_import_warnings`).
    """
    found = tuple(current)
    warnings = without_unturned_triangles(stored, record, found)
    return warnings if other_size is None else without_past_import_warnings(warnings, found)


def without_other_size_results(result: FeedingZoneAnalysis) -> FeedingZoneAnalysis:
    """``result``, found in a field of another size, without the warnings that only say so.

    :func:`other_size_warnings` says it once and what to do.
    """

    def kept(warnings: Iterable[AnalysisWarning]) -> tuple[AnalysisWarning, ...]:
        return tuple(w for w in warnings if w.quantity not in _OTHER_SIZE_QUANTITIES)

    zones = tuple(replace(zone, warnings=kept(zone.warnings)) for zone in result.zones)
    return replace(result, zones=zones, warnings=kept(result.warnings))


def outdated_analysis_version(record: AnalysisRecord | None) -> str | None:
    """The stored version of the distance analysis when the present one gives another field.

    The field of version 6 is that of version 7, which only takes the maximum distance between the
    voxel centers, so a record of version 6 is not outdated.
    """
    if record is None or not record.is_older_than(OLDEST_CURRENT_FIELD_VERSION):
        return None
    return record.version


def measured_to_voxel_centers(record: AnalysisRecord | None) -> bool:
    """Whether the stored field is of a version before :data:`FIRST_SURFACE_DISTANCE_VERSION`.

    The radii of such a field can be wrong for any casting. A field of version 5 differs from one of
    version 6 only where a body or a cavity runs through itself; the general warning covers it.
    """
    return record is not None and record.is_older_than(str(FIRST_SURFACE_DISTANCE_VERSION))


def advises_padding(routes: FeedingAnalysis) -> bool:
    """Whether a warning of the feeding routes advises to pad necks."""
    return any(w.quantity == FEEDING_HEUVERS_DEFICIT_QUANTITY for w in routes.warnings)


def newer_analysis_version(record: AnalysisRecord | None) -> str | None:
    """The stored version of the distance analysis when it is newer than the present one."""
    if record is None or not record.is_newer_than(ANALYSIS_VERSION):
        return None
    return record.version


def surface_turned_since_stored(
    record: AnalysisRecord | None, imported: ImportResult | None
) -> bool:
    """Whether the surface no longer fits the stored grid because its triangles were turned.

    Unlike :func:`turned_since_stored` it also asks that ``imported``, the model as it is read now,
    is the file that was analyzed, in the same unit. Another model can have turned triangles too,
    but they are not why its surface does not fit the grid.
    """
    if record is None or imported is None:
        return False
    analyzed = record.input_model
    return (
        analyzed.sha256 == imported.sha256
        and analyzed.scale_to_m == imported.scale_to_m
        and turned_since_stored(record, imported.warnings)
    )


def with_turned_surface_reason(warnings: Iterable[AnalysisWarning]) -> tuple[AnalysisWarning, ...]:
    """``warnings`` of the hot spot step, for a :func:`surface_turned_since_stored`.

    The step cannot tell a turned surface from another model, so its warning that the volume is
    counted in whole voxels gives another model as the reason and asks for a new analysis. Here it
    gives the triangles; :func:`old_distance_analysis_warnings` says what to do.
    """
    quantity = MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.OTHER_SOLID]
    return tuple(
        warning.model_copy(update={"message": _TURNED_SURFACE_MESSAGE})
        if warning.quantity == quantity
        else warning
        for warning in warnings
    )


def without_new_analysis_advice(
    warnings: Iterable[AnalysisWarning], current_number: int | None = None
) -> tuple[AnalysisWarning, ...]:
    """``warnings`` of the hot spot step for an old analysis of a project with a current one.

    When the old analysis is of another model, the step also asks for a new analysis on this model,
    but the current one is of this model. The reason stays. ``current_number`` is given when no
    other notice names the current analysis; the warning then does.
    """
    advice = "" if current_number is None else f"; {_use_analysis(current_number)}"
    quantity = MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.OTHER_SOLID]
    return tuple(
        warning.model_copy(
            update={"message": warning.message.removesuffix(_OTHER_MODEL_ADVICE) + advice}
        )
        if warning.quantity == quantity and warning.message.endswith(_OTHER_MODEL_ADVICE)
        else warning
        for warning in warnings
    )


def with_current_closed_gaps_advice(
    warnings: Iterable[AnalysisWarning], current_number: int
) -> tuple[AnalysisWarning, ...]:
    """``warnings``, where the one about closed gaps of an older modulus method names an analysis.

    :func:`~mrfoundry.analysis.stored_analysis.with_closed_gaps_of_today` does not know the other
    analyses of the project, so its warning asks for a new one. ``current_number`` is the number of
    the current one, whose own warnings say whether wider gaps are left (issue #3342).
    """
    message = f"{_CLOSED_GAPS_MESSAGE}; {_use_analysis(current_number)}"
    return tuple(
        warning.model_copy(update={"message": message})
        if warning.quantity == OLDER_CLOSED_GAPS_QUANTITY
        else warning
        for warning in warnings
    )


def _use_analysis(number: int) -> str:
    return f"analysis {number} is current; use --analysis {number}"


def old_distance_analysis_warnings(
    record: AnalysisRecord | None, current_number: int | None = None
) -> tuple[AnalysisWarning, ...]:
    """The warning for what is taken from the distance field of an older ``record``, or nothing.

    There are two causes: an older version of the analysis and a grid from before the import turned
    triangles (:func:`predates_triangle_repair`). A record with both gets one warning that names
    both, because one new analysis is enough: its quantity is :data:`UNTURNED_TRIANGLES_QUANTITY`,
    with the versions as in the warning about the version alone. The warning is made when the
    results are shown and is never stored.

    ``current_number`` is the number, as ``mrf info`` lists it, of an analysis of the same project
    that is current (:func:`~mrfoundry.app.workflow_status.current_field_analysis`). The message
    then names it instead of asking for a new analysis (issue #2775).
    """
    stored = outdated_analysis_version(record)
    unturned = predates_triangle_repair(record)
    if stored is None and not unturned:
        return ()
    versions = f"(v{stored}, current v{ANALYSIS_VERSION})"
    if not unturned:
        message = (
            f"the distance field was stored by an older distance analysis {versions}: the hot spot "
            "radii, the shape factors, the feeding zones and their moduli, the necks, the feeding "
            "routes and the padding advice taken from it can be wrong"
        )
    elif stored is None:
        message = (
            "the analysis was stored before mrFOUNDRY turned triangles that face the wrong way at "
            "import, and the model has such triangles: the modulus, the hot spots, the feeding "
            "zones and their moduli, the necks, the feeding routes and the padding advice can be "
            "wrong"
        )
    else:
        message = (
            f"the distance field was stored by an older distance analysis {versions}, before "
            "mrFOUNDRY turned triangles that face the wrong way at import, and the model has such "
            "triangles: the modulus, the hot spot radii, the shape factors, the feeding zones and "
            "their moduli, the necks, the feeding routes and the padding advice can be wrong"
        )
    advice = (
        "run the analysis again (mrf analyze)"
        if current_number is None
        else _use_analysis(current_number)
    )
    return (
        AnalysisWarning(
            code="stored_before_triangle_repair" if unturned else "old_distance_analysis",
            message=f"{message}; {advice}",
            quantity=UNTURNED_TRIANGLES_QUANTITY if unturned else OLD_DISTANCE_ANALYSIS_QUANTITY,
            value=None if stored is None else float(int(stored)),
            valid_min=None if stored is None else float(int(ANALYSIS_VERSION)),
            unit=None if stored is None else "1",
        ),
    )


def lacks_grid_checks(record: AnalysisRecord | None) -> bool:
    """Whether a notice has to say that ``record`` is from before a check of the voxel grid.

    Not when a notice about another version is there: it asks for a new analysis or, for a newer
    version (also of the modulus method), to update the program.
    """
    return (
        record is not None
        and predates_grid_checks(record)
        and newer_modulus_version(record.modulus) is None
        and outdated_analysis_version(record) is None
        and newer_analysis_version(record) is None
        and not predates_triangle_repair(record)
    )


def grid_checks_warnings(
    record: AnalysisRecord | None, checked_number: int | None = None
) -> tuple[AnalysisWarning, ...]:
    """The warning for the hot spots of an analysis that :func:`lacks_grid_checks`, or nothing.

    ``checked_number`` is the number of a current analysis with all checks
    (:func:`~mrfoundry.app.workflow_status.checked_field_analysis`), which the message then names.
    It is made when the results are shown and is never stored.
    """
    if not lacks_grid_checks(record):
        return ()
    advice = (
        "run the analysis again (mrf analyze)"
        if checked_number is None
        else _use_analysis(checked_number)
    )
    return (
        AnalysisWarning(
            code=GRID_CHECKS_QUANTITY,
            message=f"the analysis was {GRID_CHECKS_NOTE}; {advice}",
            quantity=GRID_CHECKS_QUANTITY,
        ),
    )


def newer_distance_analysis_warnings(record: AnalysisRecord | None) -> tuple[AnalysisWarning, ...]:
    """The warning for what this program takes from a field of a newer version, or nothing.

    It is made when the results are shown and is never stored.
    """
    stored = newer_analysis_version(record)
    if stored is None:
        return ()
    return (
        AnalysisWarning(
            code="newer_distance_analysis",
            message=(
                "the distance field was stored by a newer version of mrFOUNDRY (distance analysis "
                f"v{stored}, this program v{ANALYSIS_VERSION}): the hot spot radii, the shape "
                "factors, the feeding zones, the necks, the feeding routes and the padding advice "
                "that this program takes from it can be wrong; update mrFOUNDRY"
            ),
            quantity=NEWER_DISTANCE_ANALYSIS_QUANTITY,
        ),
    )
