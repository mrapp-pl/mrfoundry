"""Feeding zones and the gaps between separate bodies of a surface mesh.

A riser drawn as a body of its own can stand a small gap away from the casting. The voxel grid then
either joins the two or keeps them apart (:mod:`mrfoundry.mesh.near_bodies`). A feeding route is
found on the grid, so it can lead across a gap that the grid joined, and a zone can be unfed only
because the grid kept its body apart from that of the riser (issue #2681). This module tells
:mod:`.feeding` about both. It changes no route and no number.

* **A gap on a route.** The way from one hot spot of a route to the next leads across a gap when it
  cannot do without one: :func:`route_gaps` keeps the voxels in which the field is at least the
  radius of the neck between the two, cuts every link between voxels of different bodies, and looks
  whether the two hot spots still hang together. If they do, there is a way through metal that is as
  wide, and a body that only stands beside it changes nothing. If not, the gaps are those on the way
  through the two zones with the fewest of them. Each is given where that way is widest across it,
  at the two voxels with the largest smaller distance. When these lie in two zones, the gap is at
  the neck. The body of a voxel is that of the surface point nearest to its center.

  "As wide" means as wide on the grid. A body that the grid joined to the side of a thin bar makes
  the bar look thicker there, because the distances no longer end at the gap. The neck in the bar
  then reads too wide, and its deficit too small, although the route stays in metal and no gap is
  named. The warning about near bodies (:mod:`mrfoundry.mesh.near_bodies`) covers that case.
* **A body kept apart.** :func:`kept_apart_neighbors` takes the pairs of :func:`near_bodies`, joins
  the bodies that the grid joins, and gives every unfed zone the nearest group of bodies that the
  grid kept apart from its own. One with a riser zone comes first. Of several zones of the group
  the one nearest to the gap is named, a riser zone if there is one. A body so thin that it has no
  zone is not named. The bodies are those of the mesh: when the grid breaks a thin one into pieces,
  a zone on one piece counts for the whole body.
* **A riser that does not touch.** A riser zone has no route, so nothing above speaks of a gap
  inside it, between two riser zones, or between a riser and a zone that is fed another way.
  :func:`riser_gaps` gives these, without the gaps that a route or an unfed zone names already. A
  gap that the grid kept open counts when a piece on either side of it has a riser zone. The zones
  named are those at the gap, so neither has to be the riser zone.
* **A riser farther away.** :func:`~mrfoundry.mesh.near_bodies.near_bodies` lists gaps below two
  voxel edges. Whether a drawn riser touches its casting does not depend on the voxel edge, so no
  riser may drop out because the grid is fine. :func:`with_far_risers` adds the gap, of any width,
  from a body that has nothing but riser zones to the nearest one with a zone to feed, and from a
  body with nothing but unfed zones to the nearest one with a riser zone. The first only where no
  such body is near, the second only where nothing is. There is no limit on the width: whether a
  body is meant as the riser of another one cannot be told from their distance, so the distance is
  given and the engineer decides. A body with both a riser zone and another zone looks like a
  casting with its own riser, so its gap to a fed casting is given only when the two are near.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import product
from typing import TYPE_CHECKING, Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.mesh.alignment import coordinate_band_voxels
from mrfoundry.mesh.near_bodies import nearest_bodies
from mrfoundry.mesh.surface_distance import nearest_triangle

if TYPE_CHECKING:
    from mrfoundry.analysis.edt_field import DistanceField
    from mrfoundry.mesh.near_bodies import NearBodies

__all__ = [
    "Contacts",
    "KeptApartBody",
    "RiserGap",
    "RouteGap",
    "body_of_cells",
    "find_contacts",
    "joined_by_contacts",
    "kept_apart_neighbors",
    "mesh_bodies",
    "riser_gaps",
    "route_gaps",
    "with_far_risers",
    "zone_nearest",
]


Cell = tuple[int, int, int]

_HALF_OFFSETS: Final = tuple(o for o in product((-1, 0, 1), repeat=3) if o > (0, 0, 0))
"""One of the two directions between every two voxels that share a face, an edge or a corner, as the
necks of :mod:`.hot_spots`."""

_VOXELS_AT_ONCE: Final = 1_000_000
"""Voxels whose bodies are looked up at once: a software limit on memory use."""

_UNKNOWN: Final = -2
"""Marks a voxel whose body :func:`_body_of_box` leaves open."""

_IN_NO_BOX: Final = -3
"""Marks a voxel in no bounding box so far, inside that function."""


@dataclass(frozen=True)
class RouteGap:
    """A gap between two separate bodies that the voxel grid joined, on a feeding route.

    Attributes:
        zones: The zone the gap runs through, or the two zones at whose neck it lies, the one
            farther from the riser first.
        gap_m: The gap between the two bodies, as in :mod:`mrfoundry.mesh.near_bodies`.
        place_m: Where the route crosses it: halfway between the centers of two voxels.
        bodies: The labels of the two bodies in the mesh, the lower one first.
    """

    zones: tuple[int, ...]
    gap_m: float
    place_m: tuple[float, float, float]
    bodies: tuple[int, int]

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {"zones": list(self.zones), "gap_m": self.gap_m, "place_m": list(self.place_m)}


@dataclass(frozen=True)
class RiserGap:
    """A gap between two separate bodies at riser zones, which no route names.

    Attributes:
        zones: The riser zone the gap runs through, or the zone on each of its two sides. When the
            grid joined the bodies, one of the two is a riser zone. When it kept them apart, a
            riser zone lies in the same piece as one of them.
        joined: Whether the voxel grid joined the two bodies there. If not, it keeps them apart.
        gap_m: The gap between the two bodies, as in :mod:`mrfoundry.mesh.near_bodies`.
        place_m: Where the gap is.
    """

    zones: tuple[int, ...]
    joined: bool
    gap_m: float
    place_m: tuple[float, float, float]

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "zones": list(self.zones),
            "joined": self.joined,
            "gap_m": self.gap_m,
            "place_m": list(self.place_m),
        }


@dataclass(frozen=True)
class KeptApartBody:
    """A body next to that of a zone without a riser, which the voxel grid keeps apart from it.

    Attributes:
        zone: The zone of that body nearest to the gap, of its riser zones if it has some.
        has_riser: Whether ``zone`` is a riser zone.
        gap_m: The gap between the two bodies, as in :mod:`mrfoundry.mesh.near_bodies`.
        place_m: Where the gap is.
        bodies: The labels of the two bodies in the mesh. ``zone`` can lie in another body, one
            that the grid joins to the near one.
    """

    zone: int
    has_riser: bool
    gap_m: float
    place_m: tuple[float, float, float]
    bodies: tuple[int, int]

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "zone": self.zone,
            "has_riser": self.has_riser,
            "gap_m": self.gap_m,
            "place_m": list(self.place_m),
        }


def mesh_bodies(field: DistanceField) -> NDArray[np.int64] | None:
    """The body of every triangle of the mesh of ``field``; ``None`` when it has no watertight mesh
    or that mesh is one body."""
    mesh = field.surface_mesh
    if mesh is None or not mesh.is_watertight:
        return None
    body_of_face = separate_bodies(mesh)
    return body_of_face if body_of_face.any() else None


def _body_of(
    field: DistanceField, body_of_face: NDArray[np.int64], index: NDArray[np.int64]
) -> NDArray[np.int64]:
    """The body in which each voxel of the solid lies (module docstring), of rows of indices."""
    body: NDArray[np.int64] = np.empty(len(index), dtype=np.int64)
    for start in range(0, len(index), _VOXELS_AT_ONCE):
        rows = slice(start, start + _VOXELS_AT_ONCE)
        if field.triangle is not None:
            triangle = field.triangle[tuple(index[rows].T)].astype(np.int64)
        else:
            assert field.surface_mesh is not None  # it gave body_of_face
            centers_m = [field.grid.centers_m(axis)[index[rows, axis]] for axis in range(3)]
            triangle = nearest_triangle(field.surface_mesh, np.column_stack(centers_m))
        body[rows] = body_of_face[triangle]
    return body


def _body_of_box(field: DistanceField, body_of_face: NDArray[np.int64]) -> NDArray[np.int32]:
    """The only body whose bounding box holds the center of each voxel, else :data:`_UNKNOWN`.

    A voxel of the solid lies in that body, and no surface point of a body that touches it nowhere
    is nearer than its own. This saves the search for the nearest triangle, most of the time where
    many bodies stand on one.

    The boxes are wider by twice the coordinate band
    (:func:`~mrfoundry.mesh.alignment.coordinate_band_voxels`): the center of a voxel of the solid
    can lie outside its body by the shift at which :mod:`mrfoundry.mesh.voxelization` samples it,
    less than two bands, and then the box of another body alone could hold it.
    """
    mesh = field.surface_mesh
    assert mesh is not None  # it gave body_of_face
    count = int(body_of_face.max()) + 1
    corners_m = mesh.vertices_m[mesh.faces]
    low_m, high_m = np.full((count, 3), np.inf), np.full((count, 3), -np.inf)
    np.minimum.at(low_m, body_of_face, corners_m.min(axis=1))
    np.maximum.at(high_m, body_of_face, corners_m.max(axis=1))
    centers_m = [field.grid.centers_m(axis) for axis in range(3)]
    spacing_m = np.asarray(field.grid.spacing_m)
    largest_m = max(float(np.abs(mesh.vertices_m).max()), *(np.abs(c).max() for c in centers_m))
    margin_m = 2.0 * coordinate_band_voxels(largest_m, spacing_m) * spacing_m
    low_m, high_m = low_m - margin_m, high_m + margin_m
    body = np.full(field.grid.shape, _IN_NO_BOX, dtype=np.int32)
    for one in range(count):
        part = body[
            tuple(
                slice(
                    int(np.searchsorted(centers, low_m[one, axis], side="left")),
                    int(np.searchsorted(centers, high_m[one, axis], side="right")),
                )
                for axis, centers in enumerate(centers_m)
            )
        ]
        part[...] = np.where(part == _IN_NO_BOX, one, _UNKNOWN)
    body[body == _IN_NO_BOX] = _UNKNOWN
    return body


def body_of_cells(
    field: DistanceField, body_of_face: NDArray[np.int64], cells: Sequence[Cell]
) -> list[int]:
    """The body in which each of these voxels of the solid lies (module docstring)."""
    index = np.array(cells, dtype=np.int64).reshape(-1, 3)
    return [int(body) for body in _body_of(field, body_of_face, index)]


@dataclass(frozen=True)
class Contacts:
    """The links between neighboring voxels of the solid that lie in different bodies.

    Attributes:
        body: The body of every voxel, -1 outside the solid.
        first: Index of one voxel of each link, shape ``(n, 3)``.
        second: That of the other one.
        width_m: The smaller distance of the two.
    """

    body: NDArray[np.int32]
    first: NDArray[np.int64]
    second: NDArray[np.int64]
    width_m: NDArray[np.float64]

    def bodies_of(self, link: int) -> tuple[int, int]:
        """The two bodies of a link, the lower one first."""
        one, other = (int(self.body[tuple(end[link])]) for end in (self.first, self.second))
        return min(one, other), max(one, other)

    def place_m(self, field: DistanceField, link: int) -> tuple[float, float, float]:
        """The point halfway between the centers of the two voxels of a link."""
        x, y, z = (
            0.5 * float(centers[self.first[link, axis]] + centers[self.second[link, axis]])
            for axis, centers in enumerate(field.grid.centers_m(a) for a in range(3))
        )
        return x, y, z

    def widest(self, field: DistanceField, links: NDArray[np.int64]) -> int:
        """The widest of these links; of equally wide ones the one nearest to their middle."""
        links = links[self.width_m[links] == self.width_m[links].max()]
        middle = 0.5 * (self.first[links] + self.second[links]) * np.asarray(field.grid.spacing_m)
        away = np.sum((middle - middle.mean(axis=0)) ** 2, axis=1)
        return int(links[int(np.argmin(away))])


def find_contacts(
    field: DistanceField,
    body_of_face: NDArray[np.int64],
    pairs: Sequence[NearBodies],
    zones: NDArray[np.integer[Any]],
    touching: Iterable[tuple[int, int]],
) -> Contacts | None:
    """The contacts of the bodies on the grid; ``None`` when it joins none of the pairs.

    Two bodies can touch only at edges or corners of voxels. Whether that joins them is decided by
    the hot spot analysis (:mod:`.hot_spots`, "Bodies"), so a link counts when its two voxels lie in
    one zone, or in two of the pairs ``touching`` between which that analysis found a neck.

    Args:
        field: The distance field with its mesh.
        body_of_face: From :func:`mesh_bodies`.
        pairs: The near bodies.
        zones: The zone of every voxel.
        touching: The pairs of zones with a neck between them, the lower one first.
    """
    # Bodies become one by voxels that share a face, or by way of others that do.
    if not any(pair.voxel_faces for pair in pairs):
        return None
    body = _body_of_box(field, body_of_face)
    body[~field.grid.mask] = -1
    unknown = np.argwhere(body == _UNKNOWN)
    body[tuple(unknown.T)] = _body_of(field, body_of_face, unknown)
    first, second = [np.empty((0, 3), dtype=np.int64)], [np.empty((0, 3), dtype=np.int64)]
    count = int(body_of_face.max()) + 1
    zone_count = int(zones.max()) + 1
    known = np.array([low * count + high for low, high in (p.bodies for p in pairs)])
    necks = np.array([a * zone_count + b for a, b in touching], dtype=np.int64)
    for offset in _HALF_OFFSETS:
        here = tuple(
            slice(max(0, -d), n - max(0, d)) for d, n in zip(offset, body.shape, strict=True)
        )
        there = tuple(
            slice(max(0, d), n - max(0, -d)) for d, n in zip(offset, body.shape, strict=True)
        )
        one, other = body[here], body[there]
        index = np.argwhere((one != other) & (one >= 0) & (other >= 0))
        a, b = (part[tuple(index.T)].astype(np.int64) for part in (one, other))
        s, t = (zones[part][tuple(index.T)].astype(np.int64) for part in (here, there))
        joined = (s == t) | np.isin(np.minimum(s, t) * zone_count + np.maximum(s, t), necks)
        index = index[joined & np.isin(np.minimum(a, b) * count + np.maximum(a, b), known)]
        first.append(index + np.array([part.start for part in here], dtype=np.int64))
        second.append(index + np.array([part.start for part in there], dtype=np.int64))
    ends = np.concatenate(first), np.concatenate(second)
    width_m = np.minimum(*(field.values_m[tuple(end.T)] for end in ends)).astype(np.float64)
    return Contacts(body, *ends, width_m)


def joined_by_contacts(pairs: Sequence[NearBodies], contacts: Contacts) -> tuple[NearBodies, ...]:
    """The pairs, with those that have a contact marked as joined.

    :mod:`mrfoundry.mesh.near_bodies` looks at voxels that share a face. The hot spot analysis can
    join two bodies by way of a third one whose voxels hang together only at edges.
    """
    ends = [contacts.body[tuple(part.T)] for part in (contacts.first, contacts.second)]
    met = set(zip(np.minimum(*ends).tolist(), np.maximum(*ends).tolist(), strict=True))
    return tuple(
        pair if pair.joined or pair.bodies not in met else replace(pair, joined_through_others=True)
        for pair in pairs
    )


def _pieces(
    body: NDArray[np.int32], wide: NDArray[np.bool_], wanted: Collection[int]
) -> dict[int, tuple[tuple[slice, ...], NDArray[np.int32]]]:
    """For each wanted body its box and, there, the pieces of its part in ``wide``: 1, 2, ... and 0
    elsewhere."""
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    boxes = ndimage.find_objects(body + 1)
    found = {}
    for one in sorted(wanted):
        box = boxes[one]
        inside = (body[box] == one) & wide[box]
        found[one] = box, ndimage.label(inside, structure=np.ones((3, 3, 3)), output=np.int32)[0]
    return found


def _crossings(
    field: DistanceField,
    contacts: Contacts,
    links: NDArray[np.int64],
    box: tuple[slice, ...],
    wide: NDArray[np.bool_],
    start: Cell,
    end: Cell,
) -> list[int]:
    """The links on the way through ``wide`` between two of its voxels with the fewest of them, in
    order; empty when there is a way without one. ``wide`` is a part ``box`` of the grid in which
    the two voxels hang together, and ``links`` are the links between its voxels."""
    low = np.array([part.start for part in box], dtype=np.int64)
    ends = [part[links] - low for part in (contacts.first, contacts.second)]
    body = contacts.body[box]
    first, last = (tuple((np.array(cell) - low).tolist()) for cell in (start, end))
    wanted = {int(body[first]), int(body[last])}
    for part in ends:
        wanted.update(np.unique(body[tuple(part.T)]).tolist())
    pieces = _pieces(body, wide, wanted)

    def piece(cell: Sequence[int]) -> tuple[int, int]:
        one = int(body[tuple(cell)])
        around, label = pieces[one]
        return one, int(label[tuple(c - part.start for c, part in zip(cell, around, strict=True))])

    goal = piece(last)
    came: dict[tuple[int, int], tuple[tuple[int, int], int] | None] = {piece(first): None}
    if goal in came:
        return []
    between: dict[tuple[int, int], dict[tuple[int, int], list[int]]] = {}
    for link, one, other in zip(
        links.tolist(), *(map(piece, part.tolist()) for part in ends), strict=True
    ):
        between.setdefault(one, {}).setdefault(other, []).append(link)
        between.setdefault(other, {}).setdefault(one, []).append(link)
    queue = deque(came)
    while queue and goal not in came:
        here = queue.popleft()
        for there, ways in sorted(between.get(here, {}).items()):
            if there not in came:
                came[there] = here, contacts.widest(field, np.array(ways, dtype=np.int64))
                queue.append(there)
    if goal not in came:  # only with a mesh that is not that of the field: nothing is known
        return []
    way: list[int] = []
    step = came[goal]
    while step is not None:
        way.append(step[1])
        step = came[step[0]]
    return way[::-1]


def _around(one: tuple[slice, ...], other: tuple[slice, ...]) -> tuple[slice, ...]:
    """The box around two boxes."""
    return tuple(
        slice(min(a.start, b.start), max(a.stop, b.stop)) for a, b in zip(one, other, strict=True)
    )


def route_gaps(
    field: DistanceField,
    zones: NDArray[np.integer[Any]],
    pairs: Sequence[NearBodies],
    contacts: Contacts,
    parent: Mapping[int, int],
    ways: Mapping[int, tuple[Cell, Cell, float]],
) -> dict[int, tuple[RouteGap, ...]]:
    """The gaps between the hot spot of a fed zone and that of the next zone on its route (module
    docstring), for the zones that have one.

    Args:
        field: The distance field with its mesh.
        zones: The zone of every voxel.
        pairs: The near bodies.
        contacts: From :func:`find_contacts`.
        parent: The next zone on the route of every fed zone.
        ways: For every fed zone the voxels of the two hot spots and the radius of the neck
            between them.
    """
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    boxes = ndimage.find_objects(zones)
    whole = tuple(slice(0, size) for size in zones.shape)
    gap_of = {pair.bodies: pair.gap_m for pair in pairs}
    found: dict[int, tuple[RouteGap, ...]] = {}
    link_zones = [zones[tuple(part.T)] for part in (contacts.first, contacts.second)]
    for far, (start, end, radius_m) in ways.items():
        # The two zones alone hang together at this radius: it is that of the neck between them. So
        # without a contact among their voxels there is a way through metal, and the grid need not
        # be searched.
        wide_enough = contacts.width_m >= radius_m
        within = np.flatnonzero(np.isin(link_zones, (far, parent[far])).all(axis=0) & wide_enough)
        if not len(within):
            continue
        box = _around(boxes[far - 1], boxes[parent[far] - 1])
        wide = field.values_m[box] >= radius_m
        wide &= (zones[box] == far) | (zones[box] == parent[far])
        links = _crossings(field, contacts, within, box, wide, start, end)
        if links and contacts.body[start] == contacts.body[end]:
            # A way through a third zone can be just as wide and stay in the one body.
            wide = field.values_m >= radius_m
            every = np.flatnonzero(wide_enough)
            if not _crossings(field, contacts, every, whole, wide, start, end):
                continue
        gaps = []
        for link in links:
            sides = {int(zones[tuple(part[link])]) for part in (contacts.first, contacts.second)}
            bodies = contacts.bodies_of(link)
            where = tuple(sorted(sides, key=lambda zone: (zone != far, zone)))
            gaps.append(RouteGap(where, gap_of[bodies], contacts.place_m(field, link), bodies))
        if gaps:
            found[far] = tuple(gaps)
    return found


def zone_nearest(
    field: DistanceField,
    zones: NDArray[np.integer[Any]],
    wanted: Collection[int],
    place_m: tuple[float, float, float],
) -> int:
    """The one of these zones with the voxel center nearest to a place."""
    if len(wanted) == 1:
        return next(iter(wanted))
    centers_m = [field.grid.centers_m(axis) for axis in range(3)]
    middle = [int(np.argmin(np.abs(c - p))) for c, p in zip(centers_m, place_m, strict=True)]
    reach = 1
    while True:
        # Most gaps are narrow, so the zones at them are found in the first small boxes.
        box = tuple(slice(max(0, m - reach), m + reach + 1) for m in middle)
        index = np.argwhere(np.isin(zones[box], sorted(wanted)))
        if len(index):
            break
        assert reach < max(zones.shape)  # every zone has voxels
        reach *= 2
    # A voxel outside the box can be nearer than one in its corner, by up to the diagonal.
    corner_m = math.hypot(*((reach + 1) * edge_m for edge_m in field.grid.spacing_m))
    box = tuple(
        slice(max(0, m - more), m + more + 1)
        for m, more in zip(
            middle, (math.ceil(corner_m / edge) + 1 for edge in field.grid.spacing_m), strict=True
        )
    )
    index = np.argwhere(np.isin(zones[box], sorted(wanted)))
    offsets_m = [
        c[part][index[:, axis]] - place_m[axis]
        for axis, (c, part) in enumerate(zip(centers_m, box, strict=True))
    ]
    away = np.sum(np.square(offsets_m), axis=0)
    label = zones[box][tuple(index.T)]
    return int(label[np.lexsort((label, away))[0]])


def _groups(
    pairs: Sequence[NearBodies], body_of_zone: Sequence[int]
) -> tuple[NDArray[np.int64], dict[int, list[int]]]:
    """The group of each body, of bodies that the grid joins, and the zones of each group."""
    group = np.arange(1 + max((*body_of_zone, *(max(pair.bodies) for pair in pairs)), default=0))
    for pair in pairs:
        if pair.joined:
            first, second = group[list(pair.bodies)]
            group[group == second] = first
    zones_of: dict[int, list[int]] = {}
    for zone, body in enumerate(body_of_zone, start=1):
        zones_of.setdefault(int(group[body]), []).append(zone)
    return group, zones_of


def with_far_risers(
    field: DistanceField,
    body_of_face: NDArray[np.int64],
    pairs: Sequence[NearBodies],
    body_of_zone: Sequence[int],
    risers: Collection[int],
) -> tuple[NearBodies, ...]:
    """The pairs, and those of the risers that stand farther from the casting (module docstring).

    Args:
        field: The distance field with its mesh.
        body_of_face: From :func:`mesh_bodies`.
        pairs: The near bodies, with those that the grid joins marked.
        body_of_zone: The body of the hot spot of the zones 1, 2, ...
        risers: The riser zones.
    """
    group, zones_of = _groups(pairs, body_of_zone)
    bodies_of: dict[int, set[int]] = {}
    for body in body_of_zone:
        bodies_of.setdefault(int(group[body]), set()).add(body)
    for pair in pairs:
        for body in pair.bodies:
            if int(group[body]) in bodies_of:
                bodies_of[int(group[body])].add(body)
    fed = {piece for piece, zones in zones_of.items() if any(zone in risers for zone in zones)}
    to_feed = {piece for piece, zones in zones_of.items() if any(z not in risers for z in zones)}
    apart = {frozenset(int(group[body]) for body in pair.bodies) for pair in pairs}
    # A body too thin for a voxel has no zone.
    apart = {two for two in apart if len(two) == 2 and two <= zones_of.keys()}

    def nearest(sources: Iterable[int], targets: Collection[int]) -> tuple[NearBodies, ...]:
        """From each of these pieces, the narrowest gap to one of the others."""
        others = set().union(*(bodies_of[piece] for piece in targets))
        wanted = [(bodies_of[piece], others) for piece in sorted(sources)] if others else []
        assert field.surface_mesh is not None  # it gave body_of_face
        return nearest_bodies(field.surface_mesh, field.grid, body_of_face, wanted)

    risers_alone = (
        piece
        for piece in fed - to_feed
        if not any(frozenset((piece, other)) in apart for other in to_feed)
    )
    far = nearest(risers_alone, to_feed)
    apart |= {frozenset(int(group[body]) for body in pair.bodies) for pair in far}
    far += nearest((p for p in to_feed - fed if not any(p in two for two in apart)), fed)
    return (*pairs, *far)


def kept_apart_neighbors(
    pairs: Sequence[NearBodies],
    body_of_zone: Sequence[int],
    unfed: Iterable[int],
    risers: Collection[int],
    nearest: Callable[[Collection[int], tuple[float, float, float]], int],
    fed: Iterable[int] = (),
) -> dict[int, KeptApartBody]:
    """For the zones that have one, the body that the grid keeps apart from theirs.

    An unfed zone waits for any riser, so it gets the nearest one to its piece. A fed zone gets only
    a riser that stands at the zone itself, the one of its piece nearest to the gap: a riser over
    another part of the casting is no reason not to pad a neck here.

    Args:
        pairs: The near bodies, and the far ones of :func:`with_far_risers`.
        body_of_zone: The body of the hot spot of the zones 1, 2, ...
        unfed: The zones without a route.
        risers: The riser zones.
        nearest: Which of some zones is nearest to a place (:func:`zone_nearest`).
        fed: The zones with a route that ask for a riser.
    """
    group, zones_of = _groups(pairs, body_of_zone)
    found: dict[int, KeptApartBody] = {}
    fed = set(fed)
    at_gap: dict[tuple[int, NearBodies, bool], int] = {}

    def zone_at(piece: int, pair: NearBodies, wanted: Collection[int], risers_only: bool) -> int:
        """The zone of a piece at the gap of a pair, looked up once for all zones that ask."""
        key = (piece, pair, risers_only)
        if key not in at_gap:
            at_gap[key] = nearest(wanted, pair.place_m)
        return at_gap[key]

    for zone in (*unfed, *sorted(fed)):
        own = int(group[body_of_zone[zone - 1]])
        near: list[KeptApartBody] = []
        for pair in pairs:
            first, second = (int(group[body]) for body in pair.bodies)
            if first == second or own not in (first, second):
                continue
            # A body too thin for a voxel has no zone.
            other_piece = second if first == own else first
            others = zones_of.get(other_piece)
            if others:
                carriers = [other for other in others if other in risers]
                if zone in fed and not (
                    carriers and zone_at(own, pair, zones_of[own], False) == zone
                ):
                    continue
                named = zone_at(other_piece, pair, carriers or others, True)
                near.append(
                    KeptApartBody(named, named in risers, pair.gap_m, pair.place_m, pair.bodies)
                )
        if near:
            found[zone] = min(near, key=lambda body: (not body.has_riser, body.gap_m, body.zone))
    return found


def riser_gaps(
    field: DistanceField,
    zones: NDArray[np.integer[Any]],
    pairs: Sequence[NearBodies],
    contacts: Contacts | None,
    body_of_zone: Sequence[int],
    risers: Collection[int],
    named: Collection[tuple[int, int]],
) -> tuple[RiserGap, ...]:
    """The gaps at riser zones that no route and no unfed zone names, by their zones.

    Args:
        field: The distance field with its mesh.
        zones: The zone of every voxel.
        pairs: The near bodies.
        contacts: From :func:`find_contacts`.
        body_of_zone: The body of the hot spot of the zones 1, 2, ...
        risers: The riser zones.
        named: The pairs of bodies whose gap has a warning already.
    """
    found = []
    if contacts is not None:
        sides = [zones[tuple(part.T)] for part in (contacts.first, contacts.second)]
        links = np.flatnonzero(np.isin(sides, sorted(risers)).any(axis=0))
        ends = np.array(
            [contacts.body[tuple(p[links].T)] for p in (contacts.first, contacts.second)]
        )
        low, high = ends.min(axis=0), ends.max(axis=0)
        for pair in pairs:
            own = links[(low == pair.bodies[0]) & (high == pair.bodies[1])]
            if len(own) and pair.bodies not in named:
                link = contacts.widest(field, own)
                where = tuple(sorted({int(side[link]) for side in sides}))
                place_m = contacts.place_m(field, link)
                found.append(RiserGap(where, True, pair.gap_m, place_m))
    group, zones_of = _groups(pairs, body_of_zone)
    for pair in pairs:
        pieces = [int(group[body]) for body in pair.bodies]
        apart = pieces[0] != pieces[1] and all(piece in zones_of for piece in pieces)
        if not apart or pair.bodies in named:
            continue
        if any(zone in risers for piece in pieces for zone in zones_of[piece]):
            at_gap = [zone_nearest(field, zones, zones_of[p], pair.place_m) for p in pieces]
            found.append(RiserGap(tuple(sorted(at_gap)), False, pair.gap_m, pair.place_m))
    return tuple(sorted(found, key=lambda gap: (gap.zones, gap.gap_m, gap.place_m)))
