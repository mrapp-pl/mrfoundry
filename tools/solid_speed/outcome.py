"""Runs a case and compares two runs: one yardstick for all prototypes of the study.

An :class:`Outcome` holds what a user reads from a run. ``run_case`` makes it with the solver of
``mrfoundry.solid`` and any ``update_step``; a prototype with a driver of its own fills one itself,
on the cells of the uniform grid. ``compare`` gives the differences.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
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
from numpy.typing import NDArray

from mrfoundry.solid import (
    ConductionProblem,
    LiquidRegions,
    NativeUpdateStep,
    Niyama,
    RunSettings,
    ThermalState,
    UpdateStep,
    simulate_solidification,
)
from mrfoundry.solid.niyama import EvaluationSolidFraction

type FloatArray = NDArray[np.float64]

END_TIME_S = 1e4
NIYAMA_POINT = EvaluationSolidFraction(0.7, "TODO(source): a numerical study, no criterion")


@dataclass(eq=False)
class Outcome:
    """What a run gives. Fields have the shape of the uniform grid; NaN where there is no value.

    ``isolated`` lists the liquid regions cut off from a riser: start time, end of the region,
    volume at the start and the centroid. ``heat_error`` is the stored minus the entered heat over
    the heat the metal gave off.
    """

    name: str
    solidification_time_s: FloatArray
    liquidus_time_s: FloatArray
    gradient_k_per_m: FloatArray
    cooling_rate_k_per_s: FloatArray
    niyama: FloatArray
    curve_time_s: FloatArray
    curves_k: dict[str, FloatArray]
    end_temperature_k: FloatArray
    isolated: list[tuple[float, float, float, tuple[float, float, float]]]
    end_time_s: float
    heat_error: float
    steps: int
    step_wall_s: float
    run_wall_s: float
    extra: dict[str, Any] = field(default_factory=dict)

    def save(self, path: Path) -> None:
        """Write everything to one file."""
        np.savez_compressed(path, outcome=np.array(self.__dict__, dtype=object))

    @classmethod
    def load(cls, path: Path) -> Outcome:
        """Read what :meth:`save` wrote. Only for files this study wrote itself (pickle)."""
        with np.load(path, allow_pickle=True) as data:
            return cls(**data["outcome"].item())


class _Timed:
    """Passes the calls on and adds up their time."""

    def __init__(self, inner: UpdateStep) -> None:
        self.inner = inner
        self.name = inner.name
        self.wall_s = 0.0

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        start = time.perf_counter()
        heat_j = self.inner.advance(old, new, time_step_s)
        self.wall_s += time.perf_counter() - start
        return heat_j


def isolated_regions(regions: Any) -> list[tuple[float, float, float, tuple[float, float, float]]]:
    """Start, end, volume and centroid of every isolation in a ``LiquidRegionsResult``."""
    found = []
    for region in regions.isolated_regions:
        for event in region.isolations:
            x, y, z = (float(value) for value in event.centroid_m)
            found.append(
                (
                    float(event.time_s),
                    float(region.end_s) if region.end_s is not None else float("nan"),
                    float(event.volume_m3),
                    (x, y, z),
                )
            )
    return sorted(found)


def run_case(
    case: Case,
    update_step: Any = NativeUpdateStep,
    *,
    end_time_s: float = END_TIME_S,
    output_times_s: Sequence[float] = (),
    safety_factor: float | None = None,
    time_step_s: float | None = None,
    observe: bool = True,
    stop_when_solid: bool = True,
) -> Outcome:
    """Freeze ``case`` with ``simulate_solidification``."""
    domain = make_domain(case)
    timed: list[_Timed] = []

    def factory(problem: ConductionProblem) -> UpdateStep:
        timed.append(_Timed(update_step(problem)))
        return timed[-1]

    niyama, regions = Niyama(NIYAMA_POINT), LiquidRegions(every_steps=20)
    start = time.perf_counter()
    result = simulate_solidification(
        domain,
        make_materials(case),
        initial=FILL,
        settings=RunSettings(
            end_time_s,
            output_times_s=output_times_s,
            safety_factor=safety_factor,
            time_step_s=time_step_s,
            stop_when_solid=stop_when_solid,
        ),
        outer=make_outer(case),
        thermocouples=make_thermocouples(case),
        observers=[niyama, regions] if observe else [],
        update_step=factory,
    )
    run_wall_s = time.perf_counter() - start
    last = result.outputs[-1]
    empty = np.full(domain.shape, np.nan)
    outcome = Outcome(
        name=timed[0].name,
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
        step_wall_s=timed[0].wall_s,
        run_wall_s=run_wall_s,
    )
    outcome.extra["cells"] = domain.cell_count
    outcome.extra["output_temperature_k"] = [out.temperature_k for out in result.outputs]
    return outcome


def heat_error(domain: Any, stored_j: float, outer_j: float) -> float:
    """The open balance over a heat of the size that the metal gives off."""
    metal_m3 = domain.volume_of_m3(
        *(entry.category for entry in domain.table.entries if entry.category.is_metal)
    )
    latent_j_per_m3 = 7000.0 * 250e3  # of the fictitious alloy
    return float((stored_j - outer_j) / (metal_m3 * latent_j_per_m3))


def _relative(ours: FloatArray, theirs: FloatArray) -> dict[str, float]:
    both = np.isfinite(ours) & np.isfinite(theirs) & (theirs != 0.0)
    if not np.any(both):
        return {}
    error = ours[both] / theirs[both] - 1.0
    size = np.abs(error)
    return {
        "mean": float(np.mean(error)),
        "median_abs": float(np.median(size)),
        "p99_abs": float(np.quantile(size, 0.99)),
        "max_abs": float(np.max(size)),
        "one_has_none": int(np.count_nonzero(np.isfinite(ours) != np.isfinite(theirs))),
    }


def compare(ours: Outcome, theirs: Outcome) -> dict[str, Any]:
    """The differences of ``ours`` from ``theirs``: shares for times, kelvin for curves."""
    last = [float(np.nanmax(o.solidification_time_s)) for o in (ours, theirs)]
    until = min(ours.end_time_s, theirs.end_time_s)
    times = np.linspace(0.0, until, 2001)
    curves = {}
    for name, curve in theirs.curves_k.items():
        difference = np.interp(times, ours.curve_time_s, ours.curves_k[name]) - np.interp(
            times, theirs.curve_time_s, curve
        )
        curves[name] = float(np.max(np.abs(difference)))
    metal = np.isfinite(theirs.solidification_time_s)
    late = np.abs(ours.solidification_time_s - theirs.solidification_time_s)[metal]
    return {
        "same_bits": all(
            np.array_equal(getattr(ours, name), getattr(theirs, name), equal_nan=True)
            for name in ("solidification_time_s", "liquidus_time_s", "niyama", "end_temperature_k")
        ),
        "last_solid_s": last,
        "last_solid_error": last[0] / last[1] - 1.0,
        "solid_time": _relative(ours.solidification_time_s, theirs.solidification_time_s),
        "solid_time_max_s": float(np.nanmax(late)),
        "gradient": _relative(ours.gradient_k_per_m, theirs.gradient_k_per_m),
        "niyama": _relative(ours.niyama, theirs.niyama),
        "curves_max_k": curves,
        "isolated": [ours.isolated, theirs.isolated],
        "heat_error": [ours.heat_error, theirs.heat_error],
        "steps": [ours.steps, theirs.steps],
        "step_wall_s": [ours.step_wall_s, theirs.step_wall_s],
        "run_wall_s": [ours.run_wall_s, theirs.run_wall_s],
    }
