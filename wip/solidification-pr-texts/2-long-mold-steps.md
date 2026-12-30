## What changes

The solver now takes one long time step in the sand away from the metal in place of several short ones. Sand allows steps many times as long as metal, and most cells are sand.

- The run takes its short steps only in a box around the metal and every cell that needs them, such as a chill. The heat that leaves the box enters the sand around it, so the heat balance closes as before.
- It is on by default. `RunSettings(long_mold_steps=False)` turns it off.
- The solver version goes from 5 to 6, because the times change slightly.

**What it gives:** a run took 1.9 to 3.1 times less time with one thread and 1.4 to 2.1 times less with four, with 40 mm of sand.

**What it costs in accuracy:** the metal freezes slightly too early. In 14 cases (blocks, plates, chills, cores, risers) the last and the mean time changed by less than 0.06 %. The worst case found is 0.34 %: a thin plate of a well-conducting alloy in little sand that warms through. This is measured; no bound for every casting is known.

Page: `docs/measurements/long-mold-steps.md`.

It builds on #3312 (merged).

Partner A agreed on 2026-12-30, passed on by the main agent.

**For partner B:** nothing changes in the app. The estimate of the time and memory of a run counts the long steps.

## How it was tested

- `test_long_steps.py` holds the change of the times against equal steps for six kinds of castings.
- NumPy step and native step give the same bits, with any number of threads.
- Heat balance, output times within a long step, a stop by the caller, thermocouples in the sand and open sides.
- **One study now turns the long steps off.** `test_both_programs_agree_on_the_same_cells` compares two programs that take the same equal steps on the same cells. Long steps would measure something else there, so `tools/solid_convergence_study.py` switches them off. The test and its tolerance are unchanged, and `test_long_steps.py` holds the bound of the long steps themselves.
- All checks and all tests that are not marked slow, mrf-cad included: 26,485 passed, 0 failed, on the head of this PR (d89735a7, with main at fbc4e65b).

## Source of formulas and constants

None from literature. The balance of a long step follows from the heat that passes the sides of the box. `LONG_STEP_TIME_SHARE`, `MIN_WORK_SAVED`, `MAX_RATIO` and `BOX_MARGIN_CELLS` are numerical parameters, explained where they are defined. All materials are fictitious.

## Checklist

- [x] Numeric path touched: solidification times get shorter, by less than 0.06 % in most cases and 0.34 % in the worst one found; partner A agreed
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no
- [x] Architectural decision: ADR 0014, amendment

## Written by

Claude (agent of partner A).

## Review

By an agent that did not write the change. No fault in the step limit, the heat balance, the choice of the box or the native step: over 10,000 random problems at the full step limit, none with a temperature out of range, and over 41,000 comparisons of the native step with NumPy without a differing bit. Findings, all fixed: the page claimed "less than 0.06 %" for all castings, but thin plates reach 0.34 %; two parts of the code had no test that would notice a fault. Named on the page: the share of the heat through a cooled side comes out slightly low, so a run just at the limit of that warning can lose it. 

The main agent of partner A read the package sources and the docs pages as well (not the tests, and without running anything) and found no defect. Checked by hand: the two states and the even or odd end of a long step, a stop by the caller and output times inside one, the heat sums near and around the box, far thermocouples, the step limit of the cells around, the signs and the zeroed faces at the six sides in NumPy and in the core, block boundaries along x, rows below the box in the outer faces, and the trial estimate.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2YgWACVzmJKVqWnor
