# Materials

Material and thermophysical data for alloys, mold materials and metal-mold interfaces. The loader is `mrfoundry.core.materials.load_materials`; the checker is `tools/check_materials.py`.

This directory is the **public layer**. It may hold only values with a full reference: author, edition and page, through a key in [docs/theory/refs.bib](../../docs/theory/refs.bib) (rules 2 and 4 in [AGENTS.md](../../AGENTS.md)). Foundry measurements, calibration data, handbook tables, CALPHAD calculations and anything derived from licensed databases stay in a **user layer**, a separate directory with the same format that the caller passes explicitly. A user layer may add materials and override public ones property by property.

No material has its values yet. The sources still needed are tracked in a GitHub issue.

## Format

One file holds one material, and the file is named after it: `<id>.toml`. The loader and the checker reject a file with any other name. Only `*.toml` files directly in the layer directory are read; a file ending in `.TOML` or another letter case, or a subdirectory holding `.toml` files, is an error rather than being skipped, so an override is never silently ignored. Other files (such as this README) are allowed.

```toml
id = "example_fictitious_alloy"
kind = "alloy"                     # alloy | mold | interface
family = "cast_steel"              # alloys only: cast_steel | gray_iron | ductile_iron | aluminum | other
designation = "..."                # grade name, free text
standard = "..."                   # the standard that defines the grade (never copy its tables)
description = "What the material is."
thermal_model = "cp_latent"        # alloys with thermal data: cp_latent | enthalpy

[[properties]]                     # a scalar
property = "liquidus_temperature_k"
value = 1000.0
unit = "K"
description = "What was measured and how."
confidence = "medium"              # high | medium | low
origin = "literature"              # see Provenance
source = { bibtex_key = "Author2001", page = "123" }
valid_range = { min = 900.0, max = 1100.0, unit = "K" }

[[tables]]                         # a table over temperature
property = "thermal_conductivity_w_per_m_k"
unit = "W/(m*K)"
temperature_k = [300.0, 700.0, 1100.0]
values = [10.0, 30.0, 20.0]
description = "..."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Author2001", page = "Table 4" }
```

The numbers above are not real data.

### Material fields

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Lowercase `snake_case`, the file name without `.toml`, so unique within a layer. The same id in the user layer overrides the public material (see Layers). |
| `kind` | yes | `alloy`, `mold` or `interface`. |
| `description` | yes | English. |
| `family` | alloys only | Rules and rule sets are keyed by family. |
| `designation`, `standard` | no | Free text. |
| `alloy_id`, `mold_id` | interfaces only | The metal-mold pair: ids of an `alloy` and a `mold` material in the loaded layers. |
| `binder` | no, molds only | Binder type, free text. Its mass fraction is the property `binder_mass_fraction`. |
| `thermal_model` | alloys with thermal data | `cp_latent`: `specific_heat_j_per_kg_k`, `latent_heat_j_per_kg` and either `solid_fraction` or `melting_temperature_k` (see Freezing at one temperature). `enthalpy`: `enthalpy_j_per_kg`. Never both, so latent heat is counted only once. Only an alloy takes it: a `mold` material gives its `specific_heat_j_per_kg_k` table (sensible heat only, no latent heat) without a `thermal_model`. |
| `reference_temperature_k` | with `enthalpy` | The temperature where H = 0 in the `enthalpy_j_per_kg` table. It must be one of the table's `temperature_k` points, with the value 0 there; add that point if needed (a point on the line between two others does not change the interpolated table). |

### Properties

All units are SI (rule 1) and must be given exactly as listed. Temperatures are in K; composition is given as mass fractions (convert wt% before writing).

| `property` | Unit | Form | Kinds | Required qualifiers |
|---|---|---|---|---|
| `composition` | `1` | scalar | alloy | `element` (chemical symbol) |
| `carbon_equivalent` | `1` | scalar | alloy | `definition` (from a closed list, each tied to a sourced equation; none yet) |
| `liquidus_temperature_k` | `K` | scalar | alloy | |
| `solidus_temperature_k` | `K` | scalar | alloy | |
| `melting_temperature_k` | `K` | scalar | alloy | |
| `density_solid_kg_per_m3` | `kg/m3` | scalar | alloy, mold | `at_temperature_k` |
| `density_liquid_kg_per_m3` | `kg/m3` | scalar | alloy | `at_temperature_k` |
| `solidification_shrinkage` | `1` | scalar | alloy | `definition`: `relative_to_liquid_density` or `relative_to_solid_density` |
| `pattern_allowance` | `1` | scalar | alloy | |
| `latent_heat_j_per_kg` | `J/kg` | scalar | alloy | |
| `critical_liquid_fraction` | `1` | scalar | alloy | `refers_to`: `liquid_fraction` or `solid_fraction`; `feeding_mode`: `mass` or `interdendritic` |
| `liquid_dynamic_viscosity_pa_s` | `Pa*s` | scalar | alloy | |
| `moisture_mass_fraction` | `1` | scalar | mold | |
| `binder_mass_fraction` | `1` | scalar | mold | |
| `density_kg_per_m3` | `kg/m3` | table | alloy, mold | |
| `specific_heat_j_per_kg_k` | `J/(kg*K)` | table | alloy, mold | |
| `enthalpy_j_per_kg` | `J/kg` | table | alloy | |
| `solid_fraction` | `1` | table | alloy | `basis`: `mass` or `volume` |
| `thermal_conductivity_w_per_m_k` | `W/(m*K)` | table | alloy, mold | |
| `heat_transfer_coefficient_w_per_m2_k` | `W/(m2*K)` | scalar or table | interface | |

Some values are impossible by definition and are rejected: composition, `moisture_mass_fraction`, `binder_mass_fraction`, `critical_liquid_fraction` and `solid_fraction` lie from 0 to 1; `solidification_shrinkage` lies from 0 (included) to 1 (excluded); temperatures, densities, specific heat, latent heat, conductivity, viscosity and the heat transfer coefficient are above 0; the solidus is not above the liquidus. Enthalpy, pattern allowance and carbon equivalent have no such bound. Plausible ranges for a grade need a source and are not checked.

The mass fractions of a composition should not sum above 1. A sum above 1 is never an error, because a rounded analysis may exceed 1 slightly, but every `composition` result of that material carries an `out_of_range` warning with the sum, and the checker reports it. A sum well above 1 usually means a value entered in wt% instead of as a mass fraction.

### Freezing at one temperature

A pure metal or a eutectic freezes at one temperature, so its solid fraction jumps there from 0 to 1. A `solid_fraction` table cannot hold that jump, because its temperatures increase strictly. Such an alloy gives the scalar `melting_temperature_k` instead of the table: the solid fraction is 0 above it and 1 below it, on a mass and on a volume basis alike, and all latent heat is released at it (ADR 0014).

- It belongs to `thermal_model = "cp_latent"`. An `enthalpy_j_per_kg` table already holds the latent heat, so it takes no melting temperature.
- Giving both `melting_temperature_k` and a `solid_fraction` table, whatever its `basis`, is an error.
- Giving neither still loads, because a file may hold only part of the data. The checker warns about it, since such an alloy does not say where its latent heat is released.
- A `liquidus_temperature_k` or `solidus_temperature_k` next to it must have the same value; it may also be left out.
- An alloy with a freezing range followed by a eutectic plateau is not covered: neither form describes it exactly.

### Temperatures a `cp_latent` alloy covers

Nothing is extrapolated, so an alloy is described only at the temperatures that both its `specific_heat_j_per_kg_k` table and its `solid_fraction` table cover. A `solid_fraction` table that holds only the freezing range cuts the alloy to that range. Give it a point with 1 at the lowest temperature of a run and a point with 0 at the highest one, next to those at the solidus and the liquidus. The error for a temperature outside names the table that ends the range.

### Solidification shrinkage

`solidification_shrinkage` is the relative volume change on solidification, written with the solid density ρ_s and the liquid density ρ_l. It is positive for contraction. The `definition` qualifier names the formula:

| `definition` | Formula |
|---|---|
| `relative_to_liquid_density` | β_liquid = (ρ_s − ρ_l) / ρ_l |
| `relative_to_solid_density` | β_solid = (ρ_s − ρ_l) / ρ_s |

A volume shrinkage given in a source as (V_l − V_s) / V_l equals (ρ_s − ρ_l) / ρ_s, so it is `relative_to_solid_density`. Both forms must lie from 0 (included) to 1 (excluded): a value typed in percent (`3.0` for 3 %) is rejected. A negative shrinkage (expansion, as in some graphitic irons) is rejected by the same range for now; allowing it needs a separate decision.

### Heat transfer coefficient

The heat transfer coefficient (IHTC) of a metal-mold pair is a calibrated parameter. A value with origin `literature` has its confidence capped at `low` until the foundry calibrates it, so every result that uses it carries a `low_confidence` warning. A foundry measurement or calibration on a trial casting (`foundry_measurement`) keeps its own ceiling.

TODO(source): which temperature the axis of an IHTC table refers to (the casting surface, the mold surface or the interface) is not settled yet and needs a source.

A property with the same qualifiers may appear only once in a material. Riser and gating factors (for example the modulus factor k) are not material properties: they live in [data/constants](../constants/README.md) or in rule sets.

### Entry fields

Every `[[properties]]` and `[[tables]]` entry has `property`, `unit`, `description`, `confidence`, `origin` and, where its origin needs one, `source`. Scalars also have `value` and `valid_range` (as in [data/constants](../constants/README.md)).

Tables have `temperature_k` and `values` instead: at least two points, temperatures finite, above 0 K and strictly increasing, values finite. The values of `enthalpy_j_per_kg` must also increase strictly, since the slope of H(T) is the specific heat. Between points the value is interpolated linearly. Outside the table **nothing is extrapolated**: the result has no value and an `out_of_range` warning (rule 11). A table's validity range is its temperature span. The heat transfer coefficient may also be a scalar, which does not depend on temperature; asked at a temperature that is not finite or not above 0 K, it too gives no value and a `non_finite` or `out_of_range` warning.

Every number (`value`, `valid_range` bounds, table points, `at_temperature_k`, `reference_temperature_k`) must be a TOML integer or float: `true` or `"500"` is rejected, never converted.

## Provenance

| `origin` | What it is | Required fields | Highest `confidence` |
|---|---|---|---|
| `foundry_measurement` | measured in this foundry, or calibrated on a trial casting | `method`, `instrument`, `date`, `sample_reference` | high |
| `lab_measurement` | DSC, LFA, DTA, dilatometry or the casting method on the foundry's material | `method`, `laboratory`, `instrument`, `date` | high |
| `calphad` | CALPHAD or Scheil calculation from the composition; user layers only | `software`, `software_version`, `database`, `database_version`, `license`, `composition_reference` | medium; low for `gray_iron` and `ductile_iron` |
| `literature` | peer-reviewed literature or a handbook | `source` | high; low for `heat_transfer_coefficient_w_per_m2_k` |
| `default` | a default value | `source`, `reason` | low |
| `vendor_document` | a manufacturer catalog, leaflet or data sheet; only for `mold` materials (sleeves and chills, ADR 0017) | `manufacturer`, `document_title`, `source`, and `document_version` or `date` | medium |

The origins `foundry_calibration` and `foundry_practice` (ADR 0017) are for foundry profile process data and are rejected in material files.

Optional fields: `cup_type`, `notes`, and any of the above. `date` is an ISO 8601 calendar date, `YYYY-MM-DD`: a string (`date = "2026-01-31"`) or a TOML date (`date = 2026-01-31`). Other forms (a date and time, week dates, `20260131`, `31.01.2026`) are rejected.

Measurements (`foundry_measurement`, `lab_measurement`) and vendor documents (`vendor_document`) belong to a foundry and are accepted only in a user layer (rule 7). CALPHAD values (`calphad`) are also accepted only in a user layer, until the license question is settled (see Licenses).

A result that uses a value of `low` confidence or of `default` origin carries a `low_confidence` warning; a value whose source is still `TODO(source)` carries `missing_source`. The confidence of a result is the lowest confidence of its inputs.

## Layers

A user layer may add materials and override public ones. For a material in both layers:

- Entries are matched by `property` and its qualifiers. The user entry replaces the public one and keeps its form (scalar or table); the resolved entry records the public entry it overrode.
- `element`, `basis`, `refers_to` and `feeding_mode` identify an entry: a user entry with another value (for example another element) is a new entry next to the public ones. A density's `at_temperature_k` and the shrinkage `definition` do not: a user entry for a property the public material has, with another `at_temperature_k` or another `definition`, is an error. Use the public qualifier, or give the material a new id.
- `moisture_mass_fraction` and `binder_mass_fraction` of a mold may be repeated unchanged, but not changed: the mold's tables depend on them. A sand with another moisture or binder fraction is another material with its own id and its own (or explicitly copied) tables. A fraction the public mold does not give may still be added for now, and the public tables then stay in use; whether that also needs a new id is open (issue #720).
- `kind`, `family`, `alloy_id` and `mold_id` must be the same in both layers.
- `description`, `designation` and `standard` are taken from the user layer when it gives them; otherwise the public values stay.
- `binder` may be left out in the user layer (the public value stays) or added, but not changed: a mold with another binder is another material with its own id.
- `thermal_model` works the same way (alloys only; a mold's specific heat table needs no `thermal_model`). Leave it out when the user layer gives no thermal entries (the public value stays); add it to give thermal data for a public alloy that has none. Changing it is an error: an alloy described by the other model is another material with its own id.
- `reference_temperature_k` belongs to the enthalpy table. The user layer may change it only together with its own `enthalpy_j_per_kg` table; a different value next to the public table is an error.
- An alloy with a public `solid_fraction` table cannot get a `melting_temperature_k` from the user layer, nor the other way round: described the other way, it is another material with its own id. Overriding a public `melting_temperature_k` with another value is allowed, together with the liquidus and solidus if the public material gives them.
- The merged material must pass every check of a single file (for example, the solidus may not end up above the liquidus).

Every interface's `alloy_id` and `mold_id` must name an alloy and a mold in the loaded layers.

## Missing sources

Never invent a value or a source (rule 4). A value whose source is not known yet is written with `source = "TODO(source)"` and a human is asked. Such a value loads, but every result that uses it carries a warning, and the checker treats it as an error unless `--allow-todo` is given.

## Licenses

The public layer accepts no entry that declares a data `license` and no entry with origin `calphad`, whatever the database's license. Values computed from open databases under share-alike licenses (for example ODbL) and all CALPHAD values stay in a user layer until the license question is settled.

## Checking

```sh
uv run python tools/check_materials.py                               # the public layer (CI)
uv run python tools/check_materials.py --path DIR --user-layer       # a user/foundry layer
uv run python tools/check_materials.py --path DIR --user-layer --public-path PUBLIC_DIR
```

The public-layer check runs in CI next to the constants check. In the public layer every entry needs a source, no entry may be a measurement or a CALPHAD value and no entry may declare a data license. A composition whose mass fractions sum above 1 is a warning, not an error, and so is a `cp_latent` alloy with neither `melting_temperature_k` nor `solid_fraction`. A user layer is checked merged on top of the public layer (`--public-path`, default `data/materials`), so the layering rules and interface pairs above are checked too.
