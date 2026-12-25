"""Prototype d1: implicit steps on the enthalpy, with the latent heat taken exactly.

The balance of a cell is that of ``mrfoundry.solid.conduction``. Its enthalpies and temperatures at
the end of a step are now the unknowns, for all cells at once.

One step
--------

With the heat rate ``q_P(T) = sum of K * (T_N - T_P) + sum of K_b * (T_b - T_P)`` of a cell, both
schemes that count here have the form::

    H_new = H_old + a * (H_old - H_before) + c / V * q(T(H_new))

* **Backward Euler:** ``a = 0`` and ``c = dt``. First order in time.
* **Two-step formula (BDF2):** put a parabola through the enthalpies at the ends of the last two
  steps and at the end of this one, and let its slope there be the heat rate. With ``w`` the length
  of the step over that of the step before::

      a = w**2 / (1 + 2 * w)        c = dt * (1 + w) / (1 + 2 * w)

  Second order in time for one solve per step. ``a = 1/3`` and ``c = 2/3 dt`` for equal steps.

``K`` is held during the solve. It belongs to the temperatures extrapolated to the end of the step,
which keeps the second order. No conductivity is searched for, so for a given ``K`` the system is
monotone: it has one solution, also on a plateau of the curve (below).

The heat in the domain
----------------------

After the solve ``H_new`` is taken from the right-hand side above, with the temperatures of the
solve. The flow through an inner face then leaves one cell and enters the other with the same bits,
whatever error the solve has left. The share ``a * (H_old - H_before)`` is itself the heat of the
step before. So the stored heat changes by ``a * Q_before + c * (outer heat rates)`` and by nothing
else. A loose tolerance costs accuracy but never heat.

What bounds the temperatures
----------------------------

**Backward Euler, any step.** Let ``M`` be the highest of all old and outer temperatures and
suppose that the hottest new cell has ``T_P > M``. No neighbor is hotter, so ``q_P <= 0`` and
``H_new <= H_old``. The curve does not fall, so ``T_P <= T(H_old) <= M``, a contradiction. The
lowest temperature is bounded in the same way.

**BDF2: no such bound.** The step is a step of backward Euler that starts from
``H_old + a * (H_old - H_before)``, and this start can lie outside the range when a cell has just
changed much. With steps that begin short and grow with the time it did not happen in any case.
:class:`ImplicitStep` looks at the range after every step and takes the step again with backward
Euler when it was left.

**The tolerance** adds to both: ``H_new`` differs from the solution by what the solve left.

The solve
---------

* **A sweep** visits first the cells with an even sum of their indices, then the others (red and
  black). For each, with its neighbors held, it solves ``H(T) + g * T = r`` with
  ``g = c / V * sum of K``. On a segment of the curve, ``T = t + width * s`` and
  ``H = h + A * s + B * s**2``, so this is a quadratic in ``s`` as in ``mrfoundry.solid.enthalpy``,
  with ``A + g * width`` in the place of ``A``. A plateau is a segment with ``width = 0``. There is
  no smeared latent heat and no iteration in a cell.
* **A coarse correction** where the sweeps are slow: the residual and the slopes ``dH/dT`` at the
  present temperatures are summed over blocks of 2, 4 and 8 cells, and the linear problem there
  gives a correction for each block. A cell on a plateau has an infinite slope and is not moved. No
  cell is moved past the end of its segment, and a correction that did not pay is followed by a
  plain sweep. Many steps on coarse grids need none, so the blocks are made only when needed.
* **Rows at rest:** a row of cells along z is left out of a half sweep while the changes of its
  neighbors since its last visit, times their stiffness, add up to less than a quarter of the
  tolerance. Most of the sand is solved once per step.
* **The end:** the largest change in the black half sweep, times ``g`` over the sensible heat
  capacity, is below ``tolerance_k``. That is the size of the residual it leaves in the red cells.

The method of the sweeps and corrections is known as nonlinear Gauss-Seidel with a multigrid
correction (TODO(source): both, and BDF2 with a variable step).

**One-dimensional steps** (``scheme="lines"``): three steps of backward Euler in turn, each with the
conduction along one axis only, in the order x y z and z y x by turns. Every one keeps the balance
and the bounds above. Their sum is not the solution of the whole step: this is the splitting error.

Length of the steps
-------------------

``share`` times the time since pouring, but at least ``first_step_s``, and at most ``ending`` times
the time that the heat above the solid state would last at the present rate. The last rule makes the
steps short again when the last liquid vanishes. The number of steps does not depend on the grid.

Same bits
---------

A red cell reads black ones only, and the reverse. The largest value and the sums by planes do not
depend on the order either, so the result does not depend on the number of threads.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import subprocess
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np
from cases import (  # type: ignore[import-not-found]
    FILL,
    Case,
    make_domain,
    make_materials,
    make_outer,
    make_thermocouples,
    variants,
)
from outcome import (  # type: ignore[import-not-found]
    END_TIME_S,
    NIYAMA_POINT,
    Outcome,
    heat_error,
    isolated_regions,
)

from mrfoundry.solid import (
    ConductionProblem,
    LiquidRegions,
    NativeUpdateStep,
    Niyama,
    RunSettings,
    ThermalState,
    simulate_solidification,
    solver,
)
from mrfoundry.solid.conduction import step_limit
from mrfoundry.solid.run_setup import set_up_run

COMPILE = [
    "g++",
    "-O3",
    "-std=c++20",
    "-ffp-contract=off",
    "-pthread",
    "-shared",
    "-fPIC",
    "-Wall",
    "-Wextra",
]
PHASES = ("setup", "sweep", "residual", "coarse", "prolong", "finish", "lines")


class _Settings(ctypes.Structure):
    _fields_ = [
        ("weight_s", ctypes.c_double),
        ("history", ctypes.c_double),
        ("old_rate_s", ctypes.c_double),
        ("extrapolation", ctypes.c_double),
        ("tolerance_k", ctypes.c_double),
        ("conductivity_mode", ctypes.c_int64),
        ("max_cycles", ctypes.c_int64),
        ("coarse_sweeps", ctypes.c_int64),
        ("levels", ctypes.c_int64),
        ("plain_sweeps", ctypes.c_int64),
        ("threads", ctypes.c_int64),
    ]


class _Report(ctypes.Structure):
    _fields_ = [
        ("outer_heat_w", ctypes.c_double),
        ("old_outer_heat_w", ctypes.c_double),
        ("residual_k", ctypes.c_double),
        ("lowest_k", ctypes.c_double),
        ("highest_k", ctypes.c_double),
        ("phase_s", ctypes.c_double * len(PHASES)),
        ("cycles", ctypes.c_int64),
        ("swept_cells", ctypes.c_int64),
    ]


@dataclass(frozen=True)
class Method:
    """How a step is taken, and how long the steps are.

    Attributes:
        scheme: ``"euler"``, ``"bdf2"``, ``"trapezoid"`` or ``"lines"``.
        share: length of a step over the time since pouring.
        first_step_s: the shortest step.
        first_of_limit: when positive, the shortest step is not longer than this share of the step
            limit of the explicit scheme, so that it follows the grid.
        ending: longest step over the time that the latent heat left would last at the present
            rate. It shortens the steps when the last liquid vanishes.
        shortest_share: ``ending`` does not go below this share of the time since pouring.
        conductivity: ``"start"``, ``"extrapolated"`` or ``"end"`` of the step.
        tolerance_k: the sweeps stop when the residual, over the sensible capacity, is below it.
        levels: number of coarse grids; zero means sweeps alone.
        plain_sweeps: sweeps before the coarse grids are made, which many steps can do without.
        extrapolate: whether the solve begins at the extrapolated temperatures.
        samples: states that the solver and its observers see per step. Those inside a step come
            from the parabola in time through the last three enthalpies of a cell.
    """

    scheme: str = "bdf2"
    share: float = 0.02
    first_step_s: float = 0.05
    first_of_limit: float = 0.0
    ending: float = 0.05
    shortest_share: float = 0.003
    conductivity: str = "extrapolated"
    tolerance_k: float = 1.0
    levels: int = 3
    plain_sweeps: int = 2
    coarse_sweeps: int = 2
    max_cycles: int = 200
    threads: int = 1
    extrapolate: bool = True
    samples: int = 1


def library() -> ctypes.CDLL:
    """The compiled ``implicit_step.cpp``; built again when the source has changed."""
    source = Path(__file__).with_suffix(".cpp")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    folder = Path(os.environ.get("SOLID_SPEED_BUILD", tempfile.gettempdir()))
    target = folder / f"implicit_step_{digest}.so"
    if not target.exists():
        part = target.with_suffix(f".{os.getpid()}")
        subprocess.run(
            [*COMPILE, str(source), "-o", str(part)],
            check=True,
        )
        part.replace(target)
    lib = ctypes.CDLL(str(target))
    lib.make_solver.restype = ctypes.c_void_p
    return lib


def _pointer(array: Any, kind: Any = ctypes.c_double) -> Any:
    return array.ctypes.data_as(ctypes.POINTER(kind))


@dataclass
class ImplicitStep:
    """An ``UpdateStep`` for the steps of ``method``. It must see every step of the run."""

    problem: ConductionProblem
    method: Method
    steps: int = 0
    cycles: int = 0
    retries: int = 0
    sweeps: float = 0.0
    worst_residual_k: float = 0.0
    lowest_k: float = np.inf
    highest_k: float = -np.inf
    phase_s: dict[str, float] = field(default_factory=lambda: dict.fromkeys(PHASES, 0.0))
    cycles_per_step: list[int] = field(default_factory=list)
    name: str = "tools/solid_speed/implicit_step.py"

    def __post_init__(self) -> None:
        p = self.problem
        self._lib = library()
        low_k, high_k = p.temperature_range_k
        ids = np.ascontiguousarray(p.material_ids)
        contact = np.ascontiguousarray(p.contact_resistance_m2_k_per_w)
        self._solver = ctypes.c_void_p(
            self._lib.make_solver(
                _pointer(np.array(p.shape, dtype=np.int64), ctypes.c_int64),
                _pointer(np.array(p.spacing_m, dtype=np.float64)),
                _pointer(ids, ctypes.c_uint8),
                _pointer(contact),
                ctypes.c_int64(contact.shape[0]),
                ctypes.c_double(low_k),
                ctypes.c_double(high_k),
            )
        )
        for number, table in p.enthalpy_tables.items():
            curve = p.conductivity_tables[number]
            self._lib.add_material(
                self._solver,
                ctypes.c_int64(number),
                ctypes.c_int64(table.node_temperature_k.size),
                _pointer(table.node_temperature_k),
                _pointer(table.node_enthalpy_j_per_m3),
                _pointer(table._linear_j_per_m3),
                _pointer(table._quadratic_j_per_m3),
                ctypes.c_int64(curve.temperature_k.size),
                _pointer(np.ascontiguousarray(curve.temperature_k)),
                _pointer(np.ascontiguousarray(curve.conductivity_w_per_m_k)),
                ctypes.c_double(table.minimum_heat_capacity_j_per_m3_k(low_k, high_k)),
            )
        faces = [
            (int(cell), group.axis, group.temperature_k, group.resistance_m2_k_per_w)
            for group in p.outer_faces
            for cell in group.cells
        ]
        faces.sort()
        columns = [np.array([face[i] for face in faces], dtype=np.float64) for i in range(4)]
        cells, axes = (column.astype(np.int64) for column in columns[:2])
        self._lib.set_outer_faces(
            self._solver,
            ctypes.c_int64(len(faces)),
            _pointer(cells, ctypes.c_int64),
            _pointer(axes, ctypes.c_int64),
            _pointer(columns[2]),
            _pointer(columns[3]),
        )
        self._last_s = 0.0
        self._last_heat_j = 0.0

    def __del__(self) -> None:
        self._lib.free_solver(self._solver)

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """See ``UpdateStep.advance``; ``new`` must still hold the state before ``old``."""
        m = self.method
        w = time_step_s / self._last_s if self._last_s else 0.0
        bdf2 = m.scheme == "bdf2" and w > 0.0
        history = w * w / (1.0 + 2.0 * w) if bdf2 else 0.0
        weight = (1.0 + w) / (1.0 + 2.0 * w) if bdf2 else 1.0
        # Two short steps of backward Euler first: the trapezoidal rule does not damp the start.
        trapezoid = m.scheme == "trapezoid" and self.steps >= 4
        settings = _Settings(
            weight_s=time_step_s * (0.5 if trapezoid else weight),
            history=history,
            old_rate_s=0.5 * time_step_s if trapezoid else 0.0,
            extrapolation=w if m.extrapolate and m.scheme != "lines" else 0.0,
            tolerance_k=m.tolerance_k,
            conductivity_mode=("start", "extrapolated", "end").index(m.conductivity),
            max_cycles=m.max_cycles,
            coarse_sweeps=m.coarse_sweeps,
            levels=m.levels,
            plain_sweeps=m.plain_sweeps,
            threads=m.threads,
        )
        report = _Report()
        states = [
            _pointer(array)
            for array in (
                old.enthalpy_j_per_m3,
                old.temperature_k,
                new.enthalpy_j_per_m3,
                new.temperature_k,
            )
        ]
        if m.scheme == "lines":
            order = ctypes.c_int64(self.steps % 2)
            self._lib.advance_lines(
                self._solver, *states, ctypes.byref(settings), order, ctypes.byref(report)
            )
        else:
            self._lib.advance(self._solver, *states, ctypes.byref(settings), ctypes.byref(report))
            low_k, high_k = self.problem.temperature_range_k
            if settings.history and not (
                low_k - m.tolerance_k <= report.lowest_k
                and report.highest_k <= high_k + m.tolerance_k
            ):
                # The share of the last change took a cell out of the range: backward Euler does
                # not. It starts from ``old`` alone, so nothing else has to be kept.
                self.retries += 1
                self.cycles += report.cycles
                history, settings.history, settings.extrapolation = 0.0, 0.0, 0.0
                settings.weight_s = time_step_s
                self._lib.advance(
                    self._solver, *states, ctypes.byref(settings), ctypes.byref(report)
                )
        if m.scheme != "lines" and report.cycles >= m.max_cycles:
            raise RuntimeError(f"no solution of step {self.steps} in {m.max_cycles} cycles")
        heat_j = (
            history * self._last_heat_j
            + settings.weight_s * report.outer_heat_w
            + settings.old_rate_s * report.old_outer_heat_w
        )
        self._last_s, self._last_heat_j = time_step_s, heat_j
        self.steps += 1
        self.cycles += report.cycles
        self.cycles_per_step.append(report.cycles)
        self.sweeps += report.swept_cells / (2 * self.problem.material_ids.size)
        self.worst_residual_k = max(self.worst_residual_k, report.residual_k)
        self.lowest_k = min(self.lowest_k, report.lowest_k)
        self.highest_k = max(self.highest_k, report.highest_k)
        for name, wall_s in zip(PHASES, report.phase_s, strict=True):
            self.phase_s[name] += wall_s
        return float(heat_j)


class SampledStep:
    """Takes the steps of :class:`ImplicitStep` and gives ``samples`` states for each of them."""

    def __init__(self, inner: ImplicitStep) -> None:
        self.inner, self.name = inner, inner.name
        self._count = 0
        self._last_s = self._heat_j = self._last_heat_j = 0.0
        shape = inner.problem.shape
        self._start, self._end = ThermalState.empty(shape), ThermalState.empty(shape)

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """See ``UpdateStep.advance``."""
        samples = self.inner.method.samples
        i = self._count % samples
        step_s = time_step_s * samples
        if i == 0:
            self._start, self._end = self._end, self._start
            if self._count == 0:
                self._start.enthalpy_j_per_m3[...] = old.enthalpy_j_per_m3
                self._start.temperature_k[...] = old.temperature_k
            # ``advance`` overwrites the state before ``start``, so the last change is kept.
            w = step_s / self._last_s if self._last_s else 0.0
            self._last_change = self._start.enthalpy_j_per_m3 - (
                self._end.enthalpy_j_per_m3 if w else self._start.enthalpy_j_per_m3
            )
            self._w = w
            self._last_heat_j = self._heat_j
            self._heat_j = self.inner.advance(self._start, self._end, step_s)
            self._last_s = step_s
        self._count += 1
        share = [k / samples for k in (i, i + 1)]
        w = self._w
        change = self._end.enthalpy_j_per_m3 - self._start.enthalpy_j_per_m3
        if i == samples - 1:
            new.enthalpy_j_per_m3[...] = self._end.enthalpy_j_per_m3
            new.temperature_k[...] = self._end.temperature_k
        else:
            at = share[1]
            bend = (w * change - w * w * self._last_change) / (1.0 + w)
            enthalpy = self._start.enthalpy_j_per_m3 + at * change + at * (at - 1.0) * bend
            for number, cells in self.inner.problem.cells_of.items():
                table = self.inner.problem.enthalpy_tables[number]
                flat = enthalpy.reshape(-1)
                flat[cells] = np.clip(flat[cells], *table.enthalpy_range_j_per_m3)
            new.enthalpy_j_per_m3[...] = enthalpy
            new.temperature_k[...] = self.inner.problem.temperature_k(enthalpy)
        bend_j = (w * self._heat_j - w * w * self._last_heat_j) / (1.0 + w)
        heat = [at * self._heat_j + at * (at - 1.0) * bend_j for at in share]
        return heat[1] - heat[0]


def _heat_to_give(run: Any, solid_j_per_m3: float) -> float:
    """Heat over the fully solid state, summed over the metal cells that are not solid yet."""
    enthalpy = run._old.enthalpy_j_per_m3.reshape(-1)[run.metal_cells]
    return float(np.sum(np.maximum(enthalpy - solid_j_per_m3, 0.0)))


@contextmanager
def growing_steps(method: Method) -> Iterator[None]:
    """Lets ``simulate_solidification`` take the steps of ``method``, above the explicit limit.

    The solver has steps of one length only. This replaces the two places that say so, for the
    time of a run of this study. It is not a way to build the real thing.
    """
    names = {"_time_step": solver._time_step, "_spans": solver._Run._spans}
    shortest_s = method.first_step_s

    def first_step_s(settings: RunSettings, limit: Any) -> float:
        nonlocal shortest_s
        if method.first_of_limit > 0.0:
            shortest_s = min(method.first_step_s, method.first_of_limit * limit.time_step_s)
        return shortest_s

    def spans(run: Any) -> Iterator[Any]:
        end_s, at_s = run._settings.end_time_s, 0.0
        solid = run._setup.metal_table.fully_solid_enthalpy_j_per_m3
        left, step_s = _heat_to_give(run, solid), shortest_s
        while at_s < end_s:
            if at_s > 0.0:
                before, left, step_s_before = left, _heat_to_give(run, solid), step_s
                step_s = method.share * at_s
                if left > 0.0:
                    lasts_s = step_s_before * left / max(before - left, 1e-9 * before)
                    step_s = max(method.ending * lasts_s, method.shortest_share * at_s)
                step_s = max(min(step_s, method.share * at_s), shortest_s)
            step_s = min(step_s, end_s - at_s)
            for i in range(method.samples):
                start_s = at_s + step_s * i / method.samples
                stop_s = at_s + step_s * (i + 1) / method.samples
                yield solver._Span(start_s, stop_s - start_s, stop_s)
            at_s += step_s

    patched: Any = solver
    try:
        patched._time_step = first_step_s
        patched._Run._spans = spans
        yield
    finally:
        patched._time_step = names["_time_step"]
        patched._Run._spans = names["_spans"]


def run_implicit(
    case: Case,
    method: Method,
    *,
    materials: Any = None,
    output_times_s: Sequence[float] = (),
    observe: bool = True,
    end_time_s: float = END_TIME_S,
) -> Outcome:
    """``outcome.run_case`` with the steps of ``method``; liquid regions are read every step."""
    domain = make_domain(case)
    made: list[ImplicitStep] = []

    def factory(problem: ConductionProblem) -> Any:
        made.append(ImplicitStep(problem, method))
        return SampledStep(made[-1]) if method.samples > 1 else made[-1]

    niyama, regions = Niyama(NIYAMA_POINT), LiquidRegions(every_steps=1)
    start = time.perf_counter()
    with growing_steps(method):
        result = simulate_solidification(
            domain,
            make_materials(case) if materials is None else materials,
            initial=FILL,
            settings=RunSettings(end_time_s, output_times_s=output_times_s, stop_when_solid=True),
            outer=make_outer(case),
            thermocouples=make_thermocouples(case),
            observers=[niyama, regions] if observe else [],
            update_step=factory,
        )
    run_wall_s = time.perf_counter() - start
    step, last = made[0], result.outputs[-1]
    empty = np.full(domain.shape, np.nan)
    return Outcome(
        name=step.name,
        solidification_time_s=result.solidification_time_s,
        liquidus_time_s=result.liquidus_time_s,
        gradient_k_per_m=niyama.result.gradient_k_per_m if observe else empty,
        cooling_rate_k_per_s=niyama.result.cooling_rate_k_per_s if observe else empty,
        niyama=niyama.result.niyama_sqrt_k_sqrt_s_per_m if observe else empty,
        curve_time_s=result.thermocouples[0].time_s,
        curves_k={record.name: record.temperature_k for record in result.thermocouples},
        end_temperature_k=last.temperature_k,
        isolated=isolated_regions(regions.result) if observe else [],
        end_time_s=result.end_time_s,
        heat_error=heat_error(domain, last.stored_heat_change_j, last.outer_heat_j),
        steps=step.steps,
        step_wall_s=sum(step.phase_s.values()),
        run_wall_s=run_wall_s,
        extra={
            "cells": domain.cell_count,
            "cycles": step.cycles,
            "cycles_per_step": step.cycles_per_step,
            "retries": step.retries,
            "sweeps": step.sweeps,
            "residual_k": step.worst_residual_k,
            "range_k": (step.lowest_k, step.highest_k),
            "phase_s": step.phase_s,
            "remelted": result.remelted_cells,
            "limit_s": result.time_step.limit_s,
            "output_temperature_k": [out.temperature_k for out in result.outputs],
        },
    )


def explicit_ns_per_cell(run: Outcome, case: Case, threads: int, repeats: int = 10) -> float:
    """Mean time of one step of the present solver over its cells, from the end of ``run``."""
    problem = set_up_run(make_domain(case), make_materials(case), FILL, make_outer(case), None)
    step = NativeUpdateStep(problem.problem, threads=threads)
    temperature_k = np.nan_to_num(run.end_temperature_k)
    enthalpy = problem.problem.per_cell(
        lambda number, cells: problem.problem.enthalpy_tables[number].enthalpy_j_per_m3(
            temperature_k.reshape(-1)[cells]
        )
    )
    old = ThermalState(enthalpy, temperature_k)
    new = ThermalState.empty(old.temperature_k.shape)
    limit_s = step_limit(problem.problem).time_step_s
    clock = time.process_time if threads == 1 else time.perf_counter
    start = clock()
    for i in range(repeats + 1):
        if i == 1:
            start = clock()  # the first step touches new memory
        step.advance(old, new, 0.5 * limit_s)
        old, new = new, old
    return float(1e9 * (clock() - start) / repeats / old.temperature_k.size)


def main() -> int:
    """Times a run against steps of the present solver on the same machine."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--voxel-mm", type=float, default=4.0)
    parser.add_argument("--case", default="plain")
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--share", type=float, default=0.05)
    parser.add_argument("--ending", type=float, default=0.03)
    parser.add_argument("--tolerance-k", type=float, default=1.0)
    parser.add_argument("--levels", type=int, default=3)
    parser.add_argument("--plain-sweeps", type=int, default=2)
    parser.add_argument("--observe", action="store_true")
    args = parser.parse_args()
    case = {c.name: c for c in variants(args.voxel_mm / 1e3)}[args.case]
    method = Method(
        share=args.share,
        ending=args.ending,
        tolerance_k=args.tolerance_k,
        levels=args.levels,
        plain_sweeps=args.plain_sweeps,
        threads=args.threads,
    )
    run = run_implicit(case, method, observe=args.observe)
    explicit_ns = explicit_ns_per_cell(run, case, args.threads)
    extra, cells = run.extra, run.extra["cells"]
    ns = 1e9 * run.step_wall_s / cells
    explicit_steps = run.end_time_s / (0.5 * extra["limit_s"])
    print(f"{case.name}, {cells} cells, {run.end_time_s:.2f} s simulated, {args.threads} threads")
    print(f"explicit: {explicit_ns:.1f} ns per cell and step, {explicit_steps:.0f} steps")
    print(
        f"implicit: {ns / run.steps:.1f} ns per cell and step, {run.steps} steps, "
        f"{extra['cycles'] / run.steps:.2f} cycles per step (at most "
        f"{max(extra['cycles_per_step'])}), "
        f"{extra['sweeps'] / run.steps:.2f} full sweeps, "
        f"residual at most {extra['residual_k']:.2f} K, "
        f"{run.step_wall_s:.1f} s in the steps of a run of {run.run_wall_s:.1f} s"
    )
    parts = {k: round(1e9 * v / cells / run.steps, 1) for k, v in extra["phase_s"].items() if v}
    print(f"ns per cell and step: {parts}")
    print(
        f"{ns / explicit_ns:.0f} explicit cell updates per cell, "
        f"{ns / explicit_ns / run.end_time_s:.2f} per simulated second; gain "
        f"{explicit_steps * explicit_ns / ns:.1f}"
    )
    return 0


__all__ = ["ImplicitStep", "Method", "growing_steps", "library", "replace", "run_implicit"]


if __name__ == "__main__":
    raise SystemExit(main())
