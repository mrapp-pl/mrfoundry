"""Virtual thermocouples: the temperature at a point of the domain (ADR 0014).

The temperature is known at the cell centers. Between them it is interpolated linearly along
each axis (trilinearly), from the eight centers around the point. That holds only inside one
material: at a contact the temperature jumps, and a mean of metal and sand would belong to
neither. So when one of the eight cells has another material, or is outside the domain, the
point gets the value of the cell it lies in. Casting, riser and gating are one alloy and count
as one material.

Within half a cell of a side of the box there is no center beyond the point. Along that axis
the value of the last center is used, and the interpolation goes on along the other axes.

Points on a cell face
---------------------

A coordinate within the coordinate band of the grid
(:func:`~mrfoundry.mesh.alignment.coordinate_band_voxels`) of a cell face, a cell center or a side
of the box counts as lying on it. Otherwise rounding would decide between two cells, and the same
point of the same model would give another curve on another grid.

A point on a face belongs to all cells that meet there. If they have different materials, the
metal comes first, then chill and sleeve, then sand: the order in which bodies keep a cell
(:data:`~mrfoundry.mesh.material_domain.CATEGORY_PRIORITY`). So a thermocouple on the surface of
the casting shows the casting. The value is the mean of the cells of that material at the point,
and the run warns, because the temperature jumps there. Cells outside the domain do not count.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import product
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh import MaterialDomain
from mrfoundry.mesh.alignment import coordinate_band_voxels
from mrfoundry.mesh.material_domain import CATEGORY_PRIORITY
from mrfoundry.solid.conditions import Thermocouple

__all__ = ["THERMOCOUPLE_CONTACT_QUANTITY", "Probe", "contact_warnings", "locate_probe"]

THERMOCOUPLE_CONTACT_QUANTITY: Final = "thermocouple_on_contact"
"""Quantity of the warning that a thermocouple lies on the contact of two materials."""

type FloatArray = NDArray[np.float64]


@dataclass(frozen=True, eq=False)
class Probe:
    """A thermocouple placed on the grid.

    Attributes:
        thermocouple: the point.
        cell: the cell it lies in; on a face, the last of the cells whose material it shows.
        material: the material of that cell.
        interpolated: whether the value is interpolated; ``False`` where another material is
            near and the value of the cell is used, or on a face the mean of the cells there.
        other_materials: the other materials that meet at the point, if it lies on a contact.
    """

    thermocouple: Thermocouple
    cell: tuple[int, int, int]
    material: str
    interpolated: bool
    other_materials: tuple[str, ...]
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
    largest_m = max(
        max(abs(origin), abs(origin + count * spacing))
        for origin, count, spacing in zip(
            domain.origin_m, domain.shape, domain.spacing_m, strict=True
        )
    )
    band = coordinate_band_voxels(largest_m, domain.spacing_m)
    at_point: list[tuple[int, ...]] = []  # along each axis, the cells that hold the point
    around: list[tuple[tuple[int, float], tuple[int, float]]] = []
    for axis, position in enumerate(thermocouple.position_m):
        count = domain.shape[axis]
        in_cells = (position - domain.origin_m[axis]) / domain.spacing_m[axis]
        if -1.0 <= in_cells <= count + 1.0:
            nearest = round(2.0 * in_cells) / 2.0  # a cell face or a cell center
            if abs(in_cells - nearest) <= band[axis]:
                in_cells = nearest
        if not 0.0 <= in_cells <= count:
            raise ValueError(
                f"thermocouple {thermocouple.name!r} at {thermocouple.position_m} m is outside "
                "the domain"
            )
        above = math.floor(in_cells)
        beside = (above - 1, above) if in_cells == above else (above,)
        at_point.append(tuple(index for index in beside if 0 <= index < count))
        below = math.floor(in_cells - 0.5)  # the center below the point
        share = in_cells - 0.5 - below
        around.append(((max(below, 0), 1.0 - share), (min(below + 1, count - 1), share)))

    def material_at(index: tuple[int, ...]) -> str | None:
        number = int(domain.material_ids[index])
        return None if number == 0 else domain.table[number].material

    def priority(index: tuple[int, ...]) -> tuple[int, int]:
        number = int(domain.material_ids[index])
        return CATEGORY_PRIORITY[domain.table[number].category], number

    holding = [index for index in product(*at_point) if material_at(index) is not None]
    if not holding:
        raise ValueError(
            f"thermocouple {thermocouple.name!r} at {thermocouple.position_m} m lies in a cell "
            "that is not in the domain"
        )
    material = material_at(min(holding, key=priority))
    assert material is not None
    own = [index for index in holding if material_at(index) == material]
    others = {name for index in holding if (name := material_at(index)) not in (None, material)}
    corners: list[tuple[tuple[int, ...], float]] = [
        ((i, j, k), wi * wj * wk) for (i, wi), (j, wj), (k, wk) in product(*around) if wi * wj * wk
    ]
    interpolated = all(material_at(index) == material for index, _ in corners)
    if not interpolated:
        corners = [(index, 1.0 / len(own)) for index in own]
    i, j, k = own[-1]
    return Probe(
        thermocouple=thermocouple,
        cell=(i, j, k),
        material=material,
        interpolated=interpolated,
        other_materials=tuple(sorted(name for name in others if name is not None)),
        _cells=np.array(
            [np.ravel_multi_index(index, domain.shape) for index, _ in corners], dtype=np.intp
        ),
        _weights=np.array([weight for _, weight in corners], dtype=np.float64),
    )


def contact_warnings(probes: Sequence[Probe]) -> list[RuleWarning]:
    """One warning that names the thermocouples on a contact of two materials."""
    found = [
        f"{probe.thermocouple.name!r} shows {probe.material}, "
        f"not {', '.join(probe.other_materials)}"
        for probe in probes
        if probe.other_materials
    ]
    if not found:
        return []
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=THERMOCOUPLE_CONTACT_QUANTITY,
            message=(
                f"thermocouples lie on the contact of two materials, where the temperature jumps: "
                f"{'; '.join(found)}. Move a point into the material it is meant for"
            ),
        )
    ]
