"""Runs of one bracket on several grids, to test Richardson extrapolation (question f).

**Every material here is fictitious** (``cases.py``).

The bracket of ``cases.py`` has a round boss and riser, so its voxels change volume and wall area
from grid to grid. To tell this apart from the error of the solver, the bracket here can also have
a square boss and riser. All its flat lengths are multiples of 8 mm, so it fits grids of 8, 4,
8/3, 2, 4/3 and 1 mm: ``n = 1, 2, 3, 4, 6, 8`` in ``h = 8 mm / n``. ``scale`` makes the whole
casting larger, ``wall_scale`` its walls; with ``wall_scale`` 1 the walls stay thin while
the box grows. A
``misfit`` stretches the casting but not the voxels, so that no wall is a whole number of voxels.

Every run is the half model with a plane of symmetry. Usage::

    uv run --no-sync python tools/solid_speed/extrapolate_runs.py OUT_DIR NAME:N [NAME:N ...]

writes one ``NAME-N.npz`` per run and skips the ones that exist.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from cases import (  # type: ignore[import-not-found]
    CASTING,
    CHILL,
    FILL,
    RISER,
    SAND,
    SLEEVE,
    TABLE,
    Case,
    make_materials,
    make_outer,
)
from numpy.typing import NDArray
from outcome import (  # type: ignore[import-not-found]
    END_TIME_S,
    NIYAMA_POINT,
    heat_error,
    isolated_regions,
)

from mrfoundry.mesh import MaterialDomain
from mrfoundry.solid import (
    LiquidRegions,
    NativeUpdateStep,
    Niyama,
    RunSettings,
    Thermocouple,
    simulate_solidification,
)

GRID_M = 0.008
CURVE_SAMPLES = 4000


@dataclass(frozen=True)
class Shape:
    """The bracket; lengths in units of 8 mm, before ``scale`` and ``wall_scale``.

    ``x`` runs along the rib, ``z`` up; the plane of symmetry is ``y = 0``. Lengths of the casting
    grow with ``scale``; wall thicknesses, boss and riser widths with ``wall_scale``.
    """

    scale: float = 1.0
    wall_scale: float = 1.0
    misfit: float = 1.0
    round: bool = False
    chill: str | None = None
    sleeve: bool = False
    sand_m: float = 0.024

    @property
    def grid_m(self) -> float:
        """The coarsest voxel that fits."""
        return GRID_M * self.wall_scale

    def lengths_m(self) -> dict[str, float]:
        """The lengths of the casting."""
        long, wall = GRID_M * self.scale * self.misfit, GRID_M * self.wall_scale * self.misfit
        return {
            "length": 15 * long,
            "half_width": 5 * long,
            "base": 3 * wall,
            "half_rib": 1 * wall,
            "rib_top": 3 * wall + 6 * long,
            "riser_top": 3 * wall + 6 * long + 7 * wall,
            "boss_x": 4 * wall,
            "half_boss": 2 * wall,
            "half_riser": 3 * wall,
            "chill_length": 6 * wall,
            "half_chill": 3 * wall,
            "chill_depth": 2 * wall,
            "sleeve": 1 * wall,
        }


NAMES: dict[str, Shape] = {
    "square": Shape(),
    "round": Shape(round=True),
    "chill": Shape(chill="iron"),
    "copper": Shape(chill="copper"),
    "sleeve": Shape(sleeve=True),
    "misfit": Shape(misfit=1.1),
    "fit11": Shape(scale=1.1, wall_scale=1.1, sand_m=0.0264),
    "medium": Shape(scale=10 / 3, wall_scale=10 / 3, sand_m=0.08),
    "large": Shape(scale=10.0, wall_scale=10.0, sand_m=0.24),
    "medium-thin": Shape(scale=10 / 3),
    "large-thin": Shape(scale=10.0),
}


def make_domain(shape: Shape, voxel_m: float) -> MaterialDomain:
    """The voxels, by the rule "the center decides"; the base starts on a face."""
    a, h = shape.lengths_m(), voxel_m
    margin = int(np.ceil(shape.sand_m / h - 1e-9))
    whole = [int(np.ceil(a[k] / h - 1e-9)) for k in ("length", "half_width", "riser_top")]
    counts = (
        whole[0] + 2 * margin,
        whole[1] + margin,
        whole[2] + (1 if shape.sleeve else 2) * margin,
    )
    if shape.sleeve:
        counts = (*counts[:2], margin + int(np.floor(a["riser_top"] / h + 1e-9)))
    origin = (-margin * h, 0.0, -margin * h)
    x, y, z = (origin[i] + (np.arange(counts[i]) + 0.5) * h for i in range(3))
    xx, yy = np.meshgrid(x, y, indexing="ij")
    dx = np.abs(xx - a["boss_x"])
    away = np.hypot(dx, yy) if shape.round else np.maximum(dx, yy)
    along = (xx > 0) & (xx < a["length"])
    ids = np.full(counts, SAND, dtype=np.uint8)
    chilled = along & (xx > a["length"] - a["chill_length"]) & (yy < a["half_chill"])
    for k, height in enumerate(z):
        layer = ids[:, :, k]
        if shape.chill and -a["chill_depth"] < height < 0:
            layer[chilled] = CHILL
        if 0 < height < a["base"]:
            layer[along & (yy < a["half_width"])] = CASTING
        elif a["base"] < height < a["rib_top"]:
            layer[(along & (yy < a["half_rib"])) | (away < a["half_boss"])] = CASTING
        elif a["rib_top"] < height < a["riser_top"]:
            if shape.sleeve:
                layer[away < a["half_riser"] + a["sleeve"]] = SLEEVE
            layer[away < a["half_riser"]] = RISER
    return MaterialDomain(ids, origin, (h, h, h), TABLE)


def points_m(shape: Shape) -> dict[str, tuple[float, float, float]]:
    """Fixed points: away from cell faces only where the solver interpolates anyway."""
    a = shape.lengths_m()
    x, z_rib = 0.7 * a["length"], (a["base"] + a["rib_top"]) / 2
    return {
        "riser": (a["boss_x"], 0.0, (a["rib_top"] + a["riser_top"]) / 2),
        "boss": (a["boss_x"], 0.0, z_rib),
        "rib": (x, 0.0, z_rib),
        "plate": (x, 0.0, a["base"] / 2),
        "sand 5 mm": (0.5 * a["length"], a["half_width"] / 2, -0.005),
        "sand 12 mm": (0.5 * a["length"], a["half_width"] / 2, -0.012),
    }


def run(shape: Shape, n: float, *, observe: bool = True) -> dict[str, Any]:
    """Freeze ``shape`` with voxels of its coarsest fitting grid over ``n``."""
    voxel_m = shape.grid_m / n
    domain = make_domain(shape, voxel_m)
    case = Case(
        "f", voxel_m, chill=shape.chill, sleeve=shape.sleeve, open_top=shape.sleeve, half=True
    )
    niyama, regions = Niyama(NIYAMA_POINT), LiquidRegions(every_steps=20)
    start = time.perf_counter()
    result = simulate_solidification(
        domain,
        make_materials(case),
        initial=FILL,
        settings=RunSettings(END_TIME_S * max(1.0, shape.scale**2), stop_when_solid=True),
        outer=make_outer(case),
        thermocouples=[Thermocouple(k, at) for k, at in points_m(shape).items()],
        observers=[niyama, regions] if observe else [],
        update_step=NativeUpdateStep,
    )
    wall_s = time.perf_counter() - start
    last = result.outputs[-1]
    times = result.thermocouples[0].time_s
    keep = np.unique(np.linspace(0, times.size - 1, CURVE_SAMPLES).astype(int))
    metal = np.isin(domain.material_ids, (CASTING, RISER))
    return {
        "voxel_m": voxel_m,
        "n": n,
        "origin_m": np.array(domain.origin_m),
        "ids": domain.material_ids,
        "solid_s": result.solidification_time_s,
        "gradient": niyama.result.gradient_k_per_m if observe else None,
        "niyama": niyama.result.niyama_sqrt_k_sqrt_s_per_m if observe else None,
        "isolated": isolated_regions(regions.result) if observe else [],
        "curve_s": times[keep],
        "curves_k": {r.name: r.temperature_k[keep] for r in result.thermocouples},
        "steps": result.time_step.step_count,
        "step_s": times[1] - times[0],
        "cells": domain.cell_count,
        "metal_cells": int(np.count_nonzero(metal)),
        "heat_error": heat_error(domain, last.stored_heat_change_j, last.outer_heat_j),
        "warnings": {
            w.quantity: w.value
            for w in result.warnings
            if w.quantity in ("heated_mold_layer_voxels", "outer_mold_temperature_rise_k")
        },
        "wall_s": wall_s,
    }


def load(folder: Path, name: str, n: float) -> dict[str, Any]:
    """Read a run that :func:`main` wrote (pickle: only files of this study)."""
    with np.load(folder / f"{name}-{n:g}.npz", allow_pickle=True) as data:
        found: dict[str, Any] = data["run"].item()
    return found


def last_s(run_: dict[str, Any], where: NDArray[np.bool_] | None = None) -> float:
    """The last solidification time, of all metal or of the cells ``where``."""
    solid = run_["solid_s"]
    return float(np.nanmax(solid if where is None else solid[where]))


def main(argv: list[str]) -> int:
    """Run what the command line lists."""
    folder = Path(argv[0])
    folder.mkdir(parents=True, exist_ok=True)
    for job in argv[1:]:
        name, _, n = job.partition(":")
        path = folder / f"{name}-{float(n):g}.npz"
        if path.exists():
            continue
        out = run(replace(NAMES[name]), float(n))
        np.savez_compressed(path, run=np.array(out, dtype=object))
        print(
            f"{name} n={n} h={1e3 * out['voxel_m']:.3f} mm: last {last_s(out):.3f} s, "
            f"{out['cells']} cells, {out['steps']} steps, {out['wall_s']:.1f} s, "
            f"heat {out['heat_error']:.1e}, {out['warnings']}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
