# Spurious hot-spot prominence on rotated L, T and X joints

Measurement for issue #984. It extends the threshold measurement of `mrfoundry.analysis.hot_spots` (module docstring,
"Threshold": 120 cylinders, spheres and plates, worst spurious prominence 0.78 voxel edges, 0.45 of the default
threshold; the issue also counts an independent repeat on 240 more solids, not in this repo, with the same worst value)
to plate joints tilted against the grid. It checks whether the lower limit of the unresolved-maximum warning,
`UNRESOLVED_PROMINENCE_FRACTION` (since issue #1069 `BARE_GRID_UNRESOLVED_PROMINENCE_FRACTION`) = 0.5 of the threshold,
stays above every spurious maximum. **This page only reports numbers. No threshold, constant or source file was changed.** Whether 0.5 stays is a decision for ADR 0011.

## Method

- Test: `packages/mrf-analysis/tests/test_hot_spot_joint_prominence.py::test_spurious_prominence_on_rotated_joints`
  (slow). Raw output: [`output.txt`](data/hot-spot-joint-prominence-2026-12-15/output.txt) (one row per case).
- Solids (fictitious): the L, T and X sections of `mrfoundry.geometry.t0` (same boxes, same frame), plate thickness
  `t` of 4, 5.5, 7, 9.5, 12 and 16 voxels; L legs `4 t`, T flange `6 t` and web `3 t`, X span `6 t`, depth `3 t`.
- Rotations: 18 per joint and thickness, extrinsic x, y, z angles: (1, 2, 0), (5, 3, 0), (0, 0, 45), (33, -12, 7),
  (10, 20, 30), (45, 35.26, 0) degrees and 12 uniformly random rotations (seed 984). Three random grid offsets per
  rotation, uniform in `[-0.5, 0.5)` voxels on each axis (one voxel period). 3 x 6 x 18 x 3 = 972 cases.
- Voxel mask: a voxel is inside when its center is inside the solid, as in the grid generator and in the 120-solid
  measurement (a center on a face counts by the generator's half-open `[min, max)` rule); cubic voxels of 2 mm. Field:
  `distance_field_m`. Analysis: `find_hot_spots` with `min_prominence_m = 0` (every regional maximum) and with the
  default threshold (one voxel diagonal, `sqrt(3) h`).
- Every case is one body whose exact distance field has one regional maximum (the flat ridge of the largest inscribed
  spheres along the junction line; the mid-planes of the plates drain into it), so every maximum with a prominence is
  spurious. The worst prominence is reported in voxel edges `h` and in units of the default threshold, as in the
  120-solid measurement. "Where" is the distance of the reported position of that maximum from the junction line, in
  units of `t`, and its depth along the joint as a fraction of the depth.
- Limits: the grids are cubic and placed at a random sub-voxel offset. The sweep does not cover the layout of the
  default grid generator (bounding-box faces on voxel faces, so the spacing can differ slightly between the axes); see
  the production check under "Result". The values hold for the field of a bare voxel grid (c0, the
  distance to the nearest outside voxel center; hot-spot method version 3). Since issue #1067 a generated grid gives the
  exact distance to the surface instead, whose spurious prominence is at most half a voxel diagonal (module
  docstring of `mrfoundry.analysis.hot_spots`, "Threshold"); issue #1069 made that the default threshold on that field.
- Cost: 200 s for the whole sweep under `prlimit --as=5000000000`; the largest grid has 2.6e6 cells; that case alone,
  in its own process, had a peak RSS of 281 MiB. Machine: Linux container, 4 CPU, Python 3.13.18, NumPy 2.5.5,
  SciPy 1.18.1, `origin/main` at fd248559 plus the new test module. A rerun after the review changes to the test
  module (half-open mask rule, SciPy `rng=` keyword) gave the same 977 table lines.

## Result

Worst spurious prominence per joint and thickness, in voxel edges (and in units of the default threshold):

| t [voxels] | L | T | X |
| ---: | ---: | ---: | ---: |
| 4 | 0.592 (0.342) | 0.592 (0.342) | 0.551 (0.318) |
| 5.5 | 0.606 (0.350) | 0.425 (0.245) | 0.730 (0.422) |
| 7 | 0.838 (0.484) | 0.838 (0.484) | 0.838 (0.484) |
| 9.5 | 0.548 (0.317) | 0.659 (0.380) | 0.668 (0.386) |
| 12 | 0.659 (0.380) | **0.921 (0.532)** | **0.870 (0.502)** |
| 16 | 0.680 (0.393) | 0.675 (0.390) | **0.955 (0.551)** |

- **Worst value on these joints: 0.955 voxel edges, 0.551 of the default threshold**, on the X joint of `t` = 16 voxels
  rotated by (83.6, 45.6, 86.9) degrees (two of its three offsets). The maximum lies on the junction line (0.00 and 0.02
  `t` from it), in the flat part of the ridge but near its end (depth 0.71 and 0.72; the exact ridge of the X joint is
  flat from 0.24 to 0.76 of the depth, where the distance to the end faces reaches the inscribed radius `t / sqrt(2)`).
  It is not the worst known value; see the tilted plate below.
- **6 of 972 cases are above 0.5 of the threshold**: that X joint at `t` = 16 (2 cases, 0.551), the X joint of
  `t` = 12 at (48.2, 14, -94.9) degrees (3 cases, 0.502) and the T joint of `t` = 12 at (83.6, 45.6, 86.9) degrees
  (1 case, 0.532). All six lie on the junction line (at most 0.05 `t` from it). Each of them gives the
  `hot_spot_unresolved_prominence` warning on the one real hot spot, a false warning; no case below 0.5 warns.
- On these joints, away from the junction line (on the mid-planes of the plates, about 1 to 2.6 `t` from it) the worst
  value is 0.838 voxel edges (0.484 of the threshold), on all three joints at `t` = 7 voxels: above the 0.78 edges of
  the 120-solid measurement, but below 0.5 of the threshold.
- **Not the worst known value.** The repo already holds a larger one, and it is not on a joint:
  `test_hot_spots.py::test_position_on_tilted_solids` (slow) pins that the T0 plate (20 mm thick, 200 mm x 200 mm)
  rotated by (1, 2, 0) degrees, at a requested 2.5 mm with the default grid generator (bounding-box alignment, spacing
  2.48, 2.47 and 2.34 mm), gives the `hot_spot_unresolved_prominence` warning (module docstring, "Core and position").
  With `min_prominence_m = 0`: 5 regional maxima, worst spurious prominence 0.945 voxel edges
  (largest spacing), **0.556 of the default threshold**, on the mid-plane of a plain plate (within 0.2 mm of it). The
  worst known value is therefore 0.556, not 0.551.
- **Later finding (issue #2381), on the same field of a bare grid.** On the automatic grid (3.04, 3.04 and 3.05 mm) the
  same plate gives 0.578 of the threshold: one voxel edge, as on this plate at every measured spacing with an even
  whole number of voxels across it (module docstring, "Warnings"). The largest value of that sweep is 0.579, at a
  requested 2.35 mm (2.33, 2.33 and 2.34 mm). The values 0.556 below are those of this measurement.
- Production check of the worst T rotation: the T0 T junction of `test_hot_spots.py` (20 mm plates) rotated by
  (83.6, 45.6, 86.9) degrees with the default grid generator gives 0.215 of the threshold at a requested 2.5 mm, and
  0.533 with a false warning at a requested 1.67 mm (spacing 1.655, 1.669 and 1.665 mm). So the exceedance on joints
  also shows with the production grid layout. This case and the tilted plate above are pinned by the fast test
  `test_spurious_prominence_with_the_default_grid_generator` of the same module.
- 24 cases are above 0.45 of the threshold, the worst value of the 120-solid measurement.
- At the default threshold every case has exactly one hot spot: no spurious maximum reaches the threshold (largest
  0.551 of it on these joints, 0.556 on the tilted plate).

## Does the 0.5 bound hold?

No. On these joints the lower limit of the unresolved-maximum warning (one half of the threshold) is exceeded by
spurious maxima on the junction lines of tilted T and X joints, by up to 0.051 of the threshold (0.089 voxel edges), in
6 of 972 cases (0.6 %). The exceedance is not specific to junction lines: the tilted T0 plate above, already pinned in
the repo, reaches 0.556 of the threshold on its mid-plane. So the worst known spurious prominence is 0.556 of the
threshold (0.551 on these joints), not the 0.45 of the 120-solid measurement. The consequence is a false
`hot_spot_unresolved_prominence` warning, not a false hot spot: the threshold itself (one voxel diagonal) still
separates all known spurious maxima, the worst at 0.556 of it.

Choosing a new fraction, or keeping 0.5 and accepting the false warnings on tilted joints and plates, is left to ADR
0011; this page does not propose a value. The sweep samples 18 rotations; other rotations or thicknesses may give larger
values.

State of the texts in the repo when this was measured (issue #1069 has changed them and renamed the constants since): the module docstring of `mrfoundry.analysis.hot_spots` ("Threshold")
and the user guide [Hot spots and feeding zones](../user/hot-spots-and-feeding-zones.md) report only the 0.45 of the
120-solid measurement. "Warnings (rule 11)" and the docstring of `UNRESOLVED_PROMINENCE_FRACTION` say the 0.5 limit lies
above the largest spurious prominence measured, and the docstring of `DEFAULT_MIN_PROMINENCE_DIAGONALS` says the
threshold is more than twice it; neither holds against 0.556 (the threshold is 1.8 times it). Correcting them waits for
the fraction chosen in ADR 0011; issue #241 (point 5) tracks it.
