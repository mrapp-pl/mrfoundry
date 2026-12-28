"""What the version of a stored analysis says about its results.

Several packages show a stored analysis: the application and the assistant. The rules for when its
results are out of date stand here, so that all of them warn about the same analyses; each has its
own words.

Since version 17 of the voxel grid (:data:`~mrfoundry.mesh.GENERATOR_VERSION`) the import turns
single triangles that face the wrong way; before, the overlap of two bodies of such a model was
empty in the grid (issue #2752). Only an analysis with the import warning about such triangles is
concerned.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from mrfoundry.analysis.modulus import (
    CASTING_NAME,
    CASTING_REGION,
    MODULUS_REFERENCE_VOLUME_QUANTITY,
    MODULUS_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_QUANTITY,
    VolumeFallback,
)
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode
from mrfoundry.mesh.surface_attribution import SURFACE_BODIES_QUANTITY
from mrfoundry.project import AnalysisRecord, AnalysisWarning

__all__ = [
    "FIRST_TRIANGLE_REPAIR_GRID_VERSION",
    "IMPORT_QUANTITY",
    "predates_triangle_repair",
    "turned_since_stored",
    "with_casting_named",
    "without_unturned_triangles",
]

FIRST_TRIANGLE_REPAIR_GRID_VERSION: Final = 17
"""The first version of the voxel grid (:data:`~mrfoundry.mesh.GENERATOR_VERSION`) that was made
from a surface with the triangles turned at import."""

IMPORT_QUANTITY: Final = "import"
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

_OLD_CASTING_NAME: Final = f"region {CASTING_REGION} "
"""What the warnings of the modulus of the casting called it before issue #2641."""

_CASTING_NAME_QUANTITIES: Final = frozenset(
    {
        MODULUS_SURFACE_QUANTITY,
        MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
        MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
        MODULUS_VOLUME_DEVIATION_QUANTITY,
        MODULUS_VOLUME_QUANTITY,
    }
)
"""Quantities of the warnings of a modulus that say which one it is."""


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
            warning.quantity == IMPORT_QUANTITY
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


def with_casting_named(stored: Iterable[AnalysisWarning]) -> tuple[AnalysisWarning, ...]:
    """``stored`` with the casting named as in the warnings of today.

    Earlier versions called it "region 1", which reads like zone 1, and the warnings of a casting
    with one zone would be listed twice. A stored analysis has only the modulus of the casting.
    """
    return tuple(
        w.model_copy(
            update={"message": w.message.replace(_OLD_CASTING_NAME, f"{CASTING_NAME} ", 1)}
        )
        if w.quantity in _CASTING_NAME_QUANTITIES
        else w
        for w in stored
    )


def _is_about_orientation(warning: AnalysisWarning) -> bool:
    if warning.quantity == IMPORT_QUANTITY:
        return warning.code == ImportWarningCode.INCONSISTENT_WINDING.value
    if warning.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY:
        return warning.value is None  # with a value, the overlap of bodies is the cause
    return warning.quantity in _ORIENTATION_QUANTITIES
