# The `mrf` command-line tool

`mrf` runs the Cast Design workflow without the desktop app: import a casting model into a
`.mrcast` project, run the distance-field analysis (or the whole pipeline with `mrf run`),
read the stored results and write a report (HTML or a draft PDF). It needs no display. It uses the same reading and analysis code as the desktop app.

In a checkout of the repository, run it with `uv run mrf ...`. In the Windows installer it is
`mrf.exe`, a console program in the same folder as `mrfoundry.exe` (see
[installer/README.md](../installer/README.md)).

The output below was produced by the commands shown, on a 120 x 80 x 40 mm block as STL
(`mrf profile` on the fictitious profiles of the test fixtures).

## Commands

```text
$ mrf --help
usage: mrf [-h] [--verbose] [--version] COMMAND ...

mrFOUNDRY Cast Design

positional arguments:
  COMMAND
    import          import a casting model (STL or STEP) into a new .mrcast
                    project
    analyze         run the distance-field analysis and store it in the
                    project
    run             run the project's whole pipeline and store the results in
                    the project
    mesh            generate the voxel grid of a project and print its figures
                    (nothing is stored)
    info            show the content of a .mrcast project
    set-mold        set the mold top and the flat parting plane of a .mrcast
                    project
    set-alloy       set the alloy of a .mrcast project from the alloys of a
                    profile or materials
    hot-spots       list the hot spots and feeding zones of a stored analysis
                    (nothing is stored)
    size-riser      size a cylindrical riser for an entered zone modulus
                    (nothing is stored)
    gating          calculate the gating system of a project from an input
                    file (nothing is stored)
    solidify        simulate how the casting of a project freezes (nothing is
                    stored in the project)
    fill            preview how the casting fills, approximate (nothing is
                    stored)
    report          write a report of a .mrcast project (HTML; PDF is a draft)
    export-step     write a solid stored in a .mrcast project to a STEP file
    propose-risers  propose risers for the feeding zones of a stored analysis
                    (nothing is stored)
    risers          build risers from a RiserSpec JSON file and write them as
                    STEP
    profile         show or check a foundry profile directory
    hardware        show the processor, memory and OpenCL devices this
                    computer reports

options:
  -h, --help        show this help message and exit
  --verbose         show the traceback of an unexpected error on stderr (give
                    it before the command)
  --version         show program's version number and exit
```

`mrf --version` prints `mrf` and the version of the installed `mrf-app` (the version the About
box of the desktop app shows) and exits with code 0; it needs no command:

```text
$ mrf --version
mrf 0.0.0
```

### `mrf import`

Reads an STL or STEP file and creates a new project.

```text
$ mrf import --help
usage: mrf import [-h] [--unit {mm,cm,m,in}] -o OUTPUT [--name NAME] [--force]
                  model

Import a casting model into a new .mrcast project. STEP files declare their
length unit; STL files do not, so --unit is assumed 'mm' when not given.
--unit also applies to a STEP file that declares no unit.

positional arguments:
  model                the STL or STEP file

options:
  -h, --help           show this help message and exit
  --unit {mm,cm,m,in}  length unit of an STL file, or of a STEP file that
                       declares none (default: mm)
  -o, --output OUTPUT  the .mrcast project file to create (.mrcast is added
                       when missing)
  --name NAME          project name (default: the model file name)
  --force              overwrite the project file if it exists
```

`--name` must be a non-blank, single-line text that is valid UTF-8 and has no Unicode format
characters (category `Cf`, such as U+200B ZERO WIDTH SPACE or U+202E RIGHT-TO-LEFT OVERRIDE); a
usage error names what is wrong otherwise. Without `--name`, the project name is the model file
name without its suffix, with format characters dropped and line breaks and tabs turned into
spaces. The `-o` file must differ from the model file; `mrf import` stops with `error:` and leaves
the model untouched otherwise.

The `-o` file name gets the suffix `.mrcast` when it does not end in it, as the desktop app's
Save as does: `-o project` writes `project.mrcast`, and `-o project.zip` writes
`project.zip.mrcast` (another suffix is kept, and `.mrcast` is added after it). A name that already
ends in `.mrcast`, in any letter case, is used as given. The `created` line prints the name of the
file actually written, and `--force` and the check for an existing file apply to that name.

The units are `mm`, `cm`, `m` and `in`. An STL file without `--unit` is read as millimeters, and a
`note:` on stderr says so. The project records that this unit was assumed: `mrf info`, the
[report](report.md#assumptions) and the page of `mrf gating` then say `mm, assumed`. A STEP file declares its own unit, and
`--unit` is then ignored with a `warning:` if it differs. A STEP file that declares no length unit
is read in the `--unit` given, and a `warning:` on stderr reads `the model file declares no length unit; the
requested unit '<unit>' was used`; without `--unit` it is read as millimeters, and the warning reads
`the model file declares no length unit; millimeters were assumed`. `mrf info`, `mrf mesh`, `mrf analyze`,
`mrf hot-spots` and `mrf gating` read the stored model again and repeat that warning, and `mrf info` and the page of `mrf gating` then say `mm, assumed` too.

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
size: 120 x 80 x 40 mm
triangles: 12
watertight: yes
surface area: 352 cm2
volume: 384 cm3
```

The size is printed in mm, the surface area in cm2 and the volume in cm3, with the same digits as in
the [Casting model panel](desktop-app.md) of the desktop app; the project stores them in SI units.
The area counts every triangle of the surface. It is not printed when some of them lie inside the
metal, or may do so, and the line then gives the reason, as the panel does:
`surface area: not available (separate bodies touch or overlap)`, `... (the surface runs through
itself)` or `... (could not check whether separate bodies touch)`. The last one is also printed when
a model of more than one closed surface has an inconsistent orientation or inverted normals and no
overlap was found, unless the bodies are clearly apart: the area is printed when none of them is
hollow and the bounding boxes of no two bodies touch or overlap. A single hollow body that is
completely inside out keeps its area, and so does a single body with a flat sheet beside it that has
consistent orientation. Bodies that overlap or touch are not looked for when the surface is not
watertight, so its area may count such triangles.
There is no volume line when the surface is not watertight, and the line reads
`volume: not available (see the warnings)` when an import warning says that the volume
enclosed by the surface is wrong: inconsistent orientation, inverted normals of the surface or
of one of its bodies, overlapping bodies, or a body that runs through itself.
For a STEP file the output has `reader: step` and the unit read from the file.

A model of more than one separate body has one more line, also in `mrf info` and `mrf analyze`:

```text
separate bodies: 2, of 320 cm3 and 0.027 cm3
```

It is not a warning, because several castings in one file are allowed. But a small fragment that was
forgotten beside the casting, as in this example, makes the voxels of the automatic grid so small that
the analysis takes much longer: delete it in CAD. Bodies that touch or overlap count as one, and
so do bodies of a STEP model whose gap is no wider than the error of its facets. With
`at most` before a volume the body consists of overlapping parts, and the overlap is counted more
than once. With more than four bodies the line has only the largest and the smallest volume. A closed
sheet without a thickness holds no metal and is not counted. The line gives no volumes when a body runs through itself. There is no line when the surface is not watertight or
its triangles are not consistently oriented.

### `mrf analyze`

Builds the voxel grid of the project's model, computes the distance field and the
thinnest-wall check, and stores the result in the project (the file is updated in place). Use the
model of the whole casting:
[the modulus of a half model is too small](user/hot-spots-and-feeding-zones.md#use-the-whole-casting-not-a-half-model),
and no warning says so.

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
  --spacing-mm X        largest voxel edge length in mm, fitted to the model
                        per axis (default: chosen from the thinnest wall, and
                        finer for the hot spots)
  --thinnest-wall-mm T  thickness of the thinnest relevant wall in mm, used as
                        given instead of the estimate (for the spacing, unless
                        --spacing-mm is given, and for the check)
  --no-field            store only the provenance, not the distance field
```

`--spacing-mm` and `--thinnest-wall-mm` must be positive, finite numbers, not smaller than the
smallest normal float (about 2.2e-308); a smaller value is a usage error.

`--spacing-mm X` is the largest voxel edge, not necessarily the edge used. The faces of the
model's bounding box lie on voxel faces, so each axis is divided into the smallest whole
number of equal cells whose edge is not above `X`: each axis gets the largest edge not above
`X` that fits the bounding box. The edges can therefore differ between the axes and be
smaller than asked. (An extent that exceeds a whole number of cells only by coordinate
rounding gets that number of cells, so an edge can exceed `X` by that rounding.) The grid
also has one empty voxel layer on each side of the bounding box. The `spacing:` line shows
the edges used; no separate note is printed. The spacing chosen from the thinnest wall is
fitted the same way. For the 120 x 80 x 40 mm block (the second run also warns that the wall
gets too few voxels):

```text
$ mrf analyze block.mrcast --spacing-mm 3.3
...
grid: 39 x 27 x 15 voxels
spacing: 3.243 x 3.2 x 3.077 mm
...
$ mrf analyze block.mrcast --spacing-mm 200
...
grid: 3 x 3 x 3 voxels
spacing: 120 x 80 x 40 mm
...
```

Without `--spacing-mm` the spacing is chosen from the thinnest wall. The hot spots often need a
finer grid than the wall. So a grid with fewer than about 1 million cells is refined to that number.
When hot spots stay unclear on it, the analysis is made once more on up to about 50 million cells
(not when the first grid has more than half of that already), and the output has a line
`finer grid:` with the voxels of the first one. A wall that needs more cells gets them. If `mrf` runs out
of memory for the finer grid, the result is that of the first one, with a warning. (The operating
system can also end the program; then there is no result.) After a finer grid,
`mrf hot-spots --convergence` usually needs more cells than the limit: run a coarser analysis first, as its message
says.

```text
$ mrf analyze block.mrcast
analyzed block.mrcast
analysis: mrfoundry.analysis.distance_field v7
created: 2026-12-29T21:59:38.856085+00:00
grid: 162 x 109 x 56 voxels
spacing: 0.75 x 0.7477 x 0.7407 mm
thinnest wall: 40 mm ± 13 mm (estimated, settled after 2 grid passes on voxels of 6.667 mm, 53.3 voxels across; at least 4 needed)
max distance: 20 mm (at a voxel center: 19.63 mm)
modulus: 10.91 mm (V = 384 cm3, A = 352 cm2)
modulus volume: exact, from the part of every voxel that is metal
shape-factor comparison, r = max distance (not the modulus): r/1 = 20 mm (plate), r/2 = 10 mm (cylinder), r/3 = 6.667 mm (sphere)
warnings: 0
results file: results/distance_field_001.npz
flat walls along the grid axes: no thickness error on the grid; these walls make up about 100 % of the surface
timings: model_import 0.314 s, grid_generation 0.124 s, distance_field 0.115 s, inscribed_radius 0.020 s, hot_spot_check 0.324 s, modulus 0.183 s, results_file 0.019 s
total time: 1.099 s
```

Spacing, wall thickness and distances are printed in millimeters. The maximum distance is
the radius of the largest inscribed sphere: 20 mm for this block, 40 mm high. The largest distance
at a voxel center, up to half a voxel diagonal smaller, is printed beside it. The solidification modulus
of the whole casting is printed in millimeters with its volume and cooling area; the
shape-factor values `r/k` are only a comparison, not the modulus. The `modulus volume:` line says
how the volume was taken
([How the volume is taken](user/hot-spots-and-feeding-zones.md#how-the-volume-is-taken)):

- `exact, from the part of every voxel that is metal`. Where bodies overlap, this is also said of a
  volume with an estimated error of at most 0.1 %. If more than 1 % of the cooling surface is on
  walls that the grid does not resolve, the `modulus:` line ends with `not for a riser, see the
  warning`: a riser sized from it can be too small. `mrf hot-spots` gives a modulus for each riser
  where the grid allows it. An analysis stored before modulus method version 21 has a
  `modulus interval:` line instead, with the two ends between which the modulus lies.
- `from the part of every voxel that is metal, estimated where bodies overlap (see the warnings)`.
  A warning gives the accuracy. Walls that the grid does not resolve are treated as above.
- `counted in whole voxels (...)`, with the reason in brackets. A `modulus voxel volume deviation:`
  line then gives the difference from the volume of the model, an error that the modulus carries. A
  warning says what to do.

The `flat walls along the grid axes:` line says how thick the grid makes the walls. Only the outer
faces of the model lie on voxel faces, so an inner wall can be up to one voxel too thick or too
thin, although enough voxels lie across it. The line names the wall with the largest relative error:
where it is, its true thickness, the thickness on the grid and its area. There is no warning: a
large error of a wall with a small area can be a step that does not matter. The line also says how much of the surface these walls make up. The rest is not compared: curved walls, walls
oblique to the grid, and walls beside a gap that the grid closes. When the largest error is 0.5 % or
more and a voxel spacing down to half of the present one gives a smaller error, the line names that
spacing, with the largest error it leaves on these walls and the size of its grid. A wall between two voxel centers is not on the grid at all: a
line `flat walls missing on the grid:` then gives the number of such walls and the one with the
largest area. The proposed voxel spacing does not take these into account. When a warning says that
separate bodies nearly touch, the line names the spacing that fits the walls best only if it is below
the narrowest gap, which surely keeps the bodies apart. Any other could join them, so the line then
ends without a proposal, although a finer spacing below the gap may still fit the walls better.
For a U profile with walls 9 and 12 mm thick:

```text
$ mrf analyze u_profile.mrcast --spacing-mm 1.6
...
flat walls along the grid axes: largest thickness error 6.7 %: the wall from x = 0 to 9 mm is too thick on the grid (9 mm thick, 9.6 mm on the grid = 6 voxels, area 22.5 cm2); these walls make up about 100 % of the surface; --spacing-mm 1 would leave no error on them, with 3.7 times as many voxels
...
```

Of the commands only `mrf analyze` prints these lines. The desktop app shows the same figures in the
[Distance field](desktop-app.md#distance-field) panel right after an analysis. They are not stored,
so `mrf info`, the report and a stored analysis in the app do not have them.

The thinnest wall is either
the value given with `--thinnest-wall-mm`, or an estimate that the grid generation refines
until it settles. Instead of an estimate it prints `not determined (part of the solid is not resolved)`
when the grid does not resolve the whole solid, `not determined (separate bodies nearly touch)` when the
warnings name only a narrow gap between two bodies, and `not found` when no voxel center lies inside the
solid.

While it works, `mrf analyze` names each stage on stderr when the stage starts:

```text
reading the casting model of the project...
generating the voxel grid...
computing the distance field...
computing the solidification modulus...
saving the results in the project...
```

When hot spots stay unclear on the first grid, `generating a finer voxel grid for the hot spots...` and
`computing the distance field...` come again before the modulus.

These lines appear only when stderr is a terminal. When stderr goes to a file or a pipe, they are
left out, so logs and scripts that capture it do not change. Stdout is the same in both cases.

Right before saving, `mrf analyze` reads the project file again and adds only the new analysis to
it, as [`mrf set-mold`](#mrf-set-mold) does with its own change. An analysis, a mold top, a parting
plane or an alloy that another command or the desktop app stored during the calculation is kept. If
the file then holds another casting model, cannot be read or no longer exists, the command stops
with `error:` (exit 1), leaves the file as it is, and the result is lost. There is no file lock: a
change written between that second read and the end of the save is still lost.

Warnings are printed on stderr as `warning: ...` and do not change the exit code. One `hint:`
line that names the repair in CAD or the options to use follows them, for the first of these cases
that applies:

- the triangles of the surface are not consistently oriented (repair their orientation in CAD first;
  the hint names no option, because no voxel spacing fills the overlap of bodies without the repair),
- a gap narrower than a voxel within one body is closed on the grid (a finer `--spacing-mm` if
  it is real; if separate bodies touch there, join them in CAD),
- part of the solid is missing from the grid (a finer `--spacing-mm` or a given
  `--thinnest-wall-mm`; a smaller one if it was given),
- separate bodies nearly touch and the estimated thinnest wall could not be determined (close the
  gap and merge them in CAD, or a `--spacing-mm` smaller than the narrowest gap; when a grid that
  fine needs more cells than the limit, neither the warning nor the hint advises it),
- the *estimated* thinnest wall is unreliable, for example with too few voxels across it (a
  given `--thinnest-wall-mm` or `--spacing-mm`).

When the cell limit set the spacing, the hints say that a finer one is not possible instead. The hint
about the orientation of the triangles and the one about a gap too narrow for the limit stay as
described above.

With `--spacing-mm` the grid comes from that value alone. For a closed gap, and for separate bodies
that nearly touch when the estimated thinnest wall could not be determined, the hint then does not
offer `--thinnest-wall-mm`: only a repair in CAD helps, or a finer `--spacing-mm` where the cell
limit allows it. When part of the solid is missing or the estimated thinnest wall is unreliable, the
hint asks for a finer `--spacing-mm`, and offers `--thinnest-wall-mm` only as a replacement for it
(for a missing part, not at all when both options were given). The exception is an estimate that is
unreliable only because a section next to a thicker one is not counted as a wall, or because of a
narrow place that has enough voxels across it, with no warning about too few voxels. A finer spacing
often does not remove that warning, so the hint says to keep `--spacing-mm` and to add the thickness
of the section or place with `--thinnest-wall-mm`, if it matters. Without `--spacing-mm` a section or
place with enough voxels across it brings no hint: the warning then says that the grid resolves the
section, or is fine enough at the place.

Other warnings come without a hint, even when a finer spacing would help; many of them name the
remedy themselves. A *given* thinnest wall with too few voxels across it, for example, gives
only a warning: use a finer `--spacing-mm`. Two 10 mm cubes 90 mm apart with a far too coarse
spacing give four warnings and no hint:

```text
$ mrf analyze gap.mrcast --spacing-mm 1000
...
thinnest wall: not found
...
warning: only 0.09 voxels across the model, whose smallest bounding-box extent is 10 mm (voxel 110 mm); at least 4 voxels are needed across the model, so the distance field is unreliable; give a finer voxel spacing
warning: no voxel center lies inside the solid; the spacing is too coarse
warning: the casting has no voxel; its modulus is undefined
warning: the modulus may be too large: 100.0% of the casting surface has no voxel of a region within one voxel (at most 1% allowed), so its cooling area is not counted; give a finer voxel spacing
```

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
  --spacing-mm X        largest voxel edge length in mm, fitted to the model
                        per axis (default: chosen from the thinnest wall, and
                        finer for the hot spots)
  --thinnest-wall-mm T  thickness of the thinnest relevant wall in mm, used as
                        given instead of the estimate (for the spacing, unless
                        --spacing-mm is given, and for the check)
  --no-field            store only the provenance, not the distance field
```

```text
$ mrf run block.mrcast
pipeline: analysis
ran block.mrcast
analysis: mrfoundry.analysis.distance_field v7
created: 2026-12-23T22:36:20.744587+00:00
grid: 162 x 109 x 56 voxels
spacing: 0.75 x 0.7477 x 0.7407 mm
thinnest wall: 40 mm ± 13 mm (estimated, settled after 2 grid passes on voxels of 6.667 mm, 53.3 voxels across; at least 4 needed)
max distance: 20 mm (at a voxel center: 19.63 mm)
modulus: 10.91 mm (V = 384 cm3, A = 352 cm2)
modulus volume: exact, from the part of every voxel that is metal
shape-factor comparison, r = max distance (not the modulus): r/1 = 20 mm (plate), r/2 = 10 mm (cylinder), r/3 = 6.667 mm (sphere)
warnings: 0
results file: results/distance_field_001.npz
total time: 0.403 s
```

Warnings and hints go to stderr and do not change the exit code, as with `mrf analyze`. The
stages are named on stderr as with `mrf analyze`, only when stderr is a terminal.

### `mrf mesh`

Generates the voxel grid of the project's model and prints its figures, to see the first grid an
analysis would use before running one. (Without `--spacing-mm` the analysis can go on to a second, finer
grid.) It takes the grid options of `mrf analyze`, and it stores
nothing: the project file is not changed.

```text
$ mrf mesh --help
usage: mrf mesh [-h] [--spacing-mm X] [--thinnest-wall-mm T]
                [--surface-out PATH] [--force]
                project

Generate the voxel grid of the project's casting model, the first one an
analysis with the same grid options would use, and print its figures. Without
--spacing-mm the analysis can go on to a finer grid of up to about 50 million
cells, where hot spots stay unclear. The project file is not changed.

positional arguments:
  project               the .mrcast project file (not changed)

options:
  -h, --help            show this help message and exit
  --spacing-mm X        largest voxel edge length in mm, fitted to the model
                        per axis (default: chosen from the thinnest wall, and
                        finer for the hot spots)
  --thinnest-wall-mm T  thickness of the thinnest relevant wall in mm, used as
                        given instead of the estimate (for the spacing, unless
                        --spacing-mm is given, and for the check)
  --surface-out PATH    also write the boundary surface of the inside voxels,
                        in millimeters, as STL or VTK (by the suffix: .stl or
                        .vtk)
  --force               overwrite the surface file if it exists
```

On the T0 plate (20 mm wall, 100 x 100 mm) written by
`tools/make_t0_models.py models --solids plate` and imported with
`mrf import models/plate.step -o plate.mrcast`:

```text
$ mrf mesh plate.mrcast --surface-out plate_voxels.stl
spacing (x, y, z): 0.6061 x 0.6061 x 0.6061 mm
requested spacing: 0.6095 mm (finer than the thinnest wall needs, for the hot spots)
grid: 167 x 167 x 35 voxels
cells: 976115
inside voxels: 898425
working memory per pass that grows with the grid: at most 40 MB (PEAK_BYTES_PER_CELL = 41 bytes per cell)
thinnest wall: 20 mm ± 6 mm (estimated)
voxels across the thinnest wall: 33 (at least 4 needed)
voxel volume: 200 cm3
model volume: 200 cm3
voxel volume deviation: +0.0 %
surface with no inside voxel nearby: 0 %
surface with no outside voxel nearby: 0 %
surface on too thin sections (below 2.424 mm): 0 %
located, no inside voxel nearby: 0 of 152461 samples, on 0 triangles
located, no outside voxel nearby: 0 of 152461 samples, on 0 triangles
located, too thin sections: 0 of 4919 samples, on 0 triangles
automatic-spacing passes: 3, estimate settled
warnings: 0
surface: plate_voxels.stl (152460 triangles, vertices in mm)
```

When stderr is a terminal, `mrf mesh` says there that it is reading the casting model, generating
the voxel grid and, with `--surface-out`, writing the surface, before each of these steps starts.

* The memory figure is an upper bound on the working memory of one grid generation pass that
  grows with the grid: the number of cells times `PEAK_BYTES_PER_CELL`. It is derived from
  the array types of the generator, not measured, and leaves out the parts that do not grow
  with the grid and the memory of a later analysis.
* The voxel and model volumes are those of the fill check: where bodies overlap, both count
  the overlap once per body. The three surface shares are shares of surface sample points; the
  `located` lines give the sample counts and the number of triangles of the model that hold
  one of them.
* Warnings of the import and of the grid are printed on stderr as `warning: ...`, counted on
  the `warnings:` line, and do not change the exit code.
* `--surface-out` writes the faces between inside and outside voxels, as a binary STL or a legacy
  ASCII VTK file, with the vertices in millimeters. An existing file is replaced only with `--force`
  (else exit code 1), and the project file never. A link to a `.mrcast` file is refused too, also
  with `--force` (exit code 1). An unknown suffix, or a path that cannot be written, is one `error:`
  line with exit code 2. A grid with no inside voxel has no surface: the figures are printed, then
  an `error:` line, with exit code 1.
  An STL file stores its coordinates as float32. When the model lies so far from the origin,
  compared with the voxel spacing, that this rounding would merge neighboring voxel planes of
  the surface, no STL file is written and an existing one stays unchanged: the figures are
  printed, then an `error:` line that suggests to move the model nearer the origin or to use
  `.vtk`, with exit code 1. The VTK file stores more digits, so it keeps the planes much farther
  from the origin, but its coordinates are rounded too, and this is not checked.

### `mrf info`

Prints the project: name, schema version (the one stored in the file, also when it is older than
the current one), units, dates, the casting model reference and its
properties, one `cad file:` line for every file in the `cad/` folder, the provenance steps and
every stored analysis (the lines of `mrf analyze`, indented, without `analyzed <file>`, `separate bodies:`, `flat walls along the grid axes:`, `flat walls missing on the grid:`, `timings:`
and `total time:`), and last the state of the eleven workflow steps (see below).
A `cad file:` line has the archive path, the size of the stored bytes and
their SHA-256, for example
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
schema version: 3
units: SI
created: 2026-12-07T00:24:46.908478+00:00
modified: 2026-12-07T00:24:46.908478+00:00
alloy: not set
casting model: input/block.stl
original unit: mm
scale to m: 0.001
mold top: not set
parting plane: not set
reader: stl
source unit: mm, assumed
size: 120 x 80 x 40 mm
triangles: 12
watertight: yes
surface area: 352 cm2
volume: 384 cm3
provenance: import at 2026-12-07T00:24:46.907844+00:00
analyses: 0
workflow step 1 import: done
workflow step 2 orientation: not_set
workflow step 3 parting: not_set (mold_top_not_set)
workflow step 4 alloy_and_mold: not_set (alloy_not_set)
workflow step 5 mesh: not_tracked (mesh_not_stored)
workflow step 6 modulus_analysis: not_set
workflow step 7 risers: not_tracked (risers_not_stored)
workflow step 8 gating: not_tracked (gating_not_stored)
workflow step 9 yield: not_tracked (yield_not_stored)
workflow step 10 step_export: not_set (model_not_step)
workflow step 11 report: not_tracked (report_not_stored)
```

The `source unit:` line reads `mm, assumed` when `mrf import` read an STL file, or a STEP file that
declares no length unit, without `--unit`, and when the desktop app made the project from such a
STEP file. A project of an STL file created before the program recorded this shows the unit alone.
If the model is not in millimeters, import it again with `--unit`.

The example is the output right after `mrf import` (a 120 x 80 x 40 mm block as an STL, nothing else set). `mold top:` and `parting plane:` read `not set` until they are chosen in the desktop app or with `mrf set-mold`; `alloy:` reads `not set` until it is chosen in the desktop app (**Material > Alloy...**) or with `mrf set-alloy`. After an analysis, each stored analysis follows as `analysis 1:` and so on, with the lines of `mrf analyze` from `analysis:` to `results file:` indented by two spaces. The first line `analyzed <file>` and the last ones, `separate bodies:`, `flat walls along the grid axes:`, `flat walls missing on the grid:`, `timings:` and `total time:`, are left out. The `warnings:` line is only a count here: `mrf info` does not list the texts of the warnings stored with an analysis. It reads the casting model again and prints the warnings of that reading on stderr as `warning: ...`; the same warning can also be one of those counted.

A stored analysis that ran with an older version of the distance analysis gets one more line, right
after its `analysis:` line, for example
`analysis note: computed with an older distance analysis (v5, current v7); run the analysis again (mrf analyze)`.
One that a later version of the program stored gets a line in the same place that advises to update:
`analysis note: computed with a newer version of mrFOUNDRY (distance analysis v8, this program v7); update mrFOUNDRY`.
Do not run the analysis again for it: that would use the older method.
An analysis of version 6 gets no such line: its distance field is that of version 7. Its `max
distance:` line shows the largest value at a voxel center alone, which can be up to half a voxel
diagonal below the radius that version 7 finds between the voxel centers.
An analysis from before mrFOUNDRY turned triangles that face the wrong way at import, of a model
that has such triangles, gets this line in the same place:
`analysis note: stored before the program turned triangles that face the wrong way at import; the modulus, the hot spots and the necks can be wrong; run the analysis again (mrf analyze)`.
An analysis calculated with the model in another size, for example by an early version that read some
STEP files 1000 times too small, gets this line before the others:
`analysis note: calculated with the model in another size: the voxel grid measures 0.1016 x 0.2032 x 0.3048 mm, the model as it is read today 101.6 x 203.2 x 304.8 mm; do not use the results; run the analysis again (mrf analyze)`.
The size of the voxel grid is that of the solid in it, up to one voxel larger at each end.
When the project also holds a current analysis with a distance field, these lines and the `modulus
note:` below name it instead of asking for a new one, for example
`analysis note: computed with an older distance analysis (v5, current v7); analysis 1 is current`.
Current means the same as for [`mrf hot-spots`](#mrf-hot-spots).
An analysis from before a check of the voxel grid was added gets this line in the same place, but
only when no other note asks for a new analysis or for an update of the program:
`analysis note: stored before a check of the voxel grid was added, so a warning can be missing; the missing check does not change the numbers; run the analysis again (mrf analyze)`.
This line names a current analysis only when that one has all checks.

A stored analysis whose modulus was computed with an older modulus method version gets one more
line, right after its `modulus:` line, for example
`modulus note: computed with an older modulus method (v3, current v4); run the analysis again (mrf analyze)`.
A modulus of a newer version gets
`modulus note: computed with a newer version of mrFOUNDRY (modulus method v12, this program v11); update mrFOUNDRY`.
The line is absent for a current modulus and for an analysis without a modulus.

The output ends with exactly eleven `workflow step` lines, one per step of the casting
engineer's workflow, in step order, after everything above: the same states the desktop app's
workflow steps panel shows (see [the eleven workflow steps](user/workflow-steps.md)), read only
from what the project file stores. A line is
`workflow step <number> <step>: <state>`, followed by ` (<reason>)` when the step has a
reason. The words are fixed identifiers, not translated:

- `<step>`: `import`, `orientation`, `parting`, `alloy_and_mold`, `mesh`,
  `modulus_analysis`, `risers`, `gating`, `yield`, `step_export`, `report` (steps 1 to 11).
- `<state>`: `done` (the project stores the result of the step), `not_set` (the program can
  do the step, but the project does not hold its result yet) or `not_tracked` (the project file
  does not store the step, so its state is unknown). Steps 5, 7, 8, 9 and 11 are always
  `not_tracked`: the program can make a mesh, propose risers and keep a list of them, and make a
  gating calculation with its yield and a report, but the project file stores none of them.
- `<reason>`: `mold_top_not_set` (step 3: the parting plane is measured along the mold top,
  which is not set), `alloy_not_set` (step 4), `mesh_not_stored` (step 5: a generated mesh
  is not stored in the project), `analysis_needs_rerun` (step 6: analyses are
  stored, but each ran on another model than the project's or has no modulus of the current
  or a newer method version), `risers_not_stored` (step 7: the list
  of risers is not stored in the project), `gating_not_stored` (step 8: a gating
  calculation is not stored in the project), `yield_not_stored` (step 9: the yield belongs to
  the gating calculation, for the gating mass and the riser volumes entered there, and is not
  stored either), `model_not_step` (step 10: the casting model
  is not a STEP file, so the project holds no solid to export), `step_solid_not_stored`
  (step 10: a STEP model whose solid was not stored under `cad/`) and `report_not_stored`
  (step 11: a report is made on demand and not stored in the project).

### `mrf set-mold`

Sets the mold top and the flat parting plane, the two choices the desktop app offers in its
Orientation menu and parting plane panel, and saves them in the project. It replaces the
casting model's `mold_orientation` and `parting_plane` (validated like the app does),
updates the modification date and leaves the files, the provenance and the stored analyses
as they are. Right before saving it reads the file again and applies only its own change to
that copy, so an analysis or a setting (for example the alloy) that another command or the
desktop app stored while the command ran is kept. In two cases it stops with `error:` (exit 1)
and leaves the file as it is: the file then holds another casting model, or
`--parting-height` was given without `--top` and the mold top in the file changed meanwhile
(the height was checked along the earlier one). There is no file lock: a change written
between that second read and the end of the save is still lost. That takes milliseconds for a
small project and can take seconds for one with a large model.

- `--top AXIS`: the model axis that points to the mold top, one of `+x -x +y -y +z -z`. A
  negative axis must be written with an equals sign: `--top=-z`. Another mold top removes
  the parting plane, because its offset is measured along the mold top (a note on stderr
  says so); give `--parting-height` in the same call to place it again, and the note is
  not printed. With `--no-parting-plane` in the same call the plane is removed on purpose,
  and the note is not printed either.
- `--parting-height MM`: the signed offset of the plane in mm from the model origin along
  the mold top, as the panel shows it. It must lie within the range of the model along the
  mold top (the range of the panel's controls); otherwise the command fails and the project
  is unchanged. A negative value is written `--parting-height=-30`. It needs a mold top,
  stored or given with `--top`.
- `--no-parting-plane`: removes the plane; the mold top is kept unless `--top` changes it.

At least one option is required; without one the command is an invalid command line (exit
code 2), reported before the project file is read. Setting what is stored already changes
nothing, and the command prints `unchanged`.

```text
$ mrf set-mold block.mrcast --top +z --parting-height 20
updated block.mrcast
mold top: +z
parting plane: 20 mm along the mold top (flat)

$ mrf set-mold block.mrcast --top +x
note: the parting plane was removed: place it again for the new mold top
updated block.mrcast
mold top: +x
parting plane: not set

$ mrf set-mold block.mrcast --parting-height 150
error: the parting height 150 mm is outside the model along the mold top: 0 to 120 mm
(exit 1)
```

The output is from real runs on the 120 x 80 x 40 mm block (along the mold top `+x` the block
spans 0 to 120 mm).

### `mrf set-alloy`

Sets the alloy of the project (workflow step 4) and saves its id in the project's `alloy_id`.
The alloys to choose from are the materials of kind `alloy` in the public material layer
(`data/materials`) with a user layer on top: the `materials/` of a foundry profile
(`--profile DIR`, which loads and checks the whole profile, ADR 0017) or a materials directory
(`--materials DIR`, ADR 0010). Exactly one of the two is required. An id that is not an alloy
there (unknown, or a mold or interface material) is an error (exit 1) that names the alloys
available, and the project is left as it is. The command adds, guesses or computes no material
data: it only checks the id and stores it.

It updates the modification date and changes nothing else in the project. Right before saving
it reads the file again, as `mrf set-mold` does, so an analysis, a mold top or a parting plane
stored meanwhile is kept, and another casting model in the file is an error (exit 1).
Setting the stored alloy again changes nothing, and the command prints `unchanged`.

With a draft profile (`status = "draft"`) the alloy is set as usual (exit 0), and stderr gets
the same warning as `mrf profile show`, for example
`warning: profile 'fictitious_foundry_b' r1 is a draft; every parameter, preset and table value resolved with it carries a warning`.
The warning is printed as soon as the profile is loaded, so it also comes before the error of
an unknown alloy.
A released profile whose content no longer matches its `content_hash` does not load, so that
is an error (exit 1). `--materials` has no manifest and prints no warning.

After the id it prints, indented, what the material registry holds for the alloy: its family,
its confidence (the lowest confidence of its entries), the layers (`public`, `user`) and
origins of its entries, and the BibTeX keys they cite (`none cited` when no entry cites a key,
with a note when an entry's source is still `TODO(source)`).

The public layer is the `data/materials` of the source checkout. The Windows bundle does not
include `data/`, so there it must be given with `--public-materials DIR`; without it the
command fails. The public layer of the repository has no alloys yet, so today the alloys come
from the profile or the materials directory.

```text
$ mrf set-alloy --help
usage: mrf set-alloy [-h] --alloy ID (--profile DIR | --materials DIR)
                     [--public-materials DIR]
                     project

Set the alloy of the project to an alloy of the public material layer with a
foundry profile's materials/ (--profile) or a materials directory
(--materials) on top. An id that is not an alloy there is an error. Nothing
else in the project changes.

positional arguments:
  project               the .mrcast project file

options:
  -h, --help            show this help message and exit
  --alloy ID            the alloy id
  --profile DIR         a foundry profile directory (ADR 0017)
  --materials DIR       a materials directory loaded on top of the public
                        layer (ADR 0010)
  --public-materials DIR
                        the public data/materials (default: the one of the
                        source checkout)
```

```text
$ mrf set-alloy block.mrcast --alloy fictitious_steel_a --profile tests/fixtures/profiles/fictitious_foundry_a
updated block.mrcast
alloy: fictitious_steel_a
  family: cast_steel
  confidence: medium
  layers: user
  origins: foundry_measurement
  sources: none cited

$ mrf set-alloy block.mrcast --alloy fictitious_green_sand_a --profile tests/fixtures/profiles/fictitious_foundry_a
error: unknown alloy: 'fictitious_green_sand_a' is not an alloy in the loaded materials; available alloys: fictitious_steel_a
(exit 1)
```

The output is from real runs on the block with the fictitious profile of the test fixtures.
`mrf info` then shows `alloy: fictitious_steel_a`.

### `mrf hot-spots`

Lists the hot spots and feeding zones of a distance field stored in the project, with their
moduli, and the necks between zones (geometric method; overheated corners, cores and chills are
not modeled). It needs an analysis that stored its distance field, so run `mrf analyze` without
`--no-field` first. It also reads the casting model of the project again, for the cooling
surface. Nothing is stored: the `.mrcast` file is not changed, because the project schema has no
place for zones yet (schema 4 is pending).

```text
$ mrf hot-spots --help
usage: mrf hot-spots [-h] [--analysis N] [--min-prominence-mm X]
                     [--convergence] [--riser-zone N]
                     project

Find the hot spots and feeding zones in the distance field stored in the
project and print them with their moduli (geometric method, ADR 0011:
overheated corners, cores and chills are not modeled). The shape factor k is a
number for comparison only. Nothing is written to the project.

positional arguments:
  project               the .mrcast project file

options:
  -h, --help            show this help message and exit
  --analysis N          number of the stored analysis as 'mrf info' lists it
                        (default: the last one that stored a distance field)
  --min-prominence-mm X
                        prominence a maximum needs to be a hot spot, in mm
                        (default: one voxel diagonal)
  --convergence         also compare the hot spots at the spacing of the
                        analysis (h) with those at h/2 (about 8 times as many
                        voxels: slower, needs more memory)
  --riser-zone N        also print the feeding routes and the Heuvers check
                        for a riser at zone N, as numbered in the zone list;
                        repeat for several risers (no default); with
                        --convergence, also compare the routes at h and h/2
```

`--analysis N` is 1-based, as `mrf info` lists the analyses (`analysis 1:`, ...). Without it,
the last analysis that stored a distance field is used; an analysis run with `--no-field` is
skipped. With `--analysis N` that names an analysis without a field, or a number beyond the
stored analyses, the command stops with an error. `--min-prominence-mm X` is the prominence a
maximum of the distance field needs to count as a hot spot; it must be 0 or more and finite.
The default is one voxel diagonal, and the value used is printed.

Without `--analysis` the command keeps to the last analysis with a field, also when an older version
of the program stored it and an earlier analysis is current: the number of the analysis used never
changes without a word. The first warning then names the current one instead of asking for a new
analysis, for example `...; analysis 1 is current; use --analysis 1`. Current means the same as in
step 6 of `mrf info` ([workflow-steps.md](user/workflow-steps.md#the-workflow-steps-panel)); the
analysis named also has a distance field of the present version. When the analysis used is one of
another model, the warning that the volumes are counted in whole voxels then gives only the reason
and does not ask for a new analysis either. An analysis calculated with the model in another size
gets one first warning with both sizes, as in `mrf info`, instead of the one about its version. The
warnings that only follow from the size, and the stored import warnings that reading the model today
does not give, are left out. When the voxel grid in the other size lies outside the model, no hot
spots can be found: the command ends with the same text as an error. `--convergence` otherwise
prints the results at h and ends with an error (exit code 1), because the check needs a grid of the
model. When the last analysis of the
project stored no field, a line on stderr before the warnings says which one is used, and how to get
the hot spots of a new one, unless a current one is named or a newer version of mrFOUNDRY stored the
one used:

```text
note: analysis 2, the last one, stored no distance field (it was run with --no-field), so analysis 1 is used; for the hot spots of a new analysis, run 'mrf analyze' without --no-field
```

The example is a 120 x 40 x 40 mm dumbbell (two 40 mm cubes joined by a 10 mm bar, made with the
T0 generator `boxes_union_mesh`), imported in meters and analyzed with a coarse spacing:

```text
$ mrf import dumbbell.stl --unit m -o dumbbell.mrcast
$ mrf analyze dumbbell.mrcast --spacing-mm 4
$ mrf hot-spots dumbbell.mrcast
hot spots of dumbbell.mrcast (analysis 1, geometric method)
min prominence: 6.928 mm
zones: 2
zone 1: position (22, 18, 18) mm, r = 18 mm, prominence -, V = 66 cm3, M = 6.408 mm, A cooling = 103 cm2, A contact = 0.64 cm2, k = 2.809, warnings: 0
zone 2: position (98, 18, 18) mm, r = 18 mm, prominence 15 mm, V = 66 cm3, M = 6.408 mm, A cooling = 103 cm2, A contact = 0.64 cm2, k = 2.809, warnings: 0
radii: the largest sphere at a zone can have a radius up to 3.464 mm larger than r because of the voxel grid
necks: 1
neck: zones 1-2, radius 3 mm (the true radius can be up to 3 mm smaller or 3.464 mm larger because of the voxel grid; the grid cannot tell whether the zones are connected here)
volumes: exact, from the part of every voxel that is metal
k = r / M is a number for comparison only, not a classification
warnings: 1
total time: 0.012 s
warning: only about 2.00 voxels across the thinnest wall of the casting (estimated 8 mm, voxel 4 mm; at least 4 are needed): the distance field in that wall is unreliable, so the hot spots, feeding zones and necks in it and next to it depend on the grid; give a finer voxel spacing
```

Each neck line says how much smaller and how much larger than the printed radius the true one can be
because of the voxel grid. These are limits for any shape of neck, not estimates. A radius of
at most half a voxel diagonal can also come from two parts that do not touch; the line then says
that the grid cannot tell whether the zones are connected here. When the distances were not
measured to the surface, the line says `uncertainty not known` instead.

`--convergence` also runs the hot-spot search at the voxel spacing h of the analysis and at h/2
and prints the two counts, the matched pairs and the hot spots without a match. The grid at h/2
has about eight times as many voxels, so the check runs only when asked. `--riser-zone N` may be
given more than once and has no default: it prints the feeding route of every other zone to the
riser zones, with the Heuvers check at each neck (the radius of the neck, the largest hot spot
behind it and the padding the neck would need, the deficit; the warning says by how much the voxel
grid can make it too small). Zones with the same worst neck get one warning together, which names
all of them and gives the largest deficit, except a zone next to a riser that does not touch the
casting or one with a gap between two bodies on its route; each `route:` line gives that of its own
zone. A number outside the zone list (1 to the number of zones) is an invalid command line: exit
code 2, nothing printed on stdout. The
verdict is the one of the feeding zone panel (`HotSpotComparison.agrees`): every hot spot has a
counterpart on the other grid and, for every match, the offset (the distance from the position at
h to the position region at h/2) is within its limit. The shift alone does not decide it (see the
glossary), so each `match:` line also gives the offset and its limit, and the last lines give the
largest of each and `result: converged` or `result: not converged: the hot spots depend on the
grid`. When the two grids agree but the one at h/2 has a warning, the line is `result: no difference
found, but not confirmed, because of N warnings about the grid at h/2`: a hot spot that neither grid
resolves is missing on both. A warning that some metal could belong to several zones does not count
here, nor does one about a section or a narrow place thinner than the estimated thinnest wall when the
grid at h/2 has at least 4 voxels across it. A low pin or rib that is named at h/2 but is too low
for the grid at h (less than half a voxel edge tall) does not count either, when the grid at h can
search for places of its width. With warnings only about the grid at h the line stays
`result: converged` and ends with `(the grid at h has N warnings)`: the grid at h/2 resolves that
part. A warning about such a section or place does not count there when the grid at h has enough
voxels across it, because then only the estimate is concerned. The warnings about the grid at h/2
start with `at h/2:`, because its zones have numbers of their own. One about such a section or place
is left out when both grids have enough voxels there and the grid at h has a warning of the same
kind: it would only repeat that nothing has to be done. When a grid of the check joins
separate bodies that have a gap between them in the model, a `result note:` line after the result
says which grid does and that the result is about the joined shape: close the gap or resolve it
with the grid, because a finer spacing alone can join bodies that a coarser one keeps apart. For an
analysis from before the import turned triangles of the model, a `result note:` line says not to take
the result for the zones printed (see the warnings below). The necks count as well (`the necks depend on
the grid`): each `neck match:` line gives the radius of a neck at h and at h/2 (`-` when the two zones do not touch on that grid), the change, its
limit and the true radii that each grid allows. What is compared is the widest way between the two
zones, through any zones; the line prints it when it is not the neck itself. Where several zones
meet around a point, the position of the grid decides which of them touch, so a neck on one grid
only is no disagreement while a way as wide exists on the other. `(joined on one grid only)` means
that there is no way at all on the other grid; that counts as not converged. The limit is the
largest change with which both grids allow the same true radius, so a change within it does not show
that a radius is accurate. A neck without a known uncertainty is listed with `no limit known, not
checked`; it does not change the verdict, but gives a warning. From 625 000 inside
voxels or 2.5 million cells in the box around the solid, both at h, where the window asks before the
check, a `note:` on stderr gives the size that caused it, estimated at h/2 (eight times as many), the
indicative time and memory, and says that each figure comes from one
computer only and that a slower one takes longer. The time part has the
meaning of the window's text: "the whole check took about L to H s on the measurement computer for
shapes with few triangles and 1 million inside voxels or more at h; a model with many triangles can take
longer, even with fewer voxels". The memory estimate counts the cells of the box and the inside
voxels. Both estimates are for this command, which runs the check in its own process; the window
names a longer time and more memory, because it runs the check in a child process and its times were
measured on a slower computer. For an analysis
stored by a version that measured the distances to voxel centers, the radii at h in the `match:`
lines can differ from those in the zone table, because the check measures them again, to the surface
(unless two bodies face each other across less than one voxel diagonal). The convergence check
rebuilds the grid at h from the casting model, so the zone numbers in its
`match:` lines refer to that grid, not necessarily to the zone table above. Both
parts print after the zone table, on stdout; their warnings go to stderr. Nothing is stored.

With both options the feeding routes at h/2 are found as well, with the risers in the matched zones.
Each `route match:` line gives both routes in the zone numbers at h (a zone without a match as
`[N at h/2]`) and both largest deficits. The `route limit:` line below it gives the largest change of
the deficit that is no difference, and the true deficits that each grid allows for its own route. For
the same route on both grids, the limit is the change with which both allow the same true deficit.
For another route it is how much more than the smaller deficit the grid with that deficit allows at
most. For two deficits that are equal apart from rounding it is the smaller of the limits for a rise
and for a fall.

The `route result:` line is a verdict of its own; `result:` does not depend on the risers. Where the
routes agree but `result:` is not `converged`, it is `no difference found, but not confirmed`. It is
`not converged` when a zone is fed on one grid only, or when a largest deficit changes by more than
its limit. A warning then names the zone, the routes and the deficits, and says what to do: a riser
of its own for a zone fed on one grid only; otherwise plan for at least the larger deficit, or check
on a finer grid. When a route leads across a gap between two separate bodies that the grid joined,
the warning says that instead: merge the bodies in CAD if they form one casting, or give the zone a
riser of its own if the gap is meant. When the route changed and the larger deficit comes from the hot spot of another
zone on the way, the warning names that hot spot (`past hot spot N`). It names the cause when the
grids show it: two ways that are nearly equally wide, a zone that exists on one grid only, or zones
that touch on one grid only. Another route with a deficit within the limit is printed but is no
difference. The routes are `not compared` when a riser zone has no match at h/2, or when the check
finds other zones at h than the stored analysis has. They are `not fully checked` when another zone
of either grid has no match (an `unmatched route:` line names it) or the distances were not measured
to the surface.

For the dumbbell above (only stdout is shown; the run also prints warnings):

```text
$ mrf hot-spots dumbbell.mrcast --convergence --riser-zone 1
...
convergence: spacing h = 4 mm, h/2 = 2 mm
hot spots: 2 at h, 2 at h/2, 2 matched
match: zone 1 at h = zone 1 at h/2: position (22, 18, 18) mm -> (21, 19, 19) mm, shift 1.732 mm, offset 1.732 mm (limit 5.196 mm), r = 18 -> 19 mm
match: zone 2 at h = zone 2 at h/2: position (98, 18, 18) mm -> (99, 19, 19) mm, shift 1.732 mm, offset 1.732 mm (limit 5.196 mm), r = 18 -> 19 mm
neck match: zones 1-2 at h = zones 1-2 at h/2: radius 3 -> 4 mm, change 1 mm (limit 3.859 mm), true radius 0 to 6.464 mm by the grid at h, 3.606 to 5.732 mm at h/2
largest shift 1.732 mm, largest offset 1.732 mm, limit 5.196 mm
result: converged: every hot spot has a counterpart on the other grid and its position is within its offset limit (the shift can exceed the limit where the geometry does not fix one position); the necks change by no more than their limits, which does not show that a radius is accurate (see the true radius that each grid allows) (the grid at h has 1 warning)
feeding routes: riser zones 1
route: zone 2 to riser zone 1 via 2 -> 1, bottleneck radius 3 mm, max deficit 15 mm
neck: zones 1-2, radius 3 mm (the true radius can be up to 3 mm smaller or 3.464 mm larger because of the voxel grid; the grid cannot tell whether the zones are connected here), far peak zone 2 r = 18 mm, deficit 15 mm
unfed zones: none
route match: zone 2 at h = zone 2 at h/2: same route 2 -> 1, max deficit 15 -> 15 mm
route limit: zone 2: change of the max deficit up to 5.591 mm, true deficit 11.54 to 21.46 mm by the grid at h, 13.27 to 17.13 mm at h/2
route result: converged: every zone is fed on both grids or on none, and no largest deficit changes by more than its limit
```

The grid at h/2 can exceed the limit of 100 million cells although the analysis at h fits. The
command then does not start the check and prints no `note:` about its time and memory. It prints
everything it found at h (the zones, the necks, the warnings and, with
`--riser-zone`, the feeding routes) without the `convergence:` part, and ends with this error and
exit code 1:

```text
error: the convergence check needs a finer grid (h/2), which would exceed the cell limit: the grid would have N cells, more than max_cells=100000000; the results at h are printed on stdout; for the check, run a coarser analysis first (mrf analyze --spacing-mm), or run without --convergence
```

The limit cannot be changed. To check the convergence, run `mrf analyze` with a larger
`--spacing-mm` and then `mrf hot-spots --convergence` on that new analysis.

Lengths are printed in millimeters, volumes in cm3 and areas in cm2 (the project stores SI), with
four significant digits and no exponent, as in the zone table of the desktop app. The coordinates
of a position (in the `zone`, `match:` and `unmatched:` lines) are the exception: each is rounded
to at most half the voxel spacing of its axis, like the layer position in the Distance field panel.
Four digits stay where they are fine enough for that; far from the origin, as in a part exported
in assembly coordinates, a position takes more (`12021`, not `12020`).

Per zone: the position of the hot spot, the inscribed radius `r`, the prominence, the volume `V` and
modulus `M` of the zone, the cooling area and the contact area, the shape factor `k` and the number
of warnings of the zone. `r` is taken at a voxel center, so it can be up to half a voxel diagonal
below the radius of the largest inscribed sphere of the triangle mesh, and never above it; the
`radii:` line gives that limit in millimeters. Here `r` is 18 mm where the radius is 20 mm. When the
distances were not measured to the surface, or by an earlier version that could measure them to
another surface, the line says that the uncertainty is not known. A value that is missing is printed
as `-`: zone 1 above has no prominence, and the same holds for `M` and `k` when they cannot be
determined. `k = r / M` is a number for comparison only, not a classification of the shape. A zone
that warns about its thick part also has `M thick part = ... mm` after `M`, the modulus to use for
its riser. A zone with walls that the grid does not resolve has `M for a riser >= ... mm` instead:
size the riser from that value and not from `M`. `M not for a riser (see the warning)`
means that the grid is too coarse for any such value: use a finer voxel spacing. A zone of a STEP
model that warns about surface in narrow gaps between bodies has `M with the gaps = ... mm` right
after `M`: the modulus of the whole zone if the gaps are real. `M thick part` leaves such surface
out too where it lies at the thick part, and is then also too large. A zone that warns
about undecided metal has `V undecided = ... % (could be in: ...)`: the share of its volume that
could as well belong to those zones ([warnings](user/hot-spots-and-feeding-zones.md#warnings)). With
`--convergence`, `undecided:` lines
give the same for the zones at h/2 when one warning stands for more than four of them. The
`volumes:` line says whether the volumes are exact, estimated in part or counted in whole voxels,
as the `modulus volume:` line of `mrf analyze` does. A neck line gives the two zones it joins and the
neck radius.

Warnings are printed on stderr as `warning: ...` and do not change the exit code. When the distance
field was stored by an older version of the distance analysis, the first warning says so: the radii,
the shape factors, the zones and their moduli, the necks, the routes and the padding advice taken
from it can be wrong, and `mrf analyze` should be run again, or the current analysis of the project
used, which the warning then names. For an analysis from before mrFOUNDRY
turned triangles that face the wrong way at import, the same warning gives that as a second cause
when the model has such triangles; the modulus of the casting can then be wrong too. When the
volumes of the zones are counted in whole voxels because of that, the `volumes:` line and the
warning about it give the reason: `the triangles were turned after the analysis was stored`. When
none of this applies, but the analysis was stored before a check of the voxel grid was added, the
first warning says that a warning can be missing and that the missing check does not change the
numbers; it names a current analysis only when that one has all checks. The
stored warnings that come from such triangles, with their advice to repair the model, are left out
when reading the model again turns the triangles: the new analysis is enough. The warning that part
of the surface has no voxel nearby stays, because thin walls can cause it too, but no longer advises
to repair the model. When reading cannot turn the triangles, all of them stay unchanged. For a field
from before version 5 of the distance analysis, which measured to the voxel centers, two notes come
after the results, and again on stderr after the warnings. The `convergence note:` says that the
convergence check calculates its own fields at h and h/2 with the current version, so its numbers
cannot be compared with those of the stored field. The `padding note:`, where a warning advises to
pad the necks, says that the padding can be too small. When the import turns triangles of the model
that it did not turn for the chosen analysis, the convergence check can look at another shape than
that analysis, namely where bodies overlap or touch. A `result note:` after the `result:` line, and a `route result note:` after the `route
result:` line, then say not to take the result for the hot spots, necks and feeding routes of the
stored analysis; the same note comes on stderr after the warnings. When a later version of the
program stored the field, the first warning says that instead and advises to update mrFOUNDRY. Then come the
warnings stored with the chosen analysis, which `mrf analyze` printed too (for example a gap closed
on the grid or an unlikely length unit), then those of reading the model again, then those of the
hot spots and of the two checks. A warning with the same text is printed once. A stored import
warning whose text is outdated is left out when reading the model again gives the same warning in
today's words. A stored warning about the voxel volume is left out when an older modulus method gave
it: the command checks the volumes of its own moduli with the current method. A stored warning about
cooling area in closed gaps loses its values when a modulus method before version 19 gave it and a
zone now counts such gaps as contact; it then says that a new analysis tells whether wider gaps are
left, or names the current analysis when the project holds one, as above. When more than four
zones warn about their thick part, one warning stands for all of them; it names the first eight
zones and the largest value, and each `zone` line has the value of its zone. The same holds for
undecided metal, for surface in narrow gaps between bodies that counts as contact, for walls that
the grid does not resolve, and for zones whose modulus is larger than the radius of their largest
sphere ([warnings](user/hot-spots-and-feeding-zones.md#warnings)). Too few voxels across the
thinnest wall are also reported once: when the hot spot
step finds the same as the analysis, only its own warning is printed. The `warnings:` line counts
the printed warnings, while the number at the end of a `zone` line counts only the warnings of that
zone, so it can be 0 when there are warnings about the whole casting or its grid. The coarse spacing
of the example is for speed: both the analysis run before it and `mrf hot-spots` itself warn that
only about 2 voxels cross the thinnest wall, so use a finer `--spacing-mm` for real work.

Exit codes are the ones of the other commands: 0 success (warnings allowed), 1 error, 2 invalid
command line, 130 interrupted with Ctrl-C.

```text
$ mrf hot-spots dumbbell.mrcast --analysis 5
error: the project has 1 analysis, no analysis 5
(exit 1)

$ mrf hot-spots dumbbell.mrcast --min-prominence-mm -1
usage: mrf hot-spots [-h] [--analysis N] [--min-prominence-mm X]
                     [--convergence] [--riser-zone N]
                     project
mrf hot-spots: error: argument --min-prominence-mm: must be 0 or more and finite, got '-1'
(exit 2)
```

Other errors with exit code 1 include a project file that does not exist, a project without any
analysis (`run 'mrf analyze' first`), a project whose analyses stored no distance field, and a
stored field without any voxel inside the solid, as after the run of `gap.mrcast` under
[`mrf analyze`](#mrf-analyze):

```text
$ mrf hot-spots gap.mrcast
error: the grid has no voxel inside the solid
(exit 1)
```

### `mrf size-riser`

Sizes a cylindrical riser by the modulus method for a zone whose modulus you enter, for example
the `M` of a zone that `mrf hot-spots` lists. It is a calculator on the riser rules of the program
(`mrfoundry.rules.riser`): the required riser modulus from the modulus of the zone and the
margin, then the diameter and height of the smallest cylinder with the given height-to-diameter
ratio that reaches it and, on request, the feed volume check. It reads and writes no project, and
builds no solid.

```text
$ mrf size-riser --help
usage: mrf size-riser [-h] --zone-modulus-mm M --margin X
                      --margin-basis {modulus,time} [--chvorinov-exponent N]
                      --height-to-diameter R
                      --cooling-faces {none,top,bottom,both}
                      [--fed-volume-cm3 V] [--feed-efficiency E]
                      [--shrinkage B] [--margin-source KEY]
                      [--chvorinov-exponent-source KEY]
                      [--height-to-diameter-source KEY]
                      [--feed-efficiency-source KEY] [--shrinkage-source KEY]

Size a cylindrical riser by the modulus method for a zone whose modulus you
enter, and check its feed volume when --fed-volume-cm3, --feed-efficiency and
--shrinkage are given. No value has a default: enter the ones of your alloy,
riser type and foundry practice, with the BibTeX keys of their sources. A
value without a source key is used with a warning. The exponent, the height-
to-diameter ratio and a margin above 1 have no validity range: a mistyped one
gives a wrong riser without a warning about it. No project is read or written.

options:
  -h, --help            show this help message and exit
  --zone-modulus-mm M   solidification modulus of the fed zone, in mm
  --margin X            safety margin of the riser over the zone,
                        dimensionless; 1 means no margin
  --margin-basis {modulus,time}
                        what the margin multiplies: the modulus or the
                        solidification time
  --chvorinov-exponent N
                        exponent of Chvorinov's rule; required with --margin-
                        basis time, and only there
  --height-to-diameter R
                        height of the riser divided by its diameter
  --cooling-faces {none,top,bottom,both}
                        end faces of the riser that give off heat (the side
                        always does); the bottom of a riser with its whole
                        base on the casting does not, the ring around a neck
                        does
  --fed-volume-cm3 V    volume of the fed zone, in cm3 (feed volume check)
  --feed-efficiency E   largest fraction of the riser volume the shrinkage
                        cavity may take up, the riser's own shrinkage
                        included; above 0, at most 1 (feed volume check)
  --shrinkage B         volumetric shrinkage of the alloy on solidification,
                        as a fraction from 0 to below 1 (feed volume check)
  --margin-source KEY   BibTeX key of the source of --margin; repeat for
                        several
  --chvorinov-exponent-source KEY
                        BibTeX key of the source of --chvorinov-exponent;
                        repeat for several
  --height-to-diameter-source KEY
                        BibTeX key of the source of --height-to-diameter;
                        repeat for several
  --feed-efficiency-source KEY
                        BibTeX key of the source of --feed-efficiency; repeat
                        for several
  --shrinkage-source KEY
                        BibTeX key of the source of --shrinkage; repeat for
                        several
```

`--zone-modulus-mm` is in millimeters and `--fed-volume-cm3` in cm3. Lengths and moduli are printed
in millimeters and volumes in cm3. Results have up to six significant digits. The other values are
dimensionless; the feed efficiency and the shrinkage are fractions, not percent.

No value has a default. The margin, the height-to-diameter ratio, the feed efficiency, the
shrinkage and the exponent of Chvorinov's rule depend on the alloy, the riser type and the foundry
practice, and the program does not suggest any. A required option that is missing is a usage error
that names it. Each of these five values has an option `--...-source` (for example `--margin-source`)
for the BibTeX key of the source it comes from; repeat it for several keys. The keys of a value
are on its `input` line, and the `source keys` line at the end lists all of them once;
`(no key given)` stands where there is none. The command checks only the form of a key, not whether
it exists in a bibliography. A value without a key is used, and one
`warning:` lists all of them with their options and says that the result has low confidence. A
source key for a value that is not given is a usage error.

- `--margin-basis modulus`: the margin multiplies the modulus of the zone.
- `--margin-basis time`: the margin multiplies the solidification time. This needs
  `--chvorinov-exponent`, which is a usage error on the `modulus` basis.
- `--cooling-faces`: the end faces of the riser that count as cooling surface, `none`, `top`,
  `bottom` or `both`. The side always counts.
  `none` and `top` are exact only when the whole base of the riser is on metal. On a neck, or on a
  pad narrower than the riser, the ring of the base around the contact cools too, and the printed
  riser modulus is too high: by 15 % for a riser as high as its diameter, with a cooling top, on a
  contact of half its diameter. Counting the bottom as well is then on the safe side for the riser
  modulus: `both` instead of `top`, or `bottom` instead of `none` when the top does not cool. These
  figures are volume over cooling area only, without the side of the neck.
- `--zone-modulus-mm`: used as given. The `M` of a zone that `mrf hot-spots` lists includes the
  thinner parts of the zone, so for a boss on a thin wall it is too low, and the riser can freeze
  before the boss. `mrf hot-spots` warns when the thick part alone has a modulus more than 10 %
  higher, and gives it: enter that one here, but keep the volume of the whole zone in
  `--fed-volume-cm3`. When the grid does not resolve walls of the zone, it gives `M for a riser`
  instead: enter that one or more. It does not warn when the wall is more than about half as thick as the thick
  part, nor where walls or ribs of similar thickness cross
  ([limits](user/hot-spots-and-feeding-zones.md#warnings)). This command does not know the casting,
  so it cannot warn. The contact with the riser takes cooling surface from the zone, so with the
  riser on it the zone has a higher modulus than the `M` of the casting alone that `mrf hot-spots`
  lists. A cube of 100 mm has 16.67 mm, and 18.19 mm with a riser contact of 80 mm diameter on one
  face. The command does not correct for this, so the real margin is smaller than the one entered,
  and counting the bottom does not always make up for it.

Which values are checked against a range:

- A margin below 1 gives a `warning:`, on either basis: the riser then solidifies before the zone it
  should feed. The riser is still printed and the exit code is 0.
- A feed efficiency above 1 and a shrinkage of 1 or more are errors (exit code 1). These are only the
  limits of what is possible: a mistyped value inside them gives no warning about it, and it can
  change the result of the feed volume check.
- The exponent of Chvorinov's rule, the height-to-diameter ratio and a margin above 1 have no
  validity range, because no source for one is known yet. They only have to be positive numbers. A
  mistyped one, for example a margin in percent, gives a wrong riser without a warning about it,
  also when the value has a source key. A run without warnings does not mean that these values are
  right.

The lines that start with `input` show every value the calculation used, as the rules got it, with
up to 12 significant digits. Check them first: a value in the wrong unit can change the riser or the
feed volume check without any warning. The inputs of the feed volume check are there only when it
runs.

The numbers in these examples are made up to show the output; they are not recommended values,
and the source keys name no real source:

```text
$ mrf size-riser --zone-modulus-mm 20 --margin 1.1 --margin-basis modulus \
    --height-to-diameter 1 --cooling-faces top
input zone modulus: 20 mm
input margin: 1.1, source keys: (no key given)
input margin basis: modulus
input height-to-diameter ratio: 1, source keys: (no key given)
input cooling end faces: top
required riser modulus: 22 mm
riser diameter: 110 mm
riser height: 110 mm
riser modulus: 22 mm
riser volume: 1045.36 cm3
feed volume check: not run (needs --fed-volume-cm3, --feed-efficiency, --shrinkage)
source keys: (no key given)
warning: these 2 values were given without a source, so the result has low confidence: margin (--margin-source), height-to-diameter ratio (--height-to-diameter-source); give the BibTeX key of the source with the option in parentheses
```

The feed volume check runs only when `--fed-volume-cm3`, `--feed-efficiency` and `--shrinkage` are
all given; some of them without the others is a usage error. It compares the volume the riser can
give (the feed efficiency times the riser volume) with the shrinkage of the zone and the riser
together, and prints the smallest riser volume that is enough. That line reads
`none (no riser volume is enough)` when the feed efficiency is not above the shrinkage. A riser
that is too small is a warning, so the exit code is still 0. The text of that warning comes from the
rule and gives the volumes in cm3:

```text
$ mrf size-riser --zone-modulus-mm 20 --margin 1.1 --margin-basis modulus \
    --height-to-diameter 1 --cooling-faces top --fed-volume-cm3 5000 \
    --feed-efficiency 0.3 --shrinkage 0.1 \
    --margin-source FakeMargin2000 --shrinkage-source FakeShrinkage2000
input zone modulus: 20 mm
input margin: 1.1, source keys: FakeMargin2000
input margin basis: modulus
input height-to-diameter ratio: 1, source keys: (no key given)
input cooling end faces: top
input fed volume: 5000 cm3
input feed efficiency: 0.3, source keys: (no key given)
input shrinkage: 0.1, source keys: FakeShrinkage2000
required riser modulus: 22 mm
riser diameter: 110 mm
riser height: 110 mm
riser modulus: 22 mm
riser volume: 1045.36 cm3
feed volume check: not sufficient
feed volume available: 313.609 cm3
feed volume required: 604.536 cm3
minimum riser volume: 2500 cm3
source keys: FakeMargin2000, FakeShrinkage2000
warning: these 2 values were given without a source, so the result has low confidence: height-to-diameter ratio (--height-to-diameter-source), feed efficiency (--feed-efficiency-source); give the BibTeX key of the source with the option in parentheses
warning: the riser can give 313.609 cm3 but the fed zone and the riser need 604.536 cm3; the riser needs at least 2500 cm3
```

The results go to stdout and the warnings to stderr. Zero, a negative number, NaN and infinity are
usage errors (exit code 2); only the shrinkage may be 0. A feed efficiency above 1, a shrinkage of 1
or more, a source key that is not a valid BibTeX key, and inputs so large or small that a result
leaves the floating-point range are errors with exit code 1.

```text
$ mrf size-riser --zone-modulus-mm 20 --margin 1.1 --margin-basis modulus \
    --height-to-diameter 1 --cooling-faces top --fed-volume-cm3 5000
error: the feed volume check needs --fed-volume-cm3, --feed-efficiency, --shrinkage together; missing: --feed-efficiency, --shrinkage
(exit 2)
```

### `mrf gating`

Calculates the gating system of a project: the effective head, the masses and the yield, the pour
time, the choke, the areas of the sprue bottom, the runner and the ingates, the ingate velocities
and, with filter data, the filter areas. The casting model and the mold top come from the project,
everything else from a TOML file (`--inputs`). Nothing is stored in the project.

The calculation is a quasi-steady hydraulic model. It is **not validated against measured pours**
and is not a filling simulation. What it leaves out is listed in the module docstring of
[`mrfoundry.workflow.gating`](../packages/mrf-workflow/src/mrfoundry/workflow/gating.py).

```text
$ mrf gating --help
usage: mrf gating [-h] --inputs FILE [--json PATH] [--html PATH] [--pdf PATH]
                  [--force]
                  project

Calculate the choke, the areas of the gating system and the ingate velocities
for the casting model and the mold top of the project, with the inputs of a
TOML file. No input has a default, except that the gate level is that of the
parting plane of the project when the file gives none. The model is not
validated against measured pours. The project file is not changed.

positional arguments:
  project        the .mrcast project file (not changed)

options:
  -h, --help     show this help message and exit
  --inputs FILE  the TOML file with the inputs, in SI units
  --json PATH    also write the result as JSON, in SI units, with the inputs,
                 the warnings and the source keys
  --html PATH    also write the calculation as one self-contained HTML page,
                 with the inputs, the warnings, the sources and the limits of
                 the model
  --pdf PATH     also write the content of that page as a draft PDF, with the
                 exact SI values in the text
  --force        overwrite the JSON, HTML or PDF file if it exists
```

The project needs a mold top; without one the command stops and names `mrf set-mold`. The gate
level is `gate_level_m` of the input file. When the file leaves it out, the height of the parting
plane of the project is used, and the line `reference gate level from:` says so. With neither, the
command stops and names both ways to give it. No other input has a default, and the program does
not suggest any value.

`gate_level_m` and `metal_level_m` are heights along the mold top. The optional key `mold_top` of the
input file is the direction they were entered for, as a unit vector in model coordinates:
`mold_top = [0.0, 0.0, 1.0]` is +Z. The app writes it when it saves the inputs and a mold top is
chosen. When the project has another mold top, the same numbers mean other heights in the casting:
the command then stops with an `error:` line that names both directions (exit code 1). Correct the
levels and the key; the program never converts a level. Directions that differ only by rounding are
the same. A file without the key is calculated with the mold top of the project, and nothing is
compared.

All values in the input file are in SI units (meters, kilograms, seconds), and points and levels are
in the coordinates of the model. The module docstring of
[`mrfoundry.app.gating_input_file`](../packages/mrf-app/src/mrfoundry/app/gating_input_file.py)
lists every key. A value without source keys is used; one warning lists all such values with their fields.

**Every value in this example is fictitious**: none is a value of a real alloy, foundry or filter,
and the source keys name no real source. Do not copy them. The project is the 120 x 80 x 40 mm
block after `mrf set-mold block.mrcast --top +z --parting-height 20`, and `gating.toml` is:

```toml
# Fictitious values: not those of a real alloy, foundry or filter.
metal_level_m = 0.17
gating_mass_kg = 1.0
mold_class = "sand"
riser_volumes_m3 = [0.0001]

[density_liquid_kg_per_m3]
value = 7000.0
source_keys = ["FakeLiquid2000"]

[density_solid_kg_per_m3]
value = 8000.0
source_keys = ["FakeSolid2000"]

[loss_coefficient]
value = 0.5
source_keys = ["FakeMu2000"]
effective_head_method = "fill_profile"

[gravity_m_per_s2]
value = 10.0
source_keys = ["FakeGravity2000"]

[pour_time.sqrt_mass]
coefficient_s_per_sqrt_kg = { value = 2.0, source_keys = ["FakeS2000"] }
mass_basis = "gross_poured"

[gating_ratio]
ratio = [1, 2, 2]
system_type = "unpressurized"
source_keys = ["FakeRatio2000"]

[velocity_limit]
velocity_limit_m_per_s = { value = 0.5, source_keys = ["FakeLimit2000"] }
verified = true

[[ingates]]
point_m = [0.0, 0.04, 0.02]

[[ingates]]
point_m = [0.12, 0.04, 0.02]

[filters]
count = 1
capacity_kg_per_m2 = { value = 10000.0, source_keys = ["FakeFilter2000"] }
```

```text
$ mrf gating block.mrcast --inputs gating.toml --json gating.json --html gating.html --pdf gating.pdf
model: quasi-steady hydraulic calculation, not validated against measured pours and not a filling simulation
stored: nothing is stored in the project
mold top: +z
reference gate level from: the parting plane of the project (the input file gives no gate_level_m)
pour time method: from the square root of the mass
choke by the gating ratio: sprue bottom
required filter area from: the filter capacity
input liquid density: 7000 kg/m3
input loss coefficient mu: 0.5, determined with the effective head from the real shape
input gravity g: 10 m/s2
input mold class: sand mold
input gating ratio: 1 : 2 : 2 (sprue bottom : runner : ingates), unpressurized
input ingate velocity limit: 0.5 m/s, verified
input flow split: not given, in proportion to the ingate areas
input number of filters: 1
input filter capacity: 10000 kg/m2
input solid density: 8000 kg/m3
input riser volume 1: 100 cm3
input pour time coefficient s: 2 s/kg^0.5, for the gross poured mass
input ingate 1: point (0, 40, 20) mm, area from the gating ratio
input ingate 2: point (120, 40, 20) mm, area from the gating ratio
casting height: 40 mm
casting height above the reference gate level: 20 mm
level of the casting bottom: 0 mm
level of the casting top: 40 mm
reference gate level: 20 mm
metal level: 170 mm
metal head: 150 mm
effective head from the real shape: 144.8 mm
literature effective head (for comparison only): 145 mm
filled volume fraction: 100 %
level the metal reaches above the reference gate level: 20 mm
peak-to-mean flow ratio: 1.018
casting mass: 3.072 kg
riser mass 1: 0.8 kg
gating system mass: 1 kg
gross poured mass: 4.872 kg
yield: 63.05 %
pour time: 4.415 s
mean volume flow: 157.7 cm3/s
choke area: 1.853 cm2
choke area from the literature effective head (for comparison only): 1.852 cm2
choke area over that from the literature effective head (for comparison only): 1.001
sprue bottom area: 1.853 cm2
runner area: 3.706 cm2
total ingate area by the gating ratio: 3.706 cm2
area of one filter from its capacity: 4.872 cm2
required area of one filter: 4.872 cm2
ingate 1: moved 0 mm to the casting surface, level above the reference gate level 0 mm, area 1.853 cm2, mean flow 78.83 cm3/s, mean velocity 0.4254 m/s, velocity limit 0.5 m/s, within the limit
ingate 2: moved 0 mm to the casting surface, level above the reference gate level 0 mm, area 1.853 cm2, mean flow 78.83 cm3/s, mean velocity 0.4254 m/s, velocity limit 0.5 m/s, within the limit
source keys: FakeSolid2000, FakeS2000, FakeMu2000, FakeGravity2000, FakeLiquid2000, FakeRatio2000, FakeLimit2000, FakeFilter2000
warnings: 1
wrote gating.json
wrote gating.html
wrote gating.pdf
warning: the volume profile covers the casting alone: the risers fill together with it, but only their volume is known, not their shape, so the effective head leaves them out; their mass is in the poured mass
```

- The lines that start with `input` show the inputs that are not among the values of the result, as
  the calculation got them, with up to 12 significant digits. Check them first: a density, `mu` or
  `g` in the wrong unit changes the choke, and no warning judges whether a value is plausible. The
  levels, the gating system mass and an entered pour time are among the values below them, and
  `mold top:` is the direction of the project that the levels are measured along.
- The mold class, the system type and the effective-head method of `mu` are printed in the words of
  the input panel, for example `from the real shape` for `fill_profile`. The input file and the JSON
  output have the identifiers.
- Lengths are printed in millimeters, areas in cm2, flows in cm3/s, and the yield and the filled
  volume fraction in percent; the values of the result have four significant digits, or more where four
  are not enough: the levels of the casting bottom, the casting top, the gate and the metal are at
  least as fine as the casting height, however far the casting is from the origin. A line marked
  `(for comparison only)` comes from the literature effective head; nothing is sized with it.
- The calculation moves every ingate point to the nearest point of the casting surface. The distance
  is in the `ingate` line, and no warning judges it: check it, because a point given in millimeters
  instead of meters is moved too.
- An ingate at the metal level or above it is left out, because no metal flows through it. Its
  `ingate` line has no area, flow or velocity and ends with `left out: not below the metal level`, and
  a warning names it. The flow is divided among the other ingates, by their areas or by `flow_split`
  scaled to add up to 1 again; the element areas from the gating ratio, the choke and the pour time
  are not adjusted. An entered area of such an ingate is marked `(not used)`. When every ingate is
  left out there are no ingate velocities, and the velocity limit and the flow split are marked too.
- `choke by the gating ratio` is the smallest element when the ingates have the areas of the ratio and
  none of them is left out. When ingates are left out, the others can together be narrower than the
  choke. They are then the smallest element, and a warning gives both areas. With a filter there is
  also the warning that the gating system `chokes at the ingate`, even when `choke by the gating ratio`
  names the sprue bottom. With entered ingate areas (`area_m2`) another element can be the smallest: a
  warning then says so with its area.
- The entered areas of all ingates together cannot be larger than the whole surface of the casting.
  When they are, a warning gives both areas in m2 and cm2: `area_m2` was probably typed in cm2 or
  mm2. The numbers do not change, so the velocity can then be far too low and read `within the
  limit`. The areas of ingates that are left out count too. A smaller mistake, with areas that still
  fit on the casting, gives no such warning. Areas from the gating ratio are checked in the same way.
  When they are too large, another input is wrong, for example a riser volume typed in cm3 instead
  of m3.
- The warnings go to stderr in full and do not change the exit code. The `warnings:` line counts
  them, with those of reading the casting model. The values without a source share one warning; the
  JSON and HTML output have one for each value. When several warnings have the same text, each of
  these lines has the code of the warning before the text. With `mold_class = "permanent"`, for
  example, the warning about the choke formula is printed as `warning: out_of_range: ...` and as
  `warning: low_confidence: ...`.
- When the pour time chart does not cover the mass, the result is incomplete: a chart is never
  extrapolated. What needs no pour time is printed, a line `not calculated:` gives the reason, and
  the exit code is 0. The inputs of the steps left out are marked `(not used)`: they had no effect
  and were not checked.
- An input that the calculation refuses is an `error:` line that names the input file, with exit
  code 1. An error about the value of one key names it as in the file where possible,
  with list entries counted from 1: `riser_volumes_m3[2]` is the second riser volume and
  `ingates[1].area_m2` the area of the first ingate.
- `--json` also writes the result to a file. Every value is there in SI, not rounded, as `value` and
  `unit` (`"1"` for a number without a unit); `null` is a value that does not exist. `left_out` of an ingate is `true` when it is left out, and its
  `area`, `flow` and `velocity` are then `null`. It also has the
  warnings and the source keys; `null` in a `valid_range` is an open end. `inputs` has the inputs
  of the `input` lines and an entered pour time, with their source keys: `used` is `false` for one
  marked `(not used)`, and `null` is an input that was not given. `project_name`, `casting_model`
  (the `path` of the model file in the project, its `sha256`, the `length_unit` it was read in,
  `scale_to_meters`, the length of one such unit, and `length_unit_assumed`) and `program`
  (`build_commit` and `app_version`) say what the result belongs to: two versions of a model with the same file name
  have different hashes, and one STL file imported with two `--unit` values has two length units.
  `length_unit_assumed` is `true` when neither the file nor the user gave the unit, so that it is a
  guess: `mrf import` read an STL file, or a STEP file that declares no length unit, without
  `--unit`, or the desktop app made the project from such a STEP file. Otherwise it is
  `false`, also for an STL file in a project from an older program that did not record it. For such
  a STEP file a warning in `import_warnings` says that millimeters were assumed.
  There is no date, so the same project, inputs and program give the same
  file. An existing file is replaced only with `--force`, and the project and the input file never. A name that ends in `.mrcast` (in any
  case, also with a dot or a space at the end), or a link to such a file, is refused, also with
  `--force`, so that the result cannot replace another project. When the file cannot be written,
  nothing is printed but the `error:` line (exit code 1).
- `--html` also writes the calculation to one self-contained HTML page with the styles of the
  project report; nothing in it is loaded from the network. It shows the same result and warnings
  as the terminal, with the project name, the model file with its SHA-256 and length unit
  (`mm, assumed` when `length_unit_assumed` is `true`), the inputs with their
  sources and validity ranges, the limits of the model, and the build commit and the app version of
  the program that wrote the page. The page says that the model is not validated against measured
  pours and that the calculation is not stored in the project. A result without a pour time gives a page too.
  A warning about an ingate velocity has rounded numbers there. The file is written by the rules of the JSON file. The content is HTML whatever the suffix of the
  file.
- `--pdf` also writes the content of that page as a **draft PDF** (A4), with the PDF writer of `mrf
  report`; what the writer cannot do is in [report.md](report.md#pdf-draft). A PDF has no tooltips,
  so the exact SI value of a converted or rounded number is printed in parentheses after it, and the
  two tables with a row for every ingate are each split into two, so that these numbers fit. The
  numbers in the warnings can be rounded, without the exact value. The file is written by the rules
  of the JSON file. The content is a PDF whatever the suffix of the file. `--html` is not needed for
  it.
- With more than one of `--json`, `--html` and `--pdf` in one call, the outputs must be different
  files. The content of every file is made before anything is written, and what is refused (an
  existing file without `--force`, a missing folder, the project or the input file, a name that ends
  in `.mrcast`, a PDF on a computer without fonts) stops the command before that. The files are
  written in the order JSON, HTML, PDF. When one of them fails, the files written before it are
  complete and stay, and the `error:` line names them (exit code 1, no result printed). The failed
  file and those after it are not written: a file from before is then unchanged.

### `mrf solidify`

Simulates how the casting of a project freezes in its mold: when each metal body (casting, riser,
gating system) is solid and which place freezes last. The casting, its alloy and its mold top come
from the project, the materials from a foundry profile (`--profile`), everything else from a TOML
file (`--inputs`). Nothing is stored in the project.

It is a simulation of the heat flow. The results have **not been compared with measured castings**.
It does not predict shrinkage or porosity, and it starts with the mold already full.
[Solidification of a casting in its mold](solidification-workflow.md) describes the calculation and
its warnings, and the user guide has [a page for the first run](user/solidification.md).

```text
$ mrf solidify --help
usage: mrf solidify [-h] --inputs FILE [--profile DIR]
                    [--public-materials DIR] (-o RESULTS | --no-file |
                    --estimate-only) [--yes] [--max-minutes N]
                    [--max-memory-mb N] [--threads N] [--pockets] [--force]
                    project

Simulate how the casting of the project freezes in its mold, with the inputs
of a TOML file and the materials of a foundry profile. No physical value has a
default: whatever is missing is named. The estimated memory and duration are
shown before the run starts. The results have not been compared with measured
castings. The project file is not changed.

positional arguments:
  project               the .mrcast project file (not changed)

options:
  -h, --help            show this help message and exit
  --inputs FILE         the TOML file with the inputs, in SI units
  --profile DIR         the foundry profile directory with the materials (ADR
                        0017)
  --public-materials DIR
                        the public material directory (default: data/materials
                        of the source checkout)
  -o, --output RESULTS  the results file to write (HDF5, usually .h5)
  --no-file             only print the summary; the fields are lost
  --estimate-only       check the inputs, print the estimate and stop
  --yes                 start the run without asking (needed in a script)
  --max-minutes N       do not start a run that is estimated to take longer,
                        in minutes
  --max-memory-mb N     do not start a run that is estimated to need more
                        memory, in MB (10^6 bytes); making the voxel grid of
                        thin walls can take nearly twice as much before the
                        run is refused, and the memory for the triangles of
                        the casting and the bodies is not counted: with more
                        than a million it can be gigabytes
  --threads N           processor threads of the run (default: 1); more do not
                        change the result and are faster only on an idle
                        computer
  --pockets             also list the pockets of metal that were cut off from
                        every riser while they were not solid (the run takes
                        longer)
  --force               overwrite the results file if it exists
```

The input file is in SI units: meters, seconds and **kelvin**. The user guide has
[a template with every key](user/solidification.md#all-keys). No physical value has a default. The pour temperature and the mold temperature can
also come from the profile; a value without source keys is used and gives a warning.

**Every value in this example is fictitious**: none is a value of a real alloy, sand or foundry, and
the source keys name no real source. Do not copy them. The project is a cube of 40 mm with a riser
of 20 mm on it, after `mrf set-mold` and `mrf set-alloy`, and `solidify.toml` is:

```toml
# Fictitious values: not those of a real alloy, sand or foundry.
end_time_s = 1000.0
sand_material = "fictitious_sand"
pour_temperature_k = { value = 1000.0, source_keys = ["FakePour2000"] }
mold_temperature_k = { value = 300.0, source_keys = ["FakeMold2000"] }
sand_thickness_m = 0.02
spacing_m = 0.005

[[bodies]]
name = "riser 1"
role = "riser"
file = "riser.stl"
unit = "mm"
```

```text
$ mrf solidify cube.mrcast --inputs solidify.toml --profile profile -o cube.h5 --yes
warning: the materials come from the foundry profile 'fictitious_solidification' r1, which is a draft: its values are not reviewed and released
warning: contact_fictitious_sand.heat_transfer_coefficient_w_per_m2_k has low confidence (origin: literature)
warning: the heat that evaporates moisture in fictitious_sand is not modeled; it counts only if the specific heat and conductivity tables of the sand include it, which the materials data does not say
input pour temperature: 1000 K (726.85 degC), source keys: FakePour2000
input mold temperature: 300 K (26.85 degC), source keys: FakeMold2000
input sand: fictitious_sand, 20 mm on every side
input end time: 1000 s, or when all metal is solid
input body riser 1: riser, 20 x 20 x 20 mm, riser.stl
material fictitious_alloy: alloy, solid density 1000 kg/m3, melting temperature 800 K (526.85 degC), latent heat 50000 J/kg, specific heat 100 J/(kg*K) from 200 to 2500 K (-73.15 to 2226.85 degC), thermal conductivity 10 W/(m*K) from 200 to 2500 K (-73.15 to 2226.85 degC)
material fictitious_sand: sand, solid density 1000 kg/m3, specific heat 1000 J/(kg*K) from 200 to 2500 K (-73.15 to 2226.85 degC), thermal conductivity 1 W/(m*K) from 200 to 2500 K (-73.15 to 2226.85 degC)
contact fictitious_alloy with fictitious_sand: heat transfer coefficient 1000 W/(m2*K)
casting size on the voxel grid: 40 x 40 x 40 mm
casting volume on the voxel grid: 64 cm3, +0.0 % from the model volume of 64 cm3
voxel size: 5 x 5 x 5 mm
estimate cells: 5120, 576 of them metal
estimate memory: 2.3 MB
estimate time steps: at most 48000 of 0.02083 s
estimate duration: at most about 11.92 s on this computer
result: all metal is solid
model: simulation of the heat flow, not compared with measured castings
stored: nothing is stored in the project
alloy: fictitious_alloy
pour temperature: 1000 K (726.85 degC), from the input file, source keys: FakePour2000
mold temperature: 300 K (26.85 degC), from the input file, source keys: FakeMold2000
all metal solid after: 6.416 s
casting: solid after 6.416 s, volume 64 cm3
body riser 1: riser, solid after 3.485 s, volume 8 cm3
note on body riser 1: riser 'riser 1' was solid after 3.485 s, before the casting (6.416 s): from then on it feeds nothing
last place to freeze: x 17.5, y 17.5, z 22.5 mm, in the casting
warnings: 5, 3 of them printed before the run
warning: the grid is coarse for the heat that fictitious_sand takes up: its heated layer was about 0.5 voxels thick when the last metal became solid, and at least 4 are needed. In 65 test cases with fictitious materials and a layer of 0 to 1 voxels the last solidification time was up to 386 % too long, and it can be more. On curved or oblique walls, next to a chill and where a wall is not a whole number of voxels it can also be too short. Regions that are solid earlier are less exact. It takes voxels of about 0.00063 m or smaller to avoid this. A run without this warning can still be inexact: compare the times of two voxel sizes
warning: the alloy freezes at one temperature, so the time between liquidus and solidus of a cell is only the time that the front takes to cross a voxel, with any voxel size
wrote cube.h5
```

- **Order of the checks.** Before anything long starts, everything that is missing in the file, the
  project and the profile is named in one `error:` with a line for each value. Only a missing heat
  transfer coefficient between two materials is found later, when the grid shows that they touch.
- **The lines before the run** show the inputs of the file, the size of every body, the voxel size and
  an estimate. Check the temperatures and lengths there: they are repeated in degC and mm. With an open
  top, `input up:` names the direction that is up and whether it comes from the input file or is the
  mold top of the project. It decides which surface is open. What the
  program already finds wrong or doubtful is a `warning:` at this point, for example a body outside the
  mold or without contact with the casting, or a mold too hot to freeze the metal. The time steps and the duration
  are upper limits, up to `end_time_s`; the run ends sooner when all metal is solid, unless the file
  has `stop_when_solid = false`. The duration, and the time left that is shown during the run, are in
  seconds and minutes, from 2 h on in seconds and hours, and from 2 days on in seconds and days. From 2 h
  on they are rounded up. `--estimate-only` stops after these lines.
- **`material ...:` and `contact ...:`** show, before the run, the values of the foundry profile that the
  run calculates with: one line for the alloy, the sand and the material of every other body, then one
  for each of them that touches the metal. A table is shortened to its lowest and highest value and its
  range of temperatures, and the table of the solid fraction to the temperatures at which the metal
  is just solid and just liquid. A wrong point inside a table can therefore stay hidden. With such a table the
  run uses the liquidus and the solidus `only for checks`. The profile accepts only SI units, but not every wrong number is noticed: a
  latent heat entered in kJ/kg gives a plausible time. Compare these lines with your data sheets.
- **The question.** On a terminal `mrf solidify` asks `start the run? [y/N]`; the answer no ends it
  with exit code 1. `--yes` starts without asking. A script has nobody to ask: without `--yes` or
  `--estimate-only` the command ends with exit code 2 before it reads a file. `--max-minutes` and
  `--max-memory-mb` refuse a run whose estimate is larger (exit code 1), also with `--yes`.
  The estimate itself, also with `--estimate-only`, tries a few steps and takes up to the memory of
  the run. On a terminal the command says how much before these steps. `--max-memory-mb` holds for
  the estimate too: the command stops before it fills a grid or tries steps that take more. The limit
  is not exact: while the grid of a casting with thin walls is made, the memory can reach nearly twice
  the limit. With few triangles, checks of the surface can add up to 0.3 GB, and the program itself up to
  about 0.4 GB, most of it when the model is a STEP file.
  **Many triangles need much more**, in the casting or in the file of a body, and neither the limit nor
  `estimate memory:` counts them. The command reads the models before it first compares anything with the
  limit, and checks more of the surface before later comparisons, so a refused run can need most or all of
  this memory. Measured with `--estimate-only` on two invented plates with bosses (STL files,
  voxels of 5 mm), as the highest memory of the whole command:

  | Triangles | `estimate memory:` | Whole command |
  | ---: | ---: | ---: |
  | 12 108 | 27.8 MB | 0.19 GB |
  | 193 728 (the same plate, divided more finely) | 27.8 MB | 0.46 GB |
  | 1 290 432 (a larger plate) | 102.3 MB | 2.2 GB |

  These are examples, not upper limits: another shape or more triangles can need more. A riser file of
  1 290 432 triangles beside the casting of 12 108 took about 2 GB, with `estimate memory: 104.4 MB`.
- **`result:`** is the first line after the run. It says `INCOMPLETE` when not all metal was solid at
  `end_time_s`, or when you stopped the run before that.
- **Ctrl-C** during the simulation ends it after the current time step. The result so far is printed
  and written to the results file, with the line `stopped by Ctrl-C at:`, and the command still ends
  with `error: interrupted` and exit code 130. A Ctrl-C while the file is written waits for that. A
  second Ctrl-C ends the command at once: during the run without a result, after it without the file.
- **When stdout cannot be written**, the result is printed to stderr after a `note:`. This happens with
  `mrf solidify ... | tee log`, because a Ctrl-C in the terminal ends `tee` as well; `tee -i` goes on.
- **`casting volume on the voxel grid:`** is the volume of the voxels of the casting, and how far it
  is from the volume of the model that `mrf info` prints. A wall can be up to a voxel thicker or
  thinner on the grid. The run gives the voxels at the surface the metal that the model has there;
  `the run counts` is the volume with that. Where a riser joins the casting inside a voxel, all metal
  of the voxel counts for one of them, so this volume can be several percent off the model. It is missing when it has the same digits, and with
  `metal_contents = false` in the input file, where every metal voxel counts as full. The line comes
  before the run, with `--estimate-only` too. There is no comparison when the volume of the model is
  not known, for example with bodies that overlap; a `warning:` then says why.
- **`casting:` and `body ...:`** give the time and the volume of each metal body. Two risers in one
  model file, or a whole gating system, are one body with one time, that of the last of them: give each
  riser a table `[[bodies]]` of its own. Two castings in one model have one time too, and every riser is
  compared with it. For a riser file or a casting with several bodies, a `warning:` before the run says
  so. Castings that a runner in the same model joins are one body and give no warning. Chills, sleeves
  and cores have no line. The volume is that of the metal that the run counts, as in the line above; where
  two bodies meet or overlap, a voxel and all metal in it belong to one of them only.
- **`note on body ...:`** comes for each riser that was solid before the last voxel of the casting. It
  compares the calculated times, without a threshold, and is no verdict: another riser may feed the
  part that freezes later, and a small difference can come from the voxels.
  If the model of the casting holds separate bodies, the note adds that the riser is compared with all
  of them together.
- **`thermocouple ...:`** has the material that the point lies in, its highest temperature and that at
  the end. The whole curve is only in the results file; a `note:` says so when there is none.
- **A model whose surface runs through itself**, or that has overlapping bodies in one file, is
  simulated with a `warning:`, because the grid fills such a place only once. `mrf gating` refuses it: it
  needs the volume of the surface, which counts the place twice.
- **`last place to freeze`** is the center of the voxel with the latest time. When several places
  freeze at the same time, only one of them is given. In the example it is a voxel next to the axis of
  the cube, not a point on it.
- **`--pockets`** adds a line `pockets:` and one line `pocket N:` for each pocket of metal that was cut
  off from every riser while it was not solid, the largest first and at most ten: when, a place in the
  middle of it, the volume of its metal that was not fully solid then, its share of the voxels of the
  casting, and why. The user guide explains [how to read them](user/solidification.md#metal-that-no-riser-reaches).
  A pocket of fewer than 27 voxels is only counted, because the grid does not resolve it. An empty
  list does not mean that the casting is fed. When the casting was not solid at the end, a last
  line says that later pockets are not known. The times and the temperatures do not change. The runs
  took about 10 to 45 % longer, with fictitious materials, more for small grids and with more
  threads. The estimate before the run counts the memory and this time. The pockets are printed only:
  the results file has no place for them.
- **Not all metal solid** at `end_time_s` is not an error (exit code 0). The line `all metal solid
  after:` then says `not reached`, with the share of the metal that was not solid.
- **The warnings** go to stderr in full; the `warnings:` line counts them, those before the run
  included. The two temperatures share one line when both have no source; the results file has one
  warning for each. In the example the voxels are far too coarse, and a warning says so: the times
  printed are then wrong, not only less exact.
- **The results file** (`-o`) holds the whole result as HDF5, described in
  [solidification-results-format.md](solidification-results-format.md). It holds every
  warning of the run. An existing file is
  replaced only with `--force`, and the project, the input file, the models of the bodies, the files of
  the profile and anything that is not a regular file never. A file that another program makes under
  the same name during the run is kept, and the result gets a number in its name. The project has a copy of the casting's model but
  not its place, so the command cannot protect the original of that file from `--force`. A folder that cannot
  be written and too little disk space are an `error:` before the run. When writing fails all the same,
  the summary is still printed, followed by an `error:`.
- **h5py** writes the results file. The installed program contains it, and in a checkout
  `uv sync --all-packages` installs it. Without h5py `-o` is refused before the run, and `--no-file`
  still prints the summary.

### `mrf fill`

Previews the order in which the casting of a project fills and the places that fill last, for a given
volume flow and given ingates. The result is **approximate** and was not compared with measured
castings; [Order of filling, preview](user/filling-preview.md) explains the method, the output and
every warning. The method and its limits are in the module docstring of
[`mrfoundry.analysis.fill_order`](../packages/mrf-analysis/src/mrfoundry/analysis/fill_order.py).
Nothing is stored in the project.

`--method flow` calculates the flow of the metal instead, which is slow and **not validated** either:
walls have no friction, so a time to fill through a sprue cannot be trusted. It is in
[`mrfoundry.workflow.filling_simulation`](../packages/mrf-workflow/src/mrfoundry/workflow/filling_simulation.py),
and [The calculated flow](user/filling-preview.md#the-calculated-flow) explains its options and limits.
Before the calculation it says on stderr how large the grid is; progress is shown on a terminal, and
Ctrl+C stops it. An ingate that finds no flat surface of its size at its point on the voxel grid is an error (exit code 1).

```text
$ mrf fill --help
usage: mrf fill [-h] --flow-cm3-per-s Q --ingate-mm X Y Z
                [--ingate-area-cm2 A] [--gravity-m-per-s2 G]
                [--method {level-pools,flow}]
                [--flow-direction {+x,-x,+y,-y,+z,-z}] [--spacing-mm X]
                [--thinnest-wall-mm T] [-o PATH] [--results PATH] [--force]
                project

Preview the order in which the casting model of the project fills: level pools
that spill over their rims, without inertia. The result is approximate and was
not compared with measured castings. The mold top is that of the project. The
project file is not changed. With --method flow it calculates the flow of the
metal instead, which takes minutes to hours and is not validated either: walls
have no friction, so a time to fill through a sprue cannot be trusted.

positional arguments:
  project               the .mrcast project file (not changed)

options:
  -h, --help            show this help message and exit
  --flow-cm3-per-s Q    volume flow of all ingates together, in cm3/s; the
                        largest one if it changes
  --ingate-mm X Y Z     lowest point where an ingate meets the casting, in mm
                        in model coordinates; its middle with --method flow if
                        the metal enters vertically; once per ingate
  --ingate-area-cm2 A   area of an ingate in cm2; once for every --ingate-mm,
                        in the same order. The areas divide the flow, which is
                        equal without them, and are needed for the check of
                        the ingate velocity
  --gravity-m-per-s2 G  gravitational acceleration in m/s2, for the check of
                        the ingate velocity and for --method flow
  --method {level-pools,flow}
                        level-pools: the quick preview (default); flow: the
                        calculated flow, which needs --flow-direction,
                        --ingate-area-cm2 and --gravity-m-per-s2 and whose
                        voxels are cubes that are not fitted to the model
  --flow-direction {+x,-x,+y,-y,+z,-z}
                        model axis along which the metal enters through all
                        ingates, only for --method flow; write a negative one
                        as --flow-direction=-x
  --spacing-mm X        largest voxel edge length in mm, fitted to the model
                        per axis (default: chosen from the thinnest wall)
  --thinnest-wall-mm T  thickness of the thinnest relevant wall in mm, used as
                        given instead of the estimate (for the spacing, unless
                        --spacing-mm is given, and for the check)
  -o, --output PATH     also write the fill times as a ParaView .vti file
  --results PATH        also write the results file (HDF5, .h5 or .hdf5)
  --force               overwrite the .vti and the results file if they exist
```

`--results` writes the results file, HDF5, which holds the fields, the last places, what was given and
the warnings: [the format](filling-results-format.md).

`-o` writes an image data file for ParaView, one cell per voxel, in meters. Its cell arrays are NaN
outside the metal and where no metal arrives:

| Array | Unit | Content |
|---|---|---|
| `fill_time_s` | s | When the metal level stands at the middle of the voxel, for the given flow; with `--method flow`, when the voxel is first more than half full. |
| `poured_share` | 1 | The part of the metal that is poured by then, 0 to 1. |

The field data holds `result` (says which kind of result it is, and that it is approximate), `method` with its version,
`flow_m3_per_s` and the length unit.

### `mrf report`

Writes a report of the project and its stored analyses: a self-contained HTML file, or a draft PDF. It only shows
values stored in the project; nothing is recomputed. The one exception is the gating calculation of `--gating`.
Every section of the report is explained in [report.md](report.md).

The format follows the suffix of `-o`: `.pdf` writes a **draft PDF** (see
[report.md](report.md#pdf-draft)), anything else HTML, which stays the default. `--format html`
or `--format pdf` overrides the suffix. An existing output file is kept unless `--force` is given,
for both formats. An output that ends in `.mrcast` (in any case), or is a link to such a file, is
refused, also with `--force` and `--format`, so that a report cannot replace another project (exit code 1).

```text
$ mrf report --help
usage: mrf report [-h] -o OUTPUT [--format {html,pdf}] [--gating FILE]
                  [--force]
                  project

Write a report of the project and its stored analyses, as an HTML file (the
default) or a draft PDF. The report only shows values stored in the project;
nothing is recomputed. With --gating it also shows a gating calculation, made
now and not stored in the project. The format follows the suffix of the output
file (.pdf writes a draft PDF, anything else HTML) unless --format is given.

positional arguments:
  project              the .mrcast project file

options:
  -h, --help           show this help message and exit
  -o, --output OUTPUT  the report file to create
  --format {html,pdf}  html (the default) or pdf (draft); by default taken
                       from the suffix of the output
  --gating FILE        also show the gating calculation with its yield,
                       calculated as mrf gating does with the inputs of this
                       TOML file
  --force              overwrite the report file if it exists
```

```text
$ mrf report block.mrcast -o block.html
wrote block.html
$ mrf report block.mrcast -o block.pdf
wrote block.pdf
```

`--gating FILE` also shows the [gating calculation](report.md#gating-calculation) with its yield. The
file is the input file of [`mrf gating`](#mrf-gating), and the command calculates in the same way, with
the casting model, the mold top and, when the file has no `gate_level_m`, the parting plane of the
project:

- What `mrf gating` refuses is refused here with the same `error:` line (exit code 1), for example a
  wrong input file, a project without a mold top, or a `mold_top` in the file that is not that of the
  project. No report is written then, and a report from before stays as it is.
- The warnings go to stderr once the report is written. They are those that `mrf gating` prints.
- Nothing is stored in the project. A report without `--gating` does not have the section.
- The report cannot replace the input file, also with `--force`.

### `mrf export-step`

Writes a solid stored in the `cad/` folder of a project to a STEP file. The solid is checked
with OCCT's `BRepCheck_Analyzer` first; an invalid solid is not written. The solid is read in
meters and written in millimeters, like every STEP file of mrFOUNDRY. After writing, the new
file is read back and compared with the solid: it must pass the same validity check, have the
same numbers of solids, shells and faces, and agree in volume and area within a relative
tolerance of 1e-6 (the repository's existing bound for OCCT's numerical volume and area,
`STEP_VERIFY_RTOL`). The same tolerance, scaled to the size of the solid (bounding-box diagonal,
and volume times diagonal squared for the inertia matrix), applies to the center of mass and the
inertia matrix, so a solid that comes back moved, mirrored or as a bare shell fails. The check is
not a proof that the geometry is identical: it compares these integral quantities and counts, not
every surface. It also adds one STEP parse and some integrations per export. The check
runs on a temporary file before it is moved into place, so if it fails the command prints an
error and exits with status 1, and no output file is created (an existing file that `--force`
would have replaced is left unchanged). On Linux and macOS, a file that `--force` replaces keeps
its permission bits, owner and group as far as the process may set them, by the same rule as a
saved project ("File mode and owner" in [mrcast-format.md](mrcast-format.md)); if the group cannot
be kept, the group bits may be reduced.

When the solid is the one made from the STEP model of the project (`cad/` and the file name of the
model), the model under `input/` is read first. A model that is refused today stops the command
(exit code 1), and nothing is written: an older version may have read that model without a part of
it, and the solid stored then lacks that part, which the checks of the solid cannot notice. Export
the model again from CAD and make a new project from it. This costs one more STEP parse per export.

The solid must also have the size of the model as it is read today: volume and area within the same
relative tolerance of 1e-6 (only the area for a model without a solid). Both are measured on the
exact solids, not on the surface mesh. A solid of another size stops the command (exit code 1), and
nothing is written: an earlier version could read some STEP files 1000 times too small and store a solid of
that size, which `mrf analyze` does not replace. Create a new project from the STEP file. A solid with
another name than the model is not compared.

The `volume:` line is the volume of the exact solid, in cm3 with the same digits as in `mrf import`.
For a part with round surfaces it is not quite the volume that `mrf import` prints, which is that of
the surface mesh.

```text
$ mrf export-step --help
usage: mrf export-step [-h] [-o OUTPUT] [--schema {AP214,AP242}]
                       [--solid NAME] [--force]
                       project [output]

Write a solid from the cad/ folder of the project to a STEP file, after the
OCCT validity check (BRepCheck). The new file is read back and compared with
the solid (validity, numbers of solids, shells and faces, volume, area, center
of mass, inertia); on a mismatch nothing is written. A project imported from
an STL file has no solid, nor has a STEP import whose solid could not be
stored (mrf import warns then). The STEP model the solid was made from is read
first; if it is refused or the solid has another size, nothing is written.
AP242 is written as AP242DIS, the Draft International Standard version of
AP242.

positional arguments:
  project               the .mrcast project file
  output                the STEP file to create (the older form of
                        -o/--output; give only one of them)

options:
  -h, --help            show this help message and exit
  -o, --output OUTPUT   the STEP file to create (.step or .stp)
  --schema {AP214,AP242}
                        STEP application protocol (default: AP214)
  --solid NAME          the solid in cad/, e.g. casting.step (default: the
                        only solid of the project)
  --force               overwrite the STEP file if it exists
```

The STEP file is given with `-o/--output`, like the output of `mrf import` and `mrf report`.
The older form, the STEP file as the second positional argument (`mrf export-step
casting.mrcast out.step`), still works. Giving both forms, or neither, is a usage error (exit
code 2):

```text
$ mrf export-step casting.mrcast out.step -o other.step
usage: mrf export-step [-h] [-o OUTPUT] [--schema {AP214,AP242}]
                       [--solid NAME] [--force]
                       project [output]
mrf export-step: error: give the STEP file either with -o/--output or as the second argument, not both
(exit 2)
```

`--schema AP242` writes `AP242DIS`, the Draft International Standard version of AP242 (OCCT's
`write.step.schema` value); the default is AP214. Without `--solid` the project must hold
exactly one `.step` or `.stp` file in `cad/`; with several, the error lists their names and
`--solid` picks one, with or without the `cad/` prefix. The output file is never the project
file itself, and its name must end in `.step` or `.stp` (in any case). Another suffix, or none, is
an error (exit code 1), also with `--force`; the suffix is not added. A link to a
`.mrcast` file is refused too.

```text
$ mrf export-step casting.mrcast -o out.step --schema AP242
wrote out.step
solid: cad/casting.step
schema: AP242
validity check: passed
read-back check: passed
volume: 384 cm3

$ mrf export-step block.mrcast -o block.step     # imported from an STL file
error: the project has no STEP solid in 'cad/': its model 'input/block.stl' is not a STEP file, so it has only a surface mesh
(exit 1)

$ mrf export-step casting.mrcast -o other.mrcast --force
error: unknown STEP file suffix (use .step or .stp): other.mrcast
(exit 1)
```

Only a project that has a solid in `cad/` can be exported. `mrf import` of a STEP file stores
one (see above); a project imported from an STL file, a STEP import whose solid could not be
stored (`mrf import` printed a warning, for example because the model is not a closed solid),
or a STEP project made by an app version that did not store a solid yet has none and is an
error. The error says which case applies.

### `mrf propose-risers`

Proposes the risers of a project: which feeding zones carry one, which zones each of them feeds, and
its diameter and height. It finds the zones of a stored analysis as [`mrf hot-spots`](#mrf-hot-spots)
does and sizes the risers with the rules of [`mrf size-riser`](#mrf-size-riser). Nothing is stored.
This command proposes sizes and places, and with `-o` it writes them to a file; [`mrf risers`](#mrf-risers)
builds the risers of such a file, whose dimensions and places you can also enter yourself.

```text
$ mrf propose-risers --help
usage: mrf propose-risers [-h] [--analysis N] [--min-prominence-mm X]
                          [--riser-zone N] --margin X
                          --margin-basis {modulus,time}
                          [--chvorinov-exponent N] --height-to-diameter R
                          --cooling-faces {none,top,bottom,both}
                          --feed-efficiency E --shrinkage B
                          [--margin-source KEY]
                          [--chvorinov-exponent-source KEY]
                          [--height-to-diameter-source KEY]
                          [--feed-efficiency-source KEY]
                          [--shrinkage-source KEY] [-o PATH]
                          [--kind {open,blind}] [--force]
                          project

Propose a cylindrical riser for every group of feeding zones of a project and
print the zones it feeds and its size by the modulus method, enlarged when it
holds too little metal. A riser feeds a zone when no neck between them
solidifies before the metal behind it. When the project has a mold top, each
riser gets a place on a flat face of its zone, if one has room for it. No
value has a default: enter the ones of your alloy, riser type and foundry
practice, with the BibTeX keys of their sources. The feeding distance is not
checked. Nothing is written to the project; -o writes the risers that have a
place to a file for 'mrf risers'.

positional arguments:
  project               the .mrcast project file

options:
  -h, --help            show this help message and exit
  --analysis N          number of the stored analysis as 'mrf info' lists it
                        (default: the last current one that stored a distance
                        field)
  --min-prominence-mm X
                        prominence a maximum needs to be a hot spot, in mm
                        (default: one voxel diagonal)
  --riser-zone N        zone that carries a riser, as numbered by 'mrf hot-
                        spots'; repeat for several (default: the program
                        chooses the zones)
  --margin X            safety margin of the riser over the zone,
                        dimensionless; 1 means no margin
  --margin-basis {modulus,time}
                        what the margin multiplies: the modulus or the
                        solidification time
  --chvorinov-exponent N
                        exponent of Chvorinov's rule; required with --margin-
                        basis time, and only there
  --height-to-diameter R
                        height of the riser divided by its diameter
  --cooling-faces {none,top,bottom,both}
                        end faces of the riser that give off heat (the side
                        always does); the bottom of a riser with its whole
                        base on the casting does not, the ring around a neck
                        does
  --feed-efficiency E   largest fraction of the riser volume the shrinkage
                        cavity may take up, the riser's own shrinkage
                        included; above 0, at most 1 (feed volume check)
  --shrinkage B         volumetric shrinkage of the alloy on solidification,
                        as a fraction from 0 to below 1 (feed volume check)
  --margin-source KEY   BibTeX key of the source of --margin; repeat for
                        several
  --chvorinov-exponent-source KEY
                        BibTeX key of the source of --chvorinov-exponent;
                        repeat for several
  --height-to-diameter-source KEY
                        BibTeX key of the source of --height-to-diameter;
                        repeat for several
  --feed-efficiency-source KEY
                        BibTeX key of the source of --feed-efficiency; repeat
                        for several
  --shrinkage-source KEY
                        BibTeX key of the source of --shrinkage; repeat for
                        several
  -o, --output PATH     also write the risers that have a place to this .json
                        file, for 'mrf risers'
  --kind {open,blind}   whether the risers are open or blind; required with
                        -o, and only there
  --force               overwrite the file of -o if it exists
```

- **When a riser feeds a zone.** Every neck between the zone and the riser must solidify after the metal
  behind it: the modulus of the neck has to be at least the largest modulus of the zones behind it. The
  neck counts as a long round bar, whose modulus is half its radius, with the smallest radius that the
  voxel grid allows. **This compares moduli with an assumption about the shape of the neck; it is not a
  rule from the literature.** A flat neck has up to twice that modulus, so the command can propose a riser
  that is not needed. `needed because of:` names the neck that caused a further riser, and
  `is fed through:` the neck that comes closest to blocking a fed zone, each with the two moduli that were
  compared. When such a neck is flat, judge it yourself and give the zones with `--riser-zone`. **No riser
  is sized for the zones after `zones without feed:`**: when you decide that a riser does feed one of them,
  size it with [`mrf size-riser`](#mrf-size-riser), with the largest modulus and the sum of the volumes. When
  the grid joins bodies that nearly touch, the error of the neck radii is not known, and no neck counts as
  thick enough. In a row of
  compact blocks nearly every block between two others gets its own riser, because the necks on both sides
  take cooling surface from it. Only the route with the widest necks is compared: with `--riser-zone`, a
  zone can be listed as not fed although a shorter way with a narrower neck would pass.
- **Gaps between bodies.** A riser does not feed another zone across a gap. When a gap runs through one
  zone, that zone still counts as one piece of metal: its modulus and volume are then those of both
  bodies together, and **the riser can be too small**. A `warning:` names the gap; do not use the size of
  that riser. A further riser without a `needed because of:` line is the first of its body or stands behind
  a gap or a zone without a modulus.
- **Which zones get a riser.** The zone with the largest modulus gets the first one. Then the thickest zone
  that no riser feeds gets one, until every zone is fed. `--riser-zone` gives the zones instead; the
  command then lists what they do not feed after `zones without feed:`. A zone without a modulus is
  listed there too, and so is a zone on a grid too coarse to give a modulus for its riser. The command then
  asks for a new analysis with a finer voxel spacing, or without a spacing, so that the program
  chooses it from the thinnest wall.
- **Size.** `zone modulus:` is the largest modulus of the zones that the riser feeds, counting the zone
  under the riser with the riser on it. When a zone warns
  about its thick part, it is the modulus of the thick part. When a zone warns about walls that the voxel
  grid does not resolve, it is the modulus for a riser that this warning names. On such a coarse grid that
  value can still be too small; a finer voxel spacing gives a better one. `fed volume:` is the sum of the volumes of
  the zones. The riser gets the modulus with the margin; when it then holds too little metal, it is
  enlarged at the same height-to-diameter ratio to the minimum volume. `size decided by:` says which of
  the two it was. When no riser volume is enough, a `warning:` says so and the riser has the size that the
  modulus asks for.
- **Contact with the casting.** With `--cooling-faces top` or `none` the riser stands on its zone with the
  whole base. The zone then loses that area of cooling surface, so its modulus rises from `V / A` to
  `V / (A - pi D^2 / 4)`; for a thick part, `V` and `A` are its own, and with the modulus of a warning, `A` is `V` divided by
  that modulus. The riser gets the smallest diameter
  that keeps the margin over this modulus, and both moduli of the zone are printed. The other zones keep
  theirs. When the bottom cools, as on a neck, nothing is corrected and the output says so.
- **`no size:`** A wider riser also takes more cooling surface from the zone. So there can be no diameter
  that keeps the margin, or the diameter that another zone or the feed volume asks for can be too wide.
  The riser then has no size, the line says why, and the line `risers:` names the zone. The zones after
  `feeds zones:` have no feed then. Possible ways out are a riser on a neck, a sleeve or a smaller margin.
- **Place.** `place:` gives the center of the base and the axis, which points to the mold top. It needs the
  mold top of the project ([`mrf set-mold`](#mrf-set-mold)). The base lies as a whole on a flat face of the
  zone that points to the mold top, with nothing of the casting above it. Of
  all such places the program takes the one closest to the hot spot. That is its own choice, not a rule from
  the literature. **The metal between the base and the hot spot is not checked**: when no closer face has room,
  the base can stand on a thin arm of the zone, which freezes before the hot spot. Such a
  place can also be lower than the hot spot; the line gives the difference in height. The base can stick out by
  about 1 % of its radius, on a large face by up to 0.1 % of the size of the face, and two risers can overlap
  by as much. A gap in a face that is thinner than that can be missed. The border to another zone is known to
  about half a voxel, and the largest diameter to about 1 % of the diameter that has no room, on a large face
  to 0.1 % of the size of the face. **A riser can touch a wall of the casting beside it.** The size counts
  the whole side of the riser as cooling, so look at such a place.
- **`no place:`** No such face has room for the base, and the line gives the largest diameter that fits, or the
  zone has no such face. The size above it is then only a result of the calculation. A curved or inclined
  face gives no place, although a riser can be fitted to it by hand. With `--cooling-faces bottom` or
  `both` the riser stands on a neck, whose size the command does not know, so it gives no place.
- **`-o PATH`** writes the risers that have a place to a `.json` file, as the list of records that
  [`mrf risers`](#mrf-risers) and the panel **Risers** of the window read. Each riser has the id
  `zone_N`. `--kind` says whether the risers are open or blind; it does not change the size. An open
  riser reaches the top of the mold, so a `warning:` names each one that ends below the highest point of the casting.
  The file has no source keys and no warnings: a riser that is too small according to a `warning:` or to the
  feed volume check is written too. A riser without a place is not in the file, and a `warning:` names it; when none has a
  place, no file is written and the exit code is 1.
- **Overlap.** A `warning:` names two risers that overlap at their places. `mrf risers` does not build
  them together: move one of them in the file.
- **Limits of the correction.** It holds for a base that lies on the zone as a whole. **The size does
  not depend on the room on the face**: on a cube of 40 mm the command proposes a diameter of 44.6 mm. A base
  wider than the face covers only the face, less than calculated. In compact parts such as cubes and
  bosses `no size:` can therefore appear although a riser wider than the face would keep the margin. In a
  wide, thin zone the opposite holds: the covered area is compared with the cooling surface of the whole
  zone, so the modulus can be too low for the metal right under the riser. The result can also jump where
  a zone starts to warn about its thick part, because the correction then uses the thick part alone.
- **Not checked or not included.** The feeding distance: there are no data with a source for it, and a
  `note:` repeats this with every result. The command gives no riser necks and no sleeves. Check a proposal with
  [`mrf solidify`](#mrf-solidify).
- **Warnings** go to stderr: those of the analysis, of the zones, of the feeding routes and of the rules.
  A zone that is fed still has the warning of its route about the Heuvers criterion. That criterion
  compares the radius of the neck with that of the hot spot, which is stricter. Look at such a neck before
  you accept the proposal.
- **Only a current analysis is used.** When the model or the version of the method has changed since the
  analysis, or it stored no distance field, the command ends with an error (exit code 1) and asks for a new
  one.

Example: cubes of 100 mm and 60 mm joined by a bar of 20 x 20 x 100 mm, with the mold top
at `+z`, analyzed with `--spacing-mm 2.5`. The bar has a modulus of 5 mm (less on the grid) and cannot feed either cube, so there are two
risers. The numbers and the keys are made up; do not copy them.

```text
$ mrf propose-risers dumbbell.mrcast --margin 1.2 --margin-basis modulus \
    --height-to-diameter 1.5 --cooling-faces top --feed-efficiency 0.2 --shrinkage 0.05 \
    --margin-source FakeMargin2000 --height-to-diameter-source FakeRatio2000 \
    --feed-efficiency-source FakeRiser2000 --shrinkage-source FakeAlloy2000
risers for dumbbell.mrcast (analysis 1, geometric method)
input margin: 1.2, source keys: FakeMargin2000
input margin basis: modulus
input height-to-diameter ratio: 1.5, source keys: FakeRatio2000
input cooling end faces: top
input feed efficiency: 0.2, source keys: FakeRiser2000
input shrinkage: 0.05, source keys: FakeAlloy2000
zones: 2
risers: 2 (zones chosen by the program)
riser on zone 1: hot spot at (51.25, 48.75, 48.75) mm
  feeds zones: 1
  modulus of zone 1 without the riser: 16.0377 mm
  modulus of zone 1 with the riser on it: 18.483 mm
  zone modulus: 18.483 mm (zone 1)
  fed volume: 1020 cm3
  required riser modulus: 22.1796 mm
  riser diameter: 103.505 mm
  riser height: 155.257 mm
  riser modulus: 22.1796 mm
  riser volume: 1306.36 cm3
  size decided by: modulus
  feed volume check: sufficient
  feed volume available: 261.272 cm3
  feed volume required: 116.318 cm3
  minimum riser volume: 340 cm3
  no place: the base is too wide for the flat faces of zone 1 that point to the mold top; the largest that fits has a diameter of 100.0 mm
riser on zone 2: hot spot at (228.7, 48.75, 48.75) mm
  needed because of: neck between zones 1 and 2, modulus as a round bar 4.23896 mm, less than the 9.36508 mm of zone 2
  feeds zones: 2
  modulus of zone 2 without the riser: 9.36508 mm
  modulus of zone 2 with the riser on it: 10.4949 mm
  zone modulus: 10.4949 mm (zone 2)
  fed volume: 236 cm3
  required riser modulus: 12.5938 mm
  riser diameter: 58.7713 mm
  riser height: 88.1569 mm
  riser modulus: 12.5938 mm
  riser volume: 239.153 cm3
  size decided by: modulus
  feed volume check: sufficient
  feed volume available: 47.8306 cm3
  feed volume required: 23.7577 cm3
  minimum riser volume: 78.6667 cm3
  place: center of the base at (229.2, 49.2, 80.0) mm, axis (0, 0, 1), 0.7 mm beside and 31.2 mm above the hot spot
zones without feed: none
source keys: FakeMargin2000, FakeRatio2000, FakeRiser2000, FakeAlloy2000
note: the feeding distance is not checked, because the program has no data with a source for it: a zone that is listed as fed can be too far from its riser
```

### `mrf risers`

Builds cylindrical risers from a JSON file of `RiserSpec` records (version 1, the riser
contract of `mrfoundry.core.risers`) and writes them as STEP. **The riser dimensions come from
the file:** the command builds the solids the file describes and does not size, place or
check the risers against any feeding rule. Every length in the file is in meters, as the spec
stores it; only the printed volume is in cm3.

```text
$ mrf risers --help
usage: mrf risers [-h] [-o OUTPUT] [--risers-only] [--solid NAME]
                  [--schema {AP214,AP242}] [--force]
                  project risers

Build cylindrical risers from a JSON file holding a list of RiserSpec records
(lengths in meters), fuse them with the B-rep casting in the cad/ folder of
the project and store cad/<id>.step for each riser and
cad/casting_with_risers.step in the project, or write one STEP file with -o.
The riser dimensions come from the file: the program does not size risers.

positional arguments:
  project               the .mrcast project file
  risers                the JSON file with a list of RiserSpec records

options:
  -h, --help            show this help message and exit
  -o, --output OUTPUT   write one STEP file here instead of storing the solids
                        in the project
  --risers-only         build only the riser solids, without the casting (for
                        a project without one); not with --solid
  --solid NAME          the casting solid in cad/, e.g. casting.step (default:
                        the only solid)
  --schema {AP214,AP242}
                        STEP application protocol (default: AP214)
  --force               replace the output file, or riser files of the same
                        name in the project
```

The file holds a JSON list with at least one record. Each record is checked with
`RiserSpec.model_validate`: `id` (lowercase `snake_case`, unique in the file), `kind` (`open`
or `blind`), `dimensions` (`body_d_m`, `body_h_m` and a `neck` with `d_m` and `h_m`, or
`null`), `placement` (`base_m`, the center of the neck base on the casting surface, and
`axis`, the direction from the casting into the riser, of any length but zero), and the optional
`sleeve_id` (lowercase `snake_case`) and `sources`. `kind` and `sleeve_id` do not change the solid. The numbers in this example are
illustrative, not a sized riser:

```json
[
  {
    "id": "top",
    "kind": "open",
    "dimensions": {"body_d_m": 0.04, "body_h_m": 0.06, "neck": {"d_m": 0.03, "h_m": 0.01}},
    "placement": {"base_m": [0, 0, 0.05], "axis": [0, 0, 1]}
  }
]
```

The risers are fused with the B-rep casting stored in the `cad/` folder of the project,
chosen as `mrf export-step` chooses it: the only STEP solid, or the one named with `--solid`.
The casting must also pass the checks of [`mrf export-step`](#mrf-export-step) before the risers
are built: its STEP model can still be read, it has the size of that model, and it is valid.
Otherwise the command stops (exit code 1) and nothing is written.
Every riser must touch the casting itself (along a face or a volume), and no two risers may
overlap. A project imported from an STL file has no B-rep casting; `--risers-only` then builds
only the riser solids, without reading the casting (so it cannot be given with `--solid`).

Without `-o`, the project gets `cad/<id>.step` for every riser and, unless `--risers-only`,
`cad/casting_with_risers.step` for the casting fused with its risers. Every solid is read back
before it is stored, with the check of `mrf export-step`. A file of the same name is replaced
only with `--force`, and the casting solid is never replaced: a riser whose `id` gives the file
name of the STEP model of the project is an error, also with `--risers-only`. Riser files of an earlier run
whose ids are not in the file are kept: `--force` does not remove them, although they are not
part of the new `cad/casting_with_risers.step`. The project is saved with its
other files and its provenance, and its modification time is updated. The riser specs are not
stored in the project. Right before saving, the command reads the project file again and adds only
its STEP files, as [`mrf set-mold`](#mrf-set-mold) does with its own change; if the file then holds
another casting model or casting solid, the command stops (exit code 1) and stores nothing. After this, the project holds several solids, so `mrf export-step` and
a later `mrf risers` need `--solid`. The examples below use a 100 mm cube imported from a
STEP file, with the riser of the example file on its top face.

```text
$ mrf risers casting.mrcast risers.json
casting: cad/casting.step
risers: top
schema: AP214
stored cad/top.step
stored cad/casting_with_risers.step
updated casting.mrcast
read-back check: passed
volume: 1082 cm3
```

With `-o OUT.step`, one STEP file is written instead: the casting fused with its risers, or,
with `--risers-only`, the riser solids as one compound. It is written and read back as
`mrf export-step` writes its file, and the project is not changed.

```text
$ mrf risers casting.mrcast risers.json -o out.step --solid casting.step
casting: cad/casting.step
risers: top
schema: AP214
wrote out.step
read-back check: passed
volume: 1082 cm3
```

A riser file that is not JSON, or a record that is not a valid `RiserSpec`, is an invalid
command line (exit code 2); the error names the record index (from 0) and the field. A riser
that does not touch the casting, two risers that overlap, or two records with the same `id`
are an error (exit code 1) on one line that names the riser:

```text
$ mrf risers casting.mrcast bad.json
usage: mrf risers [-h] [-o OUTPUT] [--risers-only] [--solid NAME]
                  [--schema {AP214,AP242}] [--force]
                  project risers
mrf risers: error: riser file bad.json: record 0: dimensions.body_d_m: Input should be greater than 0; record 0: placement.axis: Value error, the riser axis must not be the zero vector
(exit 2)

$ mrf risers casting.mrcast far.json -o out.step --solid casting.step
error: riser 'top' does not touch the casting: casting with riser has 2 solids, expected exactly 1
(exit 1)
```

### `mrf profile`

Shows or checks a foundry profile directory (ADR 0017). `mrf profile show` prints the identity
of the profile (`id`, `revision`, `status`), its content hash as computed now, and the number of
entries per section (`materials/` counts files: one material per file). It only checks that the
manifest and the section files load, that every `materials/*.toml` is valid UTF-8 without a byte
order mark and valid TOML (it parses them for the content hash but does not check what they
contain), and that `refs.bib`, if there is one, can be read and has no entry that is never closed
(a directory or a file that is not valid UTF-8 in its place, or an entry that is never closed, is
an error, with the same message as `mrf profile check`). `mrf profile check` runs the full check of
`tools/check_profile.py`: schema, units, origins, sources, references, `applies_to` conflicts and
the content hash, against the public materials and constants. Releasing a profile
(`tools/check_profile.py --release`) writes into the profile and stays in the tool. Besides
`mrf profile`, `mrf set-alloy --profile DIR` and `mrf solidify --profile DIR` take a profile (see
[`mrf set-alloy`](#mrf-set-alloy) and [`mrf solidify`](#mrf-solidify)).

```text
$ mrf profile --help
usage: mrf profile [-h] ACTION ...

Show or check a foundry profile directory (ADR 0017).

positional arguments:
  ACTION
    show      print the identity, content hash and entry counts of a profile
    check     check a profile against the schema and the public layer

options:
  -h, --help  show this help message and exit

$ mrf profile check --help
usage: mrf profile check [-h] [--public-materials DIR] [--constants-dir DIR]
                         [--bib FILE] [--allow-todo]
                         DIR

Check a foundry profile directory: schema, units, origins, sources,
references, applies_to conflicts and the content hash, against the public
materials and constants.

positional arguments:
  DIR                   the profile directory

options:
  -h, --help            show this help message and exit
  --public-materials DIR
                        the public data/materials (default: the one of the
                        source checkout)
  --constants-dir DIR   the public data/constants (default: the one of the
                        source checkout)
  --bib FILE            the public BibTeX file (default: docs/theory/refs.bib
                        of the app)
  --allow-todo          report TODO(source) sources as warnings instead of
                        errors
```

Run from a source checkout, `check` uses the checkout's `data/materials` and `data/constants`.
The Windows bundle does not include `data/`, so there both directories must be given with
`--public-materials` and `--constants-dir`; without them the command reports that the public
layer is not bundled and exits with status 1. A directory given with either option must exist.
The bibliography defaults to `docs/theory/refs.bib`, which the bundle includes.

Results go to stdout, notes, warnings and errors to stderr, one `note:`, `warning:` or `error:`
line each. A note is information that is neither a warning nor an error and does not change the
exit status. Only `check` prints notes: when some pours of a measurement dataset do not match a
parameter calibrated on it, for example because they were poured with another gating system, one
note per parameter lists the pours left out of its calibration and `sample_count`, with the
reason. The result line then ends with the number of notes, for example `, 1 note(s)`. Both
commands warn about a draft profile. For a released profile whose content no longer matches its
stored `content_hash`, `show` prints a warning (exit 0), while `check` reports an error (exit 1).
With any other `error:` line, either command exits with status 1 as well. An error of the argument
parser is different: usage text and exit status 2 ([Exit codes and errors](#exit-codes-and-errors)).

The examples run on the fictitious profiles in `tests/fixtures/profiles` (test fixtures, not
real foundry data):

```text
$ mrf profile show tests/fixtures/profiles/fictitious_foundry_a
profile fictitious_foundry_a: Fictitious Foundry A (test fixture)
revision: r2 (released)
content_hash: 243eb08ec1a6620459a1c4f96cfbd4e0bcccb6958b08d40761e60a0b0009754a
sections: 6
section process: 14 entries in 6 file(s)
section measurements: 2 entries in 1 file(s)
section catalogs/sleeves: 1 entry in 1 file(s)
section catalogs/filters: 1 entry in 1 file(s)
section catalogs/chills: 1 entry in 1 file(s)
section materials: 4 material(s)

$ mrf profile check tests/fixtures/profiles/fictitious_foundry_a
check: OK: profile 'fictitious_foundry_a' r2 (released), 23 entries in 14 file(s), 0 error(s), 0 warning(s)

$ mrf profile show tests/fixtures/profiles/fictitious_foundry_b
profile fictitious_foundry_b: Fictitious Foundry B (test fixture)
revision: r1 (draft)
content_hash: a011df5b06571e941e25041a23f33dfd8cec344eab2a5a08c29d2bc75ffa10f3
sections: 3
section process: 8 entries in 5 file(s)
section catalogs/sleeves: 1 entry in 1 file(s)
section materials: 2 material(s)
warning: profile 'fictitious_foundry_b' r1 is a draft; every parameter, preset and table value resolved with it carries a warning
```

### `mrf hardware`

Shows what mrFOUNDRY detects on this computer: the logical and physical processor cores (on
Windows also the processor groups and the cores per efficiency class, that is performance and
efficiency cores), the total and available physical memory and the commit limit, and every
OpenCL device with its name, vendor, type, global memory, largest single allocation, compute
units and double precision (`cl_khr_fp64`) support. Use it to check what the program sees, or
send its output to support. Nothing is changed.

```text
$ mrf hardware --help
usage: mrf hardware [-h] [--json]

Show the processor cores, the physical memory and the OpenCL devices that
mrFOUNDRY detects on this computer. Sizes are in GiB with the exact byte
count. Nothing is changed.

options:
  -h, --help  show this help message and exit
  --json      print the result as JSON (sizes in bytes) instead of text
```

Sizes are printed in GiB, followed by the exact number of bytes. A value the operating system
does not report is `not reported`. Without an OpenCL library, or when it reports no device, the
output says `no OpenCL devices`; this is not an error. On Linux the commit limit is
`CommitLimit` of `/proc/meminfo` (swap plus part of the memory, enforced only in strict
overcommit mode), so it can be lower than the total memory; on Windows it is the physical
memory plus the page files. Inside a container the total memory is the host's. A call that
failed adds a `note:` line at the end; the command still exits with code 0.

```text
$ mrf hardware
logical cores: 4
physical cores: 4
memory total: 15.7 GiB (16868507648 bytes)
memory available: 15.2 GiB (16275890176 bytes)
commit limit: 7.9 GiB (8434253824 bytes)
no OpenCL devices
```

`--json` prints the same result as one JSON object and nothing else on stdout: the field names
of `mrfoundry.app.hardware` (`cpu`, `memory`, `opencl_devices`, `notes`), sizes in bytes,
`null` for a value that is not reported and an empty `opencl_devices` list without devices.

```text
$ mrf hardware --json
{
  "cpu": {
    "logical_cores": 4,
    "physical_cores": 4,
    "processor_groups": null,
    "efficiency_classes": null
  },
  "memory": {
    "total_bytes": 16868507648,
    "available_bytes": 16257216512,
    "commit_limit_bytes": 8434253824
  },
  "opencl_devices": [],
  "notes": []
}
```

The examples ran in a Linux container without OpenCL, as separate runs, so the available
memory differs between them.

The CI runners have no GPU. The Linux leg of the `checks` job in `.github/workflows/ci.yml`
therefore installs PoCL, a CPU OpenCL runtime (`pocl-opencl-icd`), and the ICD loader
(`ocl-icd-libopencl1`) from the Ubuntu archive after the tests, runs `mrf hardware --json` and
fails when the output lists no OpenCL device of type `CPU`. This checks the real OpenCL loading
code against a real device; the unit tests use fake sources. To run the same check on Ubuntu:

```text
$ sudo apt-get install --no-install-recommends pocl-opencl-icd ocl-icd-libopencl1
$ uv run mrf hardware --json
```

## Output encoding

When stdout or stderr is redirected to a file or a pipe (not a console), `mrf` writes UTF-8,
so characters such as `±` are not written in the Windows console code page. An interactive
console keeps its own encoding.

On a console, a character that its encoding cannot write (for example `Ł` on an ASCII console)
is shown as a backslash escape such as `\u0141`, and the command does not fail.

A file name that is not valid UTF-8 is written to stdout with its original bytes when Python's
error handler for stdout is `surrogateescape` (for example on Linux in the `C` and `C.UTF-8`
locales). With the handler `strict`, which `mrf` replaces with `backslashreplace`, and always on
stderr, its invalid bytes are shown as escapes such as `\udcff`.

Any other error handler of stdout (for example `replace`) is kept, and it decides what happens to
such a character instead of the escapes above.

## Exit codes and errors

| Code | Meaning |
| --- | --- |
| 0 | Success (warnings allowed) |
| 1 | Error |
| 2 | Invalid command line: reported by the argument parser (usage text and an `error:` line), or by the command itself (one `error:` line without the usage text, for example a `--riser-zone` of `mrf hot-spots` that is not a zone label, a combination of `mrf size-riser` options that is not valid, or `mrf solidify` without `--yes` where nobody can be asked); or a `--surface-out` path of `mrf mesh` with an unknown suffix or that cannot be written |
| 130 | Interrupted with Ctrl-C (prints `error: interrupted`); `mrf solidify` prints and stores the result so far first |

When the reader of stdout goes away before `mrf` has written everything (for example
`mrf info block.mrcast | head -1`, or a pipe whose reading end is closed early), `mrf` stops
writing and exits quietly: no `error:` line and no message from Python on stderr, and exit
code 0. The same holds for `mrf --help` and `mrf --version`. When only the last write of a
finished command fails, the command's own exit code is kept. The output that had no reader is
lost. `mrf` normally keeps its short output in a buffer until the command has finished; with
unbuffered output (`PYTHONUNBUFFERED`) the command stops at the write that failed, so what it
would have done after that write (for example storing the solid of a STEP import, or printing
the warnings of an analysis) is not done. A closed stderr is not treated this way: the command
stops with exit code 1. This includes a stderr that is closed when `mrf` starts (`2>&-`): the
command stops at its first `warning:`, `hint:` or `note:` line, so what it would have done
after that line is not done (for example, `mrf import` of an STL file without `--unit` stops at
its `note:` and creates no project). No line meant for stderr, the `error:` line included, goes
to stdout. A command that has nothing to write on stderr runs as usual. The lines that name the
running stage do not count: one that cannot be written is dropped, and the command goes on.

A stdout that cannot be written for another reason, such as a full disk, is an error: one
`error:` line and exit code 1, also for `mrf --help` and `mrf --version`. What the command had
done before that error, such as creating the project of `mrf import`, stays done.

When a command is interrupted with Ctrl-C, `mrf` prints the one line `error: interrupted` on
stderr, without a Python traceback, and exits with code 130 (128 plus the number of SIGINT, the
convention of POSIX shells). On Linux and macOS `mrf` ends itself by SIGINT after that line, as
an interrupted program does, so a shell loop or script that runs `mrf` stops at the same Ctrl-C
instead of going on with the next command; the shell reports the exit status as 130.

An error that a command reports starts with `error:` on stderr and is normally one line; for a
damaged project file, the details can follow on more lines, and `mrf solidify` adds one line for
each missing input. An error of the
argument parser (exit code 2) is the usage text and then a line that starts with the program name,
`mrf: error:`, or with the command as well, such as `mrf import: error:`. Examples with their exit
codes:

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

`mrf import`, `mrf report`, `mrf export-step`, `mrf risers`, `mrf mesh --surface-out`,
`mrf solidify -o` and `mrf gating` with `--json`, `--html` or `--pdf` refuse to overwrite an existing output
file unless `--force` is given. For an unexpected error, the line reads `error: unexpected <ExceptionType>: ...`; the
traceback is logged and shown on stderr only with the global `--verbose`, which goes before
the command: `mrf --verbose analyze block.mrcast`.
