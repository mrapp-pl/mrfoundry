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
