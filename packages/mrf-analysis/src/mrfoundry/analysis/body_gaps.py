"""Feeding zones and the gaps between separate bodies of a surface mesh.

A riser drawn as a body of its own can stand a small gap away from the casting. The voxel grid then
either joins the two or keeps them apart (:mod:`mrfoundry.mesh.near_bodies`). A feeding route is
found on the grid, so it can lead across a gap that the grid joined, and a zone can be unfed only
because the grid kept its body apart from that of the riser (issue #2681). This module tells
:mod:`.feeding` about both. It changes no route and no number.

* **A gap on a route.** Every pair of bodies that the grid joined has a place on their contact, the
  center of a voxel face (:attr:`~mrfoundry.mesh.near_bodies.NearBodies.place_m`). When both voxels
  of that face lie in one zone, the gap runs through this zone; when they lie in two, it lies at the
  neck between them. The contact can reach into other zones than those at that place. So the way
  between two hot spots of a route is checked too: the two hot spots and the two voxels of the neck
  between them each lie in a body, that of the surface point nearest to their center
  (:func:`body_of_cells`), and where the body changes there is a gap.
* **A body kept apart.** :func:`kept_apart_neighbors` takes the pairs of :func:`near_bodies`, joins
  the bodies that the grid joins, and gives every unfed zone the nearest group of bodies that the
  grid kept apart from its own. One with a riser zone comes first.
* **A riser that does not touch.** A riser zone has no route, so nothing above speaks of a gap
  inside it, between two riser zones, or between a riser and a zone that is fed another way.
  :func:`riser_gaps` gives these, without the gaps that a route or an unfed zone names already.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.mesh.surface_distance import nearest_triangle

if TYPE_CHECKING:
    from mrfoundry.analysis.edt_field import DistanceField
    from mrfoundry.mesh.near_bodies import NearBodies

__all__ = [
    "KeptApartBody",
    "RiserGap",
    "RouteGap",
    "body_of_cells",
    "kept_apart_neighbors",
    "mesh_bodies",
    "riser_gaps",
    "route_gaps",
]


Cell = tuple[int, int, int]


@dataclass(frozen=True)
class RouteGap:
    """A gap between two separate bodies that the voxel grid joined, on a feeding route.

    Attributes:
        zones: The zone the gap runs through, or the two zones at whose neck it lies, the one
            farther from the riser first.
        gap_m: The gap between the two bodies, as in :mod:`mrfoundry.mesh.near_bodies`.
        place_m: A place on their contact on the grid.
    """

    zones: tuple[int, ...]
    gap_m: float
    place_m: tuple[float, float, float]

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {"zones": list(self.zones), "gap_m": self.gap_m, "place_m": list(self.place_m)}


@dataclass(frozen=True)
class RiserGap:
    """A gap between two separate bodies at riser zones, which no route names.

    Attributes:
        zones: The riser zone the gap runs through, or a zone on each of its two sides, of which
            at least one is a riser zone.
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
    """A body near that of an unfed zone, which the voxel grid keeps apart from it.

    Attributes:
        zone: A zone of that body: a riser zone if it has one, else the one with the largest hot
            spot.
        has_riser: Whether ``zone`` is a riser zone.
        gap_m: The gap between the two bodies, as in :mod:`mrfoundry.mesh.near_bodies`.
        place_m: Where the gap is.
    """

    zone: int
    has_riser: bool
    gap_m: float
    place_m: tuple[float, float, float]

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


def body_of_cells(
    field: DistanceField, body_of_face: NDArray[np.int64], cells: Iterable[Cell]
) -> dict[Cell, int]:
    """The body in which each voxel of the solid lies (module docstring)."""
    wanted = sorted(set(cells))
    if not wanted:
        return {}
    index = np.array(wanted, dtype=np.int64)
    if field.triangle is not None:
        triangle = field.triangle[tuple(index.T)].astype(np.int64)
    else:
        assert field.surface_mesh is not None  # it gave body_of_face
        centers_m = [field.grid.centers_m(axis)[index[:, axis]] for axis in range(3)]
        triangle = nearest_triangle(field.surface_mesh, np.column_stack(centers_m))
    return dict(zip(wanted, body_of_face[triangle].tolist(), strict=True))


def _cells_at(field: DistanceField, place_m: tuple[float, float, float]) -> tuple[Cell, Cell]:
    """The two voxels that share the face with the center ``place_m``."""
    grid = field.grid
    # In voxels: a whole number along the normal of the face, halfway between two along the others.
    at = (np.asarray(place_m) - np.asarray(grid.origin_m)) / np.asarray(grid.spacing_m)
    low, high = (np.floor(at + step).astype(np.int64).tolist() for step in (-0.25, 0.25))
    return (low[0], low[1], low[2]), (high[0], high[1], high[2])


def route_gaps(
    field: DistanceField,
    zones: NDArray[np.integer[Any]],
    pairs: Sequence[NearBodies],
    parent: Mapping[int, int],
    ways: Mapping[int, tuple[Cell, Cell, Cell, Cell]],
    body: Mapping[Cell, int],
) -> dict[tuple[int, ...], tuple[RouteGap, ...]]:
    """The gaps on the feeding routes, by the zone or the two zones they lie in (module docstring).

    Args:
        field: The distance field with its mesh.
        zones: The zone of every voxel.
        pairs: The near bodies.
        parent: The next zone on the route of every fed zone.
        ways: For every fed zone the four voxels on the way to the next one: its hot spot, its voxel
            of the neck, the one of the next zone, and the hot spot of that zone.
        body: The body of these voxels.
    """
    # Bodies joined only by way of others have no contact of their own.
    joined = [pair for pair in pairs if pair.voxel_faces]
    found: dict[tuple[int, ...], dict[NearBodies, None]] = {}

    def add(zones: tuple[int, ...], pair: NearBodies) -> None:
        found.setdefault(zones, {})[pair] = None

    for pair in joined:
        first, second = (int(zones[cell]) for cell in _cells_at(field, pair.place_m))
        if first == second:
            add((first,), pair)
        elif parent.get(second) == first:
            add((second, first), pair)
        else:
            add((first, second), pair)  # on a route, or between two zones that no route joins
    for far, way in ways.items():
        near = parent[far]
        for where, one, other in zip(
            ((far,), (far, near), (near,)), way[:-1], way[1:], strict=True
        ):
            if body[one] == body[other]:
                continue
            between = {body[one], body[other]}
            # Two bodies joined only by way of a third one are no pair: take one with either.
            meeting = [pair for pair in joined if between & set(pair.bodies)]
            if meeting:
                add(where, max(meeting, key=lambda pair: set(pair.bodies) == between))
    return {
        where: tuple(RouteGap(where, pair.gap_m, pair.place_m) for pair in here)
        for where, here in found.items()
    }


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


def kept_apart_neighbors(
    pairs: Sequence[NearBodies],
    body_of_zone: Sequence[int],
    unfed: Iterable[int],
    risers: Collection[int],
) -> dict[int, KeptApartBody]:
    """For the unfed zones that have one, the near body that the grid keeps apart from theirs.

    Args:
        pairs: The near bodies.
        body_of_zone: The body of the hot spot of the zones 1, 2, ...
        unfed: The zones without a route.
        risers: The riser zones.
    """
    group, zones_of = _groups(pairs, body_of_zone)
    found: dict[int, KeptApartBody] = {}
    for zone in unfed:
        own = int(group[body_of_zone[zone - 1]])
        near: list[KeptApartBody] = []
        for pair in pairs:
            first, second = (int(group[body]) for body in pair.bodies)
            if first == second or own not in (first, second):
                continue
            # A body too thin for a voxel has no zone.
            others = zones_of.get(second if first == own else first)
            if others:
                named = next((other for other in others if other in risers), others[0])
                near.append(KeptApartBody(named, named in risers, pair.gap_m, pair.place_m))
        if near:
            found[zone] = min(near, key=lambda body: (not body.has_riser, body.gap_m, body.zone))
    return found


def riser_gaps(
    pairs: Sequence[NearBodies],
    body_of_zone: Sequence[int],
    risers: Sequence[int],
    gaps_at: Mapping[tuple[int, ...], tuple[RouteGap, ...]],
    named: Collection[tuple[float, float, float]],
) -> tuple[RiserGap, ...]:
    """The gaps at riser zones that no route and no unfed zone names.

    Args:
        pairs: The near bodies.
        body_of_zone: The body of the hot spot of the zones 1, 2, ...
        risers: The riser zones, in rising order.
        gaps_at: From :func:`route_gaps`.
        named: The places of the gaps that have a warning already.
    """
    found = [
        RiserGap(tuple(sorted(zones)), True, gap.gap_m, gap.place_m)
        for zones, gaps in gaps_at.items()
        if set(zones) & set(risers)
        for gap in gaps
    ]
    group, zones_of = _groups(pairs, body_of_zone)
    for pair in pairs:
        sides = [int(group[body]) for body in pair.bodies]
        if sides[0] == sides[1] or not all(side in zones_of for side in sides):
            continue
        zones = tuple(
            # A riser zone first, then one of the body itself and not of one joined to it.
            min(zones_of[side], key=lambda z: (z not in risers, body_of_zone[z - 1] != body, z))
            for side, body in zip(sides, pair.bodies, strict=True)
        )
        if set(zones) & set(risers):
            found.append(RiserGap(tuple(sorted(zones)), False, pair.gap_m, pair.place_m))
    kept: dict[tuple[float, float, float], RiserGap] = {}
    for gap in sorted(found, key=lambda gap: (-len(gap.zones), gap.zones, gap.gap_m)):
        if gap.place_m not in named:
            kept.setdefault(gap.place_m, gap)
    return tuple(sorted(kept.values(), key=lambda gap: (gap.zones, gap.gap_m, gap.place_m)))
