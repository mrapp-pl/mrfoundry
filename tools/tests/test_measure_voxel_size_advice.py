"""Tests for ``tools/measure_voxel_size_advice.py``."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

TOOL = Path(__file__).resolve().parents[1] / "measure_voxel_size_advice.py"


@pytest.fixture
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_voxel_size_advice", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_modulus_against_hand_values(tool: ModuleType) -> None:
    assert tool.modulus_mm(((0, 0, 48, 48),)) == pytest.approx(12.0)  # a / 4 of a long bar
    # Area 84 * 36 + 84 * 12 = 4032 mm2, perimeter 2 * (168 + 36) = 408 mm.
    assert tool.modulus_mm(((0, 0, 84, 36), (84, 0, 168, 12))) == pytest.approx(4032 / 408)


def test_every_face_lies_on_every_grid(tool: ModuleType) -> None:
    for castings, cases in tool.SETS.values():
        assert set(cases) <= set(tool.CASES)
        for casting in castings:
            areas = {
                np.count_nonzero(tool.metal_cells(casting, mm)[0]) * mm**2
                for mm in (*tool.GRIDS_MM, *tool.REFERENCE_MM)
            }
            assert len(areas) == 1


def test_the_sets_share_no_casting(tool: ModuleType) -> None:
    assert not set(tool.FIT) & set(tool.HOLD_OUT)


def test_a_point_between_cells(tool: ModuleType) -> None:
    field = np.array([[0.0, 1.0], [2.0, 3.0]])  # 2 i + j
    assert tool._between_cells(field, 0.5, 0.25) == pytest.approx(1.25)
    assert tool._between_cells(field, 1.0, 1.0) == 3.0


def test_the_thin_wall_freezes_first_and_a_coarse_grid_is_too_slow(tool: ModuleType) -> None:
    casting = ((0, 0, 48, 48), (48, 12, 96, 24))
    coarse = tool.freezing_times(casting, "contact 400", 12.0)
    finer = tool.freezing_times(casting, "contact 400", 6.0)
    for last, block, fin in (coarse, finer):
        assert last >= block > 2.0 * fin
    assert (coarse > finer).all()


def test_two_equal_blocks_freeze_alike(tool: ModuleType) -> None:
    casting = ((0, 0, 36, 36), (36, 12, 72, 24), (72, 0, 108, 36))
    _, left, _, right = tool.freezing_times(casting, "light metal", 6.0)
    assert left == pytest.approx(right, rel=1e-9)
