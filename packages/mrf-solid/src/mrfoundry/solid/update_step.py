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
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from mrfoundry.solid.cell_box import BoxHeat, CellBox, Slices, SplitStep, problem_of_part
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

    name = "mrfoundry.solid.update_step.NumpyUpdateStep 2"

    def __init__(
        self, problem: ConductionProblem, contact_m2_k_per_w: Sequence[FloatArray] | None = None
    ) -> None:
        self.problem = problem
        self.contact_m2_k_per_w = contact_m2_k_per_w or [
            problem.contact_resistances_m2_k_per_w(axis) for axis in AXES
        ]
        """The contact resistances along each axis; those of ``problem`` unless they are given."""

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """See :meth:`UpdateStep.advance`."""
        problem = self.problem
        heat_rate_w, outer_w = self.heat_rates_w(old.temperature_k)
        new.enthalpy_j_per_m3[...] = (
            old.enthalpy_j_per_m3 + (time_step_s / problem.cell_volume_m3) * heat_rate_w
        )
        new.temperature_k[...] = problem.temperature_k(new.enthalpy_j_per_m3)
        return time_step_s * outer_w

    def split(self, box: CellBox) -> SplitStep:
        """The step apart for the cells of ``box`` and those around it."""
        return _NumpySplitStep(self, box)

    def heat_rates_w(
        self,
        temperature: FloatArray,
        see_faces: Callable[[int, FloatArray], None] | None = None,
        counted: Sequence[NDArray[np.bool_]] | None = None,
    ) -> tuple[FloatArray, float]:
        """The heat rate into each cell, for one with a content of its own over that content, and
        that through all outer faces together.

        ``see_faces`` gets for each axis the heat rate through every face between two cells, from
        the upper cell into the lower one, before it counts, and can change it. ``counted`` says for
        each entry of the outer faces which of them count in the sum; all without it.
        """
        problem = self.problem
        conductivity = problem.conductivity_w_per_m_k(temperature)
        heat_rate_w = np.zeros(problem.shape, dtype=np.float64)
        for axis, contact in zip(AXES, self.contact_m2_k_per_w, strict=True):
            low, high = lower_cells(axis), upper_cells(axis)
            conductance = problem.inner_conductances_w_per_k(conductivity, axis, contact)
            through_face = np.zeros_like(conductance)  # stays zero towards a cell outside
            np.multiply(
                conductance,
                temperature[high] - temperature[low],
                out=through_face,
                where=conductance > 0.0,
            )
            if see_faces is not None:
                see_faces(axis, through_face)
            heat_rate_w[low] += through_face
            heat_rate_w[high] -= through_face

        flat_rate, flat_temperature = heat_rate_w.reshape(-1), temperature.reshape(-1)
        outer_rates_w = []
        outer = problem.outer_conductances_w_per_k(conductivity)
        for number, (faces, conductance) in enumerate(zip(problem.outer_faces, outer, strict=True)):
            through_face = conductance * (faces.temperature_k - flat_temperature[faces.cells])
            flat_rate[faces.cells] += through_face
            if counted is not None:
                through_face = through_face[counted[number]]
            outer_rates_w.append(float(np.sum(through_face)))
        contents = problem.metal_contents
        if contents is not None:  # per full cell: a cell with half the metal changes twice as fast
            flat_rate[contents.cells] /= contents.contents
        return heat_rate_w, math.fsum(outer_rates_w)


class _NumpySplitStep:
    """The reference step for a box and the cells around it.

    It uses the contact resistances of the whole step, so that it needs little more memory.
    """

    def __init__(self, whole: NumpyUpdateStep, box: CellBox) -> None:
        self._whole = whole
        self._problem = problem = whole.problem
        self._box = box
        # The box with the layer around it, which only gives its temperatures.
        self._with_layer = layer = box.with_neighbors(problem.shape)
        contact = [whole.contact_m2_k_per_w[axis][layer.faces(axis)] for axis in AXES]
        self._near = NumpyUpdateStep(problem_of_part(problem, layer, box), contact)
        self._own = tuple(
            slice(low - start, high - start)
            for low, high, start in zip(box.lower, box.upper, layer.lower, strict=True)
        )
        self._outer_around = [~box.holds(f.cells, problem.shape) for f in problem.outer_faces]

    def advance_box(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        """See :meth:`mrfoundry.solid.cell_box.SplitStep.advance_box`."""
        own = self._own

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
        per_volume = time_step_s / self._problem.cell_volume_m3
        enthalpy = old.enthalpy_j_per_m3[cells] + per_volume * heat_rate_w[own]
        new.enthalpy_j_per_m3[cells] = enthalpy
        new.temperature_k[cells] = self._problem.temperature_of_block_k(cells, enthalpy)
        return time_step_s * outer_w

    def advance_around(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        """See :meth:`mrfoundry.solid.cell_box.SplitStep.advance_around`."""
        problem, box = self._problem, self._box
        sides = box.sides(problem.shape)

        def close_sides(axis: int, through_face: FloatArray) -> None:
            for side in sides:
                if side.axis == axis:
                    face = box.upper[axis] - 1 if side.is_upper else box.lower[axis] - 1
                    through_face[tuple(face if a == axis else box.slices[a] for a in AXES)] = 0.0

        # The rates of the cells of the box mean nothing and are not used.
        heat_rate_w, outer_w = self._whole.heat_rates_w(
            old.temperature_k, close_sides, self._outer_around
        )
        per_volume = time_step_s / problem.cell_volume_m3
        enthalpy = new.enthalpy_j_per_m3
        blocks = box.around(problem.shape)
        for cells in blocks:
            enthalpy[cells] = old.enthalpy_j_per_m3[cells] + per_volume * heat_rate_w[cells]
        for side in sides:
            through_side = heat[side.number]
            assert through_side is not None
            gained = np.expand_dims(through_side, side.axis) / problem.cell_volume_m3
            if problem.metal_contents is not None:
                beyond = self._flat_indices(side.beyond)
                gained /= problem.metal_contents.at(beyond.reshape(-1)).reshape(beyond.shape)
            enthalpy[side.beyond] += gained
        for cells in blocks:
            new.temperature_k[cells] = problem.temperature_of_block_k(cells, enthalpy[cells])
        return time_step_s * outer_w

    def _flat_indices(self, cells: Slices) -> NDArray[np.int64]:
        """The flat index of every cell of a block."""
        _, height, depth = self._problem.shape
        x, y, z = (
            np.arange(count, dtype=np.int64)[part]
            for count, part in zip(self._problem.shape, cells, strict=True)
        )
        rows = x[:, None] * height + y[None, :]
        flat: NDArray[np.int64] = rows[:, :, None] * depth + z
        return flat
