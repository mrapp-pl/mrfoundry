"""Fill volume profile of a casting: its volume below a series of levels (ADR 0016).

The *fill volume profile* says how the volume of the casting is spread over its height along
the mold ``up`` vector. The gating rule
``mrfoundry.rules.fill_profile.effective_head_from_fill_profile`` turns it into an effective
head. This module computes the geometry only and does not import the rules.

Volume below a level
--------------------

The volume below the level ``x`` has a closed form on a closed triangle mesh, so it needs no
voxels. The field ``W = (0, 0, z - x)`` (``z`` along ``up``) has the divergence 1 and is zero
on the cutting plane ``z = x``, so by the divergence theorem the plane adds nothing and only
the part of every triangle below ``x`` counts::

    V(x) = -sum_T n_z F_T(x),    F_T(x) = integral of (x - z) over the part of T below x

with ``n_z`` the component of the outward unit normal along ``up``. For a triangle of area
``A`` whose corners lie at the levels ``a <= b <= c``, with ``m = (a + b + c) / 3``::

    x <= a:       F = 0
    a < x <= b:   F = A (x - a)^3 / (3 (b - a) (c - a))
    b < x < c:    F = A (x - m + (c - x)^3 / (3 (c - b) (c - a)))
    c <= x:       F = A (x - m)

The part below ``x`` is a triangle similar to a corner of ``T`` in the second line; in the
third line ``F`` is the integral over all of ``T`` minus that over the corner above ``x``.

The profile is therefore exact for the surface mesh, to rounding. For a tessellated curved
surface it is the volume of the facets.

Voids, separate bodies and overlaps
-----------------------------------

The surface must be watertight and consistently oriented, and none of its bodies may face inwards
(:func:`~mrfoundry.geometry.surface_mesh.check_surface_mesh`); otherwise volumes would be subtracted
without notice, so the function raises. A void inside a body is subtracted: no metal goes there.
Separate bodies are added, and a gap between them holds no volume. Bodies that overlap (or lie
inside one another) count more than once where they do, as does a body that runs through itself, and
the result carries a ``low_confidence`` warning; merge them in CAD. A void that reaches out of its
body can make the volume fall with the level, which no casting does, and raises too.

Levels
------

The rule takes the cross-section as constant between two levels. So the profile has:

1. ``layer_count`` layers of equal height, a level at the gate, and one at the metal level when
   the caller gives it and it lies inside the casting above the gate;
2. more levels where the error bound below is above 1 %. A layer that needs it is cut at its
   largest horizontal face when that makes at least half of the change of the cross-section in
   it, and in the middle otherwise;
3. levels at the other horizontal faces, those with the largest jump of the cross-section
   first, as far as there is room.

There are at most :data:`MAX_LAYER_COUNT` + 2 levels, whatever the shape. A face is horizontal
when the levels of its corners differ by no more than rounding explains, and an upper and a
lower face of equal area at the same level cancel. The largest error of the effective head was
measured on a sphere, a cone with the point up and one with the point down, with a bottom gate,
against the integral in closed form. ``H`` is the metal level above the gate and ``P`` the top
of the casting:

===========  ==================  ======================
layer_count  H / P from 1.02 up  H / P from 0.5 to 1.02
===========  ==================  ======================
50           0.08 %              0.7 %
100          0.030 %             0.42 %
200          0.008 %             0.15 %
400          0.002 %             0.06 %
800          0.0005 %            0.02 %
===========  ==================  ======================

These shapes need levels of step 2 only with less than 100 layers. A box is exact with any
number of layers. The error of the sphere and the cones falls with the square of the number of
layers, and with its power 1.5 when the metal level lies in the casting or at its top, where the
flow stops.

A shape with a rounded top along a line, such as a shaft or a pipe on its side, has a larger error
when it fills just to its top, because its cross-section grows steeply below the top. This was
measured on a solid lying cylinder with the gate at its bottom and no metal level given, against
the exact integral. From about 160 layers up it needs no levels of step 2, and the error at the
top falls only in proportion to the number of layers:

===========  ==================  ======================
layer_count  H / P from 1.02 up  H / P from 0.5 to 1.02
===========  ==================  ======================
50           0.054 %             0.61 %
100          0.031 %             0.57 %
200          0.013 %             0.53 %
400          0.004 %             0.26 %
800          0.0009 %            0.13 %
===========  ==================  ======================

From 100 layers up the largest errors are those at ``H / P = 1``, where the effective head is too
low. With fewer than 200 layers the error can reach 0.7 % between these layer counts, or just
below the top when the metal level is given. A lying pipe with a thin wall can still have an error
of about 0.6 % at its top or just below it with 400 layers.

Only the layers below the metal level count, so the error grows as it falls: with 400 layers and
the cone with the point down it is 1.6 % at ``H / P = 0.05`` when the caller does not give the
metal level. The default is 400 layers.

A flat part just below the metal level is the hard case. The next table shows the largest error
at the default of 400 layers for a stem that ends in a plate with 2 to 100 times its area and
``C / 2000`` to ``C / 100`` thick, with ``C`` the height of both together and the gate at the
bottom. Nearly flat means that the underside, or the whole plate, rises by ``1e-9 C`` to
``C / 100`` over its width. The last column is what equal layers alone would give:

==========  ===============  ===================  ==================
``H / P``   flat plate       nearly flat plate    equal layers only
==========  ===============  ===================  ==================
1           rounding         0.9 %                161 %
1.001       rounding         0.11 %               23 %
1.01        rounding         0.02 %               2.3 %
1.02        rounding         0.009 %              1.0 %
1.1         rounding         0.0011 %             0.13 %
==========  ===============  ===================  ==================

The nearly flat plates took up to 132 levels more.

Error bound
-----------

Inside a layer the cross-section ``S`` varies by at most ``B``, the projected area of all the
faces in it, both sides counted as positive; this is known from the mesh. With ``r_0 > r_1`` the
square roots of the head at the bottom and at the top of the layer, the fill time of a layer
with a constant cross-section and the same volume is wrong by at most::

    B (r_0 - r_1)^2 / (2 (r_0 + r_1))

up to the factor ``1 / (mu A_ch sqrt(2 g))`` that all the times share. That is the error for the
worst shape: a cross-section that jumps by ``B`` at the level where the root of the head is
``(r_0 + r_1) / 2``. A cross-section that changes evenly gives two thirds of it. With ``e`` the
sum over the layers over the fill time of the profile, the effective head is too high or too low
by at most ``(1 + e)^2 - 1``.

Without a given metal level the largest bound over a series of metal levels counts: the levels of
the profile in the upper half of the casting above the gate, and as far above its top. A metal
level inside the casting is not fully covered by them. One below the upper half is not checked,
and just above a nearly flat plate the effective head can then be several times too high. One
between two levels in the upper half is not checked separately, and the error can be a little
above the limit there. So a caller that knows the metal level gives it, and the bound at that
level alone counts then.

Error bound at a given metal level
----------------------------------

At one metal level ``H`` the bound is a true upper bound, to rounding, because no layer that
counts is cut:

* ``H`` inside the casting is a level of the profile. The volume ``V`` below it is then exact,
  and every layer lies wholly below ``H`` or wholly above it.
* A layer above ``H`` does not fill and adds nothing. With ``H`` above the top, all of them fill.
* In a layer below ``H`` the cross-section changes by ``+dS`` or ``-dS`` at a series of levels,
  and the ``dS`` add up to at most ``B``. The fill time is linear in ``S``, so its error is the
  sum of the errors of these jumps. A jump where the root of the head is ``r`` gives::

      2 dS (r_0 - r) (r - r_1) / (r_0 + r_1)

  which is largest at ``r = (r_0 + r_1) / 2``. Together they give at most the bound above, with
  either sign. This also holds for the layer that ends at the metal level, where ``r_1 = 0`` and
  the bound is ``B r_0 / 2``.
* The fill time ``T`` of the profile is thus wrong by at most ``e T``. The effective head is
  ``(V / T)^2`` up to a common factor. ``V`` is exact, so the head of the profile over the exact
  one is ``(T_exact / T)^2``, at most ``(1 + e)^2``. When it is too low instead, it is so by less
  than ``(1 + e)^2 - 1`` too, because ``1 - (1 - e)^2`` is smaller.

A metal level within rounding of a level of the profile counts as that level. When the profile
has all the levels it can have, the metal level takes the place of the nearest level of the equal
layers. Levels are added for the given metal level first, and for the series when it needs no
more. A metal level at or below the gate, or below the casting, fills nothing: there is no
effective head to check, and the profile and its warning are those without a metal level.

The warning depends on the bound at the given metal level alone. A profile without a warning is
then checked for that level only: do not evaluate it at another metal level, but compute it again
for that one.

For a metal level low in the casting the effective head with the given metal level is not always
closer to the exact one than that from a profile without it, because errors of the cut layer and
of the others can cancel there. It stays within the limit. With 400 layers and ``H / P`` around
0.05 the largest error for the cone with the point down is 0.7 % with the metal level given and
1.6 % without.

The limit of 1 % on the bound is a numerical parameter. On the nearly flat plates above, at
``H / P = 1``, limits of 3 %, 1 % and 0.3 % leave errors of 2.7 %, 0.9 % and 0.3 % and take up
to 464, 533 and 720 levels. When no more levels fit and the bound is still above the limit, the
result carries a ``low_confidence`` warning with the bound (rule 11 in AGENTS.md). It is an upper
bound, so the real error can be much smaller. A lower ``layer_count`` leaves more levels for the
parts that need them.

Limits
------

The profile is geometry. The model that uses it, a quasi-steady flow through the choke with a
constant metal level and a constant ``mu``, treats the metal surface in the casting as one
level and has not been validated against measured pours.
"""

from __future__ import annotations

import operator
from typing import Final, NamedTuple

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pydantic import BaseModel, ConfigDict

from mrfoundry.analysis.gating_inputs import _finite, casting_heights
from mrfoundry.core.units import format_significant
from mrfoundry.core.validity import (
    Result,
    RuleWarning,
    ValidityRange,
    WarningCode,
    is_normal_positive,
)
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.surface_mesh import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarningCode,
    check_surface_mesh,
)

__all__ = [
    "DEFAULT_LAYER_COUNT",
    "FILL_HEAD_ERROR_QUANTITY",
    "FILL_VOLUME_QUANTITY",
    "MAX_LAYER_COUNT",
    "FillVolumeProfile",
    "fill_volume_profile",
]

FILL_VOLUME_QUANTITY: Final = "cumulative_volumes_m3"
"""Quantity of the warning that bodies that overlap or run through themselves count more than once
in the profile."""

FILL_HEAD_ERROR_QUANTITY: Final = "effective_head_error_bound"
"""Quantity of the warning that the levels do not resolve the shape of the casting."""

DEFAULT_LAYER_COUNT: Final = 400
"""Default number of layers of equal height. A numerical parameter, not a physical value: see
"Levels" in the module docstring for the measured error."""

MAX_LAYER_COUNT: Final = 998
"""Largest number of layers. A software limit: with the bottom of the lowest layer and a level
at the gate it gives 1000 levels, the most the gating rule accepts
(``mrfoundry.rules.gating.MAX_COUNT``, not imported here because analysis does not import
rules)."""

_ROUNDING_FRACTION: Final = 1e-9
"""Largest fall of the volume from one level to the next, as a fraction of the total volume,
that is taken as rounding and leveled out. A numerical tolerance, not a physical value: far
above the rounding error of the sums and far below any volume that matters."""


_MAX_LEVELS: Final = MAX_LAYER_COUNT + 2
"""Most levels of a profile, whatever the shape: what the gating rule accepts."""

_HEAD_ERROR_LIMIT: Final = 0.01
"""Bound on the relative error of the effective head above which levels are added, and above
which the profile carries a warning when no more fit. A numerical parameter: see "Error bound"
in the module docstring for its measured effect."""

_FLAT_ROUNDING: Final = 16.0
"""Height difference between the corners of a horizontal triangle that rounding explains, in
units of the float epsilon times the largest coordinate ``s``. Derived with the unit roundoff
``u = eps / 2``: the three products and sums of a level and the rounding of the coordinates
themselves give ``(3 + 1) sqrt(3) u s < 7 u s`` per corner, as much again when the model was
rotated before, so less than ``28 u s = 14 eps s`` for two corners, rounded up."""


class FillVolumeProfile(BaseModel):
    """Volume of the casting below a series of levels (:func:`fill_volume_profile`).

    Attributes:
        reference_level_m: The reference gate level ``L`` along ``up``, as in
            :class:`~mrfoundry.analysis.gating_inputs.CastingHeights`.
        levels_above_gate_m: The levels relative to ``L``, strictly increasing, from the
            bottom of the casting to its top.
        cumulative_volumes_m3: The volume of the casting below each level, from 0 to the
            whole volume, never decreasing.

    The levels are not evenly spaced: see "Levels" in the module docstring.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    reference_level_m: float
    levels_above_gate_m: tuple[float, ...]
    cumulative_volumes_m3: tuple[float, ...]


def _layer_count(value: object) -> int:
    message = f"layer_count must be an integer, got {type(value).__name__}"
    if isinstance(value, bool | np.bool_):
        raise TypeError(message)
    try:
        count = operator.index(value)  # type: ignore[arg-type]
    except TypeError:
        raise TypeError(message) from None
    if not 1 <= count <= MAX_LAYER_COUNT:
        raise ValueError(f"layer_count must be from 1 to {MAX_LAYER_COUNT}")
    return count


def _overlap_warnings(mesh: SurfaceMesh) -> tuple[RuleWarning, ...]:
    """Return the warnings about bodies that overlap or run through themselves; raise when the
    volume has no meaning."""
    problems = [
        warning
        for warning in check_surface_mesh(mesh, source_unit=mesh.source_unit or "m")
        if warning.code is ImportWarningCode.NOT_WATERTIGHT
        or warning.code in VOLUME_UNRELIABLE_CODES
    ]
    counted_twice = (ImportWarningCode.OVERLAPPING_SHELLS, ImportWarningCode.SELF_CROSSING)
    fatal = [w for w in problems if w.code not in counted_twice]
    if fatal:
        details = "; ".join(warning.message for warning in fatal)
        raise ValueError(f"the surface mesh does not enclose the casting volume: {details}")
    return tuple(
        RuleWarning(
            code=WarningCode.LOW_CONFIDENCE,
            quantity=FILL_VOLUME_QUANTITY,
            message=(
                "the fill volume profile adds the bodies and subtracts the voids one by one, so "
                "where they overlap or run through themselves its volumes, and an effective head "
                f"from them, are not those of the casting: {warning.message}"
            ),
        )
        for warning in problems
    )


class _Triangles(NamedTuple):
    """What the profile needs to know of the triangles, with levels above the bottom.

    Attributes:
        low_m: Level of the lowest corner of each triangle.
        middle_m: Level of its middle corner.
        high_m: Level of its highest corner.
        projected_m2: Its area times the component of the outward normal along up.
        steep_m2: The absolute value of that, and 0 for a horizontal triangle.
    """

    low_m: NDArray[np.float64]
    middle_m: NDArray[np.float64]
    high_m: NDArray[np.float64]
    projected_m2: NDArray[np.float64]
    steep_m2: NDArray[np.float64]


class _Sections(NamedTuple):
    """The casting at a series of increasing levels.

    Attributes:
        levels_m: The levels above the bottom of the casting.
        volumes_m3: The volume below each level.
        variations_m2: The projected area of the triangles that are not horizontal, both
            sides counted as positive, below each level. Its growth over a layer is the most
            that the cross-section can vary there without a horizontal face.
    """

    levels_m: NDArray[np.float64]
    volumes_m3: NDArray[np.float64]
    variations_m2: NDArray[np.float64]


def _sections(triangles: _Triangles, levels: NDArray[np.float64]) -> _Sections:
    """Return the volume and the area variation of a closed mesh below increasing ``levels``."""
    a, b, c, projected_areas, steep_areas = triangles
    # The triangles wholly below a level, x >= c: sum of w (x - m) = x sum(w) - sum(w m). Each
    # triangle enters the sums at the first level that is not below its highest corner.
    first = np.searchsorted(levels, c, side="left")
    size = len(levels) + 1
    area = np.cumsum(np.bincount(first, weights=projected_areas, minlength=size))[:-1]
    mean = (a + b + c) / 3.0
    moment = np.cumsum(np.bincount(first, weights=projected_areas * mean, minlength=size))[:-1]
    total: NDArray[np.float64] = area * levels - moment
    variation = np.cumsum(np.bincount(first, weights=steep_areas, minlength=size))[:-1]
    for index, x in enumerate(levels):
        # The triangles the level cuts.
        cut = np.flatnonzero((a < x) & (x < c))
        if len(cut) == 0:
            continue
        low, middle, high = a[cut], b[cut], c[cut]
        lower = x <= middle
        depth = np.empty(len(cut))
        # The share of the area below the level is the derivative of the depth.
        share = np.empty(len(cut))
        p, q, r = low[lower], middle[lower], high[lower]
        share[lower] = (x - p) ** 2 / ((q - p) * (r - p))
        depth[lower] = (x - p) ** 3 / (3.0 * (q - p) * (r - p))
        p, q, r = low[~lower], middle[~lower], high[~lower]
        share[~lower] = 1.0 - (r - x) ** 2 / ((r - q) * (r - p))
        depth[~lower] = x - mean[cut][~lower] + (r - x) ** 3 / (3.0 * (r - q) * (r - p))
        total[index] += np.sum(projected_areas[cut] * depth)
        variation[index] += np.sum(steep_areas[cut] * share)
    # The outward normals of the lower side of a body point down.
    return _Sections(levels, -total, variation)


def _leveled(volumes: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return cumulative volumes that start at 0 and never fall; raise when they do."""
    # Rounding can make the volume fall by a trace where the casting has none (a gap between
    # two bodies); anything more is a surface that does not bound a casting. Adding 0.0 turns
    # the -0.0 of an empty sum into 0.0.
    leveled: NDArray[np.float64] = np.maximum.accumulate(np.maximum(volumes, 0.0)) + 0.0
    if np.max(leveled - volumes) > _ROUNDING_FRACTION * volumes[-1]:
        raise ValueError(
            "the volume below a level falls as the level rises, so the surface mesh does not "
            "bound a casting: a void reaches out of its body, or a part is turned "
            "inside out; repair the model in CAD"
        )
    return leveled


def _checked_sections(triangles: _Triangles, levels: NDArray[np.float64]) -> _Sections:
    """Return the sections; raise when the volume is not a normal float or falls."""
    # Overflows only for coordinates near the edge of the float range; the result is checked.
    with np.errstate(over="ignore", invalid="ignore"):
        sections = _sections(triangles, levels)
    volumes = sections.volumes_m3
    volume = float(volumes[-1])
    if not is_normal_positive(volume) or not np.all(np.isfinite(volumes)):
        raise ValueError(
            f"the volume of the casting, {volume} m3, is outside the normal floating-point range"
        )
    return sections._replace(volumes_m3=_leveled(volumes))


class _Jumps(NamedTuple):
    """Jumps of the cross-section at the horizontal faces, by increasing level.

    Attributes:
        levels_m: The levels of the faces above the bottom of the casting.
        areas_m2: The absolute change of the cross-section at each level.
    """

    levels_m: NDArray[np.float64]
    areas_m2: NDArray[np.float64]


def _jumps(triangles: _Triangles, rounding_m: float) -> _Jumps:
    """Return the jumps; ``rounding_m`` is the height that rounding gives a horizontal face."""
    flat = np.flatnonzero(triangles.high_m - triangles.low_m <= rounding_m)
    flat = flat[np.argsort(triangles.low_m[flat], kind="stable")]
    levels, areas = triangles.low_m[flat], triangles.projected_m2[flat]
    if len(flat) == 0:
        return _Jumps(levels, areas)
    starts = np.flatnonzero(np.diff(levels, prepend=-np.inf) > rounding_m)
    # An upper face and a lower face at one level cancel: the cross-section does not jump.
    jumps = np.abs(np.add.reduceat(areas, starts))
    real = jumps > _ROUNDING_FRACTION * np.add.reduceat(np.abs(areas), starts)
    return _Jumps(levels[starts][real], jumps[real])


def _apart(
    levels: NDArray[np.float64], from_levels: NDArray[np.float64], gap_m: float
) -> NDArray[np.bool_]:
    """Whether each of ``levels`` is more than ``gap_m`` from all the increasing others."""
    after = np.searchsorted(from_levels, levels)
    below = from_levels[np.maximum(after - 1, 0)]
    above = from_levels[np.minimum(after, len(from_levels) - 1)]
    apart: NDArray[np.bool_] = (np.abs(levels - below) > gap_m) & (np.abs(above - levels) > gap_m)
    return apart


def _head_errors(
    levels_above_gate: NDArray[np.float64],
    volumes: NDArray[np.float64],
    variations: NDArray[np.float64],
    metal_head: float | None,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return a series of metal levels and the relative time error of every layer at each.

    Args:
        levels_above_gate: The levels of the profile, increasing.
        volumes: The volume below each level.
        variations: The most that the cross-section varies inside each layer.
        metal_head: The metal level of the caller above the gate, one more of the series. It is
            one of the levels or lies above them all.

    Returns:
        The metal levels above the gate, and for each (rows) the bound on the error of the
        fill time of each layer (columns) over the time of the whole pour, as in "Error
        bound" in the module docstring. No rows when the casting lies below the gate.
    """
    above = np.maximum(levels_above_gate, 0.0)
    top = above[-1]
    filling = above[above >= (above[0] + top) / 2.0]
    # Above the top the error falls in the end, but can rise first: the same heights over it.
    heads = np.concatenate([filling, top + (top - filling[:-1][::-1])])
    if metal_head is not None:
        heads = np.append(heads, metal_head)
    heads = heads[heads > 0.0]
    roots = np.sqrt(np.maximum(heads[:, np.newaxis] - above, 0.0))
    # A layer at or above the metal level has roots of zero and takes no part.
    sums = roots[:, :-1] + roots[:, 1:]
    inverse = np.divide(1.0, sums, out=np.zeros_like(sums), where=sums > 0.0)
    times = 2.0 * (inverse @ np.diff(volumes))
    errors = variations * (roots[:, :-1] - roots[:, 1:]) ** 2 * inverse / 2.0
    # Where no volume fills yet there is no head either.
    return heads[times > 0.0], errors[times > 0.0] / times[times > 0.0, np.newaxis]


class _Refined(NamedTuple):
    """Sections with enough levels for the shape, or as many as fit.

    Attributes:
        sections: The sections.
        head_error: Bound on the relative error of the effective head: that at the metal level
            of the caller, or the largest of a series of metal levels when there is none or
            nothing fills at it.
        at_head_m: The metal level above the gate that the bound is for.
        at_given_metal_level: Whether that is the metal level of the caller.
    """

    sections: _Sections
    head_error: float
    at_head_m: float
    at_given_metal_level: bool


def _layers_to_cut(
    errors: NDArray[np.float64], too_thin: NDArray[np.bool_], spare: int
) -> NDArray[np.intp]:
    """Return the layers with the largest errors, at most ``spare``, the worst first.

    Args:
        errors: The error of each layer (columns) at the metal levels that need more levels
            (rows). For each of them the layers with at least half of the largest error count,
            so that few rounds are needed.
        too_thin: The layers that are too thin to halve.
        spare: How many levels can be added.
    """
    largest = np.max(errors, axis=1, keepdims=True)
    shares = np.max(np.where(errors >= largest / 2.0, errors, 0.0), axis=0, initial=0.0)
    shares[too_thin] = 0.0
    return np.argsort(-shares, kind="stable")[: min(spare, np.count_nonzero(shares))]


def _refined(
    triangles: _Triangles,
    sections: _Sections,
    *,
    gate_m: float,
    metal_head_m: float | None,
    rounding_m: float,
) -> _Refined:
    """Add levels where the cross-section changes too fast for the layers.

    Args:
        triangles: The triangles of the mesh.
        sections: The sections at the levels to keep.
        gate_m: The gate level above the bottom of the casting.
        metal_head_m: The metal level of the caller above the gate, as in :func:`_head_errors`.
        rounding_m: Levels are at least this far apart.
    """
    jumps = _jumps(triangles, rounding_m)
    while True:
        levels = sections.levels_m
        count = len(levels) - 1
        spare = _MAX_LEVELS - len(levels)
        jumps = _Jumps(*(values[_apart(jumps.levels_m, levels, rounding_m)] for values in jumps))
        layer_of_jump = np.searchsorted(levels, jumps.levels_m) - 1
        variations = np.maximum(np.diff(sections.variations_m2), 0.0) + np.bincount(
            layer_of_jump, weights=jumps.areas_m2, minlength=count
        )
        heads, errors = _head_errors(levels - gate_m, sections.volumes_m3, variations, metal_head_m)
        if len(heads) == 0:
            return _Refined(sections, 0.0, 0.0, False)
        # H_eff goes with the time to the power -2.
        head_errors = (1.0 + np.sum(errors, axis=1)) ** 2 - 1.0
        at_metal = (
            np.zeros(len(heads), dtype=np.bool_)
            if metal_head_m is None
            else (heads == metal_head_m)
        )
        given = bool(np.any(at_metal))
        worst = int(np.argmax(np.where(at_metal, head_errors, -np.inf) if given else head_errors))
        refined = _Refined(sections, float(head_errors[worst]), float(heads[worst]), given)

        # The metal level of the caller first: the levels can run out.
        need = head_errors > _HEAD_ERROR_LIMIT
        too_thin = np.diff(levels) <= 4.0 * rounding_m
        layers = _layers_to_cut(errors[need & at_metal], too_thin, spare)
        if len(layers) == 0:
            layers = _layers_to_cut(errors[need], too_thin, spare)
        if len(layers) == 0:
            break
        # At the horizontal face that makes most of the change, otherwise in the middle.
        added = (levels[layers] + levels[layers + 1]) / 2.0
        for index, layer in enumerate(layers):
            inside = np.flatnonzero(layer_of_jump == layer)
            if len(inside) > 0:
                jump = inside[np.argmax(jumps.areas_m2[inside])]
                if jumps.areas_m2[jump] >= variations[layer] / 2.0:
                    added[index] = jumps.levels_m[jump]
        sections = _with_levels(triangles, sections, added)

    # The other horizontal faces, the largest first, while there is room: the profile is then
    # exact for a casting with vertical walls between them.
    kept = np.argsort(-jumps.areas_m2, kind="stable")[:spare]
    if len(kept) == 0:
        return refined
    return refined._replace(sections=_with_levels(triangles, sections, jumps.levels_m[kept]))


def _with_levels(
    triangles: _Triangles, sections: _Sections, added: NDArray[np.float64]
) -> _Sections:
    """Return the sections with more levels, none of them a level already."""
    new = _sections(triangles, np.sort(added))
    levels = np.concatenate([sections.levels_m, new.levels_m])
    order = np.argsort(levels)
    volumes = np.concatenate([sections.volumes_m3, new.volumes_m3])[order]
    variations = np.concatenate([sections.variations_m2, new.variations_m2])[order]
    return _Sections(levels[order], _leveled(volumes), variations)


def _with_metal_level(
    levels: NDArray[np.float64], metal: float, *, gate: float, rounding_m: float
) -> tuple[NDArray[np.float64], float]:
    """Return the levels with one at the metal level, and the level that stands for it.

    A metal level above the top adds none. One within rounding of a level is that level. When
    there is no room for one more, it replaces the nearest level of the equal layers.
    """
    nearest = float(levels[np.argmin(np.abs(levels - metal))])
    if abs(nearest - metal) <= rounding_m:
        return levels, nearest
    if metal > levels[-1]:
        return levels, metal
    if len(levels) >= _MAX_LEVELS:
        inner = levels[1:-1][levels[1:-1] != gate]
        levels = levels[levels != inner[np.argmin(np.abs(inner - metal))]]
    return np.union1d(levels, [metal]), metal


def _resolution_warning(
    refined: _Refined, *, layer_count: int, metal_level_m: float | None
) -> RuleWarning:
    """Return the warning that the levels do not resolve the shape of the casting."""
    head = f"{format_significant(refined.at_head_m)} m above the gate"
    if refined.at_given_metal_level and metal_level_m is not None:
        where = (
            f"at the given metal level, {format_significant(metal_level_m)} m along up and {head}"
        )
    else:
        where = f"with the metal level {head}, the worst of those checked"
    percent = format_significant(100.0 * refined.head_error, 2)
    advice = (
        f"; fewer equal layers than {layer_count} would leave more levels for these parts"
        if layer_count > 1
        else ""
    )
    return RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity=FILL_HEAD_ERROR_QUANTITY,
        value=refined.head_error,
        valid_range=ValidityRange(min=0.0, max=_HEAD_ERROR_LIMIT, unit="1"),
        message=(
            "flat or nearly flat parts of the casting change its cross-section faster than the "
            f"{len(refined.sections.levels_m)} levels of the fill volume profile resolve: an "
            f"effective head from it can be too high or too low by up to {percent} %, and the "
            f"choke too small or too large, {where}{advice}"
        ),
    )


def fill_volume_profile(
    mesh: SurfaceMesh,
    up: ArrayLike,
    *,
    parting_plane_offset_m: float | None = None,
    gate_level_m: float | None = None,
    metal_level_m: float | None = None,
    layer_count: int = DEFAULT_LAYER_COUNT,
) -> Result[FillVolumeProfile]:
    """Return the volume of the casting below a series of levels along ``up``.

    The levels divide the height of the casting evenly into ``layer_count`` layers, with one
    more level at the reference gate level when that lies inside the casting, and more at the
    horizontal faces and wherever else the cross-section changes too fast for these layers. The
    volumes are exact for the surface mesh (module docstring).

    The gate level may lie above or below the casting. Nothing is clamped then, and the
    profile is as good as any other, so there is no warning about it here;
    :func:`~mrfoundry.analysis.gating_inputs.casting_heights` gives one for the same input.
    The space between a gate below the casting and its bottom belongs to the gating system
    and is not part of the profile.

    Args:
        mesh: Closed surface mesh of the casting, in meters.
        up: Unit vector of the mold-top direction in model coordinates, as in
            :func:`~mrfoundry.analysis.gating_inputs.casting_heights`.
        parting_plane_offset_m: ``PartingPlane.offset_m`` of the project: the default
            reference gate level, used when ``gate_level_m`` is not given.
        gate_level_m: An explicit reference gate level along ``up``, in the same frame; it
            takes precedence over the parting plane offset.
        metal_level_m: The metal level along ``up``, in the same frame as ``gate_level_m`` and
            not relative to it, when the caller knows it. The profile then has a level there
            and is checked for this metal level only: do not evaluate it at another one, but
            compute it again. See "Error bound at a given metal level" in the module docstring.
            The metal level may lie anywhere; one that fills nothing changes nothing.
        layer_count: Number of layers of equal height, from 1 to :data:`MAX_LAYER_COUNT`. The
            profile can have more levels than that, up to :data:`MAX_LAYER_COUNT` + 2.

    Returns:
        :class:`FillVolumeProfile` in ``"m3"``, the unit of the volumes. When bodies of the mesh
        overlap or run through themselves, a ``low_confidence`` warning on
        :data:`FILL_VOLUME_QUANTITY` says that the overlap counts more than once. When the levels do
        not resolve flat or nearly flat parts, a ``low_confidence`` warning on
        :data:`FILL_HEAD_ERROR_QUANTITY` holds the bound on the relative error of the effective
        head: that at the given metal level, or the largest of a series of metal levels when none is
        given or it fills nothing.

    Raises:
        ValueError: The surface is open, inconsistently oriented or has a body that faces
            inwards; the volume falls with the level (a void reaches out of its body); an
            input of :func:`~mrfoundry.analysis.gating_inputs.casting_heights` is not valid;
            ``layer_count`` is out of range; the levels are too close together for the float
            type (a casting very far from the origin or from the gate level); or the volume
            is outside the normal floating-point range.
        TypeError: An input has the wrong type (a bool is not a number).
    """
    count = _layer_count(layer_count)
    heights = casting_heights(
        mesh, up, parting_plane_offset_m=parting_plane_offset_m, gate_level_m=gate_level_m
    ).value
    metal = None if metal_level_m is None else _finite(metal_level_m, name="metal_level_m")
    warnings = _overlap_warnings(mesh)
    direction = np.asarray(up, dtype=np.float64)
    bottom, top = heights.bottom_level_m, heights.top_level_m
    gate = heights.reference_level_m

    corners_m = mesh.triangles_m
    # Levels closer together than this are one level; the gate can be far from the casting.
    rounding_m = (
        _FLAT_ROUNDING
        * float(np.finfo(np.float64).eps)
        * max(float(np.max(np.abs(corners_m))), abs(gate))
    )
    levels = np.linspace(bottom, top, count + 1)
    if bottom < gate < top:
        levels = np.union1d(levels, [gate])
    metal_head = None
    if metal is not None and metal > max(gate, bottom):
        levels, metal = _with_metal_level(levels, metal, gate=gate, rounding_m=rounding_m)
        # The same operations as for the levels in _refined, so equal to the last digit.
        metal_head = (metal - bottom) - (gate - bottom)
    above_gate = levels - gate
    if not np.all(np.diff(above_gate) > 0.0):
        raise ValueError(
            f"{count} layers between the levels {bottom} m and {top} m along up, relative to the "
            f"gate level {gate} m, are too thin for the float type"
        )

    corner_levels = (corners_m.reshape(-1, 3) @ direction - bottom).reshape(-1, 3)
    # Overflows only for coordinates near the edge of the float range; the result is checked.
    with np.errstate(over="ignore", invalid="ignore"):
        normals = np.cross(corners_m[:, 1] - corners_m[:, 0], corners_m[:, 2] - corners_m[:, 0])
        # Levels and projected areas both scale with the length of up, which is 1 to a small
        # tolerance and is not normalized in the levels: take it out of the volumes.
        projected = normals @ direction / 2.0 / float(direction @ direction)
    low, middle, high = np.sort(corner_levels, axis=1).T
    steep = np.where(high - low > rounding_m, np.abs(projected), 0.0)
    triangles = _Triangles(low, middle, high, projected, steep)
    base = levels - bottom
    refined = _refined(
        triangles,
        _checked_sections(triangles, base),
        gate_m=gate - bottom,
        metal_head_m=metal_head,
        rounding_m=rounding_m,
    )
    # The levels that were added; the others keep their digits.
    added = np.setdiff1d(refined.sections.levels_m, base)
    above_gate = np.union1d(above_gate, added - (gate - bottom))
    if refined.head_error > _HEAD_ERROR_LIMIT:
        warnings += (_resolution_warning(refined, layer_count=count, metal_level_m=metal),)
    profile = FillVolumeProfile(
        reference_level_m=gate,
        levels_above_gate_m=tuple(above_gate.tolist()),
        cumulative_volumes_m3=tuple(refined.sections.volumes_m3.tolist()),
    )
    return Result[FillVolumeProfile](value=profile, unit="m3", warnings=warnings)
