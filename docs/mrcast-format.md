# The `.mrcast` project file format

Reference for the `.mrcast` project file as implemented in `packages/mrf-project` (import name `mrfoundry.project`), **schema version 4** (`CURRENT_SCHEMA_VERSION` in `models.py`). Schema 4 is a draft that collects all Milestone 1 additions and is released once, at the end of Milestone 1 (section 5.1). Every statement below is taken from that package: `models.py`, `archive.py`, `migrations.py`, `feeding_zones.py`, `paths.py`, `errors.py` and the tests in `packages/mrf-project/tests`. Where the code does not say, this document says so. If code and document disagree, the code wins; `test_mrcast_format_doc.py` fails when a model name, a field name or the current schema version is missing here. Terms are in [GLOSSARY.md](GLOSSARY.md). Machine-readable JSON Schemas for `project.json` and `provenance.json` are in [schemas/](schemas/), generated from the models by `tools/export_project_schema.py`.

## 1. Container

A `.mrcast` file is a ZIP archive (`archive.py`, module docstring). Entries are deflate-compressed (`save_project`). The paths are defined in `paths.py`:

| Entry | Content | Written by `save_project` |
|---|---|---|
| `project.json` | The `Project` model (section 3), UTF-8 JSON, indented by 2 spaces, ending with a newline | always |
| `provenance.json` | The `Provenance` model (section 4); an empty `Provenance()` if the caller passes none | always |
| `input/...` | The imported casting model file | from the caller's `files` |
| `cad/...` | Solids, STEP files with the suffix `.step` or `.stp` (see below) | from the caller's `files` |
| `results/...` | Analysis results: a distance field (written by `mrf-workflow`) and the zone labels of a feeding-zone analysis (format defined in `mrf-project`, `feeding_zones.py`). `save_project` and `load_project` store only the bytes | from the caller's `files` |

`save_project` and `load_project` treat the files under `input/`, `cad/` and `results/` as opaque bytes; the zone label file is checked only when it is read with `read_zone_labels` (section 1.2). Their formats are set by the writers in other packages; see section 1.1 for `input/` and `results/`, and below for `cad/` (`mrf-cad`, `project_solids.py`, writes STEP). No entry other than those above is accepted on load (see section 6). The code does not define a file for a viewer state, thumbnails or similar.

The `cad/` folder (`CAD_DIR` in `paths.py`):

- A name is accepted by `validate_cad_file_name` (`paths.py`) if it is a safe archive path (section 6), names a file (no trailing `/`) and starts with `cad/`. `mrf-project` does not check the file format.
- `LoadedProject.cad_files` (`archive.py`) returns the entries under `cad/`, sorted by path.
- `mrf-cad` (`project_solids.py`) stores only files with the suffix `.step` or `.stp` (`STEP_SUFFIXES`). `add_cad_solid` writes the shape as STEP in millimeters (AP214 by default, or AP242); the shape is in meters. The format records no hash, so the only check on read is the ZIP CRC-32 (section 6).
- `casting_model_to_cad` stores the solid of a STEP casting model under `input/` as `cad/<model file name>`. A model that is not a closed solid is refused (`NotClosedSolidError`), so an open shell is not stored.
- `mrf import` of a STEP file calls `store_casting_solid` (`mrf-app`, `step_export.py`), which saves the project with the solid added. An STL import stores no solid.
- `mrf info` lists each `cad/` file with its size and SHA-256 (`cli.py`). The desktop report shows one "CAD solid" row per `cad/` file (`mrf-report`).

### 1.1 Content of `input/` and `results/` (written outside `mrf-project`)

**`input/`**: `mrf-workflow` writes one member, the imported casting model, stored unchanged (the original bytes of the file, not converted).

- Member name: `input/` plus the source file name, in which every run of characters outside `A-Za-z0-9._-` is replaced by `_` in stem and suffix, and leading/trailing `.` and `_` are stripped from the stem; an empty stem becomes `casting_model` (`mrf-workflow`, `model_import.py`: `_UNSAFE_FILE_NAME_CHARS` line 46, `_safe_file_name` line 231, use at line 174). It is the same path as `casting_model.path` and as `outputs` of the `import` provenance step (`model_import.py:174-187`).
- Source formats: `build_reader_registry` (used by the desktop app and `mrf`, `cli.py:68`) registers two readers: STL (`.stl`, `StlReader`, `mrf-geometry` `model_readers.py:171`) and STEP (`.step`, `.stp`, `StepReader`, `mrf-cad` `step_reader.py:68`), see `mrf-app` `model_readers.py:46-47`. The suffix of the stored name selects the reader on re-import (`model_import.py:214-217`, comment at line 235). The reader registry itself accepts other formats if a reader is registered (`model_readers.py:106-130`); `mrf-project` does not check the format.

**`results/`**: one file per stored analysis that was run with `store_field` (`distance_analysis.py:333-336`); an analysis without it has `results_file` null.

- Member name: `results/distance_field_NNN.npz`, `NNN` a three-digit counter starting at 001, the first name not yet in the archive (`next_results_file`, `distance_analysis.py:442-447`).
- Format: a NumPy `.npz` (a ZIP of `.npy` arrays, deflate-compressed, every entry dated 1980-01-01 and mode `0o644`, so the same input gives the same bytes; `_distance_field_npz`, `distance_analysis.py:450-466`). It is read with `numpy.load(..., allow_pickle=False)` (`read_distance_field`, `distance_analysis.py:391-400`). The arrays (`DISTANCE_FIELD_ARRAYS`, line 124; written at lines 453-458):

| Array | dtype | Unit | Shape | Content |
|---|---|---|---|---|
| `distance_m` | float32 | m | `(nx, ny, nz)`, the shape of the voxel grid, equal to `grid["shape"]` of the `AnalysisRecord` | Distance from each voxel inside the solid to the nearest voxel outside, 0 outside (`edt_field.py`, `DistanceField.values_m`). |
| `origin_m` | float64 | m | `(3,)` | Minimum corner of voxel `(0, 0, 0)`, in the model coordinates in meters (`voxel_grid.py:50-56`). |
| `spacing_m` | float64 | m | `(3,)` | Voxel edge lengths along x, y and z. |

- The material mask is not stored. `load_distance_field` (`distance_analysis.py:403-434`) rebuilds it as `distance_m > 0`, and refuses a file whose arrays are missing or whose `distance_m` is not 3-dimensional or does not match the recorded `grid["shape"]`.
- Which arrays other versions of an analysis may add is not defined; a loader reads only the three names above.

### 1.2 The zone label file of a feeding-zone analysis (schema 4)

Defined in `mrf-project`, `feeding_zones.py` (the only module of the package that imports NumPy; `mrfoundry.project` itself does not import it). Referenced by `results_file` of a `FeedingZonesRecord` (section 3.4.2); a record without a label file has it null.

- Member name: `results/feeding_zones_NNN.npz`, `NNN` a three-digit counter starting at 001, the first name not yet in the archive (`next_zone_labels_file`).
- Format: a NumPy `.npz` written like the distance field file (deflate, every entry dated 1980-01-01, mode `0o644`, host system Unix), so the same labels give the same bytes (`zone_labels_npz`). One array:

| Array | dtype | Unit | Shape | Content |
|---|---|---|---|---|
| `zones` | the smallest of uint8, uint16, uint32, uint64 that holds the number of zones (`zone_label_dtype`) | n/a | `(nx, ny, nz)`, equal to `grid["shape"]` of the `AnalysisRecord`, the shape of its distance field | 0 outside the solid, otherwise the `zone` of the feeding zone of the voxel (1 to the number of zones). |

- The smallest type is used because the whole archive is capped at `DEFAULT_MAX_UNCOMPRESSED_BYTES` (2 GiB uncompressed) and the float32 distance field already takes 4 bytes per voxel ([#236](https://github.com/mrapp-pl/mrfoundry/issues/236)).
- `zone_labels_npz` refuses an array that is not 3-dimensional or not of an integer type, and labels below 0 or above the number of zones.
- `read_zone_labels` reads the file with `numpy.load(..., allow_pickle=False)` and raises `CorruptedProjectError` when the file is missing or unreadable, has no `zones` array, its shape differs from `grid["shape"]` (or the grid records no shape), its type is not an unsigned integer, or a label exceeds the number of hot spots of the record. It returns a read-only array.
- `save_project` and `load_project` check only that the file referenced by `results_file` is in the archive (section 6), not its content.

Properties of `save_project` (`archive.py`):

- Entries are written in a fixed order: `project.json`, `provenance.json`, then the data files sorted by path.
- Every entry has the timestamp 1980-01-01 00:00:00 and permission bits `0o644`, so the output is byte-for-byte reproducible for the same input.
- **Atomic save:** the archive is written to a temporary file `.<name>.*.tmp` in the target directory and then moved with `os.replace`. An existing project is not left half-written; on any error the temporary file is removed.
- Data files may be present in `files` without being referenced from `project.json`; the code does not reject them.

## 2. Conventions

- All quantities are SI (`models.py` docstring). Unit-bearing field names carry the suffix `_m` (meters), `_m2` (square meters), `_m3` (cubic meters) or `_s` (seconds).
- Models forbid unknown fields (`extra="forbid"`) and are frozen. A file with an extra field fails validation on load and is reported as damaged (section 6).
- All models also reject `NaN` and infinity, so they round-trip through JSON. On load, the `NaN`, `Infinity` and `-Infinity` literals and numbers too large for a float (such as `1e999`) make the document invalid JSON (section 6).
- Timestamps are timezone-aware datetimes (`AwareDatetime`). They are always supplied by the caller; the package never reads the clock.
- Archive entry names (`paths.py`). `validate_member_name` rejects a name that:
  - is empty;
  - cannot be encoded as UTF-8 (a lone surrogate);
  - is longer than `MAX_MEMBER_NAME_BYTES` (65 535) bytes in UTF-8, because the ZIP header stores the name length in 16 bits;
  - uses a backslash `\` as path separator (`/` is the only separator);
  - is absolute: starts with `/` or with a drive letter such as `C:`;
  - contains a NUL character;
  - contains a colon anywhere, so a drive-relative path such as `input/D:evil.stl` and an NTFS alternate data stream such as `cad/a.step:stream` are rejected;
  - contains an ASCII control character (below `0x20`);
  - has an empty, `.` or `..` path component (a single trailing `/` of a directory entry is allowed);
  - has a component whose stem, the part before the first dot with trailing spaces removed, is a Windows reserved device name (`CON`, `PRN`, `AUX`, `NUL`, `COM1`-`COM9`, `LPT1`-`LPT9` and the superscript forms `COM¹`-`COM³`, `LPT¹`-`LPT³`), in any letter case and with or without an extension, e.g. `input/nul.stl` (`is_reserved_device_name`).
- `validate_member_names_distinct_case` rejects two different names in one archive that are equal after case folding (`str.casefold`), such as `input/A.stl` and `input/a.stl`: on a case-insensitive file system (Windows, the default macOS volume) they are the same file. Case folding is deliberately stricter than these file systems: it also folds `ß` to `ss`, so `input/Straße.stl` and `input/STRASSE.stl` are rejected too. Names that differ only in Unicode normalization (NFC or NFD) are not compared. Names that are exactly equal are reported as a duplicate entry instead (section 6).
- A data file name (`validate_data_file_name`) must in addition name a file (no trailing `/`) under `input/`, `cad/` or `results/`; a CAD file name (`validate_cad_file_name`) a file under `cad/` (section 1).

## 3. `project.json`: `Project`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `schema_version` | int, >= 0 | `CURRENT_SCHEMA_VERSION` (4) | Version of the project schema. The default applies to the model only; a file on disk must have it (see section 6). The JSON Schema requires it and allows 1 to `CURRENT_SCHEMA_VERSION`, the versions `load_project` accepts (older ones are migrated on load). |
| `name` | str, non-empty | required | Human-readable project name. |
| `units` | `"SI"` | `"SI"` | Internal unit system. Only `"SI"` is accepted. |
| `casting_model` | `CastingModelRef` or null | null | The imported casting model, if any. |
| `alloy_id` | str or null | null | Alloy identifier (placeholder until the alloy catalog, per the field description). |
| `created_at` | datetime with timezone | required | When the project was created. |
| `modified_at` | datetime with timezone | required | When the project was last modified. |
| `analyses` | list of `AnalysisRecord` | `[]` | Analyses run on the project, oldest first. |
| `remarks` | list of `CasterRemark` | `[]` | Remarks of the caster, oldest first. Added in schema 4; empty in migrated projects. |

The code does not check that `modified_at` is not earlier than `created_at`, nor that the analyses are in fact ordered by `created_at`.

### 3.0.1 `CasterRemark` (schema 4)

One free-text remark of the caster. The remarks are shown, escaped, in the "Remarks" section of the HTML report; the report does not compute anything from them.

| Field | Type | Meaning |
|---|---|---|
| `text` | str, non-empty, not blank | The remark. Stored as given (no trimming); any Unicode text. |
| `created_at` | datetime with timezone, UTC | When the remark was written. Supplied by the caller; must have a zero UTC offset. |

### 3.1 `CastingModelRef`

Reference to the imported casting model stored under `input/`.

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `path` | str | n/a | Archive path of the model file, e.g. `input/part.stl`. Must be a file under `input/`. |
| `original_units` | str, non-empty | n/a | Length unit the model was drawn in, e.g. `mm`. The code does not restrict the allowed values. |
| `scale_to_m` | float, > 0 | m per original unit | Factor that converts the original model units to meters. |
| `mold_orientation` | `MoldOrientation` or null | n/a | Chosen direction of the mold top in model coordinates; null if not set (workflow step 2, "Orientation"). Added in schema 3. |
| `parting_plane` | `PartingPlane` or null | n/a | Chosen flat parting plane, perpendicular to the mold-top direction; null if not set (workflow step 3, "Parting"). Added in schema 3. |

Validation: `parting_plane` may only be set together with `mold_orientation`, because its offset is measured along the mold-top direction. A model with a plane and no orientation is rejected.

### 3.2 `MoldOrientation`

How the casting model sits in the mold. One field:

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `up` | 3 floats `[x, y, z]` | dimensionless | Unit vector in model coordinates pointing to the mold top (against gravity while pouring). |

Validation: the vector must not be zero and its length must differ from 1 by at most `UNIT_LENGTH_TOLERANCE` (1e-9, a rounding tolerance, not a physical quantity). Any unit vector is accepted, not only axis-aligned ones. The axis-aligned directions are named by `MoldUpAxis` (`"+x"`, `"-x"`, `"+y"`, `"-y"`, `"+z"`, `"-z"`, with unit vectors in `AXIS_DIRECTIONS`); `MoldOrientation.axis` returns the name when `up` equals one of them exactly, otherwise `None`. The axis name is not stored in the file, only `up`.

### 3.3 `PartingPlane`

A flat parting plane (the MVP supports flat planes only). One field:

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `offset_m` | float | m | Signed distance from the model origin to the plane, along the mold-top direction. |

Per the class docstring, the plane holds the points `p` of the casting model for which `dot(up, p) == offset_m`, where `p` is in model coordinates in meters (the original coordinates times `scale_to_m`) and `up` is the unit vector of the model's `MoldOrientation`. The plane's normal is `up`. The code does not check `offset_m` against the extent of the model.

### 3.4 `AnalysisRecord`

Provenance of one analysis run. Records hold plain JSON values only; array results are separate files under `results/` (`models.py` docstring).

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `name` | str, non-empty | n/a | Analysis name, e.g. `mrfoundry.analysis...` (the description is abbreviated in the code). |
| `version` | str, non-empty | n/a | Version of the analysis. |
| `created_at` | datetime with timezone | n/a | When the analysis ran. Must be in UTC (offset zero). |
| `input_model` | `AnalysisInputRef` | n/a | The casting model analyzed. |
| `grid` | object (str to JSON value) | n/a | Provenance of the voxel grid (`mrfoundry.mesh` `to_provenance()`). Its inner structure is defined outside `mrf-project`. |
| `spacing_m` | 3 floats, each > 0 | m | Voxel edge lengths along x, y and z. |
| `max_distance_m` | float, >= 0 | m | Largest value of the distance field. |
| `thinnest_wall_m` | float or null | m | Thinnest-wall thickness used for the resolution check. |
| `thinnest_wall_source` | `"given"`, `"estimated"` or null | n/a | Whether the thinnest wall was given or estimated. |
| `thinnest_wall_uncertainty_m` | float >= 0 or null | m | Stated uncertainty (plus or minus) of an estimated thinnest wall; null for a given wall, for an estimate of fewer than four voxels (no uncertainty is stated), and in analyses stored before it was recorded. |
| `voxels_across_thinnest_wall` | float or null | voxels | Thinnest wall over the largest voxel edge. |
| `min_voxels_across_wall` | float, > 0 | voxels | Voxels required across the thinnest wall. |
| `timings_s` | object (str to float >= 0) | s | Wall-clock time of each stage. Default empty. |
| `warnings` | list of `AnalysisWarning` | n/a | Warnings of the analysis (AGENTS.md rule 11). Default empty. |
| `results_file` | str or null | n/a | Archive path of the results file, which must be a file under `results/`. |
| `modulus` | `ModulusRecord` or null | n/a | Solidification modulus of the whole casting; null in analyses stored before it was computed. |
| `feeding_zones` | `FeedingZonesRecord` or null | n/a | Hot spots and feeding zones found in the distance field; null if not computed and in analyses stored before schema 4. Added in schema 4. |

The code does not state the relation between the optional wall fields (for example whether `thinnest_wall_source` is always set when `thinnest_wall_m` is); no such check exists.

### 3.4.1 `ModulusRecord`

Solidification modulus `M = V/A` of a region of the voxel grid (ADR 0005). In M0 the region is the whole casting.

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `method` | str, non-empty | n/a | Name of the modulus method. |
| `version` | str, non-empty | n/a | Version of the modulus method. |
| `region` | `"whole_casting"` | n/a | The region the modulus is computed for. Default `"whole_casting"`. |
| `modulus_m` | float, > 0, or null | m | `V/A`; null when the region has no voxel or no cooling surface. |
| `volume_m3` | float, >= 0 | m^3 | Voxel volume of the region. |
| `cooling_area_m2` | float, >= 0 | m^2 | Area of the casting surface attributed to the region. |
| `contact_area_m2` | float, >= 0 | m^2 | Contact area with neighboring regions (not cooling). Default 0. |
| `unattributed_area_m2` | float, >= 0 | m^2 | Casting surface area with no region voxel near it. Default 0. |
| `reference_volume_m3` | float, > 0, or null | m^3 | Volume enclosed by the surface mesh, for the check. |

### 3.4.2 `FeedingZonesRecord` (schema 4)

Hot spots, feeding zones and the necks between them, found in the distance field of the analysis (ADR 0011, proposed). Filled from `FeedingZoneAnalysis` of `mrfoundry.workflow.hot_spots`. Only scalars are stored here; the voxel labels of the zones are the file in `results_file` (section 1.2).

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `method` | str, non-empty | n/a | Name of the hot spot method (`HOT_SPOT_METHOD` of `mrfoundry.analysis.hot_spots`). |
| `version` | str, non-empty | n/a | Version of the hot spot method (`HOT_SPOT_METHOD_VERSION`). |
| `min_prominence_m` | float, >= 0 | m | Prominence threshold the hot spots were selected with. |
| `hot_spots` | list of `HotSpotRecord` | n/a | One entry per zone, in the order of the zone labels. Default empty. |
| `connections` | list of `ZoneConnectionRecord` | n/a | Necks between touching zones, sorted by their labels. Default empty. |
| `warnings` | list of `AnalysisWarning` | n/a | All warnings of the hot spots and the zones (rule 11). Default empty. |
| `results_file` | str or null | n/a | Archive path of the zone label file; must be a file under `results/`. Null if no labels were stored. |

Validation: the `zone` of the hot spots must be 1, 2, ... in list order (so the number of zones is the length of `hot_spots`), and every connection must refer to zones of the list. The code does not check that the connections are sorted, nor the order of the inscribed radii.

### 3.4.3 `HotSpotRecord`

One hot spot and its feeding zone. The names follow `FeedingZone` of `mrfoundry.workflow.hot_spots`; `peak_index` and `core_centroid_m` come from `HotSpot` of `mrfoundry.analysis.hot_spots`. Voxel indices refer to the grid of the analysis (`grid`).

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `zone` | int, >= 1 | n/a | Label of the feeding zone (1, 2, ... in the order of decreasing inscribed radius); the value of its voxels in the zone label file. |
| `position_m` | 3 floats | m | Reported position of the hot spot: center of the core voxel nearest to the core centroid, in model coordinates. |
| `index` | 3 ints, each >= 0 | voxels | Voxel index of `position_m`. |
| `peak_index` | 3 ints, each >= 0 | voxels | Voxel index of the highest voxel of the zone. |
| `core_centroid_m` | 3 floats | m | Centroid of the core voxel centers (it can lie outside the core when the core is curved). |
| `inscribed_radius_m` | float, > 0 | m | Distance field at the peak: radius of the largest inscribed sphere. |
| `prominence_m` | float, >= 0, or null | m | Prominence of the hot spot; null for the highest hot spot of a connected body. |
| `volume_m3` | float, >= 0 | m^3 | Voxel volume of the feeding zone. |
| `modulus_m` | float, > 0, or null | m | Modulus `V/A` of the zone; null when it is undefined (a warning says why). |
| `cooling_area_m2` | float, >= 0 | m^2 | Casting surface attributed to the zone. |
| `contact_area_m2` | float, >= 0 | m^2 | Area of the sections shared with neighboring zones (not cooling). Default 0. |
| `shape_factor` | float, > 0, or null | 1 | `inscribed_radius_m / modulus_m`, a descriptor for comparison only, not a classification; null without a modulus. |
| `warnings` | list of `AnalysisWarning` | n/a | Warnings of the hot spot, of the zone modulus and of the voxel volume. Default empty. |

### 3.4.4 `ZoneConnectionRecord`

A neck between two touching feeding zones (`ZoneConnection` of `mrfoundry.analysis.hot_spots`).

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `zone_a` | int, >= 1 | n/a | The zone with the smaller label. |
| `zone_b` | int, >= 1 | n/a | The zone with the larger label; must be greater than `zone_a`. |
| `neck_radius_m` | float, >= 0 | m | Highest pass between the zones: the largest `min(d_u, d_v)` over neighboring voxels `u` in one zone and `v` in the other. |

### 3.5 `AnalysisInputRef`

The casting model an analysis ran on.

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `path` | str | n/a | Archive path of the model file; must be a file under `input/`. |
| `sha256` | str, 64 lowercase hex digits | n/a | SHA-256 of the model file. |
| `source_unit` | str, non-empty | n/a | Length unit the model was read in. |
| `scale_to_m` | float, > 0 | m per source unit | Length of one source unit in meters. |

The code does not verify the hash against the file, nor that `path` is still present in the archive or equals `casting_model.path`.

### 3.6 `AnalysisWarning`

A warning of an analysis, with the values it refers to. An open end of the validity range is stored as null.

| Field | Type | Unit | Meaning |
|---|---|---|---|
| `code` | str, non-empty | n/a | Machine-readable warning code. |
| `message` | str, non-empty | n/a | Human-readable explanation. |
| `quantity` | str or null | n/a | Name of the checked quantity. |
| `value` | float or null | SI, see `unit` | Value of the quantity. |
| `valid_min` | float or null | SI, see `unit` | Lower end of the valid range. |
| `valid_max` | float or null | SI, see `unit` | Upper end of the valid range. |
| `unit` | str or null | n/a | SI unit of the value and the range. |

## 4. `provenance.json`: `Provenance`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `tool_versions` | object (str to str) | `{}` | Versions of the tools used, by tool name. |
| `constants_hash` | str or null | null | Hash of the constants registry (placeholder until the registry exists, per the field description). |
| `steps` | list of `ProvenanceStep` | `[]` | Workflow steps, in the order they ran. |

### 4.1 `ProvenanceStep`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `name` | str, non-empty | required | Step name, e.g. `import`. |
| `timestamp` | datetime with timezone | required | When the step ran. |
| `parameters` | object (str to str, int, float, bool or null) | `{}` | Scalar parameters the step was called with. |
| `outputs` | list of str | `[]` | Archive paths the step produced. |

The code does not validate that `outputs` are existing archive paths.

## 5. Schema versions and migrations

`migrations.py` keeps a `MigrationRegistry` keyed by the version a migration starts from. `DEFAULT_MIGRATIONS` is used by `load_project`. Each migration upgrades the raw JSON by exactly one version; `MigrationRegistry.migrate` chains them, works on a deep copy (the input is not modified) and sets `schema_version` after every step.

| Version | What changed | Migration |
|---|---|---|
| 1 | First released schema. | none |
| 2 | Adds the `analyses` list to `project.json`. | `migrate_v1_to_v2`: `setdefault("analyses", [])`. Nothing else changes. |
| 3 | Adds `mold_orientation` and `parting_plane` to `casting_model`. | `migrate_v2_to_v3`: if `casting_model` is an object, sets both to `null` unless already present; if there is no model, nothing changes. |
| 4 (draft, Milestone 1) | Adds `feeding_zones` to every `AnalysisRecord` (and the zone label file, section 1.2), and `remarks` to `project.json`. | `migrate_v3_to_v4`: sets `remarks` to `[]` unless already present; for every analysis that is an object, sets `feeding_zones` to `null` unless already present; nothing else changes. |

`provenance.json` is untouched by all migrations. The code does not say which schema version introduced the `results/` directory, and the exact set of version 1 fields is not recorded beyond what the models and tests imply.

Migration is applied in memory on load. `load_project` does not write the file back; `save_project` accepts only projects whose `schema_version` equals `CURRENT_SCHEMA_VERSION`, so saving after loading writes the current version.

### 5.1 Schema versions and planned changes

- Schema 3 is the version on `main` until schema 4 is merged. It is one v2-to-v3 migration that adds `mold_orientation` (PR #80) and `parting_plane` (PR #59).
- Schema 4 (this document) is a draft on the branch `feat/project-schema-4`, merged once at the end of the Milestone 1 sprint ([#236](https://github.com/mrapp-pl/mrfoundry/issues/236)). It contains all Milestone 1 additions in one bump. So far: hot spots and feeding zones (`FeedingZonesRecord`, section 3.4.2, and the zone label file, section 1.2). Still to be added to the same bump: feeding routes and riser sizes (ADR 0012), with their source keys or "no source: low confidence"; per-number `source_keys` and `valid_range` (#134); and later a material reference under ADR 0010.
- From then on, there is at most one schema version bump per milestone.
- A schema version is frozen from the first release that writes it.

The agreement is recorded in [this comment on PR #80](https://github.com/mrapp-pl/mrfoundry/pull/80#issuecomment-7465218592). Until schema 4 is released, `CURRENT_SCHEMA_VERSION` in `models.py` is the authoritative version.

## 6. Reading: how problems are reported

All errors derive from `ProjectFileError` (`errors.py`). `load_project` (`archive.py`) reports:

| Situation | Exception |
|---|---|
| `path` does not exist | `FileNotFoundError` |
| Not a ZIP archive, or an entry cannot be read (CRC or decompression error) | `CorruptedProjectError` |
| Encrypted entry; duplicate entry name; entry outside `project.json`, `provenance.json`, `input/`, `cad/`, `results/`, checked only when the schema version is one this release understands (a newer version is reported first, see the row below) | `CorruptedProjectError` |
| `project.json` or `provenance.json` missing, not UTF-8, not valid JSON (including the `NaN`, `Infinity` and `-Infinity` literals and numbers too large for a float, even in a file of a newer schema version), or not a JSON object | `CorruptedProjectError` |
| `schema_version` missing, not an integer (booleans included) or negative | `CorruptedProjectError` |
| **Newer** `schema_version` than `CURRENT_SCHEMA_VERSION`; the message asks to update mrFOUNDRY | `UnsupportedSchemaVersionError` |
| **Older** version: migrated in memory (section 5); a version with no registered migration step cannot be opened | `UnsupportedSchemaVersionError` (only when a step is missing) |
| JSON does not match the models (wrong type, unknown field, failed validation, e.g. a parting plane without orientation) | `CorruptedProjectError` with the pydantic message |
| `casting_model.path`, a `results_file` of a stored analysis, or the `results_file` of its `feeding_zones`, is not in the archive | `CorruptedProjectError` |
| Entry name that could escape the project or is unsafe to extract: any name rule of section 2 (empty name, not UTF-8, over 65 535 bytes, backslash, absolute, NUL, colon, control character, empty, `.` or `..` component, Windows reserved device name) | `UnsafeArchiveError` |
| Two entry names that differ only in letter case (equal after `str.casefold`), checked before the size limit and before any entry is read | `UnsafeArchiveError` |
| Total uncompressed size over `max_uncompressed_bytes` (default `DEFAULT_MAX_UNCOMPRESSED_BYTES`, 2 GiB, a software safety limit against ZIP bombs), checked on declared sizes and again while reading | `ArchiveTooLargeError` |

The archive is read fully into memory and never extracted to disk by this module. The result is a `LoadedProject` with `project`, `provenance` and `files` (a mapping from archive path to bytes, for entries under `input/`, `cad/` and `results/`).

`save_project` raises `ValueError` for a non-current `schema_version`, a file path outside the data directories, or a missing casting model or results file; `UnsafeArchiveError` for unsafe names (section 2) and for two file paths in `files` that differ only in letter case, both checked before the temporary file is created; `ArchiveTooLargeError` for content over the limit.

## 7. Unclear or unspecified in the code

- File formats under `input/`, `cad/` and `results/` are not checked by `mrf-project`; the writers' formats are in section 1.1 and the `cad/` list above (`results/` holds the distance-field `.npz` of `mrf-workflow` and the zone label `.npz` of section 1.2, which `read_zone_labels` checks when it reads it; other result kinds are not defined in the code).
- Content of `AnalysisRecord.grid` (defined by `mrfoundry.mesh`) and valid values of `name`, `alloy_id`, `original_units`, `source_unit`.
- Cross-checks the code does not perform: hash against file, `modified_at` against `created_at`, `offset_m` against the model extent, consistency between the optional thinnest-wall fields, the zone label file against the distance field (only the shape is compared, through `grid["shape"]`), hot spot positions and indices against the grid.
