# Review of the local time steps (b)

By an agent that did not write the prototype. Its claims were fixed before the first run. All
materials are fictitious. The variant is "live, graded". Where this file and `b.md` differ, this file
holds.

**Verdict.** The physics holds: balance per face, maximum principle, order of zones, liquid regions
and Niyama. The gain does not: **against the new native step it takes about 0.65 of the CPU time in
ordinary castings, not 0.19**, and about 0.10 with a copper chill.

## Speed

One thread, 2 mm, CPU time taken alternately on a loaded machine, so rough. Time over the new native step
(PR #2662):

| Step | Ratio |
|---|---|
| this kernel with one level for all cells | 1.6 |
| "live, graded", plain | 0.59 to 0.72 |
| "live", plain | 0.46 to 0.51 |
| "live, graded", copper chill | 0.10 to 0.13 |
| "live", copper chill | 0.07 to 0.08 |

A whole run with observers (plain, the first 232 steps) takes 0.76. The number of cell updates in `b.md` is right (0.191 and 0.031 at
4 mm). But the kernel is 1.6 times slower per cell than the new step, and short runs and faces between
levels roughly double the cost of an update. A kernel as fast as the native one might reach about 0.4
(estimate, not measured). `b.md` compares with the step before #2662.

## Claims

| Claim | Result |
|---|---|
| The heat balance closes | True for each face: a second version with one number per face agrees cell by cell to 9e-15 in about 420 random problems. |
| Maximum principle | True: no gap found in the proof, no violation in about 900 random problems. |
| No cell melts again | True: none in 40 hostile runs, 24 runs with fins beside heavy blocks, and the 4 mm cases. |
| Order of two nearly equal zones | True: no flip in 25 pairs. The gap is wrong by at most 0.0014 % of the time in equal surroundings, 0.027 % beside a sleeve or chill (present step 0.035 %). |
| Liquid regions | True: 102 isolations in 20 chains, none lost or invented, at most 0.15 s late (present 0.08 s). |
| Niyama | True: at most 0.52 % of the cells change side of a quantile (present 0.55 %). |
| Same bits | True for 1 to 4 threads. Mirror images agree to 2.6e-15, like the present step. |

## Accuracy

"Live, graded" / present step at a safety factor of 0.5, both against the present step at a smaller one:

| Case | Last time, % | Cell times p99, % | Niyama p99, % (local) | Sand curve, K |
|---|---|---|---:|---|
| plain | 0.032 / 0.007 | 0.18 / 0.27 | 1.03 | 1.2 / 0.9 |
| chill | 0.028 / 0.006 | 0.35 / 0.35 | 1.00 | 1.0 / 0.8 |
| copper chill | 0.030 / 0.000 | 0.18 / 0.03 | 1.06 | 1.2 / 0.1 |
| sleeve, open top | 0.022 / 0.005 | 0.10 / 0.15 | 0.86 | 1.1 / 0.8 |
| half | 0.031 / 0.006 | 0.15 / 0.24 | 0.92 | 1.1 / 0.8 |
| all | 0.021 / 0.006 | 0.35 / 0.35 | 0.93 | 1.0 / 0.8 |
| thin sand | 0.027 / 0.006 | 0.15 / 0.24 | 0.91 | 1.1 / 0.8 |
| half, h = 300 | 0.026 / 0.006 | 0.05 / 0.12 | 0.74 | 0.8 / 0.5 |
| half, h = 3000 | 0.034 / 0.007 | 0.24 / 0.34 | 0.88 | 1.4 / 1.1 |
| half, perfect contact | 0.036 / 0.007 | 0.29 / 0.40 | 1.04 | 1.5 / 1.2 |
| half, freezing range 1 K | 0.040 / 0.012 | 0.18 / 0.24 | 2.30 | 1.4 / 1.1 |
| plain, 2 mm | 0.012 / 0.001 | 0.06 / 0.05 | 0.09 | 0.6 / 0.4 |

In the exact half space the time error is at most 0.15 %; the error of the grid is 1.2 to 24 %. Time
steps are not the accuracy problem.

## Defects

1. High, report: the speed table of `b.md`, see above.
2. Medium, contract: `old` is ignored without an error after the first call.
3. Medium, "held" view: after a call of another length the sand in `new` jumps back and forth by a kelvin.
4. Medium, "held" view: outputs without `complete()` show sand up to 19 K wrong and a balance open by
   up to 2.3e-3. `solver.py` does not call `complete()`. The box warning reads late sand (728.1
   instead of 730.4 K).
5. Low: a call of another length does not check the enthalpy table (read in the code, not triggered).

## Simpler variants, and advice

| Sand levels above the metal (4 mm, plain) | Work | Last time, % | Sand, K | CPU ratio at 2 mm |
|---|---:|---:|---:|---|
| graded, 0 to 4 | 0.191 | 0.032 | 1.2 | 0.68 |
| all sand x8 but the first layer x2 | 0.188 | 0.042 | 1.2 | 0.55 |
| all sand x8 but one fine layer | 0.202 | 0.039 | 1.0 | 0.58 |
| all sand x8 | 0.177 | 0.062 | 2.9 | not timed |
| all sand x4 | 0.295 | 0.030 | 1.7 | 0.71 to 0.77 |

- **Not worth building for ordinary castings on this evidence**: about 1.5 times faster for a new
  contract on the state. It is worth it for chills like copper, about 10 times.
- If it is built: two sand levels on top of the new native step. Measure that kernel first, and stop if
  "plain" stays above about 0.4.
- Tests to demand: a NumPy reference face by face, the bound at factor 1 and a case that must fail at
  1.2, a shortened call at every phase, outputs inside a cycle, threads, refusal of a foreign `old`,
  chains of regions, gaps between zones beside chill and sleeve.

Not tested: levels that change during a run, stop and progress callbacks, speed on several threads or
at full size, memory, cells that are not cubes, mirror images in z.
