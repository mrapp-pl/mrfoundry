# Mesh from STEP tessellation against the exact B-rep solid

Measurement of how far the surface mesh that `StepReader` produces is from the exact B-rep solid, for the T0 cylinder and sphere, the PLACEHOLDER T1 and T4 parts and two thin-walled tubes, at the default relative tessellation tolerance and two finer ones. It gives data for K-Q2 (a warning about the tessellation deviation) and for review issue #240 point 8. **No default, threshold or source file was changed, and this page proposes none.** Where a decision is needed it is listed as a question at the end.

Tool: `tools/bench_tessellation.py` (see its docstring). Measured on 2026-12-08 at commit `6f699b2` (branch `measure/bm6-step-tessellation`, on top of `main` at `481eb3c`).

Command (repeat it to get the table):

```
uv run python tools/bench_tessellation.py --markdown
```

## Machine and caveats

- Windows 11, AMD Ryzen 5 4600H (6 cores), 15.4 GB RAM, Python 3.13 via `uv run`, OCP (`cadquery-ocp-novtk`) 8.0.1.1.
- **Other agents were running on the machine**, so the times are indicative only (the same case varied by a factor of 2 to 3 between two runs of the command above; the T4 times are dominated by the STEP read, not by meshing). The deviations and triangle counts are deterministic and were identical in two runs.
- Each case is built as an exact OCCT solid, written to STEP (AP214, millimeters), read back with `StepReader(relative_linear_deflection=...)` and its default angular deflection (0.5 rad). The time is that whole `read` call (parse, tessellation, merging, cleanup, checks).
- Deviation = (mesh - exact) / exact, with the exact value from `volume_m3(shape)` and `area_m2(shape)` of the solid before it is written. Negative means the mesh is smaller than the solid (inscribed facets).
- The linear deflection is `relative deflection x bounding-box diagonal` (`step_reader.py`), so the same relative tolerance gives a different absolute deflection for each case (column "deflection").
- Mesh wall thickness (tubes only): the smallest distance between the outer-wall and the inner-wall triangles, see the tool docstring. The tube is a prism along z, so the vertex-to-triangle distance used is the smallest distance between the two meshed surfaces.
- Dimensions: cylinder radius 50 mm, height 100 mm; sphere radius 50 mm (the sizes of `tools/make_t0_models.py`); T1 and T4 are the PLACEHOLDER solids of `placeholder_parts.py` (nothing computed from them is a validation result); `tube_r100_w4` has outer radius 100 mm, wall 4 mm, height 600 mm (the tube of #240 point 8; the review gives radius and wall only, so I read "R" as the outer radius, which reproduces the review's deflection of 0.663 mm); `tube_r250_w5` has outer radius 250 mm, wall 5 mm, height 600 mm (height chosen here, not from the review).

## Results

Default relative tolerance 1e-3 (`DEFAULT_RELATIVE_LINEAR_DEFLECTION`), then 3e-4 and 1e-4.

| case | rel. deflection | deflection mm | triangles | time s | volume dev % | area dev % | exact wall mm | mesh min wall mm | wall dev % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cylinder | 0.001 | 0.1732 | 212 | 0.036 | -0.225 | -0.113 |  |  |  |
| cylinder | 0.0003 | 0.0520 | 388 | 0.038 | -0.068 | -0.034 |  |  |  |
| cylinder | 0.0001 | 0.0173 | 672 | 0.100 | -0.023 | -0.012 |  |  |  |
| sphere | 0.001 | 0.1732 | 2834 | 0.084 | -0.506 | -0.275 |  |  |  |
| sphere | 0.0003 | 0.0520 | 9710 | 0.235 | -0.151 | -0.080 |  |  |  |
| sphere | 0.0001 | 0.0173 | 29084 | 1.113 | -0.051 | -0.027 |  |  |  |
| t1 | 0.001 | 0.4359 | 368 | 0.028 | -0.243 | -0.157 |  |  |  |
| t1 | 0.0003 | 0.1308 | 672 | 0.047 | -0.074 | -0.048 |  |  |  |
| t1 | 0.0001 | 0.0436 | 1164 | 0.088 | -0.025 | -0.016 |  |  |  |
| t4 | 0.001 | 0.7245 | 188 | 0.357 | -0.000 | -0.000 |  |  |  |
| t4 | 0.0003 | 0.2174 | 188 | 0.206 | -0.000 | -0.000 |  |  |  |
| t4 | 0.0001 | 0.0725 | 188 | 0.141 | -0.000 | -0.000 |  |  |  |
| tube_r100_w4 | 0.001 | 0.6633 | 308 | 0.024 | -0.162 | -0.111 | 4.000 | 3.676 | -8.11 |
| tube_r100_w4 | 0.0003 | 0.1990 | 560 | 0.040 | -0.040 | -0.034 | 4.000 | 3.902 | -2.45 |
| tube_r100_w4 | 0.0001 | 0.0663 | 968 | 0.095 | -0.027 | -0.011 | 4.000 | 3.967 | -0.83 |
| tube_r250_w5 | 0.001 | 0.9274 | 416 | 0.103 | -0.243 | -0.062 | 5.000 | 4.991 | -0.18 |
| tube_r250_w5 | 0.0003 | 0.2782 | 756 | 0.053 | -0.035 | -0.019 | 5.000 | 4.863 | -2.73 |
| tube_r250_w5 | 0.0001 | 0.0927 | 1304 | 0.141 | -0.010 | -0.006 | 5.000 | 4.954 | -0.92 |

T4 is all planar faces, so its mesh is exact; the "-0.000" is a deviation below 0.0005 %.

## What the numbers show

- At the default tolerance the volume is 0.16 to 0.51 % low for the curved cases (sphere -0.506 %, the largest). The review measured -0.32 % for its T0 cylinder and -0.51 % for its sphere; my sphere matches, and my cylinder (-0.225 %) differs; the review's cylinder dimensions are not stated in the issue, and this measurement does not explain the difference.
- Making the relative tolerance 3.3 times smaller (1e-3 to 3e-4) cut the volume deviation by roughly 3.3 (sphere -0.506 to -0.151 %), and 1e-4 (10 times smaller) by roughly 10 (-0.051 %). The cost for the sphere is 2834, 9710 and 29084 triangles.
- The tube of #240 reproduces the review exactly: deflection 0.6633 mm and a smallest wall of 3.676 mm, 8.11 % below the exact 4 mm, while its volume is only 0.162 % low. The volume deviation does not reveal the wall error. At 3e-4 the wall is 2.45 % thin and at 1e-4 0.83 %.
- The wall error does **not** fall monotonically with the tolerance: the tube with 250 mm radius is only -0.18 % at the default, but -2.73 % at 3e-4 and -0.92 % at 1e-4. The error depends on how the outer and inner facets line up (the review saw the same for aligned facets), so the volume or the tolerance alone does not bound it.
- Area deviations are about half the volume deviations for the cylinder, sphere and T1 (ratios 0.50 to 0.65 in the table). For the two tubes the ratio varies from 0.26 to 0.85, so no fixed factor holds there.
- Times are small (below 0.4 s except the 29084-triangle sphere at 1.1 s) and indicative only (see caveats).

Not measured: assemblies, STEP files from other CAD programs, the angular deflection, hollow spheres, and walls that are curved in two directions. Shapes and sizes were chosen by me, so these numbers do not bound real castings.

## Questions (decisions, not made here)

1. **K-Q2 / M-Q6:** whether the importer should warn about the tessellation deviation, and at what level. The volume deviation (up to -0.5 % here) and the wall deviation (up to -8.1 %) differ by more than an order of magnitude on the same tube, so a threshold on volume alone would not catch thin walls.
2. Whether the default `DEFAULT_RELATIVE_LINEAR_DEFLECTION` (1e-3) should change, or be bounded by an absolute or feature-based size (#240 point 8). This page gives the cost and the error at 3e-4 and 1e-4 only. A measurement of the deflection against the voxel spacing, with a proposed value, is in [`docs/theory/step-tessellation-tolerance.md`](../theory/step-tessellation-tolerance.md) (#558).
