# Test coverage of the fast suite

Measurement by the workflow `.github/workflows/coverage.yml`: `coverage run -m pytest -m "not slow"` (line and
branch coverage) on ubuntu-latest with offscreen Qt, once a week (Monday) and on demand. It reports numbers; it is
not a gate and no threshold is set (a threshold is a decision for the maintainers). `coverage` is added with
`uv run --with coverage`, so `pyproject.toml` and `uv.lock` are unchanged.

## How to read it

- **Measured:** `packages/*/src/*` and `tools/*`. The tests themselves (`*/tests/*`, `conftest.py`) are omitted.
- **Not measured:** the slow tests (nightly), and code that only runs on Windows (the Build Windows job).
  `mrf-app` `smoke_test.py` `_check_app` (window and render) is therefore counted as missing here.
- `Line` is statements covered; `Line + branch` also counts branches taken (`Missing branches` = `missing_branches` of coverage.py: branches never taken). `n/a` = no statements (`mrf-assistant` holds no code yet).
- Each run keeps the HTML report, `coverage.json` and `coverage.txt` as the artifact `coverage-report` (30 days) and
  prints the same per-package table in the job summary.

## First run

Workflow run [47861845973](https://github.com/mrapp-pl/mrfoundry/actions/runs/47861845973) (pull request #272,
commit 3edac74 on top of main a2630e8): 2611 passed, 10 skipped, 23 deselected, 9 xfailed in 3 min 59 s.

| Package | Statements | Missing | Branches | Missing branches | Line | Line + branch |
|---|---:|---:|---:|---:|---:|---:|
| mrf-analysis | 1322 | 19 | 264 | 18 | 98.6 % | 97.7 % |
| mrf-app | 3244 | 117 | 750 | 84 | 96.4 % | 95.0 % |
| mrf-assistant | 0 | 0 | 0 | 0 | n/a | n/a |
| mrf-cad | 560 | 0 | 148 | 0 | 100.0 % | 100.0 % |
| mrf-core | 444 | 1 | 94 | 1 | 99.8 % | 99.6 % |
| mrf-geometry | 607 | 12 | 124 | 7 | 98.0 % | 97.4 % |
| mrf-mesh | 935 | 15 | 194 | 13 | 98.4 % | 97.5 % |
| mrf-project | 436 | 0 | 92 | 0 | 100.0 % | 100.0 % |
| mrf-report | 245 | 1 | 76 | 1 | 99.6 % | 99.4 % |
| mrf-rules | 163 | 0 | 50 | 0 | 100.0 % | 100.0 % |
| mrf-workflow | 440 | 11 | 88 | 10 | 97.5 % | 96.0 % |
| tools | 3147 | 649 | 868 | 235 | 79.4 % | 78.0 % |
| **total** | 11543 | 825 | 2748 | 369 | 92.9 % | 91.6 % |

The table was first published with the wrong "Line + branch" formula (it used `num_partial_branches`, the lines whose
branch was taken only one way, as if it were the count of uncovered branches). It is recomputed here, with the
corrected formula, from the `coverage.json` of the artifact `coverage-report` of this run (coverage.py 7.18.0);
the total 91.6 % equals `percent_covered` (91.645) of that file. The formula is the one in the coverage.py FAQ,
["How is the total percentage calculated?"](https://coverage.readthedocs.io/en/latest/faq.html):
(covered_lines + covered_branches) / (num_statements + num_branches).

The 10 packages with code alone (`mrf-assistant` has no statements): 8396 statements, 176 missing, 97.9 % line. `mrf-solid` and `mrf-native` have no
Python source under `src/` and do not appear. `tools` is lower because many scripts (benchmarks, the Windows
installer and screenshot helpers) are not exercised by the fast suite.

## Comparison with the earlier local measurement

An earlier local run on a Windows checkout (line coverage only, older commit) gave 99 % for `mrf-report`,
`mrf-project` and `mrf-workflow` together and 97 % for `mrf-app` and `mrf-cad` together. The same groups in the run
above, by line: 98.9 % (1121 statements, 12 missing) and 96.9 % (3804 statements, 117 missing). The small
differences come from the newer main (new modules) and Linux against Windows.

## Second run

Workflow run [47965642452](https://github.com/mrapp-pl/mrfoundry/actions/runs/47965642452) (`workflow_dispatch` on
`main`, commit c4ea00a, which includes #333, #334 and #335): 3166 passed, 19 skipped, 23 deselected, 9 xfailed in
30 min 22 s (the first run took 3 min 59 s; the run time is reported as it was measured, without analysis).

The table is recomputed from the `coverage.json` of the artifact `coverage-report` of this run, with the same formula
as the first run: Line = (statements - missing) / statements; Line + branch = (covered lines + covered branches) /
(num_statements + num_branches). The total 95.6 % equals `percent_covered` (95.603) of that file.

| Package | Statements | Missing | Branches | Missing branches | Line | Line + branch |
|---|---:|---:|---:|---:|---:|---:|
| mrf-analysis | 1375 | 12 | 278 | 13 | 99.1 % | 98.5 % |
| mrf-app | 4445 | 115 | 1038 | 88 | 97.4 % | 96.3 % |
| mrf-assistant | 0 | 0 | 0 | 0 | n/a | n/a |
| mrf-cad | 636 | 0 | 156 | 0 | 100.0 % | 100.0 % |
| mrf-core | 444 | 1 | 94 | 1 | 99.8 % | 99.6 % |
| mrf-geometry | 637 | 12 | 128 | 7 | 98.1 % | 97.5 % |
| mrf-mesh | 1116 | 16 | 236 | 15 | 98.6 % | 97.7 % |
| mrf-project | 441 | 0 | 92 | 0 | 100.0 % | 100.0 % |
| mrf-report | 274 | 0 | 86 | 0 | 100.0 % | 100.0 % |
| mrf-rules | 163 | 0 | 50 | 0 | 100.0 % | 100.0 % |
| mrf-workflow | 439 | 11 | 86 | 10 | 97.5 % | 96.0 % |
| tools | 3981 | 318 | 1156 | 144 | 92.0 % | 91.0 % |
| **total** | 13951 | 485 | 3400 | 278 | 96.5 % | 95.6 % |
