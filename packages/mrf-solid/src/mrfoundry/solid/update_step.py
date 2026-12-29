"""One explicit time step (ADR 0014): the part of the solver that another core can replace.

:func:`mrfoundry.solid.simulate_solidification` does everything around the step: it checks the
inputs, builds the :class:`~mrfoundry.solid.conduction.ConductionProblem`, chooses the length of
the step and records the results. For the step itself it calls an :class:`UpdateStep`, which a
factory makes from the problem. :class:`NumpyUpdateStep` is the reference. An implementation in
another language offers the same two things, a factory and ``advance``, and is passed as the
``update_step`` argument; nothing else changes for the caller.

An implementation can also have the method ``split(box)``, which returns a
:class:`~mrfoundry.solid.cell_box.SplitStep`: the step apart for the cells of a box and those around
it. The run then takes longer steps in the mold (:mod:`mrfoundry.solid.long_steps`). Without the
method, or when it returns ``None``, all cells take the same steps.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from mrfoundry.solid.cell_box import (
    BoxHeat,
    CellBox,
    SplitStep,
    problem_around,
    problem_of_part,
)
from mrfoundry.solid.conduction import AXES, ConductionProblem, lower_cells, upper_cells

__all__ = ["NumpyUpdateStep", "ThermalState", "UpdateStep", "UpdateStepFactory", "split_step"]

type FloatArray = NDArray[np.float64]


@dataclass(frozen=True, eq=False)
class ThermalState:
    """Enthalpy and temperature of every cell, C-contiguous ``float64`` of the grid's shape.

    The values outside the domain (material ID 0) have no meaning: a step may leave anything
    there, and neither the caller nor the next step may let it change a result. The dataclass is
    frozen, its arrays are not: a step writes into them.
    """

    enthalpy_j_per_m3: FloatArray
    temperature_k: FloatArray

    @classmethod
    def empty(cls, shape: tuple[int, int, int]) -> ThermalState:
        """A state of zeros."""
        return cls(np.zeros(shape, dtype=np.float64), np.zeros(shape, dtype=np.float64))


class UpdateStep(Protocol):
    """An implementation of the step for one problem."""

    @property
    def name(self) -> str:
        """Name and version of the implementation, for the provenance."""
        ...

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """Compute the state ``time_step_s`` after ``old`` and write it into ``new``.

        ``old`` is not changed. The caller keeps the step within the step limit. Returns the
        heat in J that entered the domain through its outer faces during the step.
        """
        ...


type UpdateStepFactory = Callable[[ConductionProblem], UpdateStep]
"""Makes the step of a problem. A class with that constructor is one."""


def split_step(step: UpdateStep, box: CellBox) -> SplitStep | None:
    """The step apart for the cells of ``box`` and those around it, or ``None`` if ``step`` does not
    offer it (module docstring)."""
    split = getattr(step, "split", None)
    return None if split is None else split(box)


class NumpyUpdateStep:
    """The reference step: readable and vectorized, not fast."""

    name = "mrfoundry.solid.update_step.NumpyUpdateStep 1"

    def __init__(self, problem: ConductionProblem) -> None:
        self._problem = problem
        self._contact = [problem.contact_resistances_m2_k_per_w(axis) for axis in AXES]

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """See :meth:`UpdateStep.advance`."""
        problem = self._problem
        heat_rate_w, outer_w = self.heat_rates_w(old.temperature_k)
        new.enthalpy_j_per_m3[...] = (
            old.enthalpy_j_per_m3 + (time_step_s / problem.cell_volume_m3) * heat_rate_w
        )
        new.temperature_k[...] = problem.temperature_k(new.enthalpy_j_per_m3)
        return time_step_s * outer_w

    def split(self, box: CellBox) -> SplitStep:
        """The step apart for the cells of ``box`` and those around it."""
        return _NumpySplitStep(self._problem, box)

    def heat_rates_w(
        self,
        temperature: FloatArray,
        see_faces: Callable[[int, FloatArray], None] | None = None,
    ) -> tuple[FloatArray, float]:
        """The heat rate into each cell, and that through all outer faces together.

        ``see_faces`` gets for each axis the heat rate through every face between two cells, from
        the upper cell into the lower one.
        """
        problem = self._problem
        conductivity = problem.conductivity_w_per_m_k(temperature)
        heat_rate_w = np.zeros(problem.shape, dtype=np.float64)
        for axis, contact in zip(AXES, self._contact, strict=True):
            low, high = lower_cells(axis), upper_cells(axis)
            conductance = problem.inner_conductances_w_per_k(conductivity, axis, contact)
            through_face = np.zeros_like(conductance)  # stays zero towards a cell outside
            np.multiply(
                conductance,
                temperature[high] - temperature[low],
                out=through_face,
                where=conductance > 0.0,
            )
            heat_rate_w[low] += through_face
            heat_rate_w[high] -= through_face
            if see_faces is not None:
                see_faces(axis, through_face)

        flat_rate, flat_temperature = heat_rate_w.reshape(-1), temperature.reshape(-1)
        outer_rates_w = []
        outer = problem.outer_conductances_w_per_k(conductivity)
        for faces, conductance in zip(problem.outer_faces, outer, strict=True):
            through_face = conductance * (faces.temperature_k - flat_temperature[faces.cells])
            flat_rate[faces.cells] += through_face
            outer_rates_w.append(float(np.sum(through_face)))
        return heat_rate_w, math.fsum(outer_rates_w)


class _NumpySplitStep:
    """The reference step for a box and the cells around it: each is a problem of its own."""

    def __init__(self, problem: ConductionProblem, box: CellBox) -> None:
        self._shape = problem.shape
        self._volume_m3 = problem.cell_volume_m3
        self._box = box
        # The box with the layer around it, which only gives its temperatures.
        self._with_layer = box.with_neighbors(problem.shape)
        self._near = NumpyUpdateStep(problem_of_part(problem, self._with_layer, box))
        self._inside = problem_of_part(problem, box, box)
        self._around_problem = problem_around(problem, box)
        self._around = NumpyUpdateStep(self._around_problem)

    def advance_box(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        """See :meth:`mrfoundry.solid.cell_box.SplitStep.advance_box`."""
        first = self._with_layer.lower
        own = tuple(
            slice(low - start, high - start)
            for low, high, start in zip(self._box.lower, self._box.upper, first, strict=True)
        )

        def add_heat(axis: int, through_face: FloatArray) -> None:
            for is_upper in (False, True):
                through_side = heat[2 * axis + is_upper]
                if through_side is None:
                    continue
                # The faces have the index of their lower cell.
                face = own[axis].stop - 1 if is_upper else own[axis].start - 1
                at = tuple(face if a == axis else own[a] for a in AXES)
                if is_upper:
                    through_side -= time_step_s * through_face[at]
                else:
                    through_side += time_step_s * through_face[at]

        part = np.ascontiguousarray(old.temperature_k[self._with_layer.slices])
        heat_rate_w, outer_w = self._near.heat_rates_w(part, add_heat)
        cells = self._box.slices
        enthalpy = old.enthalpy_j_per_m3[cells] + (time_step_s / self._volume_m3) * heat_rate_w[own]
        new.enthalpy_j_per_m3[cells] = enthalpy
        new.temperature_k[cells] = self._inside.temperature_k(enthalpy)
        return time_step_s * outer_w

    def advance_around(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        """See :meth:`mrfoundry.solid.cell_box.SplitStep.advance_around`."""
        heat_rate_w, outer_w = self._around.heat_rates_w(old.temperature_k)
        enthalpy = old.enthalpy_j_per_m3 + (time_step_s / self._volume_m3) * heat_rate_w
        for side in self._box.sides(self._shape):
            through_side = heat[side.number]
            assert through_side is not None
            enthalpy[side.beyond] += np.expand_dims(through_side, side.axis) / self._volume_m3
        temperature = self._around_problem.temperature_k(enthalpy)
        for cells in self._box.around(self._shape):
            new.enthalpy_j_per_m3[cells] = enthalpy[cells]
            new.temperature_k[cells] = temperature[cells]
        return time_step_s * outer_w
