# Accuracy of the solidification solver

How far the solidification times of `mrfoundry.solid` (ADR 0014) are from the solution of its own equations, and what
the voxel size, the time step, the staircase of voxel faces and the sand box do to them (issue #2185). How the solver
works and where these errors come from: [How the solidification solver works](../theory/solidification-solver.md).

> **All materials on this page are fictitious.** They have the size of steel and sand but describe no real material.
> The page says how well the solver solves its equations. It does not say how well it predicts a real casting.

> **This page measures the solver without the correction for curved and oblique walls**, which it has since version 5.
> `tools/solid_convergence_study.py` leaves the correction out, so its numbers can be made again. What the correction
> changes is on [a page of its own](contact-area.md). For walls along the grid it changes nothing.
> It also measures without the longer steps in the mold, which came with version 6: they shorten the times by less than
> 0.06 % in most cases and by up to 0.34 % ([measured here](long-mold-steps.md)).
> And every metal voxel counts as full here. Since version 7 a run counts the true metal in the voxels at the surface,
> which removes most of the error of walls that are not a whole number of voxels ([measured here](metal-contents.md)).

**In short**, for the last solidification time:

- **The solver solves its equations.** On a flat wall along the grid it converges to a separate one-dimensional
  solution within 0.03 %. On the same cells the two programs differ by 0.003 %.
- **Four voxels per wall are coarse.** For these materials the time is 3 to 11 % too long on a plate and **29 to 66 %
  too long on a cube** (against the solver itself on finer grids). A sphere, with an independent reference, reaches
  +41 % at four voxels and +61 % at five. With half the sand conductivity the cube reaches +92 %. The 3 to 11 % of
  issue #2409 hold for plates only.
- **A wall that is not a whole number of voxels can be much worse when every voxel counts as full.** It gets up to one layer too many or too few. At 3.5,
  3.9, 4.1 and 4.5 voxels per wall the time was from 29 % too short to 62 % too long on a plate, and up to 129 % too long
  on a cube. These are not the limits: the closer the wall is to a whole number of voxels, the larger the error can be.
- **Curved and oblique walls with a contact resistance do not converge to the right time.** With h = 300 W/(m2 K) a
  sphere stays 13.6 % too short on the finest grid, a cylinder 8.1 % and a cube turned by 45 degrees 5.8 %. This
  confirms issue #2408.
- **The time step hardly matters from 8 voxels per wall on:** the default factor changes the time by less than 0.05 %
  there. At 4 voxels it is up to 0.32 %, at 2 voxels up to 3.9 %.
- **The box warning comes early.** Where it was absent, the box changed the time by less than 0.0001 %. A change of
  0.1 % needed outer sand that warmed by about 300 K, and the warning starts at 15 K.

## How to read an error

An error is the time of the solver over the reference, minus 1. Plus means that the solver freezes too slowly. "Voxels
per wall" is the thickness, diameter or edge over the voxel size. h is the heat transfer coefficient of the contact in
W/(m2 K); "perfect" means no contact resistance.

| Solid | Computed part | Reference | Independent of the solver? |
|---|---|---|---|
| plate, 8 to 60 mm, endless | one column of voxels | one-dimensional solution | **yes** |
| cylinder, diameter 40 mm, endless, along the grid | a quarter of one layer | one-dimensional solution | **yes** |
| sphere, diameter 40 mm | one eighth | one-dimensional solution | **yes** |
| cube, edge 40 mm, along the grid or turned | one eighth or more | the solver itself on finer grids along the grid, extrapolated | **no** |
| sand box, whole cube and plate | everything | the solver itself in the thickest box | **no** |

- **The one-dimensional solution** is `tools/radial_solidification.py`. It is our own derivation, not from a handbook,
  and shares no code with `mrfoundry.solid`: shells that get finer towards the contact, an implicit integrator with an
  error tolerance, and its own curve of the enthalpy.
- **What the two share:** the physical model, the idea of storing the enthalpy, and the formula of the heat flow between
  two cells (the two half cells and the contact in series, each half cell with the conductivity at the temperature of
  its center). So an error in the model would not show, and the comparison on equal cells does not test the formula. The
  convergence towards the fine shells does, because there every consistent formula has the same limit.
- **Its own error:** 200 shells per material against 400 change the time by 0.004 to 0.041 %. Tests check it against
  fields whose heat balance is known and against a closed formula for a body of one temperature
  (`tools/tests/test_radial_solidification.py`).
- **It gives the reference values of the issues again:** all eleven of #2408 and #2409 that were computed, within 0.1
  %.
- **An exact solution of freezing** that needs no handbook, with the local times:
  [Freezing against an exact solution](freezing-reference.md). TODO(source): the Neumann solution itself still waits for
  a page of a handbook.

## What to expect from N voxels across the wall

Lowest and highest error for the fictitious materials below and h from 300 to perfect contact:

| Voxels per wall | Plate along the grid | Cube along the grid | Cylinder along the grid | Sphere |
|---:|---:|---:|---:|---:|
| 2 | +11 to +40 % | - | - | - |
| 3 | +6 to +21 % | - | - | - |
| 4 | +3 to +11 % | +29 to +66 % | +2 to +29 % | 0 to +41 % |
| 5 | +2 to +9 % | +25 to +54 % | +12 to +37 % | +17 to +61 % |
| 6 | +1 to +6 % | +16 to +36 % | +12 to +32 % | +4 to +38 % |
| 7 | +1 to +5 % | +14 to +31 % | -5 to +10 % | -5 to +22 % |
| 8 | +0.8 to +3.4 % | +9 to +22 % | 0 to +14 % | -7 to +17 % |
| 9 | +0.7 to +3.0 % | +9 to +20 % | +4 to +18 % | -11 to +13 % |
| 10 | +0.5 to +2.3 % | +6 to +16 % | -4 to +7 % | -9 to +11 % |
| 12 | +0.3 to +1.6 % | +5 to +12 % | -7 to +3 % | -11 to +6 % |
| 14 | +0.3 to +1.2 % | +4 to +9 % | -5 to +4 % | -11 to +6 % |
| 16 | +0.2 to +1.0 % | +3 to +7 % | -4 to +6 % | -13 to +3 % |
| 24 | +0.1 to +0.5 % | +1.4 to +3.8 % | -8 to -1 % | -14 to 0 % |
| 32 | +0.1 to +0.3 % | +0.8 to +2.4 % | -7 to +1 % | -14 to 0 % |
| 48 | - | - | -8 to -1 % | - |

**Limits of this table.** Use it for the size of the error, not to correct a result:

- **The wall must be a whole number of voxels.** The columns for the plate and the cube hold only then. The default
  alignment of the grid ensures this for the outer dimensions of the casting, not for a wall inside it. The section
  "Walls that are no whole number of voxels" shows what happens otherwise.
- **The columns for curved walls jump from row to row**, because the volume of the voxels does. Do not read a number of
  voxels as better because its row is: take the worst of the row and its neighbors.
- **Other materials change it.** On the plate of 20 mm the error at 4 voxels went from +1.7 to +20 % when one property
  at a time was changed, and at 8 voxels from +0.5 to +5.9 %. The cube went up to +92 % at 4 voxels and to +32 % at 8
  (section "Other materials").
- **On the plate and the cube the low end belongs to h = 300 or 400 and the high end to perfect contact.** On a plate
  the error depends on the product of h and the wall only, for given materials and temperatures:
  8 mm at h = 2000 has the error of 40 mm at h = 400.
- **For curved walls a small error can be luck.** Three errors of either sign add up there, see below.
- It holds for the *last* solidification time. Temperatures and times close to the surface were not put into a table.
- Two runs with different voxel sizes on the real casting say more than this table.

### Walls that are no whole number of voxels

A voxel is metal when its center is. A wall of 4.5 voxels gets 4 or 5 layers, whichever its place on the grid gives it.
Here the voxel size was kept and the wall was moved on the grid:

| Wall over voxel | Layers | Plate 20 mm, h = 300 | h = 3000 | perfect | Cube 40 mm, h = 300 | h = 3000 | perfect |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 3.5 | 3 | -15.2 % | -11.8 % | -10.9 % | +13.7 % | +44.1 % | +51.4 % |
| 3.5 | 4 | +30.5 % | +42.6 % | +45.6 % | +63.7 % | +106.1 % | +116.3 % |
| 3.9 | 3 | -28.9 % | -28.4 % | -28.2 % | -6.2 % | +16.4 % | +21.9 % |
| 3.9 | 4 | +9.0 % | +15.6 % | +17.2 % | +35.1 % | +66.6 % | +74.2 % |
| 4.1 | 4 | +0.4 % | +4.9 % | +6.1 % | +23.7 % | +50.9 % | +57.6 % |
| 4.1 | 5 | +43.8 % | +58.2 % | +61.6 % | +76.7 % | +118.7 % | +128.8 % |
| 4.5 | 4 | -13.7 % | -12.4 % | -11.9 % | +5.1 % | +25.7 % | +30.9 % |
| 4.5 | 5 | +23.1 % | +32.0 % | +34.2 % | +49.9 % | +82.1 % | +90.0 % |
| 5.5 | 5 | -11.3 % | -10.5 % | -10.2 % | +5.7 % | +22.8 % | +27.2 % |
| 5.5 | 6 | +17.8 % | +24.1 % | +25.7 % | +34.4 % | +56.3 % | +61.8 % |
| 8.5 | 8 | -8.2 % | -8.5 % | -8.4 % | -1.0 % | +6.4 % | +8.4 % |
| 8.5 | 9 | +11.0 % | +14.5 % | +15.5 % | +19.9 % | +31.9 % | +35.0 % |
| 16.5 | 16 | -4.6 % | -5.0 % | -5.1 % | -2.2 % | +0.2 % | +0.9 % |
| 16.5 | 17 | +5.3 % | +6.7 % | +7.2 % | +8.1 % | +12.5 % | +13.8 % |

- The error is that of the grid plus that of a wall that is too thin or too thick.
- **Just beside a whole number is worst.** In one place of ten a wall of 4.1 voxels gets 5 layers and is 22 % too
  thick, and one of 3.9 voxels gets 3 layers and is 23 % too thin.
- All three edges of the cube have the same number of layers here. In a casting they can differ.

## Voxel size: h, h/2, h/4 and h/8

Observed order p: the error falls by `2**p` when the voxel is halved. It is taken from three grids in a row.

### Plate of 20 mm, independent reference

| Voxels per wall | h = 300 | order | h = 3000 | order | perfect | order |
|---:|---:|---:|---:|---:|---:|---:|
| 4 | +4.56 % | | +10.03 % | | +11.46 % | |
| 8 | +1.22 % | | +2.88 % | | +3.40 % | |
| 16 | +0.31 % | 1.87 | +0.79 % | 1.77 | +0.97 % | 1.73 |
| 32 | +0.08 % | 1.94 | +0.20 % | 1.84 | +0.27 % | 1.78 |
| extrapolated, s | 250.32 | | 157.06 | | 145.41 | |
| **reference, s** | **250.33** | | **157.10** | | **145.45** | |

The other plates, at more voxel numbers (5, 7, 9, 10, 14 and 24 are in the raw output):

| Wall | h | Reference | 2 voxels | 3 | 4 | 6 | 8 | 12 | 16 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 8 mm | 400 | 52.9 s | +10.8 % | +6.0 % | +2.8 % | +1.3 % | +0.8 % | +0.3 % | +0.2 % |
| 8 mm | 2000 | 30.0 s | +26.9 % | +14.5 % | +7.4 % | +3.5 % | +2.1 % | +0.9 % | +0.5 % |
| 20 mm | 400 | 225.9 s | +20.1 % | +10.9 % | +5.4 % | +2.5 % | +1.5 % | +0.7 % | +0.4 % |
| 20 mm | 2000 | 162.8 s | +33.4 % | +18.0 % | +9.4 % | +4.6 % | +2.7 % | +1.3 % | +0.7 % |
| 20 mm | perfect | 145.4 s | +39.6 % | +21.3 % | +11.5 % | +5.7 % | +3.4 % | +1.6 % | +1.0 % |
| 60 mm | 400 | 1564.8 s | +30.2 % | +16.3 % | +8.4 % | +4.0 % | +2.4 % | +1.1 % | +0.6 % |
| 60 mm | 2000 | 1362.0 s | +37.3 % | +20.1 % | +10.7 % | +5.2 % | +3.1 % | +1.5 % | +0.9 % |

The six rows with h = 400 and 2000 are those of issue #2409. All 18 of its errors come out again within 0.11
percentage points.

**The error comes from the sand, not from the metal.** The reference program was run on the plate of 20 mm with shells
as wide as 4 voxels per wall in one of the two materials only:

| h | Both coarse | Only the metal coarse | Only the sand coarse |
|---:|---:|---:|---:|
| 300 | +4.6 % | -0.4 % | +5.1 % |
| 3000 | +10.1 % | -0.6 % | +10.8 % |
| perfect | +11.6 % | -0.6 % | +12.3 % |

So the voxels per wall are only a stand-in for what counts: how well the voxels resolve the hot layer of the sand.
This confirms the cause that a comment in issue #2409 gives, where 12 plates were measured and remedies were tried:
+1.7 to +12.3 % from the sand and -0.5 to 0 % from the metal at 4 voxels. The metal share is slightly larger here,
-0.6 % on two of the three contacts.

### Cube of 40 mm, reference not independent

| Voxels per edge | h = 300 | order | h = 3000 | order | perfect | order |
|---:|---:|---:|---:|---:|---:|---:|
| 4 | +29.1 % | | +58.4 % | | +65.7 % | |
| 8 | +9.5 % | | +19.7 % | | +22.5 % | |
| 16 | +2.8 % | 1.56 | +6.3 % | 1.53 | +7.4 % | 1.52 |
| 32 | +0.8 % | 1.75 | +2.0 % | 1.64 | +2.4 % | 1.60 |
| extrapolated, s | 149.93 | | 95.11 | | 87.92 | |

The reference is the extrapolated value itself, so the last rows cannot test it. Extrapolated from 6, 12 and 24 voxels
it is 149.9, 95.1 and 88.0 s, within 0.1 % of the values here. The other sections use that second reference, so some
errors differ in the last digit: +2.9 % there against +2.8 % here at 16 voxels and h = 300. On the plate, where the
answer is known, the same extrapolation is 0.01 to 0.03 % too short. In the review of this page a solver written
separately for the cube, which is not in the repository, gave +29.1, +58.3 and +65.8 % at 4 voxels.

### Cylinder and sphere of 40 mm, independent reference

| Voxels per diameter | Cylinder, h = 300 | h = 3000 | perfect | Sphere, h = 300 | h = 3000 | perfect |
|---:|---:|---:|---:|---:|---:|---:|
| 4 | +2.5 % | +24.0 % | +29.2 % | -0.4 % | +31.8 % | +40.8 % |
| 8 | -0.4 % | +11.0 % | +13.7 % | -7.5 % | +11.2 % | +16.5 % |
| 16 | -3.7 % | +3.8 % | +5.5 % | -13.0 % | -0.3 % | +3.1 % |
| 32 | -6.7 % | -0.3 % | +1.1 % | -13.6 % | -2.5 % | +0.2 % |
| reference, s | 228.36 | 143.32 | 132.53 | 125.15 | 72.67 | 65.69 |

There is no order to give: the times do not follow a power of the voxel size (three grids in a row gave values between
0.1 and 3.3). With perfect contact the error falls towards zero. With a contact resistance it goes to another value.

### Temperature curves at fixed points

Largest difference from the reference until the metal is solid, in K, over the three contacts. The cube is compared
with its own finest grid. The metal points lie in the middle and halfway to the surface, the sand points 5 and 10 mm
from the surface.

| Solid | Voxels per wall | Middle | Halfway | Sand at 5 mm | Sand at 10 mm |
|---|---:|---:|---:|---:|---:|
| plate 20 mm | 4 | 5 | 7 | 131 | 56 |
| | 8 | 3 | 4 | 57 | 21 |
| | 16 | 1 | 2 | 21 | 7 |
| | 32 | 1 | 1 | 7 | 2 |
| cube 40 mm | 4 | 36 | 90 | 323 | 93 |
| | 8 | 34 | 68 | 116 | 30 |
| | 16 | 22 | 23 | 38 | 8 |
| cylinder 40 mm | 4 | 19 | 38 | 298 | 96 |
| | 8 | 15 | 25 | 100 | 39 |
| | 16 | 9 | 12 | 37 | 36 |
| | 32 | 12 | 17 | 28 | 27 |
| sphere 40 mm | 4 | 22 | 79 | 230 | 97 |
| | 8 | 21 | 51 | 104 | 47 |
| | 16 | 25 | 49 | 47 | 27 |
| | 32 | 22 | 50 | 44 | 22 |

A thermocouple in the sand near the casting is the least reliable output on a coarse grid. The mean differences per
contact are in the raw output. The run warns when a thermocouple is too near to another material to interpolate.

## Time step

Change of the time against a safety factor of 0.05, **at 8 voxels per wall**:

| Solid | h | Factor 0.25 | Factor 0.5 (default) | Factor 0.999 | Half the voxel instead |
|---|---:|---:|---:|---:|---:|
| plate 20 mm | 300 | -0.006 % | -0.013 % | -0.028 % | -0.9 % |
| | 3000 | -0.011 % | -0.025 % | -0.054 % | -2.0 % |
| | perfect | -0.012 % | -0.028 % | -0.059 % | -2.4 % |
| cylinder 40 mm | 300 | -0.009 % | -0.021 % | -0.045 % | -3.3 % |
| | 3000 | -0.018 % | -0.041 % | -0.087 % | -6.4 % |
| | perfect | -0.020 % | -0.045 % | -0.095 % | -7.2 % |
| cube 40 mm | 300 | -0.004 % | -0.009 % | -0.019 % | -6.1 % |
| | 3000 | -0.009 % | -0.021 % | -0.044 % | -11.2 % |
| | perfect | -0.010 % | -0.023 % | -0.049 % | -12.3 % |

The same for coarser grids, over the three contacts. The step limit grows with the square of the voxel size, and
the effect of the step grows at least as fast:

| Solid | Voxels per wall | Factor 0.25 | Factor 0.5 (default) | Factor 0.999 | Half the voxel instead |
|---|---:|---:|---:|---:|---:|
| plate 20 mm | 4 | -0.03 to -0.05 % | -0.06 to -0.11 % | -0.12 to -0.23 % | -3.2 to -7.2 % |
| | 2 | -0.2 to -0.3 % | -0.4 to -0.7 % | -0.9 to -1.4 % | -11 to -20 % |
| cylinder 40 mm | 4 | -0.08 to -0.14 % | -0.19 to -0.32 % | -0.4 to -0.7 % | -2.8 to -12 % |
| | 2 | -1.2 to -1.6 % | -2.8 to -3.9 % | -6.3 to -9.2 % | -39 to -46 % |
| cube 40 mm | 4 | -0.03 to -0.05 % | -0.06 to -0.11 % | -0.13 to -0.24 % | -15 to -26 % |
| | 2 | -1.0 to -1.4 % | -2.3 to -3.4 % | -5.1 to -7.7 % | -14 to -20 % |

- Half the voxel changes the time at least 69 times as much as the default step does at 8 voxels, 14 times at 4 and 6
  times at 2. A smaller factor is not worth its cost: a finer grid is.
- Just below the limit the metal voxel at the contact, the only one checked, never became warmer from one step to the
  next, at 2, 4 and 8 voxels.
- **Issue #2409 gives 0.012 % for a factor of 0.1 against 1** and does not name the case. Its plates gave 0.006 to
  0.018 % here at 8 voxels per wall, but 0.026 to 0.070 % at 4, with the steps of a block of voxels. A single column
  of voxels, as used for the plates on this page, has a step limit three times as long and changes by three times as
  much.

## Oblique and curved walls

The voxel faces of such a wall have more area than the surface, so more heat passes a contact resistance. Issue #2408
measures this in depth, with several ways to correct it. Its numbers were checked with the independent program and
with runs of our own at h = 300. The sand is 30 mm thick, but 60 mm in the cylinder runs with 16 and 24 voxels per
radius; with 4 and 8 both thicknesses give the errors shown:

| Case | Issue #2408 | Here |
|---|---|---|
| cylinder, 4, 8 and 16 voxels per radius | -0.4, -3.7, -6.7 % | -0.4, -3.7, -6.7 % |
| cylinder, 24 voxels per radius | 209.9 s | 209.9 s |
| cylinder, reference for h times 4/pi, where the grid should go | 209.4 s | 209.4 s |
| sphere, 5, 2.5 and 1.67 mm | -7.5, -13.0, -13.6 % | -7.5, -13.0, -13.6 % |
| cube turned by 45 degrees, 5, 2.5 and 1.67 mm | +1.0, -5.1, -5.9 % | +1.0, -5.0, -5.8 % |

The cylinder and the sphere have an independent reference. The turned cube does not, in the issue as here.

At 2.5 mm, with other contacts and with h divided by the area ratio of the voxels:

| Solid | Area ratio | h = 300 | h / ratio | h = 3000 | h / ratio | perfect |
|---|---:|---:|---:|---:|---:|---:|
| cube along the grid | 1.00 | +2.9 % | | +6.3 % | | +7.4 % |
| cube turned by 45 degrees | 1.24 to 1.28 | -5.0 % | +3.1 % | +3.7 % | +5.3 % | +5.9 % |
| cylinder | 1.27 | -3.7 % | +5.0 % | +3.8 % | +5.5 % | +5.5 % |
| sphere | 1.55 | -13.0 % | +2.7 % | -0.3 % | +3.2 % | +3.1 % |

Since version 5 the solver corrects each voxel face by itself ([measured here](contact-area.md)).

The larger area acts through the contact resistance only: it shortens the time much at h = 300, by about 3 % on the
sphere at h = 3000, and not with perfect contact. The corrected errors are about those of the cube along the grid.

**On coarse grids the volume of the voxels adds a third error**; a comment in issue #2409 shows it on thin plates. A
voxel belongs to the metal when its center does, so the volume jumps with the number of voxels:

| Voxels per diameter | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 12 | 14 | 16 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cylinder: volume | -4.5 % | +7.0 % | +13.2 % | -3.9 % | +3.5 % | +8.5 % | +1.9 % | -1.0 % | +1.3 % | +3.5 % |
| time, h = 300 | +2.5 % | +12.0 % | +12.1 % | -5.1 % | -0.4 % | +4.1 % | -4.1 % | -7.2 % | -5.4 % | -3.7 % |
| time, perfect | +29.2 % | +36.9 % | +32.0 % | +10.3 % | +13.7 % | +18.1 % | +6.8 % | +2.6 % | +4.2 % | +5.5 % |
| sphere: volume | -4.5 % | +23.8 % | +20.3 % | -0.3 % | +4.4 % | +1.9 % | +5.4 % | +0.8 % | +2.5 % | +1.5 % |
| time, h = 300 | -0.4 % | +16.9 % | +4.2 % | -5.4 % | -7.5 % | -10.8 % | -8.6 % | -11.4 % | -11.4 % | -13.0 % |
| time, perfect | +40.8 % | +61.3 % | +38.5 % | +21.7 % | +16.5 % | +12.7 % | +11.4 % | +6.1 % | +5.5 % | +3.1 % |

From 6 to 7 voxels the error of the cylinder falls by 17 to 22 percentage points. **The volume explains most of these
jumps.** Against a cylinder or sphere with the volume of the voxels the errors fall almost steadily with the voxel size:

| Voxels per diameter | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 12 | 14 | 16 | 24 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cylinder, h = 300 | +6.3 % | +6.1 % | +1.3 % | -2.1 % | -3.1 % | -2.6 % | -5.5 % | -6.5 % | -6.4 % | -6.3 % | -7.7 % |
| cylinder, perfect | +35.2 % | +28.0 % | +16.6 % | +14.7 % | +9.9 % | +8.8 % | +4.8 % | +3.5 % | +2.7 % | +2.0 % | +0.3 % |
| sphere, h = 300 | +2.0 % | +4.4 % | -5.5 % | -5.3 % | -9.6 % | -11.7 % | -11.2 % | -11.8 % | -12.6 % | -13.7 % | -13.4 % |
| sphere, perfect | +45.0 % | +39.7 % | +22.3 % | +21.8 % | +13.0 % | +11.1 % | +7.4 % | +5.4 % | +3.7 % | +2.0 % | +0.4 % |

With perfect contact they go towards zero. At h = 300 they go to the error of the larger area.

## Sand box

Whole domains with 5 mm voxels, so with the real warning of the solver. The change is against 70 mm of sand:

| Solid | h | 10 mm of sand | 15 mm | 20 mm | 25 mm | 30 mm | First box without the warning |
|---|---:|---:|---:|---:|---:|---:|---:|
| cube 40 mm | 300 | +3.42 % | +0.38 % | +0.04 % | +0.003 % | 0.000 % | 40 mm |
| | perfect | +2.08 % | +0.14 % | +0.01 % | 0.000 % | 0.000 % | 40 mm |
| plate 20 x 100 x 100 mm | 300 | +10.51 % | +1.34 % | +0.19 % | +0.02 % | +0.002 % | 50 mm |
| | perfect | +9.95 % | +0.80 % | +0.07 % | +0.005 % | 0.000 % | 40 mm |

The same against the warming of the outer sand, with the one-dimensional program on an endless plate and cylinder
included:

| Warming of the outer sand | Share of pouring minus mold temperature | Change of the last solidification time |
|---:|---:|---:|
| up to 15 K, no warning | up to 1 % | below 0.0001 % |
| 22 to 63 K | 1.5 to 4 % | below 0.001 % |
| 102 to 130 K | 7 to 9 % | 0.002 to 0.005 % |
| 164 to 290 K | 11 to 19 % | 0.007 to 0.10 % |
| 360 to 439 K | 24 to 29 % | 0.14 to 0.38 % |
| 604 to 661 K | 40 to 44 % | 0.8 to 1.4 % |
| 868 K and more | 58 % and more | 2 to 10.5 % |

- **No box with a real error went without a warning.** The warning is on the safe side by a factor of about 20 in the
  warming, for the last solidification time.
- Its text says that the outer sides "change the result". Between 15 and about 300 K they changed this time by 0.1 %
  or less. The temperature of the outer sand itself does change; that was not measured.
- Every box was at least as thick as half the plate or a quarter of the cube. With less sand the metal may never
  freeze, because no heat leaves the box.
- A box that ends at a plane of symmetry gives a false warning unless that side is given as a `SymmetryPlane` (issue
  #2410). The runs on this page leave the cuts of a part adiabatic, which gives the same temperatures, and take the
  warming at the real outer sides only.

## Other materials

Plate of 20 mm, independent reference. One property at a time is changed by a round factor. **These values are
fictitious as well**:

| Change | h = 300: 4 voxels | 8 voxels | h = 3000: 4 voxels | 8 voxels |
|---|---:|---:|---:|---:|
| none | +4.6 % | +1.2 % | +10.0 % | +2.9 % |
| latent heat x 0.5 | +7.8 % | +2.1 % | +20.3 % | +5.9 % |
| latent heat x 2 | +2.2 % | +0.6 % | +4.0 % | +1.2 % |
| solidus at 1500 K instead of 1700 K | +2.1 % | +0.5 % | +3.7 % | +1.0 % |
| metal conductivity x 0.5 | +3.9 % | +1.1 % | +8.5 % | +2.5 % |
| metal conductivity x 4 | +5.1 % | +1.3 % | +11.3 % | +3.2 % |
| sand conductivity x 0.5 | +7.2 % | +1.9 % | +11.6 % | +3.3 % |
| sand conductivity x 2 | +2.2 % | +0.6 % | +7.5 % | +2.2 % |
| sand conductivity 1 W/(m K) at every temperature | +1.7 % | +0.5 % | +2.8 % | +0.7 % |
| peak of the specific heat of the sand at 380 K | +5.0 % | +1.4 % | +11.7 % | +3.4 % |

The two changes that raise the error of the plate most, on the cube of 40 mm with perfect contact (reference not
independent):

| Change | 4 voxels | 8 voxels |
|---|---:|---:|
| none | +65.6 % | +22.4 % |
| latent heat x 0.5 | +75.7 % | +31.6 % |
| sand conductivity x 0.5 | +91.6 % | +31.0 % |

A sand conductivity that does not depend on the temperature gives the smallest error, so much of the error comes from
its rise towards the hot side.

## Thickness of the heated layer in voxels

After a run the solver works out how many voxels thick the heated layer of the sand was when the last metal became
solid, `sqrt(a * t) / voxel size`, and warns below 4 (`mrfoundry.solid.grid_check`). `a` is the thermal diffusivity of
the sand at the pouring temperature, but at most 1.5 times the least conductivity over the mean heat capacity between
the lowest temperature of the run and the pouring temperature. Without that limit a sand that conducts much better when
hot gets a layer that is too thick, and the warning is missing (issue #2492).

**Largest error per layer**, for all 616 cases with a wall of a whole number of voxels: plates, square bars, cubes,
cylinders and spheres in sand. They are the 251 of the tables above and 365 others, most with random fictitious
materials ([list](data/solid-heated-layer-2026-12-24/cases.csv)):

| Layer in voxels | Cases | Last solidification time up to |
|---|---:|---:|
| 4 and more, no warning | 203 | 8.7 % too long |
| 3 to 4 | 85 | 26.6 % too long |
| 2 to 3 | 112 | 30.2 % too long |
| 1 to 2 | 151 | 100.9 % too long |
| below 1 | 65 | 385 % too long |

- **These numbers are no bounds.** They grow with the number of cases, and other materials can give more.
- The time can also be too short: up to 24.1 % in these cases, and 13.6 % without a warning. All large values come from
  cylinders and spheres (issue #2408).
- Without the limit of 1.5 the largest error without a warning was 34.4 %, in 274 cases.
- **Many warnings are needless.** Of the 413 warnings 138 were on cases that were right within 5 %, and 86 within 3 %.
  Without the limit of 1.5 it was 96 and 62 of 342.
- A wall between two voxel numbers is not in the table, and the check does not see it: a plate of 8.5 voxels that got 9
  had a layer of 4.1 voxels, no warning, and a time 14.5 % too long.

**Test with new cases, and a claim that failed.** The factor 1.5 was chosen on older cases. These claims were then
written into issue #2492, before 60 new cases with random materials were looked at (40 plates and 20 square bars):

| Layer in voxels | New cases | Error | Claim | |
|---|---:|---:|---|---|
| 4 and more, no warning | 22 | -0.1 to +6.6 % | at most 8.7 % | held |
| 3 to 4 | 8 | -0.5 to +15.3 % | at most 30 % | held |
| 2 to 3 | 9 | +0.8 to +13.3 % | at most 40 % | held |
| 1 to 2 | 17 | -0.8 to +100.9 % | at most 100 % | **failed** |
| below 1 | 4 | +3.2 to +82.1 % | at most 400 % | held |

- **What failed is the size of the error, not the decision to warn.** The case is a square bar of 2 voxels with a layer
  of 1.10 voxels. So the warning now says how many cases were measured and what they gave, and claims no largest error.
- **Needless warnings:** 8 of the 38 warnings were on cases that were right within 3 %, and 13 within 5 %. Without the
  limit of 1.5 there were 33 warnings, 6 and 10 of them needless in the same sense, and one case without a warning was
  15.3 % too long.
- **Cases by another agent** that tried to break the check: the worst without a warning is a cube of 4 voxels in a sand
  that conducts 10 times better when hot, 8.7 % too long. A cube of 2 voxels, 26.6 % too long, has a warning now.

The inputs of the random cases and the small cubes are in
[`random_cases.json`](data/solid-heated-layer-2026-12-24/random_cases.json) (SI units), those of six of the eight cases
by the other agent (`review` in the list) in issue #2492. The two cubes with a layer of 3.05 and 5.89 voxels have no
stored inputs. The reference of the first 61 random cases is the one-dimensional solution; the time of the solver was
not stored, but follows from reference and error. That of the others is the solver itself on grids that are finer by
`fine_factor` and twice that, extrapolated, so it is not independent. One of the 270 random plates and bars gave no
result, because the metal did not become solid. The scripts are not in the repository.

## Method

- **Solids:** those of `mrfoundry.geometry.t0`, voxelized with `generate_voxel_grid` (a voxel is metal when its center
  is) and put into sand with `generate_material_domain`. No heat passes the cuts of a part. Tests check that a part of
  the cube, the turned cube and the sphere gives the time of the whole.
- **Metal (fictitious):** 7000 kg/m3; c_p 500, 800, 850, 850 J/(kg K) and k 45, 28, 25, 25 W/(m K) at 300, 1700, 1750,
  1800 K; latent heat 250 kJ/kg, released evenly from 1750 to 1700 K.
- **Sand (fictitious):** 1600 kg/m3; c_p 800, 1100, 1200 J/(kg K) and k 0.8, 0.6, 1.4 W/(m K) at 300, 800, 1800 K.
  Both are the materials of issues #2408 and #2409.
- **Run:** metal poured at 1800 K, mold at 300 K, adiabatic outer sides, default safety factor of 0.5. Perfect contact
  is h = 1e12 W/(m2 K). Sand: 100 mm around the plate of 20 mm, 60 mm around the cylinder, 30 mm around cube and
  sphere, and five walls for the plates of the voxel table. The table with h divided by the area ratio has 30 mm for the
  cylinder as well.
- **Last solidification time:** the largest value of `solidification_time_s`, when the last voxel is fully solid.

## Repeat

```
uv run python tools/solid_convergence_study.py PART [--contacts 300 3000 perfect] [--voxels 4 8 16 32] [--out FILE]
```

The 32 commands with their full output are in [`output.txt`](data/solid-convergence-2026-12-24/output.txt), all
numbers in SI units in [`results.json`](data/solid-convergence-2026-12-24/results.json). Each command took 11 to 116 s
with three at the same time, and at most 469 MiB of memory.

Machine ([`machine.txt`](data/solid-convergence-2026-12-24/machine.txt)): one Linux container with 4 virtual cores,
one thread per process. Measured on 2026-12-24 at commit 1a6bf5c. After later changes of the solver were merged,
`grid-plate`, `voxels-cube` at h = 300 and `sand-box` gave the same numbers again to the last digit.

## Not measured

- Real materials, and any comparison with a measured casting.
- Walls thinner than their neighbors, joints and whole castings. All solids here are single bodies.
- Temperature gradients, which feeding criteria need. Local solidification times have
  [a page of their own](local-solidification-time.md). For a flat front the local times and the Niyama value are on
  [another page](freezing-reference.md).
- Open metal surfaces, chills, sleeves and more than one sand.
- A heat transfer coefficient that depends on the temperature: the solver refuses it.
