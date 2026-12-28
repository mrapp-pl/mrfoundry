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

An analysis of version 5 or older can also come from an older voxel grid. Since version 17 of the
grid (:data:`~mrfoundry.mesh.GENERATOR_VERSION`) the import turns single triangles that face the
wrong way; before, the overlap of two bodies of such a model was empty in the grid
(issue #2752). Only an analysis with the import warning about such triangles is concerned. Its
stored warnings that come from those triangles advise to repair the model, which is needless when
the import turns them today: :func:`without_unturned_triangles` leaves them out (issue #2774).

This module does not import Qt, so the ``mrf`` command can use it.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.feeding import FEEDING_HEUVERS_DEFICIT_QUANTITY, FeedingAnalysis
from mrfoundry.analysis.modulus import (
    MODULUS_REFERENCE_VOLUME_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    VolumeFallback,
)
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode
from mrfoundry.mesh.surface_attribution import SURFACE_BODIES_QUANTITY
from mrfoundry.project import AnalysisRecord, AnalysisWarning

__all__ = [
    "CONVERGENCE_NOTE",
    "FIRST_SURFACE_DISTANCE_VERSION",
    "FIRST_TRIANGLE_REPAIR_GRID_VERSION",
    "NEWER_DISTANCE_ANALYSIS_QUANTITY",
    "OLD_DISTANCE_ANALYSIS_QUANTITY",
    "PADDING_NOTE",
    "UNTURNED_TRIANGLES_QUANTITY",
    "advises_padding",
    "measured_to_voxel_centers",
    "newer_analysis_version",
    "newer_distance_analysis_warnings",
    "old_distance_analysis_warnings",
    "outdated_analysis_version",
    "predates_triangle_repair",
    "turned_since_stored",
    "without_unturned_triangles",
]

OLD_DISTANCE_ANALYSIS_QUANTITY: Final = "distance_analysis_version"
"""Quantity of the warning; its value is the stored version and its range starts at the present."""
NEWER_DISTANCE_ANALYSIS_QUANTITY: Final = "newer_distance_analysis_version"
"""Quantity of the warning about a newer version. It has no value: the number of a version that
this program does not know can be too large for one."""
UNTURNED_TRIANGLES_QUANTITY: Final = "stored_before_triangle_repair"
"""Quantity of the warning about a grid of a surface whose triangles were not turned yet. It has no
value."""

CONVERGENCE_NOTE: Final = (
    "the check calculates new distance fields with the current version, so its numbers cannot be "
    "compared with those of the stored field"
)
"""Shown with the convergence check of a field that was :func:`measured_to_voxel_centers`; the
general warning (:func:`old_distance_analysis_warnings`) does not know of the check."""
PADDING_NOTE: Final = (
    "the deficits come from the old distance field, so the padding of the necks can be too small"
)
"""Shown with the advice to pad necks (:func:`advises_padding`) from a field that was
:func:`measured_to_voxel_centers`."""

FIRST_SURFACE_DISTANCE_VERSION: Final = 5
"""The first version of the distance analysis
(:data:`~mrfoundry.analysis.distance_analysis.ANALYSIS_VERSION`) that measured to the surface of the
casting and not to the voxel centers outside it."""
FIRST_TRIANGLE_REPAIR_GRID_VERSION: Final = 17
"""The first version of the voxel grid (:data:`~mrfoundry.mesh.GENERATOR_VERSION`) that was made
from a surface with the triangles turned at import."""

_IMPORT_QUANTITY: Final = "import"
"""Quantity of the import warnings that a stored analysis carries (:mod:`mrfoundry.workflow`)."""

_ORIENTATION_QUANTITIES: Final = frozenset(
    {
        SURFACE_BODIES_QUANTITY,
        MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.UNKNOWN_ORIENTATION],
    }
)
"""Quantities of the warnings that come from triangles facing both ways, as programs from before
:data:`FIRST_TRIANGLE_REPAIR_GRID_VERSION` stored them. An open surface and shared
edges also give :data:`~mrfoundry.mesh.surface_attribution.SURFACE_BODIES_QUANTITY`, but the import
turns no triangle of such a surface."""


def outdated_analysis_version(record: AnalysisRecord | None) -> str | None:
    """The stored version of the distance analysis when it is older than the present one."""
    if record is None or not record.is_older_than(ANALYSIS_VERSION):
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


def _grid_version(record: AnalysisRecord) -> int | None:
    """The version of the stored voxel grid, or ``None`` when it cannot be compared."""
    generator = record.grid.get("generator")
    version = generator.get("version") if isinstance(generator, dict) else None
    if not (isinstance(version, str) and version.isascii() and version.isdigit()):
        return None
    try:
        return int(version)
    except ValueError:  # more digits than Python converts
        return None


def predates_triangle_repair(record: AnalysisRecord | None) -> bool:
    """Whether the grid was made of triangles facing both ways, which the import turns today.

    True for an older grid whose analysis has the import warning about such triangles. The other
    analyses of that time have the same results today, so they are not reported.
    """
    if record is None:
        return False
    version = _grid_version(record)
    return (
        version is not None
        and version < FIRST_TRIANGLE_REPAIR_GRID_VERSION
        and any(
            warning.quantity == _IMPORT_QUANTITY
            and warning.code == ImportWarningCode.INCONSISTENT_WINDING.value
            for warning in record.warnings
        )
    )


def turned_since_stored(record: AnalysisRecord | None, current: Iterable[ImportWarning]) -> bool:
    """Whether the import now turns triangles that it did not turn when ``record`` was stored.

    ``current`` are the warnings of reading the model now.
    """
    turned = any(warning.code is ImportWarningCode.TRIANGLES_TURNED for warning in current)
    return turned and predates_triangle_repair(record)


def without_unturned_triangles(
    stored: Iterable[AnalysisWarning],
    record: AnalysisRecord | None,
    current: Iterable[ImportWarning],
) -> tuple[AnalysisWarning, ...]:
    """``stored`` without the advice to repair triangles that the import turns today.

    ``stored`` are the warnings of ``record`` and ``current`` those of reading its model now. When
    the import turns the triangles only now (:func:`turned_since_stored`), the warnings caused by
    their orientation are left out: they advise to repair the model in CAD, but running the analysis
    again is enough. A warning that can have another cause stays, such as the one about bodies less
    than a voxel diagonal apart or about surface without a voxel nearby.
    """
    warnings = tuple(stored)
    if not turned_since_stored(record, current):
        return warnings
    return tuple(warning for warning in warnings if not _is_about_orientation(warning))


def _is_about_orientation(warning: AnalysisWarning) -> bool:
    if warning.quantity == _IMPORT_QUANTITY:
        return warning.code == ImportWarningCode.INCONSISTENT_WINDING.value
    if warning.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY:
        return warning.value is None  # with a value, the overlap of bodies is the cause
    return warning.quantity in _ORIENTATION_QUANTITIES


def old_distance_analysis_warnings(record: AnalysisRecord | None) -> tuple[AnalysisWarning, ...]:
    """The warnings for what is taken from the distance field of an older ``record``.

    One for an older version of the analysis and one for a grid from before the import turned
    triangles (:func:`predates_triangle_repair`). They are made when the results are shown and are
    never stored.
    """
    return (*_old_version_warnings(record), *_unturned_triangles_warnings(record))


def _unturned_triangles_warnings(record: AnalysisRecord | None) -> tuple[AnalysisWarning, ...]:
    if not predates_triangle_repair(record):
        return ()
    return (
        AnalysisWarning(
            code="stored_before_triangle_repair",
            message=(
                "the analysis was stored before mrFOUNDRY turned triangles that face the wrong way "
                "at import, and the model has such triangles: the modulus, the hot spots, the "
                "feeding zones, the necks, the feeding routes and the padding advice can be wrong; "
                "run the analysis again (mrf analyze)"
            ),
            quantity=UNTURNED_TRIANGLES_QUANTITY,
        ),
    )


def _old_version_warnings(record: AnalysisRecord | None) -> tuple[AnalysisWarning, ...]:
    stored = outdated_analysis_version(record)
    if stored is None:
        return ()
    return (
        AnalysisWarning(
            code="old_distance_analysis",
            message=(
                f"the distance field was stored by an older distance analysis (v{stored}, current "
                f"v{ANALYSIS_VERSION}): the hot spot radii, the shape factors, the feeding zones, "
                "the necks, the feeding routes and the padding advice taken from it can be wrong; "
                "run the analysis again (mrf analyze)"
            ),
            quantity=OLD_DISTANCE_ANALYSIS_QUANTITY,
            value=float(int(stored)),
            valid_min=float(int(ANALYSIS_VERSION)),
            unit="1",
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
