# The solidification results file format

Reference for the file that holds the result of one solidification run, as implemented in `packages/mrf-solid/src/mrfoundry/solid/results_file.py`, **format version 4** (`RESULTS_FORMAT_VERSION`). If code and document disagree, the code wins. Terms are in [GLOSSARY.md](GLOSSARY.md); the method behind the numbers is ADR 0014.

```python
from mrfoundry.solid import load_solidification_result, save_solidification_result

save_solidification_result(result, "results.h5")
result = load_solidification_result("results.h5")
```

This saves what the solver knows. For a run of the [workflow](solidification-workflow.md) use `save_solidification_run`, which adds the warnings and the provenance of the workflow; `load_solidification_result` reads both files:

```python
from mrfoundry.workflow import save_solidification_run

save_solidification_run(run, "results.h5")
result = load_solidification_result("results.h5")
result.warnings  # all warnings of the run
result.workflow_provenance["pour_temperature"]["source_keys"]
```

Every field of `SolidificationResult` comes back unchanged, floats bit for bit, with NaN and an infinite step limit included. The only exception is a NaN inside a warning, which comes back as the standard NaN.

## 1. Container

An HDF5 file with all datasets in the root group and no other groups. It uses the HDF5 1.8 file format, whose structures carry checksums, so any program with HDF5 1.8 or newer can read it.

Attributes of the root group:

| Attribute | Type | Value |
|---|---|---|
| `format` | text of fixed length | `mrfoundry-solidification-results` |
| `format_version` | integer | `4` |

These two attributes keep their name, type and place in every later version, so an older mrFOUNDRY can always tell that a file is newer.

**Versions.** Version 4 added the name `bodies` to `workflow_provenance_json` and changed nothing else. Version 3 is still read: its `bodies` comes back as `None`, which means that the times of the bodies are not known.

Version 3 added the optional dataset `workflow_provenance_json` and changed nothing else. It needed a new number because the reader of version 2 refuses every dataset it does not know: it would have called such a file damaged, while now it says that the file is newer. Version 2 is still read; a file of version 2 that holds the new dataset is refused. New files always have version 4.

Version 1 had the arrays of the grid in the order `(nx, ny, nz)` and no attribute `axes`. No release wrote it, so there is no reader for it: loading such a file fails with a message that says to run the simulation again.

## 2. Arrays

Little-endian, SI units. `nx`, `ny` and `nz` are the numbers of cells along x, y and z, `n` the number of output states, `c` the number of virtual thermocouples and `s` the number of steps of the run.

| Dataset | Type | `units` | Shape | Content |
|---|---|---|---|---|
| `material_ids` | uint8 | `1` | `(nz, ny, nx)` | Material ID of each cell; 0 is outside the domain. |
| `origin_m` | float64 | `m` | `(3,)` | Minimum corner of cell `(0, 0, 0)`. |
| `spacing_m` | float64 | `m` | `(3,)` | Cell edges along x, y and z. |
| `output_time_s` | float64 | `s` | `(n,)` | Times of the output states, strictly increasing; the last one is the end of the run. |
| `temperature_k` | float64 | `K` | `(n, nz, ny, nx)` | Temperature at these times; NaN outside the domain, and only there. |
| `solid_fraction` | float64 | `1` | `(n, nz, ny, nx)` | Solid fraction by mass; NaN outside the metal, and only there. Missing for an alloy that has none. |
| `stored_heat_change_j` | float64 | `J` | `(n,)` | Change of the stored heat since time zero. |
| `outer_heat_j` | float64 | `J` | `(n,)` | Heat that entered through the outer faces since time zero. |
| `liquidus_time_s` | float64 | `s` | `(nz, ny, nx)` | When each metal cell began to freeze; NaN outside the metal and where it is not known. For an alloy that freezes at one temperature: when a millionth of its latent heat was gone. |
| `solidification_time_s` | float64 | `s` | `(nz, ny, nx)` | When each metal cell became fully solid; NaN outside the metal and where it is not known. |
| `thermocouple_time_s` | float64 | `s` | `(s + 1,)` | Time zero and the end of every step. Missing without thermocouples. |
| `thermocouple_temperature_k` | float64 | `K` | `(c, s + 1)` | One curve per thermocouple, in the order of `run_json`. Missing without thermocouples. |

**Cells.** The values of the arrays over the grid belong to whole cells. The center of cell `(i, j, k)` is at `origin_m + (i + 0.5, j + 0.5, k + 0.5) * spacing_m`.

**Order of the axes.** Five datasets are arrays over the cells of the grid: `material_ids`, `temperature_k`, `solid_fraction`, `liquidus_time_s` and `solidification_time_s`. In the file their last axis is x, so x varies fastest: the value of cell `(i, j, k)` at output `m` is `temperature_k[m, k, j, i]`. XDMF and VTK expect this order for a regular grid. They would show a file with x as the first axis as a mirrored casting, with x and z swapped and without any error. In memory the arrays of `SolidificationResult` stay `(nx, ny, nz)`; saving and loading turn them. Points and lengths (`origin_m`, `spacing_m`, `position_m`, `cell`) are always x, y, z.

These five datasets name their axes in the attribute `axes`, a text of fixed length: `z y x`, or `output z y x` for `temperature_k` and `solid_fraction`.

A dataset has no other attributes than the ones named here, and neither has the root group. Every dataset, the JSON documents included, has the attribute `sha256`: the SHA-256 of its bytes in C order, as 64 hexadecimal digits. HDF5 does not protect the data of a contiguous dataset, so without it a damaged field would load as other temperatures.

Each dataset is one contiguous block without compression. Which precision and which compression to use is an open question of ADR 0014; until it is settled the file takes the simplest storage that loses nothing. A run with `n` output states on `N` cells needs `(16 · n + 17) · N` bytes for the fields, or `(8 · n + 17) · N` without a solid fraction.

## 3. JSON documents

Scalar datasets with one text of fixed length, UTF-8, strict JSON: no `NaN` or `Infinity` literals, no number beyond the range of float64, and no name twice in one object. Types are exact: a number is never written as text (apart from the texts for non-finite numbers below), and `true` is not a number.

| Dataset | Content |
|---|---|
| `run_json` | Everything that is neither an array, a warning nor the provenance; see below. |
| `warnings_json` | A list of the warnings (`mrfoundry.core.validity.RuleWarning`), each with `code` (a value of `WarningCode` in the same module), `message`, `quantity`, `value` (or `null`) and `valid_range` (`null`, or `min`, `max` and `unit`). A non-finite number is the text `"Infinity"`, `"-Infinity"` or `"NaN"`. |
| `provenance_json` | `SolidificationResult.provenance`: the solver, the domain with its grid and the sand around the metal, the resolved materials, the initial and outer conditions and the settings of the run; see below. |
| `workflow_provenance_json` | `SolidificationResult.workflow_provenance`: what the workflow knew and the solver does not; see below. Missing in a file saved with `save_solidification_result` from a result of the solver. |

The names in `run_json`:

- `materials`: the material table, one object per material ID with `material_id`, `material` and `category` (`casting`, `riser`, `gating`, `chill`, `sleeve` or `sand`).
- `alignment`: `bounding_box` and `planes` (`name`, `axis`, `coordinate_m`, and `placement`: `voxel_faces` or `voxel_centers`, for a plane on a layer of cell faces or through a layer of cell centers).
- `thermocouples`: one object per curve with `name`, `position_m`, `cell`, `material` and `interpolated`. If `interpolated` is `true`, the temperature is interpolated between cell centers to `position_m` (within half a cell of a side of the box, where no center lies beyond the point, it is the value of the nearest centers); if it is `false`, a cell of another material or outside the domain is near and the curve is that of the whole cell.
- `time_step`: `time_step_s`, `limit_s` (a number, or the text `"Infinity"` when no heat can flow), `safety_factor`, `limiting_material` (or `null`) and `step_count`.
- `end_time_s`, `remelted_cells`, `assumptions` and `source_keys`.

The names in `domain` of `provenance_json` that say which grid and which mold the run had. Lists of three are in the order x, y, z:

- `shape`, `spacing_m` and `origin_m`: the number of cells, the voxel size that was used and the minimum corner.
- `generation`: how the domain was built. Every run of the workflow has it; a run of the solver on a `MaterialDomain` that was built in another way does not. Some of its names:
  - `sand_thickness_m`: the sand thickness that was asked for, as a pair (minimum side, maximum side) for each axis, also when one value was given for all sides.
  - `sand_cells`: the sand that was used, in whole cells, as the same pairs. Times `spacing_m` it is the thickness in the run.
  - `mold_above_open_top_m`: the height of the mold above the highest open top that was asked for, or `null`. If it is given, it replaces `sand_thickness_m` on that side, and `sand_cells` follows from it.
  - `max_cells`: the limit of the number of cells.
  - `metal_contents`: how much metal the voxels at the surface hold, as numbers for the whole run, since solver version 7. Missing when every metal voxel counted as full.
  - `bodies`, `open_tops` and `cut_faces`: what became of each body, of each open top and of each metal face on a side without sand, all with the name of the body.

The names in `workflow_provenance_json`, all of them required:

- `workflow`: `name` and `version` of the workflow.
- `model_sha256`: SHA-256 of the model file, the same as in the `.mrcast` project of the run. It is the link to the model and the project. `null` for a run from a surface mesh.
- `casting_surface_sha256`: SHA-256 of the surface of the casting: its vertices in m (float64), then its triangles (int64), both little-endian.
- `pour_temperature` and `mold_temperature`: `value_k`, `source_keys` (empty without a source) and `origin`: `caller` (the inputs of the run), `project_override` (a value set for the project), `profile` (the foundry profile) or `public` (the public data).
- `estimate`: `cells`, `metal_cells`, `memory_bytes`, `time_step_s`, `time_steps` and `limiting_material`, as estimated before the run. The last three can be `null`. The estimated duration is left out: it is measured on the machine, and two equal runs should give equal files.
- `bodies`: when each metal body froze, such as one of several risers: a list with one object per body, the casting first, or `null` when it is not known, because the result was loaded from a file of version 3. The names of an object:
  - `name` and `category` (`casting`, `riser` or `gating`) of the body.
  - `volume_m3`: volume of the metal in the cells that the body keeps. From workflow version 3 on, a cell at the surface holds only the metal that the model has there, unless `metal_contents` is `false`; before, every cell counted as full. A cell where bodies overlap counts only for the body that got it. `0` for a body without a cell.
  - `last_solidification_time_s`: when its last cell became fully solid; `null` when part of it was not solid at the end, or when it has no cell.
  - `unfinished_volume_m3`: volume of the metal in its cells that were not fully solid at the end.

**Warnings of a workflow run.** `save_solidification_run` writes all warnings of the run to `warnings_json`, in the order of `SolidificationRun.warnings`. A warning of the import has a code that is not a `WarningCode`. It gets the code `low_confidence`, and its own code goes into the quantity, for example `import.not_watertight`. If its message names the model file, the file says "the model file" instead.

## 4. Writing

- `save_solidification_result` first checks that the result is one the solver could have returned (section 5, last row but one). It raises `ValueError` if not, so whatever is saved can be loaded.
- The file is written to a temporary file `.<name>.*.tmp` in the same folder, synced and moved into place with `os.replace`. If anything fails, a full disk included, the temporary file is removed and an existing file stays as it was.
- Symbolic links, file mode and owner follow the rules of `.mrcast` files ([mrcast-format.md](mrcast-format.md), section 1). A device, a named pipe or a socket is never replaced (section 6 there).
- The same result gives the same bytes with the same version of the HDF5 library: no time stamp is stored.

## 5. Reading: how problems are reported

A file may come from anywhere, so everything it declares is checked before its data is read. The errors of the module derive from `ResultsFileError`.

| Situation | Exception |
|---|---|
| `max_uncompressed_bytes` is zero or negative | `ValueError` |
| `path` does not exist | `FileNotFoundError` |
| `path` is a directory | `IsADirectoryError` |
| The file cannot be opened, or the disk or network share fails while it is read | `OSError` that names `path` |
| Not a regular file (a named pipe, a device), not an HDF5 file, or an HDF5 file without the right `format` | `CorruptedResultsFileError` |
| `format_version` newer than the code knows; checked before anything but `format` | `NewerResultsVersionError` |
| `format_version` 1, or any other that the code does not know | `UnsupportedResultsVersionError` |
| A dataset is missing or unexpected, is a group or a soft or external link, or is not one contiguous block in this file (chunked, compressed, virtual, stored in another file) | `CorruptedResultsFileError` |
| Wrong data type, unit or axes, or an attribute that is missing or that the format does not have | `CorruptedResultsFileError` |
| All datasets together declare more than `max_uncompressed_bytes`, or a JSON document more than `MAX_JSON_BYTES` | `ResultsFileTooLargeError` with `size_bytes` and `limit_bytes` |
| The datasets declare more bytes than the file has | `CorruptedResultsFileError` |
| A shape does not match the grid, the number of outputs, thermocouples or steps | `CorruptedResultsFileError` |
| A checksum does not match, JSON is not strict or has a wrong type, an unknown name or a name twice, or the file is truncated | `CorruptedResultsFileError` |
| The values are not those of a run: NaN in the wrong cells, times not increasing, a solidification time without a liquidus time, a cell that is solid before it began to freeze or that froze before the start or after the end of the run, a material ID or a material that the table does not hold, a thermocouple outside the grid | `CorruptedResultsFileError` (`ValueError` when saving) |
| HDF5 cannot read its own structures | `CorruptedResultsFileError` |

A message names the first problem only and quotes at most a short piece of the file, however many problems there are.

Limits, both software safety limits and not physical constants:

- `DEFAULT_MAX_RESULTS_BYTES`, 8 GiB for all datasets. Everything that is read stays in memory, and a load needs memory for one more field while it turns the axes. It holds four output states with a solid fraction on the largest grid that `mrf-mesh` builds by default (1e8 cells). Pass `max_uncompressed_bytes` for more; saving has the same limit, so that a file which was saved also opens with the default. A file saved with a raised limit needs the raised limit to load as well.
- `MAX_JSON_BYTES`, 16 MiB per document, because parsed JSON can take tens of times the memory of its text. The documents grow with the materials, the thermocouples, the warnings and the requested output times (they are in the provenance): a run with a million irregular output times gives 18 MB and is refused when it is saved. This limit cannot be raised.

What the checks do not cover: whether the values are plausible (a temperature of 1e9 K or a solid fraction of 2 loads), whether the freezing times agree with the solid fraction of the output states, and whether the provenance and the times in `bodies` agree with the rest of the file. Both are returned as they are. An object of `bodies` is checked in itself only: its unfinished volume is not larger than its volume, and it has a time exactly when it has a volume and all of it is solid. Also, the structures of the file are parsed by the HDF5 library itself, so its own defects remain a risk for a file made to attack it. A SHA-256 finds damage; it does not prove who wrote the file.

## 6. Opening it in a viewer

`save_xdmf_description("results.h5")` writes `results.h5.xdmf` next to the results file: a small XML file (XDMF 2) with the grid, the times, the fields and their units, for viewers such as ParaView. It holds no field values and refers to the datasets of the results file.

- Open the `.xdmf` file in ParaView and choose **XDMF Reader** when it asks for a reader. The two readers called Xdmf3 leave out `temperature_k` and `solid_fraction`. ParaView 5.11.2 was tested.
- **Keep both files in one folder, do not rename them, and call the function again after the results file has been replaced.** Otherwise the viewer shows wrong values, often without an error: new temperatures in the wrong cells or at the old times, or random numbers if it does not find the results file.
- The name of the results file has to end with `.h5`. Before that it may have only the letters A to Z and a to z, digits, spaces and `_ . ( ) + -`, and may not start with a space. With some other names, such as one with Polish letters, viewers do not find the file, so the function refuses all others. The folder can have any name, but on Linux and macOS no backslash.
- Writing the description does not read the fields, and viewers do not check them. Only loading the file finds damage inside a field.
- The fields have the names of the datasets, so the unit is in the name; the description also gives it as `Information`. Lengths are in m, temperatures in K, times in s. NaN means that there is no value, as in the results file.
- mrFOUNDRY never reads the description: a missing or outdated one does not matter for loading.
- XDMF has its origin and spacing in the order z, y, x, unlike `origin_m` and `spacing_m`. A description written by hand has to give both reversed instead of referring to these two datasets; otherwise the casting is shown in the wrong place without any error.

## 7. Not in the file

- **Which body each cell belongs to.** `bodies` gives the time of each riser, but the fields do not say which cells are its own: risers of one material share a material ID.
- **The results of observers**, such as the regions of `LiquidRegions` and the fields of `Niyama`. The warnings and the provenance in the file still name them. The caller has to store the results.
- **The warnings and the provenance of the workflow, if the file was saved with `save_solidification_result(run.result, ...)`.** Such a file can look clean although the run said that its result is not reliable. Use `save_solidification_run`.
- The rest of `SolidificationRun`: the times of the regions, the wall-clock times, the estimated duration, and from its provenance:
  - the time of the run;
  - the tool versions, except those of `mrf-solid` and `mrf-mesh`, which are in `solver` and `domain.generator` of `provenance_json`;
  - the entry `profile` (id, revision and whether it is a draft), although source keys and warnings can name the profile and its revision, and a warning can say that it is a draft;
  - whether the materials come from the caller, the profile or the public data (`materials_from`);
  - the voxel size that was asked for, what set the voxel size, and the mold type;
  - the grid of the casting alone, from which the voxel size comes, with the thinnest wall, given or estimated, and its uncertainty. A warning can still mention the wall, and the grid of the run is in the file (section 3);
  - the limits of the time steps, the memory and the duration. The limit of the cells is in the file (section 3);
  - the source unit, the scale and the reader of the model file, and the rest of the record of its import, such as the number of triangles;
  - the hashes of the surfaces of the other bodies.
- The name of the project and the name and path of the model file. A file that is passed on should not give them away.
- How a `.mrcast` project refers to a results file is not defined yet.

**Names that are in the file.** The id of the foundry profile can be in the file, in source keys (`profile:<id>@...`) and in warnings, and it can name the foundry. It stays because it is the link to the source of a value. The names of the bodies are in every file of a workflow run: those of all bodies in `domain.generation` of `provenance_json` (`bodies`, `open_tops` and `cut_faces`), those of the metal bodies also in `bodies` of `workflow_provenance_json`, and they can be in warnings. The names of the thermocouples are in `run_json`. Before you pass a file on, look for all of these in `warnings`, `provenance`, `workflow_provenance` and `thermocouples` of the loaded result. The provenance also holds the materials of the run with every text of their entries, such as descriptions, notes and laboratories, and the inputs that section 3 names, such as the sand thickness.
