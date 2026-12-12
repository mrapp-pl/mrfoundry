# Troubleshooting

This page lists only problems that the code itself reports. Each entry gives the text you see
(quoted from the code), the cause, what to do, and where it comes from. Code paths are relative
to `packages/`. Items that nobody has tried on a real Windows PC are marked **not verified**.
For a first walk through the app see [getting-started.md](getting-started.md).

Contents: [Start-up and the 3D view](#start-up-and-the-3d-view),
[Where the log file is](#where-the-log-file-is), [Opening a model](#opening-a-model),
[Opening and saving a project](#opening-and-saving-a-project), [Analysis](#analysis),
[Report](#report), [Hot spots (`mrf hot-spots`)](#hot-spots-mrf-hot-spots),
[Hot spots in the desktop app](#hot-spots-in-the-desktop-app),
[STEP and the command line](#step-and-the-command-line). How large a model can be, and how much
memory and time a step takes: [model-size-and-memory.md](model-size-and-memory.md).

## Start-up and the 3D view

### The window has no 3D view

- **You see:** "The 3D view is not available: this computer does not support OpenGL 3.2.
  Install or update the graphics card driver."
- **Cause:** the 3D view needs desktop OpenGL 3.2 (core profile). A PC without a graphics
  driver, a virtual machine, or a PC with only Windows' built-in OpenGL 1.1 does not offer it.
  The check also fails on purpose when the environment variable `MRF_APP_DISABLE_3D_VIEW` is `1`.
- **What to do:** install or update the graphics driver. The rest of the app works without the
  view (analysis, panels, report); only the slice is not drawn. After an analysis the status bar
  adds "The 3D view is not available, so no slice is shown."
- **Code:** `mrf-app/src/mrfoundry/app/opengl.py` (`probe_opengl`), `main_window.py`
  (`view_unavailable_text`). See [desktop-app.md](../desktop-app.md#starting-the-app).
- **Not verified:** this message on a real Windows PC without a GPU driver, in English and
  Polish (open item "Still to check on a real Windows PC" in
  [sprint0-installer.md](../measurements/sprint0-installer.md)).

### The app crashes or shows a black view at start

- **Cause:** a graphics driver that reports OpenGL 3.2 but fails when drawing.
- **What to do:** set the environment variable `MRF_APP_DISABLE_3D_VIEW=1` before starting the
  app; it then starts without the 3D view (`opengl.py`, `DISABLE_3D_VIEW_ENV`). Update the
  driver, then remove the variable.

### Windows shows "Windows protected your PC", or Defender slows the first start

- **Cause:** the setup program and `mrfoundry.exe` are not code-signed.
- **Not verified.** What SmartScreen and Microsoft Defender show on a real PC, and whether
  "Run anyway" is offered, is still an open check in
  [sprint0-installer.md](../measurements/sprint0-installer.md#still-to-check-on-a-real-windows-pc).
  The app reports nothing here, so no text is quoted.

## Where the log file is

The app writes `mrfoundry.log` (plus rotated copies `mrfoundry.log.1` to `.3`) to
`%LOCALAPPDATA%\mrapp\mrFOUNDRY Cast Design\`. **Help > About** shows the full path as "Log file:
<path>" when the app could create the file. The uninstaller removes this folder (and the app's
settings in the registry) for the user who runs it, but never your projects (`.mrcast` files); see
[What uninstall removes and what stays](../../installer/README.md#what-uninstall-removes-and-what-stays). An
unexpected error in the app is written there with its traceback
(`mrf-app/src/mrfoundry/app/logging_setup.py`: `configure_file_logging`, `install_excepthooks`).
Attach this file when you report a problem. For the `mrf` command, `mrf --verbose <command>`
prints the traceback on the terminal ([cli.md](../cli.md#exit-codes-and-errors)).

## Opening a model

The dialog "Cannot open model" says "The file <name> could not be opened as a casting model:" and
then a short general sentence, for example "The casting model could not be imported. See the details."
It does not show the English reason from the table below. That reason is under **Show Details...**
in the dialog (as `ModelImportError: <reason>`) and in the log file. This holds for every reason
in the table, including the messages about truncated STL files. The command line prints the reason
itself after `error:`. The reason is one of:

| Reason (from the code) | Cause and what to do | Code |
| --- | --- | --- |
| `no reader for '.xyz' files; supported: ...` | The suffix is not a supported format. Use STL or STEP (`.stl`, `.step`, `.stp`). | `mrf-geometry/src/mrfoundry/geometry/model_readers.py` (`ReaderRegistry.reader_for`) |
| `cannot parse STL file <path>: ...` | The STL file is damaged. Export it again from CAD. | `model_readers.py` (`StlReader.read`) |
| `<path> contains no triangles` | The STL file has a header but no triangles. | `model_readers.py` |
| `<path> is too short to be an STL file: ...` or `<path> is not an STL file: ...` | The file is empty, shorter than a binary STL header, or text that is not an ASCII STL. Check that you picked the right file, or export it again from CAD. | `model_readers.py` (`_binary_stl_records`) |
| `<path> is truncated or its triangle count is wrong: ...` or `<path> has a wrong triangle count or extra data: ...` | A binary STL file was cut off (for example by an interrupted copy or download), or the writer stored a wrong triangle count. The message gives the count from the file header and the bytes found. Export the file again from CAD. Padding after the last triangle is ignored when it is shorter than one triangle or holds only zero bytes. | `model_readers.py` (`_binary_stl_records`) |
| `<path> is truncated or malformed: it has N 'solid' lines but M 'endsolid' lines; ...` or `<path> is malformed: it has N 'facet' lines but M triangles were read` | An ASCII STL file was cut off, so a body (for example the riser in a file with several solids) would be missing, or a facet is damaged. Export the file again from CAD. | `model_readers.py` (`_count_ascii_stl_facets`, `StlReader.read`) |
| `cannot parse STEP file: <path>` or `STEP file produced an empty shape: <path>` | OCCT cannot read the file, or it holds no geometry. | `mrf-cad/src/mrfoundry/cad/step_io.py` |
| `STEP file has syntax errors (... first: ...); the geometry would be incomplete: <path>` | An entity in the file is damaged, for example a coordinate written as `NaN`. The message gives the line. Export the file again from CAD. | `mrf-cad/src/mrfoundry/cad/step_io.py` (`_reject_syntax_errors`) |
| `STEP file could not be read within N s; the reader was stopped ...: <path>` | OCCT did not finish reading the file within the time limit (`STEP_READ_TIMEOUT_S`, 300 s). On some damaged files OCCT never finishes. Export the file again from CAD; a very large file may need a longer time limit. | `mrf-cad/src/mrfoundry/cad/step_io.py` (`StepReadTimeoutError`) |
| `the STEP reader stopped unexpectedly (exit code N); OCCT cannot read the file: <path>` | OCCT crashed while reading the file, which is usually damaged. The program itself keeps running. Export the file again from CAD. | `mrf-cad/src/mrfoundry/cad/step_io.py` (`StepReadCrashError`) |
| `cannot tessellate <path>: ...` or `the STEP shape has an empty bounding box` | The STEP geometry cannot be turned into a surface. Check the model in CAD. When the message adds `the model's bounding-box diagonal is ... m when read in '...', outside the plausible range ...`, the model is far too small or too large: check the length unit of the file (for example a part drawn in meters in a file that declares millimeters), or the file holds no faces at all (only points or curves). | `mrf-cad/src/mrfoundry/cad/step_reader.py` |
| `casting model file not found: <path>` | The file was moved or deleted. | `model_readers.py`, `mrf-app/src/mrfoundry/app/cli.py` |

### The model is 1000 times too large or too small

- **You see:** in the Casting model panel "The model size is implausible for a casting; check the
  length unit." On the command line: `warning: the model's bounding-box diagonal is ... m when
  read in 'mm', outside the plausible range 0.001 m to 10 m; check the length unit of the file`.
- **Cause:** an STL file has no unit, so the unit chosen in "STL unit" (or `--unit`; the default
  is mm) was wrong. The check accepts bounding-box diagonals from 1 mm to 10 m. That range is a
  software sanity limit, not a casting rule.
- **What to do:** create the project again with the right unit: "millimeters (mm)",
  "centimeters (cm)", "meters (m)" or "inches (in)".
- **Code:** `mrf-geometry/src/mrfoundry/geometry/surface_mesh.py` (`IMPLAUSIBLE_SIZE`,
  `PLAUSIBLE_DIAGONAL_RANGE_M`). See [STL unit question](../desktop-app.md#stl-unit-question).

### The surface is not watertight

- **You see:** "The surface is not watertight, so it does not enclose a volume; repair the model
  in CAD before the analysis." The volume then reads "Volume: not available (the surface is not
  watertight)". The command line also gives the number of open edges.
- **Cause:** holes, or edges that are not shared by exactly two triangles.
- **What to do:** repair the model in CAD. The analysis cannot run on an open surface; it fails
  with "voxelization needs a watertight surface mesh; repair the model in CAD first"
  (`mrf-mesh/src/mrfoundry/mesh/voxelization.py`, `require_watertight`).

Separate bodies that only touch (a riser standing on a face of the casting, a sleeve around a
riser) are checked for watertightness one by one, so they do not cause this warning; an inverted
one among them gives the "closed but its normals point inwards" warning below. Two cases are
still reported only as not watertight: an inverted body that shares edges with another body, and
two overlapping bodies that share an edge. See [Warnings](../desktop-app.md#warnings).

### Other import warnings

The import still succeeds. These are warnings, not errors (`surface_mesh.py`,
`ImportWarningCode`; panel texts in `mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts`, source
column):

- "Neighboring triangles have opposite orientation; the volume is unreliable." Fix the triangle
  orientation in CAD.
- "The surface, or one of the separate bodies of the model, is closed but its normals point
  inwards, so the volume of the surface is wrong. Fix the orientation in CAD." Flip the normals
  in CAD.
- "Separate bodies of the model overlap; ..." The analysis uses their union, but the volume of
  the surface counts the overlap more than once. Merge the bodies in CAD if they form one casting.
- "The file declares its own length unit; the chosen unit was ignored." (STEP) Nothing to do: the
  unit of the file was used.
- "The file declares no length unit or inconsistent units; an assumption was made." (STEP) The
  panel shows this one text for three cases. The tooltip of the warnings and the command line
  (`warning: ...`) name the case (`mrf-cad/src/mrfoundry/cad/step_reader.py`):
  - `<file> declares no length unit; millimeters were assumed`: check "Size" in the Casting model
    panel.
  - `<file> declares a length unit for some parts only; ...`: the numbers of the parts without a
    unit were read as meters, so those parts may be 1000 times too large if the author meant
    millimeters. Check their size in CAD.
  - `<file> declares different length units in different parts; ...`: each part was converted
    with its own unit.

  One file can give both of the last two cases; the panel then shows the text twice.

## Opening and saving a project

"Cannot open project" says "The project <name> could not be opened:\n<reason>", and "Cannot save
project" says "The project <name> could not be saved:\n<reason>". The reasons come from
`mrf-project/src/mrfoundry/project/archive.py` and `migrations.py`.

### The project is newer than the app

- **You see:** `<file> uses project schema version N, but this version of mrFOUNDRY supports up
  to version M; update mrFOUNDRY to open it`
- **Cause:** the file was written by a newer release (`UnsupportedSchemaVersionError`).
- **What to do:** install the newer release.

### The project cannot be upgraded

- **You see:** `<file>: no migration from project schema version N to N+1; this project file
  cannot be opened`
- **Cause:** an old file whose format has no upgrade path (`migrations.py`).
- **What to do:** there is no workaround in the app. Create a new project from the model.

### The project file is damaged

- **You see** (examples): `<file> is not a valid .mrcast project file (damaged ZIP archive: ...)`;
  `<file> is damaged: casting model file '...' referenced in project.json is missing`; `<file> is
  damaged: results file '...' of a stored analysis referenced in project.json is missing`;
  `<file> is damaged: project.json is not valid JSON (...)`; `<file> is damaged: project.json has
  no schema_version`; `<file>: encrypted archive entry '...' is not supported`.
- **Cause:** an incomplete copy, a `.mrcast` edited with a ZIP tool, or a disk problem
  (`CorruptedProjectError`).
- **What to do:** restore the file from a copy.

### The project is too large, or has an unsafe entry

- **You see:** `<file> expands to N bytes, over the limit of M bytes`, or `... expands beyond the
  limit of M bytes (while reading '...')` (`ArchiveTooLargeError`). An entry whose name could
  leave the project folder is refused (`UnsafeArchiveError`).
- **Cause:** the limit on the uncompressed size is 2 GiB (`DEFAULT_MAX_UNCOMPRESSED_BYTES` in
  `archive.py`); it protects against decompression bombs.

### The analysis finished, but its result is too large to store

- **You see:** the dialog "Analysis could not be stored": "The analysis finished, but its result is
  too large to store in the project file: the project would hold X MB, over the limit of Y MB. The
  project file is unchanged and the result is lost." In `mrf analyze` and `mrf run` the same case is
  one line on stderr starting with `error: the analysis finished, but its result is too large to
  store in the project file`, with exit code 1 ([cli.md](../cli.md)). Sizes are in MB of 10^6
  bytes, so the 2 GiB limit reads as 2147.5 MB.
- **Cause:** the distance field, stored in the project, would take the content of the project
  (the model, the results of every stored analysis) over the 2 GiB limit above. The field is
  computed first and stored last, so the computed result is lost; the project file is not
  changed (`AnalysisTooLargeToStoreError` in `mrf-workflow/src/mrfoundry/workflow/distance_analysis.py`).
- **What to do:** run the analysis again with a coarser analysis resolution (a larger voxel
  spacing: "Explicit voxel spacing" in the dialog, `--spacing-mm` in `mrf`). `mrf` also has
  `--no-field`, which stores only the provenance and no distance field. The limit is not raised
  by the app.

### Save says the file holds another casting model

- **You see:** a warning from **File > Save**; the reason reads `the file holds another casting
  model than the open project '<name>'; its analyses cannot be merged`
  (`mrf-workflow/src/mrfoundry/workflow/project_merge.py`, `ProjectMismatchError`).
- **Cause:** the file at that path was replaced by a different project after you opened yours.
  Save also warns when the file cannot be read or written.
- **What to do:** do not overwrite the other file. Restore it, and keep your work in a new
  project.

### Old analyses

An analysis stored before the solidification modulus existed shows "Solidification modulus: not
computed (stored before it was added)" in the Distance field panel. Run **Analysis > Analyze**
again to get the modulus; the old entry stays in the list. In the report the same case reads
"not computed (analysis stored before the modulus)" ([report.md](../report.md)). A project
saved before the mold top and parting plane existed shows them as "not set" (`mrf info`: `mold
top: not set`).

The modulus shows a warning sign (⚠), or the note "Computed with an older modulus method (v1,
current v2); run the analysis again": the analysis was computed with an earlier version of the
modulus method. Run **Analysis > Analyze** again (or `mrf analyze`) to compute it with the current
method. The stored result is not changed until you do.

## Analysis

"Analysis failed" says "The distance field could not be computed:\n<reason>".

| Reason (from the code) | Cause and what to do | Code |
| --- | --- | --- |
| `voxelization needs a watertight surface mesh; repair the model in CAD first` | Open surface; see above. | `mrf-mesh/src/mrfoundry/mesh/voxelization.py` |
| `the grid would have N cells, more than max_cells=100000000; use a coarser spacing or raise max_cells` | The explicit voxel spacing in "Analysis resolution" is too small for this model. Enter a larger spacing, or untick it for the automatic spacing. The app and `mrf` do not let you raise the limit of 100 million cells. | `mrf-mesh/src/mrfoundry/mesh/generate.py` (`MAX_CELLS`) |
| `no voxel center lies inside the solid even at the finest spacing allowed by the cell limit; give spacing_m explicitly or raise max_cells` | The automatic estimate found no voxel inside the solid (a very thin model). Give an explicit spacing or the thinnest wall. | `generate.py` |

Not an "Analysis failed" reason: if a field of the "Analysis resolution" dialog is not a
positive, finite number, the dialog stays open and shows "Invalid length: enter a positive
number, for example 2.5." under the fields; no analysis starts. Correct the number or press
Cancel (`mrf-app/src/mrfoundry/app/analysis_resolution.py`).

### Analysis warnings

These do not stop the analysis. The Distance field panel lists them and the status bar counts
them: "Distance field ready. Voxel spacing ... mm, warnings: N." The numbers they concern are not
reliable. Each text names the remedy (texts: `i18n/mrfoundry_app_pl.ts`, source column):

- "Only N voxels across the thinnest wall (at least M are needed); the distance field may be
  inaccurate." Use a finer spacing.
- "The cell limit forces a coarser voxel spacing of X mm." The model is too large for the
  requested resolution (limit: 100 million cells).
- "The thinnest-wall estimate is unreliable: it did not settle when the voxel grid was refined.
  Give the thinnest wall thickness or the voxel spacing explicitly." Tick one of them in
  "Analysis resolution".
- "Part of the solid is not resolved by the voxel grid: ..." Walls thinner than a voxel may be
  missing. Give a finer spacing or the thinnest wall.
- "Part of the solid is not resolved by the voxel grid: N % of its surface has no voxel outside
  the solid nearby ..." (gap check) A gap narrower than a voxel is closed, so the distance field
  next to it is too large and an estimated thinnest wall reads "not determined". Only a finer voxel
  spacing helps; giving the thinnest wall does not.
- "N % of the surface lies on sections with fewer voxels across them than required ..."
  (thin-section check) The distance field there and the thinnest-wall estimate are unreliable.
  Give a finer spacing or the thinnest wall.
- "Only N voxels across the smallest dimension of the model (at least M are needed); the
  distance field is unreliable. Give a thinnest wall no thicker than the model, or a finer voxel
  spacing." Enter a thinnest wall that is not thicker than the model, or a finer spacing, in
  "Analysis resolution".
- "The given thinnest wall of W mm is thicker than the model (E mm at its smallest dimension), so
  it cannot be its thinnest wall. Give the thinnest wall of the model itself." The thinnest wall
  entered in "Analysis resolution" is larger than the smallest dimension of the model.
- "The solidification modulus is unreliable: the voxel volume differs from the volume of the
  model by P % ..." Give a finer spacing.
- "The solidification modulus may be too large: ..." Give a finer spacing.
- "The solidification modulus is undefined: ..." The region has no voxel or touches no casting
  surface.
- "No voxel center lies inside the solid; the spacing is too coarse."
- "A section of about T mm next to a thicker one is not counted as a wall ..." Give the thinnest
  wall if that section matters.

All of them, and the meaning of the numbers: [Warnings](../desktop-app.md#warnings),
[report.md](../report.md).

### Analyze, Save, Quit are grayed out

A job (opening, saving, exporting, analysis) is running. Actions that would conflict are
disabled until it ends, and a job cannot be cancelled. Closing the window meanwhile shows "Please
wait until the current operation has finished, then close." See
[Closing while the app works](../desktop-app.md#closing-while-the-app-works).

### Nothing is saved after the analysis

- **You see:** "Not saved: no project is open." and in the status bar "Without a project,
  analysis results are not saved."
- **Cause:** the model was shown with **File > Open model...**, or it is the demo solid.
- **What to do:** use **File > New project from model...** first.

### "No distance field" or "Cannot show analysis"

"This analysis was stored without its distance field." means the analysis was made with `mrf
analyze --no-field`; run it again. "The stored distance field could not be read:" followed by a
reason means the results file in the project is damaged (see above).

## Report

"Cannot export report" says "The report <name> could not be written:\n<reason>". Reasons
(`mrf-app/src/mrfoundry/app/report_export.py`):

- `the report file must differ from the project file: <path>`. Choose another name.
- `project file not found: <path>`. The report is made from the saved file; save the project
  first.
- `report file already exists: <path> (use --force)`. Only in `mrf report`; the save dialog of
  the app asks before it replaces a file.

The report shows the project as saved in its file. If it lacks something you just did (the mold
top, the parting plane), save first.

## Hot spots (`mrf hot-spots`)

`mrf hot-spots` finds the hot spots and feeding zones of a stored analysis. The options, an
example and the exit codes are in [cli.md](../cli.md#mrf-hot-spots); what the numbers mean is in
[hot-spots-and-feeding-zones.md](hot-spots-and-feeding-zones.md). The desktop app runs the step
too (**Analysis > Find hot spots**, see
[In the desktop app](hot-spots-and-feeding-zones.md#in-the-desktop-app)); this section is about
the command. Errors are one line on stderr starting with `error:` and exit
code 1; a wrong option gives the usage text and exit code 2 (`mrf-app/src/mrfoundry/app/cli.py`:
`EXIT_ERROR`, `EXIT_USAGE`; `cli_hot_spots.py`).

### No distance field (after `--no-field`)

- **You see:** `error: no analysis of the project stored a distance field (it was run with
  --no-field); run 'mrf analyze' without --no-field`. With `--analysis N` for such an analysis:
  `error: analysis N stored no distance field (it was run with --no-field)`.
- **Cause:** `mrf analyze --no-field` stores only the provenance, and the hot spot step needs the
  field. Without `--analysis`, the command uses the last analysis that stored a field and skips
  the ones without.
- **What to do:** run `mrf analyze <project>` without `--no-field` (it adds a new analysis; the
  old one stays). If the field is too large to store, see
  [the entry above](#the-analysis-finished-but-its-result-is-too-large-to-store): use a coarser
  `--spacing-mm`, because a project without the field cannot be used here.
- **Code:** `cli_hot_spots.py` (`_select_analysis`).

### No analysis, or no such analysis number

- **You see:** `error: the project has no analysis; run 'mrf analyze' first`, or
  `error: the project has N analyses, no analysis M`.
- **Cause:** nothing was analyzed yet, or `--analysis` is beyond the list. The number is 1-based,
  as `mrf info` lists the analyses (`analysis 1:`, ...).
- **What to do:** run `mrf analyze`, or check the numbers with `mrf info <project>`.
- **Code:** `cli_hot_spots.py` (`_select_analysis`).

### A wrong option value, or a missing file

- **You see:** exit code 2 and the usage text, for example `mrf hot-spots: error: argument
  --min-prominence-mm: must be 0 or more and finite, got '-1'`; `argument --analysis: must be 1
  or more, got '0'`; `argument --analysis: not a whole number: 'x'`; `argument
  --min-prominence-mm: not a number: 'x'`. For a wrong path: `error: project file not found:
  <path>` (exit code 1).
- **What to do:** correct the option or the path. The project errors of
  [Opening and saving a project](#opening-and-saving-a-project) also apply: the command opens the
  file with the same code, and it reads the casting model of the project again, so the reasons
  of [Opening a model](#opening-a-model) can appear too.

### It takes long, or runs out of memory

- **Cause:** the time grows with the number of inside voxels, and faster than that when the field
  has many small spurious maxima (a tilted plate, for example). On the measured models the step
  alone took 1.09 s at 1.0 x 10^6 inside voxels up to 10.37 s at 5.0 x 10^6 (tilted plate), on a
  loaded development PC. Memory is about 37 to 88 bytes per inside voxel. Sources and more rows:
  [model-size-and-memory.md](model-size-and-memory.md#hot-spots-and-feeding-zones). The command
  prints no progress, and `total time:` in its output covers the step only.
- **What to do:** wait; or analyze again with a coarser `--spacing-mm` (fewer voxels) and run
  `mrf hot-spots` on that new analysis. A coarse spacing makes the hot spots less accurate; the
  analysis warns when fewer voxels cross the thinnest wall than it needs. If the computer runs
  out of memory, the command ends with `error:` and exit code 1, because the command catches
  `MemoryError` (`cli.py`, `main`); the text after `error:` is Python's and is not quoted here.
- **Not measured:** models above 1.0 x 10^7 inside voxels (plain block) or 5.0 x 10^6 (tilted
  shapes), and the time of the whole command including loading the project.
- **Not changed by the command:** it stores nothing, so the project file is the same after an
  error.

## STEP and the command line

Errors of `mrf` are one line starting with `error:` and exit code 1; a wrong command line gives
code 2; success (warnings allowed) is 0 ([cli.md](../cli.md#exit-codes-and-errors);
`mrf-app/src/mrfoundry/app/cli.py`: `EXIT_OK`, `EXIT_ERROR`, `EXIT_USAGE`). An unexpected error
reads `error: unexpected <ExceptionType>: ...`; run `mrf --verbose <command>` for the traceback.
The desktop app exports the same solid with **File > Export STEP...**; from a terminal use `mrf export-step`
([cli.md](../cli.md#mrf-export-step)). The messages below are those of the command; the app shows the same text.

| `mrf` text | Cause and what to do | Code |
| --- | --- | --- |
| `error: project file already exists: <path> (use --force)` | `mrf import` does not overwrite. Choose another name, or add `--force` (it replaces the whole project, `cad/` included). | `cli.py`, `mrf-workflow/src/mrfoundry/workflow/model_import.py` |
| `error: project file not found: <path>` | Wrong path. | `cli.py`, `step_export.py`, `report_export.py` |
| `note: <file> carries no length unit; assuming 'mm' (use --unit)` | An STL file without `--unit`. Add `--unit` if the model is not in millimeters. | `cli.py` |
| `warning: <file> declares no length unit; millimeters were assumed` | A STEP file without a unit. Check the size; if the model is not in millimeters, import it again with `--unit`. | `mrf-cad/src/mrfoundry/cad/step_reader.py` |
| `warning: <file> declares no length unit; the requested unit '<unit>' was used` | A STEP file without a unit, read in the unit given with `--unit`. Check the size. | `mrf-cad/src/mrfoundry/cad/step_reader.py` |
| `error: the project has no STEP solid in 'cad/': its model '...' is not a STEP file, so it has only a surface mesh` | `mrf export-step` on a project made from an STL file. Only a STEP import has a solid. | `mrf-app/src/mrfoundry/app/step_export.py` (`_no_solid_reason`) |
| `error: the project has no STEP solid in 'cad/': the solid of its STEP model '...' was not stored: ...` | The STEP model is not a closed solid (an open shell or a surface), or the project was made by an app version that did not store a solid yet. Open the STEP file again in the desktop app, or run `mrf import` on the STEP file again (`--force` replaces the project). | `step_export.py` |
| `warning: ... the STEP model is not a closed solid` (during `mrf import`) | The project is created and the exit code is 0, but it has no solid, so no STEP export. | `cli.py`, `mrf-cad/src/mrfoundry/cad/project_solids.py` |
| `error: the project has several solids in 'cad/': <names>; choose one with --solid` | More than one STEP file in `cad/`. Pick one with `--solid`. | `step_export.py` (`_select_solid`) |
| `error: the solid '...' fails the OCCT validity check (BRepCheck_Analyzer); nothing was written` or `refusing to export an invalid shape to STEP (BRepCheck_Analyzer found errors); repair the geometry first` | The stored solid is invalid; nothing is written. Repair the model in CAD. | `step_export.py`, `mrf-cad/src/mrfoundry/cad/step_io.py` |
| `error: the STEP file written cannot be read back: ...` or a message that center of mass or inertia differ | The read-back check failed. No file is created, and an existing file is left unchanged. | `step_io.py` (`StepVerificationError`) |
| `error: STEP file already exists: <path> (use --force)` or `the STEP file must differ from the project file: <path>` | Choose another output name, or add `--force`. | `step_export.py` |

## Hot spots in the desktop app

- **Analysis > Find hot spots is disabled.** The item needs an analysis that is shown in the
  window (run **Analyze**, or choose a stored one in the project panel) with the casting model loaded, and no other job running.
- **"Hot spots failed".** The dialog shows "The hot spots could not be found:" and the reason.
  Check the model and its unit; the warnings are explained in
  [hot-spots-and-feeding-zones.md](hot-spots-and-feeding-zones.md#warnings).
- **The question "Find hot spots ... Continue?".** It appears from 5 x 10^6 inside voxels. Answer
  No (the default) to analyze again with a coarser spacing, or Yes to wait. The figures are a
  rough guide from one computer; see
  [model-size-and-memory.md](model-size-and-memory.md#hot-spots-and-feeding-zones).
- **The panel is gone or empty.** The result is "Not stored in the project yet": it is removed
  when you analyze again, choose another analysis, open another project or close the project. Run **Find hot spots** again.
