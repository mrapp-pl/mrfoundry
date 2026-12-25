# (a) A grid that is fine at the casting and coarse in the sand

All materials are fictitious. Code: `graded_grid.py` (method, derivation), `graded_step.cpp`, `graded_study.py` (runs). "Updates" are cells times steps. The machine was shared with other work, so times are processor times and rough.

> **Read [review-a.md](review-a.md) with this page.** A review corrected three statements: `4,4` can change the last time by up to 0.86 %, the "1/20" below is 6 times in a fair comparison, and finer sand without an area correction makes curved walls with a contact resistance worse. Its second round found that finer sand also makes oblique walls worse, even with the correction. The page for a decision is [sand-grid.md](sand-grid.md).

## In short

- **Blocks of 2x2x2, 4x4x4, ... work and are better than cell widths per axis.** The scheme stays explicit, closes the heat balance to 1e-15 and keeps the maximum principle. Without coarse cells it gives the bits of `NativeUpdateStep`.
- **Fine layers needed, at every level:** 4 for a change below 1 %, 12 for below 0.1 % (last solidification time).
- **Cells:** 7 to 11 times fewer at 100 million cells and 40 mm of sand, 23 to 44 times with 100 mm. The number of steps does not change: the metal sets it. Metal is then one to two thirds of the cells, which bounds what any further work on the sand can save.
- **The reverse idea helps walls along the grid.** Sand cells of HALF the metal voxel at the contact, coarser ones behind, cost 1.0 to 1.5 times the updates of the uniform grid and remove 72 to 75 % of its error on a cube of 8 voxels (+9.5 to +22 % becomes +2.3 to +6.2 %). That is the error of a uniform grid of half the voxel, for 1/20 of its updates.

## The two variants

| | Widths per axis | Blocks (built) |
|---|---|---|
| fine region | the whole box of the metal and its planes through the domain | follows the contact |
| cells saved, 1e6 / 1e7 / 1e8 cells, 40 mm of sand | 1.9 / 2.7 / 3.5 | 4.9 / 8.9 / 10.7 |
| the same, 100 mm of sand | 4.1 / 7.3 / 11.4 | 10.5 / 26.4 / 44.4 |
| flux at a face where the size changes | on one normal: second order | centers off the normal: first order, small here |
| stencil, results file | almost as today | new addressing, a new layout |

Both with 4 fine layers (widths growing by 1.2; `4,4,4,4`). Counted from `make_domain`; the voxels are 1.905, 0.870 and 0.404 mm (40 mm) and 3.077, 1.429 and 0.667 mm (100 mm). Widths per axis were only counted and run in 1D.

**A face between two levels** is inconsistent: the flux through one small face is wrong by a third of the gradient ALONG the face, at any voxel size. The four errors of a large face cancel, so the large cell gets the right heat, but the heat along the face changes within one layer of cells. Measured on a decaying cosine that is oblique to all faces: **first order** in the mean (1.06, 1.00) and at the face (0.98, 0.96), where the uniform grid has 2.00. My first derivation said second order; the run corrected it. Around a casting the gradient is nearly normal to the contact and this error is hidden by others: on the cube coarse sand behind 4 layers changes the last time by 0.1 to 0.5 %, no more than the 4 layers do in 1D, where it is absent.

## How many fine layers

Plate in sand (1D, implicit, no time error), change against the uniform grid of the same voxel; the number is kept at every level (`n,n,n,...`). Range over plates of 20 and 60 mm, voxels of 5 to 0.625 mm, h = 800 and perfect contact:

| Layers per level | Last time, largest change | Sand at 5 mm | Sand at 12 mm | Cells in 1e8, 40 mm |
|---:|---:|---:|---:|---:|
| 4 | +0.86 % | 10 K | 15 K | 9.4e6 |
| 6 | +0.46 % | 6 K | 6 K | - |
| 8 | +0.28 % | 3 K | 5 K | 12.1e6 |
| 12 | +0.09 % | 1 K | 1 K | 14.9e6 |
| 16 | +0.04 % | 0.3 K | 1 K | - |

- The change does not grow as the voxel shrinks, so the rule is one of LAYERS, not of millimeters. On a coarse grid fewer are enough: at 5 mm four layers change 0.05 %. Always longer, never shorter: coarse sand takes up heat too slowly.
- (i) 0.1 %: 12 layers. (ii) 1 %: 4 layers. Thermocouples: 1 K of the 1500 K range is 0.07 %, 15 K is 1 %.
- Smooth growth is cheaper than doubling in 1D: 8 layers, then x1.2 per cell, change 0.2 % or less with fewer cells.

## The brackets, against the present solver on the same grid and steps

| Case | Layers | Cells | Graded | Last time, % | Time per cell: mean / p99 / max, % | Sand: first cell / 5 / 12 mm, K | Gradient / Niyama p99, % |
|---|---|---:|---:|---:|---:|---:|---:|
| plain, 4 mm | `4,4` | 104000 | 36044 | 0.031 | 0.011 / 0.073 / 0.106 | 1.28 / 2.51 / 7.17 | 0.228 / 0.385 |
| chill, 4 mm | `4,4` | 104000 | 37304 | 0.019 | 0.006 / 0.041 / 0.069 | 1.18 / 2.40 / 7.27 | 0.120 / 0.225 |
| copper chill, 4 mm | `4,4` | 104000 | 37304 | 0.019 | 0.006 / 0.041 / 0.069 | 1.18 / 2.40 / 7.30 | 0.119 / 0.079 |
| sleeve and open top, 4 mm | `4,4` | 84000 | 35238 | 0.011 | 0.012 / 0.073 / 0.106 | 1.49 / 2.67 / 7.17 | 0.248 / 0.374 |
| half, 4 mm | `4,4` | 52000 | 18022 | 0.031 | 0.011 / 0.072 / 0.106 | 1.28 / 2.51 / 7.17 | 0.227 / 0.382 |
| all, 4 mm | `4,4` | 42000 | 18249 | 0.011 | 0.007 / 0.041 / 0.069 | 1.43 / 2.65 / 7.27 | 0.125 / 0.219 |
| thin sand, 4 mm | `4,4` | 42560 | 29071 | 0.005 | 0.002 / 0.017 / 0.021 | 0.00 / 0.00 / 0.00 | 0.070 / 0.100 |
| plain, 4 mm | `6,4` | 104000 | 49316 | 0.001 | 0.000 / 0.002 / 0.004 | 0.14 / 0.31 / 1.29 | 0.009 / 0.005 |
| plain, 2 mm | `4,4` | 832000 | 153028 | 0.207 | 0.173 / 0.465 / 0.734 | 2.54 / 7.20 / 8.90 | 0.904 / 0.667 |
| plain, 2 mm | `8,4` | 832000 | 248214 | 0.009 | 0.003 / 0.021 / 0.037 | 0.28 / 0.67 / 2.06 | 0.060 / 0.077 |
| all, 2 mm | `4,4` | 336000 | 83986 | 0.035 | 0.103 / 0.362 / 0.757 | 2.77 / 7.22 / 8.30 | 0.721 / 0.606 |
| all, 2 mm | `8,4` | 336000 | 130466 | 0.003 | 0.002 / 0.012 / 0.023 | 0.30 / 0.68 / 2.08 | 0.039 / 0.064 |

- Every run: heat balance 2e-15 or better and one isolated region as in the reference. Checked over the whole run for `half` and `all`, also with finer sand: temperatures within 300 to 1800 K and no cell melted again.
- Same step as the reference, so none of this is a time error; the differences are those of the sand grid.
- `2,2` is too coarse: up to 0.7 % on the last time, 2.1 % on one cell and 45 K in the sand.

## Cost

| | Uniform, native | Uniform, this kernel | `4,4` | `8,4` |
|---|---:|---:|---:|---:|
| cells, plain, 2 mm | 832 000 | 832 000 | 153 028 | 248 214 |
| ns per own cell, 1 thread, rough | 27 | 15 | 14 | 14 |
| ms per step, rough | 22.7 | 12.2 | 2.2 | 3.5 |
| memory, bytes per own cell | 33 | 33 | 36 | 35 |
| updates with own steps (metal 1, sand up to 1/32) | 147 736 | | 59 634 | 71 072 |

- **Irregular addressing costs nothing measurable.** Faces are stored as runs of successive cells (15 to 22 faces per run here, 96 on the uniform grid), so a lookup serves a row. 3.7 bytes per cell hold the lists.
- The same kernel is 1.8 times faster than the native step on the uniform grid with the same bits. It keeps only one copy of the state, which the observers (they see old and new) do not allow as they are.
- Memory counts the state, work arrays and lists, not what the solver and its observers hold. At 1e8 cells with 40 mm and 12 layers: 0.54 GB for 14.9e6 cells against 3.3 GB. Building the grid needs 4 bytes per BASE cell in this prototype (0.4 GB).
- **With local time steps** (counted, no overhead, powers of two): 5.6 times fewer updates from local steps alone, 13.9 with `4,4`, 11.7 with `8,4`; at most 16.6 on this casting, where only metal is left. With a copper-like chill 24.6 alone and 65 with `4,4`. At 1e8 cells and 12 layers about 15 with 40 mm of sand (local steps alone 5.6) and 61 with 100 mm (7.3).
- **100 million cells are still not minutes.** At 0.404 mm the bracket needs about 200 000 steps: with 12 layers some 3.5 h on 4 threads, 1.6 h with local steps, by formula and not measured. The metal voxel decides that, hence the next section.

## Finer sand at the contact

Eighth of the 40 mm cube in 30 mm of sand; error of the last time against the extrapolated values of `solid-convergence.md` (not independent). `1/2` means sand cells of half the metal voxel at the contact:

| Voxels per edge | Sand | Cells | Updates, h = 300 | h = 300 | h = 3000 | perfect |
|---:|---|---:|---:|---:|---:|---:|
| 4 | uniform | 125 | 1.9e4 | +29.2 % | +58.5 % | +65.6 % |
| 4 | 1/2 `4,2` | 517 | 6.7e4 | +6.2 % | +14.2 % | +16.4 % |
| 8 | uniform | 1 000 | 1.0e6 | +9.5 % | +19.7 % | +22.4 % |
| 8 | **1/2 `4,2`** | 1 637 | **1.6e6** | **+2.3 %** | **+5.3 %** | **+6.2 %** |
| 8 | 1/2 everywhere | 7 552 | 7.1e6 | +2.2 % | +5.2 % | +6.1 % |
| 8 | 1/4 `4,4` | 6 369 | 8.1e6 | +0.4 % | +1.1 % | +1.3 % |
| 16 | **uniform** | 8 000 | **3.0e7** | **+2.8 %** | **+6.3 %** | **+7.3 %** |
| 16 | 1/2 `4,4` | 6 817 | 2.6e7 | +1.0 % | +2.2 % | +2.6 % |
| 32 | uniform | 64 000 | 9.6e8 | +0.9 % | +2.0 % | - |

- **Why it is cheap:** sand cells of half the voxel still allow steps 2.9 times those of the metal, so the number of steps stays (it fell by 7 to 13 % at 8 voxels). At 1/4 the sand sets the limit: 1.2 to 2.0 times the steps. At 1/8: 5 to 8 times.
- **The metal error remains and has the other sign.** At 4 voxels it is -3 to -5 % (row 1/8 of the raw output), so the -1 to 0 % of 1/4 there is luck. The curve in the center gets worse: 20 to 27 K against 12 to 17 K at 8 voxels. Sand at 5 mm gets better: 17 to 38 K against 70 to 116 K.
- In 1D (20 mm, h = 800, 8 voxels): uniform +2.1 %, 1/2 `8,4,2` +0.6 % with 19 cells instead of 32.

Bracket, half model, one staircase (4 mm) for all grids:

| Metal, sand at the contact | Cells | Steps | Updates | Last time | Against the last row | Mean over the cells |
|---|---:|---:|---:|---:|---:|---:|
| 4 mm, 4 mm (uniform, today) | 52 000 | 2 177 | 1.1e8 | 225.7 s | +5.7 % | 108.1 s |
| **4 mm, 2 mm `4,4`** | 53 617 | 2 096 | **1.1e8** | 217.3 s | **+1.8 %** | 99.4 s |
| 4 mm, 1 mm `4,4` | 203 949 | 2 818 | 5.7e8 | 214.7 s | +0.5 % | 96.8 s |
| 4 mm, 1 mm `8,4,4` | 331 146 | 2 814 | 9.3e8 | 214.3 s | +0.4 % | 96.6 s |
| 2 mm, 2 mm `8,4` (nearly uniform 2 mm, which takes 3.5e9) | 122 882 | 8 334 | 1.0e9 | 216.1 s | +1.2 % | 97.5 s |
| 2 mm, 1 mm `8,4,4` | 352 818 | 8 238 | 2.9e9 | 213.6 s | - | 94.9 s |

**Warning:** the contact area of voxel stairs is too large, which makes curved walls freeze up to 14 % too fast (issue #2408). Today the sand error hides a part of that. Finer sand removes the sand error only, so results on curved walls move away from today's and can end too short. The two belong together.

## Where it fails

- Thin sand: with 16 mm (4 cells of 4 mm) only the corners can be merged, 1.5 times fewer cells.
- Many thin walls, or a sleeve or chill on most of the surface: the fine layers fill the box. Chill and sleeve keep fine cells.
- Boxes that are no multiple of 4 or 8 cells keep a fine strip at the upper sides. A box rounded up would avoid it.
- Steep gradients along a coarse/fine face (first order there), for example hot sand below an open top. Not isolated.
- Two sands: refused. The builder does not yet keep their border out of the blocks.

## How it would enter the contracts

- **`material_domain`:** no change of the array. The levels are a function of the domain and of two settings (layers, refine), so a grid of cells can be derived in `mrf-solid` and noted in the provenance. For finer sand the domain keeps its voxel.
- **`UpdateStep.advance(old, new, dt)`:** the state must belong to the step. The arrays would hold cells, not the grid. The prototype fills the uniform arrays at every step to keep `solver.py` unchanged, and the times above leave that out.
- **Observers:** Niyama, crossing times and liquid regions read metal only, which stays on the grid of the domain. They need the metal cells of old and new, 6 % of today's arrays.
- **Thermocouples:** inside a coarse cell the gradient must be used, as here (`probe_weights`); its own value is off by up to half its width times the gradient.
- **Results file:** either expand sand to the uniform grid when saving (no change of format or viewers, large files, steps visible in the sand), or store cells with corner and level and a new version of the format; XDMF then needs an unstructured grid instead of `3DCoRectMesh`.
- `grid_check.py` counts voxels in the heated layer and must take the size of the first sand cells.

## Size and risk

About 500 lines of C++ (kernel, checks, threads), 500 of Python (builder, probes, limits), 500 of tests, and the change of the state in `solver.py`, which is the main risk. The kernel is the smaller one: the uniform grid is a test to the bit. The builder must work slab by slab, above all with finer sand, where the base grid has 8 times the cells.

## Decisions for partner A

1. Which change of a result by the sand grid is acceptable: 4 layers (below 1 %) or 12 (below 0.1 %)?
2. Finer sand at the contact as the default? It changes all results by several percent, towards the solution of the equations.
3. If so, before or together with the area correction of issue #2408?
4. May the results file hold sand on a coarser grid?

## Commands

```
uv run python tools/solid_speed/graded_study.py plate | interface | cube
uv run python tools/solid_speed/graded_study.py count --cells 1e6 1e7 1e8 --layers 4,4,4,4 8,8,8 12,12,12
uv run python tools/solid_speed/graded_study.py cases --voxel-mm 4 --layers "" 4,4 2,2
uv run python tools/solid_speed/graded_study.py cases --voxel-mm 2 --layers 4,4 8,4 --case plain all
uv run python tools/solid_speed/graded_study.py finer --case half --layers "" 1:4,4 1:8,4 2:4,4 2:8,4,4 2x8,4 2x1:8,4,4
uv run python tools/solid_speed/graded_study.py speed --voxel-mm 1 --layers "" 4,4,4 8,4 12,12 --threads 1 4 --steps 40
```
