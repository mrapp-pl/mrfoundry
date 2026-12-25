"""The problem a filling prototype solves, and the interface every prototype offers.

SI units everywhere. Arrays have the shape (nx, ny, nz); cell (i, j, k) has its center at
((i, j, k) + 0.5) * dx_m, as in ``mrfoundry.mesh.VoxelGrid``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import IntEnum
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

Floats = NDArray[np.float64]
Bools = NDArray[np.bool_]


class CellType(IntEnum):
    """What a cell of the grid is. Outside the grid lies a SLIP wall unless the axis is periodic."""

    OPEN = 0
    """Can hold liquid; empty cells hold air at gauge pressure 0 (a vented mold)."""
    WALL = 1
    """Solid; the liquid sticks to it (no slip)."""
    SLIP = 2
    """Solid; no flow through it, no friction. Also stands for a plane of symmetry."""
    INLET = 3
    """Always full of liquid that moves with ``inlet_velocity_m_per_s``."""
    PRESSURE_INLET = 4
    """Always full of liquid; velocity is free.

    ``inlet_pressure_pa`` is the gauge pressure of the resting metal in the basin at the height of
    the cell center, a total pressure: metal that enters at speed u has rho u^2 / 2 less.
    """
    OUTFLOW = 5
    """Gauge pressure 0; liquid that enters disappears and is counted. Also a vent for air."""


@dataclass(frozen=True)
class Gate:
    """A cross-section where the mean velocity is measured (an ingate)."""

    axis: int
    cells: Bools


@dataclass(frozen=True)
class Case:
    """One filling problem."""

    name: str
    dx_m: float
    cell_type: NDArray[np.uint8]
    fill0: Floats
    """Liquid fraction at time 0, from 0 to 1, in OPEN cells."""
    end_time_s: float
    gravity_m_per_s2: tuple[float, float, float] = (0.0, 0.0, -10.0)
    """Default: a round fictitious value, so that references can be checked by hand."""
    density_kg_per_m3: float = 7000.0
    """FICTITIOUS metal."""
    kinematic_viscosity_m2_per_s: float = 1.0e-6
    """FICTITIOUS metal."""
    velocity0_m_per_s: tuple[float, float, float] = (0.0, 0.0, 0.0)
    inlet_velocity_m_per_s: tuple[float, float, float] = (0.0, 0.0, 0.0)
    inlet_pressure_pa: float = 0.0
    inlet_stop_time_s: float = float("inf")
    """After this time INLET cells act as SLIP walls."""
    periodic: tuple[bool, bool, bool] = (False, False, False)
    velocity_scale_m_per_s: float = 1.0
    """Largest speed to expect; a method may use it to choose its time step."""
    gates: dict[str, Gate] = field(default_factory=dict)
    info: dict[str, Any] = field(default_factory=dict)
    """Reference values and dimensions of the case."""

    @property
    def shape(self) -> tuple[int, int, int]:
        nx, ny, nz = self.cell_type.shape
        return nx, ny, nz

    @property
    def open(self) -> Bools:
        return np.asarray(self.cell_type == CellType.OPEN)

    @property
    def cavity_volume_m3(self) -> float:
        return float(self.open.sum()) * self.dx_m**3


class Solver(Protocol):
    """What a prototype offers. ``make_solver(case, **options)`` in ``<method>/solver.py``."""

    time_s: float
    steps: int

    def advance(self, time_s: float) -> None:
        """Go on to the given time (exactly, or to the first step at or after it)."""

    @property
    def fill(self) -> Floats:
        """Liquid fraction of every cell; 0 in cells that are not OPEN."""

    @property
    def velocity_m_per_s(self) -> Floats:
        """Velocity at the cell centers, shape (nx, ny, nz, 3); 0 where there is no liquid."""

    @property
    def pressure_pa(self) -> Floats:
        """Gauge pressure at the cell centers; 0 where there is no liquid."""

    @property
    def inflow_m3(self) -> float:
        """Volume that has entered through inlets since time 0."""

    @property
    def outflow_m3(self) -> float:
        """Volume that has left through OUTFLOW cells since time 0."""

    @property
    def memory_bytes(self) -> int:
        """Bytes of all arrays that grow with the grid."""


def transformed(case: Case, order: tuple[int, int, int], flip: tuple[bool, bool, bool]) -> Case:
    """The same problem on a turned (``order`` of the axes) and mirrored grid."""

    def scalar(a: Any) -> Any:
        return to_grid(a, order, flip)

    def vector(v: tuple[float, float, float]) -> tuple[float, float, float]:
        w = [(-1.0 if flip[a] else 1.0) * v[order[a]] for a in range(3)]
        return w[0], w[1], w[2]

    gates = {k: Gate(order.index(g.axis), scalar(g.cells)) for k, g in case.gates.items()}
    p = case.periodic
    return replace(
        case,
        cell_type=scalar(case.cell_type),
        fill0=scalar(case.fill0),
        gravity_m_per_s2=vector(case.gravity_m_per_s2),
        velocity0_m_per_s=vector(case.velocity0_m_per_s),
        inlet_velocity_m_per_s=vector(case.inlet_velocity_m_per_s),
        periodic=(p[order[0]], p[order[1]], p[order[2]]),
        gates=gates,
    )


def to_grid(a: Any, order: tuple[int, int, int], flip: tuple[bool, bool, bool]) -> Any:
    b = np.transpose(a, order)
    return np.ascontiguousarray(np.flip(b, [i for i in range(3) if flip[i]]))


def from_grid(a: Any, order: tuple[int, int, int], flip: tuple[bool, bool, bool]) -> Any:
    """Undo :func:`to_grid` for a scalar field."""
    b = np.flip(a, [i for i in range(3) if flip[i]])
    return np.ascontiguousarray(np.transpose(b, np.argsort(order)))
