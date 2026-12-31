"""The fast solver against the reference. The cases with known answers are in
test_filling_reference.py and run on both."""

from typing import Any

import numpy as np
import pytest

from mrfoundry.flow import FillingProblem, FillingSolver, ReferenceFillingSolver, scheme

FILL_LIMIT = 1e-6
"""Largest difference of the fill of a cell before the first splash."""

VOXEL_M = 0.003


def _problem(open_cells: np.ndarray, **inputs: Any) -> FillingProblem:
    inputs.setdefault("gravity_m_per_s2", (0.0, 0.0, -10.0))
    return FillingProblem(
        voxel_size_m=VOXEL_M, open_cells=open_cells, density_kg_per_m3=7000.0, **inputs
    )


def _swinging_column() -> FillingProblem:
    n = 4
    open_cells = np.zeros((3 * n, 1, 7 * n), dtype=bool)
    open_cells[:n] = open_cells[2 * n :] = open_cells[:, :, :n] = True
    fill = np.zeros(open_cells.shape)
    fill[:n, :, : 4 * n + 1] = 1.0
    fill[2 * n :, :, : 4 * n - 1] = 1.0
    fill[n : 2 * n, :, :n] = 1.0
    return _problem(open_cells, initial_fill=fill)


def _collapsing_column() -> FillingProblem:
    n = 4
    open_cells = np.ones((6 * n, 2, 3 * n), dtype=bool)
    fill = np.zeros(open_cells.shape)
    fill[:n, :, : 2 * n] = 1.0
    return _problem(open_cells, initial_fill=fill)


def _jet_into_a_box() -> FillingProblem:
    """Gravity along no axis, an inlet in a wall, and a box that gets full."""
    open_cells = np.ones((6, 4, 9), dtype=bool)
    inlets = np.zeros_like(open_cells)
    inlets[0, 1:3, 3:5] = True
    return _problem(
        open_cells & ~inlets,
        inlet_cells=inlets,
        inlet_velocity_m_per_s=(1.5, 0.0, 0.0),
        gravity_m_per_s2=(6.0, 2.0, -7.0),
    )


def _pour_over_ledges() -> FillingProblem:
    open_cells = np.zeros((9, 3, 12), dtype=bool)
    open_cells[1:8, :, 1:11] = True
    for i in range(3):
        open_cells[3 + i, :, 3 + 2 * i] = False
        open_cells[6 - 2 * i, 1:, 8] = False
    inlets = np.zeros_like(open_cells)
    inlets[1:3, 1, 11] = True
    return _problem(
        open_cells,
        inlet_cells=inlets,
        inlet_velocity_m_per_s=(0.0, 0.0, -1.0),
        inlet_stop_time_s=0.08,
    )


def _scattered_metal() -> FillingProblem:
    """Random solid cells and random fills: closed regions, lone cells, thin traces."""
    rng = np.random.default_rng(1)
    open_cells = rng.random((6, 5, 7)) > 0.3
    fill = np.where(open_cells, rng.random(open_cells.shape), 0.0)
    return _problem(open_cells, initial_fill=fill)


def _metal_beside_a_shallow_cell() -> FillingProblem:
    """A cell too shallow for a pressure beside full ones: what the first step does with it."""
    fill = np.zeros((4, 1, 4))
    fill[:3, 0, 0] = (1.0, 1.0, 0.4)
    return _problem(np.ones(fill.shape, dtype=bool), initial_fill=fill)


def _without_gravity() -> FillingProblem:
    """A jet meets metal with a void in it, and only its speed closes the void."""
    open_cells = np.ones((8, 3, 3), dtype=bool)
    inlets = np.zeros_like(open_cells)
    inlets[0] = True
    fill = np.zeros(open_cells.shape)
    fill[1:6] = 1.0
    fill[3, 1, 1] = 0.7
    return _problem(
        open_cells & ~inlets,
        inlet_cells=inlets,
        inlet_velocity_m_per_s=(0.5, 0.0, 0.0),
        initial_fill=fill,
        gravity_m_per_s2=(0.0, 0.0, 0.0),
    )


def _metal_beside_an_inlet() -> FillingProblem:
    """Metal at rest next to an inlet: it must not start with the velocity of the inlet."""
    inlets = np.zeros((2, 3, 1), dtype=bool)
    inlets[0, 2, 0] = True
    fill = np.zeros(inlets.shape)
    fill[0, 0, 0] = fill[0, 1, 0] = fill[1, 0, 0] = fill[1, 2, 0] = 1.0
    return _problem(
        ~inlets, inlet_cells=inlets, inlet_velocity_m_per_s=(1.0, 0.0, 0.0), initial_fill=fill
    )


CASES = {
    "beside an inlet": (_metal_beside_an_inlet, 0.002),
    "shallow": (_metal_beside_a_shallow_cell, 0.02),
    "no gravity": (_without_gravity, 0.01),
    "swing": (_swinging_column, 0.4),
    "collapse": (_collapsing_column, 0.1),
    "jet": (_jet_into_a_box, 0.12),
    "ledges": (_pour_over_ledges, 0.2),
    "scattered": (_scattered_metal, 0.05),
}


@pytest.mark.parametrize("case", CASES)
def test_fast_solver_agrees_with_the_reference(case: str) -> None:
    build, end_s = CASES[case]
    reference = ReferenceFillingSolver(build())
    fast = FillingSolver(build(), threads=2)
    for time_s in np.linspace(0.0, end_s, 9)[1:]:
        reference.advance(time_s)
        fast.advance(time_s)
        expected, state = reference.state(), fast.state()
        assert state.steps == expected.steps
        assert state.time_s == expected.time_s
        assert state.model_limits == expected.model_limits
        assert state.inflow_m3 == pytest.approx(expected.inflow_m3, rel=1e-9)
        np.testing.assert_allclose(state.fill, expected.fill, rtol=0, atol=FILL_LIMIT)
        np.testing.assert_allclose(
            state.velocity_m_per_s, expected.velocity_m_per_s, rtol=0, atol=1e-5
        )
        head_pa = 7000.0 * 10.0 * VOXEL_M
        np.testing.assert_allclose(
            state.pressure_pa, expected.pressure_pa, rtol=0, atol=1e-3 * head_pa
        )
    assert (reference.full_time_s is not None) == (case == "jet")
    if reference.full_time_s is None:
        assert fast.full_time_s is None
    else:
        assert fast.full_time_s == pytest.approx(reference.full_time_s, rel=1e-9)


@pytest.mark.parametrize("case", CASES)
def test_result_does_not_depend_on_the_threads(case: str) -> None:
    build, end_s = CASES[case]
    states = []
    for threads in (1, 2, 3, 5):
        solver = FillingSolver(build(), threads=threads)
        solver.advance(end_s)
        states.append(solver.state())
    for state in states[1:]:
        for name in ("fill", "velocity_m_per_s", "pressure_pa"):
            assert getattr(state, name).tobytes() == getattr(states[0], name).tobytes()
        assert state.inflow_m3 == states[0].inflow_m3
        assert state.rounded_volume_m3 == states[0].rounded_volume_m3


def test_threads_change_nothing_on_a_grid_of_many_blocks() -> None:
    """More than one block of 4096 cells in every list."""
    n = 40
    open_cells = np.ones((n, n, n), dtype=bool)
    open_cells[15:18, 5:30, :25] = False
    fill = np.zeros(open_cells.shape)
    fill[:, :, : n // 2] = open_cells[:, :, : n // 2]
    problem = _problem(open_cells, initial_fill=fill, gravity_m_per_s2=(3.0, 1.0, -9.0))
    states = []
    for threads in (1, 4):
        solver = FillingSolver(problem, threads=threads)
        solver.advance(0.03)
        states.append(solver.state())
    assert states[0].steps > 5
    assert states[0].fill.tobytes() == states[1].fill.tobytes()
    assert states[0].pressure_pa.tobytes() == states[1].pressure_pa.tobytes()
    assert states[0].fill.sum() == pytest.approx(fill.sum(), rel=1e-10)


@pytest.mark.parametrize("case", ["swing", "collapse", "jet"])
def test_pressure_tolerance_does_not_move_the_result(
    case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    build, end_s = CASES[case]
    fills = []
    for tolerance in (scheme.PRESSURE_TOLERANCE, 1e-3 * scheme.PRESSURE_TOLERANCE):
        monkeypatch.setattr(scheme, "PRESSURE_TOLERANCE", tolerance)
        solver = FillingSolver(build(), threads=1)
        solver.advance(end_s)
        fills.append(solver.state().fill)
    np.testing.assert_allclose(fills[0], fills[1], rtol=0, atol=FILL_LIMIT)


def test_many_closed_pockets() -> None:
    """Pockets of two cells without a surface: on a coarse grid nothing of them is left."""
    open_cells = np.zeros((24, 24, 24), dtype=bool)
    open_cells[::4, ::4, ::4] = open_cells[1::4, ::4, ::4] = True
    open_cells[:, 2, :] = True
    fill = open_cells * 1.0
    fill[:, 2, 12:] = 0.0
    fill[0, 0, 0] = 0.7
    solver = FillingSolver(
        _problem(open_cells, initial_fill=fill, gravity_m_per_s2=(3.0, 1.0, -9.0)), threads=2
    )
    solver.advance(0.01)
    state = solver.state()
    assert np.isfinite(state.pressure_pa).all()
    assert state.fill.sum() == pytest.approx(fill.sum(), rel=1e-9)


def test_tiny_velocities_give_numbers() -> None:
    """In this box a velocity shrinks by squaring in every step, until a volume was 0/0. It takes
    luck to find one: this is the only seed in some 36,000."""
    rng = np.random.default_rng(14998)
    shape = (5, 8, 6)
    assert tuple(rng.integers(2, 9, 3)) == shape
    open_cells = rng.random(shape) > 0.3
    fill = np.where(open_cells & (rng.random(shape) < 0.5), 1.0, 0.0)
    solver = FillingSolver(_problem(open_cells, initial_fill=fill), threads=1)
    solver.advance(0.1)
    assert solver.state().fill.sum() == pytest.approx(fill.sum(), rel=1e-9)


def test_pressure_cycles_do_not_grow_with_the_grid() -> None:
    """A vessel with a thin wall, half full, at 4 times the resolution."""
    cycles = []
    for n in (12, 48):
        open_cells = np.ones((n, n, n), dtype=bool)
        open_cells[n // 2, :, n // 6 :] = False
        fill = np.zeros(open_cells.shape)
        fill[:, :, : n // 2] = open_cells[:, :, : n // 2]
        solver = FillingSolver(
            FillingProblem(
                voxel_size_m=0.1 / n,
                open_cells=open_cells,
                density_kg_per_m3=7000.0,
                gravity_m_per_s2=(3.0, 1.0, -9.0),
                initial_fill=fill,
            ),
            threads=4,
        )
        solver.advance(0.02)
        cycles.append(solver.mean_pressure_cycles)
    assert cycles[1] < 2.0 * cycles[0]
    assert cycles[1] < 25.0


@pytest.mark.parametrize("threads", [0, -1, 1.5, True, 1025])
def test_wrong_number_of_threads(threads: Any) -> None:
    with pytest.raises(ValueError, match="threads"):
        FillingSolver(_swinging_column(), threads=threads)


def test_time_goes_on_only() -> None:
    solver = FillingSolver(_swinging_column())
    solver.advance(0.01)
    assert solver.time_s == 0.01
    steps = solver.steps
    solver.advance(0.01)
    assert solver.steps == steps
    for time_s in (0.005, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="time_s"):
            solver.advance(time_s)
