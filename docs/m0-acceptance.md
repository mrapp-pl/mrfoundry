# M0 acceptance suite

The M0 milestone has six acceptance criteria. The acceptance suite checks each of them on
the T0 reference solids (cube, cylinder, sphere, plate and the L, T and X junctions,
generated in code by `mrfoundry.geometry.t0`) and on the **default path**: the path the
`mrf` CLI and the desktop app take, with the automatic voxel spacing and the default
(bounding-box) grid alignment.

## How to run it

The report (a Markdown table with one row per criterion and T0 solid):

```sh
uv run python tools/m0_acceptance_report.py
uv run python tools/m0_acceptance_report.py --threads 4 --out m0-acceptance.md
uv run python tools/m0_acceptance_report.py --solids cube l_junction
```

The report is the only output on stdout. The progress lines (`importing ...`,
`analyzing ...`) and the list of failed criteria go to stderr, so redirecting stdout keeps
the report alone; `--out` also writes it to a file. The tool exits with status 1 when a
criterion fails, and with status 0 otherwise, including when a known gap is listed as a
pending decision.

The test suite (marker `acceptance`, file `tools/tests/test_m0_acceptance.py`):

```sh
uv run pytest -m acceptance
```

It takes a few seconds, so it is part of the default check (`uv run pytest -m "not slow"`).
The nightly job prints the report in its job summary.

## Nightly EDT benchmark

The Nightly workflow (`.github/workflows/nightly.yml`) runs the EDT benchmark
(`tools/bench_edt.py --t0`, T0 solids) 5 times (`EDT_BENCH_REPETITIONS`) and uploads the
artifact `edt-benchmark`, with `summary.json`, `report.md` and the single runs `run-*.json`. `tools/bench_compare.py`
reduces the runs to the median total time per case and records the spread across the
repetitions (`(max - min) / median`), so the runner's noise is measured first.

The summary is compared with the `edt-benchmark` artifact of the previous successful nightly
on the default branch. A median more than 20 % above it (`REGRESSION_THRESHOLD` in
`tools/bench_compare.py`) is reported as a `::warning::` annotation and in the report, but
only when the growth also exceeds the larger spread of the previous and the current summary,
so a rise within the runner's measured noise is not reported. The job never fails because of
a regression, and no baseline number is stored in the repository.
A case that failed in a run (crashed, killed at the memory limit) and a case of the previous
summary that is missing or not ok now are reported as `::warning::` annotations and in the
report too. When no case ended ok in any run, `tools/bench_compare.py` exits with status 1 and
the job fails (after the report is appended to the job summary), so that the empty summary is
not used as the next night's baseline.

## What is checked

All T0 solids have a characteristic size of 100 mm and, for the plate and the junctions, a
wall of 20 mm.

| # | Criterion | How it is checked |
|---|---|---|
| 1 | STL and STEP import | The T0 surface mesh is written as a binary STL file in millimeters, and the exact B-rep solid of the same T0 solid (`mrfoundry.cad.make_t0_solid`) as a STEP file. Both are read through `mrfoundry.workflow.import_casting_model` with the reader registry of the app. The imported mesh must be closed, without import warnings, in the expected unit, and match the volume and bounding box: STL within single-precision rounding, STEP within the tessellation deflection `d` (`\|V - V_exact\| <= A d`). |
| 2 | Distance field maximum = inscribed sphere radius ± ½ voxel | `mrfoundry.workflow.analyze_casting_model` on the default grid; the maximum of the distance field is compared with the closed-form inscribed radius, with the single-precision allowance of the distance field. |
| 3 | Modulus after conversion matches V/A | The whole-casting modulus of the same analysis against V/A of the meshed solid, with the criterion of `packages/mrf-analysis/tests/test_modulus.py`: within 8 % and within one voxel edge, without warnings. |
| 4 | 4 to 8 voxels across the wall | On the default grid the true thinnest wall and the generator's estimate must both span 4 to 8 voxels, the estimate must lie within its stated uncertainty of the true wall, and there must be no resolution warning. A grid with 3 voxels across the wall must give the resolution warning (rule 11). |
| 5 | Convergence h vs h/2 | `mrfoundry.analysis.convergence.convergence_study` with the analytic inscribed radius and the volume of the meshed solid as references; the error of both must decrease from h to h/2. Checked on the default path (h = the automatic spacing, default alignment) and with the controlled placement of ADR 0007 (symmetry planes through voxel centers) at h = 5 mm, as in the nightly convergence report. |
| 6 | Analysis time | Wall-clock time of the import and of each analysis stage (grid generation, distance field, modulus) on the default path. M0 sets no limit, so this row is only measured. |

### Measured rows and margins

Some rows only add measurements to the criteria above. Their status is `measured`, they
never fail, and they change neither a criterion nor its tolerance:

- **2 EDT max at 5 and 7 voxels across the wall** (T and X junctions): the distance field
  maximum against the inscribed radius on a grid with the wall thickness over 5 and over 7
  as spacing, with the default alignment (`analyze_casting_model` with that spacing). They
  show whether the criterion 2 result of the default grid (5.6 voxels across the wall)
  holds on a slightly coarser (5) and a finer (7) grid.
- **5 modulus at h/2 (default path)**: the whole-casting modulus on the h/2 grid of the
  criterion 5 study on the default path, computed as on the default path (the volume
  enclosed by the surface mesh as reference), printed next to the modulus at h and V/A.

Every criterion 2 row, measured or not, prints its **margin**: ½ voxel minus
`|max - r|`, in voxels. Every criterion 3 row prints its margin in millimeters: the
tolerance `min(8 % of V/A, h)` minus `|M - V/A|`. A positive margin lies inside the
tolerance, a negative one outside. The pass/fail decision of criterion 2 adds the
single-precision allowance of the distance field to the ½ voxel, so a row can pass
with a margin printed as `-0.000` voxel (a few 1e-8 voxel outside ½ voxel, inside the
allowance).

## Statuses

- `pass`: the criterion holds.
- `FAIL`: the criterion does not hold. The tool exits with status 1 and the test fails.
- `pending decision`: a known gap that waits for a decision of the project owner, or for the
  issue named in its reason. The gaps
  are listed in `PENDING_DECISIONS` in the tool, with the reason, and are strict xfails in
  the test suite. The tool lists them under "Pending decisions" and does not fail on them.
- `FAIL (unexpected pass)`: a listed gap now passes; remove it from `PENDING_DECISIONS`.
- `measured`: the analysis time and the measured rows above; never a failure.

The known gaps at the time of writing:

The distance field is the exact distance from the voxel centers to the surface (ADR 0015, issue
#1067). It never exceeds the inscribed radius of the surface mesh, and its maximum is at most half
a voxel diagonal below it, on any grid. Criteria 2 and 5 are still stated for this sampled maximum
against the analytic radius. ADR 0015 restates them for a refined radius between the voxel centers
against the radius of the surface mesh; issue #1068 implements that and removes the entries that
name it:

- Criterion 2, X junction: the center of the inscribed sphere lies on a voxel edge, so the maximum
  is 0.707 voxel below the radius: outside ±½ voxel, inside half a voxel diagonal (0.866 voxel).
- Criterion 5 on the default path, plate: 0 % at h, where the mid-plane lies on voxel centers, and
  7 % (½ voxel) at h/2, where it lies on voxel faces.
- Criterion 5 with the controlled placement of ADR 0007, cylinder and sphere: the maximum is exact
  for the triangles on both grids, and the constant difference between the triangles and the round
  solid is left (0.01 % and 0.11 %). T junction: the center of the inscribed sphere lies on no
  symmetry plane along y; it is on a voxel center at h and not at h/2.

`tools/convergence_report.py --check` names the last three as pending (`PENDING_MAXIMUM` in the
tool) and does not fail on them.

- Criterion 5 on the default path, cylinder, sphere and X junction (issue #91, the
  default grid placement or the scope of the criterion is pending a decision): with the
  default bounding-box alignment, halving the spacing moves the center of the inscribed
  sphere off the voxel centers (cylinder, sphere), so the error of the maximum of a single grid
  does not decrease from h to h/2 (see the module docstring of `mrfoundry.analysis.convergence`),
  and keeps the inner wall faces of the X junction off the voxel faces, so its volume error stays
  the same.

Criterion 2 passes on the cylinder and the sphere on the default grid only because of an
odd voxel count: at the automatic spacing (h = 14.29 mm) the diameter spans 7 voxels, so
the center of the inscribed sphere is a voxel center, and the maximum is that of the triangles,
less than 0.01 voxel below the radius. At h/2 with the same alignment the diameter spans 14
voxels, the center lies on voxel faces (cylinder axis) or a voxel corner (sphere center), and the
maximum is 0.71 or 0.87 voxel below the radius, outside ±½ voxel. The criterion is met as stated
(on the default grid), but the pass depends on that parity; issue #91 tracks it with criterion 5.

## Updating the suite

When a gap is closed, the strict xfail fails with an unexpected pass and the report shows
`FAIL (unexpected pass)`: remove the entry from `PENDING_DECISIONS`. Do not widen a
tolerance to make a row pass; an acceptance criterion changes only by a decision recorded
in an ADR.
