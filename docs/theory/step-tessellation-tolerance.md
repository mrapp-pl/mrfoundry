# STEP tessellation tolerance against the voxel spacing

Measurement for issue #558 (follow-up of #399): how large the linear deflection of the STEP tessellation may be so that its error stays well below the error of the voxel grid that the analysis computes on. The page ends with a proposed value and an open question about its source. **No default, constant or source file was changed.** `data/constants/` gets no entry from this page (AGENTS.md rules 2 and 4): whether this measurement may be the source of the value is a decision for Rafał.

Tool: `tools/step_tessellation_tolerance.py` (method in its docstring; tests in `tools/tests/test_step_tessellation_tolerance.py`). Measured on 2026-12-09 on `main` at `d781b6c`, with the tool of this branch.

Commands (repeat them to get the tables; every number except the times, which the tables do not show, is deterministic and was identical in two runs):

```
uv run python tools/step_tessellation_tolerance.py --markdown
uv run python tools/step_tessellation_tolerance.py --markdown --cases cylinder sphere --spacing-factor 0.333333
```

The first command ran in 51 s.

## Where the tolerance is set today

- `packages/mrf-cad/src/mrfoundry/cad/step_reader.py`: `StepReader` computes the linear deflection as `relative_linear_deflection x bounding-box diagonal` of the shape, with `DEFAULT_RELATIVE_LINEAR_DEFLECTION = 1e-3`. Since #448 it is clamped from below to OCCT's `Precision::Confusion()` (1e-7 m, read from OCP at run time), which matters only for models with a diagonal below about 0.1 mm. The angular deflection is `DEFAULT_ANGULAR_DEFLECTION_RAD = 0.5` rad (described there as the OCCT default). Both values are recorded in the import parameters (`linear_deflection_m`, `angular_deflection_rad`, `relative_linear_deflection`).
- `packages/mrf-cad/src/mrfoundry/cad/tessellation.py`: `tessellate()` passes both values to `BRepMesh_IncrementalMesh(shape, linear, False, angular, False)`, so the linear deflection is an absolute length (not relative), and meshing is not parallel.
- `packages/mrf-app/src/mrfoundry/app/model_readers.py` registers `StepReader()` with these defaults for the desktop app and the `mrf` command. The analysis imports the stored model again through the same registry, so it meshes with the same values. No other package sets a deflection.

So the deflection is tied to the model size, not to the voxel spacing `h` of the analysis. With automatic spacing, `h` follows the thinnest wall, so the ratio `deflection / h = 1e-3 x diagonal / h` grows with the size of the model and with how thin its thinnest wall is: from 0.01 to 0.05 for the T0 solids below, 0.425 for the 4 mm tube, and above 1 for a large part with a thin wall (a 1 m diagonal with a 0.7 mm voxel gives 1.4).

## Method

Summary of the tool docstring:

1. Each case is built as an exact OCCT solid, written to STEP (AP214, millimeters) and read back with `StepReader`, the path of `mrf import` and of the app.
2. The default import gets a voxel grid with automatic spacing, as `mrf analyze` does. Its requested spacing (times `--spacing-factor`) is kept for every other row of the case, so that only the tessellation changes between rows; `h` is the largest voxel edge of that grid. The bounding-box alignment still follows the bounding box of each mesh, as in the analysis.
3. The file is read again with `relative_linear_deflection = ratio x h / diagonal` for each ratio (deflection / h) of 0.003 to 3, and once at the reader's default (row `default`). The reference row uses the ratio 0.001.
4. For each row, the tool records the surface mesh (enclosed volume and area against the exact B-rep; for the tube the smallest wall of the mesh itself, measured as in `tools/bench_tessellation.py`) and what the analysis uses: the voxel volume, the modulus of the whole casting (`casting_modulus`, voxel volume over mesh area) and the thinnest-wall estimate of the grid (`WallEstimate.thickness_m`).

Units of the columns:

- *mesh shift vox*, *voxel shift vox*: a volume difference against the exact solid as the equivalent shift of the whole surface, `dV / (A x h)` with the exact area `A`, in voxels. *voxel change vox* is the same against the reference row, so it is the part of the voxel volume change that comes from the tessellation.
- *wall error vox*: thinnest-wall estimate minus the exact wall, over `h`. *wall change vox*: the same against the reference row. *mesh wall error vox* (tube only): smallest wall of the mesh minus the exact wall, over `h`.
- *modulus dev %*: against the exact `V/A` of the B-rep. *modulus change %*: against the reference row.

The reference row shows the voxel error itself (its tessellation error is at most 0.0005 voxels of surface shift). The columns of the other rows show how much the tessellation adds to it.

Cases, all test geometry (nothing here is a physical constant or a validation result): the T0 cube, cylinder and sphere of 100 mm (edge, height and diameter) and the T0 L, T and X junctions with 20 mm plates and 100 mm span, the sizes of `tools/m0_acceptance_report.py`; and a tube with outer radius 100 mm and a 4 mm wall (the tube of #240 point 8, see `docs/measurements/step-tessellation.md`), 100 mm tall instead of 600 mm to keep the grid small. The thinnest wall is the edge or diameter for the cube, cylinder and sphere, the plate thickness for the junctions, and the wall for the tube.

Machine: Linux container (cloud session), Intel Xeon Processor @ 2.10 GHz, 4 cores, 15 GiB RAM; Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1, OCP (`cadquery-ocp-novtk`) 8.0.1.1. No grid generation gave a warning.

## Results at the automatic spacing

Surface mesh:

| case | row | deflection mm | h mm | deflection / h | triangles | mesh volume dev % | mesh area dev % | mesh shift vox | mesh wall error vox |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| cube | reference | 0.01667 | 16.667 | 0.001 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | default | 0.1732 | 16.667 | 0.0104 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | ratio | 0.05 | 16.667 | 0.003 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | ratio | 0.1667 | 16.667 | 0.01 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | ratio | 0.5 | 16.667 | 0.03 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | ratio | 1.667 | 16.667 | 0.1 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | ratio | 5 | 16.667 | 0.3 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | ratio | 16.67 | 16.667 | 1 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cube | ratio | 50 | 16.667 | 3 | 12 | +0.000 | +0.000 | +0.0000 |  |
| cylinder | reference | 0.01429 | 14.286 | 0.001 | 740 | -0.019 | -0.010 | -0.0002 |  |
| cylinder | default | 0.1732 | 14.286 | 0.0121 | 212 | -0.225 | -0.113 | -0.0026 |  |
| cylinder | ratio | 0.04286 | 14.286 | 0.003 | 428 | -0.056 | -0.028 | -0.0007 |  |
| cylinder | ratio | 0.1429 | 14.286 | 0.01 | 232 | -0.189 | -0.094 | -0.0022 |  |
| cylinder | ratio | 0.4286 | 14.286 | 0.03 | 132 | -0.568 | -0.284 | -0.0066 |  |
| cylinder | ratio | 1.429 | 14.286 | 0.1 | 100 | -0.970 | -0.486 | -0.0113 |  |
| cylinder | ratio | 4.286 | 14.286 | 0.3 | 100 | -0.970 | -0.486 | -0.0113 |  |
| cylinder | ratio | 14.29 | 14.286 | 1 | 100 | -0.970 | -0.486 | -0.0113 |  |
| cylinder | ratio | 42.86 | 14.286 | 3 | 100 | -0.970 | -0.486 | -0.0113 |  |
| sphere | reference | 0.01429 | 14.286 | 0.001 | 34984 | -0.042 | -0.023 | -0.0005 |  |
| sphere | default | 0.1732 | 14.286 | 0.0121 | 2834 | -0.506 | -0.275 | -0.0059 |  |
| sphere | ratio | 0.04286 | 14.286 | 0.003 | 11778 | -0.125 | -0.067 | -0.0015 |  |
| sphere | ratio | 0.1429 | 14.286 | 0.01 | 3510 | -0.410 | -0.223 | -0.0048 |  |
| sphere | ratio | 0.4286 | 14.286 | 0.03 | 1194 | -1.196 | -0.625 | -0.0139 |  |
| sphere | ratio | 1.429 | 14.286 | 0.1 | 358 | -3.831 | -2.009 | -0.0447 |  |
| sphere | ratio | 4.286 | 14.286 | 0.3 | 304 | -4.698 | -2.247 | -0.0548 |  |
| sphere | ratio | 14.29 | 14.286 | 1 | 304 | -4.698 | -2.247 | -0.0548 |  |
| sphere | ratio | 42.86 | 14.286 | 3 | 304 | -4.698 | -2.247 | -0.0548 |  |
| l_junction | reference | 0.003571 | 3.571 | 0.001 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | default | 0.1732 | 3.571 | 0.0485 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | ratio | 0.01071 | 3.571 | 0.003 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | ratio | 0.03571 | 3.571 | 0.01 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | ratio | 0.1071 | 3.571 | 0.03 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | ratio | 0.3571 | 3.571 | 0.1 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | ratio | 1.071 | 3.571 | 0.3 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | ratio | 3.571 | 3.571 | 1 | 20 | +0.000 | +0.000 | +0.0000 |  |
| l_junction | ratio | 10.71 | 3.571 | 3 | 20 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | reference | 0.003571 | 3.571 | 0.001 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | default | 0.1732 | 3.571 | 0.0485 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | ratio | 0.01071 | 3.571 | 0.003 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | ratio | 0.03571 | 3.571 | 0.01 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | ratio | 0.1071 | 3.571 | 0.03 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | ratio | 0.3571 | 3.571 | 0.1 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | ratio | 1.071 | 3.571 | 0.3 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | ratio | 3.571 | 3.571 | 1 | 28 | +0.000 | +0.000 | +0.0000 |  |
| t_junction | ratio | 10.71 | 3.571 | 3 | 28 | +0.000 | +0.000 | +0.0000 |  |
| x_junction | reference | 0.003571 | 3.571 | 0.001 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | default | 0.1732 | 3.571 | 0.0485 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | ratio | 0.01071 | 3.571 | 0.003 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | ratio | 0.03571 | 3.571 | 0.01 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | ratio | 0.1071 | 3.571 | 0.03 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | ratio | 0.3571 | 3.571 | 0.1 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | ratio | 1.071 | 3.571 | 0.3 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | ratio | 3.571 | 3.571 | 1 | 44 | -0.000 | -0.000 | -0.0000 |  |
| x_junction | ratio | 10.71 | 3.571 | 3 | 44 | -0.000 | -0.000 | -0.0000 |  |
| tube_r100_w4 | reference | 0.0007067 | 0.707 | 0.001 | 9360 | -0.000 | -0.000 | -0.0000 | -0.00 |
| tube_r100_w4 | default | 0.3 | 0.707 | 0.425 | 460 | -0.114 | -0.052 | -0.0031 | -0.21 |
| tube_r100_w4 | ratio | 0.00212 | 0.707 | 0.003 | 5408 | -0.001 | -0.000 | -0.0000 | -0.00 |
| tube_r100_w4 | ratio | 0.007067 | 0.707 | 0.01 | 2964 | -0.003 | -0.001 | -0.0001 | -0.00 |
| tube_r100_w4 | ratio | 0.0212 | 0.707 | 0.03 | 1712 | -0.008 | -0.004 | -0.0002 | -0.01 |
| tube_r100_w4 | ratio | 0.07067 | 0.707 | 0.1 | 940 | -0.018 | -0.012 | -0.0005 | -0.05 |
| tube_r100_w4 | ratio | 0.212 | 0.707 | 0.3 | 544 | -0.040 | -0.036 | -0.0011 | -0.15 |
| tube_r100_w4 | ratio | 0.7067 | 0.707 | 1 | 300 | -0.162 | -0.119 | -0.0044 | -0.48 |
| tube_r100_w4 | ratio | 2.12 | 0.707 | 3 | 208 | -0.970 | -0.271 | -0.0264 | -0.04 |

What the analysis uses:

| case | row | deflection / h | voxel volume dev % | voxel shift vox | voxel change vox | modulus dev % | modulus change % | wall estimate mm | wall error vox | wall change vox |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cube | reference | 0.001 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | default | 0.0104 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | ratio | 0.003 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | ratio | 0.01 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | ratio | 0.03 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | ratio | 0.1 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | ratio | 0.3 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | ratio | 1 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cube | ratio | 3 | -0.000 | -0.000 | +0.000 | -0.000 | +0.000 | 100.000 | +0.00 | +0.00 |
| cylinder | reference | 0.001 | -3.871 | -0.045 | +0.000 | -3.862 | +0.000 | 91.906 | -0.57 | +0.00 |
| cylinder | default | 0.0121 | -4.020 | -0.047 | -0.002 | -3.912 | -0.052 | 91.819 | -0.57 | -0.01 |
| cylinder | ratio | 0.003 | -3.857 | -0.045 | +0.000 | -3.830 | +0.033 | 91.914 | -0.57 | +0.00 |
| cylinder | ratio | 0.01 | -3.960 | -0.046 | -0.001 | -3.869 | -0.007 | 91.862 | -0.57 | -0.00 |
| cylinder | ratio | 0.03 | -4.268 | -0.050 | -0.005 | -3.995 | -0.138 | 91.676 | -0.58 | -0.02 |
| cylinder | ratio | 0.1 | -4.558 | -0.053 | -0.008 | -4.093 | -0.240 | 91.507 | -0.59 | -0.03 |
| cylinder | ratio | 0.3 | -4.558 | -0.053 | -0.008 | -4.093 | -0.240 | 91.507 | -0.59 | -0.03 |
| cylinder | ratio | 1 | -4.558 | -0.053 | -0.008 | -4.093 | -0.240 | 91.507 | -0.59 | -0.03 |
| cylinder | ratio | 3 | -4.558 | -0.053 | -0.008 | -4.093 | -0.240 | 91.507 | -0.59 | -0.03 |
| sphere | reference | 0.001 | -0.359 | -0.004 | +0.000 | -0.336 | +0.000 | 91.901 | -0.57 | +0.00 |
| sphere | default | 0.0121 | -0.668 | -0.008 | -0.004 | -0.394 | -0.058 | 91.758 | -0.58 | -0.01 |
| sphere | ratio | 0.003 | -0.402 | -0.005 | -0.001 | -0.336 | +0.000 | 91.878 | -0.57 | -0.00 |
| sphere | ratio | 0.01 | -0.536 | -0.006 | -0.002 | -0.313 | +0.023 | 91.813 | -0.57 | -0.01 |
| sphere | ratio | 0.03 | -0.632 | -0.007 | -0.003 | -0.007 | +0.330 | 91.765 | -0.58 | -0.01 |
| sphere | ratio | 0.1 | -3.245 | -0.038 | -0.034 | -1.261 | -0.928 | 89.634 | -0.73 | -0.16 |
| sphere | ratio | 0.3 | -5.117 | -0.060 | -0.056 | -2.937 | -2.609 | 88.924 | -0.78 | -0.21 |
| sphere | ratio | 1 | -5.117 | -0.060 | -0.056 | -2.937 | -2.609 | 88.924 | -0.78 | -0.21 |
| sphere | ratio | 3 | -5.117 | -0.060 | -0.056 | -2.937 | -2.609 | 88.924 | -0.78 | -0.21 |
| l_junction | reference | 0.001 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | default | 0.0485 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | ratio | 0.003 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | ratio | 0.01 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | ratio | 0.03 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | ratio | 0.1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | ratio | 0.3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | ratio | 1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| l_junction | ratio | 3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | reference | 0.001 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | default | 0.0485 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | ratio | 0.003 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | ratio | 0.01 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | ratio | 0.03 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | ratio | 0.1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | ratio | 0.3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | ratio | 1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| t_junction | ratio | 3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | reference | 0.001 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | default | 0.0485 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | ratio | 0.003 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | ratio | 0.01 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | ratio | 0.03 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | ratio | 0.1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | ratio | 0.3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | ratio | 1 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| x_junction | ratio | 3 | +6.293 | +0.134 | +0.000 | +6.293 | +0.000 | 21.429 | +0.40 | +0.00 |
| tube_r100_w4 | reference | 0.001 | +0.578 | +0.016 | +0.000 | +0.578 | +0.000 | 3.534 | -0.66 | +0.00 |
| tube_r100_w4 | default | 0.425 | +0.066 | +0.002 | -0.014 | +0.118 | -0.457 | 3.528 | -0.67 | -0.01 |
| tube_r100_w4 | ratio | 0.003 | +0.577 | +0.016 | -0.000 | +0.578 | -0.000 | 3.534 | -0.66 | -0.00 |
| tube_r100_w4 | ratio | 0.01 | +0.574 | +0.016 | -0.000 | +0.576 | -0.002 | 3.533 | -0.66 | -0.00 |
| tube_r100_w4 | ratio | 0.03 | +0.740 | +0.020 | +0.004 | +0.744 | +0.165 | 3.534 | -0.66 | +0.00 |
| tube_r100_w4 | ratio | 0.1 | +0.511 | +0.014 | -0.002 | +0.523 | -0.054 | 3.533 | -0.66 | -0.00 |
| tube_r100_w4 | ratio | 0.3 | +0.378 | +0.010 | -0.005 | +0.414 | -0.163 | 3.532 | -0.66 | -0.00 |
| tube_r100_w4 | ratio | 1 | -0.100 | -0.003 | -0.018 | +0.019 | -0.555 | 3.534 | -0.66 | +0.00 |
| tube_r100_w4 | ratio | 3 | -0.539 | -0.015 | -0.030 | -0.269 | -0.842 | 3.533 | -0.66 | -0.00 |

## Results on a three times finer grid (cylinder and sphere)

At the automatic spacing the cylinder and the sphere have only about 7 voxels across, so a single voxel decides much of their voxel volume. The same measurement on a grid with a third of the spacing (`--spacing-factor 0.333333`, `h` = 5 mm) checks that the ratio `deflection / h`, not the absolute deflection, governs the effect:

| case | row | deflection mm | h mm | deflection / h | triangles | mesh volume dev % | mesh area dev % | mesh shift vox | mesh wall error vox |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| cylinder | reference | 0.005 | 5.000 | 0.001 | 1256 | -0.007 | -0.003 | -0.0002 |  |
| cylinder | default | 0.1732 | 5.000 | 0.0346 | 212 | -0.225 | -0.113 | -0.0075 |  |
| cylinder | ratio | 0.015 | 5.000 | 0.003 | 724 | -0.020 | -0.010 | -0.0007 |  |
| cylinder | ratio | 0.05 | 5.000 | 0.01 | 396 | -0.066 | -0.033 | -0.0022 |  |
| cylinder | ratio | 0.15 | 5.000 | 0.03 | 228 | -0.195 | -0.098 | -0.0065 |  |
| cylinder | ratio | 0.5 | 5.000 | 0.1 | 124 | -0.641 | -0.321 | -0.0214 |  |
| cylinder | ratio | 1.5 | 5.000 | 0.3 | 100 | -0.970 | -0.486 | -0.0323 |  |
| cylinder | ratio | 5 | 5.000 | 1 | 100 | -0.970 | -0.486 | -0.0323 |  |
| cylinder | ratio | 15 | 5.000 | 3 | 100 | -0.970 | -0.486 | -0.0323 |  |
| sphere | reference | 0.005 | 5.000 | 0.001 | 100518 | -0.015 | -0.008 | -0.0005 |  |
| sphere | default | 0.1732 | 5.000 | 0.0346 | 2834 | -0.506 | -0.275 | -0.0169 |  |
| sphere | ratio | 0.015 | 5.000 | 0.003 | 33504 | -0.044 | -0.024 | -0.0015 |  |
| sphere | ratio | 0.05 | 5.000 | 0.01 | 10106 | -0.145 | -0.077 | -0.0048 |  |
| sphere | ratio | 0.15 | 5.000 | 0.03 | 3276 | -0.439 | -0.239 | -0.0146 |  |
| sphere | ratio | 0.5 | 5.000 | 0.1 | 976 | -1.433 | -0.782 | -0.0478 |  |
| sphere | ratio | 1.5 | 5.000 | 0.3 | 358 | -3.831 | -2.009 | -0.1277 |  |
| sphere | ratio | 5 | 5.000 | 1 | 304 | -4.698 | -2.247 | -0.1566 |  |
| sphere | ratio | 15 | 5.000 | 3 | 304 | -4.698 | -2.247 | -0.1566 |  |

| case | row | deflection / h | voxel volume dev % | voxel shift vox | voxel change vox | modulus dev % | modulus change % | wall estimate mm | wall error vox | wall change vox |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cylinder | reference | 0.001 | +0.582 | +0.019 | +0.000 | +0.586 | +0.000 | 94.338 | -1.13 | +0.00 |
| cylinder | default | 0.0346 | +0.416 | +0.014 | -0.006 | +0.529 | -0.056 | 94.225 | -1.15 | -0.02 |
| cylinder | ratio | 0.003 | +0.571 | +0.019 | -0.000 | +0.581 | -0.005 | 94.330 | -1.13 | -0.00 |
| cylinder | ratio | 0.01 | +0.586 | +0.020 | +0.000 | +0.619 | +0.033 | 94.340 | -1.13 | +0.00 |
| cylinder | ratio | 0.03 | +0.438 | +0.015 | -0.005 | +0.537 | -0.049 | 94.240 | -1.15 | -0.02 |
| cylinder | ratio | 0.1 | +0.586 | +0.020 | +0.000 | +0.910 | +0.322 | 94.340 | -1.13 | +0.00 |
| cylinder | ratio | 0.3 | -0.147 | -0.005 | -0.024 | +0.340 | -0.244 | 93.846 | -1.23 | -0.10 |
| cylinder | ratio | 1 | -0.147 | -0.005 | -0.024 | +0.340 | -0.244 | 93.846 | -1.23 | -0.10 |
| cylinder | ratio | 3 | -0.147 | -0.005 | -0.024 | +0.340 | -0.244 | 93.846 | -1.23 | -0.10 |
| sphere | reference | 0.001 | +0.833 | +0.028 | +0.000 | +0.841 | +0.000 | 92.733 | -1.45 | +0.00 |
| sphere | default | 0.0346 | +0.500 | +0.017 | -0.011 | +0.777 | -0.063 | 92.581 | -1.48 | -0.03 |
| sphere | ratio | 0.003 | +0.833 | +0.028 | -0.000 | +0.857 | +0.016 | 92.732 | -1.45 | -0.00 |
| sphere | ratio | 0.01 | +0.757 | +0.025 | -0.003 | +0.835 | -0.006 | 92.696 | -1.46 | -0.01 |
| sphere | ratio | 0.03 | +0.545 | +0.018 | -0.010 | +0.786 | -0.055 | 92.602 | -1.48 | -0.03 |
| sphere | ratio | 0.1 | -0.305 | -0.010 | -0.038 | +0.480 | -0.358 | 91.652 | -1.67 | -0.22 |
| sphere | ratio | 0.3 | -3.853 | -0.128 | -0.156 | -1.881 | -2.700 | 90.308 | -1.94 | -0.48 |
| sphere | ratio | 1 | -4.179 | -0.139 | -0.167 | -1.977 | -2.794 | 91.005 | -1.80 | -0.35 |
| sphere | ratio | 3 | -4.179 | -0.139 | -0.167 | -1.977 | -2.794 | 91.005 | -1.80 | -0.35 |

## What the numbers show

- **Planar faces are exact at any deflection.** The cube and the L, T and X junctions give the same 12 to 44 triangles and identical voxel results for every ratio up to 3. Their voxel error (+6.3 % volume and +0.40 voxels of wall for the junctions) is all from the grid.
- **The angular deflection caps the error on these radii.** Above a ratio of about 0.1 (cylinder) or 0.3 (sphere), on the automatic grid, the triangle count stops falling (100 and 304) and nothing changes any more: the 0.5 rad angle is then the stricter limit. On the finer grid the cap comes at a ratio of 0.3 (cylinder) and 1 (sphere). It limits the sagitta to about 3 % of the radius, and a larger linear deflection is then ignored.
- **The mesh error scales with `deflection / h`.** The mesh surface shift, the mesh area and the mesh volume grow about in proportion to the ratio until the angular cap; on both grids the sphere's shift is about 0.47 voxels times the ratio and the cylinder's about 0.22. The tube's own wall gets thinner by up to about half the deflection: -0.05 voxels at a ratio of 0.1, -0.15 at 0.3, -0.48 at 1 (the default gives -0.21 voxels, 0.15 mm). At a ratio of 3 it is only -0.04 voxels, because the error depends on how the outer and inner facets line up; #399 saw the same.
- **The thinnest-wall estimate is affected from a ratio of 0.1 on.** Up to 0.03 its change stays within 0.03 voxels on both grids. At 0.1 the sphere's estimate drops by 0.16 voxels (automatic grid) and 0.22 voxels (finer grid), and at 0.3 by up to 0.48 voxels, comparable to the voxel error of the estimate itself (-0.57 to -1.45 voxels on these curved solids; the stated uncertainty is 2 voxels). The tube's estimate did not move at any ratio (at most 0.01 voxels).
- **The modulus is where the tessellation is seen first.** The modulus divides the voxel volume by the area of the mesh, and the mesh area is low by about 0.7 (sphere) and 0.3 (cylinder) times `deflection / R` (`R` the radius). With few voxels across, the voxel count also jumps when the tessellation moves the bounding box and with it the grid. At a ratio of 0.01 the modulus changes by at most 0.033 % in every case and on both grids. At 0.03 it changes by up to 0.33 % (sphere, automatic grid) and 0.17 % (tube), and at 0.1 by up to 0.93 % (sphere). The voxel error of the modulus in the reference rows is 0.34 % (sphere, automatic grid) to 6.3 % (junctions).
- **The default is fine for compact solids and too coarse for a thin wall in a large part.** For the T0 solids the default gives ratios of 0.01 to 0.05, and its effect stays at most 0.063 % on the modulus and 0.03 voxels on the wall estimate. For the tube it gives a ratio of 0.425, a modulus change of -0.46 %, and a mesh wall 0.21 voxels too thin. The ratio grows with the model size over the thinnest wall, so a larger part with a thin wall goes past a ratio of 1.

Not measured: real castings or STEP files from other CAD programs, fillets and other small radii, assemblies, the angular deflection (kept at 0.5 rad), and other alignments than the default bounding-box alignment. The shapes and sizes were chosen here, so these numbers do not bound real castings.

## Conclusion and proposed value

The criterion, chosen here, is that the tessellation must add at most about a tenth of the voxel error to each quantity the analysis uses. That holds for a linear deflection of **at most 0.01 of the voxel spacing** (`deflection / h <= 0.01`). At that ratio, in every measured case and on both grids:

- the mesh surface shifts by at most 0.005 voxels;
- the voxel volume changes by at most 0.003 voxels of surface shift;
- the thinnest-wall estimate changes by at most 0.01 voxels, against a voxel error of 0.40 to 1.45 voxels;
- the tube's own wall changes by less than 0.005 voxels;
- the modulus changes by at most 0.033 %, against a voxel error of 0.34 to 6.3 %.

At a ratio of 0.03 the wall estimate is still unaffected, but the modulus changes by up to 0.33 % (sphere), as much as that case's voxel error. From 0.1 on, the wall estimate moves too. The angular deflection of 0.5 rad can stay. With a linear deflection of `0.01 h` it is the stricter limit only for radii below about a third of a voxel, which the grid does not resolve anyway.

Cost: at a ratio of 0.01 the sphere has 3 510 triangles on the automatic grid and 10 106 on the finer one (2 834 at the default), and the 4 mm tube has 2 964 (460 at the default).

The value is relative to the voxel spacing, which `StepReader` does not know when it imports the file. How to wire it in is partner B's decision (issue #558). For example, the analysis could tessellate again with `0.01 h` once it has chosen `h`. Or the import could derive the deflection from a given thinnest wall: with automatic spacing `h <= t / 4` (`MIN_VOXELS_ACROSS_WALL = 4`), so `0.01 h` is at most `0.0025 t`. A relative deflection of the diagonal cannot meet the value: it would need fewer than 10 voxels across the diagonal.

**Proposed value:** linear deflection of the STEP tessellation `<= 0.01 x voxel spacing` (dimensionless ratio 0.01; ratios measured here: 0.003 to 3; angular deflection unchanged at 0.5 rad).

**Open question for Rafał (AGENTS.md rule 4):** `docs/theory/refs.bib` has no source for this tolerance, and I know of no literature value for it: it is a numerical setting of our own method. May this page, a documented own measurement in `docs/theory/`, be the source of the value as a `data/constants` entry? If not, the entry stays `TODO(source)` and the current default stays unchanged.
