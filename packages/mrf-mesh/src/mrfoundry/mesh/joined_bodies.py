"""Separate bodies of a mesh whose voxels share a face, so that the grid makes one body of them.

Two bodies with mold between them can be so close that no voxel center lies in the gap. A voxel
of one then shares a face with a voxel of the other, and everything that is calculated on the grid
takes the two for one casting: a hot spot analysis finds a neck and a feeding route through the
mold (issue #2190). The voxels do not tell such a contact from metal. The surface mesh does:
:func:`~mrfoundry.geometry.separate_bodies.separate_bodies` knows which triangles bound the same
piece of metal. Shells that overlap or touch are one body, and a cavity belongs to the body around
it, so neither is found here.

:func:`joined_bodies` finds every pair of bodies that the grid joins, whatever the shape of the gap:

* The body of a voxel of the solid is that of the surface point nearest to the point at which the
  voxel was sampled: its center, moved by the tiny shift of
  :func:`~mrfoundry.mesh.voxelization.sample_shift_m`, the same for every voxel. The center itself
  can lie outside the body, or closer to another one.
* Two bodies are joined when two voxels that share a face belong to different ones.

**Which spacing keeps them apart.** The sampled points of two voxels that share a face are one voxel
edge apart, and the way from one body to the other is at least as long as the gap between them
(:attr:`JoinedBodies.gap_m`, the smallest distance of their surfaces). So no grid whose voxel edges
are all smaller than the gap joins them. A coarser grid may or may not, depending on where its
voxel centers lie.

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
other body. The gap is the smallest of the distances and bounds, so it is never too large.

Not covered. Voxels that touch only at an edge or a corner do not count, because the hot spot
analysis does not take them for a contact between two bodies (:mod:`mrfoundry.analysis.hot_spots`,
"Bodies"). A body so thin that it has no voxel is in no pair.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from itertools import product
from typing import TYPE_CHECKING, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.separate_bodies import gap_between_m, separate_bodies
from mrfoundry.mesh.surface_distance import _MAX_THREADS
from mrfoundry.mesh.voxelization import sample_shift_m
from mrfoundry.native import TriangleBvh

if TYPE_CHECKING:
    from mrfoundry.geometry.shells import ShellStructure
    from mrfoundry.geometry.surface_mesh import SurfaceMesh
    from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = [
    "JOINED_BODIES_QUANTITY",
    "MAX_LISTED_PAIRS",
    "JoinedBodies",
    "joined_bodies",
    "joined_bodies_warning",
    "listed_pairs_mm",
]

JOINED_BODIES_QUANTITY: Final = "joined_body_pairs"
"""Quantity of the warning that the grid joins separate bodies; its value is the number of pairs."""

MAX_LISTED_PAIRS: Final = 8
"""Most pairs that the warning lists. A software limit on the length of the message."""

_BLOCK: Final = 32
"""Voxels along each side of the first blocks (a power of two). A software limit: it changes the
time, not the result."""

_BLOCKS_AT_ONCE: Final = 64
"""First blocks that are divided at once: a software limit on memory use."""

_PLACE_DECIMALS: Final = 3
"""Decimals of a place in millimeters: far finer than a voxel, and coarse enough that rounding noise
next to 0 reads 0."""

_LISTED_PAIR: Final = re.compile(
    r"([0-9.]+) mm apart, joined at \((-?[0-9.]+), (-?[0-9.]+), (-?[0-9.]+)\) mm"
)
"""A pair as :func:`joined_bodies_warning` writes it."""

_ROUNDING: Final = 1e-6
"""Relative allowance on a distance for the rounding of coordinates. A numerical tolerance: it only
decides how many voxels are looked at."""

_GAP_TOLERANCE: Final = 0.01
"""How much smaller than the true gap the given one may be, as a fraction. A numerical tolerance."""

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
class JoinedBodies:
    """Two separate bodies that a voxel grid joins.

    Attributes:
        bodies: Their labels in :func:`~mrfoundry.geometry.separate_bodies.separate_bodies`, the
            lower one first.
        voxel_faces: Number of voxel faces between a voxel of one and a voxel of the other.
        place_m: The center of one of those faces, the one nearest to the middle of them all.
        gap_m: Smallest distance between the surfaces of the two bodies, anywhere. Never larger than
            it, and at most 1 % smaller (exact for bodies of few triangles with edges much longer
            than the gap).
    """

    bodies: tuple[int, int]
    voxel_faces: int
    place_m: tuple[float, float, float]
    gap_m: float


def joined_bodies(
    surface_mesh: SurfaceMesh,
    grid: VoxelGrid,
    structure: ShellStructure | None = None,
    *,
    parallel: int = 1,
) -> tuple[JoinedBodies, ...]:
    """The pairs of separate bodies that ``grid`` joins (module docstring), by their labels.

    Args:
        surface_mesh: The watertight surface mesh the grid was generated from.
        grid: The voxel grid.
        structure: The shells of the mesh, from :func:`~mrfoundry.geometry.shells.find_shells`,
            when the caller has them already.
        parallel: Number of threads of the distance queries. It does not change the result.
    """
    if structure is not None and len(structure.shells) < 2:
        return ()
    label = separate_bodies(surface_mesh, structure)
    count = int(label.max(initial=0)) + 1
    if count < 2:
        return ()
    threads = min(parallel, _MAX_THREADS)
    triangles_m = surface_mesh.triangles_m
    order = np.argsort(label, kind="stable")
    starts = np.searchsorted(label[order], np.arange(count + 1))
    members = [order[starts[body] : starts[body + 1]] for body in range(count)]
    low = np.array([triangles_m[rows].min(axis=(0, 1)) for rows in members])
    high = np.array([triangles_m[rows].max(axis=(0, 1)) for rows in members])
    reach_m = grid.max_spacing_m * (1.0 + _ROUNDING)
    trees: dict[int, TriangleBvh] = {}

    def tree(body: int) -> TriangleBvh:
        if body not in trees:
            trees[body] = TriangleBvh(surface_mesh.vertices_m, surface_mesh.faces[members[body]])
        return trees[body]

    shift_m = sample_shift_m(triangles_m, np.asarray(grid.spacing_m))
    first_point_m = np.asarray(grid.origin_m) + 0.5 * np.asarray(grid.spacing_m) + shift_m
    whole: TriangleBvh | None = None
    found = []
    for a in range(count):
        meets = np.all((low[a] <= high + reach_m) & (low <= high[a] + reach_m), axis=1)
        for b in (a + 1 + np.flatnonzero(meets[a + 1 :])).tolist():
            box = (
                np.maximum(low[a], low[b]) - reach_m,
                np.minimum(high[a], high[b]) + reach_m,
            )
            cells = _cells_near_both(grid, first_point_m, box, tree(a), tree(b), reach_m, threads)
            if len(cells) < 2:
                continue
            if whole is None:
                whole = TriangleBvh(surface_mesh.vertices_m, surface_mesh.faces)
            points_m = _centers_m(grid, cells) + shift_m
            body = label[whole.nearest(points_m, threads=threads)[1]]
            places_m = _shared_faces_m(grid, cells, body, (a, b))
            if len(places_m) == 0:
                continue
            middle = int(np.argmin(np.sum((places_m - places_m.mean(axis=0)) ** 2, axis=1)))
            x, y, z = places_m[middle].tolist()
            gap_m = _gap_m(surface_mesh, members[a], members[b], tree(a), tree(b), box, threads)
            found.append(JoinedBodies((a, b), len(places_m), (x, y, z), gap_m))
    return tuple(found)


def _gap_m(
    mesh: SurfaceMesh,
    first: NDArray[np.int64],
    second: NDArray[np.int64],
    first_tree: TriangleBvh,
    second_tree: TriangleBvh,
    box_m: tuple[NDArray[np.float64], NDArray[np.float64]],
    threads: int,
) -> float:
    """The gap between two bodies, given by their triangles (module docstring, "The gap").

    The gap must lie in ``box_m``.
    """
    sides = []
    for rows, other in ((first, second_tree), (second, first_tree)):
        corners_m = mesh.triangles_m[rows]
        meets = np.all(
            (corners_m.min(axis=1) <= box_m[1]) & (corners_m.max(axis=1) >= box_m[0]), axis=1
        )
        faces = mesh.faces[rows[meets]]
        vertices, corner = np.unique(faces, return_inverse=True)
        points_m = mesh.vertices_m[vertices]
        distance_m = other.nearest(points_m, threads=threads)[0]
        sides.append((corner.reshape(faces.shape), points_m, distance_m, other))
    nearest_m = min(float(distance_m.min()) for _, _, distance_m, _ in sides)
    gap_m = nearest_m
    kept = []
    for faces, points_m, distance_m, other in sides:
        measured, nearest_m, bound_m = _edges_to_measure(
            faces, points_m, distance_m, other, nearest_m, threads
        )
        gap_m = min(gap_m, nearest_m, bound_m)
        if not measured.any():
            return gap_m
        kept.append(points_m[faces[measured]])
    return min(gap_m, gap_between_m(kept[0], kept[1], nearest_m))


def _edges_to_measure(
    faces: NDArray[np.int64],
    points_m: NDArray[np.float64],
    distance_m: NDArray[np.float64],
    other: TriangleBvh,
    nearest_m: float,
    threads: int,
) -> tuple[NDArray[np.bool_], float, float]:
    """The triangles with an edge that may come closer to the other body than ``nearest_m``.

    Edges are halved as long as that can settle them (module docstring, "The gap").

    Returns:
        Which triangles; the smallest distance measured, at most ``nearest_m``; and the smallest
        bound of the edges that are settled.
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
    least_bound_m = math.inf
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
        least_bound_m = min(least_bound_m, float(np.min(bound_m, initial=math.inf, where=~left)))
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
    return open_edges[edge_of.reshape(faces.shape)].any(axis=1), nearest_m, least_bound_m


def _cells_near_both(
    grid: VoxelGrid,
    first_point_m: NDArray[np.float64],
    box_m: tuple[NDArray[np.float64], NDArray[np.float64]],
    first: TriangleBvh,
    second: TriangleBvh,
    reach_m: float,
    threads: int,
) -> NDArray[np.int64]:
    """Flat indices, in rising order, of the voxels of the solid in the box whose sampled points lie
    within ``reach_m`` of both surfaces. ``first_point_m`` is that of the voxel (0, 0, 0)."""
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
        cells = np.ravel_multi_index(tuple(corner.T), grid.shape).astype(np.int64)
        kept.append(cells[grid.mask.reshape(-1)[cells]])
    return np.sort(np.concatenate(kept))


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


def joined_bodies_warning(
    pairs: tuple[JoinedBodies, ...], spacing_m: tuple[float, float, float]
) -> RuleWarning | None:
    """The one warning about all pairs, the narrowest gap first; ``None`` without a pair."""
    if not pairs:
        return None

    listed = sorted(pairs, key=lambda pair: (pair.gap_m, pair.bodies))[:MAX_LISTED_PAIRS]
    texts = [
        f"{format_significant(m_to_mm(pair.gap_m))} mm apart, joined at "
        f"({', '.join(_coordinate_mm(x) for x in pair.place_m)}) mm"
        for pair in listed
    ]
    if len(pairs) > len(listed):
        texts.append(f"and {len(pairs) - len(listed)} more")
    pairs_text = "1 pair" if len(pairs) == 1 else f"{len(pairs)} pairs"
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=JOINED_BODIES_QUANTITY,
        value=float(len(pairs)),
        valid_range=ValidityRange(min=0.0, max=0.0, unit="1"),
        message=(
            f"the voxel grid joins separate bodies of the casting model ({pairs_text}): "
            f"{'; '.join(texts)}; the analyses take such bodies for one casting, so a neck or a "
            "feeding route between them can run through the mold; voxel edges smaller than the "
            "gap keep two bodies apart "
            f"(now up to {format_significant(m_to_mm(max(spacing_m)))} mm); "
            "bodies that form one casting should be merged in CAD"
        ),
    )


def listed_pairs_mm(message: str) -> list[tuple[str, tuple[str, str, str]]]:
    """The pairs that a message of :func:`joined_bodies_warning` lists, for a translated text.

    Returns:
        For each pair the gap and the three coordinates of its place, as written in the message, in
        millimeters. A stored warning keeps only its message and one value.
    """
    return [(gap, (x, y, z)) for gap, x, y, z in _LISTED_PAIR.findall(message)]
