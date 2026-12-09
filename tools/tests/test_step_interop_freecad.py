"""Tests for the FreeCAD-independent part of ``tools/step_interop_freecad.py``."""

import importlib.util
import math
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "step_interop_freecad.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("step_interop_freecad", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


EXPECTED = {"solids": 1, "faces": 10, "volume_m3": 4.0e-4}


def test_models_include_the_placeholder_solids(tool: ModuleType) -> None:
    assert {"t1_placeholder", "t4_placeholder"} <= set(tool._models())


def test_models_include_the_two_riser_casting_and_the_riser_solids(tool: ModuleType) -> None:
    assert {"casting_with_two_risers", "riser_solids"} <= set(tool._models())


def test_relative_difference(tool: ModuleType) -> None:
    assert tool.relative_difference(1.0, 1.0) == 0.0
    assert tool.relative_difference(1.5, 1.0) == pytest.approx(0.5)
    assert tool.relative_difference(0.0, 0.0) == 0.0
    assert tool.relative_difference(1e-9, 0.0) == math.inf


def test_matching_measurement_passes(tool: ModuleType) -> None:
    measured = {"valid": True, "solids": 1, "faces": 10, "volume_m3": 4.0e-4 * (1 + 1e-9)}
    assert tool.compare_measurement(measured, EXPECTED, 1e-6) == []


def test_every_kind_of_mismatch_is_reported(tool: ModuleType) -> None:
    measured = {"valid": False, "solids": 2, "faces": 11, "volume_m3": 4.1e-4}
    problems = tool.compare_measurement(measured, EXPECTED, 1e-6)
    assert len(problems) == 4
    assert any("not valid" in p for p in problems)
    assert any(p.startswith("solids") for p in problems)
    assert any(p.startswith("faces") for p in problems)
    assert any(p.startswith("volume") for p in problems)


def test_nan_volume_fails(tool: ModuleType) -> None:
    measured = {"solids": 1, "faces": 10, "volume_m3": math.nan}
    assert tool.compare_measurement(measured, EXPECTED, 1e-6)


def test_valid_key_is_optional(tool: ModuleType) -> None:
    assert tool.compare_measurement(dict(EXPECTED), EXPECTED, 1e-6) == []


def test_markdown_marks_failures(tool: ModuleType) -> None:
    row = {
        "check": "ours -> FreeCAD",
        "file": "a.AP214.step",
        "solids": 1,
        "faces": 10,
        "volume_m3": 4e-4,
        "expected_volume_m3": 4e-4,
        "rel_diff": 0.0,
        "problems": [],
    }
    bad = dict(row, problems=["solids: got 2, expected 1"])
    text = tool.render_markdown([row, bad], "0.21.2", 1e-6)
    assert "FreeCAD 0.21.2" in text
    assert "| pass |" in text
    assert "FAIL: solids: got 2, expected 1" in text
