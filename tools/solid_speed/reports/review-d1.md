# Review of the implicit step (d1)

By an agent that did not write the prototype. All materials are fictitious. The machine was loaded,
so the speeds are rough. An exothermic sleeve is not in the model. Where this file and `d1.md`
differ, this file holds.

**Verdict.** The method is sound, and nothing made it diverge silently. The gains in `d1.md` hold
only against the old explicit step. FINE is good enough for times and their order. COARSE is not
good enough for the order, isolated regions or Niyama.

## Claims

| Claim of `d1.md` | Result |
|---|---|
| About 283 (FINE) and 136 (COARSE) steps on any grid | True for one casting. The sweeps per step grow: 1.14, 1.40, 2.09, 3.30 (FINE) at 4, 2, 1, 0.5 mm; COARSE 1.41 to 4.99. The last factor is about N^0.22 to N^0.25, so the figures for 100 million cells were optimistic. |
| Last time within 0.07 % | True for whole castings: 45 random ones give at most 0.04 % (FINE) and 0.09 % (COARSE). A plate with 4 voxels per wall gives 0.2 %. |
| p99 of the cell times 1.7 % | False in general: up to 2.5 %, and 11 % in a casting with cells that freeze before 0.2 s. |
| Heat balance to rounding | True, and it hides nothing: a tolerance 100 times smaller moves cell times by at most 0.06 % (0.34 % in blocks of 80 to 320 mm). |
| Converges with any chill, sleeve or contact | True for realistic cases: 2 to 4 cycles on average, at most 15. A mix of copper and sleeve at 0.25 mm took 126 of the 200 allowed. Random materials per cell at 0.2 mm needed 250, which is a `RuntimeError`, not a silent result. |

Rough speed-up of FINE / COARSE, one thread, plain case: 4 mm 6 / 10 against the old explicit step
and **2.2 / 3.6** against the fast one; 2 mm 19 / 30 (scaled) and **7 / 11**.

## Defects

1. High, crash: `growing_steps` divides by zero when the run goes on after all metal is solid.
2. High, crash: COARSE with output times. The tolerance leaves sand below its table (299.6 K).
3. High for COARSE, silent: regions are seen only at the ends of steps. It lost one of four splits
   and two of six isolations in a chain of blocks. FINE found all, up to 0.6 s late.
4. Medium, silent: the stopping test uses the stiffness of the cell that moved, not of its
   neighbor. With a tolerance of 1 K the true residual reached 3.5 K beside copper.
5. Medium, silent: metal cells warm by up to 3.3 K (FINE) and 7.3 K (COARSE), with perfect contact
   8.7 and 16.8 K; explicit 0.03 to 0.3 K.
6. Medium: the first steps are 0.05 s on every grid. Cells that freeze at 0.06 to 0.1 s are 9 to
   12 % off. A first step of 0.01 s gives less than 1.1 % for about 35 more steps.

## Accuracy

**Order.** Among 38 pairs of blocks only one flip, an exact tie (COARSE). Two cells swapped at a gap
of at most 0.5 % (FINE), 1.7 % (COARSE), 0.06 % (explicit). Smaller gaps are undecided.

**Exact half space** (branch `study/freezing-reference`), x/h >= 5, median error of the solidus time
in %, metal against a fictitious conductive mold:

| Freezing range | Voxel | Explicit | FINE | COARSE | Time error alone, FINE / COARSE |
|---|---|---:|---:|---:|---|
| 50 K | 2 mm | 1.1 | 2.3 | 3.4 | 0.8 / 2.0 |
| 50 K | 0.5 mm | 0.2 | 1.7 | 3.6 | 1.3 / 2.8 |
| 2 K | 2 mm | 6.1 | 7.3 | 9.9 | 1.2 / 3.7 |
| 2 K | 0.5 mm | 1.3 | 4.8 | 7.3 | 2.2 / 5.0 |

At 0.5 mm the time error is the larger part. `share` 0.02 with `ending` 0.015 cuts it to 0.5 to
0.9 % for about twice the steps. In a 20 mm plate the time error of the last time exceeds the space
error only from about 64 voxels per wall; of the worst cell from 64 (FINE) and 32 (COARSE).

**Niyama** at solid fraction 0.7, 4 mm, plain / all. The thresholds are quantiles, not from a source.

| Step | Median | p99 | Cells that change side |
|---|---:|---:|---|
| Explicit (its own time error) | | 0.9 % | at most 0.3 % |
| FINE | 0.4 % | 6.5 / 13 % | 0.3 to 2.2 % |
| COARSE | 1.4 % | 19 / 28 % | 2.5 to 8.4 % |
| FINE with `ending` 0.01 (461 steps, 1.6x) | | 2.9 / 4.3 % | at most 1.1 % |

**Memory**, 140^3 cells, without observers: explicit 72, implicit 85 to 89 bytes per cell.

**Robust:** the same bits with 1, 2 and 4 threads; mirror asymmetry at most 0.03 %; half models
0.07 %; cells outside the domain and an end before the first step cause no trouble.

## For a production version

BDF2 with `ending` 0.01 and a first step tied to the grid; no COARSE. Backward Euler costs the same
and is about 2.5 times worse per cell. The block correction can go only for grids down to about 2 mm.
Tests to demand: the true residual in every step, a tight against the default tolerance, the exact
half space, a run past the end of freezing, output times, lost splits, copper beside a sleeve, cells
that freeze in the first second, threads and mirror images.

Not tested: more than 4.1 million cells, the speed on several threads, a whole explicit run at 2 mm,
Niyama at 2 mm, grids from the voxelizer.
