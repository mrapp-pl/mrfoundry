"""Tests of the native step against the NumPy step on random problems.

Every material and value here is fictitious. The verification cases of the solver run with the
native step as well: see test_solidification_solver.py.
"""

import math
from dataclasses import replace
from itertools import pairwise

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.mesh.contact_area import ContactAreaFactors
from mrfoundry.mesh.metal_contents import MetalContents
from mrfoundry.solid import (
    ConductionProblem,
    EnthalpyTable,
    NativeUpdateStep,
    NumpyUpdateStep,
    ThermalState,
    conduction,
)
from mrfoundry.solid.cell_box import BoxHeat, CellBox
from mrfoundry.solid.conduction import AXES, ConductivityTable, OuterFaces, step_limit

type Array = NDArray[np.float64]

LOW_K, HIGH_K = 300.0, 1000.0
EPS = float(np.finfo(np.float64).eps)


def enthalpy_table(rng: np.random.Generator, *, plateau: bool) -> EnthalpyTable:
    """A random fictitious curve over 300 to 1000 K, with or without a melting temperature."""
    inner = rng.uniform(LOW_K + 1.0, HIGH_K - 1.0, int(rng.integers(0, 6)))
    temperature = np.sort(np.concatenate([[LOW_K, HIGH_K], inner]))
    capacity = rng.uniform(5e4, 5e6, temperature.size)
    linear = np.diff(temperature) * capacity[:-1]
    quadratic = np.diff(temperature) * np.diff(capacity) / 2.0
    ends = np.stack([capacity[:-1], capacity[1:]], axis=1)
    if plateau and temperature.size > 2:
        temperature = np.insert(temperature, 1, temperature[1])
        linear = np.insert(linear, 1, rng.uniform(1e7, 1e9))
        quadratic = np.insert(quadratic, 1, 0.0)
        ends = np.insert(ends, 1, capacity[1], axis=0)
    first = rng.uniform(-1e9, 1e9)
    return EnthalpyTable(
        material_id="fictitious",
        node_temperature_k=temperature,
        node_enthalpy_j_per_m3=np.cumsum(np.concatenate([[first], linear + quadratic])),
        node_solid_fraction=None,
        segment_heat_capacity_j_per_m3_k=ends,
        fully_solid_enthalpy_j_per_m3=None,
        fully_liquid_enthalpy_j_per_m3=None,
        range_set_by=("fictitious", "fictitious"),
        warnings=(),
        source_keys=(),
        _linear_j_per_m3=linear,
        _quadratic_j_per_m3=quadratic,
    )


def random_problem(
    rng: np.random.Generator, shape: tuple[int, int, int], outside: float = 0.2
) -> ConductionProblem:
    """Random materials in random cells, with all kinds of outer faces."""
    numbers = [1, 2, 7, 255]
    others = (1.0 - outside) / len(numbers)
    choices = np.array([0, *numbers], dtype=np.uint8)
    ids = rng.choice(choices, size=shape, p=[outside, *[others] * len(numbers)])
    ids.flat[0] = 1
    contact = rng.choice(np.array([0.0, 1e-4, 3e-3]), size=(256, 256))
    contact = np.maximum(contact, contact.T)
    contact[0, :] = contact[:, 0] = math.inf
    flat = np.arange(ids.size).reshape(shape)
    faces = []
    for axis in AXES:
        for side in (0, -1):
            cells = np.take(flat, side, axis)
            faces.append(
                OuterFaces(
                    cells=np.sort(cells[np.take(ids, side, axis) != 0]),
                    axis=axis,
                    temperature_k=float(rng.uniform(LOW_K, HIGH_K)),
                    resistance_m2_k_per_w=float(rng.choice([0.0, 1e-3, 2e-2])),
                )
            )
    dx, dy, dz = (float(width) for width in rng.uniform(0.002, 0.02, 3))
    lower = []
    for axis in AXES:
        inside = np.take(flat, range(shape[axis] - 1), axis)[
            (np.take(ids, range(shape[axis] - 1), axis) != 0)
            & (np.take(ids, range(1, shape[axis]), axis) != 0)
        ]
        # Along y no face has a factor of its own when the last cell of the grid is a 1.
        share = 0.0 if axis == 1 and ids.flat[-1] == 1 else 0.3
        lower.append(np.sort(inside[rng.random(inside.size) < share]))
    x, y, z = lower
    fx, fy, fz = (rng.uniform(1e-3, 1.0, cells.size) for cells in lower)
    inside = np.flatnonzero(ids)
    own = inside[rng.random(inside.size) < (0.3 if ids.flat[-1] != 2 else 0.0)]
    return ConductionProblem(
        material_ids=ids,
        spacing_m=(dx, dy, dz),
        enthalpy_tables={n: enthalpy_table(rng, plateau=bool(rng.integers(2))) for n in numbers},
        conductivity_tables={
            n: ConductivityTable(
                # Within the range, so that some temperatures lie beyond the ends of the table.
                np.sort(rng.uniform(LOW_K, HIGH_K, points)),
                rng.uniform(0.5, 80.0, points),
            )
            for n, points in zip(numbers, (1, 2, 5, 12), strict=True)
        },
        contact_resistance_m2_k_per_w=contact,
        outer_faces=tuple(faces),
        temperature_range_k=(LOW_K, HIGH_K),
        contact_area=ContactAreaFactors(shape, (x, y, z), (fx, fy, fz)),
        metal_contents=MetalContents(shape, own, rng.uniform(0.2, 2.0, own.size)),
    )


@pytest.mark.parametrize("planes_at_once", [1, 2, 3, 5])
def test_the_step_limit_does_not_depend_on_the_planes_at_once(
    monkeypatch: pytest.MonkeyPatch, planes_at_once: int
) -> None:
    rng = np.random.default_rng(3081)
    for _ in range(20):
        nx, ny, nz = (int(n) for n in rng.integers(1, 9, 3))
        problem = random_problem(rng, (nx, ny, nz))
        monkeypatch.setattr(conduction, "_LIMIT_BLOCK_CELLS", nx * ny * nz)
        whole = step_limit(problem)
        monkeypatch.setattr(conduction, "_LIMIT_BLOCK_CELLS", planes_at_once * ny * nz)
        assert step_limit(problem) == whole


def random_state(rng: np.random.Generator, problem: ConductionProblem) -> ThermalState:
    """Any enthalpies of the curves, their ends and nodes included; garbage outside the domain."""
    enthalpy = np.empty(problem.shape)
    for number, cells in problem.cells_of.items():
        nodes = problem.enthalpy_tables[number].node_enthalpy_j_per_m3
        values = rng.uniform(nodes[0], nodes[-1], cells.size)
        exact = rng.random(cells.size) < 0.1
        values[exact] = rng.choice(nodes, np.count_nonzero(exact))
        enthalpy.reshape(-1)[cells] = values
    enthalpy[problem.material_ids == 0] = 0.0
    temperature = problem.temperature_k(enthalpy)
    outside = np.flatnonzero(problem.material_ids == 0)
    for field in (enthalpy, temperature):
        field.reshape(-1)[outside] = rng.choice([math.nan, math.inf, -math.inf, 1e9], outside.size)
    return ThermalState(enthalpy, temperature)


def stored_j(problem: ConductionProblem, change_j_per_m3: Array) -> float:
    """The heat behind a change of the enthalpy of every cell in the domain, in their order."""
    contents = problem.metal_contents
    assert contents is not None
    held = contents.at(np.flatnonzero(problem.material_ids))
    return math.fsum(change_j_per_m3 * held) * problem.cell_volume_m3


def outer_heat_rates_w(problem: ConductionProblem, old: ThermalState) -> Array:
    """The heat rate of every single outer face, with the bits of both steps."""
    flat = old.temperature_k.reshape(-1)
    outer = problem.outer_conductances_w_per_k(problem.conductivity_w_per_m_k(old.temperature_k))
    return np.concatenate(
        [
            k * (faces.temperature_k - flat[faces.cells])
            for faces, k in zip(problem.outer_faces, outer, strict=True)
        ]
    )


SHAPES = [
    (1, 1, 1),
    (7, 1, 1),
    (1, 7, 1),
    (1, 1, 7),
    (2, 3, 2),
    (6, 5, 9),
    (1, 90, 95),
    (25, 30, 20),
]


@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("shape", SHAPES)
def test_random_problems_give_the_bits_of_the_numpy_step(
    shape: tuple[int, int, int], seed: int
) -> None:
    rng = np.random.default_rng([seed, *shape])
    problem = random_problem(rng, shape, outside=0.2 if seed else 0.0)
    old = random_state(rng, problem)
    time_step_s = float(rng.uniform(0.2, 1.0)) * step_limit(problem).time_step_s
    inside = problem.material_ids != 0
    reference = NumpyUpdateStep(problem)
    steps = [NativeUpdateStep(problem, threads=threads) for threads in (1, 2, 3, 8)]
    for _ in range(3):
        expected = ThermalState.empty(shape)
        expected_heat_j = reference.advance(old, expected, time_step_s)
        heats_j = []
        for step in steps:
            new = ThermalState(np.full(shape, math.nan), np.full(shape, math.nan))
            heats_j.append(step.advance(old, new, time_step_s))
            np.testing.assert_array_equal(
                new.enthalpy_j_per_m3[inside], expected.enthalpy_j_per_m3[inside]
            )
            np.testing.assert_array_equal(new.temperature_k[inside], expected.temperature_k[inside])
        assert len(set(heats_j)) == 1
        # The bounds that mrfoundry.solid.native_step derives.
        rates_w = outer_heat_rates_w(problem, old)
        rounding_j = EPS * time_step_s * math.fsum(np.abs(rates_w))
        largest = max(faces.cells.size for faces in problem.outer_faces)
        assert abs(heats_j[0] - expected_heat_j) <= (largest + 4) * rounding_j
        assert abs(heats_j[0] - time_step_s * math.fsum(rates_w)) <= 3 * rounding_j
        old = expected


def beside(rng: np.random.Generator, nodes: Array, size: int) -> Array:
    """Nodes of a table and the floats next to them, all within the table, in random order."""
    values = np.concatenate([nodes, np.nextafter(nodes, -np.inf), np.nextafter(nodes, np.inf)])
    return rng.choice(np.clip(values, nodes[0], nodes[-1]), size)


@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
@pytest.mark.parametrize("seed", range(6))
def test_values_at_the_nodes_of_the_tables_give_the_bits_of_the_numpy_step(seed: int) -> None:
    """There the choice of the segment and the end of a segment decide the last bit."""
    rng = np.random.default_rng([seed, 11])
    shape = (12, 13, 14)
    problem = random_problem(rng, shape)
    time_step_s = 0.5 * step_limit(problem).time_step_s
    mixed = random_state(rng, problem)
    for number, cells in problem.cells_of.items():
        nodes = problem.conductivity_tables[number].temperature_k
        mixed.temperature_k.reshape(-1)[cells] = beside(rng, nodes, cells.size)
        # Half of the longest step moves H by at most half of its range, so it stays in its table.
        ends = problem.enthalpy_tables[number].node_enthalpy_j_per_m3[[0, -1]]
        mixed.enthalpy_j_per_m3.reshape(-1)[cells] = np.mean(ends)
    # No heat flows at one temperature and without outer faces, so H stays beside its node.
    still = random_state(rng, problem)
    still.temperature_k[...] = 500.0
    for number, cells in problem.cells_of.items():
        nodes = problem.enthalpy_tables[number].node_enthalpy_j_per_m3
        still.enthalpy_j_per_m3.reshape(-1)[cells] = beside(rng, nodes, cells.size)
    inside = problem.material_ids != 0
    for case, old in ((problem, mixed), (replace(problem, outer_faces=()), still)):
        expected, new = ThermalState.empty(shape), ThermalState.empty(shape)
        NumpyUpdateStep(case).advance(old, expected, time_step_s)
        NativeUpdateStep(case, threads=2).advance(old, new, time_step_s)
        for ours, theirs in (
            (new.enthalpy_j_per_m3, expected.enthalpy_j_per_m3),
            (new.temperature_k, expected.temperature_k),
        ):
            np.testing.assert_array_equal(ours[inside], theirs[inside])
    np.testing.assert_array_equal(new.enthalpy_j_per_m3[inside], still.enthalpy_j_per_m3[inside])


def test_the_heat_balance_of_one_step_closes() -> None:
    """The stored heat changes by what the outer faces let in, up to the rounding of H."""
    rng = np.random.default_rng(3)
    problem = random_problem(rng, (24, 25, 26))
    old, new = random_state(rng, problem), ThermalState.empty(problem.shape)
    heat_j = NativeUpdateStep(problem, threads=4).advance(old, new, step_limit(problem).time_step_s)
    inside = problem.material_ids != 0
    change = new.enthalpy_j_per_m3[inside] - old.enthalpy_j_per_m3[inside]
    # Rounding of one cell, with u = eps / 2: H once and the difference once, each below
    # u * largest; the sum of up to 12 heat rates and the two factors, 14 times below u times the
    # sum of their sizes. Within the step limit dt / V times that sum is at most the heat capacity
    # (at most 5e6 here) times the temperature range.
    largest = float(np.max(np.abs(new.enthalpy_j_per_m3[inside])))
    per_cell = EPS * (largest + 7.0 * 5e6 * (HIGH_K - LOW_K))
    tolerance_j = per_cell * change.size * problem.cell_volume_m3
    assert abs(heat_j) > 1e3 * tolerance_j
    assert abs(stored_j(problem, change) - heat_j) <= 2.0 * tolerance_j  # a content is at most 2


def test_an_enthalpy_that_leaves_its_table_is_an_error() -> None:
    rng = np.random.default_rng(5)
    problem = random_problem(rng, (20, 21, 22), outside=0.0)
    old, new = random_state(rng, problem), ThermalState.empty(problem.shape)
    time_step_s = 100.0 * step_limit(problem).time_step_s
    messages = set()
    for threads in (1, 2, 4):
        with pytest.raises(ValueError, match="outside the enthalpy table") as caught:
            NativeUpdateStep(problem, threads=threads).advance(old, new, time_step_s)
        messages.add(str(caught.value))
    assert len(messages) == 1  # always the first cell
    with pytest.raises(ValueError, match="is outside the table"):
        NumpyUpdateStep(problem).advance(old, new, time_step_s)


def test_a_number_of_threads_that_is_no_integer_is_refused() -> None:
    problem = random_problem(np.random.default_rng(0), (3, 3, 3))
    with pytest.raises(TypeError, match="threads must be an integer"):
        NativeUpdateStep(problem, threads=2.5)  # type: ignore[arg-type]


# --- the step apart for a box and the cells around it -------------------------------------


def random_box(rng: np.random.Generator, shape: tuple[int, int, int]) -> CellBox:
    """Any box of the grid, often with sides on those of the grid."""
    ends = [sorted(rng.choice(count + 1, 2, replace=False).tolist()) for count in shape]
    x, y, z = ends
    return CellBox((x[0], y[0], z[0]), (x[1], y[1], z[1]))


def nan_state(shape: tuple[int, int, int]) -> ThermalState:
    return ThermalState(np.full(shape, math.nan), np.full(shape, math.nan))


def copied(state: ThermalState) -> ThermalState:
    return ThermalState(state.enthalpy_j_per_m3.copy(), state.temperature_k.copy())


def assert_same(ours: ThermalState, theirs: ThermalState, cells: NDArray[np.bool_]) -> None:
    np.testing.assert_array_equal(ours.enthalpy_j_per_m3[cells], theirs.enthalpy_j_per_m3[cells])
    np.testing.assert_array_equal(ours.temperature_k[cells], theirs.temperature_k[cells])


def assert_same_heat(ours: BoxHeat, theirs: BoxHeat) -> None:
    for one, other in zip(ours, theirs, strict=True):
        assert (one is None) == (other is None)
        if one is not None and other is not None:
            np.testing.assert_array_equal(one, other)


@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
@pytest.mark.parametrize("seed", range(12))
@pytest.mark.parametrize("shape", [*SHAPES, (4, 40, 40), (30, 9, 41)])
def test_a_box_and_the_cells_around_it_give_the_bits_of_the_numpy_step(
    shape: tuple[int, int, int], seed: int
) -> None:
    rng = np.random.default_rng([seed, *shape, 5])
    problem = random_problem(rng, shape, outside=0.2 if seed else 0.0)
    box = random_box(rng, shape)
    in_domain = problem.material_ids != 0
    in_box = np.zeros(shape, dtype=np.bool_)
    in_box[box.slices] = True
    start = random_state(rng, problem)
    time_step_s = float(rng.uniform(0.1, 0.3)) * step_limit(problem).time_step_s
    reference = NumpyUpdateStep(problem).split(box)
    steps = [NativeUpdateStep(problem, threads=threads).split(box) for threads in (1, 2, 5)]

    # Three short steps in the box, then one as long as them around it.
    expected_heat = box.no_heat(shape)
    old = start
    states = [start]
    outer_j = 0.0
    for _ in range(3):
        new = copied(start)
        outer_j += reference.advance_box(old, new, time_step_s, expected_heat)
        states.append(new)
        old = new
    after = nan_state(shape)
    outer_j += reference.advance_around(start, after, 3.0 * time_step_s, expected_heat)
    assert np.all(np.isnan(after.enthalpy_j_per_m3[in_box]))

    totals_j = []
    for step in steps:
        heat = box.no_heat(shape)
        total_j = 0.0
        for old, expected in pairwise(states):
            new = nan_state(shape)
            total_j += step.advance_box(old, new, time_step_s, heat)
            assert_same(new, expected, in_domain & in_box)
            assert np.all(np.isnan(new.temperature_k[~in_box]))
            assert np.all(np.isnan(new.enthalpy_j_per_m3[~in_box]))
        assert_same_heat(heat, expected_heat)
        new = nan_state(shape)
        # The cells of the box do not count, whatever they hold.
        blank = copied(start)
        blank.enthalpy_j_per_m3[in_box] = blank.temperature_k[in_box] = math.nan
        total_j += step.advance_around(blank, new, 3.0 * time_step_s, heat)
        assert_same(new, after, in_domain & ~in_box)
        assert np.all(np.isnan(new.temperature_k[in_box]))
        assert np.all(np.isnan(new.enthalpy_j_per_m3[in_box]))
        assert_same_heat(heat, expected_heat)
        totals_j.append(total_j)
    assert len(set(totals_j)) == 1
    scale_j = 3.0 * time_step_s * math.fsum(np.abs(outer_heat_rates_w(problem, start)))
    assert abs(totals_j[0] - outer_j) <= 1e-9 * scale_j

    # What the outer faces let in is what the cells of both parts hold more.
    whole = in_domain & in_box
    last = np.where(whole, states[-1].enthalpy_j_per_m3, after.enthalpy_j_per_m3)[in_domain]
    before = start.enthalpy_j_per_m3[in_domain]
    largest = max(float(np.max(np.abs(before))), float(np.max(np.abs(last))))
    tolerance_j = 16 * EPS * (largest + 5e9) * last.size * problem.cell_volume_m3
    assert abs(stored_j(problem, last - before) - outer_j) <= 2.0 * tolerance_j


@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
def test_one_step_of_both_parts_is_the_step_of_the_grid_up_to_rounding() -> None:
    rng = np.random.default_rng(9)
    shape = (14, 15, 16)
    problem = random_problem(rng, shape)
    box = CellBox((3, 0, 5), (9, 6, 16))
    old, whole, apart = random_state(rng, problem), nan_state(shape), nan_state(shape)
    time_step_s = 0.5 * step_limit(problem).time_step_s
    NumpyUpdateStep(problem).advance(old, whole, time_step_s)
    step, heat = NativeUpdateStep(problem).split(box), box.no_heat(shape)
    step.advance_box(old, apart, time_step_s, heat)
    step.advance_around(old, apart, time_step_s, heat)
    inside = problem.material_ids != 0
    np.testing.assert_allclose(
        apart.enthalpy_j_per_m3[inside], whole.enthalpy_j_per_m3[inside], rtol=0, atol=1e-4
    )


def test_a_box_that_does_not_fit_is_refused() -> None:
    problem = random_problem(np.random.default_rng(0), (5, 6, 7))
    old, new = random_state(np.random.default_rng(1), problem), nan_state((5, 6, 7))
    box = CellBox((1, 1, 0), (3, 4, 7))
    heat = box.no_heat((5, 6, 7))
    with pytest.raises(ValueError, match="lie in the grid"):
        NativeUpdateStep(problem).split(CellBox((1, 1, 0), (3, 4, 8))).advance_box(
            old, new, 1e-3, (*(None,) * 6,)
        )
    with pytest.raises(ValueError, match="for each side of the box with cells beyond"):
        NativeUpdateStep(problem).split(box).advance_box(old, new, 1e-3, (*(None,) * 6,))
    wrong = (heat[2], *heat[1:])
    with pytest.raises(ValueError, match="one value for each face"):
        NativeUpdateStep(problem).split(box).advance_box(old, new, 1e-3, wrong)
    x_sides = next(side for side in heat if side is not None)
    for shared in (
        (x_sides, x_sides, *heat[2:]),
        (old.temperature_k.reshape(-1)[: x_sides.size].reshape(x_sides.shape), *heat[1:]),
    ):
        for advance in ("advance_box", "advance_around"):
            with pytest.raises(ValueError, match="must not share memory with the fields or each"):
                getattr(NativeUpdateStep(problem).split(box), advance)(old, new, 1e-3, shared)
    x_sides.flags.writeable = False
    with pytest.raises(ValueError, match="must be writable"):
        NativeUpdateStep(problem).split(box).advance_box(old, new, 1e-3, heat)
    assert np.all(np.isnan(new.temperature_k))
