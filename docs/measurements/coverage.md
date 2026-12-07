# Test coverage of the fast suite

Measurement by the workflow `.github/workflows/coverage.yml`: `coverage run -m pytest -m "not slow"` (line and
branch coverage) on ubuntu-latest with offscreen Qt, once a week (Monday) and on demand. It reports numbers; it is
not a gate and no threshold is set (a threshold is a decision for the maintainers). `coverage` is added with
`uv run --with coverage`, so `pyproject.toml` and `uv.lock` are unchanged.

## How to read it

- **Measured:** `packages/*/src/*` and `tools/*`. The tests themselves (`*/tests/*`, `conftest.py`) are omitted.
- **Not measured:** the slow tests (nightly), and code that only runs on Windows (the Build Windows job).
  `mrf-app` `smoke_test.py` `_check_app` (window and render) is therefore counted as missing here.
- `Line` is statements covered; `Line + branch` also counts branches taken (`Partial` = branches with one side never
  taken). `n/a` = no statements (`mrf-assistant` holds no code yet).
- Each run keeps the HTML report, `coverage.json` and `coverage.txt` as the artifact `coverage-report` (30 days) and
  prints the same per-package table in the job summary.

## First run

Workflow run [47861845973](https://github.com/mrapp-pl/mrfoundry/actions/runs/47861845973) (pull request #272,
commit 3edac74 on top of main a2630e8): 2611 passed, 10 skipped, 23 deselected, 9 xfailed in 3 min 59 s.

| Package | Statements | Missing | Branches | Partial | Line | Line + branch |
|---|---:|---:|---:|---:|---:|---:|
| mrf-analysis | 1322 | 19 | 264 | 14 | 98.6 % | 97.9 % |
| mrf-app | 3244 | 117 | 750 | 66 | 96.4 % | 95.4 % |
| mrf-assistant | 0 | 0 | 0 | 0 | n/a | n/a |
| mrf-cad | 560 | 0 | 148 | 0 | 100.0 % | 100.0 % |
| mrf-core | 444 | 1 | 94 | 1 | 99.8 % | 99.6 % |
| mrf-geometry | 607 | 12 | 124 | 7 | 98.0 % | 97.4 % |
| mrf-mesh | 935 | 15 | 194 | 11 | 98.4 % | 97.7 % |
| mrf-project | 436 | 0 | 92 | 0 | 100.0 % | 100.0 % |
| mrf-report | 245 | 1 | 76 | 1 | 99.6 % | 99.4 % |
| mrf-rules | 163 | 0 | 50 | 0 | 100.0 % | 100.0 % |
| mrf-workflow | 440 | 11 | 88 | 8 | 97.5 % | 96.4 % |
| tools | 3147 | 649 | 868 | 67 | 79.4 % | 82.2 % |
| **total** | 11543 | 825 | 2748 | 175 | 92.9 % | 93.0 % |

The 11 packages with code alone: 8396 statements, 176 missing, 97.9 % line. `mrf-solid` and `mrf-native` have no
Python source under `src/` and do not appear. `tools` is lower because many scripts (benchmarks, the Windows
installer and screenshot helpers) are not exercised by the fast suite.

## Comparison with the earlier local measurement

An earlier local run on a Windows checkout (line coverage only, older commit) gave 99 % for `mrf-report`,
`mrf-project` and `mrf-workflow` together and 97 % for `mrf-app` and `mrf-cad` together. The same groups in the run
above, by line: 98.9 % (1121 statements, 12 missing) and 96.9 % (3804 statements, 117 missing). The small
differences come from the newer main (new modules) and Linux against Windows.
