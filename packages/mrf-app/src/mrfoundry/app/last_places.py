"""Where each body of a solidification result froze last.

:func:`find_last_places` gives for each metal body the voxel with its latest solidification time.
The fields of a results file do not say which voxel belongs to which body: risers of one material
share a material ID (``docs/solidification-results-format.md``). But the record of the workflow has
the time at which each body was solid, and that is the exact maximum of ``solidification_time_s``
over the voxels of the body. So the last place of a body is a voxel of its kind of metal with
exactly this time.

**Places.** Voxels with that time that touch each other, also at an edge or a corner, are one place:
the middle of a part with an even number of voxels across is two, four or eight of them. The voxel
nearest to their center stands for the place. A symmetric body can have several places.

**Which body.** A voxel with this time can also belong to another body of the same kind that was
solid at the same time or later, or not at all. It cannot belong to one that was solid earlier. A
single place is certain, because the body has a voxel of it. Two bodies with one time get different
places as far as there are enough, but which is whose is not known.

This is only where the calculated times are latest. It says nothing about porosity. The module has
no Qt and no texts for the user.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import product
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh import MaterialCategory

__all__ = ["BodyLastPlace", "Cell", "NoPlace", "find_last_places"]

type Cell = tuple[int, int, int]
"""The indices of a voxel along x, y and z."""

_NEIGHBORS: Final = tuple(step for step in product((-1, 0, 1), repeat=3) if any(step))


class NoPlace(enum.Enum):
    """Why a body has no last place."""

    NOT_SOLID = enum.auto()
    """Part of it was not solid at the end of the run."""
    NO_VOXEL = enum.auto()
    """It has no voxel."""
    NOT_FOUND = enum.auto()
    """No voxel of the file has its time: the record and the field of the file disagree."""


@dataclass(frozen=True)
class BodyLastPlace:
    """The last place to freeze of one body, or of all metal when the bodies are not known.

    Attributes:
        name: name of the body; ``None`` for all metal.
        category: kind of the body; ``None`` for all metal.
        time_s: when its last voxel became solid; ``None`` when it was not solid or has no voxel.
        cell: the voxel that stands for the place; ``None`` without a place.
        place_count: number of places with this time in this kind of metal.
        body_certain: whether all these places are known to be in this body.
        no_place: why there is no place; ``None`` with one.
    """

    name: str | None
    category: MaterialCategory | None
    time_s: float | None
    cell: Cell | None = None
    place_count: int = 0
    body_certain: bool = True
    no_place: NoPlace | None = None


def find_last_places(
    times_s: NDArray[np.float64],
    masks: Mapping[MaterialCategory, NDArray[np.bool_]],
    bodies: Sequence[Mapping[str, Any]] | None,
) -> tuple[BodyLastPlace, ...]:
    """The last place of each body, in the order of ``bodies``.

    Args:
        times_s: when each voxel became solid; NaN for metal that was not solid at the end.
        masks: the voxels of each kind of metal, in the shape of ``times_s``.
        bodies: ``bodies`` of the workflow record of a results file. ``None`` when it is not known;
            the result is then one entry for all metal.
    """
    if bodies is None:
        return (_of_all_metal(times_s, masks),)
    # The voxels of one kind and their times are looked up once, not for each of its bodies.
    fields: dict[MaterialCategory, tuple[NDArray[np.intp], NDArray[np.float64]]] = {}
    places: dict[tuple[MaterialCategory, float], list[Cell]] = {}
    taken: dict[tuple[MaterialCategory, float], int] = {}
    found = []
    for body in bodies:
        name, category = body["name"], MaterialCategory(body["category"])
        time_s = body["last_solidification_time_s"]
        if time_s is None:
            reason = NoPlace.NOT_SOLID if body["volume_m3"] > 0.0 else NoPlace.NO_VOXEL
            found.append(BodyLastPlace(name, category, None, no_place=reason))
            continue
        key = (category, time_s)
        if key not in places:
            if category not in fields:
                indices = np.flatnonzero(masks[category])
                fields[category] = indices, times_s.ravel()[indices]
            indices, values_s = fields[category]
            places[key] = _places(indices[values_s == time_s], times_s.shape)
        cells = places[key]
        if not cells:
            found.append(BodyLastPlace(name, category, time_s, no_place=NoPlace.NOT_FOUND))
            continue
        number = taken.get(key, 0)
        taken[key] = number + 1
        found.append(
            BodyLastPlace(
                name,
                category,
                time_s,
                cell=cells[number % len(cells)],
                place_count=len(cells),
                body_certain=len(cells) == 1
                or not any(
                    _can_hold(other, category, time_s) for other in bodies if other is not body
                ),
            )
        )
    return tuple(found)


def _can_hold(body: Mapping[str, Any], category: MaterialCategory, time_s: float) -> bool:
    """Whether ``body`` can have a voxel of ``category`` that became solid at ``time_s``."""
    if MaterialCategory(body["category"]) is not category or not body["volume_m3"] > 0.0:
        return False
    last_s = body["last_solidification_time_s"]
    return last_s is None or last_s >= time_s


def _of_all_metal(
    times_s: NDArray[np.float64], masks: Mapping[MaterialCategory, NDArray[np.bool_]]
) -> BodyLastPlace:
    metal = np.zeros(times_s.shape, dtype=np.bool_)
    for mask in masks.values():
        metal |= mask
    indices = np.flatnonzero(metal)
    if not indices.size:
        return BodyLastPlace(None, None, None, no_place=NoPlace.NO_VOXEL)
    values_s = times_s.ravel()[indices]
    last_s = float(values_s.max())  # NaN if any is
    if np.isnan(last_s):
        return BodyLastPlace(None, None, None, no_place=NoPlace.NOT_SOLID)
    cells = _places(indices[values_s == last_s], times_s.shape)
    return BodyLastPlace(None, None, last_s, cell=cells[0], place_count=len(cells))


def _places(flat: NDArray[np.intp], shape: tuple[int, ...]) -> list[Cell]:
    """One voxel for each group of touching voxels among the voxels ``flat``."""
    voxels = np.stack(np.unravel_index(flat, shape), axis=1).tolist()
    left = {(int(x), int(y), int(z)): None for x, y, z in voxels}  # a dict keeps the order
    cells = []
    while left:
        first = next(iter(left))
        del left[first]
        group = [first]
        for x, y, z in group:  # it grows while it is read
            for dx, dy, dz in _NEIGHBORS:
                near = (x + dx, y + dy, z + dz)
                if near in left:
                    del left[near]
                    group.append(near)
        offsets = np.asarray(group) - np.mean(group, axis=0)
        cells.append(group[int(np.argmin((offsets**2).sum(axis=1)))])
    return cells
