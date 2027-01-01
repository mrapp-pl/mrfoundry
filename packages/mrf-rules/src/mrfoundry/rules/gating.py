"""Gating system calculation (M3, ADR 0016): pour time, choke, ratios, velocities, filters.

Pure rules on scalars and small enums (rule 5 in AGENTS.md), all in SI units. Every rule
returns a :class:`~mrfoundry.core.validity.Result` with its warnings and the source keys of
the parameters it used. The equations, by ID:

* ``G1`` effective head, :func:`effective_head_m`: ``H_eff = H - P^2 / (2 C)``; for a
  metal level below the casting top, the same formula for the part that fills.
* ``G2`` pour time, :func:`pour_time_sqrt_mass_s`: ``tau = s sqrt(m)``, ``s`` in s/kg^0.5;
  also a foundry's mass-time chart (:func:`pour_time_chart_s`) and a pour time entered by
  the engineer (:func:`pour_time_manual_s`).
* ``G3`` choke area, :func:`choke_area_m2`: ``A_ch = m / (rho_l mu t sqrt(2 g H_eff))``.
* ``G4`` choke location and element areas, :func:`choke_location` and
  :func:`gating_areas`: ``A_x = A_ch r_x / r_choke``.
* ``G5`` sprue taper, :func:`sprue_top_area_m2`: ``A_top = A_bottom sqrt(h_bottom / h_top)``.
* ``G6`` flow and ingate velocities, :func:`pour_flow_m3_per_s` and
  :func:`ingate_velocities`: ``Q = m / (rho_l tau)``, ``v_i = Q_i / A_i``.
* ``G7`` filter area, :func:`filter_areas`: ``A_f = m / (n f_c)`` and ``A_f = k A_ch / n``.
* ``G8`` loss coefficient of one pour, :func:`loss_coefficient_from_pour`: ``G3`` solved for
  ``mu`` (calibration, ADR 0017).
* ``G9`` pour time coefficient of one pour, :func:`pour_time_coefficient_from_pour`: ``G2``
  solved for ``s``, ``s = t / sqrt(m)`` in s/kg^0.5 (calibration, ADR 0017).

The qualitative layout checks of ADR 0016 section 5 (:func:`check_velocity_reducer`,
:func:`check_filter_free_fall`, :func:`check_filter_choke`,
:func:`check_series_runner_split`) are pure functions over the layout enums.

No literature number is built in. The loss coefficient ``mu``, the pour time coefficient
``s``, the gravitational acceleration ``g``, the gating ratio, the ingate velocity limit,
the filter capacity ``f_c`` and the filter-to-choke area ratio ``k`` are required
parameters without a default: the caller passes them with the BibTeX keys of their sources
(or the profile keys of ADR 0017), and every result carries those keys. A parameter given
with no key is used, but the result carries a ``missing_source`` warning
(:mod:`mrfoundry.rules.sources`). ``g`` is a parameter, not a constant, until its entry in
``data/constants/`` has a source.

Inputs are checked to be finite, normal floats (or zero where a rule allows it) and in
range, and so are the computed values: a subnormal input, or inputs at the edges of the
floating-point range that make a result (or a partial product inside one formula) overflow,
underflow to zero or become subnormal, raise :class:`ValueError` instead of returning it
silently. A "positive finite number" in the Raises sections below is also a normal float:
a subnormal one is rejected. The ``ingate_count`` and ``filter_count`` arguments, and the
number of ``ingate_areas_m2``, are at most :data:`MAX_COUNT`, a software resource limit, not
a physical value.

A number is any real number but a bool, as in mrf-core: an int, a float or a NumPy scalar
such as ``numpy.float32`` (:func:`~mrfoundry.rules.sources.check_finite`), and a count is
any integer but a bool, such as ``numpy.int64``. They are turned into a Python float or
int before they are used, so every result holds Python numbers. A nonzero number too small
for a float (a fraction or a ``numpy.longdouble``), which would round to zero, raises
:class:`ValueError`.
"""

import itertools
import math
import operator
from collections.abc import Sequence, Sized
from enum import StrEnum
from typing import Final, NamedTuple

from pydantic import BaseModel, ConfigDict

from mrfoundry.core.limit_text import distinct_texts, outside_limit_texts
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.units import m_to_mm
from mrfoundry.core.validity import (
    Result,
    RuleWarning,
    ValidityRange,
    WarningCode,
    is_normal_positive,
)
from mrfoundry.rules.sources import (
    _BINARY_TYPES,
    SourceKeys,
    _shown,
    check_finite,
    check_source_keys,
    missing_source_warning,
)

__all__ = [
    "CASTING_HEIGHT_ABOVE_GATE_QUANTITY",
    "CHOKE_QUANTITY",
    "FILTER_CAPACITY_QUANTITY",
    "FILTER_POSITION_QUANTITY",
    "FILTER_TO_CHOKE_RATIO_QUANTITY",
    "GATING_RATIO_QUANTITY",
    "GRAVITY_QUANTITY",
    "HEAD_QUANTITY",
    "HEAD_RATIO_QUANTITY",
    "INGATE_VELOCITY_QUANTITY",
    "INGATE_VELOCITY_RTOL",
    "LOSS_COEFFICIENT_LIMITS",
    "LOSS_COEFFICIENT_QUANTITY",
    "MAX_COUNT",
    "MIN_HEAD_RATIO",
    "MOLD_CLASS_QUANTITY",
    "POUR_TIME_CHART_MASS_QUANTITY",
    "POUR_TIME_CHART_MASS_RTOL",
    "POUR_TIME_CHART_QUANTITY",
    "POUR_TIME_COEFFICIENT_QUANTITY",
    "RISER_TOP_QUANTITY",
    "RUNNER_TYPE_QUANTITY",
    "SPLIT_SUM_TOLERANCE",
    "VELOCITY_LIMIT_QUANTITY",
    "VELOCITY_REDUCER_QUANTITY",
    "FilterAreas",
    "FilterCriterion",
    "FilterPosition",
    "GatingAreas",
    "GatingElement",
    "GatingRatio",
    "GatingType",
    "IngateFlow",
    "IngateVelocities",
    "MassBasis",
    "MoldClass",
    "PourTimeCoefficient",
    "RunnerType",
    "SystemType",
    "check_filter_choke",
    "check_filter_free_fall",
    "check_series_runner_split",
    "check_velocity_reducer",
    "choke_area_m2",
    "choke_location",
    "effective_head_m",
    "filter_areas",
    "gating_areas",
    "ingate_velocities",
    "loss_coefficient_from_pour",
    "pour_flow_m3_per_s",
    "pour_time_chart_s",
    "pour_time_coefficient_from_pour",
    "pour_time_manual_s",
    "pour_time_sqrt_mass_s",
    "sprue_top_area_m2",
]


# ---------------------------------------------------------------------------
# Layout vocabulary (ADR 0016 sections 1, 3 and 4)
# ---------------------------------------------------------------------------


class SystemType(StrEnum):
    """Pressure type of a gating system, as stated by a gating ratio preset."""

    UNPRESSURIZED = "unpressurized"
    """The area grows downstream of the sprue: the runner and the total ingate area are both
    strictly larger than the sprue bottom, which is the choke. A ratio with a runner or an
    ingate number equal to the sprue bottom, such as ``1:1:1``, is not unpressurized."""
    PRESSURIZED = "pressurized"
    """The area shrinks towards the ingates; the choke is the total ingate area."""
    NATURALLY_PRESSURIZED = "naturally_pressurized"
    """The system runs full without a downstream restriction; the choke is the sprue
    bottom (on a tie of the ratio the sprue bottom is the choke), so a ``1:1:1`` ratio is
    naturally pressurized."""


class GatingElement(StrEnum):
    """An element of the gating ratio ``sprue_bottom : runner : ingate``."""

    SPRUE_BOTTOM = "sprue_bottom"
    RUNNER = "runner"
    INGATE = "ingate"
    """The total area of all ingates."""


class GatingType(StrEnum):
    """Where the metal enters the casting."""

    TOP = "top"
    PARTING = "parting"
    BOTTOM = "bottom"


class RunnerType(StrEnum):
    """How the runner feeds the ingates."""

    SERIES_ONE_SIDE = "series_one_side"
    """The ingates branch off one after another from a runner fed from one end."""
    CENTRAL = "central"
    """The runner is fed in the middle, between the ingates."""


class FilterPosition(StrEnum):
    """Where a foam filter sits in the gating system, if anywhere."""

    NONE = "none"
    HORIZONTAL_AT_SPRUE_BASE = "horizontal_at_sprue_base"
    OTHER = "other"


class MoldClass(StrEnum):
    """Mold class of ADR 0016, for the applicability of the choke formula."""

    SAND = "sand"
    PERMANENT = "permanent"


class MassBasis(StrEnum):
    """Which mass a pour time coefficient or chart is stated for."""

    CASTING = "casting"
    GROSS_POURED = "gross_poured"


class GatingRatio(NamedTuple):
    """Gating ratio ``sprue_bottom : runner : ingate`` (areas relative to each other).

    The ingate number is the total area of all ingates. Only the proportions matter.
    """

    sprue_bottom: float
    runner: float
    ingate: float


# ---------------------------------------------------------------------------
# Warning quantities
# ---------------------------------------------------------------------------

CASTING_HEIGHT_ABOVE_GATE_QUANTITY: Final = "casting_height_above_gate_m"
"""Quantity of the warning that ``P`` is outside ``[0, C]`` (``G1``)."""

HEAD_QUANTITY: Final = "head_m"
"""Quantity of the warning that the metal level is below the top of the casting, so the
casting cannot fill (``G1``)."""

HEAD_RATIO_QUANTITY: Final = "head_to_casting_height_above_gate_ratio"
"""Quantity of the warning that ``H / P`` is below :data:`MIN_HEAD_RATIO` (``G1``)."""

RISER_TOP_QUANTITY: Final = "riser_top_height_above_gate_m"
"""Quantity of the warning that the highest riser top is not below the metal level (``G1``)."""

MIN_HEAD_RATIO: Final = 1.5
"""Smallest ``H / P`` without a warning that ``G1`` makes the choke too small.

An accuracy limit derived from the formula itself, not a literature value. ``G1`` averages
the head over the casting height, but the fill time depends on the mean of ``1 / sqrt(h)``.
For a casting with a constant cross-section, a constant metal level and a constant ``mu``,
the quasi-steady flow ``sqrt(2 g h)`` through the choke gives the head ``H_exact`` that
fills in the requested time::

    C / sqrt(H_exact) = (C - P) / sqrt(H) + 2 (sqrt(H) - sqrt(H - P))

``G1`` makes the choke smaller than this integral by the factor
``sqrt(H_exact / H_eff)``: with a bottom gate (``P = C``) it is 3.4 % too small at
``H / P = 1.5``, 11.9 % at 1.1 and 29.3 % at 1. The integral and these numbers hold for a
gate inside the casting or at its bottom, ``0 < P <= C``. With the gate below the casting
(``P > C``), where ``G1`` uses ``P`` clamped to ``C``, or with a casting of another shape, the
choke can deviate much more, also above this limit."""

POUR_TIME_COEFFICIENT_QUANTITY: Final = "pour_time_coefficient_s_per_sqrt_kg"
"""Quantity of the ``missing_source`` warning about ``s`` (``G2``)."""

POUR_TIME_CHART_QUANTITY: Final = "pour_time_chart"
"""Quantity of the ``missing_source`` warning about a mass-time chart (``G2``)."""

POUR_TIME_CHART_MASS_QUANTITY: Final = "pour_time_chart_mass_kg"
"""Quantity of the warning that the mass is outside a mass-time chart (``G2``)."""

POUR_TIME_CHART_MASS_RTOL: Final = 3 * 2.0**-24
"""Relative distance (about 1.8e-7) at which a mass just outside a mass-time chart is taken as
the end point of the chart (``G2``, :func:`pour_time_chart_s`).

A numerical tolerance, not a physical, measured or literature value. It is derived from the
number format of an STL file, whose coordinates are single precision: rounding to the nearest
one changes a coordinate by at most the unit roundoff ``2**-24``, relative to the coordinate. A
volume, and so a mass, is a sum of products of three coordinates, and to first order the three
relative roundings add up, hence ``3 * 2**-24``. The rounding of the double-precision
calculation that follows is much smaller and is not added.

The derivation holds for a casting whose dimensions are comparable to its coordinates, such as
a compact one centered on the origin. For a casting that is small, or has walls that are thin,
next to its coordinates, the rounding of its volume can be larger, and its mass can still be
reported as outside."""

LOSS_COEFFICIENT_QUANTITY: Final = "loss_coefficient"
"""Quantity of the warnings about the loss coefficient ``mu`` (``G3``, ``G8``)."""

LOSS_COEFFICIENT_LIMITS: Final = ValidityRange(min=0.0, max=1.0, unit="1")
"""Physical bounds of ``mu``: a discharge through the choke cannot be faster than the free
fall from the effective head, so ``mu <= 1``; ``mu = 0`` means no flow. The rules accept
``(0, 1]``; this follows from the definition of ``mu``, not from a literature value. The
bound is strict, with no rounding tolerance (see :func:`loss_coefficient_from_pour`)."""

GRAVITY_QUANTITY: Final = "gravity_m_per_s2"
"""Quantity of the ``missing_source`` warning about ``g``."""

MOLD_CLASS_QUANTITY: Final = "mold_class"
"""Quantity of the warnings that the choke formula is applied to a permanent mold."""

GATING_RATIO_QUANTITY: Final = "gating_ratio"
"""Quantity of the ``missing_source`` warning about a gating ratio (``G4``)."""

VELOCITY_LIMIT_QUANTITY: Final = "ingate_velocity_limit_m_per_s"
"""Quantity of the ``missing_source`` and ``unverified_threshold`` warnings (``G6``)."""

INGATE_VELOCITY_QUANTITY: Final = "ingate_velocity_m_per_s"
"""Quantity of the ``ingate_velocity_exceeded`` warnings (``G6``)."""

INGATE_VELOCITY_RTOL: Final = POUR_TIME_CHART_MASS_RTOL
"""Relative distance (about 1.8e-7) above the velocity limit at which an ingate velocity is
still taken as at the limit (``G6``, :func:`ingate_velocities`).

A numerical tolerance, not a physical, measured or literature value, and not a margin on the
limit. It is the rounding of a mesh volume, derived at :data:`POUR_TIME_CHART_MASS_RTOL`: the
velocity ``v = m / (rho_l tau A)`` is proportional to the mass, so at a given pour time and
ingate area it has the relative rounding of the mass. A pour time ``tau = s sqrt(m)`` halves
it. The double-precision rounding of the split and of the divisions is much smaller and is not
added.

The limits of that derivation hold here too. In addition, a pour time from a chart that falls
with the mass, or rises faster than its square, enlarges the rounding. In these cases a
velocity that is nominally at the limit can still be reported as above it."""

FILTER_CAPACITY_QUANTITY: Final = "filter_capacity_kg_per_m2"
"""Quantity of the ``missing_source`` warning about ``f_c`` (``G7``)."""

FILTER_TO_CHOKE_RATIO_QUANTITY: Final = "filter_to_choke_ratio"
"""Quantity of the ``missing_source`` warning about ``k`` (``G7``)."""

FILTER_POSITION_QUANTITY: Final = "filter_position"
"""Quantity of the ``filter_free_fall`` warning."""

CHOKE_QUANTITY: Final = "choke_element"
"""Quantity of the ``filter_requires_sprue_choke`` warning."""

VELOCITY_REDUCER_QUANTITY: Final = "velocity_reducer"
"""Quantity of the ``no_velocity_reducer`` warning."""

RUNNER_TYPE_QUANTITY: Final = "runner_type"
"""Quantity of the ``series_runner_split`` warning."""

SPLIT_SUM_TOLERANCE: Final = 1e-9
"""Absolute tolerance on the sum of a split (fractions that must add up to 1). It only
absorbs the rounding of floating-point addition; it is not a physical value. An accepted
split is scaled by its sum, so the parts add up to the whole to rounding."""

MAX_COUNT: Final = 1_000
"""Largest number of ingates or filters the rules accept (``ingate_count``, ``filter_count``,
and the number of ``ingate_areas_m2`` of :func:`ingate_velocities`). A software resource
limit, not a physical value: it is not an engineering threshold, gives no warning and has
no entry in ``data/constants/``. :func:`gating_areas` builds one area per ingate and
:func:`ingate_velocities` one flow per area, so their time and memory grow with the count,
and one input (for example in an assistant tool call) must not be able to exhaust them. An
earlier probe of :func:`gating_areas` on a 4-CPU machine measured a few ms and 0.7 MB peak
at ten times this limit (about 3 ms with an even split, 6 ms with an explicit one). The
limit is meant to be generous next to the number of ingates of a real gating system: it
only stops counts that would cost time or memory."""


# ---------------------------------------------------------------------------
# Input checks
# ---------------------------------------------------------------------------


def _not_subnormal(number: float, *, name: str) -> float:
    # number is finite and nonzero here; only its magnitude must be a normal float.
    if not is_normal_positive(abs(number)):
        raise ValueError(
            f"{name} = {number} must be a normal float, not subnormal (below the smallest "
            "normal float, so it has lost precision)"
        )
    return number


def _positive(value: float, *, name: str) -> float:
    number = check_finite(value, name=name)
    if number <= 0.0:
        raise ValueError(f"{name} = {_shown(value)} must be positive")
    return _not_subnormal(number, name=name)


def _computed(value: float, *, name: str) -> float:
    # With positive finite inputs every computed area, time, flow and velocity is positive
    # and finite in exact arithmetic. Only inputs at the edges of the float range overflow
    # to inf, underflow to zero, or give a subnormal float (a nonzero value below the
    # smallest normal float, which has lost precision); never return that.
    if is_normal_positive(value):
        return value
    raise ValueError(
        f"{name} = {value} is outside the normal floating-point range: the inputs are too "
        "large or too small to compute it"
    )


def _sum(values: Sequence[float], *, name: str) -> float:
    # math.fsum raises OverflowError when finite parts add up beyond the float range.
    try:
        total = math.fsum(values)
    except OverflowError:
        total = math.inf
    return _computed(total, name=name)


def _quotient(numerator: float, denominator: float, *, name: str) -> float:
    # The denominator is a product of positive inputs; it can underflow or overflow.
    divisor = _computed(denominator, name=f"denominator of {name}")
    return _computed(numerator / divisor, name=name)


def _denominator(*factors: tuple[str, float], name: str) -> float:
    """Return the product of ``factors`` (symbol, value), the denominator of ``name``.

    The factors are multiplied from left to right, and every partial product before the
    full one is checked: one that underflows to a subnormal float has lost precision, and
    a later large factor would bring the product back into the normal range with that
    error hidden. :func:`_quotient` checks the full product.
    """
    symbol, product = factors[0]
    for next_symbol, factor in factors[1:-1]:
        symbol = f"{symbol} {next_symbol}"
        product = _computed(product * factor, name=f"{symbol} in the denominator of {name}")
    return product * factors[-1][1]


def _count(value: int, *, name: str) -> int:
    """Return the number of ingates or filters ``value`` as a Python int.

    An integer is anything ``operator.index`` accepts, such as an int or a NumPy integer
    (``numpy.int64``), except a bool, as :func:`check_finite` takes any number and as the
    counts of mrf-analysis are read. That includes a 0-d integer array (``numpy.array(3)``),
    which :func:`check_finite` does not take as a number (it is not a
    :class:`numbers.Real`); any other array is not an integer. A float is not an integer,
    even with an integral value. NumPy's bool has no ``__index__``, so only Python's bool,
    which is an int, is excluded by name.
    """
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    try:
        count = operator.index(value)
    except TypeError:
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}") from None
    if count < 1:
        raise ValueError(f"{name} = {_shown(count)} must be at least 1")
    # As check_finite: an integer beyond the float range raises OverflowError when a rule
    # turns it into a float; report it as the ValueError of the Raises sections. The value
    # is not printed, since a very long integer cannot even be turned into a string.
    try:
        float(count)
    except OverflowError:
        raise ValueError(f"{name} is too large for a float") from None
    if count > MAX_COUNT:
        raise ValueError(
            f"{name} = {count} is above {MAX_COUNT}, the software limit of the rules on the "
            "number of ingates or filters (MAX_COUNT)"
        )
    return count


def _enum[E: StrEnum](kind: type[E], value: E | str, *, name: str) -> E:
    try:
        return kind(value)
    except ValueError:
        allowed = ", ".join(member.value for member in kind)
        raise ValueError(f"{name} must be one of {allowed}, got {value!r}") from None


# A binary sequence (one of _BINARY_TYPES, shared with mrfoundry.rules.sources) iterates
# as integers (b"ab" as 97 and 98), so it is rejected as a sequence input like a string is,
# and not read as numbers nobody meant.
def _reject_text(value: object, *, name: str, items: str) -> None:
    """Raise TypeError if a sequence input is a string or a binary sequence."""
    if isinstance(value, str):
        raise TypeError(f"{name} must be a sequence of {items}, not a string")
    if isinstance(value, _BINARY_TYPES):
        raise TypeError(f"{name} must be a sequence of {items}, not {type(value).__name__}")


def _merge(*groups: SourceKeys) -> SourceKeys:
    return tuple(dict.fromkeys(key for group in groups for key in group))


def _split(split: Sequence[float] | None, *, count: int, name: str) -> tuple[float, ...]:
    """Return the fractions of a split into ``count`` parts: even, or the given ones.

    Given fractions whose sum is within :data:`SPLIT_SUM_TOLERANCE` of 1 are divided by
    that sum, so they add up to 1 to rounding and the parts they give add up to the whole.
    """
    if split is None:
        return tuple(1.0 / count for _ in range(count))
    _reject_text(split, name=name, items="fractions")
    # The length is checked before any fraction is read or copied, so the count (at most
    # MAX_COUNT) bounds that work: a sized split by its length, any other iterable by
    # reading one fraction past the count.
    if isinstance(split, Sized) and len(split) != count:
        raise ValueError(f"{name} has {len(split)} fractions for {count} ingates")
    parts = tuple(itertools.islice(split, count + 1))
    if len(parts) > count:
        raise ValueError(f"{name} has more than {count} fractions for {count} ingates")
    if len(parts) < count:
        raise ValueError(f"{name} has {len(parts)} fractions for {count} ingates")
    fractions = tuple(_positive(part, name=f"{name}[{index}]") for index, part in enumerate(parts))
    total = _sum(fractions, name=f"the sum of {name}")
    if abs(total - 1.0) > SPLIT_SUM_TOLERANCE:
        total_text, _ = outside_limit_texts(total, 1.0, side="above" if total > 1.0 else "below")
        raise ValueError(f"the fractions of {name} add up to {total_text}, not 1")
    # A total above 1 can make a fraction near the smallest normal float subnormal; that
    # fraction would pass its lost precision on to an area or a flow that is normal again.
    return tuple(
        _computed(fraction / total, name=f"{name}[{index}] scaled by the sum of {name}")
        for index, fraction in enumerate(fractions)
    )


def _torricelli_speed_m_per_s(gravity_m_per_s2: float, head_m: float) -> float:
    # Free-fall speed from the head, sqrt(2 g H); shared by G3 and G8.
    return _computed(
        math.sqrt(_computed(2.0 * gravity_m_per_s2 * head_m, name="2 g H")), name="sqrt(2 g H)"
    )


# ---------------------------------------------------------------------------
# G1. Effective head
# ---------------------------------------------------------------------------


def effective_head_m(
    head_m: float,
    *,
    casting_height_above_gate_m: float,
    casting_height_m: float,
    riser_top_height_above_gate_m: float | None = None,
) -> Result[float]:
    """Return the effective metal head ``H_eff = H - P^2 / (2 C)`` (``G1``), in meters.

    While the mold fills above the gate level the metal head over the gate falls, so the
    mean head that drives the flow is lower than ``H``. With ``P`` the height of the casting
    above the reference gate level and ``C`` the total casting height, ``P = 0`` (top gate)
    gives ``H_eff = H`` and ``P = C`` (bottom gate) gives ``H_eff = H - C / 2`` (Erbul et al.
    2017; Brůna et al. 2021).

    A low metal level gives a warning and still a result:

    * **Below the top of the casting**, ``H < P`` (with the given ``P``, before any clamp):
      the casting cannot fill. Only its lowest ``C' = C - (P - H)`` fills, with its top at
      the metal level, so ``H_eff = H - P'^2 / (2 C')`` with ``P' = min(H, C')``. When
      ``C'`` is not positive (``H <= P - C``, a gate below the casting), no metal reaches
      the casting and there is nothing to calculate: that is an error.
    * **Close to the top of the casting**, ``0 < P`` and ``H / P`` below
      :data:`MIN_HEAD_RATIO`: the formula makes the choke of a casting with a constant
      cross-section too small. This need not make the pour longer than requested: a casting
      that fills only in part takes less metal.
      ``H / P`` uses the given ``P`` too, and is compared without a rounding tolerance.
      The accuracy at this limit is stated for ``0 < P <= C`` only. With the gate below the
      casting the formula can overestimate the head much more, without this warning.
    * **Not above the highest riser top**, when that height is given: the risers cannot
      fill. ``H_eff`` does not change.

    ``H_eff`` is never below ``H / 2`` (to rounding): the formula is only used with ``P``
    at most ``H`` and ``C``, and with ``P'`` at most ``H`` and ``C'``.

    Args:
        head_m: Metal head ``H``: the metal level above the reference gate level.
        casting_height_above_gate_m: ``P``, the casting top above the reference gate level.
            Pass it unclamped, because the metal level is compared with it. In the formula a
            value outside ``[0, C]`` is clamped to it with a warning, as the geometry may
            place the gate level outside the casting. ``0`` is allowed; any other value must
            be a normal float.
        casting_height_m: Total casting height ``C`` along the mold's up direction.
        riser_top_height_above_gate_m: Height of the highest riser top above the reference
            gate level, or ``None`` (the default) to check ``H`` against the casting alone.
            It does not change ``H_eff``.

    Returns:
        ``H_eff`` in ``"m"``, with an ``out_of_range`` warning on each of these quantities
        that applies. Pure geometry: no source keys.

        * :data:`CASTING_HEIGHT_ABOVE_GATE_QUANTITY` when ``P`` is outside ``[0, C]``;
        * :data:`HEAD_QUANTITY` when ``H < P``; the message says up to which height the
          casting fills;
        * :data:`HEAD_RATIO_QUANTITY` when ``P > 0`` and ``H / P`` is below
          :data:`MIN_HEAD_RATIO`, which includes every ``H < P``;
        * :data:`RISER_TOP_QUANTITY` when ``H`` does not exceed a given riser top height.

    Raises:
        ValueError: if ``H``, ``C`` or a given riser top height is not a positive finite
            number, ``P`` is not finite or is a nonzero subnormal float, ``H <= P - C`` (the
            metal level is not above the bottom of the casting, so no metal reaches it), or
            ``H_eff`` or the height that fills is a subnormal float (positive but below the
            smallest normal float).
        TypeError: if an input is not a number.
    """
    head = _positive(head_m, name="head_m")
    height = _positive(casting_height_m, name="casting_height_m")
    above = check_finite(casting_height_above_gate_m, name="casting_height_above_gate_m")
    if above != 0.0:
        _not_subnormal(above, name="casting_height_above_gate_m")
    riser_top = (
        None
        if riser_top_height_above_gate_m is None
        else _positive(riser_top_height_above_gate_m, name="riser_top_height_above_gate_m")
    )

    # The part of the casting that fills: all of it, or up to the metal level when that is
    # below the top. top_above_gate_m is the top of that part above the gate, clamped to its
    # height.
    fills = head >= above
    if fills:
        filled_height_m = height
        top_above_gate_m = min(max(above, 0.0), height)
    else:
        # fsum rounds the exact sum once, so its sign is exact: it is positive only when the
        # metal level is above the bottom of the casting. It is at least H when P <= C.
        filled_height_m = math.fsum((height, -above, head))
        if filled_height_m <= 0.0:
            head_text, bottom_text = distinct_texts(head, math.fsum((above, -height)))
            raise ValueError(
                f"the metal head H = {head_text} m does not reach the bottom of the casting, "
                f"{bottom_text} m above the gate level, so no metal reaches the casting"
            )
        _computed(filled_height_m, name="the casting height that fills")
        top_above_gate_m = min(head, filled_height_m)

    warnings: list[RuleWarning] = []
    if not 0.0 <= above <= height:
        above_text, height_text, clamped_text = distinct_texts(
            m_to_mm(above), m_to_mm(height), m_to_mm(top_above_gate_m)
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=CASTING_HEIGHT_ABOVE_GATE_QUANTITY,
                value=above,
                valid_range=ValidityRange(min=0.0, max=height, unit="m"),
                message=(
                    f"the casting height above the gate level, {above_text} mm, is outside "
                    f"[0, {height_text}] mm (the casting height) and was clamped to "
                    f"{clamped_text} mm" + ("" if fills else ", the height of the part that fills")
                ),
            )
        )
    if not fills:
        head_text, above_text = distinct_texts(m_to_mm(head), m_to_mm(above))
        filled_text, height_text = distinct_texts(m_to_mm(filled_height_m), m_to_mm(height))
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=HEAD_QUANTITY,
                value=head,
                valid_range=ValidityRange(min=above, max=math.inf, unit="m"),
                message=(
                    f"the metal head H = {head_text} mm is below the casting height above the gate "
                    f"level P = {above_text} mm: the metal level is below the top of the casting, "
                    f"so it cannot fill. It fills up to {filled_text} mm of its height of "
                    f"{height_text} mm, and the effective head is that of this part"
                ),
            )
        )
    if above > 0.0 and head / above < MIN_HEAD_RATIO:
        ratio = head / above
        ratio_text, min_ratio_text = distinct_texts(ratio, MIN_HEAD_RATIO)
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=HEAD_RATIO_QUANTITY,
                value=ratio,
                valid_range=ValidityRange(min=MIN_HEAD_RATIO, max=math.inf, unit="1"),
                message=(
                    f"the metal head over the casting height above the gate level, H / P = "
                    f"{ratio_text}, is below {min_ratio_text}: with a metal level this low the "
                    "effective head formula makes the choke of a casting with a constant "
                    "cross-section too small"
                ),
            )
        )
    if riser_top is not None and not head > riser_top:
        head_text, riser_top_text = distinct_texts(m_to_mm(head), m_to_mm(riser_top))
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=RISER_TOP_QUANTITY,
                value=riser_top,
                # The metal level must exceed the riser top, so the largest height in range
                # is the float below H.
                valid_range=ValidityRange(min=0.0, max=math.nextafter(head, 0.0), unit="m"),
                message=(
                    f"the metal head H = {head_text} mm does not exceed the highest riser top, "
                    f"{riser_top_text} mm above the gate level: the metal level is too low to fill "
                    "the risers"
                ),
            )
        )
    # Below, P and C are the top and the height of the part that fills.
    # P (P / C) / 2 instead of P^2 / (2 C): P <= C, so this cannot overflow. P / C and the
    # term may underflow to a subnormal float or to zero without a check: C is at most the
    # largest float, so a subnormal P / C needs P < 4, and the absolute error of the term
    # is then at most one step of the smallest normal float, no more than one step of the
    # normal H it is subtracted from. With P <= H the term is at most H / 2, so H_eff is
    # positive; it may still be subnormal, which _computed rejects.
    effective = _computed(
        head - top_above_gate_m * (top_above_gate_m / filled_height_m) / 2.0,
        name="effective_head_m",
    )
    return Result[float](value=effective, unit="m", warnings=tuple(warnings))


# ---------------------------------------------------------------------------
# G2. Pour time
# ---------------------------------------------------------------------------


def _check_mass_basis(mass_basis: MassBasis | str, stated_basis: MassBasis | str) -> None:
    basis = _enum(MassBasis, mass_basis, name="mass_basis")
    stated = _enum(MassBasis, stated_basis, name="the mass basis of the coefficient or chart")
    if basis is not stated:
        raise ValueError(
            f"the mass is a {basis.value} mass but the coefficient or chart is stated for the "
            f"{stated.value} mass; pass the matching mass"
        )


def pour_time_sqrt_mass_s(
    mass_kg: float,
    *,
    mass_basis: MassBasis | str,
    coefficient_s_per_sqrt_kg: float,
    coefficient_mass_basis: MassBasis | str,
    coefficient_source_keys: SourceKeys,
) -> Result[float]:
    """Return the pour time ``tau = s sqrt(m)`` (``G2``, method ``sqrt_mass``), in seconds.

    ``s`` depends on the alloy, the wall thickness and the foundry (Brůna et al. 2021), and
    no verified table of it exists, so it has no default. Each ``s`` is stated for a mass
    basis (casting mass or gross poured mass, ADR 0016 open question 6); the mass passed
    must be on the same basis.

    Args:
        mass_kg: Mass ``m`` on the basis ``mass_basis``.
        mass_basis: What ``mass_kg`` is: ``casting`` or ``gross_poured``.
        coefficient_s_per_sqrt_kg: ``s`` in s/kg^0.5, the unit of a foundry profile
            (ADR 0017) and of the ``s`` that :func:`pour_time_coefficient_from_pour`
            computes from one pour.
        coefficient_mass_basis: The mass basis ``s`` is stated for.
        coefficient_source_keys: BibTeX keys of the source of ``s``; ``()`` when it has
            none.

    Returns:
        ``tau`` in ``"s"`` with the source keys of ``s``, and a ``missing_source`` warning on
        :data:`POUR_TIME_COEFFICIENT_QUANTITY` when there are none.

    Raises:
        ValueError: if ``m`` or ``s`` is not a positive finite number, a mass basis is
            unknown, the two mass bases differ, a source key is invalid, or ``tau``
            overflows or underflows.
        TypeError: if an input is not a number or the source keys are a string.
    """
    mass = _positive(mass_kg, name="mass_kg")
    coefficient = _positive(coefficient_s_per_sqrt_kg, name="coefficient_s_per_sqrt_kg")
    _check_mass_basis(mass_basis, coefficient_mass_basis)
    keys = check_source_keys(coefficient_source_keys, parameter="coefficient_s_per_sqrt_kg")
    warnings: tuple[RuleWarning, ...] = ()
    if not keys:
        warnings = (
            missing_source_warning(quantity=POUR_TIME_COEFFICIENT_QUANTITY, value=coefficient),
        )
    tau = _computed(coefficient * math.sqrt(mass), name="pour_time_s")
    return Result[float](value=tau, unit="s", warnings=warnings, source_keys=keys)


def pour_time_chart_s(
    mass_kg: float,
    *,
    mass_basis: MassBasis | str,
    chart: PiecewiseLinearTable,
    chart_mass_basis: MassBasis | str,
    chart_source_keys: SourceKeys,
) -> Result[float | None]:
    """Return the pour time read from a mass-time chart (``G2``, method ``chart``).

    The chart is a foundry's own points (ADR 0017 ``process/pour_time``), interpolated
    linearly and never extrapolated (:class:`~mrfoundry.core.tables.PiecewiseLinearTable`).
    A mass outside the chart by no more than the rounding of a mesh volume
    (:data:`POUR_TIME_CHART_MASS_RTOL`, relative) is taken as the end point it is next to and
    gets the time of that point, without a warning.

    Args:
        mass_kg: Mass ``m`` on the basis ``mass_basis``.
        mass_basis: What ``mass_kg`` is: ``casting`` or ``gross_poured``.
        chart: Pour time over mass, ``x_unit`` ``"kg"`` and ``y_unit`` ``"s"``, every time
            positive and no mass negative. A point at 0 kg is allowed, because a chart may
            start at the origin of the mass axis; its time must be positive too.
        chart_mass_basis: The mass basis of the chart's abscissae.
        chart_source_keys: Source keys of the chart; ``()`` when it has none.

    Returns:
        ``tau`` in ``"s"``; ``None`` with an ``out_of_range`` warning on
        :data:`POUR_TIME_CHART_MASS_QUANTITY` when the mass is outside the chart by more than
        that rounding. A ``missing_source`` warning on :data:`POUR_TIME_CHART_QUANTITY` when
        the chart has no source keys.

    Raises:
        ValueError: if ``m`` is not a positive finite number, the chart has other units,
            a time that is not positive or is subnormal, or a negative mass, a mass basis
            is unknown, the two mass bases differ, a source key is invalid, or the
            interpolated time overflows (chart points so far apart that the linear
            interpolation leaves the float range).
        TypeError: if ``m`` is not a number or the source keys are a string.
    """
    mass = _positive(mass_kg, name="mass_kg")
    if chart.x_unit != "kg" or chart.y_unit != "s":
        raise ValueError(
            f"a pour time chart maps kg to s, got {chart.x_unit!r} to {chart.y_unit!r}"
        )
    if min(chart.y) <= 0.0:
        raise ValueError(f"a pour time chart must have positive times, got {min(chart.y)} s")
    # The times are finite (the table checks that) and positive here, so a subnormal one
    # is the smallest. The message is the one of every other subnormal input.
    _not_subnormal(min(chart.y), name="min(chart.y)")
    # The table allows any abscissa, but a time interpolated from a negative mass has no
    # meaning. The masses increase, so the first one is the smallest.
    if chart.x_min < 0.0:
        raise ValueError(
            f"the masses of the pour time chart must not be negative, got {chart.x_min} kg"
        )
    _check_mass_basis(mass_basis, chart_mass_basis)
    keys = check_source_keys(chart_source_keys, parameter="chart")
    # The chart mass closest to m: m itself inside the chart, else the end point next to it.
    # Only a mass within rounding of that end point is replaced by it; any other mass outside
    # reaches the table as it is, which gives no time and a warning with that mass.
    nearest = min(max(mass, chart.x_min), chart.x_max)
    at = nearest if math.isclose(mass, nearest, rel_tol=POUR_TIME_CHART_MASS_RTOL) else mass
    result = chart.evaluate_result(at, quantity=POUR_TIME_CHART_MASS_QUANTITY)
    if result.value is not None:
        # Between positive chart times the exact time is positive and finite, but the
        # table's interpolation can overflow in a partial product; never return that.
        _computed(result.value, name="pour_time_s")
    if not keys:
        result = result.with_warnings(
            RuleWarning(
                code=WarningCode.MISSING_SOURCE,
                quantity=POUR_TIME_CHART_QUANTITY,
                message=(
                    "the pour time chart was given without a source (TODO(source)); "
                    "the result has low confidence"
                ),
            )
        )
    return result.with_source_keys(*keys)


def pour_time_manual_s(pour_time_s: float) -> Result[float]:
    """Return a pour time entered by the engineer (``G2``, method ``manual``), checked.

    Raises:
        ValueError: if ``pour_time_s`` is not a positive finite number.
        TypeError: if it is not a number.
    """
    return Result[float](value=_positive(pour_time_s, name="pour_time_s"), unit="s")


# ---------------------------------------------------------------------------
# G3. Choke area
# ---------------------------------------------------------------------------


def _loss_coefficient(value: float) -> float:
    mu = _positive(value, name="loss_coefficient")
    if not LOSS_COEFFICIENT_LIMITS.contains(mu):
        raise ValueError(
            f"loss_coefficient = {value} is outside (0, 1]: the flow cannot be faster than "
            "the free fall from the effective head"
        )
    return mu


def choke_area_m2(
    poured_mass_kg: float,
    *,
    liquid_density_kg_per_m3: float,
    pour_time_s: float,
    effective_head_m: float,
    loss_coefficient: float,
    loss_coefficient_source_keys: SourceKeys,
    gravity_m_per_s2: float,
    gravity_source_keys: SourceKeys,
    mold_class: MoldClass | str,
    loss_coefficient_range: ValidityRange | None = None,
) -> Result[float]:
    """Return the choke area ``A_ch = m / (rho_l mu t sqrt(2 g H_eff))`` (``G3``), in m2.

    Bernoulli's free-fall speed ``sqrt(2 g H_eff)`` times the loss coefficient ``mu`` gives
    the mean metal speed through the choke; the choke must pass the gross poured mass ``m``
    in the pour time ``t`` (Erbul et al. 2017; Brůna et al. 2021). The sources give the
    formula for gravity pouring into sand molds; for a permanent mold the value is still
    returned, with a warning (rule 11). ``mu`` differs between sources by a factor of about
    two (TODO(source)), so it has no default.

    Args:
        poured_mass_kg: Gross poured mass ``m``.
        liquid_density_kg_per_m3: Density ``rho_l`` of the liquid metal.
        pour_time_s: Pour time ``t``.
        effective_head_m: ``H_eff``, from :func:`effective_head_m`.
        loss_coefficient: ``mu``, dimensionless, in ``(0, 1]``.
        loss_coefficient_source_keys: Source keys of ``mu``; ``()`` when it has none.
        gravity_m_per_s2: Gravitational acceleration ``g``.
        gravity_source_keys: Source keys of ``g``; ``()`` when it has none.
        mold_class: ``sand`` or ``permanent``.
        loss_coefficient_range: The validity range stated with ``mu`` (unit ``"1"``), if
            any; ``mu`` outside it gives an ``out_of_range`` warning.

    Returns:
        ``A_ch`` in ``"m2"`` with the source keys of ``mu`` and ``g`` and these warnings:

        * ``out_of_range`` on :data:`LOSS_COEFFICIENT_QUANTITY` when ``mu`` is outside
          ``loss_coefficient_range``;
        * ``missing_source`` on :data:`LOSS_COEFFICIENT_QUANTITY` or
          :data:`GRAVITY_QUANTITY` for a parameter without source keys;
        * ``out_of_range`` and ``low_confidence`` on :data:`MOLD_CLASS_QUANTITY` for a
          permanent mold.

    Raises:
        ValueError: if an input is not a positive finite number, ``mu`` is above 1, the
            mold class is unknown, the range unit is not ``"1"``, a source key is invalid,
            or the result or a partial product of its denominator (``rho_l mu``,
            ``rho_l mu t``) overflows or underflows.
        TypeError: if an input is not a number or source keys are a string.
    """
    mass = _positive(poured_mass_kg, name="poured_mass_kg")
    density = _positive(liquid_density_kg_per_m3, name="liquid_density_kg_per_m3")
    time = _positive(pour_time_s, name="pour_time_s")
    head = _positive(effective_head_m, name="effective_head_m")
    mu = _loss_coefficient(loss_coefficient)
    gravity = _positive(gravity_m_per_s2, name="gravity_m_per_s2")
    mold = _enum(MoldClass, mold_class, name="mold_class")
    mu_keys = check_source_keys(loss_coefficient_source_keys, parameter="loss_coefficient")
    gravity_keys = check_source_keys(gravity_source_keys, parameter="gravity_m_per_s2")

    warnings: list[RuleWarning] = []
    if loss_coefficient_range is not None:
        if loss_coefficient_range.unit != "1":
            raise ValueError(
                f"the range of loss_coefficient must have unit '1', got "
                f"{loss_coefficient_range.unit!r}"
            )
        range_warning = loss_coefficient_range.check(mu, quantity=LOSS_COEFFICIENT_QUANTITY)
        if range_warning is not None:
            warnings.append(range_warning)
    if not mu_keys:
        warnings.append(missing_source_warning(quantity=LOSS_COEFFICIENT_QUANTITY, value=mu))
    if not gravity_keys:
        warnings.append(missing_source_warning(quantity=GRAVITY_QUANTITY, value=gravity))
    if mold is MoldClass.PERMANENT:
        message = (
            "the choke formula is stated for gravity pouring into sand molds; for a "
            "permanent mold the choke area has low confidence"
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE, quantity=MOLD_CLASS_QUANTITY, message=message
            )
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.LOW_CONFIDENCE, quantity=MOLD_CLASS_QUANTITY, message=message
            )
        )

    speed = _torricelli_speed_m_per_s(gravity, head)
    denominator = _denominator(
        ("rho_l", density), ("mu", mu), ("t", time), ("sqrt(2 g H)", speed), name="choke_area_m2"
    )
    area = _quotient(mass, denominator, name="choke_area_m2")
    return Result[float](
        value=area, unit="m2", warnings=tuple(warnings), source_keys=_merge(mu_keys, gravity_keys)
    )


# ---------------------------------------------------------------------------
# G4. Choke location and element areas
# ---------------------------------------------------------------------------


_EXPECTED_CHOKE: Final = {
    SystemType.UNPRESSURIZED: GatingElement.SPRUE_BOTTOM,
    SystemType.NATURALLY_PRESSURIZED: GatingElement.SPRUE_BOTTOM,
    SystemType.PRESSURIZED: GatingElement.INGATE,
}

_ELEMENT_WORDS: Final = {
    GatingElement.SPRUE_BOTTOM: "sprue bottom",
    GatingElement.RUNNER: "runner",
    GatingElement.INGATE: "ingates",
}
"""The elements as words of a message."""

_SYSTEM_WORDS: Final = {
    SystemType.UNPRESSURIZED: "an unpressurized",
    SystemType.PRESSURIZED: "a pressurized",
    SystemType.NATURALLY_PRESSURIZED: "a naturally pressurized",
}
"""The system types as words of a message, with their article."""


def _ratio(ratio: GatingRatio | tuple[float, float, float]) -> GatingRatio:
    if isinstance(ratio, (str, *_BINARY_TYPES)) or len(ratio) != 3:
        raise ValueError("a gating ratio has three numbers: sprue_bottom, runner, ingate")
    names = GatingRatio._fields
    return GatingRatio(
        *(
            _positive(part, name=f"gating ratio {name}")
            for name, part in zip(names, ratio, strict=True)
        )
    )


def _ratio_text(ratio: GatingRatio) -> str:
    """The ratio as written in a message: numbers that differ also read as different."""
    return ":".join(distinct_texts(*ratio))


def _choke_of(ratio: GatingRatio) -> GatingElement:
    # The smallest number. On a tie the sprue bottom (ADR 0016 section 3); on a tie of the
    # runner and the ingates alone, the ingates (the pressurized choke).
    smallest = min(ratio)
    if ratio.sprue_bottom == smallest:
        return GatingElement.SPRUE_BOTTOM
    if ratio.ingate == smallest:
        return GatingElement.INGATE
    return GatingElement.RUNNER


def choke_location(
    ratio: GatingRatio | tuple[float, float, float], *, system_type: SystemType | str
) -> Result[GatingElement]:
    """Return the choke element of a gating ratio (``G4``) and check its system type.

    The choke is the element with the smallest number. The sprue bottom wins every tie it
    is part of (ADR 0016 section 3). A tie of the runner and the ingates alone, such as
    ``2:1:1``, chokes at the ingates: ADR 0016 does not settle this case, and the ingates
    are the choke of the pressurized system such a ratio describes. The preset's system
    type must agree (ADR 0016 section 3): unpressurized and naturally pressurized systems
    choke at the sprue bottom, pressurized systems at the total ingate area. A ratio whose
    choke is the runner agrees with no system type. An unpressurized ratio must also grow
    downstream of the sprue: its runner and ingate numbers are both strictly larger than
    the sprue bottom, so ``1:1:1`` or ``1:1:2`` is not unpressurized (``1:1:1`` is naturally
    pressurized).

    Args:
        ratio: ``sprue_bottom : runner : ingate``, positive numbers.
        system_type: The preset's system type.

    Returns:
        The choke :class:`GatingElement`, unit ``"1"``, no warnings.

    Raises:
        ValueError: if the ratio does not have three positive finite numbers, the system
            type is unknown, the choke does not agree with the system type, or an
            unpressurized ratio has a runner or ingate number that is not larger than the
            sprue bottom.
        TypeError: if a ratio number is not a number.
    """
    parts = _ratio(ratio)
    system = _enum(SystemType, system_type, name="system_type")
    choke = _choke_of(parts)
    expected = _EXPECTED_CHOKE[system]
    label = _ratio_text(parts)
    if choke is not expected:
        raise ValueError(
            f"the gating ratio {label} chokes at the {_ELEMENT_WORDS[choke]}, but "
            f"{_SYSTEM_WORDS[system]} system chokes at the {_ELEMENT_WORDS[expected]}"
        )
    if system is SystemType.UNPRESSURIZED and not (
        parts.runner > parts.sprue_bottom and parts.ingate > parts.sprue_bottom
    ):
        raise ValueError(
            f"the gating ratio {label} does not grow downstream of the sprue bottom, but an "
            "unpressurized system has a runner and an ingate area both larger than the sprue "
            "bottom"
        )
    return Result[GatingElement](value=choke, unit="1")


class GatingAreas(BaseModel):
    """Cross-section areas of the gating elements from a ratio, in m2.

    Attributes:
        choke: The choke element.
        sprue_bottom_m2: Sprue area at its bottom.
        runner_m2: Runner area.
        ingate_total_m2: Total area of all ingates.
        ingate_areas_m2: Area of each ingate; they add up to ``ingate_total_m2``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    choke: GatingElement
    sprue_bottom_m2: float
    runner_m2: float
    ingate_total_m2: float
    ingate_areas_m2: tuple[float, ...]


def gating_areas(
    choke_area_m2: float,
    *,
    ratio: GatingRatio | tuple[float, float, float],
    system_type: SystemType | str,
    ratio_source_keys: SourceKeys,
    ingate_count: int,
    ingate_split: Sequence[float] | None = None,
) -> Result[GatingAreas]:
    """Return the element areas ``A_x = A_ch r_x / r_choke`` of a gating ratio (``G4``).

    The choke and the agreement of the ratio with its system type are those of
    :func:`choke_location`. The total ingate area is split evenly between the ingates, or
    by the given fractions.

    Args:
        choke_area_m2: ``A_ch``, from :func:`choke_area_m2`.
        ratio: ``sprue_bottom : runner : ingate``.
        system_type: The preset's system type.
        ratio_source_keys: Source keys of the ratio (preset); ``()`` for a custom ratio.
        ingate_count: Number of ingates, from 1 to :data:`MAX_COUNT`.
        ingate_split: Fraction of the total ingate area per ingate, positive and adding up
            to 1 (within :data:`SPLIT_SUM_TOLERANCE`); ``None`` for an even split.

    Returns:
        :class:`GatingAreas` in ``"m2"`` with the ratio's source keys and a
        ``missing_source`` warning on :data:`GATING_RATIO_QUANTITY` when there are none.

    Raises:
        ValueError: as :func:`choke_location`; also if ``A_ch`` is not a positive finite
            number, ``ingate_count`` is below 1 or above :data:`MAX_COUNT`, the split
            does not match the count or does not add up to 1, a source key is invalid, or
            an area, the scale ``A_ch / r_choke`` or a split fraction scaled by the sum of
            the split overflows or underflows.
        TypeError: if an input has the wrong type or the source keys are a string.
    """
    choke_area = _positive(choke_area_m2, name="choke_area_m2")
    parts = _ratio(ratio)
    choke = choke_location(parts, system_type=system_type).value
    count = _count(ingate_count, name="ingate_count")
    fractions = _split(ingate_split, count=count, name="ingate_split")
    keys = check_source_keys(ratio_source_keys, parameter="gating ratio")

    choke_number = {
        GatingElement.SPRUE_BOTTOM: parts.sprue_bottom,
        GatingElement.RUNNER: parts.runner,
        GatingElement.INGATE: parts.ingate,
    }[choke]
    # An intermediate value: a subnormal scale would pass its lost precision on to areas
    # that are normal again.
    scale = _computed(choke_area / choke_number, name="scale of the gating ratio")

    def area(number: float, name: str) -> float:
        return _computed(scale * number, name=name)

    ingate_total = area(parts.ingate, "ingate_total_m2")
    areas = GatingAreas(
        choke=choke,
        sprue_bottom_m2=area(parts.sprue_bottom, "sprue_bottom_m2"),
        runner_m2=area(parts.runner, "runner_m2"),
        ingate_total_m2=ingate_total,
        ingate_areas_m2=tuple(
            _computed(ingate_total * fraction, name=f"ingate_areas_m2[{index}]")
            for index, fraction in enumerate(fractions)
        ),
    )
    warnings: tuple[RuleWarning, ...] = ()
    if not keys:
        warnings = (
            RuleWarning(
                code=WarningCode.MISSING_SOURCE,
                quantity=GATING_RATIO_QUANTITY,
                message=(
                    f"the gating ratio {_ratio_text(parts)} was "
                    "given without a source (TODO(source)); the result has low confidence"
                ),
            ),
        )
    return Result[GatingAreas](value=areas, unit="m2", warnings=warnings, source_keys=keys)


# ---------------------------------------------------------------------------
# G5. Sprue taper
# ---------------------------------------------------------------------------


def sprue_top_area_m2(
    sprue_bottom_area_m2: float,
    *,
    metal_level_to_sprue_top_m: float,
    metal_level_to_sprue_bottom_m: float,
) -> Result[float]:
    """Return the sprue area at its entrance for a sprue shaped like the falling stream.

    ``G5``: the stream falls freely, ``v = sqrt(2 g h)``, and carries the same flow at every
    height, ``A v = const``, so ``A_top sqrt(h_top) = A_bottom sqrt(h_bottom)`` and
    ``A_top = A_bottom sqrt(h_bottom / h_top)``; ``g`` cancels. Both heights are measured
    down from the metal level in the pouring basin (ADR 0016 section 4; ADR 0016 open
    question 7 asks whether to follow a source that measures from the basin bottom).

    Args:
        sprue_bottom_area_m2: ``A_bottom``: the choke in an unpressurized system, otherwise
            the ratio's sprue area.
        metal_level_to_sprue_top_m: ``h_top``, from the metal level to the sprue entrance.
        metal_level_to_sprue_bottom_m: ``h_bottom``, from the metal level to the sprue
            bottom; larger than ``h_top``.

    Returns:
        ``A_top`` in ``"m2"``. Pure continuity: no warnings and no source keys.

    Raises:
        ValueError: if an input is not a positive finite number, ``h_bottom <= h_top``, or
            the result overflows or underflows.
        TypeError: if an input is not a number.
    """
    bottom_area = _positive(sprue_bottom_area_m2, name="sprue_bottom_area_m2")
    h_top = _positive(metal_level_to_sprue_top_m, name="metal_level_to_sprue_top_m")
    h_bottom = _positive(metal_level_to_sprue_bottom_m, name="metal_level_to_sprue_bottom_m")
    if not h_bottom > h_top:
        bottom_text, top_text = distinct_texts(h_bottom, h_top)
        raise ValueError(
            f"the sprue bottom ({bottom_text} m below the metal level) must lie below the sprue "
            f"entrance ({top_text} m below it)"
        )
    top_area = _computed(bottom_area * math.sqrt(h_bottom / h_top), name="sprue_top_area_m2")
    return Result[float](value=top_area, unit="m2")


# ---------------------------------------------------------------------------
# G6. Flow and ingate velocities
# ---------------------------------------------------------------------------


def pour_flow_m3_per_s(
    poured_mass_kg: float, *, liquid_density_kg_per_m3: float, pour_time_s: float
) -> Result[float]:
    """Return the mean volume flow ``Q = m / (rho_l tau)`` of the pour (``G6``), in m3/s.

    Raises:
        ValueError: if an input is not a positive finite number or ``Q`` overflows or
            underflows.
        TypeError: if an input is not a number.
    """
    mass = _positive(poured_mass_kg, name="poured_mass_kg")
    density = _positive(liquid_density_kg_per_m3, name="liquid_density_kg_per_m3")
    time = _positive(pour_time_s, name="pour_time_s")
    return Result[float](value=_quotient(mass, density * time, name="flow_m3_per_s"), unit="m3/s")


class IngateFlow(BaseModel):
    """Flow and mean velocity at one ingate.

    Attributes:
        area_m2: Ingate area ``A_i``.
        flow_m3_per_s: Volume flow ``Q_i`` through it.
        velocity_m_per_s: ``v_i = Q_i / A_i``.
        exceeds_limit: Whether ``v_i`` is above the velocity limit by more than rounding
            (:data:`INGATE_VELOCITY_RTOL`, relative).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    area_m2: float
    flow_m3_per_s: float
    velocity_m_per_s: float
    exceeds_limit: bool


class IngateVelocities(BaseModel):
    """Flows and velocities at all ingates of a gating system.

    Attributes:
        flow_m3_per_s: Total flow ``Q``; the ingate flows add up to it.
        velocity_limit_m_per_s: The limit the velocities were checked against.
        ingates: One :class:`IngateFlow` per ingate, in the order of the areas given.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    flow_m3_per_s: float
    velocity_limit_m_per_s: float
    ingates: tuple[IngateFlow, ...]


def ingate_velocities(
    flow_m3_per_s: float,
    *,
    ingate_areas_m2: Sequence[float],
    velocity_limit_m_per_s: float,
    velocity_limit_source_keys: SourceKeys,
    velocity_limit_verified: bool,
    flow_split: Sequence[float] | None = None,
) -> Result[IngateVelocities]:
    """Return the flow ``Q_i`` and mean velocity ``v_i = Q_i / A_i`` at every ingate (``G6``).

    The flow is split in proportion to the ingate areas, ``Q_i = Q A_i / sum A_j`` (every
    ingate then has the same velocity), or by the engineer's fractions. A real system does
    not split evenly (see :func:`check_series_runner_split`); a hydraulic network model is
    later work (ADR 0016 section 8).

    The velocity limit depends on the alloy family. For aluminum the literature gives about
    0.5 m/s (TODO(source)); for cast steel and cast irons no verified value exists, so
    the caller states whether the limit it passes is verified.

    A velocity above the limit by no more than the rounding of a mesh volume
    (:data:`INGATE_VELOCITY_RTOL`, relative) counts as at the limit: ``exceeds_limit`` is
    false and there is no warning. The velocity itself is returned as calculated.

    Args:
        flow_m3_per_s: Total flow ``Q``, from :func:`pour_flow_m3_per_s`.
        ingate_areas_m2: Area of each ingate, from 1 to :data:`MAX_COUNT` of them.
        velocity_limit_m_per_s: The ingate velocity limit.
        velocity_limit_source_keys: Source keys of the limit; ``()`` when it has none.
        velocity_limit_verified: Whether the limit has a verified source for this alloy
            family. ``False`` adds ``unverified_threshold`` when there are source keys; ``True``
            needs them.
        flow_split: Fraction of ``Q`` per ingate, positive and adding up to 1 (within
            :data:`SPLIT_SUM_TOLERANCE`); ``None`` for the area-proportional split.

    Returns:
        :class:`IngateVelocities` in ``"m/s"`` with the limit's source keys and these
        warnings:

        * ``ingate_velocity_exceeded`` on :data:`INGATE_VELOCITY_QUANTITY` for each ingate
          above the limit by more than that rounding (``exceeds_limit``), naming the
          ingate (1-based) and the limit's sources;
        * ``unverified_threshold`` on :data:`VELOCITY_LIMIT_QUANTITY` when the limit has source
          keys and is not verified;
        * ``missing_source`` on :data:`VELOCITY_LIMIT_QUANTITY` without source keys.

    Raises:
        ValueError: if ``Q``, an area or the limit is not a positive finite number, there
            are no areas or more than :data:`MAX_COUNT` of them, the split does not match
            them or does not add up to 1, a source key is invalid, the limit is stated
            verified without source keys, or a flow, a velocity, an area-proportional
            fraction, a split fraction scaled by the sum of the split or the total area
            overflows or underflows.
        TypeError: if an input has the wrong type or the source keys are a string.
    """
    flow = _positive(flow_m3_per_s, name="flow_m3_per_s")
    _reject_text(ingate_areas_m2, name="ingate_areas_m2", items="areas")
    # The count is checked before any area is read or copied, so the limit bounds that
    # work: a sized input by its length, any other iterable by reading one area past it.
    if isinstance(ingate_areas_m2, Sized) and len(ingate_areas_m2) > MAX_COUNT:
        _count(len(ingate_areas_m2), name="len(ingate_areas_m2)")
    raw_areas = tuple(itertools.islice(ingate_areas_m2, MAX_COUNT + 1))
    if not raw_areas:
        raise ValueError("ingate_areas_m2 needs at least one ingate")
    if len(raw_areas) > MAX_COUNT:
        raise ValueError(
            f"len(ingate_areas_m2) is above {MAX_COUNT}, the software limit of the rules on "
            "the number of ingates or filters (MAX_COUNT)"
        )
    areas = tuple(
        _positive(area, name=f"ingate_areas_m2[{index}]") for index, area in enumerate(raw_areas)
    )
    limit = _positive(velocity_limit_m_per_s, name="velocity_limit_m_per_s")
    if not isinstance(velocity_limit_verified, bool):
        raise TypeError("velocity_limit_verified must be a bool")
    keys = check_source_keys(velocity_limit_source_keys, parameter="velocity_limit_m_per_s")
    if velocity_limit_verified and not keys:
        raise ValueError(
            "a verified velocity limit needs source keys: pass the keys of its source, or "
            "velocity_limit_verified=False"
        )
    if flow_split is None:
        total_area = _sum(areas, name="total ingate area")
        # A subnormal share would pass its lost precision on to a flow and a velocity that
        # are normal again.
        fractions = tuple(
            _computed(area / total_area, name=f"fraction of ingate {index + 1}")
            for index, area in enumerate(areas)
        )
    else:
        fractions = _split(flow_split, count=len(areas), name="flow_split")

    valid = ValidityRange(min=0.0, max=limit, unit="m/s")
    sources = ", ".join(keys) if keys else "no source"
    ingates: list[IngateFlow] = []
    warnings: list[RuleWarning] = []
    for index, (area, fraction) in enumerate(zip(areas, fractions, strict=True)):
        ingate_flow = _computed(flow * fraction, name=f"flow of ingate {index + 1}")
        velocity = _computed(ingate_flow / area, name=f"velocity of ingate {index + 1}")
        exceeds = velocity > limit and not math.isclose(
            velocity, limit, rel_tol=INGATE_VELOCITY_RTOL
        )
        ingates.append(
            IngateFlow(
                area_m2=area,
                flow_m3_per_s=ingate_flow,
                velocity_m_per_s=velocity,
                exceeds_limit=exceeds,
            )
        )
        if exceeds:
            velocity_text, limit_text = distinct_texts(velocity, limit)
            warnings.append(
                RuleWarning(
                    code=WarningCode.INGATE_VELOCITY_EXCEEDED,
                    quantity=INGATE_VELOCITY_QUANTITY,
                    value=velocity,
                    valid_range=valid,
                    message=(
                        f"ingate {index + 1} of {len(areas)}: the metal velocity {velocity_text} "
                        f"m/s is above the limit {limit_text} m/s ({sources})"
                    ),
                )
            )
    # Without a source the warning below says all of it.
    if keys and not velocity_limit_verified:
        (limit_text,) = distinct_texts(limit)
        warnings.append(
            RuleWarning(
                code=WarningCode.UNVERIFIED_THRESHOLD,
                quantity=VELOCITY_LIMIT_QUANTITY,
                value=limit,
                message=(
                    f"the ingate velocity limit {limit_text} m/s ({sources}) has no verified "
                    "source for this alloy family; the velocity check has low confidence"
                ),
            )
        )
    if not keys:
        warnings.append(missing_source_warning(quantity=VELOCITY_LIMIT_QUANTITY, value=limit))

    result = IngateVelocities(
        flow_m3_per_s=flow, velocity_limit_m_per_s=limit, ingates=tuple(ingates)
    )
    return Result[IngateVelocities](
        value=result, unit="m/s", warnings=tuple(warnings), source_keys=keys
    )


# ---------------------------------------------------------------------------
# Qualitative layout checks (ADR 0016 section 5)
# ---------------------------------------------------------------------------


def _flag(warning: RuleWarning | None) -> Result[bool]:
    warnings = () if warning is None else (warning,)
    return Result[bool](value=warning is not None, unit="1", warnings=warnings)


def check_velocity_reducer(
    *,
    system_type: SystemType | str,
    filter_position: FilterPosition | str,
    has_vortex_element_or_trap: bool,
) -> Result[bool]:
    """Check that a naturally pressurized system has an element that slows the metal.

    Measurements in molds show that a naturally pressurized system alone does not keep the
    ingate velocity low: a foam filter, a vortex element or a trap is needed before the
    mold cavity (gating literature review: Brůna et al. 2024; Dojka, Jezierski and Campbell
    2018; Papanikolaou et al. 2020; Poweleit et al. 2019).

    Returns:
        ``True`` with a ``no_velocity_reducer`` warning on :data:`VELOCITY_REDUCER_QUANTITY` for
        a naturally pressurized system with no filter and no vortex element or trap;
        otherwise ``False`` without warnings. Unit ``"1"``.

    Raises:
        ValueError: if an enum value is unknown.
        TypeError: if ``has_vortex_element_or_trap`` is not a bool.
    """
    system = _enum(SystemType, system_type, name="system_type")
    position = _enum(FilterPosition, filter_position, name="filter_position")
    if not isinstance(has_vortex_element_or_trap, bool):
        raise TypeError("has_vortex_element_or_trap must be a bool")
    if (
        system is SystemType.NATURALLY_PRESSURIZED
        and position is FilterPosition.NONE
        and not has_vortex_element_or_trap
    ):
        return _flag(
            RuleWarning(
                code=WarningCode.NO_VELOCITY_REDUCER,
                quantity=VELOCITY_REDUCER_QUANTITY,
                message=(
                    "a naturally pressurized gating system without a filter, vortex element "
                    "or trap does not reduce the metal velocity before the mold cavity"
                ),
            )
        )
    return _flag(None)


def check_filter_free_fall(
    *, gating_type: GatingType | str, filter_position: FilterPosition | str
) -> Result[bool]:
    """Check for a filter in a top-gated system, where the metal falls freely behind it.

    Returns:
        ``True`` with a ``filter_free_fall`` warning on :data:`FILTER_POSITION_QUANTITY`
        for a filter in a top-gated system; otherwise ``False``. Unit ``"1"``.

    Raises:
        ValueError: if an enum value is unknown.
    """
    gating = _enum(GatingType, gating_type, name="gating_type")
    position = _enum(FilterPosition, filter_position, name="filter_position")
    if gating is GatingType.TOP and position is not FilterPosition.NONE:
        return _flag(
            RuleWarning(
                code=WarningCode.FILTER_FREE_FALL,
                quantity=FILTER_POSITION_QUANTITY,
                message=(
                    "the filter sits in a top-gated system: the metal falls freely behind it "
                    "into the mold cavity, which undoes the filter's calming of the flow"
                ),
            )
        )
    return _flag(None)


def check_filter_choke(
    *, filter_position: FilterPosition | str, choke: GatingElement | str
) -> Result[bool]:
    """Check that a gating system with a filter keeps its choke at the sprue bottom.

    Filter manufacturers size the filter relative to the choke and require the sprue to
    remain the choke (ADR 0016 section 3).

    Returns:
        ``True`` with a ``filter_requires_sprue_choke`` warning on :data:`CHOKE_QUANTITY`
        for a filter with a choke elsewhere; otherwise ``False``. Unit ``"1"``.

    Raises:
        ValueError: if an enum value is unknown.
    """
    position = _enum(FilterPosition, filter_position, name="filter_position")
    element = _enum(GatingElement, choke, name="choke")
    if position is not FilterPosition.NONE and element is not GatingElement.SPRUE_BOTTOM:
        return _flag(
            RuleWarning(
                code=WarningCode.FILTER_REQUIRES_SPRUE_CHOKE,
                quantity=CHOKE_QUANTITY,
                message=(
                    f"the gating system has a filter but chokes at the {element.value}; with "
                    "a filter the sprue bottom must remain the choke"
                ),
            )
        )
    return _flag(None)


def check_series_runner_split(*, runner_type: RunnerType | str, ingate_count: int) -> Result[bool]:
    """Check for several ingates on a one-side series runner.

    On a runner fed from one end the flow may not split as :func:`ingate_velocities`
    calculates it, by the ingate areas or by an entered flow split, and the velocity of an
    ingate may be underestimated. The rule that the farthest ingate is the fastest has low
    confidence (one source not read, another that does not confirm the order), so the
    warning does not say that it is that one, and says that the confidence is low.

    Returns:
        ``True`` with a ``series_runner_split`` warning on :data:`RUNNER_TYPE_QUANTITY` for
        more than one ingate on a ``series_one_side`` runner; otherwise ``False``. Unit
        ``"1"``.

    Raises:
        ValueError: if the runner type is unknown, or ``ingate_count`` is below 1 or
            above :data:`MAX_COUNT`.
        TypeError: if ``ingate_count`` is not an integer.
    """
    runner = _enum(RunnerType, runner_type, name="runner_type")
    count = _count(ingate_count, name="ingate_count")
    if runner is RunnerType.SERIES_ONE_SIDE and count > 1:
        return _flag(
            RuleWarning(
                code=WarningCode.SERIES_RUNNER_SPLIT,
                quantity=RUNNER_TYPE_QUANTITY,
                value=float(count),
                message=(
                    f"{count} ingates on a runner fed from one side: the flow may not split "
                    "as calculated, and the first or the farthest ingate may be faster than shown "
                    "(a rule of low confidence in the literature)"
                ),
            )
        )
    return _flag(None)


# ---------------------------------------------------------------------------
# G7. Filter area
# ---------------------------------------------------------------------------


class FilterCriterion(StrEnum):
    """The criterion that governs the filter area."""

    CAPACITY = "capacity"
    CHOKE = "choke"


class FilterAreas(BaseModel):
    """Filter face area per filter by both criteria, in m2.

    Attributes:
        from_capacity_m2: ``m / (n f_c)``; ``None`` without a capacity.
        from_choke_m2: ``k A_ch / n``; ``None`` without a ratio ``k``.
        required_m2: The larger of the two, the area each filter needs.
        governing: Which criterion gives ``required_m2`` (on a tie, ``choke``).
        from_capacity_source_keys: Source keys of ``f_c``, behind ``from_capacity_m2``.
        from_choke_source_keys: Source keys of ``k``, behind ``from_choke_m2``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    from_capacity_m2: float | None
    from_choke_m2: float | None
    required_m2: float
    governing: FilterCriterion
    from_capacity_source_keys: SourceKeys
    from_choke_source_keys: SourceKeys


def filter_areas(
    poured_mass_kg: float,
    *,
    filter_count: int,
    choke_area_m2: float,
    capacity_kg_per_m2: float | None = None,
    capacity_source_keys: SourceKeys = (),
    filter_to_choke_ratio: float | None = None,
    filter_to_choke_ratio_source_keys: SourceKeys = (),
) -> Result[FilterAreas]:
    """Return the filter face area per filter by capacity and by the choke (``G7``).

    * Capacity: each of the ``n`` filters passes at most ``f_c`` kilograms of metal per
      square meter of face area, so ``A_f = m / (n f_c)`` (Erbul et al. 2017; the SEDEX
      brochure). ``f_c`` comes from the filter manufacturer.
    * Choke: the total filter face area is at least ``k`` times the choke area (STELEX ZR
      for cast steel, SEDEX for cast irons), shared evenly by the filters:
      ``A_f = k A_ch / n``.

    The larger area governs; both are reported. Pass at least one criterion: the capacity
    data cover cast irons, the ratio ``k`` is stated per product family.

    Args:
        poured_mass_kg: Gross poured mass ``m`` through the filters.
        filter_count: Number of filters ``n``, from 1 to :data:`MAX_COUNT`.
        choke_area_m2: ``A_ch``, from :func:`choke_area_m2`.
        capacity_kg_per_m2: ``f_c``; ``None`` to skip this criterion.
        capacity_source_keys: Source keys of ``f_c``; ``()`` when it has none.
        filter_to_choke_ratio: ``k``, dimensionless; ``None`` to skip this criterion.
        filter_to_choke_ratio_source_keys: Source keys of ``k``; ``()`` when it has none.

    Returns:
        :class:`FilterAreas` in ``"m2"``, holding the source keys of each criterion, with
        the source keys of both criteria together and a ``missing_source`` warning on
        :data:`FILTER_CAPACITY_QUANTITY` or :data:`FILTER_TO_CHOKE_RATIO_QUANTITY` for a
        criterion used without source keys.

    Raises:
        ValueError: if neither criterion is given, source keys are given for a criterion
            that is not, an input is not a positive finite number, ``filter_count`` is
            below 1 or above :data:`MAX_COUNT`, a source key is invalid, or an area
            overflows or underflows.
        TypeError: if an input has the wrong type or source keys are a string.
    """
    mass = _positive(poured_mass_kg, name="poured_mass_kg")
    count = _count(filter_count, name="filter_count")
    choke_area = _positive(choke_area_m2, name="choke_area_m2")
    capacity_keys = check_source_keys(capacity_source_keys, parameter="capacity_kg_per_m2")
    ratio_keys = check_source_keys(
        filter_to_choke_ratio_source_keys, parameter="filter_to_choke_ratio"
    )
    if capacity_kg_per_m2 is None and filter_to_choke_ratio is None:
        raise ValueError("pass capacity_kg_per_m2, filter_to_choke_ratio or both")
    if capacity_kg_per_m2 is None and capacity_keys:
        raise ValueError("capacity_source_keys given without capacity_kg_per_m2")
    if filter_to_choke_ratio is None and ratio_keys:
        raise ValueError("filter_to_choke_ratio_source_keys given without filter_to_choke_ratio")

    warnings: list[RuleWarning] = []
    from_capacity: float | None = None
    if capacity_kg_per_m2 is not None:
        capacity = _positive(capacity_kg_per_m2, name="capacity_kg_per_m2")
        from_capacity = _quotient(mass, count * capacity, name="from_capacity_m2")
        if not capacity_keys:
            warnings.append(
                missing_source_warning(quantity=FILTER_CAPACITY_QUANTITY, value=capacity)
            )
    from_choke: float | None = None
    if filter_to_choke_ratio is not None:
        ratio = _positive(filter_to_choke_ratio, name="filter_to_choke_ratio")
        from_choke = _computed(ratio * choke_area / count, name="from_choke_m2")
        if not ratio_keys:
            warnings.append(
                missing_source_warning(quantity=FILTER_TO_CHOKE_RATIO_QUANTITY, value=ratio)
            )

    if from_choke is not None and (from_capacity is None or from_choke >= from_capacity):
        required, governing = from_choke, FilterCriterion.CHOKE
    else:
        assert from_capacity is not None
        required, governing = from_capacity, FilterCriterion.CAPACITY
    areas = FilterAreas(
        from_capacity_m2=from_capacity,
        from_choke_m2=from_choke,
        required_m2=required,
        governing=governing,
        from_capacity_source_keys=capacity_keys,
        from_choke_source_keys=ratio_keys,
    )
    return Result[FilterAreas](
        value=areas,
        unit="m2",
        warnings=tuple(warnings),
        source_keys=_merge(capacity_keys, ratio_keys),
    )


# ---------------------------------------------------------------------------
# G8, G9. Per-pour inversions for calibration (ADR 0017 section 6)
# ---------------------------------------------------------------------------


def loss_coefficient_from_pour(
    poured_mass_kg: float,
    *,
    liquid_density_kg_per_m3: float,
    choke_area_m2: float,
    pour_time_s: float,
    effective_head_m: float,
    gravity_m_per_s2: float,
    gravity_source_keys: SourceKeys,
) -> Result[float]:
    """Return the loss coefficient of one measured pour, ``mu_i`` (``G8``).

    ``G3`` solved for ``mu``: ``mu_i = m / (rho_l A_ch t sqrt(2 g H_eff))``. Calibration
    (ADR 0017 section 6) excludes a pour whose ``mu_i`` is outside ``(0, 1]`` and lists it,
    so such a value is returned with a warning, not rejected.

    The bound ``mu_i <= 1`` is strict: there is no tolerance for floating-point rounding. A
    pour exactly at ``mu = 1`` can therefore be flagged, because the division can round to
    the next float above 1 (1.0000000000000002), and :func:`choke_area_m2` rejects that
    value.

    Args:
        poured_mass_kg: Gross poured mass ``m`` of the pour.
        liquid_density_kg_per_m3: ``rho_l`` at the pouring temperature.
        choke_area_m2: The choke area of the gating system that was poured.
        pour_time_s: The measured pour time ``t``.
        effective_head_m: ``H_eff`` of the pour, from :func:`effective_head_m`.
        gravity_m_per_s2: ``g``.
        gravity_source_keys: Source keys of ``g``; ``()`` when it has none.

    Returns:
        ``mu_i`` in ``"1"`` with the source keys of ``g``, an ``out_of_range`` warning on
        :data:`LOSS_COEFFICIENT_QUANTITY` when ``mu_i > 1``, and a ``missing_source``
        warning on :data:`GRAVITY_QUANTITY` without source keys of ``g``.

    Raises:
        ValueError: if an input is not a positive finite number, a source key is invalid,
            or ``mu_i`` or a partial product of its denominator (``rho_l A_ch``,
            ``rho_l A_ch t``) overflows or underflows.
        TypeError: if an input is not a number or the source keys are a string.
    """
    mass = _positive(poured_mass_kg, name="poured_mass_kg")
    density = _positive(liquid_density_kg_per_m3, name="liquid_density_kg_per_m3")
    area = _positive(choke_area_m2, name="choke_area_m2")
    time = _positive(pour_time_s, name="pour_time_s")
    head = _positive(effective_head_m, name="effective_head_m")
    gravity = _positive(gravity_m_per_s2, name="gravity_m_per_s2")
    gravity_keys = check_source_keys(gravity_source_keys, parameter="gravity_m_per_s2")

    speed = _torricelli_speed_m_per_s(gravity, head)
    denominator = _denominator(
        ("rho_l", density),
        ("A_ch", area),
        ("t", time),
        ("sqrt(2 g H)", speed),
        name="loss_coefficient",
    )
    mu = _quotient(mass, denominator, name="loss_coefficient")
    warnings: list[RuleWarning] = []
    limit_warning = LOSS_COEFFICIENT_LIMITS.check(mu, quantity=LOSS_COEFFICIENT_QUANTITY)
    if limit_warning is not None:
        warnings.append(
            limit_warning.model_copy(
                update={
                    "message": (
                        f"{limit_warning.message}: the pour is faster than the free fall from "
                        "the effective head, so its data are inconsistent; exclude the pour"
                    )
                }
            )
        )
    if not gravity_keys:
        warnings.append(missing_source_warning(quantity=GRAVITY_QUANTITY, value=gravity))
    return Result[float](value=mu, unit="1", warnings=tuple(warnings), source_keys=gravity_keys)


class PourTimeCoefficient(BaseModel):
    """A pour time coefficient ``s`` with the mass basis it is stated for.

    Attributes:
        coefficient_s_per_sqrt_kg: ``s`` in s/kg^0.5, the unit of the result.
        mass_basis: The mass basis of the mass it was computed from.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    coefficient_s_per_sqrt_kg: float
    mass_basis: MassBasis


def pour_time_coefficient_from_pour(
    mass_kg: float, *, pour_time_s: float, mass_basis: MassBasis | str
) -> Result[PourTimeCoefficient]:
    """Return the pour time coefficient of one measured pour, ``s_i = t_i / sqrt(m_i)``.

    ``G9``: ``G2`` solved for ``s`` (ADR 0017 section 6). The coefficient keeps the mass
    basis of its mass, so that calibration groups pours by it.

    Args:
        mass_kg: Mass ``m_i`` of the pour on the basis ``mass_basis``.
        pour_time_s: The measured pour time ``t_i``.
        mass_basis: What ``mass_kg`` is: ``casting`` or ``gross_poured``.

    Returns:
        A :class:`PourTimeCoefficient` with ``s_i`` and its mass basis, in ``"s/kg^0.5"``:
        the half exponent of ADR 0016 section 2, the unit of the ``s`` parameter of
        :func:`pour_time_sqrt_mass_s` and of a foundry profile (ADR 0017), so a calibrated
        ``s`` goes back into ``G2`` as it is. No warnings and no source keys.

    Raises:
        ValueError: if an input is not a positive finite number, the mass basis is
            unknown, or ``s_i`` overflows or underflows.
        TypeError: if an input is not a number.
    """
    mass = _positive(mass_kg, name="mass_kg")
    time = _positive(pour_time_s, name="pour_time_s")
    basis = _enum(MassBasis, mass_basis, name="mass_basis")
    coefficient = _quotient(time, math.sqrt(mass), name="coefficient_s_per_sqrt_kg")
    return Result[PourTimeCoefficient](
        value=PourTimeCoefficient(coefficient_s_per_sqrt_kg=coefficient, mass_basis=basis),
        unit="s/kg^0.5",
    )
