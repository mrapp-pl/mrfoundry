"""Tests of the distance-field analysis: resolution check, timings and provenance."""

import functools
import json
from fractions import Fraction

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis import distance_analysis
from mrfoundry.analysis.distance_analysis import (
    ANALYSIS_NAME,
    ANALYSIS_VERSION,
    STAGE_DISTANCE_FIELD,
    STAGE_GRID_GENERATION,
    STAGE_INSCRIBED_RADIUS,
    STAGE_THINNEST_WALL,
    analyze_distance_field,
)
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.inscribed_radius import (
    INSCRIBED_RADIUS_ERROR_QUANTITY,
    inscribed_radius,
)
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import MIN_VOXELS_ACROSS_WALL, VoxelGrid, generate_voxel_grid
from mrfoundry.mesh.generate import CELL_LIMIT_QUANTITY
from mrfoundry.mesh.resolution import (
    EXPLICIT_INPUT_ADVICE,
    EXPLICIT_WALL_ADVICE,
    VOXELS_ACROSS_WALL_QUANTITY,
)

PLATE_THICKNESS_M = 0.02
PLATE = t0.plate(PLATE_THICKNESS_M, 0.12, 0.1)


def _wall_warnings(warnings: tuple[RuleWarning, ...]) -> list[RuleWarning]:
    return [w for w in warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY]


def test_fine_grid_resolves_the_plate_without_warnings() -> None:
    generated = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 8)
    analysis = analyze_distance_field(generated)

    assert not analysis.has_warnings
    assert analysis.wall_estimate is not None
    assert analysis.thinnest_wall_source == "estimated"
    assert analysis.thinnest_wall_m is not None
    h = analysis.grid.max_spacing_m
    assert abs(analysis.thinnest_wall_m - PLATE_THICKNESS_M) <= 1.5 * h
    count = analysis.voxels_across_thinnest_wall
    assert count is not None
    assert count == pytest.approx(analysis.thinnest_wall_m / h)
    assert count >= MIN_VOXELS_ACROSS_WALL
    # The field is the same as the one computed directly.
    np.testing.assert_array_equal(analysis.field.values_m, distance_field_m(generated).values_m)
    assert analysis.sampled_max_distance_m == analysis.field.max_m
    assert analysis.max_distance_m == pytest.approx(PLATE_THICKNESS_M / 2, abs=1e-3 * h)


def test_coarse_grid_warns_about_the_thinnest_wall() -> None:
    generated = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 2.5)
    analysis = analyze_distance_field(generated)

    warnings = _wall_warnings(analysis.warnings)
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert analysis.voxels_across_thinnest_wall is not None
    assert analysis.voxels_across_thinnest_wall < MIN_VOXELS_ACROSS_WALL
    assert warning.value == pytest.approx(analysis.voxels_across_thinnest_wall)
    # The generator's own wall warning is replaced, not duplicated.
    assert any(w.quantity == VOXELS_ACROSS_WALL_QUANTITY for w in generated.warnings)


@pytest.mark.parametrize("max_cells", [5_000, 100_000_000])
def test_a_rechecked_wall_asks_for_a_spacing_only_when_it_can_be_finer(max_cells: int) -> None:
    generated = generate_voxel_grid(PLATE.mesh, max_cells=max_cells)
    analysis = analyze_distance_field(generated, min_voxels_across_wall=1000)
    (warning,) = _wall_warnings(analysis.warnings)
    limited = any(w.quantity == CELL_LIMIT_QUANTITY for w in generated.warnings)
    assert limited == (max_cells == 5_000)
    assert warning.message.endswith(EXPLICIT_WALL_ADVICE if limited else EXPLICIT_INPUT_ADVICE)


def test_rechecked_given_wall_allows_the_rounding_of_the_grid() -> None:
    # Issue #239 finding 3: a 38 mm plate moved off the origin and rounded to float32 (as
    # read from an STL file) is 38.0000025 mm thick, so the bounding-box alignment makes a
    # requested spacing of t / 6 longer by about 7e-8 and a given 38 mm wall counts
    # 5.9999996 voxels. A different requirement than the generator's rechecks the count;
    # that recheck must allow the same rounding as the generator.
    plate = t0.plate(0.038, 0.026, 0.028).mesh
    moved = plate.vertices_m + np.array([0.276, -0.275, -0.2])
    vertices = moved.astype(np.float32).astype(np.float64)
    mesh = SurfaceMesh.from_arrays(vertices, plate.faces, merge_vertices=False)
    generated = generate_voxel_grid(mesh, 0.038 / 6, thinnest_wall_m=0.038)
    assert generated.voxels_across_thinnest_wall == pytest.approx(6.0, rel=1e-6)
    analysis = analyze_distance_field(generated, min_voxels_across_wall=6.0)
    assert not _wall_warnings(analysis.warnings)


def test_bare_grid_is_checked_with_the_default_minimum() -> None:
    grid = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 2.5).grid
    analysis = analyze_distance_field(grid)
    assert analysis.generated is None
    assert analysis.min_voxels_across_wall == MIN_VOXELS_ACROSS_WALL
    assert len(_wall_warnings(analysis.warnings)) == 1
    # A lower requirement removes the warning.
    relaxed = analyze_distance_field(grid, min_voxels_across_wall=1.0)
    assert not _wall_warnings(relaxed.warnings)


def test_given_wall_thickness_takes_precedence_over_the_estimate() -> None:
    generated = generate_voxel_grid(
        PLATE.mesh, PLATE_THICKNESS_M / 5, thinnest_wall_m=PLATE_THICKNESS_M / 2
    )
    analysis = analyze_distance_field(generated)
    assert analysis.thinnest_wall_source == "given"
    assert analysis.thinnest_wall_m == PLATE_THICKNESS_M / 2
    # A given thickness is used as given: there is no second, estimated value.
    assert analysis.wall_estimate is None
    assert len(_wall_warnings(analysis.warnings)) == 1


def test_empty_grid_warns_and_has_no_estimate() -> None:
    grid = VoxelGrid(
        mask=np.zeros((4, 4, 4), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(0.01, 0.01, 0.01)
    )
    analysis = analyze_distance_field(grid)
    assert analysis.wall_estimate is None
    assert analysis.thinnest_wall_m is None
    assert analysis.voxels_across_thinnest_wall is None
    assert [w.quantity for w in analysis.warnings] == ["inside_cells"]


def test_timings_are_recorded_per_stage() -> None:
    generated = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 6)
    analysis = analyze_distance_field(generated, grid_generation_s=0.25)
    # The generator estimated the thinnest wall, within the grid generation time.
    assert set(analysis.timings_s) == {
        STAGE_GRID_GENERATION,
        STAGE_DISTANCE_FIELD,
        STAGE_INSCRIBED_RADIUS,
    }
    bare = analyze_distance_field(generated.grid)
    assert set(bare.timings_s) == {STAGE_DISTANCE_FIELD, STAGE_THINNEST_WALL}
    assert analysis.timings_s[STAGE_GRID_GENERATION] == 0.25
    assert all(t >= 0.0 for t in analysis.timings_s.values())
    assert analysis.total_time_s == pytest.approx(sum(analysis.timings_s.values()))
    with pytest.raises(TypeError):
        analysis.timings_s[STAGE_GRID_GENERATION] = 1.0  # type: ignore[index]
    without = analyze_distance_field(generated)
    assert STAGE_GRID_GENERATION not in without.timings_s


def test_provenance_carries_the_grid_and_the_analysis() -> None:
    generated = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 2.5)
    analysis = analyze_distance_field(generated, grid_generation_s=0.1)
    record = analysis.to_provenance()
    json.dumps(record)
    assert record["grid"] == generated.to_provenance()
    assert record["analysis"]["name"] == ANALYSIS_NAME
    assert record["analysis"]["version"] == ANALYSIS_VERSION == "7"
    assert record["analysis"]["distance_reference"] == "surface"
    assert record["analysis"]["max_distance_m"] == analysis.max_distance_m
    assert record["analysis"]["voxels_across_thinnest_wall"] == (
        analysis.voxels_across_thinnest_wall
    )
    assert record["analysis"]["warnings"][0]["quantity"] == VOXELS_ACROSS_WALL_QUANTITY
    bare = analyze_distance_field(generated.grid).to_provenance()
    assert bare["grid"] == generated.grid.to_provenance()
    assert bare["analysis"]["distance_reference"] == "outside_voxel_center"


@pytest.mark.parametrize("name", ["min_voxels_across_wall", "grid_generation_s"])
@pytest.mark.parametrize("value", [True, False, np.True_, "6", 1.0 + 0.0j])
def test_a_bool_or_a_non_real_argument_is_rejected(name: str, value: object) -> None:
    # Issue #1610: True passed as 1 (and "6" as 6.0 voxels across the wall).
    grid = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 4).grid
    with pytest.raises(TypeError, match=f"{name} must be a real number"):
        analyze_distance_field(grid, **{name: value})  # type: ignore[arg-type]


# Real numbers beyond the float range (issue #1664). Python refuses to print an integer as long
# as 10**5000, so the message must not print the argument itself.
HUGE = [10**400, -(10**400), Fraction(10**400), 10**5000]
HUGE_IDS = ["10**400", "-10**400", "Fraction(10**400)", "10**5000"]


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("min_voxels_across_wall", "min_voxels_across_wall must be positive and finite"),
        ("grid_generation_s", "grid_generation_s must be finite and not negative"),
    ],
)
@pytest.mark.parametrize("huge", HUGE, ids=HUGE_IDS)
def test_an_argument_beyond_the_float_range_is_rejected_before_the_transform(
    name: str, message: str, huge: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Issue #1664: an integer or Fraction too large for a float raised OverflowError.
    def no_transform(*args: object, **kwargs: object) -> None:
        raise AssertionError("the distance transform ran")

    monkeypatch.setattr(distance_analysis, "distance_field_m", no_transform)
    grid = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 4).grid
    with pytest.raises(ValueError, match=message):
        analyze_distance_field(grid, **{name: huge})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "value", [3, np.int64(3), np.float32(2.6), np.float64(2.6), Fraction(13, 5)], ids=repr
)
def test_an_argument_of_another_real_type_is_used_and_recorded_as_its_float(value: float) -> None:
    grid = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 2.5).grid
    analysis = analyze_distance_field(grid, min_voxels_across_wall=value, grid_generation_s=value)
    as_float = float(value)
    assert type(analysis.min_voxels_across_wall) is float
    assert type(analysis.timings_s[STAGE_GRID_GENERATION]) is float
    record = json.loads(json.dumps(analysis.to_provenance()))["analysis"]
    assert record["min_voxels_across_wall"] == as_float
    assert record["timings_s"][STAGE_GRID_GENERATION] == as_float
    expected = analyze_distance_field(grid, min_voxels_across_wall=as_float)
    assert analysis.max_distance_m == expected.max_distance_m
    assert analysis.voxels_across_thinnest_wall == expected.voxels_across_thinnest_wall
    assert analysis.warnings == expected.warnings


def test_rejects_invalid_input() -> None:
    grid = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 4).grid
    with pytest.raises(TypeError):
        analyze_distance_field(np.ones((3, 3, 3), dtype=bool))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="min_voxels_across_wall"):
        analyze_distance_field(grid, min_voxels_across_wall=0.0)
    with pytest.raises(ValueError, match="grid_generation_s"):
        analyze_distance_field(grid, grid_generation_s=-1.0)
    with pytest.raises(ValueError, match="parallel"):
        analyze_distance_field(grid, parallel=0)


def test_the_thinnest_wall_uncertainty_is_carried_and_recorded() -> None:
    generated = generate_voxel_grid(PLATE.mesh, PLATE_THICKNESS_M / 8)
    analysis = analyze_distance_field(generated)
    assert analysis.thinnest_wall_uncertainty_m is not None
    assert analysis.thinnest_wall_uncertainty_m == generated.thinnest_wall_uncertainty_m
    record = analysis.to_provenance()["analysis"]
    assert record["thinnest_wall_uncertainty_m"] == analysis.thinnest_wall_uncertainty_m
    # A bare grid is estimated here, with the same stated uncertainty.
    bare = analyze_distance_field(generated.grid)
    assert bare.wall_estimate is not None
    assert bare.thinnest_wall_uncertainty_m == bare.wall_estimate.uncertainty_m
    assert bare.thinnest_wall_uncertainty_m == analysis.thinnest_wall_uncertainty_m
    # A given wall has none.
    given = analyze_distance_field(generate_voxel_grid(PLATE.mesh, thinnest_wall_m=0.02))
    assert given.thinnest_wall_uncertainty_m is None


def test_the_maximum_distance_is_searched_between_the_voxel_centers() -> None:
    """A cube with an even number of voxels has no voxel center in its middle (issue #1068)."""
    generated = generate_voxel_grid(t0.cube(0.1).mesh, 0.0125)
    analysis = analyze_distance_field(generated)
    assert analysis.max_distance_m == pytest.approx(0.05, abs=1e-3 * 0.0125)
    assert analysis.sampled_max_distance_m == pytest.approx(0.05 - 0.00625, rel=1e-6)
    assert analysis.sampled_max_distance_m == analysis.field.max_m
    assert analysis.warnings == ()
    recorded = analysis.to_provenance()["analysis"]
    assert recorded["max_distance_m"] == analysis.max_distance_m
    assert recorded["sampled_max_distance_m"] == analysis.sampled_max_distance_m
    assert 0.0 < recorded["max_distance_error_m"] <= 1.001e-3 * 0.0125


def test_without_a_surface_the_maximum_distance_is_that_of_the_field() -> None:
    grid = generate_voxel_grid(t0.cube(0.1).mesh, 0.0125).grid
    analysis = analyze_distance_field(grid)
    assert analysis.inscribed is None
    assert analysis.max_distance_m == analysis.sampled_max_distance_m == analysis.field.max_m
    assert analysis.to_provenance()["analysis"]["max_distance_error_m"] is None


def test_a_wide_bound_of_the_radius_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rule 11: the warning of the search is one of the analysis."""
    monkeypatch.setattr(
        distance_analysis,
        "inscribed_radius",
        functools.partial(inscribed_radius, max_program_cubes=0),
    )
    tube = trimesh.creation.annulus(r_min=0.04, r_max=0.05, height=0.04, sections=64)
    sleeve = SurfaceMesh.from_arrays(tube.vertices, tube.faces)
    analysis = analyze_distance_field(generate_voxel_grid(sleeve, 0.004))
    assert INSCRIBED_RADIUS_ERROR_QUANTITY in [w.quantity for w in analysis.warnings]
