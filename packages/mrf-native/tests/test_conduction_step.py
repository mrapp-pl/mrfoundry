"""Tests of the conduction step (mrfoundry.native.ConductionStep) on its own.

The comparison with the NumPy step is in the tests of mrf-solid. All materials are fictitious.
Unless a test says otherwise the heat capacity is 1e5 J/(m3*K), the conductivity 10 W/(m*K) and
the cells are cubes of 0.01 m, so a face conducts k * dx = 0.1 W/K and a cell holds 0.1 J/K.
"""

import math
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.native import ConductionStep

type Floats = NDArray[np.float64]

CAPACITY = 1e5
SPACING = (0.01, 0.01, 0.01)


def floats(*values: float) -> Floats:
    return np.array(values, dtype=np.float64)


def material(number: int, conductivity: float = 10.0) -> tuple[Any, ...]:
    """H = C * (T - 1000 K) from 0 to 2000 K, so that H is zero at 1000 K."""
    span = 2000.0 * CAPACITY
    return (
        number,
        floats(0.0, 2000.0),
        floats(-span / 2.0, span / 2.0),
        floats(span),
        floats(0.0),
        1.0,
        floats(0.0, 2000.0),
        floats(conductivity, conductivity),
    )


def contact(size: int, resistance: float = 0.0) -> Floats:
    matrix = np.full((size, size), resistance)
    np.fill_diagonal(matrix, 0.0)
    matrix[0, :] = matrix[:, 0] = math.inf
    return matrix


def step_of(ids: Any, **changes: Any) -> ConductionStep:
    arguments: dict[str, Any] = {
        "material_ids": np.asarray(ids, dtype=np.uint8),
        "spacing_m": SPACING,
        "materials": [material(1), material(2, 40.0)],
        "contact_resistance_m2_k_per_w": contact(3),
        "outer_faces": [],
    }
    return ConductionStep(**{**arguments, **changes})


def state(temperature_k: Any) -> tuple[Floats, Floats]:
    temperature = np.array(temperature_k, dtype=np.float64)
    return CAPACITY * (temperature - 1000.0), temperature


def output(shape: tuple[int, ...]) -> tuple[Floats, Floats]:
    return np.full(shape, -7.0), np.full(shape, -7.0)


def advance(step: ConductionStep, fields: Any, time_step_s: float, threads: int = 1) -> float:
    """Take a step with the four fields in one sequence."""
    old_enthalpy, old_temperature, new_enthalpy, new_temperature = fields
    return step.advance(
        old_enthalpy, old_temperature, new_enthalpy, new_temperature, time_step_s, threads=threads
    )


# --- the step -----------------------------------------------------------------------------


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_one_step_by_hand(axis: int) -> None:
    # 100 K over 0.1 W/K is 10 W; 0.01 s of it is 0.1 J, which is 1 K. The held side has half a
    # cell, so 0.2 W/K: 50 K give 10 W as well.
    shape = [1, 1, 1]
    shape[axis] = 3
    old = state(np.array([400.0, 500.0, 500.0]).reshape(shape))
    new = output(tuple(shape))
    step = step_of(np.ones(shape), outer_faces=[(np.array([2]), axis, 550.0, 0.0)])
    heat_j = step.advance(*old, *new, 0.01)
    assert new[1].ravel() == pytest.approx([401.0, 499.0, 501.0], rel=1e-14)
    assert new[0].ravel() == pytest.approx(CAPACITY * (new[1].ravel() - 1000.0), rel=1e-13)
    assert heat_j == pytest.approx(0.1, rel=1e-14)


def test_the_two_sides_of_a_face_between_blocks_get_the_same_heat() -> None:
    """With two threads each of the two planes is a block, so each face is computed twice.

    Only every other cell along y and z is in the domain, so a pair of cells exchanges heat
    through its x face and with nothing else. H starts at zero, so H_new is dt / V times the heat
    rate, and the two cells must get opposite numbers.
    """
    ids = np.zeros((2, 64, 64), dtype=np.uint8)
    ids[0, ::2, ::2] = 1
    ids[1, ::2, ::2] = 2
    rng = np.random.default_rng(1)
    varying = list(material(2))
    varying[6] = floats(0.0, 700.0, 1100.0, 2000.0)
    varying[7] = floats(3.0, 17.0, 29.0, 11.0)
    step = step_of(
        ids,
        materials=[material(1, 7.0), tuple(varying)],
        contact_resistance_m2_k_per_w=contact(3, 1.7e-3),
        spacing_m=(0.007, 0.011, 0.013),
    )
    temperature = rng.uniform(300.0, 1700.0, ids.shape)
    results = []
    for threads in (1, 2):
        new = output(ids.shape)
        step.advance(np.zeros(ids.shape), temperature, *new, 1e-3, threads=threads)
        lower, upper = new[0][:, ::2, ::2]
        assert np.all(lower != 0.0)
        np.testing.assert_array_equal(lower, -upper)
        results.append(new)
    np.testing.assert_array_equal(results[0], results[1])


@pytest.mark.parametrize("garbage", [math.nan, math.inf, -math.inf, 1e300])
def test_values_outside_the_domain_do_not_count(garbage: float) -> None:
    ids = np.random.default_rng(2).integers(0, 3, (6, 7, 8))
    step = step_of(ids)
    temperature = np.random.default_rng(3).uniform(300.0, 1700.0, ids.shape)
    results = []
    for value in (1000.0, garbage):
        old = state(temperature)
        for field in old:
            field[ids == 0] = value
        new = output(ids.shape)
        results.append((step.advance(*old, *new, 0.01), *new))
    for ours, theirs in zip(*results, strict=True):
        np.testing.assert_array_equal(ours, theirs)


def test_the_number_of_threads_does_not_change_a_bit() -> None:
    rng = np.random.default_rng(4)
    ids = rng.integers(0, 3, (37, 30, 31))
    cells = [np.flatnonzero(rng.random(ids.size) * (ids.ravel() > 0) > p) for p in (0.3, 0.9)]
    step = step_of(ids, outer_faces=[(cells[0], 0, 317.3, 0.0), (cells[1], 2, 1650.1, 3e-3)])
    old = state(rng.uniform(300.0, 1700.0, ids.shape))
    results = []
    for threads in (1, 1, 2, 3, 4, 7, 64, 1024):
        new = output(ids.shape)
        results.append((step.advance(*old, *new, 0.01, threads=threads), *new))
    for result in results[1:]:
        assert result[0] == results[0][0]
        np.testing.assert_array_equal(result[1:], results[0][1:])


def test_the_outer_heat_is_summed_without_losing_small_values() -> None:
    # 1000 K over half a cell (0.2 W/K) give 200 W into the first cell and out of the last one.
    # Between them 300 faces of 1e-4 m2 let in 1e-24 W each, far below the rounding of 200 W.
    ids = np.ones((302, 1, 1))
    step = step_of(
        ids,
        outer_faces=[
            (np.array([0]), 0, 2000.0, 0.0),
            (np.arange(1, 301), 1, 1001.0, 1e20),
            (np.array([301]), 0, 0.0, 0.0),
        ],
    )
    heat_j = step.advance(*state(np.full(ids.shape, 1000.0)), *output(ids.shape), 1e-3)
    # Without abs=0.0, approx accepts everything below 1e-12, also a heat of zero.
    assert heat_j == pytest.approx(300 * 1e-24 * 1e-3, rel=1e-12, abs=0.0)


# --- arguments ----------------------------------------------------------------------------


def replaced(position: int, value: Any) -> tuple[Any, ...]:
    entry = list(material(1))
    entry[position] = value
    return tuple(entry)


def outer(cells: Any = (0,), axis: Any = 0, at: Any = 300.0, resistance: Any = 0.0) -> list[Any]:
    return [(np.array(cells, dtype=np.int64), axis, at, resistance)]


ASYMMETRIC = contact(3)
ASYMMETRIC[1, 2] = 1.0
OPEN = contact(3)
OPEN[0, 1] = OPEN[1, 0] = 0.0


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"material_ids": np.ones((2, 2), np.uint8)}, "three dimensions"),
        ({"material_ids": np.ones((2, 0, 2), np.uint8)}, "at least one cell"),
        ({"material_ids": np.ones((4, 4, 4), np.uint8)[::2]}, "C-contiguous"),
        ({"material_ids": np.full((2, 2, 2), 3, np.uint8)}, r"the ID 3 at cell \(0, 0, 0\)"),
        ({"materials": [material(2)]}, "the ID 1 at"),
        ({"materials": [material(1), material(1)]}, "given twice"),
        ({"materials": [material(0)]}, "outside 1 to 255"),
        ({"materials": [material(256)]}, "outside 1 to 255"),
        ({"materials": [replaced(1, floats(0.0))]}, "two or more nodes"),
        ({"materials": [replaced(1, floats(2.0, 1.0))]}, "must not decrease"),
        ({"materials": [replaced(2, floats(0.0, math.nan))]}, "must be finite"),
        ({"materials": [replaced(3, floats(0.0))]}, "must rise"),
        ({"materials": [replaced(4, floats(math.inf))]}, "must rise"),
        ({"materials": [replaced(4, floats(0.0, 0.0))]}, "one segment between"),
        ({"materials": [replaced(5, -1.0)]}, "rounding"),
        ({"materials": [replaced(6, floats(1.0, 1.0))]}, "must increase"),
        ({"materials": [replaced(7, floats(1.0))]}, "one or more points"),
        ({"materials": [replaced(7, floats(1.0, 0.0))]}, "positive and finite"),
        ({"materials": [replaced(1, np.zeros((2, 2)))]}, "one dimension"),
        ({"spacing_m": (0.01, 0.0, 0.01)}, "spacing_m"),
        ({"spacing_m": (0.01, math.nan, 0.01)}, "spacing_m"),
        ({"spacing_m": (1e-200, 1e-200, 1e-200)}, "spacing_m"),
        ({"contact_resistance_m2_k_per_w": np.zeros((3, 2))}, "square"),
        ({"contact_resistance_m2_k_per_w": contact(1)}, "no contact resistance"),
        ({"contact_resistance_m2_k_per_w": ASYMMETRIC}, "symmetric"),
        ({"contact_resistance_m2_k_per_w": contact(3, -1.0)}, "negative"),
        ({"contact_resistance_m2_k_per_w": contact(3, math.nan)}, "NaN"),
        ({"contact_resistance_m2_k_per_w": OPEN}, "infinite"),
        ({"outer_faces": outer(cells=[8])}, "not in the domain"),
        ({"outer_faces": outer(cells=[-1])}, "not in the domain"),
        ({"outer_faces": outer(cells=[3, 1, 3])}, "the cell 3 twice"),
        ({"outer_faces": outer(axis=3)}, "axis"),
        ({"outer_faces": outer(at=math.inf)}, "temperature"),
        ({"outer_faces": outer(resistance=-1.0)}, "resistance"),
        ({"outer_faces": outer(resistance=math.nan)}, "resistance"),
    ],
)
def test_a_problem_that_cannot_be_computed_is_a_value_error(
    changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        step_of(np.ones((2, 2, 2)), **changes)


def test_an_outer_face_of_a_cell_outside_the_domain_is_a_value_error() -> None:
    with pytest.raises(ValueError, match="not in the domain"):
        step_of([[[0, 1]]], outer_faces=outer())


@pytest.mark.parametrize(
    "changes",
    [
        {"material_ids": np.ones((2, 2, 2), np.int64)},
        {"material_ids": [[[1]]]},
        {"spacing_m": (0.01, 0.01)},
        {"spacing_m": (0.01, 0.01, "x")},
        {"materials": [(1, 2)]},
        {"materials": [None]},
        {"materials": [replaced(0, 1.5)]},
        {"materials": [replaced(1, [0.0, 1.0])]},
        {"materials": [replaced(1, np.array([0, 1]))]},
        {"materials": [replaced(5, None)]},
        {"contact_resistance_m2_k_per_w": np.zeros((3, 3), np.float32)},
        {"outer_faces": [(np.array([0], np.int32), 0, 300.0, 0.0)]},
        {"outer_faces": [(0, 0, 300.0)]},
        {"outer_faces": outer(axis="x")},
    ],
)
def test_a_problem_of_other_types_is_a_type_error(changes: dict[str, Any]) -> None:
    with pytest.raises(TypeError):
        step_of(np.ones((2, 2, 2)), **changes)


SHAPE = (24, 20, 21)


def _with(value: float, field: int) -> Callable[[list[Any]], None]:
    def change(fields: list[Any]) -> None:
        fields[field][13, 7, 5] = value

    return change


def _replace(field: int, make: Callable[[Any], Any]) -> Callable[[list[Any]], None]:
    def change(fields: list[Any]) -> None:
        fields[field] = make(fields[field])

    return change


def _share(ours: int, theirs: int, shift: int = 0) -> Callable[[list[Any]], None]:
    """Both fields in one buffer, one of them ``shift`` cells later."""

    def change(fields: list[Any]) -> None:
        size = fields[ours].size
        buffer = np.empty(size + shift)
        first, second = buffer[:size].reshape(SHAPE), buffer[shift:].reshape(SHAPE)
        first[...] = fields[ours]
        second[...] = fields[theirs]
        fields[ours], fields[theirs] = first, second

    return change


def _read_only(array: Floats) -> Floats:
    array.setflags(write=False)
    return array


def _misaligned(array: Floats) -> Floats:
    raw = np.zeros(array.nbytes + 1, np.uint8)
    view: Floats = raw[1:].view(np.float64).reshape(array.shape)
    view[...] = array
    return view


@pytest.mark.parametrize("threads", [1, 4])
@pytest.mark.parametrize(
    ("change", "error", "message"),
    [
        (_with(math.nan, 0), ValueError, r"old enthalpy_j_per_m3 is .*nan.* at cell \(13, 7, 5\)"),
        (_with(math.inf, 0), ValueError, "old enthalpy_j_per_m3 is inf"),
        (_with(math.nan, 1), ValueError, "old temperature_k is .*nan"),
        (_with(-math.inf, 1), ValueError, "old temperature_k is -inf"),
        *(
            (_replace(i, change), error, message)
            for i in range(4)
            for change, error, message in (
                (lambda a: a[:-1], ValueError, "shape of the grid"),
                (lambda a: a.reshape(-1), ValueError, "shape of the grid"),
                (np.asfortranarray, ValueError, "C-contiguous"),
                (_misaligned, ValueError, "aligned"),
                (lambda a: a.astype(np.float32), TypeError, "float64"),
                (lambda a: a.astype(">f8"), TypeError, "plain NumPy array"),
                (lambda a: a.tolist(), TypeError, "plain NumPy array"),
            )
        ),
        (_replace(2, _read_only), ValueError, "writable"),
        (_replace(3, _read_only), ValueError, "writable"),
        (_share(2, 0), ValueError, "share memory"),
        (_share(3, 1), ValueError, "share memory"),
        (_share(3, 0), ValueError, "share memory"),
        (_share(2, 1), ValueError, "share memory"),
        (_share(2, 3), ValueError, "share memory"),
        (_share(0, 2, math.prod(SHAPE) - 1), ValueError, "share memory"),
    ],
)
def test_a_bad_field_is_an_error_and_nothing_is_written(
    change: Callable[[list[Any]], None], error: type[Exception], message: str, threads: int
) -> None:
    fields: list[Any] = [*state(np.full(SHAPE, 900.0)), *output(SHAPE)]
    change(fields)
    before = [np.array(field) for field in fields]
    with pytest.raises(error, match=message):
        advance(step_of(np.ones(SHAPE)), fields, 0.01, threads)
    for field, copy in zip(fields, before, strict=True):
        np.testing.assert_array_equal(field, copy)


@pytest.mark.parametrize("time_step_s", [0.0, -0.01, math.nan, math.inf])
def test_a_bad_time_step_is_an_error_and_nothing_is_written(time_step_s: float) -> None:
    new = output(SHAPE)
    with pytest.raises(ValueError, match="time_step_s"):
        step_of(np.ones(SHAPE)).advance(*state(np.full(SHAPE, 900.0)), *new, time_step_s)
    assert np.all(np.array(new) == -7.0)


@pytest.mark.parametrize("threads", [0, -1, 1025])
def test_a_thread_count_out_of_range_is_a_value_error(threads: int) -> None:
    with pytest.raises(ValueError, match="threads must be from 1 to 1024"):
        step_of([[[1]]]).advance(*state([[[900.0]]]), *output((1, 1, 1)), 0.01, threads=threads)


def test_fields_next_to_each_other_in_memory_are_accepted() -> None:
    fields = np.zeros((4, *SHAPE))
    fields[0], fields[1] = state(np.full(SHAPE, 900.0))
    advance(step_of(np.ones(SHAPE)), fields, 0.01)
    assert np.all(fields[3] == 900.0)


def test_the_first_cell_outside_its_curve_is_named_for_any_number_of_threads() -> None:
    enthalpy, temperature = state(np.full(SHAPE, 900.0))
    enthalpy[17:, 3, 2] = 1.0000001e8  # the curve ends at 1e8 and accepts 1 J/m3 more
    for threads in (1, 3, 8):
        with pytest.raises(ValueError, match=r"cell \(17, 3, 2\), which is outside the enthalpy"):
            step_of(np.ones(SHAPE)).advance(
                enthalpy, temperature, *output(SHAPE), 0.01, threads=threads
            )


def test_an_enthalpy_within_the_rounding_of_the_end_is_kept() -> None:
    enthalpy, temperature = state([[[2000.0, 0.0]]])
    enthalpy += [0.5, -0.5]
    new = output(enthalpy.shape)
    step_of([[[1, 1]]], contact_resistance_m2_k_per_w=contact(3)).advance(
        enthalpy, np.full_like(temperature, 900.0), *new, 0.01
    )
    np.testing.assert_array_equal(new[0], enthalpy)
    np.testing.assert_array_equal(new[1], [[[2000.0, 0.0]]])


def test_an_enthalpy_at_the_end_of_its_segment_gives_the_temperature_of_the_node() -> None:
    low, high = 300.3, 813.1
    assert low + (high - low) != high  # so the interpolation formula misses the node
    below = math.nextafter(1.0, 0.0)
    assert below - -1e8 == 1.0 - -1e8  # so this enthalpy lies at the end of its segment
    entry = replaced(1, floats(low, high))
    entry = (*entry[:2], floats(-1e8, 1.0), floats(1e8 + 1.0), *entry[4:])
    new = output((1, 1, 1))
    step_of([[[1]]], materials=[entry]).advance(
        floats(below).reshape(1, 1, 1), np.full((1, 1, 1), 800.0), *new, 0.01
    )
    assert new[1].item() == high


def test_the_step_keeps_its_own_copy_of_the_problem() -> None:
    ids = np.ones((3, 3, 3), dtype=np.uint8)
    step = step_of(ids)
    old = state(np.random.default_rng(6).uniform(300.0, 1700.0, ids.shape))
    first, second = output(ids.shape), output(ids.shape)
    step.advance(*old, *first, 0.01)
    ids[...] = 99
    step.advance(*old, *second, 0.01)
    np.testing.assert_array_equal(first, second)


def test_lists_that_change_while_they_are_read_do_no_harm() -> None:
    """The step uses the entries that were in the lists at the start."""
    # In a process of its own, because the fault this guards against is a crash.
    script = """
from mrfoundry.native import ConductionStep
import numpy as np

class Clearing:
    def __init__(self, value, *lists):
        self.value, self.lists = value, lists
    def __float__(self):
        for entries in self.lists:
            entries.clear()
        return self.value

def heat(clear_materials, clear_faces):
    materials, faces = [], []
    line = np.array([0.0, 2000.0])
    rounding = Clearing(1.0, materials, faces) if clear_materials else 1.0
    at = Clearing(500.0, faces) if clear_faces else 500.0
    for number in range(1, 101):
        materials.append((number, line.copy(), line * 1e5, np.array([2e8]), np.array([0.0]),
                          rounding, line.copy(), np.array([10.0, 10.0])))
        faces.append((np.array([number - 1]), 1, at, 0.0))
    contact = np.zeros((101, 101))
    contact[0, :] = contact[:, 0] = np.inf
    ids = np.arange(1, 101, dtype=np.uint8).reshape(100, 1, 1)
    step = ConductionStep(ids, (0.01, 0.01, 0.01), materials, contact, faces)
    old = np.full(ids.shape, 900.0)
    return step.advance(old * 1e5, old, np.empty(ids.shape), np.empty(ids.shape), 0.01)

assert heat(False, False) == heat(True, False) == heat(False, True) != 0.0
print("ok")
"""
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=120, check=False
    )
    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr


def test_an_object_without_a_problem_is_an_error_and_not_a_crash() -> None:
    script = """
from mrfoundry.native import ConductionStep
import numpy as np
step = ConductionStep.__new__(ConductionStep)
a = np.zeros((1, 1, 1))
try:
    step.advance(a, a, a, a, 1.0)
except TypeError:
    print("ok")
"""
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", script],
        capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr


# --- threads and the GIL ------------------------------------------------------------------


def test_python_runs_during_a_step() -> None:
    """With the GIL held, this thread would get no turn between the start and the end."""
    shape = (150, 150, 150)
    step = step_of(np.ones(shape))
    old, new = state(np.full(shape, 900.0)), output(shape)
    started, done = threading.Event(), threading.Event()

    def run() -> None:
        started.set()
        step.advance(*old, *new, 0.01)
        done.set()

    thread = threading.Thread(target=run)
    thread.start()
    started.wait()
    turns = 0
    while not done.is_set():
        time.sleep(0.001)
        turns += 1
    thread.join()
    assert turns > 10


def test_several_python_threads_can_share_one_step() -> None:
    step = step_of(np.ones(SHAPE))
    old = state(np.random.default_rng(7).uniform(300.0, 1700.0, SHAPE))
    outputs = [output(SHAPE) for _ in range(6)]
    threads = [
        threading.Thread(target=advance, args=(step, (*old, *new), 0.01, 2)) for new in outputs
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for new in outputs[1:]:
        np.testing.assert_array_equal(new, outputs[0])


@pytest.mark.skipif(sys.platform != "linux", reason="limits the address space with RLIMIT_AS")
def test_the_step_finishes_when_the_system_refuses_more_threads() -> None:
    script = """
import resource
import numpy as np
from mrfoundry.native import ConductionStep

line = np.array([0.0, 2000.0])
step = ConductionStep(
    np.ones((256, 128, 128), np.uint8), (0.01, 0.01, 0.01),
    [(1, line, line * 1e5, np.array([2e8]), np.array([0.0]), 1.0, line, np.array([10.0, 10.0]))],
    np.array([[np.inf, np.inf], [np.inf, 0.0]]), [],
)
temperature = np.random.default_rng(1).uniform(300.0, 1700.0, (256, 128, 128))
old = (temperature * 1e5, temperature)
expected, new = np.zeros((2, *temperature.shape)), np.zeros((2, *temperature.shape))
step.advance(*old, *expected, 0.01)
# Every thread reserves address space for its stack, so this limit stops most of the 256.
with open("/proc/self/statm") as statm:
    used = int(statm.read().split()[0]) * resource.getpagesize()
before = resource.getrlimit(resource.RLIMIT_AS)
resource.setrlimit(resource.RLIMIT_AS, (used + 400 * 2**20, before[1]))
step.advance(*old, *new, 0.01, threads=256)
resource.setrlimit(resource.RLIMIT_AS, before)
np.testing.assert_array_equal(new, expected)
print("ok")
"""
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.stdout == "ok\n", result.stderr
