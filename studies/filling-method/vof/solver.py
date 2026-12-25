"""Volume of fluid with a pressure projection on a staggered grid: the wrapper of solver.cpp."""

from __future__ import annotations

import ctypes
from pathlib import Path
from typing import Any

import numpy as np
from common.case import Case, Floats
from common.native import load

DEFAULTS: dict[str, float] = {
    "cfl": 0.4,
    "theta_min": 1e-4,
    "tolerance": 1e-7,
    "void_steps": 10.0,
    "capped_fill": 0.95,
    "wave_factor": 0.25,
    "void_time_s": 0.0,
    "order": 1.0,
    "static_head": 0.0,
    "threads": 1.0,
    "max_iterations": 2000.0,
}
"""Tuning numbers in the order of ``Params`` in solver.cpp; NOTES.md says what each one does."""

NUMBERS = (
    "time_s",
    "steps",
    "inflow_m3",
    "outflow_m3",
    "memory_bytes",
    "clipped_cells",
    "moved_cells",
    "iterations",
    "largest_excess",
    "substeps",
    "steps_not_converged",
    "momentum_s",
    "interface_s",
    "pressure_s",
    "extrapolation_s",
    "fill_s",
)


def _library() -> ctypes.CDLL:
    lib = load(Path(__file__).with_name("solver.cpp"))
    p = ctypes.c_void_p
    lib.vof_create.restype, lib.vof_create.argtypes = p, [p] * 7
    lib.vof_destroy.restype, lib.vof_destroy.argtypes = None, [p]
    lib.vof_advance.restype, lib.vof_advance.argtypes = None, [p, ctypes.c_double]
    lib.vof_fields.restype, lib.vof_fields.argtypes = None, [p] * 4
    lib.vof_numbers.restype, lib.vof_numbers.argtypes = None, [p] * 2
    return lib


class VofSolver:
    """Implements ``common.case.Solver``."""

    def __init__(self, case: Case, **options: Any) -> None:
        unknown = set(options) - set(DEFAULTS)
        if unknown:
            raise ValueError(f"unknown options: {sorted(unknown)}")
        self._lib = _library()
        self._shape = case.shape
        stop = min(case.inlet_stop_time_s, 1e300)
        physics = np.array(
            [
                case.dx_m,
                case.density_kg_per_m3,
                case.kinematic_viscosity_m2_per_s,
                case.inlet_pressure_pa,
                stop,
                *case.gravity_m_per_s2,
                *case.inlet_velocity_m_per_s,
            ],
            dtype=np.float64,
        )
        arrays = (
            np.array(case.shape, dtype=np.int32),
            np.ascontiguousarray(case.cell_type, dtype=np.uint8),
            np.ascontiguousarray(case.fill0, dtype=np.float64),
            np.array(case.velocity0_m_per_s, dtype=np.float64),
            physics,
            np.array(case.periodic, dtype=np.int32),
            np.array([{**DEFAULTS, **options}[k] for k in DEFAULTS], dtype=np.float64),
        )
        self._handle = self._lib.vof_create(*(a.ctypes.data for a in arrays))
        self._fields: tuple[Floats, Floats, Floats] | None = None

    def __del__(self) -> None:
        if getattr(self, "_handle", None):
            self._lib.vof_destroy(self._handle)
            self._handle = None

    def advance(self, time_s: float) -> None:
        self._lib.vof_advance(self._handle, time_s)
        self._fields = None

    def _read(self) -> tuple[Floats, Floats, Floats]:
        if self._fields is None:
            fill, velocity = np.zeros(self._shape), np.zeros((*self._shape, 3))
            pressure = np.zeros(self._shape)
            self._lib.vof_fields(
                self._handle, fill.ctypes.data, velocity.ctypes.data, pressure.ctypes.data
            )
            self._fields = fill, velocity, pressure
        return self._fields

    @property
    def numbers(self) -> dict[str, float]:
        """Time, steps, volumes and the inner counters of the solver."""
        out = np.zeros(len(NUMBERS))
        self._lib.vof_numbers(self._handle, out.ctypes.data)
        return dict(zip(NUMBERS, out.tolist(), strict=True))

    @property
    def fill(self) -> Floats:
        return self._read()[0]

    @property
    def velocity_m_per_s(self) -> Floats:
        return self._read()[1]

    @property
    def pressure_pa(self) -> Floats:
        return self._read()[2]

    @property
    def time_s(self) -> float:
        return self.numbers["time_s"]

    @property
    def steps(self) -> int:
        return int(self.numbers["steps"])

    @property
    def inflow_m3(self) -> float:
        return self.numbers["inflow_m3"]

    @property
    def outflow_m3(self) -> float:
        return self.numbers["outflow_m3"]

    @property
    def memory_bytes(self) -> int:
        return int(self.numbers["memory_bytes"])


def make_solver(case: Case, **options: Any) -> VofSolver:
    return VofSolver(case, **options)
