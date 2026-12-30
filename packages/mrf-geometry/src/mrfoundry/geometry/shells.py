"""Closed shells of a surface mesh: bodies, voids and overlapping bodies.

A surface mesh can hold several closed *shells*: sets of triangles connected across shared
edges. An STL or STEP export of a casting with its risers or gating as separate bodies gives
one shell per body, and a hollow body gives an outer shell and one inner shell per enclosed
void. The shells may overlap: the bodies of such an export are often not merged.

**Roles.** :class:`SurfaceMesh` triangles are oriented counterclockwise when seen from
outside the solid, so the orientation of a shell says on which side of it the material is:

* A shell with a positive enclosed volume is the outer boundary of a **body**.
* A shell with a negative enclosed volume faces inwards. If it lies inside a body shell, it
  is the boundary of a **void** (an enclosed hole) of that body.
* A shell with a negative volume that lies inside no body shell cannot bound a void: it is
  an inverted body (its normals point inwards) and is treated as a body.

**Inverted models.** When every normal of a hollow model is reversed (a common export error),
the outer shell has a negative volume and the void shell a positive one, so the rules above
would take the void for a body and fill it (issue #1612). Such a model is recognized as a
whole: the surface is closed and consistently oriented, the sum of the signed shell volumes
is negative, and every shell of positive volume lies wholly inside shells of negative
volume. The rules are then applied with the sign of every shell volume reversed, so the
roles, the material and the overlaps are those of the correctly oriented model. Only the
roles change: :attr:`Shell.volume_m3` keeps the sign the file gives it, and the import still
warns that the normals point inwards. Not flipped are:

* a model with a correct body beside an inverted one, even a larger one: the positive shell
  lies inside no negative one, and flipping would fill the voids of the correct body;
* a model with a correct body partly sunk into an inverted one (a riser in a casting):
  flipping would cut the riser out of the casting. An inverted model whose void reaches
  out of its body has the same triangles and is not flipped either;
* a surface with open edges, whose shells enclose no volume;
* a surface that is not consistently oriented, whose shells get no roles at all. The import
  turns single triangles that face the wrong way before the shells are looked at
  (:mod:`mrfoundry.geometry.triangle_orientation`); it does not judge a whole shell.

A correct body that lies wholly inside a larger inverted one has the same triangles as an inverted
model with a void, and is taken for the void.

Whether a shell lies inside a body is decided by its *test points*: one just inside the
region the shell encloses, next to the centroid of each of its triangles. A negative shell
is a void when at least half of them lie inside a body. A negative shell with test points
both inside and outside the bodies crosses a body surface: its role is a guess, and it is
reported as overlapping (below). To recognize an inverted model the same test points of a
positive shell must all lie inside the negative shells.

**Material.** A point belongs to the solid when its *material count*, the number of body
shells that enclose it minus the number of void shells that enclose it, is positive. This
is the union of all bodies, each without its own voids, and it does not depend on how the
bodies overlap. For a consistently oriented surface it is the winding-number rule
(:attr:`ShellStructure.face_weights` gives the triangle weights that turn the signed ray
crossings of the surface into the material count). The plain parity rule (inside when a
ray crosses the surface an odd number of times) agrees with it only when no bodies overlap:
it removes the overlap of two bodies (issue #23). A shell can also enclose a region more than
once, when its own surfaces cross: two bodies that share a closed loop of edges can be separated
the wrong way round (:mod:`mrfoundry.geometry.mesh_cleanup`), which gives such shells. Every
test here therefore counts how often a shell encloses a point, with the direction of each
crossing (issue #2461). The material count then does not depend on how the triangles were paired,
with one exception: a shell separated the wrong way round can enclose more volume inwards than
outwards. It can then be taken for an inverted body, and the material count is wrong.

**Overlap.** A body overlaps other shells when one of its test points lies in their
material (their material count there is at least one). This catches bodies with flush
(coplanar) side faces, whose surfaces meet only along shared planes and edges, and bodies
lying wholly inside other bodies (a duplicated body, a riser modeled inside the casting).
Two shells also overlap when their surfaces cross: an edge of one passes through the
surface of the other, which catches overlaps that no test point falls into (two crossing
bars). It passes through the interior of a triangle, or through an edge or a corner where it
passes through the planes of all the triangles that meet there in the same direction, as at
the diagonal of a flat face. There it must reach farther from each plane than the test
points lie from their triangles. A crossing at an edge or corner of any other kind, or at the end
of the crossing edge, is not counted. A void overlaps when one of its test
points lies outside the material of the other shells: it leaves the body it is a void of.
Shells that only touch (along a face, an edge or a vertex) do not overlap: a test point lies inside
its own shell, off the touching face, and a crossing no deeper than the rounding of an STL file
(:func:`_pierce_tolerance_m`) is not counted. Limitation: a round body that lies on a flat face,
which it touches along a line, can still be reported when it comes from an STL file. Overlapping
bodies make the volume enclosed by the surface (:attr:`SurfaceMesh.volume_m3`) count the overlap
more than once; the voxel grid and everything computed from it use the union.

**Memory.** The tests above pair boxes on a uniform grid (a broad phase) and keep the
triangles, boxes and grid entries of the shells they compare. The peak grows with the
triangles of the shells: measured on fictitious hollow UV spheres (issue #1652), as the
allocations on top of the mesh and its triangle coordinates,

* :func:`find_shells` took 1.9 GB for 2.09 + 2.00 million triangles (about 470 bytes per
  triangle), 3.1 GB for 3.60 + 3.45 million and 3.6 GB for 4.12 + 4.12 million, which fit
  a 5 GB address-space limit with little headroom: the whole process, mesh included, came
  close to the limit, so about 8 million triangles is not a safe size under it;
* :func:`overlapping_shells` took 2.7 GB for 2.09 + 2.00 million triangles and 3.8 GB for
  3.02 + 2.88 million.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from functools import cached_property
from typing import Final
from weakref import WeakKeyDictionary

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = [
    "MaterialBoundary",
    "ParitySurface",
    "Shell",
    "ShellRole",
    "ShellStructure",
    "count_shells",
    "covered_by_own_shell",
    "find_shells",
    "on_material_boundary",
    "overlapping_shells",
    "self_crossing_shells",
]

# Numerical tolerances, not physical constants.
#
# The test points of a shell lie the contact tolerance (SurfaceMesh.contact_tolerance_m) off the
# centroids of its triangles: above the rounding noise of the coordinates and far below any wall a
# casting model has.

# Where :func:`self_crossing_shells` tests a triangle: this fraction of the way from the middle
# of the shared edge to the centroid. A numerical parameter, not a physical constant.
_NEXT_TO_EDGE: Final = 1e-3
# Shift of the ray of a point-in-shell test in x and y, as a fraction of the diagonal, so
# that the ray misses edges and vertices; irrational ratios keep it off grid-like models.
_RAY_SHIFT_FRACTION: Final = (1e-9 * (math.sqrt(2.0) - 1.0), 1e-9 * (math.sqrt(3.0) - 1.0))
# Smallest distance, as a fraction of the diagonal, that an edge end must lie off the plane
# of a triangle for the edge to count as passing through it. Smaller distances are rounding
# noise of faces that only touch. A crossing point closer than this to an edge of the triangle
# counts as lying on that edge, where the larger contact tolerance applies instead.
_PIERCE_TOLERANCE_FRACTION: Final = 1e-9
# The same distance in float32 steps (2^-23) of the largest coordinate, where that is more. An STL
# file moves each of two touching faces by up to 0.87 steps (contact_tolerance_m), so they cross by
# up to 1.7 steps, and no file can tell that from an overlap.
_PIERCE_FLOAT32_STEPS: Final = 2.0
# Upper bound on the (edge, triangle) candidate pairs held at once by the overlap test, and
# on the cell entries of its broad phase. Software limits on memory use.
_PAIR_CHUNK: Final = 2_000_000
_MAX_CELL_ENTRIES: Final = 4_000_000
# The same for the pairs of boxes that share a cell. Fewer at once take less time here, measured on
# long facets, narrow rings and spheres.
_BOX_PAIR_CHUNK: Final = 250_000
# The estimate of the time of the broad phase: the cell entries of the boxes it counts pairs of, and
# the comparisons of two boxes in the time one entry takes. Software parameters, measured.
_COST_ENTRIES: Final = 300_000
_TESTS_PER_ENTRY: Final = 3.0
# Length of a box, as a fraction of the largest coordinate, up to which it is taken as rounding when
# the cell size is chosen: a few times the rounding of an STL in single precision (2**-24). A
# software limit, for speed only: the pairs do not depend on it.
_FLAT_BOX: Final = 2.5e-7
# Test points of a shell that the overlap test tries first, before all the others: most
# overlaps show in them, and the test stops there. A software limit, for speed only.
_FIRST_POINTS: Final = 4096
# Candidate triangles per point, beyond one per triangle of the shell, up to which a kept
# broad phase is used. A software limit, for speed only.
_KEPT_CANDIDATES_PER_POINT: Final = 64
# Up to this many triangles of a shell, comparing every ray with every triangle takes less time than
# a grid: 0.2 to 0.8 of it, measured on prisms and boxes with 1 to 1 000 000 rays. A software limit,
# for speed only.
_FEW_TRIANGLES: Final = 128

# First cell, cells per axis and cell count of every box of a broad phase.
type _Cells = tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.int64]]
# Cell keys, owning boxes and finer keys (:func:`_sorted_entries`).
type _SortedEntries = tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.int64] | None]


class ShellRole(StrEnum):
    """What a closed shell bounds (see the module docstring)."""

    BODY = "body"
    """The outer boundary of a body: the material is inside the shell."""
    VOID = "void"
    """The boundary of a void of a body: the material is outside the shell."""


@dataclass(frozen=True, eq=False)
class Shell:
    """One closed shell of a surface mesh.

    Attributes:
        face_indices: Indices of the shell's triangles in :attr:`SurfaceMesh.faces`.
        volume_m3: Volume enclosed by the shell, signed by its orientation: negative when
            its triangles face inwards.
        role: Whether the shell bounds a body or a void. The sign of the volume does not
            tell: in an inverted model (module docstring) a void has a positive volume.
    """

    face_indices: NDArray[np.int64]
    volume_m3: float
    role: ShellRole

    @property
    def role_sign(self) -> int:
        """``+1`` for a body, ``-1`` for a void: the shell's share of the material count."""
        return 1 if self.role is ShellRole.BODY else -1

    @property
    def material_volume_m3(self) -> float:
        """The enclosed volume counted as material: positive for a body, negative for a void."""
        return self.role_sign * abs(self.volume_m3)


@dataclass(frozen=True, eq=False)
class ShellStructure:
    """The closed shells of a surface mesh and their roles.

    Attributes:
        shells: The shells, in the order of their first triangle in the mesh.
        face_shell: Index into :attr:`shells` of every triangle of the mesh.
        oriented: Whether the triangles are consistently oriented (every edge is used once
            in each direction). Only then do the shell volumes, and so the roles, mean
            anything; otherwise every shell is taken as a body.
    """

    shells: tuple[Shell, ...]
    face_shell: NDArray[np.int64]
    oriented: bool

    @property
    def material_volume_m3(self) -> float:
        """The body volumes minus the void volumes, overlaps counted once per body."""
        return float(sum(shell.material_volume_m3 for shell in self.shells))

    @property
    def face_weights(self) -> NDArray[np.int8] | None:
        """Weight of every triangle for the material count, or ``None`` if not oriented.

        A ray that crosses a triangle from its outer to its inner side (against the
        triangle's normal) adds the triangle's weight to the count along the ray, one that
        crosses it the other way subtracts it. The weight is the role sign of the shell
        times the sign of its volume, so the count is the material count of the module
        docstring whichever way each shell is oriented.
        """
        if not self.oriented:
            return None
        per_shell = np.array(
            [shell.role_sign * int(np.sign(shell.volume_m3)) for shell in self.shells],
            dtype=np.int8,
        )
        weights: NDArray[np.int8] = per_shell[self.face_shell]
        return weights


# The shells per mesh, for as long as the mesh lives (:func:`find_shells`).
_KNOWN: WeakKeyDictionary[SurfaceMesh, ShellStructure] = WeakKeyDictionary()


# The result of overlapping_shells per structure, for as long as the structure lives.
_KNOWN_OVERLAPS: WeakKeyDictionary[ShellStructure, tuple[int, ...]] = WeakKeyDictionary()


def _known_shells(mesh: SurfaceMesh) -> ShellStructure | None:
    """The kept shells of a mesh, unless its arrays can be written to: they may have changed."""
    return _KNOWN.get(mesh) if _is_read_only(mesh) else None


def with_known_shells(mesh: SurfaceMesh, copied: Callable[[], SurfaceMesh]) -> SurfaceMesh:
    """The mesh ``copied`` makes with the arrays of ``mesh``, with the shells known of ``mesh``.

    They are looked up first, because a new mesh makes the arrays read-only again, and then it no
    longer shows that they can have changed.
    """
    known = _known_shells(mesh)
    other = copied()
    if other.vertices_m is not mesh.vertices_m or other.faces is not mesh.faces:
        raise ValueError("the two meshes do not share their arrays")
    if known is not None:
        _KNOWN[other] = known
    return other


def _is_read_only(mesh: SurfaceMesh) -> bool:
    return not (mesh.vertices_m.flags.writeable or mesh.faces.flags.writeable)


def count_shells(mesh: SurfaceMesh) -> int:
    """Number of shells: sets of triangles connected across shared edges.

    Unlike :func:`find_shells` this does not compare the shells with each other, so it also
    suits a surface that is not watertight, with any number of open shells. A triangle
    collapsed to a point has no edge to share and counts as a shell of its own.
    """
    known = _known_shells(mesh)
    if known is not None:
        return len(known.shells)
    return int(_edge_connected_components(mesh.faces).max()) + 1


def find_shells(mesh: SurfaceMesh) -> ShellStructure:
    """Split a surface mesh into its closed shells and give each its role.

    Args:
        mesh: The surface mesh. The roles are only meaningful for a watertight mesh.

    Returns:
        The shells, their roles and the shell of every triangle, with read-only arrays. They are
        kept with the mesh, because nearly every step of an analysis needs them: about 16 bytes per
        triangle for as long as the mesh lives.

    Raises:
        ValueError: The coordinates are so large that the test points overflow.
    """
    known = _known_shells(mesh)
    if known is None:
        known = _find_shells(mesh)
        # Someone can make the arrays writable, and the shells can then change.
        if _is_read_only(mesh):
            _KNOWN[mesh] = known
    return known


def _find_shells(mesh: SurfaceMesh) -> ShellStructure:
    """The shells of :func:`find_shells`, calculated."""
    faces = mesh.faces
    labels = _edge_connected_components(faces)
    labels.setflags(write=False)
    count = int(labels.max()) + 1
    oriented = _is_consistently_oriented(faces)
    triangles = mesh.triangles_m
    # Volumes relative to the bounding-box center: the same for a closed shell, with less
    # cancellation for models far from the origin.
    center = mesh.bounds_m.mean(axis=0)
    a, b, c = (triangles[:, k] - center for k in range(3))
    tetra = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6.0
    volumes = np.bincount(labels, weights=tetra, minlength=count)
    # Three copies of the coordinates: free them before the void test.
    del a, b, c, tetra
    order = np.argsort(labels, kind="stable")
    order.setflags(write=False)  # and with it the parts below
    starts = np.searchsorted(labels[order], np.arange(count + 1))
    members = [order[starts[k] : starts[k + 1]] for k in range(count)]

    voids: set[int] = set()
    if oriented:
        positive = set(np.flatnonzero(volumes > 0.0).tolist())
        inverted = False
        if positive and volumes.sum() < 0.0 and _is_closed(faces):
            # Perhaps a hollow model with every normal reversed (module docstring).
            voids = _void_shells(mesh, triangles, members, volumes, flipped=True)
            inverted = voids == positive
        if not inverted:
            voids = _void_shells(mesh, triangles, members, volumes, flipped=False)
    shells = tuple(
        Shell(
            face_indices=members[k],
            volume_m3=float(volumes[k]),
            role=ShellRole.VOID if k in voids else ShellRole.BODY,
        )
        for k in range(count)
    )
    return ShellStructure(shells=shells, face_shell=labels, oriented=oriented)


def _void_shells(
    mesh: SurfaceMesh,
    triangles: NDArray[np.float64],
    members: list[NDArray[np.int64]],
    volumes: NDArray[np.float64],
    *,
    flipped: bool,
) -> set[int]:
    """Indices of the shells that face inwards and lie inside a shell that faces outwards.

    With ``flipped`` every shell counts as facing the other way than its triangles do, and
    a shell must lie inside with all its test points, not only with half of them: one that
    reaches out is rather a correct body sunk into an inverted one.
    """
    outwards = volumes < 0.0 if flipped else volumes > 0.0
    inwards = volumes > 0.0 if flipped else volumes < 0.0
    # Without a shell of each kind there is no void: copy no body.
    if not outwards.any() or not inwards.any():
        return set()
    bodies = [
        _ShellGeometry(mesh.vertices_m, mesh.faces[members[k]], triangles[members[k]], volumes[k])
        for k in np.flatnonzero(outwards)
    ]
    diagonal = mesh.diagonal_m
    voids: set[int] = set()
    contact_m = mesh.contact_tolerance_m
    for k in np.flatnonzero(inwards).tolist():
        points = _test_points(triangles[members[k]], volumes[k], contact_m)
        inside = np.zeros(len(points), dtype=bool)
        for body in bodies:
            inside |= _enclosures(points, body, diagonal) > 0
        if inside.all() if flipped else 2 * np.count_nonzero(inside) >= len(points):
            voids.add(k)
    return voids


def overlapping_shells(mesh: SurfaceMesh, structure: ShellStructure) -> tuple[int, ...]:
    """Indices of the shells that overlap another shell (see the module docstring).

    The test needs the roles, so it is only meaningful for a watertight, consistently
    oriented mesh (:attr:`ShellStructure.oriented`).

    **The result is not reliable for open shells.** Whether a point lies in a shell is
    decided by counting the crossings of a ray, and a ray that passes through a hole misses
    one: the test can then report an overlap that does not exist and miss one that does. It
    does not detect this. Check :attr:`SurfaceMesh.is_watertight` first, as
    :func:`~mrfoundry.geometry.surface_mesh.check_surface_mesh` does.

    Args:
        mesh: The surface mesh the shells were found in.
        structure: Its shells, from :func:`find_shells`.

    Returns:
        The indices into ``structure.shells`` of every shell that overlaps another shell,
        and of the bodies it overlaps; empty when none do. They are kept with the shells that
        :func:`find_shells` keeps with the mesh.

    Raises:
        ValueError: The coordinates are so large that the test points overflow.
    """
    kept = _known_shells(mesh) is structure
    if kept and structure in _KNOWN_OVERLAPS:
        return _KNOWN_OVERLAPS[structure]
    found = _overlapping_shells(mesh, structure)
    if kept:
        _KNOWN_OVERLAPS[structure] = found
    return found


def _overlapping_shells(mesh: SurfaceMesh, structure: ShellStructure) -> tuple[int, ...]:
    """The indices of :func:`overlapping_shells`, calculated."""
    shells = structure.shells
    if len(shells) < 2:
        return ()
    triangles = mesh.triangles_m
    diagonal = mesh.diagonal_m
    tolerance = _pierce_tolerance_m(mesh)
    offset = mesh.contact_tolerance_m
    geometry = [
        _ShellGeometry(
            mesh.vertices_m,
            mesh.faces[shell.face_indices],
            triangles[shell.face_indices],
            shell.volume_m3,
        )
        for shell in shells
    ]
    boxes = np.array([shell.bounds for shell in geometry])
    meeting = np.all(
        (boxes[:, None, 0] <= boxes[None, :, 1] + tolerance)
        & (boxes[None, :, 0] <= boxes[:, None, 1] + tolerance),
        axis=2,
    )
    found: set[int] = set()
    # The test points first: they also catch flush faces and coincident surfaces.
    for k, shell in enumerate(shells):
        others = [j for j in range(len(shells)) if j != k and meeting[k, j]]
        if not others:
            continue
        all_points = _test_points(geometry[k].triangles, shell.volume_m3, offset)
        body = shell.role is ShellRole.BODY
        for points in (all_points[:_FIRST_POINTS], all_points[_FIRST_POINTS:]):
            count = np.zeros(len(points), dtype=np.int64)
            inside: dict[int, NDArray[np.bool_]] = {}
            for j in others:
                enclosures = _enclosures(points, geometry[j], diagonal)
                inside[j] = enclosures > 0
                count += shells[j].role_sign * enclosures
            # A body must not reach into material, a void must stay inside it.
            wrong = count >= 1 if body else count <= 0
            if not wrong.any():
                continue
            found.add(k)
            # A body is reported with the bodies its test points reach into, a void with
            # the bodies it lies in partly. Bodies missed by stopping here are found by
            # their own test points or by the crossing test below.
            found.update(
                j
                for j, mask in inside.items()
                if shells[j].role is ShellRole.BODY
                and bool(np.any((mask & wrong) if body else mask))
            )
            break
    for i, j in np.argwhere(np.triu(meeting, k=1)).tolist():
        if i in found and j in found:
            continue
        if _surfaces_cross(geometry[i], geometry[j], tolerance, offset) or (
            _surfaces_cross(geometry[j], geometry[i], tolerance, offset)
        ):
            found.update((i, j))
    return tuple(sorted(found))


class MaterialBoundary:
    """Tells which points on a surface lie on the boundary of the material.

    A point on a triangle lies on the boundary when the material count (module docstring)
    is zero just off the triangle, on the side away from the material of its shell: by the
    same small offset as the test points. Where bodies overlap, the triangles of one body
    that lie inside another are not on the boundary of the union, nor is any point of them.
    The same holds for the faces of a shell that runs through itself, inside its own metal; a
    single shell is only tested when ``self_crossing`` flags it. In a void that runs through
    itself, the faces of one part inside the other have no material on either side: they are not on
    the boundary either (issue #2519). The same holds for the faces of a void inside another void,
    or where two voids touch (issue #2685). Every point of a single shell that does not run through
    itself is on the boundary.
    So it is for a mesh that is not consistently oriented, whose shells do not tell the material
    side: the parity rule then decides, and :class:`ParitySurface` tells where the surface
    separates.

    What the test needs of the whole surface is computed when it is first needed and kept:
    keep the object when a surface is asked about more than once.

    Args:
        mesh: The surface mesh the shells were found in.
        structure: Its shells, from :func:`find_shells`.
        single_use: Do not prepare the shells for further calls: saves that work for one call.
        self_crossing: One flag per shell, whether it runs through itself, from
            :func:`~mrfoundry.geometry.self_crossing.crossed_shells`. Needed for a single shell
            and for a void; the bodies among several shells are always tested.
    """

    def __init__(
        self,
        mesh: SurfaceMesh,
        structure: ShellStructure,
        *,
        single_use: bool = False,
        self_crossing: NDArray[np.bool_] | None = None,
    ) -> None:
        self._tested = len(structure.shells) > 1 or (
            self_crossing is not None and bool(self_crossing.any())
        )
        self._mesh = mesh
        self._structure = structure
        self._single_use = single_use
        self._self_crossing = self_crossing

    @cached_property
    def _doubtful_voids(self) -> NDArray[np.bool_]:
        """The voids that run through themselves, or that another void overlaps or touches,
        judged by the bounding boxes: behind their faces can be a void too."""
        shells = self._structure.shells
        voids = np.array([shell.role is ShellRole.VOID for shell in shells], dtype=bool)
        doubtful = np.zeros(len(shells), dtype=bool)
        if self._self_crossing is not None:
            doubtful |= voids & self._self_crossing
        index = np.flatnonzero(voids)
        if len(index) < 2:
            return doubtful
        corners = [self._mesh.vertices_m[self._mesh.faces[shells[k].face_indices]] for k in index]
        low = np.array([part.min(axis=(0, 1)) for part in corners])
        high = np.array([part.max(axis=(0, 1)) for part in corners])
        reach_m = self._mesh.contact_tolerance_m
        for row, k in enumerate(index):
            near = np.all((low <= high[row] + reach_m) & (low[row] <= high + reach_m), axis=1)
            doubtful[k] |= np.count_nonzero(near) > 1  # it is near itself
        return doubtful

    @cached_property
    def _weights(self) -> NDArray[np.int8] | None:
        return self._structure.face_weights if self._tested else None

    @cached_property
    def _shells(self) -> list[tuple[int, _ShellGeometry]]:
        mesh = self._mesh
        return [
            (
                shell.role_sign,
                _ShellGeometry(
                    mesh.vertices_m,
                    mesh.faces[shell.face_indices],
                    mesh.vertices_m[mesh.faces[shell.face_indices]],
                    shell.volume_m3,
                ),
            )
            for shell in self._structure.shells
        ]

    @cached_property
    def _diagonal_m(self) -> float:
        return self._mesh.diagonal_m

    def __call__(
        self, points_m: NDArray[np.float64], face_index: NDArray[np.int64]
    ) -> NDArray[np.bool_]:
        """One flag per point.

        Args:
            points_m: Points on the triangles, shape ``(n, 3)``.
            face_index: Index into :attr:`SurfaceMesh.faces` of the triangle of each point.

        Raises:
            ValueError: A point is not finite, or the coordinates are so large that the
                points moved off the triangles overflow.
        """
        points = np.asarray(points_m, dtype=np.float64)
        _require_finite(points, "points")
        weights = self._weights
        if weights is None or len(points) == 0:
            return np.ones(len(points), dtype=bool)
        off = self._off_the_material(points, face_index, weights)
        count = self._material_count(off)
        boundary: NDArray[np.bool_] = count <= 0
        # The other side of the triangle can lie in a void too: in a part that crosses this one, or
        # in one that ends on it, of the same void or of another one.
        near_void = self._doubtful_voids[self._structure.face_shell[face_index]]
        doubtful = np.flatnonzero(near_void & (count <= 0))
        if len(doubtful):
            behind = 2.0 * points[doubtful] - off[doubtful]
            boundary[doubtful] = self._material_count(behind) > 0
        return boundary

    def between_voids(
        self, points_m: NDArray[np.float64], face_index: NDArray[np.int64]
    ) -> NDArray[np.bool_]:
        """Whether each point lies on a face of a void with no material on either side, because
        the same void or another one lies behind it too. The arguments are those of a call.

        Only voids that overlap or touch, or run through themselves, can have such faces. A face of
        a void inside a second body has material on both sides and is none. Never true for a point
        that is on the boundary by a call of the object.
        """
        points = np.asarray(points_m, dtype=np.float64)
        between = np.zeros(len(points), dtype=bool)
        weights = self._weights
        if weights is None:
            return between
        asked = np.flatnonzero(self._doubtful_voids[self._structure.face_shell[face_index]])
        if len(asked) == 0:
            return between
        off = self._off_the_material(points[asked], face_index[asked], weights)
        empty = self._material_count(off) <= 0
        asked, off = asked[empty], off[empty]
        between[asked] = self._material_count(2.0 * points[asked] - off) <= 0
        return between

    def _off_the_material(
        self,
        points: NDArray[np.float64],
        face_index: NDArray[np.int64],
        weights: NDArray[np.int8],
    ) -> NDArray[np.float64]:
        """The points moved off their triangles by the contact tolerance, away from the material."""
        triangles = self._mesh.vertices_m[self._mesh.faces[face_index]]
        normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        lengths = np.linalg.norm(normals, axis=1)
        lengths[lengths == 0.0] = 1.0  # a triangle without area carries no point
        # A ray that crosses a triangle against its normal adds its weight to the material
        # count, so the material lies behind the normal times the weight.
        away = weights[face_index][:, None] * normals / lengths[:, None]
        off: NDArray[np.float64] = points + self._mesh.contact_tolerance_m * away
        return off

    def has_material(
        self, points_m: NDArray[np.float64], face_index: NDArray[np.int64]
    ) -> NDArray[np.bool_]:
        """Whether there is material just off the triangle of each point, on either side.

        There is none at a part that is turned inside out, and none where a face of a void lies in
        another void or outside its body: no voxel grid, however fine, has metal next to such a face
        (issue #2751). A wall thinner than the offset of the test points is not seen.
        The arguments and errors are those of a call of the object. Always true where that test
        takes every point for a point of the boundary without looking.
        """
        points = np.asarray(points_m, dtype=np.float64)
        _require_finite(points, "points")
        weights = self._weights
        found = np.ones(len(points), dtype=bool)
        if weights is None or len(points) == 0:
            return found
        points = self._off_the_edges(points, face_index)
        off = self._off_the_material(points, face_index, weights)
        empty = np.flatnonzero(self._material_count(2.0 * points - off) <= 0)
        found[empty] = self._material_count(off[empty]) > 0
        return found

    def _off_the_edges(
        self, points: NDArray[np.float64], face_index: NDArray[np.int64]
    ) -> NDArray[np.float64]:
        """The points moved toward the centroid of their triangle by the contact tolerance, at most
        half of the way. Beside a point on an edge of a body, the test point lies in the plane of
        the face beyond the edge, where its ray can miss the metal."""
        toward = self._mesh.vertices_m[self._mesh.faces[face_index]].mean(axis=1) - points
        distance = np.linalg.norm(toward, axis=1)
        distance[distance == 0.0] = 1.0  # a point at the centroid stays there
        step = np.minimum(self._mesh.contact_tolerance_m / distance, 0.5)
        moved: NDArray[np.float64] = points + step[:, None] * toward
        return moved

    def _material_count(self, points: NDArray[np.float64]) -> NDArray[np.int64]:
        _require_finite(points, "points")
        # Sorted along x, the points that can lie in the box of a shell are one run: with many
        # small shells, going through all points for each of them took most of the time.
        order = np.argsort(points[:, 0], kind="stable")
        points = points[order]
        low = np.array([geometry.bounds[0, 0] for _, geometry in self._shells])
        high = np.array([geometry.bounds[1, 0] for _, geometry in self._shells])
        first = np.searchsorted(points[:, 0], low, side="left")
        last = np.searchsorted(points[:, 0], high, side="right")
        counted = np.zeros(len(points), dtype=np.int64)
        for (role_sign, geometry), i, j in zip(self._shells, first, last, strict=True):
            if i < j:
                counted[i:j] += role_sign * _enclosures(
                    points[i:j], geometry, self._diagonal_m, keep_columns=not self._single_use
                )
        count = np.empty_like(counted)
        count[order] = counted
        return count


class ParitySurface:
    """Tells where a closed surface separates the inside from the outside by the parity rule.

    The parity rule counts the crossings of a ray with all triangles, whichever way they face:
    an odd number is inside. It is the rule for a mesh that is not consistently oriented. A
    point on a triangle separates when the parity differs just off the triangle on its two
    sides, by the offset of the test points. It does not where two faces lie on each other
    within that offset: the contact of two bodies has material on both sides, and the common
    face of two overlapping bodies has none on either.

    Args:
        mesh: The surface mesh; closed.
    """

    def __init__(self, mesh: SurfaceMesh) -> None:
        self._mesh = mesh

    @cached_property
    def _geometry(self) -> _ShellGeometry:
        # The sign of the volume only turns the sign of the count, which keeps its parity.
        return _ShellGeometry(self._mesh.vertices_m, self._mesh.faces, self._mesh.triangles_m, 1.0)

    def __call__(
        self, points_m: NDArray[np.float64], face_index: NDArray[np.int64]
    ) -> NDArray[np.bool_]:
        """One flag per point; the arguments and errors are those of :class:`MaterialBoundary`."""
        points = np.asarray(points_m, dtype=np.float64)
        _require_finite(points, "points")
        if len(points) == 0:
            return np.zeros(0, dtype=bool)
        front, back = _enclosures_beside(self._mesh, self._geometry, points, face_index)
        separates: NDArray[np.bool_] = (front - back) % 2 != 0
        return separates


class SingleShellInside:
    """Which points on a surface have the inside of their own closed shell, and of no other, behind
    them.

    There the parity rule has the inside too, and nothing on the other side. Where shells overlap,
    lie inside each other or touch, a point is left out: the parity rule does not fill an overlap of
    two bodies, and one of three is thinner than each of them.

    Args:
        mesh: A closed surface mesh; its triangles need not be consistently oriented.
        outward: 1 for every triangle whose normal, as listed, points out of its own shell, and -1
            for the others.
    """

    def __init__(self, mesh: SurfaceMesh, outward: NDArray[np.int8]) -> None:
        self._mesh = mesh
        # Turned, so that every shell counts as one around the points inside it.
        turned = outward[:, None] < 0
        faces = np.where(turned, mesh.faces[:, ::-1], mesh.faces)
        self._outward = outward
        self._geometry = _ShellGeometry(mesh.vertices_m, faces, mesh.vertices_m[faces], 1.0)

    def __call__(
        self, points_m: NDArray[np.float64], face_index: NDArray[np.int64]
    ) -> NDArray[np.bool_]:
        """One flag per point; the arguments and errors are those of :class:`MaterialBoundary`."""
        points = np.asarray(points_m, dtype=np.float64)
        _require_finite(points, "points")
        if len(points) == 0:
            return np.zeros(0, dtype=bool)
        front, back = _enclosures_beside(self._mesh, self._geometry, points, face_index)
        behind = self._outward[face_index] > 0
        inner, outer = np.where(behind, back, front), np.where(behind, front, back)
        single: NDArray[np.bool_] = (inner == 1) & (outer == 0)
        return single


def _enclosures_beside(
    mesh: SurfaceMesh,
    geometry: _ShellGeometry,
    points: NDArray[np.float64],
    face_index: NDArray[np.int64],
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """:func:`_enclosures` just in front of the triangle of each point, and just behind it."""
    corners = mesh.triangles_m[face_index]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    lengths[lengths == 0.0] = 1.0  # a triangle without area carries no point
    off = mesh.contact_tolerance_m * normals / lengths[:, None]
    front, back = (
        _enclosures(points + side, geometry, mesh.diagonal_m, keep_columns=True)
        for side in (off, -off)
    )
    return front, back


def on_material_boundary(
    mesh: SurfaceMesh,
    structure: ShellStructure,
    points_m: NDArray[np.float64],
    face_index: NDArray[np.int64],
    *,
    self_crossing: NDArray[np.bool_] | None = None,
) -> NDArray[np.bool_]:
    """Whether points on the surface lie on the boundary of the material.

    One call of :class:`MaterialBoundary`, which describes the test, the arguments, the
    result and the errors.
    """
    test = MaterialBoundary(mesh, structure, single_use=True, self_crossing=self_crossing)
    return test(points_m, face_index)


def covered_by_own_shell(
    mesh: SurfaceMesh,
    structure: ShellStructure,
    points_m: NDArray[np.float64],
    face_index: NDArray[np.int64],
) -> NDArray[np.bool_]:
    """Whether the shell of its own triangle encloses each point, just off the triangle.

    The point is moved off the triangle to the side the shell does not enclose, by the offset
    of the test points. Only a shell whose surfaces cross each other encloses it there.

    Args:
        mesh: The surface mesh the shells were found in.
        structure: Its shells, from :func:`find_shells`; consistently oriented.
        points_m: Points on the triangles, shape ``(n, 3)``.
        face_index: Index into :attr:`SurfaceMesh.faces` of the triangle of each point.
    """
    diagonal = mesh.diagonal_m
    covered = np.zeros(len(points_m), dtype=bool)
    shell_of_point = structure.face_shell[face_index]
    contact_m = mesh.contact_tolerance_m
    for k in np.unique(shell_of_point).tolist():
        shell = structure.shells[k]
        own = np.flatnonzero(shell_of_point == k)
        corners = mesh.vertices_m[mesh.faces[face_index[own]]]
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        lengths = np.linalg.norm(normals, axis=1)
        lengths[lengths == 0.0] = 1.0  # a triangle without area carries no point
        away = math.copysign(1.0, shell.volume_m3) * normals / lengths[:, None]
        off = points_m[own] + contact_m * away
        faces = mesh.faces[shell.face_indices]
        geometry = _ShellGeometry(mesh.vertices_m, faces, mesh.vertices_m[faces], shell.volume_m3)
        covered[own] = _enclosures(off, geometry, diagonal) > 0
    return covered


def self_crossing_shells(mesh: SurfaceMesh, structure: ShellStructure) -> NDArray[np.bool_]:
    """Which shells enclose material just off their own surface, next to an edge they share.

    Two bodies that share a closed loop of edges can be separated the wrong way round (module
    docstring, "Material"). The shells that result can cross themselves, and one that does so
    covers its own triangles at an edge that lies on an edge of another shell. Only those edges
    are looked at, so a shell that crosses itself anywhere else is not found: for that see
    :func:`~mrfoundry.geometry.self_crossing.crossed_shells`.

    Args:
        mesh: The surface mesh the shells were found in.
        structure: Its shells, from :func:`find_shells`; consistently oriented.
    """
    corners = mesh.triangles_m
    boxes = np.array(
        [
            [
                corners[shell.face_indices].min(axis=(0, 1)),
                corners[shell.face_indices].max(axis=(0, 1)),
            ]
            for shell in structure.shells
        ]
    )
    reach = mesh.contact_tolerance_m
    meeting = np.all(
        (boxes[:, None, 0] <= boxes[None, :, 1] + reach)
        & (boxes[None, :, 0] <= boxes[:, None, 1] + reach),
        axis=2,
    )
    np.fill_diagonal(meeting, False)
    crossing = np.zeros(len(boxes), dtype=bool)
    if not meeting.any():
        return crossing
    faces = mesh.faces
    vertices = mesh.vertices_m
    shell_of_vertex = np.empty(len(vertices), dtype=np.int64)
    shell_of_vertex[faces] = structure.face_shell[:, None]
    # A shared edge lies in the boxes of both shells.
    shared = np.zeros(len(vertices), dtype=bool)
    for k in np.flatnonzero(meeting.any(axis=1)):
        own = np.flatnonzero(shell_of_vertex == k)
        for j in np.flatnonzero(meeting[k]):
            shared[own] |= np.all(
                (vertices[own] >= boxes[j, 0] - reach) & (vertices[own] <= boxes[j, 1] + reach),
                axis=1,
            )
    side_faces, side = np.nonzero(shared[faces] & shared[np.roll(faces, -1, axis=1)])
    if not len(side_faces):
        return crossing
    ends = np.stack([faces[side_faces, side], faces[side_faces, (side + 1) % 3]], axis=1)
    # The same number for vertices of different shells at the same place.
    used, compact = np.unique(ends, return_inverse=True)
    _, place = np.unique(vertices[used], axis=0, return_inverse=True)
    places = np.sort(place.ravel()[compact.reshape(-1, 2)], axis=1)
    _, edge, uses = np.unique(
        places[:, 0] * len(used) + places[:, 1], return_inverse=True, return_counts=True
    )
    crowded = np.flatnonzero(uses[edge] > 2)
    if not len(crowded):
        return crossing
    face = side_faces[crowded]
    middle = vertices[ends[crowded]].mean(axis=1)
    # On the triangle, next to the edge.
    points = middle + _NEXT_TO_EDGE * (vertices[faces[face]].mean(axis=1) - middle)
    covered = covered_by_own_shell(mesh, structure, points, face)
    crossing[structure.face_shell[face[covered]]] = True
    return crossing


def _edge_connected_components(faces: NDArray[np.int64]) -> NDArray[np.int64]:
    """Label of every triangle: triangles sharing an edge get the same label."""
    _, edge_ids = np.unique(_edge_keys(faces), return_inverse=True)
    face_count = len(faces)
    nodes = face_count + int(edge_ids.max()) + 1
    from scipy.sparse import coo_array  # heavy: keep it off the import path of the CLI
    from scipy.sparse.csgraph import connected_components

    rows = np.repeat(np.arange(face_count, dtype=np.int64), 3)
    graph = coo_array(
        (np.ones(len(rows), dtype=np.int8), (rows, face_count + edge_ids)), shape=(nodes, nodes)
    )
    _, labels = connected_components(graph, directed=False)
    # Number the shells in the order of their first triangle.
    face_labels = labels[:face_count]
    _, first, inverse = np.unique(face_labels, return_index=True, return_inverse=True)
    rank = np.empty(len(first), dtype=np.int64)
    rank[np.argsort(first)] = np.arange(len(first))
    result: NDArray[np.int64] = rank[inverse.ravel()]
    return result


def _edge_keys(faces: NDArray[np.int64], vertex_count: int | None = None) -> NDArray[np.int64]:
    """One integer per triangle side, equal for the two sides of a shared edge."""
    n = int(faces.max()) + 1 if vertex_count is None else vertex_count
    sides = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    keys: NDArray[np.int64] = sides[:, 0] * n + sides[:, 1]
    return keys


def _is_consistently_oriented(faces: NDArray[np.int64]) -> bool:
    """Whether no directed edge is used twice (neighbors traverse a shared edge oppositely)."""
    directed = faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    keys = directed[:, 0] * (int(faces.max()) + 1) + directed[:, 1]
    return len(np.unique(keys)) == len(keys)


def _is_closed(faces: NDArray[np.int64]) -> bool:
    """Whether every edge of a consistently oriented mesh is shared by two triangles.

    Consistent orientation leaves at most two uses of an edge, one in each direction.
    """
    return 2 * len(np.unique(_edge_keys(faces))) == 3 * len(faces)


def _test_points(
    triangles: NDArray[np.float64], volume_m3: float, offset_m: float
) -> NDArray[np.float64]:
    """Points ``offset_m`` inside the region a shell encloses, one next to each triangle's centroid.

    Triangles without area give no point.
    """
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    keep = lengths > 0.0
    # The enclosed region is behind the normals of a positive shell, in front of them for
    # a negative one.
    inward = (-1.0 if volume_m3 > 0.0 else 1.0) * normals[keep] / lengths[keep, None]
    points: NDArray[np.float64] = triangles[keep].mean(axis=1) + offset_m * inward
    return points


class _ShellGeometry:
    """The triangles of one shell, and the boxes and edges its tests share.

    Every test of a pair of shells reads these, so each is computed once per shell, when
    first needed, instead of once per pair.
    """

    def __init__(
        self,
        vertices_m: NDArray[np.float64],
        faces: NDArray[np.int64],
        triangles_m: NDArray[np.float64],
        volume_m3: float,
    ) -> None:
        self.vertices = vertices_m
        self.faces = faces
        self.triangles = triangles_m
        self.orientation = 1 if volume_m3 > 0.0 else -1

    @cached_property
    def bounds(self) -> NDArray[np.float64]:
        """Bounding box of the shell, shape ``(2, 3)``: minimum corner, maximum corner."""
        corners = self.triangles.reshape(-1, 3)
        bounds: NDArray[np.float64] = np.stack([corners.min(axis=0), corners.max(axis=0)])
        return bounds

    @cached_property
    def triangle_boxes(self) -> NDArray[np.float64]:
        """Bounding box of every triangle, shape ``(m, 2, 3)``."""
        boxes: NDArray[np.float64] = np.stack(
            [self.triangles.min(axis=1), self.triangles.max(axis=1)], axis=1
        )
        return boxes

    @cached_property
    def segments(self) -> NDArray[np.float64]:
        """Ends of every edge, each edge once, shape ``(e, 2, 3)``."""
        # Within a closed shell every edge is shared by two triangles: keep each edge once.
        n = len(self.vertices)
        keys = np.unique(_edge_keys(self.faces, n))
        segments: NDArray[np.float64] = self.vertices[np.stack([keys // n, keys % n], axis=1)]
        return segments

    @cached_property
    def segment_boxes(self) -> NDArray[np.float64]:
        """Bounding box of every edge of :attr:`segments`, shape ``(e, 2, 3)``."""
        segments = self.segments
        boxes: NDArray[np.float64] = np.stack([segments.min(axis=1), segments.max(axis=1)], axis=1)
        return boxes

    @cached_property
    def corner_faces(self) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
        """Vertex index and triangle of every triangle corner, sorted by vertex index."""
        corners = self.faces.ravel()
        order = np.argsort(corners, kind="stable")
        return corners[order], order // 3

    @cached_property
    def columns(self) -> _Columns | None:
        """Broad phase in the xy plane for many point-in-shell tests of the same shell.

        ``None`` when the triangles take more than ``_MAX_CELL_ENTRIES`` cell entries even
        with cells four times as large: the test then makes a broad phase of its own at
        every call.
        """
        boxes = self.triangle_boxes.copy()
        boxes[:, :, 2] = 0.0
        lo, hi = boxes[:, 0].min(axis=0), boxes[:, 1].max(axis=0)
        cell = _cell_size(boxes[:0], boxes, lo, hi, 0.0)
        for size in (1.0, 2.0, 4.0):
            dims = np.floor((hi - lo) / (size * cell)).astype(np.int64) + 1
            cells = _cell_ranges(boxes, lo, size * cell, dims, 0.0)
            if int(cells[2].sum()) <= _MAX_CELL_ENTRIES:
                return _Columns(boxes, lo, size * cell, dims, _sorted_entries(cells, dims, True))
        return None


@dataclass(frozen=True)
class _Columns:
    """The xy boxes of the triangles of a shell, sorted into the cells of a uniform grid."""

    boxes: NDArray[np.float64]
    lo: NDArray[np.float64]
    cell: NDArray[np.float64]
    dims: NDArray[np.int64]
    sorted_entries: _SortedEntries

    def pairs(
        self, point_boxes: NDArray[np.float64]
    ) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]] | None:
        """The pairs of :func:`_box_pairs` for these points and the boxes, without tolerance.

        ``None`` when the cells of the points hold so many triangles that a broad phase made
        for these points is usually faster, as in a finely divided patch of a coarse shell.
        """
        cells = _cell_ranges(point_boxes, self.lo, self.cell, self.dims, 0.0)
        keys = self.sorted_entries[0]
        wanted, _ = _cell_entries(*cells, self.dims)
        candidates = np.searchsorted(keys, wanted, "right") - np.searchsorted(keys, wanted)
        if candidates.sum() > len(self.boxes) + _KEPT_CANDIDATES_PER_POINT * len(point_boxes):
            return None
        return _grid_pairs(point_boxes, self.boxes, cells, self.sorted_entries, self.dims, 0.0)


def _pairs_with_few_boxes(
    px: NDArray[np.float64], py: NDArray[np.float64], boxes: NDArray[np.float64]
) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]]:
    """The pairs of :func:`_box_pairs` for +z rays and the xy boxes of a few triangles, without
    tolerance: every ray is compared with every box, in chunks."""
    step = max(_PAIR_CHUNK // len(boxes), 1)
    low, high = boxes[:, 0, :, None], boxes[:, 1, :, None]
    for start in range(0, len(px), step):
        x, y = px[start : start + step], py[start : start + step]
        meet = (low[:, 0] <= x) & (x <= high[:, 0]) & (low[:, 1] <= y) & (y <= high[:, 1])
        triangle_index, point_index = np.nonzero(meet)
        if len(point_index):
            yield point_index + start, triangle_index


def _near_box(
    boxes: NDArray[np.float64],
    bounds: NDArray[np.float64],
    tolerance_m: float,
    axes: int = 3,
) -> NDArray[np.int64]:
    """Indices of the boxes that meet a box ``bounds`` within ``tolerance_m``.

    Only the first ``axes`` axes are compared. The comparisons are those of the broad
    phase, so every box that meets there a box inside ``bounds`` is kept, rounding
    included. One axis at a time: the later axes compare only the boxes left.
    """
    lo, hi = bounds[0], bounds[1] + tolerance_m
    found: NDArray[np.int64] = np.flatnonzero(
        (boxes[:, 0, 0] <= hi[0]) & (lo[0] <= boxes[:, 1, 0] + tolerance_m)
    )
    for axis in range(1, axes):
        near = boxes[found]
        found = found[(near[:, 0, axis] <= hi[axis]) & (lo[axis] <= near[:, 1, axis] + tolerance_m)]
    return found


def _enclosures(
    points: NDArray[np.float64],
    shell: _ShellGeometry,
    diagonal_m: float,
    *,
    keep_columns: bool = False,
) -> NDArray[np.int64]:
    """How often a closed shell encloses each point (signed crossings of +z rays).

    One inside a shell and zero outside it. A shell whose surfaces cross each other can give two
    or more, and a negative number where it is turned inside out: there it has no material, as in
    the voxel grid. A shell of negative volume counts as if its triangles were reversed.

    The rays are shifted slightly in x and y so that they miss edges and vertices. With
    ``keep_columns`` the shell keeps its broad phase for the next call, which pays off when
    it is asked about often; the result is the same.
    """
    # A point that is not finite would fail the bounding-box test below and come out as
    # outside without notice.
    _require_finite(points, "points")
    result = np.zeros(len(points), dtype=np.int64)
    triangles = shell.triangles
    if len(points) == 0 or len(triangles) == 0:
        return result
    # A point outside the bounding box of a closed shell is outside it.
    lo, hi = shell.bounds
    near = np.flatnonzero((points[:, 0] >= lo[0]) & (points[:, 0] <= hi[0]))
    for axis in (1, 2):
        coordinate = points[near, axis]
        near = near[(coordinate >= lo[axis]) & (coordinate <= hi[axis])]
    if len(near) < len(points):
        result[near] = _enclosures(points[near], shell, diagonal_m, keep_columns=keep_columns)
        return result
    px = points[:, 0] + _RAY_SHIFT_FRACTION[0] * diagonal_m
    py = points[:, 1] + _RAY_SHIFT_FRACTION[1] * diagonal_m
    # Broad phase in the xy plane: a ray meets a triangle only where their xy boxes meet.
    crossings = np.zeros(len(points), dtype=np.int64)
    pairs: Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]] | None
    if len(triangles) <= _FEW_TRIANGLES:
        _require_finite(px, "box coordinates")
        _require_finite(py, "box coordinates")
        pairs = _pairs_with_few_boxes(px, py, shell.triangle_boxes)
    else:
        point_boxes = np.zeros((len(points), 2, 3))
        point_boxes[:, :, 0] = px[:, None]
        point_boxes[:, :, 1] = py[:, None]
        # The broad phase rejects rays that are not finite even when no triangle is near them.
        _require_finite(point_boxes, "box coordinates")
        columns = shell.columns if keep_columns else None
        pairs = None if columns is None else columns.pairs(point_boxes)
    if pairs is None:
        # Only the triangles whose xy boxes meet the xy box of all the rays can be hit: the
        # broad phase gets those alone, not the whole shell. The comparisons are those of the
        # broad phase, so no pair it would find is lost.
        rays = np.array([[px.min(), py.min(), 0.0], [px.max(), py.max(), 0.0]])
        column = _near_box(shell.triangle_boxes, rays, 0.0, axes=2)
        if len(column) == 0:
            return result
        triangle_boxes = np.zeros((len(column), 2, 3))
        triangle_boxes[:, :, :2] = shell.triangle_boxes[column, :, :2]
        pairs = ((i, column[j]) for i, j in _box_pairs(point_boxes, triangle_boxes, 0.0))
    # Without a tolerance a point lies in one cell of the broad phase: no pair comes twice.
    for point_index, triangle_index in pairs:
        qx, qy = px[point_index], py[point_index]
        x, y, z = (triangles[triangle_index, :, k] for k in range(3))
        # Edge functions: twice the signed areas of the sub-triangles opposite each vertex.
        wa = (x[:, 2] - x[:, 1]) * (qy - y[:, 1]) - (y[:, 2] - y[:, 1]) * (qx - x[:, 1])
        wb = (x[:, 0] - x[:, 2]) * (qy - y[:, 2]) - (y[:, 0] - y[:, 2]) * (qx - x[:, 2])
        wc = (x[:, 1] - x[:, 0]) * (qy - y[:, 0]) - (y[:, 1] - y[:, 0]) * (qx - x[:, 0])
        hit = ((wa > 0) & (wb > 0) & (wc > 0)) | ((wa < 0) & (wb < 0) & (wc < 0))
        wa, wb, wc, z, hit_points = wa[hit], wb[hit], wc[hit], z[hit], point_index[hit]
        z_hit = (wa * z[:, 0] + wb * z[:, 1] + wc * z[:, 2]) / (wa + wb + wc)
        above = z_hit > points[hit_points, 2]
        # The ray leaves the shell through a triangle seen counterclockwise from above and
        # enters it through one seen clockwise.
        leaves = wa > 0
        crossings += np.bincount(hit_points[above & leaves], minlength=len(points))
        crossings -= np.bincount(hit_points[above & ~leaves], minlength=len(points))
    return shell.orientation * crossings


def _pierce_tolerance_m(mesh: SurfaceMesh) -> float:
    """Depth up to which two surfaces that cross count as touching; at most the contact tolerance.

    The mesh does not say how precise its source was, so this holds for a STEP file, too. A real
    overlap this shallow is then not reported, and the volume enclosed by the surface counts it
    twice: near the origin about 1e-7 of the volume for thick bodies, and 1e-5 for two plates 3 mm
    thick and 200 mm long. Far from the origin the depth grows, to 0.01 mm at 42 m. The voxel grid
    warns about the distance from the origin once the depth exceeds 1/1600 of a voxel.
    """
    largest_m = float(np.abs(mesh.bounds_m).max())
    rounding_m = _PIERCE_FLOAT32_STEPS * float(np.finfo(np.float32).eps) * largest_m
    return max(
        _PIERCE_TOLERANCE_FRACTION * mesh.diagonal_m, min(rounding_m, mesh.contact_tolerance_m)
    )


def _surfaces_cross(
    edge_shell: _ShellGeometry, target: _ShellGeometry, tolerance_m: float, offset_m: float
) -> bool:
    """Whether an edge of the first shell passes through a triangle of the second."""
    # The broad phase rejects a tolerance that is not finite even when nothing is near.
    _require_finite(np.array([tolerance_m]), "the tolerance")
    # Only the edges near the target's box can pass through its triangles, and only the
    # triangles near the edge shell's box can be passed through: the broad phase gets
    # those alone, not the whole of a large shell.
    near_segments = _near_box(edge_shell.segment_boxes, target.bounds, tolerance_m)
    near_targets = _near_box(target.triangle_boxes, edge_shell.bounds, tolerance_m)
    if len(near_segments) == 0 or len(near_targets) == 0:
        return False
    pairs = _box_pairs(
        edge_shell.segment_boxes[near_segments], target.triangle_boxes[near_targets], tolerance_m
    )
    for segment_index, target_index in pairs:
        segments = edge_shell.segments[near_segments[segment_index]]
        if _pierces(segments, target, near_targets[target_index], tolerance_m, offset_m):
            return True
    return False


def _box_pairs(
    boxes_a: NDArray[np.float64], boxes_b: NDArray[np.float64], tolerance_m: float
) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]]:
    """Pairs of overlapping axis-aligned boxes, in chunks (broad phase on a uniform grid).

    Args:
        boxes_a: Boxes, shape ``(n, 2, 3)``: minimum corner, maximum corner.
        boxes_b: Boxes, shape ``(m, 2, 3)``.
        tolerance_m: Boxes closer than this count as overlapping.

    Yields:
        Index arrays into ``boxes_a`` and ``boxes_b`` of the same length. Every pair comes once.

    Raises:
        ValueError: A box coordinate or the tolerance is not finite. A single NaN would
            make the grid bounds NaN, and no pair would be found for any box.
    """
    _require_finite(boxes_a, "box coordinates")
    _require_finite(boxes_b, "box coordinates")
    _require_finite(np.array([tolerance_m]), "the tolerance")
    lo = np.maximum(boxes_a[:, 0].min(axis=0), boxes_b[:, 0].min(axis=0)) - tolerance_m
    hi = np.minimum(boxes_a[:, 1].max(axis=0), boxes_b[:, 1].max(axis=0)) + tolerance_m
    if np.any(lo > hi):
        return
    keep_a = _boxes_meeting(boxes_a, lo, hi, tolerance_m)
    keep_b = _boxes_meeting(boxes_b, lo, hi, tolerance_m)
    if len(keep_a) == 0 or len(keep_b) == 0:
        return
    a, b = boxes_a[keep_a], boxes_b[keep_b]
    # Point boxes without a tolerance lie in one cell each.
    single_cells = tolerance_m == 0.0 and bool(np.all(a[:, 0] == a[:, 1]))
    half = _MAX_CELL_ENTRIES // 2
    dims, cells_a, cells_b = _broad_grid(a, b, lo, hi, tolerance_m)
    entries = int(cells_a[2].sum() + cells_b[2].sum())
    if entries <= _MAX_CELL_ENTRIES:
        sorted_b = _sorted_entries(cells_b, dims, single_cells)
        for pa, pb in _grid_pairs(a, b, cells_a, sorted_b, dims, tolerance_m):
            yield keep_a[pa], keep_b[pb]
        return
    for start_b, stop_b in _blocks(cells_b[2], half):
        block_b = _cell_block(cells_b, start_b, stop_b)
        # The entries of the b block, sorted once for all the a blocks.
        sorted_b = _sorted_entries(block_b, dims, single_cells)
        budget_a = _MAX_CELL_ENTRIES - len(sorted_b[0])
        for start_a, stop_a in _blocks(cells_a[2], budget_a):
            block_a = _cell_block(cells_a, start_a, stop_a)
            for pa, pb in _grid_pairs(
                a[start_a:stop_a],
                b[start_b:stop_b],
                block_a,
                sorted_b,
                dims,
                tolerance_m,
            ):
                yield keep_a[start_a + pa], keep_b[start_b + pb]


def _broad_grid(
    a: NDArray[np.float64],
    b: NDArray[np.float64],
    lo: NDArray[np.float64],
    hi: NDArray[np.float64],
    tolerance_m: float,
) -> tuple[NDArray[np.int64], _Cells, _Cells]:
    """The grid of :func:`_box_pairs`: the cells per axis and the cell ranges of the boxes."""
    cell = _cell_size(a, b, lo, hi, tolerance_m)
    # Doubling the cell size cuts the entries of the boxes larger than a cell, but puts more
    # boxes in every cell: double only while that at least halves the entries. Past that,
    # and always once the boxes alone exceed the cap (each box takes at least one entry),
    # pair blocks of boxes instead: a block of b with at most half the cap of entries, and
    # a block of a with the rest. Each pair comes from the one pair of blocks that holds
    # its two boxes, so the pairs found do not depend on the blocks.
    half = _MAX_CELL_ENTRIES // 2
    dims, cells_a, cells_b = _grid(a, b, lo, hi, cell, tolerance_m)
    entries = int(cells_a[2].sum() + cells_b[2].sum())
    while entries > _MAX_CELL_ENTRIES:
        wider = _grid(a, b, lo, hi, 2.0 * cell, tolerance_m)
        wider_entries = int(wider[1][2].sum() + wider[2][2].sum())
        # Every single box must fit in a block.
        blocks_fit = max(int(cells_a[2].max()), int(cells_b[2].max())) <= half
        if blocks_fit and 2 * wider_entries > entries:
            break
        cell *= 2.0
        dims, cells_a, cells_b = wider
        entries = wider_entries
    return dims, cells_a, cells_b


def _box_pair_cost(
    boxes_a: NDArray[np.float64], boxes_b: NDArray[np.float64], tolerance_m: float
) -> float:
    """The time :func:`_box_pairs` takes, about, in comparisons of two boxes.

    The pairs are counted among a sample of the boxes with at most ``_COST_ENTRIES`` cell entries,
    so the estimate takes a small part of the search: about 0.1 s for 200 000 boxes. Where a few
    boxes fill most of the grid it can be wrong by a factor of 3. A pair counts in every cell that
    both boxes lie in, though it is compared in one: for long boxes the search takes less time.
    """
    lo = np.maximum(boxes_a[:, 0].min(axis=0), boxes_b[:, 0].min(axis=0)) - tolerance_m
    hi = np.minimum(boxes_a[:, 1].max(axis=0), boxes_b[:, 1].max(axis=0)) + tolerance_m
    if np.any(lo > hi):
        return 0.0
    dims, *cells = _broad_grid(boxes_a, boxes_b, lo, hi, tolerance_m)
    entries = float(sum(c[2].sum() for c in cells))
    share = min(1.0, _COST_ENTRIES / entries)
    # In the order of the triangles every second or fourth one can be of one kind: draw them.
    rng = np.random.default_rng(0)
    keys = []
    for first, extent, counts in cells:
        drawn = rng.random(len(counts)) < share
        keys.append(np.sort(_cell_entries(first[drawn], extent[drawn], counts[drawn], dims)[0]))
    left = np.searchsorted(keys[1], keys[0], side="left")
    tests = float((np.searchsorted(keys[1], keys[0], side="right") - left).sum())
    return tests / share**2 + _TESTS_PER_ENTRY * entries


def _cell_size(
    a: NDArray[np.float64],
    b: NDArray[np.float64],
    lo: NDArray[np.float64],
    hi: NDArray[np.float64],
    tolerance_m: float,
) -> NDArray[np.float64]:
    """Starting cell size of the broad-phase grid along each axis.

    Along each axis the cell is the median length of the boxes along that axis: an
    algorithmic choice, the same median as for one cell size for all axes, taken per axis.
    One cell size set by the largest side of each box puts boxes that are long along one
    axis in cells as large across it: boxes 0.2 m tall over a dense sheet of points put
    the whole sheet in a few cells, and the broad phase tested most pairs (issue #1652).
    Per axis, a box no longer than the cell takes at most two cells along it (a few more
    with a tolerance), so the boxes that are long along an axis take few entries along it
    whenever they are at least half of the boxes with a length along it. Where they are
    fewer (thin sticks in three directions), each takes many cells along its long axis;
    the entry cap and the doubling of the cell size in :func:`_box_pairs` bound those.
    Boxes without a length along an axis (the test points of a point-in-shell test, a flat
    sheet) do not set the cell along it, nor do those whose length is only rounding (a flat
    end cap of a turned body, issue #2592: its cells were so thin that every tall box took a
    thousand of them). A cell is never smaller than the tolerance or than
    1/1024 of the largest side of the region where the two sets of boxes meet, which bounds
    the cells per axis. The pairs found do not depend on the cell size.
    """
    lengths = np.concatenate([a[:, 1] - a[:, 0], b[:, 1] - b[:, 0]])
    cell = np.empty(3)
    floor = max(float((hi - lo).max()) / 1024.0, tolerance_m)
    # Never above the smallest cell: far from the origin real triangles are as short as rounding.
    flat = min(
        _FLAT_BOX * max(float(np.abs(boxes).max(initial=0.0)) for boxes in (a, b)),
        floor,
    )
    for axis in range(3):
        along = lengths[:, axis]
        along = along[along > flat]
        typical = float(np.median(along)) if len(along) else 0.0
        cell[axis] = max(typical, floor)
    # All boxes are the same single point: any cell size puts them in one cell.
    cell[cell <= 0.0] = 1.0
    return cell


def _require_finite(values: NDArray[np.float64], what: str) -> None:
    """Raise :class:`ValueError` when any of ``values`` is NaN or infinite."""
    if not np.all(np.isfinite(values)):
        raise ValueError(f"{what} must be finite")


def _grid(
    a: NDArray[np.float64],
    b: NDArray[np.float64],
    lo: NDArray[np.float64],
    hi: NDArray[np.float64],
    cell: NDArray[np.float64],
    tolerance_m: float,
) -> tuple[NDArray[np.int64], _Cells, _Cells]:
    """Cells per axis of a uniform grid, and the cell ranges of the boxes on it."""
    dims = np.floor((hi - lo) / cell).astype(np.int64) + 1
    return (
        dims,
        _cell_ranges(a, lo, cell, dims, tolerance_m),
        _cell_ranges(b, lo, cell, dims, tolerance_m),
    )


def _cell_block(cells: _Cells, start: int, stop: int) -> _Cells:
    first, extent, counts = cells
    return first[start:stop], extent[start:stop], counts[start:stop]


def _blocks(counts: NDArray[np.int64], budget: int) -> Iterator[tuple[int, int]]:
    """Consecutive ranges of boxes whose cell entries add up to at most ``budget`` each.

    A box with more entries than ``budget`` gets a range of its own.
    """
    cumulative = np.cumsum(counts)
    start = 0
    while start < len(counts):
        offset = int(cumulative[start - 1]) if start > 0 else 0
        stop = max(int(np.searchsorted(cumulative, offset + budget, side="right")), start + 1)
        yield start, stop
        start = stop


def _sorted_entries(cells: _Cells, dims: NDArray[np.int64], single_cells: bool) -> _SortedEntries:
    """Cell key and owning box of every (box, cell) incidence, sorted by cell key.

    Then ``8 * key + continued``, by which they are sorted as well (:func:`_continued`); ``None``
    with ``single_cells``, when the boxes these are paired with lie in one cell each.
    """
    keys, owner = _cell_entries(*cells, dims)
    if single_cells:
        order = np.argsort(keys, kind="stable")
        return keys[order], owner[order], None
    fine = 8 * keys + _continued(cells)
    order = np.argsort(fine, kind="stable")
    return keys[order], owner[order], fine[order]


def _continued(cells: _Cells) -> NDArray[np.int8]:
    """For every entry of :func:`_cell_entries`, along which axes its cell is not the first one of
    its box: the sum of 1 for x, 2 for y and 4 for z."""
    _, extent, counts = cells
    # The cells of a box come row by row along x, and layer by layer of such rows.
    local = np.arange(int(counts.sum()), dtype=np.int64)
    local -= np.repeat(np.cumsum(counts) - counts, counts)
    layer = extent[:, 0] * extent[:, 1]
    continued = (local >= np.repeat(layer, counts)).astype(np.int8) << 2
    local %= np.repeat(layer, counts)
    row = np.repeat(extent[:, 0], counts)
    continued |= (local >= row).astype(np.int8) << 1
    local %= row
    continued |= local > 0
    return continued


def _shared_cells(
    keys_a: NDArray[np.int64], cells_a: _Cells, sorted_b: _SortedEntries
) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.int64]]:
    """Entries of ``a``, and for each the first of the entries of ``b`` to pair it with and how
    many follow each other in the order of ``sorted_b``.

    Two boxes can share many cells. They are paired in the first one only, which along every axis is
    the first cell of one of the two: no axis may be in both of their :func:`_continued`.
    """
    keys_b, _, fine_b = sorted_b
    if fine_b is None:
        left = np.searchsorted(keys_b, keys_a, side="left")
        return np.arange(len(keys_a)), left, np.searchsorted(keys_b, keys_a, side="right") - left
    # Often few of the cells hold a box of ``b``: look at the others no further.
    place = np.minimum(np.searchsorted(keys_b, keys_a, side="left"), len(keys_b) - 1)
    shared = np.flatnonzero(keys_b[place] == keys_a)
    continued = _continued(cells_a)[shared]
    entries, lefts, counts = [shared[:0]], [shared[:0]], [shared[:0]]
    for mask in range(8):
        entry = shared[continued == mask]
        if not len(entry):
            continue
        fine = 8 * keys_a[entry]
        allowed = [m for m in range(8) if not m & mask]
        # Values that follow each other are one range.
        starts = [m for m in allowed if m - 1 not in allowed]
        stops = [m + 1 for m in allowed if m + 1 not in allowed]
        for low, high in zip(starts, stops, strict=True):
            left = np.searchsorted(fine_b, fine + low, side="left")
            count = np.searchsorted(fine_b, fine + high, side="left") - left
            some = count > 0
            entries.append(entry[some])
            lefts.append(left[some])
            counts.append(count[some])
    return np.concatenate(entries), np.concatenate(lefts), np.concatenate(counts)


def _grid_pairs(
    a: NDArray[np.float64],
    b: NDArray[np.float64],
    cells_a: _Cells,
    sorted_b: _SortedEntries,
    dims: NDArray[np.int64],
    tolerance_m: float,
) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]]:
    """Pairs of overlapping boxes of ``a`` and ``b`` that share a cell, each once, in chunks.

    ``sorted_b`` holds the entries of ``b`` from :func:`_sorted_entries`.
    """
    owner_b = sorted_b[1]
    keys_a, owner_a = _cell_entries(*cells_a, dims)
    entry, left, counts = _shared_cells(keys_a, cells_a, sorted_b)
    owner_a = owner_a[entry]
    cumulative = np.cumsum(counts)
    start = 0
    while start < len(entry):
        offset = int(cumulative[start - 1]) if start > 0 else 0
        stop = max(
            int(np.searchsorted(cumulative, offset + _BOX_PAIR_CHUNK, side="right")), start + 1
        )
        reps = counts[start:stop]
        first = np.repeat(left[start:stop], reps)
        local = np.arange(int(reps.sum())) - np.repeat(np.cumsum(reps) - reps, reps)
        pa = np.repeat(owner_a[start:stop], reps)
        pb = owner_b[first + local]
        # One axis at a time: the later axes compare only the pairs left.
        for axis in range(3):
            meet = np.flatnonzero(
                (a[:, 0, axis][pa] <= b[:, 1, axis][pb] + tolerance_m)
                & (b[:, 0, axis][pb] <= a[:, 1, axis][pa] + tolerance_m)
            )
            pa, pb = pa[meet], pb[meet]
        if len(pa):
            yield pa, pb
        start = stop


def _boxes_meeting(
    boxes: NDArray[np.float64], lo: NDArray[np.float64], hi: NDArray[np.float64], tol: float
) -> NDArray[np.int64]:
    meet = np.all((boxes[:, 0] <= hi + tol) & (boxes[:, 1] >= lo - tol), axis=1)
    found: NDArray[np.int64] = np.flatnonzero(meet)
    return found


def _cell_ranges(
    boxes: NDArray[np.float64],
    lo: NDArray[np.float64],
    cell: NDArray[np.float64],
    dims: NDArray[np.int64],
    tolerance_m: float,
) -> _Cells:
    """First cell, cells per axis and cell count of every box."""
    first = np.clip(np.floor((boxes[:, 0] - tolerance_m - lo) / cell), 0, dims - 1)
    last = np.clip(np.floor((boxes[:, 1] + tolerance_m - lo) / cell), 0, dims - 1)
    first = first.astype(np.int64)
    extent = last.astype(np.int64) - first + 1
    return first, extent, extent.prod(axis=1)


def _cell_entries(
    first: NDArray[np.int64],
    extent: NDArray[np.int64],
    counts: NDArray[np.int64],
    dims: NDArray[np.int64],
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Cell key and owning box of every (box, cell) incidence."""
    owner = np.repeat(np.arange(len(counts), dtype=np.int64), counts)
    local = np.arange(int(counts.sum()), dtype=np.int64) - np.repeat(
        np.cumsum(counts) - counts, counts
    )
    ex, ey = extent[owner, 0], extent[owner, 1]
    ix = first[owner, 0] + local % ex
    rest = local // ex
    iy = first[owner, 1] + rest % ey
    iz = first[owner, 2] + rest // ey
    keys = (ix * dims[1] + iy) * dims[2] + iz
    return keys, owner


def _pierces(
    segments: NDArray[np.float64],
    target: _ShellGeometry,
    face_index: NDArray[np.int64],
    tolerance_m: float,
    offset_m: float,
) -> bool:
    """Whether any segment passes through the target's surface at its paired triangle.

    The ends must lie on opposite sides of the triangle's plane, each farther from it than
    ``tolerance_m`` (faces that only touch do not count), and the line must pass inside all
    three edges of the triangle, farther from each than ``tolerance_m``. A line that passes
    within ``tolerance_m`` of an edge is left to :func:`_passes_through_borders`. There the
    larger ``offset_m`` of the test points takes the place of the tolerance: the rounding of a
    file makes the edges of bodies that only touch cross each other by more than ``tolerance_m``.
    """
    p, q = segments[:, 0], segments[:, 1]
    triangles = target.triangles[face_index]
    a, b, c = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    side = _sides(segments, triangles, tolerance_m, tolerance_m)
    opposite = side != 0
    if not opposite.any():
        return False
    p, q, a, b, c = p[opposite], q[opposite], a[opposite], b[opposite], c[opposite]
    d = q - p
    normal = np.cross(b - a, c - a)
    # The triple product d . ((a - x) x (b - x)) is the same for every point x on the line;
    # at the crossing point it is (d . n) |b - a| times the signed distance of the point
    # from the edge ab, with n the unit normal of the triangle.
    edges = ((a, b), (b, c), (c, a))
    distance = side[opposite, None] * np.stack(
        [np.einsum("ij,ij->i", d, np.cross(u - p, v - p)) for u, v in edges], axis=1
    )
    # Those three products, positive inside the triangle, for a distance of 1 m.
    rate = np.abs(np.einsum("ij,ij->i", normal, d)) / np.linalg.norm(normal, axis=1)
    per_meter = rate[:, None] * np.stack([np.linalg.norm(v - u, axis=1) for u, v in edges], axis=1)
    limit = tolerance_m * per_meter
    if np.any(np.all(distance > limit, axis=1)):
        return True
    border = np.all(distance >= -limit, axis=1)
    if not border.any():
        return False
    # The line meets the border: near one edge, or near the corner that two edges share.
    near = distance[border] <= offset_m * per_meter[border]
    corners = target.faces[face_index[opposite][border]]
    # Of the edges ab, bc and ca, the first and the last near one: their common corner, or
    # both ends of the only one.
    first = np.argmax(near, axis=1)
    last = 2 - np.argmax(near[:, ::-1], axis=1)
    rows = np.arange(len(corners))
    single = first == last
    start = np.where((first == 0) & (last == 2), 0, last)
    ends = np.stack(
        [corners[rows, start], corners[rows, np.where(single, (start + 1) % 3, start)]], axis=1
    )
    # Every triangle at a corner finds the same crossing: test it once, or a corner of many
    # triangles costs the square of their number.
    crossings = np.hstack([segments[opposite][border].reshape(-1, 6), np.sort(ends, axis=1)])
    _, once = np.unique(crossings, axis=0, return_index=True)
    return _passes_through_borders(
        segments[opposite][border][once], target, ends[once], tolerance_m, offset_m
    )


def _passes_through_borders(
    segments: NDArray[np.float64],
    target: _ShellGeometry,
    ends: NDArray[np.int64],
    tolerance_m: float,
    offset_m: float,
) -> bool:
    """Whether any segment goes from one side of the surface to the other at an edge or corner.

    ``ends`` holds the vertex indices of the edge that the line of each segment meets, or
    twice the same index for a corner. The segment passes through the surface when it passes
    through the planes of all the triangles that meet there in the same direction, with its
    ends farther than ``offset_m`` from each: seen along the segment, those triangles then
    cover the surroundings of the edge or corner without a fold. An edge that only grazes the
    surface there, as at touching bodies, runs along one of the planes or passes through two
    of them in opposite directions.
    """
    corners, faces = target.corner_faces
    left = np.searchsorted(corners, ends[:, 0], side="left")
    counts = np.searchsorted(corners, ends[:, 0], side="right") - left
    for start, stop in _blocks(counts, _PAIR_CHUNK):
        reps = counts[start:stop]
        pair = np.repeat(np.arange(stop - start), reps)
        local = np.arange(len(pair)) - np.repeat(np.cumsum(reps) - reps, reps)
        face = faces[np.repeat(left[start:stop], reps) + local]
        # Of the triangles at the first end, an edge has only those at the second end too.
        meet = np.any(target.faces[face] == ends[start:stop][pair, 1, None], axis=1)
        pair, face = pair[meet], face[meet]
        side = _sides(segments[start:stop][pair], target.triangles[face], offset_m, tolerance_m)
        total = np.bincount(pair, minlength=stop - start)
        for direction in (1, -1):
            if np.any(np.bincount(pair[side == direction], minlength=stop - start) == total):
                return True
    return False


def _sides(
    segments: NDArray[np.float64],
    triangles: NDArray[np.float64],
    distance_m: float,
    tolerance_m: float,
) -> NDArray[np.int64]:
    """Direction in which each segment passes through the plane of its paired triangle.

    1 along the normal, -1 against it, and 0 when the ends do not lie on opposite sides,
    each farther from the plane than ``distance_m``, or the triangle has no area.

    It is also 0 when the segment is so nearly parallel to the plane that its distance from it
    changes by no more than twice ``tolerance_m`` over the triangle. The rounding of its corners
    tilts the plane of a small or narrow triangle, and the far ends of a long edge that lies along
    the triangle are then far from the plane, although the surfaces only touch. Over the triangle
    itself, the distance from the plane is off by no more than the rounding of the two surfaces.
    """
    a = triangles[:, 0]
    normal = np.cross(triangles[:, 1] - a, triangles[:, 2] - a)
    length = np.linalg.norm(normal, axis=1)
    limit = distance_m * length
    dp = np.einsum("ij,ij->i", normal, segments[:, 0] - a)
    dq = np.einsum("ij,ij->i", normal, segments[:, 1] - a)
    # The longest line across the triangle in the direction of the segment, seen along the normal,
    # is twice the area divided by the width of the triangle across that direction. So the
    # longest line over the length of the segment, both seen along the normal, is length / across.
    unit = normal / np.where(length > 0.0, length, 1.0)[:, None]
    sideways = np.cross(unit, segments[:, 1] - segments[:, 0])
    widths = np.einsum("ijk,ik->ij", triangles - a[:, None], sideways)
    across = np.ptp(widths, axis=1)
    valid = (length > 0.0) & (np.abs(dq - dp) > 2.0 * tolerance_m * across)
    along = valid & (dp < -limit) & (dq > limit)
    against = valid & (dp > limit) & (dq < -limit)
    sides: NDArray[np.int64] = along.astype(np.int64) - against.astype(np.int64)
    return sides
