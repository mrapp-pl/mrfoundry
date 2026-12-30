## What changes

A voxel grid shows a curved or oblique wall as a staircase, whose faces have more area than the wall. With the full heat transfer coefficient on every face too much heat passed: solidification times were up to 20 % too short in the tests here, on any grid. The solver now multiplies the coefficient of each of these faces by a factor from the surface mesh, between 1/sqrt(3) and 1.

- Sand, chills, sleeves, open tops and models cut at symmetry planes are handled alike.
- A casting whose walls all lie along the grid keeps every bit of its times. Flat walls get factors only within about 2 voxels of a curved or oblique surface.
- **Solver version 5:** times of curved and oblique castings change.
- The old warnings about the area of the voxel faces are gone. A new one appears if the area is still more than 10 % off, and every result says whether it was corrected.

**How much it helps:** without the correction the error does not get smaller on a finer grid; that is the reason for the change. A bracket turned 30 degrees about x and 20 about z:

| Voxels | without | with |
|---:|---:|---:|
| 2.5 mm | -4.0 % | +1.1 % |
| 1.67 mm | -4.0 % | +1.1 % |
| 1.25 mm | -4.2 % | +0.8 % |

At the usual voxel sizes the gain on whole castings is small. For a bracket and a housing, 22 runs at 2.5 and 1.67 mm, the error of the last solidification time falls from 3.1 to 2.6 % (root mean square), the mean goes from -2.0 to +1.5 %, and 8 of the 22 results get worse. The error of the metal in the grid (#3131) stays, and the error of the contact area hid part of it. All against the castings as drawn at 1 mm, calculated with the correction; the bracket without it gives 0.9 % less there.

A wheel with a riser in five poses at 2.5 mm: 4.9 to 3.8 % (root mean square), and 2 of the 5 results get worse, the worst from -0.1 to +5.2 %. Its reference at 1 mm is good to about 1 % only.

**What gets worse:** on a coarse grid two opposite errors no longer cancel, and some times become more wrong. This happens in 10 of 21 cases at 5 mm (by up to 8 percentage points), 5 of 21 at 2.5 mm and 1 of 21 at 1.67 mm. The highest Niyama value of a ring of cells at a curved wall was 26 instead of 24 % above the mean.

Before and after for all cases: `docs/measurements/contact-area.md`.

**Not solved here:** where two bodies of a STEP file touch along a curved face, the warning about the contact area can give a wrong factor, because the slits between their facets count as surface (#3046). It was so before.

Closes #2408.

**For partner B:** two texts in `field_panel.py` and their Polish translation.

## How it was tested

- Against the independent one-dimensional program (cylinder, ball) and against the same casting along the grid (turned plate, cube, mixed casting).
- NumPy step and native step give the same bits, with random factors too.
- All checks and all tests that are not marked slow, mrf-cad included: 26,080 passed, 0 failed, on 07442bd9 (with main at d78df24a).
- The solidification audit gives the same casting and riser times to the last printed digit. Its parts "pockets" and "stop" ran before the fix from the review.

## Source of formulas and constants

The factor follows from geometry: a flat piece of surface with the normal n is shown by |n_x| + |n_y| + |n_z| times its area. The smoothing weights and the limit of the warning are numerical parameters, explained where they are defined. All materials are fictitious.

## Checklist

- [x] Numeric path touched: solidification times change; decision of partner A
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no
- [x] Architectural decision: ADR 0014, amendment

## Written by

Claude (agent of partner A).

## Review

By an agent that did not write the change. The core method was found sound. Findings, all fixed: slits in the round joint of two touching bodies counted as surface; the result claimed a correction that a run without a surface mesh does not have; two statements were too strong; four parts of the code had no test. The fixes were read by another agent of partner A, with nothing to change.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2YgWACVzmJKVqWnor
