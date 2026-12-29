# The numbers of the program against values calculated by hand

A repeat of the audit in issue #2540 after many changes of the calculation methods. 39 invented castings, 43 models with
their damaged variants, went through the command line as an engineer would use it: import, `mrf analyze`,
`mrf hot-spots`, `mrf gating` and `mrf size-riser`, as STL and 31 of them also as STEP. Every volume, cooling area and
modulus was calculated from closed formulas without the program.

Measured on 2026-12-29 on `main` 320743d2: voxel grid 22, modulus method 14, distance analysis 6, hot spots 5,
feeding 4. All castings, densities and process values are invented. No measured casting is involved.

## Answer

- **No new fault was found.**
- **STL, no warning:** the modulus is at most 0.06 % from the hand value.
- **STEP, no warning:** at most 0.30 % for all but the torus, which is 0.80 % too low. The triangles made from curved faces
  lie inside the solid, so its volume is too small (1.17 % for the torus). This is known (issue #2215).
- **Larger differences come with a warning** that names the reason. The largest is a void whose normals point the wrong
  way: it is filled with metal, and the modulus is up to 43 % too high.
- **Masses, yield, pour time, effective head and choke** (33 models): at most 0.05 %.
- **Riser diameter, height, volume and feed volume check** (43 sizes): no difference beyond the printed digits.
- **Half a casting** cut at a plane of symmetry freezes in `mrf solidify` in the same time as the whole one.

## Modulus where the difference is above 0.1 %

| Casting | File | Volume | Cooling area | Modulus | Warning |
|---|---|---:|---:|---:|---|
| Boss on a plate, 3 of 4 sizes | STEP | -0.17 % to -0.11 % | up to -0.02 % | -0.18 % to -0.10 % | none |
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

The warnings of the overlapping models say that the modulus can be several percent off. `mrf gating` refuses those models.

## Compared with the audit of 2026-12-24

The castings of that audit were not kept. Those with sizes in its issues were built again; the other shapes are of the
same kind. Moduli in mm:

| Casting | Program then | Program now | By hand |
|---|---:|---:|---:|
| Boss D50 x 40 alone (#2527) | 7.67 | 7.692 | 7.692 |
| on a plate of 100 x 100, 200 x 200, 300 x 300 mm | 5.03, 4.18, 4.02 | 5.060, 4.187, 4.022 | 5.060, 4.187, 4.022 |
| Block with a sunk riser, one flipped triangle, 2 sizes (#2520) | 8.0, 6.6 | 12.35, 8.125 | 12.35, 8.125 |
| Ring whose ends overlap (#2519), no warning then | 13.7 | 14.48 | 15.0 |
| Void with wrong normals, 2 sizes (#2522) | 10.91, 8.33 | 10.91, 8.333 | 7.64, 7.05 |

The void is still filled, but the warning now names the normals. Merging the bodies, as the old one advised, would have
deleted the void.

The same castings were also run on the code before #2967, #2997 and the other changes of that day (06531399: grid 20,
modulus 12). One casting changed: a cube with two overlapping voids as STL. Its cooling area went from +0.24 % to 0.00 %,
and its automatic voxel edge from 0.22 to 2.1 mm (#2685).

## Zones, necks and thick parts

- **Two cubes with a neck** of 30 x 30 mm: both zones have the modulus by hand, 10.13 mm. The neck radius is 13.5 mm, and
  the true 15 mm lies in the range that the program prints.
- **Two cubes with a gap of 1 mm:** a warning about the gap, and the second cube is reported as unfed.
- **Thick part of a boss or cube on a plate:** 7.6 to 7.7 mm against 7.69 mm for the cube, 8.8 to 8.9 mm against 8.77 mm
  for the boss.
- **Equal parts can still get unequal zones:** the two flanges of an elbow get 773 and 546 cm³, one of four equal bosses
  in a tray 406 cm³ and the others 45 cm³. Each of these runs warns that the grid cannot decide where the metal belongs,
  and the moduli of the thick parts agree within 1.3 %. This is known (#2518, #2209).

## Known limits that showed up

- **A cut face counts as cooling surface.** Half of the plate with a block has 9.26 mm instead of 11.36 mm, without a
  warning. The user guide says so.
- **The automatic grid can be far too fine.** A cube with two separate spherical voids got 0.26 mm voxels as STL and 1.1 mm as
  STEP. The result is right, but the analysis took about 100 s instead of 3 s. It looks like #2702.
- **At the cell limit,** two warnings about the estimated wall still tell the user to give the voxel spacing, although a
  finer one is not possible (#2681).

## Not covered

The desktop app, the report, Windows, `--convergence`, and STEP models far from the origin or with a finer mesh, except for one
casting 6 m away. The solidification times were compared with each other only, not with hand values.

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
```

Compare `results.csv` with `results_320743d2.csv`. The formulas were checked with the exact solids of the CAD kernel and
with the triangles, where the bodies do not touch or overlap; both agree within 0.05 %.

The half casting is `O24_plate_block` cut at `y = 0` (`half_and_whole.py`). Both parts ran with `solidify_half.toml` and
`solidify_whole.toml`: 5 mm voxels, 50 mm of sand, and `kind = "symmetry_plane"` on `y_max` for the half. The materials are
the invented ones of `packages/mrf-app/tests/fictitious_solidification.py`, with `+z` as the top. Both were solid after
17.78 s, with the same last place to freeze.
