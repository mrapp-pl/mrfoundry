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
