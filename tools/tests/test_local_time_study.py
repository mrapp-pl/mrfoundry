"""Tests of tools/local_time_study.py: its bodies, its averages and one short run."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest


@pytest.fixture(scope="module")
def study() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "local_time_study.py"
    spec = importlib.util.spec_from_file_location("local_time_study", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_joint_is_a_t_with_sand_on_its_open_sides(study: ModuleType) -> None:
    ids = study.joint()
    assert ids.shape == (16, 26, 1)
    # A flange of 10 x 4 cells and a web of 2 x 10 more, both cut through their middle at x = 0.
    assert np.count_nonzero(ids == study.METAL) == 10 * 4 + 2 * 10
    assert np.all(ids[0, 6:20, 0] == study.METAL)
    assert np.all(ids[-1] == study.SAND)


def test_the_chill_touches_the_plate_on_one_side(study: ModuleType) -> None:
    ids = study.beside_a_chill()[:, 0, 0]
    assert np.all(ids[:4] == study.SAND)
    assert np.all(ids[4:8] == study.CHILL)
    assert np.all(ids[8:12] == study.METAL)
    assert np.all(ids[12:] == study.SAND)


def test_a_fine_field_is_averaged_over_the_coarse_cells(study: ModuleType) -> None:
    fine = np.arange(16, dtype=np.float64).reshape(4, 4, 1)
    # The first 2 x 2 block holds 0, 1, 4 and 5.
    np.testing.assert_array_equal(
        study._mean_over(fine, (2, 2, 1))[..., 0], [[2.5, 4.5], [10.5, 12.5]]
    )


def test_the_cells_are_sorted_by_the_width_of_their_zone(study: ModuleType) -> None:
    outcome = study.Outcome(np.array([0.1, 3.0, 5.0, np.nan]), np.array([9.0, 2.0, 1.0, 7.0]), True)
    lines = study.by_width([outcome])
    assert "| 0 to 0.25 | 1 | +9 | +9 | +9 | +9 |" in lines
    assert "| 1 to 4 | 1 | +2 | +2 | +2 | +2 |" in lines
    assert not any("+7" in line for line in lines)


def test_the_parts_are_kept_apart(study: ModuleType) -> None:
    names = [[case.name for case in study.cases(part)] for part in ("set", "test", "all")]
    assert (len(names[0]), len(names[1])) == (15, 10)
    assert names[2] == names[0] + names[1]
    assert len(set(names[2])) == 25


def test_the_share_of_a_step_is_the_solid_fraction_left_for_it(study: ModuleType) -> None:
    # One percent of the heat is left at the upper end of the last 0.1 K.
    curve = study.cases("step")[0].solid_fraction
    assert list(curve.values()) == [1.0, 0.99, 0.0]
    np.testing.assert_allclose(np.diff(list(curve)), [0.1, 79.9])


def test_a_narrow_range_has_a_thinner_zone(study: ModuleType) -> None:
    middle = []
    for range_k in (100.0, 10.0):
        result, voxels = study.run(study.Case("plate", study.plate(), study.straight(range_k)), 1)
        assert np.count_nonzero(np.isfinite(result.solidification_time_s)) == voxels.size == 2
        middle.append(float(np.median(voxels)))
    assert middle[0] > 4.0 > middle[1]
