"""Prototype d1: implicit steps with the exact enthalpy curve (docstring to be completed)."""

from __future__ import annotations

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
    Niyama,
    RunSettings,
    ThermalState,
    simulate_solidification,
    solver,
)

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
        ending: longest step over the time that the latent heat left would last at the present
            rate. It shortens the steps when the last liquid vanishes.
        shortest_share: ``ending`` does not go below this share of the time since pouring.
        conductivity: ``"start"``, ``"extrapolated"`` or ``"end"`` of the step.
        tolerance_k: the sweeps stop when the residual, over the sensible capacity, is below it.
        levels: number of coarse grids; zero means sweeps alone.
        extrapolate: whether the solve begins at the extrapolated temperatures.
    """

    scheme: str = "bdf2"
    share: float = 0.02
    first_step_s: float = 0.05
    ending: float = 0.05
    shortest_share: float = 0.003
    conductivity: str = "extrapolated"
    tolerance_k: float = 0.1
    levels: int = 3
    coarse_sweeps: int = 1
    max_cycles: int = 200
    threads: int = 1
    extrapolate: bool = True


def library() -> ctypes.CDLL:
    """The compiled ``implicit_step.cpp``; built again when the source has changed."""
    source = Path(__file__).with_suffix(".cpp")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    folder = Path(os.environ.get("SOLID_SPEED_BUILD", tempfile.gettempdir()))
    target = folder / f"implicit_step_{digest}.so"
    if not target.exists():
        part = target.with_suffix(f".{os.getpid()}")
        subprocess.run(
            ["g++", "-O3", "-std=c++20", "-ffp-contract=off", "-pthread", "-shared", "-fPIC"]
            + ["-Wall", "-Wextra", str(source), "-o", str(part)],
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
        heat_j = (
            history * self._last_heat_j
            + settings.weight_s * report.outer_heat_w
            + settings.old_rate_s * report.old_outer_heat_w
        )
        self._last_s, self._last_heat_j = time_step_s, heat_j
        self.steps += 1
        self.cycles += report.cycles
        self.cycles_per_step.append(report.cycles)
        self.worst_residual_k = max(self.worst_residual_k, report.residual_k)
        self.lowest_k = min(self.lowest_k, report.lowest_k)
        self.highest_k = max(self.highest_k, report.highest_k)
        for name, wall_s in zip(PHASES, report.phase_s, strict=True):
            self.phase_s[name] += wall_s
        return heat_j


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

    def spans(run: Any) -> Iterator[Any]:
        end_s, at_s = run._settings.end_time_s, 0.0
        solid = run._setup.metal_table.fully_solid_enthalpy_j_per_m3
        left, step_s = _heat_to_give(run, solid), method.first_step_s
        while at_s < end_s:
            if at_s > 0.0:
                before, left = left, _heat_to_give(run, solid)
                lasts_s = step_s * left / max(before - left, 1e-9 * before)
                step_s = max(method.ending * lasts_s, method.shortest_share * at_s)
                step_s = max(min(step_s, method.share * at_s), method.first_step_s)
            step_s = min(step_s, end_s - at_s)
            yield solver._Span(at_s, step_s, at_s + step_s)
            at_s += step_s

    patched: Any = solver
    try:
        patched._time_step = lambda settings, limit: method.first_step_s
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

    def factory(problem: ConductionProblem) -> ImplicitStep:
        made.append(ImplicitStep(problem, method))
        return made[-1]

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
        steps=result.time_step.step_count,
        step_wall_s=sum(step.phase_s.values()),
        run_wall_s=run_wall_s,
        extra={
            "cells": domain.cell_count,
            "cycles": step.cycles,
            "cycles_per_step": step.cycles_per_step,
            "residual_k": step.worst_residual_k,
            "range_k": (step.lowest_k, step.highest_k),
            "phase_s": step.phase_s,
            "remelted": result.remelted_cells,
            "limit_s": result.time_step.limit_s,
            "output_temperature_k": [out.temperature_k for out in result.outputs],
        },
    )


__all__ = ["ImplicitStep", "Method", "growing_steps", "library", "replace", "run_implicit"]
