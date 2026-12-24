"""One explicit time step (ADR 0014): the part of the solver that another core can replace.

:func:`mrfoundry.solid.simulate_solidification` does everything around the step: it checks the
inputs, builds the :class:`~mrfoundry.solid.conduction.ConductionProblem`, chooses the length of
the step and records the results. For the step itself it calls an :class:`UpdateStep`, which a
factory makes from the problem. :class:`NumpyUpdateStep` is the reference. An implementation in
another language offers the same two things, a factory and ``advance``, and is passed as the
``update_step`` argument; nothing else changes for the caller.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from mrfoundry.solid.conduction import AXES, ConductionProblem, lower_cells, upper_cells

__all__ = ["NumpyUpdateStep", "ThermalState", "UpdateStep", "UpdateStepFactory"]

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


class NumpyUpdateStep:
    """The reference step: readable and vectorized, not fast."""

    name = "mrfoundry.solid.update_step.NumpyUpdateStep 1"

    def __init__(self, problem: ConductionProblem) -> None:
        self._problem = problem
        self._contact = [problem.contact_resistances_m2_k_per_w(axis) for axis in AXES]

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """See :meth:`UpdateStep.advance`."""
        problem = self._problem
        temperature = old.temperature_k
        conductivity = problem.conductivity_w_per_m_k(temperature)

        heat_rate_w = np.zeros(problem.shape, dtype=np.float64)  # into each cell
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

        flat_rate, flat_temperature = heat_rate_w.reshape(-1), temperature.reshape(-1)
        outer_rates_w = []
        outer = problem.outer_conductances_w_per_k(conductivity)
        for faces, conductance in zip(problem.outer_faces, outer, strict=True):
            through_face = conductance * (faces.temperature_k - flat_temperature[faces.cells])
            flat_rate[faces.cells] += through_face
            outer_rates_w.append(float(np.sum(through_face)))

        new.enthalpy_j_per_m3[...] = (
            old.enthalpy_j_per_m3 + (time_step_s / problem.cell_volume_m3) * heat_rate_w
        )
        new.temperature_k[...] = problem.temperature_k(new.enthalpy_j_per_m3)
        return time_step_s * math.fsum(outer_rates_w)
