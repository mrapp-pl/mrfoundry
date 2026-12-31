"""The surface of a casting split among the regions of a voxel grid (ADR 0005).

A quantity of a region that depends on its surface (the cooling area of a solidification
modulus, the interface between the metal and the mold) needs the true area of that surface.
Counted from voxel faces it is too large: the faces of a voxel staircase overestimate the
area of an oblique or curved surface by up to a factor of ``sqrt(3)``, however fine the
grid. :func:`attribute_surface` takes the area from the surface mesh instead and gives every
part of it to the region of the nearest voxels.

It is used by :mod:`mrfoundry.analysis.modulus` (the cooling area of a region) and by
:mod:`mrfoundry.mesh.material_domain` (the ratio of the voxel interface to the surface of the
metal).

Surface attribution
-------------------

Every triangle of the surface mesh is split into ``s x s`` congruent sub-triangles, with
``s`` chosen so that a sub-triangle edge is at most the smallest voxel edge
(:data:`SURFACE_SAMPLES_PER_VOXEL_EDGE` per edge); the centroid of each sub-triangle carries
its area. A long, thin triangle would get far more sub-triangles than its area needs, because
``s`` follows from its length alone. A triangle whose squared longest edge is more than
:data:`_SLENDER_RATIO` times its area is therefore cut across that edge into strips first,
about as wide as they are high or, for a lower triangle, as long as a voxel edge
(:func:`_strips`); the triangles of the strips are then split in the same way. So the number of
samples follows the area, or the length where a triangle is thinner than a voxel edge.
The areas of all sub-triangles add up to the triangle area exactly, so a region
that owns the whole surface gets exactly the mesh area: the only discretization error of
``A`` is the attribution along the borders between regions, at most about one voxel wide.
When this takes more than :data:`MAX_SURFACE_SAMPLES` samples, all of them are made larger
alike, and the borders are resolved to the edge of the larger samples
(``SurfaceAttribution.border_width_voxels``); :func:`coarse_samples_warning` then gives a
warning.

A sample point is attributed to the region of the nearest voxel center with a nonzero
label among the 27 voxels around it. A point with no labeled voxel among them lies on a
part of the solid the grid does not resolve (a wall thinner than a voxel, compare
:mod:`mrfoundry.mesh.fill_check`). Its area is reported as unattributed, and
``far_area_by_label_m2`` says to which region it goes when the volume has the metal of that part
too: the region of the voxel of the mask that is nearest to the voxel holding the point, the same
rule as for the metal (:mod:`mrfoundry.mesh.volume_attribution`, issue #2528). Area without metal
on either side goes to no region.

Separate bodies keep their own surface: only the voxels of the body that the point lies on are
looked at (:mod:`mrfoundry.mesh.body_parts`, issue #2598).

A point in the layer of cells just beyond the grid (at most one voxel edge outside it along
each axis) counts as a point of the border voxel next to it: the faces of the casting can
lie on the border of the grid (the default bounding-box alignment) or a fraction of a voxel
beyond it. A point farther outside has no voxel of the grid among the 27 around it, so it is
left unattributed and goes to no region: a surface mesh that does not match the grid (another
unit, a shifted or transformed model) gives the unattributed-surface warning instead of a modulus
that looks valid.

Internal surface
----------------

The surface mesh of a model with several bodies holds the faces where two bodies touch
twice, once per body, and the faces of a body that reach into another body once. Neither
is casting surface. Only the surface of the union of the bodies counts as cooling surface
(:func:`mrfoundry.geometry.material_surface.material_surface`, which cuts the triangles where the
surfaces cross); the rest of the area is *internal* (``internal_area_m2``) and enters neither ``A``
nor the unattributed area. The triangles are cut, not tested at the sample points: two bodies that
share a curved surface have facets that do not match, and the middle of a facet lies deepest, so
the samples of both copies lay inside the other body (issue #2601).

Two bodies that touch along a curved surface, a round neck in its hole for example, leave slits
between the facets, and both sides of a slit count, as :func:`material_surface` describes under "Not
covered". Where the import recorded the error of its tessellation, a caller can have the gaps that
are no wider than it count as contact (``contact_gap_m``,
:func:`~mrfoundry.geometry.surface_mesh.contact_gap_m`; the modulus does, issue #2673), and
:mod:`mrfoundry.mesh.contact_gaps` finds the sample points in them. Both sides of the gap are
internal surface, and ``contact_gap_area_by_label_m2`` says how much each region lost. A real gap
that narrow is lost with them, and so is the strip beside a contact where the two surfaces part at a
small angle.

For this the bodies must be told apart. A closed surface mesh in which every body has
vertices of its own, as after an import, gives them: its shells are taken as they are. Bare
triangles, or a mesh that is not closed vertex by vertex, are joined into a surface mesh first
(equal vertices merged, touching bodies separated as on import,
:mod:`mrfoundry.geometry.mesh_cleanup`). Two overlapping bodies that share a complete edge or
a whole triangle cannot always be told apart after that, so a caller that has the mesh gives
the mesh, not its triangles. Where the bodies stay unknown, all of the surface counts as
casting surface. If two of them can then have surface inside each other,
``SurfaceAttribution.bodies_known`` is false, and :func:`unknown_bodies_warning` gives a
warning. The bodies of an open surface that are near each other are not known either.
Joined triangles of two bodies with inner corners at a shared loop of edges can be separated
the wrong way round. The shells are then not the real bodies and can cross themselves, but as a
rule they enclose the same material, so the area stays right (issue #2461). It does not where such
a shell encloses more volume inwards than outwards and so counts as an inverted body (one such model
was 23 % off), nor where all the triangles end up in one shell.

A shell that runs through itself, such as a swept bar whose last arm passes through its first,
has faces inside its own metal, which are internal surface too (issue #2519). It is found by
:func:`~mrfoundry.geometry.self_crossing.crossed_shells`, which leaves out crossings that are small
or as thin as the error of the tessellation, and at an edge it shares with another shell by
:func:`~mrfoundry.geometry.shells.self_crossing_shells`. A
part that is turned inside out holds no metal in the grid, and its faces are not internal surface.
In a void that runs through itself, the faces of one part inside the other have no metal on either
side, so they are internal surface as well.

A single shell that does not run through itself is taken to have no internal surface, also where
one end of it only touches its side. Example: a 100 mm
cube with a riser of the same footprint, 50 mm high, as a second body: ``A`` is 800 cm2, as for
the fused 100 x 100 x 150 mm block, not the 1000 cm2 of both surfaces.

Where the faces of two overlapping bodies coincide with the material on the same side (a
riser flush with a side of the casting it reaches into), both copies lie on the boundary of
the material, but the metal cools through that surface once. Only the copy of the shell
that comes first in the rebuilt mesh counts; the other copy is internal surface. The triangles are
cut where a copy ends (:meth:`~mrfoundry.geometry.material_surface.MaterialSurface.cut_at_copies`),
so that none of them lies partly on one, and the area does not depend on the voxel size
(issue #3014). Not cut are facets tilted against each other by more than 0.01, as those of two
curved surfaces that do not line up; and copies tilted by about one contact tolerance over their
length can be cut in the wrong place. There the samples resolve the border. A sample
point is such a second copy when it lies on the cut surface of an earlier shell whose material is
on the same side, within :data:`_COINCIDENT_CONTACTS` contact tolerances across the surface (and
:data:`_BESIDE_CONTACTS` along it). The first is some way above the offset of the
material test of :func:`material_surface`, which leaves out the copies that lie deeper, so of two
bodies one copy counts at any distance (issue #2684). Only the cut surface is looked at, so of many
copies next to each other the first that is not inside another one always counts. The surface of a
void inside another void has no metal on either side and is no cut surface (issue #2685). The
triangles of earlier shells in the same plane as a triangle are found once, from the triangles,
allowing for the tilt that rounding gives the normal of a long, narrow triangle and for the facets
of a shared curved surface that do not line up
(:data:`_COPLANAR_SEARCH_RADIUS`, :func:`_extra_tilt_rad`). Example: the riser of the example above
reaching 50 mm into the cube, its four sides flush with those of the cube: ``A`` is again 800 cm2,
not the 1000 cm2 of both outer surfaces.

Memory
------

The attribution keeps nothing per surface sample. The sample points, their areas, their
voxels, the labels around them and the test for second copies are computed for at most
``_CHUNK`` samples at a time. Only the surface that is cut where bodies meet is held as a whole; it
grows with the triangles. The 27 voxels around a point are visited one after the
other; only a running sum of the area is kept per region. The strips of the long, thin
triangles are built for about ``_SPLIT_PIECES`` pieces at a time, or for one triangle.
The label array is used as given, without a copy (a boolean mask as a ``uint8`` view);
checking it takes a few one-byte arrays of the grid. The measured memory is in
:mod:`mrfoundry.analysis.modulus`, "Memory".

All quantities are SI. Nothing here is a physical constant; the numerical parameters are
named and marked as such.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.geometry.self_crossing import crossed_shells
from mrfoundry.geometry.shells import (
    MaterialBoundary,
    ShellRole,
    ShellStructure,
    find_shells,
    self_crossing_shells,
)
from mrfoundry.geometry.surface_mesh import CONTACT_FRACTION, SurfaceMesh, recorded_deflection_m
from mrfoundry.geometry.turned_boxes import near_pairs_of_one_shell
from mrfoundry.mesh.body_parts import body_parts, divides_the_casting
from mrfoundry.mesh.contact_gaps import ContactGaps
from mrfoundry.mesh.nearest_voxel import FAR_VOXELS, nearest_labels
from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = [
    "MAX_SURFACE_SAMPLES",
    "SURFACE_BODIES_QUANTITY",
    "SURFACE_BORDER_WIDTH_QUANTITY",
    "SURFACE_SAMPLES_PER_VOXEL_EDGE",
    "SurfaceAttribution",
    "attribute_label_arrays",
    "attribute_labels",
    "attribute_surface",
    "checked_labels",
    "checked_triangles",
    "coarse_samples_warning",
    "joined_surface",
    "unknown_bodies_warning",
]

SURFACE_SAMPLES_PER_VOXEL_EDGE: Final = 1.0
"""Sub-triangle edges per smallest voxel edge in the surface attribution. A numerical
parameter, not a physical constant."""

MAX_SURFACE_SAMPLES: Final = 40_000_000
"""Largest number of surface sample points of one body beyond the one that every triangle takes;
above it all samples of the body are made larger alike (the total area stays exact, only the
attribution along region borders gets coarser). A software limit, not a physical constant.

It leaves room for the finer grid of 50 million cells that an analysis chooses by itself: a plate 16
voxels thick that fills such a grid takes 26 million samples. The memory does not grow with the
samples, but the time does: a million took 0.3 to 1.6 s in measurements on 4 CPUs, that plate 18 s
and a plate at the limit about 50 s. Separate bodies have the limit each, so many large thin bodies
take longer. With the earlier limit of 4 million the finer grid warned about borders that were finer
than on the first grid of 1 million cells, which gave no warning. On two castings the moduli of the
zones differ by at most 0.05 % between the two limits; with many narrow zones the difference can be
larger."""

SURFACE_BORDER_WIDTH_QUANTITY: Final = "surface_border_width_voxels"
"""Quantity of the warning that the limit on the surface samples makes the borders of the
regions on the surface coarser than the grid."""

SURFACE_BODIES_QUANTITY: Final = "surface_bodies"
"""Quantity of the warning that the bodies of the surface cannot be told apart."""

# Number of surface sample points attributed at once: it bounds the working memory of the
# attribution that does not grow with the surface (module docstring, "Memory"). A software
# parameter.
_CHUNK: Final = 65_536
# Squared longest edge over the area of a triangle above which it is slender. Splitting a
# triangle into ``s x s`` takes at most this many samples per squared edge of area; the value
# is 2.3 for an equilateral triangle, 4 for half a square and 5 for half a 1 x 2 rectangle.
# A software parameter.
_SLENDER_RATIO: Final = 8.0
# About how many pieces the slender triangles cut at once have. A software parameter for
# memory; the order of the samples, and so the last digits of the sums, depend on it.
_SPLIT_PIECES: Final = 32_768
# How much narrower than its largest width a strip of a slender triangle is made: above the
# rounding of its diagonal. A numerical tolerance.
_WIDTH_RTOL: Final = 1e-9
# Relative accuracy of the sample edge that keeps the samples to the limit. A software
# parameter.
_EDGE_RTOL: Final = 1e-3
# Owner of a sample point on internal surface (module docstring, "Internal surface") while
# the attribution runs; region labels are never negative. A marker, not a number.
_INTERNAL: Final = -1
_NEIGHBOR_OFFSETS: Final = np.array(list(np.ndindex(3, 3, 3)), dtype=np.int64) - 1
# Distance, as a fraction of the bounding-box diagonal, within which the bounding boxes
# of two shells are near each other, so that they can share surface. Far above the contact
# tolerance of material_surface (1e-6 of the diagonal near the origin) and never below it, so no
# pair that touches is missed. The surface is cut only where there is such a pair. A numerical
# parameter, not a physical constant.
_NEAR_OTHER_SHELL_FRACTION: Final = 1e-3
# Largest distance, in contact tolerances of the mesh, at which a sample point lies
# on a triangle of another shell (module docstring, "Internal surface"). Of two copies farther apart
# than the offset of the material test of material_surface, that test leaves out the deeper one. It
# tests a piece of a triangle at its center, so where one copy is tilted, a piece that stays can be
# a few offsets deep at a corner: up to as many as it has corners. The limit is above that
# for the usual pieces. The price: a real sheet is taken for a copy of the face under it when the
# sheet and the gap below it are together thinner than this (near the origin 3 micrometers for a
# model with a diagonal of 0.3 m, 60 for one of 6 m; for any of them about 50 at 10 m from it). A
# numerical tolerance, not a physical constant.
_COINCIDENT_CONTACTS: Final = 10.0
# How far beyond an edge of that triangle, along its plane, the point may lie, in contact
# tolerances. It only bridges the rounding between neighboring pieces, and must stay small: the
# side of a body beside a contact continues the side of the other body, and is no copy of it. A
# numerical tolerance, not a physical constant.
_BESIDE_CONTACTS: Final = 0.5
# Which search for the pairs of one shell is taken: the number of triangles whose pairs are counted
# to estimate those the centroids find, and the time of the search by centroids per such pair and
# per triangle, in comparisons of two boxes. Software parameters, measured on bars, spheres, cones
# and cylinders: they change the time, not the result.
_SEARCH_SAMPLES: Final = 32
_TESTS_PER_PAIR: Final = 6.0
_TESTS_PER_TRIANGLE: Final = 400.0
# A corner with a smaller sine of its angle has no direction that rounding leaves alone. A numerical
# tolerance, not a physical constant.
_SMALLEST_SINE: Final = 1e-12
# Radius of the search for triangles of other shells in the same plane as a triangle, in the
# space of the unit normal and the distance of the plane from the center of the bounding box
# (as a fraction of its diagonal), and the tilt, in radians, by which the planes of two
# coplanar triangles may differ when they are paired. Rounding the corners tilts the normal
# of a triangle by about the rounding over its width: far less, unless a triangle with
# single-precision corners is narrower than about 1e-4 of its largest coordinate. The
# exact test on the points then decides. For narrower triangles and for models
# farther away :func:`_extra_tilt_rad` adds to it. A software parameter.
_COPLANAR_SEARCH_RADIUS: Final = 1e-3
# Tilt of a triangle against a copy, in contact tolerances over its smallest altitude.
# Two surfaces drawn over the same curve with facets that do not line up are both kept where the
# gap between them is within the tolerance. The gap between a facet of width w and its arc is a
# quarter of w times half the angle of the facet, so that half angle is at most 4 tolerances over w;
# rounding the corners tilts a facet by less than half a tolerance over w (issue #2825). A software
# parameter.
_TILT_CONTACTS: Final = 5.0
# Largest extra tilt, in radians: it bounds the search where a triangle is a sliver. A software
# parameter.
_MAX_EXTRA_TILT_RAD: Final = 0.25
# Least cosine of the angle between the normals of a pair: that of the largest tilt that the two
# parameters above and the search radius allow. Over the length of a long triangle that tilt reaches
# far across the surface, and without this test the first strip of a wall beside an edge of a
# long, narrow rib counted as a copy of the face next to it. It follows from the parameters above.
_LEAST_COSINE: Final = math.cos(_COPLANAR_SEARCH_RADIUS + 2.0 * _MAX_EXTRA_TILT_RAD)


def joined_surface(
    surface: SurfaceMesh | NDArray[np.float64],
) -> tuple[SurfaceMesh, NDArray[np.bool_]] | None:
    """The surface as a mesh whose shells are the bodies and voids (module docstring).

    A mesh that is closed vertex by vertex is taken as it is. Bare triangles, or another mesh,
    are joined at equal corners, and touching bodies are separated.

    Returns:
        The mesh, and which of the triangles of ``surface`` it holds, in their order (those
        whose corners coincide are left out of a joined one); ``None`` when no triangle is left.
    """
    faces = (
        surface.faces
        if isinstance(surface, SurfaceMesh)
        else np.arange(3 * len(surface)).reshape(-1, 3)
    )
    if not len(faces):
        return None
    face_count = len(faces)
    if isinstance(surface, SurfaceMesh) and _is_closed(faces):
        return surface, np.ones(face_count, dtype=bool)
    corners = surface.triangles_m if isinstance(surface, SurfaceMesh) else surface
    mesh = SurfaceMesh.from_arrays(corners.reshape(-1, 3), np.arange(3 * face_count).reshape(-1, 3))
    faces = mesh.faces
    # Triangles whose corners coincide carry no area, and the separation needs them gone.
    kept = (
        (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
    )
    if not kept.any():
        return None
    if not kept.all():
        mesh = SurfaceMesh.from_arrays(mesh.vertices_m, faces[kept], merge_vertices=False)
    mesh, _ = separate_touching_bodies(mesh)
    return mesh, kept


@dataclass(frozen=True)
class SurfaceAttribution:
    """The casting surface split among the regions of a label array.

    Attributes:
        area_by_label_m2: Cooling area of each label that owns part of the surface.
        unattributed_area_m2: Casting surface area with no labeled voxel among the 27
            voxels around it.
        unattributed_without_metal_m2: The part of it with no metal on either side: the faces of
            a part that is turned inside out, of a void that reaches the outside of its body, and of
            a second body in two voids that overlap. No voxel grid, however fine, has metal there.
        total_area_m2: Area of the surface mesh (the sum of all the above and the
            internal area).
        internal_area_m2: Area of the surface mesh that is not on the boundary of the
            material (faces where separate bodies touch or overlap, and the second copy of
            a face that two overlapping bodies share, module docstring); not casting
            surface.
        border_width_voxels: Largest edge of a sub-triangle in smallest voxel edges, where
            :data:`MAX_SURFACE_SAMPLES` makes it larger than one: the borders between the
            regions, and around curved faces that are there twice, are resolved to this width.
            1 also when one region is the whole casting, no two bodies and no two voids are near
            each other and none runs through itself, because then there is no such border.
        bodies_known: Whether the bodies of the surface could be told apart (module docstring,
            "Internal surface"). If not, the internal surface is part of the areas above. Also
            true for bodies that are apart from each other, which have no internal surface.
        far_area_by_label_m2: The unattributed area by the region of the nearest voxel of the
            casting, at any distance, as its metal is given to the regions. It is part of
            ``unattributed_area_m2``, which also holds what belongs to no region: the area without
            metal, the area beyond the grid and that nearest to a voxel without a label.
            :meth:`with_far_surface` gives it to the regions.
        contact_gap_area_by_label_m2: The part of the internal area that lies in gaps between two
            bodies that count as contact (module docstring), by the label it would belong to; 0 is
            for surface with no labeled voxel near it. Empty without such gaps.
        far_contact_gap_area_by_label_m2: The part of label 0 in ``contact_gap_area_by_label_m2`` by
            the region of the nearest voxel of the casting, as in ``far_area_by_label_m2``.
        contact_gap_m: The width up to which a gap counted as contact.
    """

    area_by_label_m2: dict[int, float]
    unattributed_area_m2: float
    total_area_m2: float
    internal_area_m2: float = 0.0
    border_width_voxels: float = 1.0
    bodies_known: bool = True
    unattributed_without_metal_m2: float = 0.0
    far_area_by_label_m2: dict[int, float] = field(default_factory=dict)
    contact_gap_area_by_label_m2: dict[int, float] = field(default_factory=dict)
    far_contact_gap_area_by_label_m2: dict[int, float] = field(default_factory=dict)
    contact_gap_m: float = 0.0

    @property
    def casting_area_m2(self) -> float:
        """Area of the casting surface: the surface mesh without its internal surface."""
        return self.total_area_m2 - self.internal_area_m2

    @property
    def unattributed_fraction(self) -> float:
        """Share of the casting surface left unattributed (0 for an empty surface)."""
        casting = self.casting_area_m2
        if casting <= 0.0:
            return 0.0
        return self.unattributed_area_m2 / casting

    def with_far_surface(self) -> SurfaceAttribution:
        """The same with the area far from every voxel given to the region of the nearest one.

        Only for a surface that is known to be that of the grid (module docstring).
        """
        if not self.far_area_by_label_m2 and not self.far_contact_gap_area_by_label_m2:
            return self
        in_gaps = dict(self.contact_gap_area_by_label_m2)
        if self.far_contact_gap_area_by_label_m2:
            of_no_region = in_gaps.pop(0, 0.0)
            in_gaps = _added_up([in_gaps, self.far_contact_gap_area_by_label_m2])
            rest_m2 = of_no_region - math.fsum(self.far_contact_gap_area_by_label_m2.values())
            in_gaps[0] = max(rest_m2, 0.0)
        rest_m2 = self.unattributed_area_m2 - math.fsum(self.far_area_by_label_m2.values())
        return replace(
            self,
            area_by_label_m2=_added_up([self.area_by_label_m2, self.far_area_by_label_m2]),
            # Not below the part without metal, by the rounding of the sums.
            unattributed_area_m2=max(rest_m2, self.unattributed_without_metal_m2),
            far_area_by_label_m2={},
            contact_gap_area_by_label_m2=in_gaps,
            far_contact_gap_area_by_label_m2={},
        )


def coarse_samples_warning(attribution: SurfaceAttribution) -> RuleWarning | None:
    """The warning that the borders on the surface are coarser than the grid (rule 11), or
    ``None``."""
    width = attribution.border_width_voxels
    if width <= 1.0:
        return None
    width_text, limit_text = outside_limit_texts(width, 1.0, side="above", value_spec=".3g")
    return RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity=SURFACE_BORDER_WIDTH_QUANTITY,
        value=width,
        valid_range=ValidityRange(min=0.0, max=1.0, unit="1"),
        message=(
            f"the surface of the casting is large for this voxel spacing: the limit of "
            f"{MAX_SURFACE_SAMPLES} surface samples resolves the borders between the parts of "
            f"the surface to {width_text} voxel edges instead of {limit_text}, so the cooling "
            f"area of a small region can be wrong; a finer voxel spacing does not help"
        ),
    )


def unknown_bodies_warning(attribution: SurfaceAttribution) -> RuleWarning | None:
    """The warning that the surface inside other bodies is counted too, because the bodies
    cannot be told apart (rule 11), or ``None``."""
    if attribution.bodies_known:
        return None
    return RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity=SURFACE_BODIES_QUANTITY,
        message=(
            "the bodies of the surface mesh cannot be told apart, because the surface is open or "
            "their triangles are not consistently oriented or share edges; where bodies touch or "
            "overlap, the faces inside the casting count as casting surface, so the cooling area "
            "can be too large and the modulus too small; join the bodies into one in the CAD "
            "program, or close the surface and repair the orientation of the triangles"
        ),
    )


def checked_triangles(triangles_m: ArrayLike) -> NDArray[np.float64]:
    array = np.asarray(triangles_m, dtype=np.float64)
    if array.ndim != 3 or array.shape[1:] != (3, 3):
        raise ValueError(f"triangles must have shape (n, 3, 3), got {array.shape}")
    if not np.all(np.isfinite(array)):
        raise ValueError("triangle coordinates must be finite")
    return array


def checked_labels(grid: VoxelGrid, labels: ArrayLike) -> NDArray[np.integer[Any]]:
    """The label array, validated, without a copy where its type allows (see "Memory").

    A boolean array is read as 0 and 1 (an ``uint8`` view); an ``uint64`` array is
    converted to ``int64`` so that its labels mix with the ``int64`` results; any other
    integer type is kept as it is.
    """
    array = np.asarray(labels)
    if array.shape != grid.shape:
        raise ValueError(f"labels shape {array.shape} does not match the grid {grid.shape}")
    if array.dtype.kind not in "biu":
        raise ValueError(f"labels must be integers or booleans, got {array.dtype}")
    if array.dtype.kind == "b":
        array = array.view(np.uint8)
    elif array.dtype == np.uint64:
        if array.size and int(array.max()) > np.iinfo(np.int64).max:
            raise ValueError("labels must fit a 64-bit signed integer")
        array = array.astype(np.int64)
    if array.dtype.kind == "i" and np.any(array < 0):
        raise ValueError("labels must not be negative (0 means no region)")
    if np.any((array != 0) & ~grid.mask):
        raise ValueError("labeled voxels must lie inside the solid (grid.mask)")
    return array


def _barycentric_centroids(s: int, low: int, high: int) -> NDArray[np.float64]:
    """Barycentric ``(u, v)`` of the centroids of sub-triangles ``low`` to ``high - 1``.

    The ``s * s`` sub-triangles are ordered with the ``s (s + 1) / 2`` upward ones first,
    row by row (row ``i`` holds ``s - i`` of them), then the downward ones (row ``i`` holds
    ``s - 1 - i``). Only the requested range is built, so a finely split triangle never
    needs all of its centroids at once.
    """
    k = np.arange(low, high, dtype=np.int64)
    upward_count = s * (s + 1) // 2
    k_up = k[k < upward_count]
    k_down = k[k >= upward_count] - upward_count
    rows = np.arange(s, dtype=np.int64)
    first_up = rows * s - rows * (rows - 1) // 2
    i_up = np.searchsorted(first_up, k_up, side="right") - 1
    j_up = k_up - first_up[i_up]
    rows = rows[: s - 1]
    first_down = rows * (s - 1) - rows * (rows - 1) // 2
    i_down = np.searchsorted(first_down, k_down, side="right") - 1
    j_down = k_down - first_down[i_down]
    upward = np.stack([(i_up + 1.0 / 3.0) / s, (j_up + 1.0 / 3.0) / s], axis=1)
    downward = np.stack([(i_down + 2.0 / 3.0) / s, (j_down + 2.0 / 3.0) / s], axis=1)
    return np.concatenate([upward, downward])


@dataclass(frozen=True)
class _Pieces:
    """Triangles whose sub-triangles are the samples: ordinary triangles of the surface as
    they are, slender ones in the pieces of :func:`_strips`."""

    corners: NDArray[np.float64]
    """Shape ``(pieces, 3, 3)``."""
    areas: NDArray[np.float64]
    face: NDArray[np.int64]
    """Triangle of the surface that each piece belongs to."""
    subdivision: NDArray[np.int64]


@dataclass(frozen=True)
class _SampleBlock:
    """Consecutive sample points (:meth:`_SurfaceSamples.blocks`)."""

    points: NDArray[np.float64]
    weights: NDArray[np.float64]
    """Area carried by each point."""
    face: NDArray[np.int64]
    """Triangle of the surface each point lies on."""


@dataclass(frozen=True)
class _Slenderness:
    """What the number of samples of the triangles depends on."""

    longest: NDArray[np.float64]
    areas: NDArray[np.float64]
    height: NDArray[np.float64]
    """Height over the longest edge."""
    share: NDArray[np.float64]
    """Where the foot of that height divides the longest edge, from 0 to 1."""

    @classmethod
    def of(cls, triangles: NDArray[np.float64]) -> _Slenderness:
        sides = triangles[:, [1, 2, 0]] - triangles
        areas = 0.5 * np.linalg.norm(np.cross(sides[:, 0], sides[:, 1]), axis=1)
        lengths = np.linalg.norm(sides, axis=2)
        rows, side = np.arange(len(triangles)), np.argmax(lengths, axis=1)
        longest = lengths[rows, side]
        with_area = areas > 0.0
        height = np.zeros(len(triangles))
        np.divide(2.0 * areas, longest, out=height, where=with_area)
        # From the start of the longest edge to the opposite corner.
        to_apex = -sides[rows, (side + 2) % 3]
        share = np.zeros(len(triangles))
        along = np.einsum("ij,ij->i", to_apex, sides[rows, side])
        np.divide(along, longest**2, out=share, where=with_area)
        return cls(longest, areas, height, np.clip(share, 0.0, 1.0))

    def counts(self, edge_m: float) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
        """Samples of every triangle, and which are cut into strips first.

        A slender triangle longer than ``edge_m`` is cut when that takes fewer samples. The
        count is exact for the others and at most this many for a triangle that is cut.
        """
        split = np.where(self.areas > 0.0, np.maximum(np.ceil(self.longest / edge_m), 1.0), 1.0)
        counts = split**2
        candidates = np.flatnonzero((split > 1.0) & (self.longest**2 > _SLENDER_RATIO * self.areas))
        longest, height = self.longest[candidates], self.height[candidates]
        width = _strip_width(height, edge_m)
        pieces = np.zeros(len(candidates))
        for part in (self.share[candidates], 1.0 - self.share[candidates]):
            # The strip at the tip is one triangle, every other one two.
            strips = np.maximum(np.ceil(part * longest / width), 1.0)
            pieces += np.where(part > 0.0, 2.0 * strips - 1.0, 0.0)
        cut = pieces * np.maximum(np.ceil(np.hypot(width, height) / edge_m), 1.0) ** 2
        fewer = cut < counts[candidates]
        slender = np.zeros(len(split), dtype=bool)
        slender[candidates[fewer]] = True
        counts[candidates[fewer]] = cut[fewer]
        return counts, slender


@dataclass(frozen=True)
class _SurfaceSamples:
    """Sample points of the surface (module docstring), produced in bounded blocks.

    First come those of the ordinary triangles, the most finely divided first, then by
    triangle, then by sub-triangle. Those of the slender triangles follow, a group of
    triangles at a time (:data:`_SPLIT_PIECES`), in the order of their pieces
    (:func:`_strips`). The areas they carry add
    up to the mesh area.
    """

    triangles: NDArray[np.float64]
    areas: NDArray[np.float64]
    longest: NDArray[np.float64]
    counts: NDArray[np.float64]
    """Samples of each triangle (:meth:`_Slenderness.counts`)."""
    slender: NDArray[np.bool_]
    """The triangles that are cut into strips."""
    edge_m: float
    """Largest edge of a sub-triangle: the edge asked for, or a longer one that keeps the
    samples to :data:`MAX_SURFACE_SAMPLES`."""

    @classmethod
    def of(cls, triangles: NDArray[np.float64], edge_m: float) -> _SurfaceSamples:
        shape = _Slenderness.of(triangles)

        def beyond_one_each(edge: float) -> float:
            return float(np.sum(shape.counts(edge)[0] - 1.0))

        if beyond_one_each(edge_m) > MAX_SURFACE_SAMPLES:
            # No triangle takes a second sample at an edge as long as its longest one, here
            # a little longer against rounding.
            low, high = 1.0, float(shape.longest.max()) / edge_m * (1.0 + _EDGE_RTOL)
            while high > low * (1.0 + _EDGE_RTOL):
                middle = math.sqrt(low * high)
                if beyond_one_each(middle * edge_m) > MAX_SURFACE_SAMPLES:
                    low = middle
                else:
                    high = middle
            edge_m *= high
        counts, slender = shape.counts(edge_m)
        return cls(triangles, shape.areas, shape.longest, counts, slender, edge_m)

    def blocks(self, size: int) -> Iterator[_SampleBlock]:
        """The sample points in blocks of at most ``size`` points.

        The sub-triangles of a piece with more of them than ``size`` are split over
        several blocks. The order of the points does not depend on ``size``.
        """
        ordinary = np.flatnonzero(~self.slender)
        yield from _piece_blocks(
            _Pieces(
                self.triangles[ordinary],
                self.areas[ordinary],
                ordinary,
                _subdivision(self.longest[ordinary], self.areas[ordinary], self.edge_m),
            ),
            size,
        )
        slender = np.flatnonzero(self.slender)
        cumulative = np.cumsum(self.counts[slender])
        start = 0
        while start < len(slender):
            before = float(cumulative[start - 1]) if start > 0 else 0.0
            stop = int(np.searchsorted(cumulative, before + _SPLIT_PIECES, side="right"))
            part = slender[start : max(stop, start + 1)]
            pieces = _strips(self.triangles[part], self.areas[part], part, self.edge_m)
            yield from _piece_blocks(pieces, size)
            start += len(part)


def _subdivision(
    longest: NDArray[np.float64], areas: NDArray[np.float64], edge_m: float
) -> NDArray[np.int64]:
    """``s`` of each triangle; 1 for one without area, whose samples carry nothing."""
    split = np.where(areas > 0.0, np.ceil(longest / edge_m), 1.0)
    result: NDArray[np.int64] = np.maximum(split, 1.0).astype(np.int64)
    return result


def _strip_width(height: NDArray[np.float64], edge_m: float) -> NDArray[np.float64]:
    """Largest width of the strips of a slender triangle of this height over its longest edge.

    The diagonal of a strip is no longer than ``edge_m`` where the height allows it; a higher
    triangle gets strips as wide as they are high.
    """
    narrow = np.sqrt(np.maximum(edge_m**2 - height**2, 0.0))
    # A little less, so that rounding does not make the diagonal longer than the edge.
    width: NDArray[np.float64] = (1.0 - _WIDTH_RTOL) * np.maximum(height, narrow)
    return width


def _strips(
    corners: NDArray[np.float64],
    areas: NDArray[np.float64],
    face: NDArray[np.int64],
    edge_m: float,
) -> _Pieces:
    """Slender triangles cut across their longest edge into strips, and those into triangles.

    The height on the longest edge cuts a triangle into two right triangles. Each of them is
    cut parallel to the height into ``n`` strips of equal width. Strip ``k`` (from 0 at the
    tip) consists of two triangles with the shares ``(k + 1) / n^2`` and ``k / n^2`` of the
    area of the right triangle.

    The foot of the height can lie next to a corner. The sliver between them is then so close
    to the edge of the triangle that its sample may count as a point of a neighbor. Such
    slivers come last; the order only fixes the last digits of the sums.
    """
    rows = np.arange(len(corners))
    sides = corners[:, [1, 2, 0]] - corners
    lengths = np.linalg.norm(sides, axis=2)
    side = np.argmax(lengths, axis=1)
    longest = lengths[rows, side]
    start, end, apex = (corners[rows, (side + k) % 3] for k in range(3))
    along = end - start
    share = np.clip(np.einsum("ij,ij->i", apex - start, along) / longest**2, 0.0, 1.0)
    foot = start + share[:, None] * along
    width = _strip_width(2.0 * areas / longest, edge_m)
    found = []
    for tip, part in ((start, share), (end, 1.0 - share)):
        count = np.maximum(np.ceil(part * longest / width), 1.0).astype(np.int64)
        of = np.repeat(rows, count)
        k = np.arange(len(of)) - np.repeat(np.cumsum(count) - count, count)
        n = count[of]
        base = (foot - tip)[of]
        top = (apex - tip)[of]
        origin = tip[of]
        low, high = (k / n)[:, None], ((k + 1) / n)[:, None]
        near, far, upper = origin + low * base, origin + high * base, origin + high * top
        unit = (areas * part)[of] / n.astype(np.float64) ** 2
        narrow = (part * longest < 0.5 * width)[of]
        found.append((np.stack([near, far, upper], axis=1), unit * (k + 1), of, narrow))
        found.append((np.stack([near, upper, origin + low * top], axis=1), unit * k, of, narrow))
    pieces, shares, owner, sliver = (np.concatenate(parts) for parts in zip(*found, strict=True))
    # The strip at a tip is one triangle, and a right triangle has no second part.
    order = np.concatenate(
        [np.flatnonzero((shares > 0.0) & ~sliver), np.flatnonzero((shares > 0.0) & sliver)]
    )
    pieces, shares, owner = pieces[order], shares[order], owner[order]
    piece_sides = pieces[:, [1, 2, 0]] - pieces
    piece_longest = np.linalg.norm(piece_sides, axis=2).max(axis=1, initial=0.0)
    return _Pieces(pieces, shares, face[owner], _subdivision(piece_longest, shares, edge_m))


def _piece_blocks(pieces: _Pieces, size: int) -> Iterator[_SampleBlock]:
    """The samples of pieces, at most ``size`` in a block.

    The most finely divided pieces come first, and otherwise the order of the pieces stays.
    """
    for s in np.unique(pieces.subdivision)[::-1].tolist():
        index = np.flatnonzero(pieces.subdivision == s)
        count = s * s
        if count <= size:
            # Whole pieces, as many as fit in a block.
            parts = [
                (index[f : f + size // count], 0, count)
                for f in range(0, len(index), size // count)
            ]
        else:
            # One piece at a time, its sub-triangles in several blocks.
            parts = [
                (index[f : f + 1], low, min(low + size, count))
                for f in range(len(index))
                for low in range(0, count, size)
            ]
        for part, low, high in parts:
            uv = _barycentric_centroids(s, low, high)
            a = pieces.corners[part, 0]
            e1 = pieces.corners[part, 1] - a
            e2 = pieces.corners[part, 2] - a
            points = (
                a[:, None, :] + uv[None, :, :1] * e1[:, None, :] + uv[None, :, 1:] * e2[:, None, :]
            ).reshape(-1, 3)
            repeats = high - low
            yield _SampleBlock(
                points,
                # Every sub-triangle carries an equal share of the area of its piece.
                np.repeat(pieces.areas[part] / float(count), repeats),
                np.repeat(pieces.face[part], repeats),
            )


@dataclass(frozen=True)
class _Bodies:
    """The bodies and voids of a surface with several shells, set up once: what is needed to find
    its internal surface (module docstring, "Internal surface")."""

    mesh: SurfaceMesh
    """The rebuilt mesh."""
    structure: ShellStructure
    meeting: NDArray[np.bool_]
    """Whether the boxes of two different shells are near each other
    (:data:`_NEAR_OTHER_SHELL_FRACTION`)."""
    crossed: NDArray[np.bool_]
    """Whether each shell runs through itself."""
    corners: NDArray[np.float64]
    """The surface of the union (:func:`_outer_surface`): corners of its triangles, shape
    ``(triangles, 3, 3)``."""
    whole: NDArray[np.int64]
    """The triangle of :attr:`mesh` each of these is a part of."""
    sampled: NDArray[np.float64]
    """The same surface, cut where a copy of a part of a triangle ends: the triangles that carry the
    samples."""
    sampled_part_of: NDArray[np.int64]
    """The triangle of :attr:`corners` each of these is a part of."""
    normals: NDArray[np.float64]
    """Unit normal of every triangle of that surface, zero for one without area."""
    partner_start: NDArray[np.int64]
    """Where the earlier coplanar triangles of each triangle of :attr:`sampled` begin in
    ``partners`` (one more entry than triangles)."""
    partners: NDArray[np.int64]
    """For every triangle of :attr:`sampled`, the triangles of :attr:`corners` of earlier shells in
    its plane with the material on the same side whose boxes meet its own
    (:func:`_coplanar_partners`). In a self-crossing
    shell, also its own earlier triangles."""
    coincident: float
    """Distance from the plane within which a point lies on a triangle of another shell."""
    beside: float
    """Distance beyond an edge, along the plane, within which it still does."""

    @classmethod
    def of(
        cls, surface: SurfaceMesh | NDArray[np.float64], deflection_m: float
    ) -> tuple[_Bodies | None, bool]:
        """The bodies of a surface mesh, or of triangles, and whether they are known.

        There are none (``None``) when every point lies on the boundary (no triangle with
        area, no shell that runs through itself and no two near each other) and when the bodies
        are not known (module docstring, "Internal surface").
        """
        joined = joined_surface(surface)
        if joined is None:
            return None, True
        mesh, _ = joined
        structure = find_shells(mesh)
        shells = structure.shells
        weights = structure.face_weights
        crossed = np.zeros(len(shells), dtype=bool)
        if mesh.is_watertight:  # an open surface encloses nothing that could be counted twice
            crossed = crossed_shells(mesh, structure, deflection_m=deflection_m)
        if len(shells) < 2 and not crossed.any():
            return None, weights is not None or not _has_shared_edge(mesh.faces)
        corners = mesh.triangles_m
        reach = _NEAR_OTHER_SHELL_FRACTION * mesh.diagonal_m
        boxes = np.array(
            [
                [
                    corners[shell.face_indices].min(axis=(0, 1)),
                    corners[shell.face_indices].max(axis=(0, 1)),
                ]
                for shell in shells
            ]
        )
        meeting = np.all(
            (boxes[:, None, 0] <= boxes[None, :, 1] + reach)
            & (boxes[None, :, 0] <= boxes[:, None, 1] + reach),
            axis=2,
        )
        np.fill_diagonal(meeting, False)
        if not meeting.any() and not crossed.any():
            # Bodies apart from each other have no surface inside the casting.
            return None, weights is not None or not _has_shared_edge(mesh.faces)
        if weights is None or not mesh.is_watertight:
            # What an open surface encloses is not known, so neither is what lies inside it.
            return None, False
        # A shell that is near no other one and does not run through itself keeps all of its
        # triangles: no surface of it lies inside a body.
        near = (meeting.any(axis=1) | crossed)[structure.face_shell]
        outer, face, sampled, sampled_part_of = _outer_surface(mesh, structure, near, deflection_m)
        # The normals are those of the whole triangles, because a piece can be very narrow.
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        lengths = np.linalg.norm(normals, axis=1)
        with_area = lengths > 0.0
        normals[with_area] /= lengths[with_area, None]
        normals[~with_area] = 0.0
        normals = normals[face]
        # Two corners of a piece can be the same point.
        normals[np.any(np.all(outer == np.roll(outer, 1, axis=1), axis=2), axis=1)] = 0.0
        coincident = _COINCIDENT_CONTACTS * mesh.contact_tolerance_m
        partner_start, partners = _coplanar_partners(
            outer,
            normals,
            weights[face],
            structure.face_shell[face],
            face,
            meeting,
            crossed | self_crossing_shells(mesh, structure),
            coincident,
            mesh.diagonal_m,
            _extra_tilt_rad(mesh)[face],
            sampled,
            sampled_part_of,
        )
        bodies = cls(
            mesh,
            structure,
            meeting,
            crossed,
            outer,
            face,
            sampled,
            sampled_part_of,
            normals,
            partner_start,
            partners,
            coincident,
            _BESIDE_CONTACTS * mesh.contact_tolerance_m,
        )
        return bodies, True

    @property
    def has_borders(self) -> bool:
        """Whether a border between cooling and internal surface is possible: two bodies, or two
        voids, are near each other (their boxes meet), so that surface of one can lie inside the
        other, or a shell runs through itself. A void near a body only has none."""
        if self.crossed.any():
            return True
        body = np.array([shell.role is ShellRole.BODY for shell in self.structure.shells])
        return bool((self.meeting & (body[:, None] == body[None, :])).any())

    @cached_property
    def _boundary(self) -> MaterialBoundary:
        return MaterialBoundary(self.mesh, self.structure, self_crossing=self.crossed)

    @cached_property
    def _inward(self) -> NDArray[np.float64]:
        """For the three edges of every triangle of :attr:`corners` the unit vector in its plane
        that points into it, zero for a triangle without area."""
        sides = np.roll(self.corners, -1, axis=1) - self.corners
        inward = np.cross(self.normals[:, None, :], sides)
        lengths = np.linalg.norm(inward, axis=2)[:, :, None]
        return np.divide(inward, lengths, out=np.zeros_like(inward), where=lengths > 0.0)

    def without_metal(
        self, points: NDArray[np.float64], faces: NDArray[np.int64]
    ) -> NDArray[np.bool_]:
        """Whether each point, on the triangles ``faces`` of :attr:`sampled`, has no metal on
        either side."""
        return ~self._boundary.has_material(points, self.whole[self.sampled_part_of[faces]])

    def second_copy(
        self, points: NDArray[np.float64], faces: NDArray[np.int64]
    ) -> NDArray[np.bool_]:
        """Whether each point, on the triangles ``faces`` of :attr:`sampled`, lies on a triangle of
        an earlier shell that coincides with its own, the material on the same side (module
        docstring, "Internal surface").

        The pairs of a point and an earlier coplanar triangle are tested at most ``_CHUNK``
        at a time.
        """
        result = np.zeros(len(points), dtype=bool)
        counts = self.partner_start[faces + 1] - self.partner_start[faces]
        paired = np.flatnonzero(counts)
        cumulative = np.cumsum(counts[paired])
        start = 0
        while start < len(paired):
            before = int(cumulative[start - 1]) if start > 0 else 0
            stop = max(int(np.searchsorted(cumulative, before + _CHUNK, side="right")), start + 1)
            part = paired[start:stop]
            part_counts = counts[part]
            point = np.repeat(part, part_counts)
            # Position of each pair among the partners of its point's triangle.
            rank = np.arange(len(point)) - np.repeat(
                np.cumsum(part_counts) - part_counts, part_counts
            )
            partner = self.partners[np.repeat(self.partner_start[faces[part]], part_counts) + rank]
            relative = points[point] - self.corners[partner, 0]
            offset = np.einsum("ij,ij->i", relative, self.normals[partner])
            hit = np.abs(offset) <= self.coincident
            point, partner = point[hit], partner[hit]
            for edge in range(3):
                relative = points[point] - self.corners[partner, edge]
                within = np.einsum("ij,ij->i", relative, self._inward[partner, edge])
                hit = within >= -self.beside
                point, partner = point[hit], partner[hit]
            result[point] = True
            start = stop
        return result


def _outer_surface(
    mesh: SurfaceMesh, structure: ShellStructure, near: NDArray[np.bool_], deflection_m: float
) -> tuple[NDArray[np.float64], NDArray[np.int64], NDArray[np.float64], NDArray[np.int64]]:
    """The triangles of the surface of the union (:func:`material_surface`) and the triangle of
    ``mesh`` each is a part of; then the same surface cut where a copy of a part of a triangle ends,
    and the row in the first of the triangle each is a part of. The triangles that are not ``near``
    another body stay whole."""
    outer = material_surface(mesh, structure, deflection_m=deflection_m)
    pieces, row = outer.cut_at_copies()
    if near.all():
        return outer.triangles_m, outer.face_index, pieces, row
    kept, alone = near[outer.face_index], np.flatnonzero(~near)
    kept_piece = kept[row]
    new_row = np.cumsum(kept) - 1
    count = int(np.count_nonzero(kept))
    return (
        np.concatenate([outer.triangles_m[kept], mesh.triangles_m[alone]]),
        np.concatenate([outer.face_index[kept], alone]),
        np.concatenate([pieces[kept_piece], mesh.triangles_m[alone]]),
        np.concatenate([new_row[row[kept_piece]], count + np.arange(len(alone))]),
    )


def _extra_tilt_rad(mesh: SurfaceMesh) -> NDArray[np.float64]:
    """By how much more than :data:`_COPLANAR_SEARCH_RADIUS` the plane of each triangle may be
    tilted against that of a copy.

    That is :data:`_TILT_CONTACTS`. In a model whose contact tolerance is that of one near the
    origin it is less half the radius for each of the two triangles: zero for a triangle wider than
    1 % of the diagonal. So the search stays narrow for the pairs of such triangles.
    """
    corners = mesh.triangles_m
    contact_m = mesh.contact_tolerance_m
    edges = np.roll(corners, -1, axis=1) - corners
    longest = np.sqrt(np.einsum("ijk,ijk->ij", edges, edges).max(axis=1))
    # Twice the area; the smallest altitude is this over the longest edge.
    doubled = np.linalg.norm(np.cross(edges[:, 0], edges[:, 1]), axis=1)
    tilt = np.zeros(len(corners))
    np.divide(_TILT_CONTACTS * contact_m * longest, doubled, out=tilt, where=doubled > 0.0)
    if contact_m <= CONTACT_FRACTION * mesh.diagonal_m:
        tilt = np.maximum(tilt - 0.5 * _COPLANAR_SEARCH_RADIUS, 0.0)
    return np.minimum(tilt, _MAX_EXTRA_TILT_RAD)


def _coplanar_partners(
    corners: NDArray[np.float64],
    normals: NDArray[np.float64],
    weights: NDArray[np.int8],
    face_shell: NDArray[np.int64],
    whole: NDArray[np.int64],
    meeting: NDArray[np.bool_],
    self_crossing: NDArray[np.bool_],
    coincident: float,
    diagonal: float,
    extra_tilt: NDArray[np.float64],
    pieces: NDArray[np.float64] | None = None,
    part_of: NDArray[np.int64] | None = None,
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """The triangles of earlier shells that each of the ``pieces`` of the triangles can coincide
    with, as offsets per piece and the partners (module docstring, "Internal surface").

    The partners are whole triangles, not pieces: where many faces overlap in one plane, the pairs
    of two pieces are many times more. The plane, the shell and the tilt of a piece are those of the
    triangle it is ``part_of``, a rising array; its corners and its box are its own. Without
    ``pieces`` the triangles are not cut.

    A partner lies in a shell with a lower index whose box meets the triangle's shell, has the
    material on the same side, the plane through each corner of the triangle parallel to the
    partner's plane lies within ``coincident`` of the partner's plane, give or take a tilt of
    :data:`_COPLANAR_SEARCH_RADIUS` and the ``extra_tilt`` of both over the distance from the
    partner's corner, their normals are no farther apart than the largest such tilt
    (:data:`_LEAST_COSINE`), and the boxes of both triangles meet. The exact test is left to the
    points (:meth:`_Bodies.second_copy`). Only the triangles with a triangle of the other shell
    nearly in their plane (:class:`_NearFaces`, one search for all shells and one more where there
    are narrow triangles) are paired; the pairs come from k-d trees over the centroids, one per size
    class of the partners, so that a pair is found from the distance of the centroids, at most
    ``_CHUNK`` pairs at a time.

    A shell that crosses itself can hold both copies. There the partners are also the earlier
    triangles of the shell itself, by the number of the ``whole`` triangle each is a part of. Of
    these, any triangle has one nearly in its plane, itself, so the trees hold the centroids and the
    planes of all of them. The centroids of the long triangles of a bar lie closer than their radii,
    which leaves most pairs of a wall. Where that costs more, the pairs come from the boxes of the
    triangles instead, in a frame along the bar if that is faster (:class:`_OneShellSearch`,
    :func:`~mrfoundry.geometry.turned_boxes.near_pairs_of_one_shell`, issue #2711). These leave out
    a partner that no point of the triangle can lie on (:func:`_reaches`). A pair is lost where
    rounding tilts a plane by more than twice the radius of the search for its triangles; then both
    copies count.
    """
    from scipy.spatial import cKDTree  # heavy: keep it off the import path of the CLI

    if pieces is None or part_of is None:
        pieces, part_of = corners, np.arange(len(corners))
    # The direction away from the material of each triangle's shell, as in the material test.
    away = weights[:, None].astype(np.float64) * normals
    centroids = corners.mean(axis=1)
    center = 0.5 * (corners.min(axis=(0, 1)) + corners.max(axis=(0, 1)))
    planes = np.column_stack([away, np.einsum("ij,ij->i", away, centroids - center) / diagonal])
    # Two triangles that share a point have centroids no farther apart than the sum of
    # their radii (the largest distance of a corner from the centroid).
    radii = np.linalg.norm(corners - centroids[:, None, :], axis=2).max(axis=1)
    low = corners.min(axis=1) - coincident
    high = corners.max(axis=1) + coincident
    piece_centroids = pieces.mean(axis=1)
    piece_radii = np.linalg.norm(pieces - piece_centroids[:, None, :], axis=2).max(axis=1)
    piece_low = pieces.min(axis=1) - coincident
    piece_high = pieces.max(axis=1) + coincident
    # Two corners of a piece can be the same point.
    piece_with_area = ~np.any(np.all(pieces == np.roll(pieces, 1, axis=1), axis=2), axis=1)
    with_area = np.flatnonzero(np.any(normals != 0.0, axis=1))
    # The wide search is slow, so it is kept to the pairs with a triangle that needs it: one sliver
    # would otherwise slow down the search of the whole model.
    tilted = extra_tilt > 0.0
    wide = _COPLANAR_SEARCH_RADIUS + 2.0 * float(extra_tilt[with_area].max(initial=0.0))
    level = with_area[~tilted[with_area]]
    near_level = _NearFaces(planes, face_shell, meeting, level, _COPLANAR_SEARCH_RADIUS)
    near_any = _NearFaces(
        planes, face_shell, meeting, with_area if len(level) < len(with_area) else level[:0], wide
    )

    def add(piece: NDArray[np.int64], partner: NDArray[np.int64], long: bool = False) -> None:
        # The quick test first: it leaves few of the pairs.
        face = part_of[piece]
        meet = np.all(
            (piece_low[piece] <= high[partner]) & (low[partner] <= piece_high[piece]), axis=1
        )
        meet &= (face_shell[face] != face_shell[partner]) | (whole[partner] < whole[face])
        piece, face, partner = piece[meet], face[meet], partner[meet]
        relative = pieces[piece] - corners[partner, :1]
        offsets = np.einsum("ikj,ij->ik", relative, normals[partner])
        # Rounding the corners tilts the normal of a narrow triangle: over the
        # length of a long triangle, far more than ``coincident``.
        tilt = _COPLANAR_SEARCH_RADIUS + extra_tilt[face] + extra_tilt[partner]
        slack = coincident + tilt[:, None] * np.linalg.norm(relative, axis=2)
        keep = (np.einsum("ij,ij->i", away[face], away[partner]) >= _LEAST_COSINE) & np.all(
            np.abs(offsets) <= slack, axis=1
        )
        piece, partner = piece[keep], partner[keep]
        if long:
            keep = _reaches(pieces[piece], corners[partner], normals[partner], coincident)
            piece, partner = piece[keep], partner[keep]
        found.append(piece * len(corners) + partner)

    # The pieces of each triangle follow each other.
    first_piece = np.searchsorted(part_of, np.arange(len(corners) + 1))
    piece_count = np.diff(first_piece)

    def add_pieces(face: NDArray[np.int64], partner: NDArray[np.int64]) -> None:
        """:func:`add` for every piece of the triangles, some ``_CHUNK`` pairs at a time."""
        cumulative = np.cumsum(piece_count[face])
        start = 0
        while start < len(face):
            before = int(cumulative[start - 1]) if start > 0 else 0
            stop = max(int(np.searchsorted(cumulative, before + _CHUNK, side="right")), start + 1)
            counts = piece_count[face[start:stop]]
            rank = np.arange(int(counts.sum())) - np.repeat(np.cumsum(counts) - counts, counts)
            piece = np.repeat(first_piece[face[start:stop]], counts) + rank
            with_partner = piece_with_area[piece]
            add(piece[with_partner], np.repeat(partner[start:stop], counts)[with_partner], True)
            start = stop

    # One number per pair, by which they are sorted: large models have many millions of pairs.
    found: list[NDArray[np.int64]] = []
    by_centroids = self_crossing.copy()
    for k in np.flatnonzero(self_crossing).tolist():
        own = with_area[face_shell[with_area] == k]
        if not len(own):
            continue
        search = _OneShellSearch(
            corners[own], normals[own], centroids[own], planes[own], radii[own], tilted[own], wide
        )
        pairs = search.box_pairs(coincident, diagonal)
        if pairs is None:
            continue
        by_centroids[k] = False
        for row, other_row in pairs:
            add_pieces(own[row], own[other_row])
    for (k, j), group in itertools.product(
        np.argwhere(np.tril(meeting, -1) | np.diag(by_centroids)).tolist(), range(3)
    ):
        near_faces = near_level if group == 0 else near_any
        if k == j:
            own = other = near_faces.of_shell(k)
        else:
            own, other = near_faces(k, j), near_faces(j, k)
        if group == 1:
            own = own[tilted[own]]
        elif group == 2:
            own, other = own[~tilted[own]], other[tilted[other]]
        if not len(own) or not len(other):
            continue
        chosen = np.zeros(len(corners), dtype=bool)
        chosen[own] = True
        own = np.flatnonzero(chosen[part_of] & piece_with_area)
        # Size classes of the partners: radii within a factor of two.
        size_class = np.floor(np.log2(radii[other]))
        searches = [(own, size) for size in np.unique(size_class)]
        if k == j:
            own_class = np.floor(np.log2(piece_radii[own]))
            searches = [
                (own[own_class == own_size], size)
                for own_size, (_, size) in itertools.product(np.unique(own_class), searches)
            ]
        for own, size in searches:
            members = other[size_class == size]
            reach = piece_radii[own] + radii[members].max() + coincident
            places, own_places = centroids[members], piece_centroids[own]
            if k == j:
                # One radius for all of them, and planes as near as in _near_plane_candidates.
                reach[:] = reach.max()
                scale = reach[0] / (2.0 * near_faces.radius)
                places = np.column_stack([places, planes[members] * scale])
                own_places = np.column_stack([own_places, planes[part_of[own]] * scale])
            norm = 2.0 if k != j else np.inf
            tree = cKDTree(places)
            counts = np.asarray(
                tree.query_ball_point(own_places, reach, p=norm, return_length=True),
                dtype=np.int64,
            )
            hit = counts > 0
            faces, reach, counts, own_places = own[hit], reach[hit], counts[hit], own_places[hit]
            cumulative = np.cumsum(counts)
            start = 0
            while start < len(faces):
                before = int(cumulative[start - 1]) if start > 0 else 0
                stop = max(
                    int(np.searchsorted(cumulative, before + _CHUNK, side="right")), start + 1
                )
                near = tree.query_ball_point(own_places[start:stop], reach[start:stop], p=norm)
                add(
                    np.repeat(faces[start:stop], counts[start:stop]),
                    members[np.concatenate([np.asarray(n, dtype=np.int64) for n in near])],
                )
                start = stop
    pairs_found = np.concatenate([np.zeros(0, dtype=np.int64), *found])
    del found[:]
    pairs_found.sort()
    start_of = np.searchsorted(pairs_found, np.arange(len(pieces) + 1) * len(corners))
    pairs_found %= len(corners)
    return start_of, pairs_found


@dataclass(frozen=True)
class _OneShellSearch:
    """The search for the pairs of triangles of one shell by their boxes, for a shell where the
    centroids find many times more pairs (:func:`_coplanar_partners`)."""

    corners: NDArray[np.float64]
    normals: NDArray[np.float64]
    centroids: NDArray[np.float64]
    planes: NDArray[np.float64]
    radii: NDArray[np.float64]
    tilted: NDArray[np.bool_]
    wide: float

    def box_pairs(
        self, coincident: float, diagonal: float
    ) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]] | None:
        """The pairs that the centroids find and whose boxes meet, in chunks, or None where the
        search by centroids does less work.

        The centroids of a pair lie no farther apart than the sum of the radii, each rounded up to
        the largest of its size class among the triangles of its search: the tilted ones, those
        that are not, or all of them as partners of a tilted one. It matters for the needles, on
        which points far beyond their tip can seem to lie.
        """
        of_all = _largest_of_size_class(self.radii)
        of_kind = of_all.copy()
        for kind in (self.tilted, ~self.tilted):
            of_kind[kind] = _largest_of_size_class(self.radii[kind])

        def near(row: NDArray[np.int64], other: NDArray[np.int64]) -> NDArray[np.bool_]:
            between = np.abs(self.centroids[row] - self.centroids[other]).max(axis=1)
            other_radius = np.where(self.tilted[row], of_all[other], of_kind[other])
            apart = np.abs(self.planes[row] - self.planes[other]).max(axis=1)
            either = self.tilted[row] | self.tilted[other]
            result: NDArray[np.bool_] = (between <= of_kind[row] + other_radius + coincident) & (
                apart <= 2.0 * np.where(either, self.wide, _COPLANAR_SEARCH_RADIUS)
            )
            return result

        count = len(self.corners)
        everything = np.arange(count)
        sample = np.unique(np.linspace(0, count - 1, _SEARCH_SAMPLES).astype(np.int64))
        by_centroids = count * float(
            np.mean([np.count_nonzero(near(np.full(count, k), everything)) for k in sample])
        )
        cost_by_centroids = _TESTS_PER_PAIR * by_centroids + _TESTS_PER_TRIANGLE * count
        region = _region_of_hits(
            self.corners,
            self.normals,
            2.0 * coincident * _BESIDE_CONTACTS / _COINCIDENT_CONTACTS,
            diagonal,
        )
        cost, pairs = near_pairs_of_one_shell(self.corners, self.normals, 2.0 * coincident, region)
        if cost > cost_by_centroids:
            return None
        chosen = ((row, other, near(row, other)) for row, other in pairs)
        return ((row[keep], other[keep]) for row, other, keep in chosen)


def _largest_of_size_class(radii: NDArray[np.float64]) -> NDArray[np.float64]:
    """For each radius the largest one of its size class (within a factor of two)."""
    _, size_class = np.unique(np.floor(np.log2(radii)), return_inverse=True)
    largest = np.zeros(len(radii))
    np.maximum.at(largest, size_class, radii)
    result: NDArray[np.float64] = largest[size_class]
    return result


def _region_of_hits(
    corners: NDArray[np.float64], normals: NDArray[np.float64], beside: float, farthest: float
) -> NDArray[np.float64]:
    """Points around the part of the plane of each triangle where :meth:`_Bodies.second_copy` takes
    a point for one of the triangle, shape ``(n, 6, 3)``: that part lies within ``beside`` of their
    convex hull, as far as ``farthest`` from the triangle.

    The part is the triangle with each side moved out by ``beside``. A corner then moves out by
    ``beside`` over the sine of half its angle, for the tip of a needle many times its width. The
    points are the corners, in the plane through the first one, and the moved corners.

    ``normals`` are those of the whole triangles. Seen along it, a piece of no width can be a line
    or lie the other way round; its points then hold everything as near as ``farthest``.
    """
    relative = corners - corners[:, :1]
    flat = corners - np.einsum("ikj,ij->ik", relative, normals)[..., None] * normals[:, None, :]
    # Along the plane too, but from the corners as they are, as in the test of the points.
    sides = np.roll(corners, -1, axis=1) - corners
    sides -= np.einsum("ikj,ij->ik", sides, normals)[..., None] * normals[:, None, :]
    lengths = np.linalg.norm(sides, axis=2, keepdims=True)
    np.divide(sides, lengths, out=sides, where=lengths > 0.0)
    outward = np.roll(sides, 1, axis=1) - sides
    sines = np.einsum("ikj,ij->ik", np.cross(np.roll(sides, 1, axis=1), sides), normals)
    no_width = np.any(sines <= _SMALLEST_SINE, axis=1)
    reach = np.linalg.norm(outward, axis=2) * beside
    scale = np.where(reach < farthest * sines, beside, farthest * beside)
    np.divide(scale, np.where(reach < farthest * sines, sines, reach), out=scale, where=reach > 0.0)
    points = np.concatenate([flat, flat + scale[..., None] * outward], axis=1)
    # A regular tetrahedron around a ball of the radius ``farthest``.
    signs = np.array([[1.0, 1.0, 1.0], [1.0, -1.0, -1.0], [-1.0, 1.0, -1.0], [-1.0, -1.0, 1.0]])
    points[no_width, 2:] = flat[no_width, :1] + np.sqrt(3.0) * farthest * signs
    return points


def _reaches(
    corners: NDArray[np.float64],
    partners: NDArray[np.float64],
    normals: NDArray[np.float64],
    coincident: float,
) -> NDArray[np.bool_]:
    """Whether a point of each triangle can lie on its partner by the test of
    :meth:`_Bodies.second_copy`: False when the whole triangle lies beyond a side of the partner.

    Twice ``coincident`` is far more than that test allows along the plane, which leaves room for
    the rounding of the points.
    """
    reaches = np.ones(len(corners), dtype=bool)
    for edge in range(3):
        inward = np.cross(normals, partners[:, (edge + 1) % 3] - partners[:, edge])
        inward /= np.linalg.norm(inward, axis=1)[:, None]
        height = np.einsum("ikj,ij->ik", corners - partners[:, edge, None], inward)
        reaches &= height.max(axis=1) >= -2.0 * coincident
    return reaches


class _NearFaces:
    """The triangles of a shell with a triangle of another shell nearly in their plane, from one
    search (:func:`_near_plane_candidates`) among the given ``faces``."""

    def __init__(
        self,
        planes: NDArray[np.float64],
        face_shell: NDArray[np.int64],
        meeting: NDArray[np.bool_],
        faces: NDArray[np.int64],
        radius: float,
    ) -> None:
        self.radius = radius
        self._faces = faces
        self._shell = face_shell[faces]
        self._shell_count = len(meeting)
        candidates = _near_plane_candidates(planes[faces], self._shell, meeting, radius)
        # The triangles of shell k with a plane of shell j nearby, for every pair (k, j).
        keys = self._shell[candidates[:, 0]] * self._shell_count + candidates[:, 1]
        order = np.argsort(keys, kind="stable")
        self._keys, self._candidates = keys[order], faces[candidates[order, 0]]

    def __call__(self, k: int, j: int) -> NDArray[np.int64]:
        """The triangles of shell ``k`` with a plane of shell ``j`` nearby."""
        key = k * self._shell_count + j
        first, last = np.searchsorted(self._keys, [key, key + 1])
        selected: NDArray[np.int64] = self._candidates[first:last]
        return selected

    def of_shell(self, k: int) -> NDArray[np.int64]:
        """All triangles of shell ``k``."""
        selected: NDArray[np.int64] = self._faces[self._shell == k]
        return selected


def _near_plane_candidates(
    planes: NDArray[np.float64],
    face_shell: NDArray[np.int64],
    meeting: NDArray[np.bool_],
    radius: float,
) -> NDArray[np.int64]:
    """Pairs of a triangle and a shell meeting its own with a triangle nearly in its plane,
    shape ``(pairs, 2)``: the row of the triangle in ``planes`` and the other shell.

    The oriented planes fall into cells of the size ``radius``; two planes
    within that radius lie in the same or neighboring cells. The triangles of one flat face
    share a cell, so one k-d tree over the distinct cells of every shell stays small, and one
    search over it finds the neighboring cells of all shells at once (a superset of the
    planes within the radius; the pairs are tested exactly later).
    """
    from scipy.spatial import cKDTree  # heavy: keep it off the import path of the CLI

    if not len(planes):
        return np.zeros((0, 2), dtype=np.int64)
    cells = np.floor(planes / radius).astype(np.int64)
    records, record_of = np.unique(
        np.column_stack([cells, face_shell]), axis=0, return_inverse=True
    )
    record_of = record_of.ravel()
    pairs = cKDTree(records[:, :4]).query_pairs(1.0, p=np.inf, output_type="ndarray")
    pairs = pairs[meeting[records[pairs[:, 0], 4], records[pairs[:, 1], 4]]]
    # Each record with the shell of the other, both ways, once.
    near = np.unique(
        np.concatenate(
            [
                np.column_stack([pairs[:, 0], records[pairs[:, 1], 4]]),
                np.column_stack([pairs[:, 1], records[pairs[:, 0], 4]]),
            ]
        ),
        axis=0,
    )
    # Every triangle of each record, with the other shell.
    by_record = np.argsort(record_of, kind="stable")
    counts = np.bincount(record_of, minlength=len(records))
    starts = np.cumsum(counts) - counts
    repeat = counts[near[:, 0]]
    rank = np.arange(int(repeat.sum())) - np.repeat(np.cumsum(repeat) - repeat, repeat)
    rows = by_record[np.repeat(starts[near[:, 0]], repeat) + rank]
    candidates: NDArray[np.int64] = np.column_stack([rows, np.repeat(near[:, 1], repeat)])
    return candidates


def attribute_surface(
    grid: VoxelGrid,
    labels: ArrayLike,
    surface: SurfaceMesh | ArrayLike,
    *,
    deflection_m: float | None = None,
    contact_gap_m: float = 0.0,
    closed_gaps_only: bool = False,
) -> SurfaceAttribution:
    """Split the casting surface among the labeled regions (module docstring).

    Args:
        grid: The voxel grid the labels live on.
        labels: Integer array of the grid shape; 0 is no region, a positive value the
            region of the voxel. Labeled voxels must lie inside the solid.
        surface: The closed surface of the casting: the surface mesh, or its triangles, shape
            ``(n, 3, 3)``, in meters. Bodies that overlap and share edges are told apart only
            in a mesh that gives each of them vertices of its own.
        deflection_m: As in :func:`~mrfoundry.geometry.self_crossing.crossed_shells`; by default
            what the import of the surface mesh recorded.
        contact_gap_m: Width up to which a gap between two bodies counts as contact (module
            docstring); by default none does.
        closed_gaps_only: Whether such a gap counts only where the grid closes it
            (:mod:`mrfoundry.mesh.contact_gaps`), for a comparison with the faces of the voxels.
    """
    return attribute_labels(
        grid,
        checked_labels(grid, labels),
        surface,
        deflection_m=deflection_m,
        contact_gap_m=contact_gap_m,
        closed_gaps_only=closed_gaps_only,
    )


def attribute_labels(
    grid: VoxelGrid,
    label_array: NDArray[np.integer[Any]],
    surface: SurfaceMesh | ArrayLike,
    *,
    deflection_m: float | None = None,
    contact_gap_m: float = 0.0,
    closed_gaps_only: bool = False,
) -> SurfaceAttribution:
    """:func:`attribute_surface` of labels already validated."""
    return attribute_label_arrays(
        grid,
        (label_array,),
        surface,
        deflection_m=deflection_m,
        contact_gap_m=contact_gap_m,
        closed_gaps_only=closed_gaps_only,
    )[0]


def attribute_label_arrays(
    grid: VoxelGrid,
    label_arrays: Sequence[NDArray[np.integer[Any]]],
    surface: SurfaceMesh | ArrayLike,
    *,
    deflection_m: float | None = None,
    contact_gap_m: float = 0.0,
    closed_gaps_only: bool = False,
) -> tuple[SurfaceAttribution, ...]:
    """:func:`attribute_labels` of each of ``label_arrays``, in their order.

    The results equal those of separate calls. The samples of the surface, the cut
    surface and the voxels around the samples do not depend on the labels and are found once (once
    per body and once for the whole casting when only some of the arrays divide it).

    The arrays are not checked: a negative label gives a wrong result.
    """
    if deflection_m is None:
        # The meshes made from the surface have no record of its import.
        deflection_m = recorded_deflection_m(surface) if isinstance(surface, SurfaceMesh) else 0.0
    joined = joined_surface(
        surface if isinstance(surface, SurfaceMesh) else checked_triangles(surface)
    )
    parts = () if joined is None else body_parts(grid, label_arrays, joined[0])
    # The gaps are those of the whole casting, also where every body is taken on its own: both
    # sides of a gap then stay with their own body.
    closed_on = grid if closed_gaps_only else None
    gaps = None if joined is None else ContactGaps.of(joined[0], contact_gap_m, closed_on)
    if not parts:
        return _attribute(grid, label_arrays, surface, deflection_m, gaps)
    is_divided = [divides_the_casting(grid, labels) for labels in label_arrays]
    divided = [labels for labels, split in zip(label_arrays, is_divided, strict=True) if split]
    undivided = [
        labels for labels, split in zip(label_arrays, is_divided, strict=True) if not split
    ]
    by_part = [
        _attribute(
            part.grid,
            [part.labels(labels) for labels in divided],
            part.surface,
            deflection_m,
            gaps,
            np.flatnonzero(part.in_body),
        )
        for part in parts
    ]
    of_divided = iter([_together(areas) for areas in zip(*by_part, strict=True)])
    of_undivided = iter(
        _attribute(grid, undivided, surface, deflection_m, gaps) if undivided else ()
    )
    return tuple(next(of_divided if split else of_undivided) for split in is_divided)


def _together(areas: Sequence[SurfaceAttribution]) -> SurfaceAttribution:
    """The areas of the bodies of one casting added up."""
    return SurfaceAttribution(
        area_by_label_m2=_added_up([area.area_by_label_m2 for area in areas]),
        far_area_by_label_m2=_added_up([area.far_area_by_label_m2 for area in areas]),
        unattributed_area_m2=math.fsum(area.unattributed_area_m2 for area in areas),
        total_area_m2=math.fsum(area.total_area_m2 for area in areas),
        internal_area_m2=math.fsum(area.internal_area_m2 for area in areas),
        border_width_voxels=max(area.border_width_voxels for area in areas),
        bodies_known=all(area.bodies_known for area in areas),
        unattributed_without_metal_m2=math.fsum(
            area.unattributed_without_metal_m2 for area in areas
        ),
        contact_gap_area_by_label_m2=_added_up(
            [area.contact_gap_area_by_label_m2 for area in areas]
        ),
        far_contact_gap_area_by_label_m2=_added_up(
            [area.far_contact_gap_area_by_label_m2 for area in areas]
        ),
        contact_gap_m=max(area.contact_gap_m for area in areas),
    )


def _added_up(areas: Sequence[dict[int, float]]) -> dict[int, float]:
    by_label: dict[int, float] = {}
    for area in areas:
        for label, area_m2 in area.items():
            by_label[label] = by_label.get(label, 0.0) + area_m2
    return dict(sorted(by_label.items()))


def _attribute(
    grid: VoxelGrid,
    label_arrays: Sequence[NDArray[np.integer[Any]]],
    surface: SurfaceMesh | ArrayLike,
    deflection_m: float,
    gaps: ContactGaps | None,
    face_in_gaps: NDArray[np.int64] | None = None,
) -> tuple[SurfaceAttribution, ...]:
    """:func:`attribute_label_arrays` without telling separate bodies apart.

    ``face_in_gaps`` is the triangle in the mesh of ``gaps`` of every triangle of the joined
    ``surface``, by default the same one.
    """
    if isinstance(surface, SurfaceMesh):
        triangles = checked_triangles(surface.triangles_m)
        bodies, bodies_known = _Bodies.of(surface, deflection_m)
    else:
        triangles = checked_triangles(surface)
        bodies, bodies_known = _Bodies.of(triangles, deflection_m)
    spacing = np.asarray(grid.spacing_m)
    origin = np.asarray(grid.origin_m)
    shape = np.asarray(grid.shape)
    edge = min(grid.spacing_m) / SURFACE_SAMPLES_PER_VOXEL_EDGE
    joined_face = np.arange(0)
    if gaps is not None:
        if bodies is None:
            joined = joined_surface(surface if isinstance(surface, SurfaceMesh) else triangles)
            assert joined is not None  # there are gaps
            # A triangle that is not in the joined mesh has no area, so its number does not matter.
            joined_face = np.maximum(np.cumsum(joined[1]) - 1, 0)
        else:
            joined_face = bodies.whole[bodies.sampled_part_of]
        if face_in_gaps is not None:
            joined_face = face_in_gaps[joined_face]
    total_area = float(math.fsum(_Slenderness.of(triangles).areas))
    if bodies is not None:
        triangles = bodies.sampled
    samples = _SurfaceSamples.of(triangles, edge)
    # The sum of the pieces of a cut triangle can exceed its area by rounding.
    cut_away = max(total_area - math.fsum(samples.areas), 0.0)
    # A running sum per owner. Each area is added in the order of the samples, so the sums do
    # not depend on where the blocks begin.
    sums: list[dict[int, float]] = [{} for _ in label_arrays]
    gap_sums: list[dict[int, float]] = [{} for _ in label_arrays]
    without_metal = [0.0] * len(label_arrays)
    far = [_FarSurface(grid, labels) for labels in label_arrays]
    far_gaps = [_FarSurface(grid, labels) for labels in label_arrays]
    for block in samples.blocks(_CHUNK):
        points, faces, weights = block.points, block.face, block.weights
        counted = None
        if bodies is not None:
            counted = ~bodies.second_copy(points, faces)
            points, faces, weights = points[counted], faces[counted], weights[counted]
        in_gap = None if gaps is None else gaps.holds(points, joined_face[faces])
        cells = _SampleCells.of(points, origin, spacing, shape)
        ranges = _label_ranges_around(label_arrays, cells.cells, shape)
        for k, (labels, around, area) in enumerate(zip(label_arrays, ranges, sums, strict=True)):
            owner = _owners(labels, around, points, cells, origin, spacing, shape)
            if in_gap is not None:
                for label in np.unique(owner[in_gap]).tolist():
                    lost_m2 = float(weights[in_gap & (owner == label)].sum())
                    gap_sums[k][label] = gap_sums[k].get(label, 0.0) + lost_m2
                far_gap = (in_gap & (owner == 0))[cells.near]
                far_gaps[k].add(cells.voxel[far_gap], weights[cells.near[far_gap]])
                owner = np.where(in_gap, _INTERNAL, owner)
            lost = owner == 0
            if counted is not None and bodies is not None:
                candidates = np.flatnonzero(lost)
                bare = candidates[bodies.without_metal(points[candidates], faces[candidates])]
                without_metal[k] += float(weights[bare].sum())
                lost[bare] = False
            lost_near = lost[cells.near]
            far[k].add(
                cells.voxel[lost_near],
                (block.weights if counted is None else weights)[cells.near[lost_near]],
            )
            if counted is not None:
                own = owner
                owner = np.full(len(counted), _INTERNAL, dtype=np.int64)
                owner[counted] = own
            owners, position = np.unique(owner, return_inverse=True)
            partial = np.array([area.get(label, 0.0) for label in owners.tolist()])
            np.add.at(partial, position.ravel(), block.weights)
            area.update(zip(owners.tolist(), partial.tolist(), strict=True))
    for area in sums:
        area[_INTERNAL] = area.get(_INTERNAL, 0.0) + cut_away
    return tuple(
        replace(
            _attribution(
                grid,
                labels,
                area,
                of_gaps,
                bare_m2,
                samples,
                edge,
                total_area,
                bodies,
                bodies_known,
                gaps,
            ),
            far_area_by_label_m2=far_surface.by_label(),
            far_contact_gap_area_by_label_m2=far_gap_surface.by_label(),
        )
        for labels, area, of_gaps, bare_m2, far_surface, far_gap_surface in zip(
            label_arrays, sums, gap_sums, without_metal, far, far_gaps, strict=True
        )
    )


class _FarSurface:
    """Surface without a labeled voxel around it, by the region of the nearest voxel of the mask."""

    def __init__(self, grid: VoxelGrid, labels: NDArray[np.integer[Any]]) -> None:
        self._grid = grid
        self._labels = labels
        self._cells: list[NDArray[np.int64]] = []
        self._areas: list[NDArray[np.float64]] = []
        self._count = 0
        self._sums: dict[int, float] = {}

    def add(self, voxels: NDArray[np.int64], areas_m2: NDArray[np.float64]) -> None:
        """Add samples by the voxel that holds each of them, shape ``(n, 3)``."""
        if not len(voxels):
            return
        linear = np.ravel_multi_index(tuple(voxels.T), self._grid.shape)
        cells, position = np.unique(linear, return_inverse=True)
        self._cells.append(cells)
        self._areas.append(np.bincount(position.ravel(), weights=areas_m2))
        self._count += len(cells)
        if self._count >= FAR_VOXELS:
            self._look_up()

    def _look_up(self) -> None:
        cells, position = np.unique(np.concatenate(self._cells), return_inverse=True)
        areas = np.bincount(position.ravel(), weights=np.concatenate(self._areas))
        voxels = np.stack(np.unravel_index(cells, self._grid.shape), axis=1)
        found, position = np.unique(
            nearest_labels(self._grid, self._labels, voxels), return_inverse=True
        )
        for label, area in zip(
            found.tolist(), np.bincount(position.ravel(), weights=areas).tolist(), strict=True
        ):
            self._sums[label] = self._sums.get(label, 0.0) + area
        self._cells, self._areas, self._count = [], [], 0

    def by_label(self) -> dict[int, float]:
        """The area of each label; that nearest to a voxel without a label is left out."""
        if self._count:
            self._look_up()
        return {label: area for label, area in sorted(self._sums.items()) if label != 0}


def _attribution(
    grid: VoxelGrid,
    label_array: NDArray[np.integer[Any]],
    sums: dict[int, float],
    gap_sums: dict[int, float],
    without_metal_m2: float,
    samples: _SurfaceSamples,
    edge: float,
    total_area: float,
    bodies: _Bodies | None,
    bodies_known: bool,
    gaps: ContactGaps | None,
) -> SurfaceAttribution:
    """The result for one label array from the area ``sums`` per owner."""
    internal_area = sums.pop(_INTERNAL, 0.0)
    unattributed = sums.pop(0, 0.0)
    border_width = 1.0
    if samples.edge_m > edge and (
        (bodies is not None and bodies.has_borders)
        or gap_sums
        or divides_the_casting(grid, label_array)
    ):
        border_width = samples.edge_m / edge
    return SurfaceAttribution(
        area_by_label_m2=dict(sorted(sums.items())),
        unattributed_area_m2=unattributed,
        total_area_m2=total_area,
        internal_area_m2=internal_area,
        border_width_voxels=border_width,
        bodies_known=bodies_known,
        unattributed_without_metal_m2=min(without_metal_m2, unattributed),
        contact_gap_area_by_label_m2=dict(sorted(gap_sums.items())),
        contact_gap_m=0.0 if gaps is None else gaps.width_m,
    )


def _directed_edges(faces: NDArray[np.int64]) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """A number for every side of the triangles, and that of the same side reversed."""
    count = int(faces.max()) + 1
    start, end = faces.reshape(-1), faces[:, [1, 2, 0]].reshape(-1)
    return start * count + end, end * count + start


def _is_closed(faces: NDArray[np.int64]) -> bool:
    """Whether every side of a triangle is that of exactly one other one, reversed."""
    forward, backward = (np.sort(sides) for sides in _directed_edges(faces))
    return bool(np.all(forward[1:] != forward[:-1])) and bool(np.array_equal(forward, backward))


def _has_shared_edge(faces: NDArray[np.int64]) -> bool:
    """Whether more than two triangles meet at an edge."""
    _, uses = np.unique(np.minimum(*_directed_edges(faces)), return_counts=True)
    return bool((uses > 2).any())


@dataclass(frozen=True)
class _SampleCells:
    """The voxels that hold the sample points; they do not depend on the labels."""

    near: NDArray[np.int64]
    """The points at most one cell beyond the grid."""
    voxel: NDArray[np.int64]
    """Voxel of each of these points, clipped to the grid."""
    cells: NDArray[np.int64]
    """Each of these voxels once."""
    cell_of_point: NDArray[np.int64]
    """Position in :attr:`cells` of the voxel of each near point."""

    @classmethod
    def of(
        cls,
        points: NDArray[np.float64],
        origin: NDArray[np.float64],
        spacing: NDArray[np.float64],
        shape: NDArray[np.int64],
    ) -> _SampleCells:
        cell = np.floor((points - origin) / spacing)
        # A point at most one cell beyond the grid counts as in the border voxel; a point
        # farther outside has no voxel of the grid around it and stays unattributed (module
        # docstring). The test runs on the floats, before a far point could overflow int64.
        near = np.flatnonzero(np.all((cell >= -1.0) & (cell <= shape), axis=1))
        voxel = np.clip(cell[near].astype(np.int64), 0, shape - 1)
        del cell
        grid_shape = (int(shape[0]), int(shape[1]), int(shape[2]))
        linear = np.ravel_multi_index((voxel[:, 0], voxel[:, 1], voxel[:, 2]), grid_shape)
        cells_linear, cell_of_point = np.unique(linear, return_inverse=True)
        cells = np.stack(np.unravel_index(cells_linear, grid_shape), axis=1)
        return cls(near, voxel, cells, cell_of_point)


def _owners(
    labels: NDArray[np.integer[Any]],
    around: tuple[NDArray[np.int64], NDArray[np.int64]],
    points: NDArray[np.float64],
    found: _SampleCells,
    origin: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shape: NDArray[np.int64],
) -> NDArray[np.int64]:
    """Region of each sample point, 0 for none (module docstring). ``around`` is the range of
    the labels around the cells of ``found`` (:func:`_label_ranges_around`)."""
    owner = np.zeros(len(points), dtype=np.int64)
    near, voxel, cell_of_point = found.near, found.voxel, found.cell_of_point
    if not len(near):
        return owner
    # The labels around each voxel that holds a sample point: one label decides all its
    # points at once; only voxels next to a region border need the distances.
    highest, lowest = around
    near_owner = np.where(highest == 0, 0, lowest)[cell_of_point]
    border = np.flatnonzero(((highest != lowest) & (highest != 0))[cell_of_point])
    if len(border):
        near_owner[border] = _nearest_label(
            labels, points[near[border]], voxel[border], origin, spacing, shape
        )
    owner[near] = near_owner
    return owner


def _label_at(
    labels: NDArray[np.integer[Any]], cells: NDArray[np.int64], shape: NDArray[np.int64]
) -> NDArray[np.int64]:
    """Label of each cell, 0 beyond the grid."""
    valid = np.all((cells >= 0) & (cells < shape), axis=1)
    clipped = np.clip(cells, 0, shape - 1)
    found = labels[clipped[:, 0], clipped[:, 1], clipped[:, 2]].astype(np.int64)
    result: NDArray[np.int64] = np.where(valid, found, 0)
    return result


def _label_ranges_around(
    label_arrays: Sequence[NDArray[np.integer[Any]]],
    cells: NDArray[np.int64],
    shape: NDArray[np.int64],
) -> list[tuple[NDArray[np.int64], NDArray[np.int64]]]:
    """Highest label, and lowest nonzero label, among the 27 voxels around each cell, for each
    of ``label_arrays``.

    The highest is 0 when no voxel around the cell is labeled. The 27 neighbors are visited
    one after the other, so the memory is a few arrays of the cells (see "Memory"). The labels
    must not be negative.
    """
    strides = np.array([shape[1] * shape[2], shape[2], 1])
    linear = cells @ strides
    # Only a cell on the border of the grid has neighbors beyond it.
    border = np.flatnonzero(np.any((cells == 0) | (cells == shape - 1), axis=1))
    flat = [labels.ravel() for labels in label_arrays]
    unsigned = [np.dtype(f"u{labels.itemsize}") for labels in flat]
    highest = [np.zeros(len(cells), dtype=kind) for kind in unsigned]
    # The lowest label minus one: a 0 wraps to the largest number and so never is the lowest.
    lowest = [np.full(len(cells), np.iinfo(kind).max, dtype=kind) for kind in unsigned]
    for offset in _NEIGHBOR_OFFSETS:
        neighbor = linear + offset @ strides
        at_border = cells[border] + offset
        beyond = border[np.any((at_border < 0) | (at_border >= shape), axis=1)]
        neighbor[beyond] = 0
        for labels, kind, high, low in zip(flat, unsigned, highest, lowest, strict=True):
            label = labels[neighbor].astype(kind, copy=False)
            label[beyond] = 0
            np.maximum(high, label, out=high)
            label -= 1
            np.minimum(low, label, out=low)
    none = np.iinfo(np.int64).max
    return [
        (high.astype(np.int64), np.where(high == 0, none, low.astype(np.int64) + 1))
        for high, low in zip(highest, lowest, strict=True)
    ]


def _nearest_label(
    labels: NDArray[np.integer[Any]],
    points: NDArray[np.float64],
    voxel: NDArray[np.int64],
    origin: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shape: NDArray[np.int64],
) -> NDArray[np.int64]:
    """Label of the nearest labeled voxel center among the 27 around each point.

    Of equally near centers the first in the order of ``_NEIGHBOR_OFFSETS`` wins.
    """
    best = np.full(len(points), np.inf)
    result = np.zeros(len(points), dtype=np.int64)
    for offset in _NEIGHBOR_OFFSETS:
        neighbor = voxel + offset
        label = _label_at(labels, neighbor, shape)
        difference = origin + (neighbor + 0.5) * spacing - points
        distance2 = np.sum(difference**2, axis=1)
        closer = (label != 0) & (distance2 < best)
        best = np.where(closer, distance2, best)
        result = np.where(closer, label, result)
    return result
