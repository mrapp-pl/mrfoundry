"""Time of the distance transform of the ``edt`` package by number of threads and grid shape.

Usage::

    uv run python tools/bench_edt_threads.py [--shape 1000x1000x3 144x144x144]
        [--threads 1 2 4] [--repeat 3] [--solid block]

``tools/bench_edt.py`` times the pipeline, whose transform always runs on
``mrfoundry.mesh.resolution.EDT_THREADS``. This tool calls ``edt.edt`` itself, the way the
pipeline does (C-ordered mask, grid border outside), so it can compare thread counts. The
results and the rule taken from them are in ``docs/measurements/edt-threads.md``; run it on
another machine or another version of ``edt`` to check them there, with nothing else running.

A shape counts all voxels, the empty ones included. The solid is a block with one empty layer
around it, or with ``--solid ball`` an ellipsoid (a ball in a cube) that reaches 1/2.2 of the
grid from its center. The table gives the shortest of ``--repeat`` runs in seconds. Every field
is compared with that of the first thread count: exit code 1 when one differs in any bit.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import sys
import time
from collections.abc import Sequence
from importlib.metadata import version

import edt
import numpy as np
from numpy.typing import NDArray

DEFAULT_SHAPES = ((1000, 1000, 3), (3, 1000, 1000), (1000, 3, 1000), (144, 144, 144))
"""The four grids of about 3 million voxels of issue #1993."""

SPACING_M = (1e-3, 1e-3, 1e-3)
"""Voxel edges. A benchmark setting."""

_BALL_EXTENT = 2.2
"""Grid extent over the radius of the ball. A benchmark setting."""

SOLIDS = ("block", "ball")


def mask_of(shape: tuple[int, int, int], solid: str) -> NDArray[np.bool_]:
    """The mask of the solid on a grid of ``shape``, C-ordered."""
    if solid == "block":
        mask = np.zeros(shape, dtype=bool)
        mask[1:-1, 1:-1, 1:-1] = True
        return mask
    squared = np.zeros(shape, dtype=np.float32)
    for index, n in zip(np.ogrid[tuple(slice(n) for n in shape)], shape, strict=True):
        squared += ((index - n / 2) * (_BALL_EXTENT / n)).astype(np.float32) ** 2
    ball: NDArray[np.bool_] = squared < 1.0
    return ball


def measure(
    mask: NDArray[np.bool_], threads: Sequence[int], repeat: int
) -> tuple[list[float], bool]:
    """Shortest time per thread count, and whether all fields are bit-identical."""
    times_s: list[float] = []
    identical = True
    reference: NDArray[np.float32] | None = None
    for count in threads:
        best_s = float("inf")
        for _ in range(repeat):
            start = time.perf_counter()
            field = edt.edt(mask, anisotropy=SPACING_M, black_border=True, parallel=count)
            best_s = min(best_s, time.perf_counter() - start)
        times_s.append(best_s)
        if reference is None:
            reference = field
        identical = identical and np.array_equal(reference, field)
    return times_s, identical


def _shape(text: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"(\d+)x(\d+)x(\d+)", text, flags=re.ASCII)
    if match is None or min(map(int, match.groups())) < 3:
        raise argparse.ArgumentTypeError(f"must be NXxNYxNZ, each at least 3, got {text!r}")
    nx, ny, nz = map(int, match.groups())
    return nx, ny, nz


def _count(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {text!r}")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bench_edt_threads",
        description="Time of the edt distance transform by number of threads and grid shape.",
    )
    parser.add_argument("--shape", nargs="+", type=_shape, default=list(DEFAULT_SHAPES))
    parser.add_argument("--threads", nargs="+", type=_count, default=[1, 2, 4])
    parser.add_argument("--repeat", type=_count, default=3)
    parser.add_argument("--solid", choices=SOLIDS, default=SOLIDS[0])
    args = parser.parse_args(argv)

    print(
        f"edt {version('edt')}, NumPy {np.__version__}, Python {platform.python_version()}, "
        f"{platform.system()} {platform.machine()}, {os.cpu_count()} logical processors"
    )
    print(f"{args.solid}, shortest of {args.repeat} runs, seconds\n")
    print("| grid | voxels | " + " | ".join(f"threads: {n}" for n in args.threads) + " | same |")
    print("|---|" + "---:|" * (len(args.threads) + 1) + "---|")
    all_identical = True
    for shape in args.shape:
        mask = mask_of(shape, args.solid)
        times_s, identical = measure(mask, args.threads, args.repeat)
        all_identical = all_identical and identical
        cells = " | ".join(f"{t:.3f}" for t in times_s)
        name = " x ".join(map(str, shape))
        print(f"| {name} | {mask.size} | {cells} | {'yes' if identical else 'NO'} |", flush=True)
    return 0 if all_identical else 1


if __name__ == "__main__":
    sys.exit(main())
