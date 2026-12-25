# Notes on issue 2681 (delete this folder before the PR)

## PR 1: branch `feat/nearly-touching-bodies`
Finished, two independent reviews, all tests pass on 4754db1a. No PR is open yet.
To mention in the PR:
- Routes, moduli and volumes are unchanged: 24 own models and 1739 random models of a reviewer.
- 1247 random models with 2763 near pairs: no missed pair, gap at most 0.54 % too large.
- The analysis takes about twice as long on fine meshes with near bodies (9 s to 18 s at 184000
  triangles), because `gap_within_a_body` repeats `find_shells` and `material_surface`.
- A slot in a plate that is too thin to be reported alone gets no text under another body either.

## PR 2: branch `feat/routes-through-gaps`
A gap is named only when the route cannot do without it (cut test in `body_gaps.py`). An earlier
version took any near pair in a zone and was wrong for 47 % of the reported routes.
`route-gap-oracle.txt` is a reviewer's independent check: 6000 random models, 2954 fed routes. It
found no missed gap, no needless gap, and routes and numbers equal to those of PR 1. Two softer
counters are not studied yet: `neck_far_from_place` (98, 83 and a third run not noted; the named
place of a gap is more than 3 voxels from the neck between the same zones) and
`place_zones_differ` (42, 38, 50; the place touches one of the two named zones only, which can come
from how the check rounds the place to voxels).

Checked before the last change of `_crossings`: test_feeding*.py, the feeding zone panel and the
quantity tests of the app. After it: test_feeding_body_gaps.py (15 passed), ruff, mypy.
Missing:
- full tests of all touched packages; screenshots in the real window;
- tests: a neck in solid metal with a contact at the zone border, a thin body without a zone, bodies
  joined only through others, the choices of `kept_apart`, "More gaps on this route", method version;
- docs/cli.md, the part about the comparison of two grids: the new `feeding_gap_on_one_grid`;
- a new comparison of the numbers with PR 1 after the full tests, two independent reviews, the PR.
Limits: `near_bodies` runs twice; the assistant gets the gaps only as message text.

## Repair in geometry (not started, waits for PR 2679)
The turned flange with STL rounding: the "crossing" is at most 5e-6 mm. One step of a 32-bit number
at 100 mm is 7.6e-6 mm; the pierce tolerance is 3.3e-7 mm. A crossing within that step should count
as touching. The limit must follow the size of the coordinates, and a real crossing just above it
must still be reported (tests on both sides, also far from the origin). Use one shared function in
`overlapping_shells` and `triangle_orientation.py`, and compare volume and modulus of the flange
before and after.
