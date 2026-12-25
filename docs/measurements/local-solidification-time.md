# Local solidification time and the voxel size

The local solidification time of a cell is the time between its liquidus and its solidus. This page
([#2622](https://github.com/mrapp-pl/mrfoundry/issues/2622)) measures its error in casts in sand and next to a chill. It
gives the reason for the limit of 4 voxels in the warning `freezing_zone_voxels`
(`packages/mrf-solid/src/mrfoundry/solid/local_time_check.py`).

**All materials are fictitious.** The errors are those of the grid, not of the model.

## Result

- **The last solidification time can be right while the local times are not.** A plate with 16 voxels across froze
  within 0.3 % of the reference, but its local times were up to 70 % too long with a freezing range of 2 K. No other
  warning came.
- **The width of the freezing zone in voxels tells where.** Below 4 voxels the errors are large and scattered.
- **From 4 voxels on** the local time of 9 of 10 cells was less than 5 % too long in runs without a grid warning, and at
  most 11 % in this set. In runs with a grid warning the errors were larger here too: that warning is about the heat
  that the sand or the metal takes up, and it stays necessary.
- **A narrow freezing range cannot be resolved with any voxel size in use.** With 2 K the zone was thinner than a voxel
  in most cells, also with 16 voxels across the wall. The warning then says so and gives no advice about voxels.

## Measure

```text
voxels = freezing width of the alloy / (temperature gradient * longest edge of a voxel)
```

It is taken in each metal cell when half of its freezing heat is gone. Gradient and freezing width are those of the
[Niyama value](niyama.md). In metal one or two cells thick the gradient is not known, and the cell is not judged.

## Method

Each case ran with 4, 8 and 16 voxels across a wall of 20 mm. The reference is the same solver with 32, averaged over
the coarse cells. So this is no exact solution: the reference has the same kind of error, and the true errors are
probably larger. That holds most for narrow ranges, where 32 voxels do not resolve the zone either. All walls are a
whole number of voxels.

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
to 4 voxels: 3 to 38 % for the middle 8 of 10 cells.

**Limit.** With 4 voxels the cells without the warning were within 11 % when the grid itself was fine enough. The 10
other cases, which did not set the limit, gave no larger error there: at most 11 %, and 7 % above 8 voxels.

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

These 12 steps come before the metal passes the middle of its range. A cell that passes costs more, but it passes once,
or a few times if it warms up again. The extremes, measured apart:

- One million metal cells that all pass in the same step: 0.28 s, once.
- A whole run of the cube with a range of 50 K, 110 592 cells and 20 062 steps: 0.54 s of 46.5 s.

## Not covered

- Real alloys and a comparison with a measured cast.
- Walls that do not fit the grid, and curved surfaces.
- Metal one or two voxels thick, where the check is silent.

## How to repeat it

```bash
uv run python tools/local_time_study.py all
```

This takes about 15 minutes on one core. Its output is in
[`output.txt`](data/local-solidification-time-2026-12-25/output.txt), with one line per run. Measured on 2026-12-25 in a
Linux container with 4 virtual cores and Python 3.13.
