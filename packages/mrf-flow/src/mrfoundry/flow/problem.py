"""The problem that a filling solver solves, and the state that it returns."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from numbers import Real

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.validity import is_normal_positive

__all__ = ["MODEL_LIMITS", "FillingProblem", "FillingState"]


def _number(value: object, name: str) -> float:
    if isinstance(value, bool | np.bool_) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number, not {value!r}")
    return float(value)


def _positive(value: object, name: str) -> float:
    number = _number(value, name)
    if not is_normal_positive(number):
        raise ValueError(f"{name} must be positive and finite, not {value!r}")
    return number


def _vector(values: Sequence[float], name: str) -> tuple[float, float, float]:
    if len(values) != 3:
        raise ValueError(f"{name} must have three components, not {len(values)}")
    x, y, z = (_number(v, name) for v in values)
    if not all(math.isfinite(v) for v in (x, y, z)):
        raise ValueError(f"{name} must be finite, not {values!r}")
    return x, y, z


def _cells(values: object, name: str) -> NDArray[np.bool_]:
    array = np.asarray(values)
    if array.dtype != np.bool_:
        raise TypeError(f"{name} must be an array of bool, not of {array.dtype}")
    if array.ndim != 3 or 0 in array.shape:
        raise ValueError(f"{name} must have three axes with cells, not the shape {array.shape}")
    array = array.copy()
    array.setflags(write=False)
    return array


def _check_inlets(
    open_cells: NDArray[np.bool_], inlets: NDArray[np.bool_], velocity: tuple[float, float, float]
) -> None:
    """A ValueError unless the inlets deliver metal and none draws metal out."""
    delivers = False
    for axis, speed in enumerate(velocity):
        opened, inlet = np.moveaxis(open_cells, axis, 0), np.moveaxis(inlets, axis, 0)
        for faces, sign in (
            (inlet[:-1] & opened[1:], 1.0),
            (opened[:-1] & inlet[1:], -1.0),
        ):
            if faces.any() and sign * speed < 0.0:
                raise ValueError(
                    f"inlet_velocity_m_per_s {velocity} points from an open cell into an inlet"
                )
            delivers |= bool(faces.any()) and sign * speed > 0.0
    if not delivers:
        raise ValueError(
            f"no inlet cell delivers metal: with the velocity {velocity} none flows into an open "
            "cell beside it"
        )


MODEL_LIMITS = (
    "Walls have no friction and the metal has no viscosity. A time to fill through a sprue or a "
    "thin channel cannot be trusted.",
    "Empty space has the pressure 0 everywhere, as with perfect vents. Enclosed air neither holds "
    "the metal back nor stays as a bubble.",
    "No air gets between the metal and a wall. Metal that fills a space up to a closed top can "
    "hang there by its suction and does not drain as it should.",
    "The metal does not cool and does not freeze.",
    "Not compared with a casting, a water model or an experiment.",
)
"""What the model leaves out, for everyone who reads a result."""


@dataclass(frozen=True, eq=False)
class FillingProblem:
    """Metal that flows into the open cells of a grid of cubic cells.

    All arrays have the shape (nx, ny, nz) of the grid, like those of ``mrfoundry.mesh.VoxelGrid``.
    Cells that are neither open nor an inlet are solid, and so is everything outside the grid.
    Metal slides along solid cells without friction. Empty space has the gauge pressure 0
    everywhere, as in a mold with perfect vents.
    """

    voxel_size_m: float
    open_cells: NDArray[np.bool_]
    """Cells that metal can fill."""
    density_kg_per_m3: float
    gravity_m_per_s2: tuple[float, float, float]
    initial_fill: NDArray[np.float64] | None = None
    """Share of each open cell that holds metal at rest at time zero, 0 to 1; None is empty."""
    inlet_cells: NDArray[np.bool_] | None = None
    """Cells outside the cavity that are always full of metal moving with the inlet velocity."""
    inlet_velocity_m_per_s: tuple[float, float, float] = (0.0, 0.0, 0.0)
    inlet_stop_time_s: float = math.inf
    """From this time on the inlets are closed."""

    def __post_init__(self) -> None:
        put = object.__setattr__
        put(self, "voxel_size_m", _positive(self.voxel_size_m, "voxel_size_m"))
        put(self, "density_kg_per_m3", _positive(self.density_kg_per_m3, "density_kg_per_m3"))
        put(self, "gravity_m_per_s2", _vector(self.gravity_m_per_s2, "gravity_m_per_s2"))
        velocity = _vector(self.inlet_velocity_m_per_s, "inlet_velocity_m_per_s")
        put(self, "inlet_velocity_m_per_s", velocity)
        stop = _number(self.inlet_stop_time_s, "inlet_stop_time_s")
        if not stop >= 0.0:
            raise ValueError(f"inlet_stop_time_s must not be negative, not {stop!r}")
        put(self, "inlet_stop_time_s", stop)

        open_cells = _cells(self.open_cells, "open_cells")
        if not open_cells.any():
            raise ValueError("open_cells has no open cell: there is nothing to fill")
        put(self, "open_cells", open_cells)
        inlets = np.zeros_like(open_cells) if self.inlet_cells is None else self.inlet_cells
        inlets = _cells(inlets, "inlet_cells")
        if inlets.shape != open_cells.shape:
            raise ValueError(
                f"inlet_cells has the shape {inlets.shape}, open_cells {open_cells.shape}"
            )
        if np.any(inlets & open_cells):
            raise ValueError("a cell cannot be open and an inlet")
        put(self, "inlet_cells", inlets)
        if inlets.any():
            _check_inlets(open_cells, inlets, velocity)

        fill = np.zeros(open_cells.shape) if self.initial_fill is None else self.initial_fill
        fill = np.asarray(fill)
        if fill.dtype.kind not in "iuf":
            raise TypeError(f"initial_fill must be real numbers, not an array of {fill.dtype}")
        if fill.shape != open_cells.shape:
            raise ValueError(
                f"initial_fill has the shape {fill.shape}, open_cells {open_cells.shape}"
            )
        fill = fill.astype(np.float64)
        if not np.all((fill >= 0.0) & (fill <= 1.0)):
            raise ValueError("initial_fill must be from 0 to 1 in every cell")
        if np.any(fill[~open_cells] > 0.0):
            raise ValueError("initial_fill puts metal into a cell that is not open")
        fill.setflags(write=False)
        put(self, "initial_fill", fill)


@dataclass(frozen=True, eq=False)
class FillingState:
    """The flow at one time."""

    time_s: float
    steps: int
    fill: NDArray[np.float64]
    """Share of each cell that holds metal. It can exceed 1 by a little for one step."""
    velocity_m_per_s: NDArray[np.float64]
    """Mean of the velocities on opposite faces, shape (nx, ny, nz, 3); 0 in empty cells. It
    belongs to a time half a step before ``time_s``."""
    pressure_pa: NDArray[np.float64]
    """Gauge pressure at the cell centers, the mean over the last step; 0 in cells without a
    calculated pressure. When metal hits a wall or closes a void, the peak grows as the step gets
    shorter: it is not the pressure on a mold."""
    inflow_m3: float
    """Metal that has entered through the inlets."""
    rounded_volume_m3: float
    """Sum of the volumes added or removed when a fill next to 0 or 1 was set to 0 or 1."""
    model_limits: tuple[str, ...] = MODEL_LIMITS
    """What the model leaves out (:data:`MODEL_LIMITS`)."""
