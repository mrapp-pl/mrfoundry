"""The fast solver for the filling of a mold: the scheme of the reference solver in C++."""

from __future__ import annotations

import os
from typing import cast

import numpy as np

from mrfoundry.flow import scheme
from mrfoundry.flow.problem import FillingProblem, FillingState
from mrfoundry.native import FillingFlow

__all__ = ["FillingSolver"]

_STEPS_AT_ONCE = 20
"""Python looks for an interrupt from the keyboard after so many steps."""

_MOST_THREADS = 1024
"""The most that ``FillingFlow`` takes."""

_NUMBERS = (
    "courant_number",
    "max_transport_courant_number",
    "wave_step_factor",
    "solved_fill",
    "capped_fill",
    "almost_full",
    "almost_empty",
    "min_surface_distance",
    "max_surface_distance",
    "drop_end_fill",
    "rounding_fill",
    "smallest_way",
    "full_region_room",
    "extrapolated_layers",
    "settle_passes",
    "pressure_tolerance",
)


class FillingSolver:
    """Fills the mold of ``problem`` step by step.

    Same scheme and same interface as :class:`mrfoundry.flow.ReferenceFillingSolver`. The pressure
    comes from an iteration instead of a direct solution, so the two agree within a tolerance and
    not to the last bit (docs/theory/filling-solver.md, "The fast solver"). After the first splash
    any such difference grows, and only sums and means can be compared.

    ``threads`` changes the time of the calculation and nothing else; None is one for each core.
    """

    def __init__(self, problem: FillingProblem, *, threads: int | None = None) -> None:
        if threads is None:
            threads = min(os.process_cpu_count() or 1, _MOST_THREADS)
        whole = isinstance(threads, int) and not isinstance(threads, bool)
        if not whole or not 1 <= threads <= _MOST_THREADS:
            raise ValueError(
                f"threads must be a whole number from 1 to {_MOST_THREADS}, not {threads!r}"
            )
        self.problem = problem
        self.threads = threads
        # Set in FillingProblem.__post_init__.
        assert problem.inlet_cells is not None
        assert problem.initial_fill is not None
        self._flow = FillingFlow(
            np.ascontiguousarray(problem.open_cells, dtype=np.uint8),
            np.ascontiguousarray(problem.inlet_cells, dtype=np.uint8),
            np.ascontiguousarray(problem.initial_fill),
            problem.voxel_size_m,
            problem.gravity_m_per_s2,
            problem.inlet_velocity_m_per_s,
            problem.inlet_stop_time_s,
            {name: getattr(scheme, name.upper()) for name in _NUMBERS},
        )

    @property
    def time_s(self) -> float:
        return cast(float, self._flow.progress()["time_s"])

    @property
    def steps(self) -> int:
        return cast(int, self._flow.progress()["steps"])

    @property
    def full_time_s(self) -> float | None:
        """Time at which the last region with an inlet was full, or None."""
        return self._flow.progress()["full_time_s"]

    @property
    def memory_bytes(self) -> int:
        """Memory of the arrays of the solver."""
        return cast(int, self._flow.progress()["bytes"])

    @property
    def mean_pressure_cycles(self) -> float:
        """Cycles of the pressure solver for one solution, over the run so far."""
        progress = self._flow.progress()
        solutions = cast(int, progress["pressure_solutions"])
        return cast(int, progress["pressure_cycles"]) / solutions if solutions else 0.0

    def advance(self, time_s: float) -> None:
        """Go on to exactly ``time_s``.

        Raises:
            ValueError: ``time_s`` lies in the past or is not finite.
            RuntimeError: The pressure did not settle or a fill is no number. The solver is then of
                no more use, and every further call says so.
        """
        while not self._flow.advance(time_s, max_steps=_STEPS_AT_ONCE, threads=self.threads):
            pass

    def state(self) -> FillingState:
        """The flow now, as arrays of the grid."""
        progress = self._flow.progress()
        cell_m3 = self.problem.voxel_size_m**3
        density = self.problem.density_kg_per_m3
        return FillingState(
            time_s=cast(float, progress["time_s"]),
            steps=cast(int, progress["steps"]),
            fill=self._flow.fill(),
            velocity_m_per_s=self._flow.velocity_m_per_s(),
            pressure_pa=self._flow.pressure_over_density_m2_per_s2() * density,
            inflow_m3=cast(float, progress["inflow_cells"]) * cell_m3,
            rounded_volume_m3=cast(float, progress["rounded_cells"]) * cell_m3,
        )
