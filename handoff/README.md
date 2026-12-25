# Hand-over of the mesh and geometry work, 2026-12-25

Working notes, not for merging. The scripts are measurement scripts, not checked code; `SCRATCH`, `WORKTREES` and `REPO` stand for local folders. All models in them are fictitious.

## 1. #2520, PR #2679 (branch `fix/orient-shells`, e2e25063)

Reviewed, CI green on its head, not merged. It left the merge queue at 09:27Z because a check failed in the queue; the cause has not been looked at. No conflict with `main` at 10:38Z.

## 2. #2571 (branch `wip/spacing-unknown-orientation`, 8efa1557)

Finished and reviewed twice; the last commit only corrects one quote in the docs. No PR yet.

- Next: after #2679 is on `main`, merge `main`, repeat the checks, open the PR with `pr-2571-draft.md` (replace the line `CHECKS`).
- A trial merge with #2679 and #2666 is `wip/spacing-merge-trial` (56a1335a). Conflicts: `docs/user/troubleshooting.md` (keep both bullets), `test_shells.py` (keep both tests), the import in `generate.py`. `resolve_2571_conflicts.py` solves them.
- On that trial: static checks pass; geometry 526, mesh 1830, workflow 848 passed. The docs quote that failed there is corrected in 8efa1557.
- #2618 (`fix/hidden-section-order`) conflicts in `field_panel.py`.
- `GENERATOR_VERSION` 18; #2679 takes 17. Later changes take the next free number.

## 3. #2673, warning about the cooling area in closed gaps (branch `wip/closed-gap-cooling-area-2`, 736d8007)

Stands on e3469632 of `fix/shared-curved-surface-area` (#2601). 211 tests of the touched places pass. Reviewed: **changes needed**, none made yet.

1. "Up to about X mm" is false when the voxels are finer than the slits. Neck of 35 mm radius, STL with 16 facets, 0.22 mm voxels: shown -17.7 %, second value still -12.7 %. With 8 facets there is no warning. A cylinder that touches a plate along a line: second value +9.8 % at 5 mm. Decided: say only that without the area in these gaps the modulus is X mm; no "up to", no promise of accuracy, no general statement that a finer spacing never helps.
2. A contact and a real gap in one model: 10.55 and 13.35 mm, the truth is 11.38 mm. The text must allow for a mix.
3. Feeding zones get no warning. A block with such a neck on a thin web to a large plate: 10.84 instead of 12.96 mm for the zone, share of the casting 0.8 %, so no warning at all. Find out what a warning per zone costs; otherwise file an issue.
4. `closed_gap_area_m2` computes `material_surface` again: 33 of 103 s for a ball in a cavity. Reuse the surface.
5. Tests miss: width = voxel diagonal, any closed gap joins all pairs, unordered pairs, the old CLI hint.
6. The report prints the second modulus as if it were outside a valid range.

What holds: contacts at 5 to 1.25 mm within 1 %; real gaps of 0.3 to 2 mm: the shown modulus is right within 0.2 %.

Treating thin gaps of a STEP import as contact is a question for partner A; the measurements are in #2673.

## 4. #2673, automatic spacing at slits (branch `wip/spacing-unresolvable-gaps`, de4cd9bd)

Based on #2571. 108e9af1 is the reviewed state: **changes needed**. de4cd9bd is an unfinished answer to the review, not tested; it may not even run.

1. Thin walls get lost without a warning that names them: in 100 necks with a small fin, rib or bridge the old search finds the feature in 65, the new one in 35. In 10 of the 30 lost cases the same model without the slit finds it.
2. With one box whose triangles are turned (unknown orientation) a 10 µm gap becomes an empty layer: modulus 7.58 instead of 8.33 mm. The original form of the test `test_faces_that_nearly_touch...` shows it and has to come back.
3. With an unknown orientation and an oblique neck the search takes 8 to 13 s instead of 2.5 to 3.3 s.
4. 130 gap models whose grid stays the same take 83 s instead of 42 s.
5. Six deliberate faults pass the tests: stop without `enough`, without `sections_known`, with sections unresolved; no opposite-face test; width count > 0; sequence ratio 1.5.

Decided: stop early only if no hidden ridge is open; with an unknown orientation keep the old search. If too little gain is left, drop the change. Gain of the reviewed state: neck of 20 mm radius 99.9 million cells and 62 s before, 5.8 thousand and 1.0 s after.

It edits the same texts about `unresolved_gap_fraction` as item 3.

## 5. Warning about necks with few voxels (branch `wip/neck-resolution-warning`, 22bcc518)

Waits for a decision of partner A on the limit (6 voxels is provisional). The last commit has no independent review. It conflicts with `main` in `hot_spots.py`, `cli_hot_spots.py` and `docs/user/hot-spots-and-feeding-zones.md`.

## 6. Decisions that are open

#2480, #2526, #2621 (prototype: `ridge-2621.patch`), the limit in item 5, and thin gaps as contact (#2673). #2660 is a low-priority follow-up.
