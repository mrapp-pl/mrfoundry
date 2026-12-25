<!-- Title: feat(workflow): Niyama value and liquid regions in run_solidification -->
<!-- Before use: replace the CHECKS mark by the output of the commands of rule 8. -->

## What changes

Fixes #2564, fixes #2617.

- `run_solidification(..., observers=[...])` and `prepare_solidification(..., observers=[...])` run `Niyama`, `LiquidRegions` or observers of the caller. Their warnings and settings are in the result and in the results file.
- An observer that raises during the steps ends the run; the error names the observer and the time. One that raises after the last step, or returns a report that cannot be used, does not cost the result: `ObserverFailedError` carries the finished run in `run`, with the new warning `solidification_observer_failed` (message in English and Polish).
- The memory of the observers counts in the estimate and for `RunLimits`. Each observer says how much it holds with `memory_bytes(domain)`; without that method there is a `TypeError` before the grid is made. The solver's own `StepObserver` is unchanged.

Limits, also in the docs:

- The estimate is as a rule too high with observers, 4 to 23 % in the runs measured.
- In two runs of the review it was too low: 0.87 of the real peak for a plate of one voxel that froze all at once, and 0.78 for a cube labeled only at the start and the end (`every_steps=10**6`). So a memory limit close to the memory of the computer can be passed.
- The estimated duration does not count the observers. They took 13 to 18 % more time each on two castings.

## How it was tested

- The observers give the same values as with the solver called directly; stopped, cancelled and refused runs; two runs of one preparation; an open top.
- Observers that fail in each call, broken reports, reports that are not JSON, two failing observers, an interrupt.
- The memory each observer holds against what it says, byte counts worked out by hand, and the estimate against the measured peak.
- Reviewed by agents that did not write it; their findings are fixed.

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
