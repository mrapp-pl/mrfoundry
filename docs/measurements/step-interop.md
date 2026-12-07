# STEP interoperability with FreeCAD (headless)

Workflow: [`.github/workflows/step-interop.yml`](../../.github/workflows/step-interop.yml)
(on pull requests that touch `packages/mrf-cad/**` or the check itself, weekly, and on demand).
Script: [`tools/step_interop_freecad.py`](../../tools/step_interop_freecad.py), with the probe
that runs inside FreeCAD, [`tools/step_interop_freecad_probe.py`](../../tools/step_interop_freecad_probe.py).

## This is not the independent second-program check

FreeCAD uses the same geometry kernel as mrFOUNDRY: OpenCASCADE (OCCT). A STEP file that
FreeCAD reads therefore does not show that a program with a different kernel reads it. The M1
criterion "STEP opens in >= 2 CAD programs" still needs the manual check in a program with an
independent kernel (the choice and the check are Maciej's). What this check adds is a
repeatable, automatic test of our STEP writer and reader against a second application with its
own STEP translation code and its own OCCT build, which catches regressions of the export.

## What is checked

Test solids (built with `mrf-cad`, all in meters): the demo box with a cylinder
(`make_box_with_cylinder`) and three T0 solids (`make_t0_solid`): an L junction, a cylinder and a
sphere. A fifth solid is a casting fused with a cylindrical riser (`make_cylindrical_riser` +
`fuse_with_casting`): a 0.2 x 0.15 x 0.1 m box, riser 0.06 m in diameter and 0.09 m high, neck
0.04 m in diameter and 0.015 m high (test dimensions, TODO(source): none). The input STEP file of
each is written with `write_step(verify=True)`. Area is not compared: the check and its probe
measure validity, solids, faces and volume.

1. `mrf import` the file into a `.mrcast` project, then `mrf export-step` it as AP214 and as
   AP242 (two files per solid).
2. FreeCAD (`freecadcmd`, `Part.read`) opens every exported file. Checks, against what our code
   reports for the solid we built (`shape_signature`):
   - the shape is valid (`isValid()`);
   - number of solids and number of faces are equal;
   - volume is within a relative tolerance.
3. Reverse direction: FreeCAD writes each shape it read as a STEP file (`exportStep`); that file
   goes through `mrf import` and `mrf export-step`, and the solid read back is compared with the
   original in the same way (solids, faces, volume).

The tolerance is `STEP_VERIFY_RTOL` = 1e-6 (relative), the repository's own bound for B-rep
volumes (documented at its definition in `mrf-cad/step_io.py`: B-rep volumes are numerical
integrals in OCCT, and the repository's round-trip tests measure changes of at most 5e-14).
Volumes are compared in-process from the STEP files, not from the 6-digit numbers that the CLI
prints.

The comparison functions are plain Python and unit tested without FreeCAD
(`tools/tests/test_step_interop_freecad.py`).

## FreeCAD installation

The official release AppImage, `FreeCAD_26.3-Linux-x86_64.AppImage`, pinned by version and
SHA-256 (the digest GitHub shows for the asset of release 26.3), unpacked with
`--appimage-extract` (runners have no FUSE). Sources:
<https://github.com/FreeCAD/FreeCAD/releases/tag/26.3> and <https://wiki.freecad.org/Download>.
`apt-get install freecad` was tried first and found no installation candidate on `ubuntu-latest`
(26.04) nor on `ubuntu-24.04` (runs of 2026-12-07). The version actually used is printed in the
log and in the report.

## First run (2026-12-07)

Run [47723006475](https://github.com/mrapp-pl/mrfoundry/actions/runs/47723006475) on the pull
request branch `ci/step-interop-freecad`: green. FreeCAD 26.3.0, build 20261203. Tolerance 1e-6.
All 16 checks passed (the casting_with_riser rows come from the later run 47885660022 on branch g9-step-interop-riser, 20 checks in total, all passed); every solid was valid with one solid. Values from the run log:

| check | file | solids | faces | volume (m3) | relative difference |
|---|---|---|---|---|---|
| ours -> FreeCAD | box_with_cylinder.AP214 | 1 | 8 | 0.0004502654825 | 3.97e-15 |
| ours -> FreeCAD | box_with_cylinder.AP242 | 1 | 8 | 0.0004502654825 | 3.97e-15 |
| ours -> FreeCAD | t0_l_junction.AP214 | 1 | 8 | 0.00018 | 0 |
| ours -> FreeCAD | t0_l_junction.AP242 | 1 | 8 | 0.00018 | 0 |
| ours -> FreeCAD | t0_cylinder.AP214 | 1 | 3 | 0.0002261946711 | 3.59e-16 |
| ours -> FreeCAD | t0_cylinder.AP242 | 1 | 3 | 0.0002261946711 | 3.59e-16 |
| ours -> FreeCAD | t0_sphere.AP214 | 1 | 1 | 0.0002680825731 | 2.02e-16 |
| ours -> FreeCAD | t0_sphere.AP242 | 1 | 1 | 0.0002680825731 | 2.02e-16 |
| ours -> FreeCAD | casting_with_riser.AP214 | 1 | 10 | 0.003273318561 | 2.91e-15 |
| ours -> FreeCAD | casting_with_riser.AP242 | 1 | 10 | 0.003273318561 | 2.91e-15 |
| FreeCAD -> ours | box_with_cylinder.AP214 | 1 | 8 | 0.0004502654825 | 3.85e-15 |
| FreeCAD -> ours | box_with_cylinder.AP242 | 1 | 8 | 0.0004502654825 | 3.85e-15 |
| FreeCAD -> ours | t0_l_junction.AP214 | 1 | 8 | 0.00018 | 0 |
| FreeCAD -> ours | t0_l_junction.AP242 | 1 | 8 | 0.00018 | 0 |
| FreeCAD -> ours | t0_cylinder.AP214 | 1 | 3 | 0.0002261946711 | 1.2e-16 |
| FreeCAD -> ours | t0_cylinder.AP242 | 1 | 3 | 0.0002261946711 | 1.2e-16 |
| FreeCAD -> ours | t0_sphere.AP214 | 1 | 1 | 0.0002680825731 | 2.02e-16 |
| FreeCAD -> ours | t0_sphere.AP242 | 1 | 1 | 0.0002680825731 | 2.02e-16 |
| FreeCAD -> ours | casting_with_riser.AP214 | 1 | 10 | 0.003273318561 | 2.65e-15 |
| FreeCAD -> ours | casting_with_riser.AP242 | 1 | 10 | 0.003273318561 | 2.65e-15 |

Later runs write the same table to the job summary and keep the STEP files and `report.json`
as the artifact `step-interop`.
