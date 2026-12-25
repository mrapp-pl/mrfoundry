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
