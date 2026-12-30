# Demo script, parts T1 and T4: PLACEHOLDER solids

**PLACEHOLDER geometry; only the envelope comes from PLAN.md.** The solids below are not the
real parts T1 and T4. PLAN.md section 8 (test set) gives only their envelopes: T1 is a disc
O300 x 40 mm with a hub O100 mm, T4 is a ribbed plate 600 x 400 x 30 mm. Every other dimension
(hub height, number and size of the ribs) is a `PLACEHOLDER_*` constant of
`mrfoundry.cad.placeholder_parts`, chosen only so that a closed solid exists. The real
geometry waits for the casting engineer's drawing (PLAN.md line 283). Nothing in this
document is a result for the real T1 or T4, and no number below may be quoted as one.

This is the second part of the M2 demo script, after [demo-t0.md](demo-t0.md). It shows the
tool chain on the placeholder solids: generate STEP files, import them into `.mrcast`
projects, analyze, list the hot spots, write the HTML report and export the stored solid to
STEP, all with the [`mrf` command-line tool](cli.md). It needs no CAD files and no display.

The command blocks are run by `test_commands_of_the_placeholder_demo_run` in
`tools/tests/test_demo_placeholders.py`, a slow test. The pull request CI skips slow tests
(`pytest -m "not slow"`); the nightly test run (`.github/workflows/nightly.yml`) runs them, so
a command that stops working is caught by the nightly run on `main`, usually after the change
has been merged. To check the document before changing it, run
`uv run pytest tools/tests/test_demo_placeholders.py`. Every `$ ` line of a `console` block is
one command. A `text` block right after a `console` block shows output from a real run: the
test checks that each of its lines appears in the actual output of the commands
above it, except for the lines that change from run to run (dates, timings).

## What the numbers mean (read this before the demo)

- The dimensions are **PLACEHOLDER values**, apart from the envelopes named above. The
  numbers shown (volume, modulus, hot spot) describe the placeholder solids only. They are not
  validation cases and not physical constants.
- This document states **no expected modulus**. Every number shown comes from running the
  code. The output samples were produced on `main` at commit `2511a7f`, those of the analysis
  and the hot spots with `mrfoundry.analysis.distance_field v7` (issue #1068). The warning of zone 1
  of T1 came later, with #2572.
- The voxel spacing is 5 mm, chosen so that the thinnest wall of the placeholder T4 (its 20 mm
  ribs) is resolved with 4 voxels across, which the analysis asks for; at 10 mm it warns.
  The spacing also keeps the run short (a few seconds per part).

## 0. Setup

In a checkout, run everything with `uv run` (see [cli.md](cli.md)); the Windows installer
has `mrf.exe` instead. Work in an empty directory. The tool writes `t1_placeholder.step` and
`t4_placeholder.step` (AP214, millimeters) and warns on stderr that they are placeholders:

```console
$ uv run python tools/make_placeholder_models.py demo-placeholders
```

```text
WARNING: these are PLACEHOLDER models; only the envelope comes from PLAN.md, the other dimensions are placeholders to be replaced by the casting engineer's drawing.
wrote demo-placeholders/t1_placeholder.step
wrote demo-placeholders/t4_placeholder.step
```

## 1. T1 (PLACEHOLDER): import, analyze, hot spots, report, export

Import the STEP file. It declares its unit, and its solid is stored in the project (`cad/`),
which is what the STEP export needs. The `volume:` line is that of the triangle mesh; the
export below reports the exact solid's volume, which is slightly larger for the round T1.

```console
$ uv run mrf import demo-placeholders/t1_placeholder.step -o demo-placeholders/t1.mrcast
```

```text
created demo-placeholders/t1.mrcast
project: t1_placeholder
reader: step
source unit: mm
size: 299.8 x 299.9 x 100 mm
triangles: 368
watertight: yes
surface area: 1976 cm2
volume: 3291 cm3
solid: cad/t1_placeholder.step
```

Analyze with a 5 mm voxel spacing:

```console
$ uv run mrf analyze demo-placeholders/t1.mrcast --spacing-mm 5
```

```text
analysis: mrfoundry.analysis.distance_field v7
grid: 62 x 62 x 22 voxels
spacing: 4.996 x 4.998 x 5 mm
max distance: 49.79 mm (at a voxel center: 46.33 mm)
modulus: 16.65 mm (V = 3291 cm3, A = 1976 cm2)
modulus volume: exact, from the part of every voxel that is metal
warnings: 0
results file: results/distance_field_001.npz
```

The modulus line is V/A computed on the voxel grid. The hot spots of the stored analysis
(geometric method; the numbers are for the placeholder solid):

```console
$ uv run mrf hot-spots demo-placeholders/t1.mrcast
```

```text
zones: 1
zone 1: position (-2.392, -2.499, 47.5) mm, r = 46.33 mm, prominence -, V = 3291 cm3, M = 16.65 mm, M thick part = 22.34 mm, A cooling = 1976 cm2, A contact = 0 cm2, k = 2.782, warnings: 1
radii: the largest sphere at a zone can have a radius up to 4.329 mm larger than r because of the voxel grid
necks: 0
volumes: exact, from the part of every voxel that is metal
k = r / M is a number for comparison only, not a classification
warnings: 1
```

The warning is printed on stderr. It says that the modulus of the zone includes its thinner parts (walls,
bars or a taper) and names the larger modulus of the thick part alone, which is the one to use for a riser.

Write the HTML report (sections explained in [report.md](report.md)) and export the stored
solid to STEP:

```console
$ uv run mrf report demo-placeholders/t1.mrcast -o demo-placeholders/t1.html
$ uv run mrf export-step demo-placeholders/t1.mrcast -o demo-placeholders/t1-out.step
```

```text
wrote demo-placeholders/t1.html
wrote demo-placeholders/t1-out.step
solid: cad/t1_placeholder.step
schema: AP214
validity check: passed
read-back check: passed
volume: 3299 cm3
```

## 2. T4 (PLACEHOLDER): the same chain

The placeholder T4 is the 600 x 400 x 30 mm plate with ribs (2 along, 3 across), so its
envelope is 600 x 400 x 70 mm. A larger part, hence a larger grid: expect a second or two
more than for T1.

```console
$ uv run mrf import demo-placeholders/t4_placeholder.step -o demo-placeholders/t4.mrcast
$ uv run mrf analyze demo-placeholders/t4.mrcast --spacing-mm 5
```

```text
project: t4_placeholder
size: 600 x 400 x 70 mm
triangles: 188
watertight: yes
surface area: 7208 cm2
volume: 9024 cm3
grid: 122 x 82 x 16 voxels
spacing: 5 mm
max distance: 18.33 mm (at a voxel center: 17.22 mm)
modulus: 12.52 mm (V = 9024 cm3, A = 7208 cm2)
warnings: 0
```

```console
$ uv run mrf hot-spots demo-placeholders/t4.mrcast
$ uv run mrf report demo-placeholders/t4.mrcast -o demo-placeholders/t4.html
$ uv run mrf export-step demo-placeholders/t4.mrcast -o demo-placeholders/t4-out.step
```

```text
zones: 1
zone 1: position (-2.5, -67.5, 17.5) mm, r = 17.22 mm, prominence -, V = 9024 cm3, M = 12.52 mm, A cooling = 7208 cm2, A contact = 0 cm2, k = 1.375, warnings: 0
radii: the largest sphere at a zone can have a radius up to 4.33 mm larger than r because of the voxel grid
wrote demo-placeholders/t4.html
wrote demo-placeholders/t4-out.step
solid: cad/t4_placeholder.step
schema: AP214
validity check: passed
read-back check: passed
volume: 9024 cm3
```

Open `demo-placeholders/t1.html` and `t4.html` in a browser and the exported STEP files in a
CAD program. Remember what you are looking at: placeholder solids.

## 3. The same in the desktop app

The desktop app reads the same STEP files and runs the same analysis; see
[desktop-app.md](desktop-app.md). It stores the STEP solid in the project and has File >
Export STEP, so the export step has a desktop counterpart too.
