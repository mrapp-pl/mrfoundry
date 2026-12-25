# Review of the stabilized explicit steps (d2)

By an agent that did not write the prototype. Its claims were fixed before the first run. All
materials are fictitious. The variant is first order, Gegenbauer polynomials (a = 5/2), growth 0.01
("G"). Where this file and `d2.md` differ, this file holds.

**Verdict.** The physics held. The speed did not: a stage of the prototype costs 2.5 to 2.8 steps of
the new native step (PR #2662), so whole runs of the plain bracket gain **1.04 times at 4 mm and 1.43
times at 2 mm**. The stop rule, set before the timing, was 2 times on the plain bracket. **The
prototype is dropped.**

## Speed

Gain in CPU time of whole runs without observers, one thread, taken alternately on a loaded machine.
"0.5" and "1" are the present solver at these safety factors; 0.5 is its default.

| Case | Prototype against 0.5 / 1 | Momentum in the native kernel against 0.5 / 1 | Steps at 0.5 / 1 / stages of G |
|---|---|---|---|
| plain, 4 mm (5 rounds) | **1.04 / 0.51** | 2.30 / 1.13 | 2177 / 1089 / 861 |
| plain, 2 mm (1 round) | **1.43 / 0.72** | 3.58 / 1.82 | 8545 / 4273 / 2192 |
| copper chill, 4 mm (1 round) | 2.11 / 1.08 | 4.58 / 2.35 | 17450 / 8725 / 3432 |

The third column is a scratch patch that the reviewer wrote after the prototype had failed; nobody
reviewed it. It puts the momentum into the native kernel, where a stage costs 1.03 to 1.14 steps. It
passes the rule against 0.5 and fails it against 1. With observers, plain at 4 mm: prototype 1.35,
patch 2.29, factor 1 alone 1.94.

**So about 2 times needs no new method,** only safety factor 1. But the default of 0.5 has a reason: up to
0.5 no pattern of cells can swing from step to step, above it that is possible
(`docs/theory/solidification-solver.md`). In a half space with a freezing range of 2 K the Niyama p99
is 86 % at factor 1 and 5 % at 0.5. The
last time then differs by +0.014 %, against +0.006 % at 0.5; the cell times p99 by 0.55 %, against 0.24 %.

## Claims

| Claim | Result |
|---|---|
| Maximum principle on a uniform grid, any number of stages | True; no gap found. The addition theorem stays TODO(source). |
| The same with mixed materials | **False as a guarantee**: a linear overshoot of 17 % of the range for one fast cell among slow ones, 9.5 % beside a prescribed face. |
| No temperature outside the start values in practice | True: no rejected stage in 219 random problems and all castings, with a plateau, a range of 1 K, chills of iron and copper and perfect contact. |
| A rejected stage leaves a valid state | True: 188 rejections in 40 hostile runs. |
| Balance per face | True, to rounding, against a second version. |
| Order of nearly equal zones | True: no flip in 13 pairs; gaps wrong by at most 0.003 points, 0.014 beside a chill or sleeve. |
| Liquid regions | True: 54 isolations, none lost or invented, starts within 0.2 s. |
| Results depend on the output times | No: the same bits with 0 to 400 output times, also inside a super step. |
| Threads, mirror images | The same bits for 1 to 4 threads; mirror images within 1.6e-15. |

## Accuracy

G / present solver at 0.5, against small steps:

| Case | Last time, % | Cell times p99, % | Niyama p99, % | First sand cell, K |
|---|---|---|---|---|
| plain | 0.078 / 0.006 | 0.43 / 0.24 | 4.1 / 0.9 | 1.5 / 0.8 |
| chill | 0.073 / 0.006 | 0.45 / 0.35 | 4.0 / 1.1 | 1.4 / 0.8 |
| copper chill | 0.081 / 0.000 | 0.11 / 0.03 | 2.9 / 0.1 | 0.3 / 0.1 |
| sleeve, open top | 0.074 / 0.005 | 0.28 / 0.15 | 3.9 / 0.8 | 1.5 / 0.8 |
| all | 0.069 / 0.006 | 0.44 / 0.35 | 3.4 / 0.9 | 1.4 / 0.8 |
| thin sand | 0.073 / 0.006 | 0.43 / 0.24 | 4.1 / 0.9 | 1.5 / 0.8 |
| half, 2 mm | 0.081 / 0.001 | 0.16 / 0.06 | 1.6 / 0.1 | 1.0 / 0.5 |
| half, h = 300 | 0.078 / 0.006 | 0.24 / 0.12 | 3.6 / 0.7 | 1.0 / 0.5 |
| half, h = 3000 | 0.089 / 0.007 | 0.58 / 0.34 | 3.4 / 0.9 | 2.0 / 1.1 |
| half, perfect contact | 0.092 / 0.007 | 0.66 / 0.40 | 3.5 / 0.8 | 2.2 / 1.2 |
| half, perfect contact, range 1 K | 0.122 / 0.014 | 0.30 / 0.28 | 6.0 / 2.8 | 2.2 / 1.2 |

Exact half space (branch `study/freezing-reference`), x/h >= 5: median time error at most 0.14 %; the
grid itself is 0.4 to 8.2 % off. At most 1.14 % of the cells change side of a Niyama quantile.

## Defects

1. High, report: the costs in `d2.md` use the native step before #2662.
2. Medium, silent: cells that have just frozen fall too low and warm again, by 8 to 10 K in a half
   space with a range of 2 K and in a casting at 1 mm (present step 0 to 0.4 K). It grows with the
   number of stages.
3. Medium: the Niyama tail, 4 to 6 % at 4 mm. With a growth of 0.005 it is 2.5 % for 15 % more stages.
4. Low: `LiquidRegions(every_steps > 1)` counts stages, so short regions get lost.
5. Low, read in the code: the prototype ignores `safety_factor` and `time_step_s`.

## Advice

- The reviewer would take safety factor 1 first. That gives up the guarantee against swinging, so it is a
  decision for partner A.
- G would be worth building only inside the native kernel, and only for voxels of 2 mm and finer or
  with copper-like chills. Its gain grows about as 1/voxel (from the count; 1 mm was not run here).
- For plain castings the reviewer prefers G to local steps: every stage is a full state, and the
  contract changes little. For copper chills local steps are better.

Not tested: castings at 1 mm in full, speed on several threads or a quiet machine, real materials,
grids from the voxelizer, progress callbacks.
