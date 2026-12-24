"""The cases of the study. Every material value is FICTITIOUS.

``n`` is the number of cells across the characteristic length of the case (the wall of a
casting), so n, 2 n and 4 n give h, h/2 and h/4 of the same problem.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np

from common.case import Bools, Case, CellType, Gate
from common.references import inertial_length_m

G = 10.0
WALL_M = 0.012
"""Wall of the invented castings."""


def _empty(shape: tuple[int, int, int], kind: CellType = CellType.OPEN) -> Any:
    return np.full(shape, int(kind), dtype=np.uint8)


# --- cases with a known answer ------------------------------------------------------------


def rest(n: int = 8, offset: float = 0.5) -> Case:
    """Liquid at rest over a step. Exact: no motion, p = rho * g * depth.

    ``offset`` is the liquid fraction of the top layer of cells.
    """
    dx = 0.02 / n
    ct = _empty((2 * n, n, 2 * n))
    ct[: n // 2, :, : n // 2] = CellType.WALL
    fill = np.zeros(ct.shape)
    fill[:, :, :n] = 1.0
    fill[:, :, n] = offset
    fill[ct != 0] = 0.0
    level = (n + offset) * dx
    return Case("rest", dx, ct, fill, 0.5, velocity_scale_m_per_s=0.6, info={"level_m": level})


def falling_block(n: int = 8) -> Case:
    """A cube of liquid falls through air, then splashes in a closed box.

    Exact until the bottom touches the floor: the center of mass falls by g * t**2 / 2 and
    the cube keeps its shape. Afterwards: the volume stays, the energy never grows.
    """
    edge = 0.02
    dx = edge / n
    ct = _empty((2 * n, 2 * n, 3 * n), CellType.OPEN)
    fill = np.zeros(ct.shape)
    a = n // 2
    fill[a : a + n, a : a + n, 2 * n - a : 3 * n - a] = 1.0
    gap = (2 * n - a) * dx
    touch = math.sqrt(2.0 * gap / G)
    info = {"touch_time_s": touch, "edge_m": edge, "center0_m": gap + edge / 2}
    v = math.sqrt(2.0 * G * 3 * edge)
    return Case("falling_block", dx, ct, fill, 3 * touch, velocity_scale_m_per_s=v, info=info)


def drain(n: int = 4) -> Case:
    """A tank empties through a square hole in its floor. ``n`` is the hole in cells.

    Energy balance along a free streamline: at a depth s below the level the jet has the
    speed sqrt(2 g s), whatever its contraction. The volume flow is C * a * that speed at
    the hole, with a contraction C between 1/2 (momentum balance) and 1 (energy balance).
    """
    hole = 0.012
    dx = hole / n
    w, floor, depth, below = 5 * n, max(1, n // 4), 5 * n, 2 * n
    ct = _empty((w, w, below + floor + depth + 1))
    a = 2 * n
    ct[:, :, below : below + floor] = CellType.SLIP
    ct[a : a + n, a : a + n, below : below + floor] = CellType.OPEN
    ct[:, :, 0] = CellType.OUTFLOW
    fill = np.zeros(ct.shape)
    fill[:, :, below + floor : below + floor + depth] = 1.0
    gate = np.zeros(ct.shape, bool)
    gate[a : a + n, a : a + n, below] = True
    h0 = depth * dx
    info = {
        "tank_area_m2": (w * dx) ** 2,
        "hole_area_m2": hole**2,
        "hole_z_m": below * dx,
        "level0_m": (below + floor + depth) * dx,
        "jet_z_m": (below / 2) * dx,
    }
    t_all = (w * dx) ** 2 / hole**2 * math.sqrt(2 * h0 / G)
    return Case(
        "drain",
        dx,
        ct,
        fill,
        0.6 * t_all,
        gates={"hole": Gate(2, gate)},
        info=info,
        velocity_scale_m_per_s=math.sqrt(2 * G * (h0 + (below + floor) * dx)),
    )


def slot(n: int = 8, reynolds: float = 10.0) -> Case:
    """A full slot between two sticking plates, driven by a body force along x.

    Balance of a layer in the steady state: nu * u'' = -f, u = 0 at both plates, so
    u(y) = f / (2 nu) * y * (H - y), mean f H**2 / (12 nu), maximum 1.5 times the mean.
    """
    height, mean = 0.01, 0.1
    nu = mean * height / reynolds
    f = 12.0 * nu * mean / height**2
    dx = height / n
    ct = _empty((4, n + 2, 1))
    ct[:, 0], ct[:, -1] = CellType.WALL, CellType.WALL
    fill = (ct == 0).astype(float)
    info = {"height_m": height, "mean_m_per_s": mean}
    return Case(
        "slot",
        dx,
        ct,
        fill,
        1.2 * height**2 / nu,
        (f, 0.0, 0.0),
        periodic=(True, False, True),
        kinematic_viscosity_m2_per_s=nu,
        velocity_scale_m_per_s=1.5 * mean,
        info=info,
    )


def jet(n: int = 4) -> Case:
    """A square jet hits a wide plate, no gravity.

    The liquid leaves along the plate, so the plate takes all its momentum: the force is
    rho * U**2 * b**2. The stagnation pressure is rho * U**2 / 2.
    """
    b, speed = 0.012, 1.0
    dx = b / n
    w, h = 7 * n, 2 * n
    ct = _empty((w, w, h + 1))
    ct[0], ct[-1], ct[:, 0], ct[:, -1] = (CellType.OUTFLOW,) * 4
    a = 3 * n
    ct[1:-1, 1:-1, h] = CellType.OUTFLOW
    ct[a : a + n, a : a + n, h] = CellType.INLET
    info = {
        "force_over_density_m4_per_s2": speed**2 * b**2,
        "stagnation_over_density_m2_per_s2": speed**2 / 2,
    }
    return Case(
        "jet",
        dx,
        ct,
        np.zeros(ct.shape),
        0.15,
        (0.0, 0.0, 0.0),
        inlet_velocity_m_per_s=(0, 0, -speed),
        velocity_scale_m_per_s=1.2 * speed,
        info=info,
    )


def _u_shape(n: int, arm: int, gap: int, base: int) -> Any:
    ct = _empty((2 * n + gap * n, 1, (base + arm) * n))
    ct[n : n + gap * n, :, base * n :] = CellType.SLIP
    return ct


def u_vessel(n: int = 8) -> Case:
    """Filled through one arm for a while, then left alone.

    Exact: the volume is U * n * dx**2 * t_stop, and the mean of the two levels follows from
    it. The walls are frictionless, so the levels still swing at the end; how much they swing
    shows the damping of the method and has no exact value.
    """
    width, speed = 0.012, 0.5
    dx = width / n
    ct = _u_shape(n, arm=5, gap=1, base=1)
    ct[:n, :, -1] = CellType.INLET
    ct[2 * n :, :, -1] = CellType.OUTFLOW
    stop = 0.17
    volume = speed * stop * width * dx
    base = 3 * width * width * dx
    info = {"volume_m3": volume, "level_m": width + (volume - base) / (2 * width * dx)}
    return Case(
        "u_vessel",
        dx,
        ct,
        np.zeros(ct.shape),
        1.5,
        inlet_velocity_m_per_s=(0, 0, -speed),
        inlet_stop_time_s=stop,
        kinematic_viscosity_m2_per_s=1e-5,
        velocity_scale_m_per_s=1.3,
        info=info,
    )


def u_oscillation(n: int = 8) -> Case:
    """Two unequal levels in a U-shaped vessel swing without friction.

    With z the rise of one level, the column obeys L z'' = -2 g z, so the period is
    2 pi sqrt(L / (2 g)). L is the length of the column with the inertia of the two corners,
    from potential flow (``references.inertial_length_m``).
    """
    width = 0.012
    dx = width / n
    ct = _u_shape(n, arm=5, gap=1, base=1)
    fill = np.zeros(ct.shape)
    mean, delta = 3 * n, n // 4
    fill[:n, :, : mean + n + delta] = 1.0
    fill[2 * n :, :, : mean + n - delta] = 1.0
    fill[n : 2 * n, :, :n] = 1.0
    fill[ct != 0] = 0.0
    length = 2 * 3 * width + inertial_length_m(width)
    period = 2 * math.pi * math.sqrt(length / (2 * G))
    info = {"period_s": period, "length_m": length, "amplitude_m": delta * dx, "level_m": 4 * width}
    return Case(
        "u_oscillation",
        dx,
        ct,
        fill,
        3 * period,
        kinematic_viscosity_m2_per_s=1e-8,
        velocity_scale_m_per_s=0.5,
        info=info,
    )


def column_collapse(n: int = 8) -> Case:
    """A column (n wide, 2 n high) collapses on a frictionless floor in a closed box.

    No closed answer. Known: the volume stays, the energy never grows, no speed exceeds
    sqrt(2 g * 2 a) by more than a splash can explain, and h, h/2, h/4 must approach each other.
    """
    a = 0.024
    dx = a / n
    ct = _empty((6 * n, 1, 3 * n))
    fill = np.zeros(ct.shape)
    fill[:n, :, : 2 * n] = 1.0
    info = {"a_m": a, "wall_time_unit_s": math.sqrt(a / G)}
    return Case(
        "column_collapse",
        dx,
        ct,
        fill,
        8 * math.sqrt(a / G),
        info=info,
        velocity_scale_m_per_s=math.sqrt(2 * G * 3 * a),
    )


# --- invented castings --------------------------------------------------------------------


def _gate(shape: tuple[int, int, int], axis: int, index: Any) -> Gate:
    cells: Bools = np.zeros(shape, bool)
    cells[index] = True
    return Gate(axis, cells)


def plate(n: int = 4, speed: float = 0.5) -> Case:
    """Upright plate 120 x 12 x 96 mm, one ingate low on its left side, vent top right."""
    dx = WALL_M / n
    ct = _empty((11 * n + 2, n + 2, 8 * n + 2), CellType.WALL)
    y = slice(1, n + 1)
    ct[n + 1 : -1, y, 1 : 8 * n + 1] = CellType.OPEN
    ct[1 : n + 1, y, 1 : n + 1] = CellType.OPEN
    ct[0, y, 1 : n + 1] = CellType.INLET
    ct[-n - 1 : -1, y, -1] = CellType.OUTFLOW
    gates = {"ingate": _gate(ct.shape, 0, (n, y, slice(1, n + 1)))}
    return _casting("plate", dx, ct, speed, n * n, gates)


def plate_two_ingates(n: int = 4, speed: float = 1.0) -> Case:
    """The same plate on a runner that feeds two ingates from below; the runner starts at the left.

    Which ingate gives more, and where the two streams meet, are results.
    """
    dx = WALL_M / n
    ct = _empty((11 * n + 2, n + 2, 10 * n + 2), CellType.WALL)
    y = slice(1, n + 1)
    ct[n + 1 : -1, y, 2 * n + 1 : 10 * n + 1] = CellType.OPEN
    ct[1 : 9 * n + 1, y, 1 : n + 1] = CellType.OPEN
    ct[0, y, 1 : n + 1] = CellType.INLET
    ct[-n - 1 : -1, y, -1] = CellType.OUTFLOW
    gates = {}
    for name, a in (("near", 2 * n + 1), ("far", 8 * n + 1)):
        ct[a : a + n, y, n + 1 : 2 * n + 1] = CellType.OPEN
        gates[name] = _gate(ct.shape, 2, (slice(a, a + n), y, n + n // 2))
    return _casting("plate_two_ingates", dx, ct, speed, n * n, gates)


def steps(n: int = 4, speed: float = 0.5) -> Case:
    """Step casting: walls of 24, 12 and 6 mm, each 36 mm long and 72 mm high.

    The ingate is at the thick end. The thin step has only n / 2 cells across.
    """
    dx = WALL_M / n
    ct = _empty((10 * n + 2, 2 * n + 2, 6 * n + 2), CellType.WALL)
    for k, wall in enumerate((2 * n, n, n // 2)):
        x = slice(1 + n + 3 * n * k, 1 + n + 3 * n * (k + 1))
        ct[x, 1 : wall + 1, 1 : 6 * n + 1] = CellType.OPEN
    ct[1 : n + 1, 1 : n + 1, 1 : n + 1] = CellType.OPEN
    ct[0, 1 : n + 1, 1 : n + 1] = CellType.INLET
    for a, wall in ((1 + n, 2 * n), (1 + 4 * n, n), (1 + 7 * n, n // 2)):
        ct[a : a + n // 2, 1 : wall + 1, -1] = CellType.OUTFLOW
    gates = {"ingate": _gate(ct.shape, 0, (n, slice(1, n + 1), slice(1, n + 1)))}
    return _casting("steps", dx, ct, speed, n * n, gates)


def ring(n: int = 4, speed: float = 0.5) -> Case:
    """Lying ring, 96 mm outside, 60 mm inside, 12 mm high; ingate at -x, vent at +x.

    By symmetry the two streams meet opposite the ingate, on y = 0.
    """
    dx = WALL_M / n
    m = 8 * n
    ct = _empty((m + 2 * n + 1, m + 2, n + 2), CellType.WALL)
    x = (np.arange(ct.shape[0]) + 0.5) - (1 + 2 * n - n / 2 + m / 2)
    y = (np.arange(ct.shape[1]) + 0.5) - (1 + m / 2)
    r = np.hypot(x[:, None], y[None, :])
    plan = (r < 4 * n) & (r > 2.5 * n)
    middle = np.abs(y) < n / 2
    plan |= (x[:, None] < -3 * n) & middle[None, :] & (np.arange(ct.shape[0]) >= 1)[:, None]
    ct[:, :, 1 : n + 1][plan] = CellType.OPEN
    ct[0, middle, 1 : n + 1] = CellType.INLET
    vent = plan & (x[:, None] > 3.5 * n) & middle[None, :]
    ct[:, :, -1][vent] = CellType.OUTFLOW
    gates = {"ingate": _gate(ct.shape, 0, (n // 2, middle, slice(1, n + 1)))}
    return _casting("ring", dx, ct, speed, int(middle.sum()) * n, gates)


def sprue_plate(n: int = 4) -> Case:
    """The plate behind a sprue 12 x 12 mm and 108 mm high, fed from a basin that stays full.

    The pressure at the top of the sprue is that of 24 mm of metal. The energy balance
    limits the speed at the ingate to sqrt(2 g H), H from the basin level to the ingate.
    Without any loss the filling takes about 0.86 s, with a loss of one velocity head 1.21 s.
    """
    dx = WALL_M / n
    ct = _empty((13 * n + 2, n + 2, 9 * n + 3), CellType.WALL)
    y = slice(1, n + 1)
    ct[3 * n + 1 : 13 * n + 1, y, 1 : 8 * n + 1] = CellType.OPEN
    ct[1 : 3 * n + 1, y, 1 : n + 1] = CellType.OPEN
    ct[1 : n + 1, y, 1 : 9 * n + 1] = CellType.OPEN
    ct[1 : n + 1, y, 9 * n + 1] = CellType.PRESSURE_INLET
    ct[12 * n + 1 : 13 * n + 1, y, 8 * n + 1] = CellType.OUTFLOW
    head = 2 * WALL_M
    top = 9 * WALL_M + head
    limit = math.sqrt(2 * G * top)
    gates = {"ingate": _gate(ct.shape, 0, (3 * n, y, slice(1, n + 1)))}
    return Case(
        "sprue_plate",
        dx,
        ct,
        np.zeros(ct.shape),
        2.0,
        inlet_pressure_pa=7000.0 * G * head,
        velocity_scale_m_per_s=limit,
        gates=gates,
        info={"speed_limit_m_per_s": limit, "ideal_fill_time_s": 0.86},
    )


def _casting(
    name: str, dx: float, ct: Any, speed: float, gate_cells: int, gates: dict[str, Gate]
) -> Case:
    axis_speed = (speed, 0.0, 0.0)
    flow = speed * gate_cells * dx**2
    fill_time = float((ct == 0).sum()) * dx**3 / flow
    height = ct.shape[2] * dx
    top = math.sqrt(speed**2 + 2 * G * height)
    return Case(
        name,
        dx,
        ct,
        np.zeros(ct.shape),
        1.15 * fill_time,
        inlet_velocity_m_per_s=axis_speed,
        velocity_scale_m_per_s=top,
        gates=gates,
        info={"ideal_fill_time_s": fill_time, "flow_m3_per_s": flow},
    )


KNOWN: dict[str, Callable[..., Case]] = {
    "rest": rest,
    "falling_block": falling_block,
    "drain": drain,
    "slot": slot,
    "jet": jet,
    "u_vessel": u_vessel,
    "u_oscillation": u_oscillation,
    "column_collapse": column_collapse,
}
CASTINGS: dict[str, Callable[..., Case]] = {
    "plate": plate,
    "plate_two_ingates": plate_two_ingates,
    "steps": steps,
    "ring": ring,
    "sprue_plate": sprue_plate,
}
CASES = {**KNOWN, **CASTINGS}
