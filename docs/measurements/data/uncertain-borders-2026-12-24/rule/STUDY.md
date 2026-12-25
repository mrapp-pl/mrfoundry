# Study for issue #2557: when does a zone volume depend on the pose?

## 1. Definitions (written 2026-12-24T23:40:53Z, before any rule)
- Poses: the 5 of the issue, for the issue castings. For the invented set: those 5 plus 5 random ones (fixed seed 2557).
- S = (largest - smallest) / median of a zone's volume over the poses. **Unstable**: S >= 10 % (the module's own limit
  UNDECIDED_VOLUME_FRACTION). **Stable**: S <= 5 % (half of it). Between: **neither**, counts for nothing.
- Zones are matched by core centroid (rotated back) and radius, with an optimal assignment to the first pose.
  A casting whose number of hot spots differs between poses, or with a match farther than 15 % of its
  bounding diagonal, is "hot spots vary": listed apart. Castings with one hot spot are left out.
- One decision = one zone in one pose (one run on one grid). Unstable zone: caught when it warns; a zone is "caught in
  every pose" only if all its runs warn. Stable zone: every warning is a false alarm.
- (2026-12-24T23:44:31Z, still before any rule, after a first look at the calibration set) Correction of the matching: a hub and its
  rim have the same centroid and radius, so the distance of the peak from the centroid counts as well. Seen also: part of S is the
  voxelization of a bar in an aligned pose (volume of the whole casting off by several %), not the border. S stays the
  main measure; S of volumes scaled to the true casting volume ("norm") is given beside it.
## 2. Mechanism (measured on issue + calibration castings, 2026-12-24T23:45:25Z)
_split_at_narrowest_stretch divides by nearness only voxels with value >= the lowest pass of the step; what is lower follows
steepest ascent. A pass is the best value along the best lane. On a bar the ridge is one line, so all of it is above the pass. On
a plate or wall the ridge is a surface: in a tilted pose most of it reads a little below the pass (sampling error up to
half a diagonal) and goes by grid noise. Dividing down to pass - 0.5 diagonals ("fix") makes 21 of 26 unstable calibration
zones stable. The basin graph (undecided metal) does not see this decision at all.
Candidates: A = share of a zone that changes sides when the split is repeated with that floor (same field, same grid).
B = the border crosses a wall: ridge band of the contact longer than a multiple of the diagonal; score = metal draining to that stretch.
- (2026-12-24T23:51:15Z) Calibration only: "above", "tol" variants and metal at stake do not separate (stake: 400 % on stable cranks,
  336 % on the gear). A is <= 8 % on nearly all stable zones, but 0 in poses along the axes: the ridge error is absent there.
  Band length: bars <= 5, cranks 6-15, pipes 19-26 (stable), unstable plates and trays 14-118.
  Candidate D: subtract from the field the error a tilted flat ridge would have on this grid, a triangle wave of 0 to h/2
  along a fixed direction, and run the partition again on the same grid. Score: largest relative change of the zone volume.
## 3. Rule, frozen 2026-12-25T00:02:43Z, before any held-out result was computed
A zone warns when at least one holds:
 (W) one of its borders crosses a wall: in a connected contact with another zone, the voxels within half a voxel diagonal of the pass
     (its highest min(d_u, d_v)) reach over more than 6 wall thicknesses (2 x pass);
 (A) more than 10 % of its volume (lost plus gained) changes sides when the split of the same field divides every step down to
     half a voxel diagonal below its lowest pass.
6 is our choice from the calibration set (pipes up to 5.9, trays mostly from 6), not derived. 10 % is UNDECIDED_VOLUME_FRACTION;
half a diagonal is the error of the field.
Calibration, by S: see raw/judge_cal.txt. Known misses there: 5 zones (cross1 x2, tee2, ribbed2 x2); the first three are mostly voxelization.
Claims for the held-out set ("the rule holds" = all three): at least 80 % of the runs of unstable zones warn; at most 5 % of the
runs of stable zones warn; no warning on a stable zone whose castings are only bars and blocks (bar, taper, step, ell, cross, twobars).
Compared, not part of the rule: the present warning, D, and the volumes after the "fix" (dividing down to half a diagonal below).
Not reproduced: the jump of the issue's crank pins (153 against 205); my rebuilt cranks vary by at most 8.4 %.
## 4. Held-out result (2026-12-25T00:11:31Z), run once, frozen rule: IT DOES NOT HOLD
22 castings, 56 zones, 10 poses each (raw/judge_held.txt, raw/truth_held.txt, raw/walls_held.txt, raw/cand_held.txt).
- Unstable zones 19: warned in every pose 11; runs 137 of 190 (72 %). Claim 80 %: FAILED.
- Stable zones 22: silent in every pose 16; false alarms 28 of 220 runs (12.7 %). Claim 5 %: FAILED.
- Bars and blocks: no warning on a stable zone. Claim held.
- Neither 15: 10 of 150 runs warned.
- Missed: ribbed0, ribbed1 (0 of 40 runs), step2 zone 1 (0 of 10; mostly voxelization), single poses of bracket0 and plate1.
- False: wideplate0, wideplate1, pipe2 (wide borders whose effects do not move the volume).
W > 4 or D would do better on some counts here; that is hindsight, not a result. No second rule was made. Nothing committed.
## 5. By-product: divide each step down to half a diagonal below its lowest pass (registered in section 3 as a comparison)
Unstable zones: 26 -> 6 of 114 (issue + calibration), 19 -> 1 of 56 (held-out). Largest S held-out 72.7 % -> 12.5 %.
Worse by more than 2 points: 5 zones of calibration (ribbed2, shaft2), none held-out. See raw/fixdiff.txt.
