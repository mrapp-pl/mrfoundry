"""Tests of the check that a voxel grid resolves the whole solid (thin walls that vanish)."""

import math
from dataclasses import replace

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import MIN_VOXELS_ACROSS_WALL, generate_voxel_grid, layout_voxel_grid
from mrfoundry.mesh.fill_check import (
    FINER_INPUT_ADVICE,
    UNRESOLVED_SURFACE_QUANTITY,
    UNRESOLVED_SURFACE_TOLERANCE,
    VOLUME_DEVIATION_QUANTITY,
    VOLUME_DEVIATION_RTOL,
    _Boundary,
    check_fill,
    fill_check_warnings,
    sections_thinner_than,
)
from mrfoundry.mesh.generate import (
    DEFAULT_ALIGNMENT,
    MAX_ESTIMATE_PASSES,
    WALL_ESTIMATE_QUANTITY,
    GeneratedVoxelGrid,
    _denser_spacing,
    _FillSource,
)
from mrfoundry.mesh.resolution import WallEstimate

T0_SOLIDS = [
    (t0.plate(0.02, 0.2, 0.15), 0.02),
    (t0.l_junction(0.02, 0.1, 0.08), 0.02),
    (t0.t_junction(0.02, 0.12, 0.08, 0.1), 0.02),
    (t0.x_junction(0.02, 0.12, 0.1), 0.02),
    (t0.cube(0.1), 0.1),
    (t0.sphere(0.05), 0.1),
    (t0.cylinder(0.05, 0.1), 0.1),
]
"""T0 solids with the thickness of their thinnest wall (the edge or the diameter for the
compact ones)."""

MIN_RESOLUTION_VOXELS_ACROSS = (4.0, 4.25, 4.5, 4.75)
"""Voxels across the thinnest wall of the minimum-resolution grids of the tolerance."""

# The largest volume deviation measured on those grids, as stated in the fill_check
# module docstring (the sphere with 4 voxels across its diameter), and the precision of
# the stated value.
MEASURED_MAX_VOLUME_DEVIATION = 0.240
STATED_PRECISION = 0.0005

# Accuracy of the automatic estimate of a resolved wall, in voxels (the bound the generate
# module docstring states for flat walls).
AUTO_WALL_ERROR_VOXELS = 0.75

ROTATIONS = [
    (math.radians(30.0), (0.0, 1.0, 0.0)),
    (0.6, (1.0, 1.0, 0.3)),
    (0.9, (0.2, 1.0, 0.7)),
    (2.1, (-0.4, 0.3, 1.0)),
]
"""The oblique orientations of test_generate.py."""

HOUSING_WALL_M = 0.006
FIN_THICKNESS_M = 0.005


def _rotated(mesh: SurfaceMesh, angle_rad: float, axis: tuple[float, float, float]) -> SurfaceMesh:
    """``mesh`` rotated by ``angle_rad`` about ``axis`` through the origin (Rodrigues)."""
    k = np.asarray(axis, dtype=np.float64) / np.linalg.norm(axis)
    cross = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    rotation = np.eye(3) + math.sin(angle_rad) * cross + (1.0 - math.cos(angle_rad)) * cross @ cross
    return SurfaceMesh.from_arrays(mesh.vertices_m @ rotation.T, mesh.faces, merge_vertices=False)


Box = tuple[tuple[float, float, float], tuple[float, float, float]]


def _surface_mesh(boxes: list[Box]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _open_housing() -> SurfaceMesh:
    """Open housing of 300 x 200 x 150 mm with 6 mm walls and a 100 mm boss (issue #21)."""
    w, d, h, t = 0.3, 0.2, 0.15, HOUSING_WALL_M
    return _surface_mesh(
        [
            ((0.0, 0.0, 0.0), (w, d, t)),
            ((0.0, 0.0, 0.0), (t, d, h)),
            ((w - t, 0.0, 0.0), (w, d, h)),
            ((0.0, 0.0, 0.0), (w, t, h)),
            ((0.0, d - t, 0.0), (w, d, h)),
            ((0.1, 0.05, t), (0.2, 0.15, t + 0.1)),
        ]
    )


def _block_with_fin(x_m: float) -> SurfaceMesh:
    """A 200 mm cube with a 5 mm thick, 150 mm tall fin on top at ``x_m`` (issue #21)."""
    return _surface_mesh(
        [
            ((0.0, 0.0, 0.0), (0.2, 0.2, 0.2)),
            ((x_m, 0.0, 0.2), (x_m + FIN_THICKNESS_M, 0.2, 0.35)),
        ]
    )


def _fill_warnings(generated: GeneratedVoxelGrid) -> dict[str, float | None]:
    quantities = {VOLUME_DEVIATION_QUANTITY, UNRESOLVED_SURFACE_QUANTITY}
    return {w.quantity: w.value for w in generated.warnings if w.quantity in quantities}


def _check_resolved_wall(generated: GeneratedVoxelGrid, thickness_m: float) -> None:
    """The thin wall is on the returned grid and estimated, without warnings."""
    assert not generated.warnings
    assert generated.estimate_stable is True
    assert generated.fill_check is not None
    assert generated.fill_check.resolved
    assert generated.thinnest_wall_m is not None
    h = generated.grid.max_spacing_m
    assert thickness_m / h >= MIN_VOXELS_ACROSS_WALL
    assert abs(generated.thinnest_wall_m - thickness_m) <= AUTO_WALL_ERROR_VOXELS * h
    assert generated.grid.cell_count <= generated.max_cells


def test_t0_solids_at_the_minimum_resolution_are_resolved() -> None:
    # The measurement behind VOLUME_DEVIATION_RTOL and UNRESOLVED_SURFACE_TOLERANCE (for the
    # surface and the gap share).
    largest_deviation = 0.0
    for solid, thickness_m in T0_SOLIDS:
        for rotation in [None, *ROTATIONS]:
            mesh = solid.mesh if rotation is None else _rotated(solid.mesh, *rotation)
            for across in MIN_RESOLUTION_VOXELS_ACROSS:
                generated = generate_voxel_grid(
                    mesh, thickness_m / across, thinnest_wall_m=thickness_m
                )
                fill = generated.fill_check
                assert fill is not None
                assert fill.unresolved_surface_fraction == 0.0
                assert fill.unresolved_gap_fraction == 0.0
                assert not _fill_warnings(generated)
                assert fill.volume_deviation is not None
                largest_deviation = max(largest_deviation, abs(fill.volume_deviation))
    assert largest_deviation == pytest.approx(MEASURED_MAX_VOLUME_DEVIATION, abs=STATED_PRECISION)
    assert largest_deviation < VOLUME_DEVIATION_RTOL


@pytest.mark.parametrize("solid", [s for s, _ in T0_SOLIDS], ids=lambda s: s.name)
def test_t0_solids_with_automatic_spacing_pass_the_check(solid: t0.T0Solid) -> None:
    generated = generate_voxel_grid(solid.mesh)
    assert not generated.warnings
    assert generated.fill_check is not None
    assert generated.fill_check.resolved
    assert all(p.fill_check.resolved for p in generated.estimate_passes)


def test_open_housing_is_refined_until_its_walls_are_resolved() -> None:
    # Issue #21: the 6 mm walls fall between the voxel centers of the first passes, which
    # see only the boss; the estimate used to settle on it (90 mm) without a warning.
    generated = generate_voxel_grid(_open_housing())
    first = generated.estimate_passes[0]
    assert not first.fill_check.resolved
    assert first.fill_check.volume_deviation is not None
    assert first.fill_check.volume_deviation < -VOLUME_DEVIATION_RTOL
    assert first.fill_check.unresolved_surface_fraction > UNRESOLVED_SURFACE_TOLERANCE
    _check_resolved_wall(generated, HOUSING_WALL_M)


@pytest.mark.parametrize(
    "x_m",
    [0.1071, pytest.param(0.1, marks=pytest.mark.slow)],
    ids=["x107.1mm", "x100mm"],
)
def test_a_thin_fin_is_found_wherever_it_lies(x_m: float) -> None:
    # Issue #21: at x = 107.1 mm the fin fell between the voxel centers of every pass and
    # the estimate settled on the block (stable, without a warning); at x = 100 mm it was
    # found. The fin carries only 1.8 % of the volume, so the surface check catches it.
    generated = generate_voxel_grid(_block_with_fin(x_m))
    first = generated.estimate_passes[0]
    assert first.fill_check.volume_resolved
    assert not first.fill_check.surface_resolved
    _check_resolved_wall(generated, FIN_THICKNESS_M)


def test_an_explicit_spacing_that_loses_the_walls_warns() -> None:
    mesh = _open_housing()
    generated = generate_voxel_grid(mesh, 0.015)
    # The grid is kept as requested, and both measures say that the walls are missing.
    assert generated.grid.max_spacing_m == pytest.approx(0.015)
    warnings = _fill_warnings(generated)
    assert set(warnings) == {VOLUME_DEVIATION_QUANTITY, UNRESOLVED_SURFACE_QUANTITY}
    deviation = warnings[VOLUME_DEVIATION_QUANTITY]
    assert deviation is not None
    assert deviation < -0.5
    fill = generated.fill_check
    assert fill is not None
    assert deviation == fill.volume_deviation
    assert fill.voxel_volume_m3 == generated.grid.volume_m3
    assert fill.mesh_volume_m3 == pytest.approx(mesh.volume_m3)
    for warning in generated.warnings:
        if warning.quantity in warnings:
            assert warning.code is WarningCode.OUT_OF_RANGE
            assert warning.message.startswith("part of the solid is not resolved")
            assert FINER_INPUT_ADVICE in warning.message
            assert warning.valid_range is not None
            assert warning.value is not None
            assert not warning.valid_range.contains(warning.value)


def test_an_explicit_spacing_that_loses_the_walls_determines_no_thinnest_wall() -> None:
    # Wave-5 finding F3: on 15 mm voxels the 6 mm walls vanish and the estimate saw only
    # the 100 mm boss (90 mm, 6 voxels across), reported as if valid. It is not determined.
    generated = generate_voxel_grid(_open_housing(), 0.015)
    assert generated.thinnest_wall_source == "estimated"
    assert generated.thinnest_wall_m is None
    assert generated.thinnest_wall_uncertainty_m is None
    assert generated.voxels_across_thinnest_wall is None
    # The estimate on the grid stays in the result for the record, and the warnings say why.
    assert generated.wall_estimate is not None
    assert set(_fill_warnings(generated)) == {
        VOLUME_DEVIATION_QUANTITY,
        UNRESOLVED_SURFACE_QUANTITY,
    }
    assert {w.quantity for w in generated.warnings} == set(_fill_warnings(generated))
    generation = generated.to_provenance()["generation"]
    assert generation["thinnest_wall_m"] is None
    assert generation["fill_check"]["resolved"] is False


def test_a_given_wall_stays_given_when_the_grid_loses_part_of_the_solid() -> None:
    generated = generate_voxel_grid(_open_housing(), 0.015, thinnest_wall_m=HOUSING_WALL_M)
    assert generated.thinnest_wall_m == HOUSING_WALL_M
    assert generated.voxels_across_thinnest_wall == pytest.approx(0.4)
    assert set(_fill_warnings(generated)) == {
        VOLUME_DEVIATION_QUANTITY,
        UNRESOLVED_SURFACE_QUANTITY,
    }


def test_an_explicit_spacing_that_loses_a_fin_warns_by_the_surface() -> None:
    generated = generate_voxel_grid(_block_with_fin(0.1071), 0.025)
    # The lost fin is 1.8 % of the volume, well within the volume tolerance.
    assert set(_fill_warnings(generated)) == {UNRESOLVED_SURFACE_QUANTITY}


def test_a_given_thickness_that_is_too_large_warns() -> None:
    generated = generate_voxel_grid(_open_housing(), thinnest_wall_m=0.06)
    assert generated.thinnest_wall_source == "given"
    assert set(_fill_warnings(generated)) == {
        VOLUME_DEVIATION_QUANTITY,
        UNRESOLVED_SURFACE_QUANTITY,
    }


def test_a_cell_limit_that_stops_the_refinement_warns() -> None:
    generated = generate_voxel_grid(_open_housing(), max_cells=5_000)
    assert generated.grid.cell_count <= 5_000
    assert generated.estimate_stable is False
    assert len(generated.estimate_passes) <= MAX_ESTIMATE_PASSES
    quantities = {w.quantity for w in generated.warnings}
    assert {"spacing_m", WALL_ESTIMATE_QUANTITY, VOLUME_DEVIATION_QUANTITY} <= quantities
    assert UNRESOLVED_SURFACE_QUANTITY in quantities


def test_the_fill_check_is_in_the_provenance() -> None:
    generated = generate_voxel_grid(_block_with_fin(0.1071), 0.025)
    record = generated.to_provenance()["generation"]["fill_check"]
    assert record["resolved"] is False
    assert record["unresolved_surface_fraction"] > UNRESOLVED_SURFACE_TOLERANCE
    assert record["volume_deviation"] == pytest.approx(
        record["voxel_volume_m3"] / record["mesh_volume_m3"] - 1.0
    )
    passes = generate_voxel_grid(t0.cube(0.1).mesh).to_provenance()["generation"]
    assert all(p["fill_check"]["resolved"] for p in passes["estimate_passes"])


def test_the_surface_check_is_deterministic_and_exact_on_a_resolved_solid() -> None:
    solid = t0.cube(0.1)
    grid = generate_voxel_grid(solid.mesh, 0.01).grid
    first = check_fill(grid, solid.mesh.triangles_m, solid.mesh.volume_m3)
    again = check_fill(grid, solid.mesh.triangles_m, solid.mesh.volume_m3)
    assert first == again
    assert first.unresolved_surface_fraction == 0.0
    assert first.volume_deviation == pytest.approx(0.0, abs=1e-9)
    assert first.resolved
    assert not fill_check_warnings(first)


def test_the_surface_share_follows_the_area_of_the_lost_part() -> None:
    # Two equal plates far apart, one of them thinner than a voxel and off the voxel
    # centers: half of the surface (minus the thin plate's narrow sides) is lost.
    mesh = _surface_mesh(
        [
            ((0.0, 0.0, 0.0), (0.1, 0.1, 0.04)),
            ((0.0, 0.0, 0.0802), (0.1, 0.1, 0.0842)),
        ]
    )
    grid = generate_voxel_grid(mesh, 0.01).grid
    fill = check_fill(grid, mesh.triangles_m, mesh.volume_m3)
    thin_area = 2 * 0.1 * 0.1 + 4 * 0.1 * 0.004
    total_area = mesh.area_m2
    assert fill.unresolved_surface_fraction == pytest.approx(thin_area / total_area, abs=0.01)


def test_the_faces_between_two_voids_do_not_make_the_lost_share_smaller() -> None:
    """A block with two voids that overlap, and a plate thinner than a voxel. The faces of one void
    within the other one have no metal on either side: they are no surface of the casting."""
    boxes: list[Box] = [
        ((0.0, 0.0, 0.0), (0.14, 0.14, 0.14)),
        ((0.02, 0.02, 0.02), (0.12, 0.12, 0.1)),
        ((0.03, 0.03, 0.04), (0.11, 0.11, 0.12)),
        ((0.0, 0.0, 0.1802), (0.14, 0.14, 0.1842)),
    ]
    bodies = [t0.boxes_union_mesh([box]) for box in boxes]
    first = np.cumsum([0, *(len(body.vertices) for body in bodies)])
    faces = [body.faces[:, ::-1] if k in (1, 2) else body.faces for k, body in enumerate(bodies)]
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([body.vertices for body in bodies]),
        np.concatenate([rows + k for rows, k in zip(faces, first, strict=False)]),
        merge_vertices=False,
    )
    lost_m2 = 2 * 0.14**2 + 4 * 0.14 * 0.004
    # The second void stands out of the first one by 20 mm.
    voids_m2 = 2 * 0.1**2 + 4 * 0.1 * 0.08 + 4 * 0.08 * 0.02
    surface_m2 = lost_m2 + 6 * 0.14**2 + voids_m2
    warnings = _fill_warnings(generate_voxel_grid(mesh, 0.01))
    assert warnings[UNRESOLVED_SURFACE_QUANTITY] == pytest.approx(lost_m2 / surface_m2, abs=0.003)


@pytest.mark.parametrize("volume", [0.0, -1.0, math.nan, math.inf])
def test_check_fill_rejects_a_bad_mesh_volume(volume: float) -> None:
    solid = t0.cube(0.1)
    grid = generate_voxel_grid(solid.mesh, 0.025).grid
    with pytest.raises(ValueError, match="mesh volume"):
        check_fill(grid, np.asarray(solid.mesh.triangles_m), volume)


def _plate_and_large_cube() -> tuple[SurfaceMesh, int]:
    """A plate of 2 mm and a cube apart from it with far more surface; the faces of the plate."""
    plate, cube = (
        t0.boxes_union_mesh([box])
        for box in (((0.0, 0.0, 0.0), (0.02, 0.02, 0.002)), ((0.1, 0.0, 0.0), (0.4, 0.3, 0.3)))
    )
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([plate.vertices, cube.vertices]),
        np.concatenate([plate.faces, cube.faces + len(plate.vertices)]),
    )
    return mesh, len(plate.faces)


def _inward_normals(mesh: SurfaceMesh) -> NDArray[np.float64]:
    corners = mesh.triangles_m
    normals = np.cross(corners[:, 2] - corners[:, 0], corners[:, 1] - corners[:, 0])
    unit: NDArray[np.float64] = normals / np.linalg.norm(normals, axis=1)[:, None]
    return unit


def test_surface_without_metal_does_not_hide_a_thin_section() -> None:
    mesh, plate_faces = _plate_and_large_cube()
    shares = [
        sections_thinner_than(
            mesh.triangles_m,
            _inward_normals(mesh),
            0.004,
            (0.004, 0.004, 0.004),
            has_material=has_material,
        ).fraction
        for has_material in (None, lambda _, faces: faces < plate_faces)
    ]
    assert shares[0] < UNRESOLVED_SURFACE_TOLERANCE
    assert shares[1] > 0.5


def test_every_thin_section_measure_leaves_surface_without_metal_out() -> None:
    mesh, plate_faces = _plate_and_large_cube()
    generated = generate_voxel_grid(mesh, 0.004)
    all_metal = _FillSource.of(mesh)
    bare_cube = replace(all_metal, has_material=lambda _, faces: faces < plate_faces)
    filled = all_metal.fill(layout_voxel_grid(mesh.bounds_m, 0.004, DEFAULT_ALIGNMENT))
    # The fill check, on the whole surface and by triangle.
    assert all_metal.check(filled, 0.004).sections_resolved
    assert not bare_cube.check(filled, 0.004).sections_resolved
    located = bare_cube.locate(generated.grid, 0.004)
    assert located.thin_section_samples is not None
    assert located.thin_section_samples[:plate_faces].any()
    assert not located.thin_section_samples[plate_faces:].any()
    # The section that the thinnest-wall estimate does not show.
    estimate = WallEstimate(max_distance_m=0.15, spacing_m=0.004, thickness_m=0.3)
    assert estimate.uncertainty_m is not None
    assert all_metal.thinner_section(generated.grid, estimate, 4.0) is None
    bare = bare_cube.thinner_section(generated.grid, estimate, 4.0)
    assert bare is not None
    assert not bare.within_tolerance
    # The denser spacing to propose: 4 voxels across the 2 mm of the plate, also where the section
    # was measured too thick at first.
    fill = replace(bare_cube.check(filled, 0.004), thin_section_target_m=0.003)
    edge, confirmed = _denser_spacing(bare_cube, mesh.bounds_m, DEFAULT_ALIGNMENT, fill, 4.0)
    assert confirmed
    assert edge == pytest.approx(0.0005, rel=0.02)


def test_a_grid_of_surface_without_metal_has_no_lost_surface_and_no_closed_gap() -> None:
    mesh, _ = _plate_and_large_cube()
    grid = generate_voxel_grid(mesh, 0.01).grid
    normals = _inward_normals(mesh)
    lost = check_fill(grid, mesh.triangles_m, 1.0, inward_normals=normals)
    assert lost.unresolved_surface_fraction > 0.0
    bare = check_fill(
        grid,
        mesh.triangles_m,
        1.0,
        inward_normals=normals,
        has_material=lambda points, _: np.zeros(len(points), dtype=bool),
    )
    assert bare.unresolved_surface_fraction == 0.0
    assert bare.unresolved_gap_fraction == 0.0


def test_a_closed_gap_between_surfaces_without_metal_is_not_counted() -> None:
    # Two cubes 1 mm apart, which 10 mm voxels join, and a plate that they lose.
    boxes = (
        ((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)),
        ((0.051, 0.0, 0.0), (0.1, 0.05, 0.05)),
        ((0.2, 0.0, 0.006), (0.25, 0.05, 0.007)),
    )
    solids = [t0.boxes_union_mesh([box]) for box in boxes]
    offsets = np.cumsum([0] + [len(solid.vertices) for solid in solids[:-1]])
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([solid.vertices for solid in solids]),
        np.concatenate([solid.faces + n for solid, n in zip(solids, offsets, strict=True)]),
    )
    source = _FillSource.of(mesh)
    filled = source.fill(layout_voxel_grid(mesh.bounds_m, 0.01, DEFAULT_ALIGNMENT))
    known = source.check(filled, None)
    assert known.unresolved_gap_fraction > UNRESOLVED_SURFACE_TOLERANCE
    assert known.unresolved_surface_fraction > UNRESOLVED_SURFACE_TOLERANCE
    # Metal only at the part of the first cube that is far from the gap.
    bare = replace(source, has_material=lambda points, _: points[:, 0] < 0.03)
    assert bare.check(filled, None).unresolved_gap_fraction == 0.0


def test_the_total_does_not_ask_again_about_points_on_the_boundary() -> None:
    points = np.arange(30, dtype=np.float64).reshape(10, 3)
    asked: list[int] = []

    def between_voids(some: NDArray[np.float64], _: NDArray[np.int64]) -> NDArray[np.bool_]:
        numbers = (some[:, 0] / 3).astype(np.int64)
        asked.extend(numbers.tolist())
        flags: NDArray[np.bool_] = numbers >= 7
        return flags

    boundary = _Boundary(points, np.arange(10), lambda some, _: some[:, 0] < 12.0, between_voids)
    assert boundary.of(np.arange(6)).tolist() == [True] * 4 + [False] * 2
    order = np.array([9, 0, 5, 3, 7, 6])
    assert boundary.in_total(order).tolist() == [False, True, True, True, False, True]
    assert asked == [9, 5, 7, 6]
