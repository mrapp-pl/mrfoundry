"""Local time steps: every cell steps by its own limit. Prototype (b) of the solver speed study.

The present solver steps all cells by the limit of the worst one. Sand could step 12 times longer
than metal, and metal 8 times longer than a copper-like chill. Here a cell of level ``l`` steps
with ``2**l`` ticks; a tick is the safety factor times the smallest limit. ``local_steps.cpp`` holds
the kernel, :class:`LocalStep` offers it as an ``UpdateStep``.

The scheme
----------

A face belongs to the finer of its two cells. It is computed at the start of each step of that
cell, over the length of that step, with the temperatures its two cells show then. The finer cell
takes the heat at once, the coarser one collects it until its own step ends::

    H_P(end) = H_P(0) + 1/V * sum over faces and over the steps j of a face of
                                 dt_j * K_j * (T_N,j - T_P,j)

``T_N,j`` is the temperature of the neighbor at the start of the step ``j`` of the face. What the
coarser cell itself shows, ``T_P,j``, is a choice (``interface``):

* ``held``: the temperature at the start of its own step, ``T_P(0)``.
* ``live``: that of its enthalpy so far, ``H_P(0)`` plus the collected heat plus the elapsed share
  of the heat through its other faces, whose flow is constant during its step. It needs T(H) of the
  cells beside a finer cell in every step of the finer one, and nothing else.
* ``predicted``: ``T_P(0)`` carried on with the change of its last step. For comparison only: it
  breaks the maximum principle.

What is conserved
-----------------

The heat of a face in one of its steps is one number, added to one cell and subtracted from the
other. When all cells are synchronous, every ``2**top`` ticks, the inner faces cancel in the sum
over all cells, for any levels. Between two such times the balance also closes if the heat that is
still on its way is counted: a cell in the middle of its step holds ``H_P(0)`` plus what it
collected plus the elapsed share of its own faces. That state is what ``view="live"`` writes and
``ls_complete`` gives. Both cells of a face count the same share, so the inner faces cancel there
too.

What bounds it: the maximum principle
-------------------------------------

**Claim.** Let the step ``dt_P`` of a cell be at most its own limit ``V * C_P / S_P``. Then, with
``held`` and with ``live``, its temperature does not pass the largest of its own temperature at the
start of the step and all temperatures its neighbors show at the steps of its faces. The levels of
the neighbors do not matter: there is no condition on the difference of two levels.

Let ``M`` be that largest temperature and ``G = H_top(M) - H_P`` the heat per volume the cell can
still take before it passes ``M``, now a function of time with everything received so far counted.
As in the theory page, ``C_P * (M - T_P) <= G`` at any state of the cell. A step ``j`` of a face
takes at most ``dt_j * K_j * (M - T_P,j) / V <= s_j * G_j`` from ``G``, with
``s_j = dt_j * K_max / (V * C_P)`` and ``G_j`` the value of ``G`` at the state whose temperature is
``T_P,j``. Each face covers ``dt_P`` once, so the ``s_j`` of the step add up to at most
``dt_P * S_P / (V * C_P) <= 1``.

Take the time at which ``G`` is largest during the step, start included, and call that value
``G_max``. Every ``T_P,j`` is the temperature of a state the cell was in during this step, so ``G_j
<= G_max``. What is taken after that time is at most ``G_max`` times a sum of ``s_j`` that is at
most 1. So ``G`` never falls below zero, at no time inside the step either, and the cell does not
pass ``M``. The lower bound is the same with the signs reversed. The faces are computed in the order
of time from temperatures that already exist, so by induction no temperature ever leaves the range
of the initial and outer temperatures. QED.

The one property used is that ``T_P,j`` is a temperature the cell **had** during this step. A
predicted temperature is not: a cell that is at ``M`` but shows less still takes heat, and passes
``M``. Limiting the prediction to the range of the run would not help, since the claim is about
``M``.

The finer cell needs nothing new: what the coarser neighbor shows, however old, is only one of the
``T_N,j``. It costs accuracy, not stability.

Errors
------

First order in time, as in the present scheme, but with the step of each cell. In ``held`` the finer
cell sees a temperature that is on average half a coarse step old. ``live`` removes that lag.

Levels
------

:func:`make_levels` takes the rounded down power of two of (own limit / smallest limit). It depends
on the problem only: not on the state, the threads or the blocks. All metal gets the level of the
metal cell with the smallest limit, and the caller steps with that level (``caller_limit``), so
every metal cell takes exactly one step per call. The times at which metal passes the liquidus and
the solidus, the Niyama value and the liquid regions then see what they see today. Chill cells may
take several steps inside a call. Sand is written when its step ends (``view="held"``), except for
the ``watched`` cells, for thermocouples, which are written as of now in every call.

Usage::

    uv run python tools/solid_speed/local_steps.py checks
    uv run python tools/solid_speed/local_steps.py counts
    uv run python tools/solid_speed/local_steps.py accuracy [--voxel-mm 4] [--case plain]
    uv run python tools/solid_speed/local_steps.py random
    uv run python tools/solid_speed/local_steps.py plate [--voxel-mm 4]
    uv run python tools/solid_speed/local_steps.py speed [--voxel-mm 2] [--threads 1]
    uv run python tools/solid_speed/local_steps.py dynamic

All materials are fictitious (``cases.py``).
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cases import (  # type: ignore[import-not-found]
    FILL,
    TABLE,
    Case,
    make_domain,
    make_materials,
    make_outer,
    make_thermocouples,
    radial,
    study,
    variants,
)
from outcome import Outcome, compare, run_case  # type: ignore[import-not-found]

from mrfoundry.mesh import MaterialDomain
from mrfoundry.solid import (
    ConductionProblem,
    NativeUpdateStep,
    OuterConditions,
    Side,
    SymmetryPlane,
    ThermalState,
    solver,
)
from mrfoundry.solid.conduction import AXES, StepLimit, lower_cells, upper_cells
from mrfoundry.solid.probes import locate_probe
from mrfoundry.solid.run_setup import set_up_run

type FloatArray = NDArray[np.float64]
type LevelArray = NDArray[np.uint8]
type Interface = Literal["held", "live", "predicted"]
type View = Literal["held", "live"]

INTERFACES: tuple[Interface, ...] = ("held", "live", "predicted")
MAX_LEVELS = 16  # kMaxLevels in local_steps.cpp
SOURCE = Path(__file__).with_name("local_steps.cpp")
_F64 = ctypes.POINTER(ctypes.c_double)
_I64 = ctypes.POINTER(ctypes.c_int64)
_U8 = ctypes.POINTER(ctypes.c_uint8)


# --- levels -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class LevelRule:
    """How the levels of the cells follow from their step limits.

    Attributes:
        top: no cell gets a higher level; 0 gives the present scheme.
        near_layers: so many layers of mold cells around the metal, counted over faces, get at most
            the level of the metal plus ``near_above``.
        near_above: see ``near_layers``.
        graded: the levels of two neighbors differ by one at most.
        block: cells of a block of this edge all get its lowest level; for counting.
        mold_share: divides the own limit of the mold cells: 2 is a safety factor half as large.
    """

    top: int = MAX_LEVELS - 1
    near_layers: int = 0
    near_above: int = 0
    graded: bool = False
    block: int = 1
    mold_share: float = 1.0


def own_limits_s(problem: ConductionProblem) -> FloatArray:
    """The step limit of every cell on its own; the smallest is that of ``step_limit``.

    ``profile_run.own_limits_s`` leaves out the outer faces. They count here.
    """
    low_k, high_k = problem.temperature_range_k
    capacity = problem.per_cell(
        lambda n, _: problem.enthalpy_tables[n].minimum_heat_capacity_j_per_m3_k(low_k, high_k)
    )
    conductivity = problem.per_cell(
        lambda n, _: problem.conductivity_tables[n].maximum_w_per_m_k(low_k, high_k)
    )
    total = _sum_over_faces(problem, conductivity)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(total > 0, problem.cell_volume_m3 * capacity / total, np.inf)


def _sum_over_faces(problem: ConductionProblem, conductivity: FloatArray) -> FloatArray:
    """The sum of the conductances of every cell."""
    total = np.zeros(problem.shape)
    for axis in AXES:
        through = problem.inner_conductances_w_per_k(
            conductivity, axis, problem.contact_resistances_m2_k_per_w(axis)
        )
        total[lower_cells(axis)] += through
        total[upper_cells(axis)] += through
    outer = problem.outer_conductances_w_per_k(conductivity)
    for faces, through in zip(problem.outer_faces, outer, strict=True):
        total.reshape(-1)[faces.cells] += through
    return total


def metal_mask(problem: ConductionProblem) -> NDArray[np.bool_]:
    """The cells of the alloy: the material with a solid fraction."""
    metal = [n for n, t in problem.enthalpy_tables.items() if t.node_solid_fraction is not None]
    return np.isin(problem.material_ids, metal)


def spread(mask: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """``mask`` and all cells that share a face with it."""
    wider = mask.copy()
    for axis in AXES:
        wider[lower_cells(axis)] |= mask[upper_cells(axis)]
        wider[upper_cells(axis)] |= mask[lower_cells(axis)]
    return wider


def make_levels(problem: ConductionProblem, rule: LevelRule) -> tuple[LevelArray, int, float]:
    """The level of every cell, that of the caller's step (the metal), and the tick at its limit."""
    limits = own_limits_s(problem)
    tick_s = float(limits.min())
    metal = metal_mask(problem)
    inside = problem.material_ids != 0
    shares = np.where(metal, limits, limits / rule.mold_share)
    # The smallest limit itself must not become just below 1 by rounding.
    ratio = np.maximum(shares / tick_s, 1.0)
    levels = np.floor(np.log2(np.minimum(ratio, 2.0 ** (MAX_LEVELS - 1)))).astype(np.int64)
    # log2 may round up to the next whole number.
    levels -= (2.0**levels > ratio).astype(np.int64)
    caller = min(int(levels[metal].min()), rule.top)
    levels[metal] = caller
    levels = np.minimum(levels, rule.top)
    layer = metal
    for _ in range(rule.near_layers):
        layer = spread(layer)
        levels[layer] = np.minimum(levels[layer], caller + rule.near_above)
    if rule.block > 1:
        for start in np.ndindex(*(-(-n // rule.block) for n in levels.shape)):
            at = tuple(slice(i * rule.block, (i + 1) * rule.block) for i in start)
            if inside[at].any():
                levels[at] = levels[at][inside[at]].min()
    while rule.graded:
        lower = levels.copy()
        for axis in AXES:
            for one, other in ((lower_cells, upper_cells), (upper_cells, lower_cells)):
                near = np.where(inside[other(axis)], levels[other(axis)], MAX_LEVELS)
                lower[one(axis)] = np.minimum(lower[one(axis)], near + 1)
        if np.array_equal(lower, levels):
            break
        levels = lower
    return levels.astype(np.uint8), caller, tick_s


# --- the kernel -------------------------------------------------------------------------------


def build_library() -> ctypes.CDLL:
    """Compile ``local_steps.cpp`` into the scratch directory, once for each version of it."""
    folder = Path(os.environ.get("SOLID_SPEED_SCRATCH", tempfile.gettempdir())) / "solid_speed"
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:16]
    target = folder / f"local_steps_{digest}.so"
    if not target.exists():
        flags = ["-O3", "-std=c++20", "-ffp-contract=off", "-Wall", "-Wextra", "-pthread"]
        flags += ["-shared", "-fPIC"]
        partial = target.with_suffix(f".{os.getpid()}")
        subprocess.run(["g++", *flags, str(SOURCE), "-o", str(partial)], check=True)
        partial.replace(target)
    library = ctypes.CDLL(str(target))
    integer, real, pointer = ctypes.c_int, ctypes.c_double, ctypes.c_void_p
    long = ctypes.c_int64
    library.ls_new.restype = pointer
    library.ls_new.argtypes = [_I64, _U8, _U8, real, _F64, long, integer, integer, integer]
    library.ls_material.argtypes = [
        *(pointer, integer, _F64, _F64, _F64, _F64, long, real, _F64, _F64, long)
    ]
    library.ls_outer.argtypes = [pointer, _I64, _F64, _F64, long]
    library.ls_watch.argtypes = [pointer, _I64, long]
    library.ls_advance.argtypes = [pointer, _F64, _F64, _F64, _F64, real, integer, _F64]
    library.ls_complete.argtypes = [pointer, _F64, _F64]
    library.ls_counts.argtypes = [pointer, _I64]
    library.ls_free.argtypes = [pointer]
    for name in ("material", "outer", "watch", "complete", "counts", "free"):
        getattr(library, f"ls_{name}").restype = None
    return library


def _f64(values: Any) -> Any:
    return np.ascontiguousarray(values, dtype=np.float64).ctypes.data_as(_F64)


def _i64(values: Any) -> Any:
    return np.ascontiguousarray(values, dtype=np.int64).ctypes.data_as(_I64)


class LocalStep:
    """An ``UpdateStep`` with a level for each cell. It keeps the state itself.

    ``old`` is read in the first call only. The caller must hand the ``new`` of a call to the next
    one as ``old`` and use two states in turn, as the solver does. A call with another length of
    step is allowed: all cells are first brought to the present time.

    Args:
        problem: the conduction problem, with cubic cells.
        levels: the level of each cell.
        caller_level: a call of ``advance`` is ``2**caller_level`` ticks.
        interface: what a cell shows to a finer neighbor during its step (module docstring).
        view: ``live`` writes every cell as of now; ``held`` writes a cell when its step ends.
        watched: flat indices of cells that are written as of now with ``held`` too.
        threads: number of threads; no result depends on it.
    """

    name = "tools/solid_speed/local_steps.py LocalStep (prototype)"

    def __init__(
        self,
        problem: ConductionProblem,
        levels: LevelArray,
        caller_level: int = 0,
        *,
        interface: Interface = "live",
        view: View = "live",
        watched: Sequence[int] = (),
        threads: int = 1,
    ) -> None:
        if len(set(problem.spacing_m)) != 1:
            raise ValueError("the prototype needs cubic cells")
        self._library = build_library()
        self._view = int(view == "live")
        self.levels = levels
        ids = np.ascontiguousarray(problem.material_ids)
        contact = problem.contact_resistance_m2_k_per_w
        self._self = self._library.ls_new(
            _i64(problem.shape),
            ids.ctypes.data_as(_U8),
            np.ascontiguousarray(levels, dtype=np.uint8).ctypes.data_as(_U8),
            problem.spacing_m[0],
            _f64(contact),
            contact.shape[0],
            caller_level,
            INTERFACES.index(interface),
            threads,
        )
        for number, table in problem.enthalpy_tables.items():
            conductivity = problem.conductivity_tables[number]
            self._library.ls_material(
                self._self,
                number,
                _f64(table.node_temperature_k),
                _f64(table.node_enthalpy_j_per_m3),
                _f64(table._linear_j_per_m3),
                _f64(table._quadratic_j_per_m3),
                len(table.node_temperature_k),
                table.enthalpy_rounding_j_per_m3,
                _f64(conductivity.temperature_k),
                _f64(conductivity.conductivity_w_per_m_k),
                len(conductivity.temperature_k),
            )
        faces = sorted(
            (int(cell), group, faces.temperature_k, faces.resistance_m2_k_per_w)
            for group, faces in enumerate(problem.outer_faces)
            for cell in faces.cells
        )
        columns = [[face[i] for face in faces] for i in (0, 2, 3)]
        self._library.ls_outer(
            self._self, _i64(columns[0]), _f64(columns[1]), _f64(columns[2]), len(faces)
        )
        self._library.ls_watch(self._self, _i64(watched), len(watched))

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """See ``UpdateStep.advance``; the class says what differs."""
        heat_j = ctypes.c_double()
        inside = self._library.ls_advance(
            self._self,
            _f64(old.enthalpy_j_per_m3),
            _f64(old.temperature_k),
            _f64(new.enthalpy_j_per_m3),
            _f64(new.temperature_k),
            time_step_s,
            self._view,
            ctypes.byref(heat_j),
        )
        if not inside:
            raise ValueError("an enthalpy left the table of its material")
        return heat_j.value

    def complete(self, state: ThermalState) -> None:
        """Write every cell as of now, with the heat that is still on its way."""
        h, t = _f64(state.enthalpy_j_per_m3), _f64(state.temperature_k)
        self._library.ls_complete(self._self, h, t)

    def counts(self) -> NDArray[np.int64]:
        """For each level: cell updates, faces to finer cells, temperatures found again, runs."""
        counts = np.zeros((MAX_LEVELS, 4), dtype=np.int64)
        self._library.ls_counts(self._self, counts.ctypes.data_as(_I64))
        return counts

    def __del__(self) -> None:
        if hasattr(self, "_self"):
            self._library.ls_free(self._self)


# --- runs through the unchanged solver --------------------------------------------------------


@contextmanager
def caller_limit(limit_s: float) -> Iterator[None]:
    """Let ``simulate_solidification`` step by this limit instead of the smallest of all cells.

    The real code needs a place for this in the contract: the limit has to come from the step.
    """
    module: Any = solver  # step_limit is not one of the names it exports
    original = module.step_limit

    def longer(problem: ConductionProblem) -> StepLimit:
        return StepLimit(limit_s, original(problem).material_id)

    module.step_limit = longer
    try:
        yield
    finally:
        module.step_limit = original


def problem_of(case: Case) -> ConductionProblem:
    """The conduction problem of ``case``."""
    return set_up_run(make_domain(case), make_materials(case), FILL, make_outer(case)).problem


def watched_cells(case: Case) -> list[int]:
    """The cells that the thermocouples of ``case`` read."""
    domain = make_domain(case)
    probes = [locate_probe(at, domain) for at in make_thermocouples(case)]
    return sorted({int(cell) for probe in probes for cell in probe._cells})


def run_local(
    case: Case,
    rule: LevelRule,
    *,
    interface: Interface = "live",
    view: View = "live",
    threads: int = 1,
    **settings: Any,
) -> Outcome:
    """``run_case`` with local steps; ``extra`` gets the counts and the range of temperatures."""
    problem = problem_of(case)
    levels, caller, tick_s = make_levels(problem, rule)
    made: list[_Watch] = []

    def factory(own: ConductionProblem) -> _Watch:
        step = LocalStep(
            own,
            levels,
            caller,
            interface=interface,
            view=view,
            watched=watched_cells(case),
            threads=threads,
        )
        made.append(_Watch(step, own, check=view == "live"))
        return made[0]

    with caller_limit(tick_s * 2**caller):
        outcome: Outcome = run_case(case, factory, **settings)
    outcome.extra |= made[0].findings()
    outcome.extra["counts"] = made[0].inner.counts()
    outcome.extra["ticks"] = outcome.steps * 2**caller
    return outcome


class _Watch:
    """Passes the calls on and looks at the bounds and the balance of every state."""

    def __init__(self, inner: Any, problem: ConductionProblem, *, check: bool) -> None:
        self.inner, self.name, self._check = inner, inner.name, check
        self._inside = problem.material_ids != 0
        self._volume_m3 = problem.cell_volume_m3
        self._low_k, self._high_k = problem.temperature_range_k
        self._entered_j = self._beyond_k = self._open_j = 0.0
        self._start: FloatArray | None = None
        metal = metal_mask(problem)
        self._metal = np.flatnonzero(metal)
        table = problem.enthalpy_tables[int(problem.material_ids[metal][0])]
        assert table.fully_solid_enthalpy_j_per_m3 is not None
        self._solid_j_per_m3: float = table.fully_solid_enthalpy_j_per_m3
        self._was_solid = np.zeros(self._metal.size, dtype=np.bool_)
        self._remelted = self._was_solid.copy()

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        if self._start is None:
            self._start = old.enthalpy_j_per_m3[self._inside].copy()
        heat_j: float = self.inner.advance(old, new, time_step_s)
        self._entered_j += heat_j
        solid = new.enthalpy_j_per_m3.reshape(-1)[self._metal] <= self._solid_j_per_m3
        self._remelted |= self._was_solid & ~solid
        self._was_solid = solid
        if self._check:
            temperature = new.temperature_k[self._inside]
            beyond = max(
                self._low_k - float(temperature.min()), float(temperature.max()) - self._high_k
            )
            self._beyond_k = max(self._beyond_k, beyond)
            stored = (new.enthalpy_j_per_m3[self._inside] - self._start).sum() * self._volume_m3
            self._open_j = max(self._open_j, abs(float(stored) - self._entered_j))
        return heat_j

    def findings(self) -> dict[str, float]:
        """The excess over the range of the run, the largest open balance, cells that melt again."""
        return {
            "beyond_k": self._beyond_k,
            "largest_open_j": self._open_j,
            "remelted": float(np.count_nonzero(self._remelted)),
        }


# --- the study --------------------------------------------------------------------------------

RULES: dict[str, tuple[LevelRule, Interface]] = {
    "held": (LevelRule(), "held"),
    "live": (LevelRule(), "live"),
    "held, 1 layer": (LevelRule(near_layers=1), "held"),
    "held, 2 layers": (LevelRule(near_layers=2), "held"),
    "live, 1 layer": (LevelRule(near_layers=1), "live"),
    "live, 2 layers": (LevelRule(near_layers=2), "live"),
    "live, graded": (LevelRule(graded=True), "live"),
    "live, mold factor / 2": (LevelRule(mold_share=2.0), "live"),
    "live, mold factor / 4": (LevelRule(mold_share=4.0), "live"),
    "predicted": (LevelRule(), "predicted"),
}
"""The schemes that are compared."""


def scratch() -> Path:
    """Where references are kept between two calls of this tool."""
    folder = Path(os.environ.get("SOLID_SPEED_SCRATCH", tempfile.gettempdir())) / "solid_speed"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def reference(case: Case, factor: float) -> Outcome:
    """The present solver with a safety factor, from the scratch directory if it is there."""
    name = f"ref_{case.name.replace(' ', '_')}_{case.voxel_m * 1000:g}mm_{factor:g}.npz"
    path = scratch() / name
    if path.exists():
        found: Outcome = Outcome.load(path)
        return found
    made: Outcome = run_case(case, NativeUpdateStep, safety_factor=factor)
    made.save(path)
    return made


def first_seconds_k(ours: Outcome, theirs: Outcome, until_s: float = 10.0) -> dict[str, float]:
    """Largest difference of each curve up to ``until_s``, at the times of ``ours``.

    Only times at which ``ours`` has a value count: between them a curve is not known, and the
    straight line between two values would add an error of its own.
    """
    at = ours.curve_time_s[ours.curve_time_s <= until_s]
    return {
        name: float(np.max(np.abs(curve[: at.size] - np.interp(at, theirs.curve_time_s, other))))
        for name, curve in ours.curves_k.items()
        for other in [theirs.curves_k[name]]
    }


def sizes(ours: Outcome, exact: Outcome) -> list[float]:
    """The errors of ``ours`` that the tables show, in percent and kelvin."""
    found = compare(ours, exact)
    curves, early = found["curves_max_k"], first_seconds_k(ours, exact)
    metal = ("riser", "boss", "rib", "plate")
    sand = [name for name in curves if name not in metal]
    solid, niyama, gradient = found["solid_time"], found["niyama"], found["gradient"]
    return [
        100 * found["last_solid_error"],
        100 * solid["mean"],
        100 * solid["p99_abs"],
        100 * solid["max_abs"],
        100 * gradient["p99_abs"],
        100 * niyama["median_abs"],
        100 * niyama["p99_abs"],
        max(curves[name] for name in metal),
        max(curves[name] for name in sand),
        max(early[name] for name in sand),
    ]


COLUMNS = (
    "last solid %|cell time mean %|p99 %|max %|gradient p99 %|Niyama median %|Niyama p99 %|"
    "metal curve K|sand curve K|sand, first 10 s K"
)


def accuracy(cases: Sequence[Case], names: Sequence[str], factor: float) -> None:
    """Errors of the present solver and of the local steps against small steps."""
    for case in cases:
        exact = reference(case, factor)
        present = reference(case, 0.5)
        cells = exact.extra["cells"]
        print(f"\n{case.name}, {case.voxel_m * 1000:g} mm, {cells} cells, errors against the")
        print(f"present solver at a safety factor of {factor:g}: {exact.steps} steps\n")
        print(f"| scheme | work | {COLUMNS.replace('|', ' | ')} | balance | beyond K | regions |")
        print("|---|" + "---:|" * 14)
        row = " | ".join(f"{value:.3g}" for value in sizes(present, exact))
        regions = f"{len(present.isolated)} ({len(exact.isolated)})"
        print(f"| present, 0.5 | 1 | {row} | {present.heat_error:.0e} | | {regions} |")
        for name in names:
            rule, interface = RULES[name]
            ours = run_local(case, rule, interface=interface)
            row = " | ".join(f"{value:.3g}" for value in sizes(ours, exact))
            work = ours.extra["counts"][:, 0].sum() / (present.steps * cells)
            heat = ours.extra["largest_open_j"] / (0.0 + _latent_j(case))
            print(
                f"| {name} | {work:.3f} | {row} | {heat:.0e} | {ours.extra['beyond_k']:.1g} | "
                f"{len(ours.isolated)} |",
                flush=True,
            )


def _latent_j(case: Case) -> float:
    metal = metal_mask(problem_of(case))
    return float(np.count_nonzero(metal) * case.voxel_m**3 * 7000.0 * 250e3)


def counts(voxel_m: float) -> None:
    """The work of the levels per cell and per block, over the work of the present scheme."""
    print("| case | per cell | 1 layer | 2 layers | graded | live: T(H) again | blocks of 4 | 8 |")
    print("|---|" + "---:|" * 7)
    for case in variants(voxel_m):
        problem = problem_of(case)
        inside = problem.material_ids != 0
        row = []
        for rule in (
            LevelRule(),
            LevelRule(near_layers=1),
            LevelRule(near_layers=2),
            LevelRule(graded=True),
            LevelRule(block=4),
            LevelRule(block=8),
        ):
            levels, _, _ = make_levels(problem, rule)
            row.append(float(np.mean(2.0 ** -levels[inside].astype(np.float64))))
            if rule == LevelRule():
                again = refresh_share(levels, inside)
        cells = (*row[:4], again, *row[4:])
        print(f"| {case.name} | " + " | ".join(f"{value:.4f}" for value in cells) + " |")


def refresh_share(levels: LevelArray, inside: NDArray[np.bool_]) -> float:
    """Temperatures that ``live`` finds again, per cell and tick."""
    finest = np.where(inside, levels, MAX_LEVELS).astype(np.int64)
    near = finest.copy()
    for axis in AXES:
        for one, other in ((lower_cells, upper_cells), (upper_cells, lower_cells)):
            near[one(axis)] = np.minimum(near[one(axis)], finest[other(axis)])
    beside = inside & (near < finest)
    share = 2.0 ** -near[beside].astype(np.float64) - 2.0 ** -finest[beside].astype(np.float64)
    return float(share.sum() / np.count_nonzero(inside))


def random_problem(rng: np.random.Generator) -> tuple[ConductionProblem, ThermalState]:
    """A block of random materials with random tables, contacts, outer faces and temperatures."""
    base = problem_of(Case("all", 0.004, chill="copper", sleeve=True, open_top=True, half=True))
    shape = tuple(int(n) for n in rng.integers(2, 8, 3))
    ids = rng.choice(5, size=shape, p=(0.1, 0.4, 0.3, 0.1, 0.1)).astype(np.uint8)
    ids[ids == 2] = 3
    ids[0, 0, 0] = 1
    if rng.random() < 0.5:  # layers instead of single cells
        ids = np.sort(ids, axis=int(rng.integers(3)))
    low_k, high_k = 300.0, 1800.0
    used = [int(n) for n in np.unique(ids) if n]
    tables = {}
    for n in used:
        points = np.concatenate([[low_k], np.sort(rng.uniform(low_k, high_k, 3)), [high_k]])
        scale = {1: 30.0, 3: 0.8, 4: 350.0}[n]
        tables[n] = replace(
            base.conductivity_tables[n],
            temperature_k=points,
            conductivity_w_per_m_k=scale * rng.uniform(0.2, 3.0, 5),
        )
    contact = base.contact_resistance_m2_k_per_w.copy()
    contact[1:, 1:] = np.where(
        np.isfinite(contact[1:, 1:]) & (contact[1:, 1:] > 0), 10.0 ** rng.uniform(-5, -2), 0.0
    )
    outer = []
    for faces in base.outer_faces[:1]:
        flat = ids.reshape(-1)
        top = np.arange(flat.size).reshape(shape)[:, :, -1].reshape(-1)
        cells = top[flat[top] != 0].astype(np.intp)
        temperature_k = float(rng.choice([low_k, high_k]))
        if cells.size:
            outer.append(
                replace(
                    faces, cells=cells, axis=2, temperature_k=temperature_k,
                    resistance_m2_k_per_w=float(rng.choice([0.0, 1e-3])),
                )
            )  # fmt: skip
    problem = replace(
        base,
        material_ids=ids,
        enthalpy_tables={n: base.enthalpy_tables[n] for n in used},
        conductivity_tables=tables,
        contact_resistance_m2_k_per_w=contact,
        outer_faces=tuple(outer),
        temperature_range_k=(low_k, high_k),
    )
    temperature = rng.uniform(low_k, high_k, shape)
    extreme = rng.random(shape) < 0.6
    temperature[extreme] = rng.choice([low_k, high_k], size=int(extreme.sum()))
    temperature[ids == 0] = 0.0
    enthalpy = problem.per_cell(
        lambda n, cells: problem.enthalpy_tables[n].enthalpy_j_per_m3(
            temperature.reshape(-1)[cells]
        )
    )
    return problem, ThermalState(enthalpy, problem.temperature_k(enthalpy))


def random_study(problems: int, seed: int = 0) -> None:
    """The maximum principle and the balance on random problems with steps at the own limits."""
    print(
        "| what a cell shows | step over own limit | problems | outside its table | "
        "beyond the neighbors' range | by up to, K | largest open balance |"
    )
    print("|---|" + "---:|" * 6)
    for interface in INTERFACES:
        for factor in (0.5, 1.0, 1.2):
            rng = np.random.default_rng(seed)
            runs = [_random_run(rng, interface, factor) for _ in range(problems)]
            outside = sum(run[0] for run in runs)
            beyond = sum(run[1] > 1e-6 for run in runs)
            worst_k, worst_heat = max(run[1] for run in runs), max(run[2] for run in runs)
            print(
                f"| {interface} | {factor} | {problems} | {outside} | {beyond} | {worst_k:.2g} | "
                f"{worst_heat:.1e} |",
                flush=True,
            )


def _random_run(
    rng: np.random.Generator, interface: Interface, factor: float
) -> tuple[bool, float, float]:
    """Whether an enthalpy left its table, the excess over the range of the claim, the balance."""
    problem, start = random_problem(rng)
    limits = own_limits_s(problem)
    inside = problem.material_ids != 0
    tick_s = float(limits[inside].min())
    most = np.floor(np.log2(np.minimum(limits / tick_s, 2.0**6)) + 1e-12).astype(np.int64)
    # Any level up to the own limit has to work, whatever the neighbors have.
    lowered = np.maximum(most - rng.integers(0, 3, most.shape), 0)
    levels = np.where(rng.random(most.shape) < 0.7, most, lowered)
    step = LocalStep(problem, levels.astype(np.uint8), 0, interface=interface)
    old, new = start, ThermalState.empty(problem.shape)
    first = start.enthalpy_j_per_m3[inside].copy()
    entered_j = near_k = open_share = 0.0
    lengths = 2**levels
    # What the neighbors see of a cell, and the extremes of that in the running step of each cell.
    shown = low = high = old.temperature_k
    for tick in range(4 * int(lengths[inside].max())):
        fresh = tick % lengths == 0
        shown = (
            old.temperature_k.copy()
            if interface == "live"
            else np.where(fresh, old.temperature_k, shown)
        )
        now_low, now_high = _around(shown, inside, problem)
        low = np.where(fresh, now_low, np.minimum(low, now_low))
        high = np.where(fresh, now_high, np.maximum(high, now_high))
        try:
            entered_j += step.advance(old, new, factor * tick_s)
        except ValueError:
            return True, near_k, open_share
        at = new.temperature_k
        near_k = max(near_k, float(np.max((at - high)[inside])), float(np.max((low - at)[inside])))
        stored_j = (new.enthalpy_j_per_m3[inside] - first).sum() * problem.cell_volume_m3
        scale_j = np.abs(new.enthalpy_j_per_m3[inside]).sum() * problem.cell_volume_m3
        open_share = max(open_share, abs(float(stored_j) - entered_j) / float(scale_j))
        old, new = new, old
    return False, near_k, open_share


def _around(
    temperature: FloatArray,
    inside: NDArray[np.bool_],
    problem: ConductionProblem,
) -> tuple[FloatArray, FloatArray]:
    """The lowest and highest temperature of each cell, its neighbors and its outer faces."""
    result = []
    for sign in (1.0, -1.0):
        own = np.where(inside, sign * temperature, np.inf)
        least = own.copy()
        for axis in AXES:
            for one, other in ((lower_cells, upper_cells), (upper_cells, lower_cells)):
                least[one(axis)] = np.minimum(least[one(axis)], own[other(axis)])
        flat = least.reshape(-1)
        for faces in problem.outer_faces:
            flat[faces.cells] = np.minimum(flat[faces.cells], sign * faces.temperature_k)
        result.append(sign * least)
    return result[0], result[1]


def swing_study(problems: int, seed: int = 1) -> None:
    """Whether a pattern can change its sign: eigenvalues of a whole cycle, constant properties.

    One cycle maps the temperatures of a small random network of cells on new ones. By the maximum
    principle this matrix has no negative entry and its rows add up to 1.
    """
    print("\n| what a cell shows | safety factor | least entry | least eigenvalue | largest |")
    print("|---|---:|---:|---:|---:|")
    for live in (False, True):
        for factor in (0.5, 1.0):
            rng = np.random.default_rng(seed)
            entry = least = largest = 1.0
            for _ in range(problems):
                matrix = _cycle_matrix(rng, factor, live)
                values = np.linalg.eigvals(matrix)
                entry = min(entry, float(matrix.min()))
                least = min(least, float(values.real.min()))
                largest = max(largest, float(np.abs(values).max()))
            name = "live" if live else "held"
            print(f"| {name} | {factor} | {entry:.1g} | {least:.4f} | {largest:.12g} |")


def _cycle_matrix(rng: np.random.Generator, factor: float, live: bool) -> FloatArray:
    """The map of the temperatures over one cycle of the coarsest cell of a random network."""
    cells = int(rng.integers(3, 9))
    conductance = np.zeros((cells, cells))
    for i in range(cells - 1):
        conductance[i, i + 1] = 10.0 ** rng.uniform(-2, 1)
        if i + 2 < cells and rng.random() < 0.3:
            conductance[i, i + 2] = 10.0 ** rng.uniform(-2, 1)
    capacity = 10.0 ** rng.uniform(-1, 1, cells)
    limit = capacity / (conductance + conductance.T).sum(axis=0)
    tick = factor * limit.min()
    level = np.minimum(np.floor(np.log2(limit / limit.min()) + 1e-12), 5).astype(np.int64)
    state = np.eye(cells)  # as of now, a row for each cell
    shown = state.copy()
    flow: dict[tuple[int, int], FloatArray] = {}
    for at in range(2 ** int(level.max())):
        for i, j in np.argwhere(conductance > 0.0):
            if at % 2 ** min(level[i], level[j]) == 0:
                flow[i, j] = conductance[i, j] * (shown[j] - shown[i])
        for (i, j), rate in flow.items():
            state[i] += tick * rate / capacity[i]
            state[j] -= tick * rate / capacity[j]
        for i in range(cells):
            if live or (at + 1) % 2 ** level[i] == 0:
                shown[i] = state[i]
    return state


def checks(case: Case) -> None:
    """What must hold bit for bit, and the balance in the middle of a cycle."""
    present, zero = run_case(case), run_local(case, LevelRule(top=0))
    print(f"{case.name}: all levels 0 give the bits of the present step:", _same(present, zero))
    one = run_local(case, LevelRule(graded=True))
    remelted = [int(run.extra["remelted"]) for run in (zero, one)]
    print(f"  cells that melt again: {remelted[0]} at present, {remelted[1]} with local steps")
    views: tuple[tuple[int, View], ...] = ((3, "live"), (2, "held"))
    for threads, view in views:
        other = run_local(case, LevelRule(graded=True), view=view, threads=threads)
        print(f"  {threads} threads, view {view}: metal and curves have the same bits:", end=" ")
        print(_same(one, other))

    problem = problem_of(case)
    setup = set_up_run(make_domain(case), make_materials(case), FILL, make_outer(case))
    levels, caller, tick_s = make_levels(problem, LevelRule(graded=True))
    step = LocalStep(problem, levels, caller, view="held")
    old = ThermalState(
        problem.per_cell(lambda n, _: setup.initial_enthalpy_j_per_m3[n]),
        problem.per_cell(lambda n, _: setup.initial_temperature_k[n]),
    )
    first = old.enthalpy_j_per_m3.copy()
    new, seen = ThermalState.empty(problem.shape), ThermalState.empty(problem.shape)
    entered_j = 0.0
    print("  call | length | balance of what the caller holds | of the completed state")
    for call in range(1, 24):
        # A shorter step in the middle of a cycle brings all cells to the same time.
        share = 0.3 if call == 13 else 1.0
        entered_j += step.advance(old, new, 0.5 * share * tick_s * 2**caller)
        step.complete(seen)
        opens = [
            (float((state.enthalpy_j_per_m3 - first).sum()) * problem.cell_volume_m3 - entered_j)
            / _latent_j(case)
            for state in (new, seen)
        ]
        if call in (1, 5, 8, 12, 13, 14, 23):
            print(f"  {call:4d} | {share} | {opens[0]:.1e} | {opens[1]:.1e}")
        old, new = new, old


def _same(one: Outcome, other: Outcome) -> bool:
    names = ("solidification_time_s", "liquidus_time_s", "gradient_k_per_m", "niyama")
    return (
        all(np.array_equal(getattr(one, n), getattr(other, n), equal_nan=True) for n in names)
        and all(np.array_equal(one.curves_k[n], other.curves_k[n]) for n in one.curves_k)
        and one.isolated == other.isolated
    )


def plate(voxel_m: float, voxels: int, contact_w_per_m2_k: float) -> None:
    """Time errors on a plate against the one-dimensional solution on the same cells.

    The reference has the grid error of the solver but no time error, and shares no code with it.
    The steps are those of a three-dimensional casting: a cell in the middle of a plate has two
    faces that pass heat instead of six, so a third of the safety factor gives the same step.
    """
    half_m, sand_m = voxels * voxel_m, 0.040
    sand_cells = round(sand_m / voxel_m)
    ids = np.array([1] * voxels + [3] * sand_cells, dtype=np.uint8).reshape(1, 1, -1)
    domain = MaterialDomain(ids, (0.0, 0.0, 0.0), (voxel_m,) * 3, TABLE)
    planes = (Side.X_MIN, Side.X_MAX, Side.Y_MIN, Side.Y_MAX, Side.Z_MIN)
    materials = study.solver_materials(study.METAL, study.SAND, contact_w_per_m2_k)
    outer = OuterConditions({side: SymmetryPlane() for side in planes})
    setup = set_up_run(domain, materials, FILL, outer)
    problem = setup.problem
    case = radial.RadialCase("plate", half_m, sand_m, contact_w_per_m2_k, 1800.0, 300.0)
    edges = (
        radial.uniform_edges_m(0.0, half_m, voxels),
        radial.uniform_edges_m(half_m, half_m + sand_m, sand_cells),
    )
    centers_m = tuple((voxels + k + 0.5) * voxel_m for k in (-1, 0, 1, 2))
    solid_j_per_m3 = setup.metal_table.fully_solid_enthalpy_j_per_m3
    assert solid_j_per_m3 is not None

    print(f"\nplate of {2 * voxels} voxels of {1000 * voxel_m:g} mm, h = {contact_w_per_m2_k:g}\n")
    print(
        "| scheme | cell updates | last solid % | metal at the contact, K | sand cell 1, K | ",
        end="",
    )
    print("cell 2 | cell 3 | first 10 s: metal | cell 1 | cell 2 | cell 3 |")
    print("|---|" + "---:|" * 10)
    levels, caller, tick_s = make_levels(problem, LevelRule())
    schemes: list[tuple[str, Any, float]] = [
        (f"present, {0.5 * share:g}", NativeUpdateStep(problem), share) for share in (1.0, 0.5, 0.1)
    ]
    for name, (rule, interface) in RULES.items():
        levels, caller, _ = make_levels(problem, rule)
        assert caller == 0
        schemes.append((name, LocalStep(problem, levels, interface=interface), 1.0))
    for name, step, share in schemes:
        dt_s = 0.5 / 3.0 * tick_s * share
        initial = setup.initial_enthalpy_j_per_m3
        old = ThermalState(
            problem.per_cell(lambda n, _, start=initial: start[n]),  # type: ignore[misc]
            problem.per_cell(lambda n, _: setup.initial_temperature_k[n]),
        )
        new, solid_s = ThermalState.empty(problem.shape), 0.0
        times: list[float] = []
        curves: list[FloatArray] = []
        while solid_s == 0.0:
            step.advance(old, new, dt_s)
            before = float(old.enthalpy_j_per_m3[0, 0, 0])
            after = float(new.enthalpy_j_per_m3[0, 0, 0])
            if after <= solid_j_per_m3:
                solid_s = dt_s * (len(times) + (before - solid_j_per_m3) / (before - after))
            times.append(dt_s * (len(times) + 1))
            curves.append(new.temperature_k[0, 0, voxels - 1 : voxels + 3].copy())
            old, new = new, old
        exact = radial.solve(
            case, study.METAL, study.SAND, *edges, end_time_s=1e4, probes_m=centers_m,
            output_times_s=times, relative_tolerance=1e-8,
        )  # fmt: skip
        error = np.abs(np.array(curves)[: exact.time_s.size] - exact.temperature_k)
        early = error[exact.time_s <= 10.0].max(axis=0)
        updates = len(times) * ids.size
        if isinstance(step, LocalStep):
            updates = int(step.counts()[:, 0].sum())
        row = [100 * (solid_s / exact.solidification_time_s - 1), *error.max(axis=0), *early]
        print(f"| {name} | {updates} | " + " | ".join(f"{value:.3g}" for value in row) + " |")


class _ActualLimits:
    """Observer that counts the work if each cell stepped by its actual state (upper bound)."""

    name = "actual limits"

    def __init__(self, problem: ConductionProblem, every_s: float) -> None:
        self._problem, self._every_s, self._next_s = problem, every_s, 0.0
        self._inside = problem.material_ids != 0
        self._metal = metal_mask(problem)
        self._tick_s = float(own_limits_s(problem).min())
        self._static, _, _ = make_levels(problem, LevelRule())
        self.rows: list[list[float]] = []

    def start(self, run: Any) -> None:
        self._table = run.metal_table

    def observe(self, step: Any) -> None:
        if step.end_s < self._next_s:
            return
        self._next_s += self._every_s
        solid = self._metal & (
            step.new.enthalpy_j_per_m3 <= self._table.fully_solid_enthalpy_j_per_m3
        )
        static = 2.0 ** -self._static.astype(np.float64)
        row = [step.end_s, float(solid.sum() / self._metal.sum()), float(static.mean())]
        for rings in (1, 3):
            ratio = self._limits_s(step.new, rings) / self._tick_s
            level = np.floor(np.log2(np.clip(ratio, 1.0, 2.0**6)))
            own = np.minimum(2.0**-level, static)
            only_solid = np.where(solid, own, static)
            only_metal = np.where(self._metal, own, static)
            row += [float(only_solid.mean()), float(only_metal.mean()), float(own.mean())]
        row.append(self._metal_growth(step.new))
        self.rows.append(row)

    def _metal_growth(self, state: ThermalState) -> float:
        """The smallest metal limit with the bounds of the metal temperatures now, over the static.

        The bounds of the run start at the temperature of the cold mold, where this alloy conducts
        best and stores least. No metal cell gets there while the casting freezes.
        """
        problem = self._problem
        low_k = float(state.temperature_k[self._metal].min())
        high_k = problem.temperature_range_k[1]
        number = int(problem.material_ids[self._metal][0])
        table, curve = problem.enthalpy_tables[number], problem.conductivity_tables[number]
        limits = []
        for from_k in (low_k, problem.temperature_range_k[0]):
            capacity = table.minimum_heat_capacity_j_per_m3_k(from_k, high_k)
            limits.append(capacity / curve.maximum_w_per_m_k(from_k, high_k))
        return limits[0] / limits[1]

    def _limits_s(self, state: ThermalState, rings: int) -> FloatArray:
        """The longest step of each cell that cannot leave the range of the cells around it."""
        problem = self._problem
        low = high = state.temperature_k
        for _ in range(rings):
            low, high = (
                _around(low, self._inside, problem)[0],
                _around(high, self._inside, problem)[1],
            )
        conductivity = np.zeros(problem.shape)
        takes = np.full(problem.shape, np.inf)
        gives = np.full(problem.shape, np.inf)
        for n, table in problem.enthalpy_tables.items():
            cells = problem.material_ids == n
            curve = problem.conductivity_tables[n]
            lo, hi, at = low[cells], high[cells], state.temperature_k[cells]
            most = np.maximum(curve.at(lo), curve.at(hi))
            for t, k in zip(curve.temperature_k, curve.conductivity_w_per_m_k, strict=True):
                most = np.where((lo < t) & (t < hi), np.maximum(most, k), most)
            conductivity[cells] = most
            h = state.enthalpy_j_per_m3[cells]
            with np.errstate(divide="ignore", invalid="ignore"):
                up = (table.enthalpy_j_per_m3(hi) - h) / (hi - at)
                down = (h - table.enthalpy_j_per_m3(lo)) / (at - lo)
            # Within 1e-3 K nothing can be said, and nothing happens.
            takes[cells] = np.where(hi - at > 1e-3, up, np.inf)
            gives[cells] = np.where(at - lo > 1e-3, down, np.inf)
        total = _sum_over_faces(problem, conductivity)
        with np.errstate(divide="ignore"):
            limit: FloatArray = (
                problem.cell_volume_m3 * np.minimum(takes, gives) / np.maximum(total, 1e-300)
            )
        return limit

    def finish(self) -> Any:
        from mrfoundry.solid import ObserverReport

        return ObserverReport()


def dynamic(case: Case) -> None:
    """Prints what steps by the actual state would save, counted along a run of the present step."""
    from mrfoundry.solid import RunSettings, simulate_solidification

    seen = _ActualLimits(problem_of(case), 10.0)
    simulate_solidification(
        make_domain(case),
        make_materials(case),
        initial=FILL,
        settings=RunSettings(1e4, stop_when_solid=True),
        outer=make_outer(case),
        observers=[seen],
        update_step=NativeUpdateStep,
    )
    print(
        f"\n{case.name}: work per tick over the present; range from the cells within 1 or 3 rings\n"
    )
    print("| t, s | solid | static | solid metal, 1 | metal, 1 | all, 1 ", end="")
    print("| solid metal, 3 | metal, 3 | all, 3 | metal limit now |")
    print("|" + "---:|" * 10)
    for row in seen.rows:
        print(f"| {row[0]:.0f} | " + " | ".join(f"{value:.3f}" for value in row[1:]) + " |")
    mean = np.mean(np.array(seen.rows)[:, 1:], axis=0)
    print("| mean | " + " | ".join(f"{value:.3f}" for value in mean) + " |")


def speed(case: Case, threads: int, cycles: int) -> None:
    """Rough times of the steps alone, over whole cycles of the coarsest level."""
    problem = problem_of(case)
    inside = np.count_nonzero(problem.material_ids)
    levels, caller, tick_s = make_levels(problem, LevelRule())
    ticks = cycles * 2 ** int(levels.max())
    zeros = np.zeros_like(levels)
    schemes: list[tuple[str, Callable[[], Any], int]] = [
        ("present", lambda: NativeUpdateStep(problem, threads=threads), 0),
        ("this kernel, all levels 0", lambda: LocalStep(problem, zeros, threads=threads), 0),
    ]
    for name in ("held", "live", "live, graded"):
        rule, interface = RULES[name]
        local, _, _ = make_levels(problem, rule)
        built = partial(LocalStep, problem, local, caller, interface=interface, view="held")
        schemes.append((f"local, {name}", partial(built, threads=threads), caller))
    base = 0.0
    # On one thread the time of the processor, which other programs disturb less.
    clock = time.process_time if threads == 1 else time.perf_counter
    print(f"{case.name}, {inside} cells, {threads} threads, {ticks} ticks")
    print("| step | ms per tick | ns per cell and tick | ns per cell update | over the present |")
    print("|---|---:|---:|---:|---:|")
    for name, make, level in schemes:
        step = make()
        old = ThermalState(
            problem.per_cell(
                lambda n, _: float(
                    problem.enthalpy_tables[n].enthalpy_j_per_m3(1800.0 if n in (1, 2) else 300.0)
                )
            ),
            problem.per_cell(lambda n, _: 1800.0 if n in (1, 2) else 300.0),
        )
        new = ThermalState.empty(problem.shape)
        dt_s = 0.5 * tick_s * 2**level
        # The first calls build everything up and write whole states.
        for _ in range(2):
            step.advance(old, new, dt_s)
            old, new = new, old
        before = step.counts()[:, 0].sum() if isinstance(step, LocalStep) else 0
        start = clock()
        for _ in range(ticks >> level):
            step.advance(old, new, dt_s)
            old, new = new, old
        spent_s = clock() - start
        updates = inside * ticks
        if isinstance(step, LocalStep):
            updates = step.counts()[:, 0].sum() - before
        base = base or spent_s
        print(
            f"| {name} | {1e3 * spent_s / ticks:.3g} | {1e9 * spent_s / ticks / inside:.3g} | "
            f"{1e9 * spent_s / updates:.3g} | {spent_s / base:.3f} |",
            flush=True,
        )


PARTS = ("checks", "counts", "accuracy", "random", "plate", "dynamic", "speed")


def main() -> int:
    """Run one part of the study."""
    parser = argparse.ArgumentParser(description="Local time steps: see the module docstring.")
    parser.add_argument("part", choices=PARTS)
    parser.add_argument("--voxel-mm", type=float, default=4.0)
    parser.add_argument("--case", action="append", help="name of a case; all without it")
    parser.add_argument("--scheme", action="append", help=f"one of {list(RULES)}")
    parser.add_argument("--reference", type=float, default=0.05, help="its safety factor")
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--cycles", type=int, default=4)
    parser.add_argument("--problems", type=int, default=300)
    args = parser.parse_args()
    voxel_m = args.voxel_mm / 1000.0
    cases = [c for c in variants(voxel_m) if not args.case or c.name in args.case]
    if args.part == "counts":
        counts(voxel_m)
    elif args.part == "accuracy":
        accuracy(cases, args.scheme or list(RULES), args.reference)
    elif args.part == "random":
        random_study(args.problems)
        swing_study(args.problems)
    elif args.part == "plate":
        for contact_w_per_m2_k in (800.0, 3000.0):
            plate(voxel_m, round(0.008 / voxel_m), contact_w_per_m2_k)
    for case in cases:
        if args.part == "dynamic":
            dynamic(case)
        elif args.part == "checks":
            checks(case)
        elif args.part == "speed":
            speed(case, args.threads, args.cycles)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
