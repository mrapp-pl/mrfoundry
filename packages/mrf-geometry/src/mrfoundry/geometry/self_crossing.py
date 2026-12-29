"""Closed shells whose surface runs through itself.

A swept bar whose last arm passes through its first is one closed, consistently oriented shell,
but it encloses the region where the arms cross twice. The volume enclosed by the surface
(:attr:`SurfaceMesh.volume_m3`) counts that region twice, while the voxel grid fills it once
(issue #2519). Two separate bodies in the same place are found by
:func:`~mrfoundry.geometry.shells.overlapping_shells`, which compares shells with each other only.

**Method.** A regular grid of parallel rays is sent through each shell, not along an axis of the
model, because most castings have walls along them. Along a ray the number of times the shell
encloses the point is counted, with the direction of each crossing, as for the material count
(:mod:`mrfoundry.geometry.shells`). A sound shell encloses every point once or not at all. The
lengths where the count is two or more, or negative, times the area of a ray, are the volume the
surface counts wrongly. This takes less time than finding the shells of a fine mesh; a test of every
edge against the triangles near it takes many times as long.

A small closed mesh whose shells are all seen whole from a point inside them, such as boxes,
cylinders and balls, needs no rays. When every triangle faces away from the point, a straight line
from it only ever leaves the shell, and when the triangles fill the view around the point once, it
does so once: the shell encloses every point once or not at all.

**What is reported.** A crossing has to matter for its shell: the volume counted wrongly is more
than :data:`MIN_VOLUME_SHARE` of the volume of the shell, or the crossing is on average thicker than
:data:`MIN_THICKNESS_FRACTION` of the bounding-box diagonal of the shell. The thickness is the
smallest one along three directions at right angles, without those whose rays do not meet the
crossing.

Facets of a coarsely tessellated thin wall can cut through each other in a sound CAD model, most of
all in a small thin body beside a large one, because the tessellation follows the size of the whole
model. Such a crossing is about as thick as the distance between the facets and the surface, the
deflection. Where that is known (STEP), the crossings of a shell are reported only when they are
thicker than :data:`MIN_DEFLECTIONS` times the deflection. This is a mean weighted by volume, so
that a wide, thin crossing rarely hides a thick one in the same shell; it still can when it has many
times the volume of the thick one.

**What it misses.** A crossing below these limits, and one so narrow across the rays that none of
them meets it. The rays of a single shell are ``sqrt(A / RAYS)`` apart, where ``A`` is the area of
its bounding box seen along the rays: 1.2 mm for 300 x 300 mm. In a mesh of several shells they are
as far apart in each shell as in the largest one. A shell that would get fewer than
:data:`MIN_RAYS_PER_SHELL` gets that many. With more than :data:`MAX_RAYS` rays in all, or about
:data:`MAX_HITS` hits on triangles (many shells, or many walls behind each other), the shells get
fewer in proportion. Shells that only touch themselves are not reported. The surface must be
watertight and consistently oriented; a ray whose crossings do not add up to zero is left out.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Final
from weakref import WeakKeyDictionary

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import ShellStructure, _is_closed
from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_tolerance_m, recorded_deflection_m

__all__ = [
    "MAX_HITS",
    "MAX_RAYS",
    "MIN_DEFLECTIONS",
    "MIN_RAYS_PER_SHELL",
    "MIN_THICKNESS_FRACTION",
    "MIN_VOLUME_SHARE",
    "RAYS",
    "SelfCrossing",
    "crossed_shells",
    "find_self_crossings",
]

RAYS: Final = 2**16
"""Rays sent through the shell with the largest footprint. A numerical parameter."""

MIN_RAYS_PER_SHELL: Final = 2**10
"""Fewest rays of a shell. A numerical parameter."""

MAX_RAYS: Final = 2**20
"""Most rays sent through a mesh, apart from those of :data:`MIN_RAYS_PER_SHELL`. A software limit
on the time."""

MAX_HITS: Final = 2**23
"""About the most hits of rays on triangles along one direction, apart from the rays of
:data:`MIN_RAYS_PER_SHELL`. A software limit on the time."""

MIN_DEFLECTIONS: Final = 1.5
"""Thickness, in deflections, from which the crossings of a shell are not taken for facets of a
coarse tessellation. A numerical parameter: the facets of 50 sound STEP models with walls of 1.5 mm
to 4 mm, beside castings of up to 5 m, reached 1.0.
The mesher does not always keep to the deflection, so a sound thin cone with holes can rarely go a
little above the limit."""

MIN_VOLUME_SHARE: Final = 1e-3
"""Share of the volume of a shell, counted wrongly, from which a crossing is reported. A software
limit: the volume is then right to 0.1 % without a warning, unless the crossing is too thin for the
deflection of a STEP model."""

MIN_THICKNESS_FRACTION: Final = 5e-3
"""Mean thickness of a crossing, as a fraction of the bounding-box diagonal of its shell, from
which it is reported whatever its volume. A software limit."""

# About the most hits, and pairs of a row of rays and a triangle, held at once: as many as the mesh
# has triangles, within these limits, so that a small mesh takes little memory and a fine one is not
# searched for each of many blocks. A single row is never split. Software limits on memory.
_MIN_BLOCK_HITS: Final = 2**12
_BLOCK_HITS: Final = 2**20
# Triangles whose corners are held at once. A software limit on memory.
_CHUNK_FACES: Final = 2**16
# Margin of the span of a triangle on a row, in distances between rays: far above the rounding
# error; the rays in it are tested exactly afterwards.
_SPAN_MARGIN: Final = 1e-6
# Directions of the rays, one per row, none along an axis: the axes turned by 0.5 rad about z, then
# by 0.6 rad about the turned x axis. The angles are a numerical choice.
_TURN_Z, _TURN_X = 0.5, 0.6
_DIRECTIONS: Final = np.array(
    [
        [math.cos(_TURN_Z), math.sin(_TURN_Z), 0.0],
        [
            -math.sin(_TURN_Z) * math.cos(_TURN_X),
            math.cos(_TURN_Z) * math.cos(_TURN_X),
            math.sin(_TURN_X),
        ],
        [
            math.sin(_TURN_Z) * math.sin(_TURN_X),
            -math.cos(_TURN_Z) * math.sin(_TURN_X),
            math.cos(_TURN_X),
        ],
    ]
)
# Shift of the rays off the corner of the grid, as a fraction of their distance: irrational, so
# that they miss the edges and vertices of models drawn on a grid.
_SHIFT: Final = (math.sqrt(2.0) - 1.0, math.sqrt(3.0) - 1.0)
# The answers of crossed_shells per mesh and deflection, for as long as the mesh lives.
_CROSSED: WeakKeyDictionary[SurfaceMesh, dict[float, NDArray[np.bool_]]] = WeakKeyDictionary()


@dataclass(frozen=True)
class SelfCrossing:
    """A shell whose surface runs through itself.

    Attributes:
        shell: Index into :attr:`~mrfoundry.geometry.shells.ShellStructure.shells`.
        repeated_volume_m3: Volume the shell counts beyond the first time, estimated by the rays:
            a region enclosed three times counts twice here.
        inside_out_volume_m3: Volume the shell subtracts where it is turned inside out, estimated
            in the same way.
    """

    shell: int
    repeated_volume_m3: float
    inside_out_volume_m3: float

    @property
    def wrong_volume_m3(self) -> float:
        """The volume counted wrongly, one way or the other."""
        return self.repeated_volume_m3 + self.inside_out_volume_m3


def find_self_crossings(
    mesh: SurfaceMesh, structure: ShellStructure, *, deflection_m: float = 0.0
) -> tuple[SelfCrossing, ...]:
    """The shells of a mesh that run through themselves (module docstring).

    Two overlapping bodies that share a closed loop of edges can be separated the wrong way round
    (:mod:`mrfoundry.geometry.mesh_cleanup`), which gives a shell that runs through itself, too.

    Args:
        mesh: A watertight, consistently oriented surface mesh.
        structure: Its shells, from :func:`~mrfoundry.geometry.shells.find_shells`.
        deflection_m: Distance between the triangles and the surface they stand for that the mesher
            aimed at, 0 when it is not known.
    """
    count = len(structure.shells)
    volume = np.array([abs(shell.volume_m3) for shell in structure.shells])
    # Around the center of the model: turning large coordinates would lose digits.
    corners = (mesh.vertices_m - mesh.bounds_m.mean(axis=0)) @ _DIRECTIONS.T
    diagonal = _shell_diagonals(mesh, structure)
    # Shorter lengths are the rounding noise between faces that only touch, for the size and the
    # place of each shell.
    noise_m = np.array(
        [
            contact_tolerance_m(mesh.vertices_m[mesh.faces[shell.face_indices]])
            for shell in structure.shells
        ]
    )
    # An open sheet that overlaps itself can fill the view nearly once: only a closed shell counts.
    # The rays of a large mesh cost no more than this test, which would hold all of it at once.
    if (
        len(mesh.faces) <= _CHUNK_FACES
        and structure.oriented
        and _all_seen_from_inside(corners, mesh.faces, structure, noise_m)
        and _is_closed(mesh.faces)
    ):
        return ()
    first = _count_along(corners, mesh.faces, structure, 2, noise_m)
    # Nearly every mesh ends here, after one of the three directions.
    if not np.any(first.wrong > 0.0):
        return ()
    results = [
        first,
        *(_count_along(corners, mesh.faces, structure, axis, noise_m) for axis in (0, 1)),
    ]
    thickness = _smallest([result.thickness_m for result in results])
    weighted = _smallest([result.weighted_thickness_m for result in results])
    # The direction that saw the most: a flat crossing hides from the rays along it.
    best = np.argmax([result.wrong for result in results], axis=0)
    wrong = np.array([results[best[k]].wrong[k] for k in range(count)])
    matters = (wrong > MIN_VOLUME_SHARE * volume) | (thickness > MIN_THICKNESS_FRACTION * diagonal)
    reported = matters & (weighted > MIN_DEFLECTIONS * deflection_m)
    return tuple(
        SelfCrossing(
            shell=k,
            repeated_volume_m3=float(results[best[k]].repeated[k]),
            inside_out_volume_m3=float(results[best[k]].inside_out[k]),
        )
        for k in np.flatnonzero(reported).tolist()
    )


def crossed_shells(
    mesh: SurfaceMesh, structure: ShellStructure, *, deflection_m: float | None = None
) -> NDArray[np.bool_]:
    """Which shells run through themselves (:func:`find_self_crossings`), one flag per shell.

    Such a shell has faces inside its own metal, which are not on the boundary of the material:
    :class:`~mrfoundry.geometry.shells.MaterialBoundary` finds them when it is given these flags.

    Args:
        mesh: The surface mesh the shells were found in.
        structure: Its shells, from :func:`~mrfoundry.geometry.shells.find_shells`, in the order
            given there. Without a consistent orientation no shell is flagged, because
            there is no count then.
        deflection_m: As in :func:`find_self_crossings`; by default what the import of ``mesh``
            recorded. A mesh rebuilt from another one has no record, so the caller must pass it on:
            without it, the facets of a thin sound wall can count as a crossing.

    Returns:
        Read-only flags. They are kept with the mesh, because the grid, the distance field and the
        cooling surface each need them.
    """
    if deflection_m is None:
        deflection_m = recorded_deflection_m(mesh)
    known = _CROSSED.setdefault(mesh, {})
    if deflection_m not in known:
        flags = np.zeros(len(structure.shells), dtype=bool)
        if structure.oriented:
            found = find_self_crossings(mesh, structure, deflection_m=deflection_m)
            flags[[crossing.shell for crossing in found]] = True
        flags.setflags(write=False)
        known[deflection_m] = flags
    return known[deflection_m]


def _all_seen_from_inside(
    vertices_m: NDArray[np.float64],
    faces: NDArray[np.int64],
    structure: ShellStructure,
    noise_m: NDArray[np.float64],
) -> bool:
    """Whether every shell is seen whole from the centroid of its surface (module docstring).

    ``False`` also where rounding could decide: a triangle whose plane passes within ``noise_m``,
    one value per shell, of the centroid, or one without area.
    """
    # Sizes whose products are too large for a float give False.
    with np.errstate(over="ignore", invalid="ignore"):
        count = len(structure.shells)
        shell = structure.face_shell
        triangles = vertices_m[faces]
        normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        twice_area = np.linalg.norm(normal, axis=1)
        middle = triangles.mean(axis=1)
        weight = np.bincount(shell, twice_area, minlength=count)
        if not np.all(weight > 0.0):
            return False
        centroid = np.stack(
            [np.bincount(shell, twice_area * middle[:, k], minlength=count) for k in range(3)],
            axis=1,
        )
        a, b, c = np.moveaxis(triangles - (centroid / weight[:, None])[shell, None], 1, 0)
        outwards = np.array([1.0 if one.volume_m3 > 0.0 else -1.0 for one in structure.shells])
        # Six times the volume of the tetrahedron from the centroid to the triangle.
        volume = np.einsum("ij,ij->i", a, normal) * outwards[shell]
        if not np.all(volume > noise_m[shell] * twice_area):
            return False
        # The solid angle of each triangle, after Van Oosterom and Strackee.
        la, lb, lc = (np.linalg.norm(corner, axis=1) for corner in (a, b, c))
        across = (
            la * lb * lc
            + np.einsum("ij,ij->i", a, b) * lc
            + np.einsum("ij,ij->i", a, c) * lb
            + np.einsum("ij,ij->i", b, c) * la
        )
        seen = np.bincount(shell, 2.0 * np.arctan2(volume, across), minlength=count)
        return bool(np.all(np.abs(seen - 4.0 * math.pi) < math.pi))


def _smallest(values: list[NDArray[np.float64]]) -> NDArray[np.float64]:
    """The smallest value of each shell above 0; 0 without one."""
    seen = np.array(values)
    lowest = np.min(np.where(seen > 0.0, seen, np.inf), axis=0)
    return np.where(np.isinf(lowest), 0.0, lowest)


@dataclass(frozen=True)
class _Counted:
    """What the rays along one direction found, one value per shell."""

    repeated: NDArray[np.float64]
    inside_out: NDArray[np.float64]
    footprint: NDArray[np.float64]
    """Area of the rays that met a crossing."""
    moment: NDArray[np.float64]
    """The volume counted wrongly, each part times its length along the ray."""

    @property
    def wrong(self) -> NDArray[np.float64]:
        return self.repeated + self.inside_out

    @property
    def thickness_m(self) -> NDArray[np.float64]:
        """Mean length of the crossing along the rays that met it."""
        with np.errstate(invalid="ignore"):  # both beyond the range of the numbers
            return np.divide(
                self.wrong,
                self.footprint,
                out=np.zeros(len(self.wrong)),
                where=self.footprint > 0.0,
            )

    @property
    def weighted_thickness_m(self) -> NDArray[np.float64]:
        """The same, weighted by the volume instead of the area."""
        with np.errstate(invalid="ignore"):
            return np.divide(
                self.moment, self.wrong, out=np.zeros(len(self.wrong)), where=self.wrong > 0.0
            )


def _shell_diagonals(mesh: SurfaceMesh, structure: ShellStructure) -> NDArray[np.float64]:
    corners = mesh.vertices_m
    return np.array(
        [
            np.linalg.norm(np.ptp(corners[mesh.faces[shell.face_indices].ravel()], axis=0))
            for shell in structure.shells
        ]
    )


def _repeated(
    values: NDArray[np.int64], times: NDArray[np.int64]
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Each value repeated, and the number of the repetition from 0."""
    repeated = np.repeat(values, times)
    return repeated, np.arange(len(repeated)) - np.repeat(np.cumsum(times) - times, times)


def _span(
    corners: NDArray[np.float64],
    row: NDArray[np.int64],
    start: NDArray[np.int64],
    stop: NDArray[np.int64],
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """First and last ray of a row that can meet a triangle.

    The bounding box of a long, narrow triangle holds far more rays than the triangle.
    """
    low = np.full(len(row), np.inf)
    high = np.full(len(row), -np.inf)
    for a, b in ((0, 1), (1, 2), (2, 0)):
        rise = corners[:, b, 1] - corners[:, a, 1]
        at = np.divide(row - corners[:, a, 1], rise, out=np.full(len(row), -1.0), where=rise != 0.0)
        x = corners[:, a, 0] + at * (corners[:, b, 0] - corners[:, a, 0])
        on_edge = (at >= 0.0) & (at <= 1.0)
        low = np.where(on_edge, np.minimum(low, x), low)
        high = np.where(on_edge, np.maximum(high, x), high)
    met = low <= high
    first = np.ceil(np.where(met, low, 1.0) - _SPAN_MARGIN).astype(np.int64)
    last = np.floor(np.where(met, high, 0.0) + _SPAN_MARGIN).astype(np.int64)
    return np.where(met, np.maximum(first, start), 1), np.where(met, np.minimum(last, stop), 0)


def _count_along(
    vertices_m: NDArray[np.float64],
    faces: NDArray[np.int64],
    structure: ShellStructure,
    axis: int,
    noise_m: NDArray[np.float64],
) -> _Counted:
    """Send the rays along a coordinate axis through every shell and count along each.

    Lengths up to ``noise_m``, one value per shell, are left out.
    """
    count = len(structure.shells)
    shell_of_face = structure.face_shell
    # Coordinates as (across, across, along). A cyclic order keeps the orientation.
    order = [(axis + 1) % 3, (axis + 2) % 3, axis]
    chunks = [slice(k, k + _CHUNK_FACES) for k in range(0, len(faces), _CHUNK_FACES)]
    low = np.full((count, 3), np.inf)
    high = np.full((count, 3), -np.inf)
    seen = np.empty(len(faces))
    for part in chunks:
        triangles = vertices_m[faces[part]][:, :, order]
        np.minimum.at(low, shell_of_face[part], triangles.min(axis=1))
        np.maximum.at(high, shell_of_face[part], triangles.max(axis=1))
        a = triangles[:, 1, :2] - triangles[:, 0, :2]
        b = triangles[:, 2, :2] - triangles[:, 0, :2]
        seen[part] = 0.5 * np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
    extent = high[:, :2] - low[:, :2]
    footprint = extent[:, 0] * extent[:, 1]
    share = footprint / max(float(footprint.max()), np.finfo(np.float64).tiny)
    # Walls behind each other: the area of the triangles seen along the rays over the footprint.
    walls = np.bincount(shell_of_face, seen, minlength=count)
    walls = np.divide(walls, footprint, out=np.zeros(count), where=footprint > 0.0)
    share *= min(
        1.0,
        MAX_RAYS / (RAYS * max(float(share.sum()), 1.0)),
        MAX_HITS / (RAYS * max(float((share * walls).sum()), 1.0)),
    )
    rays = np.maximum(np.ceil(RAYS * share), MIN_RAYS_PER_SHELL)
    # A shell without a footprint has no volume.
    distance = np.sqrt(np.where(footprint > 0.0, footprint, 1.0) / rays)
    dims = np.clip(np.ceil(extent / distance[:, None]), 1, rays[:, None]).astype(np.int64)
    step = np.where(footprint[:, None] > 0.0, extent, 1.0) / dims
    origin = low[:, :2] + step * np.array(_SHIFT)
    first_ray = np.concatenate([[0], np.cumsum(dims[:, 0] * dims[:, 1])])

    # The rays of a shell are the points with whole coordinates.
    start = np.empty((len(faces), 2), dtype=np.int32)
    stop = np.empty((len(faces), 2), dtype=np.int32)
    for part in chunks:
        shell = shell_of_face[part]
        across = (vertices_m[faces[part]][:, :, order[:2]] - origin[shell, None]) / step[
            shell, None
        ]
        start[part] = np.maximum(np.ceil(across.min(axis=1)), 0.0)
        stop[part] = np.minimum(np.floor(across.max(axis=1)), dims[shell] - 1)
    rows = np.where(
        (footprint[shell_of_face] > 0.0) & (stop[:, 0] >= start[:, 0]),
        np.maximum(stop[:, 1] - start[:, 1] + 1, 0),
        0,
    )
    orientation = np.array([1 if shell.volume_m3 > 0.0 else -1 for shell in structure.shells])

    # The rays are taken in blocks of whole rows, numbered through all the shells.
    active = np.flatnonzero(rows)
    if not len(active):
        return _Counted(*np.zeros((4, count)))
    first_row = np.concatenate([[0], np.cumsum(dims[:, 1])])
    top = first_row[shell_of_face[active]] + start[active, 1]
    end = top + rows[active]
    shell = shell_of_face[active]
    hits = seen[active] / (step[shell, 0] * step[shell, 1]) / rows[active] + 1.0
    total = int(first_row[-1])
    load = np.bincount(top, hits, minlength=total + 1) - np.bincount(end, hits, total + 1)
    block_hits = min(max(len(faces), _MIN_BLOCK_HITS), _BLOCK_HITS)
    block_of_row = (np.cumsum(np.cumsum(load[:total])) / block_hits).astype(np.int64)
    cuts = np.flatnonzero(np.r_[True, block_of_row[1:] != block_of_row[:-1], True])
    found = np.zeros((4, count))
    for block_start, block_stop in itertools.pairwise(cuts.tolist()):
        inside = (top < block_stop) & (end > block_start)
        block = active[inside]
        block_shell = shell_of_face[block]
        triangles = vertices_m[faces[block]][:, :, order]
        across = (triangles[:, :, :2] - origin[block_shell, None]) / step[block_shell, None]
        heights = triangles[:, :, 2] - low[block_shell, 2, None]
        lowest = np.maximum(top[inside], block_start)
        times = np.minimum(end[inside], block_stop) - lowest
        # From here on, a face is its place in the block.
        face, local = _repeated(np.arange(len(block)), times)
        row = np.repeat(lowest - first_row[block_shell], times) + local
        first_i, last_i = _span(across[face], row, start[block[face], 0], stop[block[face], 0])
        which, local = _repeated(np.arange(len(face)), np.maximum(last_i - first_i + 1, 0))
        i, j, face = first_i[which] + local, row[which], face[which]
        x, y = across[face, :, 0], across[face, :, 1]
        # Edge functions: twice the signed areas of the triangles opposite each corner.
        wa = (x[:, 2] - x[:, 1]) * (j - y[:, 1]) - (y[:, 2] - y[:, 1]) * (i - x[:, 1])
        wb = (x[:, 0] - x[:, 2]) * (j - y[:, 2]) - (y[:, 0] - y[:, 2]) * (i - x[:, 2])
        wc = (x[:, 1] - x[:, 0]) * (j - y[:, 0]) - (y[:, 1] - y[:, 0]) * (i - x[:, 0])
        hit = ((wa > 0) & (wb > 0) & (wc > 0)) | ((wa < 0) & (wb < 0) & (wc < 0))
        face, i, j, wa, wb, wc = face[hit], i[hit], j[hit], wa[hit], wb[hit], wc[hit]
        if not len(face):
            continue
        shell = block_shell[face]
        z = heights[face]
        ray = first_ray[shell] + j * dims[shell, 0] + i
        height = (wa * z[:, 0] + wb * z[:, 1] + wc * z[:, 2]) / (wa + wb + wc)
        # Upwards, a ray leaves the shell through a triangle seen counterclockwise from above.
        change = np.where(wa > 0, -1, 1) * orientation[shell]
        found += _measure(ray, height, change, first_ray, noise_m, step[:, 0] * step[:, 1])
    return _Counted(*found)


def _measure(
    ray: NDArray[np.int64],
    height: NDArray[np.float64],
    change: NDArray[np.int64],
    first_ray: NDArray[np.int64],
    noise_m: NDArray[np.float64],
    ray_area_m2: NDArray[np.float64],
) -> NDArray[np.float64]:
    """The four values of :class:`_Counted`, one column per shell, from all hits of some rays."""
    order = np.lexsort((height, ray))
    ray, height, change = ray[order], height[order], change[order]
    # The count above every crossing, and the length up to the next one on the same ray.
    running = np.cumsum(change)
    heads = np.flatnonzero(np.r_[True, ray[1:] != ray[:-1]])
    lasts = np.r_[heads[1:], len(ray)] - 1
    # A ray through a hole or exactly through an edge does not come back to zero. Leave it out.
    before = np.r_[0, running[lasts[:-1]]]
    sizes = lasts - heads + 1
    enclosed = running - np.repeat(before, sizes)
    usable = np.repeat(running[lasts] == before, sizes)
    length = np.zeros(len(ray))
    length[:-1] = np.diff(height)
    length[lasts] = 0.0
    length[~usable] = 0.0
    shell_of_ray = np.searchsorted(first_ray, ray[heads], side="right") - 1
    length[length <= np.repeat(noise_m[shell_of_ray], sizes)] = 0.0
    area = ray_area_m2[shell_of_ray]
    repeated = np.add.reduceat(np.maximum(enclosed - 1, 0) * length, heads)
    inside_out = np.add.reduceat(np.maximum(-enclosed, 0) * length, heads)
    met = repeated + inside_out > 0.0
    times = np.where(enclosed > 0, enclosed - 1, -enclosed)
    moment = np.add.reduceat(times * length**2, heads)
    count = len(noise_m)
    with np.errstate(over="ignore"):  # volume times length, beyond the range of the numbers
        return np.array(
            [
                np.bincount(shell_of_ray, value * area, minlength=count)
                for value in (repeated, inside_out, met, moment)
            ]
        )
