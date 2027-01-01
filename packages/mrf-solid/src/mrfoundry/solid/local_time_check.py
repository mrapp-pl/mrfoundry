"""Whether the grid resolves the freezing zone, so that the local solidification times are right.

The local solidification time of a cell is the time between its liquidus and its solidus. Where
the freezing zone is thinner than a few voxels, a cell freezes as a block: its local time is then
about the time the front takes to cross it, and far too long. The last solidification time can be
right all the same, so :mod:`mrfoundry.solid.grid_check` does not show this. The measure is the
width of the freezing zone in voxels::

    voxels = freezing width of the alloy / (temperature gradient * longest edge of a voxel)

taken in every metal cell when half of its freezing heat is gone. The gradient and the freezing
width are those of :mod:`mrfoundry.solid.niyama`, and ``voxels`` is one over its
``cell_step_over_freezing_width`` at that moment. The freezing
width belongs to the steepest part of the enthalpy curve, so an alloy that releases a small share of
its heat in a narrow step gets the warning although its times are nearly right.

In metal one or two cells thick the gradient is not known, and such cells are not judged. An alloy
that freezes at one temperature has no zone, so all its cells count as thin. In the middle cell of a
symmetric wall the gradient is zero and the zone has no end; only its neighbors are named.

:data:`MIN_FREEZING_ZONE_VOXELS` is a numerical parameter, not a property of any material. It was
measured with fictitious materials (docs/measurements/local-solidification-time.md).
"""

from __future__ import annotations

import math
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.units import cm3_text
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

THIN_ZONE_VOXELS: Final = 1.25
"""Width in voxels of the zone between liquidus and solidus below which the message says that the
time is largely that of crossing a voxel. A numerical parameter. It is a little above 1 because
with a range of 2 K and 4 voxels across the wall the median zone in the study was 1.1 voxels."""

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
        self._volume_of_m3 = problem.volume_of_m3
        self._longest_edge_m = max(problem.spacing_m)
        self._metal = MetalGradient(problem, table, metal_cells)
        self._middle = 0.5 * math.fsum(freezing_ends_j_per_m3(table))
        self._width_k = freezing_width_k(table)
        solid_k, liquid_k = table.temperature_k(np.array(freezing_ends_j_per_m3(table)))
        # How much wider the zone is than its width at the steepest part of the enthalpy curve.
        self._range_over_width = (
            float(liquid_k - solid_k) / self._width_k if self._width_k > 0.0 else 1.0
        )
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
        too_thin = frozen & (self.voxels < MIN_FREEZING_ZONE_VOXELS)  # not where it is NaN
        thin = self.voxels[too_thin]
        if not thin.size:
            return []
        if self._width_k == 0.0:
            message = (
                "the alloy freezes at one temperature, so the time between liquidus and solidus of "
                "a cell is only the time that the front takes to cross a voxel, with any voxel size"
            )
        else:
            volume_m3 = self._volume_of_m3(self._cells[too_thin])
            share = thin.size / np.count_nonzero(frozen)
            message = (
                f"{cm3_text(volume_m3)} cm3 of the solid metal ({share:.1%}) froze in a zone less "
                f"than {MIN_FREEZING_ZONE_VOXELS:g} voxels wide. "
            )
            if float(np.median(thin)) * self._range_over_width < THIN_ZONE_VOXELS:
                message += (
                    "It was about as thin as a voxel or thinner, so the time between liquidus and "
                    "solidus of these cells is largely the time that the front takes to cross a "
                    "voxel. Much smaller voxels are needed, and for a freezing range of a few "
                    "kelvin they may not be enough"
                )
            else:
                message += (
                    "The time between liquidus and solidus of these cells can be too long. In 25 "
                    "test cases with fictitious materials it was at least 3 to 38 % too long in 8 "
                    "of 10 cells with a zone of 1 to 4 voxels, and mostly more in thinner zones. A "
                    "run with another voxel size shows how much it changes"
                )
            message += ". The last solidification time can still be right"
        return [
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FREEZING_ZONE_QUANTITY,
                value=float(np.min(thin)),
                valid_range=ValidityRange(min=MIN_FREEZING_ZONE_VOXELS, max=math.inf, unit="1"),
                message=message,
            )
        ]
