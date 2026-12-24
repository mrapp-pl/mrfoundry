"""Tests for ``tools/measure_niyama.py``."""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "measure_niyama.py"


@pytest.fixture
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_niyama", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_exact_value_without_latent_heat_is_the_error_function_solution(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # T = 400 + 600 erf(u) with u = x / (2 sqrt(a t)) and a = 1e-4 m2/s gives
    # G = 600 exp(-u^2) / sqrt(pi a t) and -dT/dt = 600 exp(-u^2) u / (sqrt(pi) t), so
    # Ny = sqrt(600 exp(-u^2) / (sqrt(pi) a u)). The point lies at 710 K: erf(u) = 310 / 600.
    monkeypatch.setattr(tool, "LATENT_HEAT_J_PER_KG", 0.0)
    low, high = 0.0, 3.0
    for _ in range(80):
        middle = (low + high) / 2.0
        low, high = (middle, high) if math.erf(middle) < 310.0 / 600.0 else (low, middle)
    expected = math.sqrt(600.0 * math.exp(-(low**2)) / (math.sqrt(math.pi) * 1e-4 * low))
    exact = tool.exact_flat_value({700.0: 1.0, 800.0: 0.0}, 0.9)
    assert exact == pytest.approx(expected, rel=1e-4)


def test_the_tables_are_printed(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    case = (({600.0: 1.0, 800.0: 0.0}, 0.9),)
    for name in ("LINEAR_CASES", "STEEP_CASES", "CORNER_CASES"):
        monkeypatch.setattr(tool, name, case)
    monkeypatch.setattr(tool, "OTHER_CONDITIONS", ((*case[0], 590.0, 900.0),))
    monkeypatch.setattr(tool, "FLAT_DEPTH_M", 0.06)
    monkeypatch.setattr(tool, "FLAT_END_S", 5.0)
    monkeypatch.setattr(tool, "CYLINDER_CASES", (4,))
    assert tool.main([]) == 0
    printed = capsys.readouterr().out
    assert "## flat" in printed
    assert "| 600 K: 1, 800 K: 0 | 0.9 | 400 | 1000 | 200 |" in printed
    assert "| 600 K: 1, 800 K: 0 | 0.9 | 590 | 900 | 200 |" in printed
    assert "| 4 | 1 |" in printed
