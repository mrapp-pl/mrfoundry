"""Tables for question f: accuracy of one grid, of two grids and Richardson, and the cost of it.

**Every material here is fictitious.** Two times ``t(2h)`` and ``t(h)`` whose error falls as
``h**p`` give the limit ``t(h) + (t(h) - t(2h)) / (2**p - 1)``. The order ``p`` is either assumed
(:data:`ORDER`) or observed from a third grid ``4h``. The formula knows nothing about the wall that
the voxels stand for: it finds the limit of the *solver on these voxels*, right or wrong.

Usage (after ``extrapolate_runs.py`` has written its files)::

    uv run --no-sync python tools/solid_speed/extrapolate_report.py bodies
    uv run --no-sync python tools/solid_speed/extrapolate_report.py misfit-plate
    uv run --no-sync python tools/solid_speed/extrapolate_report.py chill-plate
    uv run --no-sync python tools/solid_speed/extrapolate_report.py WHAT DIR

where ``WHAT`` is parts, cells, curves, niyama or cost
    uv run --no-sync python tools/solid_speed/extrapolate_report.py needed
"""

from __future__ import annotations

import json
import math
import sys
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
from cases import (  # type: ignore[import-not-found]
    CHILL_MEDIUM,
    COPPER_LIKE_MEDIUM,
    study,
)
from extrapolate_runs import NAMES, Shape, last_s, load  # type: ignore[import-not-found]
from numpy.typing import NDArray

type FloatArray = NDArray[np.float64]

DATA = "docs/measurements/data/solid-convergence-2026-12-24/results.json"
ORDER = 1.75
"""The assumed order: near the middle of the observed ones, 1.5 to 1.9. A numerical parameter."""

SAND_DIFFUSIVITY_M2_PER_S = 1.4 / (1600.0 * 1200.0)
"""Of the fictitious sand at the pouring temperature, as ``grid_check.py`` takes it."""


def limit(coarse: Any, fine: Any, order: float = ORDER) -> Any:
    """Richardson: the limit of values at 2h and h."""
    return fine + (fine - coarse) / (2.0**order - 1.0)


def layer_voxels(time_s: float, voxel_m: float) -> float:
    """Thickness of the heated sand layer in voxels at ``time_s``."""
    return math.sqrt(SAND_DIFFUSIVITY_M2_PER_S * time_s) / voxel_m


def pct(value: float | None) -> str:
    """A share as a signed percentage."""
    return "-" if value is None or not math.isfinite(value) else f"{100 * value:+.1f}"


# --- the measured bodies --------------------------------------------------------------------


def measured() -> dict[tuple[str, float, str], dict[float, tuple[float, float]]]:
    """Time and reference of every body, wall and contact of the published study, per voxels."""
    path = Path(__file__).resolve().parents[2] / DATA
    parts = [e["parts"] for e in json.loads(path.read_text(encoding="utf-8"))]
    wanted: tuple[str, ...] = ("voxels-plate", "voxels-cube", "voxels-curved")
    wanted += ("grid-plate", "grid-cube", "grid-cylinder", "grid-sphere")
    found: dict[tuple[str, float, str], dict[float, tuple[float, float]]] = {}
    for name in wanted:
        for part in parts:
            for r in part.get(name, []):
                key = (r["body"], r["wall_m"], str(r["contact_w_per_m2_k"]))
                found.setdefault(key, {})[float(r["voxels"])] = (r["solid_s"], r["reference_s"])
    return found


def bodies() -> None:
    """Largest errors of one and two grids per class of the layer of the fine run, and orders."""
    rows: dict[tuple[str, float], list[tuple[float, ...]]] = {}
    triples: dict[str, list[tuple[float, float]]] = {}
    for (body, wall_m, _), runs in measured().items():
        for n, (fine_s, ref_s) in sorted(runs.items()):
            own = layer_voxels(fine_s, wall_m / n)
            bin_ = next(b for b in (8.0, 6.0, 4.0, 3.0, 2.0, 1.5, 1.0, 0.0) if own >= b)
            row = [n, fine_s / ref_s - 1.0]
            if n / 2 in runs:
                coarse_s = runs[n / 2][0]
                row += [limit(coarse_s, fine_s, p) / ref_s - 1.0 for p in (1.5, ORDER, 2.0)]
                if n / 4 in runs:
                    order = study.observed_order(runs[n / 4][0], coarse_s, fine_s)
                    if order is not None:
                        error = limit(coarse_s, fine_s, order) / ref_s - 1.0
                        triples.setdefault(body, []).append((order, error))
                    else:
                        triples.setdefault(body, []).append((math.nan, math.nan))
            rows.setdefault((body, bin_), []).append(tuple(row))
    print("| body | layer from | voxels | one run | pairs | p=1.5 | p=1.75 | p=2 |\n|" + "---|" * 8)
    for (body, bin_), found in sorted(rows.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        one = [r[1] for r in found]
        two = np.array([r[2:] for r in found if len(r) > 2])
        ranges = [f"{pct(c.min())} to {pct(c.max())}" for c in two.T] if two.size else ["-"] * 3
        counts = [r[0] for r in found]
        print(
            f"| {body} | {bin_:g} | {min(counts):g} to {max(counts):g} "
            f"| {pct(min(one))} to {pct(max(one))} "
            f"| {len(two)} | " + " | ".join(ranges) + " |"
        )
    for body, pairs in triples.items():
        orders = [round(p, 2) for p, _ in pairs]
        print(f"{body}: observed orders {orders}, errors {[pct(e) for _, e in pairs]}")


def needed() -> None:
    """Voxels per wall and layer per voxel from which on the error stays below 10, 5 and 2 %."""
    print(
        "| body | contact | "
        + " | ".join(f"{w}, {t} %" for w in ("one", "pair") for t in (10, 5, 2))
    )
    for (body, wall_m, contact), runs in measured().items():
        if body in ("sphere", "cylinder"):
            continue
        one = {n: t / r - 1 for n, (t, r) in runs.items()}
        two = {n: limit(runs[n / 2][0], t) / r - 1 for n, (t, r) in runs.items() if n / 2 in runs}
        found = []
        for errors in (one, two):
            for target in (0.10, 0.05, 0.02):
                bad = [n for n, e in errors.items() if abs(e) > target]
                n = min((k for k in errors if not bad or k > max(bad)), default=math.inf)
                if n == math.inf:
                    found.append(f"> {max(errors):g}")
                    continue
                found.append(f"{n:g} ({layer_voxels(runs[n][1], wall_m / n):.1f})")
        size = [e * layer_voxels(runs[n][1], wall_m / n) ** ORDER for n, e in one.items()]
        print(f"| {body} {1e3 * wall_m:g} | {contact} | " + " | ".join(found), end="")
        print(f" | error = c / layer^{ORDER}: c = {min(size):.2f} to {max(size):.2f} |")


# --- plates in one dimension ----------------------------------------------------------------


def misfit_plate() -> None:
    """A plate that lies anywhere on the grid: what the pair h, 2h makes of it.

    The solver sees a plate of a whole number of layers, so its time is that of such a plate.
    """
    wall_m, contact, sand_m = 0.02, 800.0, 0.06
    ref_s = study.reference("plate", wall_m, contact, sand_m).solidification_time_s
    known: dict[tuple[int, float], float] = {}

    def time_s(layers: int, voxel_m: float) -> float:
        key = (layers, round(voxel_m, 9))
        if key not in known:
            body = study.plate(layers * voxel_m)
            known[key] = study.run_solver(body, voxel_m, contact, sand_m).solid_s
        return known[key]

    print(
        "| fine voxels per wall | places | one run | pair p=1.75 "
        "| same layers x2 | pair | V-corrected |"
    )
    print("|" + "---|" * 7)
    for low, high in ((4, 6), (6, 8), (8, 12), (12, 16)):
        one, two, same, corrected = [], [], [], []
        for ratio in np.linspace(low, high, 9)[:-1] + 0.05:
            h = wall_m / ratio
            for phase in (np.arange(20) + 0.5) / 20:  # of the wall on the 2h grid
                counts = []
                for width in (h, 2 * h):
                    centers = (np.arange(-2, 40) + 0.5) * width - phase * 2 * h
                    counts.append(int(np.count_nonzero((centers > 0) & (centers < wall_m))))
                fine_s, coarse_s = time_s(counts[0], h), time_s(counts[1], 2 * h)
                one.append(fine_s / ref_s - 1)
                two.append(limit(coarse_s, fine_s) / ref_s - 1)
                if counts[0] == 2 * counts[1]:
                    same.append(two[-1])
                t = [
                    s * (ratio / k / c) ** 1.5
                    for s, c, k in ((coarse_s, counts[1], 2), (fine_s, counts[0], 1))
                ]
                corrected.append(limit(*t) / ref_s - 1)
        spans = [f"{pct(min(e))} to {pct(max(e))}" for e in (one, two)]
        spans += [f"{len(same) / len(two):.0%}", f"{pct(min(same))} to {pct(max(same))}"]
        spans.append(f"{pct(min(corrected))} to {pct(max(corrected))}")
        print(f"| {low} to {high} | {len(one)} | " + " | ".join(spans) + " |")


ORDER_WINDOW = (1.4, 2.2)
VOLUME_GATE = 0.01


def detect() -> None:
    """Which wrong limits do three runs, or the volume of the voxels, give away?"""
    wall_m, contact, sand_m = 0.02, 800.0, 0.06
    ref_s = study.reference("plate", wall_m, contact, sand_m).solidification_time_s
    known: dict[tuple[int, float], float] = {}
    rows = []
    for ratio in np.linspace(8.05, 16.05, 17):
        h = wall_m / ratio
        for phase in (np.arange(20) + 0.5) / 20:
            times, volumes = [], []
            for width in (4 * h, 2 * h, h):
                centers = (np.arange(-2, 40) + 0.5) * width - phase * 4 * h
                layers = int(np.count_nonzero((centers > 0) & (centers < wall_m)))
                key = (layers, round(width, 9))
                if key not in known:
                    known[key] = study.run_solver(
                        study.plate(layers * width), width, contact, sand_m
                    ).solid_s
                times.append(known[key])
                volumes.append(layers * width / wall_m - 1.0)
            order = study.observed_order(*times)
            regular = order is not None and ORDER_WINDOW[0] <= order <= ORDER_WINDOW[1]
            fits = max(abs(v) for v in volumes[1:]) <= VOLUME_GATE
            same = abs(volumes[1] - volumes[2]) <= VOLUME_GATE
            rows.append((limit(times[1], times[2]) / ref_s - 1.0, regular, same, fits))
    table = np.array(rows)
    print(
        "| plates that lie anywhere, 8 to 16 fine voxels | places | error of the pair |\n"
        "|---|---|---|"
    )
    for label, chosen in (
        ("all", np.ones(len(rows), dtype=bool)),
        ("observed order in the window", table[:, 1] == 1),
        ("both grids have one volume", table[:, 2] == 1),
        ("one volume and the order in the window", (table[:, 1] == 1) & (table[:, 2] == 1)),
        ("both grids have the volume of the CAD body", table[:, 3] == 1),
    ):
        e = table[chosen, 0]
        print(
            f"| {label} | {e.size} | "
            + (f"{pct(e.min())} to {pct(e.max())} |" if e.size else "- |")
        )
    volume = {}
    path = Path(__file__).resolve().parents[2] / DATA
    for entry in json.loads(path.read_text(encoding="utf-8")):
        for r in entry["parts"].get("voxels-curved", []):
            volume[r["body"], str(r["contact_w_per_m2_k"]), float(r["voxels"])] = r["volume_ratio"]
    print("\n| curved pairs | volume on 2h and h | error of the pair |\n|---|---|---|")
    for (body, _, contact_name), runs in measured().items():
        for n, (t, r) in sorted(runs.items()):
            v = [volume.get((body, contact_name, m), math.nan) for m in (n / 2, n)]
            if n / 2 in runs and all(map(math.isfinite, v)):
                gate = "in" if max(abs(x - 1) for x in v) <= 2 * VOLUME_GATE else "out"
                print(
                    f"| {body}, {contact_name}, ({n / 2:g},{n:g}) "
                    f"| {pct(v[0] - 1)}, {pct(v[1] - 1)}"
                    f" {gate} | {pct(limit(runs[n / 2][0], t) / r - 1)} |"
                )


def chill_plate() -> None:
    """Plates between two chills, against the one-dimensional reference."""
    print(
        "| chill | wall | reference, s | "
        + " | ".join(f"{n}" for n in (2, 4, 8, 16))
        + " | pairs |"
    )
    print("|" + "---|" * 8)
    for name, chill in (("iron", CHILL_MEDIUM), ("copper", COPPER_LIKE_MEDIUM)):
        for wall_m in (0.02, 0.06):
            media, room_m = (study.METAL, chill), 2 * wall_m
            ref_s = study.reference(
                "plate", wall_m, 3000.0, room_m, media=media
            ).solidification_time_s
            t = [
                study.run_solver(
                    study.plate(wall_m), wall_m / n, 3000.0, room_m, media=media
                ).solid_s
                for n in (2, 4, 8, 16)
            ]
            pairs = [pct(limit(a, b) / ref_s - 1) for a, b in pairwise(t)]
            errors = " | ".join(pct(x / ref_s - 1) for x in t)
            print(f"| {name} | {1e3 * wall_m:g} mm | {ref_s:.2f} | {errors} | {', '.join(pairs)} |")


# --- the brackets ---------------------------------------------------------------------------


def coordinates(run: dict[str, Any]) -> tuple[FloatArray, FloatArray, FloatArray]:
    """The cell centers, ready to be broadcast."""
    axes = [
        run["origin_m"][i] + (np.arange(run["ids"].shape[i]) + 0.5) * run["voxel_m"]
        for i in range(3)
    ]
    return axes[0][:, None, None], axes[1][None, :, None], axes[2][None, None, :]


def part_masks(run: dict[str, Any], shape: Shape) -> dict[str, NDArray[np.bool_]]:
    """The parts of the bracket. Rib and plate are from the boss outwards, "far" away from it."""
    a = shape.lengths_m()
    x, _, z = coordinates(run)
    metal = np.isfinite(run["solid_s"])
    beside = x > a["boss_x"] + a["half_boss"]
    far = x > a["boss_x"] + 2.5 * a["half_boss"] + a["half_riser"]
    base, top = z < a["base"], z > a["rib_top"]
    return {
        "all": metal,
        "riser": metal & top,
        "boss": metal & ~base & ~top & ~beside,
        "rib": metal & ~base & ~top & beside,
        "rib, far": metal & ~base & ~top & far,
        "plate": metal & base & beside,
        "plate, far": metal & base & far,
    }


def part_times(run: dict[str, Any], shape: Shape) -> dict[str, float]:
    """The last solidification time of every part."""
    return {k: float(np.max(run["solid_s"][m])) for k, m in part_masks(run, shape).items()}


def available(folder: Path, name: str) -> dict[float, dict[str, Any]]:
    """All runs of ``name`` that exist."""
    ns = sorted(float(p.stem.rsplit("-", 1)[1]) for p in folder.glob(f"{name}-[0-9]*.npz"))
    return {n: load(folder, name, n) for n in ns}


def reference_value(values: dict[float, float]) -> float:
    """The limit of the two finest grids that differ by a factor of 2, with the assumed order."""
    n = max(k for k in values if k / 2 in values)
    return float(limit(values[n / 2], values[n]))


def parts(folder: Path) -> None:
    """Times per part: every grid and every pair against the finest pair (not independent)."""
    for name, shape in NAMES.items():
        runs = available(folder, name)
        if len(runs) < 3:
            continue
        times = {n: part_times(r, shape) for n, r in runs.items()}
        exact = times
        if name == "misfit":  # its reference is the same casting on grids that fit
            exact = {
                n: part_times(r, NAMES["fit11"]) for n, r in available(folder, "fit11").items()
            }
        pairs = [(n / 2, n) for n in times if n / 2 in times]
        print(f"\n**{name}**, finest pair {pairs[-1]}\n")
        print("| part | limit, s | layer/voxel | " + " | ".join(f"n={n:g}" for n in times), end="")
        print(" | " + " | ".join(f"({a:g},{b:g})" for a, b in pairs) + " | order |")
        print("|" + "---|" * (4 + len(times) + len(pairs)))
        for part in times[1.0]:
            ref_s = reference_value({n: t[part] for n, t in exact.items()})
            errors = [pct(t[part] / ref_s - 1) for t in times.values()]
            two = [pct(limit(times[a][part], times[b][part]) / ref_s - 1) for a, b in pairs]
            order = (
                study.observed_order(*(times[n][part] for n in (1.0, 2.0, 4.0)))
                if 4.0 in times
                else None
            )
            layer = layer_voxels(ref_s, runs[1.0]["voxel_m"])
            print(
                f"| {part} | {ref_s:.1f} | {layer:.2f} n | " + " | ".join(errors + two),
                f"| {'none' if order is None else f'{order:.2f}'} |",
            )
        volume = {n: runs[n]["metal_cells"] * runs[n]["voxel_m"] ** 3 for n in runs}
        fine = max(volume)
        print(
            "volume against the finest grid: ",
            {n: pct(v / volume[fine] - 1) for n, v in volume.items()},
        )


def blocks(field: FloatArray, by: int = 2) -> FloatArray:
    """The mean of ``by`` x ``by`` x ``by`` cells; NaN if one of them has no value."""
    a, b, c = (size // by for size in field.shape)
    cut = field[: a * by, : b * by, : c * by]
    mean: FloatArray = cut.reshape(a, by, b, by, c, by).mean(axis=(1, 3, 5))
    return mean


def spread(error: FloatArray) -> str:
    """Median, 95 % and largest size of an error, and its mean."""
    e = error[np.isfinite(error)]
    q = np.quantile(np.abs(e), (0.5, 0.95, 1.0))
    return f"{pct(e.mean())} | {100 * q[0]:.1f} | {100 * q[1]:.1f} | {100 * q[2]:.1f}"


def cells(folder: Path) -> None:
    """Solidification time per cell of the 2h grid, against the finest pair on the same cells."""
    print("| case | on cells of | result | mean | median | 95 % | max | no value |\n|" + "---|" * 8)
    for name in ("square", "round", "chill", "sleeve"):
        runs = available(folder, name)
        top = max(n for n in runs if n / 2 in runs)
        for a, b in ((1.0, 2.0), (2.0, 4.0)):
            if b >= top or (top / 2) % a:
                continue
            coarse, fine = runs[a]["solid_s"], blocks(runs[b]["solid_s"])
            ref = limit(
                blocks(runs[top / 2]["solid_s"], int(top / 2 / a)),
                blocks(runs[top]["solid_s"], int(top / a)),
            )
            two = limit(coarse, fine)
            lost = np.count_nonzero(np.isfinite(coarse) & ~np.isfinite(two)) / np.count_nonzero(
                np.isfinite(coarse)
            )
            metal = np.pad(np.isfinite(coarse), ((1, 1), (0, 0), (1, 1)))
            metal = np.pad(metal, ((0, 0), (1, 1), (0, 0)), mode="edge")  # the plane of symmetry
            inner = metal[1:-1, 1:-1, 1:-1]
            bare = sum(
                (~np.roll(metal, shift, axis)[1:-1, 1:-1, 1:-1]).astype(int)
                for axis in range(3)
                for shift in (1, -1)
            )
            for label, where in (("inside", bare == 0), ("face", bare == 1), ("edge", bare >= 2)):
                e = np.where(inner & where, two / ref - 1, np.nan)
                if np.any(np.isfinite(e)):
                    print(f"| {name} | n={a:g} | pair, {label} cells | {spread(e)} | |")
            print(f"| {name} | n={a:g} | fine run n={b:g} | {spread(fine / ref - 1)} | |")
            print(
                f"| {name} | n={a:g} | pair ({a:g},{b:g}) | {spread(two / ref - 1)} | {pct(lost)} |"
            )


def curves(folder: Path) -> None:
    """Thermocouples: largest difference in K from the finest pair, until 0.9 of the last time."""
    for name in ("square", "round", "chill"):
        runs = available(folder, name)
        top = max(n for n in runs if n / 2 in runs)
        until = 0.9 * float(np.nanmax(runs[top]["solid_s"]))
        at = np.linspace(0.02 * until, until, 1500)
        points = list(runs[top]["curves_k"])

        def curve(n: float, point: str, runs: Any = runs, at: Any = at) -> FloatArray:
            return np.asarray(np.interp(at, runs[n]["curve_s"], runs[n]["curves_k"][point]))

        print(
            f"\n**{name}**, K\n\n| result | "
            + " | ".join(points)
            + " |\n|"
            + "---|" * (len(points) + 1)
        )
        ref = {p: limit(curve(top / 2, p), curve(top, p)) for p in points}
        for label, make in (
            ("n=1", lambda p: curve(1.0, p)),
            ("n=2", lambda p: curve(2.0, p)),
            ("pair (1,2)", lambda p: limit(curve(1.0, p), curve(2.0, p))),
            ("n=4", lambda p: curve(4.0, p)),
            ("pair (2,4)", lambda p: limit(curve(2.0, p), curve(4.0, p))),
        ):
            print(
                f"| {label} | "
                + " | ".join(f"{np.max(np.abs(make(p) - ref[p])):.0f}" for p in points)
                + " |"
            )


def niyama(folder: Path) -> None:
    """Niyama value and isolated liquid regions on each grid."""
    for name in ("square", "chill"):
        runs = available(folder, name)
        if 4.0 not in runs:
            continue
        top = max(runs)
        base = blocks(runs[top]["niyama"], int(top))
        level = float(np.nanquantile(base, 0.2))
        print(
            f"\n**{name}**, against n={top:g}, cells of 8 mm; threshold "
            f"{level:.0f} (its lowest fifth)\n"
        )
        print(
            "| result | mean | median | 95 % | max | below the threshold on one grid only |\n|"
            + "---|" * 6
        )
        for label, field in (
            *((f"n={n:g}", blocks(r["niyama"], int(n))) for n, r in runs.items() if n in (1, 2, 4)),
            ("pair (1,2)", limit(runs[1.0]["niyama"], blocks(runs[2.0]["niyama"]))),
            ("pair (2,4)", limit(blocks(runs[2.0]["niyama"]), blocks(runs[4.0]["niyama"], 4))),
        ):
            both = np.isfinite(field) & np.isfinite(base)
            wrong = np.count_nonzero(
                (field < level)[both] != (base < level)[both]
            ) / np.count_nonzero(both)
            print(f"| {label} | {spread(field / base - 1)} | {100 * wrong:.0f} % |")
    for name in NAMES:
        for n, r in available(folder, name).items():
            found = [f"{s:.0f}-{e:.0f} s {1e6 * v:.2f} cm3" for s, e, v, _ in r["isolated"]]
            print(name, f"n={n:g}", len(found), found[:6])


# --- the cost of a stated accuracy ----------------------------------------------------------

STEP_S_PER_M2 = 0.5 * 7000.0 * 500.0 / (6.0 * 45.0)
"""Time step over the voxel size squared: half the step limit of a metal cell among metal cells."""

UPDATE_S = {1: 30e-9, 4: 10e-9}
"""Seconds per cell update of the present solver, on one and four threads."""

SAND_M, SAND_FOR_S = 0.040, 248.5
"""Sand around the casting for the freezing time of the small one; it grows with sqrt(time)."""

CASTINGS = {
    "square": "small, 120 mm, walls 16 to 24 mm",
    "medium": "medium, 400 mm, walls 53 to 80 mm",
    "medium-thin": "medium, 400 mm, walls 16 to 24 mm",
    "large": "large, 1200 mm, walls 160 to 240 mm",
    "large-thin": "large, 1200 mm, walls 16 to 24 mm",
}
OUTPUT_TIMES = 10
SPREAD_OF_THE_LIMIT = 0.01
"""Added to every error of a pair: how well the reference of the brackets itself is known."""


def work(shape: Shape, time_s: float, voxel_m: float) -> tuple[float, float, float]:
    """Cells, share of metal cells, and steps of the whole casting."""
    a = shape.lengths_m()
    sand_m = SAND_M * math.sqrt(time_s / SAND_FOR_S)
    box = (a["length"], 2 * a["half_width"], a["riser_top"])
    volume_m3 = math.prod(length + 2 * sand_m for length in box)
    rib_height = a["rib_top"] - a["base"]
    metal_m3 = (
        a["length"] * 2 * a["half_width"] * a["base"]
        + (2 * a["half_boss"]) ** 2 * rib_height
        + (a["length"] - 2 * a["half_boss"]) * 2 * a["half_rib"] * rib_height
        + (2 * a["half_riser"]) ** 2 * (a["riser_top"] - a["rib_top"])
    )
    return volume_m3 / voxel_m**3, metal_m3 / volume_m3, time_s / (STEP_S_PER_M2 * voxel_m**2)


def n_for(errors: dict[float, float], target: float, least: float) -> float:
    """The ``n`` at which the size of the error falls to ``target``: a power law between the
    grids, with :data:`ORDER` beyond them, and never coarser than ``least``."""
    known = {n: max(abs(e), 1e-4) for n, e in errors.items()}
    inside = [n for n, e in known.items() if e <= target and n > min(known)]
    if inside:
        fine = min(inside)
        coarse = max(n for n in known if n < fine)
        if known[coarse] <= target:
            return max(least, coarse)
        slope = math.log(known[coarse] / known[fine]) / math.log(fine / coarse)
        return max(least, coarse * float((known[coarse] / target) ** (1.0 / slope)))
    last = max(known)
    return max(least, last * float((known[last] / target) ** (1.0 / ORDER)))


def bracket_errors(folder: Path, name: str) -> tuple[float, dict[str, list[dict[float, float]]]]:
    """Limit of the last time; errors of one run and of pairs, for the last time and the parts."""
    source = "square" if name.endswith("-thin") else name  # the same walls
    times = {n: part_times(r, NAMES[source]) for n, r in available(folder, source).items()}
    found: dict[str, list[dict[float, float]]] = {}
    for part in times[1.0]:
        ref_s = reference_value({n: t[part] for n, t in times.items()})
        one = {n: t[part] / ref_s - 1 for n, t in times.items()}
        pairs = {
            n: abs(limit(times[n / 2][part], t[part]) / ref_s - 1) + SPREAD_OF_THE_LIMIT
            for n, t in times.items()
            if n / 2 in times and n < max(times)
        }
        found[part] = [one, pairs]
    own = {n: last_s(r) for n, r in available(folder, name).items()}
    if len(own) > 2:
        return reference_value(own), found
    n = max(own)
    return own[n] / (1.0 + found["all"][0][n]), found


def cost(folder: Path) -> None:
    """Cells, steps, memory and run time for a stated accuracy."""
    for what in ("last time", "every part"):
        print(
            f"\n**{what}**\n\n| casting | limit, s | accuracy | runs | h, mm "
            "| cells, M | metal | steps "
            "| 1 thread | 4 threads | memory, GB | speed-up | 4 threads / speed-up |\n|"
            + "---|"
            * 13
        )
        for name, label in CASTINGS.items():
            time_s, errors = bracket_errors(folder, name)
            shape = NAMES[name]
            wanted = (
                ["all"]
                if what == "last time"
                else ["riser", "boss", "rib", "plate", "rib, far", "plate, far"]
            )
            for target in (0.02, 0.05, 0.10):
                for runs, which, least in (("1", 0, 1.0), ("2", 1, 2.0)):
                    n = max(n_for(errors[p][which], target, least) for p in wanted)
                    h = shape.grid_m / n
                    count, metal, steps = work(shape, time_s, h)
                    updates = count * steps * (1.0 if runs == "1" else 33.0 / 32.0)
                    memory = count * (74 + 28 * metal + 16 * OUTPUT_TIMES)
                    print(
                        f"| {label} | {time_s:.0f} | {target:.0%} | {runs} "
                        f"| {1e3 * h:.1f} | {count / 1e6:.2f} "
                        f"| {metal:.0%} | {steps:.0f} | {duration(updates * UPDATE_S[1])} "
                        f"| {duration(updates * UPDATE_S[4])} | {memory / 1e9:.1f} | | |"
                    )


def duration(seconds: float) -> str:
    """A time in the unit a person would use."""
    for unit, size in (("d", 86400.0), ("h", 3600.0), ("min", 60.0)):
        if seconds >= size:
            return f"{seconds / size:.1f} {unit}"
    return f"{seconds:.0f} s" if seconds >= 1 else "< 1 s"


def main(argv: list[str]) -> int:
    """Print the table that is asked for."""
    simple = {
        "bodies": bodies,
        "needed": needed,
        "misfit-plate": misfit_plate,
        "chill-plate": chill_plate,
        "detect": detect,
    }
    if argv[0] in simple:
        simple[argv[0]]()
    else:
        {"parts": parts, "cells": cells, "curves": curves, "niyama": niyama, "cost": cost}[argv[0]](
            Path(argv[1])
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
