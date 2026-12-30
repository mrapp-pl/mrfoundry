# One rule for the thinnest wall: today against new (issues #1060, #2702)

Measured on 2026-12-29, main c67ec5d0 against the branch `feat/one-rule-for-the-thinnest-wall`, and repeated with main 88cbc99c merged in
(8e6e4703): every wall, range and warning of the automatic spacing is the same. The times are those of the repetition. All castings are invented. **Not for
merging before partner A has decided.**

A wall is right when the value by hand lies inside the printed range. A wall printed without a range is right only when it equals the
value by hand. Every casting was run as built, with shuffled triangles, and in random orientations. The limit was
2e7 cells instead of the 1e8 of the program, to keep the runs short.

## Automatic spacing

| | 94 castings, main | new | 49 castings built after the first version, main | new |
|---|---|---|---|---|
| Runs (with a value by hand) | 752 (576) | 752 (576) | 294 (270) | 294 (270) |
| Right, within the printed range | 453 | 568 | 243 | 268 |
| Wrong, printed with a range | 123 | 4 | 27 | 0 |
| Printed without a range, with a warning | 0 | 4 | 0 | 2 |
| Runs with a warning | 219 | 90 | 62 | 26 |
| Mean cells | 4.87 M | 2.4 M | 4.69 M | 2.78 M |
| Time | 1001 s | 692 s | 372 s | 304 s |

The exceptions on the branch:

- 4 with a range are drafted ribs for which the list has the width of the tip (4 mm). The largest sphere between two drafted faces is wider,
  `t cos(a) / (1 - sin(a))`: 4.60, 4.68 and 4.77 mm at 8, 9 and 10 degrees. With it all 4 are right (6.1 +- 1.7 mm).
- 6 have no range and a warning: two overlapping bodies ("N03_overlap", 56 to 58 mm instead of 60 mm, 3 runs), one drafted rib ("rib 4 mm,
  draft 8", pose 7, 6.7 mm instead of 4.6 mm), and a tapered plate (6.0 mm instead of 5.5 mm, 2 runs, the warning names 5.0 mm).

The second set has drafted ribs of 0 to 10 degrees, ribs with fillets, thin fins, inner fillets, rounded and beveled blocks, tapered
plates, wedges, a 3 mm wall far from a thick block, and hollow blocks.

## Castings of the independent review

The reviewer built 960 more runs to break the rule. Here a wall is wrong when it is more than 2 voxels from the value by hand. "First" is the
version that was reviewed first.

| Set | Runs with a value by hand | Wrong, main | Wrong, new | Wrong without a warning: main | first | new |
|---|---|---|---|---|---|---|
| a, mixed | 150 | 78 | 29 | 4 | 9 | 5 |
| b, round voids, crossed bores, drill points | 170 | 169 | 62 | 13 | 34 | 1 |
| c, solids and drafted ribs | 243 | 62 | 55 | 14 | 15 | 15 |
| d, random blocks with bores and ribs | 118 | 44 | 1 | 1 | 1 | 1 |

Sets f and g have small features (pads, recesses, letters, chamfers). Right walls with a warning: f 13 on main and 19 on the branch, g 38 and 40.

## Given spacing (216 runs each)

| Voxels across the wall | | Main | New |
|---|---|---|---|
| 6 | right, within the range | 158 | 213 |
| | wrong, printed with a range | 57 | 0 |
| | no range, within 2 voxels | 0 | 2 |
| 3 | wrong, printed with a range | 48 | 1 |
| | wrong, no range | 1 | 47 |
| 2 | wrong, printed with a range | 44 | 0 |
| | wrong, no range | 0 | 44 |

All wrong ones carry a warning, except the one with a range (two crossing holes, 13.3 +- 5.3 mm for 8 mm). The rest has too few voxels for a
range on both.

## What gets worse

- **Hot spots.** The grids are coarser, and weak neighboring hot spots are missed more often: in 35 of 480 runs, 15 on main.
  Each of these runs has a warning about hot spots, zones or the modulus. This was before the grid of at least 1 million cells and the
  second grid; the last measurement below replaces these numbers. The modulus of the casting does not change.
- **Lost warnings.** In 9 of 699 runs of the fresh review main printed a wrong wall with a warning, and the branch prints one without.
- **Drafted ribs near the limit of the rate.** Where the end face of the rib cuts the ball between its sides, the tip is no longer named: 3 of
  42 runs, for example 10.91 +- 1.82 mm for a tip of 8 mm.
- **Share of thin sections near sharp edges.** With 15 shuffled orders, the share is off by more than 5 % in 6.3 % of the wedges on main and
  in 9.2 % on the branch, which has one order only.
- **Range left out.** Raised letters 1 mm wide, a recess or a spot face can bring a warning about a thinner section, and the range is then left
  out although the wall is right.

## What stays open

- **A wrong wall can still be printed with a range and without a warning.** See the fresh review below. Two kinds of places are not seen: the
  metal at a point or a line (drill point, V notch, V groove, small pore), and parallel faces so small that hardly any surface sample lies on
  them (a pin or a hole of 3 mm on a block of 200 mm).
- Since #3055 a search on the mesh names most of these places (see "With the search for narrow places"). A pin lower than it is wide stayed open
  here; since #3187 a second search names it.
- Drafted ribs can be refined more than needed, and edges under 45 degrees still go to the cell limit.

## Fresh review

A second reviewer knew only the claim "no wrong wall with a range and without a warning" and built about 170 castings to break it, in 699 runs
with at most 2e6 cells. The claim is false:

| 699 runs | main 88cbc99c | branch 8e6e4703 |
|---|---|---|
| Wrong, printed with a range, no warning | 151 | 50 |

Of the 50, main is silent too in 41 and warns in 9. In those 9, main names no section or a wrong one. Most of the 50 are drill points over
a floor (the smallest hole is 5 mm), V notches, V grooves round a shaft and round pores; 3 are small holes with a flat floor. Examples: 5 mm under
a drill point in a 200x200x40 mm block gives 40.0 +- 12.9 mm, and 16 mm in the groove of a 30 mm shaft gives 27.56 +- 8.8 mm. The castings
were chosen to break the rule, so 50 of 699 is no rate for real castings. No right wall got a new warning, and 13 castings gave the same result
in 5 orders of their triangles.

## More voxels for the hot spots?

80 castings in 6 orientations, limit 5e6 cells. "Missed" is a run with another number of hot spots than a grid of about 4e6 cells.

| Voxels across the thinnest wall | Missed, first 160 runs | Missed, next 320 runs | Mean cells, next 320 runs | Time |
|---|---|---|---|---|
| main, 4 | 6 | 9 | 1.50 M | 812 s |
| branch, 4 | 11 | 24 | 0.70 M | 510 s |
| branch, 5 | 6 | 22 | 0.91 M | 543 s |
| branch, 6 | 10 | 16 | 1.16 M | 644 s |

Five voxels looked good in the first runs only. Eight voxels miss 2 of the first 160, with 1.45 M cells instead of the 1.14 M of main. At least 12,
16, 24 or 32 voxels across the smallest extent of the casting miss 11, 11, 11 and 9 of them. So no minimum on the extent brings the
number of main back; eight voxels across the wall do, for more cells (next table). Main finds more because it goes to the cell limit at walls between holes.

### Four, six, seven or eight voxels, 480 runs

80 castings in 6 poses, at most 5 million cells. "First" is the first 160 runs, "next" the other 320.

| Grid | Miscounted hot spots: first / next / all | Mean cells | Time | Peak memory: mean / max | At the cell limit |
|---|---:|---:|---:|---:|---:|
| main (4) | 6 / 9 / 15 | 1.38 M | 1263 s | 0.17 / 0.41 GB | 103 |
| new, 4 | 11 / 24 / 35 | 0.62 M | 862 s | 0.15 / 0.33 GB | 30 |
| new, 6 | 10 / 16 / 26 | 1.06 M | 1150 s | 0.16 / 0.37 GB | 51 |
| new, 7 | 7 / 5 / 12 | 1.45 M | 1354 s | 0.18 / 0.40 GB | 89 |
| new, 8 | 2 / 4 / 6 | 1.71 M | 1520 s | 0.19 / 0.40 GB | 120 |

| Grid | Wall right | Wrong, with a range | Wrong, no range | Wrong, no warning |
|---|---:|---:|---:|---:|
| main (4) | 331 | 94 | 7 | 0 |
| new, 4 | 416 | 4 | 12 | 4 |
| new, 6 | 419 | 0 | 13 | 0 |
| new, 7 | 416 | 2 | 14 | 1 |
| new, 8 | 416 | 4 | 12 | 2 |

Castings without a value by hand are left out of the second table. Every miscounted run has a warning about hot spots, zones or
the modulus.

11 housings with walls of 3 to 6 mm and 200 to 800 mm long, 2 poses, at most 20 million cells: 21 of the 22 runs end at the cell
limit on main and with 4 voxels, 22 with 6, 7 or 8. All grids then have 19.8 to 19.9 million cells on average, take 437 to 465 s
for the 22 runs and need at most 0.82 GB. So more voxels cost little there, because the limit already decides.

### One step from the settled wall, 480 runs

The table above is of a search that is not monotone in the number of voxels: it ends with a try on a coarser grid, and whether that try
succeeds is luck. 8 voxels gave a coarser grid than 4 in 3 of the 480 runs, 7 coarser than 6 in 45. On a wheel with six spokes 4 voxels ended on
1.39 mm and 8 on 1.79 mm. Now the wall settles with 4 voxels, and more voxels only refine that grid, in one step to wall / N. 10 is then coarser
than 8 in 3 runs, by at most 0.3 %, all at the cell limit.

| Grid | Miscounted hot spots | Of these without a warning | Wall right | Mean cells | Time | Coarser than main with fewer hot spots |
|---|---:|---:|---:|---:|---:|---:|
| main (4) | 15 | 0 | 331 | 1.38 M | 1263 s | - |
| one step, 4 | 35 | 0 | 416 | 0.62 M | 915 s | 20 |
| one step, 6 | 33 | 0 | 413 | 0.71 M | 985 s | 19 |
| one step, 8 | 27 | 2 | 412 | 1.10 M | 1199 s | 14 |
| one step, 10 | 12 | 1 | 410 | 1.61 M | 1461 s | 0 |

So voxels across the wall settle the wall, but not the grid that the hot spots need.

### A floor on the number of cells

The wall settles with 4 voxels; a grid with fewer cells than the floor is then refined to the floor. The reference is the count on 8 million
cells. On the first 160 runs a grid of 16 million cells agrees with it in 159. Every wrong count is too low, and each has a warning about hot
spots, zones or the modulus.

| Grid | Too few hot spots, of 480 | Mean cells | Time | Largest peak memory |
|---|---:|---:|---:|---:|
| main | 17 | 1.38 M | 1263 s | 0.41 GB |
| new, no floor | 37 | 0.62 M | 915 s | 0.34 GB |
| floor 1 M | 20 | 1.38 M | 1238 s | 0.34 GB |
| floor 2 M | 17 | 2.32 M | 1693 s | 0.34 GB |
| floor 4 M | 2 | 4.25 M | 2560 s | 0.38 GB |

The floor grids were computed with a given spacing, and the finer of the floor and the settled grid was taken. The time leaves out the passes
that settle the wall when the floor decides.

Five invented castings of 220 to 340 mm, at most 100 million cells. Hot spots by grid, then the time of `mrf analyze` and `mrf hot-spots`
together on 4 CPUs (without the passes that settle the wall for the floors):

| Casting | main | new, no floor | 4 M cells | 8 M | 16 M | 51 M |
|---|---:|---:|---:|---:|---:|---:|
| bracket | 1 (1.4 M), 7.2 s | 1 (1.4 M), 7.3 s | 1, 8.8 s | 4, 11.3 s | 5 | 5 |
| bearing | 2 (0.2 M), 6.5 s | 2 (0.2 M), 6.2 s | 2, 9.4 s | 2, 12.2 s | 2 | 2 |
| wheel | 12 (24.9 M), 19.3 s | 6 (3.2 M), 7.7 s | 6, 7.4 s | 9, 9.7 s | 11 | 12 |
| valve | 7 (98 M), 73.2 s | 3 (5.1 M), 15.4 s | 3, 9.7 s | 3, 12.3 s | 4 | 4 |
| housing | 4 (100 M), 53.4 s | 4 (100 M), 53.0 s | 1, 8.8 s | 2, 12.4 s | 3 | 4 |

The columns with a number of cells are given grids; with a floor, a settled grid that is finer stays (valve, housing). Which number is right for
the valve, 4 or 7, is open. No floor up to 8 million cells finds all hot spots of the bracket, the wheel and the valve. The warning that maxima
below the prominence were left out is present wherever a count is lower than on the finest grid of the row.

**The thinnest wall stays that of the settled grid.** The rows for 6, 8 and 10 voxels above took a second estimate on the finer grid. That is
no longer done. 432 of the 480 runs have a hand value:

| Wall from | Right, of 432 | Wrong without a warning | Warnings about a hidden section, of 480 | Mean error | Median error |
|---|---:|---:|---:|---:|---:|
| main | 331 | 0 | 36 | 84.0 % | 8.8 % |
| settled grid | 416 | 4 | 7 | 8.1 % | 7.3 % |
| finer grid | 411 | 7 | 20 | 4.3 % | 2.8 % |

The 4 cases without a warning are ribs of 4 mm at the tip with a draft of 9 or 10 degrees, given as 5.2 to 6.1 mm. The table compares them
with the width of the tip. The program defines the thickness as the largest ball, which is 4.60 to 4.77 mm there. **The reference was
changed after these results were known:** against the ball the settled grid is right in 420 of 432 and has no silent case. Main has 331 in both
countings. A warning for such ribs was tried and dropped: 4 false ones for 3 right ones.

The finer grid halves the mean error, but far finer than the wall it takes the slope of a drafted rib, or the edge around a round boss, for a
thinner section. It named sections that do not exist in the demo model and in a box with a boss.

**The convergence check** (`mrf hot-spots --convergence`) compares the grid with one of half its spacing, so its price follows the floor:

| Casting | main | Hot spots, given and finer grid | floor 4 M | Hot spots, given and finer grid |
|---|---:|---:|---:|---:|
| box | 1.4 s, 0.2 GB | 1, 1 | 24.5 s, 2.3 GB | 1, 1 |
| bearing | 5.1 s, 0.5 GB | 2, 2 | 21.1 s, 1.6 GB | 2, 2 |
| bracket | 10.3 s, 0.8 GB | 1, 4 | 20.6 s, 1.5 GB | 1, 5 |
| wheel | not possible, 199 M cells | - | 17.0 s, 1.4 GB | 6, 12 |
| valve | not possible, 786 M cells | - | 27.8 s, 1.8 GB | 3, 4 |

The check can also compare the grid with a coarser one of twice its spacing. A false alarm is a right count that the check does not confirm;
the time is the mean of one check on one CPU.

| Grid | Runs | Compared with | Wrong counts caught | False alarms | Time |
|---|---:|---|---:|---:|---:|
| main | 160 | h / 2 | 5 of 6 | 14 of 154 | 7.3 s |
| floor 1 M | 480 | h / 2 | 20 of 20 | 37 of 460 | 8.6 s |
| floor 1 M | 480 | 2 h | 20 of 20 | 39 of 460 | 1.5 s |
| floor 4 M | 80 | h / 2 | none wrong | 9 of 80 | 31.5 s |
| floor 4 M | 80 | 2 h | none wrong | 11 of 80 | 4.2 s |

On the 4 M grids of the bracket, the wheel and the valve, whose counts are too low, both ways refuse to confirm; both confirm the bearing.
Against 2 h the check took 2 to 5 s instead of 12 to 25 s, but only h / 2 shows how many hot spots a finer grid has. On the bracket both
coarse grids have one hot spot, and the check refuses for another reason than the count.

### A second grid where the hot spots stay unclear

This is what the branch does now. The first grid has 1 million cells, or more where the wall needs them. When the hot spot search warns about
maxima that the grid leaves open (`hot_spot_unresolved_prominence`), the analysis is made once more on up to 50 million cells. (There is no
second grid when the first one has more than 25 million cells; none of the 480 runs below had that and the warning; the housing
below has.) 25 million cells were measured first. When the warning
is still there, it stays. The numbers below are of the whole analysis with the hot spots, as built, each run in a process of its own, three at a
time on 4 CPUs, with the cell limit of the program (100 million).

The reference of 8 million cells used above is too coarse for this: it hid misses. Every run got a new one, with 50 million cells where the
second grid was made and 25 million elsewhere. Turning a casting does not change its hot spots, so the reference of a casting is the count on
its finest grid without the warning, over all 6 poses.

| 480 runs | main | first grid 1 M, second 25 M | first grid 1 M, second 50 M |
|---|---:|---:|---:|
| Wrong number of hot spots, runs (castings) | 27 (8) | 18 (3) | 16 (3) |
| Of these without the warning about open maxima | 11 | 10 | 10 |
| Prominence of the hot spots missed | 2 to 5 mm in 5 castings, 0.3 to 0.6 mm in 3 | 0.3 to 0.6 mm in 3 castings | the same |
| Runs with the warning | 24 | 14 | 12 |
| Time, sum | 6030 s | 2045 s | 2434 s |
| Time, median and largest | 0.9 s, 254 s | 2.0 s, 56 s | 2.0 s, 73 s |
| Largest peak memory | 4.75 GB | 1.25 GB | 2.3 GB |
| Runs with a second grid, of these with the warning left | - | 25, 14 | 25, 12 |
| Runs where a check at half the spacing would exceed the cell limit | 70 | 28 | 28 |

The 25 runs with 50 million cells ran while small tests used the computer, so their times are rather too long. The other 455 runs are the same in
both columns. The silent misses hardly fall against main, 10 instead of 11, but they are the small ones now. The median run gets slower.

The finest grids of the 25 refined runs have 50 million cells too, so for them the reference is not independent. Two other things support it: main has
finer grids, up to 100 million cells, for three of these six castings (8, 5 and 6 hot spots, the same counts), and for the void in a block and the two
cubes with a bar the counts of 2 and 3 are those of the design. For the crossing holes the 8 come from one grid of 25 million cells without the warning.

Compared pose by pose with its own reference grid only, main is wrong in 22 runs and the branch with 25 million cells in 4 (2 of them silent). That count is too kind to the
branch, because some reference grids carry the warning themselves.

The 18 wrong runs with 25 million cells are three blocks with small holes, all 6 poses each. They show three kinds of misses:

- **Announced (8 runs).** The warning is there after the second grid: two holes of 5 mm radius 4 mm apart (4 poses, 3 instead of 5), two crossing holes
  (4 poses, 4 instead of 8). With 50 million cells, 2 of these 8 runs are right.
- **Silent because the first grid is too coarse for the warning (4 runs).** The same two blocks in 2 poses each. The maxima have a prominence of
  0.4 to 0.6 mm in balls of 31 and 36 mm. The warning starts at half a voxel diagonal, 0.6 to 0.8 mm on the first grid. Grids of about 3 to 8 million cells
  warn, 16 million show the hot spots.
- **Silent on nearly every grid (6 runs).** A block with an oblique hole: a maximum of 0.27 mm in a ball of 21 mm. Only a grid of 100 million cells in one
  pose shows it. The warning starts at about 10 to 25 million cells.

Main misses other hot spots, without a warning: the bar beside two cubes (a ball of 70 mm, prominence 5 mm), or the second of two overlapping
bodies (ball 60 mm, 5.2 mm).

The grid is coarser than that of main in 102 runs, by a factor of 2.2 in the middle one, and finer in 324. All 18 wrong runs are among the 102; main is wrong in
12 of the 18.

A larger first grid does not help. With 2 million cells the same 18 runs are wrong, 10 silent, for about 24 % more time; with 4 million 16 are wrong, 11
silent, for about 50 % more (put together from single grids).

Five invented castings, as built and in three random orientations. `!` counts the orientations with the warning. The last column has one grid of 50
million cells, or finer where the wall needs it:

| Casting | main | time, memory | 1 M, then 25 M | time, memory | 50 M |
|---|---|---:|---|---:|---|
| bearing | 2, 2, 2, 2 | 2 s, 0.2 GB | 2, 2, 2, 2 | 3 s, 0.2 GB | 2, 2, 2, 2 |
| bracket | 1, 1, 1, 1 (4!) | 3 to 7 s, 0.3 GB | 4, 3, 4, 4 (4!) | 23 to 25 s, 0.9 GB | 5, 4, 5, 4 (2!), 32 to 39 s, 1.6 GB |
| housing | 4, 4, 4, 4 (3!) | 69 to 82 s, 2.9 GB | 4, 4, 4, 4 (3!) | 68 to 80 s, 2.9 GB | the same grid |
| wheel, 12 by design | 12, 1, 1, 1 (3!) | 2 to 20 s, 0.9 GB | 12, 10, 11, 9 (3!) | 15 to 22 s, 0.9 GB | 12, 12, 12, 12, 24 to 35 s, 1.5 GB |
| valve | 7, 4, 4, 4 (4!) | 84 to 105 s, 3.1 GB | 4, 4, 4, 4 (4!) | 44 to 52 s, 1.0 GB | 6, 4, 4, 4 (4!), 52 to 56 s, 1.6 GB |

Every count that is lower with 25 million cells than with 50 million has the warning. 50 million cells find all hot spots of the wheel, for about
10 s and 0.7 GB more. `REFINED_GRID_CELLS` sets the number.

After a second grid, the hot spots take longer too: `mrf hot-spots` for the bracket needs 23 s and 1.7 GB instead of 1.4 s on main, and
`mrf hot-spots --convergence` stops at the cell limit and asks for a coarser analysis.

## With the search for narrow places

Since #3055 main searches the mesh for places that are thinner than the estimate (`narrow_place_thickness_m`). The grids that the wall
needs were made once more after that change, with the usual limit of 100 million cells (the tables above have a lower one):

| | Wall right, of 432 | Wrong without a warning | Hidden section named, of 480 | Narrow place named, of 480 | Time, sum |
|---|---:|---:|---:|---:|---:|
| main d622bc25 | 340 | 0 | 25 | 82 | 1556 s |
| this change with it | 424 | 4 | 6 | 0 | 438 s |

The 4 cases are the drafted ribs from above. Main names many places that are the thinnest wall of the casting; here the estimate has them. The search
stays, for places that are no wall on the grid, such as the metal between two small voids.

This change had a measure of its own for a narrow section between two nearly parallel faces. With the search it added one warning in the 480
runs, a false one (30 mm in two overlapping bodies that are 60 mm thick), so it was taken out. That
has a price outside these runs: it named a pin or rib that is lower than wide, which then went without a warning, as on main before #3187. Of 36 pins and ribs of 6,
10 and 16 mm on a block, 7 lost a right warning, for example a square pin of 10 mm that is 7 mm tall on a block of 50 mm. In 160 random pairs of voids it was
wrong without a warning in 27, the search in none. Apart from that warning, the merge changed no wall, no
range and no grid of the 480 runs.

## Older issues

Main 88cbc99c against 8e6e4703, random orientations, limit 1e6 cells (5e6 for #2247).

- #2247, two cubes 3 mm apart: **same.** A false section in 12 of 12 runs, 1.45 M cells on both; the range is now left out as well.
- #2255, cube with an edge ratio of 0.12: **about the same.** False sections 1 and 0 of 200, silent misses 0 and 1 (14.53 +- 4.99 for 20 mm).
- #2256, ellipsoids: 40x40x160 mm **better**, outside the range 14 and 5 of 30, of these silent 6 and 5. 40x80x140 mm **same**, silent 9 and 10 of 60.
- #2321, corners: **same.** Runs at the cell limit on both: corner tetrahedron 24 of 24, 45 degree wedge 14, 60 degree wedge 24; regular
  tetrahedron 8 and 10.

## Files

`walls_94_castings.csv`, `walls_49_new_castings.csv` and `walls_review.csv` have one row per run. The scripts end in `.py.txt` because they do
not follow the code style of the repository. `corpus2` builds the second set, `run` measures it, `cmp` compares two results, `given` uses a given
spacing, `hs` and `hscmp` look at the hot spots, `ordq` at the wedges, `hs4` and `hs4cmp` at more
voxels for the hot spots, `hs6` and `hs6cmp` make and compare the runs with 4, 6, 7 and 8 voxels, `hs7cmp` compares the runs with one step, `hs9` and
`floor` make and compare the runs with a floor, `five_cli` and `conv` time the five castings, `cv` and `cvcmp` run and compare the convergence checks, `wallcmp` compares the walls, `nar` and `narsum` do so with the search for narrow places, `c480` makes the runs of the whole analysis, `whole` those of the five castings and the finer references, `c480cmp`, `c480inv` and `c480sum` compare them, `turn` and `turnhs` turn the wheel and the valve, `varb`, `adapt`, `ribs` and `sign` are the variants and the warning for ribs that were dropped, `cv5` checks the five castings, `thin` the housings, `iss` runs the older issues, `review_shapes*` build the castings of the reviews (`fresh1` to `fresh3` the fresh one,
results in `walls_fresh_review.csv`). The first set is built
from the shapes in [`../automatic-grid-order-2026-12-25`](../automatic-grid-order-2026-12-25/README.md), the tests of `mrf-mesh` and the castings
of the audit.
