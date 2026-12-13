"""Tests of tools/m1_acceptance_report.py on synthetic inputs: every state of every row.

The inputs are written in the test: a ``report.json`` shaped like the one of
``tools/step_interop_freecad.py``, a Markdown file with an Onshape table shaped like the one
of ``docs/measurements/step-interop.md``, and small HTML reports. No customer file is used.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "m1_acceptance_report.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("m1_acceptance_report", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


tool = _load_tool()
State = tool.State

# --- synthetic inputs -----------------------------------------------------------------------


def _row(check: str, file: str, problems: list[str] | None = None) -> dict[str, Any]:
    return {
        "check": check,
        "file": file,
        "solids": 1,
        "faces": 6,
        "volume_m3": 1.0,
        "expected_volume_m3": 1.0,
        "rel_diff": 0.0,
        "problems": problems or [],
    }


def _write_json(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.write_text(json.dumps({"freecad": "26.3.0", "rtol": 1e-6, "rows": rows}), "utf-8")
    return path


PASSING_ROWS = [
    _row("ours -> FreeCAD", "cube.AP214.step"),
    _row("FreeCAD -> ours", "cube.AP214.step"),
]

ONSHAPE_HEADER = (
    "| file | valid (import without error) | solids | faces | volume | notes |\n"
    "|---|---|---|---|---|---|\n"
)


def _write_onshape(path: Path, *rows: str, section: str = tool.ONSHAPE_SECTION) -> Path:
    body = "".join(f"{row}\n" for row in rows)
    path.write_text(
        f"# STEP\n\n{section}\n\nText.\n\n{ONSHAPE_HEADER}{body}\nAfter.\n\n## Next\n\n"
        "| file | valid |\n|---|---|\n| other | TODO |\n",
        encoding="utf-8",
    )
    return path


FILLED = "| cube.AP214 | yes | 1 | 6 | 0.001 | none |"
TODO_ROW = "| cube.AP242 | TODO | TODO | TODO | TODO | TODO |"
INVALID = "| cube.AP242 | no | 0 | 0 | - | import error |"

SOURCES = (
    "<h2>Sources and validity ranges</h2><table><tr><th>Analysis</th><th>Quantity</th>"
    "<th>Source</th><th>Method</th><th>Range</th></tr>"
    "<tr><td>1</td><td>Largest distance</td><td>{source}</td><td>m v4</td><td>none</td></tr>"
    "</table>"
)


def _html(*, source: str = "ownmethod", unclassified: bool = False) -> str:
    analysis = (
        '<h2 id="analysis-1">Analysis</h2><table><tr><th>Largest distance</th>'
        '<td><span data-si="0.0114">11.4</span> mm</td></tr>'
        '<tr><th>Volume</th><td><span data-si="0.0002">200</span> cm3</td></tr></table>'
    )
    extra = "<p>Voxels: 1234</p>" if unclassified else ""
    return f"<html><body>{analysis}{extra}{SOURCES.format(source=source)}</body></html>"


@pytest.fixture
def onshape_done(tmp_path: Path) -> Path:
    return _write_onshape(tmp_path / "step-interop.md", FILLED)


# --- check 1 ----------------------------------------------------------------------------------


def test_step_done_when_freecad_passes_and_onshape_filled(
    tmp_path: Path, onshape_done: Path
) -> None:
    report = _write_json(tmp_path / "report.json", PASSING_ROWS)
    check = tool.check_step_programs(report, onshape_done)
    assert check.state is State.DONE
    assert "2 of 2 rows pass" in check.evidence
    assert "1 of 1 rows filled in" in check.evidence


def test_step_not_done_without_report_json(onshape_done: Path) -> None:
    check = tool.check_step_programs(None, onshape_done)
    assert check.state is State.NOT_DONE
    assert "no report.json given" in check.evidence


def test_step_not_done_when_report_json_is_missing(tmp_path: Path, onshape_done: Path) -> None:
    check = tool.check_step_programs(tmp_path / "missing.json", onshape_done)
    assert check.state is State.NOT_DONE
    assert "missing.json does not exist" in check.evidence


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{not json", "cannot read"),
        ("[]", "has no list of rows"),
        ('{"rows": [1]}', "has no list of rows"),
    ],
)
def test_step_not_done_when_report_json_is_bad(
    tmp_path: Path, onshape_done: Path, content: str, reason: str
) -> None:
    path = tmp_path / "report.json"
    path.write_text(content, encoding="utf-8")
    check = tool.check_step_programs(path, onshape_done)
    assert check.state is State.NOT_DONE
    assert reason in check.evidence


def test_step_not_done_when_a_freecad_row_fails(tmp_path: Path, onshape_done: Path) -> None:
    rows = [*PASSING_ROWS, _row("ours -> FreeCAD", "sphere.AP242.step", ["faces: got 2"])]
    check = tool.check_step_programs(_write_json(tmp_path / "r.json", rows), onshape_done)
    assert check.state is State.NOT_DONE
    assert "2 of 3 rows pass" in check.evidence
    assert "failed: ours -> FreeCAD sphere.AP242.step" in check.evidence


@pytest.mark.parametrize("problems", ["missing", None])
def test_step_not_done_when_a_row_has_no_problems_list(
    tmp_path: Path, onshape_done: Path, problems: str | None
) -> None:
    row = _row("ours -> FreeCAD", "cube.AP214.step")
    if problems == "missing":
        del row["problems"]
    else:
        row["problems"] = None
    check = tool.check_step_programs(_write_json(tmp_path / "r.json", [row]), onshape_done)
    assert check.state is State.NOT_DONE


@pytest.mark.parametrize("rows", [[], [_row("FreeCAD -> ours", "cube.AP214.step")]])
def test_step_not_done_without_a_forward_freecad_row(
    tmp_path: Path, onshape_done: Path, rows: list[dict[str, Any]]
) -> None:
    check = tool.check_step_programs(_write_json(tmp_path / "r.json", rows), onshape_done)
    assert check.state is State.NOT_DONE
    assert "0 'ours -> FreeCAD' rows" in check.evidence


def test_step_not_done_when_an_onshape_row_holds_todo(tmp_path: Path) -> None:
    doc = _write_onshape(tmp_path / "doc.md", FILLED, TODO_ROW)
    report = _write_json(tmp_path / "report.json", PASSING_ROWS)
    check = tool.check_step_programs(report, doc)
    assert check.state is State.NOT_DONE
    assert "1 of 2 rows filled in, 1 rows hold TODO" in check.evidence


def test_a_todo_in_the_notes_column_alone_is_not_done(tmp_path: Path) -> None:
    doc = _write_onshape(tmp_path / "doc.md", "| t1.AP214 | yes | 1 | 5 | 0.003 | TODO (x) |")
    assert not tool.onshape_part(doc).done


def test_step_not_done_when_onshape_says_the_file_is_not_valid(tmp_path: Path) -> None:
    doc = _write_onshape(tmp_path / "doc.md", FILLED, INVALID)
    report = _write_json(tmp_path / "report.json", PASSING_ROWS)
    check = tool.check_step_programs(report, doc)
    assert check.state is State.NOT_DONE
    assert "1 filled rows not 'yes' in 'valid'" in check.evidence


def test_onshape_valid_is_case_insensitive(tmp_path: Path) -> None:
    doc = _write_onshape(tmp_path / "doc.md", "| cube.AP214 | Yes | 1 | 6 | 0.001 | none |")
    assert tool.onshape_part(doc).done


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("# STEP\n\nNo section.\n", "no table under"),
        (
            f"{tool.ONSHAPE_SECTION}\n\nNo table yet.\n\n## Next\n\n| a |\n|---|\n| b |\n",
            "no table",
        ),
        (f"{tool.ONSHAPE_SECTION}\n\n| file | ok |\n|---|---|\n| a | yes |\n", "no 'valid' column"),
    ],
)
def test_onshape_not_done_without_a_usable_table(tmp_path: Path, text: str, reason: str) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(text, encoding="utf-8")
    part = tool.onshape_part(doc)
    assert not part.done
    assert reason in part.evidence


def test_onshape_table_without_a_separator_line_is_not_a_table(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(f"{tool.ONSHAPE_SECTION}\n\n| file | valid |\n| a | yes |\n", "utf-8")
    part = tool.onshape_part(doc)
    assert not part.done
    assert "no table under" in part.evidence


def test_onshape_not_done_when_the_file_is_missing(tmp_path: Path) -> None:
    part = tool.onshape_part(tmp_path / "missing.md")
    assert not part.done
    assert "cannot read" in part.evidence


def test_onshape_table_stops_at_the_next_section(tmp_path: Path) -> None:
    header, rows = tool.onshape_rows(_write_onshape(tmp_path / "d.md", FILLED).read_text("utf-8"))
    assert header[0] == "file"
    assert rows == [["cube.AP214", "yes", "1", "6", "0.001", "none"]]


def test_the_repository_onshape_table_is_found() -> None:
    """The real table in docs/measurements/step-interop.md is parsed (any fill state)."""
    header, rows = tool.onshape_rows(tool.STEP_INTEROP_DOC.read_text(encoding="utf-8"))
    assert header[0] == "file"
    assert rows
    assert any(name.lower().startswith(tool.ONSHAPE_VALID_COLUMN) for name in header)


# --- check 2 ----------------------------------------------------------------------------------


def test_sources_done_when_every_number_has_a_source(tmp_path: Path) -> None:
    path = tmp_path / "report.html"
    path.write_text(_html(), encoding="utf-8")
    check = tool.check_report_sources(path)
    assert check.state is State.DONE, check.evidence
    assert "0 with TODO(source), 0 unclassified" in check.evidence


def test_sources_not_done_with_todo_source(tmp_path: Path) -> None:
    path = tmp_path / "report.html"
    path.write_text(_html(source="TODO(source): no source recorded"), encoding="utf-8")
    check = tool.check_report_sources(path)
    assert check.state is State.NOT_DONE
    assert "1 with TODO(source), 0 unclassified" in check.evidence


def test_unclassified_numbers_are_shown_but_do_not_decide(tmp_path: Path) -> None:
    path = tmp_path / "report.html"
    path.write_text(_html(unclassified=True), encoding="utf-8")
    check = tool.check_report_sources(path)
    assert check.state is State.DONE
    assert "0 with TODO(source), 1 unclassified (class d, for information)" in check.evidence


@pytest.mark.parametrize("text", ["", "<html><body><p>No numbers here.</p></body></html>"])
def test_sources_not_done_when_the_report_has_no_numbers(tmp_path: Path, text: str) -> None:
    path = tmp_path / "empty.html"
    path.write_text(text, encoding="utf-8")
    check = tool.check_report_sources(path)
    assert check.state is State.NOT_DONE, check.evidence
    assert ": 0 numbers," in check.evidence
    assert "the report has no numbers" in check.evidence


def test_sources_not_done_when_the_project_is_damaged(tmp_path: Path) -> None:
    path = tmp_path / "broken.mrcast"
    path.write_bytes(b"not a zip archive")
    check = tool.check_report_sources(path)
    assert check.state is State.NOT_DONE
    assert "cannot read" in check.evidence


def test_sources_not_done_without_a_report() -> None:
    check = tool.check_report_sources(None)
    assert check.state is State.NOT_DONE
    assert "no report given" in check.evidence


def test_sources_not_done_when_the_report_cannot_be_read(tmp_path: Path) -> None:
    check = tool.check_report_sources(tmp_path / "missing.html")
    assert check.state is State.NOT_DONE
    assert "cannot read" in check.evidence


# --- check 3 ----------------------------------------------------------------------------------


def test_hot_spots_is_always_pending_a() -> None:
    assert tool.check_hot_spots().state is State.PENDING_A


# --- report and exit code ----------------------------------------------------------------------


def _done_inputs(tmp_path: Path) -> list[str]:
    report = _write_json(tmp_path / "report.json", PASSING_ROWS)
    doc = _write_onshape(tmp_path / "doc.md", FILLED)
    html = tmp_path / "report.html"
    html.write_text(_html(), encoding="utf-8")
    return [
        "--step-interop-report",
        str(report),
        "--onshape-table",
        str(doc),
        "--report",
        str(html),
    ]


def test_main_exits_0_when_only_partner_a_is_pending(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "m1.md"
    assert tool.main([*_done_inputs(tmp_path), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "Summary: 2 done, 1 pending (A)." in printed
    assert out.read_text(encoding="utf-8") == printed


def test_main_exits_1_when_a_check_is_not_done(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = _write_onshape(tmp_path / "doc.md", TODO_ROW)
    assert tool.main(["--onshape-table", str(doc)]) == 1
    captured = capsys.readouterr()
    assert "| 1 | STEP opens in >= 2 CAD programs | **not done** |" in captured.out
    assert "| 3 | hot spot check | pending (A) |" in captured.out
    assert "Summary: 2 not done, 1 pending (A)." in captured.out
    assert "M1 acceptance not done" in captured.err
