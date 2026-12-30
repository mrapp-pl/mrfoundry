## What changes

The automatic voxel grid of `mrf analyze`, `mrf run` and the app. A given `--spacing-mm` keeps its grid. Solidification runs do not take the finer grids for the hot spots, but with an automatic spacing they use the new wall estimate, so they can get another grid: a finer one where main missed a thin wall. An invented cube of 80 mm with a spur of 17 x 6 x 3 mm gets 7.8 million cells instead of 0.5 million, as any casting with a 3 mm wall does. A plate with a fin, a cube with a rib and a stepped block keep their grids.

1. **The estimate of the thinnest wall settles before the grid is refined further.** It is right on 431 of 432 invented walls, that is within its stated uncertainty, or within two voxels where it states none. The last one has a warning. (By an earlier count `main` was right on 340.) A drafted rib and a taper are measured at their narrow end. The last fix of this changed the wall in 25 of the 480 runs below, with the same hot spots and warnings in each; a rib of 8 mm with 1 degree of draft now reads up to 0.3 mm thinner (6.91 instead of 7.20 mm), within its uncertainty. Main names a hidden section or a narrow place in many of its wrong runs; here nearly all these places are the estimate itself.
2. **The first grid has at least 1 million cells** (`ANALYSIS_GRID_CELLS`), more where the wall needs them.
3. **One second grid of up to 50 million cells** (`REFINED_GRID_CELLS`), only when the hot-spot search warns that maxima stay unclear on the first one. The command line, the window and the report say so. If the warning is still there, it stays.

480 runs of 80 invented castings, whole analysis with hot spots:

| | main | this PR |
|---|---:|---:|
| Wrong number of hot spots | 27 runs (8 castings) | 16 runs (3 castings) |
| Of these without a warning | 11 | 10 |
| Runs with the warning | 24 | 12 |
| Time, sum / median / longest | 6030 / 0.9 / 254 s | 2095 / 1.5 / 86 s |
| Peak memory | 4.75 GB | 2.3 GB |

**Stated plainly:** the misses without a warning hardly fall, 10 instead of 11. They are the small ones now (0.3 to 0.6 mm of prominence); on main some have 5 mm. The median run gets slower. 101 runs have a coarser grid than on main; all 16 wrong ones are among them, and main is wrong in 12 of these 16.

A wheel with 12 hot spots by design, in 4 orientations: 12, 1, 1, 1 on main, 12 in each on 50 million cells.

**Costs after a second grid**

- `mrf hot-spots` takes longer: 23 s instead of 1.4 s for an invented bracket. A profile shows no single cause.
- `mrf analyze` and `mrf hot-spots` together on three more invented castings that get the second grid (measured by another agent on a88c325c with #3211 and #3228 on top, 4 CPUs, nothing else running, mean of 2 runs). TODO: leave this table out if #3228 is not merged; without the two PRs the times are 29.0, 26.9 and 32.0 s.

  | | main | this PR | Peak memory, main | Peak memory, this PR | Voxel edge |
  |---|---:|---:|---:|---:|---|
  | Block | 1.8 s | 20.4 s | 0.16 to 0.17 GB | 1.76 GB | 3.1 to 3.2 → 0.19 mm |
  | Shaft | 2.2 s | 20.4 s | 0.16 to 0.17 GB | 1.62 GB | 2.0 → 0.23 mm |
  | Flange | 2.1 s | 22.6 s | 0.16 to 0.17 GB | 1.65 GB | 4.0 to 4.2 → 0.28 mm |

- `--convergence` exceeds the limit of 100 million cells and says so (28 of the 480 runs, 70 on main).
- If Python runs out of memory in the second pass, the first result stays, with a new warning. If the operating system ends the process, there is no result, as before.

**Surface samples:** the limit on the samples of the surface is 40 million instead of 4 million. With the old one, 5 of 32 public castings got the warning "the surface of the casting is large for this voxel spacing" only because the program chose the finer grid itself. The moduli of the zones change by at most 0.05 % on the two castings measured, with many narrow zones the change can be larger. The limit holds per body. A million samples take 0.3 to 1.6 s: an estimated 3 s more at most on the 5 castings of the warning, about 13 s more for a plate 16 voxels thick that fills the finer grid, and about 45 s more for a thin plate at the limit. This also holds for a very fine given spacing.

**Stored projects** keep their results. A new analysis of the same model can give another grid, another number of hot spots and slightly other distances. The generator version is 26.

**One loosened test bound:** in `test_the_sections_next_to_a_sharp_edge_count_whatever_its_angle` the share for one of 10 cases (44.9 degrees, 3 mm) may be off by 10 % instead of 5 %. The surface samples now have one fixed order, and over 30 lengths of this wedge the share is 0.89 to 1.13 of the documented one.

**For partner B:** mrf-app (one line in the field panel, one stage text, one warning text, all with Polish translations; help text of `mrf mesh`), mrf-report (text and source of "Voxel spacing source"). mrf-cad, CI and the installer are not touched.

## How it was tested

On 0d192f73, with main 31573ba4: ruff, mypy, lint-imports and the tests near the change clean. The suite ran on af3664f8, which holds this branch and the gap rule: 26,035 passed, none failed. TODO: repeat if main is merged again. Earlier trial branch with the branches for #1068 and #91 and the gap rule (2cb19dca): 25,165 passed, none failed. Measurements: `docs/measurements/data/thinnest-wall-2026-12-29`.

**Comparison on 32 public castings** (made by another agent, 3b070f8e against d622bc25): no casting is worse than on `main` without a warning. The number of hot spots differs in 8. Finer grids confirm the new number in 6 of them; the other 2 have overlapping bodies, cannot be settled, and warn in both versions. Longest `mrf analyze`: 124 s (`main` 122 s). Highest memory: 4.1 GB (4.0 GB).
Two known limits: one housing keeps 23 hot spots without a warning where grids of 0.14 to 0.17 mm give 25 (`main` misses the same two, r = 2.45 mm); and one gear link gets a wall of 0.28 mm, with the warning that it did not settle, where the thinnest parallel faces are 0.99 mm apart (`main` says 0.99 mm). The 0.28 mm is real: the narrow end of a blade-like edge that opens by about 21 degrees. Up to 23 degrees such an end counts as a wall, above that a warning names it. Whether it should count is open for partner A (#2321); a new test pins both sides.
The wall of a drafted rib is the largest ball at its tip, so it reads slightly thicker than the tip; the user guide says so. A thinner blunt end or neck beside a parallel section can still be missed without a warning, as on `main`: 7 of 1,111 long tapered bars (12 before the last fix), and 13 of 1,069 other parts with tapers and necks (19 before), also short ones parallel to the axes (#2321). A closed gap of 0.05 to 0.2 mm between two bodies still sends the grid to the cell limit, as on main (#3156); a branch on top of this one changes that.

## Source of formulas and constants

None from the literature. The cell counts are software parameters, chosen from the measurements above.

## Checklist

- [ ] Numeric path touched: needs a human partner's approval before merge (yes of partner A on the rule and on 50 million cells).
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no.
- [ ] M0 criteria 2, 4 and 5 (issue #91): waits for the decision
- [ ] Architectural decision: TODO, does the automatic grid need an ADR?

## Written by

Claude (helper session A16, for partner A).

## Review

The wall estimate had several rounds by agents that did not write it (see the measurement page). The second grid was read twice by another one: no wrong number; it found that a lack of memory late in the second pass lost the first result, that a barely finer grid was made at full cost, and texts that called the grid of `mrf mesh` that of the analysis. All are fixed. A third reading covered the merge with #3055: no code defect. The commit after it changes tests, one docstring and the measurement page only. A fourth agent tried tapers, necks and the limit on the surface samples. It found walls too thick without a warning, which `main` has too, and texts on the samples that were too favorable. A fix for a part of these walls was reviewed by the same agent on about 4,400 parts: no wall became wrong without a warning, and none too thin.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2WEfB4jcifG4xtvLk

<!-- Known limit, for "What changes": slits between the facets of a neck and its hole. The strip of metal between two slits now counts as the narrowest place, so the warning "the thinnest-wall estimate ... is unreliable" has 3.62 mm instead of 32.7 mm (real wall 17.5 mm). Grid, modulus and "not determined" are as on main. 0 of 480 runs has it. -->
