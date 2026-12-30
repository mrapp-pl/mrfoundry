"""Tests for ``tools/measure_hot_spot_check.py``: cases with a known answer, with the solver."""

from __future__ import annotations

import functools
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from mrfoundry.mesh import MaterialCategory
from mrfoundry.workflow import Circumstance, Verdict

TOOL = Path(__file__).resolve().parents[1] / "measure_hot_spot_check.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    """The tool, which runs each simulation once for all tests of this module."""
    spec = importlib.util.spec_from_file_location("measure_hot_spot_check", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    vars(module)["simulate"] = functools.cache(module.simulate)
    return module


def test_a_cube_in_even_sand_freezes_last_in_its_middle(tool: ModuleType) -> None:
    found = tool.measure("cube", "conductive", 5.0)
    assert all(check.verdict is Verdict.AGREES for check in found.checks)
    assert found.connectivity_matters is False


@pytest.mark.parametrize(
    ("shape", "sand", "reason", "spots"),
    [
        ("cube, strong chill", "medium", Circumstance.CHILL, 1),
        ("two cubes, 10 mm sand", "conductive", Circumstance.THIN_SAND, 2),
    ],
)
def test_cases_where_the_geometry_must_be_wrong(
    tool: ModuleType, shape: str, sand: str, reason: Circumstance, spots: int
) -> None:
    # A chill pushes the last metal away from it, hot sand draws it to itself.
    check = tool.measure(shape, sand, 5.0).checks[0]
    assert check.verdict is Verdict.DISAGREES
    assert check.pairs == ()
    assert len(check.unmatched_hot_spots) == len(check.unmatched_regions) == spots
    assert all(reason in left.circumstances for left in check.unmatched_hot_spots)
    x_m = sorted(left.centroid_m[0] for left in check.unmatched_regions)
    if spots == 1:
        assert x_m[0] > 0.03  # the chill is at x < 0, the middle at 30 mm
    else:
        assert 0.025 < x_m[0] < 0.05  # the sand is at 50 to 60 mm, the middles at 25 and 85 mm
        assert 0.06 < x_m[1] < 0.085


def test_a_mirrored_chill_gives_a_mirrored_result(tool: ModuleType) -> None:
    low, high = (
        tool.measure(shape, "conductive", 5.0).checks[0]
        for shape in ("cube, strong chill", "cube, strong chill, mirrored")
    )
    assert low.sensitivity == high.sensitivity
    (one,), (other,) = low.unmatched_regions, high.unmatched_regions
    assert one.nearest_distance_m == pytest.approx(other.nearest_distance_m)
    assert one.centroid_m[0] - 0.03 == pytest.approx(0.03 - other.centroid_m[0])
    assert one.solid_by_s == pytest.approx(other.solid_by_s)


def test_a_tilted_bar_freezes_last_on_its_axis(tool: ModuleType) -> None:
    # The geometry prefers no place on the axis, so a place on it is no proof.
    check = tool.measure("bar, tilted", "conductive", 5.0).checks[0]
    (pair,) = check.pairs
    assert pair.extended
    assert check.verdict is Verdict.UNDECIDED
    assert all(Circumstance.PARTNER_TAKEN in left.circumstances for left in check.unmatched_regions)


def test_a_dumbbell_freezes_last_in_both_ends_and_the_large_one_later(tool: ModuleType) -> None:
    check = tool.measure("dumbbell", "conductive", 5.0).checks[0]
    assert check.unmatched_hot_spots == check.unmatched_regions == ()
    large, small = check.pairs
    assert large.inscribed_radius_m > small.inscribed_radius_m
    assert large.seen_s > small.solid_by_s
    assert check.order_agreements == 1


def test_a_t_junction_freezes_last_where_the_walls_meet(tool: ModuleType) -> None:
    check = tool.measure("T junction", "conductive", 5.0).checks[0]
    assert len(check.pairs) == 1
    assert check.verdict is Verdict.UNDECIDED  # the geometry gives the whole line of the junction


def test_a_plate_with_a_chilled_edge_is_no_agreement(tool: ModuleType) -> None:
    # The last metal moves away from the chill at x < 0, but stays in the middle plane.
    run, regions = tool.simulate("plate, chilled edge", "medium", 5.0)
    check = tool.compare(run, regions).checks[0]
    (pair,) = check.pairs
    last = regions[0].regions[pair.region].last_to_freeze
    assert last.centroid_m[0] > 0.07  # the middle is at 60 mm
    assert Circumstance.CHILL in pair.circumstances
    assert check.verdict is Verdict.UNDECIDED


def test_thick_metal_beside_a_thin_section_draws_the_last_metal_to_the_step(
    tool: ModuleType,
) -> None:
    # The 40 mm section heats the 60 mm cube from +x and sand cools it on all other sides.
    check = tool.measure("stepped plate", "conductive", 5.0).checks[0]
    (left,) = check.unmatched_regions
    assert left.centroid_m[0] > 0.045  # the middle of the cube is at 30 mm, the step at 60 mm
    assert left.nearest_zone == 1


def test_the_exact_field_gives_the_same_place_and_the_true_distance(tool: ModuleType) -> None:
    run, regions = tool.simulate("cube", "conductive", 10.0)
    casting = run.domain.voxel_grid(MaterialCategory.CASTING)
    surface = tool.voxel_surface(casting)
    assert surface.volume_m3 == pytest.approx(0.06**3)  # positive: the triangles face outward
    # 6 cells across: the centers next to the middle are 25 mm from the nearest face.
    assert tool.exact_field(casting).max_m == pytest.approx(0.025)
    (bare,), (exact,) = (
        tool.compare(run, regions, given).checks[0].pairs for given in (False, True)
    )
    assert bare.distance_m == pytest.approx(exact.distance_m)
    assert not tool.along_the_grid(tool.SHAPES["bar, tilted"])
    assert not tool.along_the_grid(tool.SHAPES["square block, round bore"])


def test_the_way_to_the_last_metal_points_away_from_the_chill(tool: ModuleType) -> None:
    even, _ = tool.simulate("cube", "conductive", 5.0)
    share, later, way_m = tool.last_metal(even)
    assert share == pytest.approx(1.0)
    assert later == 0.0
    assert way_m == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)
    low, high = (
        tool.last_metal(tool.simulate(shape, "conductive", 5.0)[0])
        for shape in ("cube, strong chill", "cube, strong chill, mirrored")
    )
    assert low[0] == pytest.approx(high[0])
    assert 0.8 < low[0] < 0.98
    assert low[1] == pytest.approx(high[1])
    assert 0.0 < low[1] < 0.5
    assert low[2][0] == pytest.approx(-high[2][0])
    assert low[2][0] > 0.01
    assert low[2][1:] == pytest.approx((0.0, 0.0), abs=1e-9)


@pytest.mark.parametrize("cell_mm", ["7", "0", "-5", "20"])
def test_cells_that_change_the_shapes_are_refused(tool: ModuleType, cell_mm: str) -> None:
    with pytest.raises(SystemExit):
        tool.main(["--cell-mm", cell_mm])
