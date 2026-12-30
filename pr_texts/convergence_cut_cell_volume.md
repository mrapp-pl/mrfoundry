Refs #91

## What changes

**The convergence check takes the volume from the part of every voxel that is metal**, as the modulus does, and no longer counts whole voxels. It is compared with the volume of the surface mesh.

**What criterion 5 of M0 tests from now on, and what it no longer tests**

- **Volume: no longer a test of convergence.** The summed volume equals that of the surface mesh on every grid, up to rounding (below 1e-14 on the T0 solids). There is no error left that could fall from h to h/2. The row now tests that the volume fractions are right.
- **No longer tested by it:** that the volume counted in whole voxels comes closer on a finer grid. It does not always: on the default path the error of the sphere grew from 0.12 to 2.67 %, and that of the X junction stayed at 6.29 %. That was the gap of #91. No result for the user depends on this count where the fractions are known.
- **Radius: tested as before** (#1068), with errors within 0.001 voxel counted as zero.

So the gap of #91 closes because the volume is taken in a better way, not because the old count converges now. The list of known gaps in `docs/m0-acceptance.md` is empty.

**When the fractions are not known** on one of the two grids, for example for a void that leaves its body, both grids count whole voxels again and a new warning says so.

**What counts as zero.** Rounding of 1e-9 of the volume, or what the coordinate band of the grid can change far from the origin. Without the second one, rounding would decide the verdict there.

**What stays the same:** every result of `mrf analyze`: distance field, modulus, thinnest wall, hot spots. The hot-spot check still counts voxels, because it does not use the volume. Only the convergence report and the M0 report change.

**For partner B:** one warning text in the Distance field panel, with its Polish translation. mrf-report, mrf-cad, CI and the installer are not touched.

## How it was tested

- New tests: the volume of the T0 solids on both grids, a void that leaves its body, a model far from the origin, and the report for bodies that overlap.
- TODO on the final head, after the merge of main: ruff, format, mypy, lint-imports, `tools/check_*.py`, suite. Before the merge (291acaf8, with the branch of #1068): 25,086 passed, none failed.
- TODO if #1070 is in main: add 98a5b2d1, which allows for the estimated volume of overlapping bodies, and say so here.

## Source of formulas and constants

The bound for the coordinate band, `sqrt(3) * b * A / V`, is an own derivation, in the docstring of `_volume_zero_rtol`. No new physical constant.

## Checklist

- [ ] Numeric path touched: needs the yes of partner A (criterion 5 changes its meaning for the volume)
- [x] Results carry units; volumes counted in whole voxels give a warning
- [ ] Tool contract changed: no

## Written by

Claude (helper session A16, for partner A).

## Review

An independent agent tried to break the change. Verdict: good after small fixes. They are made: a false "did not decrease" for models 10 m or more from the origin (120 such models: 11 false results before, none now), the reference volume of overlapping and inverted bodies, and a record of how the volume was taken.

TODO: nobody has reviewed these fixes yet; review them together with the merge of main.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2WEfB4jcifG4xtvLk
