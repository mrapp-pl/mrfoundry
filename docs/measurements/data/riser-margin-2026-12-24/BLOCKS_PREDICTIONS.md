# Which warning finds the runs that name the wrong order of riser and casting: blocks

Written before the counted runs (`blocks3.py joint`, seed 4417). The set `try` (seed 901) was used to try the script and does not count.
Joint test with `study/true-volumes-and-areas`, which has the round risers. All materials are fictitious. Refs #2480.

**Cases:** a 3D casting block with a block riser on it, every second one with a neck between them. Sizes in units u of 0.5 to 2.5 mm, chosen at random.
**Counted:** the first 60 draws, in their order, whose true margin is within 25 % of zero. Skipped before: cases that need more than 12 voxels of sand on the automatic grid, and those with a margin beyond 45 % on the automatic grid.
**Margin:** 100 (riser time - casting time) / the longer one. The neck counts with the riser.
**Truth:** the same solver on a quarter model with cells of 2 u, which all sizes fit. On the two cases of the set `try` with cells of 1 u as well, the margin changed by 1.0 and 0.2 points.
**Grids, 11 per case:** the automatic one (`generate_voxel_grid` on the casting) and cubes with 2, 3, 4, 5 and 6 voxels across the thinnest size of casting and riser, at two random positions each.

**Tie:** a true margin within 2 points of zero. Counted apart, neither hit nor miss.
**Wrong run:** another order than the truth, not a tie. *Wrongly later* (the run says that the riser freezes later, but it freezes earlier) is the dangerous one.

**Rules, no limit is changed after the first run**
- S: any size of casting, neck or riser, the height of the neck included, is under 4 voxels.
- V5: volume error of the riser with its neck minus volume error of the casting is above +5 %. V10, with +10 %, is a second column only.
- S or V5; S and V5. The other direction (|V| above 5 %) is counted apart.

**Predictions**
1. S finds at least 90 % of the wrongly later runs.
2. V5 finds at least 80 % of them.
3. With 4 voxels or more everywhere, no run is wrongly later by more than a tie.
4. S warns more often than V5 on right runs.

A rule is worth a proposal if it finds at least 80 % of the wrongly later runs, here and for the round risers. How often it may warn on right runs is a question for partner A; the numbers are given.

## Amended on 2026-12-25 at 06:10 UTC, during the counted runs

The evaluation had not been run. No rule, limit, case or prediction is changed.

- **Error in the script, found by the author of `study/true-volumes-and-areas`:** a voxel center exactly on a face was left out on both sides of a block. The program counts the lower face as inside and the upper one as outside. This happens only on the automatic grid. It could make the riser too small, or put a layer of sand between neck and riser.
- 30 of the first 100 draws had other voxel counts, 8 of the 43 draws done by then. With the correction all 100 have the counts of the program (`blocks_paint_check.py`; the script before the correction is in commit 1073b3bf). The 8 draws are computed again, with the decision to skip them; the others stay.
- **Reference:** cells of 2 u are close to the finer grids. For the castings with a wrong run, and for those with a true margin of 1 to 4 points, the reference is also computed with cells of 1 u. Both results are given.

## Result on 2026-12-25, first run of the evaluation (`blocks_result.txt`)

60 castings from 74 draws (0 to 73), 660 runs. 12 castings are ties. "Wrong" is always beyond the tie of 2 points.

| | Castings, no ties | Runs, no ties | Riser wrongly later | Wrongly earlier |
|---|---|---|---|---|
| Automatic grid | 48 | 48 | 0 | 0 |
| Given grids | 48 | 480 | 7, in 6 castings | 0 |

| Rule, given grids | Finds the wrong runs | Warns on right runs |
|---|---|---|
| S, a size under 4 voxels | 7 of 7 | 341 of 473 |
| V5, volume difference above 5 % | 7 of 7 | 146 of 473 |
| V10, second column | 7 of 7 | 89 of 473 |

On the automatic grid S would warn in 35 of 60 runs and V5 in 11 of 60, all without need.

1. S finds at least 90 %: held, 7 of 7.
2. V5 finds at least 80 %: held, 7 of 7.
3. No wrong run beyond a tie with 4 voxels or more everywhere: held.
4. S warns more often than V5 on right runs: held.

- **Few wrong runs:** 7, and not the 30 we wanted. 7 of 7 says little about the rate of a rule: a rate of 65 % would still give 7 of 7 in one test of twenty.
- **The seven runs:** 5 of them have 2 voxels across the thinnest size of casting and riser, 1 has 3 and 1 has 5. In 5 of the 7 a neck has a size of less than 2 voxels, which is also the case with 5 voxels.
- **Effect of the error in the script:** the 8 repeated draws are 3, 10, 12, 13, 21, 25, 29 and 30. The largest change of a margin on the automatic grid is 6.9 points (draw 12). Draw 29 had been wrong before the correction (0.0, true -4.3) and is right after it (-4.6). No decision to skip changed.
