# Foundry profile format

> Status: describes the code on `main` (`packages/mrf-core/src/mrfoundry/core/profile.py`, `profile_check.py`). The decisions behind it, ADR 0016 (gating system rules) and ADR 0017 (foundry profile), are both **Proposed**, not Accepted, so the format may still change. This page documents only what the code does. Examples come from the fictitious fixture `tests/fixtures/profiles/fictitious_foundry_a` (every value there is made up; real profiles never go into this repository).

A foundry profile is a directory that the caller passes explicitly (`load_profile`, `profile.py:1359`). It is never found on a search path.

## Directory layout

Module docstring, `profile.py:1-20`; the file names are `MANIFEST_FILE`, `REFS_FILE` and `MATERIALS_DIR` (`profile.py:152-154`).

- `profile.toml`: the manifest.
- `refs.bib`: optional, the profile's own references.
- `materials/*.toml`: the ADR 0010 material layer, loaded by `mrfoundry.core.materials` on top of the public one.
- The section directories below, each holding `*.toml` data files directly in it.

A `*.toml` file anywhere else (or with a non-lowercase suffix) is an error, never skipped (`unexpected_profile_paths`, `profile.py:1160`; `load_profile`, `profile.py:1359`).

## Sections

`SECTIONS` (`profile.py:1062`) names the data directories and what each may hold:

| Section | Arrays | Record kinds |
|---|---|---|
| `process` | `parameters`, `presets`, `records`, `tables` | `ladle`, `basin`, `mold`, `pour_time_method` |
| `measurements` | `records` | `pour` |
| `catalogs/sleeves` | `records` | `sleeve` |
| `catalogs/filters` | `records` | `filter` |
| `catalogs/chills` | `records` | `chill` |
| `protected` | `tables` | none |

An array or record kind in the wrong section fails to load (`read_profile_file`, `profile.py:1122`). A data file needs at least one entry (`ProfileFile`, `profile.py:969`). Entry ids are unique across the profile (`load_profile`, `profile.py:1359`).

## Manifest (`profile.toml`)

`Manifest`, `profile.py:1003`. Fields: `id`, `name`, `schema_version`, `revision` (at least 1), `status`, `date`, `authors` (at least one), `content_hash`, `changelog`.

- `schema_version`: only the values in `PROFILE_SCHEMA_VERSIONS` (`profile.py:149`) are accepted; today that is `1`.
- `status`: `draft` or `released` (`ProfileStatus`, `profile.py:143`). Every result computed from a draft profile carries a warning (`Profile.is_draft`, `ProfileResolver._draft_warnings`).
- A `released` manifest needs `content_hash`, and the changelog entry of the current `revision` must record the same hash (`Manifest._check_manifest`, `profile.py:1030`). `load_profile` also rejects a released profile whose content no longer matches the hash.
- `changelog` entries have `revision`, `date`, `author`, `summary` and an optional `content_hash` (`ChangelogEntry`, `profile.py:989`). A changelog revision may not exceed the profile revision or repeat.
- The content hash is SHA-256 over the canonical form of the manifest (without `content_hash`, `status`, `changelog`), `refs.bib`, all section files and `materials/*.toml` (`profile_content_hash`, `profile.py:1236`). Formatting does not change it.

## Entry kinds and origin

Entries are `[[parameters]]`, `[[presets]]`, `[[records]]` and `[[tables]]`. Every entry has `description`, `confidence`, `origin` and optionally `source` (a BibTeX key or `TODO(source)`), plus the metadata its origin requires (`_Entry`, `profile.py:451`).

The `Origin` enum is defined in `materials.py:88`. The origins a profile entry may have are `PROFILE_ORIGINS` (`profile.py:189`):

- `foundry_measurement`
- `literature`
- `default`
- `foundry_calibration` (parameters only, `_Entry._check_provenance`, `profile.py:451`)
- `vendor_document`
- `foundry_practice`

`lab_measurement` and `calphad` describe material properties and belong in `materials/`; a profile entry with them is rejected (`_Entry._check_provenance`).

Required metadata per origin is `REQUIRED_METADATA` (`materials.py:253`), checked by `missing_metadata` (`materials.py:289`); for example `foundry_measurement` needs `method`, `instrument`, `date` and `sample_reference`, `literature` needs `source`, and `default` needs `source` and `reason`. `foundry_calibration` needs `method`, `date`, `author`, `dataset`, `sample_count` (at least 2), `spread`, `input_domain` and `pour_time_definition`; `dataset`, `sample_count` and `spread` are accepted only for that origin (`Parameter`, `profile.py:553`). Confidence may not exceed the origin's ceiling (`CONFIDENCE_CEILINGS`, `materials.py:304`; for example `default` is capped at `low`).

An entry whose `source` is still `TODO(source)`, or that has low confidence or origin `default`, makes results carry `missing_source` or `low_confidence` warnings (`_Entry.provenance_warnings`, `profile.py:451`).

Entry specifics (all in `profile.py`):

- `Parameter` (`:553`): `id`, optional `entry_id`, `value`, `unit`, `valid_range`, `applies_to`, `input_domain`. A parameter in `s/kg^0.5` needs `mass_basis` (`casting` or `gross_poured`).
- `Preset` (`:640`): `ratio = [sprue_bottom, runner, ingate]` and `system_type`; the choke of the ratio must agree with the system type; no `system` key in its `applies_to`.
- Records (`:679-920`): `ladle`, `basin`, `mold`, `pour_time_method`, `pour`, `sleeve`, `filter`, `chill`, with closed, unit-suffixed fields.
- `ProfileTable` (`:920`): piecewise-linear `x` and `y`, `x_quantity` one of `INPUT_QUANTITIES` (`:177`: `mass_kg`, `h_eff_m`, `pouring_temperature_k`); never extrapolated.

## `applies_to` keys

`APPLIES_TO_KEYS` (`profile.py:163`) is the closed list: `alloy_id`, `alloy_family`, `mold_type`, `mold`, `system`, `filter`, `mass_range_kg`. Every key given must match the query; a missing key matches anything. `filter = "any"` equals leaving it out. `alloy_id` implies `alloy_family` and `mold_type` implies `mold` (`AppliesTo`, `profile.py:336`). `thickness_range_m` is reserved and rejected (`RESERVED_APPLIES_TO_KEYS`, `profile.py:174`). Any other key is an error.

## Resolution order

`ProfileResolver.parameter` (`profile.py:1613` class): project override, then the profile, then the public constants (`data/constants`), then `None` (no hidden default). Among matching profile entries of one id the most specific `applies_to` wins (`_more_specific`, `profile.py:1448`); if none is more specific the resolver raises `ProfileResolutionError`. Entries that would make this depend on file order are checker errors (`applies_to_conflicts`, `profile.py:1468`). Presets: the profile's, else the public one. Tables: the profile only.

## Source key

A profile value reaches a rule with the source key `profile:<id>@r<revision>#<entry id>` (`profile_source_key`, `profile.py:1273`). The entry id is `entry_id` if given, else `id`.

## Checker

```sh
uv run python tools/check_profile.py --path DIR [--bib FILE] [--public-materials DIR] [--constants-dir DIR] [--allow-todo] [--release]
```

Documented in `profile_check.py:1-34`. It validates schema, references, `TODO(source)` (unless `--allow-todo`), `applies_to` conflicts and the released hash. A draft passes with a warning. `--release` writes `content_hash` and sets `status = "released"`; it needs a changelog entry for the revision and refuses changed content under an already released revision, and it does not combine with `--allow-todo`. Exit code 0 means passed; 2 means wrong arguments.

## Not implemented (as of this page)

CI does not run `check_profile`; `mrf` has no `--profile` option; the app has no profile selection.
