# Audit of the solidification run

A check of `mrf solidify` on invented castings, the way a user runs it: model files, a foundry profile and an input
file, one command, then the printed lines and the results file. It takes up what the first audit (issue #2559) did not
cover and what is new since then. Date: 2026-12-29, main at 4e3493ad.

> **All castings and materials here are made up.** The audit says whether the program solves its equations correctly. It
> does not say how well they describe a real casting. No measured casting was involved.

**In short:** in the cases below no wrong solidification time was found beyond the known error of coarse voxels (+7.5
% at 4 voxels per wall, up to +17 % with a sand whose conductivity rises steeply). One warning is missing: two
castings in one file get one common time (issue #3007).

## Against independent calculations

| What | Compared with | Difference of the solidification time |
|---|---|---:|
| Endless plate, 20 mm, in sand | one-dimensional program | +7.5 % at 5 mm voxels, +2.1 % at 2.5 mm, +0.6 % at 1.25 mm |
| The same, sand whose conductivity rises to 3 and 4 W/(m K) at 1800 K | one-dimensional program | +14 and +17 % at 4 voxels per wall, +7 and +9 % at 6, +4 and +5 % at 8, +1.1 and +1.4 % at 16 |
| Plate that loses heat only through its open top | closed formula for a body of one temperature | +0.03 % |
| Plate with two closed risers and three chills | separate 3D program, same grid | at most 0.02 % |
| The same plate, one riser open and one closed below the top | separate 3D program, same grid | at most 0.02 % |
| Casting file with two solids | separate 3D program, same grid | none in the printed digits |
| Two blocks with a thin link and one riser | separate 3D program, same grid | 0.01 % |

- **Materials on the grid:** for the two plates with chills, every cell has the same material in both programs.
- **Heat:** the heat that the metal lost and the heat that the mold took, calculated again from the stored
  temperatures and solid fractions, differ by exactly the heat that the program reports as lost through the open top
  (3387.42 - 3291.73 = 95.69 kJ). So no heat is lost or created in the calculation. This would not show a wrong heat
  transfer coefficient or a chill in the wrong place; the comparison of the times does.
- **The warning about a coarse grid** came in every plate run with an error of 2 % or more, and not at 1.4 % or less.
  With the steep conductivity it names a possible error that is larger than the real one. In issue #2492, with a
  higher heat transfer coefficient, it had stayed silent at 6 and 8 voxels.
- **The mold boxes are small** (40 or 60 mm of sand around the plates with risers), and the program warned about it.
  The comparisons use the same box in both programs, but the times are not those of a large mold.

The separate 3D program is part of the script and shares no code with mrFOUNDRY. It uses the same physical model and
the same formula for the heat between two cells, so it cannot show an error in those. The one-dimensional program is
described in [Accuracy of the solidification solver](solid-convergence.md). The closed formula is for metal of one
temperature, so its row tests the open top and the heat content, not the grid.

A reviewer checked that the comparison with the 3D program can fail, by changing one input of mrFOUNDRY only. A heat
transfer coefficient of the sand that is 5 % too high changed a time by 0.5 %, one of the chills that is 5 % too high
by 0.2 %, and a chill moved by one voxel by 0.1 to 1.7 %. Without a change the difference is 0.02 %.

## Smaller voxels

The plate with two closed risers and three chills, a quarter of it:

| Voxel | Casting | Riser | Grid warning |
|---:|---:|---:|---|
| 5 mm | 336.6 s | 324.6 s | yes |
| 2.5 mm | 324.5 s | 313.7 s | no |
| 1.25 mm | 320.8 s | 311.0 s | no |

The second halving changed the time by about a third of the first for the casting and by a quarter for the riser. If
that goes on, the casting ends near 319 s, so its time is 5 to 6 % too long at 5 mm and about 2 % at 2.5 mm. The last
column shows only the warning about the heated layer of the sand. At 2.5 mm the program also warned that a part of the
metal froze in a zone less than 4 voxels wide.

## The same casting in another form

| Compared with the first run | Largest difference of the times, printed with 4 digits |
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
- **Ctrl-C** during the run: the result up to then was printed as `INCOMPLETE` and written. The 10,284 cells that were
  solid by then have exactly the times of the uninterrupted run. The program ends by the interrupt signal; [the
  command reference](../cli.md) has the exit code that a shell shows.
- **Opened again**, the file has the printed time and as many warnings as were printed, five of the six word for word.
  The sixth names the keys of the input file on the screen and the names of the Python interface in the file.
- **A results file is refused** at once when it exists already, is the project or the input file (these two also with
  `--force`), or its folder is missing.

## Estimate before the run

The end time was set just above the freezing time.

| Voxel | Estimated run | Whole command | Estimated memory | Whole program |
|---:|---:|---:|---:|---:|
| 5 mm | at most about 1.8 s | 3.5 s | 6.9 MB | 142 MB |
| 2.5 mm | at most about 52 s | 54 s | 55 MB | 191 MB |
| 2 mm | at most about 162 s | 173 s | 107 MB | 246 MB |

- The estimate covers the calculation, not the start, the reading, the grid and the writing. The calculation alone was
  not timed, and both the estimated and the real speed vary from run to run: in three runs the whole command took
  between 1 and 29 s longer than the estimate.
- The estimated memory is that of the fields. The program itself, its libraries and the building of the grid need
  about 140 MB more here.

## Not covered

- Real materials, a real foundry profile, and any measured casting.
- Curved and oblique walls: all bodies here are boxes along the grid. Their known error is issue #2408.
- Local times: against the 3D program only the last time of each body is compared.
- Errors beside chills on a coarse grid (issue #2473): the 3D program has the same grid and cannot show them.
- A mold that stands above the open top: every open top here is level with the mold.
- Sleeves, cores and thermocouples (the first audit has them), and a mold side with convection other than the top.
- The window of the app, the installed program, Windows, and files of several gigabytes.

## Repeat

The script and its whole output are in `data/solidification-audit-2026-12-29/`. The head of the script says how to run
it. It took 23 minutes on 4 processor threads; the output names the processor and the Python version. The part
`estimate` ran on its own afterwards, so that nothing else used the processor.
