"""Calibration statistics for the loss coefficient and the pour time coefficient (ADR 0017).

A foundry fits the choke loss coefficient ``mu`` and the pour time coefficient ``s`` of the
square-root pour time form ``t = s * sqrt(m)`` from its own measured pours (ADR 0017
section 6). The per-pour inversions are pure rules in :mod:`mrfoundry.rules.gating`:
``loss_coefficient_from_pour`` gives ``mu_i`` and ``pour_time_coefficient_from_pour`` gives
``s_i``. This module holds only the statistics over a sample of pours and takes plain
sequences of floats: it imports no rules, because analysis and rules are independent
siblings in the layers contract. The workflow composes loading, the inversions and these
statistics.

Loss coefficient
----------------

:func:`calibrate_loss_coefficient` takes the ``mu_i`` of the pours with their gross poured
masses and effective heads. A ``mu_i`` outside ``(0, 1]`` (:data:`LOSS_COEFFICIENT_BOUNDS`)
means inconsistent pour data, and a subnormal ``mu_i`` (positive but below the smallest
normal float) has lost precision: the pour is excluded, listed in
:attr:`LossCoefficientCalibration.excluded` and reported by an ``out_of_range`` warning
(rule 11 in AGENTS.md), never dropped silently. The calibrated ``mu`` is the mean of the
remaining ``mu_i``; their spread is the sample standard deviation, minimum and maximum.

``mu_i = m / (rho A t sqrt(2 g H_eff))`` belongs to the method its effective head was obtained
with. The caller may give the method of each pour
(:attr:`mrfoundry.core.profile.PourRecord.effective_head_method`); the calibration records the
one method of the kept pours, for ``effective_head_method`` of the profile parameter. Kept pours
that mix methods are all used, but no method is recorded and an ``out_of_range`` warning says so.

Pour time coefficient
---------------------

:func:`calibrate_pour_time_coefficient` takes the measured pour times ``t_i`` and the
masses ``m_i``. The calibrated ``s`` is the least-squares fit of ``t = s * sqrt(m)``
through the origin, which minimizes ``sum((t_i - s * sqrt(m_i))^2)``::

    s = sum(t_i * sqrt(m_i)) / sum(m_i)

in s/kg^0.5. The spread is that of the per-pour ``s_i = t_i / sqrt(m_i)``. All the pours
of one fit must state their mass on the same basis (casting or gross poured mass, ADR 0016
section 2). The fit takes that basis as ``mass_basis`` and states it in its result, as ADR
0017 section 6 requires of every fit of ``s``; grouping the pours by mass basis and by their
``applies_to`` keys is the caller's job. For a profile parameter, of ``mu`` or of ``s``, the
caller picks the pours with :func:`mrfoundry.core.profile_check.pour_mismatches`: a pour
counts when it returns no reason, so the fit uses the same pours that the profile checker
counts in ``sample_count``.

Sample size and input domain
----------------------------

Every calibration needs at least :data:`MIN_SAMPLE_COUNT` pours after exclusions, the
fewest that have a sample standard deviation. Every calibration reports the input domain
of the pours it used: the span of their masses and effective heads, which a profile entry
records as its ``input_domain`` (ADR 0017 section 2). The field names of
:class:`InputDomain` are the ``input_domain`` quantities of :mod:`mrfoundry.core.profile`
(``mass_kg``, ``h_eff_m``).

Inputs
------

The sequences are lists or tuples of Python ``int`` or ``float`` values, one per pour, in the
same order. A positive input must be a normal float: a subnormal one is rejected like a
non-positive one. A bool raises ``TypeError``, and so do a NumPy array and a value of
another number type (a NumPy scalar other than ``np.float64``, a ``Decimal``, a
``Fraction``); convert the numbers with ``list(map(float, values))`` first. The rules' input
check (``mrfoundry.rules.sources.check_finite``) accepts more: any real number
(:class:`numbers.Real`) except a bool, so also an ``np.float32``, an ``np.int64`` or a
``Fraction``.

Nothing here is a physical constant or a number from the literature: the bounds of ``mu``
follow from its definition, the minimum sample count from the definition of the sample
standard deviation.
"""

from __future__ import annotations

import math
import statistics
import sys
from collections import Counter
from collections.abc import Sequence
from typing import Final, get_args

from pydantic import BaseModel, ConfigDict

from mrfoundry.core.profile import (
    SQRT_MASS_COEFFICIENT_UNIT,
    EffectiveHeadMethod,
    MassBasis,
)
from mrfoundry.core.validity import (
    Result,
    RuleWarning,
    ValidityRange,
    WarningCode,
    is_normal_positive,
)

__all__ = [
    "LOSS_COEFFICIENT_BOUNDS",
    "LOSS_COEFFICIENT_QUANTITY",
    "MIN_SAMPLE_COUNT",
    "POUR_TIME_COEFFICIENT_UNIT",
    "ExcludedPour",
    "InputDomain",
    "LossCoefficientCalibration",
    "PourTimeCoefficientCalibration",
    "SampleSummary",
    "calibrate_loss_coefficient",
    "calibrate_pour_time_coefficient",
    "summarize_sample",
]

MIN_SAMPLE_COUNT: Final = 2
"""Fewest pours a calibration accepts (ADR 0017 section 6): the sample standard deviation
of the spread needs at least two values."""

LOSS_COEFFICIENT_QUANTITY: Final = "loss_coefficient"
"""Quantity of the warning about an excluded pour; the same name as in the gating rules."""

LOSS_COEFFICIENT_BOUNDS: Final = ValidityRange(min=0.0, max=1.0, unit="1")
"""Bounds of ``mu``: a pour is kept when ``0 < mu_i <= 1``. A discharge through the choke
cannot be faster than the free fall from the effective head, so ``mu <= 1``; ``mu = 0``
means no flow. These are the bounds of ``mrfoundry.rules.gating.LOSS_COEFFICIENT_LIMITS``,
repeated here because analysis does not import rules; they follow from the definition of
``mu``, not from a literature value. The lower bound is open, which a closed
:class:`ValidityRange` cannot express, so the check is written out in this module."""

POUR_TIME_COEFFICIENT_UNIT: Final = SQRT_MASS_COEFFICIENT_UNIT
"""Unit of the pour time coefficient ``s``, ``"s/kg^0.5"`` (ADR 0016 section 2); the unit a
profile parameter for ``s`` is stated in."""

_MODEL_CONFIG: Final = ConfigDict(frozen=True, extra="forbid")


class SampleSummary(BaseModel):
    """Summary statistics of a sample of per-pour values, all in one unit.

    ``mean``, ``sample_std``, ``min`` and ``max`` are in the unit of the values, which the
    field names do not carry because one model serves every fit: ``"1"`` (dimensionless)
    in :attr:`LossCoefficientCalibration.spread`, the ``mu_i``, and ``"s/kg^0.5"``
    (:data:`POUR_TIME_COEFFICIENT_UNIT`) in :attr:`PourTimeCoefficientCalibration.spread`,
    the ``s_i``. From :func:`summarize_sample` they are in the unit of the values given.
    ``count`` is a number of values, with no unit.

    Attributes:
        count: Number of values.
        mean: Arithmetic mean.
        sample_std: Sample standard deviation (divisor ``count - 1``).
        min: Smallest value.
        max: Largest value.
    """

    model_config = _MODEL_CONFIG

    count: int
    mean: float
    sample_std: float
    min: float
    max: float


class InputDomain(BaseModel):
    """Span of the pours a calibration used, for a profile entry's ``input_domain``.

    The field names are the ``input_domain`` quantities of a profile entry
    (:data:`mrfoundry.core.profile.INPUT_QUANTITIES`), so a span maps to its key unchanged.

    Attributes:
        mass_kg: Smallest and largest mass of the pours, in kg.
        h_eff_m: Smallest and largest effective head ``H_eff`` of the pours, in m; ``None``
            when the caller gave no heads.
    """

    model_config = _MODEL_CONFIG

    mass_kg: ValidityRange
    h_eff_m: ValidityRange | None


class ExcludedPour(BaseModel):
    """A pour left out of the loss coefficient calibration.

    Attributes:
        index: Position of the pour in the input sequences.
        loss_coefficient: Its ``mu_i``, outside ``(0, 1]`` or subnormal.
    """

    model_config = _MODEL_CONFIG

    index: int
    loss_coefficient: float


class LossCoefficientCalibration(BaseModel):
    """The calibrated loss coefficient (:func:`calibrate_loss_coefficient`).

    The unit of its :class:`~mrfoundry.core.validity.Result`, ``"1"``, is the unit of the
    primary quantity, ``loss_coefficient``; every field carries its own unit: the ``mu``
    values (``loss_coefficient``, the ``spread`` statistics and
    :attr:`ExcludedPour.loss_coefficient`) are dimensionless, and each span of
    ``input_domain`` states its unit (kg, m) in :attr:`ValidityRange.unit
    <mrfoundry.core.validity.ValidityRange.unit>`.

    Attributes:
        loss_coefficient: The calibrated ``mu``, the mean of the kept ``mu_i``.
        spread: Summary of the kept ``mu_i``, dimensionless; ``spread.count`` is the
            sample count.
        input_domain: Span of the gross poured masses and effective heads of the kept pours.
        excluded: The pours whose ``mu_i`` is outside ``(0, 1]`` or subnormal, in input
            order.
        effective_head_method: The method the effective heads of the kept pours were obtained
            with; ``None`` when the caller did not give the methods or the pours mix them.
    """

    model_config = _MODEL_CONFIG

    loss_coefficient: float
    spread: SampleSummary
    input_domain: InputDomain
    excluded: tuple[ExcludedPour, ...]
    effective_head_method: EffectiveHeadMethod | None = None


class PourTimeCoefficientCalibration(BaseModel):
    """The calibrated pour time coefficient (:func:`calibrate_pour_time_coefficient`).

    The unit of its :class:`~mrfoundry.core.validity.Result`, ``"s/kg^0.5"``, is the unit
    of the primary quantity, ``coefficient_s_per_sqrt_kg``; every field carries its own
    unit: the ``spread`` statistics are in s/kg^0.5 too, and each span of ``input_domain``
    states its unit (kg, m) in :attr:`ValidityRange.unit
    <mrfoundry.core.validity.ValidityRange.unit>`.

    Attributes:
        coefficient_s_per_sqrt_kg: The calibrated ``s``, the least-squares fit of
            ``t = s * sqrt(m)`` through the origin.
        spread: Summary of the per-pour ``s_i = t_i / sqrt(m_i)``, in s/kg^0.5;
            ``spread.count`` is the sample count.
        input_domain: Span of the masses (and effective heads, if given) of the pours.
        mass_basis: Which mass the fit is for, ``"casting"`` or ``"gross_poured"``.
    """

    model_config = _MODEL_CONFIG

    coefficient_s_per_sqrt_kg: float
    spread: SampleSummary
    input_domain: InputDomain
    mass_basis: MassBasis


# ---------------------------------------------------------------------------
# Input checks
# ---------------------------------------------------------------------------


def _finite(value: object, *, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(f"{name} = {value} is not a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} = {value} is not a finite number")
    return number


def _not_subnormal(number: float, *, name: str) -> float:
    # number is finite and positive here.
    if not is_normal_positive(number):
        raise ValueError(
            f"{name} = {number} must be a normal float, not subnormal (below the smallest "
            "normal float, so it has lost precision)"
        )
    return number


def _positive(value: object, *, name: str) -> float:
    number = _finite(value, name=name)
    if number <= 0.0:
        raise ValueError(f"{name} = {value} must be positive")
    return _not_subnormal(number, name=name)


def _sequence(values: Sequence[float], *, name: str) -> Sequence[float]:
    # A byte buffer is a sequence of its bytes, not of numbers (#1610).
    if isinstance(values, str | bytes | bytearray | memoryview) or not isinstance(values, Sequence):
        raise TypeError(f"{name} must be a sequence of numbers, got {type(values).__name__}")
    return values


def _positives(values: Sequence[float], *, name: str) -> list[float]:
    return [
        _positive(value, name=f"{name}[{index}]")
        for index, value in enumerate(_sequence(values, name=name))
    ]


def _same_length(count: int, values: Sequence[object], *, name: str, reference: str) -> None:
    if len(values) != count:
        raise ValueError(
            f"{name} has {len(values)} values, but {reference} has {count}: give one per pour"
        )


def _enough(count: int, *, name: str, excluded: int = 0) -> None:
    if count < MIN_SAMPLE_COUNT:
        detail = f" after excluding {excluded} pour(s)" if excluded else ""
        raise ValueError(
            f"{name} has {count} pour(s){detail}; a calibration needs at least {MIN_SAMPLE_COUNT}"
        )


def _head_methods(values: Sequence[EffectiveHeadMethod]) -> Sequence[EffectiveHeadMethod]:
    name, known = "effective_head_methods", get_args(EffectiveHeadMethod)
    if isinstance(values, str | bytes | bytearray | memoryview) or not isinstance(values, Sequence):
        raise TypeError(f"{name} must be a sequence of methods, got {type(values).__name__}")
    for index, value in enumerate(values):
        if value not in known:
            raise ValueError(f"{name}[{index}] = {value!r} is not one of {', '.join(known)}")
    return values


def _head_method_warning(methods: Sequence[EffectiveHeadMethod]) -> RuleWarning | None:
    """The warning about kept pours that do not share one known effective-head method."""
    counts = Counter(methods)
    if len(counts) > 1:
        listed = ", ".join(f"{method}: {count} pour(s)" for method, count in counts.items())
        message = (
            f"the pours of {LOSS_COEFFICIENT_QUANTITY} mix effective-head methods ({listed}); a "
            "loss coefficient belongs to one method, so none is recorded"
        )
    elif "other" in counts:
        message = (
            f"the pours of {LOSS_COEFFICIENT_QUANTITY} have the effective-head method 'other', "
            "which does not say which method it is, so it was not checked that they share one"
        )
    else:
        return None
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE, quantity=LOSS_COEFFICIENT_QUANTITY, message=message
    )


def _computed(value: float, *, name: str) -> float:
    # With positive finite inputs every computed value is positive and finite in exact
    # arithmetic. Only inputs at the edges of the float range overflow to inf, underflow
    # to zero, or give a subnormal float (a nonzero value below the smallest normal float,
    # which has lost precision); never return that.
    if is_normal_positive(value):
        return value
    raise ValueError(
        f"{name} = {value} is outside the normal floating-point range: the inputs are too "
        "large or too small to compute it"
    )


def _sum(values: Sequence[float], *, name: str) -> float:
    try:
        total = math.fsum(values)
    except OverflowError:  # finite parts adding up beyond the float range
        total = math.inf
    return _computed(total, name=name)


def _span(values: Sequence[float], *, unit: str) -> ValidityRange:
    return ValidityRange(min=min(values), max=max(values), unit=unit)


def _summary(values: Sequence[float]) -> SampleSummary:
    # statistics.mean and statistics.stdev sum exactly, so finite inputs never overflow.
    # The mean lies between the normal values, but the spread of values a few float steps
    # apart near the smallest normal float can be subnormal; zero is a valid spread.
    sample_std = statistics.stdev(values)
    if sample_std != 0.0:
        _computed(sample_std, name="sample_std")
    return SampleSummary(
        count=len(values),
        mean=statistics.mean(values),
        sample_std=sample_std,
        min=min(values),
        max=max(values),
    )


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------


def summarize_sample(values: Sequence[float], *, name: str) -> SampleSummary:
    """Return the count, mean, sample standard deviation, minimum and maximum of ``values``.

    Args:
        values: Positive per-pour values in one unit, e.g. ``mu_i`` or ``s_i``.
        name: Name of the values for error messages.

    Raises:
        ValueError: if a value is not a positive finite number, there are fewer than
            :data:`MIN_SAMPLE_COUNT` values, or their sample standard deviation is a
            subnormal float.
        TypeError: if ``values`` is not a sequence of numbers.
    """
    numbers = _positives(values, name=name)
    _enough(len(numbers), name=name)
    return _summary(numbers)


def calibrate_loss_coefficient(
    loss_coefficients: Sequence[float],
    *,
    poured_masses_kg: Sequence[float],
    effective_heads_m: Sequence[float],
    effective_head_methods: Sequence[EffectiveHeadMethod] | None = None,
) -> Result[LossCoefficientCalibration]:
    """Return the loss coefficient ``mu`` calibrated from the ``mu_i`` of measured pours.

    The sequences hold one value per pour, in the same order. A pour whose ``mu_i`` is
    outside ``(0, 1]`` is excluded from the mean, the spread and the input domain, listed
    in the result and reported by an ``out_of_range`` warning; so is a pour whose ``mu_i``
    is subnormal (positive but below the smallest normal float), which has lost precision.

    Args:
        loss_coefficients: ``mu_i`` of each pour, from the choke formula solved for ``mu``.
        poured_masses_kg: Gross poured mass of each pour, in kg.
        effective_heads_m: Effective head ``H_eff`` of each pour, in m.
        effective_head_methods: The method each effective head was obtained with
            (:data:`mrfoundry.core.profile.EffectiveHeadMethod`), recorded in the result;
            ``None`` when it is not known, so that the result states none.

    Returns:
        The calibration in unit ``"1"`` (the unit of ``mu``; see
        :class:`LossCoefficientCalibration` for the units of the other fields), with one
        ``out_of_range`` warning on :data:`LOSS_COEFFICIENT_QUANTITY` per excluded pour.
        The ``valid_range`` of a warning never contains its value: it is
        :data:`LOSS_COEFFICIENT_BOUNDS` for a ``mu_i`` above 1 and the normal range
        ``[sys.float_info.min, 1]`` for a ``mu_i`` that is not positive or is subnormal.
        One more ``out_of_range`` warning, last and without a value, when the kept pours mix
        effective-head methods or all have ``"other"``, which does not name one.
        No source keys: a calibrated value is sourced by its dataset, which the caller
        records.

    Raises:
        ValueError: if a value is not finite, a mass or head is not positive or is
            subnormal, the sequences differ in length, fewer than
            :data:`MIN_SAMPLE_COUNT` pours remain, the sample standard deviation of the
            kept ``mu_i`` is a subnormal float, or an effective-head method is unknown.
        TypeError: if an argument is not a sequence (of numbers, except the methods).
    """
    name = "loss_coefficients"
    mus = [
        _finite(mu, name=f"{name}[{index}]")
        for index, mu in enumerate(_sequence(loss_coefficients, name=name))
    ]
    masses = _positives(poured_masses_kg, name="poured_masses_kg")
    heads = _positives(effective_heads_m, name="effective_heads_m")
    _same_length(len(mus), masses, name="poured_masses_kg", reference=name)
    _same_length(len(mus), heads, name="effective_heads_m", reference=name)
    methods = None
    if effective_head_methods is not None:
        methods = _head_methods(effective_head_methods)
        _same_length(len(mus), methods, name="effective_head_methods", reference=name)

    bounds = LOSS_COEFFICIENT_BOUNDS

    def within_bounds(mu: float) -> bool:
        return bounds.min < mu <= bounds.max

    def why_excluded(mu: float) -> str:
        if within_bounds(mu):
            # Inside (0, 1] but subnormal.
            return "is subnormal (below the smallest normal float), so it has lost precision"
        return f"is outside ({bounds.min}, {bounds.max}], so its data are inconsistent"

    def is_kept(mu: float) -> bool:
        return within_bounds(mu) and is_normal_positive(mu)

    def valid_range(mu: float) -> ValidityRange:
        # The range a warning reports must not contain the value it reports. A mu_i above
        # the upper bound lies outside the closed bounds. A mu_i <= 0 or a subnormal one
        # lies inside them, because a closed ValidityRange cannot express the open lower
        # bound: report the normal range [smallest normal float, 1] it lies outside.
        # sys.float_info.min is the smallest normal float, a property of the float type,
        # not a physical constant.
        if mu <= bounds.max:
            return ValidityRange(min=sys.float_info.min, max=bounds.max, unit=bounds.unit)
        return bounds

    kept = [index for index, mu in enumerate(mus) if is_kept(mu)]
    excluded = tuple(
        ExcludedPour(index=index, loss_coefficient=mu)
        for index, mu in enumerate(mus)
        if not is_kept(mu)
    )
    _enough(len(kept), name=name, excluded=len(excluded))

    warnings = tuple(
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=LOSS_COEFFICIENT_QUANTITY,
            value=pour.loss_coefficient,
            valid_range=valid_range(pour.loss_coefficient),
            message=(
                f"pour {pour.index}: {LOSS_COEFFICIENT_QUANTITY} = {pour.loss_coefficient} "
                f"{why_excluded(pour.loss_coefficient)}; the pour is excluded from the "
                "calibration"
            ),
        )
        for pour in excluded
    )
    head_method = None
    if methods is not None:
        kept_methods = [methods[index] for index in kept]
        if len(set(kept_methods)) == 1:
            head_method = kept_methods[0]
        method_warning = _head_method_warning(kept_methods)
        if method_warning is not None:
            warnings = (*warnings, method_warning)
    spread = _summary([mus[index] for index in kept])
    calibration = LossCoefficientCalibration(
        loss_coefficient=spread.mean,
        spread=spread,
        input_domain=InputDomain(
            mass_kg=_span([masses[index] for index in kept], unit="kg"),
            h_eff_m=_span([heads[index] for index in kept], unit="m"),
        ),
        excluded=excluded,
        effective_head_method=head_method,
    )
    return Result[LossCoefficientCalibration](value=calibration, unit="1", warnings=warnings)


def calibrate_pour_time_coefficient(
    pour_times_s: Sequence[float],
    *,
    masses_kg: Sequence[float],
    mass_basis: MassBasis,
    effective_heads_m: Sequence[float] | None = None,
) -> Result[PourTimeCoefficientCalibration]:
    """Return the pour time coefficient ``s`` fitted to measured pours.

    ``s = sum(t_i * sqrt(m_i)) / sum(m_i)``, the least-squares fit of ``t = s * sqrt(m)``
    through the origin. The sequences hold one value per pour, in the same order, and all
    masses must be on ``mass_basis``.

    Args:
        pour_times_s: Measured pour time ``t_i`` of each pour, in s.
        masses_kg: Mass ``m_i`` of each pour on ``mass_basis``, in kg.
        mass_basis: Which mass ``masses_kg`` holds, ``"casting"`` or ``"gross_poured"``
            (ADR 0016 section 2); stated in the result.
        effective_heads_m: Effective head ``H_eff`` of each pour, in m, to report its span
            in the input domain; ``None`` to leave the head span out.

    Returns:
        The calibration in unit ``"s/kg^0.5"``. No warnings and no source keys.

    Raises:
        ValueError: if a value is not a positive finite number, the sequences differ in
            length, there are fewer than :data:`MIN_SAMPLE_COUNT` pours, or a computed
            value is outside the normal floating-point range, or ``mass_basis`` is not a mass basis.
        TypeError: if an argument is not a sequence of numbers.
    """
    if mass_basis not in get_args(MassBasis):
        raise ValueError(
            f"mass_basis {mass_basis!r} is not one of {', '.join(get_args(MassBasis))}"
        )
    name = "pour_times_s"
    times = _positives(pour_times_s, name=name)
    masses = _positives(masses_kg, name="masses_kg")
    _same_length(len(times), masses, name="masses_kg", reference=name)
    heads = None
    if effective_heads_m is not None:
        heads = _positives(effective_heads_m, name="effective_heads_m")
        _same_length(len(times), heads, name="effective_heads_m", reference=name)
    _enough(len(times), name=name)

    roots = [math.sqrt(mass) for mass in masses]
    coefficients = [
        _computed(time / root, name=f"pour_time_coefficient[{index}]")
        for index, (time, root) in enumerate(zip(times, roots, strict=True))
    ]
    # A product t_i sqrt(m_i) that underflows to a subnormal float has lost precision
    # that the sum would hide; check each one.
    numerator = _sum(
        [
            _computed(time * root, name=f"t_i * sqrt(m_i)[{index}]")
            for index, (time, root) in enumerate(zip(times, roots, strict=True))
        ],
        name="sum of t_i * sqrt(m_i)",
    )
    denominator = _sum(masses, name="sum of m_i")
    fitted = _computed(numerator / denominator, name="coefficient_s_per_sqrt_kg")

    calibration = PourTimeCoefficientCalibration(
        coefficient_s_per_sqrt_kg=fitted,
        spread=_summary(coefficients),
        input_domain=InputDomain(
            mass_kg=_span(masses, unit="kg"),
            h_eff_m=None if heads is None else _span(heads, unit="m"),
        ),
        mass_basis=mass_basis,
    )
    return Result[PourTimeCoefficientCalibration](
        value=calibration, unit=POUR_TIME_COEFFICIENT_UNIT
    )
