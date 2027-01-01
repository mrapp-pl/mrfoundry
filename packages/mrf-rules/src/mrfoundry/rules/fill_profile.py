"""Effective head from the real shape of the casting (ADR 0016).

The effective head of :func:`mrfoundry.rules.gating.effective_head_m` (``G1``) knows two
heights of the casting, ``P`` and ``C``. The pour time also depends on how the volume is
spread over the height. :func:`effective_head_from_fill_profile` takes that from a *fill
volume profile*: the volume of the casting below a series of levels, as
``mrfoundry.analysis.fill_profile`` computes it from the surface mesh. ``G1`` is unchanged,
and its value and this one can be compared. Both go into the choke formula ``G3``
(:func:`mrfoundry.rules.gating.choke_area_m2`) in the same way, but a loss coefficient ``mu``
calibrated with one definition of the effective head belongs to that definition.

Model
-----

The flow through the choke is the quasi-steady one of ``G3``, at every moment of the pour::

    dV/dt = mu A_ch sqrt(2 g h)

``h = H`` while the metal is at or below the gate level, and ``h = H - z`` while it is at the
height ``z`` above it. In a layer with a constant cross-section from ``z_i`` to ``z_i+1`` that
holds the volume ``dV_i``, ``dt = dV / (mu A_ch sqrt(2 g h))`` integrates exactly. With ``S``
the cross-section, so ``dV_i = S (h_i - h_i+1)``::

    S int dh / sqrt(h) = 2 S (sqrt(h_i) - sqrt(h_i+1)) = 2 dV_i / (sqrt(h_i) + sqrt(h_i+1))

The last form, with the sum of the roots, is the one computed: it loses no digits in a thin
layer and stays finite when the metal level is the top of the layer (``h_i+1 = 0``). The
effective head is the constant head that fills the same volume ``V`` in the same time::

    H_eff = (V / sum_i 2 dV_i / (sqrt(h_i) + sqrt(h_i+1)))^2

The layers are cut at the gate level and at the metal level here, so the profile needs no
level there. A cut divides the volume of the layer in proportion to the height, the same
assumption of a constant cross-section inside a layer.

Limits of the model
-------------------

The metal level in the pouring basin and ``mu`` are constant during the pour, and the metal
surface in the casting is level. The inertia of the metal, freezing, gas back pressure and
the time to fill the gating system are left out. The formula is checked against closed forms
and an ODE solution of the same model, which proves the mathematics only: it is **not
validated against measured pours**.
"""

import itertools
import math
from collections.abc import Iterable, Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

from mrfoundry.core.limit_text import distinct_texts
from mrfoundry.core.units import m_to_mm
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode
from mrfoundry.rules.gating import (
    HEAD_QUANTITY,
    MAX_COUNT,
    _computed,
    _not_subnormal,
    _positive,
    _reject_text,
    _sum,
)
from mrfoundry.rules.sources import check_finite

__all__ = [
    "MIN_LEVELS",
    "FillProfileHead",
    "effective_head_from_fill_profile",
]

MIN_LEVELS: Final = 2
"""Fewest levels of a fill volume profile: the bottom and the top of one layer."""


class FillProfileHead(BaseModel):
    """Effective head of a casting from its fill volume profile, and what fills.

    When the metal level is below the top of the casting, every field is that of the part
    that fills.

    Attributes:
        effective_head_m: ``H_eff``, the constant head that fills the same volume in the same
            time through the same choke. In ``(0, H]``.
        filled_volume_fraction: The volume that fills over the volume of the casting, in
            ``(0, 1]``.
        level_reached_above_gate_m: The highest level the metal reaches in the casting,
            relative to the reference gate level: the top of the casting, or the metal level
            when that is lower.
        peak_to_mean_flow_ratio: The largest volume flow during the pour over the mean flow
            (the volume that fills over the pour time), at least 1. The flow is largest when
            the first metal enters the casting, so this is ``sqrt(h_1 / H_eff)`` with ``h_1``
            the head at that moment: ``H`` when the casting reaches down to the gate level or
            below it, and less when all of it lies above.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    effective_head_m: float
    filled_volume_fraction: float
    level_reached_above_gate_m: float
    peak_to_mean_flow_ratio: float


def _numbers(values: Iterable[float], *, name: str) -> tuple[float, ...]:
    """Return a sequence input as Python floats, reading at most one item past the limit."""
    _reject_text(values, name=name, items="numbers")
    items = tuple(itertools.islice(values, MAX_COUNT + 1))
    if len(items) < MIN_LEVELS:
        raise ValueError(f"{name} has {len(items)} values, fewer than {MIN_LEVELS}")
    if len(items) > MAX_COUNT:
        raise ValueError(
            f"{name} has more than {MAX_COUNT} values, the software limit of the rules (MAX_COUNT)"
        )
    numbers = []
    for index, item in enumerate(items):
        item_name = f"{name}[{index}]"
        number = check_finite(item, name=item_name)
        numbers.append(number if number == 0.0 else _not_subnormal(number, name=item_name))
    return tuple(numbers)


def _levels(values: Sequence[float]) -> tuple[float, ...]:
    levels = _numbers(values, name="levels_above_gate_m")
    for index, (lower, upper) in enumerate(itertools.pairwise(levels), start=1):
        if not lower < upper:
            raise ValueError(
                f"levels_above_gate_m must increase, but levels_above_gate_m[{index}] = {upper} "
                f"is not above the level before it, {lower}"
            )
        _computed(upper - lower, name=f"the layer below levels_above_gate_m[{index}]")
    return levels


def _volumes(values: Sequence[float], *, count: int) -> tuple[float, ...]:
    volumes = _numbers(values, name="cumulative_volumes_m3")
    if len(volumes) != count:
        raise ValueError(f"cumulative_volumes_m3 has {len(volumes)} values for {count} levels")
    for index, volume in enumerate(volumes):
        if volume < 0.0:
            raise ValueError(f"cumulative_volumes_m3[{index}] = {volume} must not be negative")
    if volumes[0] != 0.0:
        raise ValueError(
            f"cumulative_volumes_m3[0] = {volumes[0]} must be 0: the profile starts at the "
            "bottom of the casting, and the levels of the volume below its first level are "
            "not known"
        )
    for index, (lower, upper) in enumerate(itertools.pairwise(volumes), start=1):
        if upper < lower:
            raise ValueError(
                f"cumulative_volumes_m3 must not decrease, but cumulative_volumes_m3[{index}] = "
                f"{upper} is below the volume before it, {lower}"
            )
    if volumes[-1] == 0.0:
        raise ValueError("the cumulative volumes are all 0: the casting has no volume")
    return volumes


def effective_head_from_fill_profile(
    head_m: float,
    *,
    levels_above_gate_m: Sequence[float],
    cumulative_volumes_m3: Sequence[float],
) -> Result[FillProfileHead]:
    """Return the effective head of a casting with a given fill volume profile.

    The head is the one that gives, with the choke formula ``G3``, the pour time of the
    quasi-steady flow through the choke with a constant metal level and a constant ``mu``
    (module docstring). It is not validated against measured pours. For a casting with a
    constant cross-section it is exact with a single layer; for any other shape its accuracy
    depends on the number of layers, which the caller chooses.

    A metal level below the top of the casting gives a warning and still a result, that of
    the part that fills. There is no result only when no metal reaches the casting. A metal
    level exactly at the top fills the casting in this model, as in ``G1``.

    Args:
        head_m: Metal head ``H``: the metal level above the reference gate level.
        levels_above_gate_m: The levels of the profile relative to the reference gate level,
            negative below it, strictly increasing, from the bottom of the casting to its top
            or above. A level at the gate or at the metal level is allowed but not needed.
        cumulative_volumes_m3: The volume of the casting below each level, starting at 0 and
            never decreasing. A layer without volume (a gap between separate bodies) takes no
            time.

    Returns:
        :class:`FillProfileHead` in ``"m"``, the unit of ``H_eff``. When ``H`` is below the
        top of the casting (the top of the highest layer with a volume), an ``out_of_range``
        warning on :data:`~mrfoundry.rules.gating.HEAD_QUANTITY` names the filled share.
        Pure geometry: no source keys.

    Raises:
        ValueError: if ``H`` is not a positive finite number; there are fewer than
            :data:`MIN_LEVELS` or more than :data:`~mrfoundry.rules.gating.MAX_COUNT` levels,
            or not one volume per level; a level or a volume is not finite or is a nonzero
            subnormal float; the levels do not increase; a volume is negative or below the
            one before it, the first one is not 0 or the last one is; no metal reaches the
            casting; or a computed value is outside the normal floating-point range.
        TypeError: if an input is not a number (a bool is not one), or a sequence input is a
            string or a binary sequence.
    """
    head = _positive(head_m, name="head_m")
    levels = _levels(levels_above_gate_m)
    volumes = _volumes(cumulative_volumes_m3, count=len(levels))

    # Only the layers that hold a volume matter: they set the top and the bottom.
    layers = [
        (lower, upper, volume_above - volume_below)
        for (lower, upper), (volume_below, volume_above) in zip(
            itertools.pairwise(levels), itertools.pairwise(volumes), strict=True
        )
        if volume_above > volume_below
    ]
    bottom, top = layers[0][0], layers[-1][1]
    if head <= bottom:
        head_text, bottom_text = distinct_texts(head, bottom)
        raise ValueError(
            f"the metal head H = {head_text} m does not reach the bottom of the casting, "
            f"{bottom_text} m above the gate level, so no metal reaches the casting"
        )

    # The heads are taken relative to H, so a part that fills at the full head has the weight
    # 1 exactly.
    def relative_root(level: float) -> float:
        return math.sqrt((head - level) / head)

    filled: list[float] = []  # volumes that fill
    slowed: list[float] = []  # the same volumes over their mean relative root of the head
    for lower, upper, volume in layers:
        if lower >= head:
            break
        reached = min(upper, head)
        part = volume if reached == upper else volume * ((head - lower) / (upper - lower))
        filled.append(part)
        # The part of the layer at or below the gate fills at the full head.
        if reached <= 0.0:
            below = part
        elif lower >= 0.0:
            below = 0.0
        else:
            below = part * (-lower / (reached - lower))
        slowed.append(below)
        above = part - below
        if above > 0.0:
            mean_root = (relative_root(max(lower, 0.0)) + relative_root(reached)) / 2.0
            slowed.append(above / mean_root)

    filled_volume = _sum(filled, name="the volume that fills")
    # The fill time over the time at the full head, sqrt(H / H_eff). It is at least 1; only
    # the rounding of a layer cut in two parts can make it smaller.
    time_ratio = max(
        _computed(
            _sum(slowed, name="the fill time") / filled_volume, name="the relative fill time"
        ),
        1.0,
    )
    effective = _computed(head / time_ratio / time_ratio, name="effective_head_m")
    # Exactly 1 when the casting fills: the sum of the rounded layer volumes may differ from
    # the last cumulative volume by a trace.
    share = 1.0
    warnings: tuple[RuleWarning, ...] = ()
    if head < top:
        share = _computed(min(filled_volume / volumes[-1], 1.0), name="filled_volume_fraction")
        head_text, top_text = distinct_texts(m_to_mm(head), m_to_mm(top))
        share_text, _ = distinct_texts(share, 1.0)
        warnings = (
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=HEAD_QUANTITY,
                value=head,
                valid_range=ValidityRange(min=top, max=math.inf, unit="m"),
                message=(
                    f"the metal head H = {head_text} mm is below the top of the casting, "
                    f"{top_text} mm above the gate level, so the casting cannot fill: the share of "
                    f"its volume that fills is {share_text}, and the effective head is that of "
                    "this part"
                ),
            ),
        )
    value = FillProfileHead(
        effective_head_m=effective,
        filled_volume_fraction=share,
        level_reached_above_gate_m=min(head, top),
        peak_to_mean_flow_ratio=max(relative_root(max(bottom, 0.0)) * time_ratio, 1.0),
    )
    return Result[FillProfileHead](value=value, unit="m", warnings=warnings)
