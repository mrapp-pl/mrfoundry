"""Where each body of a solidification result froze last.

:func:`find_last_places` gives for each metal body the voxel with its latest solidification time.
The fields of a results file do not say which voxel belongs to which body: risers of one material
share a material ID (``docs/solidification-results-format.md``). But the record of the workflow has
the time at which each body was solid, and that is the exact maximum of ``solidification_time_s``
over the voxels of the body. So the last place of a body is a voxel of its kind of metal with
exactly this time.

**Places.** Voxels with that time that touch each other, also at an edge or a corner, are one place:
the middle of a part with an even number of voxels across is two, four or eight of them. The voxel
nearest to their center stands for the place. A symmetric body can have several places. Rounding can
make their times differ in the last digit, so times that agree to :data:`_SAME_TIME_RTOL` count as
one.

**Which body.** A voxel with this time can also belong to another body of the same kind that was
solid at the same time or later, or not at all. It cannot belong to one that was solid earlier. A
single place is certain, because the body has a voxel of it, unless another body with the same time
shares it: two equal risers that touch. Bodies with one time get different places as far as there
are enough. Which is whose is not known, and two of them can lie in one body.

This is only where the calculated times are latest. It says nothing about porosity. The module has
no Qt and no texts for the user.
"""

from __future__ import annotations

import enum
import math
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

_SAME_TIME_RTOL: Final = 1e-9
"""Times that differ by less than this share are equal but for rounding. It is far above the
rounding of a run and far below the difference between two neighboring voxels."""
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
        body_certain: whether the place is known to be in this body, and all others as well.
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
    taken: set[Cell] = set()
    found = []
    for body in bodies:
        name, category = body["name"], MaterialCategory(body["category"])
        time_s = body["last_solidification_time_s"]
        if time_s is None:
            reason = NoPlace.NOT_SOLID if body["volume_m3"] > 0.0 else NoPlace.NO_VOXEL
            found.append(BodyLastPlace(name, category, None, no_place=reason))
            continue
        if category not in fields:
            indices = np.flatnonzero(masks[category])
            fields[category] = indices, times_s.ravel()[indices]
        cells = _places(*fields[category], time_s, times_s.shape)
        if not cells:
            found.append(BodyLastPlace(name, category, time_s, no_place=NoPlace.NOT_FOUND))
            continue
        cell = next((cell for cell in cells if cell not in taken), cells[0])
        taken.add(cell)
        rivals = [
            other
            for other in bodies
            if other is not body and _has_time(other, category, time_s, last=len(cells) == 1)
        ]
        found.append(
            BodyLastPlace(
                name,
                category,
                time_s,
                cell=cell,
                place_count=len(cells),
                body_certain=not rivals,
            )
        )
    return tuple(found)


def _has_time(
    body: Mapping[str, Any], category: MaterialCategory, time_s: float, *, last: bool
) -> bool:
    """Whether ``body`` can have a voxel of ``category`` that became solid at ``time_s``.

    With ``last`` only its last voxel counts. Otherwise a body that was solid later, or not at all,
    can have one too.
    """
    if MaterialCategory(body["category"]) is not category or not body["volume_m3"] > 0.0:
        return False
    last_s = body["last_solidification_time_s"]
    if last_s is None:
        return not last
    return math.isclose(last_s, time_s, rel_tol=_SAME_TIME_RTOL) or (not last and last_s > time_s)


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
    cells = _places(indices, values_s, last_s, times_s.shape)
    return BodyLastPlace(None, None, last_s, cell=cells[0], place_count=len(cells))


def _places(
    indices: NDArray[np.intp], values_s: NDArray[np.float64], time_s: float, shape: tuple[int, ...]
) -> list[Cell]:
    """One voxel for each group of touching voxels that became solid at ``time_s``.

    Groups with a voxel of exactly this time come first. There is none if no voxel has it exactly.
    """
    near = np.abs(values_s - time_s) <= _SAME_TIME_RTOL * time_s  # False for NaN
    flat, exact = indices[near], values_s[near] == time_s
    voxels = np.stack(np.unravel_index(flat, shape), axis=1).tolist()
    left = {(x, y, z): bool(same) for (x, y, z), same in zip(voxels, exact, strict=True)}
    first_cells: list[Cell] = []
    other_cells: list[Cell] = []
    while left:
        first = next(iter(left))
        has_exact = left.pop(first)
        group = [first]
        for x, y, z in group:  # it grows while it is read
            for dx, dy, dz in _NEIGHBORS:
                beside = (x + dx, y + dy, z + dz)
                if beside in left:
                    has_exact |= left.pop(beside)
                    group.append(beside)
        offsets = np.asarray(group) - np.mean(group, axis=0)
        cell = group[int(np.argmin((offsets**2).sum(axis=1)))]
        (first_cells if has_exact else other_cells).append(cell)
    return first_cells + other_cells if first_cells else []
