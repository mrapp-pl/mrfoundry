"""Whether the grid resolves the freezing zone, so that the local solidification times are right.

The local solidification time of a cell is the time between its liquidus and its solidus. Where
the freezing zone is thinner than a few voxels, a cell freezes as a block: its local time is then
about the time the front takes to cross it, and far too long. The last solidification time can be
right all the same, so :mod:`mrfoundry.solid.grid_check` does not show this. The measure is the
width of the freezing zone in voxels::

    voxels = freezing width of the alloy / (temperature gradient * longest edge of a voxel)

taken in every metal cell when half of its freezing heat is gone. The gradient and the freezing
width are those of :mod:`mrfoundry.solid.niyama`, and ``voxels`` is one over its
``cell_step_over_freezing_width`` at that moment. In metal one or two cells thick the gradient is
not known, and such cells are not judged.

:data:`MIN_FREEZING_ZONE_VOXELS` is a numerical parameter, not a property of any material. It was
measured with fictitious materials (docs/measurements/local-solidification-time.md).
"""

from __future__ import annotations

import math
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.solid.conduction import ConductionProblem
from mrfoundry.solid.enthalpy import EnthalpyTable
from mrfoundry.solid.metal_gradient import MetalGradient, freezing_ends_j_per_m3, freezing_width_k
from mrfoundry.solid.update_step import ThermalState

__all__ = ["FREEZING_ZONE_QUANTITY", "MIN_FREEZING_ZONE_VOXELS", "LocalTimeCheck"]

type FloatArray = NDArray[np.float64]
type IndexArray = NDArray[np.intp]

MIN_FREEZING_ZONE_VOXELS: Final = 4.0
"""Width of the freezing zone in voxels from which on a cell gives no warning. A numerical
parameter (module docstring)."""

FREEZING_ZONE_QUANTITY: Final = "freezing_zone_voxels"
"""Quantity of the warning that the grid is too coarse for the local solidification times."""


class LocalTimeCheck:
    """Takes the width of the freezing zone in every metal cell during a run.

    Attributes:
        voxels: the width in voxels when the cell last lost half of its freezing heat, one value
            for each metal cell. NaN before that, and where the gradient is not known.
    """

    def __init__(
        self, problem: ConductionProblem, table: EnthalpyTable, metal_cells: IndexArray
    ) -> None:
        self._cells = metal_cells
        self._cell_volume_m3 = problem.cell_volume_m3
        self._longest_edge_m = max(problem.spacing_m)
        self._metal = MetalGradient(problem, table, metal_cells)
        self._middle = 0.5 * math.fsum(freezing_ends_j_per_m3(table))
        self._width_k = freezing_width_k(table)
        self._passed = np.zeros(metal_cells.size, dtype=np.bool_)
        # Single precision is plenty for a warning and takes half the memory.
        self.voxels: NDArray[np.float32] = np.full(metal_cells.size, np.nan, dtype=np.float32)

    def record(self, before: ThermalState, after: ThermalState, metal_after: FloatArray) -> None:
        """Take in one step. ``metal_after`` is the enthalpy of the metal cells after it."""
        now = metal_after <= self._middle
        changed = np.flatnonzero(now != self._passed)
        self._passed = now
        if not changed.size:
            return
        self.voxels[changed] = np.nan
        old = before.enthalpy_j_per_m3.reshape(-1)[self._cells[changed]]
        passed = changed[now[changed] & (old > self._middle)]
        if not passed.size:
            return
        if self._width_k == 0.0:
            self.voxels[passed] = 0.0
            return
        gradient, _ = self._metal.at_enthalpy(self._middle, before, after, self._cells[passed])
        step_k = gradient * self._longest_edge_m
        voxels = np.where(np.isnan(step_k), np.nan, np.inf)
        np.divide(self._width_k, step_k, out=voxels, where=step_k > 0.0)
        self.voxels[passed] = voxels

    def warnings(self, frozen: NDArray[np.bool_]) -> list[RuleWarning]:
        """The warning about the ``frozen`` metal cells, those with a local time; at most one."""
        judged = self.voxels[frozen & np.isfinite(self.voxels)]
        thin = judged[judged < MIN_FREEZING_ZONE_VOXELS]
        if not thin.size:
            return []
        volume_m3 = thin.size * self._cell_volume_m3
        share = thin.size / np.count_nonzero(frozen)
        middle = float(np.median(thin))
        if middle < 1.0:
            text = (
                "The time between liquidus and solidus of a cell is there mostly the time that the "
                "front takes to cross a voxel, and no property of the metal"
            )
        else:
            text = (
                "The time between liquidus and solidus of a cell is there mostly too long. In 25 "
                "test cases with fictitious materials it was 3 to 38 % too long in 8 of 10 such "
                "cells, and more in others. A run with smaller voxels shows how much it changes"
            )
        return [
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FREEZING_ZONE_QUANTITY,
                value=float(np.min(thin)),
                valid_range=ValidityRange(min=MIN_FREEZING_ZONE_VOXELS, max=math.inf, unit="1"),
                message=(
                    f"{volume_m3:.6g} m3 of the metal ({share:.1%}) froze in a zone less than "
                    f"{MIN_FREEZING_ZONE_VOXELS:g} voxels wide. {text}. The last solidification "
                    "time can still be right"
                ),
            )
        ]
