"""The explicit time step in C++20 (ADR 0014), the fast one of the two implementations.

:class:`NativeUpdateStep` hands the arrays and tables of a
:class:`~mrfoundry.solid.conduction.ConductionProblem` to ``mrfoundry.native.ConductionStep``.
It is a factory for the ``update_step`` argument of
:func:`~mrfoundry.solid.simulate_solidification`; with several threads::

    simulate_solidification(..., update_step=partial(NativeUpdateStep, threads=4))

Accuracy
--------

:class:`~mrfoundry.solid.update_step.NumpyUpdateStep` stays the reference. The two agree as
follows, and the result of the native step does not depend on the number of threads at all.

**Enthalpy and temperature: no difference, not even in the last bit.** Both steps compute each
value by the same operations in the same order: additions, subtractions, multiplications,
divisions and square roots in float64. IEEE 754 rounds each of them correctly, so equal operands
give equal results. The only condition is that no compiler fuses a multiplication and an addition
into one operation. The core is built without that. NumPy does each operation in a separate loop,
except in ``np.interp``, which is compiled code: it cannot fuse in a build for every x86-64
processor, which has no such instruction. On another processor (ARM) it may, and a conductivity
between two points of its table may then differ by one rounding.

**Heat through the outer faces: at most ``(n + 4) * eps * dt * sum(abs(q))``**, with ``q`` the heat
rates of the single faces, ``n`` the number of faces in the largest group and ``eps`` the spacing
of floats at 1. The ``q`` are equal bit for bit, only their summation differs. With
``u = eps / 2`` the largest relative error of one operation, and in the first order of ``u``:

* NumPy adds up a group in at most ``n - 1`` additions one after the other, in whatever order,
  so the error is at most ``(n - 1) * u * sum(abs(q))``. ``math.fsum`` over the groups rounds
  once, and so does the product with ``dt``: 2 more.
* The core adds up each plane of cells and then the planes with a compensated sum, which is as good
  as one rounding each, and multiplies by ``dt``: 3.

That is ``(n + 4) * u`` in total. The bound is twice as large, which covers the higher orders of
``u``.

This bound grows with ``n`` because of NumPy's part only. The core itself is within
``3 * eps * dt * sum(abs(q))`` of ``dt`` times the correctly rounded sum of the ``q``: its 3
roundings, and one each for that sum and its product with ``dt``, are ``5 * u``.
"""

from __future__ import annotations

import numpy as np

from mrfoundry.native import ConductionStep
from mrfoundry.solid.cell_box import BoxHeat, CellBox, SplitStep
from mrfoundry.solid.conduction import AXES, ConductionProblem
from mrfoundry.solid.update_step import ThermalState

__all__ = ["NativeUpdateStep"]


class NativeUpdateStep:
    """The step in C++20: the results of the reference, faster and with less work memory.

    Args:
        problem: the conduction problem.
        threads: number of threads of a step. It changes the time only, never a result.
    """

    name = "mrfoundry.solid.native_step.NativeUpdateStep 2"

    def __init__(self, problem: ConductionProblem, *, threads: int = 1) -> None:
        if not isinstance(threads, int):
            raise TypeError(f"threads must be an integer, got {threads!r}")
        self._threads = threads
        self._core = ConductionStep(
            np.ascontiguousarray(problem.material_ids),
            problem.spacing_m,
            [
                (
                    number,
                    table.node_temperature_k,
                    table.node_enthalpy_j_per_m3,
                    table._linear_j_per_m3,
                    table._quadratic_j_per_m3,
                    table.enthalpy_rounding_j_per_m3,
                    problem.conductivity_tables[number].temperature_k,
                    problem.conductivity_tables[number].conductivity_w_per_m_k,
                )
                for number, table in problem.enthalpy_tables.items()
            ],
            problem.contact_resistance_m2_k_per_w,
            [
                (
                    faces.cells.astype(np.int64, copy=False),
                    faces.axis,
                    faces.temperature_k,
                    faces.resistance_m2_k_per_w,
                )
                for faces in problem.outer_faces
            ],
            [(axis, *problem.reduced_contacts(axis)) for axis in AXES],
            None
            if problem.metal_contents is None
            else (problem.metal_contents.cells, problem.metal_contents.contents),
        )

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """See :meth:`mrfoundry.solid.update_step.UpdateStep.advance`.

        Raises:
            ValueError: for arrays, a time step or a number of threads it cannot use, and for a
                value inside the domain that is not finite, before it writes anything; or when an
                enthalpy leaves the table of its material, and ``new`` is of no use then.
        """
        return self._core.advance(
            old.enthalpy_j_per_m3,
            old.temperature_k,
            new.enthalpy_j_per_m3,
            new.temperature_k,
            time_step_s,
            threads=self._threads,
        )

    def split(self, box: CellBox) -> SplitStep:
        """The step apart for the cells of ``box`` and those around it: the same core, on the same
        arrays, with the bits of the reference as well."""
        return _NativeSplitStep(self._core, box, self._threads)


class _NativeSplitStep:
    """The step of the core for a box and the cells around it."""

    def __init__(self, core: ConductionStep, box: CellBox, threads: int) -> None:
        self._core = core
        self._box = box
        self._threads = threads

    def advance_box(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        """See :meth:`mrfoundry.solid.cell_box.SplitStep.advance_box`."""
        return self._core.advance_box(
            old.enthalpy_j_per_m3,
            old.temperature_k,
            new.enthalpy_j_per_m3,
            new.temperature_k,
            time_step_s,
            self._box.lower,
            self._box.upper,
            heat,
            threads=self._threads,
        )

    def advance_around(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        """See :meth:`mrfoundry.solid.cell_box.SplitStep.advance_around`."""
        return self._core.advance_around(
            old.enthalpy_j_per_m3,
            old.temperature_k,
            new.enthalpy_j_per_m3,
            new.temperature_k,
            time_step_s,
            self._box.lower,
            self._box.upper,
            heat,
            threads=self._threads,
        )
