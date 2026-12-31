## What changes

A metal voxel at the surface now knows how much metal it holds. So far every metal voxel counted as full, so a wall of 6.6 voxels had 7 voxels of metal and froze too late, and one of 7.4 voxels froze too early.

- `mrf-mesh`: `metal_contents()` gives each metal cell its own exact share of metal and that of the neighboring cells that are not metal. A nearly empty cell borrows from the cells behind it, so that the time step stays long.
- `mrf-solid` and `mrf-native`: the solver divides the heat rate of such a cell by its content. Full cells keep every bit.
- Volumes of metal in the results count the contents. Numbers of cells still count voxels.
- Four warnings: metal without a cell, metal added, metal not decided, contents not known.
- **On by default for every solidification run**, with a switch: `metal_contents = false` in the input file, a check box in the window, `SolidificationInputs.metal_contents`. Solver version 7, workflow version 3.
- `mrf solidify`, the window and the report give the volume of the whole voxels and, when it differs, the volume that the run counts. The warning about the volume of the grid says which of the two the run uses (#3122).

**How much it helps.** Error of the last solidification time against a run on voxels of 1 mm, root mean square over the poses, h = 500. In brackets: highest minus lowest, in points.

| Casting | Voxel | before #2408 | with #2408 | with #2408 and this |
| --- | ---: | ---: | ---: | ---: |
| Bracket | 2.5 mm | 3.7 % (5.9) | 2.7 % (8.4) | 1.0 % (2.5) |
| Bracket | 1.67 mm | 3.0 % (7.6) | 2.8 % (4.6) | 1.0 % (0.7) |
| Housing | 2.5 mm | 3.2 % (1.0) | 2.0 % (5.0) | 1.7 % (2.8) |
| Housing | 1.67 mm | 3.0 % (6.2) | 2.5 % (1.6) | 1.4 % (1.4) |
| Wheel with riser | 2.5 mm | 4.9 % (6.1) | 3.9 % (8.8) | 2.4 % (4.8) |

The housing at 2.5 mm hardly gains: against its fine run without contents it has 2.0 % either way. What is left is mostly the ordinary error of the grid and a small added resistance of the staircase. Up to 1 point in the housing and 2 in the wheel is not explained. Voxels of 5 mm stay too coarse, with errors up to 9 %.

**What it costs:** 30 to 45 % more steps, and two to three times as many when a corner of a riser fills only a small part of a voxel. Together with the longer steps in the sand, a run takes 0.85 to 1.19 times as long as before with 30 mm of sand and 0.67 and 0.82 times with 60 mm.

**Limits:** see `docs/measurements/metal-contents.md`.

It builds on #3312 and #3335 (both merged).

Refs #3131.

**For partner B:** in `mrf-app`

- the key `metal_contents` in the input file (reader, writer) and a check box "Count the true metal in the voxels at its surface" below the thinnest wall in the input form;
- the end of the line "casting volume on the voxel grid" in `cli_solidify.py` and of "Casting volume in voxels" in the window, and a line when the switch is off;
- four new texts in `field_panel.py` (metal without a voxel, metal added, metal that can be wrong, contents not known);
- the Polish translation of all of them;
- **the note of #3351 about an older solver is decided for version 7:** every results file from before version 7 has it. The ratios of the areas in the file, which decided for version 4, do not show which castings change: a slab between two planes of the grid has the ratio 1 and still other times. So `older_solver_can_differ` takes only the version, and the code and test cases for the ratios are gone. A casting that fits the grid gets the note without need.

## How it was tested

- Walls of 6.5 to 7.5 voxels against the independent one-dimensional program: at h = 300 the error of a wall of 7.4 voxels goes from -7.0 to +1.3 %, of 6.6 voxels from +11.6 to +2.0 %. Walls that fit the grid keep every bit.
- The metal is that of the model: exact for single bodies. Where surfaces of overlapping bodies pass through one voxel, 2,269 random models stayed within the error that the result reports.
- NumPy step and native step give the same bits. The heat balance closes with and without long steps.
- Volumes of bodies, regions, liquid regions and warnings against a sum over the cells, for five bodies in an oblique pose.
- The runs of `docs/measurements/metal-contents.md` again through `run_solidification`, the normal workflow: the six poses of the bracket (5 and 2.5 mm) and the housing (2.5 mm) give the same 36 times within 0.1 s. Against the fine runs, at 2.5 mm: bracket 3.4 % without and 1.2 % with the contents, housing 2.9 % and 1.8 %. The poses there are not all those of the table above.
- All checks and all tests that are not marked slow, mrf-cad included: 26,794 passed, 0 failed, on d396f1ee, with main at a6476477.
- After that, CI on Windows found that a run needed 4.5 % more memory than its estimate: the volume of the metal that is left took extra arrays. Fixed in 66d61e53, with a test on a cylinder; no result changes. Repeated after it: the static checks and 1,831 tests (all of mrf-solid, the metal contents and the solidification workflow), and the memory tests also with NumPy's reuse of intermediate results switched off, as on Windows.
- After the merge of main at ac34ebdc: the static checks, the solidification workflow, the metal contents, the results window and `mrf solidify`; at cee38339 also all solidification tests of the app and the report.

## Source of formulas and constants

None from literature. The balance follows from the volume of metal in a cell. `MIN_STEP_SHARE` and the limits of the warnings are numerical parameters, explained where they are defined. All materials are fictitious.

## Checklist

- [x] Numeric path touched: solidification times change for castings that do not fit the grid. Partner A agreed on 2026-12-30 to have it on by default with a switch, passed on by the main agent of partner A
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no
- [x] Architectural decision: ADR 0014, amendment

## Written by

Claude (agent of partner A).

## Review

By three agents that did not write the change, one after the other; each checked the state at its time.

- The first found a serious fault: where the surfaces of two overlapping bodies pass through one voxel, metal was lost without a warning, up to 6 % in a small test. Fixed. Its other findings are fixed or named as limits on the page.
- The second read the fixes and found no serious or medium fault, only unclear texts and gaps in the tests, all closed.
- The third read the switch and the default. It found no fault in the calculation, but two volumes under one name in the report, a text that spoke of the true metal of a casting where a riser joins it inside a voxel, and pages that still called a volume that of the voxels. All fixed, and it checked the fixes.

## Left for later

- Where a riser joins the casting inside a voxel, all metal of the voxel counts for one of them. The sum is right, the volume of each can be several percent off.
- #3232.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2YgWACVzmJKVqWnor
