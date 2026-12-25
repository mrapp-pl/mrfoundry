# Review from outside: big steps where they can go wrong without a sign

Implicit step at code d4223fb1 with its frozen settings (`share=0.05, ending=0.01, first_step_s=0.05,
first_of_limit=0.25`), against the explicit native step on the same grid. Reviewer: helper team A5, who
wrote none of the code. All materials are fictitious. The code of the step is not changed.

**PLAN. Cases and criteria were written and pushed before any run.**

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
