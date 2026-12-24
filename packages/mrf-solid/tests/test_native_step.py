"""Tests of the native step against the NumPy step on random problems.

Every material and value here is fictitious. The verification cases of the solver run with the
native step as well: see test_solidification_solver.py.
"""

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.solid import (
    ConductionProblem,
    EnthalpyTable,
    NativeUpdateStep,
    NumpyUpdateStep,
    ThermalState,
)
from mrfoundry.solid.conduction import AXES, ConductivityTable, OuterFaces, step_limit

type Array = NDArray[np.float64]

LOW_K, HIGH_K = 300.0, 1000.0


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
    )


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


def heat_tolerance_j(problem: ConductionProblem, old: ThermalState, time_step_s: float) -> float:
    """The bound that mrfoundry.solid.native_step derives."""
    flat = old.temperature_k.reshape(-1)
    outer = problem.outer_conductances_w_per_k(problem.conductivity_w_per_m_k(old.temperature_k))
    absolute_w = sum(
        float(np.sum(k * np.abs(faces.temperature_k - flat[faces.cells])))
        for faces, k in zip(problem.outer_faces, outer, strict=True)
    )
    largest = max(faces.cells.size for faces in problem.outer_faces)
    return (largest + 4) * float(np.finfo(np.float64).eps) * time_step_s * absolute_w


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
        tolerance_j = heat_tolerance_j(problem, old, time_step_s)
        assert abs(heats_j[0] - expected_heat_j) <= tolerance_j
        old = expected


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
    per_cell = np.finfo(np.float64).eps * (largest + 7.0 * 5e6 * (HIGH_K - LOW_K))
    tolerance_j = per_cell * change.size * problem.cell_volume_m3
    assert abs(heat_j) > 1e3 * tolerance_j
    assert abs(math.fsum(change) * problem.cell_volume_m3 - heat_j) <= tolerance_j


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
