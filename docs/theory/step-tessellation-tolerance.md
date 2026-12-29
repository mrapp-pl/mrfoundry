# STEP tessellation tolerance against the voxel spacing

Measurement for issue #558 (follow-up of #399): how large the linear deflection of the STEP tessellation may be so that its error stays well below the error of the voxel grid that the analysis computes on. The page ends with a proposed value and an open question about its source. **No default, constant or source file was changed.** `data/constants/` gets no entry from this page (AGENTS.md rules 2 and 4): whether this measurement may be the source of the value is a decision for Rafał.

Tool: `tools/step_tessellation_tolerance.py` (method in its docstring; tests in `tools/tests/test_step_tessellation_tolerance.py`). Measured on 2026-12-09 on `main` at `d781b6c`, with the tool of this branch.

Command (repeat it to get every table and note below; every number except the times, which the tables do not show, is deterministic: the rows that two runs shared were identical):

```
uv run python tools/step_tessellation_tolerance.py --markdown --spacing-factor 1 0.5 0.333333 --worst-up-to 0.01 0.02 0.03
```

It ran in 5 min 13 s. Its first two tables hold the rows of all three grids; this page shows the rows of the automatic grid (spacing factor 1) in full, and of the other grids the reference rows and the worst-case summary.

## Where the tolerance is set today

- `packages/mrf-cad/src/mrfoundry/cad/step_reader.py`: `StepReader` computes the linear deflection as `relative_linear_deflection x bounding-box diagonal` of the shape, with `DEFAULT_RELATIVE_LINEAR_DEFLECTION = 1e-3`. Since #448 it is clamped from below to OCCT's `Precision::Confusion()` (1e-7 m, read from OCP at run time), which matters only for models with a diagonal below about 0.1 mm. The angular deflection is `DEFAULT_ANGULAR_DEFLECTION_RAD = 0.5` rad (described there as the OCCT default). Both values are recorded in the import parameters (`linear_deflection_m`, `angular_deflection_rad`, `relative_linear_deflection`).
- `packages/mrf-cad/src/mrfoundry/cad/tessellation.py`: `tessellate()` passes both values to `BRepMesh_IncrementalMesh(shape, linear, False, angular, False)`, so the linear deflection is an absolute length (not relative), and meshing is not parallel.
- `packages/mrf-app/src/mrfoundry/app/model_readers.py` registers `StepReader()` with these defaults for the desktop app and the `mrf` command. The analysis imports the stored model again through the same registry, so it meshes with the same values. No other package sets a deflection.

So the deflection is tied to the model size, not to the voxel spacing `h` of the analysis. With automatic spacing, `h` follows the thinnest wall, so the ratio `deflection / h = 1e-3 x diagonal / h` grows with the size of the model and with how thin its thinnest wall is: from 0.01 to 0.05 for the T0 solids below, 0.425 for the 4 mm tube as measured here (100 mm tall, see Cases), about 1 for the same tube 600 mm tall as in #399, and above 1 for a larger part with a thin wall (a 1 m diagonal with a 0.7 mm voxel gives 1.4).

## Method

Summary of the tool docstring:

1. Each case is built as an exact OCCT solid, written to STEP (AP214, millimeters) and read back with `StepReader`, the path of `mrf import` and of the app.
2. The default import gets a voxel grid with the automatic spacing that the thinnest wall needs. (`mrf analyze` also refines a small grid for the hot spots since; the ratio deflection / h is then larger than here.) Its requested spacing, times a spacing factor, is kept for every other row of the case, so that only the tessellation changes between rows; `h` is the largest voxel edge of that grid. The bounding-box alignment still follows the bounding box of each mesh, as in the analysis.
3. The file is read again with `relative_linear_deflection = ratio x h / diagonal` for each ratio (deflection / h) of 0.003 to 3, densely around 0.01 (0.003, 0.005, 0.007, 0.01, 0.012, 0.015, 0.02, 0.03, 0.1, 0.3, 1, 3), and once at the reader's default (row `default`). The reference row uses the ratio 0.001.
4. For each row, the tool records the surface mesh (enclosed volume and area against the exact B-rep; for the tube the smallest wall of the mesh itself, measured as in `tools/bench_tessellation.py`) and what the analysis uses: the voxel volume, the modulus of the whole casting (`casting_modulus`, voxel volume over mesh area) and the thinnest-wall estimate of the grid (`WallEstimate.thickness_m`).
5. Steps 2 to 4 run on three grids: the automatic spacing (factor 1), half of it (0.5) and a third of it (0.333333). Because the grid follows the bounding box of each mesh, any change of the mesh moves the grid a little, and the voxel volume and the modulus jump by a small amount. One grid is one sample of that jitter, and one sample of the voxel error, which depends on how the grid falls on the solid. The summary (`--worst-up-to`) therefore takes, per case, the worst change over every ratio up to a bound and over every grid, and the largest voxel error of the reference rows over the grids.

Units of the columns:

- *mesh shift vox*, *voxel shift vox*: a volume difference against the exact solid as the equivalent shift of the whole surface, `dV / (A x h)` with the exact area `A`, in voxels. *voxel change vox* is the same against the reference row, so it is the part of the voxel volume change that comes from the tessellation (plus the grid jitter).
- *wall error vox*: thinnest-wall estimate minus the exact wall, over `h`. *wall change vox*: the same against the reference row. *mesh wall error vox* (tube only): smallest wall of the mesh minus the exact wall, over `h`.
- *modulus dev %*: against the exact `V/A` of the B-rep. *modulus change %*: against the reference row.

The reference row shows the voxel error itself (its tessellation error is at most 0.0005 voxels of surface shift). The columns of the other rows show how much the tessellation adds to it.

Cases, all test geometry (nothing here is a physical constant or a validation result): the T0 cube, cylinder and sphere of 100 mm (edge, height and diameter) and the T0 L, T and X junctions with 20 mm plates and 100 mm span, the sizes of `tools/m0_acceptance_report.py`; and a tube with outer radius 100 mm and a 4 mm wall (the tube of #240 point 8, see `docs/measurements/step-tessellation.md`), 100 mm tall instead of 600 mm to keep the grid small. The height does not change the exact wall, but it changes the `default` row: the default deflection is 1e-3 of the bounding-box diagonal, 300 mm here and 663 mm at 600 mm. The thinnest wall is the edge or diameter for the cube, cylinder and sphere, the plate thickness for the junctions, and the wall for the tube.

Machine: Linux container (cloud session), Intel Xeon Processor @ 2.10 GHz, 4 cores, 15 GiB RAM; Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1, OCP (`cadquery-ocp-novtk`) 8.0.1.1. No grid generation gave a warning.

## Results at the automatic spacing

Surface mesh:

| case | factor | row | deflection mm | h mm | deflection / h | triangles | mesh volume dev % | mesh area dev % | mesh shift vox | mesh wall error vox |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| cube | 1 | reference | 0.01667 | 16.667 | 0.001 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | default | 0.1732 | 16.667 | 0.0104 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 0.05 | 16.667 | 0.003 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 0.08333 | 16.667 | 0.005 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 0.1167 | 16.667 | 0.007 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 0.1667 | 16.667 | 0.01 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 0.2 | 16.667 | 0.012 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 0.25 | 16.667 | 0.015 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 0.3333 | 16.667 | 0.02 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 0.5 | 16.667 | 0.03 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 1.667 | 16.667 | 0.1 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 5 | 16.667 | 0.3 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 16.67 | 16.667 | 1 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | 1 | ratio | 50 | 16.667 | 3 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cylinder | 1 | reference | 0.01429 | 14.286 | 0.001 | 740 | -0.019 | -0.010 | -0.0002 |  |
| cylinder | 1 | default | 0.1732 | 14.286 | 0.0121 | 212 | -0.225 | -0.113 | -0.0026 |  |
| cylinder | 1 | ratio | 0.04286 | 14.286 | 0.003 | 428 | -0.056 | -0.028 | -0.0007 |  |
| cylinder | 1 | ratio | 0.07143 | 14.286 | 0.005 | 332 | -0.093 | -0.047 | -0.0011 |  |
| cylinder | 1 | ratio | 0.1 | 14.286 | 0.007 | 280 | -0.130 | -0.065 | -0.0015 |  |
| cylinder | 1 | ratio | 0.1429 | 14.286 | 0.01 | 232 | -0.189 | -0.094 | -0.0022 |  |
| cylinder | 1 | ratio | 0.1714 | 14.286 | 0.012 | 212 | -0.225 | -0.113 | -0.0026 |  |
| cylinder | 1 | ratio | 0.2143 | 14.286 | 0.015 | 188 | -0.285 | -0.143 | -0.0033 |  |
| cylinder | 1 | ratio | 0.2857 | 14.286 | 0.02 | 164 | -0.373 | -0.186 | -0.0043 |  |
| cylinder | 1 | ratio | 0.4286 | 14.286 | 0.03 | 132 | -0.568 | -0.284 | -0.0066 |  |
| cylinder | 1 | ratio | 1.429 | 14.286 | 0.1 | 100 | -0.970 | -0.486 | -0.0113 |  |
| cylinder | 1 | ratio | 4.286 | 14.286 | 0.3 | 100 | -0.970 | -0.486 | -0.0113 |  |
| cylinder | 1 | ratio | 14.29 | 14.286 | 1 | 100 | -0.970 | -0.486 | -0.0113 |  |
| cylinder | 1 | ratio | 42.86 | 14.286 | 3 | 100 | -0.970 | -0.486 | -0.0113 |  |
| sphere | 1 | reference | 0.01429 | 14.286 | 0.001 | 34984 | -0.042 | -0.023 | -0.0005 |  |
| sphere | 1 | default | 0.1732 | 14.286 | 0.0121 | 2834 | -0.506 | -0.275 | -0.0059 |  |
| sphere | 1 | ratio | 0.04286 | 14.286 | 0.003 | 11778 | -0.125 | -0.067 | -0.0015 |  |
| sphere | 1 | ratio | 0.07143 | 14.286 | 0.005 | 6930 | -0.209 | -0.114 | -0.0024 |  |
| sphere | 1 | ratio | 0.1 | 14.286 | 0.007 | 5006 | -0.288 | -0.157 | -0.0034 |  |
| sphere | 1 | ratio | 0.1429 | 14.286 | 0.01 | 3510 | -0.410 | -0.223 | -0.0048 |  |
| sphere | 1 | ratio | 0.1714 | 14.286 | 0.012 | 2974 | -0.487 | -0.257 | -0.0057 |  |
| sphere | 1 | ratio | 0.2143 | 14.286 | 0.015 | 2354 | -0.614 | -0.322 | -0.0072 |  |
| sphere | 1 | ratio | 0.2857 | 14.286 | 0.02 | 1700 | -0.835 | -0.455 | -0.0097 |  |
| sphere | 1 | ratio | 0.4286 | 14.286 | 0.03 | 1194 | -1.196 | -0.625 | -0.0139 |  |
| sphere | 1 | ratio | 1.429 | 14.286 | 0.1 | 358 | -3.831 | -2.009 | -0.0447 |  |
| sphere | 1 | ratio | 4.286 | 14.286 | 0.3 | 304 | -4.698 | -2.247 | -0.0548 |  |
| sphere | 1 | ratio | 14.29 | 14.286 | 1 | 304 | -4.698 | -2.247 | -0.0548 |  |
| sphere | 1 | ratio | 42.86 | 14.286 | 3 | 304 | -4.698 | -2.247 | -0.0548 |  |
| l_junction | 1 | reference | 0.003571 | 3.571 | 0.001 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | default | 0.1732 | 3.571 | 0.0485 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 0.01071 | 3.571 | 0.003 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 0.01786 | 3.571 | 0.005 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 0.025 | 3.571 | 0.007 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 0.03571 | 3.571 | 0.01 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 0.04286 | 3.571 | 0.012 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 0.05357 | 3.571 | 0.015 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 0.07143 | 3.571 | 0.02 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 0.1071 | 3.571 | 0.03 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 0.3571 | 3.571 | 0.1 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 1.071 | 3.571 | 0.3 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 3.571 | 3.571 | 1 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | 1 | ratio | 10.71 | 3.571 | 3 | 20 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | reference | 0.003571 | 3.571 | 0.001 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | default | 0.1732 | 3.571 | 0.0485 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 0.01071 | 3.571 | 0.003 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 0.01786 | 3.571 | 0.005 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 0.025 | 3.571 | 0.007 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 0.03571 | 3.571 | 0.01 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 0.04286 | 3.571 | 0.012 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 0.05357 | 3.571 | 0.015 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 0.07143 | 3.571 | 0.02 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 0.1071 | 3.571 | 0.03 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 0.3571 | 3.571 | 0.1 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 1.071 | 3.571 | 0.3 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 3.571 | 3.571 | 1 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | 1 | ratio | 10.71 | 3.571 | 3 | 28 | +0.000 | +0.000 | +0.0000 |  |
| x_junction | 1 | reference | 0.003571 | 3.571 | 0.001 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | default | 0.1732 | 3.571 | 0.0485 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 0.01071 | 3.571 | 0.003 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 0.01786 | 3.571 | 0.005 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 0.025 | 3.571 | 0.007 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 0.03571 | 3.571 | 0.01 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 0.04286 | 3.571 | 0.012 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 0.05357 | 3.571 | 0.015 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 0.07143 | 3.571 | 0.02 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 0.1071 | 3.571 | 0.03 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 0.3571 | 3.571 | 0.1 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 1.071 | 3.571 | 0.3 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 3.571 | 3.571 | 1 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | 1 | ratio | 10.71 | 3.571 | 3 | 44 | -0.000 | -0.000 | -0.0000 |  |
| tube_r100_w4 | 1 | reference | 0.0007067 | 0.707 | 0.001 | 9360 | -0.000 | -0.000 | -0.0000 | -0.00 |
| tube_r100_w4 | 1 | default | 0.3 | 0.707 | 0.425 | 460 | -0.114 | -0.052 | -0.0031 | -0.21 |
| tube_r100_w4 | 1 | ratio | 0.00212 | 0.707 | 0.003 | 5408 | -0.001 | -0.000 | -0.0000 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.003534 | 0.707 | 0.005 | 4188 | -0.001 | -0.001 | -0.0000 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.004947 | 0.707 | 0.007 | 3540 | -0.002 | -0.001 | -0.0000 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.007067 | 0.707 | 0.01 | 2964 | -0.003 | -0.001 | -0.0001 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.008481 | 0.707 | 0.012 | 2708 | -0.003 | -0.001 | -0.0001 | -0.01 |
| tube_r100_w4 | 1 | ratio | 0.0106 | 0.707 | 0.015 | 2420 | -0.003 | -0.002 | -0.0001 | -0.01 |
| tube_r100_w4 | 1 | ratio | 0.01413 | 0.707 | 0.02 | 2096 | -0.004 | -0.002 | -0.0001 | -0.01 |
| tube_r100_w4 | 1 | ratio | 0.0212 | 0.707 | 0.03 | 1712 | -0.008 | -0.004 | -0.0002 | -0.01 |
| tube_r100_w4 | 1 | ratio | 0.07067 | 0.707 | 0.1 | 940 | -0.018 | -0.012 | -0.0005 | -0.05 |
| tube_r100_w4 | 1 | ratio | 0.212 | 0.707 | 0.3 | 544 | -0.040 | -0.036 | -0.0011 | -0.15 |
| tube_r100_w4 | 1 | ratio | 0.7067 | 0.707 | 1 | 300 | -0.162 | -0.119 | -0.0044 | -0.48 |
| tube_r100_w4 | 1 | ratio | 2.12 | 0.707 | 3 | 208 | -0.970 | -0.271 | -0.0264 | -0.04 |

What the analysis uses:

| case | factor | row | deflection / h | voxel volume dev % | voxel shift vox | voxel change vox | modulus dev % | modulus change % | wall estimate mm | wall error vox | wall change vox |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cube | 1 | reference | 0.001 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | default | 0.0104 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.003 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.005 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.007 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.01 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.012 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.015 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.02 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.03 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.1 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 0.3 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 1 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | 1 | ratio | 3 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cylinder | 1 | reference | 0.001 | -3.871 | -0.045 | +0.000 | -3.862 | +0.000 | 91.906 | -0.57 | +0.00 |
| cylinder | 1 | default | 0.0121 | -4.020 | -0.047 | -0.002 | -3.912 | -0.052 | 91.819 | -0.57 | -0.01 |
| cylinder | 1 | ratio | 0.003 | -3.857 | -0.045 | +0.000 | -3.830 | +0.033 | 91.914 | -0.57 | +0.00 |
| cylinder | 1 | ratio | 0.005 | -3.857 | -0.045 | +0.000 | -3.813 | +0.051 | 91.914 | -0.57 | +0.00 |
| cylinder | 1 | ratio | 0.007 | -3.928 | -0.046 | -0.001 | -3.865 | -0.003 | 91.878 | -0.57 | -0.00 |
| cylinder | 1 | ratio | 0.01 | -3.960 | -0.046 | -0.001 | -3.869 | -0.007 | 91.862 | -0.57 | -0.00 |
| cylinder | 1 | ratio | 0.012 | -4.020 | -0.047 | -0.002 | -3.912 | -0.052 | 91.819 | -0.57 | -0.01 |
| cylinder | 1 | ratio | 0.015 | -3.857 | -0.045 | +0.000 | -3.720 | +0.148 | 91.914 | -0.57 | +0.00 |
| cylinder | 1 | ratio | 0.02 | -4.126 | -0.048 | -0.003 | -3.947 | -0.089 | 91.758 | -0.58 | -0.01 |
| cylinder | 1 | ratio | 0.03 | -4.268 | -0.050 | -0.005 | -3.995 | -0.138 | 91.676 | -0.58 | -0.02 |
| cylinder | 1 | ratio | 0.1 | -4.558 | -0.053 | -0.008 | -4.093 | -0.240 | 91.507 | -0.59 | -0.03 |
| cylinder | 1 | ratio | 0.3 | -4.558 | -0.053 | -0.008 | -4.093 | -0.240 | 91.507 | -0.59 | -0.03 |
| cylinder | 1 | ratio | 1 | -4.558 | -0.053 | -0.008 | -4.093 | -0.240 | 91.507 | -0.59 | -0.03 |
| cylinder | 1 | ratio | 3 | -4.558 | -0.053 | -0.008 | -4.093 | -0.240 | 91.507 | -0.59 | -0.03 |
| sphere | 1 | reference | 0.001 | -0.359 | -0.004 | +0.000 | -0.336 | +0.000 | 91.901 | -0.57 | +0.00 |
| sphere | 1 | default | 0.0121 | -0.668 | -0.008 | -0.004 | -0.394 | -0.058 | 91.758 | -0.58 | -0.01 |
| sphere | 1 | ratio | 0.003 | -0.402 | -0.005 | -0.001 | -0.336 | +0.000 | 91.878 | -0.57 | -0.00 |
| sphere | 1 | ratio | 0.005 | -0.435 | -0.005 | -0.001 | -0.322 | +0.014 | 91.862 | -0.57 | -0.00 |
| sphere | 1 | ratio | 0.007 | -0.404 | -0.005 | -0.001 | -0.248 | +0.089 | 91.878 | -0.57 | -0.00 |
| sphere | 1 | ratio | 0.01 | -0.536 | -0.006 | -0.002 | -0.313 | +0.023 | 91.813 | -0.57 | -0.01 |
| sphere | 1 | ratio | 0.012 | -0.537 | -0.006 | -0.002 | -0.281 | +0.056 | 91.806 | -0.57 | -0.01 |
| sphere | 1 | ratio | 0.015 | -0.677 | -0.008 | -0.004 | -0.356 | -0.020 | 91.740 | -0.58 | -0.01 |
| sphere | 1 | ratio | 0.02 | -0.888 | -0.010 | -0.006 | -0.435 | -0.099 | 91.657 | -0.58 | -0.02 |
| sphere | 1 | ratio | 0.03 | -0.632 | -0.007 | -0.003 | -0.007 | +0.330 | 91.765 | -0.58 | -0.01 |
| sphere | 1 | ratio | 0.1 | -3.245 | -0.038 | -0.034 | -1.261 | -0.928 | 89.634 | -0.73 | -0.16 |
| sphere | 1 | ratio | 0.3 | -5.117 | -0.060 | -0.056 | -2.937 | -2.609 | 88.924 | -0.78 | -0.21 |
| sphere | 1 | ratio | 1 | -5.117 | -0.060 | -0.056 | -2.937 | -2.609 | 88.924 | -0.78 | -0.21 |
| sphere | 1 | ratio | 3 | -5.117 | -0.060 | -0.056 | -2.937 | -2.609 | 88.924 | -0.78 | -0.21 |
| l_junction | 1 | reference | 0.001 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | default | 0.0485 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.003 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.005 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.007 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.01 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.012 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.015 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.02 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.03 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 0.3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | 1 | ratio | 3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | reference | 0.001 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | default | 0.0485 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.003 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.005 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.007 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.01 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.012 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.015 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.02 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.03 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 0.3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | 1 | ratio | 3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | reference | 0.001 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | default | 0.0485 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.003 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.005 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.007 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.01 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.012 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.015 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.02 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.03 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 0.3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | 1 | ratio | 3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| tube_r100_w4 | 1 | reference | 0.001 | +0.578 | +0.016 | +0.000 | +0.578 | +0.000 | 3.534 | -0.66 | +0.00 |
| tube_r100_w4 | 1 | default | 0.425 | +0.066 | +0.002 | -0.014 | +0.118 | -0.457 | 3.528 | -0.67 | -0.01 |
| tube_r100_w4 | 1 | ratio | 0.003 | +0.577 | +0.016 | -0.000 | +0.578 | -0.000 | 3.534 | -0.66 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.005 | +0.577 | +0.016 | -0.000 | +0.577 | -0.000 | 3.534 | -0.66 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.007 | +0.556 | +0.015 | -0.001 | +0.557 | -0.021 | 3.534 | -0.66 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.01 | +0.574 | +0.016 | -0.000 | +0.576 | -0.002 | 3.533 | -0.66 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.012 | +0.574 | +0.016 | -0.000 | +0.575 | -0.003 | 3.533 | -0.66 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.015 | +0.573 | +0.016 | -0.000 | +0.575 | -0.003 | 3.533 | -0.66 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.02 | +0.552 | +0.015 | -0.001 | +0.555 | -0.023 | 3.533 | -0.66 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.03 | +0.740 | +0.020 | +0.004 | +0.744 | +0.165 | 3.534 | -0.66 | +0.00 |
| tube_r100_w4 | 1 | ratio | 0.1 | +0.511 | +0.014 | -0.002 | +0.523 | -0.054 | 3.533 | -0.66 | -0.00 |
| tube_r100_w4 | 1 | ratio | 0.3 | +0.378 | +0.010 | -0.005 | +0.414 | -0.163 | 3.532 | -0.66 | -0.00 |
| tube_r100_w4 | 1 | ratio | 1 | -0.100 | -0.003 | -0.018 | +0.019 | -0.555 | 3.534 | -0.66 | +0.00 |
| tube_r100_w4 | 1 | ratio | 3 | -0.539 | -0.015 | -0.030 | -0.269 | -0.842 | 3.533 | -0.66 | -0.00 |

## Voxel error on three grids

The reference rows (ratio 0.001) of every grid, extracted from the command's tables (the voxel shift, modulus and wall columns of its second table, with `h` from its first). The voxel error changes sign and size from grid to grid, so a single grid can be nearly exact by chance (the sphere at factor 1: 0.004 voxels of surface shift and 0.34 % on the modulus, against 0.057 voxels and 2.5 % at factor 0.5). The cube is exact on every grid.

| case | spacing factor | h mm | voxel shift vox | modulus dev % | wall estimate mm | wall error vox |
|---|---:|---:|---:|---:|---:|---:|
| cube | 1 | 16.667 | -0.000 | -0.000 | 100.000 | +0.00 |
| cube | 0.5 | 8.333 | -0.000 | -0.000 | 100.000 | +0.00 |
| cube | 0.333333 | 5.556 | -0.000 | +0.000 | 100.000 | +0.00 |
| cylinder | 1 | 14.286 | -0.045 | -3.862 | 91.906 | -0.57 |
| cylinder | 0.5 | 7.692 | +0.069 | +3.213 | 96.449 | -0.46 |
| cylinder | 0.333333 | 5.000 | +0.019 | +0.586 | 94.338 | -1.13 |
| sphere | 1 | 14.286 | -0.004 | -0.336 | 91.901 | -0.57 |
| sphere | 0.5 | 7.143 | +0.057 | +2.454 | 91.467 | -1.19 |
| sphere | 0.333333 | 5.000 | +0.028 | +0.841 | 92.733 | -1.45 |
| l_junction | 1 | 3.571 | +0.134 | +6.293 | 21.429 | +0.40 |
| l_junction | 0.5 | 1.786 | -0.068 | -1.591 | 19.643 | -0.20 |
| l_junction | 0.333333 | 1.190 | +0.068 | +1.057 | 20.238 | +0.20 |
| t_junction | 1 | 3.571 | +0.134 | +6.293 | 21.429 | +0.40 |
| t_junction | 0.5 | 1.786 | +0.102 | +2.395 | 19.643 | -0.20 |
| t_junction | 0.333333 | 1.190 | -0.101 | -1.581 | 19.048 | -0.80 |
| x_junction | 1 | 3.571 | +0.134 | +6.293 | 21.429 | +0.40 |
| x_junction | 0.5 | 1.786 | +0.269 | +6.293 | 21.429 | +0.80 |
| x_junction | 0.333333 | 1.190 | -0.273 | -4.258 | 19.048 | -0.80 |
| tube_r100_w4 | 1 | 0.707 | +0.016 | +0.578 | 3.534 | -0.66 |
| tube_r100_w4 | 0.5 | 0.353 | +0.009 | +0.172 | 3.766 | -0.66 |

## Worst case over all grids

Per case and bound: the worst absolute change over every ratio up to the bound (*ratios up to*) and every grid (*grids*; *rows* counts the rows), and in the last three columns the largest absolute voxel error of the reference rows over the same grids. *mesh shift vox* and *mesh area dev %* are against the exact solid; the other changes are against the reference row of the same grid.

| case | ratios up to | grids | rows | mesh shift vox | mesh area dev % | voxel change vox | modulus change % | wall change vox | mesh wall error vox | voxel shift error vox | modulus error % | wall error vox |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cube | 0.01 | 3 | 12 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.000 | 0.000 | 0.00 |
| cylinder | 0.01 | 3 | 12 | 0.0022 | 0.094 | 0.0011 | 0.051 | 0.003 |  | 0.069 | 3.862 | 1.13 |
| sphere | 0.01 | 3 | 12 | 0.0049 | 0.223 | 0.0026 | 0.089 | 0.007 |  | 0.057 | 2.454 | 1.45 |
| l_junction | 0.01 | 3 | 12 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.134 | 6.293 | 0.40 |
| t_junction | 0.01 | 3 | 12 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.134 | 6.293 | 0.80 |
| x_junction | 0.01 | 3 | 12 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.273 | 6.293 | 0.80 |
| tube_r100_w4 | 0.01 | 2 | 8 | 0.0001 | 0.001 | 0.0017 | 0.031 | 0.000 | 0.005 | 0.016 | 0.578 | 0.66 |
| cube | 0.02 | 3 | 21 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.000 | 0.000 | 0.00 |
| cylinder | 0.02 | 3 | 21 | 0.0044 | 0.186 | 0.0030 | 0.148 | 0.010 |  | 0.069 | 3.862 | 1.13 |
| sphere | 0.02 | 3 | 21 | 0.0097 | 0.455 | 0.0062 | 0.099 | 0.017 |  | 0.057 | 2.454 | 1.45 |
| l_junction | 0.02 | 3 | 21 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.134 | 6.293 | 0.40 |
| t_junction | 0.02 | 3 | 21 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.134 | 6.293 | 0.80 |
| x_junction | 0.02 | 3 | 21 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.273 | 6.293 | 0.80 |
| tube_r100_w4 | 0.02 | 2 | 14 | 0.0001 | 0.002 | 0.0022 | 0.040 | 0.000 | 0.010 | 0.016 | 0.578 | 0.66 |
| cube | 0.03 | 3 | 24 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.000 | 0.000 | 0.00 |
| cylinder | 0.03 | 3 | 24 | 0.0066 | 0.284 | 0.0048 | 0.148 | 0.019 |  | 0.069 | 3.862 | 1.13 |
| sphere | 0.03 | 3 | 24 | 0.0146 | 0.625 | 0.0145 | 0.330 | 0.028 |  | 0.057 | 2.454 | 1.45 |
| l_junction | 0.03 | 3 | 24 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.134 | 6.293 | 0.40 |
| t_junction | 0.03 | 3 | 24 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.134 | 6.293 | 0.80 |
| x_junction | 0.03 | 3 | 24 | 0.0000 | 0.000 | 0.0000 | 0.000 | 0.000 |  | 0.273 | 6.293 | 0.80 |
| tube_r100_w4 | 0.03 | 2 | 16 | 0.0002 | 0.004 | 0.0044 | 0.165 | 0.000 | 0.015 | 0.016 | 0.578 | 0.66 |

Notes printed by the tool:

- tube_r100_w4 at spacing factor 0.333333 skipped: the grid would have 308870450 cells, more than max_cells=100000000; use a coarser spacing or raise max_cells
- sphere at spacing factor 0.5: requested deflection / h 0.3, measured 0.282
- sphere at spacing factor 0.5: requested deflection / h 1, measured 0.939
- sphere at spacing factor 0.5: requested deflection / h 3, measured 2.82

The tube is skipped at a third of the spacing because its grid would exceed the cell limit; it needs a spacing factor of at least 0.5. The sphere at factor 0.5 and a ratio of 0.3 or more meshes so coarsely that its grid gets another `h` (7.606 mm instead of 7.143 mm), so its measured ratio is 6 % below the request; this is far above the proposed value and changes no conclusion.

## What the numbers show

- **Planar faces are exact at any deflection.** The cube and the L, T and X junctions give the same 12 to 44 triangles and identical voxel results for every ratio up to 3 on every grid. Their voxel error (up to 0.27 voxels of surface shift, 6.3 % on the modulus and 0.80 voxels on the wall for the junctions; none for the cube) is all from the grid.
- **The angular deflection caps the error on these radii.** Above a ratio of about 0.1 (cylinder) or 0.3 (sphere), on the automatic grid, the triangle count stops falling (100 and 304) and nothing changes any more: the 0.5 rad angle is then the stricter limit. On the finer grids the cap comes at larger ratios (0.3 for the cylinder and 1 for the sphere at a third of the spacing). It limits the sagitta to about 3 % of the radius, and a larger linear deflection is then ignored.
- **The mesh error grows steadily with `deflection / h`.** The mesh surface shift, the mesh area and the mesh volume grow about in proportion to the ratio until the angular cap. On all grids the sphere's shift is about 0.48 voxels times the ratio and the cylinder's about 0.22. The mesh area is low by about 0.78 (sphere) and 0.33 (cylinder) times `deflection / R` (`R` the radius): 0.22 % and 0.09 % at a ratio of 0.01 on the automatic grid, where `h / R` is 0.29. The tube's own wall gets thinner by up to about half the deflection: -0.05 voxels at a ratio of 0.1, -0.15 at 0.3, -0.48 at 1. At a ratio of 3 on the automatic grid it is only -0.04 voxels, because the error depends on how the outer and inner facets line up; #399 saw the same.
- **The voxel volume and the modulus also jitter.** (Measured before modulus method version 8, which counted whole voxels. The modulus now takes the exact volume of the mesh, so the voxel error and the jitter of the modulus on this page no longer apply to it; the page was not measured again.) Every change of the mesh moves the bounding box and with it the grid, so the voxel volume and the modulus change by a small amount that does not grow steadily with the ratio. Up to a ratio of 0.01 the modulus changes by up to 0.033 % already at 0.003, by 0.089 % at 0.007 (sphere, automatic grid) and by 0.033 % at 0.01; up to 0.02 by at most 0.15 % (cylinder at 0.015, automatic grid). The voxel volume changes by at most 0.003 voxels of surface shift up to 0.01. These values are a noise floor of about 0.1 % on the modulus, not a trend. A single row can also hide the steady terms: on the automatic grid the sphere's modulus changes by only 0.023 % at a ratio of 0.01, because its 0.22 % lower mesh area (the denominator) and its lower voxel volume (the numerator, -0.002 voxels or about 0.18 %) happen to cancel.
- **The thinnest-wall estimate is affected from a ratio of 0.1 on.** Up to 0.03 its change stays within 0.03 voxels on all grids. At 0.1 the sphere's estimate drops by 0.16 voxels (automatic grid) to 0.49 voxels (half the spacing), comparable to the voxel error of the estimate itself (-0.46 to -1.45 voxels on these curved solids; the stated uncertainty is 2 voxels). The tube's estimate did not move up to a ratio of 0.3 on either grid (at most 0.003 voxels); at half the spacing it drops by 0.28 voxels at a ratio of 1 and by 1.19 voxels at 3.
- **The default is fine for compact solids and too coarse for a thin wall in a large part.** For the T0 solids the default gives ratios of 0.01 to 0.05 on the automatic grid (up to 0.15 at a third of the spacing), and its effect stays at most 0.064 % on the modulus and 0.03 voxels on the wall estimate. For the 100 mm tall tube it gives a ratio of 0.425 on the automatic grid: a modulus change of -0.46 % and a mesh wall 0.21 voxels (0.15 mm) too thin; at half the spacing the ratio is 0.85, the mesh wall is 0.41 voxels thin and the wall estimate drops by 0.27 voxels. These default rows belong to the shortened tube. #399's tube is 600 mm tall, so its diagonal is 663 mm and its default deflection 0.663 mm: a ratio of about 0.94 at `h = 0.707 mm`. `docs/measurements/step-tessellation.md` measured its mesh wall at 3.676 mm, 0.324 mm thin, which is -0.46 voxels of 0.707 mm and matches the -0.48 voxels at a ratio of 1 in the table above. (A one-off run of the same steps on the 600 mm tube, not part of the command above, chose an automatic `h` of 0.625 mm, so a ratio of 1.06 and a mesh wall 0.52 voxels thin.) The ratio grows with the model size over the thinnest wall, so a larger part with a thin wall goes further past a ratio of 1.

Not measured: real castings or STEP files from other CAD programs, fillets and other small radii, assemblies, the angular deflection (kept at 0.5 rad), and other alignments than the default bounding-box alignment. Three grids are three samples of the grid position, not a bound over all positions. The shapes and sizes were chosen here, so these numbers do not bound real castings.

## Conclusion and proposed value

The criterion, chosen here, is that the tessellation must add at most about a tenth of the voxel error to each quantity the analysis uses. It is approximate in two ways. The voxel error is taken as the largest over the three grids, because the error of a single grid can be close to zero by chance. And it is applied to the terms that grow steadily with the ratio (the mesh surface shift, the mesh area and the walls); the jitter of the voxel volume and the modulus is reported as a noise floor instead.

That holds for a linear deflection of **at most 0.01 of the voxel spacing** (`deflection / h <= 0.01`). Over every ratio up to 0.01 and every grid (the worst-case table):

- the mesh surface shifts by at most 0.005 voxels (sphere), against a largest voxel error of 0.057 voxels for the sphere, 0.069 for the cylinder and 0.016 for the tube (whose mesh shift is 0.0001);
- the mesh area is low by at most 0.22 % (sphere), against a largest modulus error of 2.5 % for the sphere and 3.9 % for the cylinder;
- the thinnest-wall estimate changes by less than 0.01 voxels, against a largest voxel error of 0.40 to 1.45 voxels in every case except the cube, which is exact;
- the tube's own wall changes by at most 0.005 voxels;
- the voxel volume (at most 0.003 voxels) and the modulus (at most 0.09 %) stay at the jitter floor, which is already reached at a ratio of 0.003.

At a ratio of 0.02 the sphere's mesh shift (0.010 voxels) and area (0.45 %) are about a sixth to a fifth of its largest voxel error, and the modulus changes by up to 0.15 %; at 0.03 the modulus changes by up to 0.33 % (sphere) and the tube's voxel volume by up to 0.004 voxels. From 0.1 on, the wall estimate moves too.

On a single grid that happens to be nearly exact, the share is larger than a tenth: for the sphere on the automatic grid the mesh area term at 0.01 (0.22 %) is about two thirds of that grid's modulus error (0.34 %). A stricter ratio reduces the steady terms in proportion (0.003 gives 0.07 % of area on that grid) but not the jitter, which stays at up to 0.03 to 0.09 % on the modulus.

The angular deflection of 0.5 rad can stay. With a linear deflection of `0.01 h` it is the stricter limit only for radii below about a third of a voxel, which the grid does not resolve anyway.

Cost: at a ratio of 0.01 the sphere has 3 510 triangles on the automatic grid (2 834 at the default), and the 4 mm tube has 2 964 (460 at the default).

The value is relative to the voxel spacing, which `StepReader` does not know when it imports the file. How to wire it in is partner B's decision (issue #558). For example, the analysis could tessellate again with `0.01 h` once it has chosen `h`. Or the import could derive the deflection from a given thinnest wall: with automatic spacing `h <= t / 4` (`MIN_VOXELS_ACROSS_WALL = 4`), so `0.01 h` is at most `0.0025 t`. The current 1e-3 of the diagonal meets the value only with at most 10 voxels across the diagonal. No fixed fraction of the diagonal meets it for every model, because `diagonal / h` depends on the model.

**Proposed value:** linear deflection of the STEP tessellation `<= 0.01 x voxel spacing` (dimensionless ratio 0.01; ratios measured here: 0.003 to 3; angular deflection unchanged at 0.5 rad).

**Open question for Rafał (AGENTS.md rule 4):** `docs/theory/refs.bib` has no source for this tolerance, and no literature value for it was found: it is a numerical setting of the method of this project. May this page, a documented own measurement in `docs/theory/`, be the source of the value as a `data/constants` entry? If not, the entry stays `TODO(source)` and the current default stays unchanged.
