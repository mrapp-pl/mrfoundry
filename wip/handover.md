# Cooling area: state of the open branches (2026-12-25)

Notes only. This branch is never merged; delete it when the four branches are on main.

The branches are stacked, in this order. Each one holds the one before it. No PR is open for any of them.

| Issue | Branch | Head | Reviewed | Fast suites of 8 packages |
|---|---|---|---|---|
| #2601 | `fix/shared-curved-surface-area` | e34696321 | twice, ready | all pass |
| none | `perf/cut-surface-once` | a9726ff8c | read, no finding | all pass |
| #2519 part 2 | `fix/cooling-area-self-crossing-2` | 539525777 | ready | all pass |
| #2684 | `fix/copies-less-than-a-micrometer-apart` | 24366d21e | repair not checked again | **2 tests fail** |

All of it was tested without the main of today. #2683 is merged since then.

## Next steps

1. #2601: merge main. A trial merge of 724162c6c conflicts in `docs/user/hot-spots-and-feeding-zones.md`,
   `modulus.py`, `test_modulus_internal_surface.py` and `surface_attribution.py`. Main holds #2683 as one
   squashed commit, the branch holds its original commits (c21a444a4). Compare the whole difference to main
   file by file for lost lines, run the checks again and open the PR with `pr-2601-body.md`.
2. Then the other three, one PR at a time. Merge the branch before into the next one first.
3. Version numbers: `MODULUS_METHOD_VERSION` 10, 11 and 12 for #2601, #2519 and #2684, `ANALYSIS_VERSION` 6
   for #2519. `GENERATOR_VERSION` 19 in #2519 is a placeholder: take the next free one (main has 16; 17 is
   taken by #2679 and 18 by #2571).

## #2684: the two failing tests

`test_modulus_long_facets.py::test_the_contact_of_stacked_cylinders_is_all_internal`, both cases: the internal
area is 0.0025184 m2 instead of 0.0025132 m2 (+0.2 %, the test allows 0.1 %). Two turned cylinders of 720
sections stand on each other, 3 mm voxels.

The suite did not run between the first version of the change and the repair for tilted copies, so it is not
known which of them causes it. Suspected, not checked: the repair raised the limit in `second_copy` from about
1 to 10 contact offsets, and slivers of the side next to the contact now count as a second copy. The test is
right and must not be loosened.

The repair itself: before it, two copies tilted by a hair both counted, up to 1.71 times the area. The second
check by its reviewer was cut off. Open question for it: does the wider limit (1e-5 of the diagonal of the
model) drop surface that should count, at thin plates, narrow gaps, small steps or faces at a small angle?

Two boxes of 60 x 50 x 30 mm shifted by less than a micrometer: 126.0 cm2 for every shift in the issue
(`nearly_equal_boxes.py`).

## #2519 part 2: wording to improve before the PR

- `self_crossing.py:464`: the comment says that the volume overflows. The volume times length does so first.
- `troubleshooting.md:275`: "then" can be read as only for cavities. Write "For such a body, the volume ...".
- `troubleshooting.md:277`: say that the times are examples from one computer.

Known to be still wrong, for the PR text: a body turned inside out; a cavity exactly where the parts cross is
filled with metal; up to about 6 % in the modulus on a coarse grid, as the volume is counted in voxels; one
deflection for all metal bodies of the solidification domain; the time below.

Accuracy: at most 0.24 % area error over 57 parts of the reviewer against an exact union. No false alarm on 399
sound thin STEP parts.

## Times

Whole analysis with feeding zones (`time_whole_analysis.py`). Rough: other programs ran at the same time.

| Model | Main | #2601 | Cut once | Modulus |
|---|---:|---:|---:|---:|
| 2 balls in one place, 71,000 triangles | 45 s | 135 s | 41 s | 9.96 mm |
| 6 balls in one place, 24,000 | 102 s | 271 s | 103 s | 9.95 mm |
| 50 sunk risers, 9,600 | 9.0 s | 9.8 s | 7.2 s | 16.70 mm |

Bodies that cross themselves take much longer since #2519 part 2: the table and the slow steps are in #2711.

`perf/cut-surface-once` keeps the cut surface per mesh in a weak dictionary. Limit for its PR text: a model of
several separate bodies is cut again for the feeding zones. #2695 is about the slow cutting itself.

## #2553 step 2

`feat/analysis-symmetry-planes`, c3292e216, waits for partner A's answer about storing the planes. When it goes
on, `mirrored_model.py:145` must carry `reader_linear_deflection_m`, with a test of a body that crosses itself
and is cut at a symmetry plane (needed by #2519).
