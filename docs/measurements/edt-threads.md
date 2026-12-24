# Threads of the distance transform

How the time of the distance transform (`edt` package) depends on the number of threads and on the shape of the grid
(issue #1993). **Result: it runs on one thread on every grid** (`EDT_THREADS` in
`packages/mrf-mesh/src/mrfoundry/mesh/resolution.py`, used by the thinnest-wall estimate and by the distance field of a
bare voxel grid; the exact distance to the surface of a casting does not come from this package). The values of the field were bit-identical for every number of threads.

## Machine and method

- **Machine:** one Linux container, Ubuntu 24.04.5 LTS, Intel Xeon Processor @ 2.10GHz, 4 virtual cores (1 thread per
  core), with nothing else running. `edt` 3.1.2, NumPy 2.5.5, Python 3.13.18. Measured on 2026-12-23.
- **Call:** `edt.edt(mask, anisotropy=(1e-3,) * 3, black_border=True, parallel=p)`, as in the program. The mask is a
  full block with one empty layer around it; the shape includes that layer.
- **Time:** the shortest run, in seconds. Column "runs" gives the number of runs with one thread and with more than one.
- "-" means not measured.

## Results

| Grid | Voxels | Runs | 1 thread | 2 threads | 3 threads | 4 threads |
|---|---:|---:|---:|---:|---:|---:|
| 1000 x 1000 x 3 | 3.0 M | 3 / 1 | 0.968 | 2.48 | - | 13.36 |
| 3 x 1000 x 1000 | 3.0 M | 3 / 3 | 0.989 | 2.653 | - | 12.885 |
| 1000 x 3 x 1000 | 3.0 M | 3 / 3 | 0.796 | 2.484 | - | 12.999 |
| 64 x 64 x 64 | 0.26 M | 3 / 3 | 0.015 | 0.033 | - | 0.132 |
| 144 x 144 x 144 | 3.0 M | 3 / 3 | 0.119 | 0.135 | - | 0.415 |
| 250 x 250 x 250 | 15.6 M | 3 / 3 | 0.492 | 0.606 | 0.642 | 0.981 |
| 400 x 400 x 400 | 64 M | 3 / 1 | 1.687 | 2.289 | - | 3.403 |
| 500 x 500 x 500 (above the cell limit) | 125 M | 1 / 1 | 3.189 | 4.582 | 4.288 | 5.077 |
| 600 x 600 x 60 | 21.6 M | 3 / 1 | 0.795 | 1.298 | - | 4.746 |
| 60 x 60 x 4000 | 14.4 M | 3 / 3 | 0.822 | 1.230 | 1.416 | 2.491 |
| 4000 x 60 x 60 | 14.4 M | 3 / 3 | 0.778 | 1.129 | 3.123 | 5.185 |

On all of these grids one thread is the fastest. On the flat grids 4 threads take 13 to 16 times as long.

The exceptions are the blocks at 256³ and 512³. Their axis lengths are powers of two, but that alone is not enough: the
block at 64³ and the ball at 256³ do not gain.

| Grid | Voxels | Runs | 1 thread | 2 threads | 3 threads | 4 threads |
|---|---:|---:|---:|---:|---:|---:|
| 256 x 256 x 256, block | 16.8 M | 3 / 3 | 1.607 | 1.620 | 1.309 | 1.198 |
| 256 x 256 x 256, ball | 16.8 M | 3 / 3 | 0.978 | 1.030 | - | 1.111 |
| 512 x 512 x 512, block (above the cell limit) | 134 M | 1 / 1 | 12.5 | 10.3 | 8.1 | 8.0 |

These grids are slow with one thread for their size: 250³ takes 0.492 s and 500³ takes 3.189 s. The likely reason is
that voxels a power of two apart compete for the same places in the processor cache (not checked with cache counters).
Four threads win back part of that: 25 % at 256³ and 36 % at 512³. They do not reach the time of the slightly smaller
grid on one thread, and the ball at 256³ gains nothing.

"Cell limit" is `MAX_CELLS` of `mrfoundry.mesh`, 100 million voxels: the program does not generate those two grids by
default.

## Cause

`edt` 3.1.2 puts one task into its thread pool for every scan line, and every task goes through one mutex
(`_binary_edt3dsq` in its `src/edt.hpp`, `src/threadpool.h`). A short line is less work than handing it over: a grid of
1000 x 1000 x 3 has a million lines of three voxels.

## Why one thread and no choice by shape

Among the measured grids that the program generates, only the block at 256³ gains from more threads, and it gains 0.4 s.
A rule for it would have to depend on the solid too (the ball does not gain). The other direction costs more than 12 s on
the measured grids.

## Limits

- One Linux machine. **Not measured on Windows**, and not with more than 4 cores.
- One version of `edt` (3.1.2). Measure again when it changes.
- Two solids, the block and the ball, and the ball on one grid only. No measured solid is a casting.
- 3 threads on the grids marked "-", and grids with a power of two on only one or two axes, were not measured.
- Where the table says 1 run, the spread is not known.

## Run it again

```bash
uv run python tools/bench_edt_threads.py
uv run python tools/bench_edt_threads.py --shape 250x250x250 256x256x256 60x60x4000 --threads 1 2 3 4
uv run python tools/bench_edt_threads.py --shape 256x256x256 --solid ball
```

Close other programs first. The table above comes from two one-off scripts with the same call and the same solids, not
from this tool, which was written afterwards. The tool uses the same number of runs for every thread count.
