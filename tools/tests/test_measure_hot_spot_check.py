"""Tests for ``tools/measure_hot_spot_check.py``: cases with a known answer, with the solver."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from mrfoundry.workflow import Circumstance

TOOL = Path(__file__).resolve().parents[1] / "measure_hot_spot_check.py"


@pytest.fixture
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_hot_spot_check", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_a_cube_in_even_sand_freezes_last_in_its_middle(tool: ModuleType) -> None:
    found = tool.measure("cube", "conductive", 5.0)
    assert all(check.agrees for check in found.checks)
    assert found.connectivity_matters is False


@pytest.mark.parametrize(
    ("shape", "reason", "spots"),
    [
        ("cube, strong chill", Circumstance.CHILL, 1),
        ("two cubes, 10 mm sand", Circumstance.THIN_SAND, 2),
    ],
)
def test_cases_where_the_geometry_must_be_wrong(
    tool: ModuleType, shape: str, reason: Circumstance, spots: int
) -> None:
    # A chill pushes the last metal away from it, hot sand draws it to itself.
    check = tool.measure(shape, "conductive", 5.0).checks[0]
    assert check.pairs == ()
    assert len(check.unmatched_hot_spots) == len(check.unmatched_regions) == spots
    assert all(reason in left.circumstances for left in check.unmatched_hot_spots)
    x_m = sorted(left.centroid_m[0] for left in check.unmatched_regions)
    if spots == 1:
        assert x_m[0] > 0.03  # the chill is at x < 0, the middle at 30 mm
    else:
        assert 0.025 < x_m[0] < 0.05  # the sand is at 50 to 60 mm, the middles at 25 and 85 mm
        assert 0.06 < x_m[1] < 0.085
