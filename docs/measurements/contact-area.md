# Contact area of curved and oblique walls

A voxel grid shows a curved or oblique wall as a staircase, whose faces have more area than the wall. With the heat
transfer coefficient h on every face too much heat passes, and the solidification time is too short on any grid (issue
#2408). Since version 5 the solver multiplies h on each of these faces by a factor from the surface mesh. This page
measures the times before and after. How the factor is made:
[How the solidification solver works](../theory/solidification-solver.md#staircase-area-of-curved-walls).

> **All materials on this page are fictitious.** The page says how well the solver solves its equations, not how well it
> predicts a real casting.

**In short**, for the curved and turned castings below with a contact resistance:

| Voxel | Before | After | Along the grid, unchanged |
|---:|---|---|---|
| 5 mm | -17.2 to +8.9 % | +2.3 to +12.6 % | +2.2 to +15.3 % |
| 2.5 mm | -20.3 to +1.3 % | 0.0 to +5.3 % | +0.6 to +4.4 % |
| 1.67 mm | -20.0 to -1.6 % | -0.5 to +2.1 % | +0.3 to +2.0 % |

- **Before, a finer grid did not help.** The error went to a limit that depends on h, -20 % for the ball at h = 100.
- **After, the error shrinks with the voxels** and is about as large as on walls along the grid.
- **On coarse grids some times get worse**, see [below](#what-gets-worse).
- **Two more complex castings gain little at the usual voxel sizes**: the typical error (root mean square of 22 runs)
  falls from 3.1 to 2.6 %. The pose of a casting in the grid still changes its time by several percent, see
  [below](#how-much-the-pose-still-matters).

## Errors before and after

`before -> after`, in percent of the last solidification time. Plus means that the solver freezes too slowly. h is in
W/(m2 K); "perfect" means no contact resistance, where the factor has nothing to act on.

| Casting | Voxel, mm | h = 100 | h = 300 | h = 1000 | h = perfect |
| --- | ---: | ---: | ---: | ---: | ---: |
| plate, along the grid | 5 | +2.2 -> +2.2 | +5.0 -> +5.0 | +8.4 -> +8.4 | +11.6 -> +11.6 |
| plate, along the grid | 2.5 | +0.6 -> +0.6 | +1.3 -> +1.3 | +2.3 -> +2.3 | +3.3 -> +3.3 |
| plate, along the grid | 1.67 | +0.3 -> +0.3 | +0.6 -> +0.6 | +1.0 -> +1.0 | +1.5 -> +1.5 |
| plate, turned 0/30/0 | 5 | -11.1 -> +2.3 | -5.8 -> +3.3 | +0.0 -> +4.4 | +5.2 -> +5.2 |
| plate, turned 0/30/0 | 2.5 | -11.9 -> +1.5 | -7.4 -> +1.8 | -2.7 -> +1.8 | +1.2 -> +1.2 |
| plate, turned 0/30/0 | 1.67 | -12.5 -> +0.9 | -8.2 -> +1.0 | -3.6 -> +0.8 | +0.1 -> +0.1 |
| plate, turned 20/30/10 | 5 | -15.3 -> +4.6 | -7.9 -> +5.5 | -0.2 -> +6.2 | +6.4 -> +6.4 |
| plate, turned 20/30/10 | 2.5 | -17.8 -> +1.7 | -11.5 -> +1.7 | -5.0 -> +1.4 | +0.2 -> +0.2 |
| plate, turned 20/30/10 | 1.67 | -18.1 -> +1.3 | -11.9 -> +1.3 | -5.5 -> +0.9 | -0.4 -> -0.4 |
| endless cylinder | 5 | -7.2 -> +5.7 | -0.4 -> +8.0 | +7.0 -> +10.8 | +13.7 -> +13.7 |
| endless cylinder | 2.5 | -8.6 -> +4.4 | -3.7 -> +4.8 | +1.3 -> +5.3 | +5.5 -> +5.5 |
| endless cylinder | 1.67 | -12.8 -> -0.5 | -8.4 -> -0.3 | -4.1 -> -0.3 | -0.6 -> -0.6 |
| ball | 5 | -17.2 -> +3.5 | -7.5 -> +6.6 | +4.1 -> +11.1 | +16.5 -> +16.5 |
| ball | 2.5 | -20.3 -> +0.0 | -13.0 -> +1.1 | -4.9 -> +2.2 | +3.1 -> +3.1 |
| ball | 1.67 | -20.0 -> +0.7 | -13.6 -> +0.8 | -6.6 -> +0.8 | +0.2 -> +0.2 |
| cube, along the grid | 5 | +4.1 -> +4.1 | +9.2 -> +9.2 | +15.3 -> +15.3 | +21.2 -> +21.2 |
| cube, along the grid | 2.5 | +1.1 -> +1.1 | +2.6 -> +2.6 | +4.4 -> +4.4 | +6.3 -> +6.3 |
| cube, along the grid | 1.67 | +0.5 -> +0.5 | +1.1 -> +1.1 | +2.0 -> +2.0 | +2.8 -> +2.8 |
| cube, turned 0/0/45 | 5 | -6.9 -> +5.7 | +0.7 -> +8.8 | +8.9 -> +12.6 | +16.3 -> +16.3 |
| cube, turned 0/0/45 | 2.5 | -10.6 -> +1.5 | -5.3 -> +2.5 | +0.1 -> +3.7 | +4.9 -> +4.9 |
| cube, turned 0/0/45 | 1.67 | -10.7 -> +1.5 | -6.1 -> +1.8 | -1.6 -> +2.1 | +2.2 -> +2.2 |
| cube, turned 20/30/10 | 5 | -14.8 -> +3.1 | -6.2 -> +5.3 | +2.8 -> +8.1 | +10.8 -> +10.8 |
| cube, turned 20/30/10 | 2.5 | -15.4 -> +2.8 | -8.9 -> +3.0 | -2.6 -> +3.1 | +2.6 -> +2.6 |
| cube, turned 20/30/10 | 1.67 | -16.2 -> +1.7 | -9.9 -> +1.9 | -4.0 -> +1.7 | +0.6 -> +0.6 |
| mixed, along the grid | 5 | +3.4 -> +3.4 | +6.9 -> +6.9 | +10.5 -> +10.5 | +13.8 -> +13.8 |
| mixed, along the grid | 2.5 | +1.0 -> +1.0 | +1.9 -> +1.9 | +3.1 -> +3.1 | +4.1 -> +4.1 |
| mixed, along the grid | 1.67 | +0.4 -> +0.4 | +0.9 -> +0.9 | +1.4 -> +1.4 | +1.8 -> +1.8 |
| mixed, turned 20/30/10 | 5 | -10.6 -> +5.4 | -3.4 -> +6.4 | +3.1 -> +7.4 | +8.2 -> +8.2 |
| mixed, turned 20/30/10 | 2.5 | -13.1 -> +2.7 | -6.9 -> +2.8 | -1.8 -> +2.6 | +1.9 -> +1.9 |
| mixed, turned 20/30/10 | 1.67 | -14.0 -> +1.6 | -8.0 -> +1.7 | -2.9 -> +1.4 | +0.4 -> +0.4 |

- **Cylinder and ball** have a diameter of 40 mm. Their reference is the one-dimensional program
  `tools/radial_solidification.py`, which knows no voxels and shares no code with the solver.
- **The plate** has 20 x 120 x 120 mm and **the cube** 40 mm. **The mixed casting** is a block of 50 mm with two walls
  of 20 mm. The reference of the turned ones is the solver itself with the same casting along the grid, extrapolated
  from 2.5 and 1.67 mm. It is not independent, but the solver is
  [checked on such walls](solid-convergence.md) against the one-dimensional program.
- The turns are in degrees about x, y and z.

## What gets worse

On a coarse grid the sand takes up heat too slowly, so the times are too long. The larger area made them too short.
The two errors hid each other in part, and now only the first is left. The error got larger in 10 of 21 cases at 5 mm (by
up to 8 percentage points: the cube turned by 45 degrees at h = 300, from +0.7 to +8.8 %), in 5 of 21 at 2.5 mm (by up
to 4) and in 1 of 21 at 1.67 mm (by 0.5). The small errors before were chance: with finer voxels they grew.

The errors left on coarse grids are too long times, as on walls along the grid. The run warns about them where the heated
layer of the sand has fewer than 4 voxels.

## The error that is left on oblique walls

With the factor an oblique wall gets the right area. A small error is left, and it goes away slowly: along the grid it
falls with about the square of the voxel size, on an oblique wall only with the voxel size itself.

An endless slab of 20 mm shows it without anything else in the way. If its normal has whole components, for example 2, 3
and 6, all voxels in a layer have the same temperature, so the scheme of the solver can be computed for one voxel of each
layer. The factor is the exact one and the slab has exactly its thickness. Errors in percent against the one-dimensional
program, h = 300:

| Normal | 2.5 mm | 1.67 mm | 1.25 mm | 0.625 mm |
| --- | ---: | ---: | ---: | ---: |
| along the grid | +1.20 | +0.55 | +0.30 | +0.08 |
| 3, 4 | +0.33 | +0.14 | +0.09 | +0.04 |
| 8, 15 | +0.76 | +0.42 | +0.32 | +0.17 |
| 5, 12 | +0.93 | +0.60 | +0.47 | +0.28 |
| 1, 2, 2 | +0.41 | +0.25 | +0.19 | +0.10 |
| 2, 6, 9 | +0.70 | +0.51 | +0.42 | +0.25 |
| 2, 3, 6 | +0.99 | +0.73 | +0.60 | +0.35 |
| 1, 4, 8 | +1.05 | +0.77 | +0.64 | +0.39 |

- **From 2.5 to 1.67 mm it falls by only a quarter in the worst directions.** Two such grids can look as if a constant
  error were left. The finer ones show that it is not constant.
- **Where it comes from:** the faces of a staircase do not all pass the same heat. It depends on where
  a face lies in its step. That acts like a small added resistance, which shrinks with the voxel.
- **It has no simple formula.** It depends on the direction, h, the sand and the voxel size, and for a perfect contact it
  has the other sign (0.2 to 0.8 % too short at 1.67 mm). The solver does not correct it.
- Walls that are nearly along the grid have the longest steps and the largest errors here: a plate turned by only 8 and 5
  degrees is 1.6 % too long at 1.67 mm.

## How much the pose still matters

The same casting should freeze in the same time however it lies in the grid. Three invented castings were computed in up
to six poses: a bracket with ribs and a boss, a round housing, and a wheel with a riser. h is 500, the sand is 60 mm
thick. Errors in percent, `before -> after`, against the casting as drawn on a grid of 1 mm with the factors (bracket
249.7 s, housing 206.0 s, wheel 302.9 s; the last is good to about 1 % only).
In brackets: how far the volume of the metal cells is from the true one.

| Bracket | 5 mm | 2.5 mm | 1.67 mm |
| --- | ---: | ---: | ---: |
| as drawn | +20.4 -> +21.0 (+7.8) | -3.2 -> -2.4 (-1.7) | +2.1 -> +2.8 (+0.9) |
| 10 about z | +13.5 -> +14.7 (+5.5) | -3.3 -> -1.1 (-1.2) | +0.3 -> +1.8 (+0.9) |
| 43 about z | +13.1 -> +15.2 | -3.9 -> 0.0 | -0.7 -> +2.0 |
| 45 about z | +12.3 -> +14.4 (+6.3) | +1.4 -> +5.9 (-1.0) | +2.6 -> +5.8 (+2.8) |
| 30 about x, 20 about z | -3.1 -> +2.4 (-0.3) | -4.0 -> +1.1 (0.0) | -4.0 -> +1.1 (0.0) |
| 77 about (1, 2, 3) | -2.6 -> +3.6 (-0.2) | -4.5 -> +1.7 (0.0) | -5.0 -> +1.2 (0.0) |

| Housing | 2.5 mm | 1.67 mm |
| --- | ---: | ---: |
| as drawn | -2.5 -> -0.8 (-0.4) | +1.5 -> +3.3 (+0.3) |
| 10 about z | -3.0 -> -1.2 (-0.3) | not computed |
| 43 about z | -3.3 -> -1.7 (-0.3) | not computed |
| 45 about z | -2.4 -> -0.7 (-0.8) | +2.2 -> +3.4 (+0.2) |
| 30 about x, 20 about z | -2.9 -> +3.3 (-0.1) | -3.3 -> +2.6 (-0.1) |
| 77 about (1, 2, 3) | -3.3 -> +2.7 (-0.1) | -4.0 -> +1.9 (-0.1) |

| Wheel with a riser | 2.5 mm |
| --- | ---: |
| as drawn | -6.2 -> -3.7 |
| 10 about z | -6.2 -> -3.6 |
| 45 about z | -6.0 -> -3.4 |
| 30 about x, 20 about z | -0.1 -> +5.2 |
| 77 about (1, 2, 3) | -2.4 -> +3.0 |

- **The gain at these voxel sizes is small.** In the 22 runs of the bracket and the housing at 2.5 and 1.67 mm the
  typical error (root mean square) falls from 3.1 to 2.6 %, and the mean error goes from -2.0 to
  +1.5 %. In 8 of them the error gets larger. The error of the metal in the grid stays, and before it was hidden in part
  by the error of the area.
- **The reason for the factors is another one: without them a finer grid does not help.** The bracket turned 30 degrees
  about x and 20 about z has an error of -4.0, -4.0 and -4.2 % at 2.5, 1.67 and 1.25 mm without the factors, and of
  +1.1, +1.1 and +0.8 % with them.
- **The pose still changes the time by several percent**, also with the factors. From the lowest to the highest
  pose it is 8 points for the bracket and 5 for the housing at 2.5 mm (before: 6 and 1), and 5 and 2 points at 1.67 mm
  (before: 8 and 6).
- **The reason is the thickness of the walls in voxels.** A voxel is metal as a whole or not at all, so a wall along the
  grid, or at exactly 45 degrees to it, can be up to one layer of voxels too thick or too thin. A different place in the
  grid or a different voxel size changes the sign. The volume of the whole casting shows this only in part, because the
  time depends on the wall where the metal freezes last.
- **In poses where no wall fits the grid** the volume is right and only the area error is left. There the bracket stops 4
  to 5 % too early without the factors, on 1.67 mm as on 2.5 mm. With them it is 1 to 2 % too late. In the pose 30 about
  x, 20 about z it is within 1 % at 1.25 mm.
- **The oblique poses of the housing** are 2 to 3 % too late with the factors, more than the staircase explains. The
  metal is right there, and the error falls with the voxel size. Its cause is not known.
- **The smaller errors "before" in the other poses are chance**: a wall that is too thick or a coarse grid hides the area
  error.
- **The wheel**: the time is that of the casting; its riser stays liquid longer. The typical error falls from 4.9 to
  3.8 %, but in both oblique poses it gets larger. In the pose 30 about x, 20 about z the time was right by chance before.
  The cause of the error that is left there is not known.
- The reference has an error of its own, since its walls lie along the grid at 1 mm. The bracket gives 249.3 s at 2 mm.
  The wheel gives 1.4 % more at 2 mm than at 1 mm, so its reference is good to about 1 % only.

Metal cells that know how much metal they hold would remove most of this spread (issue #3131). Since version 7 of the solver
a run has them, but the tables on this page were made without them: [Metal contents](metal-contents.md).

## Walls along the grid

The factor is exactly 1 there, and the times keep every bit. A test compares them
(`tools/tests/test_contact_area_study.py`). Runs of box-shaped castings with risers,
open tops and half models gave the same times as before.

Where a curved or oblique surface lies within about 2 voxels of such a wall, its faces do get factors below 1, for
example around the foot of a round riser. The area of both surfaces together stays right.

## Cost

A ball of 200 mm with 82 000 triangles, on a machine with 4 threads:

| Voxel, mm | Million cells | Whole domain, s | Factors, s | Peak of the factors, MB | Kept, MB |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 4 | 0.3 | 1.2 | 0.1 | 36 | 0.2 |
| 2 | 2.2 | 1.4 | 0.2 | 56 | 0.8 |
| 1 | 17.6 | 3.1 | 0.8 | 102 | 3.0 |

The time steps take as long as before: 309 steps at 2 mm took 7.5 to 8.8 s without and 7.8 to 9.0 s with factors on
one thread, and 3.2 to 3.5 s and 3.1 to 3.3 s on four. The number of steps does not change.

## How to run it

```
uv run python tools/contact_area_study.py errors
uv run python tools/contact_area_study.py slab
uv run python tools/contact_area_study.py cost
```

The first takes about an hour, the second about three minutes, the third less than one minute. The numbers are from
2026-12-29, those of the slab from 2026-12-30. The castings in several poses were run
with `mrf solidify`; their shapes and inputs are not in the repository.
