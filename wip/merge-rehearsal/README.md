# Rehearsal of the merge order, 2026-12-30

Working notes, not for `main`. Every step was merged on top of the one before it, starting from `main` at
50c68126; 3cb076ea (#3189) was added at the end without a conflict. The merges exist only locally.

`step-N.diff` shows how the conflicts of a step were solved (`git show --remerge-diff`): `-` lines are the
conflict as git leaves it, `+` lines are the solution. PRs are squashed, so `main` will not contain the commits
of the earlier branches. Merge `main` into the next branch then: git can show more conflicts than listed here,
because it sees the same change on both sides. The result has to be the same.

| Step | Branch | Head | Conflicts | Version to raise in this PR |
|---|---|---|---|---|
| 1 | #2673 `fix/thin-slits-as-contact` | 6b659b5d | none | `MODULUS_METHOD_VERSION` 18 to **19** (not done yet) |
| 2 | #3046 `fix/interface-area-with-contact-gaps` | d61aab8e | none | none |
| 3 | #1070 `fix/volume-of-overlapping-bodies` | b2770090 | 2 files | `MODULUS_METHOD_VERSION` to **20** (not done yet) |
| 4 | #2528 `feat/far-surface-to-nearest-region` | 0967c14d | 9 files | `MODULUS_METHOD_VERSION` to **21** (not done yet) |
| 5 | #3204 `feat/one-warning-per-thin-neck` | 57054551 | none | `FEEDING_METHOD_VERSION` 5 to 6 (done) |
| 6 | `feat/variant-c-with-m0` | 4751a052 | 2 test files | `ANALYSIS_VERSION` 6 to 7, `GENERATOR_VERSION` 24 to 26 (done; 25 is not used) |
| 7 | `feat/gap-between-bodies-asks-for-no-finer-grid` | 2f660b4e | none | `GENERATOR_VERSION` to 27 (done) |
| 8 | `feat/true-metal-in-surface-cells` | a6cd0f38 | 5 files | `SOLVER_VERSION` 4 to 6 (done: two steps, #2408 and the longer time steps) |

If the order changes, the numbers 19 to 21 follow the order of merging. Each needs its sentence in the
docstring of `MODULUS_METHOD_VERSION` and the number in
`packages/mrf-analysis/tests/test_modulus_internal_surface.py` (`test_the_internal_area_is_recorded`).

## What to do in each step

**Step 3 (#1070).** `closed_gaps.py`, module docstring: the paragraph about the recorded error of a STEP import
(#2673) and the new accuracy figures (#1070) both stay. `feeding_zone_rows.py`: one import with all four names.

**Step 4 (#2528).** Nearly everything is "keep both": gaps that count as contact (#2673) and walls that the
grid does not resolve (#2528) each add a quantity, a field of `ZoneRow` and a case of the same tests. Not a
plain union:

- `workflow/hot_spots.py`: the two `with_one_for_all(...)` calls are nested, not listed one after the other.
  Listed one after the other, every warning of a zone would come twice.
- `cli_hot_spots.py`: the order in a `zone` line is `M`, `M with the gaps`, `M thick part`, `M for a riser`.
- `docs/cli.md` and `docs/user/hot-spots-and-feeding-zones.md`: one sentence that names both warnings.

**Step 6 (variant C).** `test_hot_spots_workflow.py`: variant C makes the default grid of the overlapping
bodies exact, and #1070 samples them on a grid that is not. Both tests stay; that of #1070 now gives the spacing
of 3.75 mm. `test_self_crossing_casting.py`: both imports, sorted.

**Step 7 (gap rule).** No conflict with the head of 08:02 UTC. The head before it (31a25d61) had four, and one
error that only mypy found (`narrow_place`, renamed in `main` by #3187).

**Step 8 (true metal contents).**

- `docs/solidification-workflow.md`, `docs/user/solidification.md`: the text of #2408 replaces the old one about
  the staircase. The remark on STL bodies that touch on a round face (#3046) stays, reworded for the new warning.
- `material_domain.py`: both new fields of `MetalInterface`.
- `test_material_domain.py`: the test of #3046 that compared the old ratio with 1 now asks for no warning with
  the recorded error and for one without it. #2408 leaves the slits out of its factors, but its warning divides
  by the whole surface. So without #3046 it would be false for a neck of a STEP file.
- **`docs/user/solidification-example.md` has to change in the PR of the longer time steps**
  (`feat/solver-two-step-lengths`, 76c5c2cd). `main` has a test that compares this page with the output, and six
  tests of `test_docs_solidification_example_page.py` fail without it. Only last digits change: 169.5 s to
  169.4 s, 2.512 to 2.511 min, 2.754 to 2.753 min, 2.464 to 2.463 min, and 4.3 s to 4.2 s in the sentence about
  the two runs. #2408 alone (7084c4b5) passes.
