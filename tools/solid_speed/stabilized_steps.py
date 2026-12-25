"""Stabilized explicit steps (super time steps): prototype d2 of the solver speed study.

The unknown is the enthalpy ``H`` of the cells, the operator is the one of the present solver,
``L(H) = (sum over faces of K * (T_N - T_P)) / V`` with ``T = T(H)``. Methods of this kind are known
as super time stepping and as Runge-Kutta-Chebyshev, -Legendre or -Gegenbauer methods
(TODO(source): nobody has read a source for this study). Everything below is derived here.

The scheme
----------

``h = f * dt_max`` is an ordinary explicit step, ``dt_max`` the limit of ``conduction.step_limit``
and ``f <= 1``. A super step takes ``s`` stages from ``Y_0 = H``::

    Y_1 = Y_0 + h * L(Y_0)
    Y_j = Y_(j-1) + m_j * (Y_(j-1) - Y_(j-2)) + (1 + m_j) * h * L(Y_(j-1))
    m_j = (j - 1) / (j + 2 * a - 1)

That is the present step with a momentum. ``a`` is a free number: 0 gives Chebyshev polynomials,
1/2 Legendre polynomials, any other the Gegenbauer (ultraspherical) polynomials.

*Linear case.* Let ``L(H) = M * H`` with real eigenvalues ``-g <= 0``. In the direction of one
eigenvector ``Y_j = R_j(z) * Y_0`` with ``z = -h * g``, and the scheme reads ``R_j = (1 + m_j) *
(1 + z) * R_(j-1) - m_j * R_(j-2)``, ``R_0 = 1``, ``R_1 = 1 + z``. This is the three-term recurrence
of the Gegenbauer polynomials divided by their value at 1, so ``R_j(z) = G_j(1 + z)``.

*Stability.* ``|G_j(x)| <= 1`` for ``-1 <= x <= 1`` when ``a >= 0``. Gershgorin's theorem gives
``g <= 2 / dt_max`` (each column of ``M`` has minus the sum of the conductances of its cell over
``V * C`` on the diagonal, and the same sum beside it). So ``x = 1 - h * g >= 1 - 2 * f >= -1``:
**stable for every number of stages, for every f <= 1**.

*Time.* ``R_j`` must be ``1 + t_j * (-g) + ...`` for a state at the time ``t_j``. The slope of
``G_j`` at 1 is ``j * (j + 2 * a) / (2 * a + 1)`` (from the differential equation of the polynomials
at 1), so::

    t_j = h * j * (j + 2 * a) / (2 * a + 1)

It grows with ``j**2``. ``h`` and ``m_j`` do not depend on ``s``: **every stage is itself a complete
super step** of ``j`` stages, a valid state at the time ``t_j``. So a super step can stop at any
stage, the solver can take each stage as one step from ``t_(j-1)`` to ``t_j``, and crossing times
and curves are read between stages, not across the super step.

*Accuracy.* First order. The second derivative of ``G_j`` at 1 gives ``R_s - exp`` as
``-(g * t_s)**2 / (2 * a + 3)`` for large ``s``. One explicit step of the length ``t_s`` has
``-(g * t_s)**2 / 2``. So a super step has the time error of explicit steps of ``2 / (2 * a + 3)``
of its length: a half for Legendre, a quarter for ``a = 5/2``.

The maximum principle
---------------------

*In general it cannot hold.* Let ``B`` be the matrix of an ordinary step of the length ``dt_max``.
Its entries are not negative, and ``1 + h * M = (1 - f) + f * B``. In a network without short loops
whose cells have very many neighbors, the weight with which a cell at the distance ``k`` enters has
the sign of the ``k``-th derivative of ``G_s`` at ``1 - f``. So none of them may be negative. Then
``G_s(x) = sum of c_k * (x - 1 + f)**k`` with ``c_k >= 0``. Its value at 1 is 1, so
``sum of c_k * f**k = 1``, and its slope there, ``sum of k * c_k * f**(k - 1)``, is at most
``s / f``. The super step is then no longer than ``s * dt_max``. A method that kept
the principle for every network would gain nothing.

*On a uniform grid it holds, with the right polynomial.* Take equal cells of one material in ``D``
dimensions and a wave with the phases ``p_1 .. p_D``. Then ``x = 1 - f + f / D * sum(cos p_i)``.
That is the scalar product of the unit vectors ``u(p)`` and ``u(0)`` in ``n = 2 * D + 1``
dimensions, with ``u(p) = (sqrt(1 - f), sqrt(f / D) * (cos p_1, sin p_1), ...)``. Gegenbauer
polynomials with ``a = n / 2 - 1`` are positive definite functions of the scalar product on the
unit sphere of ``n`` dimensions (their addition theorem; TODO(source)). So the Fourier coefficients
of ``G_s(x(p))``, which are the weights with which the old values enter a new one, are **not
negative**::

    a = D - 1/2:    1/2 (Legendre) in 1D, 3/2 in 2D, 5/2 in 3D

They add up to 1, so a new value is a mean of old ones: the maximum principle, for every ``s`` and
every ``f <= 1``. In 3D ``t_s = h * s * (s + 5) / 6``. Legendre in 3D does not have it (``check``
prints both). Contacts, changing properties and latent heat are outside this argument.

*The guard.* What remains is caught: if a stage leaves the range of the initial and outer
temperatures anywhere, it is thrown away and a new super step starts **from the stage before it**,
which is a valid state inside the range. Its first stage is an ordinary explicit step, which the
proof of the present solver keeps inside. So the bounds of the present solver hold without
exception, and a violation costs one stage. Nothing has to be kept for it.

What is conserved
-----------------

``Y_j - Y_0`` is a sum of terms ``h * L(Y_i)`` with fixed factors, and in each of them the heat
through an inner face leaves one cell and enters the other. The heat through the outer faces goes
through the same recurrence as the cells. So the balance closes to rounding at every stage, latent
heat included. Written as above, a cell without any heat flow does not change by a single bit.

Which super steps are taken
---------------------------

:class:`Policy`: the length of a super step is at most ``growth`` times the time since pouring, and
at most ``max_stages`` stages. After a contact with a jump the solution changes over the time that
has passed, so a share of it is the natural step.

For comparison ``Scheme`` also makes damped Chebyshev polynomials and schemes of second order, with
``Y_0`` and ``L(Y_0)`` in every stage: ``R_j = 1 + b_j * (Q_j(w0 + w1 * z) - Q_j(w0))`` with
``b_j = Q_j'' / Q_j'**2`` and ``w1 = Q_s' / Q_s''``, all at ``w0``. Then ``R_j`` has the first
derivative ``c_j = w1 * Q_j'' / Q_j'`` and the second ``c_j**2`` at 0, which is second
order at the time ``c_j``.

Usage::

    uv run --no-sync python tools/solid_speed/stabilized_steps.py check
    uv run --no-sync python tools/solid_speed/stabilized_steps.py run --voxel-mm 4 --growth 0.05
    uv run --no-sync python tools/solid_speed/stabilized_steps.py bench --voxel-mm 2 --threads 4
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import math
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import cache, cached_property, partial
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cases import (  # type: ignore[import-not-found]
    FILL,
    Case,
    make_domain,
    make_materials,
    make_outer,
    study,
    variants,
)
from outcome import Outcome, compare, run_case  # type: ignore[import-not-found]

from mrfoundry.solid import ConductionProblem, NativeUpdateStep, ThermalState, solver
from mrfoundry.solid.conduction import step_limit
from mrfoundry.solid.run_setup import set_up_run

type FloatArray = NDArray[np.float64]

SCRATCH = Path(os.environ.get("SOLID_SPEED_SCRATCH", tempfile.gettempdir()))
"""Where the compiled stage and the reference runs go."""

POSITIVE_3D = 2.5
"""The number ``a`` whose polynomials keep the maximum principle on a uniform 3D grid."""

START_GROWTH = 0.1
"""Growth of the ordinary steps in the first moments, see :attr:`Policy.start`."""

COMPILER = ("g++", "-O3", "-std=c++20", "-ffp-contract=off", "-pthread", "-shared", "-fPIC")


# --- the polynomials ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Stage:
    """Coefficients of one stage, steps in units of ``dt_max``; ``time`` is that of its state."""

    momentum: float
    back: float
    step: float
    step_start: float
    time: float


@dataclass(frozen=True)
class Scheme:
    """A family of stabilized steps.

    Attributes:
        order: 1 or 2, order of accuracy in time.
        a: the number of the Gegenbauer polynomials; 0 Chebyshev, 1/2 Legendre.
        damping: ``w0 = 1 + damping / s**2``; Chebyshev polynomials need it.
        factor: ``f``, the share of the step limit that a stage uses.
    """

    order: int = 1
    a: float = POSITIVE_3D
    damping: float = 0.0
    factor: float = 1.0

    def polynomials(self, x: Any, stages: int) -> list[tuple[Any, Any, Any]]:
        """``Q_j`` with ``Q_j(1) = 1`` and two derivatives at ``x``, for j up to ``stages``."""
        one, zero = np.ones_like(x), np.zeros_like(x)
        found = [(one, zero, zero), (x * one, one, zero)]
        for j in range(2, stages + 1):
            up, down = self._recurrence(j)
            (p, p1, p2), (q, q1, q2) = found[-1], found[-2]
            found.append(
                (
                    up * x * p - down * q,
                    up * (p + x * p1) - down * q1,
                    up * (2.0 * p1 + x * p2) - down * q2,
                )
            )
        return found[: stages + 1]

    def _recurrence(self, j: int) -> tuple[float, float]:
        if j == 1:
            return 1.0, 0.0
        below = j + 2.0 * self.a - 1.0
        return 2.0 * (j + self.a - 1.0) / below, (j - 1.0) / below

    @cache  # noqa: B019 - a few small objects for the life of the tool
    def stages(self, count: int) -> tuple[Stage, ...]:
        """The coefficients of a super step of ``count`` stages."""
        if count == 1:
            return (Stage(0.0, 0.0, self.factor, 0.0, self.factor),)
        w0 = 1.0 + self.damping / count**2
        q = [tuple(float(v) for v in at) for at in self.polynomials(np.float64(w0), count)]
        if self.order == 1:
            w1 = q[count][0] / q[count][1]
            b = [1.0 / value for value, _, _ in q]
        else:
            w1 = q[count][1] / q[count][2]
            b = [0.0, 0.0] + [second / first**2 for _, first, second in q[2:]]
            b[0] = b[1] = b[2]
        rest = [1.0 - b_j * value for b_j, (value, _, _) in zip(b, q, strict=True)]
        length = self.factor * (1.0 + w0) / (2.0 * w1)  # the super step over dt_max
        found = []
        for j in range(1, count + 1):
            up, down = self._recurrence(j)
            step = b[j] * up / b[j - 1] * w1 * length
            nu = 0.0 if j == 1 else -b[j] * down / b[j - 2]
            back = 1.0 - b[j] * up * w0 / b[j - 1] - nu
            start = -rest[j - 1] * step
            if self.order == 1 or j == 1:  # exactly zero but for rounding
                back, start = 0.0, 0.0
            step = b[1] * w1 * length if j == 1 and self.order == 2 else step
            found.append(Stage(-nu, back, step, start, w1 * b[j] * q[j][1] * length))
        return tuple(found)

    def length(self, count: int) -> float:
        """Length of a super step over ``dt_max``."""
        return self.stages(count)[-1].time

    def amplification(self, z: FloatArray, count: int) -> FloatArray:
        """``R_s`` for ``dt_max * (-g) = z``, by running the stages (not the closed form)."""
        before, now = np.ones_like(z), np.ones_like(z)
        for number, stage in enumerate(self.stages(count)):
            new = (
                now
                + stage.momentum * (now - before)
                + stage.back * (1.0 - now)
                + stage.step * z * now
                + stage.step_start * z
            )
            before, now = (now if number else before), new
        return now


# --- the stage in C++ --------------------------------------------------------------------------


@cache
def _library() -> ctypes.CDLL:
    source = Path(__file__).with_name("stabilized_stage.cpp")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    target = SCRATCH / f"stabilized_stage_{digest}.so"
    if not target.exists():
        partial = target.with_suffix(f".{os.getpid()}")
        subprocess.run([*COMPILER, str(source), "-o", str(partial)], check=True)
        partial.replace(target)
    library = ctypes.CDLL(str(target))
    library.stage_new.restype = ctypes.c_void_p
    library.stage_run.restype = ctypes.c_int64
    return library


def _pointer(array: NDArray[Any] | None) -> ctypes.c_void_p:
    return ctypes.c_void_p(None if array is None else array.ctypes.data)


@dataclass
class Counts:
    """What a run did."""

    stages: int = 0
    super_steps: int = 0
    longest: int = 0
    rejected: list[tuple[float, int, float, float]] = field(default_factory=list)
    """Time, stage, and how far in K the stage was below and above the range."""
    below_k: float = 0.0
    above_k: float = 0.0
    wall_s: float = 0.0


class StageCore:
    """The operator of a problem in C++, one stage at a time."""

    name = "tools/solid_speed/stabilized_steps.py"

    def __init__(self, problem: ConductionProblem, threads: int = 1) -> None:
        self.problem = problem
        self.limit_s = step_limit(problem).time_step_s
        self.threads = threads
        self.counts = Counts()
        self._heat_j = 0.0
        self._ids = np.ascontiguousarray(problem.material_ids)
        self._report = np.zeros(3)
        library = self._run = _library()
        contact = np.ascontiguousarray(problem.contact_resistance_m2_k_per_w, dtype=np.float64)
        shape = np.array(problem.shape, dtype=np.uint64)
        spacing = np.array(problem.spacing_m)
        self._core = ctypes.c_void_p(
            library.stage_new(
                _pointer(shape),
                _pointer(self._ids),
                _pointer(spacing),
                _pointer(contact),
                ctypes.c_uint64(contact.shape[0]),
            )
        )
        for number, table in problem.enthalpy_tables.items():
            rounding = table.enthalpy_rounding_j_per_m3
            low, high = table.enthalpy_j_per_m3(np.array(problem.temperature_range_k))
            curve = problem.conductivity_tables[number]
            arrays = [
                np.ascontiguousarray(values, dtype=np.float64)
                for values in (
                    table.node_temperature_k,
                    table.node_enthalpy_j_per_m3,
                    table._linear_j_per_m3,
                    table._quadratic_j_per_m3,
                    curve.temperature_k,
                    curve.conductivity_w_per_m_k,
                )
            ]
            library.stage_material(
                self._core,
                ctypes.c_uint64(number),
                ctypes.c_uint64(arrays[0].size),
                *(_pointer(values) for values in arrays[:4]),
                ctypes.c_double(float(low) - rounding),
                ctypes.c_double(float(high) + rounding),
                ctypes.c_uint64(arrays[4].size),
                *(_pointer(values) for values in arrays[4:]),
            )
        for faces in problem.outer_faces:
            cells = np.ascontiguousarray(faces.cells, dtype=np.int64)
            library.stage_outer(
                self._core,
                ctypes.c_uint64(cells.size),
                _pointer(cells),
                ctypes.c_uint64(faces.axis),
                ctypes.c_double(faces.temperature_k),
                ctypes.c_double(faces.resistance_m2_k_per_w),
            )

    def __del__(self) -> None:
        self._run.stage_delete(self._core)

    @cached_property
    def rate_start(self) -> FloatArray:
        """``V * L(Y_0)``, needed by a scheme of second order only."""
        return np.zeros(self.problem.shape)

    @cached_property
    def start(self) -> FloatArray:
        """``Y_0``, needed by a scheme of second order only."""
        return np.zeros(self.problem.shape)

    def stage(
        self, old: ThermalState, new: ThermalState, stage: Stage, *, first: bool, order: int
    ) -> tuple[int, float]:
        """One stage from ``old``; ``new`` holds the state before ``old`` and takes the result.

        Returns the number of cells outside the range, and the heat rate through the outer faces.
        """
        second = order == 2
        if second and first:
            self.start[...] = old.enthalpy_j_per_m3
        began = time.perf_counter()
        outside = self._run.stage_run(
            self._core,
            _pointer(old.enthalpy_j_per_m3),
            _pointer(old.temperature_k),
            _pointer(self.start if second else old.enthalpy_j_per_m3),
            _pointer(self.rate_start if second else None),
            _pointer(new.enthalpy_j_per_m3),
            _pointer(new.temperature_k),
            ctypes.c_int(first),
            ctypes.c_double(stage.momentum),
            ctypes.c_double(stage.back),
            ctypes.c_double(stage.step * self.limit_s),
            ctypes.c_double(stage.step_start * self.limit_s),
            ctypes.c_uint64(self.threads),
            _pointer(self._report),
        )
        self.counts.wall_s += time.perf_counter() - began
        self.counts.stages += 1
        return int(outside), float(self._report[0])

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """The heat of the stage that :meth:`steps` has just computed into ``new``."""
        return self._heat_j

    def steps(self, run: Any, policy: Policy) -> Iterator[Any]:
        """Computes stage after stage and gives each to the solver as one step.

        This stands for the loop of ``solver._Run._spans`` and the call of ``advance``.
        """
        low_k, high_k = self.problem.temperature_range_k
        counts, scheme, limit_s = self.counts, policy.scheme, self.limit_s
        end_s = run._settings.end_time_s
        now_s, allowed = 0.0, policy.max_stages
        while now_s < end_s:
            count = min(policy.stages(now_s, limit_s), allowed)
            share = policy.share(now_s, limit_s)  # of the full step, in the first moments
            counts.super_steps += 1
            counts.longest = max(counts.longest, count)
            start_s, heat_before, heat, rate_start = now_s, 0.0, 0.0, 0.0
            completed = True
            for number, full in enumerate(scheme.stages(count)):
                stage = replace(
                    full,
                    step=full.step * share,
                    step_start=full.step_start * share,
                    time=full.time * share,
                )
                stop_s = start_s + stage.time * limit_s
                if stop_s > end_s:  # finish with ordinary steps, the last one shorter
                    allowed, completed = 1, False
                    if number:
                        break
                    last = (end_s - start_s) / limit_s
                    stage, stop_s = Stage(0.0, 0.0, last, 0.0, last), end_s
                outside, rate = self.stage(
                    run._old, run._new, stage, first=number == 0, order=scheme.order
                )
                below, above = low_k - self._report[1], self._report[2] - high_k
                if outside:
                    counts.below_k = max(counts.below_k, below)
                    counts.above_k = max(counts.above_k, above)
                    counts.rejected.append((now_s, number + 1, below, above))
                    if policy.guard:
                        if number == 0:
                            raise RuntimeError("an ordinary explicit step left the range")
                        allowed, completed = max(1, number // 2), False
                        break
                if number == 0:
                    rate_start = rate
                new_heat = (
                    heat
                    + stage.momentum * (heat - heat_before)
                    - stage.back * heat
                    + limit_s * (stage.step * rate + stage.step_start * rate_start)
                )
                heat_before, heat = heat, new_heat
                self._heat_j = heat - heat_before
                yield solver._Span(now_s, stop_s - now_s, stop_s)
                now_s = stop_s
            if completed:
                allowed = min(policy.max_stages, max(allowed + 1, allowed * 3 // 2))


@dataclass(frozen=True)
class Policy:
    """How long the super steps are.

    Attributes:
        scheme: the polynomials.
        max_stages: the most stages of a super step.
        growth: length of a super step over the time since pouring; ``None``: always
            ``max_stages``.
        guard: throw away a stage that leaves the temperature range.
        start: the first step over ``f * dt_max``. The steps then grow with the time, as
            ``START_GROWTH`` of it, to the full one; 1 switches this off.
    """

    scheme: Scheme = Scheme()
    max_stages: int = 64
    growth: float | None = 0.05
    guard: bool = True
    start: float = 1.0

    def share(self, time_s: float, limit_s: float) -> float:
        """The part of ``f * dt_max`` that a stage takes at ``time_s``."""
        full_s = self.scheme.factor * limit_s
        return min(1.0, max(self.start, START_GROWTH * time_s / full_s))

    def stages(self, time_s: float, limit_s: float) -> int:
        """Number of stages of the super step that starts at ``time_s``."""
        if self.growth is None:
            return self.max_stages
        count = 1
        while (
            count < self.max_stages
            and self.scheme.length(count + 1) * limit_s <= self.growth * time_s
        ):
            count += 1
        return count


@contextmanager
def stabilized(
    policy: Policy, threads: int = 1
) -> Iterator[tuple[Any, list[StageCore], list[Any]]]:
    """Replaces the loop over the steps in the solver.

    Gives the factory for its ``update_step``, and lists that get the core and the run.
    """
    cores: list[StageCore] = []
    runs: list[Any] = []

    class Run(solver._Run):
        def __init__(self, *args: Any) -> None:
            super().__init__(*args)
            runs.append(self)

        def _spans(self) -> Iterator[Any]:
            return cores[-1].steps(self, policy)

    def factory(problem: ConductionProblem) -> StageCore:
        cores.append(StageCore(problem, threads))
        return cores[-1]

    with mock.patch.object(solver, "_Run", Run):
        yield factory, cores, runs


def run_stabilized(case: Case, policy: Policy, *, threads: int = 1, **options: Any) -> Outcome:
    """:func:`outcome.run_case` with stabilized steps."""
    with stabilized(policy, threads) as (factory, cores, runs):
        outcome = run_case(case, factory, **options)
    counts = cores[-1].counts
    outcome.steps, outcome.step_wall_s = counts.stages, counts.wall_s
    outcome.extra.update(
        counts=counts, limit_s=cores[-1].limit_s, remelted=int(runs[-1].solidus.undone.sum())
    )
    return outcome


# --- the study ---------------------------------------------------------------------------------


def reference(case: Case, factor: float) -> Outcome:
    """The present solver at a safety factor, kept in a file."""
    name = f"ref_{case.name.replace(' ', '_')}_{case.voxel_m * 1000:g}mm_{factor:g}.npz"
    path = SCRATCH / name
    if path.exists():
        return Outcome.load(path)
    runs: list[Any] = []

    class Run(solver._Run):
        def __init__(self, *args: Any) -> None:
            super().__init__(*args)
            runs.append(self)

    with mock.patch.object(solver, "_Run", Run):
        outcome = run_case(case, NativeUpdateStep, safety_factor=factor)
    outcome.extra["remelted"] = int(runs[-1].solidus.undone.sum())
    outcome.save(path)
    return outcome


HEADER = (
    "| case | run | stages | gain over factor 0.5 | last time | cell time: mean | p99 | max | "
    "max, s | gradient p99 | Niyama median | Niyama p99 | sand first cell, K | 5 mm | "
    "metal max, K | rejected | remelted | heat balance | isolated |"
)


def row(case: Case, name: str, ours: Outcome, theirs: Outcome, baseline_steps: int) -> str:
    """One line of the table of errors."""
    c = compare(ours, theirs)
    solid, curves = c["solid_time"], c["curves_max_k"]
    metal = max(value for key, value in curves.items() if not key.startswith("sand"))
    counts = ours.extra.get("counts", Counts())
    cells = [
        case.name,
        name,
        f"{ours.steps}",
        f"{baseline_steps / ours.steps:.2f}",
        f"{c['last_solid_error']:+.3%}",
        f"{solid['mean']:+.2%}",
        f"{solid['p99_abs']:.2%}",
        f"{solid['max_abs']:.2%}",
        f"{c['solid_time_max_s']:.2f}",
        f"{c['gradient'].get('p99_abs', math.nan):.1%}",
        f"{c['niyama'].get('median_abs', math.nan):.2%}",
        f"{c['niyama'].get('p99_abs', math.nan):.1%}",
        f"{curves['sand, first cell']:.1f}",
        f"{curves['sand, 5 mm']:.1f}",
        f"{metal:.1f}",
        f"{len(counts.rejected)} ({counts.below_k:.1f} / {counts.above_k:.1f} K)",
        f"{ours.extra.get('remelted', -1)}",
        f"{ours.heat_error:.0e}",
        f"{len(ours.isolated)} / {len(theirs.isolated)}",
    ]
    return "| " + " | ".join(cells) + " |"


def check() -> None:
    """The statements of the module docstring about linear problems, in numbers."""
    schemes = {
        "Legendre, order 1": Scheme(a=0.5),
        "Gegenbauer 3/2, order 1": Scheme(a=1.5),
        "Gegenbauer 5/2, order 1": Scheme(a=2.5),
        "Chebyshev damped 0.15, order 1": Scheme(a=0.0, damping=0.15),
        "Legendre, order 2": Scheme(order=2, a=0.5),
        "Chebyshev damped 0.15, order 2": Scheme(order=2, a=0.0, damping=0.15),
    }
    z = np.linspace(-2.0, 0.0, 20001)
    inner = np.abs(z + 1.0) <= 0.8
    cells = 48  # the periodic cube of the test; its waves have these phases
    phase = 2.0 * np.pi * np.arange(cells) / cells
    print("| scheme | s | length / dt_max | largest abs(R) | R at z = -2 | error of z^2 |", end="")
    print(
        " smallest weight 1D | 2D | 3D | sum of negative weights 3D | "
        "largest abs(R), z from -1.8 to -0.2 |"
    )
    print("|" + "---|" * 11)
    for name, scheme in schemes.items():
        for s in (2, 4, 8, 16):
            whole = scheme.length(s)
            amplification = scheme.amplification(z, s)
            small = 1e-3 / whole
            taylor = scheme.amplification(np.array([-small]), s)[0]
            quadratic = (taylor - 1.0 + small * whole) / (small * whole) ** 2 - 0.5
            lowest = []
            for dimensions in (1, 2, 3):
                waves = np.meshgrid(*[np.cos(phase)] * dimensions, indexing="ij")
                x = np.mean(np.stack(waves), axis=0)
                response: Any = scheme.amplification(x - 1.0, s)
                weights = np.fft.ifftn(response).real
                lowest.append(float(weights.min()))
                negative = float(weights[weights < 0.0].sum())
            print(
                f"| {name} | {s} | {whole:.3f} | {np.abs(amplification).max():.6f} | "
                f"{amplification[0]:+.4f} | {quadratic:+.4f} | "
                + " | ".join(f"{value:+.1e}" for value in lowest)
                + f" | {negative:+.1e} | {np.abs(amplification[inner]).max():.3f} |"
            )


def plate(policy: Policy, voxel_m: float, wall_m: float = 0.020) -> str:
    """A plate against the integration in time of the same cells by ``radial_solidification``."""
    contact_w_per_m2_k, sand_m = 800.0, 0.080
    exact = study.reference(
        "plate", wall_m, contact_w_per_m2_k, sand_m, metal_voxel_m=voxel_m, sand_voxel_m=voxel_m
    )
    body = study.plate(wall_m)
    options = (body, voxel_m, contact_w_per_m2_k, sand_m)
    present = study.run_solver(*options)
    with (
        stabilized(policy) as (factory, cores, _),
        mock.patch.object(
            study,
            "simulate_solidification",
            partial(solver.simulate_solidification, update_step=factory),
        ),
    ):
        ours = study.run_solver(*options)
    stages = cores[-1].counts.stages
    last_s = exact.solidification_time_s
    return (
        f"| {voxel_m * 1000:g} | {last_s:.3f} | {present.steps} | "
        f"{present.solid_s / last_s - 1.0:+.3%} | {stages} | {ours.solid_s / last_s - 1.0:+.3%} | "
        f"{present.steps / stages:.1f} |"
    )


def count_stages(policy: Policy, end_over_limit: float) -> tuple[int, int]:
    """Stages, and stages of the longest super step, of a run of that many ``dt_max``.

    By the schedule alone, without a rejected stage. Agrees with the runs of the study.
    """
    now, stages, longest = 0.0, 0, 0
    while now < end_over_limit:
        count, share = policy.stages(now, 1.0), policy.share(now, 1.0)
        longest = max(longest, count)
        for stage in policy.scheme.stages(count):
            stages += 1
            if now + stage.time * share >= end_over_limit:
                return stages, longest
        now += policy.scheme.length(count) * share
    return stages, longest


def make_policy(args: argparse.Namespace) -> Policy:
    scheme = Scheme(args.order, args.a, args.damping, args.factor)
    growth = args.growth if args.growth > 0 else None
    return Policy(scheme, args.max_stages, growth, not args.no_guard, args.start)


def bench(args: argparse.Namespace) -> None:
    """Seconds per cell and stage, against the present step, on the initial state."""
    case = replace(variants(args.voxel_mm / 1000)[0], scale=args.scale)
    setup = set_up_run(make_domain(case), make_materials(case), FILL, make_outer(case))
    problem = setup.problem
    old = ThermalState(
        problem.per_cell(lambda n, _: setup.initial_enthalpy_j_per_m3[n]),
        problem.per_cell(lambda n, _: setup.initial_temperature_k[n]),
    )
    new = ThermalState.empty(problem.shape)
    core = StageCore(problem, args.threads)
    native = NativeUpdateStep(problem, threads=args.threads)
    cells, step_s = old.temperature_k.size, 0.5 * core.limit_s
    ordinary = Stage(0.0, 0.0, 0.5, 0.0, 0.5)
    for _ in range(args.steps):  # a developed state
        native.advance(old, new, step_s)
        old, new = new, old
    best = {"present step": math.inf, "stage": math.inf}
    for _ in range(args.steps):
        for name in best:
            began = time.perf_counter()
            if name == "stage":
                core.stage(old, new, replace(ordinary, momentum=0.5), first=False, order=1)
            else:
                native.advance(old, new, step_s)
            best[name] = min(best[name], time.perf_counter() - began)
        native.advance(old, new, step_s)
        old, new = new, old
    for name, wall_s in best.items():
        print(f"{name}: {wall_s / cells * 1e9:.1f} ns per cell, {cells} cells")


def main() -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("what", choices=("check", "run", "plate", "count", "bench"))
    parser.add_argument("--voxel-mm", type=float, default=4.0)
    parser.add_argument("--case", action="append", help="names of cases; default: all")
    parser.add_argument("--order", type=int, default=1)
    parser.add_argument("--a", type=float, default=POSITIVE_3D)
    parser.add_argument("--damping", type=float, default=0.0)
    parser.add_argument("--factor", type=float, default=1.0, help="share of the step limit")
    parser.add_argument("--growth", type=float, default=0.05, help="0: always --max-stages")
    parser.add_argument("--max-stages", type=int, default=64)
    parser.add_argument("--start", type=float, default=1.0, help="first step over the full one")
    parser.add_argument("--no-guard", action="store_true")
    parser.add_argument("--reference-factor", type=float, default=0.05)
    parser.add_argument("--baseline", action="store_true", help="also the present solver at 0.5")
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--steps", type=int, default=10)
    parser.add_argument("--scale", type=float, default=1.0)
    args = parser.parse_args()
    if args.what == "check":
        check()
        return 0
    if args.what == "count":
        # The bracket at 4 mm: 104000 cells, 1088.5 dt_max. On a finer grid of the same casting, and
        # on a larger casting of the same shape, the number goes with the cells to the power 2/3.
        print("| cells | steps at 0.5 | stages | longest super step | gain |")
        print("|" + "---:|" * 5)
        for cells in (104e3, 832e3, 6.656e6, 10e6, 100e6):
            length = 1088.5 * (cells / 104e3) ** (2.0 / 3.0)
            stages, longest = count_stages(make_policy(args), length)
            steps = math.ceil(2.0 * length)
            print(f"| {cells:.3g} | {steps} | {stages} | {longest} | {steps / stages:.1f} |")
        return 0
    if args.what == "plate":
        print("| voxel, mm | exact, s | steps at 0.5 | error | stages | error | gain |")
        print("|" + "---:|" * 7)
        for voxel_m in (0.005, 0.0025, 0.00125, 0.000625):
            print(plate(make_policy(args), voxel_m), flush=True)
        return 0
    if args.what == "bench":
        bench(args)
        return 0
    print(HEADER + "\n|" + "---|" * HEADER.count(" | ") + "---|")
    for case in variants(args.voxel_mm / 1000):
        if args.case and case.name not in args.case:
            continue
        theirs = reference(case, args.reference_factor)
        steps = round(theirs.steps * args.reference_factor / 0.5)
        if args.baseline:
            print(row(case, "present 0.5", reference(case, 0.5), theirs, steps), flush=True)
        ours = run_stabilized(case, make_policy(args), threads=args.threads)
        print(row(case, f"growth {args.growth:g}", ours, theirs, steps), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
