# Foundry profile format

> Status: describes the code on `main` (`packages/mrf-core/src/mrfoundry/core/profile.py`, `profile_check.py`, and the `mrf profile` command in `packages/mrf-app/src/mrfoundry/app/cli_profile.py`). The decisions behind it are ADR 0016 (gating system calculation) and ADR 0017 (foundry profile). This page documents only what the code does. Fictitious example profiles are in `tests/fixtures/profiles/` (every value there is made up; real profiles never go into this repository).

A foundry profile is a directory that the caller passes explicitly (`load_profile`, `profile.py`). It is never found on a search path.

## Directory layout

Module docstring, `profile.py`; the file names are `MANIFEST_FILE`, `REFS_FILE` and `MATERIALS_DIR` (`profile.py`).

- `profile.toml`: the manifest.
- `refs.bib`: optional, the profile's own references. One that is there but cannot be read (a directory, not valid UTF-8, ...) or holds an entry that is never closed (which would hide every entry after it) fails to load with the same message the checkers report (`read_profile_refs`, `profile.py`).
- `materials/*.toml`: the ADR 0010 material layer, loaded by `mrfoundry.core.materials` on top of the public one. [Material files](#material-files) says what to write in them.
- The section directories below, each holding `*.toml` data files directly in it.

Every TOML file of a profile (`profile.toml`, the section files and `materials/*.toml`) must be UTF-8 without a byte order mark, as TOML requires. A file that is not valid UTF-8 or starts with a byte order mark fails to load with a message that says so, and the checkers report it once and go on with the other files (`read_toml_text`, `tomlfile.py`). A named pipe or another entry that is not a regular file is never opened, since reading it could wait forever: it fails to load as `not a regular file`. An integer with more digits than Python converts and a file name that is not valid UTF-8 (which has no content hash) are errors that name the file, too.

A `*.toml` file anywhere else (or with a non-lowercase suffix, or named just `.toml`) is an error, never skipped, also in a section directory or `catalogs/` that is a symbolic link (any other linked directory is not searched); `materials/` is checked by the materials loader instead (`unexpected_profile_paths`, `profile.py`; `load_profile`, `profile.py`). A directory of the profile, at any depth, that cannot be listed (for example without access to it) is an error that names it, since a file in it could be missed (`walk_directory` in `path_checks.py`).

## Sections

`SECTIONS` (`profile.py`) names the data directories and what each may hold:

| Section | Arrays | Record kinds |
|---|---|---|
| `process` | `parameters`, `presets`, `records`, `tables` | `ladle`, `basin`, `mold`, `pour_time_method` |
| `measurements` | `records` | `pour` |
| `catalogs/sleeves` | `records` | `sleeve` |
| `catalogs/filters` | `records` | `filter` |
| `catalogs/chills` | `records` | `chill` |
| `protected` | `tables`, `graded_tables` | none |

An array or record kind in the wrong section fails to load (`read_profile_file`, `profile.py`). A data file needs at least one entry (`ProfileFile`, `profile.py`). Entry ids are unique across the profile (`load_profile`, `profile.py`).

## Manifest (`profile.toml`)

`Manifest`, `profile.py`. Fields: `id`, `name`, `schema_version`, `revision` (at least 1), `status`, `date`, `authors` (at least one), `content_hash`, `changelog`.

- `schema_version`: only the values in `PROFILE_SCHEMA_VERSIONS` (`profile.py`) are accepted; today that is `1`.
- `status`: `draft` or `released` (`ProfileStatus`, `profile.py`). Every parameter, preset and table value resolved with a draft profile carries a `low_confidence` warning (`Profile.is_draft`, `profile.py`; `ProfileResolver._draft_warnings`, `profile.py`).
- A `released` manifest needs `content_hash`, and the changelog entry of the current `revision` must record the same hash (`Manifest._check_manifest`, `profile.py`). `load_profile` also rejects a released profile whose content no longer matches the hash.
- `changelog` entries have `revision`, `date`, `author`, `summary` and an optional `content_hash` (`ChangelogEntry`, `profile.py`). A changelog revision may not exceed the profile revision or repeat.
- The content hash is SHA-256 over the canonical form of the manifest (without `content_hash`, `status`, `changelog`), `refs.bib`, all section files and `materials/*.toml` (`profile_content_hash`, `profile.py`). Formatting does not change it. In `refs.bib`, a `%` line inside an entry is part of the hash, while a `%` line outside entries is not (`canonical_bibtex`, `profile.py`).

## Entry kinds and origin

Entries are `[[parameters]]`, `[[presets]]`, `[[records]]` and `[[tables]]`. Every entry has `description`, `confidence`, `origin` and optionally `source` (a table `{ bibtex_key, page }`, `SourceRef` in `constants.py`, or the string `"TODO(source)"`), plus the metadata its origin requires (`_Entry`, `profile.py`).

The enum of origins is `Origin` (`materials.py`). The origins a profile entry may have are `PROFILE_ORIGINS` (`profile.py`):

- `foundry_measurement`
- `literature`
- `default`
- `foundry_calibration` (parameters only, `_Entry._check_provenance`, `profile.py`)
- `vendor_document`
- `foundry_practice`

`lab_measurement` and `calphad` describe material properties and belong in `materials/`; a profile entry with them is rejected (`_Entry._check_provenance`, `profile.py`).

Required metadata per origin is `REQUIRED_METADATA` (`materials.py`), checked by `missing_metadata` (`materials.py`) when an entry is validated. Confidence may not exceed the origin's ceiling (`CONFIDENCE_CEILINGS`, `materials.py`). For the profile origins:

| Origin | Required metadata | Highest `confidence` |
|---|---|---|
| `foundry_measurement` | `method`, `instrument`, `date`, `sample_reference` | `high` |
| `literature` | `source` | `high` |
| `default` | `source`, `reason` | `low` |
| `foundry_calibration` | `method`, `date`, `author`, `dataset`, `sample_count`, `spread`, `input_domain`, `pour_time_definition` | `medium` |
| `vendor_document` | `manufacturer`, `document_title`, `source`, and `document_version` or `date` | `medium` |
| `foundry_practice` | `author`, `date`, `reason` | `medium` |

- `source = "TODO(source)"` counts as given here; the checker then fails unless `--allow-todo` is given. A `page` that contains `TODO(source)` is refused on load, also with `--allow-todo` (`SourceRef`, `constants.py`): a source without a known page is `source = "TODO(source)"`.
- `sample_count` is at least 2. `dataset`, `sample_count` and `spread` are accepted only with `foundry_calibration` (`Parameter._check_parameter`, `profile.py`).
- The checker requires the `bibtex_key` of a `vendor_document` entry's `source` to be in the profile's own `refs.bib`, not the public one (`_check_entries`, `profile_check.py`).

An entry whose `source` is still `TODO(source)`, or that has low confidence or origin `default`, makes results carry `missing_source` or `low_confidence` warnings (`_Entry.provenance_warnings`, `profile.py`).

Entry specifics (all in `profile.py`):

- `Parameter` (`profile.py`): `id`, optional `entry_id`, `value`, `unit`, `valid_range`, `applies_to`, `input_domain`, and the `foundry_calibration` fields above. A parameter in `s/kg^0.5` needs `mass_basis` (`casting` or `gross_poured`). The unit must be written exactly so: another spelling of it in s and kg (`s*kg^-0.5`) is refused in a parameter and in a project override. An equal unit in other symbols (`1/(Hz*kg^0.5)`) is not recognized as s. A parameter with `mass_range_kg` in `applies_to` or `mass_kg` in `input_domain`, and a preset or table with `mass_range_kg`, states `mass_basis` too, which the resolver checks against the query's like that of s. One without it (written before this was required, like the fixture profiles at revision 2) still loads, and each value resolved from it carries an `out_of_range` warning that names it. The `mass_basis` of `loss_coefficient` (mu) is `gross_poured`; one with a mass key that states none is checked as `gross_poured`. Only mu may state `effective_head_method`, see [Effective-head method of mu](#effective-head-method-of-mu).
- `Preset` (`profile.py`): `ratio = [sprue_bottom, runner, ingate]` and `system_type`; the choke of the ratio must agree with the system type, and an unpressurized ratio needs runner and ingate numbers both larger than the sprue bottom (so `[1, 1, 1]` can only be naturally pressurized); no `system` key in its `applies_to`.
- Records (`Record` in `profile.py`): `ladle`, `basin`, `mold`, `pour_time_method`, `pour`, `sleeve`, `filter`, `chill`, with closed, unit-suffixed fields.
- `ProfileTable` (`profile.py`): piecewise-linear `x` and `y`, `x_quantity` one of `INPUT_QUANTITIES` (`profile.py`: `mass_kg`, `h_eff_m`, `pouring_temperature_k`); never extrapolated. A table that `pour_time_method` records name as their `table` is a mass-time chart, valid only with one of those records as `pour_time_definition` and with that record's `mass_basis`: a mismatch is a `ProfileResolutionError`, a value not given an `out_of_range` warning, like the coefficient s (`ProfileResolver._chart_basis_warnings`, `profile.py`).
- `GradedTable` (`profile.py`), only in `protected/` as `[[graded_tables]]`: `id`, `unit` and `rows`, each row `{ grade, dimension_min_m, dimension_max_m, value }` (`GradedRow`, `profile.py`). A row holds the dimensions in `[dimension_min_m, dimension_max_m)`; `dimension_max_m` may be `inf`. Rows of one grade may not overlap, and a gap between them is allowed. The id is unique, with no `applies_to`. `ProfileResolver.graded_value` (`profile.py`) looks up the value of a grade at a dimension in m; it is never interpolated or extrapolated: an unknown grade or a dimension outside every row of its grade is a `ProfileResolutionError`. The value carries the table's provenance warnings and, for a draft, `low_confidence`.

## Material files

One file in `materials/` describes one material (`Material`, `materials.py`). `mrf solidify` needs at least three: the alloy, the sand, and the contact between them. The full format, with every property, is in [data/materials/README.md](../data/materials/README.md); a profile's `materials/` is the user layer described there. This section lists what the simulation needs.

**Every file** starts with these fields, above the first `[[properties]]` or `[[tables]]`:

- `id`: lowercase letters, digits and `_`, starting with a letter. **The file name is the id with `.toml`** (`material_file_name`, `materials.py`), and the id is what `mrf set-alloy --alloy` and the input file of `mrf solidify` take.
- `kind`: `alloy`, `mold` or `interface` (`MaterialKind`, `materials.py`). Sand, chills, sleeves and cores are all of the kind `mold`.
- `description`: free text.
- For an `alloy` also `family` (`cast_steel`, `gray_iron`, `ductile_iron`, `aluminum` or `other`) and `thermal_model` (`cp_latent` or `enthalpy`, see below).
- For an `interface` also `alloy_id` and `mold_id`, the ids of the two materials that touch.

**What `mrf solidify` needs of each kind.** Units must be written exactly as here (`PROPERTY_CATALOG`, `materials.py`), so convert first: °C + 273.15 gives K, and g/cm³ and kJ/kg times 1000 give kg/m³ and J/kg.

| Kind | `property` | Unit | Form | Needed |
|---|---|---|---|---|
| `alloy`, `mold` | `density_solid_kg_per_m3` | `kg/m3` | value, with `at_temperature_k` | always |
| `alloy`, `mold` | `thermal_conductivity_w_per_m_k` | `W/(m*K)` | table | always |
| `alloy`, `mold` | `specific_heat_j_per_kg_k` | `J/(kg*K)` | table | always, except for an alloy with `enthalpy` |
| `alloy` | `latent_heat_j_per_kg` | `J/kg` | value | with `cp_latent` |
| `alloy` | `melting_temperature_k` | `K` | value | with `cp_latent`, for an alloy that freezes at one temperature |
| `alloy` | `solid_fraction` | `1` | table, with `basis = "mass"` or `"volume"` | with `cp_latent`, for an alloy with a freezing range |
| `alloy` | `density_liquid_kg_per_m3` | `kg/m3` | value, with `at_temperature_k` | with a `solid_fraction` whose `basis` is `"volume"` |
| `alloy` | `enthalpy_j_per_kg` | `J/kg` | table | with `enthalpy` |
| `alloy` | `liquidus_temperature_k`, `solidus_temperature_k` | `K` | value | with `enthalpy`; optional with `cp_latent` |
| `mold` | `moisture_mass_fraction` | `1` | value | optional; without the value 0 for the sand, the run warns that evaporating moisture is not modeled |
| `interface` | `heat_transfer_coefficient_w_per_m2_k` | `W/(m2*K)` | value; the format also takes a table, but the simulation refuses it | for every mold material that touches the metal, exactly one file |

**Every entry** has `property`, `unit`, `description`, `confidence` and `origin`, and the metadata that its origin requires (`REQUIRED_METADATA`, `materials.py`).

- The `bibtex_key` of a `source` must be in the profile's `refs.bib` or in the public one, otherwise `mrf profile check` fails. That of a `vendor_document` must be in the profile's own.
- A value is a `[[properties]]` entry with `value` and `valid_range = { min, max, unit }`. The value must lie in that range.
- A table is a `[[tables]]` entry with `temperature_k`, rising, and `values`, at least two points each. Between the points it is linear, and **nothing is extrapolated**: the tables of every material must cover all temperatures of the run, from the coldest (mold or surrounding air) to the pouring temperature.
- The origins are `foundry_measurement`, `literature`, `default` and, only for a `mold`, `vendor_document`, with the metadata and highest confidence of the [table above](#entry-kinds-and-origin), and two more: `lab_measurement` needs `method`, `laboratory`, `instrument` and `date` (up to `high`), `calphad` needs `software`, `software_version`, `database`, `database_version`, `license` and `composition_reference` (up to `medium`; `low` for the irons).
- A heat transfer coefficient from `literature` has at most `confidence = "low"` (`PROPERTY_CONFIDENCE_CEILINGS`, `materials.py`).

### Example: an alloy with a freezing range

**Every value here is made up.** None is that of a real alloy or sand, and the source does not exist: replace all of them. The first line of each block is the path of the file in the profile directory.

<details>
<summary>The five files of the fictitious profile</summary>

```toml
# profile.toml
id = "example_profile"
name = "Fictitious example"
schema_version = 1
revision = 1
status = "draft"
date = "2026-12-28"
authors = ["Example Author"]

[[changelog]]
revision = 1
date = "2026-12-28"
author = "Example Author"
summary = "First revision."
```

```bibtex
% refs.bib
@misc{Fictitious2000,
  title = {Fictitious source of an example},
  year = {2000},
}
```

```toml
# materials/example_alloy.toml
id = "example_alloy"
kind = "alloy"
family = "cast_steel"
thermal_model = "cp_latent"
description = "Fictitious alloy with a freezing range, not a real material."

[[properties]]
property = "density_solid_kg_per_m3"
unit = "kg/m3"
value = 5000.0
valid_range = { min = 4000.0, max = 6000.0, unit = "kg/m3" }
at_temperature_k = 300.0         # the temperature at which it was measured
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[properties]]
property = "latent_heat_j_per_kg"
unit = "J/kg"
value = 100000.0
valid_range = { min = 90000.0, max = 110000.0, unit = "J/kg" }
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[properties]]
property = "liquidus_temperature_k"
unit = "K"
value = 1000.0
valid_range = { min = 990.0, max = 1010.0, unit = "K" }
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[properties]]
property = "solidus_temperature_k"
unit = "K"
value = 900.0
valid_range = { min = 890.0, max = 910.0, unit = "K" }
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "solid_fraction"
unit = "1"
temperature_k = [200.0, 900.0, 1000.0, 1300.0]
values = [1.0, 1.0, 0.0, 0.0]
basis = "mass"
description = "Fictitious: a straight line from the solidus to the liquidus."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "specific_heat_j_per_kg_k"
unit = "J/(kg*K)"
temperature_k = [200.0, 1300.0]
values = [500.0, 500.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "thermal_conductivity_w_per_m_k"
unit = "W/(m*K)"
temperature_k = [200.0, 1300.0]
values = [20.0, 20.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }
```

```toml
# materials/example_sand.toml
id = "example_sand"
kind = "mold"
description = "Fictitious sand, not a real material."

[[properties]]
property = "density_solid_kg_per_m3"
unit = "kg/m3"
value = 1000.0
valid_range = { min = 900.0, max = 1100.0, unit = "kg/m3" }
at_temperature_k = 300.0
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "specific_heat_j_per_kg_k"
unit = "J/(kg*K)"
temperature_k = [200.0, 1300.0]
values = [1000.0, 1000.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "thermal_conductivity_w_per_m_k"
unit = "W/(m*K)"
temperature_k = [200.0, 1300.0]
values = [1.0, 1.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }
```

```toml
# materials/example_alloy_on_sand.toml
id = "example_alloy_on_sand"
kind = "interface"
alloy_id = "example_alloy"
mold_id = "example_sand"
description = "Fictitious contact of the alloy and the sand."

[[properties]]
property = "heat_transfer_coefficient_w_per_m2_k"
unit = "W/(m2*K)"
value = 400.0
valid_range = { min = 300.0, max = 500.0, unit = "W/(m2*K)" }
description = "Fictitious."
confidence = "low"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }
```

</details>

`mrf profile check` accepts this profile, with a warning that it is a draft. `mrf solidify` runs with it for `sand_material = "example_sand"`, a pouring temperature of 1100 K and a mold temperature of 300 K.

- **The liquidus and the solidus alone are not enough.** `solid_fraction` says how much of the metal is solid at each temperature: 1 up to the solidus, 0 from the liquidus on. Give it a first point at or below the coldest temperature of the run and a last point at or above the pouring temperature. If your source has only the two temperatures, the shape between them is your assumption: say so in `description`, and use `confidence = "low"`.
- With `cp_latent`, a `liquidus_temperature_k` or `solidus_temperature_k` that does not agree with the table gives a warning; the run uses the table.
- **An alloy that freezes at one temperature** has `melting_temperature_k` instead of the `solid_fraction` table, never both. Leave out its liquidus and solidus or give them the same value; another value is an error. [Run a solidification from Python](solidification-from-python.md#1-the-materials) shows the files of such an alloy, with a chill.
- **An alloy given by its enthalpy** has `thermal_model = "enthalpy"` and, beside it, `reference_temperature_k`, the temperature at which the enthalpy is 0. The table below then replaces `latent_heat_j_per_kg`, `solid_fraction` and `specific_heat_j_per_kg_k`. It holds the latent heat, must rise from point to point, and needs the reference temperature as one of its points. This one describes the alloy of the example with `reference_temperature_k = 300.0`:

```toml
[[tables]]
property = "enthalpy_j_per_kg"
unit = "J/kg"
temperature_k = [200.0, 300.0, 900.0, 1000.0, 1300.0]
values = [-50000.0, 0.0, 300000.0, 450000.0, 600000.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }
```

## Effective-head method of mu

A loss coefficient mu is calibrated with some effective head, `mu = m / (rho A t sqrt(2 g H_eff))`, so it belongs to the method of that head. Used with another method, the difference between the two goes into the choke area. The methods are a closed list, `EffectiveHeadMethod` (`profile.py`):

| Method | Effective head |
|---|---|
| `two_heights` | H - P^2 / (2 C) |
| `fill_profile` | from the real shape of the casting (`mrfoundry.rules.fill_profile`) |
| `other` | any other method; it does not say which one, so two values with `other` need not share one method |

- A `loss_coefficient` parameter, and a project override of it, may state `effective_head_method`. The field is optional and additive: a profile written without it loads as before, and its content hash and `dataset` hashes do not change, because they are taken over the TOML as written. Adding the field to a released profile is a content change, so it needs a new revision.
- `ProfileQuery` states in `effective_head_method` how the effective head of the calculation was obtained. The resolver (`ProfileResolver._head_method_warnings`, `profile.py`) returns mu with an `out_of_range` warning when mu states no method (always so for a public constant), states another method than the query, or states `other`, and when the query gives none. It is never an error.
- A pour gives its method in `PourRecord.effective_head_method` (`profile.py`): `two_heights` for a pour with H, P and C. A pour with `h_eff_m` keeps its free text in `h_eff_method`; written exactly as one of the methods above, the text names that method, and any other text is `other`. A pour cannot give both H, P and C and `h_eff_m`, so to calibrate mu with the fill-profile head from pours recorded with their heights, record them again, with new ids, in a new file in `measurements/` with `h_eff_m` and `h_eff_method = "fill_profile"`, and name that file as the `dataset` of mu; otherwise the checker warns that they use `two_heights`.
- `calculate_gating` (`mrfoundry.workflow.gating`) sizes the choke with the fill-profile head. Its `LossCoefficientInput.effective_head_method` states the method of mu; a method other than `fill_profile`, or none, gives an `out_of_range` warning, and the result records the method. It does not read a profile, so its caller copies the method from the profile parameter.
- `calibrate_loss_coefficient` (`mrfoundry.analysis.calibration`) takes these methods as `effective_head_methods` and records the one that all the pours it used share. When they mix methods it records none and gives an `out_of_range` warning; it also warns when all of them have `other`.
- The checker warns when fewer than `sample_count` agreeing pours of the dataset use the method mu states (`_check_head_method`, `profile_check.py`). It does not report a mu without a method; the resolver does, each time it is used.

## `applies_to` keys

`APPLIES_TO_KEYS` (`profile.py`) is the closed list: `alloy_id`, `alloy_family`, `mold_type`, `mold`, `system`, `filter`, `mass_range_kg`. Every key given must match the query; a missing key matches anything. `filter = "any"` equals leaving it out. `alloy_id` implies `alloy_family` and `mold_type` implies `mold` (`AppliesTo`, `profile.py`). `thickness_range_m` is reserved and rejected (`RESERVED_APPLIES_TO_KEYS`, `profile.py`). Any other key is an error.

## Resolution order

`ProfileResolver.parameter` (`profile.py`; `ProfileResolver`, `profile.py`): project override, then the profile, then the public constants (`data/constants`), then `None` (no hidden default). Among matching profile entries of one id the most specific `applies_to` wins (`_more_specific`, `profile.py`); if none is more specific the resolver raises `ProfileResolutionError` (`ProfileResolver._most_specific`, `profile.py`). Entries that would make this depend on file order are checker errors (`applies_to_conflicts`, `profile.py`). Presets: the profile's, else the public one. Tables and graded tables: the profile only. A project override may state `mass_basis` and `pour_time_definition`, checked against the query like those of a profile entry; an override in `s/kg^0.5` or of `loss_coefficient` must state both, and with a profile its `pour_time_definition` must be a pour time method record of it; an override in `s/kg^0.5` must also name a `sqrt_mass` method with its `mass_basis`, as the checker requires of a profile entry (`pour_time_method_mismatches`, `profile.py`). When the profile has entries of the id that need `mass_kg` (for `mass_range_kg`) and the query, agreeing with their other keys, does not give it, the public value carries an `out_of_range` warning that names the missing input. When a profile entry is chosen, for a parameter or a table, and more specific entries of its id were left out only because the query gives no `mass_kg`, the value stays that of the chosen entry and carries an `out_of_range` warning that names them (`ProfileResolver._less_specific_warnings`, `profile.py`). There is no such warning when a project override is chosen, when the mass is given but outside their range, or when another key of the entry does not match the query (contradicted or not given).

## Source key

A profile value reaches a rule with the source key `profile:<id>@r<revision>#<entry id>` (`profile_source_key`, `profile.py`). The entry id is `entry_id` if given, else `id`.

## Checker

The installed app checks a profile with `mrf profile check` and shows it with `mrf profile show` (`packages/mrf-app/src/mrfoundry/app/cli_profile.py`; options, output and examples in [cli.md](cli.md#mrf-profile)):

```sh
mrf profile show DIR
mrf profile check DIR [--public-materials DIR] [--constants-dir DIR] [--bib FILE] [--allow-todo]
```

- `mrf profile check` runs the same check as `tools/check_profile.py` (`check_profile` in `profile_check.py`). From a source checkout it checks against the checkout's `data/materials` and `data/constants`. The Windows bundle does not include `data/`, and an installed wheel has no checkout around it, so there both directories must be given with `--public-materials` and `--constants-dir`. Exit code 0 means success (warnings allowed), 1 means an error, 2 means an invalid command line ([cli.md](cli.md#exit-codes-and-errors)).
- `mrf profile show` prints `id`, `revision`, `status`, the content hash as computed now and the number of entries per section. It only checks that the manifest and the section files load, that every directory of the profile can be listed, that every `materials/*.toml` is valid UTF-8 (without a byte order mark) and valid TOML, since the content hash covers them (their content is not validated), and that `refs.bib`, if there is one, can be read and has no entry that is never closed. It warns about a draft and about a released profile whose content no longer matches its `content_hash`. Everything else is left to `check`.
- `mrf` cannot release a profile: `--release` stays in `tools/check_profile.py`.

In a source checkout the same check runs as a tool:

```sh
uv run python tools/check_profile.py --path DIR [--bib FILE] [--public-materials DIR] [--constants-dir DIR] [--allow-todo] [--release]
```

Documented in its module docstring, `profile_check.py`. It validates schema, references, `TODO(source)` (unless `--allow-todo`), `applies_to` conflicts and the released hash. A directory without `profile.toml` is that one error, and nothing below it is read. A directory of the profile that cannot be listed is one error; the checks that need every entry (references, `applies_to` conflicts, the released hash) are then left out. A `--constants-dir` that does not exist, is not a directory or cannot be listed is an error, too. A draft passes with a warning. `--release` writes `content_hash` and sets `status = "released"`; it needs a changelog entry for the revision and refuses changed content under an already released revision, and it does not combine with `--allow-todo`. A manifest whose lines it cannot edit safely (e.g. a key spelled with an escape) is an error, and the file is left unchanged. Exit code 0 means passed, 1 means failed, 2 means wrong arguments.

- A pour of a `foundry_calibration` parameter's dataset counts for it when it agrees with the parameter: the pour's `pour_time_definition` and its alloy, alloy family, system, mold type, mold class, filter and mass against `applies_to` (`pour_mismatches`, `profile_check.py`). One dataset may serve several parameters: a pour that does not agree is left out of that parameter's calibration and `sample_count`, and each parameter that leaves pours out gets one note in `CheckReport.notes` (printed as a `note:` line by both `mrf profile check` and `tools/check_profile.py`) that lists them with the reason; that is not an error. At least `sample_count` agreeing pours must lie inside `input_domain` (`mass_kg` is the mass of the parameter's `mass_basis`, else the gross poured mass), and the value must lie inside `spread`, up to a few float steps (`_check_dataset`, `profile_check.py`). A parameter in `s/kg^0.5` is fitted on every agreeing pour, so `sample_count` must equal their number and `input_domain` their span; it must also name a `sqrt_mass` pour time method. The `mass_basis` of a parameter in `s/kg^0.5` must equal that of the method named (`_check_pour_time_method`, `profile_check.py`).

CI (`.github/workflows/ci.yml`) runs `tools/check_profile.py` on both fictitious profiles, `tests/fixtures/profiles/fictitious_foundry_a` and `fictitious_foundry_b`. It also runs `tools/check_profile_locations.py`, which fails when a tracked `profile.toml` lies outside `tests/fixtures/profiles/`.

## Not implemented (as of this page)

Besides `mrf profile`, two commands take a profile. `mrf solidify --profile DIR` takes the materials and, when the input file leaves them out, the pouring and mold temperatures from it ([cli.md](cli.md#mrf-solidify)). `mrf set-alloy --profile DIR` sets the project's alloy from the public materials with the profile's `materials/` on top ([cli.md](cli.md#mrf-set-alloy)). The desktop app lets the user choose a profile directory (**File > Foundry profile**, `mrfoundry.app.main_window_profile`; see [desktop-app.md](desktop-app.md#foundry-profile)), stores it in its settings (`mrfoundry.app.profile_setting`), and shows in the status bar whether the profile loads and whether it is a draft. **Material > Alloy...** lists the profile's alloys ([desktop-app.md](desktop-app.md#alloy)). From Python the simulation takes a profile too ([solidification-from-python.md](solidification-from-python.md#use-a-foundry-profile)). No geometric analysis and no report uses the profile's values yet.
