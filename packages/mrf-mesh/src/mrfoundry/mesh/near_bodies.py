"""Separate bodies of a mesh that nearly touch, and whether a voxel grid joins them.

A riser drawn as a body of its own, with a small gap to the casting, is easily taken for a part of
it. What the grid makes of the gap depends on where its voxel centers lie (issue #2681):

* **Joined.** No center lies in the gap at some place. A voxel of one body then shares a face with
  a voxel of the other, and everything that is calculated on the grid takes the two for one
  casting: a hot spot analysis finds a neck and a feeding route through the mold (issue #2190).
* **Kept apart.** Mold lies between them on the grid too. Nothing feeds across it.

The voxels do not tell a joined pair from metal. The surface mesh does:
:func:`~mrfoundry.geometry.separate_bodies.separate_bodies` knows which triangles bound the same
piece of metal. Shells that overlap or touch are one body, and a cavity belongs to the body around
it, so neither is found here.

:func:`near_bodies` finds every pair of bodies whose surfaces are closer than
:data:`NEAR_GAP_VOXELS` voxel edges, whatever the shape of the gap, and tells which of them the
grid joins:

* The body of a voxel of the solid is that of the surface point nearest to the point at which the
  voxel was sampled: its center, moved by the tiny shift of
  :func:`~mrfoundry.mesh.voxelization.sample_shift_m`, the same for every voxel. The center itself
  can lie outside the body, or closer to another one.
* Two bodies are joined when two voxels that share a face belong to different ones. Two that are
  joined only by way of others, such as two blocks on one plate, are joined too: the grid makes one
  piece of them, even where it keeps their own gap open.

**Which spacing keeps them apart.** The sampled points of two voxels that share a face are one voxel
edge apart, and the way from one body to the other is at least as long as the gap between them
(:attr:`NearBodies.gap_m`, the smallest distance of their surfaces). So no grid whose voxel edges
are all smaller than the gap (by 1 %, see below) joins them directly, and none whose edges are all
smaller than the narrowest gap joins any. Every pair joined directly is a near one. A coarser grid
may or may not join two bodies, depending on where its voxel centers lie.

**Which spacing gives the right distances.** Where two bodies face each other across less than one
voxel diagonal, the distances can be too large even on a grid that keeps the bodies apart
(:mod:`mrfoundry.mesh.shell_gaps`, "The width"). When all voxel edges are below the narrowest gap
already, the warning advises a voxel diagonal below it instead (:func:`only_diagonal_too_long`,
issue #3253). It gives the voxel spacing for that, a little below the gap divided by ``sqrt(3)``:
the diagonal of the present grid can be just below the gap as measured, but not surely below the
true one.

**What it costs.** The two sampled points lie within one voxel edge of the surfaces of both bodies.
Only voxels in such places are looked at: blocks of voxels that are farther from one of the two
bodies are dropped as a whole, and the others are divided. The cost follows the area over which two
bodies come that close, not the size of the grid. A model of one body costs only the test that it
is one.

**The gap.** The smallest distance between two bodies lies at a corner of one of them or between two
edges. The corners are measured. Along an edge of length ``L`` with the distances ``p`` and ``q`` to
the other body at its ends, the squared distance minus the square of the way is concave, so the
squared distance is at least ``(1 - t) p**2 + t q**2 - t (1 - t) L**2`` at the fraction ``t`` of the
way. An edge that this keeps from coming closer than the nearest point measured, but for 1 %, is
settled; short edges are halved to get there. Only the others are measured against the edges of the
other body. The gap is the smallest distance measured: that of two real points, so it is never too
small, and at most 1 % too large.

**One text for one gap.** Two other warnings can come from the same gap: that of the fill check
about closed gaps (:data:`~mrfoundry.mesh.fill_check.UNRESOLVED_GAP_QUANTITY`) and that of the
distance analysis about bodies less than one voxel diagonal apart. Both are given only for what
this one does not cover, a gap within one body: a slot, or the notch where two shells meet.
:func:`closed_gap_share_within_bodies` separates them for the fill check.

**Bodies farther apart.** A riser can stand farther from its casting than two voxel edges, and the
finer the grid, the sooner it does. The grid never joins such a pair, so it is no near one and
gets no warning here. :func:`nearest_bodies` measures the narrowest gap between some bodies and
some others at any width, for a caller that has a reason to ask (:mod:`mrfoundry.analysis.feeding`).

Not covered. Voxels that touch only at an edge or a corner do not join two bodies, because the hot
spot analysis does not take them for a contact (:mod:`mrfoundry.analysis.hot_spots`, "Bodies"). A
body so thin that it has no voxel is never joined; it is listed as kept apart.

**Gaps that count as contact.** No metal flows across a gap, so bodies kept apart do not feed each
other. But the modulus takes a gap no wider than the error of the facets of an imported model for
contact, whose surface is no cooling surface (:mod:`mrfoundry.mesh.contact_gaps`). The warning says
both where a listed gap is that narrow (:func:`contact_note`). It speaks of the modulus only: in a
simulation such a gap cools where the grid leaves it open (:mod:`mrfoundry.mesh.material_domain`).
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field, replace
from itertools import product
from typing import TYPE_CHECKING, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.units import format_significant, m_to_mm, mm_to_m
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.separate_bodies import gap_between_m
from mrfoundry.mesh.alignment import layout_voxel_grid
from mrfoundry.mesh.fill_check import (
    FINER_NOT_POSSIBLE,
    _Boundary,
    _neighborhood_flags,
    _Samples,
)
from mrfoundry.mesh.surface_distance import _MAX_THREADS
from mrfoundry.mesh.voxelization import sample_shift_m
from mrfoundry.native import TriangleBvh

if TYPE_CHECKING:
    from mrfoundry.geometry.surface_mesh import SurfaceMesh
    from mrfoundry.mesh.alignment import Alignment
    from mrfoundry.mesh.fill_check import BoundaryTest, OrderedTriangles
    from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = [
    "GAP_DIAGONAL_NOT_POSSIBLE",
    "GAP_SPACING_NOT_POSSIBLE",
    "JOINED_BODIES_QUANTITY",
    "MAX_LISTED_PAIRS",
    "NEAR_BODIES_QUANTITY",
    "NEAR_GAP_VOXELS",
    "ListedPair",
    "NearBodies",
    "NearBodiesText",
    "closed_gap_share_within_bodies",
    "contact_note",
    "counts_as_contact",
    "gap_spacing_exceeds_limit",
    "narrowest_gap_mm",
    "near_bodies",
    "near_bodies_warning",
    "nearest_bodies",
    "only_diagonal_too_long",
    "read_near_bodies_message",
]

NEAR_BODIES_QUANTITY: Final = "near_body_pairs"
"""Quantity of the warning that separate bodies nearly touch; its value is the number of pairs."""

JOINED_BODIES_QUANTITY: Final = "joined_body_pairs"
"""Quantity of the warning about joined bodies alone, in analyses stored by earlier versions.
:func:`read_near_bodies_message` reads its message too."""

NEAR_GAP_VOXELS: Final = 2.0
"""Bodies closer than this many of the largest voxel edge nearly touch. A numerical parameter, tied
to the grid and not a property of a casting: the smallest whole number above ``sqrt(3)``. The
diagonal of a voxel is at most ``sqrt(3)`` of its largest edge, and a gap narrower than the diagonal
can be closed by the grid and changes how the distance field is measured
(:mod:`mrfoundry.mesh.shell_gaps`, "The width"). So every gap with such an effect is listed."""

MAX_LISTED_PAIRS: Final = 8
"""Most pairs that the warning lists. A software limit on the length of the message."""

_BLOCK: Final = 32
"""Voxels along each side of the first blocks (a power of two). A software limit: it changes the
time, not the result."""

_BLOCKS_AT_ONCE: Final = 64
"""First blocks that are divided at once: a software limit on memory use."""

_POINTS_AT_ONCE: Final = 100_000
"""Surface points whose neighborhoods are looked at at once: a software limit on memory use."""

_PLACE_DECIMALS: Final = 3
"""Decimals of a place in millimeters: far finer than a voxel, and coarse enough that rounding noise
next to 0 reads 0."""

_GAP_DIGITS: Final = 3
"""Significant digits of a gap in the message. The gap itself can be 1 % too large."""

_BELOW_GAP: Final = 0.985
"""The spacing asked about in :func:`gap_spacing_exceeds_limit`, as a fraction of the gap. A
numerical tolerance: the measured gap can be 1 % wider than the true one, and its three significant
digits in the message can add 0.5 %, so a spacing this far below the number is below the true gap as
well."""

GAP_SPACING_NOT_POSSIBLE: Final = (
    "if the gaps are meant, no voxel spacing within the cell limit is sure to keep the bodies apart"
)
"""Takes the place of the advice to give voxel edges smaller than the narrowest gap when such a grid
has more cells than the limit (issue #3155)."""

GAP_DIAGONAL_NOT_POSSIBLE: Final = (
    "if the gaps are meant, no voxel spacing within the cell limit is sure to have a voxel "
    "diagonal smaller than the narrowest one, so this error of the distances can remain"
)
"""The same for the advice to give a voxel diagonal smaller than the narrowest gap (issue #3253)."""

_DIAGONAL_DIGITS: Final = 4
"""Significant digits of the voxel diagonal in the message."""

_JOINED: Final = "joined by the grid"
_THROUGH_ANOTHER: Final = f"{_JOINED} through another body"
_KEPT_APART: Final = "kept apart"

_LISTED_PAIR: Final = re.compile(
    r"([0-9.]+) mm apart at \((-?[0-9.]+), (-?[0-9.]+), (-?[0-9.]+)\) mm, "
    rf"({_THROUGH_ANOTHER}|{_JOINED}|{_KEPT_APART})"
)
"""A pair as :func:`near_bodies_warning` writes it."""

_OLD_LISTED_PAIR: Final = re.compile(
    r"([0-9.]+) mm apart, joined at \((-?[0-9.]+), (-?[0-9.]+), (-?[0-9.]+)\) mm"
)
_OLD_COUNT: Final = re.compile(r"joins separate bodies of the casting model \(([0-9]+) pairs?\)")
"""The pairs and their number in a warning about :data:`JOINED_BODIES_QUANTITY`."""

_COUNTS: Final = re.compile(rf"\(([0-9]+) {_JOINED}, ([0-9]+) {_KEPT_APART}\)")
_CONTACT_WIDTH: Final = re.compile(
    r"where a gap is at most ([0-9.]+) mm wide, the error of the facets of this model"
)
_DIAGONAL: Final = re.compile(r"one voxel diagonal \(([0-9.]+) mm\)")

_ROUNDING: Final = 1e-6
"""Relative allowance on a distance for the rounding of coordinates. A numerical tolerance: it only
decides how many voxels are looked at."""

_GAP_TOLERANCE: Final = 0.01
"""How much smaller than the given gap the true one may be, as a fraction. A numerical tolerance."""

_EDGE_HALVINGS: Final = 4
"""How often an edge is halved at most to settle it without measuring it against the other body. A
software limit: it changes the time, not the bound on the error."""

_MANY_TRIANGLES: Final = 1000
"""From so many triangles near the other body on, :data:`_FAN_HALVINGS` can hold. Fewer are quick to
measure, which gives the exact gap for long edges. A software limit, as above."""

_FAN_HALVINGS: Final = 8
"""The limit of the halvings for the long edges of a fan, such as a finely divided round cap. The
boxes of its triangles overlap, so measuring them takes nearly the product of their numbers."""

_FAN_EDGES: Final = 10_000
"""Up to so many edges are halved :data:`_FAN_HALVINGS` times. A performance limit, chosen and not
derived; the gap keeps its bound on both sides of it. It bounds the memory, as each edge gives up to
256 pieces, and it lies between two measured cases. Two round caps of 1000 sections (a few thousand
long edges): 0.6 s with the further halvings, 5.9 s without. Two flat faces of 51,200 triangles each
with edges of 20 gaps (77,000 edges a face): 8.6 s, 1.5 GB with them, 2.7 s, 0.2 GB without."""


@dataclass(frozen=True)
class NearBodies:
    """Two separate bodies that nearly touch.

    Attributes:
        bodies: Their labels in :func:`~mrfoundry.geometry.separate_bodies.separate_bodies`, the
            lower one first.
        voxel_faces: Number of voxel faces between a voxel of one and a voxel of the other; 0 when
            the grid does not join the two directly.
        place_m: Where they nearly touch. With such faces the center of one of them, else the center
            of a voxel in the narrowest part of the gap, one outside the solid if there is one; of
            all these the one nearest to their middle.
        gap_m: Smallest distance between the surfaces of the two bodies, anywhere. Never smaller
            than it, and at most 1 % larger.
        joined_through_others: Whether the grid joins the two only by way of other bodies.
    """

    bodies: tuple[int, int]
    voxel_faces: int
    place_m: tuple[float, float, float]
    gap_m: float
    joined_through_others: bool = False

    @property
    def joined(self) -> bool:
        """Whether the grid makes one body of the two, directly or by way of others."""
        return self.voxel_faces > 0 or self.joined_through_others


@dataclass
class _Bodies:
    """The triangles of each body, with the box around them and a search tree made when needed."""

    mesh: SurfaceMesh
    members: list[NDArray[np.int64]]
    low_m: NDArray[np.float64]
    high_m: NDArray[np.float64]
    trees: dict[int, TriangleBvh] = field(default_factory=dict)

    @classmethod
    def of(cls, mesh: SurfaceMesh, body_of_face: NDArray[np.int64]) -> _Bodies:
        count = int(body_of_face.max(initial=0)) + 1
        order = np.argsort(body_of_face, kind="stable")
        starts = np.searchsorted(body_of_face[order], np.arange(count + 1))
        members = [order[starts[body] : starts[body + 1]] for body in range(count)]
        low_m = np.array([mesh.triangles_m[rows].min(axis=(0, 1)) for rows in members])
        high_m = np.array([mesh.triangles_m[rows].max(axis=(0, 1)) for rows in members])
        return cls(mesh, members, low_m, high_m)

    def tree(self, body: int) -> TriangleBvh:
        if body not in self.trees:
            faces = self.mesh.faces[self.members[body]]
            self.trees[body] = TriangleBvh(self.mesh.vertices_m, faces)
        return self.trees[body]

    def box_m(
        self, a: int, b: int, near_m: float
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """The part of space in which two bodies can come closer than ``near_m``."""
        low_m = np.maximum(self.low_m[a], self.low_m[b]) - near_m
        return low_m, np.minimum(self.high_m[a], self.high_m[b]) + near_m


def near_bodies(
    surface_mesh: SurfaceMesh,
    grid: VoxelGrid,
    body_of_face: NDArray[np.int64],
    *,
    parallel: int = 1,
) -> tuple[NearBodies, ...]:
    """The pairs of separate bodies that nearly touch (module docstring), by their labels.

    Args:
        surface_mesh: The watertight surface mesh the grid was generated from.
        grid: The voxel grid.
        body_of_face: The body of every triangle, from
            :func:`~mrfoundry.geometry.separate_bodies.separate_bodies`.
        parallel: Number of threads of the distance queries. It does not change the result.
    """
    label = body_of_face
    count = int(label.max(initial=0)) + 1
    if count < 2:
        return ()
    threads = min(parallel, _MAX_THREADS)
    bodies = _Bodies.of(surface_mesh, label)
    members, low, high = bodies.members, bodies.low_m, bodies.high_m
    near_m = NEAR_GAP_VOXELS * grid.max_spacing_m
    reach_m = grid.max_spacing_m * (1.0 + _ROUNDING)
    shift_m = sample_shift_m(surface_mesh.triangles_m, np.asarray(grid.spacing_m))
    first_point_m = _first_center_m(grid) + shift_m
    whole: TriangleBvh | None = None
    found = []
    contacts_m: dict[tuple[int, int], NDArray[np.float64]] = {}
    for a in range(count):
        meets = np.all((low[a] <= high + near_m) & (low <= high[a] + near_m), axis=1)
        for b in (a + 1 + np.flatnonzero(meets[a + 1 :])).tolist():
            pair = (a, b)
            two = bodies.tree(a), bodies.tree(b)
            box = bodies.box_m(a, b, near_m)
            gap_m = _gap_m(surface_mesh, members[a], members[b], *two, box, threads, near_m)
            if not gap_m < near_m:
                continue
            cells = _cells_near_both(grid, first_point_m, box, *two, reach_m, threads)
            cells = np.sort(cells[grid.mask.reshape(-1)[cells]])
            places_m = np.empty((0, 3))
            if len(cells) >= 2:
                if whole is None:
                    whole = TriangleBvh(surface_mesh.vertices_m, surface_mesh.faces)
                points_m = _centers_m(grid, cells) + shift_m
                body = label[whole.nearest(points_m, threads=threads)[1]]
                places_m = _shared_faces_m(grid, cells, body, pair)
            voxel_faces = len(places_m)
            if voxel_faces:
                contacts_m[pair] = places_m
            else:
                places_m = _places_in_gap_m(grid, box, *two, gap_m, threads)
            x, y, z = _most_central(places_m).tolist()
            found.append(NearBodies(pair, voxel_faces, (x, y, z), gap_m))
    through_others = _joined_through_others(grid, found, contacts_m)
    return tuple(
        replace(near, joined_through_others=near.bodies in through_others) for near in found
    )


def nearest_bodies(
    surface_mesh: SurfaceMesh,
    grid: VoxelGrid,
    body_of_face: NDArray[np.int64],
    wanted: Iterable[tuple[Collection[int], Collection[int]]],
) -> tuple[NearBodies, ...]:
    """For each of these two sets of bodies, the pair with the narrowest gap, one body of each set.

    The gap can have any width. The grid must join no body of the one set to one of the other:
    every pair is given as kept apart.

    Args:
        surface_mesh: The watertight surface mesh the grid was generated from.
        grid: The voxel grid.
        body_of_face: As for :func:`near_bodies`.
        wanted: The sets, by the labels of their bodies: none empty, and no body in both of two.
    """
    bodies = _Bodies.of(surface_mesh, body_of_face)
    found = []
    for first, second in wanted:
        a, b = (part.ravel() for part in np.meshgrid(sorted(first), sorted(second), indexing="ij"))
        # Two bodies are at least as far apart as their boxes.
        between_m = np.maximum(
            bodies.low_m[a] - bodies.high_m[b], bodies.low_m[b] - bodies.high_m[a]
        )
        least_m = np.linalg.norm(np.maximum(between_m, 0.0), axis=1)
        gap_m, nearest = math.inf, (0, 0)
        for row in np.argsort(least_m, kind="stable").tolist():
            if least_m[row] >= gap_m:
                break
            one, other = int(a[row]), int(b[row])
            measured_m = _gap_m(
                surface_mesh,
                bodies.members[one],
                bodies.members[other],
                bodies.tree(one),
                bodies.tree(other),
                bodies.box_m(one, other, gap_m),
                1,
                gap_m,
            )
            if measured_m < gap_m:
                gap_m, nearest = measured_m, (min(one, other), max(one, other))
        box_m = bodies.box_m(*nearest, gap_m)
        two = bodies.tree(nearest[0]), bodies.tree(nearest[1])
        places_m = _places_in_gap_m(grid, box_m, *two, gap_m, 1)
        x, y, z = _most_central(places_m).tolist()
        found.append(NearBodies(nearest, 0, (x, y, z), gap_m))
    return tuple(found)


def _joined_through_others(
    grid: VoxelGrid,
    found: list[NearBodies],
    contacts_m: dict[tuple[int, int], NDArray[np.float64]],
) -> set[tuple[int, int]]:
    """The pairs without a shared voxel face of which some voxels are still one piece of the solid.

    Args:
        grid: The voxel grid.
        found: The near bodies.
        contacts_m: The centers of the voxel faces that each directly joined pair shares.
    """
    touching: dict[int, list[NDArray[np.float64]]] = {}
    for pair, places_m in contacts_m.items():
        for body in pair:
            touching.setdefault(body, []).append(places_m)
    open_pairs = [
        near.bodies
        for near in found
        if near.voxel_faces == 0 and all(body in touching for body in near.bodies)
    ]
    if not open_pairs:
        return set()
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    # The way between two such bodies leaves the one and enters the other through such faces. The
    # labels of the bodies alone do not tell: the grid can break a thin body between them.
    piece_of, _ = ndimage.label(grid.mask)
    origin_m, spacing = np.asarray(grid.origin_m), np.asarray(grid.spacing_m)
    pieces: dict[int, set[int]] = {}
    for body in {body for pair in open_pairs for body in pair}:
        # Both voxels of a face belong to one piece, so the rounding along its axis does not matter.
        index = np.floor((np.concatenate(touching[body]) - origin_m) / spacing).astype(np.int64)
        pieces[body] = set(np.unique(piece_of[tuple(index.T)]).tolist())
    return {pair for pair in open_pairs if pieces[pair[0]] & pieces[pair[1]]}


def _first_center_m(grid: VoxelGrid) -> NDArray[np.float64]:
    center_m: NDArray[np.float64] = np.asarray(grid.origin_m) + 0.5 * np.asarray(grid.spacing_m)
    return center_m


def _most_central(places_m: NDArray[np.float64]) -> NDArray[np.float64]:
    """The place nearest to the middle of them all."""
    away = np.sum((places_m - places_m.mean(axis=0)) ** 2, axis=1)
    place_m: NDArray[np.float64] = places_m[int(np.argmin(away))]
    return place_m


def _places_in_gap_m(
    grid: VoxelGrid,
    box_m: tuple[NDArray[np.float64], NDArray[np.float64]],
    first: TriangleBvh,
    second: TriangleBvh,
    gap_m: float,
    threads: int,
) -> NDArray[np.float64]:
    """Centers of the voxels in the narrowest part of the gap of two bodies: those outside the
    solid, or all of them when there is none.

    The middle of the shortest way between them is half a gap from both, so the center of the voxel
    that holds it is at most half a voxel diagonal farther. There is always one.
    """
    half_m = 0.5 * gap_m + 0.5 * math.hypot(*grid.spacing_m)
    reach_m = half_m * (1.0 + _ROUNDING)
    cells = _cells_near_both(grid, _first_center_m(grid), box_m, first, second, reach_m, threads)
    outside = cells[~grid.mask.reshape(-1)[cells]]
    return _centers_m(grid, outside if len(outside) else cells)


def closed_gap_share_within_bodies(
    surface_mesh: SurfaceMesh,
    grid: VoxelGrid,
    body_of_face: NDArray[np.int64],
    on_boundary: BoundaryTest | None,
    *,
    between_voids: BoundaryTest | None = None,
    has_material: BoundaryTest | None = None,
    material_known: bool = False,
    ordered: OrderedTriangles | None = None,
    parallel: int = 1,
) -> float:
    """The share of the surface in closed gaps that no other body has a part in.

    It is the gap measure of :mod:`mrfoundry.mesh.fill_check` without the points that have a voxel
    of another body in their neighborhood. A slot within one body stays closed when the other bodies
    are taken away, so its points count here; the gap between two bodies would be open.

    Args:
        surface_mesh: The watertight surface mesh the grid was generated from.
        grid: The voxel grid.
        body_of_face: The body of every triangle, as in :func:`near_bodies`.
        on_boundary: Which points lie on the boundary of the material, as in
            :func:`~mrfoundry.mesh.fill_check.check_fill`.
        between_voids: As there. With the arguments of the fill check this is a part of its share:
            both refer to the same samples.
        has_material: As there.
        material_known: Whether the triangles are consistently oriented.
        ordered: As there.
        parallel: Number of threads of the distance queries. It does not change the result.
    """
    samples = _Samples.of(surface_mesh.triangles_m, grid.spacing_m, ordered)
    flags = _neighborhood_flags(
        grid,
        samples.points,
        _Boundary(samples.points, samples.index, on_boundary, between_voids),
        _Boundary(samples.points, samples.index, has_material),
        material_known=material_known,
    )
    closed = np.flatnonzero(flags.without_outside)
    if len(closed) == 0:
        return 0.0
    spacing, shape = np.asarray(grid.spacing_m), np.asarray(grid.shape)
    steps = np.array(list(product((-1, 0, 1), repeat=3)), dtype=np.int64)
    shift_m = sample_shift_m(surface_mesh.triangles_m, spacing)
    whole = TriangleBvh(surface_mesh.vertices_m, surface_mesh.faces)
    within = 0
    for first in range(0, len(closed), _POINTS_AT_ONCE):
        rows = closed[first : first + _POINTS_AT_ONCE]
        voxel = np.floor((samples.points[rows] - np.asarray(grid.origin_m)) / spacing)
        voxel = np.clip(voxel.astype(np.int64), 0, shape - 1)
        # All of these voxels are solid: that is what makes the gap a closed one.
        near = np.clip(voxel[:, None] + steps, 0, shape - 1).reshape(-1, 3)
        cells, cell_of = np.unique(
            np.ravel_multi_index(tuple(near.T), grid.shape), return_inverse=True
        )
        points_m = _centers_m(grid, cells) + shift_m
        body = body_of_face[whole.nearest(points_m, threads=min(parallel, _MAX_THREADS))[1]]
        own = body_of_face[samples.index[rows]]
        alone = np.all(body[cell_of].reshape(len(rows), len(steps)) == own[:, None], axis=1)
        within += int(np.count_nonzero(alone))
    return within / int(np.count_nonzero(flags.in_total))


def _gap_m(
    mesh: SurfaceMesh,
    first: NDArray[np.int64],
    second: NDArray[np.int64],
    first_tree: TriangleBvh,
    second_tree: TriangleBvh,
    box_m: tuple[NDArray[np.float64], NDArray[np.float64]],
    threads: int,
    limit_m: float = math.inf,
) -> float:
    """The gap between two bodies, given by their triangles (module docstring, "The gap").

    A gap below ``limit_m`` must lie in ``box_m``. A wider one gives ``limit_m``, and one less than
    1 % narrower can give it too.
    """
    sides = []
    for rows, other in ((first, second_tree), (second, first_tree)):
        corners_m = mesh.triangles_m[rows]
        meets = np.all(
            (corners_m.min(axis=1) <= box_m[1]) & (corners_m.max(axis=1) >= box_m[0]), axis=1
        )
        if not meets.any():
            return limit_m
        faces = mesh.faces[rows[meets]]
        vertices, corner = np.unique(faces, return_inverse=True)
        points_m = mesh.vertices_m[vertices]
        distance_m = other.nearest(points_m, threads=threads)[0]
        sides.append((corner.reshape(faces.shape), points_m, distance_m, other))
    nearest_m = min(limit_m, *(float(distance_m.min()) for _, _, distance_m, _ in sides))
    kept = []
    for faces, points_m, distance_m, other in sides:
        measured, nearest_m = _edges_to_measure(
            faces, points_m, distance_m, other, nearest_m, threads
        )
        if not measured.any():
            return nearest_m
        kept.append(points_m[faces[measured]])
    return gap_between_m(kept[0], kept[1], nearest_m)


def _edges_to_measure(
    faces: NDArray[np.int64],
    points_m: NDArray[np.float64],
    distance_m: NDArray[np.float64],
    other: TriangleBvh,
    nearest_m: float,
    threads: int,
) -> tuple[NDArray[np.bool_], float]:
    """The triangles with an edge that may come closer to the other body than ``nearest_m``.

    Edges are halved as long as that can settle them (module docstring, "The gap").

    Returns:
        Which triangles, and the smallest distance measured, at most ``nearest_m``.
    """
    count = len(points_m)
    ends = np.sort(np.stack([faces, np.roll(faces, -1, axis=1)], axis=2), axis=2)
    _, one_of_each, edge_of = np.unique(
        ends[..., 0] * count + ends[..., 1], return_index=True, return_inverse=True
    )
    ends = ends.reshape(-1, 2)[one_of_each]
    edge = np.arange(len(ends))
    start_m, end_m = points_m[ends[:, 0]], points_m[ends[:, 1]]
    from_m, to_m = distance_m[ends[:, 0]], distance_m[ends[:, 1]]
    open_edges = np.zeros(len(ends), dtype=bool)
    halvings = _FAN_HALVINGS if len(faces) >= _MANY_TRIANGLES else _EDGE_HALVINGS
    while True:
        length = np.sum((end_m - start_m) ** 2, axis=1)
        # The bound is smallest at t = (p**2 - q**2 + L**2) / (2 L**2).
        whole = np.where(length > 0.0, 2.0 * length, 1.0)
        t = np.clip((from_m**2 - to_m**2 + length) / whole, 0.0, 1.0)
        bound = (1.0 - t) * from_m**2 + t * to_m**2 - t * (1.0 - t) * length
        bound_m = np.sqrt(np.maximum(bound, 0.0))
        limit_m = (1.0 - _GAP_TOLERANCE) * nearest_m
        left = bound_m < limit_m
        # Between two ends as far as nearest_m the bound is below it by L**2 / 4, in squares.
        # Halving divides that by four each time.
        settled_at = 4.0 * (nearest_m**2 - limit_m**2)
        halved = left & (length <= 4.0**halvings * settled_at)
        if halvings == _FAN_HALVINGS and np.count_nonzero(halved) > _FAN_EDGES:
            halvings = _EDGE_HALVINGS
            halved &= length <= 4.0**halvings * settled_at
        if halvings == 0:
            halved[:] = False
        open_edges[edge[left & ~halved]] = True
        halved &= ~open_edges[edge]
        if not halved.any():
            break
        middle_m = 0.5 * (start_m[halved] + end_m[halved])
        at_middle_m = other.nearest(middle_m, threads=threads)[0]
        nearest_m = min(nearest_m, float(at_middle_m.min()))
        edge = np.tile(edge[halved], 2)
        start_m = np.concatenate([start_m[halved], middle_m])
        end_m = np.concatenate([middle_m, end_m[halved]])
        from_m, to_m = (
            np.concatenate([from_m[halved], at_middle_m]),
            np.concatenate([at_middle_m, to_m[halved]]),
        )
        halvings -= 1
    return open_edges[edge_of.reshape(faces.shape)].any(axis=1), nearest_m


def _cells_near_both(
    grid: VoxelGrid,
    first_point_m: NDArray[np.float64],
    box_m: tuple[NDArray[np.float64], NDArray[np.float64]],
    first: TriangleBvh,
    second: TriangleBvh,
    reach_m: float,
    threads: int,
) -> NDArray[np.int64]:
    """Flat indices of the voxels in the box, solid or not, whose points lie within ``reach_m`` of
    both surfaces. ``first_point_m`` is the point of the voxel (0, 0, 0), at most a voxel edge from
    its center."""
    spacing = np.asarray(grid.spacing_m)
    # The shift is below a voxel, so a border of one voxel more holds every sampled point.
    origin = first_point_m - 0.5 * spacing
    shape = np.asarray(grid.shape)
    start = np.clip(np.floor((box_m[0] - origin) / spacing).astype(np.int64) - 1, 0, shape)
    stop = np.clip(np.ceil((box_m[1] - origin) / spacing).astype(np.int64) + 1, 0, shape)
    if np.any(start >= stop):
        return np.empty(0, dtype=np.int64)
    blocks = np.stack(
        np.meshgrid(*(np.arange(i, j, _BLOCK) for i, j in zip(start, stop, strict=True))), axis=-1
    ).reshape(-1, 3)
    halves = np.array(list(product((0, 1), repeat=3)), dtype=np.int64)
    kept = [np.empty(0, dtype=np.int64)]
    for first_block in range(0, len(blocks), _BLOCKS_AT_ONCE):
        corner, size = blocks[first_block : first_block + _BLOCKS_AT_ONCE], _BLOCK
        while True:
            # The sampled points of a block lie within half its diagonal of its middle.
            middle_m = origin + (corner + 0.5 * size) * spacing
            limit_m = reach_m + 0.5 * (size - 1) * math.hypot(*grid.spacing_m)
            for tree in (first, second):
                near = tree.nearest(middle_m, threads=threads)[0] <= limit_m
                corner, middle_m = corner[near], middle_m[near]
            if size == 1 or len(corner) == 0:
                break
            size //= 2
            corner = (corner[:, None] + size * halves).reshape(-1, 3)
            corner = corner[np.all(corner < stop, axis=1)]
        kept.append(np.ravel_multi_index(tuple(corner.T), grid.shape).astype(np.int64))
    return np.concatenate(kept)


def _centers_m(grid: VoxelGrid, cells: NDArray[np.int64]) -> NDArray[np.float64]:
    index = np.unravel_index(cells, grid.shape)
    return np.column_stack([grid.centers_m(axis)[index[axis]] for axis in range(3)])


def _shared_faces_m(
    grid: VoxelGrid, cells: NDArray[np.int64], body: NDArray[np.int64], pair: tuple[int, int]
) -> NDArray[np.float64]:
    """Centers of the faces between a voxel of one body of the pair and a voxel of the other.
    ``cells`` are flat indices in rising order, ``body`` the label of each."""
    _, ny, nz = grid.shape
    places = [np.empty((0, 3))]
    for axis, step in enumerate((ny * nz, nz, 1)):
        # The surface leaves the outer layers of the grid empty, so no step leaves the grid.
        row = np.searchsorted(cells, cells + step)
        there = np.minimum(row, len(cells) - 1)
        joined = (cells[there] == cells + step) & (
            ((body == pair[0]) & (body[there] == pair[1]))
            | ((body == pair[1]) & (body[there] == pair[0]))
        )
        centers_m = _centers_m(grid, cells[joined])
        centers_m[:, axis] += 0.5 * grid.spacing_m[axis]
        places.append(centers_m)
    return np.concatenate(places)


def _coordinate_mm(coordinate_m: float) -> str:
    text = f"{m_to_mm(coordinate_m):.{_PLACE_DECIMALS}f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _state(pair: NearBodies) -> str:
    if pair.joined_through_others:
        return _THROUGH_ANOTHER
    return _JOINED if pair.joined else _KEPT_APART


def counts_as_contact(gap_m: float, contact_gap_m: float) -> bool:
    """Whether a gap between two bodies can count as contact in the modulus.

    ``gap_m`` is the smallest distance between the two, as in :class:`NearBodies`, and
    ``contact_gap_m`` the width of :func:`~mrfoundry.geometry.surface_mesh.contact_gap_m`. Where the
    bodies are farther apart than that, their surface counts as cooling all the same.
    """
    return gap_m * (1.0 - _GAP_TOLERANCE) <= contact_gap_m


def contact_note(contact_gap_m: float) -> str:
    """What a gap that counts as contact means, for a message about feeding across it."""
    width = format_significant(m_to_mm(contact_gap_m), _GAP_DIGITS)
    return (
        f"where a gap is at most {width} mm wide, the error of the facets of this model, the "
        "modulus takes it for contact: its surface does not count as cooling surface, but no metal "
        "flows across it"
    )


def gap_spacing_exceeds_limit(
    gap_mm: str,
    bounds_m: NDArray[np.float64],
    alignment: Alignment,
    *,
    padding_voxels: int = 1,
    max_cells: int,
    diagonal: bool = False,
) -> bool:
    """Whether a voxel spacing just below a gap needs more cells than the limit.

    Such a spacing surely keeps the bodies apart (module docstring), but the generator refuses it
    then, so no text may advise it.

    Args:
        gap_mm: The narrowest gap in millimeters, as the message of :func:`near_bodies_warning`
            gives it, so that every text about the same message says the same.
        bounds_m: The box of the model: its lowest and its highest corner.
        alignment: The alignment of the grid.
        padding_voxels: Empty layers of the grid around the model.
        max_cells: The cell limit.
        diagonal: Ask about the spacing that the warning advises to get a voxel diagonal just below
            the gap, instead of voxel edges just below it.
    """
    spacing_m = _BELOW_GAP * mm_to_m(float(gap_mm))
    if diagonal:
        spacing_m = mm_to_m(float(_diagonal_spacing_mm(gap_mm)))
    try:
        layout = layout_voxel_grid(bounds_m, spacing_m, alignment, padding_voxels=padding_voxels)
    except ValueError:
        # A gap of 0, too many cells to count, or a reference plane that does not fit this spacing
        # but may fit one a little smaller: the number of cells without the alignment decides.
        if spacing_m <= 0.0:
            return True
        extents_m = np.asarray(bounds_m[1]) - np.asarray(bounds_m[0])
        return math.prod(float(e) / spacing_m + 2 * padding_voxels for e in extents_m) > max_cells
    return layout.cell_count > max_cells


def narrowest_gap_mm(pairs: tuple[NearBodies, ...]) -> str:
    """The narrowest gap of the pairs (at least one), as :func:`near_bodies_warning` writes it."""
    return _gap_mm(min(pair.gap_m for pair in pairs))


def only_diagonal_too_long(
    pairs: tuple[NearBodies, ...], spacing_m: tuple[float, float, float]
) -> bool:
    """Whether the grid joins none of the pairs and its voxel edges are all below the narrowest gap,
    but its voxel diagonal is not. Then only the distances can be wrong, and a spacing below the
    gap, which the grid has already, does not change that."""
    if not pairs or any(pair.joined for pair in pairs):
        return False
    gap_m = min(pair.gap_m for pair in pairs)
    return max(spacing_m) < gap_m and _diagonal_too_long(gap_m, spacing_m)


def _diagonal_too_long(gap_m: float, spacing_m: tuple[float, float, float]) -> bool:
    # The measured gap can be too wide by this much, and the field looks at the true one.
    return gap_m * (1.0 - _GAP_TOLERANCE) < math.hypot(*spacing_m)


def _diagonal_spacing_mm(gap_mm: str) -> str:
    """The voxel spacing whose voxel diagonal is just below a gap (above 0) that is written like
    this, rounded down to the digits of the gap."""
    spacing_mm = _BELOW_GAP * float(gap_mm) / math.sqrt(3.0)
    step_mm = 10.0 ** (math.floor(math.log10(spacing_mm)) + 1 - _GAP_DIGITS)
    return format_significant(math.floor(spacing_mm / step_mm) * step_mm, _GAP_DIGITS)


def _gap_mm(gap_m: float) -> str:
    return format_significant(m_to_mm(gap_m), _GAP_DIGITS)


def near_bodies_warning(
    pairs: tuple[NearBodies, ...],
    spacing_m: tuple[float, float, float],
    *,
    finer_possible: bool = True,
    gap_spacing_possible: bool = True,
    contact_gap_m: float = 0.0,
) -> RuleWarning | None:
    """The one warning about all pairs, the narrowest gap first; ``None`` without a pair.

    With ``finer_possible=False`` the cell limit set the grid: the warning then says so instead of
    the advice to give a finer spacing. With ``gap_spacing_possible=False`` a finer grid is
    possible, but not one with voxel edges smaller than the narrowest gap, or with a voxel diagonal
    smaller than it where that is the advice (:func:`only_diagonal_too_long`). The caller finds this
    out with :func:`gap_spacing_exceeds_limit`. ``contact_gap_m`` is the width up to which the
    modulus takes a gap for contact, 0 when it takes none (:func:`counts_as_contact`).
    """
    if not pairs:
        return None

    listed = sorted(pairs, key=lambda pair: (pair.gap_m, pair.bodies))[:MAX_LISTED_PAIRS]
    texts = [
        f"{_gap_mm(pair.gap_m)} mm apart at "
        f"({', '.join(_coordinate_mm(x) for x in pair.place_m)}) mm, "
        f"{_state(pair)}"
        for pair in listed
    ]
    if len(pairs) > len(listed):
        texts.append(f"and {len(pairs) - len(listed)} more")
    joined = sum(pair.joined for pair in pairs)
    follows = []
    if joined:
        follows.append(
            "bodies joined by the grid count as one casting, so a neck or a feeding route between "
            "them can run through the mold, and the thinnest wall can be given too thick or not at "
            "all; the modulus still counts both sides of the gap as cooling area"
        )
    if joined < len(pairs):
        follows.append("bodies kept apart do not feed each other")
    if counts_as_contact(listed[0].gap_m, contact_gap_m):
        follows.append(contact_note(contact_gap_m))
    advice = [
        "if bodies belong together, such as a riser and its casting, close the gap and merge them "
        "in CAD"
    ]
    diagonal_mm = format_significant(m_to_mm(math.hypot(*spacing_m)), _DIAGONAL_DIGITS)
    distances_affected = _diagonal_too_long(listed[0].gap_m, spacing_m)
    only_diagonal = only_diagonal_too_long(pairs, spacing_m)
    if distances_affected:
        follows.append(
            "where two bodies face each other across less than one voxel diagonal "
            f"({diagonal_mm} mm), the distances in "
            "the whole casting can be too large by up to about that, and by more next to the gap"
        )
    if joined or distances_affected:
        if not finer_possible:
            advice.append(FINER_NOT_POSSIBLE)
        elif not gap_spacing_possible:
            advice.append(GAP_DIAGONAL_NOT_POSSIBLE if only_diagonal else GAP_SPACING_NOT_POSSIBLE)
        elif only_diagonal:
            advice.append(
                "if the gaps are meant, a voxel spacing of at most "
                f"{_diagonal_spacing_mm(_gap_mm(listed[0].gap_m))} mm makes the voxel diagonal "
                "smaller than the narrowest one, which removes this error of the distances"
            )
        else:
            advice.append(
                "if the gaps are meant, voxel edges smaller than the narrowest one keep the bodies "
                f"apart (now up to {format_significant(m_to_mm(max(spacing_m)))} mm)"
            )
    pairs_text = "1 pair" if len(pairs) == 1 else f"{len(pairs)} pairs"
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=NEAR_BODIES_QUANTITY,
        value=float(len(pairs)),
        valid_range=ValidityRange(min=0.0, max=0.0, unit="1"),
        message=(
            f"separate bodies of the casting model nearly touch, {pairs_text} "
            f"({joined} {_JOINED}, {len(pairs) - joined} {_KEPT_APART}): {'; '.join(texts)}; "
            f"{'; '.join(follows)}; {'; '.join(advice)}"
        ),
    )


@dataclass(frozen=True)
class ListedPair:
    """A pair as the message gives it: numbers in millimeters, as written there."""

    gap_mm: str
    place_mm: tuple[str, str, str]
    joined: bool
    through_another: bool = False


@dataclass(frozen=True)
class NearBodiesText:
    """What a message of :func:`near_bodies_warning` says, for a translated text.

    Attributes:
        joined: Number of pairs that the grid joins.
        kept_apart: Number of the other pairs.
        listed: The pairs that the message lists.
        diagonal_mm: The voxel diagonal, when the message says that distances can be too large.
        contact_mm: The width up to which a gap counts as contact in the modulus, when a listed one
            is that narrow.
    """

    joined: int
    kept_apart: int
    listed: tuple[ListedPair, ...]
    diagonal_mm: str | None
    contact_mm: str | None = None


def read_near_bodies_message(message: str) -> NearBodiesText | None:
    """Read a message of :func:`near_bodies_warning`; ``None`` for any other text.

    A stored warning keeps only its message and one value. The message of earlier versions, which
    named only bodies that the grid joins (:data:`JOINED_BODIES_QUANTITY`), is read as well.
    """
    old_count = _OLD_COUNT.search(message)
    if old_count is not None:
        return NearBodiesText(
            joined=int(old_count[1]),
            kept_apart=0,
            listed=tuple(
                ListedPair(gap, (x, y, z), joined=True)
                for gap, x, y, z in _OLD_LISTED_PAIR.findall(message)
            ),
            diagonal_mm=None,
        )
    counts = _COUNTS.search(message)
    if counts is None:
        return None
    diagonal = _DIAGONAL.search(message)
    contact = _CONTACT_WIDTH.search(message)
    return NearBodiesText(
        joined=int(counts[1]),
        kept_apart=int(counts[2]),
        listed=tuple(
            ListedPair(gap, (x, y, z), state != _KEPT_APART, state == _THROUGH_ANOTHER)
            for gap, x, y, z, state in _LISTED_PAIR.findall(message)
        ),
        diagonal_mm=None if diagonal is None else diagonal[1],
        contact_mm=None if contact is None else contact[1],
    )
