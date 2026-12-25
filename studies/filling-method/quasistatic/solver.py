"""Quasi-static mold filling: pools, pools with a front, or a pressure-driven front.

See NOTES.md for the equations, the tuning numbers and what these models cannot say.
"""

from __future__ import annotations

import ctypes
import warnings
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
from common.case import Bools, Case, CellType, Floats
from common.native import load
from scipy import ndimage

LIB = load(Path(__file__).with_name("solver.cpp"))
_P = ctypes.c_void_p
for _name, _result in (
    ("eikonal", ctypes.c_int),
    ("carry", None),
    ("pools_new", _P),
    ("pools_free", None),
    ("pools_per_cell", ctypes.c_int64),
    ("pools_add", None),
    ("pools_fill", None),
    ("pools_level", ctypes.c_double),
    ("pools_events", ctypes.c_int64),
    ("pools_bytes", ctypes.c_int64),
    ("potential_new", _P),
    ("least_loss_flow", ctypes.c_int64),
    ("potential_free", None),
    ("potential_stop_inlet", None),
    ("potential_step", None),
    ("potential_state", None),
):
    getattr(LIB, _name).restype = _result

LARGEST_TILT = 0.5
"""Cap of the slope of the front; below 1 metal always prefers the way down."""
LEAST_WET = 0.1
"""Volume flow is divided by at least this liquid fraction when a speed is derived from it."""
THROAT_SLACK = 1.25
"""Sections up to this multiple of the smallest one belong to the throat."""
FLOW_TOLERANCE = 1e-6
"""Largest error of the balance of a cell, as a share of the whole flow, in the flow field."""
LARGEST_OVERFILL = 1e-3
"""From this excess of the liquid fraction on, ``potential`` warns."""
STEP_SHARE = 1.0 / 2000
"""Largest volume per step, as a share of the cavity, when the flow depends on the level."""
LEAST_REFUSED = 1e-9
"""Refused metal over the cavity from which on ``pools`` and ``combined`` warn."""


def make_solver(case: Case, model: str = "combined", **options: Any) -> Any:
    """``combined`` (default), ``pools`` (level surfaces only) or ``potential``."""
    if model == "potential":
        return PotentialSolver(case, **options)
    if model == "pools":
        return PoolSolver(case, front_head=0.0, **options)
    if model == "combined":
        return PoolSolver(case, **options)
    raise ValueError(f"unknown model {model!r}")


def _ptr(a: Any) -> Any:
    # NumPy gives results of mixed input the memory order it likes; the C++ code needs this one.
    if not a.flags["C_CONTIGUOUS"]:
        raise ValueError("array is not in C order")
    return a.ctypes.data_as(_P)


class _Common:
    """Geometry that both models need."""

    def __init__(self, case: Case, threads: int = 1) -> None:
        del threads  # accepted for the common interface; everything here is serial
        # C order everywhere: the C++ code counts cells that way.
        case = replace(
            case,
            cell_type=np.ascontiguousarray(case.cell_type),
            fill0=np.ascontiguousarray(case.fill0),
        )
        self.case = case
        self.time_s = 0.0
        self.steps = 0
        self.shape_c = np.array(case.shape, dtype=np.int32)
        self.wrap_c = np.array(case.periodic, dtype=np.int32)
        self.type_c = np.ascontiguousarray(case.cell_type, dtype=np.uint8)
        self.g_m_per_s2 = float(np.linalg.norm(case.gravity_m_per_s2))
        self.sink = case.cell_type == CellType.OUTFLOW
        self.inlet_m3_per_s = self._inlet_flow()

    def neighbor(self, a: Any, axis: int, side: int, outside: Any) -> Any:
        """The value of ``a`` in the neighbor of every cell (side 0: lower index)."""
        b = np.roll(a, 1 if side == 0 else -1, axis)
        if not self.case.periodic[axis]:
            edge: list[Any] = [slice(None)] * 3
            edge[axis] = 0 if side == 0 else -1
            b[tuple(edge)] = outside
        return b

    def beside(self, a: Bools) -> Bools:
        """Cells with a neighbor in ``a``."""
        found = np.zeros(a.shape, bool)
        for axis in range(3):
            for side in (0, 1):
                found |= self.neighbor(a, axis, side, False)
        return found

    def _inlet_flow(self) -> Floats:
        """Volume flow from INLET faces into every OPEN cell."""
        case = self.case
        flow = np.zeros(case.shape)
        inlet = case.cell_type == CellType.INLET
        for axis in range(3):
            u = case.inlet_velocity_m_per_s[axis]
            if u != 0.0:
                flow += self.neighbor(inlet, axis, 0 if u > 0 else 1, False) * abs(u)
        return flow * case.open * case.dx_m**2

    def cell_velocity(self, flow: list[Floats], fill: Floats, inlet: Floats) -> Floats:
        """Mean of the two face flows of each axis over the wetted part of the face."""
        case = self.case
        wet = np.maximum(fill, LEAST_WET) * case.dx_m**2
        u = np.zeros((*case.shape, 3))
        for axis in range(3):
            low = self.neighbor(flow[axis], axis, 0, 0.0)
            high = flow[axis].copy()
            v = case.inlet_velocity_m_per_s[axis]
            if v > 0:
                low += inlet
            elif v < 0:
                high -= inlet
            u[..., axis] = np.where(fill > 0.0, 0.5 * (low + high) / wet, 0.0)
        return u

    def _half_thickness(self, solid: Bools) -> tuple[Floats, Floats]:
        """Depth under the wall face, and that of the nearest ridge of this depth."""
        depth = ndimage.distance_transform_edt(~solid) - 0.5
        ridge = ~solid & (depth >= ndimage.maximum_filter(depth, size=3, mode="nearest") - 1e-9)
        index = ndimage.distance_transform_edt(~ridge, return_distances=False, return_indices=True)
        half = np.maximum(depth, depth[tuple(index)])
        # An even number of cells has no cell on its middle: the ridge lies between two of them.
        reach = half + 0.5
        thick = np.where(self._even(solid, index), reach, half)
        return np.where(solid, 1.0, depth) * self.case.dx_m, np.where(
            solid, 1.0, thick
        ) * self.case.dx_m

    def _even(self, solid: Bools, index: Any) -> Bools:
        """Whether the ridge next to a cell is two cells wide (an even wall)."""
        depth = ndimage.distance_transform_edt(~solid)
        twin = np.zeros(solid.shape, bool)
        for axis in range(3):
            for side in (0, 1):
                same = np.abs(self.neighbor(depth, axis, side, 0.0) - depth) < 1e-9
                wall = self.neighbor(depth, axis, 1 - side, 0.0) < depth - 1e-9
                twin |= same & wall & ~solid
        return np.asarray(twin[tuple(index)])


class PoolSolver(_Common):
    """Metal collects at the lowest place it can reach; time enters only through the volume."""

    def __init__(
        self,
        case: Case,
        front_head: float = 1.0,
        loss_heads: float = 0.0,
        flow: str = "least_loss",
        gate_loss_heads: float | None = None,
        junction_loss_heads: float | None = None,
        runner_loss_heads: float = 0.0,
        threads: int = 1,
    ) -> None:
        super().__init__(case, threads)
        case = self.case
        self.front_head, self.flow = front_head, flow
        self.speed_share = float((1.0 + loss_heads) ** -0.5)
        if flow not in ("least_loss", "path", "energy"):
            raise ValueError(f"unknown flow {flow!r}")
        if flow == "energy" and (gate_loss_heads is None or junction_loss_heads is None):
            # TODO(source): neither K nor K_f has one, so there is no default.
            raise ValueError("flow='energy' needs gate_loss_heads and junction_loss_heads")
        g = np.array(case.gravity_m_per_s2)
        self.axis = int(np.argmax(np.abs(g)))
        if self.g_m_per_s2 and np.abs(g).max() < self.g_m_per_s2 * (1 - 1e-9):
            raise ValueError("pools: gravity must point along a grid axis")
        self.down = 1 if g[self.axis] > 0 else 0
        # Height of the bottom of every cell in cells, counted against gravity.
        n = case.shape[self.axis]
        k = np.arange(n) if self.down == 0 else np.arange(n)[::-1]
        where = [1, 1, 1]
        where[self.axis] = n
        self.layer = np.zeros(case.shape) + k.reshape(where)
        if self.g_m_per_s2 == 0.0:
            self.layer = np.zeros(case.shape)
        self.liquid = np.where(case.open, case.fill0, 0.0)
        self._entered = self._left = 0.0  # m3
        self._sources: tuple[Any, Any, Any] = (None, None, None)
        self.refused_m3 = 0.0
        """Metal that should have come in but found no room."""
        self._warned = False
        self._handle: Any = None
        self._tank: _Tank | None = None
        self.head = self.gate_area_m2 = self.exit_layer = 0.0
        self.exit_cell = -1
        pressure = case.cell_type == CellType.PRESSURE_INLET
        self.pressure_fed = self.beside(pressure) & case.open
        self.source, self.shares = self.inlet_m3_per_s > 0.0, self.inlet_m3_per_s.copy()
        if self.pressure_fed.any():
            self.source, self.shares = self.pressure_fed, self.pressure_fed.astype(float)
        self._measure_distance()
        if self.pressure_fed.any():
            self._find_throat(pressure)
        self._build(self._tilt(self.inlet_m3_per_s.sum() or self._energy_flow(-np.inf)))
        if self.liquid.any():
            self._settle(start=True)
        self._velocity = np.zeros((*case.shape, 3))
        if flow == "energy":
            self._loss_heads = (gate_loss_heads, junction_loss_heads, runner_loss_heads)
            self._network = _Network.find(case, self.source, self.distance)
        solid = np.isin(case.cell_type, (CellType.WALL, CellType.SLIP))
        self._half = np.full(case.shape, case.dx_m)
        if solid.any():
            self._half = self._half_thickness(solid)[1]
        self._flow_pressure = np.zeros(case.shape)
        self.flow_iterations = 0
        self._mark = (0.0, self.liquid, self._entered, self._left)

    # --- geometry ---

    def _measure_distance(self) -> None:
        case = self.case
        self.distance = np.full(case.shape, np.inf)
        self.fed = np.zeros(case.shape, bool)  # cells that the first source reaches
        reach = np.where(case.open, 1, np.where(self.sink, 2, 0)).astype(np.uint8)
        orders = [np.empty(0, np.int32)]
        # First from the inlet, then from metal that stands where the inlet does not reach.
        for start in (self.source, self.liquid > 0.0):
            start = start & case.open & ~np.isfinite(self.distance)
            if not start.any():
                continue
            distance = np.where(start, 0.5 * case.dx_m, np.inf)
            order = np.empty(reach.size, np.int32)
            count = LIB.eikonal(
                _ptr(self.shape_c), _ptr(self.wrap_c), _ptr(reach), ctypes.c_double(case.dx_m),
                _ptr(distance), _ptr(order),
            )  # fmt: skip
            new = np.isfinite(distance) & ~np.isfinite(self.distance)
            self.distance[new] = distance[new]
            orders.append(order[:count][new.ravel()[order[:count]]])
            if len(orders) == 2:
                self.fed = new & case.open
        order = np.concatenate(orders)
        # Sinks last and far away: no path leads through them.
        is_sink = self.sink.ravel()[order]
        self.order = np.concatenate([order[~is_sink], order[is_sink]])
        self.path = np.where(self.sink & np.isfinite(self.distance), 1e9, self.distance)

    def _bins(self) -> tuple[Any, Any, int]:
        known = self.fed
        index = np.floor(self.distance[known] / self.case.dx_m).astype(int)
        return known, index, int(index.max()) + 1 if index.size else 1

    def _tilt(self, flow_m3_per_s: float) -> Floats:
        """Head in cells that the front needs to get to each cell (NOTES.md, "Front head")."""
        case, dx = self.case, self.case.dx_m
        if self.g_m_per_s2 == 0.0:
            return np.where(np.isfinite(self.distance), self.distance / dx, 0.0)
        if self.front_head == 0.0 or flow_m3_per_s <= 0.0:
            return np.zeros(case.shape)
        known, index, count = self._bins()
        below = self.neighbor(case.cell_type, self.axis, self.down, CellType.WALL)
        floor = known & (below != CellType.OPEN)
        cells = np.bincount(index[floor[known]], minlength=count)
        width = np.maximum(cells, 1) * dx  # cells * dx**2 of floor on a length dx of the way
        depth = (flow_m3_per_s**2 / (width**2 * self.g_m_per_s2)) ** (1 / 3) * (cells > 0)
        slope = np.minimum(self.front_head * depth / (count * dx), LARGEST_TILT)
        head = np.concatenate([[0.0], np.cumsum(slope)])
        d = np.where(known, self.distance / dx, 0.0)
        tilt = np.where(known, np.interp(d, np.arange(count + 1), head), 0.0)
        for axis in range(3):
            for side in (0, 1):
                near = self.neighbor(np.where(self.sink, 0.0, tilt), axis, side, 0.0)
                tilt = np.where(self.sink, np.maximum(tilt, near), tilt)
        # A vent above the cavity takes metal only when the surface has reached it everywhere.
        return np.where(self.sink & (below == CellType.OPEN), head[-1], tilt)

    def _find_throat(self, pressure: Bools) -> None:
        """The narrow part of the way in: its section, and where it ends."""
        case = self.case
        known, index, count = self._bins()
        section = np.bincount(index, minlength=count).astype(float)
        beyond = 1.0 - np.cumsum(section) / section.sum()
        first = np.nonzero((beyond >= 0.5) & (np.arange(count) > 0))[0]
        area = section[first]
        narrow = first[area <= THROAT_SLACK * area.min()]
        self.gate_area_m2 = float(np.median(section[narrow])) * case.dx_m**2
        flat = np.flatnonzero(known)[index == narrow[-1]]
        layers = self.layer.ravel()[flat] + 0.5
        self.exit_layer = float(layers.mean())
        self.exit_cell = int(flat[np.argmin(layers)])
        self.head = float(self.layer[pressure].mean()) + 0.5
        self.head += case.inlet_pressure_pa / self._weight_pa()

    def _weight_pa(self) -> float:
        """Pressure of a column of one cell."""
        return self.case.density_kg_per_m3 * self.g_m_per_s2 * self.case.dx_m

    def _energy_flow(self, level: float) -> float:
        """Volume flow through the throat by the energy balance, against a level behind it."""
        if self.gate_area_m2 == 0.0:
            return 0.0
        fall = max(0.0, self.head - max(level, self.exit_layer)) * self.case.dx_m
        speed = self.speed_share * float(np.sqrt(2.0 * self.g_m_per_s2 * fall))
        return self.gate_area_m2 * speed

    # --- filling ---

    def _build(self, tilt: Floats) -> None:
        if self._handle:
            LIB.pools_free(self._handle)
        self.tilt = tilt
        key = np.rint((self.layer + tilt) * LIB.pools_per_cell()).astype(np.int64)
        self._handle = _P(
            LIB.pools_new(
                _ptr(self.shape_c), _ptr(self.wrap_c), _ptr(self.type_c), _ptr(key),
                _ptr(self.distance),
            )
        )  # fmt: skip
        self._totals = np.zeros(3)

    def __del__(self) -> None:
        if getattr(self, "_handle", None):
            LIB.pools_free(self._handle)

    def _pour(self, shares: Floats, volume_m3: float) -> tuple[float, float]:
        """Add metal at cells; returns what entered and what left."""
        if shares is not self._sources[0]:
            cells = np.flatnonzero(shares).astype(np.int32)
            self._sources = shares, cells, shares.ravel()[cells].astype(float)
        _, cells, weights = self._sources
        unit, before = self.case.dx_m**3, self._totals.copy()
        LIB.pools_add(
            self._handle, len(cells), _ptr(cells), _ptr(weights),
            ctypes.c_double(volume_m3 / unit), _ptr(self._totals),
        )  # fmt: skip
        change = (self._totals - before) * unit
        self.refused_m3 += float(change[2])
        if not self._warned and self.refused_m3 > LEAST_REFUSED * self.case.cavity_volume_m3:
            self._warned = True
            warnings.warn(
                f"{self.case.name}: metal is refused after {self.time_s:.4g} s: "
                "every place it can reach is full; the volume balance does not show it",
                stacklevel=4,
            )
        return float(change[0]), float(change[1])

    def _read(self) -> None:
        self.liquid = np.empty(self.case.shape)
        self.level = np.empty(self.case.shape)
        LIB.pools_fill(self._handle, _ptr(self.liquid), _ptr(self.level))

    def _settle(self, start: bool = False) -> None:
        """Metal that nothing drives any more takes its place of rest at once."""
        if start and self.sink.any():
            self._tank = _Tank.find(self)
            if self._tank is not None:
                if self.source.any():
                    raise ValueError("a drain under metal together with an inlet is not modeled")
                self.liquid, self.level = self._tank.fill(), self._tank.levels()
                return
        volume = float(self.liquid.sum()) * self.case.dx_m**3
        self._left += self._pour(self.liquid, volume)[1]
        self._read()

    def advance(self, time_s: float) -> None:
        case, begin = self.case, self.time_s
        if self._tank is not None:
            self._left += self._tank.drain(time_s - begin)
            self.liquid, self.level = self._tank.fill(), self._tank.levels()
            self.steps += 1
        elif self.pressure_fed.any():
            most = self._energy_flow(-np.inf) * (time_s - begin)
            count = max(1, int(np.ceil(most / (STEP_SHARE * case.cavity_volume_m3) - 1e-6)))
            for _ in range(count):
                level = LIB.pools_level(self._handle, self.exit_cell)
                level -= self.tilt.flat[self.exit_cell]
                self._add(self._energy_flow(level) * (time_s - begin) / count)
            self._read()
        elif self.source.any():
            stop = min(time_s, case.inlet_stop_time_s)
            if stop > begin:
                self._add(self.inlet_m3_per_s.sum() * (stop - begin))
                self._read()
            if begin < case.inlet_stop_time_s <= time_s:
                self._build(np.zeros(case.shape))
                self._settle()
        self.time_s = time_s

    def _add(self, volume_m3: float) -> None:
        entered, left = self._pour(self.shares, volume_m3)
        self._entered += entered
        self._left += left
        self.steps += 1

    def _derive_velocity(self) -> None:
        """Mean volume flows since the last call that explain the change of the filling."""
        case = self.case
        begin, before, entered, left = self._mark
        dt = self.time_s - begin
        if dt <= 0.0:
            return
        growth = (self.liquid - before) * case.dx_m**3 / dt
        flow = [np.zeros(case.shape) for _ in range(3)]
        path, order, sign = self.path, self.order, 1.0
        if self._tank is not None:
            path, order, sign = self._tank.path, self._tank.order, -1.0
        elif self._left > left:
            way = self.sink & np.isfinite(self.distance)
            wet = way & self.beside(self.liquid > 0.0)
            way = wet if wet.any() else way
            growth[way] += (self._left - left) / dt / way.sum()
        growth = np.ascontiguousarray(growth * sign)
        demand = growth.copy()
        LIB.carry(
            _ptr(self.shape_c), _ptr(self.wrap_c), len(order), _ptr(order), _ptr(path),
            _ptr(growth), *(_ptr(f) for f in flow),
        )  # fmt: skip
        rate = (self._entered - entered) / dt
        inlet = self.shares * (rate / max(self.shares.sum(), 1e-300))
        split = None
        if self.flow == "energy":
            split = self._energy_split(demand, inlet, flow)
        if split is not None:
            flow = split
        elif self.flow != "path" and any(f.any() for f in flow):
            supply = inlet
            if self._tank is not None:
                exits = self._tank.exit_cells
                supply = np.where(exits, demand.sum() / exits.sum(), 0.0)
            flow = self._least_loss(flow, supply - demand, supply)
        if self._tank is not None:
            # What passes the exit leaves through its lower face.
            low = flow[self.axis]
            out = np.where(self._tank.exit_cells, growth, 0.0)
            if self.down == 0:
                low += self.neighbor(out, self.axis, 1, 0.0)
            else:
                low -= out
        self._velocity = self.cell_velocity([f * sign for f in flow], self.liquid, inlet)
        self._mark = (self.time_s, self.liquid, self._entered, self._left)

    def _flow_cells(self, way: list[Floats], source: Floats, supply: Floats) -> Bools:
        """Cells that hold metal or lie on a path of :func:`carry`."""
        cells: Bools = (self.liquid > 0.0) | (source != 0.0) | (supply != 0.0)
        for axis in range(3):
            used = way[axis] != 0.0
            cells |= used | self.neighbor(used, axis, 0, False)
        return cells

    def _least_loss(
        self, way: list[Floats], source: Floats, supply: Floats, closed: Bools | None = None
    ) -> list[Floats]:
        """The same sources and sinks, but the flow spreads over the whole section."""
        case = self.case
        domain = self._flow_cells(way, source, supply)
        if closed is not None:
            domain &= ~closed
        kind = np.where(domain, CellType.OPEN, CellType.WALL).astype(np.uint8)
        source = np.ascontiguousarray(source)
        nothing = ctypes.c_double(0.0)
        tolerance = FLOW_TOLERANCE * np.maximum(source, 0.0).sum() / case.dx_m**3
        flow = [np.zeros(case.shape) for _ in range(3)]
        handle = _P(
            LIB.potential_new(
                _ptr(self.shape_c), _ptr(self.wrap_c), _ptr(kind), _ptr(self._half),
                _ptr(np.ones(case.shape)), _ptr(source), ctypes.c_double(case.dx_m),
                _ptr(np.zeros(3)), nothing, ctypes.c_double(tolerance),
            )
        )  # fmt: skip
        self.flow_iterations += LIB.least_loss_flow(
            handle, _ptr(self._flow_pressure), *(_ptr(f) for f in flow)
        )
        LIB.potential_free(handle)
        return flow

    def _energy_split(self, demand: Floats, supply: Floats, way: list[Floats]) -> Any:
        """Flow field with the gates' shares from the energy balance; None: not applicable.

        The balance needs the same back pressure behind all gates: they run full, and one body of
        metal stands behind them. Before that the filling itself decides who gets how much.
        """
        net = self._network
        if any((np.minimum(self.liquid, self._mark[1])[c] < 1.0 - 1e-9).any() for c in net.gates):
            return None
        wanted = float(demand[~net.runner & ~net.gate].sum())
        if wanted <= 0.0:
            return None
        body, _ = ndimage.label(self._flow_cells(way, demand, supply) & ~net.runner & ~net.gate)
        behind = np.concatenate([body[c] for c in net.after])
        if behind.min() != behind.max() or behind.min() == 0:
            return None
        source = supply - demand
        flows = wanted * net.shares(*self._loss_heads)
        for before, after, q in zip(net.before, net.after, flows, strict=True):
            source[before] -= q / before[0].size
            source[after] += q / after[0].size
        flow = self._least_loss(way, source, np.zeros(self.case.shape), net.gate)
        for cells, before, after, side, axis, q in zip(
            net.gates, net.before, net.after, net.sides, net.axes, flows, strict=True
        ):
            # flow[axis] of a cell is that through its upper face; side 0: the runner lies below.
            sign = 1.0 if side == 0 else -1.0
            for low in (before, cells) if side == 0 else (cells, after):
                flow[axis][low] = sign * q / cells[0].size
        return flow

    # --- results ---

    @property
    def fill(self) -> Floats:
        return self.liquid

    @property
    def velocity_m_per_s(self) -> Floats:
        self._derive_velocity()
        return self._velocity

    @property
    def pressure_pa(self) -> Floats:
        """Weight of the metal above, up to the surface over this cell."""
        if not self.liquid.any() or self.g_m_per_s2 == 0.0:
            return np.zeros(self.case.shape)
        depth = self.level - self.layer - self.tilt - 0.5
        return np.where(self.liquid > 0.0, self._weight_pa() * np.maximum(depth, 0.0), 0.0)

    @property
    def inflow_m3(self) -> float:
        return self._entered

    @property
    def outflow_m3(self) -> float:
        return self._left

    @property
    def memory_bytes(self) -> int:
        arrays = (
            self.type_c, self.layer, self.tilt, self.liquid, self._mark[1], self.level,
            self.distance, self.path, self.order, self.inlet_m3_per_s, self.shares,
            self._half, self._flow_pressure,
            self._velocity,
        )  # fmt: skip
        return sum(a.size * a.itemsize for a in arrays) + int(LIB.pools_bytes(self._handle))


class _Network:
    """Gates in a row on one runner, found from the marked gates and the distance.

    Which cells are runner is known only because ``case.gates`` marks where the runner ends. A
    runner that branches cannot be told from one with ingates.
    """

    def __init__(self) -> None:
        self.gates: list[Any] = []
        self.before: list[Any] = []
        self.after: list[Any] = []
        self.sides: list[int] = []
        self.axes: list[int] = []
        self.names: list[str] = []
        self.gate_m2: list[float] = []
        self.runner_m2: list[float] = []

    @classmethod
    def find(cls, case: Case, source: Bools, distance: Floats) -> _Network:
        if not case.gates or not source.any():
            raise ValueError("flow='energy' needs an inlet and marked gates")
        net = cls()
        gate = np.zeros(case.shape, bool)
        for g in case.gates.values():
            gate[g.cells] = True
        net.gate = gate
        label, _ = ndimage.label(case.open & ~gate)
        fed = np.unique(label[source & ~gate])
        if fed.size != 1 or fed[0] == 0:
            raise ValueError("flow='energy' needs one runner system")
        net.runner = label == fed[0]
        order = sorted(case.gates.items(), key=lambda kv: float(distance[kv[1].cells].min()))
        far = 0.0
        for name, g in order:
            mask = np.zeros(case.shape, bool)
            mask[g.cells] = True
            cells = np.nonzero(mask)
            sides = []
            for step in (-1, 1):
                at = list(cells)
                at[g.axis] = cells[g.axis] + step
                sides.append(tuple(at))
            fed_from = [bool(net.runner[at].all()) for at in sides]
            other = [bool((case.open & ~net.runner & ~gate)[at].all()) for at in sides]
            if sorted(fed_from) != [False, True] or other != fed_from[::-1]:
                raise ValueError(f"gate {name} does not part the runner from the casting")
            side = 0 if fed_from[0] else 1
            near = float(distance[cells].min())
            net.names.append(name)
            net.gates.append(cells)
            net.axes.append(g.axis)
            net.sides.append(side)
            net.before.append(sides[side])
            net.after.append(sides[1 - side])
            net.gate_m2.append(cells[0].size * case.dx_m**2)
            one = len(order) == 1  # it takes everything, whatever the runner is
            net.runner_m2.append(
                np.inf if one else net.section(case, distance, far, near, source, name)
            )
            far = near
        if len(order) > 1:
            areas = ", ".join(f"{a * 1e6:.0f}" for a in net.runner_m2)
            warnings.warn(
                f"{case.name}: the energy balance takes the gates {net.names} as a row on one "
                f"runner without branches, {areas} mm2 in front of them; it cannot check this",
                stacklevel=5,
            )
        return net

    def section(
        self, case: Case, distance: Floats, low: float, high: float, source: Bools, name: str
    ) -> float:
        """Usual section of the runner between two distances, m2; it must be one piece.

        The median, because the stubs of the ingates and the end of the runner lie in some bins.
        """
        index = np.where(self.runner, np.floor(distance / case.dx_m + 1e-6), -1.0)
        bins = np.arange(np.ceil(low / case.dx_m), np.floor(high / case.dx_m))
        count = np.array([(index == b).sum() for b in bins])
        if count.size < 3:
            raise ValueError(f"no runner to be seen in front of gate {name}")
        usual = np.sort(count)[count.size // 2]
        chosen = bins[np.flatnonzero(count == usual)]
        cut = index == chosen[chosen.size // 2]
        pieces = ndimage.label(cut, structure=np.ones((3, 3, 3)))[1]
        label, _ = ndimage.label(self.runner & ~cut)
        reached = np.isin(label, np.setdiff1d(np.unique(label[source]), [0]))
        if pieces != 1 or reached[self.before[-1]].any():
            raise ValueError(f"the way to gate {name} is not one runner")
        return float(usual) * case.dx_m**2

    def shares(self, gate: float, junction: float, runner: float) -> Floats:
        """Shares of the flow; NOTES.md, "Split between ingates"."""
        a, b = np.array(self.gate_m2), np.array(self.runner_m2)

        def march(first: float) -> Floats:
            q = np.zeros(a.size)
            q[0], rest, head = first, 1.0, 0.0
            for i in range(a.size):
                u2 = (rest / b[i]) ** 2
                if i == 0:
                    head = junction * u2 + gate * (first / a[0]) * abs(first / a[0])
                else:
                    head -= runner * u2
                    v2 = (head - junction * u2) / gate
                    q[i] = a[i] * np.sign(v2) * abs(v2) ** 0.5
                rest -= q[i]
            return q

        low, high = -1.0, 1.0
        while march(low).sum() > 1.0:
            low *= 2.0
        while march(high).sum() < 1.0:
            high *= 2.0
        for _ in range(80):
            middle = 0.5 * (low + high)
            low, high = (middle, high) if march(middle).sum() < 1.0 else (low, middle)
        q = march(high)
        if q.min() < 0.0:
            warnings.warn("energy balance: metal runs back out of a gate", stacklevel=2)
        return q / q.sum()


class _Tank:
    """Metal that stands over an opening to a sink: it leaves at the speed sqrt(2 g s)."""

    def __init__(self, solver: PoolSolver, region: Bools, bottom: int, area_cells: int) -> None:
        self.solver, self.region = solver, region
        self.bottom, self.area_cells = float(bottom), area_cells
        self.section = np.bincount(solver.layer[region].astype(int))
        case = solver.case
        self.exit_cells = region & (solver.layer == bottom)
        self.path = np.where(self.exit_cells, 0.5 * case.dx_m, np.inf)
        order = np.empty(region.size, np.int32)
        reach = region.astype(np.uint8)
        count = LIB.eikonal(
            _ptr(solver.shape_c), _ptr(solver.wrap_c), _ptr(reach), ctypes.c_double(case.dx_m),
            _ptr(self.path), _ptr(order),
        )  # fmt: skip
        self.order = order[:count]
        total = np.concatenate([[0.0], np.cumsum(self.section)])
        volume = float(solver.liquid.sum())
        k = min(int(np.searchsorted(total, volume, side="right")) - 1, len(self.section) - 1)
        self.level = float(k + (volume - total[k]) / self.section[k])

    @staticmethod
    def find(solver: PoolSolver) -> _Tank | None:
        """Follow the open cells down from the liquid; the smallest passage is the opening."""
        open_cells, layer = solver.case.open, solver.layer
        lowest = int(layer[solver.liquid > 0.0].min())
        reached = open_cells & (layer == lowest)
        cells, spread = [], []  # per layer: straight below the layer above; all it can reach
        for k in range(lowest - 1, -1, -1):
            down = solver.neighbor(reached, solver.axis, 1 - solver.down, False)
            if (down & solver.sink).any():
                break
            down &= open_cells
            if not down.any():
                return None
            label, _ = ndimage.label(open_cells & (layer == k))
            reached = np.isin(label, np.unique(label[down]))
            cells.append(down)
            spread.append(int(reached.sum()))
        else:
            return None
        if not cells:
            return None
        area = min(spread)
        last = next(i for i, s in enumerate(spread) if s == area)
        while last + 1 < len(spread) and spread[last + 1] == area:
            last += 1
        region = open_cells & (layer >= lowest)
        if ndimage.label(solver.liquid > 0.0)[1] > 1:
            raise ValueError("a drain under several separate pools is not modeled")
        label, _ = ndimage.label(region)
        region = np.isin(label, np.unique(label[solver.liquid > 0.0]))
        for down in cells[: last + 1]:
            region |= down
        return _Tank(solver, region, lowest - 1 - last, area)

    def drain(self, dt_s: float) -> float:
        """Exact in every layer: the root of the depth falls linearly in time. Returns m3."""
        solver, rest, removed = self.solver, dt_s, 0.0
        dx, g = solver.case.dx_m, solver.g_m_per_s2
        while rest > 0.0 and self.level > self.bottom:
            k = int(np.ceil(self.level)) - 1
            section = float(self.section[k])
            # Fall of the root of the depth per second.
            rate = solver.speed_share * self.area_cells / section * np.sqrt(g / 2.0)
            root = np.sqrt((self.level - self.bottom) * dx)
            end = np.sqrt((k - self.bottom) * dx)
            step = min(rest, (root - end) / rate)
            level = k if step < rest else self.bottom + (root - rate * step) ** 2 / dx
            removed += (self.level - level) * section
            self.level, rest = float(level), rest - step
        return removed * dx**3

    def fill(self) -> Floats:
        return np.where(self.region, np.clip(self.level - self.solver.layer, 0.0, 1.0), 0.0)

    def levels(self) -> Floats:
        return np.where(self.region, self.level, -np.inf)


class PotentialSolver(_Common):
    """Flow by pressure and weight against resistance; the front follows the volume flows."""

    def __init__(
        self,
        case: Case,
        loss_length: float = 20.0,
        front_step_cells: float = 1.0,
        tolerance: float = 1e-6,
        threads: int = 1,
    ) -> None:
        super().__init__(case, threads)
        case = self.case
        speed = max(map(abs, case.inlet_velocity_m_per_s)) or case.velocity_scale_m_per_s
        self.dt_s = front_step_cells * case.dx_m / speed
        self.mobility = self._mobility(loss_length, speed)
        self.weight = case.density_kg_per_m3 * np.array(case.gravity_m_per_s2) * case.dx_m
        start = np.ascontiguousarray(np.where(case.open, case.fill0, 0.0))
        self._handle = _P(
            LIB.potential_new(
                _ptr(self.shape_c), _ptr(self.wrap_c), _ptr(self.type_c), _ptr(self.mobility),
                _ptr(start), _ptr(self.inlet_m3_per_s), ctypes.c_double(case.dx_m),
                _ptr(self.weight), ctypes.c_double(case.inlet_pressure_pa),
                ctypes.c_double(tolerance),
            )
        )  # fmt: skip
        self._stopped = self._warned = False
        self._read()

    def _mobility(self, loss_length: float, speed: float) -> Floats:
        """Speed per pressure gradient in m2/(Pa s), see NOTES.md."""
        case, dx = self.case, self.case.dx_m
        rho, nu = case.density_kg_per_m3, case.kinematic_viscosity_m2_per_s
        solid = np.isin(case.cell_type, (CellType.WALL, CellType.SLIP))
        wall = case.cell_type == CellType.WALL
        resistance = np.zeros(case.shape)
        if wall.any():
            depth, half = self._half_thickness(wall)
            resistance += 2.0 * rho * nu / (depth * (2.0 * half - depth))
        if loss_length > 0.0:
            half = self._half_thickness(solid)[1] if solid.any() else max(case.shape) * dx / 2
            resistance += rho * speed / (2.0 * loss_length * half)
        if not resistance[case.open].all():
            raise ValueError("no walls: loss_length must be positive")
        return np.ascontiguousarray(1.0 / np.where(case.open, resistance, 1.0))

    def __del__(self) -> None:
        if getattr(self, "_handle", None):
            LIB.potential_free(self._handle)

    def _read(self) -> None:
        shape = self.case.shape
        self.liquid, self._pressure = np.empty(shape), np.empty(shape)
        self._flow = [np.empty(shape) for _ in range(3)]
        self.totals = np.zeros(6)
        LIB.potential_state(
            self._handle, _ptr(self.liquid), _ptr(self._pressure),
            *(_ptr(f) for f in self._flow), _ptr(self.totals),
        )  # fmt: skip

    def advance(self, time_s: float) -> None:
        """Steps of at most ``dt_s`` that end exactly at the given time."""
        stop, before = self.case.inlet_stop_time_s, self.steps
        while time_s - self.time_s > 1e-9 * self.dt_s:
            goal = time_s if self._stopped else min(time_s, stop)
            count = int(np.ceil((goal - self.time_s) / self.dt_s - 1e-6))
            for _ in range(count):
                LIB.potential_step(self._handle, ctypes.c_double((goal - self.time_s) / count))
            self.steps += count
            self.time_s = goal
            if not self._stopped and goal >= stop:
                LIB.potential_stop_inlet(self._handle)
                self._stopped = True
        if self.steps > before:
            self._read()
            if not self._warned and self.liquid.max() > 1.0 + LARGEST_OVERFILL:
                self._warned = True
                warnings.warn(
                    f"{self.case.name}: a cell holds {self.liquid.max():.2f} of its volume at "
                    f"{self.time_s:.4g} s; the cavity is closed or the step did not converge",
                    stacklevel=2,
                )

    @property
    def fill(self) -> Floats:
        return np.where(self.case.open, self.liquid, 0.0)

    @property
    def velocity_m_per_s(self) -> Floats:
        inlet = np.zeros(self.case.shape) if self._stopped else self.inlet_m3_per_s
        return self.cell_velocity(self._flow, self.fill, inlet)

    @property
    def pressure_pa(self) -> Floats:
        # The unknown counts from the bottom of the surface cell; at rest the center of a full
        # cell lies half a cell deeper.
        p = np.where(self.case.open, self._pressure, 0.0)
        return np.where(p > 0.0, p + 0.5 * np.abs(self.weight).sum(), 0.0)

    @property
    def inflow_m3(self) -> float:
        return float(self.totals[0])

    @property
    def outflow_m3(self) -> float:
        return float(self.totals[1])

    @property
    def memory_bytes(self) -> int:
        return int(self.totals[5]) + self.type_c.nbytes + 7 * self.mobility.nbytes
