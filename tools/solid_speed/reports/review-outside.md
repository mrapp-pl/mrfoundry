# Review from outside: big steps where they can go wrong without a sign

Implicit step at code d4223fb1 with its frozen settings (`share=0.05, ending=0.01, first_step_s=0.05,
first_of_limit=0.25`), against the explicit native step on the same grid. Reviewer: helper team A5, who
wrote none of the code. All materials are fictitious. The code of the step is not changed.

**INCOMPLETE: stopped early.** All seven cases ran at 2.5 mm. The runs at 1.25 mm were not made, and
**criterion 3 was not tested**: no cell froze within two steps. The cases and criteria further down
were pushed before any run and are unchanged. Nobody has checked this review.

## Results at 2.5 mm

No criterion that was tested failed. Full output: `data/review-outside-2.5mm.txt`; it comes from
`tools/solid_speed/outside_review.py`. Implicit against explicit, in percent:

| Case | Last time | Solid time, p99 | Local time, median | Local time, p99 | Niyama, median | Niyama, p99 | Niyama, max | Fewest steps in a cell |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1: 0 K | +0.010 | 0.62 | 0.76 | 5.4 | **20** | **109** | 219 | 9 |
| 2: 0 K, chill | +0.020 | 0.28 | 0.39 | 3.2 | **16** | **149** | 182 | 11 |
| 3: 2 K | +0.006 | 0.64 | 0.24 | 1.2 | 0.25 | 6.5 | 28 | 23 |
| 4: 2 K, chill | +0.024 | 0.29 | 0.17 | 2.3 | 0.22 | 4.8 | 40 | 11 |
| 5: 50 K | +0.012 | 0.40 | 0.12 | 0.4 | 0.07 | 0.8 | 1.2 | 43 |
| 6: 50 K, chill | +0.024 | 0.34 | 0.10 | 1.1 | 0.11 | 1.6 | 8.9 | 14 |
| 7: 50 K, good contact | +0.030 | 0.48 | 0.11 | 0.4 | 0.15 | 1.2 | 3.2 | 40 |

1. **Times: passed.** Only case 6 splits into isolated regions: the same two, in the same order. They
   start 0.14 s later (0.16 % of the last time).
2. **Energy: passed.** At every step the heat in the cells and the outer heat agree to 3e-12 of the heat
   lost so far. The reported outer heat agrees with a sum of the fluxes from the temperatures to
   0.002 %. The heat of metal, sand and chill is never more than 0.03 % of the final heat of the metal
   away from the explicit run.
3. **Thin wall: not tested.** The fin of 7.5 mm took at least 10 steps per cell.
4. **Warmer than all neighbors: passed.** No cell in any run by more than 0.001 K, and no metal melted
   again.
5. **Freezing zone warning: the same where tested.** It comes in both runs, and the share of the metal
   agrees within 0.1 percentage points. What it does when a cell passes its range in one step was not
   tested.

## Not covered by a criterion, but it matters

**Niyama of an alloy that freezes at one temperature is far off, and nothing says so.** The point was
5 K below the freezing temperature. The implicit values differ from the explicit ones by 16 to 20 % in
the median, and 2 cells have no value. Halving the explicit step moves the median by 1.9 % without the
chill and 0.15 % with it, so the explicit values are not exact here either, but much closer. The cause
was not looked for. A guess to test: the cell leaves the plateau and cools quickly, and a straight line
within a long step misses that. With 2 K, single cells are off by up to 40 % (p99 5 to 6 %).

## Next steps

1. Test criterion 3 and the one-step part of criterion 5 with a wall that freezes within two steps:
   one or two cells thick, or with a strong chill on both sides.
2. Run cases 5 and 6 at 1.25 mm.
3. Find the cause of the Niyama difference at 0 K. Until then, Niyama for such alloys should ask for
   the explicit step.

## Cases

A block of 40 mm with a fin 7.5 mm thick and 40 mm long on one side, sand of 25 mm around, all sides
of the box with convection of 20 W/(m2 K) at 300 K. The contact with sand is 300 W/(m2 K).

| | Freezing range | Chill |
|---|---|---|
| 1 | 0 K (one temperature) | none |
| 2 | 0 K | copper-like, 20 mm, on the block opposite to the fin, contact 5000 W/(m2 K) |
| 3 | 2 K | none |
| 4 | 2 K | the same chill |
| 5 | 50 K | none |
| 6 | 50 K | the same chill |
| 7 | 50 K, contact with sand 5000 instead of 300 | none |

Voxels of 2.5 mm: the fin has 3 cells, the block 16. Cases 5 and 6 run with 1.25 mm as well. The
explicit step also runs with half its usual step. That difference shows how sure the explicit step is.

## What counts as a failure

Differences are implicit against explicit, over the metal cells.

1. **Times.** Last time off by more than 0.5 %. Solidification times: p99 above 2 %. Local times
   (liquidus to solidus): median above 2 % or p99 above 10 %. Isolated liquid regions: another
   number, another order, or a start that moves by more than 1 % of the last time.
2. **Energy, at every step.** The change of the heat in all cells against the outer heat the step
   reports: more than 1e-9 of the heat the metal has lost so far. The outer heat against my own sum of
   the fluxes over the run: more than 1 %. The heat that metal, sand and chill have lost or gained, as
   curves over time: more than 1 % of the final heat of the metal away from the explicit run at any
   moment.
3. **Thin wall.** Among the metal cells that pass from liquidus to solidus within two steps: median
   error of the local time above 10 %, or of Niyama above 5 %, **and** nothing in the result says so.
4. **Warmer than all neighbors.** A cell ends a step warmer than itself before the step and than all
   its neighbors before and after it. Failure: by more than 1 K in any cell, or by more than 0.1 K in
   more than 1 of 10 000 cell steps. Metal that was solid and rises above the solidus: more cells than
   in the explicit run.
5. **Freezing zone warning.** It comes in one run and not in the other, or the share of the metal it
   names differs by more than 5 percentage points, or it raises an error when a cell passes its whole
   range in one step.
