"""A box of cells that takes shorter time steps than the cells around it (ADR 0014).

:class:`CellBox` names the cells, :data:`BoxHeat` holds the heat through its sides, and
:class:`SplitStep` is what an implementation of the time step offers to advance the two parts of the
grid apart. :mod:`mrfoundry.solid.long_steps` chooses the box and puts the parts together.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol

import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh.contact_area import ContactAreaFactors
from mrfoundry.solid.conduction import AXES, ConductionProblem, OuterFaces

if TYPE_CHECKING:
    from mrfoundry.solid.update_step import ThermalState

__all__ = ["BoxHeat", "BoxSide", "CellBox", "SplitStep", "problem_around", "problem_of_part"]

type FloatArray = NDArray[np.float64]
type Slices = tuple[slice, slice, slice]
type BoxHeat = tuple[FloatArray | None, ...]
"""Heat in J that left a box through each of its six sides, into the cell beyond every face.

One array for the lower and the upper side along x, then y, then z, over the other two axes in
their order. ``None`` where the side of the box is a side of the grid.
"""


@dataclass(frozen=True)
class BoxSide:
    """One side of a box, with cells of the grid beyond it.

    Attributes:
        axis: the axis the side is normal to.
        is_upper: whether it is the side with the larger index.
        beyond: the layer of cells next to the side, outside the box.
    """

    axis: int
    is_upper: bool
    beyond: Slices

    @property
    def number(self) -> int:
        """Place of the side in :data:`BoxHeat`."""
        return 2 * self.axis + self.is_upper


@dataclass(frozen=True)
class CellBox:
    """The cells from ``lower`` to the one before ``upper`` along x, y and z."""

    lower: tuple[int, int, int]
    upper: tuple[int, int, int]

    def __post_init__(self) -> None:
        if not all(0 <= low < high for low, high in zip(self.lower, self.upper, strict=True)):
            raise ValueError(f"a box from {self.lower} to {self.upper} has no cells")

    @property
    def shape(self) -> tuple[int, int, int]:
        """Number of cells along x, y and z."""
        x, y, z = (high - low for low, high in zip(self.lower, self.upper, strict=True))
        return x, y, z

    @property
    def cell_count(self) -> int:
        """Number of cells."""
        return math.prod(self.shape)

    @property
    def slices(self) -> Slices:
        """The cells of the box in an array of the grid."""
        x, y, z = (slice(low, high) for low, high in zip(self.lower, self.upper, strict=True))
        return x, y, z

    def sides(self, shape: tuple[int, int, int]) -> list[BoxSide]:
        """The sides with cells beyond them, in a grid of ``shape``."""
        found = []
        for axis in AXES:
            for is_upper in (False, True):
                index = self.upper[axis] if is_upper else self.lower[axis] - 1
                if 0 <= index < shape[axis]:
                    layer = list(self.slices)
                    layer[axis] = slice(index, index + 1)
                    x, y, z = layer
                    found.append(BoxSide(axis, is_upper, (x, y, z)))
        return found

    def around(self, shape: tuple[int, int, int]) -> list[Slices]:
        """The cells outside the box, cut into blocks that do not overlap."""
        blocks: list[Slices] = []
        for axis in AXES:
            for part in (slice(0, self.lower[axis]), slice(self.upper[axis], shape[axis])):
                if part.start < part.stop:
                    # Within the box along the axes before, over the whole grid along those after.
                    x, y, z = (
                        self.slices[a] if a < axis else part if a == axis else slice(0, shape[a])
                        for a in AXES
                    )
                    blocks.append((x, y, z))
        return blocks

    def with_neighbors(self, shape: tuple[int, int, int]) -> CellBox:
        """The box with one more layer on every side that has cells beyond it."""
        a, b, c = (max(low - 1, 0) for low in self.lower)
        d, e, f = (min(high + 1, count) for high, count in zip(self.upper, shape, strict=True))
        return CellBox((a, b, c), (d, e, f))

    def holds(self, cells: NDArray[np.integer], shape: tuple[int, int, int]) -> NDArray[np.bool_]:
        """Whether each cell, given by its flat index in a grid of ``shape``, is in the box."""
        inside = np.ones(np.shape(cells), dtype=np.bool_)
        for index, low, high in zip(
            np.unravel_index(cells, shape), self.lower, self.upper, strict=True
        ):
            inside &= (index >= low) & (index < high)
        return inside

    def no_heat(self, shape: tuple[int, int, int]) -> BoxHeat:
        """Zero heat through every side."""
        heat: list[FloatArray | None] = [None] * 6
        for side in self.sides(shape):
            x, y = (self.shape[axis] for axis in AXES if axis != side.axis)
            heat[side.number] = np.zeros((x, y), dtype=np.float64)
        return tuple(heat)


class SplitStep(Protocol):
    """The time step of a problem, apart for the cells of a box and those around it.

    Both methods return the heat in J that entered their cells through outer faces of the grid.
    """

    def advance_box(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        """Advance the cells of the box, with the cells beyond its sides as ``old`` has them.

        Of ``old`` only the box and the temperatures of the layer around it count, and in ``new``
        only the box is written. The heat through the sides is added to ``heat``.
        """
        ...

    def advance_around(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        """Advance the cells outside the box, which get ``heat`` through its sides.

        The cells of the box do not count in ``old`` and are not written in ``new``.
        """
        ...


def problem_of_part(
    problem: ConductionProblem, part: CellBox, faces_of: CellBox
) -> ConductionProblem:
    """The problem of the cells of ``part`` alone, with the outer faces of the cells ``faces_of``.

    No heat passes the sides of ``part`` that cut the grid.
    """
    shape = problem.shape

    def moved(cells: NDArray[np.integer]) -> tuple[NDArray[np.intp], ...]:
        return tuple(
            index - low
            for index, low in zip(np.unravel_index(cells, shape), part.lower, strict=True)
        )

    faces = []
    for group in problem.outer_faces:
        kept = group.cells[faces_of.holds(group.cells, shape)]
        if kept.size:
            faces.append(
                replace(group, cells=np.ravel_multi_index(moved(kept), part.shape).astype(np.intp))
            )
    factors = problem.contact_area
    if factors is not None:
        cells, values = [], []
        for axis in AXES:
            own = factors.cells[axis]
            both = part.holds(own, shape) & part.holds(own + _stride(shape, axis), shape)
            cells.append(np.ravel_multi_index(moved(own[both]), part.shape).astype(np.int64))
            values.append(factors.factors[axis][both])
        factors = _factors(part.shape, cells, values)
    return replace(
        problem,
        material_ids=np.ascontiguousarray(problem.material_ids[part.slices]),
        outer_faces=tuple(faces),
        contact_area=factors,
    )


def problem_around(problem: ConductionProblem, box: CellBox) -> ConductionProblem:
    """The problem without the cells of ``box``: no heat passes its sides."""
    shape = problem.shape
    ids = problem.material_ids.copy()
    ids[box.slices] = 0
    faces: list[OuterFaces] = []
    for group in problem.outer_faces:
        kept = group.cells[~box.holds(group.cells, shape)]
        if kept.size:
            faces.append(replace(group, cells=kept))
    factors = problem.contact_area
    if factors is not None:
        cells, values = [], []
        for axis in AXES:
            own = factors.cells[axis]
            free = ~(box.holds(own, shape) | _upper_in(box, own, shape, axis))
            cells.append(own[free])
            values.append(factors.factors[axis][free])
        factors = _factors(shape, cells, values)
    return replace(problem, material_ids=ids, outer_faces=tuple(faces), contact_area=factors)


def _factors(
    shape: tuple[int, int, int], cells: list[NDArray[np.int64]], values: list[FloatArray]
) -> ContactAreaFactors:
    (a, b, c), (u, v, w) = cells, values
    return ContactAreaFactors(shape, (a, b, c), (u, v, w))


def _upper_in(
    box: CellBox, cells: NDArray[np.int64], shape: tuple[int, int, int], axis: int
) -> NDArray[np.bool_]:
    """Whether the cell on the upper side of each face along ``axis`` is in the box."""
    return box.holds(cells + _stride(shape, axis), shape)


def _stride(shape: tuple[int, int, int], axis: int) -> int:
    return math.prod(shape[axis + 1 :])
