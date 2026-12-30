## What changes

A metal voxel at the surface now knows how much metal it holds. So far every metal voxel counted as full, so a wall of 6.6 voxels had 7 voxels of metal and froze too late, and one of 7.4 voxels froze too early.

- `mrf-mesh`: `metal_contents()` gives each metal cell its own exact share of metal and that of the neighboring cells that are not metal. A nearly empty cell borrows from the cells behind it, so that the time step stays long.
- `mrf-solid` and `mrf-native`: the solver divides the heat rate of such a cell by its content. Full cells keep every bit.
- Volumes of metal in the results count the contents. Numbers of cells still count voxels.
- Four warnings: metal without a cell, metal added, metal not decided, contents not known.
- **Off by default.** Only `generate_material_domain(..., with_metal_contents=True)` turns it on. The app and the command line have no switch yet.

**How much it helps.** Error of the last solidification time against a run on voxels of 1 mm, root mean square over the poses, h = 500. In brackets: highest minus lowest, in points.

| Casting | Voxel | main | with #2408 | with #2408 and this |
| --- | ---: | ---: | ---: | ---: |
| Bracket | 2.5 mm | 3.7 % (5.9) | 2.7 % (8.4) | 1.0 % (2.5) |
| Bracket | 1.67 mm | 3.0 % (7.6) | 2.8 % (4.6) | 1.0 % (0.7) |
| Housing | 2.5 mm | 3.2 % (1.0) | 2.0 % (5.0) | 1.7 % (2.8) |
| Housing | 1.67 mm | 3.0 % (6.2) | 2.5 % (1.6) | 1.4 % (1.4) |
| Wheel with riser | 2.5 mm | 4.9 % (6.1) | 3.9 % (8.8) | 2.4 % (4.8) |

The housing at 2.5 mm hardly gains: against its fine run without contents it has 2.0 % either way. What is left is mostly the ordinary error of the grid and a small added resistance of the staircase. Up to 1 point in the housing and 2 in the wheel is not explained. Voxels of 5 mm stay too coarse, with errors up to 9 %.

**What it costs:** 30 to 45 % more steps. Together with the longer steps in the sand, a run takes 0.85 to 1.19 times as long as before with 30 mm of sand and 0.67 and 0.82 times with 60 mm.

**Limits:** see `docs/measurements/metal-contents.md`.

This branch builds on #2408 and the longer steps (PRs TODO), which must be merged first.

Refs #3131.

**For partner B:** four new texts in `field_panel.py` (metal without a voxel, metal added, metal that can be wrong, contents not known), three of them in the list of warnings that advise a finer voxel spacing, and their Polish translation. No user sees them yet.

## How it was tested

- Walls of 6.5 to 7.5 voxels against the independent one-dimensional program: at h = 300 the error of a wall of 7.4 voxels goes from -7.0 to +1.3 %, of 6.6 voxels from +11.6 to +2.0 %. Walls that fit the grid keep every bit.
- The metal is that of the model: exact for single bodies. Where surfaces of overlapping bodies pass through one voxel, 2,269 random models stayed within the error that the result reports.
- NumPy step and native step give the same bits. The heat balance closes with and without long steps.
- Volumes of bodies, regions, liquid regions and warnings against a sum over the cells, for five bodies in an oblique pose.
- All checks and all tests that are not marked slow, mrf-cad included: 26,316 passed, 0 failed, on b3cd6483 (with main at d78df24a). TODO: run again on the head of the PR.

## Source of formulas and constants

None from literature. The balance follows from the volume of metal in a cell. `MIN_STEP_SHARE` and the limits of the warnings are numerical parameters, explained where they are defined. All materials are fictitious.

## Checklist

- [x] Numeric path touched: off by default, so no result changes until someone turns it on; decision of partner A
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no
- [x] Architectural decision: ADR 0014, amendment

## Written by

Claude (agent of partner A).

## Review

By two agents that did not write the change, one after the other.

- The first found a serious fault: where the surfaces of two overlapping bodies pass through one voxel, metal was lost without a warning, up to 6 % in a small test. Fixed. Its other findings are fixed or named as limits on the page.
- The second read the fixes and found no serious or medium fault. It found two unclear texts and gaps in the tests, all closed. Two small points stay open: the advice about a finer grid at the cell limit (for the PR that adds the switch), and #3232.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2YgWACVzmJKVqWnor
