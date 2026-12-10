# Constants

Every physical or material constant used by mrFOUNDRY lives in a `*.toml` file in this directory (rule 2 in [AGENTS.md](../../AGENTS.md)). Code never hard-codes such a value; it loads it with `mrfoundry.core.constants.load_constants`.

## Format

A file holds one or more `[[constants]]` tables. Group related constants in one file, e.g. `cast_steel.toml`.

Only this `README.md` and `*.toml` files with a lower-case extension belong in this directory, directly in it: subdirectories are not loaded. Anything else, such as `A.TOML`, `steel.toml.bak`, a subdirectory or a hidden file like `.gitkeep` (this README already keeps the directory in git), fails the check. Save the files as UTF-8 without a byte order mark (BOM).

```toml
[[constants]]
id = "example_length_m"
value = 0.5
unit = "m"
description = "What the constant is, for which alloy and mold, and under which conditions."
confidence = "medium"
source = { bibtex_key = "Author2001", page = "123" }
valid_range = { min = 0.0, max = 1.0, unit = "m" }
```

This example is not a real constant.

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Unique across all files. Lowercase `snake_case`, starting with a letter. End it with the suffix of `unit` (rule 1), e.g. `_m`, `_k`, `_kg_per_m3`; see [Unit suffix of the id](#unit-suffix-of-the-id). |
| `value` | yes | A finite number in `unit`. It must lie inside `valid_range`. |
| `unit` | yes | A coherent SI unit (rule 1): `"1"` for dimensionless, base and named derived symbols with integer exponents or half-integer exponents after a caret (`^0.5`, `^-1.5`), `*` or `·` for products and at most one `/`, e.g. `"m"`, `"kg/m3"`, `"m/s2"`, `"W/(m*K)"`, `"1/K"`, `"s/kg^0.5"`. Other fractional exponents (`kg^0.25`, `kg0.5`) are rejected. Prefixed (`mm`, `g`) and non-SI units (`degC`, `min`) are rejected. |
| `description` | yes | What the constant is and where it applies. English. |
| `confidence` | yes | `"high"`, `"medium"` or `"low"`. |
| `source` | yes | `{ bibtex_key = "...", page = "..." }`. The key must exist in [docs/theory/refs.bib](../../docs/theory/refs.bib). `page` is a string, e.g. `"123"`, `"45-47"` or `"Table 3"`. |
| `valid_range` | yes | `{ min = ..., max = ..., unit = "..." }`, the range where the value may be used. `unit` must equal the constant's `unit`. Use `-inf` or `inf` for an open side. |

No other fields are allowed.

## Unit suffix of the id

The id ends with `_` and the suffix of its `unit`, so `id = "pour_time_s"` with `unit = "m"` fails the check. The whole suffix must match, not only its last words: the word before the suffix must not be a unit word itself (a word of the table of symbols below, with or without an exponent), `per` or `sqrt`. So `density_kg_per_m3` with `unit = "m3"`, `expansion_per_k` with `unit = "K"` and `viscosity_pa_s` with `unit = "s"` fail too. The stem of an id therefore must not end with such a word: write `conductivity_w_per_m_k`, not `conductivity_k_w_per_m_k`. The checker builds the suffix from the unit string (`mrfoundry.core.units.si_unit_id_suffix`), term by term, in the order of the unit string:

- each symbol becomes its word from the table of symbols below, its lowercase;
- an integer exponent other than 1 follows the word: `m2` and `m^2` give `m2`;
- the exponent `^0.5` becomes `sqrt_` before the word: `kg^0.5` gives `sqrt_kg`;
- the terms of a product are joined with `_`: `Pa*s` and `Pa·s` give `pa_s`;
- `/` becomes `per`: `kg/m3` gives `kg_per_m3`, `W/(m*K)` gives `w_per_m_k`, `1/K` gives `per_k`.

A dimensionless constant (`unit = "1"`) needs no suffix. The suffixes match the names the code already uses, for example:

| Unit | Id suffix |
|---|---|
| `1` | none |
| `m` | `_m` |
| `m2` | `_m2` |
| `m3` | `_m3` |
| `s` | `_s` |
| `kg` | `_kg` |
| `K` | `_k` |
| `kg/m3` | `_kg_per_m3` |
| `kg/m2` | `_kg_per_m2` |
| `kg/s` | `_kg_per_s` |
| `m/s` | `_m_per_s` |
| `m/s2` | `_m_per_s2` |
| `m3/s` | `_m3_per_s` |
| `K/s` | `_k_per_s` |
| `1/K` | `_per_k` |
| `J/kg` | `_j_per_kg` |
| `J/(kg*K)` | `_j_per_kg_k` |
| `W/(m*K)` | `_w_per_m_k` |
| `W/(m2*K)` | `_w_per_m2_k` |
| `Pa*s` | `_pa_s` |
| `s/kg^0.5` | `_s_per_sqrt_kg` |

The word of each SI symbol:

| Symbol | Id suffix | Unit |
|---|---|---|
| `m` | `_m` | meter |
| `kg` | `_kg` | kilogram |
| `s` | `_s` | second |
| `A` | `_a` | ampere |
| `K` | `_k` | kelvin |
| `mol` | `_mol` | mole |
| `cd` | `_cd` | candela |
| `rad` | `_rad` | radian |
| `sr` | `_sr` | steradian |
| `Hz` | `_hz` | hertz |
| `N` | `_n` | newton |
| `Pa` | `_pa` | pascal |
| `J` | `_j` | joule |
| `W` | `_w` | watt |
| `V` | `_v` | volt |
| `ohm` | `_ohm` | ohm |
| `Wb` | `_wb` | weber |
| `T` | `_t` | tesla |
| `lm` | `_lm` | lumen |
| `lx` | `_lx` | lux |
| `Bq` | `_bq` | becquerel |
| `Gy` | `_gy` | gray |
| `Sv` | `_sv` | sievert |
| `kat` | `_kat` | katal |

A unit the mapping cannot handle is an error that names the id and the unit, never a pass:

- `S` (siemens), because its lowercase `s` is the second;
- `C` (coulomb), because `_c` reads as degree Celsius;
- `F` (farad), because `_f` reads as degree Fahrenheit;
- `H` (henry), because `_h` is the hour in the code (`time_h`, `s_to_h`);
- a negative exponent (`m^-1`, `m-1`): write the term after `/` instead (`1/m`, suffix `_per_m`);
- a fractional exponent other than `^0.5` (`m^1.5`).

This also closes a gap in the unit check: `C` is the coulomb and `F` the farad, both SI units, so a Celsius or Fahrenheit temperature written with `unit = "C"` or `unit = "F"` passes the unit check. The suffix check reports it whatever the id is (`liquidus_temperature_c`, `liquidus_temperature_degc`, `pouring_temperature_f`). Temperatures are in kelvins (`unit = "K"`, suffix `_k`).

A dimensionless constant (`unit = "1"`) is not checked for a unit-looking last word, because dimensionless symbols such as the exponent `n` or a factor `k` are natural ids (`chvorinov_exponent_n`).

## Missing sources

Never invent a source (rule 4). When a value is needed but its source is not known yet, write `source = "TODO(source)"` and ask a human. Such a constant loads, but it is flagged: `Constant.needs_source` is true and `Constant.as_result()` carries a `missing_source` warning. The checker treats it as an error unless `--allow-todo` is given.

## Checking

```sh
uv run python tools/check_constants.py
```

The checker fails (exit code 1) on an entry of this directory that is not `README.md` or a `*.toml` file, a file that is not valid UTF-8 or starts with a byte order mark, invalid TOML, a schema error (missing `source`, `page`, `valid_range` or `description`, a non-SI unit, a value outside its own range), a duplicate `id`, an `id` without the suffix of its unit (or a unit without a suffix), a `bibtex_key` missing from `refs.bib`, or a `TODO(source)` entry. Every change here needs a new or changed test (rule 3) and a review by the other partner.
