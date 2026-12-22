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

The surface must be watertight and consistently oriented, and none of its bodies may face
inwards (:func:`~mrfoundry.geometry.surface_mesh.check_surface_mesh`); otherwise volumes would
be subtracted without notice, so the function raises. A void inside a body is subtracted: no
metal goes there. Separate bodies are added, and a gap between them holds no volume. Bodies
that overlap (or lie inside one another) count more than once where they do, and the result
carries a ``low_confidence`` warning; merge them in CAD. A void that reaches out of its body
can make the volume fall with the level, which no casting does, and raises too.

Number of layers
----------------

The rule takes the cross-section as constant between two levels, so the number of layers is a
numerical parameter. The largest error of the effective head was measured on a sphere, a cone
with the point up and one with the point down, with a bottom gate, against the integral in
closed form. ``H`` is the metal level above the gate and ``P`` the top of the casting:

======  ==================  ======================
layers  H / P from 1.02 up  H / P from 0.5 to 1.02
======  ==================  ======================
50      0.12 %              1.2 %
100     0.030 %             0.42 %
200     0.008 %             0.15 %
400     0.002 %             0.06 %
800     0.0005 %            0.02 %
======  ==================  ======================

A box is exact with any number of layers. The error falls with the square of the number of
layers, and with its power 1.5 when the metal level lies in the casting or at its top, where the
flow stops. Only the layers below the metal level count, so the error grows as it falls: with
400 layers and the cone with the point down it is 1.6 % at ``H / P = 0.05``. The default is 400
layers.

The layers must be thinner than the parts of the casting that hold much of its volume, above
all a flat part just below the metal level. This function does not detect such a part and gives
no warning. The next table shows the largest error of the effective head at the default of 400
layers, for a stem that ends in a flat plate. The gate is at the bottom, ``C`` is the height of
both together, and the plate has 4 to 100 times the area of the stem and is at least
``C / 2000`` thick:

==========  ======================
layers  H / P from 1.02 up  H / P from 0.5 to 1.02
======  ==================  ======================
50      0.12 %              1.2 %
100     0.030 %             0.42 %
200     0.008 %             0.15 %
400     0.002 %             0.06 %
800     0.0005 %            0.02 %
======  ==================  ======================

A box is exact with any number of layers. The error falls with the square of the number of
layers, and with its power 1.5 when the metal level lies in the casting or at its top, where the
flow stops. Only the layers below the metal level count, so the error grows as it falls: with
400 layers and the cone with the point down it is 1.6 % at ``H / P = 0.05``. The default is 400
layers.

The layers must be thinner than the parts of the casting that hold much of its volume, above
all a flat part just below the metal level. The function does not detect such a part and gives
no warning. The table shows the largest error of the effective head at the default of 400
layers for a stem of the height ``C`` that ends in a flat plate, with a bottom gate, the plate 4
to 100 times as wide in area as the stem and from ``C / 2000`` thick:

==========  =================  =================  =================
``H / P``   plate thinner      plate from 1 to 2  plate thicker
            than one layer     layers thick       than 2 layers
==========  =================  =================  =================
1           161 %              2.6 %              0.9 %
1.001       23 %               2.7 %              1.0 %
1.01        2.3 %              0.9 %              0.5 %
1.02        1.0 %              0.5 %              0.3 %
1.1         0.13 %             0.09 %             0.07 %
==========  =================  =================  =================

With 400 layers, one layer of a 0.2 m high casting is 0.5 mm. For a plate thinner than one layer
the effective head is too high, so a choke sized with it is too small. When a thin flat part
lies just below the metal level, compare the result with that of more layers.

Limits
------

The profile is geometry. The model that uses it, a quasi-steady flow through the choke with a
constant metal level and a constant ``mu``, treats the metal surface in the casting as one
level and has not been validated against measured pours.
"""

from __future__ import annotations

import operator
from typing import Final

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pydantic import BaseModel, ConfigDict

from mrfoundry.analysis.gating_inputs import casting_heights
from mrfoundry.core.validity import Result, RuleWarning, WarningCode, is_normal_positive
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.surface_mesh import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarningCode,
    check_surface_mesh,
)

__all__ = [
    "DEFAULT_LAYER_COUNT",
    "FILL_VOLUME_QUANTITY",
    "MAX_LAYER_COUNT",
    "FillVolumeProfile",
    "fill_volume_profile",
]

FILL_VOLUME_QUANTITY: Final = "cumulative_volumes_m3"
"""Quantity of the warning that overlapping bodies count more than once in the profile."""

DEFAULT_LAYER_COUNT: Final = 400
"""Default number of layers of equal height. A numerical parameter, not a physical value: see
"Number of layers" in the module docstring for the measured error."""

MAX_LAYER_COUNT: Final = 998
"""Largest number of layers. A software limit: with the bottom of the lowest layer and a level
at the gate it gives 1000 levels, the most the gating rule accepts
(``mrfoundry.rules.gating.MAX_COUNT``, not imported here because analysis does not import
rules)."""

_ROUNDING_FRACTION: Final = 1e-9
"""Largest fall of the volume from one level to the next, as a fraction of the total volume,
that is taken as rounding and leveled out. A numerical tolerance, not a physical value: far
above the rounding error of the sums and far below any volume that matters."""


class FillVolumeProfile(BaseModel):
    """Volume of the casting below a series of levels (:func:`fill_volume_profile`).

    Attributes:
        reference_level_m: The reference gate level ``L`` along ``up``, as in
            :class:`~mrfoundry.analysis.gating_inputs.CastingHeights`.
        levels_above_gate_m: The levels relative to ``L``, strictly increasing, from the
            bottom of the casting to its top.
        cumulative_volumes_m3: The volume of the casting below each level, from 0 to the
            whole volume, never decreasing.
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
    """Return the warning about overlapping bodies; raise when the volume has no meaning."""
    problems = [
        warning
        for warning in check_surface_mesh(mesh, source_unit=mesh.source_unit or "m")
        if warning.code is ImportWarningCode.NOT_WATERTIGHT
        or warning.code in VOLUME_UNRELIABLE_CODES
    ]
    fatal = [w for w in problems if w.code is not ImportWarningCode.OVERLAPPING_SHELLS]
    if fatal:
        details = "; ".join(warning.message for warning in fatal)
        raise ValueError(f"the surface mesh does not enclose the casting volume: {details}")
    return tuple(
        RuleWarning(
            code=WarningCode.LOW_CONFIDENCE,
            quantity=FILL_VOLUME_QUANTITY,
            message=(
                "the fill volume profile adds the bodies and subtracts the voids one by one, so "
                "where they overlap its volumes, and an effective head from them, are not those "
                f"of the casting: {warning.message}"
            ),
        )
        for warning in problems
    )


def _volumes_below(
    corner_levels: NDArray[np.float64],
    projected_areas: NDArray[np.float64],
    levels: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Return the volume of a closed mesh below each of the increasing ``levels``.

    Args:
        corner_levels: Level of every triangle corner, shape ``(m, 3)``.
        projected_areas: Triangle area times the component of the outward normal along up.
        levels: The levels, increasing, in the same frame as ``corner_levels``.
    """
    a, b, c = np.sort(corner_levels, axis=1).T
    # The triangles wholly below a level, x >= c: sum of w (x - m) = x sum(w) - sum(w m). Each
    # triangle enters both sums at the first level that is not below its highest corner.
    first = np.searchsorted(levels, c, side="left")
    size = len(levels) + 1
    area = np.cumsum(np.bincount(first, weights=projected_areas, minlength=size))[:-1]
    mean = (a + b + c) / 3.0
    moment = np.cumsum(np.bincount(first, weights=projected_areas * mean, minlength=size))[:-1]
    total: NDArray[np.float64] = area * levels - moment
    for index, x in enumerate(levels):
        # The triangles the level cuts.
        cut = np.flatnonzero((a < x) & (x < c))
        if len(cut) == 0:
            continue
        low, middle, high, weight = a[cut], b[cut], c[cut], projected_areas[cut]
        lower = x <= middle
        depth = np.empty(len(cut))
        p, q, r = low[lower], middle[lower], high[lower]
        depth[lower] = (x - p) ** 3 / (3.0 * (q - p) * (r - p))
        p, q, r = low[~lower], middle[~lower], high[~lower]
        depth[~lower] = x - mean[cut][~lower] + (r - x) ** 3 / (3.0 * (r - q) * (r - p))
        total[index] += np.sum(weight * depth)
    # The outward normals of the lower side of a body point down.
    return -total


def fill_volume_profile(
    mesh: SurfaceMesh,
    up: ArrayLike,
    *,
    parting_plane_offset_m: float | None = None,
    gate_level_m: float | None = None,
    layer_count: int = DEFAULT_LAYER_COUNT,
) -> Result[FillVolumeProfile]:
    """Return the volume of the casting below a series of levels along ``up``.

    The levels divide the height of the casting evenly into ``layer_count`` layers, with one
    more level at the reference gate level when that lies inside the casting. The volumes are
    exact for the surface mesh (module docstring).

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
        layer_count: Number of layers, from 1 to :data:`MAX_LAYER_COUNT`.

    Returns:
        :class:`FillVolumeProfile` in ``"m3"``, the unit of the volumes. When bodies of the
        mesh overlap, a ``low_confidence`` warning on :data:`FILL_VOLUME_QUANTITY` says that
        their overlap counts more than once.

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
    warnings = _overlap_warnings(mesh)
    direction = np.asarray(up, dtype=np.float64)
    bottom, top = heights.bottom_level_m, heights.top_level_m
    gate = heights.reference_level_m

    levels = np.linspace(bottom, top, count + 1)
    if bottom < gate < top:
        levels = np.union1d(levels, [gate])
    above_gate = levels - gate
    if not np.all(np.diff(above_gate) > 0.0):
        raise ValueError(
            f"{count} layers between the levels {bottom} m and {top} m along up, relative to the "
            f"gate level {gate} m, are too thin for the float type"
        )

    triangles = mesh.triangles_m
    corners = triangles.reshape(-1, 3) @ direction - bottom
    # Overflows only for coordinates near the edge of the float range; the result is checked.
    with np.errstate(over="ignore", invalid="ignore"):
        normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        # Levels and projected areas both scale with the length of up, which is 1 to a small
        # tolerance and is not normalized in the levels: take it out of the volumes.
        projected = normals @ direction / 2.0 / float(direction @ direction)
        volumes = _volumes_below(corners.reshape(-1, 3), projected, levels - bottom)
    volume = float(volumes[-1])
    if not is_normal_positive(volume) or not np.all(np.isfinite(volumes)):
        raise ValueError(
            f"the volume of the casting, {volume} m3, is outside the normal floating-point range"
        )
    # Rounding can make the volume fall by a trace where the casting has none (a gap between
    # two bodies); anything more is a surface that does not bound a casting. Adding 0.0 turns
    # the -0.0 of an empty sum into 0.0.
    leveled = np.maximum.accumulate(np.maximum(volumes, 0.0)) + 0.0
    if np.max(leveled - volumes) > _ROUNDING_FRACTION * volume:
        raise ValueError(
            "the volume below a level falls as the level rises, so the surface mesh does not "
            "bound a casting: a void reaches out of its body; repair the model in CAD"
        )
    profile = FillVolumeProfile(
        reference_level_m=gate,
        levels_above_gate_m=tuple(above_gate.tolist()),
        cumulative_volumes_m3=tuple(leveled.tolist()),
    )
    return Result[FillVolumeProfile](value=profile, unit="m3", warnings=warnings)
