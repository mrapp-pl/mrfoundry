"""What the version of a stored analysis says about its results.

Several packages show a stored analysis: the application and the assistant. The rules for when its
results are out of date stand here, so that all of them warn about the same analyses; each has its
own words.

Since version 17 of the voxel grid (:data:`~mrfoundry.mesh.GENERATOR_VERSION`), since version 20
where bodies share an edge, and since version 24 where bodies touch in an STL file, the import turns
single triangles that face the wrong way; before, the overlap of two bodies of such a model was
empty in the grid (issue #2752). Only an analysis with the import warning about such triangles is
concerned.

An analysis of the same model file can also have been calculated in another size
(:func:`grid_of_another_size`). None of its values are of use then.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from mrfoundry.analysis.closed_gaps import MODULUS_CLOSED_GAPS_QUANTITY
from mrfoundry.analysis.modulus import (
    CASTING_NAME,
    CASTING_REGION,
    MODULUS_CONTACT_GAPS_QUANTITY,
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
    "FIRST_CONTACT_GAP_MODULUS_VERSION",
    "FIRST_TRIANGLE_REPAIR_GRID_VERSION",
    "IMPORT_QUANTITY",
    "OLDER_CLOSED_GAPS_QUANTITY",
    "OtherSize",
    "grid_of_another_size",
    "predates_grid_checks",
    "predates_triangle_repair",
    "turned_since_stored",
    "with_casting_named",
    "with_closed_gaps_of_today",
    "without_unturned_triangles",
]

FIRST_TRIANGLE_REPAIR_GRID_VERSION: Final = 24
"""The first version of the voxel grid (:data:`~mrfoundry.mesh.GENERATOR_VERSION`) that was made
from a surface with the triangles turned at import, also where bodies share an edge (issue #2560;
version 17 did not turn those) or touch in an STL file (issue #2681; version 20 left some of those
as they were). A grid of version 17 to 23 whose triangles still cannot be turned is reported as
well: a new analysis usually gives it the same result, and ends the notice."""

FIRST_CONTACT_GAP_MODULUS_VERSION: Final = "19"
"""The first modulus method that counts narrow gaps between the bodies of a STEP import as contact
(issue #2673)."""

OLDER_CLOSED_GAPS_QUANTITY: Final = "modulus_closed_gaps_of_older_method"
"""Quantity of the warning that takes the place of one of an older modulus method about closed gaps
(:func:`with_closed_gaps_of_today`). It has no value."""

_OLDER_CLOSED_GAPS_MESSAGE: Final = (
    "an older modulus method warned of cooling area in closed gaps between bodies of this model; "
    "gaps no wider than the error of its facets count as contact now, and a new analysis tells "
    "whether wider ones are left: if the bodies touch there, the modulus is too small"
)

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
"""The end of the stored warning about surface without a voxel nearby (from grid version 17 on)."""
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


_SIZE_MARGIN_VOXELS: Final = 1.0
"""How many voxels a model may miss the possible sizes of a grid by (:func:`_fits_axis`). It leaves
room for another triangulation of the same model; a wrong length unit is far outside."""


@dataclass(frozen=True)
class OtherSize:
    """The two sizes along x, y and z, for an analysis calculated in another size."""

    grid_m: tuple[float, float, float]
    """Size of the voxel grid of the analysis, without the empty layers around the solid."""
    model_m: tuple[float, float, float]
    """Size of the model as it is read today."""


def _fits_axis(cells: int, spacing_m: float, extent_m: float) -> bool:
    """Whether a model of the size ``extent_m`` gets ``cells`` voxels on one axis.

    The first and the last voxel of the solid can each reach up to one voxel beyond the model
    (:func:`~mrfoundry.mesh.layout_voxel_grid`).
    """
    return (
        (cells - 2.0 - _SIZE_MARGIN_VOXELS) * spacing_m
        <= extent_m
        <= (cells + _SIZE_MARGIN_VOXELS) * spacing_m
    )


def _inner_cells(record: AnalysisRecord) -> tuple[int, int, int] | None:
    """The voxels of the stored grid without its empty layers, or ``None`` when not stored."""
    shape, padding = record.grid.get("shape"), record.grid.get("padding_voxels")
    if not isinstance(shape, list) or len(shape) != 3 or type(padding) is not int:
        return None
    cells = [n - 2 * padding for n in shape if type(n) is int]
    if len(cells) != 3 or min(cells) < 1:
        return None
    return cells[0], cells[1], cells[2]


def grid_of_another_size(
    record: AnalysisRecord, extent_m: tuple[float, float, float]
) -> OtherSize | None:
    """Both sizes when the grid of ``record`` does not fit a model of ``extent_m``, else ``None``.

    Call it with the size of the analyzed model file as it is read today. An early version read
    some STEP files in millimeters 1000 times too small (issue #2907), and unit and scale match
    today.
    """
    cells = _inner_cells(record)
    if cells is None:
        return None
    sides = tuple(zip(cells, record.spacing_m, extent_m, strict=True))
    if all(_fits_axis(*side) for side in sides):
        return None
    grid_x, grid_y, grid_z = (count * spacing for count, spacing, _ in sides)
    return OtherSize((grid_x, grid_y, grid_z), extent_m)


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


def with_closed_gaps_of_today(
    stored: Iterable[AnalysisWarning],
    record: AnalysisRecord | None,
    found: Iterable[AnalysisWarning],
) -> tuple[AnalysisWarning, ...]:
    """``stored`` without the values of an older warning about gaps that count as contact today.

    ``stored`` are the warnings of ``record`` and ``found`` those of the zones that the hot spot
    step finds on its field. A modulus method before :data:`FIRST_CONTACT_GAP_MODULUS_VERSION`
    counted every gap as cooling surface, and its warning says that this modulus holds if the gaps
    are real. The zones have the modulus of today. Where one of them warns that gaps count as
    contact, the two warnings would contradict each other. The old one can also be about wider
    gaps, which still count and of which no zone warns, so a warning without its values takes its
    place. Elsewhere it stays as it is.
    """
    warnings = tuple(stored)
    modulus = None if record is None else record.modulus
    if modulus is None or not modulus.is_older_than(FIRST_CONTACT_GAP_MODULUS_VERSION):
        return warnings
    if not any(w.quantity == MODULUS_CONTACT_GAPS_QUANTITY for w in found):
        return warnings
    return tuple(
        AnalysisWarning(
            code=w.code, quantity=OLDER_CLOSED_GAPS_QUANTITY, message=_OLDER_CLOSED_GAPS_MESSAGE
        )
        if w.quantity == MODULUS_CLOSED_GAPS_QUANTITY
        else w
        for w in warnings
    )


def _is_about_orientation(warning: AnalysisWarning) -> bool:
    if warning.quantity == IMPORT_QUANTITY:
        return warning.code == ImportWarningCode.INCONSISTENT_WINDING.value
    if warning.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY:
        return warning.value is None  # with a value, the overlap of bodies is the cause
    return warning.quantity in _ORIENTATION_QUANTITIES
