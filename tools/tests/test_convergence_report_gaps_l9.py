"""Coverage gaps (round 3, L9) for ``tools/convergence_report.py``: formatting and options."""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "convergence_report.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("convergence_report", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def test_percent_marks_missing_and_infinite_values() -> None:
    assert tool._percent(None) == "-"
    assert tool._percent(float("inf")) == "inf"
    assert tool._percent(float("nan")) == "inf"
    assert tool._percent(0.0125) == "1.250 %"


@pytest.mark.parametrize("text", ["0", "-0.5", "nan", "-inf"])
def test_positive_option_rejects_non_positive_and_non_finite(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="must be positive and finite"):
        tool._positive(text)


def test_positive_option_returns_the_parsed_float() -> None:
    assert tool._positive("0.75") == 0.75


def test_main_refuses_zero_threads_before_reading_any_mesh() -> None:
    with pytest.raises(SystemExit) as excinfo:
        tool.main(["--threads", "0"])
    assert excinfo.value.code == "--threads must be at least 1"


def test_main_reports_a_missing_mesh_file_by_name(tmp_path: Path) -> None:
    absent = tmp_path / "gone.stl"
    with pytest.raises(SystemExit) as excinfo:
        tool.main([str(absent)])
    assert excinfo.value.code == f"mesh file(s) not found: {absent}"
