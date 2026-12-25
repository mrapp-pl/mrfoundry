# Number of cells of the casting analysis: memory, time and results

Measured for issue #1071 (a resource budget in place of `MAX_CELLS`). It covers the grid of the casting analysis
(modulus, hot spots, feeding zones), not the solidification run.

**Results in short**

- The peak memory of the analysis is 35 to 50 bytes per cell of the whole box on grids above 2 x 10^7 cells; more metal in the
  box needs more. With a given spacing the hot spot step sets it. With the automatic spacing the search for the grid can need
  more than that.
- The time is 0.5 to 0.8 microseconds per cell there with a given spacing, for models of about 1300 triangles or fewer.
- The modulus of the whole casting does not change by more than 0.1 % from 10^5 to 2 x 10^8 cells when the volume comes
  from the cut-cell fractions.
- The inscribed radii stay within their stated uncertainty (half a voxel diagonal) on every grid.
- **The number of hot spots depends on the grid** until the voxel diagonal is below the smallest real prominence, because the
  threshold is one voxel diagonal. For "many" that takes more than ten times the cells of the automatic spacing. With a threshold
  fixed in millimeters, the number was the same on every grid tried.
- The modulus of a zone in a thin wall can jump by about 5 % between grids, up to 2 x 10^7 cells for one casting and up to
  2 x 10^8 for another.

## Machine and method

- **Machine:** one Linux container, Intel Xeon Processor @ 2.30GHz, 4 virtual cores, 16087 MiB of memory, no swap. Main at
  04cf141a, measured on 2026-12-25. Other computers will differ. Windows was not measured.
- **Run:** one fresh process for each row, one run each: `analyze_casting_model` with four threads, the
  results file in memory, then `analyze_hot_spots`. The app does the same in one process.
- **Peak:** `VmHWM` of the process, reset before each stage. The bytes per cell are the peak less the 67 MiB the process had
  before the analysis.
- **Cells above 10^8** were measured with the limit raised in the process.
- **Castings:** all fictitious. The dimensions are in `models.py.txt`.

| Name | Shape | Triangles | Metal in the box |
|---|---|---:|---:|
| compact | bearing block 220 x 140 x 155 mm, thinnest section about 34 mm by the estimate | 568 | 54 % |
| thin | open housing 300 x 200 x 150 mm, walls 6 mm, six bosses, two ribs | 1254 | 17 % |
| many | ribbed plate 400 x 260 mm with four risers, their necks and a runner, 12 bodies that touch | 1364 | 23 % |
| turned | each of these turned by 17, 29 and 41 degrees about x, y, z | 536 to 1364 | 19, 4, 6 % |
| block | 200 x 180 x 160 mm, the metal fills the box | 12 | 99 % |

A version of "many" whose bodies overlap by 2 mm was measured too. Its volumes are counted in whole voxels.

## 1. Memory and time

Peak in bytes per cell and time of the whole analysis with a given spacing:

| Cells | compact | thin | many | compact turned | thin turned | many turned |
|---:|---|---|---|---|---|---|
| 1.5 x 10^6 | 120 B, 2.2 s | 136 B, 2.7 s | 129 B, 3.1 s | 113 B, 1.8 s | 146 B, 2.3 s | 213 B, 3.4 s |
| 1.2 x 10^7 | 49 B, 9.4 s | 44 B, 10.9 s | 44 B, 11.0 s | 43 B, 7.8 s | 41 B, 7.4 s | 43 B, 10.2 s |
| 2.3 x 10^7 | 45 B, 16 s | 40 B, 18 s | 41 B, 18 s | 40 B, 14 s | 39 B, 13 s | 39 B, 15 s |
| 9.2 x 10^7 | 42 B, 53 s | 38 B, 50 s | 39 B, 49 s | 38 B, 52 s | 36 B, 49 s | 36 B, 50 s |
| 2.0 x 10^8 | 41 B, 114 s | 37 B, 111 s | 38 B, 97 s | 37 B, 103 s | 35 B, 96 s | 36 B, 90 s |

At 2.0 x 10^8 cells the peak was 6.6 to 7.7 GiB. The block needed 50 B per cell at 9.1 x 10^7 cells (4.3 GiB, 58 s).
Below about 5 x 10^6 cells the part that does not grow with the grid counts more than the cells: the peak less the 67 MiB was 72 to
353 MiB there.

**Which step sets the peak.** With a given spacing and a large grid it is the hot spot step, and in it the estimate of the
thinnest wall (`_thin_wall_warnings` in `hot_spots.py`), which adds 16 to 17 B per cell for a warning. The grid generator made nearly
the same estimate on the same grid before; only the generator leaves out the flanks of acute edges. The saving without it is less than
those 16 B, because the other parts of the step come close:

| Peak in the hot spot step, B per cell, *including* the 67 MiB | Cells | In the estimate | In the rest |
|---|---:|---:|---:|
| compact | 2.3 x 10^7 | 49.2 | 45.8 |
| thin | 4.4 x 10^7 | 40.0 | 33.0 |
| thin turned | 2.0 x 10^7 | 42.5 | 34.9 |
| many turned | 2.8 x 10^7 | 40.6 | 32.8 |
| block | 4.7 x 10^7 | 49.8 | 52.5 |

In the block the rest of the step sets the peak. Follow-up: issue #2620.

With the automatic spacing the search for the grid sets the peak of some castings, because it tries grids that are finer than the one
it takes: thin 1151 MiB (hot spots 489), thin turned 1813 (1554), many 508 (240), many with overlaps 830 (276).

| Peak of a stage at 2.0 x 10^8 cells, B per cell | Grid | Distance field | Modulus | Results file | Hot spots | Zone moduli |
|---|---:|---:|---:|---:|---:|---:|
| compact | 18.6 | 17.9 | 16.7 | 17.7 | 41.3 | 19.7 |

**The question before a large hot spot step** in the app takes 88.2 B for each voxel *inside* the metal. The step needs
memory for the whole box. For the thin turned casting at 4.2 x 10^7 cells (1.56 x 10^6 inside) that gives 131 MiB, and below
5 x 10^6 inside voxels the app does not ask. The process went to 1553 MiB, about 680 MiB above the stage before it.

**Triangles.** The compact casting with the same shape cut into more triangles, at 1.6 x 10^7 cells:
36 352 triangles 18 s, 581 632 triangles 45 s (568 triangles: 12.4 s, at the same number of cells). The peak changed from
770 to 876 MiB. The two moduli take most of the added time.

**Threads.** They shorten only the distance field: at 1.2 x 10^7 cells, 10.5 s with one thread and 9.4 s with four.

**Commands.** `mrf analyze` for the compact casting at 2.3 x 10^7 cells: 9.9 s, 797 MiB. `mrf hot-spots` after it: 10.9 s,
1184 MiB. (One run each; only these two lines are kept, in `commands-and-block.txt`.)

### The automatic spacing of today

| Casting | Finest cells tried | Cells taken | Voxel mm | Time s | Of it grid | Voxels across the estimated wall |
|---|---:|---:|---:|---:|---:|---:|
| compact | 8.2 x 10^6 | 8.2 x 10^6 | 0.85 | 7.3 | 1.6 | 41 |
| compact turned | 1.0 x 10^8 (the limit) | 1.0 x 10^8 | 0.52 | 55 | 12.5 | 66 |
| thin | 5.6 x 10^7 | 9.8 x 10^6 | 1.00 | 21.9 | 14.3 | 6.0 |
| thin turned | 9.1 x 10^7 | 4.2 x 10^7 | 1.01 | 41 | 22 | 5.4 |
| many | 2.0 x 10^7 | 1.9 x 10^6 | 2.09 | 10.0 | 6.2 | 5.0 |
| many turned | 2.3 x 10^7 | 2.3 x 10^7 | 1.38 | 20 | 4.1 | 6.6 |

The search refines for its own reasons (a hidden section, thin-section measure), not to reach four voxels. The turned compact
casting wants 0.455 mm for a wall of 34 mm, and only the limit stops it.

A large thin housing (1000 x 700 x 500 mm, walls 6 mm) needs 1.5 mm for four voxels, which is 1.05 x 10^8 cells: 58 s and
3.6 GiB with the limit raised. With the limit, the automatic spacing asked for 0.42 mm (some 5 x 10^9 cells), stopped at 1.53 mm, and
estimated the wall as 4.6 mm with three warnings. At the given 1.5 mm the estimate was 5.99 mm.

## 2. What a finer grid changes

One, two, four and eight times the cells of the automatic spacing. "Zone moduli" is the range of the change against the first
row of the same casting, over the zones whose hot spots could be paired (nearest pairs, at most 60 mm apart).

| Casting | Cells | Time s | Peak GiB | Modulus mm | Largest inscribed radius mm | Hot spots | Zone moduli |
|---|---:|---:|---:|---:|---:|---:|---|
| compact | 8.2 x 10^6 | 7 | 0.5 | 15.481 | 35.23 | 1 | |
| | 1.6 x 10^7 | 12 | 0.8 | 15.481 | 35.23 | 1 | 0 |
| | 3.2 x 10^7 | 23 | 1.4 | 15.481 | 35.42 | 1 | 0 |
| | 6.4 x 10^7 | 41 | 2.6 | 15.481 | 35.39 | 1 | 0 |
| thin | 9.8 x 10^6 | 11 | 0.5 | 3.651 | 12.38 | 6 | |
| | 1.9 x 10^7 | 19 | 0.8 | 3.651 | 12.70 | 6 | -3.5 to +5.2 % |
| | 3.9 x 10^7 | 29 | 1.5 | 3.651 | 12.90 | 6 | -3.5 to +5.2 % |
| | 7.7 x 10^7 | 48 | 2.8 | 3.651 | 12.70 | 6 | -3.5 to +5.1 % |
| many | 1.9 x 10^6 | 4 | 0.3 | 9.733 | 29.25 | 8 | |
| | 3.8 x 10^6 | 5 | 0.3 | 9.730 | 29.10 | 8 | -0.2 to +0.3 % |
| | 7.6 x 10^6 | 8 | 0.4 | 9.731 | 29.50 | 9 | up to +11 % |
| | 1.5 x 10^7 | 13 | 0.7 | 9.729 | 29.72 | 9 | up to +11 % |
| many turned | 2.3 x 10^7 | 17 | 0.9 | 9.730 | 29.45 | 9 | |
| | 4.6 x 10^7 | 27 | 1.7 | 9.730 | 29.49 | 9 | -2.8 to +0.7 % |
| | 9.2 x 10^7 | 50 | 3.2 | 9.730 | 29.57 | 10 | down to -7.5 % |
| | 1.8 x 10^8 | 94 | 6.2 | 9.729 | 29.65 | 10 | down to -7.5 % |

- **Modulus of the casting.** Within 0.1 % on every grid from 10^5 cells. With overlapping bodies, whose volume is counted in
  whole voxels, it still moved between 9.55 and 9.82 mm from 1.9 x 10^6 to 9.2 x 10^7 cells, without settling.
- **Inscribed radius.** The change against the finest grid was at most 0.71 of the sum of the two uncertainties (half a voxel
  diagonal each). It is stated, so the wanted accuracy gives the spacing: half a diagonal at 5 % of a radius of 35 mm
  is a voxel of 2.0 mm, 6 x 10^5 cells for the compact casting.
- **Hot spots.** A maximum counts when its prominence is above one voxel diagonal. The casting "many" has two shallow ones: at the
  crossing of the ribs (prominence 2.3 to 2.8 mm, depending on the grid) and in the plate under a riser (1.6 to 1.7 mm along the axes,
  1.8 to 2.1 mm turned). They become hot spots of their own only on voxels below about 1.4 and 0.9 mm. Then the zone of a boss goes
  from 2000 to 500 cm3 and its modulus from 10.1 to 11.2 mm. From 2.3 x 10^7 cells on the number stays at 10 for "many".
- **Zones in a thin wall.** Along a wall of equal thickness nothing says where one zone ends. The border falls in one of two places,
  depending on how the grid falls on the wall: the modulus of one boss of the thin housing is 3.60 or 3.78 mm. The number of voxels
  across the wall does not decide it: with 6 and with 8 voxels both values occur. 3.60 was last seen at 2.3 x 10^7 cells; the
  five grids from 3.9 x 10^7 cells on give 3.78. The turned housing, which is not in the table, still moves at 2 x 10^8 cells. See issue #2209.

### A threshold in millimeters

The thin housing, along the axes and turned, had 6 hot spots on every grid with 1.7 mm as well as with today's threshold.
Hot spots found for "many", with today's threshold (one voxel diagonal) and with two fixed ones:

| Casting | Voxel mm | One diagonal | 3.6 mm | 1.5 mm |
|---|---|---|---|---|
| many | 2.6, 2.09, 1.66, 1.31, 1.04, 0.83 | 7, 8, 8, 9, 9, 10 | 8 on all | 10 on all |
| many turned | 2.6, 2.09, 1.66, 1.31, 1.04 | 8, 8, 8, 9, 9 | 8 on all | 10 on all |

For "many" along the axes the zone moduli are then the same within 0.6 % from 2.6 mm (10^6 cells) to 0.83 mm (3 x 10^7 cells).
Turned, the number is the same, but the borders in the plate still move. A threshold below half a diagonal can admit false
maxima (`hot_spots.py`, "Threshold"); 1.5 mm is below it for voxels above 1.7 mm. None was seen in this case, which proves nothing for
other castings.

## 3. Two computers

If the grid filled half of the memory, a computer with twice the memory would take twice the cells. Largest change of a zone modulus,
the finest grid (2.0 x 10^8 cells) over a grid with fewer cells, for the zones that could be paired as above:

| Cells against 2.0 x 10^8 | compact | thin | thin turned | many | many turned |
|---|---|---|---|---|---|
| half | none | 0.2 % | 5.3 to 8.3 % | 0.1 % | 1.6 to 2.3 % |
| a quarter | none | none | 2.0 % | 0.3 % | 4.6 to 7.6 %, 9 hot spots, not 10 |
| an eighth | none | 5.1 % | 4.1 % | 0.2 % | 6.0 to 7.3 %, 9 hot spots, not 10 |

A range is from two grids whose spacing differs by 0.1 to 3 %: a very small change of the spacing changes the result as much as twice the
cells does. The modulus of the casting is the same on all. For the thin turned casting only three of the six zones could be paired in some rows,
because the place of a hot spot along a boss of equal thickness is not determined.

## Limits

One computer, one run per row, fictitious castings with few triangles, one turned position. The
times can differ by a factor on another computer. Raw data and scripts are in [data/analysis-cells-2026-12-25](data/analysis-cells-2026-12-25/).
