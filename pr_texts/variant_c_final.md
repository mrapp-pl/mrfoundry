Refs #2321, #1068, #91

## What changes

The automatic grid of `mrf analyze`, `mrf run` and the app is finer, so that fewer hot spots are missed. A given `--spacing-mm` keeps its grid.

1. **First grid of at least 1 million cells** (`ANALYSIS_GRID_CELLS`), more where a thin wall needs them.
2. **One second grid of up to 50 million cells** (`REFINED_GRID_CELLS`), only when the hot-spot search warns that maxima stay unclear on the first one. The command line, the window and the report say so. If the warning is still there, it stays.
3. **The thinnest wall is estimated until the value settles.** It is right on 431 of 432 invented walls (340 on `main`); the last one has a warning. Solidification runs do not take the finer grids, but with an automatic spacing they use this estimate, so a casting with a thin wall that `main` missed gets a finer grid there too.
4. **The maximum distance is the radius of the largest sphere inside the casting** (#1068). Until now it was the largest value at a voxel center, up to half a voxel diagonal too low.
5. **The convergence check takes the volume from the part of every voxel that is metal** (#91), as the modulus does.

**What a user sees before and after**

| | main | this PR |
|---|---|---|
| `mrf analyze` and `mrf hot-spots`, small casting that gets the second grid | about 2 s, 0.17 GB | 20 to 23 s, 1.6 to 1.8 GB |
| Largest radius of a housing on two grids | 7.885 and 8.449 mm | 8.585 mm on both |
| Wheel with 12 hot spots by design, 4 orientations | 12, 1, 1, 1 | 12 in each |

480 runs of 80 invented castings, whole analysis with hot spots:

| | main | this PR |
|---|---:|---:|
| Wrong number of hot spots | 27 runs (8 castings) | 16 runs (3 castings) |
| Of these without a warning | 11 | 10 |
| Time, sum / median / longest | 6030 / 0.9 / 254 s | 2095 / 1.5 / 86 s |
| Peak memory | 4.75 GB | 2.3 GB |

**Stated plainly:** the misses without a warning hardly fall, 10 instead of 11. They are the small ones now (0.3 to 0.6 mm of prominence); on `main` some have 5 mm. The median run gets slower. 101 runs have a coarser grid than on `main`; all 16 wrong ones are among them, and `main` is wrong in 12 of these 16.

**Largest sphere.** The possible error is stored with every analysis. The search ends at 0.001 voxel or after a fixed amount of work; above 0.05 voxel a warning gives the possible error. None of 105 castings has it. The hot spots keep their value at a voxel center, so the thickest place can show two radii; the user guide says so.

**M0 criterion 5.** For the volume it no longer tests convergence. The summed volume equals that of the surface mesh on every grid, up to rounding, so no error is left that could fall from h to h/2; the row now tests that the volume fractions are right. Where they are not known, both grids count whole voxels again and a warning says so. For overlapping bodies the estimated part of the volume is allowed for. For the radius the criterion tests as before, now against the sphere in the surface mesh. The list of known gaps in `docs/m0-acceptance.md` is empty.

**Costs**

- The limit on the samples of the surface is 40 million instead of 4 million, because the finer grid would otherwise cause its own warning. A thin plate at the limit takes about 45 s more, also with a very fine given spacing. The moduli of the zones changed by at most 0.05 % on the two castings measured; with many narrow zones it can be more.
- `--convergence` exceeds the limit of 100 million cells more seldom than on `main` (28 of the 480 runs instead of 70), and says so.
- If Python runs out of memory in the second pass, the first result stays, with a warning. If the operating system ends the process, there is no result, as before.

**Stored projects** keep their results. Versions: generator 26, modulus 22, distance analysis 7. A stored analysis of distance version 6 gets no note to run again for that, because its distance field is the same. A new analysis can give another grid, another number of hot spots and slightly other values.

**For partner B**

- `mrf-project`: two new optional fields of a stored analysis, `sampled_max_distance_m` (largest value at a voxel center) and `max_distance_error_m` (possible error of the radius). Older files stay valid.
- `mrf-app`: lines and warnings of the Distance field panel and one stage text, with Polish translations; help text of `mrf mesh`. The stage "computing the distance field" includes the search for the sphere (0.04 to 0.9 s, at most 9 s).
- `mrf-report`: "Largest distance", "Voxel spacing source".
- Some tests of `mrf-app` took a coarse automatic grid for granted. Their gaps, slots and pins have other sizes now, or the spacing is given; what they check is the same. One assertion of `test_thin_wall_advice.py` cannot hold any more (a given wall makes the grid 100 times coarser), because both grids have at least 1 million cells.
- mrf-cad, CI and the installer are not touched.

## Step of the plan

**Open question for a human partner, to be answered before this is queued: is this a `feat`?** The second automatic grid and the search for the largest sphere between the voxel centers are new functions, and #1068 was filed as `feat`. But the main effect is fewer wrong hot spots and a more accurate radius and wall, and `docs/LIMITS.md` says that a more accurate number is not a `feat`. If the answer is no, the title changes and the PR takes one of the places for fixes, or a human partner sets `limit-lifted`.

Reason of `docs/LIMITS.md` for the part that is a fix: `main` gives a wrong number of hot spots without a warning, with maxima of up to 5 mm of prominence. This was measured on invented castings. The work was started before the limits.

## How it was tested

- Head 5fd88a842, with `main` 6cbef0c99: `pytest -m "not slow"` 28,004 passed, 79 skipped, 5 expected failures, none failed; `ruff check`, `ruff format --check`, `mypy`, `lint-imports` and the check scripts of `tools/` clean. The slow tests ran only in CI (passed at 79aa64441).
- **Crash on Windows, found by CI at 79aa64441 and fixed in 5fd88a842.** `linprog` of SciPy lets its solver HiGHS start native threads for each thread that calls it. On Windows the process can crash with an access violation when such a thread ends, and the app runs each analysis in a thread of its own. The search now asks for one thread. On `windows-latest`, the two affected test files 3 times each: 3, 1 and 4 access violations before, none after. With SciPy alone, 3,000 short Python threads in each of 4 processes: all 4 died before, none after.

- Comparison on 32 public castings, by another agent on an earlier state (3b070f8e against d622bc25): none is worse than on `main` without a warning. The number of hot spots differs in 8; finer grids confirm the new number in 6, and the other 2 have overlapping bodies, cannot be settled, and warn in both versions. Longest `mrf analyze` 124 s (`main` 122 s), highest memory 4.1 GB (4.0 GB).
- The figures above were measured before the last merges of `main` and were not repeated after them. Data: `docs/measurements/data/thinnest-wall-2026-12-29`, `docs/measurements/largest-sphere.md`.
- One loosened bound: in `test_the_sections_next_to_a_sharp_edge_count_whatever_its_angle` one of 10 cases may be off by 10 % instead of 5 %, because the surface samples now have one fixed order.

## Source of formulas and constants

None from the literature. The cell counts, the work limit and the 0.05 voxel are software parameters, chosen from the measurements. The error bound of the sphere and the bound for the coordinate band, `sqrt(3) * b * A / V`, are own derivations, in the docstrings of `inscribed_radius.py` and `_volume_zero_rtol`.

## Checklist

- [x] Numeric path touched: Rafał agreed as partner A on 2026-12-30 to the automatic grid of up to 50 million cells, the exact radius (#1068), the exact volume (#91), the warning from 0.05 voxel, and tapers of up to 23 degrees counting as walls, knowing the times and memory above
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no tool is added or removed
- [ ] Architectural decision: the amendment of ADR 0015 is written in `mrfoundry-internal` by the main session of partner A

## Left for later

- A thinner blunt end or neck beside a parallel section can be missed without a warning, as on `main`: 7 of 1,111 long tapered bars, 13 of 1,069 other parts.
- One housing keeps 23 hot spots without a warning where grids of 0.14 to 0.17 mm give 25; `main` misses the same two.
- Slits between the facets of a neck and its hole: the warning that the wall estimate is unreliable names 3.62 mm where the wall is 17.5 mm (`main`: 32.7 mm). Grid and modulus are as on `main`; none of the 480 runs has it.
- `error_decreased` in the convergence study can be false although the error fell, when it lies near the allowance for sampled volumes (seen only with a reference that was wrong by 0.1 %).
- A closed gap of 0.05 to 0.2 mm between two bodies sends the grid to the cell limit, as on `main` (#3156). The next PR changes that.

## Written by

Claude (helper session A16, for partner A).

## Review

Agents that did not write the change tried to break each part. What they found and what is fixed: a lack of memory late in the second pass lost the first result; the new warning turned the hot-spot check from "converged" to "not confirmed"; a plate of 1.5 x 1.2 m took 54 s (now 4 s); a false "did not decrease" for models 10 m or more from the origin; a low pin in the finer grid was not named.

Last check, by a fresh agent, of the latest fixes, the adapted tests and the merges with `main` (c934e45fd). Verdict: ready. No wrong number, no lost line; it broke each feature that the adapted tests guard, and the tests failed as they should. One test passed without the allowance it was written for; it fails without it now (ea521bbda). After this check came the merge with `main` 6cbef0c99, without a conflict, and a change of imports only (79aa64441). The fix of the crash had its own review: 138 cases with identical results, not slower. It found a test that often passed without the fix and a warnings filter that could lose warnings of other threads. Both are repaired; nobody has reviewed these repairs. Not checked by it: a real STEP file, a full solidification run, and the window by hand.

---
_Generated by [Claude Code](https://claude.ai/code)_
