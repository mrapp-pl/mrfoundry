# Fictitious foundry profiles (test fixtures)

These directories are **fictitious** foundry profiles in the format of ADR 0017 (`mrfoundry.core.profile`). No such foundries, products, documents or people exist, and every number is made up to exercise the format: none of it is process data, none of it may be used in a calculation, and none of it may be copied into `data/` or a real profile.

- `fictitious_foundry_a/`: a released profile with every section (process parameters, presets, a chart table, equipment records, measured pours with a calibrated parameter, sleeve, filter and chill catalogs, and a `materials/` layer).
- `fictitious_foundry_b/`: a draft profile that reuses some parameter and preset ids of profile A with other values, so tests can show that resolving under one profile never returns anything from the other (ADR 0017 section 7).

Real profiles never go into this repository (rule 7). Check a profile with:

```sh
uv run python tools/check_profile.py --path tests/fixtures/profiles/fictitious_foundry_a
```

After changing profile A, set `status = "draft"`, increase `revision`, add a changelog entry and run the same command with `--release` to write the new `content_hash`. A changed measurement file also changes the `dataset` hash of the calibrated parameter, which the checker reports with the new value.
