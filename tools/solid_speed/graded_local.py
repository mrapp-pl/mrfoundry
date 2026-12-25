"""Local time steps on the graded grid: prototypes (a) and (b) of the solver speed study as one.

The cells and faces are those of ``graded_grid.py``, the steps those of ``local_steps.py`` with the
rule "live, graded". Two words are kept apart: the SIZE of a cell (its edge is ``2**size`` base
cells) and its LEVEL (its step is ``2**level`` ticks). ``graded_local.cpp`` holds the kernel.

The scheme
----------

* Every cell gets the highest level that its own limit ``V C / S`` allows, with its own volume and
  with the sum ``S`` over ALL its faces, the small ones of smaller neighbors included. All metal has
  the level of the metal cell with the smallest limit; one step of the solver is one step of the
  metal. The levels of two neighbors differ by one at most, whatever their sizes.
* A face is as large as the smaller of its cells (size) and belongs to the faster one (level).
  Usually the smaller cell is the faster one too, but nothing needs that.
* A slower cell shows its neighbors the temperature of its enthalpy up to now.

What carries over
-----------------

**Balance.** The heat of a face in one of its steps is one number, added on one side and subtracted
on the other. Neither sizes nor levels enter.

**Maximum principle.** The proof in ``local_steps.py`` looks at one cell and the list of its faces.
It uses that a step ``j`` of a face takes at most the share ``s_j = dt_j K_max / (V C)`` of the room
``G`` that the cell had at some time in its step, and that the ``s_j`` of one step add up to at most
``dt S / (V C) <= 1``. A cell with many small neighbors only has a longer list: up to 4 faces on a
side for one size of difference, 16 for two. Their conductances are in ``S``, so the sum is the
same bound, in any order of the steps and for any levels of the small neighbors. The proof holds
word by word. :func:`random_study` looks for a counterexample.

**Bits.** Each cell adds up its faces in a fixed order, and each thread writes only cells of its
own chunk. With all levels 0 the operations are those of ``graded_step.cpp``.

Errors
------

The two errors have different causes: the sizes change the solution of the equations in space, the
levels the error in time. A face where both change is a face with the first-order flux of the sizes
and with the lag of the levels. :func:`fields` measures what is left after both single errors are
taken away.

Usage::

    uv run python tools/solid_speed/graded_local.py checks
    uv run python tools/solid_speed/graded_local.py random [--problems 300]
    uv run python tools/solid_speed/graded_local.py levels [--voxel-mm 4] [--case half]
    uv run python tools/solid_speed/graded_local.py accuracy [--voxel-mm 4] [--case half plain]
    uv run python tools/solid_speed/graded_local.py fields [--voxel-mm 4] [--case half]
    uv run python tools/solid_speed/graded_local.py reach [--voxel-mm 4] [--case half]
    uv run python tools/solid_speed/graded_local.py speed [--voxel-mm 2] [--case plain]

All materials are fictitious (``cases.py``).
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cases import (  # type: ignore[import-not-found]
    CASTING,
    FILL,
    SAND,
    Case,
    make_domain,
    make_materials,
    make_outer,
    make_thermocouples,
    variants,
)
from graded_grid import (  # type: ignore[import-not-found]
    GradedGrid,
    GradedUpdateStep,
    Grading,
)
from graded_study import _grading, run_graded  # type: ignore[import-not-found]
from local_steps import (  # type: ignore[import-not-found]
    LevelRule,
    LocalStep,
    caller_limit,
    make_levels,
    problem_of,
    random_problem,
    reference,
    run_local,
    scratch,
)
from outcome import Outcome, compare, run_case  # type: ignore[import-not-found]

from mrfoundry.solid import ConductionProblem, NativeUpdateStep, ThermalState
from mrfoundry.solid.run_setup import set_up_run

type FloatArray = NDArray[np.float64]
type IntArray = NDArray[Any]

SAFETY = 0.5
MAX_LEVEL = 15
SOURCE = Path(__file__).with_name("graded_local.cpp")
WRITE_LOWER, WRITE_UPPER, LOWER_LARGE, UPPER_LARGE, LOWER_SLOW, UPPER_SLOW = 1, 2, 4, 8, 16, 32

RUN = np.dtype(
    [
        ("lower", "i4"),
        ("upper", "i4"),
        ("count", "i4"),
        ("kind", "u2"),
        ("phase", "u1"),
        ("flags", "u1"),
        ("acc", "i4"),
        ("flow", "i4"),
    ]
)
PIECE = np.dtype(
    [
        ("begin", "i8"),
        ("count", "i4"),
        ("size", "i2"),
        ("material", "i2"),
        ("level", "i4"),
        ("acc", "i4"),
    ]
)


def _library() -> ctypes.CDLL:
    """Compile ``graded_local.cpp`` into the scratch directory, once for each version of it."""
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:16]
    target = scratch() / f"graded_local_{digest}.so"
    if not target.exists():
        flags = ["-O3", "-std=c++20", "-ffp-contract=off", "-Wall", "-Wextra", "-pthread"]
        made = target.with_suffix(f".{os.getpid()}")
        subprocess.run(
            ["g++", *flags, "-shared", "-fPIC", str(SOURCE), "-o", str(made)], check=True
        )
        made.replace(target)
    library = ctypes.CDLL(str(target))
    pointer, real, long = ctypes.c_void_p, ctypes.c_double, ctypes.c_int64
    library.local_start.argtypes = [pointer]
    library.local_start.restype = None
    library.local_live.argtypes = [pointer, real, pointer, pointer]
    library.local_live.restype = None
    library.local_advance.argtypes = [pointer, real, long, long, ctypes.POINTER(real)]
    library.local_advance.restype = real
    return library


# --- faces and levels -------------------------------------------------------------------------


def expand(grid: GradedGrid) -> tuple[IntArray, IntArray, IntArray, IntArray]:
    """Run number, offset in the run, lower and upper cell of all faces, in the order of the runs.

    A face between two chunks is there twice, once for each.
    """
    runs = grid.runs
    run = np.repeat(np.arange(runs.size), runs["count"])
    first = np.cumsum(runs["count"]) - runs["count"]
    offset = np.arange(run.size) - first[run]
    shift = runs["flags"][run] >> 4
    large = (runs["phase"][run] + offset) >> shift
    lower = runs["lower"][run] + np.where(runs["flags"][run] & LOWER_LARGE, large, offset)
    upper = runs["upper"][run] + np.where(runs["flags"][run] & UPPER_LARGE, large, offset)
    return run, offset, lower, upper


def is_metal(grid: GradedGrid) -> NDArray[np.bool_]:
    """The cells of the alloy: the material with a solid fraction."""
    tables = grid.problem.enthalpy_tables
    metal = [n for n, table in tables.items() if table.node_solid_fraction is not None]
    return np.isin(grid.material, metal)


def cell_levels(grid: GradedGrid, sand_reach: float = 1.0) -> tuple[IntArray, int, float]:
    """The level of every cell, that of the metal, and the length of a tick at the limit.

    With a safety factor of 0.5, sand may step up to ``sand_reach`` times half its own limit. The
    maximum principle holds up to 2.
    """
    limits = grid.step_limits_s()
    tick_s = float(limits.min())
    ratio = np.where(grid.material == SAND, sand_reach, 1.0) * limits / tick_s
    ratio = np.clip(ratio, 1.0, 2.0**MAX_LEVEL)
    levels = np.floor(np.log2(ratio)).astype(np.int64)
    levels -= (2.0**levels > ratio).astype(np.int64)
    metal = is_metal(grid)
    caller = int(levels[metal].min())
    levels[metal] = caller
    _, _, lower, upper = expand(grid)
    while True:
        least = levels.copy()
        np.minimum.at(least, lower, levels[upper] + 1)
        np.minimum.at(least, upper, levels[lower] + 1)
        if np.array_equal(least, levels):
            return levels, caller, tick_s
        levels = least


# --- the grid with its steps ------------------------------------------------------------------


class LocalGrid(GradedGrid):  # type: ignore[misc]
    """A :class:`GradedGrid` whose cells step by their levels.

    ``enthalpy_j_per_m3`` and ``temperature_k`` hold every cell as of now after each call of
    :meth:`advance`; the kernel keeps a state of its own. Writing to them needs a new
    :meth:`restart`, which the first call and a change of the step do by themselves.
    """

    def __init__(
        self,
        problem: ConductionProblem,
        sand_ids: Sequence[int],
        grading: Grading,
        make: Callable[[GradedGrid], tuple[IntArray, int]] = lambda grid: cell_levels(grid)[:2],
    ) -> None:
        super().__init__(problem, sand_ids, grading)
        self.step_level, self.caller_level = make(self)
        self._kernel = _library()
        self._tick_s = 0.0
        self._make_lists()

    def _index(self, chunk: IntArray, level: IntArray) -> IntArray:
        """Where each (chunk, level) begins in a list sorted by them, and the end."""
        entries = np.arange(self.chunks * self.step_levels + 1)
        found: IntArray = np.searchsorted(chunk * self.step_levels + level, entries)
        return found.astype(np.int64)

    def _make_lists(self) -> None:
        level = self.step_level.astype(np.int64)
        self.step_levels = int(level.max()) + 1
        run, offset, lower, upper = expand(self)
        slow = np.where(level[lower] > level[upper], 1, 0) + np.where(
            level[upper] > level[lower], 2, 0
        )
        of_face = np.minimum(level[lower], level[upper])

        # Which faster levels each cell has beside it, as bits, and the slots of acc and flow.
        beside = np.zeros(self.cells, dtype=np.int64)
        for side, which in ((lower, 1), (upper, 2)):
            np.bitwise_or.at(beside, side[slow == which], 1 << of_face[slow == which])
        chunk = self.chunk.astype(np.int64)
        near = np.flatnonzero(beside)
        near = near[np.lexsort((near, chunk[near]))]
        acc_of = np.full(self.cells, -1, dtype=np.int64)
        acc_of[near] = np.arange(near.size)
        flow_of = np.full((self.step_levels, self.cells), -1, dtype=np.int64)
        rows = []
        for one in range(1, self.step_levels):
            rows.append(np.stack([near[beside[near] >> one & 1 == 1]] * 2))
            rows[-1][0] = one
        waiting = np.concatenate([np.zeros((2, 0), dtype=np.int64), *rows], axis=1)
        waiting = waiting[:, np.lexsort((waiting[1], waiting[0], chunk[waiting[1]]))]
        flow_of[waiting[0], waiting[1]] = np.arange(waiting.shape[1])
        flow_index = self._index(chunk[waiting[1]], waiting[0])

        # The runs, cut where the level of one of the two cells changes.
        cut = np.ones(run.size, dtype=np.bool_)
        cut[1:] = run[1:] != run[:-1]
        for side in (lower, upper):
            cut[1:] |= level[side][1:] != level[side][:-1]
        starts = np.flatnonzero(cut)
        old = self.runs[run[starts]]
        shift = old["flags"] >> 4
        runs = np.zeros(starts.size, dtype=RUN)
        runs["lower"], runs["upper"] = lower[starts], upper[starts]
        runs["count"] = np.diff(np.append(starts, run.size))
        runs["kind"] = old["kind"]
        runs["phase"] = (old["phase"] + offset[starts]) & ((1 << shift.astype(np.int64)) - 1)
        mark = slow[starts]
        runs["flags"] = (old["flags"] & 15) | (shift << 6)
        runs["flags"] |= np.where(mark == 1, LOWER_SLOW, np.where(mark == 2, UPPER_SLOW, 0)).astype(
            np.uint8
        )
        slower = np.where(mark == 1, runs["lower"], runs["upper"])
        runs["acc"] = np.where(mark > 0, acc_of[slower], -1)
        runs["flow"] = np.where(mark > 0, flow_of[of_face[starts], slower], -1)
        chunk_of_run = np.repeat(np.arange(self.chunks), np.diff(self.chunk_run))[run[starts]]
        # Pieces of one run in falling order, as graded_grid.py sorts its runs.
        order = np.lexsort((-offset[starts], run[starts], of_face[starts], chunk_of_run))
        self.local_runs = runs[order]
        run_index = self._index(chunk_of_run[order], of_face[starts][order])

        change = np.zeros(self.cells, dtype=np.bool_)
        change[0] = True
        for values in (self.level, self.material, self.chunk, level, beside):
            change[1:] |= values[1:] != values[:-1]
        begins = np.flatnonzero(change)
        begins = begins[np.lexsort((begins, level[begins], chunk[begins]))]
        ends = np.append(np.flatnonzero(change), self.cells)
        pieces = np.zeros(begins.size, dtype=PIECE)
        pieces["begin"] = begins
        pieces["count"] = ends[np.searchsorted(ends, begins) + 1] - begins
        pieces["size"], pieces["level"] = self.level[begins], level[begins]
        pieces["material"] = np.searchsorted(self.materials, self.material[begins])
        pieces["acc"] = acc_of[begins]
        self.pieces = pieces
        piece_index = self._index(chunk[begins], level[begins])
        piece_flow = np.ascontiguousarray(flow_of[:, begins].T.astype(np.int32))

        slowed = np.flatnonzero(beside[begins])
        bits = beside[begins[slowed]]
        fastest = np.log2((bits & -bits).astype(np.float64)).astype(np.int64)
        order = np.lexsort((slowed, fastest, chunk[begins[slowed]]))
        near_list = slowed[order].astype(np.int32)
        near_index = self._index(chunk[begins[slowed]][order], fastest[order])

        order = np.lexsort((level[self.outer["cell"]], chunk[self.outer["cell"]]))
        outer = self.outer[order]
        outer_index = self._index(chunk[outer["cell"]], level[outer["cell"]])

        self._own_h, self._own_t = np.zeros(self.cells), np.zeros(self.cells)
        curves = self._kept[0]
        arrays = (
            *(run_index, piece_index, near_index, outer_index, flow_index),
            *(self.local_runs, pieces, near_list, piece_flow, outer, self.kinds, curves),
            *(self.half_width_m, self.volume_m3, self._own_h, self._own_t),
            *(self._path, self._rate, np.zeros(near.size), np.zeros(waiting.shape[1])),
            np.zeros(outer.size),
        )
        self._held = arrays
        head = [self.chunks, self.step_levels, 1 << self.caller_level, 0, 0, 0]
        self._state = np.array([*head, *(a.ctypes.data for a in arrays)], dtype=np.int64)
        self.interface_cells = near.size

    def list_bytes(self) -> int:
        """The lists and work arrays of the kernel beside the state of the cells."""
        return int(sum(a.nbytes for a in self._held))

    @property
    def updates(self) -> tuple[int, int]:
        """Cell updates so far, and temperatures found again for faster neighbors."""
        return int(self._state[4]), int(self._state[5])

    def restart(self) -> None:
        """Take the arrays of the cells as the state at which all cells begin a step."""
        self._own_h[:] = self.enthalpy_j_per_m3
        self._own_t[:] = self.temperature_k
        self._kernel.local_start(self._state.ctypes.data)

    def advance(self, time_step_s: float, steps: int = 1, threads: int = 1) -> float:
        """Take steps of the metal; see :meth:`GradedGrid.advance`."""
        tick_s = time_step_s / (1 << self.caller_level)
        if tick_s != self._tick_s:
            self._tick_s = tick_s
            self.restart()
        seconds = ctypes.c_double()
        at = self._state.ctypes.data
        heat_j = self._kernel.local_advance(at, tick_s, steps, threads, ctypes.byref(seconds))
        self.wall_s += seconds.value
        if np.isnan(heat_j):
            raise ValueError("an enthalpy left the table of its material")
        self._kernel.local_live(
            at, tick_s, self.enthalpy_j_per_m3.ctypes.data, self.temperature_k.ctypes.data
        )
        return float(heat_j)


class LocalGradedStep(GradedUpdateStep):  # type: ignore[misc]
    """:class:`GradedUpdateStep` on a :class:`LocalGrid`. It looks at every state on its way."""

    def __init__(self, problem: ConductionProblem, grid: LocalGrid | None = None, **rest: Any):
        super().__init__(problem, **rest)
        self.grid = grid or LocalGrid(problem, rest["sand_ids"], rest["grading"])
        self.name = f"graded grid with local steps, prototype {self.grid.grading.layers}"
        self.largest_open_j = 0.0
        metal = np.flatnonzero(is_metal(self.grid))
        table = problem.enthalpy_tables[int(self.grid.material[metal[0]])]
        assert table.fully_solid_enthalpy_j_per_m3 is not None
        self._metal, self._solid = metal, table.fully_solid_enthalpy_j_per_m3
        self._was_solid = np.zeros(metal.size, dtype=np.bool_)
        self.remelted = self._was_solid.copy()

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        heat_j: float = super().advance(old, new, time_step_s)
        grid = self.grid
        open_j = abs(grid.heat_j() - self.first_heat_j - self.outer_heat_j)
        self.largest_open_j = max(self.largest_open_j, open_j)
        solid = grid.enthalpy_j_per_m3[self._metal] <= self._solid
        self.remelted |= self._was_solid & ~solid
        self._was_solid = solid
        return heat_j


def run_combined(
    case: Case,
    grading: Grading,
    *,
    threads: int = 1,
    safety_factor: float = SAFETY,
    wrap: Callable[[Any], Any] = lambda step: step,
    levels: Callable[[GradedGrid], tuple[IntArray, int]] | None = None,
    **settings: Any,
) -> Outcome:
    """Freeze ``case`` on the graded grid with local steps."""
    problem = problem_of(case)
    make = levels or (lambda grid: cell_levels(grid)[:2])
    grid = LocalGrid(problem, [SAND], grading, make)
    step_s = safety_factor * float(grid.step_limits_s().min()) * 2**grid.caller_level
    made: list[LocalGradedStep] = []

    def factory(own: ConductionProblem) -> Any:
        made.append(
            LocalGradedStep(
                own,
                grid,
                domain=make_domain(case),
                sand_ids=[SAND],
                grading=grading,
                thermocouples=make_thermocouples(case),
                threads=threads,
            )
        )
        return wrap(made[0])

    # The solver refuses a step above the smallest limit of its own grid.
    with caller_limit(step_s / safety_factor):
        outcome: Outcome = run_case(case, factory, time_step_s=step_s, **settings)
    step = made[0]
    outcome.curve_time_s = np.array(step.time_s)
    outcome.curves_k = {name: np.array(values) for name, values in step.curves_k.items()}
    outcome.step_wall_s = grid.wall_s
    latent_j = grid.volume_m3[grid.level[is_metal(grid)]].sum() * 7000.0 * 250e3
    outcome.extra |= {
        "graded_heat_error": step.largest_open_j / latent_j,
        "range_k": step.range_k,
        "remelted": int(np.count_nonzero(step.remelted)),
        "graded_cells": grid.cells_per_level,
        "updates": grid.updates,
        "time_step_s": step_s,
    }
    return outcome


# --- checks -----------------------------------------------------------------------------------


def state_of(case: Case, problem: ConductionProblem) -> ThermalState:
    """The state at the pour."""
    setup = set_up_run(make_domain(case), make_materials(case), FILL, make_outer(case))
    return ThermalState(
        problem.per_cell(lambda n, _: setup.initial_enthalpy_j_per_m3[n]),
        problem.per_cell(lambda n, _: setup.initial_temperature_k[n]),
    )


def fill(grid: GradedGrid, state: ThermalState) -> None:
    """The state of the domain on the cells of the grid."""
    at = tuple((grid.corner >> grid.grading.refine).T)
    grid.enthalpy_j_per_m3[:] = state.enthalpy_j_per_m3[at]
    grid.temperature_k[:] = state.temperature_k[at]


def no_levels(grid: GradedGrid) -> tuple[IntArray, int]:
    """Every cell at level 0."""
    return np.zeros(grid.cells, dtype=np.int64), 0


def checks(steps: int = 600) -> None:
    """The same bits as the two single prototypes, and for any number of threads."""
    print("| case | grid | levels 0: bits of the graded step | 1, 2 and 3 threads: same bits |")
    print("|---|---|---|---|")
    chosen = [c for c in variants(0.004) if c.name in ("half", "copper chill", "all")]
    for case in chosen:
        problem = problem_of(case)
        state = state_of(case, problem)
        for text in ("", "8,4", "2,2", "1:8,4", "2:2,2"):
            grading = _grading(text)
            theirs, ours = (
                GradedGrid(problem, [SAND], grading),
                LocalGrid(problem, [SAND], grading, no_levels),
            )
            step_s = SAFETY * float(theirs.step_limits_s().min())
            heats = []
            for grid in (theirs, ours):
                fill(grid, state)
                heats.append(grid.advance(step_s, steps))
            zero = np.array_equal(theirs.enthalpy_j_per_m3, ours.enthalpy_j_per_m3)
            zero = zero and heats[0] == heats[1]
            found = []
            for threads in (1, 2, 3):
                grid = LocalGrid(problem, [SAND], grading)
                fill(grid, state)
                heat_j = grid.advance(step_s * 2**grid.caller_level, steps, threads)
                found.append((heat_j, grid.enthalpy_j_per_m3.copy()))
            same = all(h == found[0][0] and np.array_equal(e, found[0][1]) for h, e in found)
            print(f"| {case.name} | {text or 'uniform'} | {zero} | {same} |", flush=True)
        # Without coarse cells: the local steps of prototype (b), with its levels.
        rule = LevelRule(graded=True)
        levels, caller, tick_s = make_levels(problem, rule)
        grid = LocalGrid(problem, [SAND], Grading(()))
        mine = np.zeros(problem.shape, dtype=np.int64)
        mine[tuple(grid.corner.T)] = grid.step_level
        step = LocalStep(problem, levels, caller)
        fill(grid, state)
        old, new = state, ThermalState.empty(problem.shape)
        inside, metal_same = tuple(grid.corner.T), True
        metal, worst = is_metal(grid), 0.0
        for _ in range(steps):
            dt = SAFETY * tick_s * 2**caller
            step.advance(old, new, dt)
            grid.advance(dt)
            apart = new.enthalpy_j_per_m3[inside] - grid.enthalpy_j_per_m3
            metal_same &= bool(np.all(apart[metal] == 0.0))
            worst = max(worst, float(np.abs(apart).max() / np.abs(grid.enthalpy_j_per_m3).max()))
            old, new = new, old
        print(
            f"| {case.name} | no coarse cells, against local_steps.py | levels the same: "
            f"{np.array_equal(mine[inside], levels[inside])} | metal the same bits: {metal_same}, "
            f"all cells within {worst:.0e} |",
            flush=True,
        )


def _given(levels: IntArray, _: GradedGrid) -> tuple[IntArray, int]:
    return levels, 0


def _random_grid(
    rng: np.random.Generator,
) -> LocalGrid:
    """Random materials, tables, contacts and outer faces with cells of several sizes."""
    while True:
        problem, _ = random_problem(rng)
        ids = problem.material_ids
        # Larger patches, so that blocks of sand exist, and much sand.
        for axis in range(3):
            ids = np.repeat(ids, 2, axis=axis)
        ids = np.where(rng.random(ids.shape) < 0.15, SAND, ids).astype(np.uint8)
        if SAND not in problem.enthalpy_tables or not np.any(ids == CASTING):
            continue
        ids = np.where(np.isin(ids, [0, *problem.enthalpy_tables]), ids, SAND).astype(np.uint8)
        refine = int(rng.integers(3))
        if refine and np.any(ids == 0):
            ids[ids == 0] = SAND
        outer = []
        for faces in problem.outer_faces:
            top = np.arange(ids.size).reshape(ids.shape)[:, :, -1].reshape(-1)
            cells = top[ids.reshape(-1)[top] != 0].astype(np.intp)
            if cells.size:
                outer.append(replace(faces, cells=cells))
        problem = replace(problem, material_ids=ids, outer_faces=tuple(outer))
        layers = tuple(int(n) for n in rng.integers(1, 3, max(refine, int(rng.integers(1, 4)))))
        grid = GradedGrid(problem, [SAND], Grading(layers, refine))
        limits = grid.step_limits_s()
        most = np.floor(np.log2(np.minimum(limits / limits.min(), 2.0**6)) + 1e-12)
        # Any level up to the own limit has to work, whatever the neighbors have.
        lowered = np.maximum(most - rng.integers(0, 3, most.shape), 0)
        levels = np.where(rng.random(most.shape) < 0.7, most, lowered).astype(np.int64)
        return LocalGrid(problem, [SAND], grid.grading, partial(_given, levels))


def random_study(problems: int, seed: int = 0) -> None:
    """The maximum principle and the balance with steps at the own limits, on random grids."""
    print(
        "| step over own limit | problems | cells with 4 or more small neighbors | outside its "
        "table | beyond the neighbors' range | by up to, K | largest open balance |"
    )
    print("|---|" + "---:|" * 6)
    for factor in (0.5, 1.0, 1.2):
        rng = np.random.default_rng(seed)
        found = [_random_run(rng, factor) for _ in range(problems)]
        print(
            f"| {factor} | {problems} | {sum(f[3] for f in found)} | {sum(f[0] for f in found)} | "
            f"{sum(f[1] > 1e-6 for f in found)} | {max(f[1] for f in found):.2g} | "
            f"{max(f[2] for f in found):.1e} |",
            flush=True,
        )


def _random_run(rng: np.random.Generator, factor: float) -> tuple[bool, float, float, int]:
    grid = _random_grid(rng)
    low_k, high_k = grid.problem.temperature_range_k
    start = rng.uniform(low_k, high_k, grid.cells)
    extreme = np.flatnonzero(rng.random(grid.cells) < 0.6)
    start[extreme] = rng.choice([low_k, high_k], size=extreme.size)
    for number, table in grid.problem.enthalpy_tables.items():
        mine = grid.material == number
        grid.enthalpy_j_per_m3[mine] = table.enthalpy_j_per_m3(start[mine])
        grid.temperature_k[mine] = table.temperature_k(grid.enthalpy_j_per_m3[mine])
    _, _, lower, upper = expand(grid)
    small = np.zeros(grid.cells, dtype=np.int64)
    pairs = np.unique(np.stack([lower, upper], axis=1), axis=0)
    for one, other in ((0, 1), (1, 0)):
        smaller = grid.level[pairs[:, other]] < grid.level[pairs[:, one]]
        small += np.bincount(pairs[smaller, one], minlength=grid.cells)

    def around() -> tuple[FloatArray, FloatArray]:
        at = grid.temperature_k
        low, high = at.copy(), at.copy()
        for one, other in ((lower, upper), (upper, lower)):
            np.minimum.at(low, one, at[other])
            np.maximum.at(high, one, at[other])
        np.minimum.at(low, grid.outer["cell"], grid.outer["temperature"])
        np.maximum.at(high, grid.outer["cell"], grid.outer["temperature"])
        return low, high

    lengths = 1 << grid.step_level
    tick_s = factor * float(grid.step_limits_s().min())
    first_j, entered_j, beyond_k, open_share = grid.heat_j(), 0.0, 0.0, 0.0
    low, high = around()
    for tick in range(3 * int(lengths.max())):
        fresh = tick % lengths == 0
        now_low, now_high = around()
        low = np.where(fresh, now_low, np.minimum(low, now_low))
        high = np.where(fresh, now_high, np.maximum(high, now_high))
        try:
            entered_j += grid.advance(tick_s)
        except ValueError:
            return True, beyond_k, open_share, int(np.count_nonzero(small >= 4))
        at = grid.temperature_k
        beyond_k = max(beyond_k, float(np.max(at - high)), float(np.max(low - at)))
        scale_j = float(np.abs(grid.enthalpy_j_per_m3) @ grid.volume_m3[grid.level])
        open_share = max(open_share, abs(grid.heat_j() - first_j - entered_j) / scale_j)
    return False, beyond_k, open_share, int(np.count_nonzero(small >= 4))


# --- the study --------------------------------------------------------------------------------


def levels_part(cases: Sequence[Case], grids: Sequence[str]) -> None:
    """The levels of the cells by size, beside the metal and in all, and the counted work."""
    for case in cases:
        problem = problem_of(case)
        inside = problem.material_ids != 0
        uniform = np.count_nonzero(inside)
        print(f"\n{case.name}, {case.voxel_m * 1e3:g} mm, {uniform} cells\n")
        for text in ("", *grids):
            grid = LocalGrid(problem, [SAND], _grading(text))
            limits = grid.step_limits_s()
            metal = is_metal(grid)
            work = float(np.sum(2.0 ** (grid.caller_level - grid.step_level)))
            _, _, lower, upper = expand(grid)
            touch = np.zeros(grid.cells, dtype=np.bool_)
            for one, other in ((lower, upper), (upper, lower)):
                touch[one[metal[other]]] = True
            touch &= grid.material == SAND
            ratio = limits / limits[metal].min()
            print(
                f"grid {text or 'uniform'}: {grid.cells} cells, {np.count_nonzero(metal)} metal at "
                f"level {grid.caller_level}; updates per step of the metal {work:.0f}, "
                f"{work / uniform:.4f} of the uniform grid, {work / grid.cells:.4f} of its own"
            )
            for size in range(grid.levels):
                for name, mask in (
                    ("sand at the metal", touch),
                    ("other sand", (grid.material == SAND) & ~touch),
                ):
                    mask = mask & (grid.level == size)
                    if not mask.any():
                        continue
                    histogram = np.bincount(grid.step_level[mask]).tolist()
                    low, middle, high = np.quantile(ratio[mask], (0.0, 0.5, 1.0))
                    print(
                        f"    size {size}, {name}: own limit over that of the metal "
                        f"{low:.2f} / {middle:.2f} / {high:.2f} (least, median, most), "
                        f"cells at level 0, 1, ...: {histogram}"
                    )


def _kept(name: str, make: Callable[[], Outcome]) -> Outcome:
    """A run from the scratch directory if it is there."""
    path = scratch() / f"ab_{name.replace(' ', '_').replace(':', 'r').replace(',', '-')}.npz"
    if path.exists():
        found: Outcome = Outcome.load(path)
        return found
    made = make()
    made.save(path)
    return made


def row(name: str, ours: Outcome, theirs: Outcome) -> str:
    """The errors a user would see: percent and kelvin."""
    d = compare(ours, theirs)
    solid, curves = d["solid_time"], d["curves_max_k"]
    sand = " / ".join(f"{v:.2f}" for n, v in curves.items() if n.startswith("sand"))
    metal = max(v for n, v in curves.items() if not n.startswith("sand"))
    return (
        f"| {name} | {100 * d['last_solid_error']:+.3f} | {100 * solid['mean']:+.3f} | "
        f"{100 * solid['p99_abs']:.3f} | {100 * solid['max_abs']:.3f} | "
        f"{100 * d['gradient']['p99_abs']:.2f} | {100 * d['niyama']['p99_abs']:.2f} | "
        f"{metal:.2f} | {sand} | {len(ours.isolated)}/{len(theirs.isolated)} |"
    )


def accuracy(cases: Sequence[Case], grids: Sequence[str], small: float) -> None:
    """The combination against both single ideas and against small steps."""
    for case in cases:
        tag = f"{case.name} {case.voxel_m * 1e3:g}mm"
        present = reference(case, SAFETY)
        exact = reference(case, small) if small else None
        local = _kept(f"{tag} local", partial(run_local, case, LevelRule(graded=True)))
        end_s = present.end_time_s
        cells = present.extra["cells"]
        print(f"\n{tag}: present solver {cells} cells, {present.steps} steps, {end_s:.1f} s")
        own = float(local.extra["counts"][:, 0].sum())
        print(f"updates: present {cells * present.steps:.3e}, local steps alone {own:.3e}")
        print(
            "| run against run | last time % | mean % | p99 % | max % | G p99 % | Ny p99 % | "
            "metal K | sand first / 5 / 12 mm K | regions |\n|---|" + "---:|" * 9
        )
        print(row("local alone : present", local, present))
        if exact:
            print(row(f"present : present at {small:g}", present, exact))
            print(row(f"local alone : present at {small:g}", local, exact))
        for text in grids:
            grading = _grading(text)
            graded = _kept(f"{tag} graded {text}", partial(run_graded, case, grading))
            both = _kept(f"{tag} both {text}", partial(run_combined, case, grading))
            count = sum(graded.extra["graded_cells"])
            updates, again = both.extra["updates"]
            print(row(f"{text} graded alone : present", graded, present))
            print(row(f"{text} both : present", both, present))
            print(row(f"{text} both : graded alone", both, graded))
            if exact and not grading.refine:
                print(row(f"{text} both : present at {small:g}", both, exact))
            elif exact and case.voxel_m > 0.003:  # finer sand has a solution of its own
                name = f"{tag} graded {text} at {small:g}"
                fine = _kept(name, partial(run_graded, case, grading, safety_factor=small))
                print(row(f"{text} graded alone : itself at {small:g}", graded, fine))
                print(row(f"{text} both : graded alone at {small:g}", both, fine))
            single = cells * present.steps / (count * graded.steps)
            alone = cells * present.steps / own
            measured = cells * present.steps / updates
            print(
                f"    {text}: {count} cells {graded.extra['graded_cells']}, steps "
                f"{graded.steps} and {both.steps}; updates graded {count * graded.steps:.3e}, both "
                f"{updates:.3e} and {again:.2e} temperatures again; gains: grid {single:.2f}, "
                f"steps {alone:.2f}, product {single * alone:.1f}, measured {measured:.2f}; "
                f"balance {both.extra['graded_heat_error']:.0e}, range {both.extra['range_k']}, "
                f"remelted {both.extra['remelted']}",
                flush=True,
            )


class _Snapshots:
    """Keeps the temperature of the uniform grid after some calls."""

    def __init__(self, inner: Any, calls: Sequence[int]) -> None:
        self.inner, self.name, self._calls, self._call = inner, inner.name, set(calls), 0
        self.kept: list[FloatArray] = []

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        heat_j: float = self.inner.advance(old, new, time_step_s)
        self._call += 1
        if self._call in self._calls:
            self.kept.append(new.temperature_k.copy())
        return heat_j


def fields(cases: Sequence[Case], grids: Sequence[str]) -> None:
    """Do the errors add? Temperatures of all sand cells at three times, on the uniform grid.

    ``rest`` is (both - present) - (grid alone - present) - (steps alone - present). A cell of the
    domain gets the value of the cell of the grid it lies in, which cancels in the rest.
    """
    print("| case | grid | cells | time, s | steps alone: max, rms K | grid alone | both | rest |")
    print("|---|---|---|" + "---:|" * 5)
    for case in cases:
        problem = problem_of(case)
        dt = SAFETY * float(GradedGrid(problem, [SAND], Grading(())).step_limits_s().min())
        calls = [round(at_s / dt) for at_s in (20.0, 80.0, 160.0)]
        end = {"end_time_s": (calls[-1] + 1) * dt, "observe": False, "stop_when_solid": False}

        def go(run: Callable[..., Any], calls: Sequence[int] = calls) -> list[FloatArray]:
            made: list[_Snapshots] = []

            def wrap(step: Any) -> _Snapshots:
                made.append(_Snapshots(step, calls))
                return made[0]

            run(wrap)
            return made[0].kept

        def both(text: str, make: Any = None, case: Case = case, end: Any = end) -> Any:
            return go(
                lambda wrap: run_combined(case, _grading(text), wrap=wrap, levels=make, **end)
            )

        present, steps = both("", no_levels), both("")
        sand = problem.material_ids == SAND
        for text in grids:
            grid = LocalGrid(problem, [SAND], _grading(text))
            place = _both_change(grid)
            alone, combined = both(text, no_levels), both(text)
            for i, call in enumerate(calls):
                one, two = steps[i] - present[i], alone[i] - present[i]
                three = combined[i] - present[i]
                for name, mask in (("all sand", sand), ("size and level change", place)):
                    shown = [
                        f"{np.max(np.abs(d[mask])):.2f}, {np.sqrt(np.mean(d[mask] ** 2)):.3f}"
                        for d in (one, two, three, three - one - two)
                    ]
                    print(
                        f"| {case.name} | {text} | {name}: {np.count_nonzero(mask)} | "
                        f"{call * dt:.0f} | " + " | ".join(shown) + " |",
                        flush=True,
                    )


def reach(cases: Sequence[Case], grids: Sequence[str], sand_reach: float) -> None:
    """Sand with steps nearer to its own limit, against the graded grid without local steps."""
    for case in cases:
        tag = f"{case.name} {case.voxel_m * 1e3:g}mm"
        present = reference(case, SAFETY)
        work = present.extra["cells"] * present.steps
        for text in grids:
            grading = _grading(text)
            alone = partial(run_graded, case, grading)
            graded = _kept(f"{tag} graded {text}", alone) if text else present
            for value in (1.0, sand_reach):
                levels = partial(_reaching, value)
                ours = run_combined(case, grading, levels=levels)
                print(row(f"{tag} {text or 'uniform'}, reach {value:g}", ours, graded))
                print(
                    f"    gain {work / ours.extra['updates'][0]:.2f}, range "
                    f"{ours.extra['range_k']}, balance {ours.extra['graded_heat_error']:.0e}",
                    flush=True,
                )


def _reaching(sand_reach: float, grid: GradedGrid) -> tuple[IntArray, int]:
    levels, caller, _ = cell_levels(grid, sand_reach)
    return levels, caller


def _both_change(grid: LocalGrid) -> NDArray[np.bool_]:
    """The cells of the domain at a face where both the size and the level change."""
    _, _, lower, upper = expand(grid)
    faces = (grid.level[lower] != grid.level[upper]) & (
        grid.step_level[lower] != grid.step_level[upper]
    )
    marked = np.zeros(grid.cells, dtype=np.bool_)
    marked[lower[faces]] = marked[upper[faces]] = True
    marked &= grid.material == SAND
    found = marked[grid.cell_of]
    n = 1 << grid.grading.refine
    return np.asarray(found[::n, ::n, ::n])


def _present_timer(
    problem: ConductionProblem, state: ThermalState, step_s: float, simulated_s: float
) -> Callable[[], tuple[float, float]]:
    """Processor time per simulated second and cell updates of the present step, from the pour."""
    native = NativeUpdateStep(problem, threads=1)
    cells = int(np.count_nonzero(problem.material_ids))
    pair = [
        ThermalState(state.enthalpy_j_per_m3.copy(), state.temperature_k.copy()) for _ in range(2)
    ]
    steps = max(round(simulated_s / step_s), 1)

    def go() -> tuple[float, float]:
        start = time.process_time()
        for _ in range(steps):
            native.advance(pair[0], pair[1], step_s)
            pair.reverse()
        return (time.process_time() - start) / (steps * step_s), steps * cells / (steps * step_s)

    return go


def _grid_timer(
    grid: GradedGrid, state: ThermalState, simulated_s: float
) -> Callable[[], tuple[float, float]]:
    """The same for a graded grid, with or without local steps."""
    local = grid if isinstance(grid, LocalGrid) else None
    step_s = SAFETY * float(grid.step_limits_s().min()) * 2 ** (local.caller_level if local else 0)
    fill(grid, state)
    steps = max(round(simulated_s / step_s), 1)

    def go() -> tuple[float, float]:
        before = local.updates[0] if local else 0
        start = time.process_time()
        grid.advance(step_s, steps)
        spent_s = time.process_time() - start
        own = local.updates[0] - before if local else steps * grid.cells
        return spent_s / (steps * step_s), own / (steps * step_s)

    return go


def speed(cases: Sequence[Case], grids: Sequence[str], rounds: int, simulated_s: float) -> None:
    """Processor time per simulated second on one thread, all kernels in turn.

    The native step is that of the installed build: check that it takes about 15 ns per cell. The
    build before PR #2662 takes twice that.
    """
    print("| case | kernel | cells | ms per s | ns per cell update | over native (range) |")
    print("|---|---|" + "---:|" * 4)
    for case in cases:
        problem = problem_of(case)
        state = state_of(case, problem)
        grid = GradedGrid(problem, [SAND], Grading(()))
        step_s = SAFETY * float(grid.step_limits_s().min())
        runs = {"native": (grid.cells, _present_timer(problem, state, step_s, simulated_s))}
        for text in ("", *grids):
            for label, kind in (("one step", GradedGrid), ("local steps", LocalGrid)):
                grid = kind(problem, [SAND], _grading(text))
                name = f"{text or 'uniform'}, {label}"
                runs[name] = (grid.cells, _grid_timer(grid, state, simulated_s))
        spent: dict[str, list[tuple[float, float]]] = {name: [] for name in runs}
        for _ in range(rounds):
            for name, (_, go) in runs.items():
                spent[name].append(go())
        for name, values in spent.items():
            second_s, updates = (float(np.min([v[i] for v in values])) for i in (0, 1))
            pairs = zip(values, spent["native"], strict=True)
            over = [ours[0] / native[0] for ours, native in pairs]
            print(
                f"| {case.name} {case.voxel_m * 1e3:g} mm | {name} | {runs[name][0]} | "
                f"{1e3 * second_s:.2f} | {1e9 * second_s / updates:.1f} | "
                f"{np.median(over):.3f} ({min(over):.3f} to {max(over):.3f}) |",
                flush=True,
            )


def main() -> int:
    """Run one part of the study."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument(
        "part", choices=("checks", "random", "levels", "accuracy", "fields", "reach", "speed")
    )
    parser.add_argument("--voxel-mm", type=float, default=4.0)
    parser.add_argument("--case", nargs="*", default=["half", "plain"])
    parser.add_argument("--grids", nargs="*", default=["8,4", "12,12", "1:8,4"])
    parser.add_argument("--problems", type=int, default=300)
    parser.add_argument("--small", type=float, default=0.0, help="safety factor of a reference")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--simulated-s", type=float, default=1.0)
    args = parser.parse_args()
    found = {case.name: case for case in variants(args.voxel_mm / 1e3)}
    cases = [found[name] for name in args.case]
    if args.part == "checks":
        checks()
    elif args.part == "random":
        random_study(args.problems)
    elif args.part == "levels":
        levels_part(cases, args.grids)
    elif args.part == "accuracy":
        accuracy(cases, args.grids, args.small)
    elif args.part == "fields":
        fields(cases, args.grids)
    elif args.part == "reach":
        reach(cases, args.grids, 1.4)
    else:
        speed(cases, args.grids, args.rounds, args.simulated_s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
