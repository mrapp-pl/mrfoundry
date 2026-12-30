# M1 acceptance report

`tools/m1_acceptance_report.py` reports the state of three M1 acceptance checks. It prints
one Markdown table with a row per check: its state and the evidence that decides it (the
file it read and the number that counts). It decides nothing on its own beyond what the
inputs say: it reads the FreeCAD results, the Onshape table and the report number audit.

## How to run it

```sh
uv run python tools/m1_acceptance_report.py \
    --step-interop-report step-interop/report.json \
    --report plate.mrcast \
    --out m1-acceptance.md
```

| Option | What it is |
|---|---|
| `--step-interop-report` | The `report.json` of the `step-interop` artifact of the STEP interop workflow (`.github/workflows/step-interop.yml`, written by `tools/step_interop_freecad.py`). Download the artifact from a run and unpack it. |
| `--report` | A `.mrcast` project (its report is rendered) or an HTML report already written. The sample project of `docs/measurements/report-number-sources.md` (the T0 plate) shows how to make one. |
| `--onshape-table` | The Markdown file with the Onshape results table. Default: `docs/measurements/step-interop.md`. |
| `--out` | Also write the report to this file. |

Every option is optional. A missing input makes its check `not done` and the evidence says
why. The tool exits with status 1 when any check is `not done`, and with status 0 otherwise
(a `pending (A)` row does not fail), as `tools/m0_acceptance_report.py` does.

The tests use synthetic inputs only (`tools/tests/test_m1_acceptance_report.py`) and are
part of the default check (`uv run pytest -m "not slow"`).

## What is checked

| # | Check | `done` when |
|---|---|---|
| 1 | STEP opens in at least two CAD programs | **FreeCAD:** the `report.json` has at least one `ours -> FreeCAD` row and no row lists a problem. **Onshape:** the table under "Manual check in Onshape (M1)" in `docs/measurements/step-interop.md` has at least one row, no cell of any row holds `TODO`, and every row reads `yes` in its "valid" column. Both programs must be `done`. FreeCAD uses the same kernel as mrFOUNDRY (OCCT), so it does not count as the independent program on its own; see `docs/measurements/step-interop.md`. |
| 2 | Every number in the HTML report has a source | `tools/report_number_audit.py` classifies every number of the report (its functions are called, not copied). The report has at least one number, and no number has `TODO(source)` in its detail; a report with no numbers is `not done`. The count of unclassified numbers (class `d`: neither a `data-si` value nor a source row, e.g. a count in a section heading, a warning value, or a grid provenance number under a key without a known unit) is shown for information and does not decide the state. |
| 3 | Hot spot check | Partner A's part. The row is always `pending (A)`; the tool has no logic for it. |

## States

- `done`: the check holds on the given inputs.
- `not done`: the check does not hold, or its input is missing or cannot be read. The tool
  exits with status 1.
- `pending (A)`: partner A's part, not checked by this tool.

## State on 2026-12-22

Run in a Linux cloud container on `main` at commit `c1e95d7`, with the T0 plate project of
`docs/measurements/report-number-sources.md` as `--report` and without a `report.json`
(the artifact could not be downloaded from the container). The path of the project is
shortened to its file name:

| # | check | state | evidence |
|---|---|---|---|
| 1 | STEP opens in >= 2 CAD programs | **not done** | FreeCAD: no report.json given (--step-interop-report); Onshape: docs/measurements/step-interop.md, 0 of 14 rows filled in, 14 rows hold TODO |
| 2 | every number in the HTML report has a source | **not done** | plate.mrcast: 206 numbers, 2 with TODO(source), 0 unclassified (class d, for information) by tools/report_number_audit.py |
| 3 | hot spot check | pending (A) | partner A's part, not checked here |

Check 1 stays `not done` until the Onshape table is filled in, whatever FreeCAD shows. The two
`TODO(source)` numbers of check 2 are the largest distance and the solidification modulus;
`docs/measurements/report-number-sources.md` lists every number of the report with its class.
