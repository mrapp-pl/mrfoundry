"""Tests for ``tools/measure_voxel_size_advice.py``."""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest
from numpy.typing import NDArray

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
    for jobs in tool.jobs_of_sets().values():
        for casting in {casting for casting, _ in jobs}:
            areas = {
                np.count_nonzero(tool.metal_cells(casting, mm)[0]) * mm**2
                for mm in (*tool.GRIDS_MM, *tool.REFERENCE_MM)
            }
            assert len(areas) == 1


def test_the_sets_share_no_casting(tool: ModuleType) -> None:
    sets = [set(tool.WALLS), set(tool.OTHER_WALLS), set(tool.BARS)]
    assert len(set.union(*sets)) == sum(map(len, sets))


def test_the_random_set_repeats_itself(tool: ModuleType) -> None:
    first = tool.random_jobs()
    assert first == tool.random_jobs()
    assert len(first) == tool.RANDOM_CASES


def test_the_errors_against_a_made_up_solver(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The error falls with the power log2(3) of the voxel size, so that a grid twice as fine has
    # a third of it: (t(3) - t(1.5)) / 2 is then exactly what t(1.5) still lacks.
    def times(casting: object, given: object, mm: float) -> NDArray[np.float64]:
        return np.array([100.0 + mm ** math.log2(3.0), 40.0 + 2.0 * mm ** math.log2(3.0)])

    monkeypatch.setattr(tool, "freezing_times", times)
    found = tool.rows(((0, 0, 48, 48),), tool.CASES["contact 400"])
    assert [row.modulus_voxels for row in found] == pytest.approx([1.0, 2.0, 3.0, 4.0])
    assert [row.half_walls_voxels[0] for row in found] == pytest.approx([2.0, 4.0, 6.0, 8.0])
    assert found[1].last == pytest.approx(6.0 ** math.log2(3.0) / 100.0)
    assert found[1].local[0] == pytest.approx(2.0 * 6.0 ** math.log2(3.0) / 40.0)
    assert found[0].reference_step == pytest.approx(1.5 ** math.log2(3.0) / 100.0)


def test_the_report_counts(tool: ModuleType) -> None:
    found = [
        tool.Row(2.0, (3.0,), 0.2, (0.3,), 0.01),
        tool.Row(3.5, (5.0,), 0.07, (0.12,), -0.02),
        tool.Row(4.5, (6.0,), 0.03, (0.04,), 0.0),
        tool.Row(1.5, (7.0,), 0.02, (0.02,), 0.0),
    ]
    text = "\n".join(tool.report("made up", found))
    assert "made up: 4 runs; finest grid against the reference at most 2.0%" in text
    assert "above 2.25 voxels: 2 runs, last time +3.0% to +7.0%, worst wall +12.0%" in text
    assert "last time, modulus: 1 above 10%, all at 2.00 voxels or less, with 1 of 3" in text
    assert "last time, modulus: 2 above 5%, all at 3.50 voxels or less, with 1 of 2" in text
    assert "walls, half of that wall: 2 above 10%, all at 5.00 voxels or less, with 0 of 2" in text


def test_a_point_between_cells(tool: ModuleType) -> None:
    field = np.array([[0.0, 1.0], [2.0, 3.0]])  # 2 i + j
    assert tool._between_cells(field, 0.5, 0.25) == pytest.approx(1.25)
    assert tool._between_cells(field, 1.0, 1.0) == 3.0


def test_the_thin_wall_freezes_first_and_a_coarse_grid_is_too_slow(tool: ModuleType) -> None:
    casting = ((0, 0, 48, 48), (48, 12, 96, 24))
    coarse = tool.freezing_times(casting, tool.CASES["contact 400"], 12.0)
    finer = tool.freezing_times(casting, tool.CASES["contact 400"], 6.0)
    for last, block, fin in (coarse, finer):
        assert last >= block > 2.0 * fin
    assert (coarse > finer).all()


def test_two_equal_blocks_freeze_alike(tool: ModuleType) -> None:
    casting = ((0, 0, 36, 36), (36, 12, 72, 24), (72, 0, 108, 36))
    _, left, _, right = tool.freezing_times(casting, tool.CASES["light metal"], 6.0)
    assert left == pytest.approx(right, rel=1e-9)
