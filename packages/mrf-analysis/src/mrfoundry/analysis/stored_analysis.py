"""What the version of a stored analysis says about its results.

Several packages show a stored analysis: the application and the assistant. The rules for when its
results are out of date stand here, so that all of them warn about the same analyses; each has its
own words.

Since version 17 of the voxel grid (:data:`~mrfoundry.mesh.GENERATOR_VERSION`), and since version 20
where bodies share an edge, the import turns single triangles that face the wrong way; before, the
overlap of two bodies of such a model was empty in the grid (issue #2752). Only an analysis with the
import warning about such triangles is concerned.
"""

from __future__ import annotations

import re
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
from mrfoundry.mesh import GRID_CHECKS_VERSION
from mrfoundry.mesh.fill_check import (
    FINER_INPUT_ADVICE,
    SURFACE_ORIENTATION_QUANTITY,
    UNRESOLVED_SURFACE_QUANTITY,
)
from mrfoundry.mesh.surface_attribution import SURFACE_BODIES_QUANTITY
from mrfoundry.project import AnalysisRecord, AnalysisWarning

__all__ = [
    "FIRST_TRIANGLE_REPAIR_GRID_VERSION",
    "IMPORT_QUANTITY",
    "predates_grid_checks",
    "predates_triangle_repair",
    "reworded",
    "turned_since_stored",
    "with_casting_named",
    "without_unturned_triangles",
]

FIRST_TRIANGLE_REPAIR_GRID_VERSION: Final = 20
"""The first version of the voxel grid (:data:`~mrfoundry.mesh.GENERATOR_VERSION`) that was made
from a surface with the triangles turned at import, also where bodies share an edge (issue #2560;
version 17 did not turn those). A grid of version 17 to 19 whose triangles still cannot be turned is
reported as well: a new analysis usually gives it the same result, and ends the notice."""

IMPORT_QUANTITY: Final = "import"
"""Quantity of the import warnings that a stored analysis carries (:mod:`mrfoundry.workflow`)."""

_ORIENTATION_QUANTITIES: Final = frozenset(
    {
        SURFACE_BODIES_QUANTITY,
        SURFACE_ORIENTATION_QUANTITY,
        MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.UNKNOWN_ORIENTATION],
        MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
    }
)
"""Quantities of the warnings that come from triangles facing both ways, as programs from before
:data:`FIRST_TRIANGLE_REPAIR_GRID_VERSION` stored them. An open surface, and bodies that share
all edges around a face, also give
:data:`~mrfoundry.mesh.surface_attribution.SURFACE_BODIES_QUANTITY`, but the import turns no
triangle of such a surface."""

_REPAIR_FIRST_ADVICE: Final = (
    "; repair the orientation of the triangles in CAD first, because a finer voxel spacing does "
    "not fill an overlap"
)
"""The end of the stored warning about surface without a voxel nearby (grid version 17 to 19)."""
_TURNED_NOW_ADVICE: Final = (
    "; the triangles that faced the wrong way can be the cause, and the import turns them now: if "
    f"an analysis by this version gives this warning too, {FINER_INPUT_ADVICE}"
)
"""What stands instead of it when the import turns the triangles today."""

_OLD_CASTING_NAME: Final = re.compile(rf"\bregion {CASTING_REGION}\b")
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
    return _whole_number(record, "generator", "version")


def _whole_number(record: AnalysisRecord, entry: str, key: str) -> int | None:
    """A version in the stored description of the grid, or ``None`` when it is no whole number."""
    stored = record.grid.get(entry)
    version = stored.get(key) if isinstance(stored, dict) else None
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


def predates_grid_checks(record: AnalysisRecord | None) -> bool:
    """Whether a check of the voxel grid was added or finds more since ``record`` was stored.

    The warnings of the grid are stored with the analysis and not found again, so one can be
    missing. The grid and the numbers are the same (issue #2678). An analysis without a readable
    version of the checks (:data:`~mrfoundry.mesh.GRID_CHECKS_VERSION`) counts as an older one.
    """
    if record is None:
        return False
    version = _whole_number(record, "generation", "checks_version")
    return version is None or version < int(GRID_CHECKS_VERSION)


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
    than a voxel diagonal apart or about surface without a voxel nearby; the latter without its
    advice to repair the triangles first.
    """
    warnings = tuple(stored)
    if not turned_since_stored(record, current):
        return warnings
    return tuple(
        _without_repair_advice(warning)
        for warning in warnings
        if not _is_about_orientation(warning)
    )


def _without_repair_advice(warning: AnalysisWarning) -> AnalysisWarning:
    message = warning.message
    if warning.quantity != UNRESOLVED_SURFACE_QUANTITY or not message.endswith(
        _REPAIR_FIRST_ADVICE
    ):
        return warning
    message = message.removesuffix(_REPAIR_FIRST_ADVICE) + _TURNED_NOW_ADVICE
    return warning.model_copy(update={"message": message})


def with_casting_named(stored: Iterable[AnalysisWarning]) -> tuple[AnalysisWarning, ...]:
    """``stored`` with the casting named as in the warnings of today.

    Earlier versions called it "region 1", which reads like zone 1, and the warnings of a casting
    with one zone would be listed twice. A stored analysis has only the modulus of the casting.
    """
    return tuple(
        w.model_copy(update={"message": _OLD_CASTING_NAME.sub(CASTING_NAME, w.message, count=1)})
        if w.quantity in _CASTING_NAME_QUANTITIES
        else w
        for w in stored
    )


def reworded(stored: Iterable[AnalysisWarning]) -> tuple[AnalysisWarning, ...]:
    """``stored`` with every change of words that a function of this module can make.

    For telling whether a text comes from the file. Add each new change of words here.
    """
    return with_casting_named(_without_repair_advice(warning) for warning in stored)


def _is_about_orientation(warning: AnalysisWarning) -> bool:
    if warning.quantity == IMPORT_QUANTITY:
        return warning.code == ImportWarningCode.INCONSISTENT_WINDING.value
    if warning.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY:
        return warning.value is None  # with a value, the overlap of bodies is the cause
    return warning.quantity in _ORIENTATION_QUANTITIES
