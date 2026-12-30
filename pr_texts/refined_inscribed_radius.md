Refs #1068

## What changes

**The maximum distance is now the radius of the largest sphere inside the casting.** Until now it was the largest value at a voxel center, up to half a voxel diagonal too low. The analysis now searches between the voxel centers and proves how large the remaining error can be.

- **Accuracy.** On the seven T0 solids the error is below 0.00001 voxel; the value at a voxel center is up to 0.87 voxel too low on the same grids. Five invented castings get the same radius on 1 and on 50 million cells, for example 8.585 mm for a housing instead of 7.885 and 8.449 mm.
- **What is shown.** The command line, the app and the report give the new radius and, in brackets, the largest value at a voxel center.
- **Warning.** The search ends at 0.001 voxel or after a fixed amount of work. In the second case a warning gives the possible error. Of 105 castings 2 get it (at most 0.007 mm). Sleeves, long pipes and flat faces in many small triangles get it more often (0.002 to 0.042 voxel). Partner A decided on 2026-12-30: the warning starts at 0.05 voxel. The search still ends at 0.001 voxel, and the possible error is stored with every analysis (`max_distance_error_m`), so none of the 105 castings has the warning now.
- **Time.** 0.04 to 0.9 s on the five castings; up to 9 s where the limit is reached.

**What stays the same:** the distance field, the hot spots, the feeding zones, the modulus and the thinnest wall. The hot-spot check does not run the search. A field that is measured to voxel centers and not to the surface is not searched.

**Stored projects** keep their results. The version of the distance analysis is 7. An analysis of version 6 gets no note to run again, because its distance field is the same; it shows only the value at a voxel center. The project format has a new optional field, `sampled_max_distance_m`.

**M0.** Criterion 2 is now the radius for the surface mesh within 0.001 voxel (it was half a voxel), and criterion 5 for the radius uses the same reference. The listed gaps about the maximum are gone; those about the volume stay (#91).

**For partner B:** mrf-app (one line and one warning in the Distance field panel, with Polish texts; one line of `mrf analyze` and `mrf info`), mrf-report ("Largest distance"), the project schema. The stage "computing the distance field" now includes the search and has no text of its own. mrf-cad, CI and the installer are not touched.

## How it was tested

- New: `test_inscribed_radius.py`, and test 1b of ADR 0015 for the T0 solids. The strict expected failures about the maximum are removed, because they pass.
- TODO on the final head, after the merge of main: ruff, format, mypy, lint-imports, `tools/check_*.py`, suite. Before the merge (f9cdbedc): 25,072 passed, none failed.
- Measurements: `docs/measurements/largest-sphere.md`.

## Source of formulas and constants

The error bound is an own derivation, in the docstring of `inscribed_radius.py`. The tolerance of 0.001 voxel is that of test 1b in ADR 0015. The work limit of 40,000 linear programs is a software parameter, chosen from the measurements.

## Checklist

- [ ] Numeric path touched: needs the yes of partner A
- [x] Results carry units and a validity range; a search that ends early gives a warning
- [x] Tool contract: the assistant's tools read the new version; no tool is added or removed

## Written by

Claude (helper session A16, for partner A).

## Review

An independent agent tried to break the change. First verdict: do not merge yet. The new warning turned the hot-spot check from "converged" to "not confirmed", and a plate of 1.5 x 1.2 m took 54 s. Both are fixed: the hot-spot check no longer runs the search, and the plate takes 4 s. Second verdict: good to merge.

Left open: hot spots keep their value at a voxel center, so the thickest place can show two radii (bracket: 11.25 and 12.02 mm on the grid of main). The user guide says so.

TODO: review of the merge with main, and of what changed after the second verdict.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2WEfB4jcifG4xtvLk
