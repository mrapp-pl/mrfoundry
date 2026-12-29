# Audit of the solidification run

A check of `mrf solidify` on invented castings, the way a user runs it: model files, a foundry profile and an input
file, one command, then the printed lines and the results file. It takes up what the first audit (issue #2559) did not
cover and what is new since then. Date: 2026-12-29, main at 4e3493ad.

> **All castings and materials here are made up.** The audit says whether the program solves its equations correctly. It
> does not say how well they describe a real casting. No measured casting was involved.

**In short:** no wrong number was found. One warning is missing (issue #3007).

## Against independent calculations

| What | Compared with | Difference of the solidification time |
|---|---|---:|
| Endless plate, 20 mm, in sand | one-dimensional program | +7.5 % at 5 mm voxels, +2.1 % at 2.5 mm, +0.6 % at 1.25 mm |
| The same, sand whose conductivity rises to 3 and 4 W/(m K) at 1800 K | one-dimensional program | +14 and +17 % at 4 voxels per wall, +4 and +5 % at 8, +1.1 and +1.4 % at 16 |
| Plate that loses heat only through its open top | closed formula for a body of one temperature | +0.03 % |
| Plate with two closed risers and three chills | separate 3D program, same grid | at most 0.02 % |
| The same plate, one riser open and one closed below the top | separate 3D program, same grid | at most 0.02 % |
| Casting file with two solids | separate 3D program, same grid | none in the printed digits |
| Two blocks with a thin link and one riser | separate 3D program, same grid | 0.01 % |

- **Materials on the grid:** for the two plates with chills, every cell has the same material in both programs.
- **Heat:** calculated again from the stored temperatures, the heat that the metal lost equals the heat that the mold
  took plus the heat that left through the open sides (3387.42 = 3291.73 + 95.69 kJ for the plate with the open
  riser).
- **The warning about a coarse grid** came in every plate run with an error of 2 % or more, and not at 1.1 to 1.4 %
  and 0.6 %. With the steep conductivity it names a possible error that is larger than the real one. In issue #2492 it
  had stayed silent.

The separate 3D program is part of the script and shares no code with mrFOUNDRY. It uses the same physical model and
the same formula for the heat between two cells, so it cannot show an error in those. The one-dimensional program is
described in [Accuracy of the solidification solver](solid-convergence.md).

## Smaller voxels

The plate with two closed risers and three chills, a quarter of it:

| Voxel | Casting | Riser | Grid warning |
|---:|---:|---:|---|
| 5 mm | 336.6 s | 324.6 s | yes |
| 2.5 mm | 324.5 s | 313.7 s | no |
| 1.25 mm | 320.8 s | 311.0 s | no |

Each halving changes the time by about a third of the step before. 1.25 mm is the finest grid that was run, so the
error at 2.5 mm is somewhat more than the 1.2 % between the last two rows.

## The same casting in another form

| Compared with the first run | Largest difference of the printed times |
|---|---:|
| Half and quarter model with planes of symmetry, same voxel size | none |
| STEP files instead of STL | none |
| Bodies in the opposite order in the input file | none |
| Three threads instead of one, and the same command again | none |
| With `--pockets` | none |
| Two risers in one file | none, one common time and a warning |

## Pockets, stopping, the results file

- **`--pockets`** found the block behind the thin link that no riser reaches, at both voxel sizes. When it was cut off
  depends on the grid: 72.8 s at 5 mm and 62.3 s at 2.5 mm, where the link has 4 and 8 voxels.
- **Ctrl-C** during the run: the result up to then was printed as `INCOMPLETE` and written. The 9,900 cells that were
  solid by then have exactly the times of the uninterrupted run. The program ends by the interrupt signal, which a
  shell shows as exit code 130.
- **Opened again**, the file has every printed warning and the printed time.
- **A results file is refused** within half a second when it exists already, is the project or the input file (also
  with `--force`), or its folder is missing.

## Estimate before the run

The end time was set just above the freezing time.

| Voxel | Estimated run | Whole command | Estimated memory | Whole program |
|---:|---:|---:|---:|---:|
| 5 mm | at most about 1.8 s | 3.7 s | 6.9 MB | 214 MB |
| 2.5 mm | at most about 54 s | 55 s | 55 MB | 214 MB |
| 2 mm | at most about 166 s | 170 s | 107 MB | 244 MB |

- The estimate covers the calculation. Start, reading, building the grid and writing come on top: 1 to 4 s here.
- The estimated memory is that of the fields. The program itself and its libraries need about 200 MB more on small
  grids.

## Not covered

- Real materials, a real foundry profile, and any measured casting.
- Curved and oblique walls: all bodies here are boxes along the grid. Their known error is issue #2408.
- Sleeves, cores and thermocouples (the first audit has them), and a mold side with convection other than the top.
- The window of the app, the installed program, Windows, and files of several gigabytes.

## Repeat

The script and its whole output are in `data/solidification-audit-2026-12-29/`. The head of the script says how to run
it. It took about 30 minutes on 4 processor threads (Intel(R) Xeon(R) Processor @ 2.30GHz, Python 3.13.18).
