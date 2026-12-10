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
| `id` | yes | Unique across all files. Lowercase `snake_case`, starting with a letter. End it with the unit suffix (rule 1), e.g. `_m`, `_k`, `_kg_per_m3`. |
| `value` | yes | A finite number in `unit`. It must lie inside `valid_range`. |
| `unit` | yes | A coherent SI unit (rule 1): `"1"` for dimensionless, base and named derived symbols with integer exponents or half-integer exponents after a caret (`^0.5`, `^-1.5`), `*` or `·` for products and at most one `/`, e.g. `"m"`, `"kg/m3"`, `"m/s2"`, `"W/(m*K)"`, `"1/K"`, `"s/kg^0.5"`. Other fractional exponents (`kg^0.25`, `kg0.5`) are rejected. Prefixed (`mm`, `g`) and non-SI units (`degC`, `min`) are rejected. |
| `description` | yes | What the constant is and where it applies. English. |
| `confidence` | yes | `"high"`, `"medium"` or `"low"`. |
| `source` | yes | `{ bibtex_key = "...", page = "..." }`. The key must exist in [docs/theory/refs.bib](../../docs/theory/refs.bib). `page` is a string, e.g. `"123"`, `"45-47"` or `"Table 3"`. |
| `valid_range` | yes | `{ min = ..., max = ..., unit = "..." }`, the range where the value may be used. `unit` must equal the constant's `unit`. Use `-inf` or `inf` for an open side. |

No other fields are allowed.

## Missing sources

Never invent a source (rule 4). When a value is needed but its source is not known yet, write `source = "TODO(source)"` and ask a human. Such a constant loads, but it is flagged: `Constant.needs_source` is true and `Constant.as_result()` carries a `missing_source` warning. The checker treats it as an error unless `--allow-todo` is given.

## Checking

```sh
uv run python tools/check_constants.py
```

The checker fails (exit code 1) on an entry of this directory that is not `README.md` or a `*.toml` file, a file that is not valid UTF-8 or starts with a byte order mark, invalid TOML, a schema error (missing `source`, `page`, `valid_range` or `description`, a non-SI unit, a value outside its own range), a duplicate `id`, a `bibtex_key` missing from `refs.bib`, or a `TODO(source)` entry. Every change here needs a new or changed test (rule 3) and a review by the other partner.
