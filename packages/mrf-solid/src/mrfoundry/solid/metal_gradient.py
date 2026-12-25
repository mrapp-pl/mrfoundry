"""The temperature gradient in the metal while it freezes, and the width of the freezing range.

Shared by :mod:`mrfoundry.solid.niyama`, whose module text says how the gradient is taken, and
:mod:`mrfoundry.solid.local_time_check`.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from mrfoundry.solid.conduction import AXES, ConductionProblem
from mrfoundry.solid.enthalpy import EnthalpyTable
from mrfoundry.solid.update_step import ThermalState

__all__ = ["MetalGradient", "NextTo", "freezing_ends_j_per_m3", "freezing_width_k"]

type FloatArray = NDArray[np.float64]
type IndexArray = NDArray[np.intp]


@dataclass(frozen=True, eq=False)
class NextTo:
    """What some cells have next to them on one side."""

    metal: NDArray[np.bool_]
    mirror: NDArray[np.bool_]
    """An outer face that lets no heat pass."""

    @property
    def surface(self) -> NDArray[np.bool_]:
        """The mold, or an outer face that lets heat pass."""
        return ~(self.metal | self.mirror)


class MetalGradient:
    """Takes the gradient in metal cells from the temperatures of their metal neighbors.

    Attributes:
        is_metal: for every cell of the grid, by flat index, whether it is metal.
    """

    def __init__(
        self, problem: ConductionProblem, table: EnthalpyTable, metal_cells: IndexArray
    ) -> None:
        self._problem = problem
        self._table = table
        self.is_metal = np.zeros(problem.material_ids.size, dtype=np.bool_)
        self.is_metal[metal_cells] = True
        self._open_cells = _open_cells(problem)

    def at_enthalpy(
        self, enthalpy_j_per_m3: float, before: ThermalState, after: ThermalState, cells: IndexArray
    ) -> tuple[FloatArray, NDArray[np.bool_]]:
        """The gradient in K/m in ``cells``, and where it is one-sided.

        Args:
            enthalpy_j_per_m3: each cell is looked at when it falls to this in the step.
            before: the state before the step.
            after: the state after it.
            cells: flat indices of metal cells that pass this enthalpy in the step.

        Returns:
            The size of the gradient, NaN where the metal is too thin along an axis to know it, and
            whether it uses a one-sided difference along at least one axis.
        """
        problem = self._problem
        old = before.enthalpy_j_per_m3.reshape(-1)
        new = after.enthalpy_j_per_m3.reshape(-1)
        share = (old[cells] - enthalpy_j_per_m3) / (old[cells] - new[cells])

        def temperature_k(at: IndexArray) -> FloatArray:
            enthalpy = old[at] + share * (new[at] - old[at])
            return self._table.temperature_k(enthalpy)

        squares = np.zeros(cells.size, dtype=np.float64)
        one_sided = np.zeros(cells.size, dtype=np.bool_)
        for axis in AXES:
            stride = _stride(problem.shape, axis)
            low, high = self.sides(cells, axis)
            # Where there is no neighbor, the cell itself takes its place. In a mirror that is
            # the temperature one cell width away; at a surface it is no other point at all.
            low_k = temperature_k(cells - stride * low.metal)
            high_k = temperature_k(cells + stride * high.metal)
            distance_m = problem.spacing_m[axis] * (
                (low.metal | low.mirror).astype(np.float64) + (high.metal | high.mirror)
            )
            known = (low.metal | high.metal) | (low.mirror & high.mirror)
            known &= ~self._in_pair(cells, axis, low, high)
            slope = np.full(cells.size, np.nan)
            np.divide(high_k - low_k, distance_m, out=slope, where=known)
            squares += slope**2
            one_sided |= low.surface | high.surface
        gradient = np.sqrt(squares)
        return gradient, one_sided & np.isfinite(gradient)

    def _in_pair(
        self, cells: IndexArray, axis: int, low: NextTo, high: NextTo
    ) -> NDArray[np.bool_]:
        """Whether the metal is two cells thick along ``axis``, with a surface on both sides."""
        stride = _stride(self._problem.shape, axis)
        pair = np.zeros(cells.size, dtype=np.bool_)
        above = np.flatnonzero(low.surface & high.metal)
        pair[above] = self.sides(cells[above] + stride, axis)[1].surface
        below = np.flatnonzero(high.surface & low.metal)
        pair[below] = self.sides(cells[below] - stride, axis)[0].surface
        return pair

    def sides(self, cells: IndexArray, axis: int) -> tuple[NextTo, NextTo]:
        """What lies next to ``cells`` along ``axis``, on the low and on the high side."""
        problem = self._problem
        ids = problem.material_ids.reshape(-1)
        stride = _stride(problem.shape, axis)
        place = cells // stride % problem.shape[axis]
        is_open = np.zeros(cells.size, dtype=np.bool_)
        for ordered in self._open_cells.get(axis, ()):
            is_open |= _among(cells, ordered)
        sides = []
        for step, inside in ((-stride, place > 0), (stride, place < problem.shape[axis] - 1)):
            metal, outer = np.zeros_like(inside), ~inside
            metal[inside] = self.is_metal[cells[inside] + step]
            outer[inside] = ids[cells[inside] + step] == 0
            # A cell with outer faces on both sides, one of them open, counts as open on both.
            sides.append(NextTo(metal, outer & ~is_open))
        return sides[0], sides[1]


def _stride(shape: tuple[int, int, int], axis: int) -> int:
    """Distance between the flat indices of two neighbors along ``axis``."""
    return int(np.prod(shape[axis + 1 :], dtype=np.intp))


def _open_cells(problem: ConductionProblem) -> dict[int, list[IndexArray]]:
    """For each axis with outer faces that let heat pass, the sorted cells that have one.

    Not a mask of the grid, which would take a byte per cell and axis in every run.
    """
    found: dict[int, list[IndexArray]] = {}
    for faces in problem.outer_faces:
        cells = faces.cells
        if np.any(cells[1:] < cells[:-1]):
            cells = np.sort(cells)
        found.setdefault(faces.axis, []).append(cells)
    return found


def _among(cells: IndexArray, ordered: IndexArray) -> NDArray[np.bool_]:
    """Which ``cells`` are in ``ordered``."""
    if not ordered.size:
        return np.zeros(cells.size, dtype=np.bool_)
    place = np.minimum(np.searchsorted(ordered, cells), ordered.size - 1)
    return np.asarray(ordered[place] == cells, dtype=np.bool_)


def freezing_ends_j_per_m3(table: EnthalpyTable) -> tuple[float, float]:
    """The enthalpies at which the alloy is fully solid and fully liquid."""
    solid, liquid = table.fully_solid_enthalpy_j_per_m3, table.fully_liquid_enthalpy_j_per_m3
    assert solid is not None  # a run has both
    assert liquid is not None
    return solid, liquid


def freezing_width_k(table: EnthalpyTable) -> float:
    """The heat released from liquid to solid over the largest slope of H(T) on the way."""
    solid, liquid = freezing_ends_j_per_m3(table)
    nodes = table.node_enthalpy_j_per_m3
    enthalpy = np.concatenate([[solid], nodes[(nodes > solid) & (nodes < liquid)], [liquid]])
    # The width each part of the curve would have if all the heat were released at its slope.
    widths_k = np.diff(table.temperature_k(enthalpy)) / np.diff(enthalpy) * (liquid - solid)
    return float(np.min(widths_k))
