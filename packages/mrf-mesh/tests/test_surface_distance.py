"""Tests of the exact distance from voxel centers to the surface of the solid (issue #1067).

Fictitious solids only. The exact distances are closed forms of boxes; the check against an
independent brute-force oracle on the T0 solids and on random solids is in
``packages/mrf-analysis/tests/test_distance_oracle.py``.
"""

from __future__ import annotations

import dataclasses
import itertools
from collections.abc import Sequence

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.mesh import Alignment, GeneratedVoxelGrid, VoxelGrid, generate_voxel_grid
from mrfoundry.mesh import surface_distance as module
from mrfoundry.mesh.surface_distance import (
    MIN_INSIDE_DISTANCE_M,
    NO_TRIANGLE,
    CellDistance,
    SurfaceDistance,
    nearest_triangle,
    surface_distance,
)

type Point = tuple[float, float, float]
type Box = tuple[Point, Point]

FLOAT32_RTOL = 2.0**-24
"""Rounding a distance once to float32 changes it by at most this fraction."""
NOISE_M = 1e-15
"""Float64 rounding of a distance at coordinates of about 0.1 m, with a margin."""
CONTACT_NOISE_M = 1e-7
"""Uncertainty of a cut next to a contact: the contact tolerance of ``material_surface``,
1e-6 of a diagonal of below 0.1 m."""


def _bodies(*boxes: Box, inverted: Sequence[int] = ()) -> SurfaceMesh:
    """One mesh of separate closed boxes; those in ``inverted`` are voids."""
    vertices, faces, offset = [], [], 0
    for number, box in enumerate(boxes):
        solid = trimesh.creation.box(bounds=np.array(box))
        corners = np.asarray(solid.faces)
        vertices.append(np.asarray(solid.vertices))
        faces.append((corners[:, ::-1] if number in inverted else corners) + offset)
        offset += len(solid.vertices)
    return SurfaceMesh.from_arrays(
        np.concatenate(vertices), np.concatenate(faces), merge_vertices=False
    )


def _centers(grid: VoxelGrid) -> NDArray[np.float64]:
    """Centers of the inside voxels, in the order of ``grid.mask``."""
    return np.column_stack([grid.centers_m(a)[i] for a, i in enumerate(np.nonzero(grid.mask))])


def _rectangle_distance_m(
    points: NDArray[np.float64], lo: NDArray[np.float64], hi: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Distance to an axis-aligned rectangle in space (a box of zero thickness on an axis)."""
    gap = np.maximum(np.maximum(lo - points, points - hi), 0.0)
    distance: NDArray[np.float64] = np.linalg.norm(gap, axis=1)
    return distance


def _union_distance_m(points: NDArray[np.float64], boxes: Sequence[Box]) -> NDArray[np.float64]:
    """Distance to the surface of the union of boxes, without any mesh.

    The planes of all box faces cut space into cells. The surface is made of the rectangles
    between a cell in the union and one outside it.
    """
    corners = np.array(boxes)
    cuts = [np.unique(corners[:, :, axis]) for axis in range(3)]
    shape = [len(c) + 1 for c in cuts]
    # The first and last cell of each axis lie beyond the outer planes, outside the union.
    full = np.zeros(shape, dtype=bool)
    for cell in itertools.product(*(range(1, n - 1) for n in shape)):
        middle = np.array([0.5 * (cuts[a][cell[a] - 1] + cuts[a][cell[a]]) for a in range(3)])
        full[cell] = bool(np.any(np.all((middle > corners[:, 0]) & (middle < corners[:, 1]), 1)))
    best = np.full(len(points), np.inf)
    for axis in range(3):
        change = np.diff(full.astype(np.int8), axis=axis)
        for step in np.argwhere(change != 0):
            lo, hi = np.empty(3), np.empty(3)
            for a in range(3):
                if a == axis:
                    lo[a] = hi[a] = cuts[a][step[a]]
                else:
                    lo[a], hi[a] = cuts[a][step[a] - 1], cuts[a][step[a]]
            best = np.minimum(best, _rectangle_distance_m(points, lo, hi))
    return best


def _distance(
    mesh: SurfaceMesh, spacing_m: float, parallel: int = 1
) -> tuple[GeneratedVoxelGrid, SurfaceDistance]:
    generated = generate_voxel_grid(
        mesh, spacing_m, alignment=Alignment.none(), thinnest_wall_m=0.01
    )
    return generated, surface_distance(generated.grid, mesh, parallel=parallel)


def test_a_box_against_the_closed_form() -> None:
    lo, hi = np.array([-0.03, -0.01, 0.0]), np.array([0.05, 0.02, 0.04])
    mesh = t0.boxes_union_mesh([(tuple(lo), tuple(hi))])
    surface = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    generated, result = _distance(surface, 0.0021)
    grid = generated.grid
    points = _centers(grid)
    exact = np.minimum(points - lo, hi - points).min(axis=1)
    values = result.distance_m[grid.mask]
    assert np.all(np.abs(values.astype(np.float64) - exact) <= FLOAT32_RTOL * exact + NOISE_M)
    assert np.all(result.distance_m[~grid.mask] == 0.0)
    assert np.all(result.triangle[~grid.mask] == NO_TRIANGLE)
    # The triangle is one the distance is reached on.
    corner = surface.triangles_m[result.triangle[grid.mask]]
    normal = np.cross(corner[:, 1] - corner[:, 0], corner[:, 2] - corner[:, 0])
    normal /= np.linalg.norm(normal, axis=1, keepdims=True)
    height = np.abs(np.einsum("nk,nk->n", points - corner[:, 0], normal))
    np.testing.assert_allclose(height, exact, rtol=0.0, atol=NOISE_M)


def test_the_arrays_have_the_documented_types_and_are_read_only() -> None:
    generated, result = _distance(t0.cube(0.02).mesh, 0.003)
    assert result.distance_m.dtype == np.float32
    assert result.triangle.dtype == np.int32
    assert result.distance_m.shape == result.triangle.shape == generated.grid.shape
    assert not result.distance_m.flags.writeable
    assert not result.triangle.flags.writeable


def test_threads_and_block_size_do_not_change_the_result(monkeypatch: pytest.MonkeyPatch) -> None:
    mesh = t0.sphere(0.02, subdivisions=3).mesh
    _, one = _distance(mesh, 0.0017)
    _, many = _distance(mesh, 0.0017, parallel=5000)  # more than the query takes
    monkeypatch.setattr(module, "_QUERY_POINTS", 97)
    _, blocks = _distance(mesh, 0.0017, parallel=2)
    for other in (many, blocks):
        np.testing.assert_array_equal(one.distance_m, other.distance_m)
        np.testing.assert_array_equal(one.triangle, other.triangle)


def test_a_center_on_the_surface_is_positive() -> None:
    """The voxel fill counts a center on a lower face as inside; its distance is 0."""
    mesh = t0.cube(0.02).mesh
    low = mesh.bounds_m[0]
    spacing = 0.0025
    # Centers at low + k * spacing: the first layer of centers lies on the lower faces.
    origin = low - 1.5 * spacing
    inside = np.zeros((11, 11, 11), dtype=bool)
    inside[1:9, 1:9, 1:9] = True
    grid = VoxelGrid(
        mask=inside,
        origin_m=(float(origin[0]), float(origin[1]), float(origin[2])),
        spacing_m=(spacing,) * 3,
    )
    result = surface_distance(grid, mesh)
    np.testing.assert_array_equal(result.distance_m > 0.0, inside)
    assert result.distance_m[1, 4, 4] <= NOISE_M
    assert result.distance_m[inside].min() >= MIN_INSIDE_DISTANCE_M


UNIONS: dict[str, tuple[Box, ...]] = {
    # A riser on a block: contact over a part of the block's top.
    "standing": (((0.0, 0.0, 0.0), (0.05, 0.04, 0.03)), ((0.01, 0.01, 0.03), (0.03, 0.03, 0.06))),
    # The same with the riser flush with one side of the block.
    "flush": (((0.0, 0.0, 0.0), (0.05, 0.04, 0.03)), ((0.0, 0.01, 0.03), (0.02, 0.03, 0.06))),
    # The riser reaches into the block.
    "sunk": (((0.0, 0.0, 0.0), (0.05, 0.04, 0.03)), ((0.01, 0.01, 0.017), (0.03, 0.03, 0.06))),
    # Two bodies that share a whole face.
    "stacked": (((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)), ((0.0, 0.0, 0.03), (0.03, 0.03, 0.05))),
    # Neither bar has a corner inside the other.
    "crossing": (
        ((-0.04, -0.007, -0.006), (0.04, 0.007, 0.006)),
        ((-0.008, -0.04, -0.004), (0.008, 0.04, 0.004)),
    ),
    # One body inside another adds nothing.
    "swallowed": (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.01, 0.01, 0.01), (0.03, 0.02, 0.03))),
    # Three bodies that overlap pairwise.
    "three": (
        ((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)),
        ((0.013, 0.011, 0.017), (0.05, 0.045, 0.041)),
        ((0.021, -0.01, 0.009), (0.037, 0.019, 0.025)),
    ),
}


@pytest.mark.parametrize("name", UNIONS)
def test_the_distance_is_to_the_surface_of_the_union(name: str) -> None:
    boxes = UNIONS[name]
    mesh = _bodies(*boxes)
    generated, result = _distance(mesh, 0.00213)
    grid = generated.grid
    points = _centers(grid)
    exact = _union_distance_m(points, boxes)
    values = result.distance_m[grid.mask].astype(np.float64)
    assert np.abs(values - exact).max() <= CONTACT_NOISE_M
    # The inner faces would have made it smaller: the case tests something.
    each = np.min(
        [
            np.abs(np.minimum(points - np.array(lo), np.array(hi) - points).min(axis=1))
            for lo, hi in boxes
        ],
        axis=0,
    )
    assert np.any(exact > each + 1e-3)


def test_a_void_bounds_the_metal() -> None:
    outer, void = UNIONS["swallowed"]
    mesh = _bodies(outer, void, inverted=[1])
    generated, result = _distance(mesh, 0.00213)
    points = _centers(generated.grid)
    to_outer = np.minimum(points - np.array(outer[0]), np.array(outer[1]) - points).min(axis=1)
    gap = np.maximum(np.maximum(np.array(void[0]) - points, points - np.array(void[1])), 0.0)
    exact = np.minimum(to_outer, np.linalg.norm(gap, axis=1))
    values = result.distance_m[generated.grid.mask].astype(np.float64)
    assert np.all(np.abs(values - exact) <= FLOAT32_RTOL * exact + NOISE_M)


def test_the_triangle_of_a_cut_face_is_its_row_in_the_mesh() -> None:
    boxes = UNIONS["standing"]
    mesh = _bodies(*boxes)
    generated, result = _distance(mesh, 0.00213)
    rows = np.unique(result.triangle[generated.grid.mask])
    assert rows.min() >= 0
    assert rows.max() < len(mesh.faces)
    # No nearest point lies on the riser's foot, which has metal on both sides.
    foot = np.flatnonzero(np.all(mesh.triangles_m[:, :, 2] == 0.03, axis=1))
    foot = foot[foot >= len(mesh.faces) // 2]
    assert len(foot) == 2
    assert not np.isin(foot, rows).any()


def test_a_mesh_of_another_model_is_refused() -> None:
    generated, _ = _distance(t0.cube(0.02).mesh, 0.003)
    with pytest.raises(ValueError, match="does not fit in the voxel grid"):
        surface_distance(generated.grid, t0.cube(0.05).mesh)


def test_thread_count_below_one_is_refused() -> None:
    mesh = t0.cube(0.02).mesh
    with pytest.raises(ValueError, match="threads"):
        _distance(mesh, 0.003, parallel=0)


def test_the_generated_grid_carries_its_surface_mesh() -> None:
    mesh = t0.cube(0.02).mesh
    generated = generate_voxel_grid(mesh, 0.003)
    assert generated.surface_mesh is mesh
    without = dataclasses.replace(generated, surface_mesh=None)
    assert without == generated  # not part of the comparison, nor of the provenance
    assert "surface_mesh" not in repr(generated)
    assert without.to_provenance() == generated.to_provenance()


def test_the_nearest_triangle_of_a_few_points() -> None:
    """The one of the grid for bodies apart; for bodies that overlap or touch also an internal
    face, always one of the body that holds the point."""
    boxes: list[Box] = [
        ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
        ((0.05, 0.0, 0.0), (0.09, 0.03, 0.03)),
    ]
    apart = _bodies(*boxes)
    generated = generate_voxel_grid(apart, 0.004)
    whole = surface_distance(generated.grid, apart)
    np.testing.assert_array_equal(
        nearest_triangle(apart, _centers(generated.grid)), whole.triangle[generated.grid.mask]
    )

    # The first box touches a third one and holds a fourth in its metal.
    joined = _bodies(
        *boxes,
        ((-0.02, 0.01, 0.01), (0.0, 0.03, 0.03)),
        ((0.015, 0.015, 0.015), (0.025, 0.025, 0.025)),
    )
    generated = generate_voxel_grid(joined, 0.004)
    outer = surface_distance(generated.grid, joined).triangle[generated.grid.mask]
    raw = nearest_triangle(joined, _centers(generated.grid))
    assert np.any(raw != outer)
    body = separate_bodies(joined)
    assert set(body.tolist()) == {0, 1}
    np.testing.assert_array_equal(body[raw], body[outer])


CELL_BARS: dict[str, tuple[Box, ...]] = {
    # In mm. The wall is 1.5 voxels thick; the two bodies are 0.3 mm apart.
    "bar": (((0.0, 0.0, 0.0), (21.0, 21.0, 40.0)),),
    "thin wall": (((0.0, 0.0, 0.0), (30.0, 24.0, 3.0)),),
    "two bodies": (
        ((0.0, 0.0, 0.0), (15.0, 18.0, 20.0)),
        ((15.3, 0.0, 0.0), (28.3, 18.0, 20.0)),
    ),
}


@pytest.mark.parametrize("name", CELL_BARS)
@pytest.mark.parametrize("rounded", [False, True])
def test_the_largest_distance_in_a_cell_is_compared_with_a_limit(name: str, rounded: bool) -> None:
    """Against the closed form of boxes, sampled in every cell: ``is_above`` misses a limit by at
    most 1/128 of a voxel diagonal, and ``search_m`` is never too large."""
    boxes = [
        ((x0 / 1e3, y0 / 1e3, z0 / 1e3), (x1 / 1e3, y1 / 1e3, z1 / 1e3))
        for (x0, y0, z0), (x1, y1, z1) in CELL_BARS[name]
    ]
    turn = Rotation.from_euler("xyz", (25.0, -40.0, 33.0), degrees=True)
    flat = _bodies(*boxes)
    vertices = turn.apply(flat.vertices_m)
    if rounded:
        vertices = vertices.astype(np.float32).astype(np.float64)
    mesh = SurfaceMesh.from_arrays(vertices, flat.faces, merge_vertices=False)
    grid = generate_voxel_grid(mesh, 0.002).grid
    centers = _centers(grid)
    distance = surface_distance(grid, mesh).distance_m[grid.mask].astype(np.float64)

    # The distance inside a box is the smallest one to its six faces. A sample outside the box
    # of its center does not count.
    ticks = np.linspace(-0.5, 0.5, 17)
    samples = np.array(list(itertools.product(ticks, repeat=3))) * np.asarray(grid.spacing_m)
    own = turn.inv().apply(centers)
    low = np.full(len(centers), -np.inf)
    for box in (np.array(corners) for corners in boxes):
        in_box = np.flatnonzero(np.all((own > box[0]) & (own < box[1]), axis=1))
        points = turn.inv().apply((centers[in_box, None] + samples).reshape(-1, 3))
        faces = np.minimum(points - box[0], box[1] - points).min(axis=1)
        low[in_box] = faces.reshape(len(in_box), -1).max(axis=1)
    assert np.all(np.isfinite(low))
    diagonal = float(np.linalg.norm(grid.spacing_m))
    high = low + 0.5 * diagonal / 16  # no point is farther from a sample

    cells = CellDistance(mesh, grid.spacing_m)
    noise = 1e-8  # rounding of float32 coordinates of up to 0.05 m
    found = cells.search_m(centers, distance)
    assert np.all(found >= distance)
    assert np.all(found <= high + noise)
    for limit in np.linspace(distance.min(), low.max(), 9):
        above = cells.is_above(centers, distance, float(limit))
        assert np.all(above[low > limit + diagonal / 128 + noise])
        assert not np.any(above[high < limit - noise])
    assert not cells.is_above(centers, distance, float(high.max() + noise)).any()


def test_the_comparison_in_a_cell_does_not_depend_on_the_threads() -> None:
    mesh = _bodies(((0.0, 0.0, 0.0), (0.02, 0.03, 0.04)), ((0.0, 0.0, 0.041), (0.02, 0.03, 0.06)))
    grid = generate_voxel_grid(mesh, 0.002).grid
    centers = _centers(grid)
    distance = surface_distance(grid, mesh).distance_m[grid.mask].astype(np.float64)
    one, four = (CellDistance(mesh, grid.spacing_m, parallel=n) for n in (1, 4))
    for limit in (0.004, 0.0085, 0.0095):
        np.testing.assert_array_equal(
            one.is_above(centers, distance, limit), four.is_above(centers, distance, limit)
        )
    np.testing.assert_array_equal(one.search_m(centers, distance), four.search_m(centers, distance))
