# Local solidification time and the voxel size

The local solidification time of a cell is the time between its liquidus and its solidus. This page
([#2622](https://github.com/mrapp-pl/mrfoundry/issues/2622)) measures its error in castings in sand and next to a chill.
It gives the reason for the limit of 4 voxels in the warning `freezing_zone_voxels`
(`packages/mrf-solid/src/mrfoundry/solid/local_time_check.py`).

**All materials are fictitious.** The errors are those of the grid, not of the model.

## Result

- **The last solidification time can be right while the local times are not.** A plate with 16 voxels across froze
  within 0.3 % of the reference, but with a freezing range of 2 K its local times were up to 174 % too long. No other
  warning came.
- **The width of the freezing zone in voxels tells where.** Below 4 voxels the errors are large and scattered.
- **From 4 voxels on** the local time of 9 of 10 cells was less than 5 % longer than with 32 voxels across the wall, in
  runs without a grid warning, and at most 11 % in this set. In runs with a grid warning the errors were larger here
  too: that warning is about the heat that the sand or the metal takes up, and it stays necessary.
- **A very narrow freezing range was not resolved.** With 2 K the zone was thinner than a voxel in most cells with 8 and
  16 voxels across the wall.
- **The warning is too strict for an alloy that releases a small share of its heat in a narrow step**, such as a
  eutectic remainder. See "A narrow step in a wide range".

## Measure

```text
voxels = freezing width of the alloy / (temperature gradient * longest edge of a voxel)
```

It is taken in each metal cell when half of its freezing heat is gone. Gradient and freezing width are those of the
[Niyama value](niyama.md). In metal one or two cells thick the gradient is not known, and the cell is not judged.

## Method

Each case ran with 4, 8 and 16 voxels across a wall of 20 mm. The reference is the same solver with 32, averaged over
the coarse cells. All walls are a whole number of voxels.

**So the errors in the tables are too small**, most of all for narrow ranges, which 32 voxels do not resolve either. Two
plates with h = 300 were also compared with 128 voxels (part `fine`). Largest error of the local time:

| Range | Voxels | Against 32 (%) | Against 128 (%) |
|---|---|---|---|
| 10 K | 8 | +38 | +46 |
| 10 K | 16 | +14 | +23 |
| 2 K | 8 | +158 | +273 |
| 2 K | 16 | +70 | +174 |

| Cases | Bodies | Freezing |
|---|---|---|
| 15 that set the limit | plate with h = 300 and 3000 W/(m2 K), cube with h = 300, in sand | even over 100, 50, 25, 10 and 2 K |
| 10 that did not | T joint; plate between sand and a chill; T joint and cube with a curved enthalpy | even over 100, 40 and 10 K; 40 % of the heat in the last 10 K; most heat near the liquidus and a long tail |

## Errors by the width of the zone

All cells of the runs **without** a grid warning. The 23 runs in which `freezing_zone_voxels` is the only warning about
the grid are among them:

| Zone (voxels) | Cells | 1 of 10 below (%) | Median (%) | 9 of 10 below (%) | Largest (%) |
|---|---|---|---|---|---|
| 0 to 1 | 537 | +10 | +37 | +59 | +115 |
| 1 to 2 | 618 | +7.6 | +14 | +54 | +158 |
| 2 to 4 | 1728 | +2.4 | +5.6 | +15 | +55 |
| 4 to 8 | 2410 | +1.0 | +2.4 | +4.7 | +11 |
| above 8 | 4395 | +0.4 | +0.7 | +2.4 | +6.6 |

The same **with** a grid warning:

| Zone (voxels) | Cells | 1 of 10 below (%) | Median (%) | 9 of 10 below (%) | Largest (%) |
|---|---|---|---|---|---|
| 0 to 1 | 145 | +25 | +66 | +150 | +418 |
| 1 to 2 | 111 | +13 | +27 | +126 | +157 |
| 2 to 4 | 378 | +9.2 | +17 | +71 | +484 |
| 4 to 8 | 174 | +6.2 | +10 | +17 | +41 |
| above 8 | 116 | +4.5 | +8.1 | +11 | +28 |

Fine grids have more cells, so they count more. The message of the warning gives the numbers of all runs together for 1
to 4 voxels: 3 to 38 % for the middle 8 of 10 cells. It says "at least" because of the coarse reference.

**Limit.** With 4 voxels the cells above the limit were within 11 % when the grid itself was fine enough. That holds for the 10 cases that did not set the limit too: the tables hold both groups together.

## A narrow step in a wide range

The freezing width belongs to the steepest part of the enthalpy curve. Plate with h = 300, a range of 80 K, and a share
of the heat released in the last 0.1 K (part `step`):

| Share | Voxels | Median zone (voxels) | Local time, median (%) | Largest (%) |
|---|---|---|---|---|
| 1 % | 8 | 3.3 | +1.6 | +2.3 |
| 5 % | 8 | 0.69 | +2.2 | +3.4 |
| 5 % | 16 | 1.3 | +0.6 | +1.2 |
| 30 % | 8 | 0.12 | +5.1 | +7.8 |
| 50 % | 16 | 0.14 | +2.5 | +4.5 |

All these runs warn, although the times are far better than in the tables above. The message therefore says that the
time *can* be too long. It says that the time is largely that of crossing a voxel only when the whole zone between
liquidus and solidus is thinner than 1.25 voxels. That value is a little above 1 because with a range of 2 K and 4
voxels across the wall the median zone was 1.1 voxels. A zone can be that thin because the range is narrow or because
the gradient is steep, as next to a chill. In the second case smaller voxels help: with a range of 40 K the median error
next to the chill fell from 74 to 33 and 10 %.

## When the warning comes

It came in 59 of the 75 runs. It stayed away with a range of 100 K in the plates, the cube and the joint, with 50 K in
the plate with h = 300, and with 25 K in that plate with 16 voxels. Next to the chill it came in every run. Its text
gives the share of the metal, which was 1 % or less in the best of the runs with the warning.

## Cost

Measured with `tools/bench_solidification_step.py --measure run --threads 4 --cores native` on 5 million cells, a fifth
of them metal, before and after the change:

| | Before | After |
|---|---|---|
| Time step | 7.1 to 8.9 ns per cell | 8.1 to 8.7 ns per cell |
| Between two steps, where the check runs | 1.6 to 1.7 ns per cell | 1.7 to 1.8 ns per cell |

The step itself is the same code; its difference is noise. The memory is 1 byte per cell and 5 bytes more per metal
cell, measured with `tracemalloc`: for 10 million cells, a fifth of them metal, that is 20 MB.

The benchmark takes 12 steps, which come before the metal passes the middle of its range. A cell that passes costs more,
but it passes once, or a few times if it warms up again. The extremes, measured apart:

- One million metal cells that all pass in the same step: 0.28 s, once.
- A whole run of the cube with a range of 50 K, 110 592 cells and 20 062 steps: 0.54 s of 46.5 s.

## Not covered

- Real alloys and a comparison with a measured casting.
- Walls that do not fit the grid, and curved surfaces.
- Metal one or two voxels thick. For an alloy with a freezing range the check is silent there.
- Voxels with unequal edges. The longest edge counts also when it lies across the gradient, so the warning can come too
  early.

## How to repeat it

```bash
uv run python tools/local_time_study.py all
uv run python tools/local_time_study.py step
uv run python tools/local_time_study.py fine
```

The first command takes about 15 minutes on one core. The output, with one line per run, is in
[`output.txt`](data/local-solidification-time-2026-12-25/output.txt),
[`step.txt`](data/local-solidification-time-2026-12-25/step.txt) and
[`fine.txt`](data/local-solidification-time-2026-12-25/fine.txt). Measured on 2026-12-25 in a Linux container with 4
virtual cores and Python 3.13.
