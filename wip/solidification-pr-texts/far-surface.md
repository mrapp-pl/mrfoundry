## What changes

On a voxel grid too coarse for a thin wall, the wall's metal counted in the volume V of the modulus, but its surface was missing from the cooling area A. V/A was then too large, in our tests up to about eight times. The surface now goes to the region of the nearest voxel, as the metal does, so V/A is right.

A right V/A is smaller, and a thick part beside such a wall freezes later than V/A says. So:

- **A zone warns with the value for a riser first, then V/A.** The value is the largest of three: V/A without the far surface, the modulus of the thick part, and a third of the inscribed radius.
- **No value where the grid cannot tell:** if more than 30 % of the metal of a zone has no voxel (the limit that the grid check already has), the zone asks for a finer grid instead.
- **The modulus of the whole casting** is marked "not for a riser" beside the number, because it is an average.
- **Modulus method version VERSION.** Stored analyses ask for a new run.

### Against today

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

**What stays wrong:** beside many thin ribs the value can be less than half of the right one. The warning and the user guide say so. Open as #3038.

Closes #2528.

**For partner B:** texts and small changes in `field_panel.py`, `project_panel.py`, `feeding_zone_panel.py` and `feeding_zone_rows.py`, the Polish translation, and the output of `mrf analyze` and `mrf hot-spots`.

## How it was tested

TESTS

## Source of formulas and constants

No new constant. A convex body that holds a ball of radius r has V/A >= r/3 (proof in `zone_block.py`). The limits of 1 % and 30 % are those of the grid check. All castings are made up.

## Checklist

- [x] Numeric path touched: moduli of castings with walls thinner than a voxel change; decision of partner A
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no
- [ ] Architectural decision: no

## Written by

Claude (agent of partner A).

## Review

Three readings by an agent that did not write the change. The split of the surface was found sound. Fixed after them: a value of the whole casting that was 40 % too small, a place in the app that showed V/A without a warning, two warnings with different values for one riser, and statements in the guide that were too good. The last change of the warning text came after the third reading.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2YgWACVzmJKVqWnor
