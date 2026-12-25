# How the implicit step could enter the solver

A design, not a decision. It needs an ADR, because it adds a second time scheme with other errors
beside that of ADR 0014. The numbers are on the [page on the implicit step](implicit-step.md). The
explicit native step stays the reference and the default.

## What changes for a run

The explicit step has one length for the whole run, below a limit that comes from the grid. The
implicit step has none, so its length follows the freezing and the solver must ask for it at every
step.

| Contract today | With implicit steps |
|---|---|
| `UpdateStep.advance(old, new, time_step_s)`; the caller keeps the step within the limit | The same call. But the two-step formula needs the state before `old`: it finds it in `new`, which the solver's two swapped states happen to hold. That must become part of the contract, or cost 16 bytes per cell for a copy. |
| `_time_step` and `_Run._spans`: one length, from the safety factor | A step policy: next length from the time, the heat still to give and the last length |
| `RunSettings.safety_factor`, `time_step_s` | A choice of scheme with its own settings; the two old ones are refused together with it |
| `TimeStep` record: one length, `step_count` | Also the shortest and longest step, cycles, largest residual |
| Output between two steps: enthalpy on a straight line, read through the tables | The enthalpy may lie outside its table by up to the tolerance, and `enthalpy.py` raises a `ValueError`. The state needs a stated allowance. |
| `LiquidRegions(every_steps=n)` | Steps are long, so `every_steps` must be 1 |
| Results file | No new array. The provenance gets the scheme and its settings; readers of `time_step_s` must accept a range. |
| Estimate of the workflow (time from trial steps times their number) | Does not hold: neither the number of steps nor the cycles are known before. It needs an own estimate. |
| Cancelling and progress, once per step | Work, but a step takes seconds on a large grid. |

## Settings and their reasons

| Setting | Value | Reason |
|---|---|---|
| Step over the time since pouring | 5 % | The time error of the cell times |
| Step over the time the latent heat left would last | 1 % | Niyama and the order of the last zones; 3 % was not good enough |
| First step | a quarter of the explicit limit, at most 0.05 s | The same error on every grid |
| Residual allowed | 1 K, over the sensible capacity | 0.1 K changed no result that was looked at |
| Cycles allowed | 200, then an error | A step that was not solved must never pass silently |

These are numerical settings, not material data. They would still live in one place with these
reasons and the range they were tried in, as rule 2 asks.

## Warnings and errors

- Error when a step is not solved within the cycles. No fallback to a looser tolerance.
- Warning when a step had to be taken again with the first-order formula.
- Warning when fewer than the tried number of cells per wall, or a freezing range narrower than
  tried, meets the implicit scheme (rule 11).

## Pull requests, in this order

Each one is useful or harmless alone, and each one keeps the explicit results bit for bit.

1. **Step policy.** `_spans` asks a policy; the only one is today's. The bits do not change.
2. **States with an allowance.** Reading a state accepts and records an excess over the table up to
   a given limit. It is zero for the explicit step.
3. **Reference in NumPy.** The implicit step on small grids, slow and readable, solved to rounding.
   Tests: balance, exact half space, maximum principle of the first-order formula.
4. **Native kernel** behind the interface of #2662, against the reference of 3. Tests: true residual
   of every step, the same bits for any number of threads, copper beside sand and sleeve, mirror
   images, one-cell layers.
5. **The choice in the settings**, provenance, warnings, documentation. Off by default. Tests:
   output times, a run past the end of freezing, isolated regions, a failed step.
6. **Workflow and app:** estimate of time and memory, progress. This touches files of other sessions.

Code: the prototype has about 850 lines of C++ and 600 of Python. About 150 lines of C++ are variants
that would go (steps along lines, trapezoidal rule, conductivity renewed in every cycle).

## Not decided here

- Whether two schemes with slightly different numbers are acceptable in one product, and which one a
  user gets by default on which grid.
- The accuracy that is asked of Niyama: the implicit step moves its tail more than the explicit one.
- Checkpoints. The solver has none today. An implicit run would have to store two states, not one.
