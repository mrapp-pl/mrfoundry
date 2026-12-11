"""Tests for ``tools/hot_spot_convergence_report.py``."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "hot_spot_convergence_report", TOOLS / "hot_spot_convergence_report.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def test_small_cube_report(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    tool = _load_tool()
    out = tmp_path / "hot-spots.json"
    status = tool.main(
        [
            "--t0-solids",
            "cube",
            "--t0-size-mm",
            "40",
            "--t0-wall-mm",
            "16",
            "--voxel-mm",
            "8",
            "--out",
            str(out),
        ]
    )
    assert status == 0
    text = capsys.readouterr().out
    assert "### Hot spots at h and h/2" in text
    assert "| T0 cube |" in text
    record = json.loads(out.read_text(encoding="utf-8"))
    assert [r["case"] for r in record] == ["T0 cube"]
    counts = record[0]["convergence"]["comparison"]["counts"]
    assert counts["coarse"] >= 1
    assert counts["fine"] >= 1
    assert "| max offset [mm] | offset limit [mm] |" in text
    # The real run: its table row carries the same counts as the JSON.
    row = next(line for line in text.splitlines() if line.startswith("| T0 cube |"))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[3] == str(counts["coarse"])
    assert cells[4] == str(counts["fine"])


class _Match:
    def __init__(self, offset_m: float, limit_m: float, converged: bool = True) -> None:
        self.offset_m = offset_m
        self.offset_limit_m = limit_m
        self.position_converged = converged


class _Grid:
    def __init__(self, spacing_m: float) -> None:
        self.spacing_m = (spacing_m, spacing_m, spacing_m)


class _Side:
    def __init__(self, spacing_m: float) -> None:
        self.grid = _Grid(spacing_m)


class _Warning:
    message = "position moved"


class _Result:
    """Just the attributes ``format_report`` reads."""

    def __init__(self, matches: list[_Match], max_shift_m: float | None) -> None:
        self.comparison = type(
            "Cmp",
            (),
            {
                "matches": matches,
                "coarse_count": 5,
                "fine_count": 7,
                "unmatched_coarse": [],
                "unmatched_fine": [1],
                "max_shift_m": max_shift_m,
                "agrees": True,
            },
        )()
        self.study = type("Study", (), {"coarse": _Side(0.005), "fine": _Side(0.0025)})()
        self.warnings = [_Warning()]


def test_format_report_shows_offsets_and_hides_float_residues() -> None:
    tool = _load_tool()
    # shift 28.34 mm with offsets 1.5 mm and 2.4e-17 m (2.4e-14 mm) against a limit of 12.3 mm
    result = _Result([_Match(0.0015, 0.0123), _Match(2.4e-17, 0.0123)], 0.02834)
    lines = tool.format_report([("T0 x", result)]).splitlines()
    header = [c.strip() for c in lines[2].strip("|").split("|")]
    assert "max offset [mm]" in header
    assert "offset limit [mm]" in header
    row = [c.strip() for c in lines[4].strip("|").split("|")]
    cells = dict(zip(header, row, strict=True))
    assert cells["max shift [mm]"] == "28.34"
    assert cells["max offset [mm]"] == "1.5"
    assert cells["offset limit [mm]"] == "12.3"
    assert cells["positions converged"] == "2 of 2"
    assert "- T0 x: position moved" in lines[-1]
    only_residue = tool.format_report([("T0 y", _Result([_Match(2.4e-17, 0.0123)], 2.4e-17))])
    row = [c.strip() for c in only_residue.splitlines()[4].strip("|").split("|")]
    cells = dict(zip(header, row, strict=True))
    assert cells["max shift [mm]"] == "0"
    assert cells["max offset [mm]"] == "0"
    assert "e-" not in only_residue


def test_format_report_without_matches_shows_dashes() -> None:
    tool = _load_tool()
    text = tool.format_report([("T0 z", _Result([], None))])
    assert "| - | - | - | 0 of 0 |" in text


def test_refuses_an_h_half_grid_that_is_not_finer(capsys: pytest.CaptureFixture[str]) -> None:
    # A spacing larger than the cube: both grids end up with the same spacing (issue #733).
    tool = _load_tool()
    with pytest.raises(SystemExit) as excinfo:
        tool.main(["--t0-solids", "cube", "--voxel-mm", "500"])
    message = str(excinfo.value.code)
    assert message.startswith("T0 cube: the fine grid")
    assert "must be finer than the coarse grid" in message
    assert "\n" not in message
    assert capsys.readouterr().out == ""
