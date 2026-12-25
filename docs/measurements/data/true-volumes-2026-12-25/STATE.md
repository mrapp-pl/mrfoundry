# State of the riser and grid study, 2026-12-25 10:45 UTC

Issue #2480. Fictitious materials throughout. Nothing here is meant to be merged. All runs are finished; none was cut short by the fixed end.
"Margin" is riser time minus casting time over the longer one, in percentage points. A true margin within 2 points is a tie.

## Can be concluded

**Automatic grid: no wrong order of riser and casting in any family.** An upper limit for the true rate (95 %) is given per family, because the
families were drawn differently.

| Castings | Without ties | Wrong order | Upper limit | Margin too large by at most | Rule V5 warns without need | Rule S warns without need |
|---|---|---|---|---|---|---|
| 2D blocks (`order.py plane`) | 37 | 0 | about 8 % | 2.4 | 10 of 37 | 0 of 37 |
| round casting and riser (`order.py disc`) | 70 | 0 | about 4 % | 1.7 | 12 of 70 | 0 of 70 |
| 3D blocks (`study/riser-margin`) | 48 | 0 | about 6 % | 2.5 | see there | see there |

**Grids set by hand:** in the round family no run says "riser later" wrongly (700 runs without ties, 124 castings, 70 without ties); 3 runs with 2 voxels across
the thinnest size say "riser earlier" wrongly. V5 warns without need in 198 of 700, V10 in 93, S in 280. All 7 dangerous runs of the joint test
come from the 3D blocks. There S, V5 and V10 find 7 of 7 and warn on 341, 146 and 89 of the 473 right runs.

- S: a size under 4 voxels. V5, V10: volume error of the riser minus volume error of the casting above 5 % or 10 %.

**A grid fitted to casting and riser, at the same cell volume within 5 %:**

| Median / 90th percentile of the margin error | Automatic | Fitted |
|---|---|---|
| 2D blocks, 80 castings | 0.56 / 2.4 | 0.32 / 1.0 |
| round, 124 castings | 0.46 / 2.1 | 0.47 / 1.5 |
| 3D blocks with and without neck, 60 castings | 1.12 / 3.3 | 0.41 / 1.7 |

It helps blocks. For round bodies the median does not change, only the larger errors shrink.

## The predictions of `ORDER_PREDICTIONS.md`

1. V5 finds 80 % of the dangerous runs on the automatic grid: **cannot be judged**, there was none.
2. V5 warns in at most 40 %: **held**, 25 % (50 of 204).
3. V5 finds a smaller part for round risers: **cannot be judged**.
4. The fitted grid halves the dangerous runs: **cannot be judged**, none on either grid.
5. The fitted grid lowers the median error by a third: **failed**, 0.54 to 0.38 is 30 %.

## Cannot be concluded

- How reliable the rules are: 7 dangerous runs, not the 30 aimed at. 7 of 7 allows a true rate down to about 65 %.
- Risers narrower than about 0.6 times (3D) or 0.8 times (here) the height of the casting, castings with steps, ribs or several risers,
  a round riser on a block, chills and sleeves, real materials.
- Moved walls (`v4`) in 3D, on curved, sloped or turned walls, and their cost in the compiled solver.
- How to find the fitted grid from a triangle mesh. It was only made from known sizes, for flat faces along the grid and for round bodies on one
  axis. It moves the origin, so outer faces may leave the voxel faces.

The results of the runs in this folder after 06:00 UTC (families `plane` and `disc`, fitted grid) have not been read by a second person.
The earlier part (README, methods) has been checked independently; the scripts of that check are in `check_methods/`, as they were.

## Proposal for the common text (agreed in outline with `study/riser-margin`, not posted)

1. No new warning on the automatic grid, within the limits above.
2. For a voxel edge that the user gives: V5 or V10 rather than S. The limit is a decision for a human.
3. The warning belongs to the solidification run and names what is at stake, the order of riser and casting.
4. A separate question: fit the automatic grid to casting and riser. It changes results, so it is a decision for a human. A cheap first step is
   described in https://github.com/mrapp-pl/mrfoundry/issues/2480#issuecomment-8052901727 . Related: a half width that ends exactly on a voxel
   center is rounded up, by about 0.1 voxel per half on average in the 2D cases with sizes in quarter voxels.

**Next step:** a second reader checks `order.py` and `fit_blocks.py`; then the common comment goes into #2480.
Tables: `order_table.py` prints `order_result.txt`. `variants.py` needs the folder `riser-margin-2026-12-24` of `study/riser-margin` next to this one.

## Audit of the solidification code before this study

Found and filed: #2492 to #2498, #2500 to #2506, #2509, #2510, and #2558. Fixed by the pull requests #2536, #2555, #2576 and #2585, all merged.

Checked and right:
- **Solver:** a second 3D solver agrees within 2.3e-13 K and 2e-14 s in 14 of 16 cases; analytic freezing +0.18 to +0.48 % at 0.5 mm; heat balance 2.2e-14 in 60 random runs.
- **Compiled core:** 664 random problems and 36 runs byte-identical, independent of the number of threads; no report of the address, undefined behavior and thread sanitizers.
- **Liquid regions:** 10,367 random histories and 18 real runs equal a brute-force search. **Niyama:** G, R and Ny to 3e-15.
- **Material domain:** 160 scenes without a differing cell; independent of order, names, turns and mirrors.
- **Workflow:** mm, inch, STL, STEP, mirrored and moved models give the same time. **results.h5:** 660 values per format right; about 8,000 damaged and 660 cut files, none loaded wrong.

Not checked: real materials and measured castings, Windows and ARM, more than about 10 million cells, ParaView, observers through the workflow,
Niyama accuracy in 3D, the solidification panel of the app, fillets at the cut plane, thermocouple advice on slanted and curved surfaces.

Small open points, not filed: the error of a material table in the compiled core lacks the material and the range; a wrong `threads` value is refused
only at the first step; the "Memory" text of `material_domain.py` does not name the labels of `metal_above` (4 bytes per cell of the metal box).
