# Metal cells with their true content

A voxel is metal as a whole or not at all, so a wall that does not fit the grid is up to one layer of voxels too thick
or too thin, and freezes too late or too early (issue #3131). Since solver version 7 each metal cell holds the metal
that the model has there: its own part and that of the cells next to it that are not metal. Only the heat of the cell
changes, not the grid, the heat paths or the contact. How the metal is shared out is described in
`packages/mrf-mesh/src/mrfoundry/mesh/metal_contents.py`.

Every solidification run does this. `metal_contents = false` in the input file switches it off, and then every metal
voxel counts as full.

> **All materials on this page are fictitious.** The page says how well the solver solves its equations, not how well it
> predicts a real casting.

All runs below use the factors of the contact area (issue #2408). "Full cells" is the program without the contents.

## A wall against the one-dimensional program

An endless wall on voxels of 2.5 mm. Error of the last solidification time in percent, `full cells -> contents`:

| Wall in voxels | h = 100 | h = 300 | h = 1000 |
| --- | ---: | ---: | ---: |
| 6.6 | +9.3 -> +0.8 | +11.6 -> +2.0 | +14.5 -> +3.7 |
| 7 | +0.7 -> +0.7 | +1.7 -> +1.7 | +3.1 -> +3.1 |
| 7.2 | -3.2 -> +0.6 | -2.8 -> +1.5 | -2.0 -> +2.7 |
| 7.4 | -6.9 -> +0.5 | -7.0 -> +1.3 | -6.8 -> +2.4 |
| 7.499 | -8.6 -> +0.4 | -8.9 -> +1.2 | -9.0 -> +2.2 |
| 7.501 | +10.1 -> +0.7 | +12.3 -> +1.8 | +14.9 -> +3.1 |
| 7.6 | +8.0 -> +0.7 | +9.9 -> +1.7 | +12.2 -> +3.0 |
| 7.8 | +4.1 -> +0.6 | +5.4 -> +1.5 | +7.0 -> +2.6 |
| 8 | +0.5 -> +0.5 | +1.2 -> +1.2 | +2.2 -> +2.2 |

A wall that does not fit is now as good as one that does. A wall that fits keeps every bit.

## One casting in six poses

Last solidification time in s at h = 300 and 30 mm of sand, `full cells -> contents`:

| Pose (about x/y/z) | Bracket, 5 mm | Bracket, 2.5 mm | Housing, 2.5 mm |
| --- | ---: | ---: | ---: |
| 0/0/0 | 302.1 -> 269.6 | 243.2 -> 249.3 | 192.2 -> 195.1 |
| 45/0/0 | 286.2 -> 264.1 | 264.9 -> 251.4 | 205.5 -> 202.8 |
| 37/17/53 | 261.5 -> 258.8 | 252.2 -> 252.3 | 201.2 -> 200.8 |
| 30/0/20 | 258.1 -> 259.1 | 252.1 -> 252.7 | 202.6 -> 202.0 |
| 0/0/45 | 290.6 -> 260.4 | 265.1 -> 252.1 | 194.8 -> 196.1 |
| 0/0/10 | 290.8 -> 264.9 | 249.2 -> 251.9 | 191.4 -> 195.2 |
| **Highest minus lowest, % of the mean** | **15.6 -> 4.1** | **8.6 -> 1.4** | **7.1 -> 3.9** |

The volume of the metal was off by up to 7.8 % at 5 mm and 1.7 % at 2.5 mm. With the contents it is that of the model
up to rounding in all 18 runs. Repeated through `run_solidification` with and without `metal_contents`, all 36 times came
out the same within 0.1 s. These castings are single bodies; for overlapping ones see [Limits](#limits).

**What is left in the housing** has another cause: in the oblique poses the metal was right before, and the time hardly
changes. See [What is left](#what-is-left).

## Against a run on a fine grid

Independent runs by another agent, h = 500 and 60 mm of sand. Error of the last solidification time against the casting
as drawn on voxels of 1 mm with contents (bracket 250.2 s, housing 206.7 s) or without them (wheel 302.9 s, good to
about 1 %). Root mean square over the poses, and in brackets the highest minus the lowest error in points:

| Casting | Voxel | Poses | Before both changes | Contact area | Contact area and contents |
| --- | ---: | ---: | ---: | ---: | ---: |
| Bracket | 2.5 mm | 6 | 3.7 % (5.9) | 2.7 % (8.4) | **1.0 % (2.5)** |
| Bracket | 1.67 mm | 6 | 3.0 % (7.6) | 2.8 % (4.6) | **1.0 % (0.7)** |
| Housing | 2.5 mm | 6 | 3.2 % (1.0) | 2.0 % (5.0) | **1.7 % (2.8)** |
| Housing | 1.67 mm | 4 | 3.0 % (6.2) | 2.5 % (1.6) | **1.4 % (1.4)** |
| Wheel with riser | 2.5 mm | 5 | 4.9 % (6.1) | 3.9 % (8.8) | **2.4 % (4.8)** |

- **The same through `run_solidification`,** at 2.5 mm in the six poses of the table above, with an alloy that melts within
  1 K: bracket 3.4 % (8.2) without and 1.2 % (2.9) with the contents, housing 2.9 % (7.7) and 1.8 % (3.7). The poses are not
  all those of this table.
- **The bracket gains most, the housing least.** Against its fine run without contents (206.0 s) the housing at 2.5 mm
  has 2.0 % with and without the contents, so there the gain is within the doubt about the reference.
- The small spread of the housing at 2.5 mm before both changes is chance: all six times were about 3 % too short. At
  1.67 mm it was 6.2 points.
- **Voxels of 5 mm stay too coarse:** 5.1 % for the bracket and 4.7 % for the housing with both changes, and up to 9 %
  in one pose.

## What is left

With both changes nearly all times are too long, by up to 3 % for the housing and 5 % for the wheel at 2.5 mm, most in
oblique poses. The study in issue #3131 finds two causes:

- **The ordinary error of the grid,** which a plate along the grid has too: +2.0 % at 2.5 mm for a plate of 20 mm, and
  +1.9 % when it is turned. It falls with about the square of the voxel.
- **A small added resistance of the staircase** at the contact, up to about 0.06 voxels of sand. It falls only in
  proportion to the voxel, so it is the larger part at 1.25 mm: +1.0 % turned against +0.5 % along the grid.

Up to 1 point in the housing and 2 in the wheel is not explained.

## What it costs

**Steps.** A cell with half the metal changes its temperature twice as fast and needs shorter steps. The program has one
step for the box around the metal, so its worst cell sets the step of all cells in the box; the sand outside keeps its
long steps. A cell with little metal therefore takes some from the cells behind it
(`MIN_STEP_SHARE`). Wall of 7.501 voxels at h = 300:

| Share | Error | Steps against full cells |
| ---: | ---: | ---: |
| 0.05 (takes none) | +1.76 % | 1.67 |
| 0.7 | +1.76 % | 1.43 |
| **0.8** | +1.77 % | **1.25** |
| 0.9 | +1.77 % | 1.39 |
| 1 | +1.77 % | 1.67 |

- The share does not matter for the time: at most 0.13 points in eight such tables, for walls of 3.5 to 7.6 voxels and
  h = 300 and 1000.
- Above 9/11 the cell behind cannot give enough, so 0.8 is the best round value.
- In the 18 runs of the castings it takes 1.25 to 1.27 times the steps in 15, and 1.34, 1.46 and 2.09 times in three
  runs at 5 mm. There some corner cells find no neighbor with metal to spare.

**Time of a run** with four threads. "Before" takes equal steps everywhere and has full cells; "both" has long steps in
the sand and contents:

| Casting | Voxel | Both, times as fast as before | Long steps alone |
| --- | ---: | ---: | ---: |
| Bracket | 5 mm | 0.62 to 1.00 (runs of 2 to 5 s) | 1.05 to 1.14 |
| Bracket | 2.5 mm | 1.03 to 1.37 | 1.34 to 1.56 |
| Housing | 2.5 mm | 0.91 to 1.18 | 1.16 to 1.52 |
| Plate and mixed casting | 2.5 mm | 1.04 to 1.58 | 1.31 to 1.56 |
| Plate and mixed casting | 1.67 mm | 1.25 to 1.97 | 1.52 to 1.98 |

So the long steps about pay for the contents at 2.5 mm, and more than that on finer grids.

**Against the solver before all three changes** (contact area, long steps, contents), at 2.5 mm, h = 500, on 4 threads.
Best of three runs, or of six for the housing at 45, 0, 0 and 0, 0, 45, in seconds:

| Pose (degrees about x, y, z) | Bracket, before | Bracket, after | Housing, before | Housing, after |
| --- | ---: | ---: | ---: | ---: |
| as drawn | 21.9 | 20.7 | 37.0 | 32.5 |
| 45, 0, 0 | 43.0 | 37.1 | 58.4 | 69.5 |
| 0, 0, 45 | 44.0 | 39.1 | 47.8 | 41.4 |
| 0, 0, 10 | 35.7 | 32.5 | 56.4 | 47.8 |
| 30, 0, 20 | 60.6 | 61.3 | 73.8 | 81.7 |
| 37, 17, 53 | 68.5 | 71.4 | 72.7 | 70.0 |
| as drawn, 60 mm of sand | 34.3 | 22.9 | | |
| 30, 0, 20, 60 mm of sand | 82.8 | 67.8 | | |

- With 30 mm of sand the run takes 0.85 to 1.19 times as long as before, with 60 mm 0.67 and 0.82 times.
- The same run can take up to 25 % longer at another time on this machine, so a single ratio near 1 says little: the
  housing at 45, 0, 0 gave 1.19 in one series and 1.01 in the next.
- The runs after the change take 30 to 45 % more steps. The metal needs shorter ones where cells are not full, and most
  castings stay liquid a little longer.
- Making the domain takes 0.2 to 0.5 s longer.

**Finding the contents**, on a ball of 200 mm:

| Voxel | Cells | Contents | Time | Whole domain | Kept | Peak |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 mm | 0.3 million | 7,000 | 0.1 s | 1.1 s | 0.1 MB | 52 MB |
| 2 mm | 2.2 million | 27,000 | 0.2 s | 1.2 s | 0.4 MB | 73 MB |
| 1.25 mm | 9.0 million | 69,000 | 0.4 s | 2.1 s | 1.1 MB | 77 MB |

## Which numbers count the contents

One rule: **a volume of metal counts the contents, a number of cells counts voxels.**

| Count the contents | Count whole voxels |
| --- | --- |
| Heat stored in the run, and heat per cooling area | Every number of cells: regions, last place to freeze, Niyama |
| Volume of each body, also what is not solid at the end | Centroid of a liquid region |
| Volume of liquid regions, isolated metal and the last place to freeze | Percentages in the warnings about Niyama and the freezing zone |
| Volume in the warnings about Niyama, the freezing zone and metal that is not solid | Volume of the grid, in the record of the domain and in the warning that it differs from the model |

The last line on the right is a statement about the grid, not about the run. The warning says so, and the line "casting
volume on the voxel grid" of `mrf solidify` gives both volumes when they differ.

A cell at the joint of two bodies holds metal of both and counts for the body it belongs to. The sum of the bodies is
right.

## Limits

- **Overlapping bodies.** Where the surfaces of both pass through one voxel, the fraction of the union is not known. The
  voxel counts as a whole, as without contents, and a warning says how far the metal can be off if that is more than 1 %.
  Issue #1070 brings a better value for these voxels.
- **A body that crosses itself** by less than about half a voxel has that little metal twice, without a warning. With more,
  the contents are not used, and a warning says so.
- **Gaps thinner than a voxel.** The metal in them goes to both sides. Two plates of 3.4 and 3.0 voxels with a gap of 0.6
  voxels get 3.2 each.
- **Metal in parts so thin that no cell is metal** is left out of the run, with a warning that gives its volume. Parts
  thinner than about 0.13 voxels that do have cells get more metal than they have, also with a warning.
- **Chills and sleeves** keep whole voxels, as before.
- **Corner cells** can still need two to three times the steps. On a cube of 40 mm with a box riser at a random place it was
  1.0 to 2.3 times at voxels of 1.6 to 4 mm, and 3.2 times at 6.3 mm for a riser that overlaps the
  cube. With round risers it was 1.1 to 1.4.

The tables come from `tools/metal_contents_study.py` (`wall`, `share`, `cost`, `castings`). The bracket and the housing
are invented castings that are not in this repository.
