# (ab) Local time steps on the graded grid, as one program

All materials are fictitious. Code: `graded_local.py` (scheme, what carries over, runs and commands), `graded_local.cpp`. It takes cells and faces from [a.md](a.md) and the rule "live, graded" from [b.md](b.md). SIZE is the edge of a cell, LEVEL the length of its step.

## In short

- **The combination works and needs no new idea.** Balance, maximum principle and bits carry over. **The errors add:** a face where size and level both change shows nothing new.
- **CPU time over the new native step (PR #2662) on the uniform grid: 0.45 (4 mm) and 0.24 (2 mm) with `8,4`.** The graded grid alone takes 0.95 and 0.45, local steps alone 0.55 and 0.46. So local steps halve the time of the graded grid once more, no better. In updates the gain is 7.1 and 10.8. The products of the single gains, 8.3 and 18.1, are too high.
- **Sand of half the voxel gets level 1**, with an own limit of 2.94 times that of the metal. `1:8,4` then takes 0.83 (4 mm) and 0.39 (2 mm) of the updates of today's uniform grid, but 2.1 and 0.97 of its CPU time.

## Runs

Errors are differences from (i) the present solver on the uniform grid and (ii) the same graded grid without local steps. Safety factor 0.5 everywhere. At 4 mm `12,12` has the errors of `8,4` with 2.00e7 (half) and 4.01e7 updates and a CPU ratio of 0.52. CPU: time over the new native step on the uniform grid, one thread, taken alternately, median of 7 or 11 rounds, on a loaded machine (rough, about 10 %; native 8 to 12 ns per cell). `sand`: largest difference of the thermocouples in the first cell / at 5 mm / at 12 mm.

| Case | Grid, steps | Cells | Updates | CPU ratio | Last time, % (i) / (ii) | p99 of cell times, % (i) / (ii) | Sand, K (i) | Sand, K (ii) |
|---|---|---:|---:|---:|---:|---:|---|---|
| half, 4 mm | uniform, present | 52 000 | 1.13e8 | 1 | | | | |
| | uniform, local | 52 000 | 2.16e7 | 0.56 | +0.025 | 0.10 | 0.3 / 0.3 / 0.3 | |
| | `8,4`, one step | 32 834 | 7.15e7 | 0.97 | +0.000 | 0.00 | 0.0 / 0.0 / 0.1 | |
| | **`8,4`, local** | 32 834 | **1.60e7** | **0.44** | +0.025 / +0.025 | 0.10 / 0.10 | 0.3 / 0.3 / 0.3 | 0.3 / 0.3 / 0.3 |
| | `1:8,4`, one step | 101 210 | 2.12e8 | 3.4 | -3.88 (a) | 29 (a) | 120 / 60 / 15 (a) | |
| | **`1:8,4`, local** | 101 210 | **9.36e7** | **2.0** | -3.87 (a) / +0.009 | 29 (a) / 0.12 | 120 / 60 / 15 (a) | 0.2 / 0.7 / 0.2 |
| plain, 4 mm | uniform, present | 104 000 | 2.26e8 | 1 | | | | |
| | uniform, local | 104 000 | 4.33e7 | 0.54 | +0.025 | 0.10 | 0.3 / 0.3 / 0.3 | |
| | `8,4`, one step | 65 668 | 1.43e8 | 0.94 | +0.000 | 0.00 | 0.0 / 0.0 / 0.1 | |
| | **`8,4`, local** | 65 668 | **3.21e7** | **0.46** | +0.025 / +0.025 | 0.10 / 0.10 | 0.3 / 0.3 / 0.3 | 0.3 / 0.3 / 0.3 |
| | `1:8,4`, local | 202 420 | 1.87e8 | **2.1** | -3.87 (a) / +0.009 | 29 (a) / 0.12 | 120 / 60 / 15 (a) | 0.2 / 0.7 / 0.2 |
| plain, 2 mm | uniform, present | 832 000 | 7.11e9 | 1 | | | | |
| | uniform, local | 832 000 | 1.31e9 | 0.46 | +0.011 | 0.07 | 0.3 / 0.2 / 0.3 | |
| | `8,4`, one step | 248 214 | 2.12e9 | 0.45 | +0.009 | 0.02 | 0.3 / 0.7 / 2.1 | |
| | **`8,4`, local** | 248 214 | **6.60e8** | **0.24** | +0.021 / +0.011 | 0.07 / 0.07 | 0.3 / 0.7 / 2.2 | 0.3 / 0.2 / 0.3 |
| | `12,12`, local | 387 584 | 7.93e8 | 0.29 | +0.011 / +0.011 | 0.07 / 0.07 | 0.3 / 0.2 / 0.4 | 0.3 / 0.2 / 0.3 |
| | `1:8,4`, one step | 739 684 | 6.25e9 | 1.5 | -1.12 (a) | 20 (a) | 77 / 24 / 4 (a) | |
| | **`1:8,4`, local** | 739 684 | **2.75e9** | **0.97** | -1.12 (a) / +0.004 | 19 (a) / 0.06 | 77 / 24 / 4 (a) | 0.2 / 0.2 / 0.1 |

(a) Mostly the error of the uniform sand grid that finer sand removes, not an error of `1:8,4`; see a.md, with its warning on curved walls.

- Against small steps (factor 0.05), plain 4 mm: `8,4` with local steps +0.032 %, p99 0.18 %; the present solver itself +0.007 %, 0.27 %. `1:8,4` against itself at 0.05: +0.017 %, 0.24 %; without local steps +0.008 %, 0.37 %.
- Every run: balance within 3e-15 of the latent heat at every step, 300 to 1800 K, no cell melted again, one isolated region as in the reference.

## Do the errors add?

Yes. Rest = (both) - (grid alone) - (steps alone) over all sand cells of `half`, 4 mm, at 20, 80 and 160 s, on the uniform grid. The largest values of the three times:

| Grid | Steps alone, K | Grid alone, K (b) | Rest, all sand | Rest, cells at a face where size and level change |
|---|---:|---:|---:|---:|
| `12,12` | 0.9 | 0.1 | below 0.01 | below 0.01 |
| `8,4` | 0.9 | 5.4 | 0.06 | 0.06 |
| `4,4` | 0.9 | 72 | 0.22 | 0.20 |
| `1:8,4` | 0.9 | 141 | 0.55 | 0.47 |

(b) Includes that a large cell has one value for all the cells it covers. The rest is a change of the small step error by the other grid, not an extra error at these faces: it is no larger there than elsewhere.

## Gain: measured against the product

| | Updates: grid x steps = product | **Updates, measured** | CPU: grid / steps alone | **CPU, measured** | Local steps on top of the grid, updates / CPU |
|---|---:|---:|---:|---:|---:|
| `8,4`, 4 mm | 1.58 x 5.23 = 8.3 | **7.1** | 1.05 / 1.8 | **2.2** | 4.5 / 2.1 |
| `1:8,4`, 4 mm | 0.53 x 5.23 = 2.8 | **1.2** | 0.31 / 1.8 | **0.49** | 2.3 / 1.6 |
| `8,4`, 2 mm | 3.35 x 5.41 = 18.1 | **10.8** | 2.2 / 2.2 | **4.2** | 3.2 / 1.9 |
| `12,12`, 2 mm | 2.15 x 5.41 = 11.6 | **9.0** | 1.5 / 2.2 | **3.4** | 4.2 / 2.4 |
| `1:8,4`, 2 mm | 1.14 x 5.41 = 6.2 | **2.6** | 0.65 / 2.2 | **1.03** | 2.3 / 1.6 |

- **Is there enough sand left for local steps?** Yes, for a factor of about 2. Both ideas save the same far sand, and the metal stays: with `8,4` it alone takes 42 % (4 mm) and 65 % (2 mm) of the updates. The finer the grid, the less remains.
- **Where the time goes** (2 mm, `8,4`, timers in a copy of the kernel, rough). An update costs 28 ns with local steps: faces inside a level 7, faces between levels 5, cells 12, temperatures found again for faster neighbors 3.5. With one step it costs 18 (14 without timers; native 10). The borders of levels are only 12 % of the faces but come in runs of 2.5 (inside a level 12, with one step 23) and cost 12 ns each instead of 2.5. Borders and temperatures are 30 % of the time. With one level for all cells this kernel takes 1.4 times the native step. **Estimate, not measured:** without that factor `8,4` with local steps would take about 0.32 (4 mm) and 0.17 (2 mm), the graded grid alone 0.7 and 0.32.

## Levels

- Sand of the voxel size: own limit 11.5 to 14 times that of the metal. Level 1 at the metal and 2 behind it (neighbors differ by one at most), then 3. Size 1: level 4 or 5; size 2: 6 to 8.
- **Sand of half the voxel: 3.09 at the metal, 2.94 behind: level 1.** It just misses level 2 and wastes a third of its limit.
- **Option, one more level for sand** (`reach`): steps up to 0.7 instead of 0.5 of the own limit, still inside the maximum principle. Gain of `1:8,4` at 4 mm 1.2 -> **2.1**, of `8,4` 7.1 -> 8.8 (4 mm) and 10.8 -> 12.1 (2 mm). Against (ii), `1:8,4`: last time +0.024 %, p99 0.18 %, sand 1.2 K. Worth taking for finer sand; for partner A to accept.

## Checks

- **Maximum principle:** the proof looks at one cell and the list of its faces; many small neighbors only make the list longer, and all are in its limit. 300 random grids (sizes up to 2 apart, any levels): no violation at 0.5 and 1.0 of the own limit; at 1.2 four beyond the range (up to 7.5 K) and five outside their table, so the test can fail. Balance within 8e-16.
- **Bits** (half, all, copper chill; `8,4`, `2,2`, `1:8,4`, `2:2,2`, uniform; 600 steps): levels 0 give those of the graded step; 1, 2 and 3 threads agree. Without coarse cells the metal has the bits of `local_steps.py`, sand in the middle of a step agrees to 3e-17 of the largest enthalpy. Not tested: speed on several threads, real materials, 1 mm, Niyama beyond p99 (0.85 % at 4 mm, as with local steps alone), other castings than the bracket. The timings need a build with PR #2662; the errors were run with the build before it, which gives the same bits (half, 400 steps).

## Against implicit steps (d1): where would this still win?

On few grids, and by little. Against the new native step, [review-d1.md](review-d1.md) gives FINE a gain of 2.2 (4 mm) and 7 (2 mm); the version advised there needs 1.6 times the steps, so about 1.4 and 4.4. The combination has 2.2 and 4.2: a tie with FINE at 4 mm, a loss at 2 mm. But an implicit step could use the graded grid too. If its cost per cell stays the same (an **estimate**, nobody built it), both have the same cells, and only the explicit work per cell grows with the number of metal steps: break-even with the advised version is then near 2000 steps with `8,4`, that is about 4 mm for this bracket, and at 2 mm that version is 3 to 4 times faster. Local steps keep an edge for **coarse grids (about 5 voxels per wall or fewer), for much sand around little metal, and where times of single cells, gradients or the first second matter**: their p99 is 0.2 % against up to 2.5 %, that of the gradient 0.9 % against 5.8 %, with a proven maximum principle and no solver tolerance. With thin sand or mostly metal they gain only 3.6 in updates, and break-even falls below 2000 steps. With a copper chill the combination takes 0.12 of the native time (local steps alone 0.14), a gain of 8.5; FINE would have about 16 (44 against the old step, scaled). For fine grids the graded grid is worth keeping and the local steps are not.
