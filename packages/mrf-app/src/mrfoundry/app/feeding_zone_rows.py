"""Rows of the feeding-zone table as display texts (ADR 0011, proposed).

:func:`zone_rows` turns the :class:`~mrfoundry.workflow.FeedingZone` entries of a
:class:`~mrfoundry.workflow.FeedingZoneAnalysis` into rows of text, and :func:`neck_rows`
does the same for its necks (:class:`~mrfoundry.analysis.hot_spots.ZoneConnection`).
:func:`neck_comparison_rows` has the necks of a convergence check on both grids. The
module has no Qt, no ``tr()`` and no state: the column headers and every sentence around
the numbers are translated by the panel that shows the table. :func:`without_old_volume_check` and
:func:`without_repeated_wall` pick the stored warnings that the panel and the ``mrf hot-spots``
command list with a result, :func:`convergence_warnings` those of a convergence check.

Units (rule 1): the result is in SI; the lengths (position, inscribed radius, prominence,
modulus, neck radius) are shown in millimeters, the volume in cubic centimeters and the
areas in square centimeters, the units of :mod:`mrfoundry.app.modulus_text`. The conversions
happen here and in :mod:`mrfoundry.app.position_text`. The coordinates of a position are rounded
to at most half the voxel spacing of their axis
(:func:`~mrfoundry.app.position_text.format_position_mm`, as the layer position of the
distance-field panel): four significant digits where that is fine enough, more digits far from
the origin. The other numbers have four significant digits, as the modulus has there, and are
plain decimals without an exponent for a magnitude in the shown unit from
:data:`~mrfoundry.core.units.PLAIN_DECIMAL_MIN` (1e-15) up to below
:data:`~mrfoundry.core.units.PLAIN_DECIMAL_MAX` (1e15), and for zero; outside that range
:func:`mrfoundry.core.units.format_significant` keeps the exponent (``2e+15``) rather than
write hundreds of zeros. The decimal separator is a parameter
(:func:`mrfoundry.app.number_text.localize_number`).

A value that does not exist is shown as :data:`MISSING` (an em dash), never as ``nan``,
``inf`` or ``None``: the prominence of the highest hot spot of a connected body, the modulus
and the shape factor ``k`` of a zone without a modulus (a warning of the zone says why), and
a value that is not finite, in SI or after the conversion to the shown unit (a length of
``1e306`` meters is not a finite number of millimeters).

The modulus ``M`` is a column of its own because ordering the zones by inscribed radius is
not ordering them by modulus (ADR 0011). ``k = r / M`` is a number for comparison only, not
a classification of the zone (:mod:`mrfoundry.workflow.hot_spots`, "Shape-factor
descriptor").
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
    UNDECIDED_VOLUME_FRACTION,
    ZoneConnection,
    zone_list_text,
)
from mrfoundry.analysis.modulus import (
    MODULUS_CONTACT_GAPS_QUANTITY,
    MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_SAMPLED_QUANTITY,
)
from mrfoundry.analysis.zone_block import ZONE_BLOCK_MODULUS_QUANTITY
from mrfoundry.app.modulus_text import outdated_modulus_version
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.position_text import format_position_mm
from mrfoundry.app.wall_text import voxel_count_below
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    display_zero,
    format_significant,
    m2_to_cm2,
    m3_to_cm3,
    m_to_mm,
)
from mrfoundry.mesh.narrow_places import (
    NARROW_PLACE_QUANTITY,
    PLACE_RESOLVED,
    narrow_place_warning_on,
)
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY, read_near_bodies_message
from mrfoundry.mesh.resolution import (
    HIDDEN_SECTION_QUANTITY,
    SECTION_RESOLVED,
    VOXELS_ACROSS_WALL_QUANTITY,
    hidden_section_warning_on,
)
from mrfoundry.project import AnalysisWarning, ModulusRecord
from mrfoundry.workflow import FeedingZone

if TYPE_CHECKING:
    from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence, NeckComparison
    from mrfoundry.core.validity import RuleWarning

__all__ = [
    "MISSING",
    "MISSING_ASCII",
    "POSITION_SEPARATOR",
    "NeckComparisonRow",
    "NeckRow",
    "ZoneRow",
    "convergence_warnings",
    "grids_joining_bodies",
    "length_mm_text",
    "neck_comparison_rows",
    "neck_rows",
    "position_mm_texts",
    "warning_count_at_h",
    "without_old_volume_check",
    "without_repeated_wall",
    "zone_row",
    "zone_rows",
]

MISSING: Final = "—"
"""Shown for a value that does not exist (an em dash)."""

MISSING_ASCII: Final = "-"
"""Shown instead of :data:`MISSING` where the output must stay ASCII (the ``mrf`` command: the
console code pages of Windows, cp1252 and cp852, have no common em dash). Pass it as the
``missing`` argument."""

POSITION_SEPARATOR: Final = "; "
"""Joins the three coordinates of a position in one cell; a comma would clash with the
decimal comma of some UI languages."""

_SIGNIFICANT_DIGITS: Final = 4
"""Significant digits of every number except the coordinates of a position, as in
:mod:`mrfoundry.app.modulus_text`."""


@dataclass(frozen=True)
class ZoneRow:
    """One feeding zone as display texts, without units (the column headers carry them).

    Attributes:
        zone: Label of the zone, ``"1"``, ``"2"``, ...
        position_mm: ``x``, ``y`` and ``z`` of the hot spot in millimeters, each fine enough
            for the voxel spacing of its axis (:func:`position_mm_texts`).
        inscribed_radius_mm: Radius ``r`` of the largest inscribed sphere in millimeters.
        prominence_mm: Prominence of the hot spot in millimeters, :data:`MISSING` for the
            highest hot spot of a connected body.
        volume_cm3: Voxel volume ``V`` of the zone in cubic centimeters.
        modulus_mm: Modulus ``M = V/A`` in millimeters, :data:`MISSING` when undefined.
        cooling_area_cm2: Casting surface ``A`` attributed to the zone in square
            centimeters.
        contact_area_cm2: Area of the sections shared with neighboring zones in square
            centimeters (not cooling surface).
        shape_factor: ``k = r / M`` without a unit, :data:`MISSING` without a modulus. A
            number for comparison, not a classification.
        warning_count: Number of warnings of the zone.
        thick_part_modulus_mm: Modulus of the thick part of the zone when the zone warns about
            it, else ``None``; also ``None`` when ``riser_modulus_mm`` is larger. Not a cell of the
            table.
        riser_modulus_mm: Modulus to size a riser from when the zone warns about walls that the
            voxel grid does not resolve, else ``None``; also ``None`` when that of the thick part
            is as large or larger. Not a cell of the table.
        riser_modulus_unknown: The zone warns that this grid gives no modulus for its riser. Not a
            cell of the table.
        modulus_with_gaps_mm: Modulus with the surface in gaps between bodies that counts as
            contact, when the zone warns about it, else ``None``. Not a cell of the table.
        undecided_percent: Share of the volume that could as well belong to other zones when the
            zone warns about it, else ``None``. Not a cell of the table.
        undecided_with: Those other zones, else empty. Not a cell of the table.
    """

    zone: str
    position_mm: tuple[str, str, str]
    inscribed_radius_mm: str
    prominence_mm: str
    volume_cm3: str
    modulus_mm: str
    cooling_area_cm2: str
    contact_area_cm2: str
    shape_factor: str
    warning_count: str
    thick_part_modulus_mm: str | None = None
    riser_modulus_mm: str | None = None
    riser_modulus_unknown: bool = False
    modulus_with_gaps_mm: str | None = None
    undecided_percent: str | None = None
    undecided_with: str = ""

    def cells(self) -> tuple[str, ...]:
        """The cells in column order: zone, position (one cell), r, prominence, V, M,
        cooling area, contact area, k, warnings."""
        return (
            self.zone,
            POSITION_SEPARATOR.join(self.position_mm),
            self.inscribed_radius_mm,
            self.prominence_mm,
            self.volume_cm3,
            self.modulus_mm,
            self.cooling_area_cm2,
            self.contact_area_cm2,
            self.shape_factor,
            self.warning_count,
        )


@dataclass(frozen=True)
class NeckRow:
    """One neck between two touching zones as display texts.

    Attributes:
        zone_a: Label of the zone with the smaller label.
        zone_b: Label of the zone with the larger label.
        neck_radius_mm: Highest pass between the zones in millimeters
            (:attr:`~mrfoundry.analysis.hot_spots.ZoneConnection.neck_radius_m`).
    """

    zone_a: str
    zone_b: str
    neck_radius_mm: str

    def cells(self) -> tuple[str, ...]:
        """The cells in column order: zone A, zone B, neck radius."""
        return (self.zone_a, self.zone_b, self.neck_radius_mm)


@dataclass(frozen=True)
class NeckComparisonRow:
    """One pair of zones of the convergence check with its neck on both grids, as display texts.

    The numbers are those of the ``neck match:`` line of ``mrf hot-spots``.

    Attributes:
        coarse_zones: Labels of the two zones at h, ``"1-2"``.
        fine_zones: Labels of the zones matched to them at h/2, in the same order.
        coarse_radius_mm: Neck radius at h in millimeters, :data:`MISSING` when the zones do not
            touch there.
        fine_radius_mm: The same at h/2.
        change_mm: Change of the widest way between the zones from h to h/2 in millimeters. This
            is the change of the neck radius unless ``way_mm`` is given.
        limit_mm: The largest change that the two grids explain, :data:`MISSING` when it is not
            known and for a pair that only one grid joins, which differs whatever the change.
        way_mm: Radius of the widest way between the zones at h and at h/2 when it is not that of
            the neck on both grids, else ``None``. Not a cell of the table.
    """

    coarse_zones: str
    fine_zones: str
    coarse_radius_mm: str
    fine_radius_mm: str
    change_mm: str
    limit_mm: str
    way_mm: tuple[str, str] | None = None

    def cells(self) -> tuple[str, ...]:
        """The cells in column order: zones at h and h/2, radius at h and h/2, change, limit."""
        return (
            self.coarse_zones,
            self.fine_zones,
            self.coarse_radius_mm,
            self.fine_radius_mm,
            self.change_mm,
            self.limit_mm,
        )


def _number(
    value: float | None,
    convert: Callable[[float], float],
    decimal_point: str,
    missing: str,
    zero_below: float = 0.0,
) -> str:
    """``value`` converted for display, or ``missing`` for ``None`` and for a value that is
    not finite before or after the conversion.

    ``zero_below`` is in the unit of ``value`` (SI): a smaller magnitude is shown as 0.
    """
    if value is None or not math.isfinite(value):
        return missing
    shown = convert(display_zero(value, zero_below))
    if not math.isfinite(shown):
        return missing
    return localize_number(format_significant(shown, _SIGNIFICANT_DIGITS), decimal_point)


def _plain(value: float) -> float:
    return value


def length_mm_text(
    length_m: float | None, decimal_point: str = C_DECIMAL_POINT, missing: str = MISSING
) -> str:
    """One length in meters as millimeters, with the digits of the table (no unit text).

    For the single lengths around the table, such as the minimum prominence of the analysis.
    A length below one picometer is shown as 0 (a float residue, not a length).
    """
    return _number(length_m, m_to_mm, decimal_point, missing, LENGTH_ZERO_BELOW_M)


def position_mm_texts(
    position_m: tuple[float, float, float],
    spacing_m: tuple[float, float, float],
    decimal_point: str = C_DECIMAL_POINT,
    missing: str = MISSING,
) -> tuple[str, str, str]:
    """``x``, ``y`` and ``z`` of a hot spot in millimeters (no unit text).

    ``spacing_m`` is the voxel spacing along the three axes of the grid the hot spot was found
    on: each coordinate is rounded to at most half of it
    (:func:`~mrfoundry.app.position_text.format_position_mm`). A coordinate that is not finite,
    in meters or in millimeters, is shown as ``missing``.
    """

    def text(axis: int) -> str:
        if not math.isfinite(m_to_mm(position_m[axis])):
            return missing
        return format_position_mm(position_m[axis], spacing_m[axis], decimal_point=decimal_point)

    return text(0), text(1), text(2)


def undecided_percent_text(share: float, decimal_point: str = C_DECIMAL_POINT) -> str:
    """The undecided ``share`` of a zone that warns about it, in percent: never the limit itself."""
    text, _limit = outside_limit_texts(
        share * 100.0, UNDECIDED_VOLUME_FRACTION * 100.0, side="above", value_spec=".0f"
    )
    return localize_number(text, decimal_point)


def _not_above(value: float, other: float) -> bool:
    return value <= other or math.isclose(value, other)


def zone_row(
    zone: FeedingZone,
    spacing_m: tuple[float, float, float],
    decimal_point: str = C_DECIMAL_POINT,
    missing: str = MISSING,
) -> ZoneRow:
    """The display texts of one feeding zone; ``missing`` stands for a value that does not
    exist.

    ``spacing_m`` is the voxel spacing of the grid of the analysis (:func:`position_mm_texts`).
    """
    warned = {warning.quantity: warning.value for warning in zone.warnings}
    thick_part_m = warned.get(ZONE_BLOCK_MODULUS_QUANTITY)
    riser_m = warned.get(MODULUS_UNRESOLVED_WALLS_QUANTITY)
    if thick_part_m is not None and riser_m is not None:
        # One value for a riser: the larger one.
        if _not_above(riser_m, thick_part_m):
            riser_m = None
        else:
            thick_part_m = None
    with_gaps_m = warned.get(MODULUS_CONTACT_GAPS_QUANTITY)
    undecided = warned.get(HOT_SPOT_UNDECIDED_VOLUME_QUANTITY)
    return ZoneRow(
        zone=str(zone.zone),
        position_mm=position_mm_texts(zone.position_m, spacing_m, decimal_point, missing),
        inscribed_radius_mm=length_mm_text(zone.inscribed_radius_m, decimal_point, missing),
        prominence_mm=length_mm_text(zone.prominence_m, decimal_point, missing),
        volume_cm3=_number(zone.volume_m3, m3_to_cm3, decimal_point, missing),
        modulus_mm=length_mm_text(zone.modulus_m, decimal_point, missing),
        cooling_area_cm2=_number(zone.cooling_area_m2, m2_to_cm2, decimal_point, missing),
        contact_area_cm2=_number(zone.contact_area_m2, m2_to_cm2, decimal_point, missing),
        shape_factor=_number(zone.shape_factor, _plain, decimal_point, missing),
        warning_count=str(len(zone.warnings)),
        thick_part_modulus_mm=None
        if thick_part_m is None
        else length_mm_text(thick_part_m, decimal_point, missing),
        riser_modulus_mm=None
        if riser_m is None
        else length_mm_text(riser_m, decimal_point, missing),
        riser_modulus_unknown=MODULUS_FOR_RISER_UNKNOWN_QUANTITY in warned,
        modulus_with_gaps_mm=None
        if with_gaps_m is None
        else length_mm_text(with_gaps_m, decimal_point, missing),
        undecided_percent=None
        if undecided is None
        else undecided_percent_text(undecided, decimal_point),
        undecided_with=zone_list_text(zone.undecided_with),
    )


def zone_rows(
    zones: Iterable[FeedingZone],
    spacing_m: tuple[float, float, float],
    decimal_point: str = C_DECIMAL_POINT,
    missing: str = MISSING,
) -> tuple[ZoneRow, ...]:
    """One row per zone, in the order given (the order of the zone labels).

    ``spacing_m`` is the voxel spacing of the grid of the analysis (:func:`position_mm_texts`).
    """
    return tuple(zone_row(zone, spacing_m, decimal_point, missing) for zone in zones)


def neck_rows(
    necks: Iterable[ZoneConnection], decimal_point: str = C_DECIMAL_POINT, missing: str = MISSING
) -> tuple[NeckRow, ...]:
    """One row per neck, in the order given (sorted by the zone labels)."""
    return tuple(
        NeckRow(
            zone_a=str(neck.zone_a),
            zone_b=str(neck.zone_b),
            neck_radius_mm=length_mm_text(neck.neck_radius_m, decimal_point, missing),
        )
        for neck in necks
    )


def neck_comparison_rows(
    necks: Iterable[NeckComparison], decimal_point: str = C_DECIMAL_POINT, missing: str = MISSING
) -> tuple[NeckComparisonRow, ...]:
    """One row per compared neck, in the order given (that of the check)."""

    def text(length_m: float | None) -> str:
        return length_mm_text(length_m, decimal_point, missing)

    def row(neck: NeckComparison) -> NeckComparisonRow:
        ways_m = (neck.coarse_way_m, neck.fine_way_m)
        # A grid that does not join the zones has neither a neck nor a way between them.
        through_others = ways_m != (neck.coarse_radius_m or 0.0, neck.fine_radius_m or 0.0)
        return NeckComparisonRow(
            coarse_zones="{}-{}".format(*neck.coarse_zones),
            fine_zones="{}-{}".format(*neck.fine_zones),
            coarse_radius_mm=text(neck.coarse_radius_m),
            fine_radius_mm=text(neck.fine_radius_m),
            change_mm=text(neck.way_change_m),
            limit_mm=text(neck.limit_m if min(ways_m) > 0.0 else None),
            way_mm=(text(ways_m[0]), text(ways_m[1])) if through_others else None,
        )

    return tuple(row(neck) for neck in necks)


def _wall_count_key(warning: AnalysisWarning) -> tuple[str | None, float | None]:
    """The count of a thinnest-wall warning as it is shown, and the count it requires."""
    if warning.value is None:
        return None, warning.valid_min
    return voxel_count_below(warning.value, warning.valid_min), warning.valid_min


def without_old_volume_check(
    stored: Iterable[AnalysisWarning], modulus: ModulusRecord | None
) -> list[AnalysisWarning]:
    """``stored`` without what an older modulus method says about its volume.

    ``stored`` and ``modulus`` belong to one stored analysis. The warnings give the error of that
    modulus, or say that its volume is counted in whole voxels. It is not among the results of the
    hot spot step, which takes the volume of its own moduli with the current method and warns
    itself, so the old warnings would give errors that these moduli do not have.
    """
    if outdated_modulus_version(modulus) is None:
        return list(stored)
    old = {
        MODULUS_VOLUME_DEVIATION_QUANTITY,
        MODULUS_VOLUME_SAMPLED_QUANTITY,
        *MODULUS_VOLUME_COUNTED_QUANTITIES.values(),
    }
    return [w for w in stored if w.quantity not in old]


def without_repeated_wall(
    stored: Iterable[AnalysisWarning], hot_spots: Iterable[AnalysisWarning]
) -> list[AnalysisWarning]:
    """``stored`` without a thinnest-wall warning that ``hot_spots`` gives again.

    ``stored`` are the warnings of the analysis, ``hot_spots`` those of the hot spot step on its
    field. Both steps check the voxels across the thinnest wall and word it differently. Two
    warnings whose counts read the same (:func:`~mrfoundry.app.wall_text.voxel_count_below`) are
    about the same wall, and the one of the hot spot step stays: its advice (a finer voxel spacing)
    fits this step, which takes no wall thickness. The texts are compared, not the numbers: the
    count of a given wall and that of the estimate on the grid differ by rounding (2.0 and
    2.0000000949949026, issue #2317). A stored warning that requires another count is kept.
    """
    walls = {
        _wall_count_key(warning)
        for warning in hot_spots
        if warning.quantity == VOXELS_ACROSS_WALL_QUANTITY
    }
    return [
        warning
        for warning in stored
        if warning.quantity != VOXELS_ACROSS_WALL_QUANTITY or _wall_count_key(warning) not in walls
    ]


def grids_joining_bodies(result: HotSpotConvergence) -> tuple[str, ...]:
    """The grids of the check (``h``, ``h/2``) that join separate bodies of the model.

    Their hot spots are those of the joined shape, and a finer grid can join bodies that a coarser
    one keeps apart (issue #2950). The warning about near bodies of each grid says which it joins.
    """
    return tuple(
        grid
        for grid, warnings in zip(("h", "h/2"), result.grid_warnings, strict=True)
        if any(
            warning.quantity == NEAR_BODIES_QUANTITY
            and (read := read_near_bodies_message(warning.message)) is not None
            and read.joined > 0
            for warning in warnings
        )
    )


_RESOLVED_ENDINGS: Final = {
    HIDDEN_SECTION_QUANTITY: SECTION_RESOLVED,
    NARROW_PLACE_QUANTITY: PLACE_RESOLVED,
}
"""The warnings that the thinnest-wall estimate is too large, and how each ends when the grid has
enough voxels there. Then only the estimate is concerned and nothing has to be done."""


def _asks_for_nothing(warning: RuleWarning) -> bool:
    ending = _RESOLVED_ENDINGS.get(warning.quantity)
    return ending is not None and warning.message.endswith(ending)


def _resolved_on(warning: RuleWarning, spacing_m: float) -> bool:
    """Whether a grid with this voxel edge has enough voxels at the section or place too."""
    on_grid = (
        hidden_section_warning_on
        if warning.quantity == HIDDEN_SECTION_QUANTITY
        else narrow_place_warning_on
    )
    return _asks_for_nothing(on_grid(warning, spacing_m))


def convergence_warnings(result: HotSpotConvergence) -> tuple[RuleWarning, ...]:
    """The warnings of the check to list: ``result.warnings`` without the repeated ones at h/2.

    A warning that only the thinnest-wall estimate is concerned is left out for h/2 when the grid
    at h has one of the same quantity that says so too, and enough voxels at the place named for
    h/2 (issue #3248). One grid can name two narrow places, and h can resolve only one of them.
    """
    coarse, fine = result.grid_warnings
    named_at_h = {warning.quantity for warning in coarse if _asks_for_nothing(warning)}
    spacing_m = result.study.coarse.field.grid.max_spacing_m
    repeated = {
        id(warning)
        for warning in fine
        if warning.quantity in named_at_h
        and _asks_for_nothing(warning)
        and _resolved_on(warning, spacing_m)
    }
    return tuple(warning for warning in result.warnings if id(warning) not in repeated)


def warning_count_at_h(result: HotSpotConvergence) -> int:
    """How many warnings of the grid at h to name next to an agreement of the two grids.

    One that only the thinnest-wall estimate is concerned is no doubt about that grid, so it does
    not count (issue #3248).
    """
    return sum(not _asks_for_nothing(warning) for warning in result.grid_warnings[0])
