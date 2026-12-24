"""Virtual thermocouples: the temperature at a point of the domain (ADR 0014).

The temperature is known at the cell centers. Between them it is interpolated linearly along
each axis (trilinearly), from the eight centers around the point. That holds only inside one
material: at a contact the temperature jumps, and a mean of metal and sand would belong to
neither. So when one of the eight cells has another material, or is outside the domain, the
point gets the value of the cell it lies in. Casting, riser and gating are one alloy and count
as one material.

Within half a cell of a side of the box there is no center beyond the point. Along that axis
the value of the last center is used, and the interpolation goes on along the other axes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import product

import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh import MaterialDomain
from mrfoundry.solid.conditions import Thermocouple

__all__ = ["Probe", "locate_probe"]

type FloatArray = NDArray[np.float64]


@dataclass(frozen=True, eq=False)
class Probe:
    """A thermocouple placed on the grid.

    Attributes:
        thermocouple: the point.
        cell: the cell it lies in.
        material: the material of that cell.
        interpolated: whether the value is interpolated; ``False`` where another material is
            near and the value of the cell is used.
    """

    thermocouple: Thermocouple
    cell: tuple[int, int, int]
    material: str
    interpolated: bool
    _cells: NDArray[np.intp]
    _weights: FloatArray

    def temperature_k(self, temperature_k: FloatArray) -> float:
        """The value at the point for the temperatures of all cells."""
        return float(np.dot(self._weights, temperature_k.reshape(-1)[self._cells]))


def locate_probe(thermocouple: Thermocouple, domain: MaterialDomain) -> Probe:
    """Place ``thermocouple`` on the grid of ``domain``.

    Raises:
        ValueError: if the point is outside the box or in a cell outside the domain.
    """
    cell: list[int] = []
    around: list[tuple[tuple[int, float], tuple[int, float]]] = []
    for axis, position in enumerate(thermocouple.position_m):
        count = domain.shape[axis]
        in_cells = (position - domain.origin_m[axis]) / domain.spacing_m[axis]
        if not 0.0 <= in_cells <= count:
            raise ValueError(
                f"thermocouple {thermocouple.name!r} at {thermocouple.position_m} m is outside "
                "the domain"
            )
        cell.append(min(math.floor(in_cells), count - 1))
        below = math.floor(in_cells - 0.5)  # the center below the point
        share = in_cells - 0.5 - below
        around.append(((max(below, 0), 1.0 - share), (min(below + 1, count - 1), share)))

    def material_at(index: tuple[int, ...]) -> str | None:
        number = int(domain.material_ids[index])
        return None if number == 0 else domain.table[number].material

    own = (cell[0], cell[1], cell[2])
    material = material_at(own)
    if material is None:
        raise ValueError(
            f"thermocouple {thermocouple.name!r} at {thermocouple.position_m} m lies in a cell "
            "that is not in the domain"
        )
    corners = [
        ((i, j, k), wi * wj * wk) for (i, wi), (j, wj), (k, wk) in product(*around) if wi * wj * wk
    ]
    interpolated = all(material_at(index) == material for index, _ in corners)
    if not interpolated:
        corners = [(own, 1.0)]
    return Probe(
        thermocouple=thermocouple,
        cell=own,
        material=material,
        interpolated=interpolated,
        _cells=np.array(
            [np.ravel_multi_index(index, domain.shape) for index, _ in corners], dtype=np.intp
        ),
        _weights=np.array([weight for _, weight in corners], dtype=np.float64),
    )
