# STEP interoperability with FreeCAD (headless)

Workflow: [`.github/workflows/step-interop.yml`](../../.github/workflows/step-interop.yml)
(on pull requests that touch the code it runs or the check itself, weekly, and on demand; the
`pull_request` paths in the workflow file list what counts as that code).
Script: [`tools/step_interop_freecad.py`](../../tools/step_interop_freecad.py), with the probe
that runs inside FreeCAD, [`tools/step_interop_freecad_probe.py`](../../tools/step_interop_freecad_probe.py).

## This is not the independent second-program check

FreeCAD uses the same geometry kernel as mrFOUNDRY: OpenCASCADE (OCCT). A STEP file that
FreeCAD reads therefore does not show that a program with a different kernel reads it. The M1
criterion "STEP opens in >= 2 CAD programs" still needs the manual check in a program with an
independent kernel (the choice and the check are partner B's). What this check adds is a
repeatable, automatic test of our STEP writer and reader against a second application with its
own STEP translation code and its own OCCT build, which catches regressions of the export.

## Manual check in Onshape (M1)

Decision by partner B (2026-12-07): the second CAD program for the manual STEP check is Onshape.
FreeCAD is not used for this, because it reads STEP through OCCT, the same kernel as ours, so it
is not an independent reader.

**Status: not yet done.** The check is to be run by a person with an Onshape account. The results
table below is empty.

**Why a second, non-OCCT reader.** Onshape runs on the Parasolid modeling kernel, which is a
different kernel from OCCT. A file that Onshape reads with its own STEP translation is evidence of
interoperability that FreeCAD cannot give (see above). Source: Onshape Help, "Importing Files",
<https://cad.onshape.com/help/Content/uploadfiles.htm>, which says "Onshape and SOLIDWORKS both run
on the Parasolid modeling kernel". Onshape's supported formats page lists STEP (AP203, AP214, AP242)
for import of parts: <https://cad.onshape.com/help/Content/File/supported_file_formats.htm>.

**Which files to check.** The same files that the CI check produces: the `ours/` folder of the
`step-interop` artifact (the workflow uploads `${{ runner.temp }}/step-interop`). It holds, for each
of the five test solids, `<name>.AP214.step` and `<name>.AP242.step`, ten files in total. The
`fc/` and `back/` folders (written by FreeCAD) are not part of this manual check. Use the
`report.json` in the same artifact as the reference: its `expected_volume_m3` values come from our
code (`shape_signature`).

**What to record, per file:**

1. Validity: whether Onshape imports the file without an error, and any warning it shows
   (quote the message).
2. Solid count: the number of parts that the import creates (expected 1).
3. Face count: the number of faces, if Onshape shows it. TODO(source): confirm where Onshape shows
   face counts.
4. Volume: from Onshape's mass properties of the imported part, compared with `expected_volume_m3`
   from `report.json` using the same relative tolerance as above, `STEP_VERIFY_RTOL` = 1e-6
   (relative). Record the volume with the number of digits Onshape displays. If the display has
   fewer digits than needed for 1e-6, say so and do not claim the tolerance was met.
   TODO(source): confirm Onshape's displayed precision for mass properties.

Record the Onshape version or date of the test, the file name, and the result in the table below.

| file | valid (import without error) | solids | faces | volume (m3, as displayed) | expected volume (m3, report.json) | relative difference | notes |
|---|---|---|---|---|---|---|---|
| box_with_cylinder.AP214 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| box_with_cylinder.AP242 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| t0_l_junction.AP214 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| t0_l_junction.AP242 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| t0_cylinder.AP214 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| t0_cylinder.AP242 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| t0_sphere.AP214 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| t0_sphere.AP242 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| casting_with_riser.AP214 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| casting_with_riser.AP242 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| t1_placeholder.AP214 | TODO | TODO | TODO | TODO | TODO | TODO | TODO (PLACEHOLDER solid, not real T1 geometry) |
| t1_placeholder.AP242 | TODO | TODO | TODO | TODO | TODO | TODO | TODO (PLACEHOLDER solid, not real T1 geometry) |
| t4_placeholder.AP214 | TODO | TODO | TODO | TODO | TODO | TODO | TODO (PLACEHOLDER solid, not real T4 geometry) |
| t4_placeholder.AP242 | TODO | TODO | TODO | TODO | TODO | TODO | TODO (PLACEHOLDER solid, not real T4 geometry) |

The M1 criterion "STEP opens in >= 2 CAD programs" is met only when this table is filled in and
the results are recorded here.

## What is checked

Test solids (built with `mrf-cad`, all in meters): the demo box with a cylinder
(`make_box_with_cylinder`) and three T0 solids (`make_t0_solid`): an L junction, a cylinder and a
sphere. Another solid is a casting fused with a cylindrical riser (`make_cylindrical_riser` +
`fuse_with_casting`): a 0.2 x 0.15 x 0.1 m box, riser 0.06 m in diameter and 0.09 m high, neck
0.04 m in diameter and 0.015 m high (test dimensions, TODO(source): none). The same box fused
with two cylindrical risers on its top face (model `casting_with_two_risers`, built with
`build_risers`) and the two risers alone as a compound of two separate solids (model
`riser_solids`, built with `riser_solids_from_specs`), both from `mrf-cad/risers.py` and both from
the same two `RiserSpec` version 1 records (`riser_specs` in the tool): riser `with_neck` is 0.06 m in diameter and 0.09 m high with a neck 0.04 m in
diameter and 0.015 m high at (0.05, 0.075, 0.1) m, riser `without_neck` is 0.05 m in diameter and 0.08 m high
without a neck at (0.15, 0.075, 0.1) m (test dimensions, the same as
`mrf-cad/tests/test_casting_with_risers.py`, TODO(source): none). The runs up to and including the
2026-12-09 run below built these two models from `CylinderRiserGeometry` with `casting_with_risers`
and `riser_solids`; the solids are the same (`tools/tests/test_step_interop_freecad_riser_spec.py` compares them). Two more solids are the PLACEHOLDER T1 and T4 solids (`t1_placeholder`, `t4_placeholder`, `make_placeholder_solid` in `mrf-cad/placeholder_parts.py`): not real T1/T4 geometry, only the envelope comes from PLAN.md. The input STEP file of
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

## Run with the PLACEHOLDER T1 and T4 solids (2026-12-08)

Run [47963950219](https://github.com/mrapp-pl/mrfoundry/actions/runs/47963950219) (job
147133055279, workflow "STEP interop", pull request #338, branch `test/j2-placeholder-freecad`):
green. FreeCAD 26.3.0, build 20261203. Tolerance 1e-6. All 28 checks of the run passed (the 20 of
the first run plus the 8 below). `t1_placeholder` and `t4_placeholder` are PLACEHOLDER solids
(`make_placeholder_solid`), not real T1/T4 geometry: only the envelope comes from PLAN.md. Values
from the run log:

| check | file | solids | faces | volume (m3) | relative difference |
|---|---|---|---|---|---|
| ours -> FreeCAD | t1_placeholder.AP214 | 1 | 5 | 0.003298672286 | 6.71e-15 |
| ours -> FreeCAD | t1_placeholder.AP242 | 1 | 5 | 0.003298672286 | 6.71e-15 |
| ours -> FreeCAD | t4_placeholder.AP214 | 1 | 52 | 0.009024 | 1.54e-15 |
| ours -> FreeCAD | t4_placeholder.AP242 | 1 | 52 | 0.009024 | 1.54e-15 |
| FreeCAD -> ours | t1_placeholder.AP214 | 1 | 5 | 0.003298672286 | 6.44e-15 |
| FreeCAD -> ours | t1_placeholder.AP242 | 1 | 5 | 0.003298672286 | 6.44e-15 |
| FreeCAD -> ours | t4_placeholder.AP214 | 1 | 52 | 0.009024 | 9.61e-16 |
| FreeCAD -> ours | t4_placeholder.AP242 | 1 | 52 | 0.009024 | 9.61e-16 |

Timing from the log timestamps: the forward `mrf import` of `t4_placeholder.step` started at
01:37:43 and the FreeCAD step started at about 01:37:47, so `mrf import` plus two `mrf export-step`
runs of the T4 placeholder took about 4 s on the runner.

## Run with the two-riser casting and riser_solids (2026-12-09)

Run [48292940562](https://github.com/mrapp-pl/mrfoundry/actions/runs/48292940562) (job
148264844778, workflow "STEP interop", pull request #519, branch
`feat/step-interop-freecad-riser-models`): green. FreeCAD 26.3.0, build 20261203. Tolerance 1e-6.
All 36 checks of the run passed (the 28 of the earlier runs plus the 8 below). `riser_solids` is a
compound of two separate solids, so its rows show 2 solids; every other solid of the run is one
solid. Values from the run log:

| check | file | solids | faces | volume (m3) | relative difference |
|---|---|---|---|---|---|
| ours -> FreeCAD | casting_with_two_risers.AP214 | 1 | 12 | 0.003430398194 | 3.03e-15 |
| ours -> FreeCAD | casting_with_two_risers.AP242 | 1 | 12 | 0.003430398194 | 3.03e-15 |
| ours -> FreeCAD | riser_solids.AP214 | 2 | 8 | 0.0004303981935 | 1.45e-14 |
| ours -> FreeCAD | riser_solids.AP242 | 2 | 8 | 0.0004303981935 | 1.45e-14 |
| FreeCAD -> ours | casting_with_two_risers.AP214 | 1 | 12 | 0.003430398194 | 2.91e-15 |
| FreeCAD -> ours | casting_with_two_risers.AP242 | 1 | 12 | 0.003430398194 | 2.91e-15 |
| FreeCAD -> ours | riser_solids.AP214 | 2 | 8 | 0.0004303981935 | 1.42e-14 |
| FreeCAD -> ours | riser_solids.AP242 | 2 | 8 | 0.0004303981935 | 1.42e-14 |
