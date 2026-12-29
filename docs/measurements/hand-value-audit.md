# The numbers of the program against values calculated by hand

A repeat of the audit in issue #2540 after many changes of the calculation methods. 39 invented castings, 43 models with
their damaged variants, went through the command line as an engineer would use it: import, `mrf analyze`,
`mrf hot-spots`, `mrf gating` and `mrf size-riser`, as STL and 31 of them also as STEP. Every volume, cooling area and
modulus was calculated from closed formulas without the program. The effective head and the choke need the metal area at
each height; it comes from cuts through the triangles, also without the program.

Measured on 2026-12-29 on `main` 320743d2: voxel grid 22, modulus method 14, distance analysis 6, hot spots 5,
feeding 4. All castings, densities and process values are invented. No measured casting is involved.

## Answer

- **No new fault was found.**
- **STL, no warning:** the modulus is at most 0.06 % from the hand value.
- **STEP, no warning:** at most 0.30 % for all but the torus, which is 0.80 % too low. The triangles made from curved faces
  lie inside the solid, so its volume is too small (1.17 % for the torus). This is known (issue #2215).
- **Bodies that run through each other come with a warning** that the modulus can be several percent off. For a riser drawn as
  a second body sunk into the casting it was 6.4 % too low to 6.5 % too high (see below).
- **A void whose normals point the wrong way** is filled with metal, also with a warning. The modulus is then up to 43 % too
  high.
- **No warning for half a casting:** its cut face counts as cooling surface, so the modulus is 18 % below that of the whole.
  The user guide says so.
- **Masses, yield, pour time, effective head and choke** (33 models): at most 0.05 %.
- **Riser diameter, height, volume and feed volume check** (43 sizes): no difference beyond the printed digits.
- **Hot spots and necks** agree with the values by hand within the ranges that the program or the user guide gives. On the
  automatic grid these ranges are wide (see below).
- **Thinnest wall:** right within its uncertainty in 68 of 69 runs on the automatic grid. A short thin section next to a
  thick one can be missed, more easily on a finer grid. Where the result was outside its uncertainty, a warning named the
  thin section. This is known (issue #1060).
- **The HTML report** shows the same analysis numbers as `mrf analyze`.
- **One half casting** cut at its plane of symmetry freezes in `mrf solidify` in the same time as the whole one.

## Modulus where the difference is above 0.1 %

| Casting | File | Volume | Cooling area | Modulus | Warning |
|---|---|---:|---:|---:|---|
| Boss on a plate, 3 of 4 sizes, one also in inches | STEP | -0.17 % to -0.11 % | up to -0.02 % | -0.18 % to -0.10 % | none |
| Crankshaft-like part | STEP | -0.33 % | -0.04 % | -0.30 % | none |
| Tilted cylinder | STEP | -0.28 % | -0.10 % | -0.12 % | none |
| Sphere R50 | STEP | -0.50 % | -0.27 % | -0.22 % | none |
| Torus R100/20 | STEP | -1.17 % | -0.36 % | -0.80 % | none |
| Truncated cone | STEP | -0.39 % | -0.16 % | -0.22 % | none |
| Two voids, apart or overlapping | STEP | +0.07 %, +0.15 % | -0.08 % | +0.16 %, +0.20 % | none |
| Two overlapping blocks | both | +0.74 % | 0.00 % | +0.79 % | bodies overlap, volume in whole voxels |
| Bar that runs through itself | STL | -1.13 % | 0.00 % | -1.12 % | the same for one body |
| Ring whose ends overlap | STL | -3.44 % | +0.06 % | -3.47 % | the same for one body |
| Void with wrong normals, 2 sizes | STL | +14.3 %, +4.7 % | -20.0 %, -11.5 % | +42.9 %, +18.2 % | the void is filled; check its normals |

The errors of the overlapping models depend on the grid: the ring has 14.98 mm (-0.1 %) with 3 mm voxels. `mrf gating`
refuses those models. The volume alone is also more than 0.1 % too small for the boss (0.20 %), the elbow (0.27 %) and the
plain ring (0.12 %) as STEP.

## A riser sunk into the casting as a second body

The castings contain this case twice (O13, O14), both without any error in the volume. **That is luck of their sizes.** When
the grid cannot tell how much metal some voxels hold, the program counts whole voxels for the entire casting.

So 60 more plates with a box riser were run, with random sizes and depths (`sunk_risers.py`, STL, automatic grid). All 60 got
the warning about counted voxels. The volume and the modulus were 6.4 % too low to 6.5 % too high; the cooling area was right
within 0.03 %. Issue #1070 has a similar measurement and the open decision about a better volume.

## Compared with the audit of 2026-12-24

The castings of that audit were not kept. Those with sizes in its issues were built again; the other shapes are of the
same kind. Moduli in mm:

| Casting | Program then | Program now | By hand |
|---|---:|---:|---:|
| Boss D50 x 40 alone (#2527) | 7.67 | 7.692 | 7.692 |
| Boss on a plate of 100 x 100, 200 x 200, 300 x 300 mm | 5.03, 4.18, 4.02 | 5.060, 4.187, 4.022 | 5.060, 4.187, 4.022 |
| Block with a sunk riser, one flipped triangle, 2 sizes (#2520) | 8.0, 6.6 | 12.35, 8.125 | 12.35, 8.125 |
| Ring whose ends overlap (#2519), 3 mm voxels | 13.7 | 14.98 | 15.0 |
| Void with wrong normals, 2 sizes (#2522) | 10.91, 8.33 | 10.91, 8.333 | 7.64, 7.05 |

- **Boss on a plate:** these are V/A of the whole casting. Issue #2527, still open, is about something else: this value is far
  too low for sizing the riser of the boss. The program now also prints the modulus of the thick part, see below. The
  150 x 100 mm plate of that issue is left out here, because the height of its boss is not known.
- **Ring:** the only warning then was about narrow gaps. Now the program says that the body runs through itself.
- **Void:** it is still filled, but the warning now names the normals. Merging the bodies, as the old one advised, would have
  deleted the void.

The same castings were also run on an older state: commit 06531399 of a branch, based on `main` 60f0262b (grid 19, modulus
12), before #2978, #2967 and #2997. One casting changed: a cube with two overlapping voids as STL. Its cooling area went from
+0.24 % to 0.00 %, and its automatic voxel edge from 0.22 to 2.1 mm (#2685).

## Zones, necks and thick parts

- **Two cubes with a neck** of 30 x 30 mm: both zones have the modulus by hand, 10.13 mm. The neck radius is 13.5 mm, and
  the true 15 mm lies in the range that the program prints.
- **Two cubes with a gap of 1 mm:** a warning about the gap, and the second cube is reported as unfed.
- **Thick part of a boss or cube on a plate:** 7.6 to 7.7 mm against 7.69 mm for the cube, 8.8 to 8.9 mm against 8.77 mm
  for the boss. By hand this is the volume of the boss or cube down through the plate, over its free surface. Issue #2527
  uses another value for the boss, 7.69 mm: that of the boss alone, cooled on both ends.
- **Equal parts can still get unequal zones:** the two flanges of an elbow get 773 and 546 cm³, one of four equal bosses
  in a tray 406 cm³ and the others 45 cm³. Each of these runs warns that the grid cannot decide where the metal belongs,
  and the moduli of the thick parts agree within 1.3 %. This is known (#2518, #2209).

## Thinnest wall, hot spots, finer grid and report

72 of the 74 runs of the first part were repeated with `mrf hot-spots --convergence` and `mrf report`. The two others would
need more cells at half the voxel edge than the limit allows.

| What | Compared | Result |
|---|---:|---|
| Thinnest wall, automatic grid | 68 | all within the printed uncertainty |
| Thinnest wall, half the voxel edge | 68 | 65 within the printed uncertainty, 3 too large, with a warning |
| Radius of a neck, at h and at h/2 | 48 | all within the printed range, on both grids |
| Radius of a hot spot against the largest sphere that fits there | 81 | 0 to 0.34 voxel diagonals too small |
| Numbers in the HTML report against `mrf analyze` | 432 | all the same |

- **Thinnest wall:** the uncertainty is often a third of the value, for example 40 ± 13 mm for a block of 40 mm. The
  estimate itself is at most 12.5 % off in the 68 runs on the automatic grid, except for the 40 mm block with a sunk riser
  (56 ± 16 mm).
- **Where the thinnest wall is wrong:** a short thin section next to a thick one is not counted as a wall.

  | Casting | By hand | Automatic grid | Half the voxel edge |
  |---|---:|---:|---:|
  | Cube with two separate voids, STEP | 9 mm | 10.0 ± 2.2 mm | **48.3 ± 1.1 mm** |
  | The same, STL (not among the 68) | 9 mm | **48.3 ± 0.5 mm** | not run |
  | Block with a sunk riser, triangles right or flipped | 40 mm | 56 ± 16 mm | **60 ± 8 mm** |

  With each of the bold values comes a warning that a section of about 9 to 10 mm or of 40 mm is not counted, so that the estimate
  may be too large. The two runs of the block on the automatic grid do not have that warning.
- **Radius of a hot spot:** it is measured at a voxel center, so it is never above the largest sphere and at most half a
  voxel diagonal below it. The user guide says so, but `mrf hot-spots` does not print it. **On the coarse automatic grid
  that is a lot:** 16.7 mm instead of 20 mm for a block of 120 x 80 x 40 mm, and 29.3 mm instead of 36.8 mm for a
  truncated cone.
- **Next to the gap of 1 mm** the printed radius is 29.5 mm, but the distance at that point is 28.0 mm. The grid keeps the
  two bodies apart, but distances next to such a narrow gap can be too large. The program warns about it.
- **Finer grid:** 67 of 72 runs converged. The other five are right to say that they did not. Two are the gap of 1 mm. Two
  are the bar with a slight swelling, which only the finer grid lists as a hot spot of its own. The last is the cube with
  overlapping voids as STL, where 4 hot spots become 8. Its STEP file stays at 4 and "converged": its hot spots stand out
  by almost exactly the threshold at h/2, and a warning says that there may be more of them.
- **Not compared:** hot spots of models whose bodies touch, overlap or are damaged; hot spot radii at h/2; necks across the
  middle of the cubes with voids, where four zones meet in one point; the wall of the truncated cone and of the two blocks
  whose void is filled with metal; hot spots, necks and routes in the report.

## Known limits that showed up

- **The automatic grid can be far too fine.** A cube with two separate spherical voids got 0.26 mm voxels as STL and 1.1 mm as
  STEP, and the analysis took about 100 s instead of 3 s. The modulus is right, but the thinnest wall is given as 48.3 mm
  instead of the 9 mm between the voids. A warning names the 9 mm section. The cause is #2702: some orders of the same triangles give this grid for
  the STEP file too.
- **At the cell limit,** two warnings about the estimated wall still tell the user to give the voxel spacing, although a
  finer one is not possible (#2681, in a comment).

## Not covered

The desktop app, the PDF report, Windows, and STEP models far from the origin or with a finer
mesh, except for one casting 6 m away. Solidification times were not compared with hand values: both runs warn that 5 mm
voxels are far too coarse for the sand, so only the equality of half and whole counts.

## How to repeat it

The scripts and results are in [`data/hand-value-audit-2026-12-29`](data/hand-value-audit-2026-12-29). Copy the
`.py.txt` files to a folder as `.py`, then, with the Python and the `mrf` of the workspace:

```
mkdir cad
python castings.py cad                    # models and hand values
python run_mrf.py PATH_TO_MRF cad out 3   # about 10 minutes
python run_mrf.py PATH_TO_MRF cad out 1 N09_cell_limit   # several minutes and GB
python check.py cad out results.csv
python check_riser.py PATH_TO_MRF cad
python sunk_risers.py PATH_TO_MRF 60      # writes sunk_risers.csv
python run_more.py PATH_TO_MRF cad more 3 # finer grid and report, about 4 minutes
python run_walls.py PATH_TO_MRF cad more half 3
python check_more.py cad more half hot_spots.csv   # writes hot_spots.csv
python check_report.py more
```

The last two scripts stop with an error when a run is missing. Compare the new `results.csv` and `hot_spots.csv` with
`results_320743d2.csv` and the `hot_spots.csv` in the folder. The formulas were checked with the exact solids of the CAD kernel and
with the triangles; both agree within 0.05 %, except where bodies touch or overlap and in the models that are damaged on
purpose.

The half casting is `O24_plate_block` cut at `y = 0`. The alloy and the sand are the invented ones of
`packages/mrf-app/tests/fictitious_solidification.py`; its `write_profile(Path("profile"))` writes them. Then for `half`, and
in the same way for `whole`:

```
python half_and_whole.py
mrf import half.stl --unit mm -o half.mrcast
mrf set-mold half.mrcast --top +z
mrf set-alloy half.mrcast --alloy fictitious_alloy --profile profile
mrf solidify half.mrcast --inputs solidify_half.toml --profile profile --no-file --yes
```

Both were solid after 17.78 s, with the same last place to freeze.
