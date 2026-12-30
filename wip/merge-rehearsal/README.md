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
| 2 | #3046 `fix/interface-area-with-contact-gaps` | d61aab8e, later 14823913 | none, later 2 files | `FEEDING_METHOD_VERSION` 5 to **6** (done in 14823913) |
| 3 | #1070 `fix/volume-of-overlapping-bodies` | b2770090 | 2 files | `MODULUS_METHOD_VERSION` to **20** (not done yet) |
| 4 | #2528 `feat/far-surface-to-nearest-region` | 0967c14d | 9 files | `MODULUS_METHOD_VERSION` to **21** (not done yet) |
| 5 | #3204 `feat/one-warning-per-thin-neck` | 57054551 | none | `FEEDING_METHOD_VERSION` to **7** (the branch says 6, **git shows no conflict**) |
| 6 | `feat/variant-c-with-m0` | 4751a052, later 0d192f73 (same conflicts) | 2 test files | `ANALYSIS_VERSION` 6 to 7, `GENERATOR_VERSION` 24 to 26 (done; 25 is not used) |
| 7 | `feat/gap-between-bodies-asks-for-no-finer-grid` | 2f660b4e, later af3664f8 | none | `GENERATOR_VERSION` to 27 (done) |
| 8 | `feat/true-metal-in-surface-cells` | a6cd0f38, later 1245fe0b (same conflicts) | 5 files | `SOLVER_VERSION` 4 to 6 (done: two steps, #2408 and the longer time steps) |

If the order changes, the numbers 19 to 21 follow the order of merging. Each needs its sentence in the
docstring of `MODULUS_METHOD_VERSION` and the number in
`packages/mrf-analysis/tests/test_modulus_internal_surface.py` (`test_the_internal_area_is_recorded`).

## What to do in each step

**Step 2 (#3046), head 14823913.** It came after the rehearsal: the warnings about feeding across a gap now say
when the modulus takes that gap for contact. It was merged onto the end state; the solutions are in
`step-2-later.diff`, all of them "keep both".

- With `main` (#3210): `near_bodies.py` and `generate.py`. `near_bodies_warning` gets both new parameters,
  `gap_spacing_possible` and `contact_gap_m`.
- With step 4 (#2528): the imports of `test_feeding_zone_panel.py`.
- #3204 has to raise `FEEDING_METHOD_VERSION` to 7. Both branches write 6, so git merges them silently.

**#3269 (issue #3253), head 4ef60ae3, and `main` at its base.** It is meant to go into `main` before step 1. It was
merged onto the end state; the solutions are in `pr-3269.diff`. The conflicts that a branch gets from it:

- #3046: `near_bodies.py` (docstring of `near_bodies_warning`: both additions stay) and the imports of
  `test_near_bodies.py`. The two conflicts with #3210 (above) come as well. In `generate.py` the call gets
  `gap_spacing_possible` with the new `diagonal=...` and `contact_gap_m`.
- Gap rule (step 7): `docs/user/troubleshooting.md`. The new line wrap and the paragraph of the gap rule both stay.
- Every branch that touches the list of warnings in `docs/desktop-app.md` (#1070, #2528, #3204, variant C, gap rule)
  has a conflict there with #3244, which is in `main` already, with or without #3269. The three warnings of #3244 stay.
  From #1070 on, "for example because the model is drawn as several bodies" is replaced by the text of #1070.
- `feat/true-metal-in-surface-cells` at 1a0ff78e has a conflict with `main` in `workflow/solidification.py`, not
  caused by #3269 and not solved here.

On the end state with #3269: ruff and mypy pass, and 336 tests (near bodies, cell limit, docs tests of the app). The
full suite was not repeated.

**Step 3 (#1070).** `closed_gaps.py`, module docstring: the paragraph about the recorded error of a STEP import
(#2673) and the new accuracy figures (#1070) both stay. `feeding_zone_rows.py`: one import with all four names.

**Step 4 (#2528).** Nearly everything is "keep both": gaps that count as contact (#2673) and walls that the
grid does not resolve (#2528) each add a quantity, a field of `ZoneRow` and a case of the same tests. Not a
plain union:

- `workflow/hot_spots.py`: the two `with_one_for_all(...)` calls are nested, not listed one after the other.
  Listed one after the other, each call lets the warnings of the other kind through, so the single warnings
  would stay beside the one that stands for all of them.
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

## Smoke run: three invented castings, `main` against the end state

`import`, `analyze`, `hot-spots --riser-zone 1` and `solidify` (3 mm voxels, the invented materials of
`docs/user/solidification-example.md`). There is no command `mrf risers` in `main` yet.

| Casting | Result | `main` | end | Brought by |
|---|---|---|---|---|
| neck of 35 mm radius in its hole, STEP, two bodies | modulus | 11.41 mm | 13.75 mm | #2673 |
| | volume | counted | exact | #1070 |
| | warnings of `hot-spots` | 14 | 10 | #2673, #1070, #3204, variant C |
| | solid after | 388.4 s | 390.8 s | step 8 |
| chain of blocks, thin fin, block 0.2 mm above, STEP | modulus | 5.659 mm | 5.893 mm | #2673 |
| | warnings of `hot-spots` | 11 | 10 | #3204, #2673, variant C |
| | solid after | 113.0 s | 113.1 s | step 8 |
| two crossing bodies turned out of the grid, STL | voxel spacing | 6.2 to 6.9 mm | 0.92 mm | variant C |
| | volume | 288.7 cm3, counted | 284.4 cm3, exact | #1070, variant C |
| | modulus | 9.366 mm | 9.229 mm | #1070, variant C |
| | maximum distance | 20.16 mm | 21.95 mm | variant C |
| | solid after | 185.0 s | 192.4 s | step 8 (voxel faces had 1.24 times the surface) |

"Brought by" follows from what the steps change. Only the wall estimate below was traced by running a single
branch.

Two results to look at:

1. **A real gap can count as contact (#2673).** The recorded error of the facets of the chain is 0.26 mm, so
   the real gap of 0.2 mm below the loose block counts as contact. The modulus of that block rises from 5.25 to
   6.18 mm. A warning gives both values. But the same output says that the grid keeps the two bodies apart and
   that they do not feed each other, and the line `separate bodies: 2` and the warning of `solidify` about two
   separate bodies are gone.
2. **Wall estimate of the neck (step 6).** The warning about the unreliable estimate says 3.62 mm instead of
   32.7 mm. The casting has no wall of 3.6 mm. `fix/wall-at-the-end-of-a-taper` alone (25f2f7c6) gives the same.
   The result line says "not determined" in both cases.
   A16 repeated it: the final heads give the same, and it is now in the documented limits.

## Full suite

Not-slow tests on the end state with the heads of the table: 26,390 passed, 2 failed. Both failures came from the
rehearsal itself, not from a step: commits were made during the run. One was a sentence of the example page that
was only corrected then, the other compares the recorded commit of two analyses. Both tests pass now. Ruff, mypy,
lint-imports and the `tools/check_*.py` scripts pass.

An earlier run with a6cd0f38 replaced by 8212ce55 had 8 failures, both groups from step 8:

- 4 of the example page (see step 8 above; 6 with a6cd0f38).
- 4 in `test_warning_quantities.py`: the new warnings had no text in the app. a6cd0f38 has them.

Added after the full suite, both without a conflict: the newer head e9d65508 of step 8 and `main` at 143f1579.
On that state only the parts they touch were tested (solidification, warnings and translations of the app, `mrf-solid`,
`mrf-report`, the domain and metal contents tests of `mrf-mesh`, the studies and the demo in `tools`): 3,787 passed,
none failed. The smoke run was made with a6cd0f38.

The heads marked "later" came after this suite. They merge onto the end state as the table says; the full suite was
not run again on the merged state with them.
