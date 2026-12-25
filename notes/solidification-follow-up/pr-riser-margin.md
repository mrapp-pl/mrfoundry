<!-- Title: feat(workflow): compare the solidification time of each riser with the casting -->
<!-- Before use: replace the CHECKS mark by the output of the commands of rule 8. -->

## What changes

Which was solid first, each riser or the casting, and by how much. Second part of #2569, on top of #2659.

- `compare_risers_with_casting(bodies, end_time_s)` in `mrf-workflow` returns one `RiserComparison` per riser: the order (`before`, `after`, `same`, `unknown`), both times, the difference and a sentence with `describe()`. It takes the bodies of a run or those of a loaded results file.
- When only one of the two was solid at the end of the run, the order is known and the difference is not; the sentence then says how large it is at least.
- `RISER_COMPARISON_LIMITS` is the text to show with it: the comparison is with the whole casting and not with the part the riser feeds, a small difference can come from the voxel grid alone, and it says nothing about necks, feeding distance or centerline porosity.

It gives plain times. There is no threshold and no verdict, so no new constant. The results file does not change.

## How it was tested

- Risers before, after and at the same time as the casting; one or both not solid at the end; a body without a cell; a run and its saved file give the same comparison; the rounding never says more than was calculated.
- Reviewed by an agent that did not write it; its findings are fixed.

```
@@CHECKS@@
```

## Source of formulas and constants

none

## Checklist

- [ ] Numeric path touched (`mrf-rules`, `mrf-analysis`, `data/`, `tests/golden/`): needs a human partner's approval before merge
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: both partners agreed
- [ ] Architectural decision: new ADR in `mrfoundry-internal`

## Written by

Claude, for partner A.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa1SHWaRXLDZR2AHp3h
