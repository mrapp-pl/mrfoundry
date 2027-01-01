"""The reference solver on cases with a known answer.

Every value of a material is fictitious: density 7000 kg/m3, gravity 10 m/s2. The answers are
derived in the docstrings from the balances of mass, momentum and energy. The limits come from
measured errors of the scheme (docs/theory/filling-solver.md) and are not a validation.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve

from mrfoundry.flow import (
    MODEL_LIMITS,
    FillingProblem,
    FillingSolver,
    FillingState,
    ReferenceFillingSolver,
)

Floats = NDArray[np.float64]
Bools = NDArray[np.bool_]

GRAVITY_M_PER_S2 = 10.0
DENSITY_KG_PER_M3 = 7000.0
WIDTH_M = 0.012
VOLUME_LIMIT = 1e-10


AnySolver = ReferenceFillingSolver | FillingSolver
SOLVER: list[type[AnySolver]] = [ReferenceFillingSolver]
"""The solver under test: every case here runs on the reference and on the fast solver."""


@pytest.fixture(autouse=True, params=[ReferenceFillingSolver, FillingSolver], ids=["plain", "fast"])
def _each_solver(request: pytest.FixtureRequest) -> None:
    SOLVER[0] = request.param


def _solver(open_cells: Bools, width_cells: int, **inputs: Any) -> AnySolver:
    inputs.setdefault("gravity_m_per_s2", (0.0, 0.0, -GRAVITY_M_PER_S2))
    problem = FillingProblem(
        voxel_size_m=WIDTH_M / width_cells,
        open_cells=open_cells,
        density_kg_per_m3=DENSITY_KG_PER_M3,
        **inputs,
    )
    return SOLVER[0](problem)


def _check_volume(solver: AnySolver) -> FillingState:
    """Metal in the cells = metal at the start + inflow, and no cell holds less than nothing."""
    state = solver.state()
    problem = solver.problem
    cell_m3 = problem.voxel_size_m**3
    assert problem.initial_fill is not None
    volume_m3 = state.fill.sum() * cell_m3
    expected_m3 = problem.initial_fill.sum() * cell_m3 + state.inflow_m3
    assert volume_m3 == pytest.approx(expected_m3, rel=VOLUME_LIMIT)
    assert state.fill.min() >= 0.0
    assert state.fill.max() < 1.02
    assert not state.fill[~problem.open_cells].any()
    return state


def _levels_m(state: FillingState, dx_m: float, cells: slice) -> float:
    """Height of metal over the bottom of the grid, mean over the columns ``cells``."""
    return float(state.fill[cells].sum(axis=2).mean()) * dx_m


# --- rest --------------------------------------------------------------------------------------


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("top_fill", [1e-9, 0.3, 0.5, 0.7, 1.0])
def test_metal_at_rest_stays_at_rest(top_fill: float, axis: int) -> None:
    """A level surface over a step in the floor: no motion, and p = density * gravity * depth."""
    n = 6
    open_cells = np.ones((8, 3, 10), dtype=bool)
    open_cells[:3, :, :2] = False
    fill = np.zeros(open_cells.shape)
    fill[:, :, :n] = 1.0
    fill[:, :, n] = top_fill
    fill[~open_cells] = 0.0
    gravity = np.zeros(3)
    gravity[axis] = -GRAVITY_M_PER_S2
    solver = _solver(
        np.moveaxis(open_cells, 2, axis),
        n,
        initial_fill=np.moveaxis(fill, 2, axis),
        gravity_m_per_s2=tuple(gravity),
    )
    solver.advance(0.1)
    state = _check_volume(solver)
    assert np.abs(state.velocity_m_per_s).max() < 1e-6
    dx_m = solver.problem.voxel_size_m
    depth_m = (n + top_fill - 0.5 - np.arange(10)) * dx_m
    expected_pa = DENSITY_KG_PER_M3 * GRAVITY_M_PER_S2 * np.maximum(depth_m, 0.0)
    pressure_pa = np.moveaxis(state.pressure_pa, axis, 2)
    # 1e-4 voxel: the smallest distance to the surface (MIN_SURFACE_DISTANCE).
    limit_pa = 1.01e-4 * DENSITY_KG_PER_M3 * GRAVITY_M_PER_S2 * dx_m
    assert np.abs(pressure_pa - expected_pa)[open_cells].max() < limit_pa


# --- free fall ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("n", "limit"), [(4, 1e-2), (8, 1e-3)])
def test_block_falls_freely(n: int, limit: float) -> None:
    """Before a cube touches the floor its center falls by g t**2 / 2 and it keeps its shape."""
    open_cells = np.ones((2 * n, 2 * n, 3 * n), dtype=bool)
    fill = np.zeros(open_cells.shape)
    side = slice(n // 2, n // 2 + n)
    bottom = 2 * n - n // 2
    fill[side, side, bottom : bottom + n] = 1.0
    solver = _solver(open_cells, n, initial_fill=fill)
    dx_m = solver.problem.voxel_size_m
    time_s = 0.9 * math.sqrt(2.0 * bottom * dx_m / GRAVITY_M_PER_S2)
    solver.advance(time_s)
    state = _check_volume(solver)
    height_m = (np.arange(3 * n) + 0.5) * dx_m
    fallen_m = ((fill - state.fill) * height_m).sum() / fill.sum()
    assert fallen_m == pytest.approx(0.5 * GRAVITY_M_PER_S2 * time_s**2, rel=limit)
    lowest = bottom - 0.5 * GRAVITY_M_PER_S2 * time_s**2 / dx_m
    column = np.clip(np.arange(1, 3 * n + 1) - lowest, 0, 1) - np.clip(
        np.arange(1, 3 * n + 1) - lowest - n, 0, 1
    )
    exact = np.zeros(fill.shape)
    exact[side, side, :] = column
    # Half the sum counts every misplaced volume once.
    assert 0.5 * np.abs(state.fill - exact).sum() / fill.sum() < 10.0 * limit


@pytest.mark.parametrize("fill_of_drop", [0.05, 0.4])
def test_thin_drop_falls(fill_of_drop: float) -> None:
    """Metal too thin for a pressure falls by g t**2 / 2, and no faster than from its height."""
    open_cells = np.ones((3, 3, 9), dtype=bool)
    fill = np.zeros(open_cells.shape)
    fill[1, 1, 8] = fill_of_drop
    solver = _solver(open_cells, 4, initial_fill=fill)
    dx_m = solver.problem.voxel_size_m
    height_m = (np.arange(9) + 0.5) * dx_m
    fall_time_s = math.sqrt(2.0 * 8 * dx_m / GRAVITY_M_PER_S2)
    for time_s in (0.01, 0.02, 0.03, 0.04):  # until the first of the spread metal lands
        solver.advance(time_s)
        fallen_m = ((fill - _check_volume(solver).fill) * height_m).sum() / fill.sum()
        assert fallen_m == pytest.approx(0.5 * GRAVITY_M_PER_S2 * time_s**2, rel=0.12)
    solver.advance(1.5 * fall_time_s)
    state = _check_volume(solver)
    assert state.fill[:, :, 0].sum() == pytest.approx(fill_of_drop, rel=1e-6)
    assert np.abs(state.velocity_m_per_s[..., 2]).max() < 1e-6


def test_metal_over_ledges_gets_no_faster_than_its_energy_allows() -> None:
    """Traces of metal on narrow ledges once gained speed as long as the run went on."""
    open_cells = np.zeros((9, 3, 12), dtype=bool)
    open_cells[1:8, :, 1:11] = True
    for i in range(3):
        open_cells[3 + i, :, 3 + 2 * i] = False
        open_cells[6 - 2 * i, 1:, 8] = False
    inlets = np.zeros_like(open_cells)
    inlets[1:3, 1, 11] = True
    solver = _solver(
        open_cells,
        4,
        inlet_cells=inlets,
        inlet_velocity_m_per_s=(0.0, 0.0, -1.0),
        inlet_stop_time_s=0.08,
    )
    height_m = 10 * solver.problem.voxel_size_m
    limit = math.sqrt(1.0 + 2.0 * GRAVITY_M_PER_S2 * height_m)
    for time_s in np.linspace(0.05, 0.6, 12):
        solver.advance(time_s)
        assert np.abs(_check_volume(solver).velocity_m_per_s).max() < limit


# --- U-shaped vessel ---------------------------------------------------------------------------


def _u_shape(n: int) -> Bools:
    """Two arms of the width n, 5 n high, on a base of the height n; n free between the arms."""
    open_cells = np.ones((3 * n, 1, 6 * n), dtype=bool)
    open_cells[n : 2 * n, :, n:] = False
    return open_cells


def test_levels_in_a_u_shaped_vessel() -> None:
    """Filled through one arm for a while; the mean level follows from the volume poured."""
    n, speed_m_per_s, stop_s = 4, 0.5, 0.34
    open_cells = _u_shape(n)
    inlets = np.zeros_like(open_cells)
    # Half as wide as the arm. Metal that fills the arm up to a closed top would hang there by its
    # suction, because the model lets no air in.
    inlets[: n // 2, :, -1] = True
    open_cells[inlets] = False
    solver = _solver(
        open_cells,
        n,
        inlet_cells=inlets,
        inlet_velocity_m_per_s=(0.0, 0.0, -speed_m_per_s),
        inlet_stop_time_s=stop_s,
    )
    solver.advance(stop_s)
    assert _check_volume(solver).inflow_m3 == pytest.approx(
        speed_m_per_s * stop_s * (WIDTH_M / 2.0) * WIDTH_M / n, rel=1e-9
    )
    dx_m = solver.problem.voxel_size_m
    left_m, right_m = [], []
    for time_s in np.linspace(0.8, 1.18, 39):  # one period of the swing, 0.38 s
        solver.advance(time_s)
        state = solver.state()
        left_m.append(_levels_m(state, dx_m, slice(0, n)))
        right_m.append(_levels_m(state, dx_m, slice(2 * n, 3 * n)))
    _check_volume(solver)
    expected_m = WIDTH_M + (speed_m_per_s * stop_s / 2.0 - 3.0 * WIDTH_M) / 2.0
    # The base is full, so the arms hold the rest. At rest both are at the same level; here they
    # still swing, because nothing but the corners brakes them.
    assert 0.5 * (left_m[-1] + right_m[-1]) == pytest.approx(expected_m, rel=1e-6)
    assert np.mean(left_m) == pytest.approx(expected_m, abs=0.5 * dx_m)
    assert np.mean(right_m) == pytest.approx(expected_m, abs=0.5 * dx_m)


# --- swinging column ---------------------------------------------------------------------------


def _bend_length_over_width(m: int) -> float:
    """Length of straight channel with the inertia of the bend of the U, over its width.

    A liquid without friction that starts from rest moves with u = grad(phi), and div u = 0 makes
    phi a solution of the Laplace equation without flow through the walls. A straight channel of
    the length L needs the difference u L of phi. The U is solved with arms of 3 widths and m
    cells per width; what is left after the arms is the bend.
    """
    arm = 3
    inside = np.ones((3 * m, (1 + arm) * m), dtype=bool)
    inside[m : 2 * m, m:] = False
    index = np.full(inside.shape, -1)
    index[inside] = np.arange(inside.sum())
    pairs = [
        np.stack([low[both], high[both]])
        for low, high in ((index[:-1], index[1:]), (index[:, :-1], index[:, 1:]))
        for both in [(low >= 0) & (high >= 0)]
    ]
    i, j = np.concatenate(pairs, axis=1)
    count = int(inside.sum())
    diagonal = np.bincount(np.concatenate([i, j]), minlength=count).astype(float)
    left, right = index[:m, -1], index[2 * m :, -1]
    diagonal[left] += 2.0  # phi = 1 half a cell above the left arm, 0 above the right one
    diagonal[right] += 2.0
    source = np.zeros(count)
    source[left] = 2.0
    n = np.arange(count)
    entries = np.concatenate([diagonal, np.full(2 * i.size, -1.0)])
    places = (np.concatenate([n, i, j]), np.concatenate([n, j, i]))
    phi = spsolve(coo_matrix((entries, places)).tocsr(), source)
    flow = 2.0 * float((1.0 - phi[left]).sum())  # per depth, with the mean velocity flow / 1 width
    return 1.0 / flow - 2.0 * arm


@pytest.mark.parametrize("n", [4, 8])
def test_period_of_a_swinging_column(n: int) -> None:
    """Two unequal levels swing: L z'' = -2 g z with the length L of the column."""
    open_cells = _u_shape(n)
    fill = np.zeros(open_cells.shape)
    start = n // 4
    fill[:n, :, : 4 * n + start] = 1.0
    fill[2 * n :, :, : 4 * n - start] = 1.0
    fill[n : 2 * n, :, :n] = 1.0
    solver = _solver(open_cells, n, initial_fill=fill)
    dx_m = solver.problem.voxel_size_m
    length_m = (2 * 3 + _bend_length_over_width(32)) * WIDTH_M
    period_s = 2.0 * math.pi * math.sqrt(length_m / (2.0 * GRAVITY_M_PER_S2))
    times_s = np.linspace(0.0, 0.85 * period_s, 86)
    rise_m = []
    for time_s in times_s:
        solver.advance(time_s)
        state = solver.state()
        left, right = slice(0, n), slice(2 * n, 3 * n)
        rise_m.append(0.5 * (_levels_m(state, dx_m, left) - _levels_m(state, dx_m, right)))
    _check_volume(solver)
    rise = np.array(rise_m)
    before = np.flatnonzero(rise[:-1] * rise[1:] < 0.0)
    assert before.size == 2
    crossings_s = times_s[before] - rise[before] * np.diff(times_s)[before] / np.diff(rise)[before]
    assert 2.0 * np.diff(crossings_s)[0] == pytest.approx(period_s, rel={4: 0.0085, 8: 0.005}[n])
    assert np.abs(rise).max() <= rise[0] * (1.0 + 1e-9)


# --- filling from below ------------------------------------------------------------------------


@pytest.mark.parametrize("gravity", [GRAVITY_M_PER_S2, 0.0])
@pytest.mark.parametrize("speed_m_per_s", [0.1, 0.5])
def test_box_filled_evenly_from_below(speed_m_per_s: float, gravity: float) -> None:
    """The surface stays flat and rises with the speed of the inlet until the box is full."""
    n, height = 5, 8
    open_cells = np.ones((n, n, height + 1), dtype=bool)
    open_cells[:, :, 0] = False
    solver = _solver(
        open_cells,
        n,
        inlet_cells=~open_cells,
        inlet_velocity_m_per_s=(0.0, 0.0, speed_m_per_s),
        gravity_m_per_s2=(0.0, 0.0, -gravity),
    )
    dx_m = solver.problem.voxel_size_m
    full_s = height * dx_m / speed_m_per_s
    for share in np.linspace(0.05, 1.1, 22):
        solver.advance(share * full_s)
        level = _check_volume(solver).fill.sum(axis=2)
        np.testing.assert_allclose(level, height * min(share, 1.0), atol=0.05)
    assert solver.full_time_s == pytest.approx(full_s, rel=1e-6)
    # Rounding alone can make the flat surface uneven by some 1e-4 of a cell, in both solvers.
    np.testing.assert_allclose(solver.state().fill[:, :, 1:], 1.0, atol=1e-3)


def test_cavity_with_a_side_ingate_gets_full() -> None:
    """Splash, a ceiling and enclosed voids: the time to fill is volume over flow all the same."""
    n = 2
    open_cells = np.zeros((14, n + 2, 9), dtype=bool)
    across = slice(1, n + 1)
    open_cells[3:-1, across, 1:-1] = True
    open_cells[1:3, across, 1:3] = True
    inlets = np.zeros_like(open_cells)
    inlets[0, across, 1:3] = True
    speed_m_per_s = 0.5
    solver = _solver(
        open_cells, n, inlet_cells=inlets, inlet_velocity_m_per_s=(speed_m_per_s, 0.0, 0.0)
    )
    full_s = open_cells.sum() / inlets.sum() * solver.problem.voxel_size_m / speed_m_per_s
    solver.advance(full_s * (1.0 - 1e-9))  # a last step without length must not give wild speeds
    # Cells above 1 and voids even out in the time of a fall over one cell, 0.035 s.
    solver.advance(full_s + 10.0 * 0.035)
    state = _check_volume(solver)
    assert solver.full_time_s == pytest.approx(full_s, rel=1e-6)
    assert state.fill[open_cells].min() > 0.99
    assert np.abs(state.velocity_m_per_s).max() < 2.0
    assert state.model_limits == MODEL_LIMITS


# --- dam break ---------------------------------------------------------------------------------


def _collapse(n: int, mirrored: bool = False) -> tuple[AnySolver, Floats, Floats]:
    """A column, n wide and 2 n high, collapses in a box 6 n wide. Times in sqrt(width / g)."""
    open_cells = np.ones((6 * n, 1, 3 * n), dtype=bool)
    fill = np.zeros(open_cells.shape)
    fill[:n, :, : 2 * n] = 1.0
    if mirrored:
        fill = fill[::-1]
    solver = _solver(open_cells, n, initial_fill=fill)
    height_m = (np.arange(3 * n) + 0.5) * solver.problem.voxel_size_m
    unit_s = math.sqrt(WIDTH_M / GRAVITY_M_PER_S2)
    front, energy = [], []
    for time_s in np.linspace(0.0, 4.0, 81) * unit_s:
        solver.advance(time_s)
        state = solver.state()
        front.append(np.flatnonzero(state.fill[:, 0, 0] > 0.5).max() + 1)
        kinetic = 0.5 * (state.velocity_m_per_s**2).sum(axis=3)
        energy.append((state.fill * (kinetic + GRAVITY_M_PER_S2 * height_m)).sum())
    return solver, np.array(front) / n, np.array(energy) / energy[0]


def test_dam_break_keeps_volume_and_makes_no_energy() -> None:
    """No closed answer exists. TODO(source): the measured front of an experiment."""
    solver, front, energy = _collapse(8)
    _check_volume(solver)
    assert energy.max() < 1.03
    assert energy[-1] > 0.82  # 0.86; advection without slopes would leave 0.78
    _, coarse_front, _ = _collapse(4)
    times = np.linspace(0.0, 4.0, 81)
    for widths in (3.0, 4.0):
        arrival = times[np.argmax(front >= widths)]
        coarse_arrival = times[np.argmax(coarse_front >= widths)]
        assert arrival == pytest.approx(coarse_arrival, rel=0.1)


def test_mirrored_problem_gives_the_mirrored_flow() -> None:
    """In space, with an obstacle and gravity across the axes, until after the first splash."""
    open_cells = np.ones((8, 5, 7), dtype=bool)
    open_cells[3:5, 1:3, :2] = False
    fill = np.zeros(open_cells.shape)
    fill[:3, 1:4, 1:6] = 1.0
    states = []
    for sign in (1, -1):
        solver = _solver(
            open_cells[::sign],
            4,
            initial_fill=fill[::sign],
            gravity_m_per_s2=(sign * 1.0, 2.0, -GRAVITY_M_PER_S2),
        )
        solver.advance(0.09)
        states.append(_check_volume(solver).fill[::sign])
    assert np.abs(states[0] - fill).max() > 0.9
    np.testing.assert_allclose(states[1], states[0], atol=1e-10)


# --- regions and limits of a run ---------------------------------------------------------------


def test_two_cavities_fill_on_their_own() -> None:
    """The inlet of a full cavity closes; the other one goes on."""
    open_cells = np.zeros((5, 1, 7), dtype=bool)
    open_cells[:2, :, 1:4] = True
    open_cells[3:, :, 1:7] = True
    inlets = np.zeros_like(open_cells)
    inlets[:2, :, 0] = inlets[3:, :, 0] = True
    solver = _solver(open_cells, 4, inlet_cells=inlets, inlet_velocity_m_per_s=(0.0, 0.0, 0.3))
    dx_m = solver.problem.voxel_size_m
    solver.advance(4.5 * dx_m / 0.3)
    fill = _check_volume(solver).fill
    np.testing.assert_allclose(fill[:2].sum(axis=2), 3.0, atol=1e-6)
    np.testing.assert_allclose(fill[3:].sum(axis=2), 4.5, atol=0.05)
    assert solver.full_time_s is None
    solver.advance(7.0 * dx_m / 0.3)
    assert solver.full_time_s == pytest.approx(6.0 * dx_m / 0.3, rel=1e-6)


def test_full_cavity_closes_only_its_own_inlets() -> None:
    """An inlet beside another cavity, and one inlet that feeds two cavities, go on."""
    open_cells = np.zeros((3, 1, 8), dtype=bool)
    open_cells[:2, :, 1] = True
    open_cells[2, :, 2:] = True
    inlets = np.zeros_like(open_cells)
    inlets[0, :, 0] = inlets[2, :, 1] = True
    solver = _solver(open_cells, 4, inlet_cells=inlets, inlet_velocity_m_per_s=(0.0, 0.0, 0.3))
    solver.advance(0.1)
    assert _check_volume(solver).fill[open_cells].min() > 0.99
    assert solver.full_time_s == pytest.approx(6 * 0.003 / 0.3, rel=1e-6)

    open_cells = np.zeros((6, 1, 4), dtype=bool)
    open_cells[1:, :, 0] = True
    open_cells[0, :, 1:3] = True
    inlets = np.zeros_like(open_cells)
    inlets[0, :, 0] = True
    solver = _solver(open_cells, 4, inlet_cells=inlets, inlet_velocity_m_per_s=(0.3, 0.0, 0.3))
    solver.advance(5 * 0.003 / 0.3 + 0.3)
    assert _check_volume(solver).fill[open_cells].min() > 0.99
    assert solver.full_time_s == pytest.approx(5 * 0.003 / 0.3, rel=1e-6)


@pytest.mark.parametrize("cells", range(3, 12))
def test_inlet_that_stops_when_the_box_is_full(cells: int) -> None:
    """The box is full at the stop time to rounding; the result says so in every case."""
    open_cells = np.ones((1, 1, cells + 1), dtype=bool)
    open_cells[:, :, 0] = False
    solver = _solver(
        open_cells,
        4,
        inlet_cells=~open_cells,
        inlet_velocity_m_per_s=(0.0, 0.0, 0.07),
        inlet_stop_time_s=cells * 0.003 / 0.07,
    )
    solver.advance(1.0)
    assert _check_volume(solver).fill[open_cells].min() > 1.0 - 1e-9
    assert solver.full_time_s == pytest.approx(cells * 0.003 / 0.07, rel=1e-6)


@pytest.mark.parametrize("output_interval_s", [0.0034, 0.0037, 0.004, 0.0049])
def test_last_air_cell_does_not_take_the_whole_inflow(output_interval_s: float) -> None:
    """A jet fills a box. Which cell is full last depends on the steps, so on the outputs too."""
    open_cells = np.ones((6, 4, 9), dtype=bool)
    open_cells[0, 1:3, 3:5] = False
    solver = _solver(
        open_cells,
        4,
        inlet_cells=~open_cells,
        inlet_velocity_m_per_s=(1.5, 0.0, 0.0),
        gravity_m_per_s2=(6.0, 2.0, -7.0),
    )
    for time_s in np.arange(0.07, 0.118, output_interval_s):
        solver.advance(time_s)
        assert _check_volume(solver).fill.max() < 1.02
    assert solver.full_time_s == pytest.approx(212 * 0.003 / (4 * 1.5), rel=1e-6)


@pytest.mark.parametrize("up", [1, -1])
def test_pressure_in_a_full_mold_is_zero_at_the_top(up: int) -> None:
    """At rest after filling: p = density * gravity * depth below the highest cell center."""
    open_cells = np.ones((3, 3, 7), dtype=bool)
    open_cells[:, :, 0] = False
    solver = _solver(
        open_cells[:, :, ::up],
        4,
        inlet_cells=~open_cells[:, :, ::up],
        inlet_velocity_m_per_s=(0.0, 0.0, up * 0.3),
        gravity_m_per_s2=(0.0, 0.0, -up * GRAVITY_M_PER_S2),
    )
    solver.advance(0.3)
    pressure_pa = _check_volume(solver).pressure_pa[:, :, ::up]
    depth_m = (6 - np.arange(1, 7)) * solver.problem.voxel_size_m
    expected_pa = np.broadcast_to(DENSITY_KG_PER_M3 * GRAVITY_M_PER_S2 * depth_m, (3, 3, 6))
    np.testing.assert_allclose(pressure_pa[:, :, 1:], expected_pa, atol=0.5)


def test_time_cannot_go_back() -> None:
    solver = _solver(np.ones((2, 2, 2), dtype=bool), 2)
    solver.advance(0.01)
    assert solver.state().time_s == 0.01
    with pytest.raises(ValueError, match="time_s must be"):
        solver.advance(0.005)
    with pytest.raises(ValueError, match="time_s must be"):
        solver.advance(math.inf)
