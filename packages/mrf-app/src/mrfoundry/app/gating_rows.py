"""Rows of a gating calculation as display texts (ADR 0016).

:func:`gating_rows` turns a :class:`~mrfoundry.workflow.GatingCalculation` into rows that a
command and a panel can both show. The module has no Qt, no ``tr()`` and no state, and it
calculates nothing: every number is a field of the calculation. A row names its quantity
(:class:`GatingQuantity`); the label next to the number, the sentence for
:class:`MissingSizing` and the warnings of the calculation belong to the caller.

Units (rule 1): the calculation is in SI. Lengths are shown in millimeters, areas in square
centimeters, volume flows in cubic centimeters per second, and the yield and the share of the
casting that fills in percent; masses (kg), times (s) and velocities (m/s) keep their unit. The
conversions happen only here. Every :class:`GatingCell` keeps the SI value and its unit next to
the text, so that a JSON output does not parse text. The unit names are ASCII (``cm2``), as the
``mrf`` command prints them.

Numbers have four significant digits, as in :mod:`mrfoundry.app.feeding_zone_rows`, and the
decimal separator is a parameter. A velocity next to its limit, and a share that fills next to
100 %, get more digits where four would write the two as the same number. A level is a position
in model coordinates, so it gets as many digits as it needs to be as fine as the casting height,
however far the casting is from the origin.

When the pour time chart does not cover the mass, the calculation has no ``sizing``. Then
:attr:`GatingRows.missing_sizing` gives the reason, the rows that need a pour time are left
out, and the ingate rows keep their level and show the missing text for the rest.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from itertools import combinations
from typing import Final

from mrfoundry.app.feeding_zone_rows import MISSING
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    display_zero,
    format_significant,
    m2_to_cm2,
    m3_to_cm3,
    m_to_mm,
)
from mrfoundry.workflow import GatingCalculation, GatingSizing, PourTimeMethod

__all__ = [
    "GatingCell",
    "GatingQuantity",
    "GatingRow",
    "GatingRowGroup",
    "GatingRows",
    "IngateRow",
    "MissingSizing",
    "gating_rows",
]

_SIGNIFICANT_DIGITS: Final = 4
"""Significant digits of a number, as in :mod:`mrfoundry.app.feeding_zone_rows`, except where
:meth:`_Cells.levels` and :meth:`_Cells.pair` need more."""

_EXACT_DIGITS: Final = 17
"""Significant digits that tell any two different floats apart."""

_STEP_RTOL: Final = 1e-6
"""Relative tolerance of a difference of one step of the casting height, for the float residue
of two levels far from the origin."""


class GatingRowGroup(StrEnum):
    """The table section a row belongs to, in display order."""

    HEIGHTS = "heights"
    EFFECTIVE_HEAD = "effective_head"
    MASSES = "masses"
    POUR = "pour"
    CHOKE = "choke"
    AREAS = "areas"
    FILTERS = "filters"


class GatingQuantity(StrEnum):
    """What a row shows. The value names the quantity with the suffix of its SI unit."""

    CASTING_HEIGHT = "casting_height_m"
    CASTING_HEIGHT_ABOVE_GATE = "casting_height_above_gate_m"
    """Limited to the range from 0 to the casting height, so with a gate level outside the
    casting it is not the distance from the gate level to the top."""
    BOTTOM_LEVEL = "bottom_level_m"
    TOP_LEVEL = "top_level_m"
    GATE_LEVEL = "gate_level_m"
    METAL_LEVEL = "metal_level_m"
    HEAD = "head_m"

    EFFECTIVE_HEAD = "effective_head_m"
    """The effective head from the real shape, which sets the choke."""
    LITERATURE_EFFECTIVE_HEAD = "literature_effective_head_m"
    FILLED_VOLUME_FRACTION = "filled_volume_fraction"
    LEVEL_REACHED_ABOVE_GATE = "level_reached_above_gate_m"
    PEAK_TO_MEAN_FLOW_RATIO = "peak_to_mean_flow_ratio"

    CASTING_MASS = "casting_mass_kg"
    RISER_MASS = "riser_mass_kg"
    """The mass of one riser; :attr:`GatingRow.number` tells which."""
    GATING_MASS = "gating_mass_kg"
    GROSS_POURED_MASS = "gross_poured_mass_kg"
    YIELD_FRACTION = "yield_fraction"

    POUR_TIME = "pour_time_s"
    FLOW = "flow_m3_per_s"

    CHOKE_AREA = "choke_area_m2"
    LITERATURE_CHOKE_AREA = "literature_choke_area_m2"
    CHOKE_TO_LITERATURE_CHOKE_RATIO = "choke_to_literature_choke_ratio"

    SPRUE_BOTTOM_AREA = "sprue_bottom_area_m2"
    RUNNER_AREA = "runner_area_m2"
    INGATE_TOTAL_AREA = "ingate_total_area_m2"
    """The total ingate area of the gating ratio, also when the engineer entered other areas;
    those are in the ingate rows (the calculation has them only with a sizing)."""

    FILTER_AREA_FROM_CAPACITY = "filter_area_from_capacity_m2"
    FILTER_AREA_FROM_CHOKE = "filter_area_from_choke_m2"
    FILTER_AREA_REQUIRED = "filter_area_required_m2"
    """The larger of the two; all three are the face area of one filter."""


class MissingSizing(StrEnum):
    """Why a calculation has no pour time, and so no choke, areas, velocities or filters."""

    MASS_OUTSIDE_POUR_TIME_CHART = "mass_outside_pour_time_chart"
    """The pour time chart does not cover the mass, and a chart is never extrapolated. The
    warning on ``POUR_TIME_CHART_MASS_QUANTITY`` of the calculation has the mass and the range."""


@dataclass(frozen=True)
class GatingCell:
    """One number.

    Attributes:
        value_si: The value of the calculation in ``si_unit``, not rounded; ``None`` when it
            does not exist.
        si_unit: SI unit of ``value_si``, ``"1"`` for a number without a unit.
        text: The number in ``unit`` for display, without the unit; the missing text when there
            is no value, or no finite one in ``unit``.
        unit: Unit of ``text``, ``""`` for a number without a unit.
    """

    value_si: float | None
    si_unit: str
    text: str
    unit: str


@dataclass(frozen=True)
class GatingRow:
    """One quantity of the calculation.

    Attributes:
        group: The table section.
        quantity: What the number is.
        cell: The number.
        comparison: ``True`` for a value of the literature head, shown for comparison only:
            nothing is sized with it.
        number: Number of the riser, from 1; ``None`` for every other quantity.
    """

    group: GatingRowGroup
    quantity: GatingQuantity
    cell: GatingCell
    comparison: bool = False
    number: int | None = None


@dataclass(frozen=True)
class IngateRow:
    """One ingate.

    Attributes:
        number: Number of the ingate, from 1, in input order.
        level_above_gate: Its level relative to the reference gate level.
        area: Its area, as entered or from the gating ratio.
        flow: The mean volume flow through it.
        velocity: The mean velocity in it.
        velocity_limit: The limit the velocity is checked against.
        exceeds_limit: Whether the velocity is above the limit; ``None`` without a velocity.
        left_out: Whether the calculation leaves the ingate out, because it lies at the metal level
            or above it. Only its level has a value then, and the warning on
            ``INGATE_ABOVE_METAL_QUANTITY`` says why.
    """

    number: int
    level_above_gate: GatingCell
    area: GatingCell
    flow: GatingCell
    velocity: GatingCell
    velocity_limit: GatingCell
    exceeds_limit: bool | None
    left_out: bool = False


@dataclass(frozen=True)
class GatingRows:
    """A gating calculation for display.

    Attributes:
        rows: The rows that exist, in display order (the order of :class:`GatingRowGroup`).
        ingates: One row per ingate.
        pour_time_method: The method the pour time came from, or was asked from.
        choke_element: The element that is the choke by the gating ratio, a value of
            ``mrfoundry.rules.gating.GatingElement`` (``"sprue_bottom"``, ``"runner"``,
            ``"ingate"``); ``None`` without a sizing. With entered ingate areas another element
            can be the smallest: the warning of the calculation on
            ``ENTERED_INGATE_AREA_QUANTITY`` says so, and the caller must show it.
        governing_filter_criterion: The criterion that gives the required filter area, a value
            of ``mrfoundry.rules.gating.FilterCriterion`` (``"capacity"``, ``"choke"``);
            ``None`` without filters or without a sizing.
        missing_sizing: Why the rows that need a pour time are missing; ``None`` when they exist.
    """

    rows: tuple[GatingRow, ...]
    ingates: tuple[IngateRow, ...]
    pour_time_method: PourTimeMethod
    choke_element: str | None
    governing_filter_criterion: str | None
    missing_sizing: MissingSizing | None

    def group(self, group: GatingRowGroup) -> tuple[GatingRow, ...]:
        """The rows of one table section; empty when it has none."""
        return tuple(row for row in self.rows if row.group is group)


def _same(value: float) -> float:
    return value


def _percent(fraction: float) -> float:
    return 100.0 * fraction


def _decimal_exponent(value: float, digits: int) -> int:
    """The power of ten of the first digit of ``value`` rounded to ``digits`` significant digits;
    0 for zero and for a value that is not finite."""
    if not math.isfinite(value):
        return 0
    return int(f"{value:.{digits - 1}e}".partition("e")[2])


@dataclass(frozen=True)
class _Unit:
    """An SI unit with the unit it is shown in; a magnitude below ``zero_below`` (SI) is 0."""

    si: str
    shown: str
    convert: Callable[[float], float] = _same
    zero_below: float = 0.0


_LENGTH: Final = _Unit("m", "mm", m_to_mm, LENGTH_ZERO_BELOW_M)
_AREA: Final = _Unit("m2", "cm2", m2_to_cm2)
_FLOW: Final = _Unit("m3/s", "cm3/s", m3_to_cm3)
_VELOCITY: Final = _Unit("m/s", "m/s")
_MASS: Final = _Unit("kg", "kg")
_TIME: Final = _Unit("s", "s")
_RATIO: Final = _Unit("1", "")
_FRACTION: Final = _Unit("1", "%", _percent)


@dataclass(frozen=True)
class _Cells:
    """Makes the cells with one decimal separator and one text for a missing value."""

    decimal_point: str
    missing: str

    def cell(
        self, value: float | None, unit: _Unit, digits: int = _SIGNIFICANT_DIGITS
    ) -> GatingCell:
        text = self.missing
        if value is not None and math.isfinite(value):
            shown = unit.convert(display_zero(value, unit.zero_below))
            if math.isfinite(shown):
                text = localize_number(format_significant(shown, digits), self.decimal_point)
        return GatingCell(value, unit.si, text, unit.shown)

    def levels(self, values: tuple[float, ...], height: float) -> tuple[GatingCell, ...]:
        """Levels in model coordinates, each at least as fine as the usual digits of ``height``.

        Two levels that differ by a step of the last digit of ``height`` or more never read the
        same: where rounding would write them so, all levels get one more digit.
        """
        height_exponent = _decimal_exponent(height, _SIGNIFICANT_DIGITS)
        digits = [
            _SIGNIFICANT_DIGITS + max(0, _decimal_exponent(value, _EXACT_DIGITS) - height_exponent)
            for value in values
        ]
        cells = self._level_cells(values, digits)
        step = 10.0 ** (height_exponent - _SIGNIFICANT_DIGITS + 1) * (1.0 - _STEP_RTOL)
        if any(
            first.text == second.text and abs(value - other) >= step
            for (value, first), (other, second) in combinations(zip(values, cells, strict=True), 2)
        ):
            cells = self._level_cells(values, [count + 1 for count in digits])
        return cells

    def _level_cells(self, values: tuple[float, ...], digits: list[int]) -> tuple[GatingCell, ...]:
        return tuple(
            self.cell(value, _LENGTH, min(count, _EXACT_DIGITS))
            for value, count in zip(values, digits, strict=True)
        )

    def pair(self, value: float, limit: float, unit: _Unit) -> tuple[GatingCell, GatingCell]:
        """``value`` and ``limit``, with more digits where the usual ones would write two
        different numbers as the same one."""
        digits = _SIGNIFICANT_DIGITS
        cells = self.cell(value, unit), self.cell(limit, unit)
        while value != limit and cells[0].text == cells[1].text and digits < _EXACT_DIGITS:
            digits += 1
            cells = self.cell(value, unit, digits), self.cell(limit, unit, digits)
        return cells


def gating_rows(
    calculation: GatingCalculation,
    decimal_point: str = C_DECIMAL_POINT,
    missing: str = MISSING,
) -> GatingRows:
    """The display rows of a gating calculation.

    ``missing`` is the text of a value that does not exist; pass
    :data:`~mrfoundry.app.feeding_zone_rows.MISSING_ASCII` where the output must stay ASCII.
    """
    cells = _Cells(decimal_point, missing)
    sizing = calculation.sizing
    rows = _rows_before_the_pour_time(calculation, cells)
    if sizing is not None:
        rows += _sizing_rows(sizing, cells)
    filters = None if sizing is None else sizing.filters
    return GatingRows(
        rows=tuple(rows),
        ingates=_ingate_rows(calculation, cells),
        pour_time_method=calculation.pour_time_method,
        choke_element=None if sizing is None else sizing.areas.choke.value,
        governing_filter_criterion=None if filters is None else filters.governing.value,
        # The only case without a sizing (GatingCalculation.sizing).
        missing_sizing=MissingSizing.MASS_OUTSIDE_POUR_TIME_CHART if sizing is None else None,
    )


def _rows_before_the_pour_time(calculation: GatingCalculation, cells: _Cells) -> list[GatingRow]:
    group, quantity, cell = GatingRowGroup, GatingQuantity, cells.cell
    heights, fill, masses = calculation.heights, calculation.fill_head, calculation.masses
    filled, _whole = cells.pair(fill.filled_volume_fraction, 1.0, _FRACTION)
    bottom, top, gate, metal = cells.levels(
        (
            heights.bottom_level_m,
            heights.top_level_m,
            heights.reference_level_m,
            calculation.metal_level_m,
        ),
        heights.casting_height_m,
    )
    height_rows = (
        (quantity.CASTING_HEIGHT, cell(heights.casting_height_m, _LENGTH)),
        (quantity.CASTING_HEIGHT_ABOVE_GATE, cell(heights.casting_height_above_gate_m, _LENGTH)),
        (quantity.BOTTOM_LEVEL, bottom),
        (quantity.TOP_LEVEL, top),
        (quantity.GATE_LEVEL, gate),
        (quantity.METAL_LEVEL, metal),
        (quantity.HEAD, cell(calculation.head_m, _LENGTH)),
    )
    return [
        *(GatingRow(group.HEIGHTS, name, shown) for name, shown in height_rows),
        GatingRow(
            group.EFFECTIVE_HEAD, quantity.EFFECTIVE_HEAD, cell(fill.effective_head_m, _LENGTH)
        ),
        GatingRow(
            group.EFFECTIVE_HEAD,
            quantity.LITERATURE_EFFECTIVE_HEAD,
            cell(calculation.literature_effective_head_m, _LENGTH),
            comparison=True,
        ),
        GatingRow(group.EFFECTIVE_HEAD, quantity.FILLED_VOLUME_FRACTION, filled),
        GatingRow(
            group.EFFECTIVE_HEAD,
            quantity.LEVEL_REACHED_ABOVE_GATE,
            cell(fill.level_reached_above_gate_m, _LENGTH),
        ),
        GatingRow(
            group.EFFECTIVE_HEAD,
            quantity.PEAK_TO_MEAN_FLOW_RATIO,
            cell(fill.peak_to_mean_flow_ratio, _RATIO),
        ),
        GatingRow(group.MASSES, quantity.CASTING_MASS, cell(masses.casting_mass_kg, _MASS)),
        *(
            GatingRow(group.MASSES, quantity.RISER_MASS, cell(mass, _MASS), number=number)
            for number, mass in enumerate(masses.riser_masses_kg, start=1)
        ),
        GatingRow(group.MASSES, quantity.GATING_MASS, cell(masses.gating_mass_kg, _MASS)),
        GatingRow(
            group.MASSES, quantity.GROSS_POURED_MASS, cell(masses.gross_poured_mass_kg, _MASS)
        ),
        GatingRow(group.MASSES, quantity.YIELD_FRACTION, cell(masses.yield_fraction, _FRACTION)),
    ]


def _sizing_rows(sizing: GatingSizing, cells: _Cells) -> list[GatingRow]:
    group, quantity, cell = GatingRowGroup, GatingQuantity, cells.cell
    areas, filters = sizing.areas, sizing.filters
    rows = [
        GatingRow(group.POUR, quantity.POUR_TIME, cell(sizing.pour_time_s, _TIME)),
        GatingRow(group.POUR, quantity.FLOW, cell(sizing.flow_m3_per_s, _FLOW)),
        GatingRow(group.CHOKE, quantity.CHOKE_AREA, cell(sizing.choke_area_m2, _AREA)),
        GatingRow(
            group.CHOKE,
            quantity.LITERATURE_CHOKE_AREA,
            cell(sizing.literature_choke_area_m2, _AREA),
            comparison=True,
        ),
        GatingRow(
            group.CHOKE,
            quantity.CHOKE_TO_LITERATURE_CHOKE_RATIO,
            cell(sizing.choke_to_literature_choke_ratio, _RATIO),
            comparison=True,
        ),
        GatingRow(group.AREAS, quantity.SPRUE_BOTTOM_AREA, cell(areas.sprue_bottom_m2, _AREA)),
        GatingRow(group.AREAS, quantity.RUNNER_AREA, cell(areas.runner_m2, _AREA)),
        GatingRow(group.AREAS, quantity.INGATE_TOTAL_AREA, cell(areas.ingate_total_m2, _AREA)),
    ]
    if filters is not None:
        # A criterion without data has no area, so it has no row.
        filter_areas = (
            (quantity.FILTER_AREA_FROM_CAPACITY, filters.from_capacity_m2),
            (quantity.FILTER_AREA_FROM_CHOKE, filters.from_choke_m2),
            (quantity.FILTER_AREA_REQUIRED, filters.required_m2),
        )
        rows += [
            GatingRow(group.FILTERS, name, cell(area, _AREA))
            for name, area in filter_areas
            if area is not None
        ]
    return rows


def _ingate_rows(calculation: GatingCalculation, cells: _Cells) -> tuple[IngateRow, ...]:
    velocities = None if calculation.sizing is None else calculation.sizing.velocities
    rows = []
    for number, (placement, ingate) in enumerate(
        zip(calculation.ingates, calculation.ingate_flows, strict=True), start=1
    ):
        level = cells.cell(placement.level_above_gate_m, _LENGTH)
        if velocities is None or ingate is None:
            rows.append(
                IngateRow(
                    number=number,
                    level_above_gate=level,
                    area=cells.cell(None, _AREA),
                    flow=cells.cell(None, _FLOW),
                    velocity=cells.cell(None, _VELOCITY),
                    velocity_limit=cells.cell(None, _VELOCITY),
                    exceeds_limit=None,
                    left_out=placement.left_out,
                )
            )
            continue
        velocity, limit = cells.pair(
            ingate.velocity_m_per_s, velocities.velocity_limit_m_per_s, _VELOCITY
        )
        rows.append(
            IngateRow(
                number=number,
                level_above_gate=level,
                area=cells.cell(ingate.area_m2, _AREA),
                flow=cells.cell(ingate.flow_m3_per_s, _FLOW),
                velocity=velocity,
                velocity_limit=limit,
                exceeds_limit=ingate.exceeds_limit,
            )
        )
    return tuple(rows)
