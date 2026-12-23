"""Coverage gaps (round 3, L9) for ``tools/hot_spot_convergence_report.py``: argument checks."""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "hot_spot_convergence_report.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hot_spot_convergence_report", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


@pytest.mark.parametrize("text", ["0", "-1.5", "nan", "inf"])
def test_positive_option_rejects_zero_negative_and_non_finite(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="must be positive and finite"):
        tool._positive(text)


def test_positive_option_accepts_a_finite_positive_number() -> None:
    assert tool._positive("2.5") == 2.5


def test_parser_rejects_a_non_positive_voxel_size() -> None:
    with pytest.raises(SystemExit):
        tool.build_parser().parse_args(["--voxel-mm", "0"])


def test_main_refuses_fewer_than_one_thread_before_any_study() -> None:
    with pytest.raises(SystemExit) as excinfo:
        tool.main(["--threads", "0"])
    assert excinfo.value.code == "--threads must be at least 1"


def test_main_reports_an_invalid_t0_geometry_as_an_exit_message() -> None:
    # The wall must be thinner than the solid; t0_cases raises ValueError, main exits with it.
    with pytest.raises(SystemExit) as excinfo:
        tool.main(["--t0-size-mm", "10", "--t0-wall-mm", "20"])
    assert excinfo.value.code == "the T0 wall must be thinner than the T0 size"
