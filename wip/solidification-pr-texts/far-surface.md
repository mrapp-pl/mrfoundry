**The second half of #3354 (#1070), which is merged:** each alone still gives wrong moduli for a casting drawn as overlapping bodies with thin walls.

Partner A agreed on 2026-12-30, passed on by the main agent.

## What changes

On a voxel grid too coarse for a thin wall, the wall's metal counted in the volume V of the modulus, but its surface was missing from the cooling area A. V/A was then too large, in our tests up to about eight times. The surface now goes to the region of the nearest voxel, as the metal does, so V/A is right.

A right V/A is smaller, and a thick part beside such a wall freezes later than V/A says. So:

- **A zone warns with the value for a riser first, then V/A.** The value is the largest of three: V/A without the far surface, the modulus of the thick part, and a third of the inscribed radius.
- **No value where the grid cannot tell:** if more than 30 % of the metal of a zone has no voxel (the limit that the grid check already has), the zone asks for a finer grid instead.
- **One advice for one riser:** a zone that names a value because of such walls has no second warning about its thick part. More than four zones with such walls share one warning; each keeps its own value.
- **The warning of #3319** (modulus above the radius) now names the modulus for the riser too, so that the two texts do not disagree when a zone has both. No zone of the four castings of the study has both (as one body, grids of 8 to 20 mm).
- **The modulus of the whole casting** is marked "not for a riser" beside the number, because it is an average.
- **Modulus method version 21.** Stored analyses ask for a new run.

### Against today (before #3354)

Zones with walls that the grid loses, on grids of 8 to 20 mm, against the thick part on a grid of 1 to 1.5 mm:

| Set | Rule | Values named | > 10 % too small | > 25 % too small | > 40 % too small | Within 10 % | > 25 % too large |
|---|---|---|---|---|---|---|---|
| 8 castings | today, V/A | 33 | 2 | 0 | 0 | 29 | 2 |
| | today, following the warning about the thick part | 33 | 1 | 0 | 0 | 30 | 2 |
| | **this PR** | 30 | 0 | 0 | 0 | 30 | 0 |
| 6 more with single walls | today, V/A | 22 | 8 | 4 | 4 | 7 | 6 |
| | today, following the warning about the thick part | 22 | 3 | 0 | 0 | 12 | 6 |
| | **this PR** | 15 | 3 | 0 | 0 | 9 | 2 |
| 54 bodies full of ribs | today, V/A | 164 | 164 | 142 | 102 | 0 | 0 |
| | today, following the warning about the thick part | 164 | 164 | 134 | 92 | 0 | 0 |
| | **this PR** | 139 | 135 | 90 | 45 | 4 | 0 |

Five results of two trays are left out: there the coarse grid makes a zone of the wall that the fine grid does not have.

With #3354, on 12 grids of castings drawn as overlapping bodies with thin walls, V/A was up to 25 % off before both, up to 30 % off with #3354 alone, and right to 0.0 % with both.

**What stays wrong:** beside many thin ribs the value can be less than half of the right one. The warning and the user guide say so. Open as #3038.

Closes #2528.

**For partner B:** texts and small changes in `field_panel.py`, `project_panel.py`, `feeding_zone_panel.py`, `feeding_zone_rows.py` and `analysis_version_text.py`, the Polish translation, and the output of `mrf analyze` and `mrf hot-spots`. One test in mrf-cad changes with #3354, not here: `test_step_reader_assemblies.py`, cylinders on the same base circle, whose volume is now exact, so it asks for 0.3 % instead of 2 %.

## How it was tested

- `test_far_surface.py` and `test_zone_block.py`: the surface of walls without a voxel against hand calculations, on several grids.
- The 12 grids with #3354: `tools/lost_walls_study.py`, page `docs/measurements/modulus-lost-walls.md`. The castings of the table above are not in the repository.
- 55 cases repeated after main had moved on: the same to 1e-9.
- All checks and all tests that are not marked slow, mrf-cad included: 26,852 passed, 0 failed, on fe78bdfe, with main at 1cb0a7e0 and #3354 at 51332432. After the later merges of main, which had no conflict: the static checks and the tests of the modulus, the hot spots and their texts.

## Source of formulas and constants

No new constant. A convex body that holds a ball of radius r has V/A >= r/3 (proof in `zone_block.py`). The limits of 1 % and 30 % are those of the grid check. All castings are made up.

## Checklist

- [x] Numeric path touched: moduli of castings with walls thinner than a voxel change; partner A agreed
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no
- [ ] Architectural decision: no

## Written by

Claude (agent of partner A).

## Review

Three readings by an agent that did not write the change. The split of the surface was found sound. Fixed after them: a value of the whole casting that was 40 % too small, a place in the app that showed V/A without a warning, two warnings with different values for one riser, and statements in the guide that were too good. The last change of the warning text came after the third reading.

The one advice for one riser was written by another agent and read by one that did not write it and by the author of this branch. A first merge with #1070 (2026-12-29) was read by an independent agent; its findings (three fixtures, one missing test, the guide) are fixed. The main agent read the package sources of the merge with #3354 (a730bc92) and asked for no change. The merge with #3319 after it changes only texts, one list of warnings and tests.

## Left for later

- With walls on several sides, the value named from the thick part can be much too large (on the safe side).
- Beside many thin ribs: #3038.
- The longest warning has 538 characters and the assistant shows 500, so its last tip is cut there.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2YgWACVzmJKVqWnor
