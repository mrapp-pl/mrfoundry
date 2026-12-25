## What changes

When the triangles of a model face different ways and the import could not repair that (#2520), the automatic voxel spacing refined up to the limit of 100 million cells. The place where two bodies overlap is empty in such a grid, and no spacing fills it.

- The search for lost walls now leaves out the places where two faces coincide and only empty cells lie around them. Everything else is searched as before. The grids of clean and repaired models do not change.
- Bodies that touch are no longer reported as a gap that closed on the grid. That was false, and it appeared only with an unknown orientation.
- The messages say that the orientation has to be repaired, not that a finer spacing helps. They also say that thin sections were not checked, so that the thinnest wall can be too large.

Fixes #2571

**For partner A**

- No new number. Two faces count as coincident within 1e-6 of the size of the model, the tolerance that the tests of the shells already use.
- `GENERATOR_VERSION` 18.

**For partner B**

- `field_panel.py` and the Polish texts changed; please read the Polish ones.

**Known limits**

- Faces that are close but do not coincide (0.2 to 100 µm apart), models 5 m away from the origin, and very thin overlaps are still searched up to the limit.
- A thin fin on a model with an unknown orientation can stay unseen. The warning says so; #2660 is about checking it.

## How it was tested

Models with an unknown orientation, automatic spacing:

| Model | Before | Now |
|---|---|---|
| Bodies that overlap | 99.4 million cells, 17.5 s | 308 thousand, 0.2 s |
| Bodies that touch | 99.4 million, 10.0 s | 6 thousand, 0.1 s |
| Thin fin, no overlap | 97.3 million, 13.6 s | the same (the clean model needs it too) |

- 60 random models: the same grid, wall and warnings as before.
- 150 random models with contacts, gaps of 1 to 5 mm and voids, compared with their clean copies: the same grids. The share of closed gaps differs slightly in 4 of 300 checks and the thinnest wall in 4.
- Two older tests expected the false gap warning; they now expect none.

CHECKS

## Source of formulas and constants

None needed.

## Checklist

- [x] Numeric path touched (`mrf-mesh`, `mrf-geometry`, `mrf-analysis`): needs a human partner's approval before merge
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no
- [ ] Architectural decision: none

## Written by

Claude, for partner A.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

