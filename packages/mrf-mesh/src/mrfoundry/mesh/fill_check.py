"""Check that a voxel grid resolves the whole solid: its thinner sections and its gaps.

Voxel-center sampling keeps a voxel when its center lies inside the solid. A wall thinner
than about one voxel can fall between two layers of voxel centers and vanish from the grid;
a gap (a slot between two sections) narrower than about one voxel can fall between them
too and close, so that the two sections become one. The thinnest-wall estimate
(:mod:`mrfoundry.mesh.resolution`) only sees what is on the grid, so it then settles on a
thicker section and looks reliable. Four measures compare the grid with the surface mesh it
was filled from:

* **Volume.** The relative deviation ``(V_voxels - V_mesh) / V_mesh`` of the voxel volume
  (inside count times cell volume) from the volume enclosed by the surface mesh. It catches
  thin walls that carry a large share of the volume, such as an open housing. Where
  separate bodies overlap, both volumes count the overlap once per body (the stacked
  volume of :class:`~mrfoundry.mesh.voxelization.MaterialFill` and the body volumes of the
  surface mesh), so an overlap is not taken for a lost wall.
* **Surface.** The share of the surface area with no voxel inside the solid in the
  3 x 3 x 3 voxel neighborhood of the voxel that contains it. It catches thin walls that
  carry little volume, such as a fin on a block, whose loss is smaller than the
  discretization error of the volume. Where the solid near a surface point contains a flat
  wall of at least ``3 sqrt(3) / 2`` voxels (about 2.6), one of the 27 voxel centers lies
  inside it whatever the orientation, so a resolved wall never counts; a section thinner
  than a voxel counts unless it is within about one voxel of a resolved one. A face with no
  metal on either side does not count, because no grid has an inside voxel next to it: that of
  a part that is turned inside out, of one void inside another or of a void outside its body
  (issue #2751). Such faces are left out of the total of the shares too, so that a large part
  turned inside out does not hide a lost wall.
* **Gap.** The mirror of the surface measure: the share of the surface area with no voxel
  *outside* the solid in the same neighborhood (issue #239). A gap that closed on the grid
  leaves its faces with material on every side. In front of a flat face there is a
  half-space outside the solid, and one of the 27 voxel centers lies in it: the center one
  step from the point's voxel along the signs of the components of the outward normal
  lies at least half a voxel beyond the face plane. So an open face never counts, nor, as
  measured, do the concave edges of the T0 junctions; a gap counts where no row of voxel
  centers falls into it.
* **Thin section.** The share of the surface area that lies on a section thinner than
  ``N`` voxels (``N`` = the required voxels across the thinnest wall, given by the caller
  as :attr:`FillCheck.thin_section_m`, ``N`` times the largest voxel edge). A surface point
  lies on such a section when another part of the surface faces it from inside the
  material closer than that: a point of the surface, with its inward normal less than
  :data:`OPPOSITE_FACE_ANGLE_RAD` from the opposite of the point's own, inside the ball of
  diameter ``thin_section_m`` that touches the surface at the point from the material
  side. This is a property of the surface mesh, not of the grid, so it also sees a short
  thin web between two thick sections, which the ridge test of the thinnest-wall estimate
  takes for a step of the voxelized surface (issue #239). Every facing point in the ball
  counts alike, whatever its angle up to that limit (issue #1670: the accepted part of the
  ball used to shrink with the angle, to its center at 45 degrees, so that the sections
  next to a sharp edge were hardly counted). It is measured only where the caller gives
  the threshold and the material side of a triangle, or that of its shell, is known. Two
  faces meeting at a convex edge are not taken for a section unless their included angle is
  below :data:`OPPOSITE_FACE_ANGLE_RAD` (a knife edge, which is thin); the 90 degree edges of a
  box are far from it. An edge of exactly that angle is not thin (issue #1991: the automatic
  spacing refined a 50 mm wedge with edges of 45 degrees from under 3,000 to almost 5 million
  cells). The coordinates of a binary STL file are rounded to float32, which tilts each triangle a
  little, so an edge counts only where its angle is below the limit by more than that rounding can
  explain: :func:`_normal_error_rad` bounds the tilt of each triangle, and the bounds of the two
  facing triangles are taken off the limit. For a triangle with a smallest altitude of 50 mm and
  coordinates up to 0.1 m this is about 4e-7 rad (2e-5 degrees); it grows with the largest
  coordinate and as the triangle gets narrower. Coordinates written with fewer digits than float32
  holds (some ASCII STL files) are rounded more than that and can still put an edge of 45 degrees
  on the thin side.

**Unknown orientation.** Where the triangles are not consistently oriented, the directions do not
tell the material side. Every closed shell has an inside all the same, so the thin-section measure
is taken inside each shell on its own (:class:`ShellSections`, issue #2660): only points of the same
shell face each other, and only where the parity rule, which fills the grid, has the inside there.
It finds a thin fin that is a body of its own or part of one. It does not see a wall between two
shells, such as the one between an outer surface and a void, and the warning says so. Taking the
side from the parity rule of the whole model instead invents walls: it leaves the overlap of two
bodies empty, and what remains beside it can be thin.

The surface is sampled deterministically: points spread over the triangles in proportion to
their area (systematic sampling of the cumulative area) with barycentric coordinates from
the two-dimensional R2 low-discrepancy sequence, about :data:`SAMPLES_PER_VOXEL_FACE`
points per voxel face of surface. Where bodies overlap, the gap and thin-section measures
count only the points on the boundary of the material
(:func:`~mrfoundry.geometry.shells.on_material_boundary`): a face of one body inside
another has material on both sides and is neither a gap nor a section. The surface measure
leaves out the other points too: a face of one void inside another has no material on either
side, and no grid puts any there (issue #2685: two overlapping voids drove the automatic grid
to its cell limit). Such points between voids are left out of the total of every share as well:
with them in it, a lost fin beside two voids that nearly coincide was below the tolerance.
Where the triangles are not consistently oriented, the points where the parity differs on the two
sides of the surface count (:class:`~mrfoundry.geometry.shells.ParitySurface`), so the contact of
two bodies is no gap either. The test casts rays against every shell, so it is taken only on the
points where it can change a measure: the points without an outside or without an inside voxel
nearby, and the points of the thin-section measure only when some point lies on a thin section with
every point taken into account (leaving points out can only remove thin sections). On a body with a
void it used to be taken on every point and made the fill check 2.5 to 4 times slower than the rest
of the pass (review of #306: the default path on a hollow sphere of 100 mm with a 6 mm wall took
0.74 s on main, 3.62 s with the test on every point and 1.16 s now).

The points do not depend on the order in which the triangles and their corners are listed
(:class:`OrderedTriangles`): the same surface gives the same measures, and so the same automatic
grid, which is chosen with them (issue #2702). It can still give another grid when it is divided
into other triangles.

The surface, the gap and the thin-section measure can also be located on the model
(:func:`locate_fill_check`, issue #1147): each sample point is attributed to the triangle it
lies on, so every triangle gets its own counts and a flag per measure. The points, the
definitions and the constants are those of :func:`check_fill`, and the counts summed give
its shares exactly.

A grid does not resolve the whole solid when the volume, the surface or the gap measure
exceeds its tolerance; it does not resolve the thinner sections when the thin-section
measure exceeds its tolerance (the grid then keeps them, with too few voxels across).
The tolerances are numerical acceptance criteria, not physical constants:

* :data:`VOLUME_DEVIATION_RTOL`: on the T0 solids at the minimum resolution (4 to 4.75
  voxels across the thinnest wall, axis-aligned and in the four oblique orientations of the
  ``mrf-mesh`` tests), the largest deviation measured is 24.0 % (the sphere, 4 voxels
  across its diameter); the L, T and X junctions reach 10 %, the cylinder 9.5 %. The
  tolerance leaves a margin of a quarter above that.
* :data:`UNRESOLVED_SURFACE_TOLERANCE`, used for the surface, the gap and the thin-section
  share: the surface and the gap share measured on the same grids are zero, and so is the
  thin-section share with the threshold at 4 voxels (on the tessellated sphere and
  cylinder at 4.25 voxels: their flats are up to 0.13 % closer than the diameter, so at
  exactly 4 voxels they rightly count). The tolerance leaves room for sharp edges and
  small details thinner than a voxel, which do not change the distance field of the
  casting.
"""

from __future__ import annotations

import decimal
import itertools
import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.limit_text import percent_above_limit_text
from mrfoundry.core.units import mm_text
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh.alignment import FLOAT32_EPS, max_abs_coordinate_m
from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = [
    "FINER_INPUT_ADVICE",
    "FINER_NOT_POSSIBLE",
    "OPPOSITE_FACE_ANGLE_RAD",
    "SAMPLES_PER_VOXEL_FACE",
    "THIN_SECTION_QUANTITY",
    "UNRESOLVED_GAP_QUANTITY",
    "UNRESOLVED_SURFACE_QUANTITY",
    "UNRESOLVED_SURFACE_TOLERANCE",
    "VOLUME_DEVIATION_QUANTITY",
    "VOLUME_DEVIATION_RTOL",
    "FillCheck",
    "LocatedFillCheck",
    "OrderedTriangles",
    "SectionShare",
    "check_fill",
    "fill_check_warnings",
    "finer_grid_finds_surface",
    "locate_fill_check",
    "sections_thinner_than",
    "thin_section_warnings",
]

VOLUME_DEVIATION_RTOL = 0.3
"""Largest relative deviation of the voxel volume from the mesh volume of a grid that
resolves the whole solid (see the module docstring). A numerical acceptance criterion, not
a physical constant."""

UNRESOLVED_SURFACE_TOLERANCE = 0.01
"""Largest share of the surface area with no inside voxel in its 3 x 3 x 3 neighborhood on a
grid that resolves the whole solid, and likewise with no outside voxel there (gap) or on a
section thinner than the required voxels (see the module docstring). A numerical acceptance
criterion, not a physical constant."""

OPPOSITE_FACE_ANGLE_RAD = math.pi / 4.0
"""Angle between the inward normal of a surface point and the opposite of the
inward normal at another surface point below which the two face each other across a section
(see the module docstring): 45 degrees, half way between parallel faces (0, a section) and
the faces of a box edge (90 degrees, not a section). A draft of a few degrees on both faces
of a wall keeps it a section; a wedge counts as one where its included angle is below this
angle by more than the rounding of the coordinates can explain (see the module docstring),
so a wedge of exactly 45 degrees does not. A numerical parameter, not a physical
constant."""

SAMPLES_PER_VOXEL_FACE = 2.0
"""Surface sample points per area of the smallest voxel face. A numerical parameter, not a
physical constant."""

VOLUME_DEVIATION_QUANTITY = "voxel_volume_deviation"
"""Quantity of the warning that the voxel volume deviates from the mesh volume."""

UNRESOLVED_SURFACE_QUANTITY = "unresolved_surface_fraction"
"""Quantity of the warning that part of the surface has no inside voxel near it."""

UNRESOLVED_GAP_QUANTITY = "unresolved_gap_fraction"
"""Quantity of the warning that part of the surface has no outside voxel near it (a gap
closed on the grid)."""

SURFACE_ORIENTATION_QUANTITY = "surface_orientation"
"""Quantity of the warning that the triangles are not consistently oriented, so that the
voxel volume was not checked and the overlap of bodies is empty."""

THIN_SECTION_QUANTITY = "thin_section_fraction"
"""Quantity of the warning that part of the surface lies on a section with fewer voxels
across it than required."""

FINER_INPUT_ADVICE = "give a finer voxel spacing or the thinnest wall thickness explicitly"
"""Advice appended to the warnings that part of the solid is not resolved."""

FINER_NOT_POSSIBLE = "the cell limit does not allow a finer voxel spacing"
"""Takes the place of the advice to give a finer voxel spacing when the cell limit set the grid."""

# Bounds on the number of surface sample points: enough for a share of a fraction of the
# tolerance on any grid, and a bounded cost near the cell limit. Software limits.
_MIN_SAMPLES = 20_000
_MAX_SAMPLES = 2_000_000
# Relative tolerance on the thin-section threshold: a section exactly as thick as the
# threshold (N voxels across a face-aligned wall) is not thinner than it.
_THIN_SECTION_RTOL = 1e-9
# Largest number of surface points queried by the thin-section measure: enough for a share
# of a small fraction of the tolerance, at a bounded cost near the cell limit. A software
# limit.
_MAX_THIN_SECTION_QUERIES = 5_000
# Smallest number of surface points, and largest number of queried ones, of a share that only
# decides a warning (:func:`sections_thinner_than` with ``for_warning``): between half of
# this number and all of it are queried. With the about 500 points of a coarse grid a share
# of 1.5 % came out between 0 and 2 %, depending on where the points lay (issue #2618).
# Software limits.
_WARNING_SAMPLES = 10_000
# Largest number of (query, point in its ball) pairs the thin-section measure handles at
# once, unless a single query has more: it bounds the memory, not the result. A software
# limit.
_SECTION_PAIR_CHUNK = 250_000
# The thin-section measure searches every ``stride``-th facing point for these strides in
# turn. A facing point found with a large stride bounds the ball that holds the first one
# among the points of the next stride, so the search over all of them needs only a small
# ball even where the threshold is far above the section. This saves time, the result is
# that of the last stride alone. Software parameters.
_SEARCH_STRIDES = (256, 16, 1)
# Cells per axis of the grid that groups the unit normals of the facing points; odd, so that
# the normals of faces along the axes lie in the middle of a cell. A software parameter.
_NORMAL_CELLS = 5
# Margin for rounding on the angles that rule a group of normals out. A numerical parameter.
_ANGLE_MARGIN_RAD = 1e-6
# Generator of the R2 sequence: the plastic number, the real root of x**3 = x + 1 (a
# mathematical constant).
_PLASTIC_NUMBER = 1.324717957244746
_R2_STEP = np.array([1.0 / _PLASTIC_NUMBER, 1.0 / _PLASTIC_NUMBER**2])


@dataclass(frozen=True)
class FillCheck:
    """Comparison of a voxel grid with the surface mesh it was filled from.

    Attributes:
        voxel_volume_m3: Inside count times cell volume. Where bodies overlap, a voxel
            counts once per body that covers it, as in ``mesh_volume_m3``.
        mesh_volume_m3: Volume enclosed by the surface mesh: the sum of the body volumes,
            each minus its voids. ``None`` when the triangles are not consistently oriented:
            their signed volume then means nothing (issues #2520 and #2521), and the volume
            measure is not taken.
        unresolved_surface_fraction: Share of the surface area with no inside voxel in the
            3 x 3 x 3 neighborhood of its voxel.
        unresolved_gap_fraction: Share of the surface area with no outside voxel in that
            neighborhood (a gap closed on the grid).
        accepted_gap_fraction: The part of that share in gaps between separate bodies that the
            automatic grid closes on purpose ("Gaps between separate bodies" in
            :mod:`mrfoundry.mesh.generate`). It does not count against the grid.
        thin_section_m: Thickness below which a section has fewer voxels across it than
            required, or ``None`` when the thin-section measure was not taken.
        thin_section_fraction: Share of the surface area on sections thinner than
            ``thin_section_m``, or ``None`` when the measure was not taken.
        thin_section_target_m: When that share exceeds the tolerance, the section
            thickness below which only the tolerated share of the surface lies (the largest
            ball that touches the surface from inside the material without reaching a facing
            part of it, as far as the samples show it, see :func:`_thin_sections`). A grid
            with the required voxels across it passes the measure on walls and webs; next to
            a sharp edge the samples show the section too thick, so that grid can need a
            further refinement. ``None`` otherwise.
        thin_section_skipped: Whether the caller asked for the thin-section measure but it was
            not taken, because the material side of the triangles is not known.
        thin_section_by_shell: Whether that measure was taken inside each shell on its own
            (module docstring, "Unknown orientation"), so that walls between two shells are not
            in it.
    """

    voxel_volume_m3: float
    mesh_volume_m3: float | None
    unresolved_surface_fraction: float
    unresolved_gap_fraction: float = 0.0
    thin_section_m: float | None = None
    thin_section_fraction: float | None = None
    thin_section_target_m: float | None = None
    thin_section_skipped: bool = False
    thin_section_by_shell: bool = False
    accepted_gap_fraction: float = 0.0

    @property
    def volume_deviation(self) -> float | None:
        """``(V_voxels - V_mesh) / V_mesh``, or ``None`` when ``V_mesh`` is not known."""
        if self.mesh_volume_m3 is None:
            return None
        return (self.voxel_volume_m3 - self.mesh_volume_m3) / self.mesh_volume_m3

    @property
    def volume_resolved(self) -> bool:
        """Whether the volume deviation is within :data:`VOLUME_DEVIATION_RTOL`.

        ``True`` when the volume measure was not taken.
        """
        deviation = self.volume_deviation
        return deviation is None or abs(deviation) <= VOLUME_DEVIATION_RTOL

    @property
    def surface_resolved(self) -> bool:
        """Whether the unresolved surface share is within the tolerance."""
        return self.unresolved_surface_fraction <= UNRESOLVED_SURFACE_TOLERANCE

    @property
    def gaps_resolved(self) -> bool:
        """Whether the share of surface in closed gaps, without the accepted ones, is within the
        tolerance."""
        counted = self.unresolved_gap_fraction - self.accepted_gap_fraction
        return counted <= UNRESOLVED_SURFACE_TOLERANCE

    @property
    def resolved(self) -> bool:
        """Whether the grid resolves the whole solid by the volume, surface and gap measures."""
        return self.volume_resolved and self.surface_resolved and self.gaps_resolved

    @property
    def sections_resolved(self) -> bool:
        """Whether the share of surface on too thin sections is within the tolerance.

        ``True`` when the thin-section measure was not taken.
        """
        share = self.thin_section_fraction
        return share is None or share <= UNRESOLVED_SURFACE_TOLERANCE

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the check."""
        return {
            "voxel_volume_m3": self.voxel_volume_m3,
            "mesh_volume_m3": self.mesh_volume_m3,
            "volume_deviation": self.volume_deviation,
            "unresolved_surface_fraction": self.unresolved_surface_fraction,
            "unresolved_gap_fraction": self.unresolved_gap_fraction,
            "accepted_gap_fraction": self.accepted_gap_fraction,
            "thin_section_m": self.thin_section_m,
            "thin_section_fraction": self.thin_section_fraction,
            "thin_section_target_m": self.thin_section_target_m,
            "thin_section_by_shell": self.thin_section_by_shell,
            "resolved": self.resolved,
            "sections_resolved": self.sections_resolved,
        }


SECTION_GROWTH_RATE = 0.2
"""Largest growth rate ``s`` at which a hidden ridge counts as a wall ("Waists" in
:mod:`mrfoundry.mesh.resolution`). A numerical criterion, not a physical constant, set between two
measured groups (issue #2702): 0 to 0.037 at walls beside holes, short webs, ribs and bosses, and
0.25 to 0.33 at corners of tetrahedra and wedges with an oblique end. Between two flat faces ``s``
is the sine of half their opening, so the ridge of a rib with a draft of up to 11.5 degrees on each
side counts."""

THIN_SECTIONS_NOT_CHECKED: Final = "thin sections were not checked either"
"""Part of the message of the warning :data:`SURFACE_ORIENTATION_QUANTITY` when the thin-section
measure was not taken. The desktop app reads it."""

THIN_SECTIONS_BY_SHELL: Final = "thin sections were only checked inside each closed shell"
"""The same when the measure was taken inside each shell on its own."""

BoundaryTest = Callable[[NDArray[np.float64], NDArray[np.int64]], NDArray[np.bool_]]
"""Which surface points (given with the index of their triangle) lie on the boundary of
the material, as :func:`~mrfoundry.geometry.shells.on_material_boundary` tells."""


def _surface_samples(
    triangles_m: NDArray[np.float64], count: int
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """``count`` points spread over the triangles in proportion to their area.

    Returns:
        The points and the index of the triangle of each.
    """
    a = triangles_m[:, 0]
    e1 = triangles_m[:, 1] - a
    e2 = triangles_m[:, 2] - a
    cumulative = np.cumsum(0.5 * np.linalg.norm(np.cross(e1, e2), axis=1))
    k = np.arange(count, dtype=np.float64)
    positions = (k + 0.5) / count * cumulative[-1]
    index = np.minimum(np.searchsorted(cumulative, positions, side="right"), len(a) - 1)
    uv = np.mod(0.5 + k[:, None] * _R2_STEP, 1.0)
    # Reflect the points of the unit square beyond the diagonal into the triangle.
    outside = uv.sum(axis=1) > 1.0
    uv[outside] = 1.0 - uv[outside]
    points: NDArray[np.float64] = a[index] + uv[:, :1] * e1[index] + uv[:, 1:] * e2[index]
    return points, index.astype(np.int64)


@dataclass(frozen=True)
class OrderedTriangles:
    """Triangles in an order that their coordinates give, not the list.

    Every triangle starts at its first corner by x, then y, then z, with its orientation
    kept, and the triangles are sorted by their corners. So the same triangles give the same
    array however a file lists them, and with it the same surface samples (issues #2618 and
    #2702). The sort takes about 2 s for a million triangles, so a caller that samples one
    surface several times makes it once.

    Attributes:
        triangles_m: The triangles in that order, shape ``(n, 3, 3)``, in meters.
        position: The position of each in the list.
    """

    triangles_m: NDArray[np.float64]
    position: NDArray[np.int64]

    @classmethod
    def of(cls, triangles_m: NDArray[np.float64]) -> OrderedTriangles:
        """The order of a list of triangles, shape ``(n, 3, 3)``."""
        return cls(*_order_of_geometry(triangles_m))


def _order_of_geometry(
    triangles_m: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """The arrays of :class:`OrderedTriangles`."""
    x, y, z = triangles_m[:, :, 0], triangles_m[:, :, 1], triangles_m[:, :, 2]
    first = np.lexsort((z, y, x), axis=1)[:, :1]
    turned = np.take_along_axis(triangles_m, ((first + np.arange(3)) % 3)[:, :, None], axis=1)
    order = np.lexsort(turned.reshape(len(turned), 9).T[::-1])
    return turned[order], order.astype(np.int64)


def _normal_error_rad(triangles_m: NDArray[np.float64]) -> NDArray[np.float64]:
    """Largest angle by which rounding the coordinates to float32 can tilt each triangle.

    Whether a model was stored as float32 (an STL file) is not known once it is read, so
    every model is taken to be, as for the coordinate band of the grid
    (:func:`~mrfoundry.mesh.alignment.coordinate_band_voxels`). Rounding moves a coordinate
    by at most ``FLOAT32_EPS / 2 * M``, with ``M`` the largest absolute coordinate, so a
    corner by at most ``e = sqrt(3) / 2 * FLOAT32_EPS * M``. The signed distance to the plane
    of the exact triangle is then at most ``e`` at each corner of the given one. Over the
    given triangle it is a linear function with slope ``sin(tilt)``, and any linear function
    changes by at least its slope times the smallest altitude ``w`` of the triangle, so
    ``sin(tilt) <= 2 e / w``. The rounding of the float64 arithmetic is smaller by eight
    orders of magnitude and grows in the same way with ``M / w``. A right angle where the
    bound says nothing (a triangle about as narrow as the rounding, or without area).
    """
    edges = np.roll(triangles_m, -1, axis=1) - triangles_m
    longest = np.sqrt(np.einsum("ijk,ijk->ij", edges, edges).max(axis=1))
    # Twice the area; the smallest altitude is this over the longest edge.
    doubled = np.linalg.norm(np.cross(edges[:, 0], edges[:, 1]), axis=1)
    rise = math.sqrt(3.0) * FLOAT32_EPS * max_abs_coordinate_m(triangles_m) * longest
    sine = np.ones(len(triangles_m))
    np.divide(rise, doubled, out=sine, where=doubled > rise)
    error: NDArray[np.float64] = np.arcsin(sine)
    return error


@dataclass(frozen=True)
class ShellSections:
    """What the thin-section measure needs to look inside each closed shell on its own.

    Attributes:
        inward_normals: Unit normal of every triangle, pointing into its own shell.
        face_shell: The shell of every triangle.
        has_inside: Which surface points have the inside of the grid's fill rule on that side.
    """

    inward_normals: NDArray[np.float64]
    face_shell: NDArray[np.int64]
    has_inside: BoundaryTest


class _Boundary:
    """Which surface samples lie on the boundary of the material, tested on demand.

    The test (:func:`~mrfoundry.geometry.shells.on_material_boundary`) casts rays against
    every shell, so on a model with several shells it costs more than the rest of the fill
    check. The measures ask it only for the samples where the answer can change their
    result, and each sample is tested at most once.
    """

    def __init__(
        self,
        points: NDArray[np.float64],
        index: NDArray[np.int64],
        test: BoundaryTest | None,
        between_voids: BoundaryTest | None = None,
    ) -> None:
        self._points = points
        self._index = index
        self._test = test
        self._between_voids = between_voids
        self._known = np.zeros(len(points), dtype=bool)
        self._value = np.ones(len(points), dtype=bool)

    def of(self, samples: NDArray[np.int64]) -> NDArray[np.bool_]:
        """Whether each of the given samples (indices) lies on the boundary."""
        if self._test is None:
            return np.ones(len(samples), dtype=bool)
        new = samples[~self._known[samples]]
        if len(new):
            new = np.unique(new)
            self._value[new] = self._test(self._points[new], self._index[new])
            self._known[new] = True
        flags: NDArray[np.bool_] = self._value[samples]
        return flags

    def in_total(self, samples: NDArray[np.int64]) -> NDArray[np.bool_]:
        """Whether each of the given samples (indices) belongs to the total of a share: all but
        those on a face between voids, which has no material on either side."""
        if self._between_voids is None:
            return np.ones(len(samples), dtype=bool)
        flags = np.ones(len(samples), dtype=bool)
        # A point on the boundary of the material has material on one side: ``between_voids`` is
        # never true where ``on_boundary`` is.
        asked = np.flatnonzero(~(self._known[samples] & self._value[samples]))
        points = samples[asked]
        flags[asked] = ~self._between_voids(self._points[points], self._index[points])
        return flags


@dataclass(frozen=True)
class _NeighborhoodShares:
    """Shares of the surface samples without an inside, or an outside, voxel nearby."""

    without_inside: float
    without_outside: float


@dataclass(frozen=True)
class _NeighborhoodFlags:
    """Which surface samples have no inside, or no outside, voxel nearby."""

    without_inside: NDArray[np.bool_]
    without_outside: NDArray[np.bool_]
    """Only the samples on the boundary of the material (see the module docstring)."""
    in_total: NDArray[np.bool_]
    """The samples that the shares refer to; all of them when no sample is flagged above."""

    def shares(self) -> _NeighborhoodShares:
        """The surface and the gap measure of the module docstring."""
        count = int(np.count_nonzero(self.in_total))
        if count == 0:  # no face of the model has metal next to it
            return _NeighborhoodShares(without_inside=0.0, without_outside=0.0)
        resolved = count - int(np.count_nonzero(self.without_inside))
        return _NeighborhoodShares(
            without_inside=float(1.0 - resolved / count),
            without_outside=int(np.count_nonzero(self.without_outside)) / count,
        )


def _neighborhood_flags(
    grid: VoxelGrid,
    points: NDArray[np.float64],
    boundary: _Boundary,
    material: _Boundary | None = None,
    *,
    material_known: bool = False,
) -> _NeighborhoodFlags:
    """The samples counted by the surface and the gap measure of the module docstring.

    With ``material_known`` (consistently oriented triangles) the surface measure leaves out the
    points off the boundary of the material. Without it they stay: the parity rule leaves the
    overlap of two bodies empty, which is worth a warning."""
    spacing = np.asarray(grid.spacing_m)
    shape = np.asarray(grid.shape)
    voxel = np.floor((points - np.asarray(grid.origin_m)) / spacing).astype(np.int64)
    voxel = np.clip(voxel, 0, shape - 1)
    linear = np.ravel_multi_index((voxel[:, 0], voxel[:, 1], voxel[:, 2]), grid.shape)
    unique, inverse = np.unique(linear, return_inverse=True)
    cells = np.stack(np.unravel_index(unique, grid.shape), axis=1)
    inside = np.zeros(len(unique), dtype=bool)
    outside = np.zeros(len(unique), dtype=bool)
    mask = grid.mask.reshape(-1)
    # The flat index of the neighbor on each axis, which stays in the grid.
    steps = [
        [np.clip(cells[:, axis] + step, 0, shape[axis] - 1) * stride for step in (-1, 0, 1)]
        for axis, stride in enumerate((shape[1] * shape[2], shape[2], 1))
    ]
    for x in steps[0]:
        for y in steps[1]:
            row = x + y
            for z in steps[2]:
                value = mask[row + z]
                inside |= value
                outside |= ~value
    # Only the points without an outside voxel nearby can lie in a closed gap: the boundary
    # test, which is costly where there are several shells, is taken on those alone.
    candidates = np.flatnonzero(~outside[inverse])
    closed = np.zeros(len(points), dtype=bool)
    closed[candidates[boundary.of(candidates)]] = True
    without_inside: NDArray[np.bool_] = ~inside[inverse]
    if material_known:
        lost = np.flatnonzero(without_inside)
        without_inside[lost] = boundary.of(lost)
    in_total = np.ones(len(points), dtype=bool)
    if without_inside.any() or closed.any():  # otherwise the shares are 0 with any total
        in_total = boundary.in_total(np.arange(len(points)))
    if material is not None:
        lost = np.flatnonzero(without_inside)
        if not material.of(lost).all():
            # The model has faces with no metal on either side, so every point is tested: those that
            # happen to have an inside voxel nearby do not belong to the total either.
            in_total &= material.of(np.arange(len(points)))
            without_inside &= in_total
            closed &= in_total
    return _NeighborhoodFlags(without_inside, closed, in_total)


@dataclass(frozen=True)
class _ThinSections:
    """The thin-section share and the section thickness at the tolerated share.

    The share is that of the ``queried`` samples (indices) flagged in ``thin``.
    """

    share: float
    target_m: float | None
    queried: NDArray[np.int64]
    thin: NDArray[np.bool_]


def _thin_sections(
    points: NDArray[np.float64],
    inward: NDArray[np.float64],
    normal_error_rad: NDArray[np.float64],
    boundary: _Boundary,
    thin_section_m: float,
    stride: int,
    max_queries: int = _MAX_THIN_SECTION_QUERIES,
    material: _Boundary | None = None,
    shell: NDArray[np.int64] | None = None,
) -> _ThinSections:
    """The thin-section measure of the module docstring.

    A boundary point ``p`` with inward normal ``m_p`` lies on a thin section when a
    boundary point ``q`` with inward normal ``m_q``

    * lies in the ball of diameter ``d = thin_section_m`` that touches the surface at ``p``
      from the material side, ``|q - c| < d / 2`` with ``c = p + m_p d / 2``, and
    * faces ``p``: the angle between ``-m_q`` and ``m_p`` is below
      ``OPPOSITE_FACE_ANGLE_RAD - t_p - t_q``, with ``t`` the ``normal_error_rad`` of each
      point (:func:`_normal_error_rad` of its triangle). Where that limit is not positive
      (triangles about as narrow as the rounding), ``q`` does not face ``p``.

    The measure uses every ``stride``-th sample, about :data:`SAMPLES_PER_VOXEL_FACE` per
    voxel face (the other measures use at least ``_MIN_SAMPLES``, far denser on a coarse
    grid, which would make the queries slow), and queries at most
    ``max_queries`` of them: the samples are spread in proportion to the
    area, so every k-th one is too. Two points per voxel face put several points in front
    of a point on a section down to a fraction of a voxel thick. The thickness of a section
    at a queried point is taken from the facing point the ball meets first as it grows from
    ``p``: the ``q`` with the smallest ``|q - p|**2 / ((q - p) . m_p)``, the diameter of the
    ball through it. The samples do not hold the exact place where the ball touches the
    facing surface, so that diameter is a little too large. The thickness is the larger of
    two values that never exceed it: the depth ``(q - p) . m_p`` along the inward normal, and
    the diameter ``2 (p - q) . m_q / (1 - m_q . m_p)`` of the ball that touches the tangent
    plane at ``q``. It is exact for parallel faces and across a sphere. Across a wedge the
    second value is exact, but the first exceeds it where the nearest facing sample lies
    farther from the edge than ``p``: closer to the edge than the distance between the
    samples the thickness is too large (the second value alone would not do: it can vanish
    where the plane at ``q`` extends past its face). With a threshold far above it, the
    section at the tolerated share of a wedge usually comes out too thick, by a factor that
    jumps with the sampling: usually below 3, but up to about 8 on a prism 50 mm deep and
    12.5 mm long (measured in steps of 0.1 degrees from 10 to 44.9 degrees, with a threshold
    20 times the section). So a grid chosen from it has to be measured again.

    With ``shell``, the shell of every sample, only points of the same shell face each other.
    """
    used = np.arange(0, len(points), stride)
    queried = used[:: max(1, math.ceil(len(used) / max_queries))]
    # Leaving the points off the boundary out only removes facing points and queries, so
    # when no queried point lies on a thin section with them in, none does without them:
    # the boundary test is needed only when some does.
    thin, thickness = _section_thicknesses(
        points, inward, normal_error_rad, used, queried, thin_section_m, shell
    )
    if len(thickness):
        on = used[boundary.of(used)]
        queried = queried[boundary.in_total(queried)]
        if material is not None:
            queried = queried[material.of(queried)]
        on_boundary = boundary.of(queried)
        asked_thin, thickness = _section_thicknesses(
            points, inward, normal_error_rad, on, queried[on_boundary], thin_section_m, shell
        )
        thin = np.zeros(len(queried), dtype=bool)
        thin[np.flatnonzero(on_boundary)[asked_thin]] = True
    allowed = math.floor(UNRESOLVED_SURFACE_TOLERANCE * len(queried))
    target = float(np.sort(thickness)[allowed]) if len(thickness) > allowed else None
    share = len(thickness) / len(queried) if len(queried) else 0.0
    return _ThinSections(share, target, queried, thin)


def _section_thicknesses(
    points: NDArray[np.float64],
    inward: NDArray[np.float64],
    normal_error_rad: NDArray[np.float64],
    facing: NDArray[np.int64],
    asked: NDArray[np.int64],
    thin_section_m: float,
    shell: NDArray[np.int64] | None = None,
) -> tuple[NDArray[np.bool_], NDArray[np.float64]]:
    """Which asked points lie on a section thinner than the threshold, with the given
    points as the facing surface (see :func:`_thin_sections`), and the section thickness
    at each of those."""
    if shell is not None:
        flags, section = np.zeros(len(asked), dtype=bool), np.zeros(len(asked))
        # Sorted by shell once: a model can have hundreds of them. Within a shell the order stays.
        by_shell = [part[np.argsort(shell[part], kind="stable")] for part in (facing, asked)]
        rows = np.argsort(shell[asked], kind="stable")
        for value in np.unique(shell[asked]):
            of_facing, of_asked = (
                slice(*np.searchsorted(shell[part], (value, value + 1)).tolist())
                for part in by_shell
            )
            own = rows[of_asked]
            thin_here, thickness_here = _section_thicknesses(
                points,
                inward,
                normal_error_rad,
                by_shell[0][of_facing],
                by_shell[1][of_asked],
                thin_section_m,
            )
            flags[own] = thin_here
            section[own[thin_here]] = thickness_here
        return flags, section[flags]
    thickness = np.zeros(len(asked))
    if len(facing) == 0 or len(asked) == 0:
        return np.zeros(len(asked), dtype=bool), thickness[:0]
    from scipy.spatial import cKDTree  # heavy: keep it off the import path of the CLI

    ball_radius_m = 0.5 * thin_section_m
    at, normals = points[asked], inward[asked]
    limit_rad = OPPOSITE_FACE_ANGLE_RAD - normal_error_rad[asked]
    # The facing point each asked point meets first so far, and the diameter of the ball
    # through it.
    met = np.full(len(asked), -1, dtype=np.int64)
    met_diameter = np.full(len(asked), np.inf)
    groups = []
    for members, queries, axis in _facing_groups(inward, facing, normals, OPPOSITE_FACE_ANGLE_RAD):
        near = _within_reach(at[queries], normals[queries], ball_radius_m, points[members], axis)
        if near is not None:
            groups.append((members[near[1]], queries[near[0]]))
    for stride, (members, queries) in itertools.product(_SEARCH_STRIDES, groups):
        candidates = members[::stride]
        tree = cKDTree(points[candidates])
        # The balls at a point lie inside each other: no point outside the ball through the
        # facing point found so far is met before it. The margin keeps that point itself in.
        radii = np.minimum(0.5 * met_diameter[queries] * (1.0 + _THIN_SECTION_RTOL), ball_radius_m)
        centers = at[queries] + radii[:, None] * normals[queries]
        radii *= 1.0 + _THIN_SECTION_RTOL
        counts = np.asarray(
            tree.query_ball_point(centers, radii, return_length=True), dtype=np.int64
        )
        occupied = np.flatnonzero(counts)
        for chunk in _pair_chunks(occupied, counts[occupied]):
            near = tree.query_ball_point(centers[chunk], radii[chunk])
            pairs = int(counts[chunk].sum())
            found = candidates[np.fromiter(itertools.chain.from_iterable(near), np.int64, pairs)]
            query = np.repeat(queries[chunk], counts[chunk])
            cosine = -np.einsum("ij,ij->i", inward[found], normals[query])
            # The limit has to be positive on its own: the cosine of two rounded unit normals
            # can exceed 1, the cosine of a limit of 0.
            facing_rad = limit_rad[query] - normal_error_rad[found]
            offset = points[found] - at[query]
            from_center = offset - ball_radius_m * normals[query]
            in_ball = (
                np.einsum("ij,ij->i", from_center, from_center)
                <= (ball_radius_m * (1.0 - _THIN_SECTION_RTOL)) ** 2
            )
            counted = (facing_rad > 0.0) & (cosine > np.cos(facing_rad)) & in_ball
            found, query, cosine = found[counted], query[counted], cosine[counted]
            offset = offset[counted]
            along = np.einsum("ij,ij->i", offset, normals[query])
            # Positive inside the ball; the diameter of the ball through each facing point.
            diameter = np.einsum("ij,ij->i", offset, offset) / along
            order = np.lexsort((found, diameter, query))
            first, start = np.unique(query[order], return_index=True)
            pair = order[start]
            # Of two points at the same diameter the one with the lower index counts, so the
            # result does not depend on the order of the groups.
            sooner = (diameter[pair] < met_diameter[first]) | (
                (diameter[pair] == met_diameter[first]) & (found[pair] < met[first])
            )
            first, pair = first[sooner], pair[sooner]
            met[first], met_diameter[first] = found[pair], diameter[pair]
            height = -np.einsum("ij,ij->i", offset[pair], inward[found[pair]])
            thickness[first] = np.maximum(along[pair], 2.0 * height / (1.0 + cosine[pair]))
    thin: NDArray[np.bool_] = met >= 0
    return thin, thickness[thin]


def _within_reach(
    at: NDArray[np.float64],
    normals: NDArray[np.float64],
    ball_radius_m: float,
    targets: NDArray[np.float64],
    axis: NDArray[np.float64],
) -> tuple[NDArray[np.int64], NDArray[np.int64]] | None:
    """The balls touching the surface at ``at`` and the targets that can lie in each other.

    A ball is ruled out when it ends before the first target or begins after the last one, along
    ``axis``, the mean normal of the targets, or along a coordinate axis; then a target in the same
    way. The targets are mostly the samples of one flat face and the balls stand on another one,
    out of reach, so this leaves few of them, and searching a tree for each takes far longer. No
    ball is ruled out that holds a target, nor a target in a ball.

    Returns:
        The positions of the balls and of the targets that are left; ``None`` when none are.
    """
    # Far above the rounding of the products.
    largest_m = float(max(abs(end) for x in (at, targets) for end in (x.min(), x.max())))
    margin_m = ball_radius_m + 2.0**7 * float(np.finfo(np.float64).eps) * largest_m
    balls = np.arange(len(at))
    left = np.arange(len(targets))
    centers = at + ball_radius_m * normals
    for k in range(-1, 3):
        across = centers @ axis if k < 0 else centers[balls, k]
        along = targets @ axis if k < 0 else targets[left, k]
        kept = (across >= along.min() - margin_m) & (across <= along.max() + margin_m)
        if not kept.any():
            return None
        balls, across = balls[kept], across[kept]
        low, high = across.min() - margin_m, across.max() + margin_m
        # Of a wall thinner than a ball all targets are left, millions of them on a fine grid.
        if along.min() < low or along.max() > high:
            left = left[(along >= low) & (along <= high)]
            if not len(left):
                return None
    return balls, left


def _facing_groups(
    inward: NDArray[np.float64],
    facing: NDArray[np.int64],
    normals: NDArray[np.float64],
    max_angle_rad: float,
) -> list[tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.float64]]]:
    """The facing points grouped by their inward normal, each group with the asked points
    (positions in ``normals``) that it can face and its mean normal; groups that face none are left
    out.

    A point next to a box edge has the other face of the edge in its ball, often with far
    more samples than the facing one. Those never face it, and in a group of their own they
    are not searched at all.
    """
    cells = np.floor(0.5 * (inward[facing] + 1.0) * _NORMAL_CELLS).astype(np.int64)
    cells = np.clip(cells, 0, _NORMAL_CELLS - 1)
    key = np.ravel_multi_index(tuple(cells.T), (_NORMAL_CELLS,) * 3)
    groups = []
    for value in np.unique(key):
        members = facing[key == value]
        axis = inward[members].mean(axis=0)
        axis /= np.linalg.norm(axis)
        spread = math.acos(min(1.0, float((inward[members] @ axis).min())))
        angle = np.arccos(np.clip(-(normals @ axis), -1.0, 1.0))
        queries = np.flatnonzero(angle <= max_angle_rad + spread + _ANGLE_MARGIN_RAD)
        if len(queries):
            groups.append((members, queries, axis))
    return groups


def _pair_chunks(
    queries: NDArray[np.int64], pairs: NDArray[np.int64]
) -> Iterator[NDArray[np.int64]]:
    """The queries in chunks of at most :data:`_SECTION_PAIR_CHUNK` pairs, or of a single
    query with more; ``pairs`` is the number of pairs of each query."""
    end = np.cumsum(pairs)
    start = 0
    while start < len(queries):
        done = int(end[start - 1]) if start else 0
        stop = int(np.searchsorted(end, done + _SECTION_PAIR_CHUNK, side="right"))
        stop = max(stop, start + 1)
        yield queries[start:stop]
        start = stop


def _needed_samples(triangles_m: NDArray[np.float64], spacing_m: tuple[float, float, float]) -> int:
    """Number of samples with :data:`SAMPLES_PER_VOXEL_FACE` per voxel face."""
    e1 = triangles_m[:, 1] - triangles_m[:, 0]
    e2 = triangles_m[:, 2] - triangles_m[:, 0]
    area = 0.5 * float(np.linalg.norm(np.cross(e1, e2), axis=1).sum())
    face = float(np.prod(np.sort(np.asarray(spacing_m))[:2]))
    return max(math.ceil(SAMPLES_PER_VOXEL_FACE * area / face), 1)


@dataclass(frozen=True)
class _Samples:
    """The surface samples of the measures on a grid with the given voxel edges."""

    points: NDArray[np.float64]
    index: NDArray[np.int64]
    stride: int
    """Every ``stride``-th sample gives about :data:`SAMPLES_PER_VOXEL_FACE` per voxel face
    (the thin-section measure uses those, see :func:`_thin_sections`)."""

    @classmethod
    def of(
        cls,
        triangles_m: NDArray[np.float64],
        spacing_m: tuple[float, float, float],
        ordered: OrderedTriangles | None = None,
    ) -> _Samples:
        """The samples, whatever the order of the triangles; ``ordered`` saves the sort."""
        if ordered is None:
            ordered = OrderedTriangles.of(triangles_m)
        # Of the sorted triangles too: the sum of the areas rounds differently in another order,
        # and one more sample moves every point.
        needed = _needed_samples(ordered.triangles_m, spacing_m)
        count = min(max(needed, _MIN_SAMPLES), _MAX_SAMPLES)
        return cls._spread(ordered, count, max(1, count // needed))

    @classmethod
    def for_warning(
        cls,
        triangles_m: NDArray[np.float64],
        spacing_m: tuple[float, float, float],
        ordered: OrderedTriangles | None = None,
    ) -> _Samples:
        """At least :data:`_WARNING_SAMPLES` samples; otherwise as :meth:`of`."""
        if ordered is None:
            ordered = OrderedTriangles.of(triangles_m)
        needed = _needed_samples(ordered.triangles_m, spacing_m)
        return cls._spread(ordered, min(max(needed, _WARNING_SAMPLES), _MAX_SAMPLES), 1)

    @classmethod
    def _spread(cls, ordered: OrderedTriangles, count: int, stride: int) -> _Samples:
        points, index = _surface_samples(ordered.triangles_m, count)
        return cls(points, ordered.position[index], stride)


def _measured(
    samples: _Samples,
    triangles_m: NDArray[np.float64],
    inward_normals: NDArray[np.float64] | None,
    thin_section_m: float,
    boundary: _Boundary,
    material: _Boundary,
    by_shell: ShellSections | None,
    max_queries: int = _MAX_THIN_SECTION_QUERIES,
) -> _ThinSections:
    """:func:`_thin_sections` toward the material, or inside each shell where only ``by_shell``
    tells a side."""
    index = samples.index
    shell: NDArray[np.int64] | None = None
    if inward_normals is None:
        if by_shell is None:
            raise ValueError("inward_normals or by_shell is needed for the thin-section measure")
        inward_normals, shell = by_shell.inward_normals, by_shell.face_shell[index]
        boundary = _Boundary(samples.points, index, by_shell.has_inside)
    return _thin_sections(
        samples.points,
        inward_normals[index],
        _normal_error_rad(triangles_m)[index],
        boundary,
        thin_section_m,
        samples.stride,
        max_queries,
        material=material,
        shell=shell,
    )


def check_fill(
    grid: VoxelGrid,
    triangles_m: NDArray[np.float64],
    mesh_volume_m3: float | None,
    *,
    voxel_volume_m3: float | None = None,
    inward_normals: NDArray[np.float64] | None = None,
    on_boundary: BoundaryTest | None = None,
    between_voids: BoundaryTest | None = None,
    has_material: BoundaryTest | None = None,
    thin_section_m: float | None = None,
    ordered: OrderedTriangles | None = None,
    by_shell: ShellSections | None = None,
) -> FillCheck:
    """Compare a voxel grid with the closed surface mesh it was filled from.

    Args:
        grid: The filled voxel grid.
        triangles_m: The triangles of the surface mesh, shape ``(n, 3, 3)``, in meters.
        mesh_volume_m3: The volume enclosed by the surface mesh; positive. Where bodies
            overlap, the sum of the body volumes (each minus its voids). ``None`` when it is not
            known, to leave the volume measure out.
        voxel_volume_m3: The voxel volume to compare, counted the same way as
            ``mesh_volume_m3`` (the stacked volume of
            :class:`~mrfoundry.mesh.voxelization.MaterialFill`); by default the volume of the
            inside voxels of ``grid``.
        inward_normals: Unit normal of every triangle, pointing into the material, shape
            ``(n, 3)``; ``None`` when the material side is not known (the thin-section
            measure is then not taken).
        on_boundary: Which surface points lie on the boundary of the material; ``None``
            when every point does (no overlapping bodies).
        between_voids: Which surface points have no material on either side
            (:meth:`~mrfoundry.geometry.shells.MaterialBoundary.between_voids`); they are left out
            of the total of the shares. ``None`` when none has.
        has_material: Which surface points have material on at least one side
            (:meth:`~mrfoundry.geometry.shells.MaterialBoundary.has_material`); where some
            point without an inside voxel nearby has none, the shares leave out all points that
            have none. ``None`` when every point has.
        thin_section_m: Thickness below which a section has fewer voxels across it than
            required; ``None`` to leave the thin-section measure out.
        ordered: The order of ``triangles_m``, when the caller has it; it saves time.
        by_shell: For the thin-section measure where ``inward_normals`` is ``None``: the inside of
            each shell. ``None`` leaves the measure out there.

    Returns:
        The measures of the module docstring. The order in which the triangles and their
        corners are listed does not matter, apart from the rounding of the last digits.
    """
    if mesh_volume_m3 is not None and not (math.isfinite(mesh_volume_m3) and mesh_volume_m3 > 0.0):
        raise ValueError(f"the mesh volume must be positive and finite, got {mesh_volume_m3!r}")
    if thin_section_m is not None and not (math.isfinite(thin_section_m) and thin_section_m > 0.0):
        raise ValueError(f"thin_section_m must be positive and finite, got {thin_section_m!r}")
    samples = _Samples.of(triangles_m, grid.spacing_m, ordered)
    boundary = _Boundary(samples.points, samples.index, on_boundary, between_voids)
    material = _Boundary(samples.points, samples.index, has_material)
    shares = _neighborhood_flags(
        grid, samples.points, boundary, material, material_known=inward_normals is not None
    ).shares()
    thin: _ThinSections | None = None
    if thin_section_m is not None and (inward_normals is not None or by_shell is not None):
        thin = _measured(
            samples,
            triangles_m,
            inward_normals,
            thin_section_m,
            boundary,
            material,
            by_shell,
        )
    return FillCheck(
        voxel_volume_m3=grid.volume_m3 if voxel_volume_m3 is None else voxel_volume_m3,
        mesh_volume_m3=mesh_volume_m3,
        unresolved_surface_fraction=shares.without_inside,
        unresolved_gap_fraction=shares.without_outside,
        thin_section_m=None if thin is None else thin_section_m,
        thin_section_fraction=None if thin is None else thin.share,
        thin_section_target_m=None if thin is None else thin.target_m,
        thin_section_skipped=thin_section_m is not None and thin is None,
        thin_section_by_shell=thin is not None and inward_normals is None,
    )


def finer_grid_finds_surface(
    grid: VoxelGrid,
    triangles_m: NDArray[np.float64],
    separates: BoundaryTest,
    ordered: OrderedTriangles | None = None,
) -> bool:
    """Whether a finer grid can bring back surface that has no inside voxel near it.

    For a surface whose triangles are not consistently oriented (issue #2571). The parity rule
    then fills the grid, and the common face of two overlapping bodies has no material on
    either side, so no grid puts an inside voxel next to it. The samples there are left out of
    the surface measure of the module docstring. What is left is a wall that vanished.

    Args:
        grid: The voxel grid, filled by the parity rule.
        triangles_m: The triangles of the surface mesh, shape ``(n, 3, 3)``, in meters.
        separates: Which surface points separate the inside from the outside
            (:class:`~mrfoundry.geometry.shells.ParitySurface`).
        ordered: As in :func:`check_fill`.

    Returns:
        Whether the share without those samples exceeds :data:`UNRESOLVED_SURFACE_TOLERANCE`.
    """
    samples = _Samples.of(triangles_m, grid.spacing_m, ordered)
    surface = _Boundary(samples.points, samples.index, separates)
    lost = np.flatnonzero(_neighborhood_flags(grid, samples.points, surface).without_inside)
    share = np.count_nonzero(surface.of(lost)) / len(samples.points)
    return bool(share > UNRESOLVED_SURFACE_TOLERANCE)


@dataclass(frozen=True, eq=False)
class LocatedFillCheck:
    """The surface, gap and thin-section measures located on the surface triangles.

    The measures of :func:`check_fill` are shares of surface sample points (see the module
    docstring). Here each sample point is attributed to the triangle it lies on: the same
    points, the same definitions and the same constants, counted per triangle instead of
    summed. The counts summed over all triangles give the shares of :func:`check_fill` on
    the same grid exactly. Every array has one entry per triangle of the surface mesh, in
    its order.

    The sample density is that of :func:`check_fill`: it follows the surface area and the
    voxel face, not the number of triangles, and the thin-section measure queries a
    thinner subset of the samples. A triangle with no sample point has no count and no
    flag: the measure says nothing about it, as in :func:`check_fill`. Its flag is then
    ``False`` for want of evidence, not because the place was checked and found resolved;
    :attr:`sampled` and :attr:`thin_section_sampled` tell the two apart. On a finely
    tessellated model most triangles can be without a sample.

    A flag is set by a single sample: it marks a place the measure counts, also when the
    share over the whole surface stays within its tolerance and :func:`check_fill` gives no
    warning (sharp edges, for example).

    Instances compare by identity: their fields are NumPy arrays.

    Attributes:
        samples: Sample points of the surface and the gap measure on each triangle, without those
            that the shares leave out.
        unresolved_surface_samples: Of them, those with no inside voxel in the
            3 x 3 x 3 neighborhood of their voxel (a thin wall lost).
        unresolved_gap_samples: Of them, those on the boundary of the material with no
            outside voxel in that neighborhood (a gap closed).
        thin_section_m: Thickness below which a section has fewer voxels across it than
            required, or ``None`` when the thin-section measure was not taken.
        thin_section_samples: Sample points queried by the thin-section measure on each
            triangle, or ``None`` when the measure was not taken.
        thin_section_hits: Of them, those on a section thinner than ``thin_section_m``, or
            ``None`` when the measure was not taken.
    """

    samples: NDArray[np.int64]
    unresolved_surface_samples: NDArray[np.int64]
    unresolved_gap_samples: NDArray[np.int64]
    thin_section_m: float | None = None
    thin_section_samples: NDArray[np.int64] | None = None
    thin_section_hits: NDArray[np.int64] | None = None

    @property
    def sampled(self) -> NDArray[np.bool_]:
        """Per triangle: whether the surface and the gap measure have a sample on it (the
        flags :attr:`unresolved_surface` and :attr:`unresolved_gap` say something)."""
        flags: NDArray[np.bool_] = self.samples > 0
        return flags

    @property
    def thin_section_sampled(self) -> NDArray[np.bool_] | None:
        """Per triangle: whether the thin-section measure queried a sample on it (the flag
        :attr:`thin_section` says something); ``None`` when the measure was not taken."""
        if self.thin_section_samples is None:
            return None
        flags: NDArray[np.bool_] = self.thin_section_samples > 0
        return flags

    @property
    def unresolved_surface(self) -> NDArray[np.bool_]:
        """Per triangle: whether a sample on it has no inside voxel nearby."""
        flags: NDArray[np.bool_] = self.unresolved_surface_samples > 0
        return flags

    @property
    def unresolved_gap(self) -> NDArray[np.bool_]:
        """Per triangle: whether a sample on it has no outside voxel nearby."""
        flags: NDArray[np.bool_] = self.unresolved_gap_samples > 0
        return flags

    @property
    def thin_section(self) -> NDArray[np.bool_] | None:
        """Per triangle: whether a queried sample on it lies on a section thinner than
        ``thin_section_m``; ``None`` when the measure was not taken."""
        if self.thin_section_hits is None:
            return None
        flags: NDArray[np.bool_] = self.thin_section_hits > 0
        return flags

    @property
    def unresolved_surface_fraction(self) -> float:
        """The summed share, :attr:`FillCheck.unresolved_surface_fraction`."""
        count = int(self.samples.sum())
        resolved = count - int(self.unresolved_surface_samples.sum())
        return float(1.0 - resolved / count)

    @property
    def unresolved_gap_fraction(self) -> float:
        """The summed share, :attr:`FillCheck.unresolved_gap_fraction`."""
        return int(self.unresolved_gap_samples.sum()) / int(self.samples.sum())

    @property
    def thin_section_fraction(self) -> float | None:
        """The summed share, :attr:`FillCheck.thin_section_fraction`."""
        if self.thin_section_samples is None or self.thin_section_hits is None:
            return None
        return int(self.thin_section_hits.sum()) / int(self.thin_section_samples.sum())


def _per_triangle(index: NDArray[np.int64], triangles: int) -> NDArray[np.int64]:
    """Number of the given samples (by the index of their triangle) on each triangle."""
    counts: NDArray[np.int64] = np.bincount(index, minlength=triangles).astype(np.int64)
    return counts


def locate_fill_check(
    grid: VoxelGrid,
    triangles_m: NDArray[np.float64],
    *,
    inward_normals: NDArray[np.float64] | None = None,
    on_boundary: BoundaryTest | None = None,
    between_voids: BoundaryTest | None = None,
    has_material: BoundaryTest | None = None,
    thin_section_m: float | None = None,
    ordered: OrderedTriangles | None = None,
    by_shell: ShellSections | None = None,
) -> LocatedFillCheck:
    """The surface, gap and thin-section measures of :func:`check_fill`, per triangle.

    Args:
        grid: The filled voxel grid.
        triangles_m: The triangles of the surface mesh, shape ``(n, 3, 3)``, in meters.
        inward_normals: As in :func:`check_fill`.
        on_boundary: As in :func:`check_fill`.
        between_voids: As in :func:`check_fill`.
        has_material: As in :func:`check_fill`.
        thin_section_m: As in :func:`check_fill`.
        ordered: As in :func:`check_fill`.
        by_shell: As in :func:`check_fill`.

    Returns:
        The sample counts and flags of each triangle; summed, the shares :func:`check_fill`
        gives with the same arguments.
    """
    if thin_section_m is not None and not (math.isfinite(thin_section_m) and thin_section_m > 0.0):
        raise ValueError(f"thin_section_m must be positive and finite, got {thin_section_m!r}")
    triangles = len(triangles_m)
    samples = _Samples.of(triangles_m, grid.spacing_m, ordered)
    boundary = _Boundary(samples.points, samples.index, on_boundary, between_voids)
    material = _Boundary(samples.points, samples.index, has_material)
    flags = _neighborhood_flags(
        grid, samples.points, boundary, material, material_known=inward_normals is not None
    )
    index = samples.index
    queried: NDArray[np.int64] | None = None
    hits: NDArray[np.int64] | None = None
    if thin_section_m is not None and (inward_normals is not None or by_shell is not None):
        thin = _measured(
            samples,
            triangles_m,
            inward_normals,
            thin_section_m,
            boundary,
            material,
            by_shell,
        )
        queried = _per_triangle(index[thin.queried], triangles)
        hits = _per_triangle(index[thin.queried[thin.thin]], triangles)
    return LocatedFillCheck(
        samples=_per_triangle(index[flags.in_total], triangles),
        unresolved_surface_samples=_per_triangle(index[flags.without_inside], triangles),
        unresolved_gap_samples=_per_triangle(index[flags.without_outside], triangles),
        thin_section_m=None if queried is None else thin_section_m,
        thin_section_samples=queried,
        thin_section_hits=hits,
    )


@dataclass(frozen=True)
class SectionShare:
    """Share of the surface on sections thinner than a given thickness.

    Attributes:
        thickness_m: The thickness.
        fraction: Share of the surface area on sections thinner than ``thickness_m`` (the
            thin-section measure of the module docstring with that threshold).
        section_m: When the share exceeds :data:`UNRESOLVED_SURFACE_TOLERANCE`, the section
            thickness below which only the tolerated share of the surface lies; ``None``
            otherwise.
    """

    thickness_m: float
    fraction: float
    section_m: float | None

    @property
    def within_tolerance(self) -> bool:
        """Whether the share is within :data:`UNRESOLVED_SURFACE_TOLERANCE`."""
        return self.fraction <= UNRESOLVED_SURFACE_TOLERANCE

    @property
    def limit_text(self) -> str:
        """The share next to its tolerance, for a message. The desktop app reads the share and
        the thickness from this text."""
        share = percent_above_limit_text(self.fraction, UNRESOLVED_SURFACE_TOLERANCE)
        return (
            f"{share} of the surface lies on sections thinner than "
            f"{mm_text(self.thickness_m)} mm, "
            f"at most {UNRESOLVED_SURFACE_TOLERANCE:.0%} is tolerated"
        )


def sections_thinner_than(
    triangles_m: NDArray[np.float64],
    inward_normals: NDArray[np.float64] | None,
    thickness_m: float,
    spacing_m: tuple[float, float, float],
    *,
    on_boundary: BoundaryTest | None = None,
    between_voids: BoundaryTest | None = None,
    has_material: BoundaryTest | None = None,
    for_warning: bool = False,
    ordered: OrderedTriangles | None = None,
    by_shell: ShellSections | None = None,
) -> SectionShare:
    """The thin-section measure with any threshold, sampled as on a grid of ``spacing_m``.

    The thinnest-wall estimate takes only the ridges of the distance field, so a section
    without a ridge of its own (a web shorter than it is thick between two thicker
    sections, found in the review of #306) is not seen by it: a share above the tolerance
    with ``thickness_m`` the smallest wall the estimate allows says the estimate is too
    large (:mod:`mrfoundry.mesh.generate`).

    Args:
        triangles_m: The triangles of the surface mesh, shape ``(n, 3, 3)``, in meters.
        inward_normals: Unit normal of every triangle, pointing into the material; ``None`` when
            that side is not known.
        thickness_m: The threshold; positive.
        spacing_m: Voxel edges that set the sample density (as in :func:`check_fill`).
        on_boundary: Which surface points lie on the boundary of the material; ``None``
            when every point does.
        between_voids: As in :func:`check_fill`.
        has_material: Which surface points have material on at least one side; the others are left
            out. ``None`` when every point has.
        for_warning: Whether the share only decides a warning. It then takes at least
            :data:`_WARNING_SAMPLES` points (issue #2618). Without it the points are
            those of the fill check, from which the automatic grid is chosen.
        ordered: As in :func:`check_fill`.
        by_shell: As in :func:`check_fill`; one of it and ``inward_normals`` is needed.

    Returns:
        The share and, above the tolerance, the section thickness at the tolerated share.
    """
    if not (math.isfinite(thickness_m) and thickness_m > 0.0):
        raise ValueError(f"thickness_m must be positive and finite, got {thickness_m!r}")
    sampled = _Samples.for_warning if for_warning else _Samples.of
    samples = sampled(triangles_m, spacing_m, ordered)
    thin = _measured(
        samples,
        triangles_m,
        inward_normals,
        thickness_m,
        _Boundary(samples.points, samples.index, on_boundary, between_voids),
        _Boundary(samples.points, samples.index, has_material),
        by_shell,
        _WARNING_SAMPLES if for_warning else _MAX_THIN_SECTION_QUERIES,
    )
    return SectionShare(thickness_m=thickness_m, fraction=thin.share, section_m=thin.target_m)


def fill_check_warnings(check: FillCheck, *, finer_possible: bool = True) -> list[RuleWarning]:
    """Warnings (rule 11) that part of the solid is not resolved by the grid.

    With ``finer_possible=False`` the cell limit set the grid: the warnings then say so instead of
    the advice to give a finer spacing.
    """
    warnings: list[RuleWarning] = []
    finer = FINER_INPUT_ADVICE if finer_possible else FINER_NOT_POSSIBLE
    prefix = "part of the solid is not resolved by the voxel grid"
    if check.mesh_volume_m3 is None:
        # Only where the caller asked for the measure: a given thinnest wall leaves it out.
        thin_text = ""
        if check.thin_section_skipped:
            thin_text = (
                f"{THIN_SECTIONS_NOT_CHECKED}, so thin parts can be missing from the grid "
                "and an estimated thinnest wall can be too large; "
            )
        elif check.thin_section_by_shell:
            thin_text = (
                f"{THIN_SECTIONS_BY_SHELL}: a thin wall between an outer surface and a void, or "
                "between two bodies, was not looked for, nor were small narrow places, so such "
                "parts can be missing from the grid and an estimated thinnest wall can be too "
                "large; "
            )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=SURFACE_ORIENTATION_QUANTITY,
                value=None,
                valid_range=None,
                message=(
                    "the voxel volume was not checked against the model: the triangles of the "
                    "surface mesh are not consistently oriented, so the volume they enclose is "
                    "not known; where bodies overlap, the voxel grid is empty, whatever its "
                    f"spacing; {thin_text}repair the orientation in CAD"
                ),
            )
        )
    deviation = check.volume_deviation
    if deviation is not None and not check.volume_resolved:
        deviation_text = percent_above_limit_text(deviation, VOLUME_DEVIATION_RTOL, sign="+")
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=VOLUME_DEVIATION_QUANTITY,
                value=deviation,
                valid_range=ValidityRange(
                    min=-VOLUME_DEVIATION_RTOL, max=VOLUME_DEVIATION_RTOL, unit="1"
                ),
                message=(
                    f"{prefix}: the voxel volume differs from the volume enclosed by the "
                    f"surface mesh by {deviation_text} (at most "
                    f"{VOLUME_DEVIATION_RTOL:.0%} allowed), so walls thinner than a voxel "
                    f"may be missing; {finer}"
                ),
            )
        )
    if not check.surface_resolved:
        cause = f"walls thinner than a voxel are missing from the grid; {finer}"
        if check.mesh_volume_m3 is None:
            cause = (
                "the overlap of bodies or walls thinner than a voxel are missing from the grid; "
                "repair the orientation of the triangles in CAD first, because a finer voxel "
                "spacing does not fill an overlap"
            )
        surface_text = percent_above_limit_text(
            check.unresolved_surface_fraction, UNRESOLVED_SURFACE_TOLERANCE
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=UNRESOLVED_SURFACE_QUANTITY,
                value=check.unresolved_surface_fraction,
                valid_range=ValidityRange(min=0.0, max=UNRESOLVED_SURFACE_TOLERANCE, unit="1"),
                message=(
                    f"{prefix}: {surface_text} of its surface has no "
                    f"voxel inside the solid within one voxel (at most "
                    f"{UNRESOLVED_SURFACE_TOLERANCE:.0%} allowed), so {cause}"
                ),
            )
        )
    if not check.gaps_resolved:
        gap_text = percent_above_limit_text(
            check.unresolved_gap_fraction, UNRESOLVED_SURFACE_TOLERANCE
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=UNRESOLVED_GAP_QUANTITY,
                value=check.unresolved_gap_fraction,
                valid_range=ValidityRange(min=0.0, max=UNRESOLVED_SURFACE_TOLERANCE, unit="1"),
                message=(
                    f"{prefix}: {gap_text} of its surface has no "
                    f"voxel outside the solid within one voxel, apart from gaps between separate "
                    f"bodies (at most {UNRESOLVED_SURFACE_TOLERANCE:.0%} allowed), so gaps "
                    "narrower than a voxel are closed on the grid, which joins the metal on both "
                    f"sides; {'give a finer voxel spacing' if finer_possible else finer}; bodies "
                    "that touch on a curved face can leave such gaps between them: merge them in "
                    "CAD"
                ),
            )
        )
    return warnings


def _rounded_down(value: float) -> float:
    """A positive ``value`` to six significant digits, rounded down.

    A proposed largest voxel edge must not be rounded up: a section would then get slightly
    fewer voxels than required and count as thin again. The value is taken up to the
    tolerance of the thin-section threshold, so that a rounding error of the last bit
    (0.0019999999999999996) does not cost a digit.
    """
    digits = decimal.Context(prec=6, rounding=decimal.ROUND_FLOOR)
    return float(digits.create_decimal(value * (1.0 + 0.5 * _THIN_SECTION_RTOL)))


def thin_section_warnings(
    check: FillCheck,
    *,
    denser_spacing_m: float | None = None,
    confirmed: bool = True,
    finer_possible: bool = True,
) -> list[RuleWarning]:
    """Warning (rule 11) that part of the surface lies on sections with too few voxels.

    The thinnest-wall estimate may not see such a section (a short web between thicker
    sections), so the grid may be too coarse for it although the estimate is resolved.

    Args:
        check: The fill check of the grid.
        denser_spacing_m: Largest voxel edge of a denser grid to propose (issue #1670);
            positive. ``None`` leaves the proposal out.
        confirmed: Whether the thin-section measure was taken for the grid of that edge and
            is within its tolerance there; otherwise the warning says that the proposed
            grid may still be too coarse.
        finer_possible: ``False`` when the cell limit set the grid: the warning then says so
            instead of the advice to give a finer spacing.
    """
    if denser_spacing_m is not None and not (
        math.isfinite(denser_spacing_m) and denser_spacing_m > 0.0
    ):
        raise ValueError(f"denser_spacing_m must be positive and finite, got {denser_spacing_m!r}")
    share = check.thin_section_fraction
    if share is None or check.sections_resolved:
        return []
    assert check.thin_section_m is not None  # measured together with the share
    share_text = percent_above_limit_text(share, UNRESOLVED_SURFACE_TOLERANCE)
    proposal = ""
    if denser_spacing_m is not None:
        proposal = "; a denser grid with voxel edges of at most "
        proposal += f"{mm_text(denser_spacing_m)} mm "
        proposal += "is within this tolerance" if confirmed else "may need a further refinement"
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=THIN_SECTION_QUANTITY,
            value=share,
            valid_range=ValidityRange(min=0.0, max=UNRESOLVED_SURFACE_TOLERANCE, unit="1"),
            message=(
                f"{share_text} of the surface lies on sections thinner than "
                f"{mm_text(check.thin_section_m)} mm, which get fewer voxels across them than "
                f"required (at most {UNRESOLVED_SURFACE_TOLERANCE:.0%} allowed), so the "
                "distance field there and the thinnest-wall estimate are unreliable; "
                f"{FINER_INPUT_ADVICE if finer_possible else FINER_NOT_POSSIBLE}{proposal}"
            ),
        )
    ]
