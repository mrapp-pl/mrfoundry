# Metal cells with their true content (prototype)

A voxel is metal as a whole or not at all, so a wall that does not fit the grid is up to one layer of voxels too thick
or too thin, and freezes too late or too early (issue #3131). In this prototype each metal cell holds the metal that the
model has there: its own part and that of the cells next to it that are not metal. Only the heat of the cell changes,
not the grid, the heat paths or the contact. How the metal is shared out is described in
`packages/mrf-mesh/src/mrfoundry/mesh/metal_contents.py`.

It is **switched off**: `generate_material_domain(..., with_metal_contents=True)` asks for it, and no command does.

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
up to rounding in all 18 runs.

**What is left in the housing** has another cause: in the oblique poses the metal was right before, and the time hardly
changes.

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
| Bracket | 5 mm | 0.62 to 1.00 (runs of 2 to 5 s) | 1.05 to 1.18 |
| Bracket | 2.5 mm | 1.03 to 1.37 | 1.34 to 1.56 |
| Housing | 2.5 mm | 0.91 to 1.18 | 1.16 to 1.52 |
| Plate and mixed casting | 2.5 mm | 1.04 to 1.58 | 1.31 to 1.58 |
| Plate and mixed casting | 1.67 mm | 1.25 to 1.97 | 1.52 to 1.98 |

So the long steps about pay for the contents at 2.5 mm, and more than that on finer grids. The sand is 30 mm thick here;
with more sand the long steps save more.

**Finding the contents**, on a ball of 200 mm:

| Voxel | Cells | Contents | Time | Whole domain | Kept | Peak |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 mm | 0.3 million | 7,000 | 0.1 s | 1.1 s | 0.1 MB | 52 MB |
| 2 mm | 2.2 million | 27,000 | 0.2 s | 1.2 s | 0.4 MB | 73 MB |
| 1.25 mm | 9.0 million | 69,000 | 0.4 s | 2.1 s | 1.1 MB | 77 MB |

## What is missing

- **Volumes in the results.** The heat, the times and the volume that is not solid at the end count the contents. The
  volumes of bodies, liquid regions and Niyama warnings still count whole voxels.
- **Chills and sleeves** keep whole voxels, as before.
- **Metal in parts so thin that no cell is metal** is left out of the run, with a warning that gives its volume.
- **A switch** in the workflow and the app, a new solver version, the theory page and the memory estimate.
- **Corner cells on coarse grids**, which can still need twice the steps.
- **A review** by someone who did not write it.

The tables come from `tools/metal_contents_study.py` (`wall`, `share`, `cost`, `castings`). The bracket and the housing
are invented castings that are not in this repository.
