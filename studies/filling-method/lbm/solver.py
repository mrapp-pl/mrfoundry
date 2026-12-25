"""Candidate B: free-surface lattice Boltzmann method. SI outside, lattice units inside."""

from __future__ import annotations

import ctypes
import math
from pathlib import Path
from typing import Any

import numpy as np
from common.case import Case, CellType, Floats
from common.native import load
from scipy import sparse
from scipy.sparse.linalg import bicgstab

CS2 = 1.0 / 3.0
"""Speed of sound squared of the lattice, in cells squared per step squared."""

DEFAULTS: dict[str, float] = {
    "lattice_speed": 0.1,
    "viscosity_floor": 0.0,
    "smagorinsky": 0.1,
    "bulk_rate": 1.0,
    "odd_rate": -1.0,
    "magic": 3.0 / 16.0,
    "resolved_viscosity": 0.01,
    "fourth_rate": 1.0,
    "max_speed": 0.35,
    "fill_margin": 1e-3,
    "surface_correction": 1.0,
    "gradient_filter": 0.1,
    "lonely_fill": 0.1,
    "total_head": 1.0,
    "hop_droplets": 1.0,
    "wet_links": 1.0,
    "aimed_excess": 1.0,
    "loose_spray": 1.0,
    "light_neighbors": 0.5,
    "free_edges": 1.0,
    "geometric_fill": 0.0,
    "start_pressure": 1.0,
    "threads": 1,
}
"""Every tuning number, in lattice units. NOTES.md explains each."""

STATS = (
    "inflow",
    "outflow",
    "mass_without_place",
    "mass_moved_far",
    "max_speed",
    "min_density",
    "max_density",
    "mean_viscosity",
    "max_viscosity",
    "speed_cuts",
    "liquid_cells",
    "interface_cells",
)


class LatticeUnits:
    """The one place where SI becomes lattice units and back.

    One cell is the unit of length, one step the unit of time, the reference density the unit
    of density. The step follows from the lattice speed that the largest expected speed gets.
    """

    def __init__(self, case: Case, lattice_speed: float) -> None:
        self.dx_m = case.dx_m
        self.density_kg_per_m3 = case.density_kg_per_m3
        self.dt_s = lattice_speed * case.dx_m / case.velocity_scale_m_per_s
        if math.isfinite(case.inlet_stop_time_s):  # the inlet closes at the end of a step
            self.dt_s = case.inlet_stop_time_s / math.ceil(case.inlet_stop_time_s / self.dt_s)
        self.speed_m_per_s = self.dx_m / self.dt_s

    def velocity(self, v_m_per_s: Any) -> Any:
        return np.asarray(v_m_per_s, dtype=float) / self.speed_m_per_s

    def acceleration(self, a_m_per_s2: Any) -> Any:
        return np.asarray(a_m_per_s2, dtype=float) * self.dt_s**2 / self.dx_m

    def viscosity(self, nu_m2_per_s: float) -> float:
        return nu_m2_per_s * self.dt_s / self.dx_m**2

    def viscosity_m2_per_s(self, nu: float) -> float:
        return nu * self.dx_m**2 / self.dt_s

    def pressure(self, p_pa: float) -> float:
        return p_pa / (self.density_kg_per_m3 * self.speed_m_per_s**2)

    def pressure_pa(self, p: Any) -> Any:
        return p * self.density_kg_per_m3 * self.speed_m_per_s**2


class FreeSurfaceLbm:
    """Solver of common/case.py."""

    def __init__(self, case: Case, **options: Any) -> None:
        unknown = set(options) - set(DEFAULTS)
        if unknown:
            raise ValueError(f"unknown options: {sorted(unknown)}")
        o = {**DEFAULTS, **options}
        self.options, self.case = o, case
        self.units = LatticeUnits(case, o["lattice_speed"])
        self.steps = 0
        self.time_s = 0.0
        gravity = self.units.acceleration(case.gravity_m_per_s2)
        self.molecular_viscosity = self.units.viscosity(case.kinematic_viscosity_m2_per_s)
        viscosity = max(self.molecular_viscosity, o["viscosity_floor"], 1e-9)
        odd_rate = o["odd_rate"]
        if odd_rate < 0:
            odd_rate = 0.0 if viscosity >= o["resolved_viscosity"] else 1.0
        values = np.array(
            [
                *gravity,
                *self.units.velocity(case.inlet_velocity_m_per_s),
                self.units.pressure(case.inlet_pressure_pa),
                viscosity,
                o["smagorinsky"],
                o["bulk_rate"],
                odd_rate,
                o["magic"],
                o["fourth_rate"],
                o["max_speed"],
                o["fill_margin"],
                o["surface_correction"],
                o["gradient_filter"],
                o["lonely_fill"],
                o["total_head"],
                o["hop_droplets"],
                o["wet_links"],
                o["aimed_excess"],
                o["loose_spray"],
                o["light_neighbors"],
                o["free_edges"],
            ],
            dtype=np.float64,
        )
        self._lib = _library()
        cell_type = np.ascontiguousarray(case.cell_type, dtype=np.uint8)
        fill = np.where(case.open, case.fill0, 0.0)
        pressure = (
            starting_pressure(case, fill, gravity) if o["start_pressure"] else np.zeros(fill.shape)
        )
        rho = 1.0 + pressure / CS2
        velocity = np.ascontiguousarray(self.units.velocity(case.velocity0_m_per_s))
        self._handle = ctypes.c_void_p(
            self._lib.lbm_create(
                (ctypes.c_int * 3)(*case.shape),
                cell_type.ctypes.data_as(ctypes.c_void_p),
                (ctypes.c_int * 3)(*map(int, case.periodic)),
                _pointer(values),
                int(o["threads"]),
            )
        )
        fill = np.ascontiguousarray(fill, dtype=np.float64)
        self._lib.lbm_start(self._handle, _pointer(fill), _pointer(rho), _pointer(velocity))
        self._stop_step = (
            round(case.inlet_stop_time_s / self.units.dt_s)
            if math.isfinite(case.inlet_stop_time_s)
            else None
        )
        self._cache: tuple[int, Floats, Floats, Floats] | None = None

    def __del__(self) -> None:
        if getattr(self, "_handle", None):
            self._lib.lbm_destroy(self._handle)

    def advance(self, time_s: float) -> None:
        target = math.ceil(time_s / self.units.dt_s - 1e-9)
        if self._stop_step is not None and self.steps < self._stop_step <= target:
            self._run(self._stop_step - self.steps)
            self._lib.lbm_stop_inlet(self._handle)
        self._run(target - self.steps)

    def _run(self, count: int) -> None:
        if count > 0:
            self._lib.lbm_steps(self._handle, count)
            self.steps += count
            self.time_s = self.steps * self.units.dt_s

    def _fields(self) -> tuple[int, Floats, Floats, Floats]:
        if self._cache is None or self._cache[0] != self.steps:
            shape = self.case.shape
            fill, velocity, pressure = np.zeros(shape), np.zeros((*shape, 3)), np.zeros(shape)
            self._lib.lbm_fields(
                self._handle,
                _pointer(fill),
                _pointer(velocity),
                _pointer(pressure),
                int(self.options["geometric_fill"]),
            )
            velocity *= self.units.speed_m_per_s
            self._cache = (self.steps, fill, velocity, self.units.pressure_pa(pressure))
        return self._cache

    @property
    def fill(self) -> Floats:
        """Mass over reference density and cell volume: above 1 by the compression."""
        return self._fields()[1]

    @property
    def velocity_m_per_s(self) -> Floats:
        return self._fields()[2]

    @property
    def pressure_pa(self) -> Floats:
        return self._fields()[3]

    @property
    def stats(self) -> dict[str, float]:
        """Totals and extremes in lattice units."""
        out = np.zeros(len(STATS))
        self._lib.lbm_totals(self._handle, _pointer(out))
        return dict(zip(STATS, out.tolist(), strict=True))

    @property
    def inflow_m3(self) -> float:
        return self.stats["inflow"] * self.case.dx_m**3

    @property
    def outflow_m3(self) -> float:
        return self.stats["outflow"] * self.case.dx_m**3

    @property
    def memory_bytes(self) -> int:
        return int(self._lib.lbm_bytes(self._handle))


def make_solver(case: Case, **options: Any) -> FreeSurfaceLbm:
    return FreeSurfaceLbm(case, **options)


def _pointer(a: Any) -> Any:
    return a.ctypes.data_as(ctypes.POINTER(ctypes.c_double))


def _library() -> ctypes.CDLL:
    lib = load(Path(__file__).with_name("solver.cpp"))
    doubles = ctypes.POINTER(ctypes.c_double)
    handle = ctypes.c_void_p
    lib.lbm_create.restype = handle
    lib.lbm_create.argtypes = [handle, handle, handle, doubles, ctypes.c_int]
    lib.lbm_destroy.argtypes = [handle]
    lib.lbm_start.argtypes = [handle, doubles, doubles, doubles]
    lib.lbm_steps.argtypes = [handle, ctypes.c_int64]
    lib.lbm_stop_inlet.argtypes = [handle]
    lib.lbm_fields.argtypes = [handle, doubles, doubles, doubles, ctypes.c_int]
    lib.lbm_totals.argtypes = [handle, doubles]
    lib.lbm_bytes.argtypes = [handle]
    lib.lbm_bytes.restype = ctypes.c_int64
    return lib


def starting_pressure(case: Case, fill: Floats, gravity: Floats) -> Floats:
    """Gauge pressure at time 0 of the incompressible liquid, in lattice units.

    div(grad p - g) = 0 in the liquid, no flow through walls, p = 0 at the surface. It is the
    depth of water in a vessel at rest and 0 in a falling body, so neither starts with a bang.
    """
    wet = fill > 0
    air = (case.open & ~wet) | (case.cell_type == CellType.OUTFLOW)
    result = np.zeros(fill.shape)
    count = int(wet.sum())
    if count == 0 or not air.any() or not np.any(gravity):
        return result
    number = np.full(fill.shape, -1)
    number[wet] = np.arange(count)
    here = number[wet]
    diagonal, right = np.zeros(count), np.zeros(count)
    rows, columns, values = [], [], []
    surface = np.zeros(count, bool)
    below = np.full(count, -1)
    for axis in range(3):
        for sign in (-1, 1):
            other, gas = _shifted(number, axis, sign, case, -1), _shifted(air, axis, sign, case, 0)
            other, gas = other[wet], gas[wet].astype(bool)
            near = other >= 0
            rows.append(here[near])
            columns.append(other[near])
            values.append(np.ones(int(near.sum())))
            diagonal -= near + 2.0 * gas
            right += sign * gravity[axis] * (near | gas)
            back = _shifted(number, axis, -sign, case, -1)[wet]
            surface |= gas
            below = np.where(gas, back, below)
    r, c, v = np.concatenate(rows), np.concatenate(columns), np.concatenate(values)
    # A partly full cell at the surface: p on the line through the cell below and the surface.
    partial = surface & (fill[wet] < 1)
    height = fill[wet] - 0.5
    keep = ~partial[r]
    r, c, v = r[keep], c[keep], v[keep]
    diagonal[partial], right[partial] = 1.0, 0.0
    linked = np.nonzero(partial & (below >= 0))[0]
    r = np.concatenate([r, here, linked])
    c = np.concatenate([c, here, below[linked]])
    v = np.concatenate([v, diagonal, -height[linked] / (1 + height[linked])])
    diagonal = np.where(diagonal == 0, 1.0, diagonal)
    matrix = sparse.csr_matrix((v, (r, c)), (count, count))
    scale = sparse.diags_array(1 / diagonal)
    solution, status = bicgstab(scale @ matrix, right / diagonal, rtol=1e-13, maxiter=20000)
    if status < 0:
        raise ArithmeticError("starting pressure not found")
    result[wet] = solution
    return result


def _shifted(a: Any, axis: int, sign: int, case: Case, outside: int) -> Any:
    """The value of the neighbor on the side ``sign`` of every cell."""
    b = np.roll(a, -sign, axis)
    if not case.periodic[axis]:
        edge = [slice(None)] * 3
        edge[axis] = slice(-1, None) if sign > 0 else slice(0, 1)
        b[tuple(edge)] = outside
    return b
