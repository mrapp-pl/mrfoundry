# Spurious hot-spot prominence on rotated L, T and X joints

Measurement for issue #984. It extends the threshold measurement of `mrfoundry.analysis.hot_spots` (module docstring,
"Threshold": 120 cylinders, spheres and plates, worst spurious prominence 0.78 voxel edges, 0.45 of the default
threshold) to plate joints tilted against the grid. It checks whether the lower limit of the unresolved-maximum warning,
`UNRESOLVED_PROMINENCE_FRACTION` = 0.5 of the threshold, stays above every spurious maximum. **This page only reports
numbers. No threshold, constant or source file was changed.** Whether 0.5 stays is a decision for ADR 0011.

## Method

- Test: `packages/mrf-analysis/tests/test_hot_spot_joint_prominence.py::test_spurious_prominence_on_rotated_joints`
  (slow). Raw output: [`output.txt`](data/hot-spot-joint-prominence-2026-12-15/output.txt) (one row per case).
- Solids (fictitious): the L, T and X sections of `mrfoundry.geometry.t0` (same boxes, same frame), plate thickness
  `t` of 4, 5.5, 7, 9.5, 12 and 16 voxels; L legs `4 t`, T flange `6 t` and web `3 t`, X span `6 t`, depth `3 t`.
- Rotations: 18 per joint and thickness, extrinsic x, y, z angles: (1, 2, 0), (5, 3, 0), (0, 0, 45), (33, -12, 7),
  (10, 20, 30), (45, 35.26, 0) degrees and 12 uniformly random rotations (seed 984). Three random grid offsets per
  rotation, uniform within half a voxel on each axis. 3 x 6 x 18 x 3 = 972 cases.
- Voxel mask: a voxel is inside when its center is inside the solid, as in the grid generator and in the 120-solid
  measurement; cubic voxels of 2 mm. Field: `distance_field_m`. Analysis: `find_hot_spots` with `min_prominence_m = 0`
  (every regional maximum) and with the default threshold (one voxel diagonal, `sqrt(3) h`).
- Every case is one body whose exact distance field has one regional maximum (the flat ridge of the largest inscribed
  spheres along the junction line; the mid-planes of the plates drain into it), so every maximum with a prominence is
  spurious. The worst prominence is reported in voxel edges `h` and in units of the default threshold, as in the
  120-solid measurement. "Where" is the distance of the reported position of that maximum from the junction line, in
  units of `t`, and its depth along the joint as a fraction of the depth.
- Cost: 200 s for the whole sweep under `prlimit --as=5000000000`; the largest grid has 2.6e6 cells; that case alone,
  in its own process, had a peak RSS of 281 MiB. Machine: Linux container, 4 CPU, Python 3.13.18, NumPy 2.5.5,
  SciPy 1.18.1, `origin/main` at fd248559 plus the new test module.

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

- **Worst value: 0.955 voxel edges, 0.551 of the default threshold**, on the X joint of `t` = 16 voxels rotated by
  (83.6, 45.6, 86.9) degrees (two of its three offsets). The maximum lies on the junction line (0.00 and 0.02 `t` from
  it), in the flat middle part of the ridge (depth 0.71 and 0.72).
- **6 of 972 cases are above 0.5 of the threshold**: that X joint at `t` = 16 (2 cases, 0.551), the X joint of
  `t` = 12 at (48.2, 14, -94.9) degrees (3 cases, 0.502) and the T joint of `t` = 12 at (83.6, 45.6, 86.9) degrees
  (1 case, 0.532). All six lie on the junction line (at most 0.05 `t` from it). Each of them gives the
  `hot_spot_unresolved_prominence` warning on the one real hot spot, a false warning; no case below 0.5 warns.
- Away from the junction line (on the mid-planes of the plates, about 1 to 2.6 `t` from it) the worst value is
  0.838 voxel edges (0.484 of the threshold), on all three joints at `t` = 7 voxels: above the 0.78 edges of the
  120-solid measurement, but below 0.5 of the threshold.
- 24 cases are above 0.45 of the threshold, the worst value of the 120-solid measurement.
- At the default threshold every case has exactly one hot spot: no spurious maximum reaches the threshold (largest
  0.551 of it).

## Does the 0.5 bound hold?

No, not on these joints. The lower limit of the unresolved-maximum warning (one half of the threshold) is exceeded by
spurious maxima on the junction lines of tilted T and X joints, by up to 0.051 of the threshold (0.088 voxel edges),
in 6 of 972 cases (0.6 %). The consequence is a false `hot_spot_unresolved_prominence` warning, not a false hot spot:
the threshold itself (one voxel diagonal) still separates all spurious maxima, with the worst at 0.551 of it.

Choosing a new fraction, or keeping 0.5 and accepting the false warnings on joints, is left to ADR 0011; this page does
not propose a value. The sweep samples 18 rotations; other rotations or thicknesses may give larger values.
