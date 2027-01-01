# The HTML report

`mrf report` and **File > Export report...** in the desktop app write the same thing: one
self-contained HTML file that describes a `.mrcast` project and the analyses stored in it. This
page explains every section, in the order the report shows them. For the commands see
[cli.md](cli.md#mrf-report); for the menu action see [desktop-app.md](desktop-app.md#report).

The examples below come from a real report: a 120 x 80 x 40 mm block as STL, imported with
`mrf import` and analyzed with `mrf analyze` (default settings), then `mrf report`.

## What the report is, and is not

- **One file, no network, no scripts.** The CSS is inline. You can mail it, archive it or open
  it offline in any browser.
- **Nothing is recomputed.** Every number is read from the records stored in the project, except
  those of an optional [gating calculation](#gating-calculation), which are marked as not stored. The
  only arithmetic is the unit conversion for display: lengths from meters to millimeters, areas
  from m2 to cm2 and volumes from m3 to cm3.
- **Exact values stay available.** Each converted value carries its exact SI value in a
  `data-si` attribute and as the tooltip: hover over `10.9091 mm` to see the value in meters.
  Converted values are shown with at most 6 significant digits; the height of the parting
  plane is shown with at most two decimals instead, and an estimated thinnest wall is rounded to
  its uncertainty (`81 mm ± 33 mm`), as in the app and `mrf analyze`.
- **It prints from the browser.** A table that goes on over a page repeats its header row there. A
  red warning block can go on over the next page too, but a table row or a single warning that
  fits on one page is not split, and a heading stays with what follows it. The gating sheet and
  the solidification sheet print in the same way.
- **Text from the project is escaped**, so a project or file name cannot inject markup into the
  report.

The report describes the project **as saved in its file**. In the desktop app, a change of the mold
top, the parting plane or the alloy that is not saved yet would be missing from it, so the app first
asks "Save them before exporting?" and leaves the change out only after "Export saved version". It
also asks when the file [may lack earlier analyses](user/troubleshooting.md#the-analysis-finished-but-it-could-not-be-stored-in-the-project)
that the window lists: "Save and export" gives a report with all of them, "Export saved version" one
without those that the file lacks.

## Sections

### Title and note

The browser tab shows `<project name> - mrFOUNDRY report`, and the heading shows the project
name. A note under it repeats that all numbers are read from the stored records and are not
recomputed, that lengths are in millimeters, areas in cm2 and volumes in cm3, and where the exact
SI value is. It also says what is missing:

> The report holds only what the project stores: hot spots, feeding zones, necks, feeding routes,
> solidification times, riser sizes, gating results and the casting yield are not stored in the
> project and are therefore not in this report.

When an analysis stores its feeding zones, the note leaves hot spots, feeding zones and necks out of
this list.

With a [gating calculation](#gating-calculation) the note says that the numbers of that section are
not from the stored records, and it leaves gating results and the casting yield out of the list of
what is missing.

It also names the three places that show stored values in SI, unconverted: the
parameters of the workflow steps, the values of the warnings and the grid provenance. So a value
can appear twice in different units, for example a given thinnest wall as `20 mm` in the analysis
table and as `given_thinnest_wall_m=0.02 m` in the `analysis` workflow step. The message of a
warning, also one in the grid provenance, names its own units: millimeters, cm2 and cm3; one that
an earlier version stored can be in m and m3.

### Project

A table, row by row:

| Row | Meaning |
| --- | --- |
| Project name | The name of the project. |
| Schema version | The schema version of the `.mrcast` file. |
| Internal units | `SI`. |
| Created, Modified | The created and modified time (ISO 8601 with UTC offset). |
| Alloy | The alloy of the project, or `not set` when the project has none. |
| Stored analyses | The number of stored analyses. |
| Warnings in all analyses | The **total number of warnings in all analyses**. A non-zero total is the quick signal to read the warning boxes below. |
| Import warnings | The number of warning codes the stored `import` step recorded. Shown only when there is at least one; the codes are in the "Import warnings" block of "Model import" (when the project has a casting model). When a newer analysis found other import warnings, the number is that of the block and the row names the analysis, for example `1 (read again by analysis 2)`; it can then be 0. |
| Analyses with a different model hash | The number of analyses whose input model has the same path as the stored model but a different SHA-256. Shown only when there is at least one; each such analysis has a "Model hash differs" block. |

A project without import warnings and without a different model hash has neither of the last
two rows, except when a newer analysis no longer finds the warnings of the import step.

### Model import

Shown when the project has a casting model; otherwise it reads "No casting model is imported."

- **Model file**: the path inside the project archive, for example `input/block.stl`. The model
  is stored inside the project.
- **Model file SHA-256**: the hash of those stored bytes.
- **Original length unit** and **Scale to meters**: the unit the file was read in (`mm`, `cm`,
  `m` or `in`) and the factor to meters, for example `0.001 m per original unit`. An STL file
  has no unit; `mrf import` assumes millimeters unless `--unit` is given, so check this row when
  a model looks 1000 times too big or too small.
- **Mold top direction**: the stored direction of the mold top, as a unit vector in the model's
  coordinates, for example `+z axis, unit vector (0, 0, 1) in model coordinates`. The axis name
  is shown only when the vector is an axis-aligned direction (`axis` is set); any other vector
  shows the vector alone. `not set` when the project has no mold orientation.
- **Parting plane**: the stored flat parting plane, as its signed offset along the mold top
  direction from the model origin, for example `flat, 12.5 mm from the model origin along the
  mold top direction`. The offset is in millimeters with at most two decimals, the same digits as
  in the app and `mrf info`, and the exact meters are in the `data-si` attribute. `not set` when
  the project has no parting plane. A parting plane is only stored together with a mold
  orientation.
- **CAD solid**: one row for every STEP file (`.step` or `.stp`, in any letter case) in the `cad/`
  folder of the project (the solid stored by a STEP import), with its archive path and the SHA-256
  of the stored bytes. There is no such row when the project has no solid, for example after an
  STL import.
- **CAD file**: the same for every other file in the `cad/` folder. The program itself stores only
  STEP files there, so this row appears only when something else added the file.
- **Import warnings**: a red-framed box "Import warnings (n)" under the table, with one line per
  warning code the stored `import` step recorded (its `warnings` parameter), for example
  `unit_unknown`. A known code, for example `not_watertight`, is followed by the English text of
  the message the app shows for it after an import; a code the report does not know is shown
  alone, as stored. The box is absent when the import step recorded no warning, and when the
  project has no stored import step.

  An analysis reads the stored model again and stores the import warnings of that read, while the
  import step keeps those of the version that imported the model. When the newest analysis of the
  stored model (same SHA-256) is newer than the import step and its import warnings have other
  codes, the box shows the warnings of that analysis. Under them it names the analysis, its time and
  the codes the import step recorded. When that analysis has no import warning, the text "Import
  warnings: none" with the same information replaces the box. `unit_ignored` always comes from the
  import step: it is about the unit chosen at the import, which an analysis does not know. The
  project file is not changed, so the import step under "Workflow steps" still shows the codes as
  stored. An analysis by an older program does not count, because it may not know every warning of
  today's import: one with an older distance analysis or an older modulus method than the program
  that makes the report, one stored before the modulus was computed, and one whose "Analysis note"
  says that it was stored before the program turned triangles that face the wrong way. The next
  newest analysis is used then, or else the import step. The report cannot tell which version of the
  program did the import, so the import step is used even when it is older than that analysis; a new
  analysis brings the box up to date. An older program with the same version numbers is not
  recognized, and its analysis counts.

  The "Assumptions" section explains what `unit_unknown` and `unit_ignored` mean for the length
  unit.
- **Workflow steps**: one row per recorded step (`import`, `analysis`, ...) with its time and its
  scalar parameters (for the import step: the source file name and its SHA-256, the reader, the
  requested and source unit, ...) and, when there are any, the archive paths the step produced.
  The parameters are shown **as stored, in SI units and not converted** (for example
  `extent_x_m=0.12 m`, not `120 mm`), as the note under the title says; in the browser report
  each number still has its exact value in the `data-si` attribute.

### Analysis N: name

One block per stored analysis, numbered in storage order. With no analysis the report shows
"Analyses - No analysis is stored in this project." Each block has three parts, and a fourth when
the model hash differs.

**Warnings.** Either a green "No warnings." or a red-framed box "Warnings (n)". Every warning
shows its machine-readable code (for example `out_of_range`), its message (in mm, cm2 and
cm3; one that an earlier version stored can be in m and m3) and, in small print,
the values it refers to **as stored, in SI units and not converted**: the quantity name, the
value and the valid range as `[low, high]` (`-inf` / `+inf` for an open end). Example from the
same block analyzed at a coarse 30 mm spacing:

> **out_of_range**: only about 1.33 voxels across the thinnest wall (estimated 40 mm, voxel
> 30 mm); at least 4 are needed, so the distance field and the thinnest-wall estimate are
> unreliable; give the thinnest wall thickness or the voxel spacing explicitly
> quantity voxels_across_thinnest_wall; value 1.33333; valid range [4, +inf]

A stored import warning whose advice was corrected since is shown with the sentence that "Model
import" gives for its code, not with the outdated text.

A warning does not stop the analysis and the results are still stored; it tells you that a
result lies outside the range where it can be trusted. Read every warning before you use the
numbers of that analysis.

**Model hash differs.** Under the warnings, a red-framed box "Model hash differs (1)" appears
when the analysis names the same model file as "Model import" but its stored input model
SHA-256 is not the SHA-256 of the model stored in the project now. It shows the code
`model_hash_mismatch`, the text "the analysis was run on a model file with a different SHA-256
than the model stored in this project now", and both hashes: "Analysis input model SHA-256"
and "Stored model SHA-256". The results of such an analysis belong to another version of the
model. The box is absent when the hashes agree, when the analysis names another model file,
and when the project has no casting model. The "Project" table counts these analyses.

**The analysis table**, row by row:

| Row | Meaning |
| --- | --- |
| Analysis | Name and version of the analysis, for example `mrfoundry.analysis.distance_field v6`. |
| Analysis note | Shown only when another version of the program stored the analysis and its results or warnings can differ today. For an older version: "computed with an older distance analysis (v5, current v6); run the analysis again". The largest distance below, and the hot spots that the program finds in the stored distance field, can then be wrong. For an analysis that a later version of the program stored: "computed with a newer version of mrFOUNDRY (distance analysis v7, the program that made this report has v6); update mrFOUNDRY". An analysis from before the program turned triangles that face the wrong way at import, of a model that has such triangles, has a row of its own: "stored before the program turned triangles that face the wrong way at import; the modulus, the hot spots and the necks can be wrong; run the analysis again first, and repair the orientation in CAD only if the new analysis still asks for it". When the project also holds a current analysis with a distance field, the notes name it by its number in the report instead of asking for a new one: "computed with an older distance analysis (v5, current v6); analysis 1 is current", and for the triangles "...; analysis 1 is current; repair the orientation in CAD only if that one still asks for it". An analysis from before a check of the voxel grid was added has this row when no other note about its version is there: "stored before a check of the voxel grid was added, so a warning can be missing; the missing check does not change the numbers; run the analysis again", or "...; analysis 1 is current" when that analysis has all checks. An analysis of a STEP file by an older version, whose stored import warnings say that the length unit was assumed and the size is implausible, has one more row when no current analysis is named: an older program may have read the model in the wrong size, so compare the size that the program shows today with the drawing first, and create a new project from the STEP file if the program refuses the model. The report does not read the model, so it cannot compare the sizes itself. The desktop app and `mrf report` pass the current version, the check for such triangles, the check for a missing grid check and the number of the current analysis to the report renderer; without the first three no note is shown. |
| Run at (UTC) | When it ran. |
| Input model, Input model SHA-256 | The model file the analysis used and its hash. It should equal the hash in "Model import"; if not, the analysis belongs to another model. |
| Input length unit | The unit of the input and its scale to meters. |
| Grid | The voxel grid size, for example `20 x 14 x 8 voxels`. |
| Voxel spacing (x, y, z) | The voxel edge lengths in mm. |
| Thinnest wall | The value in mm, with `± uncertainty` when one is stored (an estimate is then rounded to its uncertainty), then in brackets whether it was `given` or `estimated` and how many voxels across it the grid has. `not determined` when the estimate was left out because the grid does not resolve the whole solid (a missing part or a closed gap, as in the app), `not found` when none was determined otherwise. |
| Largest distance | The largest distance value of the stored distance field, in mm. This is **not** the modulus. |
| Solidification modulus | The modulus of the whole casting (V divided by A, see below), in mm. `undefined` when the region has no voxel or no cooling surface. For an analysis stored before the modulus existed the row reads "not computed (analysis stored before the modulus)" and the modulus rows below are absent. |
| Modulus for a riser | Only with a warning that more than 1 % of the cooling surface is on walls that the voxel grid does not resolve: "not V/A: see the warnings". A riser sized from V/A can be too small then; the feeding zones give a modulus for each riser. |
| Modulus method | Method name and version, and the region (today always `whole_casting`). |
| Modulus note | Shown only when the stored modulus was computed with another modulus method version than the current one. For an older version: "computed with an older modulus method (v3, current v4); run the analysis again", or "...; analysis 1 is current" as in the row "Analysis note". For a newer one: "computed with a newer version of mrFOUNDRY (modulus method v12, the program that made this report has v11); update mrFOUNDRY". Absent for a current modulus and when the analysis has no modulus. The desktop app and `mrf report` pass the current version to the report renderer; without it no note is shown. |
| Modulus volume V | The volume used for the modulus, in cm3: the metal in the voxels of the casting, or for some models a count of whole voxels (see [How the volume is taken](user/hot-spots-and-feeding-zones.md#how-the-volume-is-taken)). |
| Modulus volume method | How V was taken: "exact, from the part of every voxel that is metal", "from the part of every voxel that is metal, estimated where bodies overlap (see the warnings)" (a warning gives the accuracy), or "counted in whole voxels", as in every analysis stored with a modulus method version before 8. From version 8 on a warning of the analysis gives the reason for the count. An exact V says nothing about A: see the unattributed area. |
| Modulus cooling area A | The cooling surface used, in cm2. |
| Modulus contact area | Surface in contact with neighboring regions, not counted as cooling, in cm2 (0 for a single region). |
| Modulus unattributed area | Casting surface that belongs to no region, in cm2. It is missing from A, so the stored modulus is too large when it is not 0. Before modulus method version 21 it also held the surface with no region voxel near it. With an exact V, the modulus of the casting lies between V / (A + this area) and V / A; above 1 % a warning of the analysis gives both values. |
| Model volume (reference) | The volume enclosed by the surface mesh, in cm3, or `not stored`. Where separate bodies overlap, the overlap counts once, as in V. Compare it with V: the two are equal up to rounding unless V is counted in whole voxels (some models, among them those with overlapping bodies before modulus method version 20, and analyses stored before version 8), and the difference is an error the modulus carries. Where V is estimated in part, this volume contains the same estimate, so it does not check it. With overlapping bodies and a V counted in whole voxels, the overlap is counted on the voxel grid too, so this volume is only as good as the grid and can change with the voxel spacing, and the difference to V is only approximately the error of the modulus; the row then says "estimated on the voxel grid". Analyses stored with a modulus method version before 5 can count the overlap once per body instead, and have no such note. |
| Voxels required across the wall | The minimum number of voxels across the thinnest wall that the analysis asked for (4 in the example). Below it the out-of-range warning above is raised. |
| Timings | Seconds per stage (`model_import`, `grid_generation`, ...), or `none recorded`. |
| Results file | The path of the stored distance field (`results/distance_field_001.npz`) and its SHA-256, or `none` (for example when the analysis was run with `--no-field`). |

The example block gives a modulus of 10.9091 mm with V = 384 cm3 and A = 352 cm2:
384 / 352 = 1.0909 cm.

`mrf analyze` and `mrf info` print some lines that the report does not contain, for example the
voxel-volume deviation line and the shape-factor comparison (see [cli.md](cli.md)).

**Grid provenance.** A collapsed "Grid provenance (stored, SI)" section; click it to open the
stored description of the grid as a table with one row per stored value, named by its key
path (for example `generation.estimate_passes[0].fill_check.mesh_volume_m3`), in SI units: the
generator name and version, the shape, spacing and origin, the number of inside cells, the
SHA-256 of the voxel mask, the requested spacing, how the thinnest wall was estimated (every
grid pass with its fill check), the voxels required across the wall, the voxel spacing that the
thin-section warning proposes and whether it was confirmed (`null` without a proposal), and the
grid warnings, whose messages name their own units.
Every number is the exact stored value, with its SI unit (`m`, `m3`, ...) from the suffix of
its key, or none for a count or a ratio; a number under a key without a known unit is shown
without one. It is there for checking and reproducing a result, not for reading line by line.

### Hot spots and feeding zones (analysis N)

Shown only for an analysis that stores feeding zones (schema 4); an analysis without them, for
example from a project migrated from schema 3, gets no such section. No step of the program stores
zones yet. Everything is read from the stored record and nothing is recomputed. The section is marked
as the **geometric method**: it works on the distance field alone, so corner overheating, cores and
chills are not modeled. The project
table then also has the row "Warnings of all hot spots and feeding zones" with their number, and the
note under the title leaves these results out of the list of what is missing.

"Warnings of the hot spots and zones" come first, in the same form as the analysis warnings. Then:

| Row | Meaning |
|---|---|
| Method | The hot spot method and its version. |
| Modulus method | The method of the zone moduli and its version. |
| Modulus note | Another version of the modulus method gave the zone moduli: an older one, with both versions, or a newer one, with the advice to update mrFOUNDRY. |
| Minimum prominence | The prominence threshold the hot spots were selected with (mm). |
| Largest sphere larger than the inscribed radius by up to | How much too small an inscribed radius below can be because of the voxel grid (mm), or "not known". |
| Feeding zones | Their number. |
| Zone label file | The file in the project with the zone of every voxel, or "none". |

One row per hot spot and zone follows: position, voxel indices, core centroid, inscribed radius and
prominence (mm), volume (cm3), modulus (mm), cooling and contact area (cm2), the shape factor k and
the number of warnings. k is a descriptor **for comparison only**, not a classification. A modulus with
"not for a riser: see the warnings" is not the one to size a riser from: the warnings give another one,
or say that the voxel grid gives none.

"Necks between zones" has one row per neck: its radius, by how much the true radius can be smaller or
larger because of the voxel grid (mm, or "not known"), and a note when the grid cannot tell whether the
zones are connected there. "Warnings of zone N" follow for each zone that has any.

The partition is our own method; the literature source is `TODO(source)`.

### Gating calculation

Shown only when you ask for it: with **File > Export report with gating calculation...** in the
desktop app or with `mrf report --gating FILE` (see [below](#a-gating-calculation-in-the-report)).
**Nothing of this section is stored in the project**: neither the inputs nor the results, the
warnings or the yield. The section says so, and that it comes from the open window of the app or from
an input file, with the name of the file.

![The gating calculation in the report of an invented project](images/report-gating-calculation.png)

A table under this text names what the calculation was made with:

| Row | Meaning |
| --- | --- |
| Calculation from | The open window of the app, or the input file with its name. |
| Calculated with model SHA-256 | The hash of the model file. It is always that of "Model import". |
| Calculated with length unit | The length unit the model was read in and its scale to meters. It is always that of "Model import". |
| Calculated with mold top | The direction the levels were measured along. The row says so when the project stores another direction or none. |
| Calculated with gate level from | Where the reference gate level comes from, for example the parting plane of the project when the input file gives no level. The row says so when the level is that of a parting plane that is set in the window but not saved. |

The rest is that of the page of [`mrf gating`](cli.md#mrf-gating): the warnings in full, the inputs
with their sources and validity ranges, the method, the heights and the effective head, the masses
with the **yield**, the ingate positions, the pour time, the choke and the areas, the velocities, the
filters, the limits of the model and the source keys. Without a pour time the reason replaces the
results that need one; the masses and the yield are still there. The warnings are those of the
calculation only: they are not counted under "Warnings in all analyses".

### Assumptions

A table of the assumptions the project itself records. Each line has four columns: what it
applies to, the assumption, its value and the **stored field** it is read from. Nothing is
computed and no assumption is added: a line comes from a stored field only, and a field that an
older project does not have reads `not recorded`.

- **Length unit of the model** (`casting_model.original_units`) and **where the unit comes from**
  (the stored `import` step: `reader`, `requested_unit`, `unit_assumed`, `warnings`). An STL file
  has no unit, so the line shows the unit the import was run with (`requested_unit`). When
  `mrf import` ran without `--unit`, the step has `unit_assumed` and the line starts with
  `mm, assumed`. A step without `unit_assumed` can come from an older program that did not record
  it, so for `mm` the line then names both possibilities: chosen (`--unit`, or in the app), or the
  millimeter default of `mrf import`.
  A STEP file declares its own unit;
  if the import recorded the warning `unit_unknown`, the file declared no length unit (millimeters
  were assumed, or the unit requested at import was used) or inconsistent units, and the line
  says so. If the user requested another unit
  and `unit_ignored` was recorded, the line says it was ignored. When the box "Import
  warnings" shows the warnings of a newer analysis, the line uses the same warnings and its field
  names that analysis. Without a stored import step, or
  for an unknown reader, the line reads `not recorded`.
- For every analysis: **Thinnest wall: given or estimated** (`thinnest_wall_source`, with
  `thinnest_wall_uncertainty_m` for an estimate; `no thinnest wall determined` when none was
  found; `estimated, not determined`, without an uncertainty, when the analysis table reads
  `not determined` because the grid does not resolve the whole solid),
  **Voxel spacing source** (`grid.generation.spacing_mode`: `explicit (given)` or
  `automatic`; `not recorded` for analyses stored without the grid generation record) and
  **Voxels required across the wall** (`min_voxels_across_wall`).

The assumptions of rules and methods are not listed yet; they come with the rules.

### Sources and validity ranges

A table with one row for every number that comes from a method: the analysis it belongs to, the
quantity (largest distance, thinnest wall and its uncertainty, solidification modulus), and
two separate notions:

- **Literature source**: an entry of `docs/theory/refs.bib` (source key), or
  `TODO(source): no source recorded` where there is none. `refs.bib` has no entries yet, so the
  largest distance, the solidification modulus and stored feeding zones show `TODO(source)`; a key is
  never invented.
- **Method and validation**: the method name and version, as stored in the record, so a
  measured method does not look like a missing citation.

The thinnest-wall estimate and its stated uncertainty are not literature: they are our own
numerical method. Their literature column says so (it is not `TODO(source)`) and points to the
`mrfoundry.mesh.resolution` module docstring, where the method and its stated uncertainty are
documented. A thinnest wall given by the user is an input, so it has no row; neither has one the
analysis table reads as `not determined`. Source keys are
looked up by quantity and a stable method identifier (name and version), not by the displayed
label.

When the report shows a [gating calculation](#gating-calculation), its source keys follow the table,
marked as not stored in the project. The validity ranges that its section shows are not stored
either; the next paragraph is about the stored analyses.

A validity range is shown only where one is stored, and the only stored ranges are those
attached to the warnings. Per-number source keys and validity ranges are planned for records
with schema 4 (M1). Volume, area, grid size, spacings and hashes are **measured from the stored
geometry and grid** and are not method results. Not covered yet: the required number of voxels
across the wall.

### Software and schema versions

| Row | Meaning |
| --- | --- |
| Project schema version | The schema version of the `.mrcast` file. |
| Report generator (mrf-report) | The version of the report generator; `unknown` when it cannot be read. |
| Build commit | The git commit of the build recorded in the project (with `(modified)` when tracked files had changes, `(modified state unknown)` when that could not be read; `unknown` when the commit could not be determined); `not recorded` for a project made before it was recorded. |
| App version (mrf-app) | The app version recorded in the project (`unknown` when it could not be determined); `not recorded` for a project made before it was recorded. |
| Tool: ... | One row for each tool version recorded in the project, sorted by name, for example `numpy`, `scipy`, `trimesh`, `edt` and the mrFOUNDRY packages. |
| Analysis N version | The name and version of analysis N. |

The tool versions are those recorded in the project when it was created and analyzed.

### Hashes

| Row | What it is |
| --- | --- |
| Project file (.mrcast) SHA-256 | The SHA-256 of the `.mrcast` file **as it is on disk when the report is written**. |
| Constants hash | The hash of the constants registry the results were computed with. It is **not recorded yet**; the report says "not recorded (no constants registry yet)". |
| File ... SHA-256 | One row per file stored inside the project (the model under `input/`, the files under `cad/`, the distance fields under `results/`), computed from the stored bytes. |

A SHA-256 is a 64-character fingerprint of a file's bytes: the same bytes always give the same
hash, and any change gives a different one.

The project hash identifies exactly the file the report describes. Saving the project, or running
another analysis, rewrites the file and changes the hash; a report written before that keeps the
old hash and no longer matches the file. Write the report again after the last change.

#### Verify a hash

Project file, in PowerShell:

```powershell
Get-FileHash -Algorithm SHA256 .\block.mrcast
```

or on Linux, macOS and Git Bash:

```bash
sha256sum block.mrcast
```

Compare the result (ignore upper and lower case) with "Project file (.mrcast) SHA-256" in the
report. For the example both give
`1982235d38f8163eeca38875da9dc1cb24fbf4feed580488fe2ef91f3daefcb4`.

A `.mrcast` file is a ZIP archive. To check a file inside it, extract it and hash it the same
way. For example the model, in PowerShell:

```powershell
Copy-Item .\block.mrcast .\block-copy.zip   # Windows PowerShell 5.1 only unpacks *.zip
Expand-Archive .\block-copy.zip -DestinationPath .\block-unpacked
Get-FileHash -Algorithm SHA256 .\block-unpacked\input\block.stl
```

The result must equal "Model file SHA-256" and "File input/block.stl SHA-256". In the example
it also equals the hash recorded for the source file in the `import` workflow step.

## A gating calculation in the report

The project report can show one gating calculation beside what the project stores:

- **From the window:** **File > Export report with gating calculation...** takes the result that the
  panel "Gating calculation" shows. See [Report](desktop-app.md#report) of the desktop app.
- **From a terminal:** `mrf report block.mrcast -o block.html --gating gating.toml` calculates with the
  input file of `mrf gating`. See [`mrf report`](cli.md#mrf-report).

For the same model, mold settings and inputs both give the same numbers. Only the rows that say where
the calculation and its gate level come from differ. Python code can do it too:

```python
from mrfoundry.report import ReportedGating, render_project_file

report = render_project_file(
    "block.mrcast",
    gating=ReportedGating(
        inputs=inputs,  # the GatingInputs of the calculation
        result=result,  # what calculate_gating returned for them
        input_file="gating.toml",  # None: the open window of the app
        mold_top=mold_top,  # the MoldOrientation it was calculated with
        gate_level_source="the input file",  # or the parting plane of the project
        model_sha256=imported.sha256,  # of the ImportResult it was calculated with
        model_length_unit=imported.source_unit,
        model_scale_to_m=imported.scale_to_m,
    ),
)
```

- Nothing of it is stored: the project file is only read, and a report made without `gating` later
  does not have the section.
- A calculation for another model is refused with a `ValueError`: when the SHA-256 differs from that
  of the model in the project, and when the length unit or its scale differs. The hash alone is not
  enough, because one STL file read in millimeters and in inches has one hash.
- Nothing is calculated again. `for_print=True` gives the variant for a PDF.
- Without `gating` the report is the same as before this option.

## Sheet of one solidification run

`mrfoundry.report.solidification_page.render_solidification_page` makes a separate HTML page of one
solidification simulation. **It is not part of the project report**, and the page says so: a project
does not store a solidification run. **Save sheet...** in the window of the
[solidification simulation](desktop-app.md#solidification-simulation) writes it right after a run. No
command writes it yet. Python code can make it too:

```python
from mrfoundry.report.solidification_page import render_solidification_page

page = render_solidification_page(
    inputs,  # the SolidificationInputs of the run
    run,  # the SolidificationRun it returned
    project_name="Block",
    build_commit=build_commit,
    app_version=app_version,
    model_source_file="Block no. 1.stl",  # its name before the import; None: not known
    model_unit_assumed=False,
    model_volume_m3=prepared.model_volume_m3,  # of the PreparedSolidification; None: not known
)
```

- It has the styles of the report, with no script and nothing from the network. `for_print=True`
  gives the variant for a PDF, with the exact SI values in the text.
- The result comes first, after the sentence that the results have not been compared with measured
  castings. It gives the number of warnings and says where they are: all of them follow the result
  in full, because those of a run with many bodies can fill pages.
- It shows every warning, the result (whether all metal was solid at the end, whether the run was
  stopped, the time of the last solid of each body, the last place to freeze, each riser that was
  solid before the casting), the size and the volume of the casting on the voxel grid with the
  volume of the model, the difference in percent and the volume that the run counts, the highest temperature of each thermocouple
  and the one at the end of the run, the size of the models of the other bodies, the inputs and the
  values of the materials with their sources, the grid, the time step, the assumptions of the model,
  the model file with its original name, SHA-256 and length unit, and the build.
- The path of the model file is the one inside the project, where the name can differ from that of
  the imported file. A run does not record the original name, so the caller passes it; without it
  the page says that it is not known. The solidification job of the app takes it from the import
  step of the project with the same path and SHA-256, and passes none when there is no such step or
  when several give different names.
- The output times are running text, also for a PDF. There the exact value follows a time only when
  the time shown is rounded.
- Nothing is simulated again. A run does not record the volume of the casting model, so the caller
  passes it; without it the page says that it is not known. Lengths are in millimeters, volumes in
  cm3, temperatures in degC and times in seconds, from one minute on also in minutes. The
  temperatures in the tables of a material stay in K.
- A value without a source reads `TODO(source)`. What is not known is named as not known, for example
  the last place to freeze when not all metal was solid, or the model file of a run that was made
  from a surface mesh.
- A run does not know the warnings of reading the models of the risers, chills and other bodies. Put
  them into `run.warnings` first, as `mrf solidify` does.
- Inputs that contradict the record of the run are refused. The surfaces of the bodies and the values
  of the materials are not compared: the page shows those that the run recorded, and the sizes of the
  models of the other bodies from the inputs.
- For a casting that is cut at a plane of symmetry, the page says that the size and the volumes
  are those of the part that was simulated.
- The page can name the foundry profile, the project and the bodies. Look at it before you pass it on.

## PDF (draft)

`mrf report block.mrcast -o block.pdf` (or `--format pdf`) renders the same report content to an
A4 PDF. This is a **draft**: Qt's `QTextDocument` lays it out (no new dependency), and it
understands only a small subset of HTML and CSS. The numbers and sections are the same as in the
HTML report; the look is plainer. Known limitations:

- The PDF is rendered from a print variant of the report (`render_html(..., for_print=True)`),
  not from the HTML file: the intro note says so, the exact stored SI value of every converted
  number is printed inline after it in full (for example the modulus of the example block,
  "10.9091 mm (0.010909090909089954 m)"), the grid provenance has a normal heading instead of
  `<details>`, and the tables use cell padding and a label column width that `QTextDocument`
  honors, so labels do not touch their values.
- The text and the tables start 15 mm from every edge of the page. The page number is in the
  bottom margin, at the right.
- A heading stays on the page of the text after it, and a table row that fits on one page is not cut
  by a page break: the program moves the heading or the row to the next page and leaves the rest of
  the page empty. Two things can still be cut: a row that is longer than a page (or that does not fit
  on one together with the heading above its table), and the red frame of the warnings, which is a
  box and not a row.
- `max-width` and `word-break` are ignored. The font is the one that the system gives for the
  font families of the report (`system-ui`, `sans-serif`), or else the default system font.
  Very long hashes and file names wrap at fixed points, not at a chosen one.
- The contextual alternates of the font (OpenType feature `calt`) are off. With them, a font such
  as Inter puts private-use characters into the text of the PDF, so that "SHA-256" or "(0.04 m)"
  cannot be searched or copied.
- The standard ligatures of the font (OpenType feature `liga`) are off too. With them, a font such
  as Lato or Carlito joins "ti" and "tt" into one glyph, which is a control character in the text
  of the PDF, so that "casting" or "gating" cannot be searched or copied. This also stops
  "fi" and "fl" from being joined on the page.
- The page background and the tooltips (`title`, `data-si`) of the HTML do not exist in a PDF;
  the inline SI values above replace them. The default HTML output is not affected.
- Colored boxes (the red warning block) and borders only partly follow the CSS of the HTML
  report. The warning block was checked on a project with an analysis warning
  (`test_report_pdf.py`): the PDF text contains the "Warnings (N)" heading, the code, the
  message and the stored values with their valid range. Visually, the heading is red and the
  block has the 3 px red frame of the HTML, drawn around the block. The light red background
  of the HTML is not drawn: Qt paints a background of a table or cell that is cut by a page
  break down to the foot of the page, over the margin and the page number, so the PDF has the
  frame only (a test renders the block across a page break and checks this).
- Needs a Qt platform with fonts: on Windows and macOS the normal one, on Linux the `offscreen`
  platform with fontconfig fonts. On Linux `mrf report` and `mrf gating --pdf` use no display,
  whatever `DISPLAY` and `WAYLAND_DISPLAY` say; a `QT_QPA_PLATFORM` that you set is used instead.
  With no fonts, `mrf report` fails instead of writing a PDF that shows boxes.

## Not yet

- **A finished PDF**: `mrf report -o report.pdf` writes a draft, see [PDF (draft)](#pdf-draft).
  The desktop app (File > Export report...) writes the same draft: HTML or PDF, chosen by the file
  type filter of the save dialog (or by the suffix you type).
- **Real source keys and validity ranges**: the sources table exists but `SOURCE_KEYS` is empty, so every
  literature source is still `TODO(source)` (the thinnest-wall rows are our own method and say so); keys come with the entries of `refs.bib`. A recorded **constants hash**: not
  yet; it comes with the constants registry.
- **Modulus of other regions than the whole casting**: only for stored feeding zones, see
  [Hot spots and feeding zones](#hot-spots-and-feeding-zones-analysis-n).
