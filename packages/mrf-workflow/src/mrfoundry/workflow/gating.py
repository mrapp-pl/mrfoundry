"""Gating calculation from the casting model to the ingate velocities (ADR 0016).

:func:`calculate_gating` calls the geometry steps of ``mrf-analysis`` and the gating rules of
``mrf-rules`` in sequence. It holds no formula of its own; ``G1`` to ``G7`` are the equation
IDs of :mod:`mrfoundry.rules.gating`:

1. the heights of the casting (:func:`~mrfoundry.analysis.gating_inputs.casting_heights`) and
   its fill volume profile (:func:`~mrfoundry.analysis.fill_profile.fill_volume_profile`),
   checked at the metal level;
2. the effective head from the real shape
   (:func:`~mrfoundry.rules.fill_profile.effective_head_from_fill_profile`), and the
   literature head ``G1`` next to it for comparison;
3. the mass balance (:func:`~mrfoundry.analysis.gating_inputs.mass_balance`);
4. the ingate points moved to the surface
   (:func:`~mrfoundry.analysis.gating_inputs.snap_ingates`) and their levels;
5. the pour time (``G2``);
6. the choke (``G3``) from the effective head of the real shape, and the choke that the
   literature head would give;
7. the element areas (``G4``), the flow and the ingate velocities (``G6``) and, when filter
   data are given, the filter areas (``G7``).

Which effective head counts
---------------------------

The effective head from the real shape sets the choke, and everything after it. The literature
head knows only two heights of the casting; its error depends on the shape and can have either
sign. It is in the result for comparison only, and its own warnings say so in their message.
A loss coefficient ``mu`` calibrated with one definition of the effective head belongs to that
definition: the ``mu`` given here must belong to the head from the real shape, the method
``fill_profile`` of :data:`~mrfoundry.core.profile.EffectiveHeadMethod`. The input states its
method (:attr:`LossCoefficientInput.effective_head_method`); another method, or none, gives an
``out_of_range`` warning and changes no number. A caller that resolves ``mu`` from a foundry
profile copies the method the profile states.

Inputs without a default
------------------------

No physical or foundry parameter has a built-in value: ``mu``, ``s``, both densities, ``g``,
the gating ratio, the velocity limit and the filter data are explicit inputs with the keys of
their sources (:class:`SourcedValue`). A parameter with no key is used and gives a
``missing_source`` warning. The number of layers of the profile is a numerical parameter and
has the default of :mod:`mrfoundry.analysis.fill_profile`.

Warnings and errors
-------------------

A warning never stops the calculation. An error is left for input that gives nothing to calculate:
an invalid number, a surface that does not enclose a volume (also when bodies overlap or a body runs
through itself, because the mass is then unknown), a metal level that reaches no part of the
casting, or a gating ratio that contradicts its system type. A mass outside the foundry's pour time
chart gives no pour time, because a chart is never extrapolated: the result then has the warning and
everything that does not need a pour time, and its ``sizing`` is ``None``. The steps that need a
pour time do not run in that case, so their inputs (``mu``, ``g``, the liquid density, the mold
class, the gating ratio, the ingate areas, the flow split, the velocity limit and the filter data)
are not checked either.

What the result is not
----------------------

It is the quasi-steady hydraulic model of the rules, **not validated against measured pours**,
and not a filling simulation:

* ``mu`` and the metal level in the pouring basin are constant during the pour;
* freezing of the metal, gas back pressure in the mold cavity, the inertia of the metal and
  the time to fill the gating system are left out;
* the flow and the ingate velocities are means over the pour. The flow is larger when the metal
  enters the casting, by ``fill_head.peak_to_mean_flow_ratio``, and the velocities are not
  raised by it;
* the risers fill together with the casting, but only their volume is known here, not their
  shape. Their mass is in the poured mass; the volume profile, and so the effective head, covers
  the casting alone. Whether the metal level reaches the riser tops is not checked;
* with a metal level below the top of the casting the effective head is that of the part that
  fills, but the poured mass is still that of the whole casting. At the calculated effective
  head the choke, the flow and the velocities are then larger than those that fill that part in
  the pour time;
* the effective head and the choke use the reference gate level alone, also when the ingates
  lie at another level or at several levels. A warning says so;
* an ingate at the metal level or above it is left out: it gets no flow and no velocity, and the
  flow is divided among the other ingates, by their areas or by the engineer's fractions scaled
  to add up to 1 again. A warning says so. The element areas from the gating ratio, the choke and
  the pour time are not adjusted: the left-out ingate keeps its share of the total ingate area.
  Another warning says when the ingates that remain are together narrower than the calculated
  choke;
* the ingate areas, entered or from the gating ratio, are compared with the surface of the casting
  only as a whole: a warning says when they are together larger than it. An area that is wrong but
  still fits on the casting is not found;
* the layout checks of the rules that need more than these inputs (velocity reducer, filter in
  free fall, one-sided runner) and the sprue taper (``G5``) are not called.

A pure function of its arguments: no I/O, and nothing is stored in the project. All quantities
are SI.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from typing import Any, Final, get_args

import numpy as np
from numpy.typing import ArrayLike

from mrfoundry.analysis.fill_profile import (
    DEFAULT_LAYER_COUNT,
    FillVolumeProfile,
    fill_volume_profile,
)
from mrfoundry.analysis.gating_inputs import (
    CastingHeights,
    MassBalance,
    SnappedIngate,
    casting_heights,
    mass_balance,
    snap_ingates,
)
from mrfoundry.core.limit_text import distinct_texts
from mrfoundry.core.profile import EffectiveHeadMethod
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.units import format_significant, m2_to_cm2
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.rules.fill_profile import FillProfileHead, effective_head_from_fill_profile
from mrfoundry.rules.gating import (
    INGATE_VELOCITY_QUANTITY,
    MAX_COUNT,
    FilterAreas,
    FilterPosition,
    GatingAreas,
    GatingElement,
    GatingRatio,
    IngateFlow,
    IngateVelocities,
    MassBasis,
    MoldClass,
    SystemType,
    check_filter_choke,
    choke_area_m2,
    effective_head_m,
    filter_areas,
    gating_areas,
    ingate_velocities,
    pour_flow_m3_per_s,
    pour_time_chart_s,
    pour_time_manual_s,
    pour_time_sqrt_mass_s,
)
from mrfoundry.rules.sources import (
    SourceKeys,
    check_finite,
    check_source_keys,
    missing_source_warning,
    without_placeholder_keys,
)

__all__ = [
    "DENSITY_LIQUID_QUANTITY",
    "DENSITY_SOLID_QUANTITY",
    "ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY",
    "ENTERED_INGATE_AREA_QUANTITY",
    "INGATE_ABOVE_METAL_QUANTITY",
    "INGATE_LEVEL_QUANTITY",
    "LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY",
    "OPEN_INGATE_AREA_QUANTITY",
    "POURED_MASS_QUANTITY",
    "RATIO_INGATE_AREA_ABOVE_SURFACE_QUANTITY",
    "RISER_VOLUME_QUANTITY",
    "ChartPourTime",
    "FilterInput",
    "GatingCalculation",
    "GatingInputs",
    "GatingRatioInput",
    "GatingSizing",
    "IngateInput",
    "IngatePlacement",
    "LossCoefficientInput",
    "ManualPourTime",
    "PourTimeInput",
    "PourTimeMethod",
    "SourcedValue",
    "SqrtMassPourTime",
    "VelocityLimitInput",
    "calculate_gating",
]

DENSITY_LIQUID_QUANTITY: Final = "density_liquid_kg_per_m3"
"""Quantity of the ``missing_source`` warning about the liquid density."""

DENSITY_SOLID_QUANTITY: Final = "density_solid_kg_per_m3"
"""Quantity of the ``missing_source`` warning about the solid density."""

RISER_VOLUME_QUANTITY: Final = "riser_volumes_m3"
"""Quantity of the warning that the volume profile covers the casting without its risers."""

POURED_MASS_QUANTITY: Final = "gross_poured_mass_kg"
"""Quantity of the warning that the poured mass is that of the whole casting although only a
part of it fills."""

INGATE_LEVEL_QUANTITY: Final = "ingate_level_above_gate_m"
"""Quantity of the warning that not every ingate lies at the reference gate level."""

INGATE_ABOVE_METAL_QUANTITY: Final = "ingate_level_above_metal_m"
"""Quantity of the warning that an ingate lies at the metal level or above it."""

ENTERED_INGATE_AREA_QUANTITY: Final = "entered_ingate_area_m2"
"""Quantity of the warning that the entered ingate areas change the choke."""

ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY: Final = "entered_ingate_area_on_casting_m2"
"""Quantity of the warning that the entered areas of all ingates are together larger than the
surface of the casting."""

RATIO_INGATE_AREA_ABOVE_SURFACE_QUANTITY: Final = "ratio_ingate_area_on_casting_m2"
"""Quantity of the warning that the total ingate area from the gating ratio is larger than the
surface of the casting."""

OPEN_INGATE_AREA_QUANTITY: Final = "open_ingate_area_m2"
"""Quantity of the warning that the ingates that are not left out, with their areas from the gating
ratio, are together narrower than the calculated choke."""

LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY: Final = "loss_coefficient_effective_head_method"
"""Quantity of the warning that ``mu`` was not calibrated with the effective head that sizes the
choke, or does not say so."""

_SIZING_HEAD_METHOD: Final[EffectiveHeadMethod] = "fill_profile"
"""The method of the effective head that sizes the choke: the head from the real shape."""

_HEAD_METHOD_WORDS: Final[Mapping[EffectiveHeadMethod, str]] = {
    "fill_profile": "from the real shape",
    "two_heights": "from two heights",
    "other": "by another method",
}
"""How an effective head was obtained, in the words of ``mrfoundry.report.gating_words``, which this
package cannot import. A test of ``mrf-report`` compares the two."""

_LEVEL_FRACTION: Final = 1e-6
"""Largest difference between two levels, as a fraction of the largest coordinate of the casting,
that is taken as rounding (the coordinates of an STL file are single precision, so their rounding
grows with the distance from the origin). A numerical tolerance, not a physical value."""

_AREA_RTOL: Final = 1e-9
"""Relative difference between two areas that is taken as rounding. A numerical tolerance, not a
physical value."""

_TEXT_DIGITS: Final = 6
"""Significant digits of a number in a message, unless two areas would then read the same or a
share below 1 would read as 1."""


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourcedValue:
    """A literature or foundry parameter with the keys of its sources.

    Attributes:
        value: The value, in the SI unit that the name of the input states.
        source_keys: BibTeX or foundry profile keys; ``()`` when the value has no source, which
            gives a ``missing_source`` warning. There is no default, so a missing source is
            always stated.
    """

    value: float
    source_keys: SourceKeys


@dataclass(frozen=True, kw_only=True)
class LossCoefficientInput:
    """The loss coefficient ``mu`` with the method of the effective heads it belongs to.

    Attributes:
        value: ``mu``, dimensionless, in ``(0, 1]``.
        source_keys: As in :class:`SourcedValue`.
        valid_range: The validity range stated with ``mu`` (unit ``"1"``), if any.
        effective_head_method: How the effective heads ``mu`` was calibrated with were obtained,
            or ``None`` when that is not known. The choke uses the head from the real shape,
            ``fill_profile``; everything else gives an ``out_of_range`` warning.
    """

    value: float
    source_keys: SourceKeys
    valid_range: ValidityRange | None = None
    effective_head_method: EffectiveHeadMethod | None = None


@dataclass(frozen=True, kw_only=True)
class SqrtMassPourTime:
    """Pour time ``tau = s sqrt(m)`` (``G2``).

    Attributes:
        coefficient_s_per_sqrt_kg: ``s`` with its source keys.
        mass_basis: The mass ``s`` is stated for: that of the casting or the gross poured mass.
            The calculation takes this mass from the mass balance.
    """

    coefficient_s_per_sqrt_kg: SourcedValue
    mass_basis: MassBasis | str


@dataclass(frozen=True, kw_only=True)
class ChartPourTime:
    """Pour time read from a foundry's mass-time chart (``G2``), never extrapolated.

    Attributes:
        chart: Pour time in s over mass in kg.
        mass_basis: The mass the chart is stated for, as in :class:`SqrtMassPourTime`.
        source_keys: As in :class:`SourcedValue`.
    """

    chart: PiecewiseLinearTable
    mass_basis: MassBasis | str
    source_keys: SourceKeys


@dataclass(frozen=True, kw_only=True)
class ManualPourTime:
    """Pour time entered by the engineer; it needs no source.

    Attributes:
        pour_time_s: The pour time.
    """

    pour_time_s: float


PourTimeInput = SqrtMassPourTime | ChartPourTime | ManualPourTime
"""How the pour time is obtained: one of the three methods of ``G2``."""


class PourTimeMethod(StrEnum):
    """The method the pour time came from (the names of ADR 0016)."""

    SQRT_MASS = "sqrt_mass"
    CHART = "chart"
    MANUAL = "manual"


@dataclass(frozen=True, kw_only=True)
class GatingRatioInput:
    """The gating ratio and its system type.

    Attributes:
        ratio: ``sprue_bottom : runner : ingate``, the last being the total of all ingates.
        system_type: Must agree with the ratio (``G4``).
        source_keys: As in :class:`SourcedValue`.
    """

    ratio: GatingRatio | tuple[float, float, float]
    system_type: SystemType | str
    source_keys: SourceKeys


@dataclass(frozen=True, kw_only=True)
class VelocityLimitInput:
    """The ingate velocity limit of the alloy family.

    Attributes:
        velocity_limit_m_per_s: The limit with its source keys.
        verified: Whether the limit has a verified source for this alloy family; ``False``
            gives an ``unverified_threshold`` warning, ``True`` needs source keys.
    """

    velocity_limit_m_per_s: SourcedValue
    verified: bool


@dataclass(frozen=True)
class IngateInput:
    """One ingate.

    Attributes:
        point_m: Where the ingate meets the casting, in model coordinates.
        area_m2: Its area as entered by the engineer, or ``None`` to take it from the gating
            ratio, the total split evenly. Either every ingate has an area or none has.
    """

    point_m: tuple[float, float, float]
    area_m2: float | None = None


@dataclass(frozen=True, kw_only=True)
class FilterInput:
    """Filter data of the manufacturer; at least one of the two criteria (``G7``).

    Attributes:
        count: Number of filters.
        capacity_kg_per_m2: ``f_c``, the mass one square meter of filter face passes.
        filter_to_choke_ratio: ``k``, the filter face area over the choke area.
    """

    count: int
    capacity_kg_per_m2: SourcedValue | None = None
    filter_to_choke_ratio: SourcedValue | None = None


def _without_placeholder_keys(given: Any) -> Any:
    """``given`` without the source keys that only stand for "no source", as the rules read them.

    A parameter with ``source_keys`` or a group of such parameters. Anything else, and keys that are
    not in a tuple or list, is left for the calculation to refuse.
    """
    if isinstance(given, SqrtMassPourTime | VelocityLimitInput | FilterInput):
        return replace(
            given,
            **{
                field.name: _without_placeholder_keys(getattr(given, field.name))
                for field in fields(given)
            },
        )
    if isinstance(
        given, SourcedValue | LossCoefficientInput | ChartPourTime | GatingRatioInput
    ) and isinstance(given.source_keys, tuple | list):
        return replace(given, source_keys=without_placeholder_keys(given.source_keys))
    return given


@dataclass(frozen=True, kw_only=True)
class GatingInputs:
    """Everything :func:`calculate_gating` needs besides the casting mesh and ``up``.

    Both levels are heights along ``up`` in model coordinates (``dot(up, p)`` of a point
    ``p``), the frame of the parting plane offset of the project.

    Attributes:
        gate_level_m: Reference gate level; for a gate at the parting plane, its offset.
        metal_level_m: Metal level in the pouring basin, above the gate level.
        density_liquid_kg_per_m3: Density of the liquid metal, for the choke and the flow.
        density_solid_kg_per_m3: Density of the solid metal, for the casting and riser masses.
        gating_mass_kg: Mass of the gating system, as entered; may be 0.
        loss_coefficient: ``mu``.
        gravity_m_per_s2: ``g``.
        mold_class: ``sand`` or ``permanent``.
        pour_time: The pour time method with its parameter, or the entered pour time.
        gating_ratio: The gating ratio with its system type.
        velocity_limit: The ingate velocity limit.
        ingates: One :class:`IngateInput` per ingate, at least one.
        riser_volumes_m3: Volume of every riser; empty without risers.
        flow_split: The engineer's fraction of the flow per ingate, adding up to 1; ``None``
            to split the flow in proportion to the ingate areas.
        filters: Filter data, or ``None`` without a filter.
    """

    gate_level_m: float
    metal_level_m: float
    density_liquid_kg_per_m3: SourcedValue
    density_solid_kg_per_m3: SourcedValue
    gating_mass_kg: float
    loss_coefficient: LossCoefficientInput
    gravity_m_per_s2: SourcedValue
    mold_class: MoldClass | str
    pour_time: PourTimeInput
    gating_ratio: GatingRatioInput
    velocity_limit: VelocityLimitInput
    ingates: Sequence[IngateInput]
    riser_volumes_m3: Sequence[float] = ()
    flow_split: Sequence[float] | None = None
    filters: FilterInput | None = None

    def __post_init__(self) -> None:
        # So the calculation, a report and a listing of the inputs name the same sources
        # (issue #246).
        for name in (
            "density_liquid_kg_per_m3",
            "density_solid_kg_per_m3",
            "loss_coefficient",
            "gravity_m_per_s2",
            "pour_time",
            "gating_ratio",
            "velocity_limit",
            "filters",
        ):
            object.__setattr__(self, name, _without_placeholder_keys(getattr(self, name)))


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class IngatePlacement:
    """Where an ingate meets the casting.

    Attributes:
        snapped: The given point, the nearest point of the surface and their distance.
        level_above_gate_m: Level of the snapped point relative to the reference gate level.
        left_out: Whether the ingate lies at the metal level or above it, so that no metal flows
            through it and it has no entry in :attr:`GatingSizing.velocities`.
    """

    snapped: SnappedIngate
    level_above_gate_m: float
    left_out: bool = False


@dataclass(frozen=True, kw_only=True)
class GatingSizing:
    """The part of the calculation that follows from the pour time.

    Attributes:
        pour_time_s: ``tau``.
        choke_area_m2: The choke from the effective head of the real shape. All areas, and
            the filter area, follow from it.
        literature_choke_area_m2: The choke that the literature head ``G1`` would give, for
            comparison only.
        choke_to_literature_choke_ratio: The first over the second: above 1 when the literature
            head makes the choke too small for this shape.
        areas: Element areas from the gating ratio.
        flow_m3_per_s: Mean volume flow ``Q`` of the pour.
        velocities: Flow and mean velocity at every ingate that is not left out
            (:attr:`IngatePlacement.left_out`), in input order, for the entered ingate areas, or
            for those of ``areas`` when none were entered; ``None`` when every ingate is left out.
        filters: Filter areas; ``None`` without filter data.
        loss_coefficient_head_method: The effective-head method that the ``mu`` used here
            states; ``None`` when it states none.
    """

    pour_time_s: float
    choke_area_m2: float
    literature_choke_area_m2: float
    choke_to_literature_choke_ratio: float
    areas: GatingAreas
    flow_m3_per_s: float
    velocities: IngateVelocities | None
    filters: FilterAreas | None
    loss_coefficient_head_method: EffectiveHeadMethod | None = None


@dataclass(frozen=True, kw_only=True)
class GatingCalculation:
    """Every intermediate value of :func:`calculate_gating`.

    The module docstring says what the calculation leaves out.

    Attributes:
        heights: Heights of the casting along ``up`` and the reference gate level.
        metal_level_m: Metal level along ``up``, as given.
        head_m: Metal head ``H``: the metal level above the reference gate level.
        volume_profile: Volume of the casting, without its risers, below a series of levels. Its
            error is checked for ``metal_level_m`` only.
        fill_head: Effective head from ``volume_profile``, the share of the casting that fills
            and the ratio of the peak flow to the mean flow.
        literature_effective_head_m: The literature head ``G1``, for comparison only.
        masses: Casting, riser, gating and gross poured mass, and the yield.
        ingates: One :class:`IngatePlacement` per ingate, in input order.
        pour_time_method: The method the pour time came from, or was asked from.
        sizing: The choke and what follows from it; ``None`` when the pour time chart does not
            cover the mass (a warning says so).
    """

    heights: CastingHeights
    metal_level_m: float
    head_m: float
    volume_profile: FillVolumeProfile
    fill_head: FillProfileHead
    literature_effective_head_m: float
    masses: MassBalance
    ingates: tuple[IngatePlacement, ...]
    pour_time_method: PourTimeMethod
    sizing: GatingSizing | None

    @property
    def ingate_flows(self) -> tuple[IngateFlow | None, ...]:
        """Flow and velocity of every ingate, in the order of :attr:`ingates`.

        ``None`` for an ingate that is left out, and for all of them without a :attr:`sizing`.

        Raises:
            ValueError: The velocities are not one for each ingate that is not left out.
        """
        if self.sizing is None:
            return (None,) * len(self.ingates)
        velocities = self.sizing.velocities
        flows = () if velocities is None else velocities.ingates
        open_count = sum(not placement.left_out for placement in self.ingates)
        if len(flows) != open_count:
            raise ValueError(
                f"the calculation has {len(flows)} ingate velocities for {open_count} ingates "
                "that are not left out"
            )
        remaining = iter(flows)
        return tuple(None if placement.left_out else next(remaining) for placement in self.ingates)


class _Steps:
    """Collects the warnings and the source keys of the steps, each once.

    Two steps can report the same finding in other words: the heights and ``G1`` both warn
    about a gate level outside the casting. A warning is therefore left out when an *earlier*
    step gave one with the same code, quantity and value. Within one step nothing is left out:
    two ingates with the same velocity are two findings.
    """

    def __init__(self) -> None:
        self.warnings: list[RuleWarning] = []
        self.source_keys: list[str] = []
        self._seen: set[tuple[WarningCode, str, float | None]] = set()

    def warn(self, *warnings: RuleWarning) -> None:
        """Add the warnings of one step."""
        keys = [(warning.code, warning.quantity, warning.value) for warning in warnings]
        self.warnings.extend(
            warning for key, warning in zip(keys, warnings, strict=True) if key not in self._seen
        )
        self._seen.update(keys)

    def take[T](self, result: Result[T]) -> T:
        """Return the value of a step and add its warnings and source keys."""
        self.warn(*result.warnings)
        self.source_keys.extend(result.source_keys)
        return result.value

    def source(self, parameter: SourcedValue, *, quantity: str) -> None:
        """Add the source keys of a parameter whose step does not take them."""
        keys = check_source_keys(parameter.source_keys, parameter=quantity)
        self.source_keys.extend(keys)
        if not keys:
            self.warn(missing_source_warning(quantity=quantity, value=parameter.value))


# ---------------------------------------------------------------------------
# Calculation
# ---------------------------------------------------------------------------


def calculate_gating(
    mesh: SurfaceMesh,
    up: ArrayLike,
    inputs: GatingInputs,
    *,
    layer_count: int = DEFAULT_LAYER_COUNT,
) -> Result[GatingCalculation]:
    """Calculate the choke, the element areas and the ingate velocities of a casting.

    The effective head from the real shape sets the choke; the literature head is in the result
    for comparison. The module docstring gives the steps and what the result is not: no
    freezing, no gas back pressure, a constant ``mu`` and metal level, and no validation
    against measured pours.

    Args:
        mesh: Closed surface mesh of the casting, in meters, without its gating and risers.
        up: Unit vector of the mold-top direction in model coordinates.
        inputs: Levels, material and foundry parameters, ingates, risers and filters.
        layer_count: Number of layers of the fill volume profile, a numerical parameter
            (:mod:`mrfoundry.analysis.fill_profile`).

    Returns:
        :class:`GatingCalculation` in ``"m2"``, the unit of the choke area, with the source keys
        of every parameter used and the warnings of all steps, each once. Besides the warnings
        of the rules and of the geometry steps:

        * ``missing_source`` on :data:`DENSITY_LIQUID_QUANTITY` or
          :data:`DENSITY_SOLID_QUANTITY` for a density without source keys;
        * ``low_confidence`` on :data:`RISER_VOLUME_QUANTITY` when riser volumes are given: the
          volume profile covers the casting alone;
        * ``low_confidence`` on :data:`POURED_MASS_QUANTITY` when the casting does not fill: the
          poured mass is still that of the whole casting;
        * ``low_confidence`` on :data:`INGATE_LEVEL_QUANTITY` when an ingate does not lie at the
          reference gate level; the value is the largest offset, with its sign;
        * ``out_of_range`` on :data:`INGATE_ABOVE_METAL_QUANTITY` for every ingate at the metal
          level or above it: no metal flows through it, so it is left out of the flow split;
        * ``out_of_range`` on :data:`LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY` when ``mu`` states
          another effective-head method than ``fill_profile``, or none;
        * ``out_of_range`` on :data:`ENTERED_INGATE_AREA_QUANTITY` when, with the entered ingate
          areas, the smallest element of the system is not the calculated choke. The check that
          a filter needs the choke at the sprue bottom takes this smallest element. Both count
          only the ingates that are not left out;
        * ``out_of_range`` on :data:`OPEN_INGATE_AREA_QUANTITY` when ingates are left out and the
          others, with their areas from the gating ratio, are together narrower than the calculated
          choke. With entered areas the warning above says it;
        * ``out_of_range`` on :data:`ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY` when the entered
          areas of all ingates, also of those left out, are together larger than the surface area
          of ``mesh``. No number changes;
        * ``out_of_range`` on :data:`RATIO_INGATE_AREA_ABOVE_SURFACE_QUANTITY` when no areas are
          entered and the total ingate area from the gating ratio is larger than the surface area
          of ``mesh``. No number changes.

    Raises:
        ValueError: The metal level is not above the gate level or reaches no part of the
            casting; there is no ingate or more than
            :data:`~mrfoundry.rules.gating.MAX_COUNT`; only some ingates have an area; the mesh
            does not enclose the casting volume (open, badly oriented or overlapping bodies, a
            body that runs through itself); or an input is not valid for the step that takes it.
        TypeError: An input has the wrong type.
    """
    steps = _Steps()
    ingates = _checked_ingates(inputs.ingates)

    heights = steps.take(casting_heights(mesh, up, gate_level_m=inputs.gate_level_m))
    metal_level = check_finite(inputs.metal_level_m, name="metal_level_m")
    if metal_level <= heights.reference_level_m:
        level_text, gate_text = distinct_texts(metal_level, heights.reference_level_m)
        raise ValueError(
            f"the metal level, {level_text} m, must be above the reference gate level, "
            f"{gate_text} m: no metal flows into the casting"
        )
    head = metal_level - heights.reference_level_m
    profile = steps.take(
        fill_volume_profile(
            mesh,
            up,
            gate_level_m=inputs.gate_level_m,
            metal_level_m=metal_level,
            layer_count=layer_count,
        )
    )
    fill_head = steps.take(
        effective_head_from_fill_profile(
            head,
            levels_above_gate_m=profile.levels_above_gate_m,
            cumulative_volumes_m3=profile.cumulative_volumes_m3,
        )
    )
    literature_head = steps.take(
        _for_comparison(
            effective_head_m(
                head,
                casting_height_above_gate_m=heights.unclamped_height_above_gate_m,
                casting_height_m=heights.casting_height_m,
            )
        )
    )

    masses = steps.take(
        mass_balance(
            mesh,
            density_solid_kg_per_m3=inputs.density_solid_kg_per_m3.value,
            riser_volumes_m3=inputs.riser_volumes_m3,
            gating_mass_kg=inputs.gating_mass_kg,
        )
    )
    steps.source(inputs.density_solid_kg_per_m3, quantity=DENSITY_SOLID_QUANTITY)

    # The warnings about the masses depend on the ingates and on the pour time, but stand before
    # those of these two steps.
    snapped_result = snap_ingates(mesh, [ingate.point_m for ingate in ingates])
    snapped = snapped_result.value
    direction = np.asarray(up, dtype=np.float64)
    tolerance = _LEVEL_FRACTION * float(np.abs(mesh.vertices_m).max())
    levels = [
        float(np.asarray(ingate.snapped_point_m) @ direction) - heights.reference_level_m
        for ingate in snapped
    ]
    placements = tuple(
        IngatePlacement(
            snapped=ingate, level_above_gate_m=level, left_out=level - head >= -tolerance
        )
        for ingate, level in zip(snapped, levels, strict=True)
    )
    method, pour_time_result = _pour_time(inputs.pour_time, masses)
    steps.warn(
        *_mass_warnings(
            masses,
            fill_head,
            has_pour_time=pour_time_result.value is not None,
            has_velocities=not all(placement.left_out for placement in placements),
        )
    )
    steps.take(snapped_result)
    steps.warn(*_level_warnings(placements, head_m=head, tolerance_m=tolerance))
    pour_time = steps.take(pour_time_result)
    sizing = (
        None
        if pour_time is None
        else _sizing(
            steps,
            inputs,
            ingates,
            left_out=[placement.left_out for placement in placements],
            surface_m2=mesh.area_m2,
            pour_time_s=pour_time,
            poured_mass_kg=masses.gross_poured_mass_kg,
            head_m=fill_head.effective_head_m,
            literature_head_m=literature_head,
        )
    )
    value = GatingCalculation(
        heights=heights,
        metal_level_m=metal_level,
        head_m=head,
        volume_profile=profile,
        fill_head=fill_head,
        literature_effective_head_m=literature_head,
        masses=masses,
        ingates=placements,
        pour_time_method=method,
        sizing=sizing,
    )
    return Result[GatingCalculation](
        value=value,
        unit="m2",
        warnings=tuple(steps.warnings),
        source_keys=tuple(dict.fromkeys(steps.source_keys)),
    )


def _checked_ingates(ingates: Sequence[IngateInput]) -> tuple[IngateInput, ...]:
    # The rules check the count too, but only after every ingate was moved to the surface.
    if not 1 <= len(ingates) <= MAX_COUNT:
        raise ValueError(f"the number of ingates, {len(ingates)}, must be from 1 to {MAX_COUNT}")
    items = tuple(ingates)
    if len({ingate.area_m2 is None for ingate in items}) > 1:
        raise ValueError("give an area for every ingate, or for none to use the gating ratio")
    return items


def _for_comparison(result: Result[float]) -> Result[float]:
    """The literature head with a note in its warnings: it does not set the choke."""
    return Result[float](
        value=result.value,
        unit=result.unit,
        warnings=tuple(
            warning.model_copy(
                update={
                    "message": "literature effective head (G1), given for comparison only and "
                    f"not used for the choke: {warning.message}"
                }
            )
            for warning in result.warnings
        ),
        source_keys=result.source_keys,
    )


def _mass_warnings(
    masses: MassBalance, fill_head: FillProfileHead, *, has_pour_time: bool, has_velocities: bool
) -> list[RuleWarning]:
    """Warn about the shape of the risers and about a casting that fills only in part.

    Without a pour time there is no choke and no flow, and without an ingate below the metal level
    there are no ingate velocities: the warning names only what the result has.
    """
    warnings = []
    if masses.riser_volumes_m3:
        warnings.append(
            RuleWarning(
                code=WarningCode.LOW_CONFIDENCE,
                quantity=RISER_VOLUME_QUANTITY,
                value=math.fsum(masses.riser_volumes_m3),
                message=(
                    "the volume profile covers the casting alone: the risers fill together with "
                    "it, but only their volume is known, not their shape, so the effective head "
                    "leaves them out; their mass is in the poured mass"
                ),
            )
        )
    if fill_head.filled_volume_fraction < 1.0:
        too_large = "the choke, the flow and the ingate velocities"
        if not has_velocities:
            too_large = "the choke and the flow"
        # Not without the head: an ingate above the reference gate level has less of it.
        effect = (
            f": at the calculated effective head {too_large} are larger than those that fill this "
            "part in the pour time"
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.LOW_CONFIDENCE,
                quantity=POURED_MASS_QUANTITY,
                value=masses.gross_poured_mass_kg,
                message=(
                    f"the share of the casting volume that fills is "
                    f"{_share_text(fill_head.filled_volume_fraction)}, but the gross "
                    f"poured mass, {format_significant(masses.gross_poured_mass_kg)} kg, is that "
                    f"of the whole casting{effect if has_pour_time else ''}"
                ),
            )
        )
    return warnings


def _share_text(share: float) -> str:
    """A share below 1 for a message, with enough digits that it does not read as 1."""
    digits = _TEXT_DIGITS
    # Ends at 17 digits at the latest: they tell any two different floats apart.
    while float(format_significant(share, digits)) >= 1.0:
        digits += 1
    return format_significant(share, digits)


def _level_warnings(
    placements: tuple[IngatePlacement, ...], *, head_m: float, tolerance_m: float
) -> list[RuleWarning]:
    """Warn about ingates off the reference gate level, and about those the metal cannot reach."""
    levels = [placement.level_above_gate_m for placement in placements]
    warnings = []
    farthest = max(levels, key=abs)
    if abs(farthest) > tolerance_m:
        # A level within the tolerance is that of the gate, so the message shows it as 0.
        low, high = (
            0.0 if abs(level) <= tolerance_m else level for level in (min(levels), max(levels))
        )
        where = (
            f"at {format_significant(farthest)} m"
            if high - low <= tolerance_m
            else f"at several levels, from {format_significant(low)} m to "
            f"{format_significant(high)} m"
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.LOW_CONFIDENCE,
                quantity=INGATE_LEVEL_QUANTITY,
                value=farthest,
                message=(
                    f"the ingates lie {where} relative to the reference gate level: the "
                    "effective head and the choke are those of the reference gate level alone"
                ),
            )
        )
    # Without a pour time no flow is calculated, so the sentence is conditional.
    effect = (
        "no ingate lies below the metal level, so there are no ingate velocities"
        if all(placement.left_out for placement in placements)
        else "a calculated flow is divided among the ingates below the metal level"
    )
    warnings.extend(
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=INGATE_ABOVE_METAL_QUANTITY,
            value=placement.level_above_gate_m - head_m,
            valid_range=ValidityRange(
                min=-math.inf, max=math.nextafter(-tolerance_m, -math.inf), unit="m"
            ),
            message=(
                f"ingate {number} of {len(placements)} lies "
                f"{format_significant(placement.level_above_gate_m)} m above the reference gate "
                f"level, at or above the metal level, {format_significant(head_m)} m above it: no "
                f"metal flows through this ingate, so it is left out, and {effect}; the pour "
                "time, the choke and the element areas from the gating ratio do not take this into "
                "account"
            ),
        )
        for number, placement in enumerate(placements, start=1)
        if placement.left_out
    )
    return warnings


def _pour_time(
    pour_time: PourTimeInput, masses: MassBalance
) -> tuple[PourTimeMethod, Result[float | None]]:
    if isinstance(pour_time, ManualPourTime):
        manual = pour_time_manual_s(pour_time.pour_time_s)
        return PourTimeMethod.MANUAL, Result[float | None](value=manual.value, unit=manual.unit)
    if not isinstance(pour_time, SqrtMassPourTime | ChartPourTime):
        raise TypeError(
            "pour_time must be a SqrtMassPourTime, a ChartPourTime or a ManualPourTime, got "
            f"{type(pour_time).__name__}"
        )
    # The mass on the basis the coefficient or the chart is stated for.
    basis = MassBasis(pour_time.mass_basis)
    mass = masses.casting_mass_kg if basis is MassBasis.CASTING else masses.gross_poured_mass_kg
    if isinstance(pour_time, ChartPourTime):
        return PourTimeMethod.CHART, pour_time_chart_s(
            mass,
            mass_basis=basis,
            chart=pour_time.chart,
            chart_mass_basis=basis,
            chart_source_keys=pour_time.source_keys,
        )
    result = pour_time_sqrt_mass_s(
        mass,
        mass_basis=basis,
        coefficient_s_per_sqrt_kg=pour_time.coefficient_s_per_sqrt_kg.value,
        coefficient_mass_basis=basis,
        coefficient_source_keys=pour_time.coefficient_s_per_sqrt_kg.source_keys,
    )
    return PourTimeMethod.SQRT_MASS, Result[float | None](
        value=result.value,
        unit=result.unit,
        warnings=result.warnings,
        source_keys=result.source_keys,
    )


def _head_method_warnings(method: EffectiveHeadMethod | None) -> list[RuleWarning]:
    """Warn unless ``mu`` was calibrated with the effective head that sizes the choke."""
    methods = get_args(EffectiveHeadMethod)
    if method is not None and method not in methods:
        raise ValueError(
            f"effective_head_method of the loss coefficient must be one of {', '.join(methods)}, "
            f"or None, got {method!r}"
        )
    if method == _SIZING_HEAD_METHOD:
        return []
    how = _HEAD_METHOD_WORDS[_SIZING_HEAD_METHOD]
    sizing = f"the effective head {how}, which sizes the choke"
    if method is None:
        message = (
            "the loss coefficient does not say how the effective head that it was determined with "
            f"was obtained, so it was not checked that it belongs to {sizing}"
        )
    elif method == "other":
        message = (
            "the loss coefficient was determined with an effective head obtained "
            f"{_HEAD_METHOD_WORDS[method]}, without saying which one, so it was not checked that "
            f"it belongs to {sizing}"
        )
    else:
        message = (
            "the loss coefficient was determined with the effective head "
            f"{_HEAD_METHOD_WORDS[method]}, not with {sizing}: the difference between the two "
            "methods goes into the choke area"
        )
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY,
            message=message,
        )
    ]


def _velocities(
    flow_m3_per_s: float,
    *,
    areas_m2: tuple[float, ...],
    left_out: Sequence[bool],
    limit: VelocityLimitInput,
    flow_split: Sequence[float] | None,
) -> Result[IngateVelocities] | None:
    """Return the velocities at the ingates that are not left out; ``None`` without any."""

    def velocities(
        areas: Sequence[float], split: Sequence[float] | None
    ) -> Result[IngateVelocities]:
        return ingate_velocities(
            flow_m3_per_s,
            ingate_areas_m2=areas,
            velocity_limit_m_per_s=limit.velocity_limit_m_per_s.value,
            velocity_limit_source_keys=limit.velocity_limit_m_per_s.source_keys,
            velocity_limit_verified=limit.verified,
            flow_split=split,
        )

    # With all ingates first: this checks the area and the fraction of a left-out one too. When
    # one is left out, only the fractions that the rule accepted are taken from this result; its
    # warnings are not.
    result = velocities(areas_m2, flow_split)
    if not any(left_out):
        return result
    kept = [index for index, out in enumerate(left_out) if not out]
    if not kept:
        return None
    split = None
    if flow_split is not None:
        # The rule accepts positive fractions only, so the total is above 0.
        flows = [result.value.ingates[index].flow_m3_per_s for index in kept]
        total = math.fsum(flows)
        split = [flow / total for flow in flows]
    result = velocities([areas_m2[index] for index in kept], split)

    # The rule gives one warning per ingate above the limit, in their order, and numbers the
    # ingates it was given. The number in the message is replaced by that of the input.
    above_limit = iter(
        [
            (position, index)
            for position, index in enumerate(kept, start=1)
            if result.value.ingates[position - 1].exceeds_limit
        ]
    )
    warnings = []
    for warning in result.warnings:
        if warning.quantity == INGATE_VELOCITY_QUANTITY:
            position, index = next(above_limit)
            text = warning.message.removeprefix(f"ingate {position} of {len(kept)}: ")
            warning = warning.model_copy(
                update={"message": f"ingate {index + 1} of {len(areas_m2)}: {text}"}
            )
        warnings.append(warning)
    return Result[IngateVelocities](
        value=result.value,
        unit=result.unit,
        warnings=tuple(warnings),
        source_keys=result.source_keys,
    )


def _sizing(
    steps: _Steps,
    inputs: GatingInputs,
    ingates: tuple[IngateInput, ...],
    *,
    left_out: Sequence[bool],
    surface_m2: float,
    pour_time_s: float,
    poured_mass_kg: float,
    head_m: float,
    literature_head_m: float,
) -> GatingSizing:
    """Return the choke, the areas, the flow, the velocities and the filter areas."""
    density_liquid = inputs.density_liquid_kg_per_m3.value

    def choke_for(effective_head: float) -> Result[float]:
        return choke_area_m2(
            poured_mass_kg,
            liquid_density_kg_per_m3=density_liquid,
            pour_time_s=pour_time_s,
            effective_head_m=effective_head,
            loss_coefficient=inputs.loss_coefficient.value,
            loss_coefficient_source_keys=inputs.loss_coefficient.source_keys,
            gravity_m_per_s2=inputs.gravity_m_per_s2.value,
            gravity_source_keys=inputs.gravity_m_per_s2.source_keys,
            mold_class=inputs.mold_class,
            loss_coefficient_range=inputs.loss_coefficient.valid_range,
        )

    choke = steps.take(choke_for(head_m))
    literature_choke = steps.take(choke_for(literature_head_m))
    head_method = inputs.loss_coefficient.effective_head_method
    steps.warn(*_head_method_warnings(head_method))
    steps.source(inputs.density_liquid_kg_per_m3, quantity=DENSITY_LIQUID_QUANTITY)

    areas = steps.take(
        gating_areas(
            choke,
            ratio=inputs.gating_ratio.ratio,
            system_type=inputs.gating_ratio.system_type,
            ratio_source_keys=inputs.gating_ratio.source_keys,
            ingate_count=len(ingates),
        )
    )
    entered = tuple(ingate.area_m2 for ingate in ingates if ingate.area_m2 is not None)
    flow = steps.take(
        pour_flow_m3_per_s(
            poured_mass_kg, liquid_density_kg_per_m3=density_liquid, pour_time_s=pour_time_s
        )
    )
    velocities_result = _velocities(
        flow,
        areas_m2=entered or areas.ingate_areas_m2,
        left_out=left_out,
        limit=inputs.velocity_limit,
        flow_split=inputs.flow_split,
    )
    if entered:
        # The areas are checked by ingate_velocities, also those of the ingates left out. This
        # warning is first: the ones below take the areas as they were entered.
        steps.warn(*_area_above_surface_warnings(entered, surface_m2=surface_m2))
    else:
        steps.warn(
            *_ratio_area_above_surface_warnings(areas.ingate_total_m2, surface_m2=surface_m2)
        )
    velocities = None if velocities_result is None else steps.take(velocities_result)
    smallest_element = areas.choke
    if velocities is not None:
        if entered:
            steps.warn(
                *_entered_area_warnings(
                    areas,
                    velocities,
                    choke,
                    some_left_out=any(left_out),
                )
            )
        elif any(left_out):
            steps.warn(*_open_area_warnings(velocities, choke))
        if entered or any(left_out):
            smallest_element = _smallest_element(areas, velocities)

    filters = None
    if inputs.filters is not None:
        capacity = inputs.filters.capacity_kg_per_m2
        ratio = inputs.filters.filter_to_choke_ratio
        filters = steps.take(
            filter_areas(
                poured_mass_kg,
                filter_count=inputs.filters.count,
                choke_area_m2=choke,
                capacity_kg_per_m2=None if capacity is None else capacity.value,
                capacity_source_keys=() if capacity is None else capacity.source_keys,
                filter_to_choke_ratio=None if ratio is None else ratio.value,
                filter_to_choke_ratio_source_keys=() if ratio is None else ratio.source_keys,
            )
        )
        # The position is not an input; the check is the same for every position but "none".
        steps.take(check_filter_choke(filter_position=FilterPosition.OTHER, choke=smallest_element))
    return GatingSizing(
        pour_time_s=pour_time_s,
        choke_area_m2=choke,
        literature_choke_area_m2=literature_choke,
        choke_to_literature_choke_ratio=choke / literature_choke,
        areas=areas,
        flow_m3_per_s=flow,
        velocities=velocities,
        filters=filters,
        loss_coefficient_head_method=head_method,
    )


def _open_total_m2(velocities: IngateVelocities) -> float:
    """Return the total area of the ingates that are not left out."""
    return math.fsum(ingate.area_m2 for ingate in velocities.ingates)


def _smallest_element(areas: GatingAreas, velocities: IngateVelocities) -> GatingElement:
    """Return the smallest element with the areas of the ingates that are not left out.

    On a tie the order is that of :func:`~mrfoundry.rules.gating.choke_location`: the sprue
    bottom, then the ingates.
    """
    sizes = (
        (GatingElement.SPRUE_BOTTOM, areas.sprue_bottom_m2),
        (GatingElement.INGATE, _open_total_m2(velocities)),
        (GatingElement.RUNNER, areas.runner_m2),
    )
    smallest = min(size for _element, size in sizes)
    return next(
        element for element, size in sizes if math.isclose(size, smallest, rel_tol=_AREA_RTOL)
    )


def _area_above_surface_warnings(
    entered_m2: Sequence[float], *, surface_m2: float
) -> list[RuleWarning]:
    """Warn when the entered ingate areas are together larger than the surface of the casting.

    The metal enters the casting through a part of its surface. The cross-section of the ingate
    there is not larger than that part: it is equal when the ingate meets the surface at a right
    angle, and smaller when it meets it at a slant. Two ingates do not share a part of the surface,
    so all of them together cannot be larger than the whole surface. This is geometry, so the
    limit needs no source.

    * All entered areas count, also those of the ingates that are left out of the flow split: an
      ingate above the metal level needs its place on the casting too.
    * ``surface_m2`` is the sum over all triangles of the mesh, whatever their orientation. The
      walls of an internal cavity, and any surface where bodies touch or overlap, are in it although
      no ingate can lie there. They make the limit higher than necessary, never too low.
    * The casting is the mesh, as in the whole calculation. On a convex curve the flat triangles
      are a little smaller than the CAD surface, which does not matter for real ingates: they cover
      only a small part of the casting.
    * Equal areas, up to rounding, give no warning.

    The check finds an area entered in a much smaller unit than it is read in, such as a number of
    cm2 or mm2 read as m2. It does not find a smaller mistake: areas that fit on the casting can
    still be wrong. No tighter limit is used, because none is simple and always true. The largest
    shadow of the casting, for example, limits one straight ingate, but not a ring gate around the
    casting or ingates from several sides.
    """
    total = math.fsum(entered_m2)
    if total <= surface_m2 or math.isclose(total, surface_m2, rel_tol=_AREA_RTOL):
        return []
    total_text, surface_text = _different_area_texts(total, surface_m2)
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY,
            value=total,
            valid_range=ValidityRange(min=0.0, max=surface_m2, unit="m2"),
            message=(
                f"the entered ingate areas, {total_text} for all ingates together, are larger "
                f"than the whole surface of the casting, {surface_text}: ingates of this size "
                "cannot exist, so check the unit in which the areas were entered; an ingate "
                "velocity calculated from a wrong area, and its comparison with the velocity "
                "limit, have no meaning until the areas are corrected"
            ),
        )
    ]


def _ratio_area_above_surface_warnings(total_m2: float, *, surface_m2: float) -> list[RuleWarning]:
    """Warn when the ingates of the gating ratio are together larger than the casting's surface.

    The limit is that of :func:`_area_above_surface_warnings`. These areas are calculated, so the
    cause is an input: for example a riser volume in cm3 read as m3, a density in g/cm3 read as
    kg/m3, a pour time that is far too short, or a casting model in the wrong unit.
    """
    if total_m2 <= surface_m2 or math.isclose(total_m2, surface_m2, rel_tol=_AREA_RTOL):
        return []
    total_text, surface_text = _different_area_texts(total_m2, surface_m2)
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=RATIO_INGATE_AREA_ABOVE_SURFACE_QUANTITY,
            value=total_m2,
            valid_range=ValidityRange(min=0.0, max=surface_m2, unit="m2"),
            message=(
                f"the ingate areas from the gating ratio, {total_text} for all ingates together, "
                f"are larger than the whole surface of the casting, {surface_text}: ingates of "
                "this size cannot exist, so check the inputs and their units, above all the riser "
                "volumes, the mass of the gating system, the density of the liquid metal, the pour "
                "time and the size of the casting model; the calculated areas have no meaning "
                "until the wrong input is corrected"
            ),
        )
    ]


def _different_area_texts(first_m2: float, second_m2: float) -> tuple[str, str]:
    """Two different areas in m2, as in the input file, and in cm2, as in the results.

    They have more digits than usual where the usual ones would write both as the same number.
    """
    digits = _different_digits(first_m2, second_m2)
    first, second = (
        f"{format_significant(area, digits)} m2 ({format_significant(m2_to_cm2(area), digits)} cm2)"
        for area in (first_m2, second_m2)
    )
    return first, second


def _different_digits(first_m2: float, second_m2: float) -> int:
    """The significant digits with which two different areas do not read the same."""
    digits = _TEXT_DIGITS
    while format_significant(first_m2, digits) == format_significant(second_m2, digits):
        digits += 1  # ends: the areas differ by more than the rounding of a float
    return digits


def _open_area_warnings(velocities: IngateVelocities, choke_m2: float) -> list[RuleWarning]:
    """Warn when the ingates that are left, with areas from the gating ratio, are too narrow.

    No other element is narrower than the choke then, so these ingates are the smallest element.
    This is a comparison of two areas, so the limit needs no source. Equal areas, up to rounding,
    give no warning. The message says nothing about the pour time: it belongs to the gross poured
    mass, and a casting that fills only in part does not need all of it.
    """
    total = _open_total_m2(velocities)
    if total >= choke_m2 or math.isclose(total, choke_m2, rel_tol=_AREA_RTOL):
        return []
    total_text, choke_text = _different_area_texts(total, choke_m2)
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=OPEN_INGATE_AREA_QUANTITY,
            value=total,
            valid_range=ValidityRange(min=choke_m2, max=math.inf, unit="m2"),
            message=(
                "the ingates below the metal level, with their areas from the gating ratio "
                f"{total_text} in total, are narrower than the calculated choke, {choke_text}: "
                "they are the smallest element of the gating system, because the choke by the "
                "gating ratio counts all ingates, also those left out; at the calculated effective "
                "head the flow is smaller than the calculated flow, for which the ingate "
                "velocities are given"
            ),
        )
    ]


def _entered_area_warnings(
    areas: GatingAreas,
    velocities: IngateVelocities,
    choke_m2: float,
    *,
    some_left_out: bool,
) -> list[RuleWarning]:
    """Warn when the entered ingates move or resize the choke, the smallest element.

    The message speaks of the flow at the calculated effective head and not of the pour time,
    which does not follow from the area alone when the casting fills only in part, when it has
    risers or when an ingate is off the reference gate level.
    """
    total = _open_total_m2(velocities)
    smallest = min(areas.sprue_bottom_m2, areas.runner_m2, total)
    if math.isclose(smallest, choke_m2, rel_tol=_AREA_RTOL):
        return []
    side, flow = ("narrower", "smaller") if smallest < choke_m2 else ("wider", "larger")
    digits = _different_digits(smallest, choke_m2)
    counted = " of the ingates below the metal level" if some_left_out else ""
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=ENTERED_INGATE_AREA_QUANTITY,
            value=total,
            valid_range=ValidityRange(
                min=choke_m2,
                max=choke_m2 if areas.choke is GatingElement.INGATE else math.inf,
                unit="m2",
            ),
            message=(
                f"with the entered ingate areas{counted}, {format_significant(total, digits)} m2 "
                "in total, the smallest element of the gating system has "
                f"{format_significant(smallest, digits)} m2 and is {side} than the calculated "
                f"choke, {format_significant(choke_m2, digits)} m2: at the calculated effective "
                f"head the flow is {flow} than the calculated flow, for which the ingate "
                "velocities are given"
            ),
        )
    ]
