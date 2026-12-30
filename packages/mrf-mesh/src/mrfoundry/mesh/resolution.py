"""Grid resolution: voxels across a wall and an estimate of the thinnest wall.

The M0 acceptance criteria ask for at least 4 (4-8) voxels across the thinnest relevant
wall. Fewer voxels make the distance field and the modulus unreliable, so this is reported
as a :class:`~mrfoundry.core.validity.RuleWarning` (rule 11), never silently.

Thinnest-wall estimate. On a voxel grid with spacing ``h`` the Euclidean distance field
``D`` (distance from an inside voxel center to the nearest outside voxel center) has its
local maxima on the medial surface of the solid, its *ridge*. Across a flat wall parallel
to a grid plane, with ``n`` voxel centers inside the wall and voxel edge ``h`` across it,
``D`` is a tent sampled at the voxel centers: it rises by ``h`` per voxel from each side.
The largest value alone depends on the parity of ``n``: ``2 D_max = n h`` for even ``n``
(two voxels share the maximum) but ``(n + 1) h`` for odd ``n`` (one voxel holds it), so a
correction by a fixed fraction of ``h`` is off by half a voxel for one of the two parities.
The estimate therefore adds the value ``D_1`` of the neighbor across the ridge:
``t_hat = D + D_1``, which is ``n h`` for both parities (the two sides of the tent meet
between the two samples, or at one of them). The axis across the ridge is the one on which
``D`` falls fastest from the ridge point (the steepest drop to the lower of its two face
neighbors per voxel edge), and ``D_1`` is the higher of the two neighbors on that axis.
When the wall faces lie on voxel faces (face-aligned grids: with the default alignment the
bounding-box faces, and every face at a whole number of voxels from them) ``n = t / h``
and the estimate is exact; otherwise ``n`` is ``t / h`` rounded up or down, so
``t_hat - h < t < t_hat + h``, and the error averages out over the grid placement. On
walls oblique to the grid axes and on curved walls the sampled field deviates from the
tent; :mod:`mrfoundry.mesh.generate` gives the measured accuracy. The thinnest wall is the
smallest ``t_hat`` over the ridge points (see below).

Stated uncertainty. An estimate of at least
:data:`WALL_ESTIMATE_BOUNDED_MIN_VOXELS` voxels across is reported with an uncertainty of
:data:`WALL_ESTIMATE_UNCERTAINTY_VOXELS` voxels (``u = 2 h``, see
:attr:`WallEstimate.uncertainty_m`), the bound that covers every kind of wall:

* on a flat wall parallel to a grid plane the error is below one voxel (above);
* on a wall that is oblique or curved, the outside voxel centers lie between 0 and about
  ``h / 2`` beyond the surface instead of exactly ``h / 2`` as on a face-aligned wall, so
  ``D`` loses up to ``h / 2`` on each side and the estimate is up to one voxel too small;
* on a curved wall the voxel centers also miss the ridge, by up to ``sqrt(3) / 2 h``, which
  takes up to about another voxel off ``D + D_1`` on a strongly curved ridge.

The bound is two voxels, symmetric although the estimate tends to be too small. A hidden
ridge (below) is outside this bound: it is reported by a warning instead. A ridge point
more than ``h / 2`` above the smallest ridge value ``D_max`` cannot give it, since
``D_1 >= D - h`` (``D`` changes by at most one voxel edge between neighbors), so only the
ridge points up to ``D_max + h / 2`` are searched.

An estimate of fewer than :data:`WALL_ESTIMATE_BOUNDED_MIN_VOXELS` voxels has no stated
uncertainty (``None``): it may come from a step of the voxelized surface instead of a
wall. A step is a local maximum about one voxel deep, and the ridge test below rejects it
only when the window around it holds a value more than ``e h`` (one voxel) above it. The
ridge of a wall of four voxels or fewer across lies at most about two voxels deep, so a
step on the oblique end face of such a wall passes the test, and ``D + D_1`` of the step
(at most ``2 D``, about one or two voxels) is taken for the wall. The T junction with a
20 mm wall rotated by 15 degrees about the x axis, on a grid of exactly 4 voxels across the
wall, is estimated as 4.9 mm in this way, 3 voxels too small, without its surface mesh (the
grid generator leaves such a step out, see "Acute edges" below). Conversely, an estimate of at
least four voxels comes only from ridge points at least two voxels deep, since
``D + D_1 <= 2 D`` at a local maximum: these lie above every step. An estimate without a
stated uncertainty also falls below the 4 voxels required across the thinnest wall
(:data:`MIN_VOXELS_ACROSS_WALL`), so it comes with the warning that the grid is too coarse
and the estimate unreliable (:func:`wall_resolution_check`), unless the caller lowered that
requirement.

Measured accuracy, by the ridge test on the grid alone. On explicit grids of 3 to 12 voxels
across a T0 wall (the plate and the L, T and X junctions axis-aligned and rotated by 15, 30
and 45 degrees about x, about y, about x then y and about the diagonal of x and y, and in
three oblique orientations; the cylinder and the sphere), every estimate of at least four
voxels lies within 1.2 voxels of the wall on the plates and junctions, 1.3 voxels on the
cylinder and 1.7 voxels on the sphere; the estimates below four voxels reach 3 voxels too
small. The tests of ``mrf-mesh`` check, on a subset of those solids and orientations, that
every estimate of at least four voxels lies within 1.65 voxels of the wall and that every
smaller one has no stated uncertainty and comes with the warning.

Ridge points. A plain local maximum in the 3 x 3 x 3 neighborhood is not enough: where a
surface is oblique to the grid axes, or at a sharp edge, the voxelized surface is a
staircase, and voxels on its steps can be local maxima with ``D`` of about one voxel even
inside a thick wall. Taking the smallest of those would report a wall of one or two voxels
whatever the spacing, and an automatic spacing built on it would refine without end. A
local maximum with value ``D`` therefore counts only when no voxel within ``D + m h`` (a box
window; ``m`` = :data:`RIDGE_WINDOW_MARGIN_VOXELS`) has a value above ``D + e h``
(``e`` = :data:`RIDGE_TOLERANCE_VOXELS`, the sampling noise of ``D`` along an oblique
ridge). A staircase point is about ``m`` voxels from deeper voxels whose ``D`` is larger by
about ``m`` voxels times the cosine of the surface slope; a true ridge point has no larger
values nearby except where the wall meets a thicker section, within about ``D + m h`` of
the junction. Both parameters were chosen from randomly rotated T0 plates and junctions.

Rounding. On a grid of cubic voxels ``D / h`` is the square root of a whole number, so the
values of ``D`` often meet a limit of the ridge test exactly: two neighbors are equally deep,
a window ends on a voxel center, a peak lies exactly ``e h`` higher, or ``D`` falls equally
fast on two axes. On other grids the depth of a hidden ridge (below) can also meet its lower
limit exactly. ``D`` is computed in single precision, so these comparisons allow
:data:`DISTANCE_FIELD_RTOL`; with less, rounding decides, and with it the absolute size of the
model (issue #2233). Two equally deep points still take the order that rounding gives them,
so where several hidden ridges (below) are equally deep, the thickness stated for them can be
that of any of them.

Hidden ridges. The ridge test also rejects the ridge of a short section that ends in a
thicker one when the window reaches into the thicker section: for a cylindrical boss of
radius ``R`` and height ``2 R`` on a thicker block, the end of its axis lies ``R`` from the
block, and the distance field rises by about ``(m h)^2 / (2 R)`` within the window, more
than ``e h`` unless ``h`` is below about ``2 e R / m^2`` (4.4 mm for ``R`` = 20 mm). Such a
section is invisible on a coarse grid and appears on a finer one, so the estimate depends on
the spacing. The estimate therefore also reports the smallest rejected local maximum that
lies more than ``e h`` below the accepted ridge value and at least
:data:`HIDDEN_RIDGE_MIN_VOXELS` voxels deep (deeper than the staircase points): a *hidden
ridge*, whose thickness is estimated as ``D + D_1`` too. The grid generator refines the grid
while a hidden ridge is resolved by too few voxels (see :mod:`mrfoundry.mesh.generate`,
which also gives the measured accuracy of the estimate on the grids it returns).

Acute edges. Toward an edge between two faces the depth falls to zero at a constant rate,
so no point there is a ridge, however fine the grid. On the grid the ridge test can still
fail, in two ways, when the edge is oblique to the grid axes: a step of the voxelized edge
passes it (depth about one voxel), or a sampling maximum on the flank of the edge, two to
three voxels deep, is rejected and taken for a hidden ridge. An edge looks the same at every
scale, so both keep their size in voxels on any grid, and an automatic spacing built on them
refines to the cell limit (issue #2034: a 50 mm wedge of 45 degrees, turned, on millions of
cells instead of a few thousand). With the surface mesh at hand the grid generator therefore
leaves out every local maximum at which the exact depth grows along the medial surface at a
rate ``s`` (:mod:`mrfoundry.mesh.medial_growth`) above ``e / m``
(:data:`EDGE_GROWTH_RATE`, 1/3). This is the ridge test itself, on the exact depth and at its
most permissive: such a point rises by more than ``e h`` within ``m h`` at any depth. Since
``s = sin(angle / 2)`` along an edge, away from its ends, it concerns edges whose faces open
by more than 38.9 degrees there, right-angled and obtuse edges included. At a corner a third
face can lower ``s`` to 1/3 or less, whatever the angles of the edges (see below).

This reads "hidden ridge" as follows: a hidden ridge is the ridge of a section of its own
that the window reaches out of. A point whose exact depth rises faster than the ridge
tolerance allows at any depth is not a ridge, so it is not a hidden one either, and no
warning names it.

Waists. Beside a round hole a wall gets thicker on both sides of its narrowest line, and a short
web ends in thicker sections. The ridge test rejects such a wall when the depth rises by more than
``e h`` within ``D + m h``. The part ``D`` of that window does not shrink with ``h`` but the
tolerance does, so a finer grid rejects the wall more often (issue #2702: a 7 mm wall beside a
hole counted at 0.7 mm and not at 0.45 mm). The exact depth tells such a wall from the material
at a corner: at the narrowest place it does not grow in any direction, so ``s`` is near 0. With
the surface mesh at hand a hidden ridge of at least :data:`WALL_ESTIMATE_BOUNDED_MIN_VOXELS` voxels
therefore counts as the thinnest wall where ``s`` is at most
:data:`~mrfoundry.mesh.fill_check.SECTION_GROWTH_RATE`.

Between two flat faces that open by a small angle ``s`` is the same all along the taper, so a hidden
ridge can lie anywhere on it and at another place on every grid. The estimate is therefore taken at
the narrow end: from the hidden ridge the depth is followed on the surface mesh to where the taper
stops (:meth:`~mrfoundry.mesh.medial_growth.SurfaceContacts.taper_fall_m`), and the thickness is
reduced by twice the fall. The same is done from the ridge point that gives the estimate, where that
is as many voxels thick, because the ridge test can accept a point partway along a taper.

What this does not cover. Where ``s`` is above the limit of a wall and 1/3 or less, the ridge test
on the grid alone decides, so a step or a false hidden ridge is kept and the automatic spacing can
still run to the cell limit, with warnings. There are two such places:

* Corners of three or more faces, even when all edges open by well over 45 degrees. ``s`` is
  0.25 at the three sharp corners of a right corner tetrahedron (three equal legs at right
  angles, smallest edge angle 54.7 degrees); with legs of 50 mm, each of 24 random
  orientations ends at a limit of 1 million cells. ``s`` is 0.29 where the 45 degree edge of
  the 50 mm wedge ends in a face that rises by 0.5 mm per mm toward that edge; there 13 of 24
  do. At a corner of a regular tetrahedron ``s`` is 1/3 but for rounding, so the result can
  depend on the last digits of the coordinates, but not on the order of the triangles.
* Edges whose faces open by 38.9 degrees or less.

An edge below 45 degrees is a thin section for the thin-section measure of
:mod:`mrfoundry.mesh.fill_check`, so the automatic spacing still refines it to the cell
limit, whatever the estimate. An estimate on a bare grid has no surface and keeps both
artifacts.

The estimate can also settle on a parallel section without a warning although the part has a thinner
blunt end or neck, on either side of the limit of a wall. A bar of 2 mm that narrows to 1.1 mm at an
opening of 23 degrees, turned by 35 degrees on the grid, gives 1.79 mm with an uncertainty of
0.43 mm. A bar of 2 mm, 10 mm long and parallel to the axes, that narrows at 20 degrees to a neck of
1.43 mm in front of a thicker block gives 1.92 mm with 0.32 mm. The thin place can be too small a
share of the surface for the thin-section measure, and a finer grid does not always help.

Where a round neck stands in its hole, the flat facets of the two can leave thin slits between them,
with strips of joined metal in between. Such a strip is the narrowest place of the metal there and
counts, although the casting has no wall like it: 2.5 mm for a neck of 70 mm with 48 facets in a
block. The slits are gaps that no grid within the cell limit opens, so the wall is then not
determined and only the warning about the estimate has the number.

Limitations: only ridges count as walls, so a fillet is not reported, nor is the thin end of a
taper whose faces open too widely for a wall ("Waists"). On a bare grid neither is a wall shorter
than about ``D + m h`` that ends in a thicker section (it is reported as a hidden ridge instead). A
narrow place between two round surfaces, such as two spherical voids, is a saddle of the distance
field and no ridge; the grid generator looks for it on the surface mesh. Walls thinner than about
one voxel may not be seen at all.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Literal

import edt
import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.units import format_significant, m_to_mm, mm_text
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh.alignment import (
    COUNT_RTOL,
    _integer,
    coordinate_band_voxels,
    max_abs_coordinate_m,
)
from mrfoundry.mesh.fill_check import FINER_NOT_POSSIBLE
from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = [
    "DISTANCE_FIELD_RTOL",
    "EDGE_GROWTH_RATE",
    "EDT_MAX_SQUARED_EXTENT_M2",
    "EDT_MIN_SQUARED_SPACING_M2",
    "EDT_THREADS",
    "EXPLICIT_INPUT_ADVICE",
    "EXPLICIT_WALL_ADVICE",
    "GIVEN_WALL_ABOVE_EXTENT_QUANTITY",
    "HIDDEN_RIDGE_MIN_VOXELS",
    "HIDDEN_SECTION_QUANTITY",
    "MIN_VOXELS_ACROSS_WALL",
    "RIDGE_TOLERANCE_VOXELS",
    "RIDGE_WINDOW_MARGIN_VOXELS",
    "SECTION_RESOLVED",
    "VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY",
    "VOXELS_ACROSS_WALL_QUANTITY",
    "WALL_ESTIMATE_BOUNDED_MIN_VOXELS",
    "WALL_ESTIMATE_UNCERTAINTY_VOXELS",
    "WallEstimate",
    "check_edt_float32_range",
    "estimate_thinnest_wall",
    "given_wall_exceeds_extent",
    "hidden_section_warning_on",
    "hidden_section_warnings",
    "model_extent_warnings",
    "thinner_section_warning",
    "voxels_across_wall",
    "voxels_across_wall_range",
    "wall_count_band_voxels",
    "wall_resolution_check",
]

MIN_VOXELS_ACROSS_WALL = 4.0
"""Lower end of the 4-8 voxels across the thinnest relevant wall required by the M0
acceptance criteria (ADR 0007). A numerical resolution criterion, not a physical
constant."""

VOXELS_ACROSS_WALL_QUANTITY = "voxels_across_thinnest_wall"
"""Quantity name used in resolution warnings."""

VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY = "voxels_across_smallest_extent"
"""Quantity of the warning that the grid has too few voxels across the whole model (its
smallest bounding-box extent), see :func:`model_extent_warnings`."""

GIVEN_WALL_ABOVE_EXTENT_QUANTITY = "given_thinnest_wall_m"
"""Quantity of the warning that the given thinnest wall exceeds the smallest bounding-box
extent of the model, see :func:`model_extent_warnings`."""

RIDGE_WINDOW_MARGIN_VOXELS = 3.0
"""Window reach beyond ``D``, in voxels, of the ridge test (see the module docstring). A
numerical parameter, not a physical constant."""

_ESTIMATE_BAND_VOXELS = 0.5
"""Ridge points up to this many voxels above the smallest ridge value are searched for the
smallest estimate ``D + D_1``. Not a tuning parameter: since ``D_1 >= D - h``, a deeper
point gives at least ``2 D - h``, more than the at most ``2 D_max`` of the shallowest one."""

_CANDIDATE_BATCH = 262_144
"""Largest number of ridge candidates whose window half-widths, coordinates and thickness
estimates are computed at once. It bounds the working memory of the ridge test that does
not grow with the grid. A numerical parameter, not a physical constant."""

# The edt package works with squared distances in float32. The two limits below are derived
# from that type, not from physics, and are not data constants: outside them the squared
# distances underflow to subnormals or zero, or overflow to inf, and the field is silently
# wrong (issues #1608 and #1643).
_EDT_FINFO = np.finfo(np.float32)

EDT_MIN_SQUARED_SPACING_M2 = float(_EDT_FINFO.tiny)
"""Smallest squared voxel edge, in square meters, that ``edt`` can compute with: the
smallest normal float32. Below it, the squared distances lose precision or become 0."""

EDT_MAX_SQUARED_EXTENT_M2 = float(_EDT_FINFO.max)
"""Largest sum of the squared grid extents along the three axes, in square meters, that
``edt`` can compute with: the largest finite float32. Above it, the squared distances can
overflow to inf."""

EDT_THREADS = 1
"""Threads that every distance transform of the ``edt`` package runs on, whatever the grid and
whatever ``parallel`` a caller gives. A software setting; the values do not depend on it.

``edt`` hands every scan line to its thread pool as one task, which on most grids costs more
than it saves: up to 16 times the time of one thread, on flat grids. The measurements,
their limits and the exceptions (solid blocks on grids of 256³ and 512³ voxels) are in
``docs/measurements/edt-threads.md``."""

DISTANCE_FIELD_RTOL = 1e-6
"""Relative precision of the distance transform of the wall estimate, which the ``edt`` package
computes in single precision (about 6e-8). An estimated voxel count this close below the required
one passes, so that a wall of exactly ``N`` voxels is not reported as too thin by rounding. The
ridge test allows it too ("Rounding" in the module docstring)."""

RIDGE_TOLERANCE_VOXELS = 1.0
"""Sampling tolerance, in voxels, of the ridge test (see the module docstring). A
numerical parameter, not a physical constant."""

HIDDEN_RIDGE_MIN_VOXELS = 1.5
"""Smallest depth ``D``, in voxels, of a rejected local maximum that counts as a hidden
ridge (see the module docstring). Staircase points lie about one voxel deep; none of the
rotated T0 plates and junctions has a rejected local maximum this deep below its ridge
value. A numerical parameter, not a physical constant."""

EDGE_GROWTH_RATE = RIDGE_TOLERANCE_VOXELS / RIDGE_WINDOW_MARGIN_VOXELS
"""Growth rate of the exact depth along the medial surface above which a point is the flank
of an acute edge and no ridge point ("Acute edges" in the module docstring): the rate that
uses up the tolerance of the ridge test within the margin of its window. It follows from
those two parameters and is not a parameter of its own."""

type _Field = NDArray[np.float32] | NDArray[np.float64]

type EdgeTest = Callable[[tuple[int, int, int]], bool]
"""Tells whether the voxel at an index is the flank of an acute edge (module docstring)."""

type TaperFall = Callable[[tuple[int, int, int]], float | None]
"""Tells how much the depth falls, in meters, from the voxel at an index to the narrow end of the
taper it lies on; ``None`` where the depth grows too fast for a wall (module docstring)."""

WALL_ESTIMATE_UNCERTAINTY_VOXELS = 2.0
"""Stated uncertainty of a thinnest-wall estimate, in voxels of the grid it is taken on
(the largest voxel edge): the bound derived in the module docstring, which covers flat,
oblique and curved walls. A numerical accuracy bound, not a physical constant."""

WALL_ESTIMATE_BOUNDED_MIN_VOXELS = 4.0
"""Smallest estimate, in voxels of the grid it is taken on, that has a stated uncertainty:
twice the depth (two voxels) above which no step of the voxelized surface lies, as derived
in the module docstring. A smaller estimate may come from such a step and has none. A
numerical criterion, not a physical constant."""


def voxels_across_wall_range(min_voxels: float = MIN_VOXELS_ACROSS_WALL) -> ValidityRange:
    """Validity range of the number of voxels across a wall: ``[min_voxels, inf)``."""
    return ValidityRange(min=min_voxels, max=math.inf, unit="1")


def _positive(value: float, name: str) -> float:
    if not (math.isfinite(value) and value > 0.0):
        raise ValueError(f"{name} must be positive and finite, got {value!r}")
    return float(value)


def _voxel_count(thickness_m: float, largest_m: float) -> float:
    """``thickness_m / largest_m``, rejected when it overflows (issue #572).

    A count that is not finite comes only from an absurd thickness or voxel edge (e.g.
    ``1e300 / 1e-300``); like a given wall whose spacing overflows in the grid generator,
    it is an invalid input, not a result to warn about. The division runs in double
    precision even for a NumPy float32 thickness, which would otherwise overflow sooner.
    """
    count = float(thickness_m) / largest_m
    if not math.isfinite(count):
        raise ValueError(
            f"thickness_m / voxel edge = {thickness_m!r} / {largest_m!r} m is not a finite "
            "number of voxels"
        )
    return count


def _too_few_texts(count: float, min_voxels: float) -> tuple[str, str]:
    """A count below ``min_voxels`` and that minimum, as written in a warning message."""
    return outside_limit_texts(
        count, min_voxels, side="below", value_spec=".2f", limit_in_full=True
    )


def wall_count_band_voxels(grid: VoxelGrid) -> float:
    """Coordinate band of a grid, in voxels: the rounding allowance of a given-wall count.

    The bounding-box alignment counts an extent that overshoots a whole number of cells by
    less than the coordinate band as that whole number of cells, so a voxel edge can come
    out longer than requested by up to the band divided by the number of cells (see
    :mod:`mrfoundry.mesh.alignment`). A wall of ``N`` requested voxels that is no thicker
    than the extent then counts at most the band fewer voxels on the grid. This happens to
    a wall given as ``N`` voxels thick when the model carries float32 rounding (an STL
    file), whose coordinates differ from the given thickness by about one float32 ulp.

    The band is computed as the layout computes it (:func:`coordinate_band_voxels`, capped
    at :data:`~mrfoundry.mesh.alignment.MAX_COORDINATE_BAND_VOXELS`), from the largest
    absolute coordinate of the grid box: the box contains the bounding box the layout used,
    so this band is at least as wide. The widest band over the three axes is returned.
    """
    origin = np.asarray(grid.origin_m, dtype=np.float64)
    far = origin + np.asarray(grid.shape, dtype=np.float64) * np.asarray(grid.spacing_m)
    largest = max_abs_coordinate_m(np.stack([origin, far]))
    return float(np.max(coordinate_band_voxels(largest, grid.spacing_m)))


def voxels_across_wall(
    thickness_m: float,
    spacing_m: float | tuple[float, float, float],
    *,
    min_voxels: float = MIN_VOXELS_ACROSS_WALL,
    band_voxels: float = 0.0,
) -> Result[float]:
    """Number of voxels across a wall of the given thickness.

    For anisotropic voxels the largest edge is used (the worst case).

    A count below ``min_voxels`` by rounding only is not reported: the count passes when it
    is at least ``min_voxels * (1 - COUNT_RTOL) - band_voxels``. ``COUNT_RTOL`` (from
    :mod:`mrfoundry.mesh.alignment`) is the relative tolerance with which the layout
    counts cells, so a spacing of exactly ``thickness_m / min_voxels``, which the grid
    generator requests for a given wall, may become longer by that fraction through the
    rounding of ``extent / cells``. Without it a grid built for exactly 4 voxels was
    reported to have "only 4.00 voxels" (issue #239). ``band_voxels`` adds the coordinate
    band of the grid (:func:`wall_count_band_voxels`), by which the bounding-box alignment
    may lengthen a voxel on float32 coordinates.

    Args:
        thickness_m: Thickness of the wall.
        spacing_m: Voxel edge length, one value or one per axis.
        min_voxels: Required minimum number of voxels across the wall.
        band_voxels: Rounding allowance of the grid in voxels (zero, or the value of
            :func:`wall_count_band_voxels`).

    Returns:
        ``thickness_m`` divided by the largest voxel edge (unit ``"1"``), with an
        out-of-range warning when it is below ``min_voxels`` by more than rounding.

    Raises:
        ValueError: For a ``thickness_m``, ``min_voxels`` or voxel edge that is not
            positive and finite, a ``band_voxels`` that is negative or not finite, or a
            count that overflows (e.g. a 1e300 m wall on 1e-300 m voxels): the count is
            always finite.
    """
    _positive(thickness_m, "thickness_m")
    _positive(min_voxels, "min_voxels")
    if not (math.isfinite(band_voxels) and band_voxels >= 0.0):
        raise ValueError(f"band_voxels must be non-negative and finite, got {band_voxels!r}")
    edges = np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (3,))
    if not np.all(np.isfinite(edges)) or np.any(edges <= 0.0):
        raise ValueError(f"voxel spacing must be positive and finite, got {spacing_m!r}")
    largest = float(edges.max())
    count = _voxel_count(thickness_m, largest)
    if count >= min_voxels * (1.0 - COUNT_RTOL) - band_voxels:
        return Result[float](value=count, unit="1")
    count_text, min_text = _too_few_texts(count, min_voxels)
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=VOXELS_ACROSS_WALL_QUANTITY,
        value=count,
        valid_range=voxels_across_wall_range(min_voxels),
        message=(
            f"only {count_text} voxels across a wall of {mm_text(thickness_m)} "
            f"mm (voxel {mm_text(largest)} mm); at least {min_text} are needed "
            "for a reliable distance field"
        ),
    )
    return Result[float](value=count, unit="1", warnings=(warning,))


def given_wall_exceeds_extent(
    given_wall_m: float,
    min_extent_m: float,
    spacing_m: float | tuple[float, float, float],
    *,
    band_voxels: float = 0.0,
) -> bool:
    """Whether a given thinnest wall is thicker than the model (condition (a) of
    :func:`model_extent_warnings`).

    Rounding alone does not count: the extent is allowed ``COUNT_RTOL`` and
    ``band_voxels`` times the largest voxel edge, as in :func:`model_extent_warnings`.

    Args:
        given_wall_m: The thinnest wall given by the user.
        min_extent_m: Smallest extent of the axis-aligned bounding box of the model.
        spacing_m: Voxel edge length, one value or one per axis (the largest is used).
        band_voxels: Rounding allowance of the grid in voxels.

    Returns:
        ``True`` when the given wall exceeds the extent beyond that allowance.
    """
    largest = float(np.max(np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (3,))))
    return given_wall_m > min_extent_m * (1.0 + COUNT_RTOL) + band_voxels * largest


def model_extent_warnings(
    min_extent_m: float,
    spacing_m: float | tuple[float, float, float],
    *,
    given_wall_m: float | None = None,
    min_voxels: float = MIN_VOXELS_ACROSS_WALL,
    band_voxels: float = 0.0,
    finer_possible: bool = True,
) -> list[RuleWarning]:
    """Warning that the grid is too coarse for the model as a whole (rule 11, issue #327).

    The thinnest-wall check counts voxels across the thinnest wall only. A thinnest wall
    given larger than the model itself passes that check on a grid built for it and gives
    a grid of one or two voxels across the model, on which the distance field is wrong.
    Two conditions are reported, in one warning:

    (a) the given thinnest wall exceeds the smallest bounding-box extent of the model;
    (b) the grid has fewer than ``min_voxels`` voxels (the requirement across the thinnest
        wall, :data:`MIN_VOXELS_ACROSS_WALL` by default) across that extent.

    No wall of the model is thicker than that extent, so on a grid with enough voxels
    across the true thinnest wall (b) does not hold; it holds with a wall check that
    passes when the thinnest wall is taken thicker than the model, which (a) names for a
    given one. As in :func:`voxels_across_wall`, the largest voxel edge is used (the worst case)
    and rounding alone is not reported: (b) allows ``COUNT_RTOL`` and ``band_voxels``,
    and (a) allows the same relative tolerance plus the coordinate band in meters, so that
    a plate given as exactly as thick as it is, stored as float32 (an STL file), passes.

    Args:
        min_extent_m: Smallest extent of the axis-aligned bounding box of the model.
        spacing_m: Voxel edge length, one value or one per axis (the largest is used).
        given_wall_m: The thinnest wall given by the user, or ``None`` for an estimated
            one (condition (a) then does not apply).
        min_voxels: Required minimum number of voxels across the extent.
        band_voxels: Rounding allowance of the grid in voxels (zero, or the value of
            :func:`wall_count_band_voxels`).
        finer_possible: ``False`` when the cell limit set the grid: the warning then says so
            instead of the advice to give a finer spacing.

    Returns:
        No warning, or one: with quantity :data:`VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY`
        (the number of voxels across the extent) when (b) holds, else with quantity
        :data:`GIVEN_WALL_ABOVE_EXTENT_QUANTITY` (the given wall, valid up to the extent)
        when (a) holds. The message carries the given wall, the smallest extent and the
        number of voxels across it.
    """
    _positive(min_extent_m, "min_extent_m")
    _positive(min_voxels, "min_voxels")
    if given_wall_m is not None:
        _positive(given_wall_m, "given_wall_m")
    if not (math.isfinite(band_voxels) and band_voxels >= 0.0):
        raise ValueError(f"band_voxels must be non-negative and finite, got {band_voxels!r}")
    edges = np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (3,))
    if not np.all(np.isfinite(edges)) or np.any(edges <= 0.0):
        raise ValueError(f"voxel spacing must be positive and finite, got {spacing_m!r}")
    largest = float(edges.max())
    count = min_extent_m / largest
    too_few = count < min_voxels * (1.0 - COUNT_RTOL) - band_voxels
    wall_above = given_wall_m is not None and given_wall_exceeds_extent(
        given_wall_m, min_extent_m, spacing_m, band_voxels=band_voxels
    )
    if not (too_few or wall_above):
        return []
    count_text, min_text = f"{count:.2f}", f"{min_voxels:g}"
    if too_few:
        count_text, min_text = _too_few_texts(count, min_voxels)
    extent_text = mm_text(min_extent_m)
    if wall_above:
        assert given_wall_m is not None  # wall_above implies a given wall
        wall_text, extent_text = outside_limit_texts(
            m_to_mm(given_wall_m), m_to_mm(min_extent_m), side="above"
        )
    only = "only " if too_few else ""
    details = [
        f"{only}{count_text} voxels across the model, whose smallest bounding-box extent is "
        f"{extent_text} mm (voxel {mm_text(largest)} mm)"
    ]
    if wall_above:
        details.append(
            f"the given thinnest wall of {wall_text} mm is thicker than the model, so "
            "it cannot be its thinnest wall"
        )
    elif given_wall_m is not None:
        details.append(f"the given thinnest wall is {mm_text(given_wall_m)} mm")
    if too_few:
        details.append(
            f"at least {min_text} voxels are needed across the model, so the distance "
            "field is unreliable"
        )
    remedies = []
    if wall_above:
        remedies.append("give the thinnest wall of the model itself")
    if too_few:
        if not finer_possible:
            remedies.append(FINER_NOT_POSSIBLE)
        else:
            remedies.append("a finer voxel spacing" if wall_above else "give a finer voxel spacing")
    message = "; ".join(details) + "; " + (", or " if finer_possible else "; ").join(remedies)
    if too_few:
        return [
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
                value=count,
                valid_range=voxels_across_wall_range(min_voxels),
                message=message,
            )
        ]
    assert given_wall_m is not None  # wall_above implies a given wall
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=GIVEN_WALL_ABOVE_EXTENT_QUANTITY,
            value=given_wall_m,
            valid_range=ValidityRange(min=0.0, max=min_extent_m, unit="m"),
            message=message,
        )
    ]


@dataclass(frozen=True)
class WallEstimate:
    """Thinnest-wall estimate from one voxel grid (see the module docstring).

    Attributes:
        max_distance_m: Smallest ridge value ``D_max`` of the distance field, reduced by the fall to
            the narrow end where the wall is a taper ("Waists" in the module docstring).
        spacing_m: Largest voxel edge ``h`` of the grid the estimate comes from.
        thickness_m: Central estimate of the thinnest wall: the smallest ``D + D_1`` over
            the ridge points (``D_1`` is the value of the neighbor across the ridge), reduced by
            twice that fall.
        hidden_max_distance_m: Value ``D`` of the shallowest hidden ridge (a local maximum
            thinner than the ridge that the ridge test rejected, see the module docstring),
            or ``None`` when there is none.
        hidden_thickness_m: Central thickness estimate ``D + D_1`` of the hidden ridge, or
            ``None`` when there is none.
    """

    max_distance_m: float
    spacing_m: float
    thickness_m: float
    hidden_max_distance_m: float | None = None
    hidden_thickness_m: float | None = None

    @property
    def lower_bound_m(self) -> float:
        """Lower bound ``thickness_m - h`` for flat walls parallel to a grid plane."""
        return self.thickness_m - self.spacing_m

    @property
    def upper_bound_m(self) -> float:
        """Upper bound ``thickness_m + h`` for flat walls parallel to a grid plane."""
        return self.thickness_m + self.spacing_m

    @property
    def uncertainty_m(self) -> float | None:
        """Stated uncertainty ``WALL_ESTIMATE_UNCERTAINTY_VOXELS * h`` (module docstring).

        ``None`` (not stated) for an estimate of fewer than
        :data:`WALL_ESTIMATE_BOUNDED_MIN_VOXELS` voxels, which may come from a step of the
        voxelized surface instead of a wall.
        """
        bounded = WALL_ESTIMATE_BOUNDED_MIN_VOXELS * (1.0 - DISTANCE_FIELD_RTOL)
        if self.voxels_across < bounded:
            return None
        return WALL_ESTIMATE_UNCERTAINTY_VOXELS * self.spacing_m

    @property
    def voxels_across(self) -> float:
        """Central estimate in voxels: ``thickness_m / h``."""
        return self.thickness_m / self.spacing_m

    @property
    def hidden_voxels_deep(self) -> float | None:
        """Depth ``D / h`` of the hidden ridge in voxels, if any."""
        if self.hidden_max_distance_m is None:
            return None
        return self.hidden_max_distance_m / self.spacing_m


def check_edt_float32_range(grid: VoxelGrid) -> None:
    """Raise if the squared distances of ``grid`` leave the normal float32 range of ``edt``.

    The ``edt`` package computes squared distances in float32. Call this before it runs on
    ``grid``: the check only rejects grids, it does not change how a grid within the range
    is computed.

    Args:
        grid: The voxel grid.

    Raises:
        ValueError: If the squared smallest voxel edge is below
            :data:`EDT_MIN_SQUARED_SPACING_M2`, or the sum of the squared grid extents is
            above :data:`EDT_MAX_SQUARED_EXTENT_M2`.
    """
    spacing_m = np.asarray(grid.spacing_m, dtype=np.float64)
    # Squares far outside the float32 range may under- or overflow float64 too; 0 and inf
    # are rejected below all the same.
    with np.errstate(under="ignore", over="ignore"):
        min_squared_spacing_m2 = float(spacing_m.min() ** 2)
        extent_m = np.asarray(grid.shape, dtype=np.float64) * spacing_m
        squared_extent_m2 = float(np.sum(extent_m**2))
    if min_squared_spacing_m2 < EDT_MIN_SQUARED_SPACING_M2:
        raise ValueError(
            f"spacing_m {grid.spacing_m} is too small for the float32 distance transform: "
            f"the smallest squared spacing {min_squared_spacing_m2!r} m^2 is below the "
            f"smallest normal float32 {EDT_MIN_SQUARED_SPACING_M2!r}"
        )
    if not squared_extent_m2 <= EDT_MAX_SQUARED_EXTENT_M2:
        raise ValueError(
            f"spacing_m {grid.spacing_m} on a grid of shape {grid.shape} is too large for the "
            f"float32 distance transform: the squared grid extent {squared_extent_m2!r} m^2 "
            f"is above the largest float32 {EDT_MAX_SQUARED_EXTENT_M2!r}"
        )


def _distance_field(grid: VoxelGrid) -> NDArray[np.float32]:
    check_edt_float32_range(grid)
    # The edt package needs a writable buffer; the grid mask is read-only.
    field = edt.edt(
        np.array(grid.mask, order="C", copy=True),
        anisotropy=grid.spacing_m,
        black_border=True,
        parallel=EDT_THREADS,
    )
    return np.asarray(field, dtype=np.float32)


def _window_half_widths(
    values_m: NDArray[np.float64], spacing_m: tuple[float, float, float], margin_m: float
) -> NDArray[np.int64]:
    """Half-widths in voxels, per axis, of a window that reaches ``value + margin``."""
    reach = values_m[:, np.newaxis] + margin_m
    voxels: NDArray[np.float64] = reach / np.asarray(spacing_m)[np.newaxis, :]
    # A reach of k voxels up to the rounding of the field needs k voxels, not k + 1.
    half: NDArray[np.int64] = np.ceil(voxels - DISTANCE_FIELD_RTOL * voxels).astype(np.int64)
    return half


def _across_ridge_values(
    field: _Field, points: NDArray[np.int64], spacing_m: tuple[float, float, float]
) -> NDArray[np.float64]:
    """Value ``D_1`` of the neighbor across the ridge at each point (see the module docstring).

    Along each grid axis the point has two face neighbors. The axis across the ridge is the
    one on which the distance field falls fastest, measured by the drop to the lower of the
    two neighbors per voxel edge; ``D_1`` is the higher of the two neighbors on that axis.
    The first axis wins when two are equally steep up to the rounding of the field.
    A neighbor outside the grid counts as zero (the grid border is outside the solid).

    Args:
        field: The distance field, C-contiguous.
        points: Flat (C-order) indices of the points in ``field``.
        spacing_m: Voxel edge per axis.
    """
    shape = field.shape
    flat_field = field.reshape(-1)
    coords = np.unravel_index(points, shape)
    strides = (shape[1] * shape[2], shape[2], 1)
    values = flat_field[points].astype(np.float64)
    best_slope = np.full(len(points), -np.inf)
    across = np.zeros(len(points))
    for axis in range(3):
        has_up = coords[axis] + 1 < shape[axis]
        has_down = coords[axis] > 0
        above = flat_field[np.where(has_up, points + strides[axis], points)].astype(np.float64)
        below = flat_field[np.where(has_down, points - strides[axis], points)].astype(np.float64)
        up = np.where(has_up, above, 0.0)
        down = np.where(has_down, below, 0.0)
        slope = (values - np.minimum(up, down)) / spacing_m[axis]
        steeper = slope > best_slope + DISTANCE_FIELD_RTOL * values / spacing_m[axis]
        best_slope = np.where(steeper, slope, best_slope)
        across = np.where(steeper, np.maximum(up, down), across)
    result: NDArray[np.float64] = across
    return result


@dataclass(frozen=True)
class _Ridges:
    """Outcome of the ridge test (see the module docstring)."""

    ridge_m: float
    thickness_m: float
    hidden_m: float | None
    hidden_thickness_m: float | None


def _sorted_candidates(
    field: _Field, mask: NDArray[np.bool_]
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """Flat indices and values of the inside local maxima, in increasing order of value."""
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    highest = ndimage.maximum_filter(field, size=3, mode="constant")
    is_candidate = np.empty(field.shape, dtype=bool)
    # Compared in float64 whatever the field holds, one layer of the grid at a time.
    for index, layer in enumerate(highest):
        rounded = layer.astype(np.float64)
        rounded *= 1.0 - DISTANCE_FIELD_RTOL  # equally deep neighbors differ by rounding
        np.less_equal(rounded, field[index], out=is_candidate[index])
    del highest
    is_candidate &= mask
    flat = np.flatnonzero(is_candidate)
    del is_candidate
    values = field.reshape(-1)[flat].astype(np.float64)
    order = np.argsort(values, kind="stable")
    # One reordered array at a time: at most four arrays of the candidates are alive.
    flat = flat[order]
    values = values[order]
    return flat, values


def _window_groups(
    values: NDArray[np.float64], spacing_m: tuple[float, float, float], margin_m: float
) -> Iterator[tuple[int, int, NDArray[np.int64]]]:
    """Runs ``(start, stop, half-widths)`` of sorted candidates with equal window half-widths.

    The half-widths are computed for :data:`_CANDIDATE_BATCH` candidates at a time, and the
    runs are produced as they are found, so a caller that stops early never computes the
    rest.
    """
    start = 0
    current: NDArray[np.int64] | None = None
    for first in range(0, len(values), _CANDIDATE_BATCH):
        half = _window_half_widths(values[first : first + _CANDIDATE_BATCH], spacing_m, margin_m)
        if current is None:
            current = half[0]
        previous = np.concatenate((current[np.newaxis], half[:-1]))
        for change in np.flatnonzero(np.any(half != previous, axis=1)):
            yield start, first + int(change), current
            start, current = first + int(change), half[change]
        current = half[-1]
    assert current is not None  # the global maximum is always a candidate
    yield start, len(values), current


def _true_indices(flags: NDArray[np.bool_]) -> Iterator[int]:
    """Indices of the true flags in increasing order, found one by one."""
    start = 0
    while start < len(flags):
        step = int(np.argmax(flags[start:]))
        if not flags[start + step]:
            return
        yield start + step
        start += step + 1


def _ridges(
    field: _Field,
    grid: VoxelGrid,
    is_edge: EdgeTest | None = None,
    taper_fall: TaperFall | None = None,
) -> _Ridges:
    """Smallest ridge value and thinnest-wall estimate (see the module docstring).

    Candidates are the local maxima in the 3 x 3 x 3 neighborhood. A candidate with value
    ``D`` is a ridge point when no voxel within ``D + RIDGE_WINDOW_MARGIN_VOXELS h`` (a
    box window) exceeds ``D + RIDGE_TOLERANCE_VOXELS h``. Candidates are tested in
    increasing order of ``D``; windows are evaluated per group of equal window size and
    only over the sub-box that holds the group. The thickness estimate ``D + D_1`` is taken
    at every ridge point whose value is at most ``h / 2`` above the smallest ridge value
    (a deeper point cannot give a smaller estimate, since ``D_1 >= D - h``).

    Memory: the candidates are kept as flat indices and values (16 bytes each); everything
    else per candidate is computed for at most :data:`_CANDIDATE_BATCH` of them at a time.
    On a plate the whole mid-plane is a candidate, so this is what bounds the memory per
    grid cell of a plate-like grid (issue #239, finding 4).
    The field is not converted: a filtered copy of it has its type, so a float32 field needs
    8 bytes per cell with it instead of 16. Every value is converted to float64, which is
    exact, before it is used in a calculation, so the type does not change the result.

    Args:
        field: The distance field, in float32 or float64.
        grid: Its voxel grid.
        is_edge: Tells whether a voxel is the flank of an acute edge ("Acute edges" in the
            module docstring); such a voxel is neither a ridge point nor a hidden ridge. It
            is asked only for the voxels that would decide the result, in the order in which
            they would, and never for the global maximum, which always counts.
        taper_fall: Tells how much the depth falls, in meters, from the voxel at an index to the
            narrow end of the taper it lies on; ``None`` where the depth grows too fast, so that
            a hidden ridge there is no wall ("Waists" in the module docstring). It is asked only for
            the ridge point of the estimate and for a hidden ridge, and only where the thickness is
            enough to count as the thinnest wall. A ridge point stays one with ``None``.

    Returns:
        The smallest ridge value, the thinnest-wall estimate, and the value and thickness
        estimate of the shallowest hidden ridge (``None`` when there is none).
    """
    from scipy import ndimage

    if not field.flags.c_contiguous:
        field = field.copy(order="C")
    shape = field.shape
    flat, values = _sorted_candidates(field, grid.mask)
    h = grid.max_spacing_m
    tolerance = RIDGE_TOLERANCE_VOXELS * h
    # Factor on a limit: the rounding of the field ("Rounding" in the module docstring).
    rounded_down = 1.0 - DISTANCE_FIELD_RTOL
    hidden_floor = HIDDEN_RIDGE_MIN_VOXELS * h * rounded_down
    hidden: int | None = None
    known: dict[int, bool] = {}

    def counts(position: int) -> bool:
        """Whether the candidate at a position of the sorted arrays is not an edge."""
        if is_edge is None or values[position] >= values[-1]:
            return True
        if position not in known:
            i, j, k = np.unravel_index(int(flat[position]), shape)
            known[position] = not is_edge((int(i), int(j), int(k)))
        return known[position]

    ridge: float | None = None
    thickness = math.inf
    thinnest = 0
    for start, stop, k in _window_groups(values, grid.spacing_m, RIDGE_WINDOW_MARGIN_VOXELS * h):
        if ridge is not None and values[start] > ridge + _ESTIMATE_BAND_VOXELS * h:
            break
        low = np.array(shape, dtype=np.int64)
        high = np.zeros(3, dtype=np.int64)
        for first in range(start, stop, _CANDIDATE_BATCH):
            coords = np.stack(
                np.unravel_index(flat[first : min(first + _CANDIDATE_BATCH, stop)], shape)
            )
            low = np.minimum(low, coords.min(axis=1))
            high = np.maximum(high, coords.max(axis=1))
        low = np.maximum(low - k, 0)
        high = np.minimum(high + k + 1, shape)
        box = tuple(slice(int(a), int(b)) for a, b in zip(low, high, strict=True))
        window_max = ndimage.maximum_filter(
            field[box], size=tuple(int(2 * v + 1) for v in k), mode="constant"
        )
        on_ridge = np.empty(stop - start, dtype=bool)
        for first in range(start, stop, _CANDIDATE_BATCH):
            last = min(first + _CANDIDATE_BATCH, stop)
            i, j, m = np.unravel_index(flat[first:last], shape)
            peak = window_max[i - low[0], j - low[1], m - low[2]].astype(np.float64)
            on_ridge[first - start : last - start] = (
                values[first:last] + tolerance >= peak * rounded_down
            )
        del window_max
        group_values = values[start:stop]
        if ridge is None:
            # Values are sorted, so the first one that counts is the smallest.
            if hidden is None:
                rejected = np.flatnonzero(~on_ridge & (group_values >= hidden_floor))
                hidden = next((start + int(i) for i in rejected if counts(start + int(i))), None)
            first_ridge = next((i for i in _true_indices(on_ridge) if counts(start + i)), None)
            if first_ridge is not None:
                ridge = float(group_values[first_ridge])
        if ridge is not None:
            limit = ridge + _ESTIMATE_BAND_VOXELS * h
            for first in range(start, stop, _CANDIDATE_BATCH):
                last = min(first + _CANDIDATE_BATCH, stop)
                taken = on_ridge[first - start : last - start] & (values[first:last] <= limit)
                if not taken.any():
                    continue
                positions = first + np.flatnonzero(taken)
                points = flat[positions]
                at_points = field.reshape(-1)[points].astype(np.float64)
                estimates = at_points + _across_ridge_values(field, points, grid.spacing_m)
                smallest = int(np.argmin(estimates))
                while estimates[smallest] < thickness:
                    if counts(int(positions[smallest])):
                        thickness = float(estimates[smallest])
                        thinnest = int(positions[smallest])
                    else:
                        estimates[smallest] = math.inf
                        smallest = int(np.argmin(estimates))
    # The global maximum of the field always passes, so a ridge point exists.
    assert ridge is not None
    enough = WALL_ESTIMATE_BOUNDED_MIN_VOXELS * h * rounded_down
    if taper_fall is not None and thickness >= enough:
        # The ridge point can lie anywhere on a taper, as a hidden ridge can.
        index = np.unravel_index(int(flat[thinnest]), shape)
        fall_m = taper_fall((int(index[0]), int(index[1]), int(index[2])))
        if fall_m is not None:
            ridge = min(ridge, float(values[thinnest]) - fall_m)
            thickness -= 2.0 * fall_m
    hidden_m: float | None = None
    hidden_thickness: float | None = None
    # Only a rejected maximum clearly below the ridge hides a thinner section.
    if hidden is not None and values[hidden] + tolerance < ridge * rounded_down:
        hidden_m = float(values[hidden])
        point = flat[hidden : hidden + 1]
        hidden_thickness = hidden_m + float(_across_ridge_values(field, point, grid.spacing_m)[0])
        if taper_fall is not None and enough <= hidden_thickness < thickness:
            index = np.unravel_index(int(flat[hidden]), shape)
            fall_m = taper_fall((int(index[0]), int(index[1]), int(index[2])))
            if fall_m is not None:
                return _Ridges(hidden_m - fall_m, hidden_thickness - 2.0 * fall_m, None, None)
    return _Ridges(ridge, thickness, hidden_m, hidden_thickness)


def _check_given_field(field: NDArray[np.float64], grid: VoxelGrid) -> None:
    """Raise if ``field`` cannot be a distance field of ``grid`` (issue #1668).

    The ridge search relies on the three properties checked here; on another field it fails
    with an unrelated error or gives a wrong estimate. The minimum and the maximum of an
    array that holds a NaN are NaN, so the two of them show every value that is not finite.
    """
    smallest, largest = float(field.min()), float(field.max())
    if not (math.isfinite(smallest) and math.isfinite(largest)):
        raise ValueError(
            f"distance_m must be finite on the whole grid, got a minimum of {smallest!r} "
            f"and a maximum of {largest!r}"
        )
    if smallest < 0.0:
        raise ValueError(
            f"distance_m must not be negative on any voxel of the grid, got {smallest!r}"
        )
    not_positive = int(np.count_nonzero(grid.mask & (field <= 0.0)))
    if not_positive:
        raise ValueError(
            "distance_m must be positive on every voxel inside the solid, got 0 on "
            f"{not_positive} of {grid.inside_count} voxels"
        )


def estimate_thinnest_wall(
    grid: VoxelGrid,
    *,
    distance_m: NDArray[np.float64] | None = None,
    parallel: int = 1,
    is_edge: EdgeTest | None = None,
    taper_fall: TaperFall | None = None,
) -> WallEstimate | None:
    """Estimate the thinnest wall of the solid in a voxel grid.

    Args:
        grid: The voxel grid.
        distance_m: The Euclidean distance field of ``grid`` (distance from each inside
            voxel center to the nearest outside voxel center, grid border outside), when the
            caller has already computed it; ``None`` computes it here. It must be finite
            and not negative on the whole grid, and positive inside the solid.
        parallel: Number of threads; only its type is checked, for a given ``distance_m``
            too. The distance transform computed here does not use it: it runs on
            :data:`EDT_THREADS`.
        is_edge: Tells whether the voxel at an index is the flank of an acute edge, which is
            not a ridge point ("Acute edges" in the module docstring). The grid generator
            passes it, since the test needs the surface mesh; ``None`` leaves every
            candidate to the ridge test on the grid.
        taper_fall: Tells how much the depth falls, in meters, from the voxel at an index to the
            narrow end of the taper it lies on; ``None`` where the depth grows too fast, so that
            a hidden ridge there is no wall ("Waists" in the module docstring). It needs the
            surface mesh as well; with ``None`` in place of the test no hidden ridge counts.

    Returns:
        The estimate, or ``None`` when the grid has no voxel inside the solid.

    Raises:
        TypeError: If ``parallel`` is not an integer (any integer type except ``bool`` is
            accepted).
        ValueError: If ``distance_m`` does not have the shape of the grid, is not finite or
            is negative on some voxel of the grid, or is not positive on some voxel inside
            the solid. Also if the distance field is computed here (``distance_m`` is
            ``None`` and the grid has a voxel inside the solid) and the grid is outside the
            float32 range of the distance transform (see :func:`check_edt_float32_range`).
    """
    _integer(parallel, "parallel")
    given: NDArray[np.float64] | None = None
    if distance_m is not None:
        if np.shape(distance_m) != grid.shape:
            raise ValueError(
                f"distance field shape {np.shape(distance_m)} does not match grid shape "
                f"{grid.shape}"
            )
        given = np.asarray(distance_m, np.float64)
        _check_given_field(given, grid)
    if not grid.mask.any():
        return None
    field: _Field = _distance_field(grid) if given is None else given
    ridges = _ridges(field, grid, is_edge, taper_fall)
    return WallEstimate(
        max_distance_m=ridges.ridge_m,
        spacing_m=grid.max_spacing_m,
        thickness_m=ridges.thickness_m,
        hidden_max_distance_m=ridges.hidden_m,
        hidden_thickness_m=ridges.hidden_thickness_m,
    )


HIDDEN_SECTION_QUANTITY = "hidden_section_thickness_m"
"""Quantity of the warning about a thinner section that the estimate does not count."""

EXPLICIT_INPUT_ADVICE = "give the thinnest wall thickness or the voxel spacing explicitly"
"""Advice appended to the warnings about an unreliable thinnest-wall estimate."""

EXPLICIT_WALL_ADVICE = "give the thinnest wall thickness explicitly"
"""The same on a grid at the cell limit: no voxel spacing given by hand can be finer there."""

SECTION_RESOLVED = "the grid resolves that section and only the estimate is concerned"
"""End of the warning about a thinner section that the grid resolves. It says nothing about the rest
of the grid: another warning can still ask for a finer one."""


def _input_advice(finer_possible: bool) -> str:
    return EXPLICIT_INPUT_ADVICE if finer_possible else EXPLICIT_WALL_ADVICE


def wall_resolution_check(
    thickness_m: float,
    spacing_m: float | tuple[float, float, float],
    source: Literal["given", "estimated"],
    *,
    min_voxels: float = MIN_VOXELS_ACROSS_WALL,
    band_voxels: float = 0.0,
    finer_possible: bool = True,
) -> Result[float]:
    """Voxels across the thinnest wall and the warning when there are too few (rule 11).

    This is the one check used by the grid generator and by the analysis of a bare grid.

    Args:
        thickness_m: The thinnest wall, given or estimated. An estimate can be zero or
            negative on strongly anisotropic voxels; it then counts as zero voxels.
        spacing_m: Voxel edge length, one value or one per axis (the largest is used).
        source: ``"given"`` for a thickness given by the user, ``"estimated"`` for the
            estimate of :func:`estimate_thinnest_wall`.
        min_voxels: Required minimum number of voxels across the wall.
        band_voxels: Rounding allowance of a given wall, see :func:`voxels_across_wall`.
            Not used for an estimate, which is taken on the grid itself and so does not
            depend on how the voxel edge was rounded.
        finer_possible: ``False`` when the cell limit set the spacing, so that the warning
            about an estimate does not ask for another one.

    Returns:
        The number of voxels (unit ``"1"``) with a warning when it is below
        ``min_voxels``. For an estimate, the warning also says that the estimate itself is
        unreliable, since it relies on the same too coarse grid.

    Raises:
        ValueError: For a thickness that is not finite (in both branches), an invalid
            spacing or ``min_voxels``, or a count that overflows: the count is always finite.
    """
    if source == "given":
        return voxels_across_wall(
            thickness_m, spacing_m, min_voxels=min_voxels, band_voxels=band_voxels
        )
    if not math.isfinite(thickness_m):
        raise ValueError(f"thickness_m must be finite, got {thickness_m!r}")
    _positive(min_voxels, "min_voxels")
    edges = np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (3,))
    if not np.all(np.isfinite(edges)) or np.any(edges <= 0.0):
        raise ValueError(f"voxel spacing must be positive and finite, got {spacing_m!r}")
    largest = float(edges.max())
    count = _voxel_count(max(thickness_m, 0.0), largest)
    if count >= min_voxels * (1.0 - DISTANCE_FIELD_RTOL):
        return Result[float](value=count, unit="1")
    count_text, min_text = _too_few_texts(count, min_voxels)
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=VOXELS_ACROSS_WALL_QUANTITY,
        value=count,
        valid_range=voxels_across_wall_range(min_voxels),
        message=(
            f"only about {count_text} voxels across the thinnest wall (estimated "
            f"{mm_text(thickness_m)} mm, voxel {mm_text(largest)} mm); at least {min_text} are "
            "needed, so the distance field and the thinnest-wall estimate are unreliable; "
            f"{_input_advice(finer_possible)}"
        ),
    )
    return Result[float](value=count, unit="1", warnings=(warning,))


def hidden_section_warnings(
    estimate: WallEstimate,
    *,
    min_voxels: float = MIN_VOXELS_ACROSS_WALL,
    finer_possible: bool = True,
) -> list[RuleWarning]:
    """Warning about a hidden ridge that the estimate does not count as a wall (rule 11).

    The estimate takes the ridges only, so a thinner section that ends in a thicker one
    within the ridge-test window is left out (see the module docstring); this says so.
    ``min_voxels`` and ``finer_possible`` are as in :func:`wall_resolution_check`.
    """
    hidden = estimate.hidden_thickness_m
    if hidden is None:
        return []
    return [
        thinner_section_warning(
            hidden, estimate, min_voxels=min_voxels, finer_possible=finer_possible
        )
    ]


def _section_advice(
    section_m: float, spacing_m: float, min_voxels: float, finer_possible: bool
) -> str:
    """The end of the message of :func:`thinner_section_warning`, after its last semicolon."""
    count = section_m / spacing_m
    if count < min_voxels * (1.0 - DISTANCE_FIELD_RTOL):
        return f"if that section is relevant, {_input_advice(finer_possible)}"
    _, min_text = _too_few_texts(count, min_voxels)
    return (
        f"the grid has about {format_significant(count, 2)} voxels across that section (at "
        f"least {min_text} are needed), so {SECTION_RESOLVED}"
    )


def hidden_section_warning_on(
    warning: RuleWarning,
    spacing_m: float | tuple[float, float, float],
    *,
    min_voxels: float = MIN_VOXELS_ACROSS_WALL,
    finer_possible: bool = True,
) -> RuleWarning:
    """A warning of :func:`thinner_section_warning` for another grid than that of the estimate.

    The section, the estimate and the share stay those of the first grid. Whether the grid resolves
    the section is told for the other one.

    Args:
        warning: The warning of the grid that the estimate comes from.
        spacing_m: Voxel edge length of the other grid, one value or one per axis (the largest is
            used).
        min_voxels: As in :func:`thinner_section_warning`.
        finer_possible: As in :func:`wall_resolution_check`, for the other grid.

    Raises:
        ValueError: For a warning about another quantity or without a section.
    """
    if warning.quantity != HIDDEN_SECTION_QUANTITY or warning.value is None:
        raise ValueError(f"not a warning about a hidden section: {warning.quantity!r}")
    largest_m = float(np.max(np.asarray(spacing_m, dtype=np.float64)))
    finding, _, _ = warning.message.rpartition("; ")
    advice = _section_advice(warning.value, largest_m, min_voxels, finer_possible)
    return warning.model_copy(update={"message": f"{finding}; {advice}"})


def thinner_section_warning(
    section_m: float,
    estimate: WallEstimate,
    *,
    share_text: str = "",
    min_voxels: float = MIN_VOXELS_ACROSS_WALL,
    finer_possible: bool = True,
) -> RuleWarning:
    """Warning about a section thinner than the estimate that it does not count (rule 11).

    The section is a hidden ridge (:func:`hidden_section_warnings`) or a section the ridges
    do not show at all, found on the surface mesh instead (see
    :mod:`mrfoundry.mesh.generate`).

    Args:
        section_m: The thickness of the section.
        estimate: The thinnest-wall estimate that leaves it out.
        share_text: How much of the surface is concerned, where it was measured, as a clause
            of the message.
        min_voxels: Required voxels across a wall. With that many across the section the message
            says that the grid resolves it, instead of asking for another input.
        finer_possible: As in :func:`wall_resolution_check`.
    """
    share_clause = f" ({share_text})" if share_text else ""
    advice = _section_advice(section_m, estimate.spacing_m, min_voxels, finer_possible)
    section_text, estimate_text = outside_limit_texts(
        m_to_mm(section_m), m_to_mm(estimate.thickness_m), side="below"
    )
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=HIDDEN_SECTION_QUANTITY,
        value=section_m,
        valid_range=ValidityRange(min=estimate.thickness_m, max=math.inf, unit="m"),
        message=(
            f"a section of about {section_text} mm next to a thicker one is not counted as "
            f"a wall, so the thinnest-wall estimate ({estimate_text} mm) may be "
            f"too large{share_clause}; {advice}"
        ),
    )
