# Solidification follow-up: state on 2026-12-25

Notes for whoever continues #2564, #2617 and the second part of #2569. This branch is not meant to be merged. All materials in the measurements are FICTITIOUS.

## Order of the work

1. `feat/riser-margin`: merge main. #2659 was squashed, so git may show conflicts in files that only #2659 changed; take the side of the branch there and keep what main added since. Compare afterwards: the diff against main must be the diff of `feat/time-per-riser..feat/riser-margin`. Then run the checks of rule 8 and open the PR with `pr-riser-margin.md`.
2. When that is on main: the same for `feat/solidification-observers`, with `pr-observers.md`. It closes #2564 and #2617. `feat/observer-memory` is the same commit and is not needed any more.
3. `docs/freezing-reference-bodies`: bring section 6 over to the layout of #2665: theory in `docs/theory/freezing-reference.md`, results in `docs/measurements/freezing-reference.md`, script in `tools/freezing_reference_study.py`. Do not merge the branch as it is, it uses the old layout.
4. `mrf solidify`: show the time of each body in its table.

`study/feeding-from-simulation` is a study without a PR. Its next steps wait for a decision of partner A.

## Memory of the observers (#2617)

Native step, 2 threads, until all metal was solid, peak of the arrays with `tracemalloc`:

| Casting | Voxels (metal) | Observers | Peak | Estimate up to the last step |
| --- | --- | --- | --- | --- |
| Block 200 x 200 x 100 mm | 516,096 (256,000) | none / regions / Niyama / both | 45.0 / 45.1 / 70.5 / 70.5 MB | 45.6 / 52.5 / 79.0 / 86.0 MB |
| Plate with 25 lumps | 604,800 (162,400) | none / regions / Niyama / both | 48.6 / 48.7 / 75.1 / 75.1 MB | 49.3 / 55.4 / 80.8 / 86.9 MB |
| Block, 4 mm of sand, 4 mm voxels | 73,008 (62,500) | none / regions / Niyama / both | 7.9 / 8.1 / 12.3 / 12.5 MB | 7.5 / 9.2 / 13.7 / 15.4 MB |

- `Niyama` holds most in `finish`: 37 bytes per voxel of the domain and 53 to 55 per metal voxel.
- `LiquidRegions` holds about 20 bytes per voxel of the box around the metal, and hardly moves the peak of the run.
- Not used: `solver bytes per voxel + max(28 bytes per metal voxel, observers)`. It is close to the peak with the native step, but up to 13 % too low in other cases.
- `LiquidRegions` needs more than it says when much metal becomes solid between two labelings, or when the metal is in very many tiny parts. In the review it said 0.50 of its real peak for 8000 single cells and 0.04 for a checkerboard. The second case is not realistic.

`observer_memory.py` is a tidied copy of the script behind the table and has not been run in this form. Run it from the root of the repository on the branch `feat/solidification-observers`.

## Times of the bodies against an exact solution

Bodies in a row on sand, one dimension: late by 1.07, 0.54, 0.24 and 0.08 % at 4, 6, 10 and 20 cells, order 1.5. The full text is on `docs/freezing-reference-bodies`.

## Open points

- #2661 (mrf-app): `test_shortcuts.py` leaves Shift held down, so six tests of `test_main_window_status_message.py` fail when they run after it.
- The review of #2617 did not measure the memory of the process, only that of the arrays.
- `test_program_quantities.py` in `mrf-assistant` leaves out the solidification packages, because no tool reads such results yet. A tool that does must remove that exception.
