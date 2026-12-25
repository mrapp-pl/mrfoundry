# Review of (a) by an agent that did not write it

All materials are fictitious. Errors are those of the last solidification time. The review scripts are not in the repository. Numbers here take precedence over those of [a.md](a.md).

## Corrections to a.md

1. **Coarser sand changes more than the bracket showed.** `4,4` reaches +0.86 % and `8,4` +0.40 % (plates of 20 and 60 mm, perfect contact); single cells up to 1.85 %. `12,12` stays within 0.12 %. The +0.21 % and +0.01 % hold for the 2 mm bracket only.
2. **"1/20 of the updates" is not a fair comparison.** A uniform grid of half the voxel could use coarse sand as well. Against that, finer sand (`4,2` at 8 voxels, +2.3 %) saves **6 times** (1.55e6 against 9.6e6 updates at +2.9 %).
3. **`4,2` is not enough on plates:** at 16 voxels it is worse than the uniform grid (+0.6 to +1.6 % against +0.3 to +1.0 %). Use 8 or more layers of the finest sand.
4. **"Always longer, never shorter" is false:** hot sand cooled from outside gave -0.03 %.
5. The bits of `NativeUpdateStep` hold for cubic voxels only. A box of 33 cells breaks the mirror symmetry by 5e-5 (`4,4`). Finer sand beside cells outside the domain is refused.

The scheme itself held: 617 random problems with rates rebuilt from scratch agree to 4e-13, step limits to 6e-16, balance within 2e-14, no temperature out of range, the same bits on 1 and 3 threads.

## Finer sand at the contact, error in %, h = 300 / 3000 / perfect

"1/2" is `1:8,4`. "Corrected" applies the local area factor of `f3e3defa` to the contact resistance only.

| Body, voxels across | Uniform | 1/2 | Uniform, corrected | 1/2, corrected |
|---|---|---|---|---|
| plate, 4 | 4.6 / 10.1 / 11.5 | 0.9 / 2.3 / 2.8 | | |
| plate, 8 | 1.2 / 2.9 / 3.4 | 0.4 / 0.9 / 1.1 | | |
| plate, 16 | 0.3 / 0.8 / 1.0 | 0.3 / 0.6 / 0.7 | | |
| square bar, 8 | 6.3 / 12.7 / 14.4 | 1.5 / 3.4 / 4.1 | | |
| cube, 4 | 29 / 58 / 66 | 6.2 / 14.2 / 16.4 | the same within 0.1 | the same within 0.1 |
| cube, 8 | 9.5 / 19.7 / 22.4 | 2.2 / 5.2 / 6.2 | the same within 0.1 | the same within 0.1 |
| cylinder, 8 | -0.3 / 11.0 / 13.7 | **-5.6** / 0.1 / 1.3 | 7.7 / 12.5 / 13.7 | 2.7 / 1.7 / 1.3 |
| cylinder, 16 | -3.7 / 3.8 / 5.6 | **-5.2** / 0.1 / 1.0 | 4.6 / 5.4 / 5.6 | 3.2 / 1.9 / 1.0 |
| sphere, 8 | -7.5 / 11.3 / 16.6 | **-15.2** / -6.1 / -3.7 | 6.8 / 14.2 / 16.6 | -0.2 / -2.7 / -3.7 |
| sphere, 16 | -13.0 / -0.2 / 3.1 | **-15.5 / -6.7 / -5.0** | 1.6 / 2.9 / 3.1 | -0.7 / -3.2 / **-5.0** |

- **Bold: worse than today.** Also cylinder and sphere of 4 voxels at h = 300 (+2.6 to -13.7 %, -0.4 to -20.4 %). The reason is the one feared: the sand error hid the staircase area (#2408).
- The area correction repairs h = 300 from 8 voxels on. It cannot repair the sphere at large h: there the *sand* sees the stairs, which a factor on the contact resistance does not reach. At perfect contact the sphere of 8 voxels gives +16.6, -3.7, -11.7, -14.7 % for sand of 1/1, 1/2, 1/4, 1/8, so finer than 1/2 is harmful on curved walls.
- **A real gain, mostly.** The metal has an error of its own of about -1 % at 8 voxels (estimate) and -3 to -5 % at 4, which hides a part of the rest. The error near zero of the cube of 4 voxels with 1/4 is luck.
- Other sand, cube of 8: conductivity halved 16 / 28 / 30 becomes 4 / 8 / 9; doubled 4 / 11 / 14 becomes 0.2 / 1.5 / 2.2 (references good to 0.5 to 1 %). Plate between iron chills: 1.0 / 2.3 / 3.7 becomes 0.4 / 0.9 / 1.6.

**Step limit against the uniform grid:** 1/2: 0.95 to 1.00, also beside chill and sleeve. 1/4: 0.29 to 0.74, beside a chill 0.70, a sleeve 0.74.

**References.** Plate, cylinder, sphere: one-dimensional, 200 against 400 shells differ by at most 0.04 %. Richardson from uniform grids of 4, 8, 16 voxels agrees with it within 0.08 % on the plate and is useless on cylinder and sphere (-3.5 to -33 %, or no order). Bar: a graded run and Richardson agree within 0.2 %. Cube: the values of `solid-convergence.md`, not independent.

## One casting, all grids

| | | Uniform | Coarser `4,4` | Finer everywhere | Finer at the contact, coarser far away `1:4,4` |
|---|---|---:|---:|---:|---:|
| half bracket, 4 mm | cells | 52 000 | 18 022 | 394 328 | 53 617 |
| | updates | 1.1e8 | 3.9e7 | 8.3e8 | 1.1e8 |
| | error | +5.7 % | +5.7 % | +1.5 % | +1.8 % |
| cube, 8 voxels, h = 300 | cells | 1 000 | 573 | 7 552 | 2 064 |
| | updates | 1.0e6 | 5.8e5 | 7.1e6 | 2.0e6 |
| | error | +9.5 % | +9.5 % | +2.2 % | +2.3 % |

The bracket is compared with the finest graded run (2 mm metal, 1 mm sand, the same stairs), which is not independent.

**Not tested:** real materials, oblique walls, walls off the grid, the correction on the bracket or beside chills, gradients and Niyama with finer sand, speed at full size.

# Second round: oblique walls, walls off the grid, the area factor

Everything below was tested after the first round, with cases and limits written down before the
first run. U is the uniform grid, F the grid `1:8,4` (8 layers of half voxels, then 4 of whole ones),
"+f" the local area factor of f3e3defa on the contact resistance only. Numbers are errors of the last
solidification time in %, + is too long. The cases are in [plate_cases.md](plate_cases.md).

**Oblique plate of 20 mm**, 10, 30 and 45 degrees, mean absolute error against the 1D solution:

| Voxels per wall | h = 300: U / F / U+f / F+f | h = 3000: U / F / U+f / F+f | Perfect: U / F | F+f worse than U+f by more than 0.3 points, at 300 / 3000 / perfect |
|---:|---|---|---|---|
| 4 | 5.1 / 9.1 / 6.2 / 4.5 | 8.7 / 6.2 / 10.0 / 5.6 | 10.9 / 6.0 | 3 / 3 / 3 of 12 |
| 8 | 8.4 / 9.7 / 2.2 / 2.6 | 2.9 / 5.4 / 2.7 / 4.0 | 2.7 / 4.9 | 7 / **10** / **10** of 12 |
| 16 | 7.9 / 8.3 / 1.3 / 1.3 | 1.4 / 1.8 / 1.4 / 1.5 | 1.6 / 1.8 | 3 / 3 / 4 of 6 |

- Without the factor the times at h = 300 are 8 to 10 % too short. In perfect contact it does nothing.
- The errors of U cancel in part. After a correction for the volume of the voxels (added after the
  results were seen), 8 voxels at h = 3000 give U+f +0.6 / +0.6 / -1.6 and F+f -2.1 / -2.9 / -5.1 for
  10 / 30 / 45 degrees. So F really is too short. Our reading: the fine sand sees the stairs, which a
  factor on the contact resistance does not reach.

**Plates that do not fit** (4.5 to 8.5 voxels, 10 places each): F removes the mean error and leaves
the spread. In perfect contact 4.5 voxels give +11.2 ± 23.0, then +4.1 ± 22.9; 8.5 voxels +3.6 ± 12.0,
then +1.5 ± 12.0. A wall with one layer too few gets worse (-11.9, then -18.8), one with a layer too
many better (+34.2, then +27.0).

**Half bracket, 4 mm, h = 800**, against voxels of 4/3 mm of the same code and factor:

| | U | F | U+f | F+f |
|---|---:|---:|---:|---:|
| last time | +1.7 | -2.2 | +2.6 | **-1.2** |
| mean time | +6.8 | -2.0 | +9.0 | **+0.4** |
| riser, mean | 0.0 | -9.6 | +5.7 | -3.5 |
| boss, mean | -2.2 | -8.6 | +1.8 | -4.3 |

**Other alloys and sands** (fictitious: aluminium-like, plateau, nearly pure steel-like; a sand of
about three times the diffusivity), 8 voxels: the cube in the first sand and perfect contact goes from
15.3 to 3.9 and from 8.8 to 3.8; cylinders gain with the factor in nearly all pairs. Aluminium-like
plates gain nothing. With 4 voxels and the well conducting sand F is worse (cube at h = 300 from 0.0
to -4.7, cylinder in perfect contact down to -17).

**Step limit, corrects the first round:** with the well conducting sand and the steel-like alloys F
shortens the step to 0.52 to 0.74 at 4 voxels. At 8 and 16: plates 0.76 to 0.93, cylinders 0.87 to
1.00, cubes 1.00.

**Exact half space** (constant properties, x/h >= 5): F does not help, 0.0 to 0.5 points worse than
U. There the grid of the metal sets the error.

Missing: two of four places at 16 voxels, h = 3000 for the cubes of the new materials, their cubes of
16 voxels in part. Not tested: real materials, a factor on the whole face conductance, oblique plates
and spheres with other alloys, walls turned about two axes, the factor beside chills, gradients and
Niyama, an independent reference for the bracket.
