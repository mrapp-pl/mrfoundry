# The `mrf` command-line tool

`mrf` runs the Cast Design workflow without the desktop app: import a casting model into a
`.mrcast` project, run the distance-field analysis (or the whole pipeline with `mrf run`),
read the stored results and write an HTML report. It needs no display. It uses the same reading and analysis code as the desktop app.

In a checkout of the repository, run it with `uv run mrf ...`. In the Windows installer it is
`mrf.exe`, a console program in the same folder as `mrfoundry.exe` (see
[installer/README.md](../installer/README.md)).

The output below was produced by the commands shown, on a 120 x 80 x 40 mm block as STL.

## Commands

```text
$ mrf --help
usage: mrf [-h] [--verbose] COMMAND ...

mrFOUNDRY Cast Design

positional arguments:
  COMMAND
    import       import a casting model (STL or STEP) into a new .mrcast
                 project
    analyze      run the distance-field analysis and store it in the project
    run          run the project's whole pipeline and store the results in the
                 project
    info         show the content of a .mrcast project
    report       write a self-contained HTML report of a .mrcast project
    export-step  write a solid stored in a .mrcast project to a STEP file

options:
  -h, --help     show this help message and exit
  --verbose      show the traceback of an unexpected error on stderr (give it
                 before the command)
```

### `mrf import`

Reads an STL or STEP file and creates a new project.

```text
$ mrf import --help
usage: mrf import [-h] [--unit {mm,cm,m,in}] -o OUTPUT [--name NAME] [--force]
                  model

Import a casting model into a new .mrcast project. STEP files declare their
length unit; STL files do not, so --unit is assumed 'mm' when not given.

positional arguments:
  model                the STL or STEP file

options:
  -h, --help           show this help message and exit
  --unit {mm,cm,m,in}  length unit of an STL file (default: mm)
  -o, --output OUTPUT  the .mrcast project file to create
  --name NAME          project name (default: the model file name)
  --force              overwrite the project file if it exists
```

The units are `mm`, `cm`, `m` and `in`. An STL file without `--unit` is read as millimeters,
and a `note:` on stderr says so. A STEP file declares its own unit; a STEP file that declares no
length unit is read as millimeters, and a `warning:` on stderr reads
`<file> declares no length unit; millimeters were assumed`.

A STEP file is also stored as a solid in the `cad/` folder of the project (`cad/<model file
name>`, e.g. `cad/casting.step`), in addition to the original file under `input/`, and the
command prints `solid: cad/casting.step`. That solid is what `mrf export-step` writes; there
is no option for it, because a STEP import has one. An STL file has only a surface mesh, so
no solid is stored. Only a closed solid is stored: a STEP model that is an open shell or a
surface (OCCT accepts it as valid, but it has no volume) is imported with its mesh as usual,
but nothing goes to `cad/` and a `warning:` on stderr ends with `the STEP model is not a
closed solid`. The solid is also read back after it is written, with the same check as
`mrf export-step` (see below); a solid that comes back different fails it. In every such case
(also when the solid fails the OCCT validity check, or the project with the solid cannot be
saved) the project is still created without it, the exit code is 0 and a `warning:` on stderr
says so. `--force` replaces the whole
project, `cad/` included.

```text
$ mrf import block.stl -o block.mrcast
note: block.stl carries no length unit; assuming 'mm' (use --unit)
created block.mrcast
project: block
reader: stl
source unit: mm
size: 0.12 x 0.08 x 0.04 m
triangles: 12
watertight: yes
volume: 0.000384 m3
```

The size and volume are printed in meters and cubic meters, the units the project stores.
For a STEP file the output has `reader: step` and the unit read from the file.

### `mrf analyze`

Builds the voxel grid of the project's model, computes the distance field and the
thinnest-wall check, and stores the result in the project (the file is updated in place).

```text
$ mrf analyze --help
usage: mrf analyze [-h] [--spacing-mm X] [--thinnest-wall-mm T] [--no-field]
                   project

Generate the voxel grid of the project's casting model, compute the distance
field and the thinnest-wall check, and store the analysis provenance (and the
distance field) in the project.

positional arguments:
  project               the .mrcast project file (updated in place)

options:
  -h, --help            show this help message and exit
  --spacing-mm X        voxel edge length in mm (default: chosen from the
                        thinnest wall)
  --thinnest-wall-mm T  thickness of the thinnest relevant wall in mm, used as
                        given instead of the estimate (for the spacing, unless
                        --spacing-mm is given, and for the check)
  --no-field            store only the provenance, not the distance field
```

`--spacing-mm` and `--thinnest-wall-mm` must be positive, finite numbers.

```text
$ mrf analyze block.mrcast
analyzed block.mrcast
analysis: mrfoundry.analysis.distance_field v4
created: 2026-12-05T20:31:53.362745+00:00
grid: 21 x 15 x 9 voxels
spacing: 6.31579 x 6.15385 x 5.71429 mm
thinnest wall: 40 mm ± 13 mm (estimated, settled after 3 grid passes, 6.33 voxels across; at least 4 needed)
max distance: 22.86 mm
modulus: 10.91 mm (V = 384 cm3, A = 352 cm2)
modulus voxel volume deviation: +0.0 % from the model volume (the modulus carries this error; tolerance 8 %)
shape-factor comparison, r = max distance (not the modulus): r/1 = 22.86 mm (plate), r/2 = 11.43 mm (cylinder), r/3 = 7.619 mm (sphere)
warnings: 0
results file: results/distance_field_001.npz
timings: model_import 0.041 s, grid_generation 0.367 s, distance_field 0.015 s, modulus 0.003 s, results_file 0.000 s
total time: 0.428 s
```

Spacing, wall thickness and distances are printed in millimeters. The solidification modulus
of the whole casting is printed in millimeters with its volume and cooling area; the
shape-factor values `r/k` are only a comparison, not the modulus. The thinnest wall is either
the value given with `--thinnest-wall-mm`, or an estimate that the grid generation refines
until it settles; when the grid does not resolve the whole solid it prints
`not determined`. Warnings are printed on stderr as `warning: ...`, with a `hint:` line when
a finer `--spacing-mm` or a given `--thinnest-wall-mm` would help. Warnings do not change the
exit code.

### `mrf run`

Runs the project's pipeline and stores the results in the project (the file is updated in
place). The only pipeline step today is the distance-field analysis, so `mrf run` calls the
same code as `mrf analyze` with the same options and stores the same analysis. It differs only
in its output: it names the steps that ran and prints the summary with the total time. Steps
that come later are added to the pipeline.

```text
$ mrf run --help
usage: mrf run [-h] [--spacing-mm X] [--thinnest-wall-mm T] [--no-field]
               project

Run the pipeline of the project: every step available today (the distance-
field analysis, the one 'mrf analyze' runs), store the results in the project
and print a short summary. Exit code 0: every step finished (warnings
allowed); 1: an error; 2: invalid command line.

positional arguments:
  project               the .mrcast project file (updated in place)

options:
  -h, --help            show this help message and exit
  --spacing-mm X        voxel edge length in mm (default: chosen from the
                        thinnest wall)
  --thinnest-wall-mm T  thickness of the thinnest relevant wall in mm, used as
                        given instead of the estimate (for the spacing, unless
                        --spacing-mm is given, and for the check)
  --no-field            store only the provenance, not the distance field
```

```text
$ mrf run block.mrcast
pipeline: analysis
ran block.mrcast
analysis: mrfoundry.analysis.distance_field v4
created: 2026-12-05T20:58:23.278141+00:00
grid: 21 x 15 x 9 voxels
spacing: 6.31579 x 6.15385 x 5.71429 mm
thinnest wall: 40 mm ± 13 mm (estimated, settled after 3 grid passes, 6.33 voxels across; at least 4 needed)
max distance: 22.86 mm
modulus: 10.91 mm (V = 384 cm3, A = 352 cm2)
modulus voxel volume deviation: +0.0 % from the model volume (the modulus carries this error; tolerance 8 %)
shape-factor comparison, r = max distance (not the modulus): r/1 = 22.86 mm (plate), r/2 = 11.43 mm (cylinder), r/3 = 7.619 mm (sphere)
warnings: 0
results file: results/distance_field_001.npz
total time: 0.092 s
```

Warnings and hints go to stderr and do not change the exit code, as with `mrf analyze`.

### `mrf info`

Prints the project: name, schema version, units, dates, the casting model reference and its
properties, one `cad file:` line for every file in the `cad/` folder, the provenance steps and
every stored analysis (same block as above, indented). A `cad file:` line has the archive path,
the size of the stored bytes and their SHA-256, for example
`cad file: cad/casting.step (4096 bytes, SHA-256 <64 hex digits>)`. A project without solids
(an STL import) has no such line.

```text
$ mrf info --help
usage: mrf info [-h] project

positional arguments:
  project     the .mrcast project file

options:
  -h, --help  show this help message and exit
```

```text
$ mrf info block.mrcast
project: block
schema version: 4
units: SI
created: 2026-12-07T00:24:46.908478+00:00
modified: 2026-12-07T00:24:46.908478+00:00
casting model: input/block.stl
original unit: mm
scale to m: 0.001
mold top: not set
parting plane: not set
reader: stl
source unit: mm
size: 0.12 x 0.08 x 0.04 m
triangles: 12
watertight: yes
volume: 0.000384 m3
provenance: import at 2026-12-07T00:24:46.907844+00:00
analyses: 0
```

The example is the output right after `mrf import` (a 120 x 80 x 40 mm block as an STL, nothing else set). `mold top:` and `parting plane:` read `not set` until they are chosen in the desktop app. After an analysis, each stored analysis follows as `analysis 1:` and so on, with the lines of `mrf analyze` indented by two spaces.

### `mrf report`

Writes a self-contained HTML report of the project and its stored analyses. It only shows
values stored in the project; nothing is recomputed. Every section of the report is explained in
[report.md](report.md).

```text
$ mrf report --help
usage: mrf report [-h] -o OUTPUT [--force] project

Write an HTML report of the project and its stored analyses. The report only
shows values stored in the project; nothing is recomputed.

positional arguments:
  project              the .mrcast project file

options:
  -h, --help           show this help message and exit
  -o, --output OUTPUT  the HTML file to create
  --force              overwrite the HTML file if it exists
```

```text
$ mrf report block.mrcast -o block.html
wrote block.html
```

### `mrf export-step`

Writes a solid stored in the `cad/` folder of a project to a STEP file. The solid is checked
with OCCT's `BRepCheck_Analyzer` first; an invalid solid is not written. The solid is read in
meters and written in millimeters, like every STEP file of mrFOUNDRY. After writing, the new
file is read back and compared with the solid: it must pass the same validity check, have the
same numbers of solids, shells and faces, and agree in volume and area within a relative
tolerance of 1e-6 (the repository's existing bound for OCCT's numerical volume and area,
`STEP_VERIFY_RTOL`). The same tolerance, scaled to the size of the solid (bounding-box diagonal,
and volume times diagonal squared for the inertia matrix), applies to the centre of mass and the
inertia matrix, so a solid that comes back moved, mirrored or as a bare shell fails. The check is
not a proof that the geometry is identical: it compares these integral quantities and counts, not
every surface. It also adds one STEP parse and some integrations per export. The check
runs on a temporary file before it is moved into place, so if it fails the command prints an
error and exits with status 1, and no output file is created (an existing file that `--force`
would have replaced is left unchanged).

```text
$ mrf export-step --help
usage: mrf export-step [-h] [--schema {AP214,AP242}] [--solid NAME] [--force]
                       project output

Write a solid from the cad/ folder of the project to a STEP file, after the
OCCT validity check (BRepCheck). The new file is read back and compared with
the solid (validity, numbers of solids, shells and faces, volume, area, centre
of mass, inertia); on a mismatch nothing is written. A project imported from
an STL file has no solid, nor has a STEP import whose solid could not be
stored (mrf import warns then). AP242 is written as AP242DIS, the Draft
International Standard version of AP242.

positional arguments:
  project               the .mrcast project file
  output                the STEP file to create

options:
  -h, --help            show this help message and exit
  --schema {AP214,AP242}
                        STEP application protocol (default: AP214)
  --solid NAME          the solid in cad/, e.g. casting.step (default: the
                        only solid of the project)
  --force               overwrite the STEP file if it exists
```

`--schema AP242` writes `AP242DIS`, the Draft International Standard version of AP242 (OCCT's
`write.step.schema` value); the default is AP214. Without `--solid` the project must hold
exactly one `.step` or `.stp` file in `cad/`; with several, the error lists their names and
`--solid` picks one, with or without the `cad/` prefix. The output file is never the project
file itself.

```text
$ mrf export-step casting.mrcast out.step --schema AP242
wrote out.step
solid: cad/casting.step
schema: AP242
validity check: passed
read-back check: passed
volume: 0.000384 m3

$ mrf export-step block.mrcast out.step          # imported from an STL file
error: the project has no STEP solid in 'cad/': its model 'input/block.stl' is not a STEP file, so it has only a surface mesh
(exit 1)
```

Only a project that has a solid in `cad/` can be exported. `mrf import` of a STEP file stores
one (see above); a project imported from an STL file, a STEP import whose solid could not be
stored (`mrf import` printed a warning, for example because the model is not a closed solid),
or a STEP project made by the desktop app (which
does not store a solid yet) has none and is an error. The error says which case applies.

## Exit codes and errors

| Code | Meaning |
| --- | --- |
| 0 | Success (warnings allowed) |
| 1 | Error |
| 2 | Invalid command line (printed by the argument parser) |

An error is one line on stderr, starting with `error:`. Examples with their exit codes:

```text
$ mrf import nofile.stl -o x.mrcast
error: casting model file not found: nofile.stl
(exit 1)

$ mrf report block.mrcast -o block.html        # the file exists already
error: report file already exists: block.html (use --force)
(exit 1)

$ mrf import block.stl --unit mm               # -o is missing
usage: mrf import [-h] [--unit {mm,cm,m,in}] -o OUTPUT [--name NAME] [--force]
                  model
mrf import: error: the following arguments are required: -o/--output
(exit 2)

$ mrf analyze block.mrcast --spacing-mm -1
usage: mrf analyze [-h] [--spacing-mm X] [--thinnest-wall-mm T] [--no-field]
                   project
mrf analyze: error: argument --spacing-mm: must be positive and finite, got '-1'
(exit 2)
```

When `mrf analyze` or `mrf run` has computed the distance field but storing it would take the
project over its size limit (2 GiB of uncompressed content), the result is lost, the project
file is unchanged and the error says so, with sizes in MB (10^6 bytes) and the remedy. Exit code 1:

```text
$ mrf analyze big.mrcast --spacing-mm 0.5
error: the analysis finished, but its result is too large to store in the project file: the project content would be 2301.9 MB, over the limit of 2147.5 MB (the project file is unchanged); use a coarser voxel spacing (--spacing-mm), or --no-field to store no distance field
(exit 1)
```

(The sizes in this example are illustrative, not measured.)

`mrf import`, `mrf report` and `mrf export-step` refuse to overwrite an existing output file unless `--force` is
given. For an unexpected error, the line reads `error: unexpected <ExceptionType>: ...`; the
traceback is logged and shown on stderr only with the global `--verbose`, which goes before
the command: `mrf --verbose analyze block.mrcast`.
