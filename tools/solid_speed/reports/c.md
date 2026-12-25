# Prototype (c): leaving out sand at its initial temperature
**Recommendation: drop the exact rule. Build the box that grows with the heat ("closed" below) later, and only if the
chosen solver has no coarser cells in the sand.** All materials are fictitious (`cases.py`).

- Exact skipping computes 95.8 % of the cells at 2 mm in 40 mm of sand. Finding the unchanged blocks costs about 4 % of
  a step, so nothing is left. It pays only in far too much sand: 66.6 % at 100 mm.
- With a tolerance of 1 K it is 65 % and 16 %. The solidification times change by at most 8e-6 of their value, and the
  heat balance still closes to rounding.
- After local time steps, 1 K still saves 19 % (40 mm) or 70 % (100 mm) of the work that is left. After coarser cells it
  saves 3 to 7 %, after both nothing.

## Method
`skip_step.cpp` is the step with the operations of the native step, in blocks of 8 x 8 x 8 cells. `skip_step.py` holds
the full proof. In short, `H' = fl(H + fl(fl(dt / V) * q))` and `T' = T(H')`, with `q` a fixed sequence of operations on
T of the cell and its face neighbors.

| Rule | A block is left out when | Exact |
|---|---|---|
| unchanged | the last step changed no bit of H or T in it and no bit of T in its layer of neighbors, and `dt` is not longer than in that step | yes |
| uniform | T has the same bits in the block and its layer (and behind its outer faces) | yes |
| closed | no cell in a layer beside it has ever left the initial temperature by more than a tolerance; its faces to computed blocks are adiabatic | no |
| account | as closed, but that heat enters H of the sleeping cell, whose T waits until the block wakes | no |

- **First step.** The initial T need not have the bits of T(H) computed back. Then the first step changes T, the flags
  say so, and the second step is computed.
- **Shorter last step.** Rounding is monotonic, so with `0 < dt2 <= dt` the new H lies between H and H. A **longer**
  step can change a bit, so everything is computed.
- **Faces.** Between materials the resistance is constant, and T of both cells is watched. At outer faces an unchanged
  cell can pass heat too small to change H, so `advance` always sums all of them.

### What the step may assume about its arrays: 60 steps against the native step (`contract`)
| The caller | unchanged, block not written | unchanged, block copied | uniform |
|---|---|---|---|
| swaps the two states (the solver) | right | right | right |
| fills `new` with other values (allowed today) | **wrong in 11 steps** | right | right |
| alters a cell of `old` between two calls (allowed today) | **wrong in 30** | **wrong in 30** | right |
| takes a longer step after 30 very short ones | right | right | right |

- *Not writing* is the dangerous variant. It needs a new sentence in the contract: "`old` and `new` are the `new` and
  `old` of the last call, unaltered".
- *Copying* is safe for any `new`, but still needs "`old` is what the last call wrote". A step cannot check this without
  reading all of `old`.
- *Uniform* reads `old` in every step, remembers nothing and fits the contract as it is. The other rules remember a few
  bytes for each block, below 0.05 bytes for each cell.

## Same bits
`skip_study.py bits`, 4 mm, 200.01 s of time, the last step shorter, `new` filled with NaN before every call that
copies. H, T and the outer heat are compared after **every** step: **no different bit in any of the 7 cases**, neither
for "unchanged" (copied, or not written with 2 threads) nor for "uniform". Both computed 98.1 to 99.8 % of the cells.

## Cost
Share of the cells computed, mean over the run until all metal is solid. "Exact" is "unchanged", counted in every step;
the others are "closed", from 60 samples on the exact temperatures.

| Voxel, sand | cells | exact | 1e-6 K | 1e-3 K | 1 K | 15 K |
|---|---:|---:|---:|---:|---:|---:|
| 4 mm, 40 mm | 104 000 | 98.6 % | 94.9 % | 91.0 % | 79.9 % | 69.0 % |
| 4 mm, 100 mm | 459 200 | 79.2 % | 55.3 % | 39.7 % | 23.4 % | 16.1 % |
| 4 mm, 200 mm | 2 059 200 | 24.7 % | 12.8 % | 8.9 % | 5.2 % | 3.6 % |
| 2 mm, 16 mm (b) | 340 480 | 98.9 % | 96.5 % | 94.1 % | 86.8 % | 79.3 % |
| 2 mm, 40 mm | 832 000 | 95.8 % | 89.0 % | 82.2 % | 64.9 % | 50.0 % |
| 2 mm, 100 mm (b) | 3 673 600 | 66.6 % | 41.7 % | 28.9 % | 16.3 % | 11.4 % |
| 2 mm, 200 mm, **first 60 s of 222 s** (b) | 16 473 600 | 7.0 % | 4.0 % | 3.0 % | 2.0 % | 1.6 % |

(b) the half model, with a safety factor of 1 to halve the steps; cells of the whole one. The last solidification time
is 225.7 s with 40, 100 and 200 mm of sand (4 mm voxels) and 226.3 s with 16 mm. So 40 mm is enough here, and most of
what skipping saves is sand that was not needed. That is no accident: the solver accepts a box whose side warms by up to
1 % of the difference between pouring and mold temperature, 15 K here, so the heat fills a box of the right size. The
front of the last bits is far ahead of it: for a half space with a constant surface temperature (erfc profile) about 2.5
times as far as a warming of 1 K, at any time and any size of casting.

Time in ns for each cell of the grid, 1 thread, CPU time, **rough** (other programs were running):

| Step | 40 mm, 28.6 % computed | 100 mm, 6.2 % computed | all computed (step 300) |
|---|---:|---:|---:|
| native | 40.6 | 41.1 | 44.5 |
| blocks, none left out | 40.8 | 40.1 | 48.6 |
| unchanged, copied | 19.3 | 11.3 | 50.3 |
| unchanged, not written | 15.3 | 3.0 | 50.8 |
| uniform | 21.1 | 12.3 | 49.3 |

The check costs about 2 ns for each computed cell, 4 %. A copied cell costs 6 to 9 ns, a fifth of a computed one. The
first two columns are the first 10 steps of a run at 2 mm, the best moment.

## Errors with a tolerance
Against the native step on the same grid and with the same steps, so there is no other time error in these numbers.
Solidification time per cell as mean / p99 / max, relative. "T field" is the largest difference in any cell at 10, 40
and 100 s.

| Case, rule, tolerance | computed | last solid | time per cell | T field, K | curves: metal, sand, K | gradient, Niyama p99 |
|---|---:|---:|---:|---:|---:|---:|
| plain, closed, 1e-3 K | 91.6 % | +2e-11 | 5e-11 / 2e-10 / 4e-10 | 3e-4 | 1e-7, 9e-9 | 4e-10, 8e-10 |
| plain, closed, 1 K | 80.7 % | +3.5e-7 | 6e-7 / 1.5e-6 / 2.5e-6 | 0.47 | 1e-3, 8e-3 | 3e-6, 1e-5 |
| plain, closed, 15 K | 70.3 % | +2.1e-5 | 3e-5 / 9e-5 / 1e-4 | 7.3 | 0.06, 0.5 | 2e-4, 2e-3 |
| plain, account, 1 K | 80.1 % | -8e-9 | -2e-8 / 6e-8 / 1.3e-7 | 2.3 | 6e-5, 3e-3 | 2e-7, 3e-7 |
| plain, 100 mm, closed, 1 K | 24.0 % | +2.4e-7 | 4e-7 / 1.4e-6 / 2.5e-6 | 0.36 | 7e-4, 5e-3 | 3e-6, 7e-6 |
| half, 2 mm, closed, 1 K | 66.2 % | +1.4e-6 | 2e-6 / 4e-6 / 6e-6 | 0.65 | 6e-3, 0.015 | 5e-6, 1e-5 |
| all, 2 mm, closed, 1 K | 82.2 % | +1.6e-6 | 2e-6 / 4e-6 / 7e-6 | 0.66 | 3e-3, 0.015 | 5e-6, 2e-5 |

The other cases at 4 mm, closed, 1 K, compute 94.3 % (thin sand), 80.0 % (chill), 78.0 % (half), 91.8 % (sleeve and open
top), 89.7 % (all) and @@C@@ (copper chill); each solidification time is within 4e-6, the metal curves within 1e-3 K.

Isolated liquid regions: the same number everywhere. Open heat balance: at most 7e-16, as with the native step. No
temperature fell below the initial range. The error of 1 K is far below the 0.1 % that the time step itself costs. Not
checked: cells that melt again, the upper end of the range, and the plate in 1D. "Account" has 10 to 40 times smaller
errors in the metal but larger ones in the far sand. "Closed" is simpler, keeps the proof of the maximum principle (a
conductance of zero only lowers the sum in the step limit) and is good enough.

## Is this the growing box, and does it save memory?
"Closed" **is** a growing box, with an adiabatic side and in steps of a block. Skipping saves no memory, since both
states keep all cells. Storing only what has woken would. The share of the cells that has woken at the end, for 1 K at 4
mm, is 93 % with 40 mm of sand, 34 % with 100 mm and 8 % with 200 mm; the smallest box around them holds 100, 50 and
11 %. So it saves memory only against a box that was too large. For a large casting in the right amount of sand it saves
nothing: sand and casting grow together, and so does the depth of the heat. The user would no longer have to choose the
sand. The price is high: `ThermalState` holds full arrays, and observers and thermocouples index them.

## What is left after local steps or coarser cells
A count on the states of the uniform solver. Local steps: each block steps by `2**n`, at most 64, of the shortest step.
Coarser cells: up to 8 cells an edge, by distance from the metal. In brackets: what the rule saves of the work left.

| Voxel, sand, rule | uniform | local steps | coarser cells | both |
|---|---:|---:|---:|---:|
| 2 mm, 40 mm, none | 100 % | 23.4 % | 23.7 % | 13.4 % |
| closed, 1 K | 64.9 % (35 %) | 19.0 % (19 %) | 23.0 % (3 %) | 13.4 % (0 %) |
| 2 mm, 100 mm, none | 100 % | 15.0 % | 5.6 % | 3.1 % |
| closed, 1 K | 16.3 % (84 %) | 4.5 % (70 %) | 5.2 % (7 %) | 3.1 % (0 %) |

All three methods remove the same far sand, so they do not multiply. The exact rule saves 2 % (40 mm) and 27 % (100 mm)
after local steps, at most 1 % after coarser cells.

## In the real code
- *Exact, copied:* fits `UpdateStep` after one sentence on `old`; observers, thermocouples and results do not change.
  About 200 lines of C++, small risk, no gain. Not worth it.
- *Closed:* the step then carries a history, so the contract needs the start of a run and the tolerance needs a place in
  the settings and the provenance. With local time steps in blocks it is one flag for each block. The prototype checks
  no inputs and assumes a domain without holes (ID 0).

## Decisions for partner A
1. Whether a sleeping block with a tolerance is acceptable at all, and which one (1 K was measured).
2. Whether users run boxes with much more sand than the heat reaches, such as a real flask. Only then is "closed" worth
   its code. The other way is to advise a smaller box, as the solver now only warns about one that is too small.

## Commands
```text
S="uv run --no-sync python tools/solid_speed/skip_study.py"
$S bits; $S contract
$S count --voxel-mm 2 --sand-mm 40; $S count --voxel-mm 2 --sand-mm 100 --case half --safety-factor 1
$S count --voxel-mm 2 --sand-mm 200 --case half --safety-factor 1 --until-s 60 --samples 30
$S tolerance --case plain; $S tolerance --case half --voxel-mm 2 --tolerances-k 1
$S speed --voxel-mm 2 --sand-mm 100 --case half --threads 4 --steps 20    # alone on the machine: final speed
$S speed --voxel-mm 4 --sand-mm 16 --before 300 --steps 200   # the cost of the check
```
