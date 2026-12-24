"""Benchmark the exact distance query of mrf-native (``mrfoundry.native.TriangleBvh``).

Usage::

    uv run python tools/bench_bvh_distance.py [--shapes torus plate sphere]
        [--triangles 100000] [--points 1e6] [--threads 1 4] [--batch-points N] [--json out.json]

Each case builds a closed surface of at least ``--triangles`` triangles, builds the tree and asks
for the distance from about ``--points`` points of a regular grid inside the solid, in grid
order, as an analysis of a voxel grid would. The shapes (all made here, none is a real part):

* ``torus``: walls of one thickness, the whole surface curved;
* ``plate``: a thin wavy plate, where the surface is always near;
* ``sphere``: hard for a tree of boxes alone, because all triangles are almost equally far from a
  point near the center. Only the points next to the center still need most of the triangles.

Each case runs in a process of its own (``spawn``), so its peak memory is its own. The peak is
that of the whole process (``native_peak_memory`` in ``tools/bench_edt.py``); the table also gives
its growth over the peak before the tree was built, when the mesh and the points exist already.
Without ``--batch-points`` all points go into one call.

The points are part of the memory of the process, at 24 bytes each, but not of the growth.

The numbers in this file are benchmark settings, not physical constants (AGENTS.md rule 2). Exit
codes: 0 when the run finished, 2 for bad arguments.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import multiprocessing
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bench_edt import native_peak_memory  # type: ignore[import-not-found]
from mrfoundry.native import TriangleBvh

Floats = NDArray[np.float64]
Ints = NDArray[np.int32]

SHAPES = ("torus", "plate", "sphere")

TORUS_RADIUS_M, TUBE_RADIUS_M = 0.1, 0.03
PLATE_EDGE_M, PLATE_THICKNESS_M, WAVE_HEIGHT_M, WAVES = 0.2, 0.01, 0.01, 3
SPHERE_RADIUS_M = 0.05


@dataclass(frozen=True)
class Case:
    """One benchmark case. ``batch_points`` 0 means one call for all points."""

    shape: str
    triangles: int
    points: int
    threads: int
    batch_points: int = 0


def _grid_faces(rows: int, columns: int) -> Ints:
    """Two triangles per cell of a grid of vertices that is closed in both directions."""
    row, column = np.meshgrid(np.arange(rows), np.arange(columns), indexing="ij")
    below, right = (row + 1) % rows, (column + 1) % columns
    a, b = row * columns + column, below * columns + column
    c, d = below * columns + right, row * columns + right
    faces = np.stack([np.stack([a, b, c], axis=-1), np.stack([a, c, d], axis=-1)], axis=2)
    return faces.reshape(-1, 3).astype(np.int32)


def _wave_m(x_m: Floats, y_m: Floats) -> Floats:
    turn = 2.0 * math.pi * WAVES / PLATE_EDGE_M
    return np.asarray(WAVE_HEIGHT_M * np.sin(turn * x_m) * np.cos(turn * y_m))


def make_mesh(shape: str, triangles: int) -> tuple[Floats, Ints]:
    """A closed surface of at least ``triangles`` triangles: vertices (m) and faces."""
    side = max(4, math.ceil(math.sqrt(triangles / 2.0)))
    if shape == "torus":
        around, tube = np.meshgrid(*[2.0 * np.pi * np.arange(side) / side] * 2, indexing="ij")
        ring = TORUS_RADIUS_M + TUBE_RADIUS_M * np.cos(tube)
        x, y, z = ring * np.cos(around), ring * np.sin(around), TUBE_RADIUS_M * np.sin(tube)
        return np.stack([x, y, z], axis=-1).reshape(-1, 3), _grid_faces(side, side)
    if shape == "sphere":
        # Closed in one direction only: the rows run from pole to pole.
        polar, around = np.meshgrid(
            np.linspace(0.0, np.pi, side + 1), 2.0 * np.pi * np.arange(side) / side, indexing="ij"
        )
        x, y = np.sin(polar) * np.cos(around), np.sin(polar) * np.sin(around)
        sphere = SPHERE_RADIUS_M * np.stack([x, y, np.cos(polar)], axis=-1)
        return sphere.reshape(-1, 3), _grid_faces(side + 1, side)[: 2 * side * side]
    if shape != "plate":
        raise ValueError(f"unknown shape: {shape}")
    # A closed band in x (top side, then bottom side back), and two flat ends in y.
    cells = max(4, math.ceil(math.sqrt(triangles / 4.0)))
    steps = np.linspace(0.0, PLATE_EDGE_M, cells + 1)
    band_x = np.concatenate([steps, steps[::-1]])
    lift = np.repeat([0.5, -0.5], cells + 1) * PLATE_THICKNESS_M
    x, y = np.meshgrid(band_x, steps, indexing="ij")
    vertices = np.stack([x, y, _wave_m(x, y) + lift[:, None]], axis=-1).reshape(-1, 3)
    columns = cells + 1
    faces = _grid_faces(len(band_x), columns).reshape(len(band_x), columns, 2, 3)
    top = np.arange(cells)
    bottom = 2 * cells + 1 - top
    a, b, c, d = (row * columns for row in (top, top + 1, bottom - 1, bottom))
    first_end = np.concatenate([np.column_stack([a, c, b]), np.column_stack([a, d, c])])
    last_end = np.concatenate([np.column_stack([a, b, c]), np.column_stack([a, c, d])]) + cells
    sides = faces[:, :cells].reshape(-1, 3)
    return vertices, np.concatenate([sides, first_end, last_end]).astype(np.int32)


def make_points(shape: str, count: int) -> Floats:
    """About ``count`` points of a regular grid inside the solid, in grid order (x slowest)."""
    if shape == "torus":
        half = np.array([TORUS_RADIUS_M + TUBE_RADIUS_M] * 2 + [TUBE_RADIUS_M])
        lo, hi = -half, half
        volume = 2.0 * math.pi**2 * TORUS_RADIUS_M * TUBE_RADIUS_M**2
    elif shape == "sphere":
        lo, hi = np.full(3, -SPHERE_RADIUS_M), np.full(3, SPHERE_RADIUS_M)
        volume = 4.0 / 3.0 * math.pi * SPHERE_RADIUS_M**3
    else:
        reach = WAVE_HEIGHT_M + 0.5 * PLATE_THICKNESS_M
        lo, hi = np.array([0.0, 0.0, -reach]), np.array([PLATE_EDGE_M, PLATE_EDGE_M, reach])
        volume = PLATE_EDGE_M**2 * PLATE_THICKNESS_M
    spacing = (volume / count) ** (1.0 / 3.0)
    axes = [np.arange(a + 0.5 * spacing, b, spacing) for a, b in zip(lo, hi, strict=True)]
    # Slab by slab into one array with room to spare (memory that is never written is not used), so
    # that making the points does not need more memory than the query and hide its peak.
    points = np.empty((sum(len(axis) for axis in axes) ** 2 + 2 * count, 3))
    size = 0
    y, z = (g.ravel() for g in np.meshgrid(axes[1], axes[2], indexing="ij"))
    for value in axes[0]:
        x = np.full_like(y, value)
        if shape == "torus":
            inside = (np.hypot(x, y) - TORUS_RADIUS_M) ** 2 + z**2 < TUBE_RADIUS_M**2
        elif shape == "sphere":
            inside = x**2 + y**2 + z**2 < SPHERE_RADIUS_M**2
        else:
            inside = np.abs(z - _wave_m(x, y)) < 0.5 * PLATE_THICKNESS_M
        slab = np.column_stack([x[inside], y[inside], z[inside]])
        points[size : size + len(slab)] = slab
        size += len(slab)
    return points[:size]


def run_case(case: Case) -> dict[str, Any]:
    """Run one case in this process."""
    vertices, faces = make_mesh(case.shape, case.triangles)
    points = make_points(case.shape, case.points)
    before, source = native_peak_memory()
    start = time.perf_counter()
    bvh = TriangleBvh(vertices, faces)
    built = time.perf_counter()
    batch = case.batch_points or max(1, len(points))
    largest_m = 0.0
    for first in range(0, len(points), batch):
        distance, _ = bvh.nearest(points[first : first + batch], threads=case.threads)
        largest_m = max(largest_m, float(distance.max()))
    done = time.perf_counter()
    peak, _ = native_peak_memory()
    return {
        **asdict(case),
        "triangles": len(faces),
        "points": len(points),
        "build_s": built - start,
        "query_s": done - built,
        "peak_bytes": peak,
        "growth_bytes": None if peak is None or before is None else peak - before,
        "memory_source": source,
        "largest_distance_m": largest_m,
    }


def run_isolated(case: Case) -> dict[str, Any]:
    """Run one case in a fresh process, so that its peak memory is its own."""
    context = multiprocessing.get_context("spawn")
    with concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=context) as pool:
        return pool.submit(run_case, case).result()


def _megabytes(value: int | None) -> str:
    return "n/a" if value is None else f"{value / 1e6:.0f}"


def results_table(rows: Sequence[dict[str, Any]]) -> str:
    """The results as a Markdown table."""
    lines = [
        "| Shape | Triangles | Points | Threads | Build (s) | Query (s) | Time per point (us) "
        "| Peak memory (MB) | Growth (MB) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        per_point_us = 1e6 * row["query_s"] / max(1, row["points"])
        lines.append(
            f"| {row['shape']} | {row['triangles']} | {row['points']} | {row['threads']} "
            f"| {row['build_s']:.2f} | {row['query_s']:.2f} | {per_point_us:.2f} "
            f"| {_megabytes(row['peak_bytes'])} | {_megabytes(row['growth_bytes'])} |"
        )
    return "\n".join(lines)


def _count(text: str) -> int:
    """A positive whole number; ``1e6`` is accepted too."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text}") from None
    if not (math.isfinite(value) and value >= 1.0 and value == int(value)):
        raise argparse.ArgumentTypeError(f"not a positive whole number: {text}")
    return int(value)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--shapes", nargs="+", choices=SHAPES, default=list(SHAPES))
    parser.add_argument("--triangles", type=_count, default=100_000)
    parser.add_argument("--points", type=_count, default=1_000_000)
    parser.add_argument("--threads", nargs="+", type=_count, default=[1, 4])
    parser.add_argument("--batch-points", type=_count, default=None, help="points per call")
    parser.add_argument("--json", type=Path, default=None, help="also write the results here")
    args = parser.parse_args(argv)
    if args.json is not None and not args.json.parent.is_dir():
        parser.error(f"--json: no such folder: {args.json.parent}")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    rows = []
    for shape in args.shapes:
        for threads in args.threads:
            case = Case(shape, args.triangles, args.points, threads, args.batch_points or 0)
            print(f"running {case}", file=sys.stderr)
            rows.append(run_isolated(case))
    print(results_table(rows))
    print(f"\nPeak memory: {rows[0]['memory_source']}.")
    if args.json is not None:
        args.json.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
