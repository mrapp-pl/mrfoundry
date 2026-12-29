# Work in progress: the automatic grid depends on the order of the triangles (issue #2702)

State of 2026-12-25, on main 5adc2307. **Not finished, not reviewed, not for merging.** All castings here are fictitious.

## State of 2026-12-29

The rule was completed and measured again: see [`../thinnest-wall-2026-12-29`](../thinnest-wall-2026-12-29/README.md). The limit of
the growth is 0.2 now, not 0.1, and the code was run on all shapes. The text below is kept as it was written. The scripts end in
`.py.txt` because they do not follow the code style of the repository; copy one to a file ending in `.py` to run it.

## State of 2026-12-28

- The guard was tested on 17 new shapes (`guard_new.py.txt`, `results/guard_new.txt`; run it on this branch and on main). It meets the rule fixed below.
- The five failing tests expect the old estimate. Their models get the right wall now, mostly on coarser grids.
- The fixed order of the triangles is a change of its own (branch `fix/automatic-grid-order-of-triangles`).
- Whether the rule goes in is a decision for partner A, see the comments of the issue.

## What is done

- **Cause:** a wall beside a round hole is found but not counted, because the metal gets thicker beside it. Finer grids reject it
  more often. `a3.py.txt` calculates the rule, `a2.py.txt` measures it: 239 of 260 cases agree (`results/spacing_sweep.txt`).
- **Remedy without a guard:** count the section once it has 4 voxels across. `exp.py.txt` compares it with main on 29 shapes, 20 orders and
  8 grid shifts each (`results/shapes.txt`, `results/*.json`): 176 of 644 runs wrong before, 15 after. `default.py.txt` runs the blocks with
  holes at the normal cell limit. The numbers are in the comments of the issue.
- **One new error:** a false wall of 18 mm without a warning at a corner, 1 of 24 orientations (`corner.py.txt`).
- **Guard:** the exact growth of the depth at the point. `guard.py.txt` measured 0 to 0.037 at real walls and 0.25 to 0.33 at corners
  (`results/growth.txt`). The limit is set to 0.1, from these known shapes only.
- **Code on this branch:** remedy and guard in `resolution.py.txt` (`SECTION_GROWTH_RATE`, `is_section`) and `generate.py.txt`. The code has not
  been run on any of the shapes above; only the tests of `mrf-mesh` were run: 1780 passed, 5 failed.

## The 5 tests that fail

Not looked into. By their names, three are about ribs and bosses and may expect the old behavior; this has to be checked one by one.

- `test_acute_edges.py.txt`: `test_a_short_rib_stays_a_hidden_ridge`, `test_faces_buried_in_another_body_are_no_contacts`
- `test_generate.py.txt`: `test_a_boss_that_stays_hidden_is_warned_about`, `test_an_estimate_that_cannot_settle_under_a_tight_cell_limit_warns`,
  `test_the_cylinder_on_a_box_is_found_by_the_refinement`

## What is missing

1. Look into the 5 failing tests.
2. Test the guard on at least ten shapes not used so far: corners of 20, 30, 45, 60 and 80 degrees with oblique ends (100 orientations each),
   a cone tip, a rib with 1 to 3 degrees of draft, a wall that thickens evenly on both sides, a hole that meets the wall at an angle, two crossing
   holes. Rule fixed in advance: no false wall without a warning, no change where today's answer is right, at least 80 % of the wrong
   walls repaired.
3. Two holes with 10 mm between them: the search stops on a coarse grid that does not show the wall. Would one more grid at half the spacing find
   it, and what does it cost?
4. The fast suites of mesh, analysis and workflow; hot spots on five castings.
5. New tests, `GENERATOR_VERSION` (next free number), one sentence in the user guide, a review.
6. Second, smaller step: a fixed order of the triangles in the fill check. The branch `wip/spacing-unresolvable-gaps` changes the same function,
   so read it first.

## Pull request text for #2618

`pr-text-2618.md` belongs to the branch `fix/hidden-section-order`, head 4d0b196b. That branch is reviewed and tested; its pull request was not opened.

## Running the scripts

From the root of the repository: `uv run python docs/measurements/data/automatic-grid-order-2026-12-25/corner.py`, after the copy to `corner.py`. They are quick study scripts and were only
compiled, not run, after they were copied here. They replace the estimate of the program, so run them on main and not on this branch.
