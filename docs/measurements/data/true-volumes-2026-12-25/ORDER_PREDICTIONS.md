# Order of riser and casting: rule and predictions, written before the counted runs

Script `order.py`, seed 2512; the script was tried on seed 999 only (2 usable cases), and those results do not count.
Fictitious materials. Three families: `plane` (2D section), `disc` (round casting with a round riser, reference in r-z), `box` (3D).
Each case has one casting, one riser, one automatic grid (`generate_voxel_grid` on the casting) and one grid fitted to both bodies.

**Cases that count:** the reference puts the true margin within 8 points of zero. Cases are skipped when the sand would need more
than 12 cells, or when the mean of the two coarse margins is more than 25 points from zero. 300 plane, 300 disc and 90 box draws;
if time runs out, the finished draws in their order count, whatever they show.

**Wrong run:** the sign differs from the reference and the true margin is more than 1 point from zero.
*Dangerous* means that the grid says "riser later" although it freezes earlier.

**Rule under test, fixed now:** warn when the volume error of the riser minus the volume error of the casting is above **+5 %**.
The limit of 10 % is reported as a second column only. Hits, misses, false alarms and the warning rate on the automatic grid are reported.

**Predictions**
1. The rule at 5 % finds at least 80 % of the dangerous runs on the automatic grid.
2. It warns in at most 40 % of the runs on the automatic grid.
3. It finds a smaller part of the dangerous runs for round risers than for blocks.
4. The grid fitted to both has at most half as many dangerous runs as the automatic grid, at a cell size within 5 %.
5. It lowers the median error of the margin by at least a third.

## Amended at 2026-12-25 01:56 UTC, before the first counted case

At this time 9 draws were finished and all of them had been skipped (sand, or far from zero), so no result was known.

- **Tie:** a true margin within **2** points of zero (was 1), as in the study of `study/riser-margin`. Ties are counted apart, neither hit nor miss.
- **Second rule, judged on the same runs:** S = any size of casting or riser is under 4 voxels. Also "S or V" and "S and V", where V is the volume rule above.
- **Split:** blocks in 3D, with and without a neck, are done in `study/riser-margin`, so the family `box` is not run here. `plane` and `disc` stay.
- **`disc` also gets given grids:** 2, 3, 4, 5 and 6 voxels across the thinnest size, two random positions each. They are reported apart from the automatic grid. The predictions 1 to 5 are about the automatic grid only.
- Runs of one casting are not independent, so castings are counted too.

**02:05 UTC, one counted disc case known (true margin 3.5, automatic grid 2.3):** the trial runs with too little sand could run for
hours without freezing. They now end at the time beyond which the case is skipped anyway, and are repeated with 12 sand cells before
a case is skipped. The rules, the limits and the predictions did not change.

**05:40 UTC, 13 counted cases:** the runs stood still from about 02:10 to 05:45. Fixed now: they stop at 09:30 UTC, and every case finished by then counts.

## Moved walls on the 50 new cases of study/riser-margin (`offnew.py`)

| Error of the margin in points | median | 90th percentile | largest | wrong order beyond a tie of 2 points |
|---|---|---|---|---|
| today | 1.06 | 11.2 | 30.3 | 1 case "later", 1 case "earlier" |
| factor per body (`v3`) | 0.99 | 3.9 | 17.1 | 0 |
| moved walls (`v4`) | 0.67 | 2.8 | 14.3 | 0 |

1. **Held:** no wrong order with moved walls. Today has only 2 such cases, so this shows little.
2. **Failed:** the median is 0.63 of today's, not half.
3. **Held:** case 39 (true -23.7, today 0.0 to +6.6) is "earlier" at all four positions, but with -9 to -15 it is still far from the truth.

## Grid fitted to casting, neck and riser on the 60 blocks of study/riser-margin (`check_blocks/fit_blocks.py`)

| Margin error in points | median | 90th percentile | too large by at most | too small by at most | wrong order |
|---|---|---|---|---|---|
| automatic grid | 1.12 | 3.3 | 2.5 | 6.7 | 0 |
| fitted grid, same cell volume within 5 % | 0.41 | 1.7 | 2.0 | 3.3 | 0 |

All three claims in the script held. The fitted grid is better in 37 of 60 castings. The fit moves the origin, so the outer faces of the
casting need not lie on voxel faces, and it was only made for flat faces along the grid (and for round bodies on one axis).
