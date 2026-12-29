"""Tests of the thickness of flat walls on the voxel grid (issue #2480)."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import better_spacing, flat_walls, generate_voxel_grid

Box = tuple[tuple[float, float, float], tuple[float, float, float]]

U_PROFILE: tuple[Box, ...] = (
    ((0.0, 0.0, 0.0), (0.08, 0.06, 0.012)),
    ((0.0, 0.0, 0.0), (0.009, 0.06, 0.05)),
    ((0.071, 0.0, 0.0), (0.08, 0.06, 0.05)),
)
"""Three walls 9, 9 and 12 mm thick; 1.6 mm voxels fit the 9 mm walls worst."""


def _union(*boxes: Box) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _bodies(*boxes: tuple[Box, bool]) -> SurfaceMesh:
    """Separate shells; the flag turns the normals of one inwards."""
    vertices, faces = [], []
    for number, (bounds, inward) in enumerate(boxes):
        part = trimesh.creation.box(bounds=np.array(bounds))
        if inward:
            part.invert()
        vertices.append(part.vertices)
        faces.append(part.faces + 8 * number)
    return SurfaceMesh.from_arrays(np.concatenate(vertices), np.concatenate(faces))


def test_the_largest_error_is_that_of_an_inner_wall() -> None:
    mesh = _union(*U_PROFILE)
    grid = generate_voxel_grid(mesh, 0.0016).grid
    walls = flat_walls(grid, mesh)
    worst = walls.worst
    assert worst is not None
    assert worst.axis == 0
    assert worst.thickness_m == pytest.approx(0.009)
    row = grid.mask[:, grid.mask.shape[1] // 2, -4]
    voxels = int(np.flatnonzero(~row[1:])[0])  # after one empty layer
    assert worst.voxels == voxels == 6
    assert worst.error == pytest.approx(6 * 0.0016 / 0.009 - 1.0)
    assert walls.surface_share == pytest.approx(1.0, abs=0.05)


def test_the_walls_are_those_of_the_mask() -> None:
    # Random castings with three upright walls: every run of voxels between two faces is counted.
    random = np.random.default_rng(2480)
    for _ in range(8):
        x, y, z = (float(v) * 1e-3 for v in random.integers((60, 40, 30), (120, 80, 60)))
        base, first, last, inner = (float(v) * 1e-3 for v in random.integers(8, 18, 4))
        at = float(random.uniform(first + 0.004, x - last - inner - 0.004))
        mesh = _union(
            ((0.0, 0.0, 0.0), (x, y, base)),
            ((0.0, 0.0, 0.0), (first, y, z)),
            ((x - last, 0.0, 0.0), (x, y, z)),
            ((at, 0.0, 0.0), (at + inner, y, z)),
        )
        grid = generate_voxel_grid(mesh, 0.0025).grid
        across = [wall for wall in flat_walls(grid, mesh).walls if wall.axis == 0]
        row = grid.mask[:, 2, -3].astype(int)
        runs = np.flatnonzero(np.diff(row) == -1) - np.flatnonzero(np.diff(row) == 1)
        uprights = sorted((w for w in across if w.thickness_m < x / 2), key=lambda w: w.start_m)
        assert [wall.voxels for wall in uprights] == runs.tolist()
        assert [wall.thickness_m for wall in uprights] == pytest.approx([first, inner, last])


def test_a_wall_between_two_voxel_centers_is_missing() -> None:
    mesh = _union(((0.0, 0.0, 0.0), (0.08, 0.06, 0.02)), ((0.0402, 0.0, 0.0), (0.0409, 0.06, 0.06)))
    worst = flat_walls(generate_voxel_grid(mesh, 0.004).grid, mesh).worst
    assert worst is not None
    assert worst.voxels == 0
    assert worst.error == -1.0
    assert worst.thickness_m == pytest.approx(0.0007)


def test_a_void_and_overlapping_bodies_give_the_walls_of_the_metal() -> None:
    block: Box = ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06))
    void: Box = ((0.02, 0.02, 0.02), (0.04, 0.04, 0.04))
    mesh = _bodies((block, False), (void, True))
    walls = flat_walls(generate_voxel_grid(mesh, 0.004).grid, mesh)
    assert walls.worst is None
    thick = sorted({round(wall.thickness_m, 9) for wall in walls.walls})
    assert thick == [0.02, 0.06]

    rib: Box = ((0.02, 0.0, 0.0), (0.03, 0.06, 0.09))
    mesh = _bodies((block, False), (rib, False))
    walls = flat_walls(generate_voxel_grid(mesh, 0.005).grid, mesh)
    heights = {round(w.thickness_m, 9) for w in walls.walls if w.axis == 2}
    assert heights == {0.06, 0.09}  # not 0.06 up to the face inside the rib


@pytest.mark.parametrize("step", [0.0, 0.0004])
def test_bodies_that_begin_or_end_in_the_same_voxel_give_one_wall(step: float) -> None:
    mesh = _bodies(
        (((0.0, 0.0, 0.0), (0.06, 0.06, 0.05)), False),
        (((0.02, 0.0, step), (0.03, 0.06, 0.05 - step)), False),
    )
    walls = flat_walls(generate_voxel_grid(mesh, 0.005).grid, mesh)
    heights = [round(w.thickness_m, 9) for w in walls.walls if w.axis == 2]
    assert heights == [0.05]
    upright = _bodies(
        (((0.0, 0.0, step), (0.06, 0.06, 0.05 - step)), False),
        (((0.02, 0.0, 0.0), (0.03, 0.06, 0.05)), False),
    )
    walls = flat_walls(generate_voxel_grid(upright, 0.005).grid, upright)
    heights = sorted({round(w.thickness_m, 9) for w in walls.walls if w.axis == 2})
    assert heights == sorted({round(0.05 - 2 * step, 9), 0.05})


def test_two_walls_across_a_closed_gap_are_not_one_wall() -> None:
    mesh = _bodies(
        (((0.0, 0.0, 0.0), (0.06, 0.06, 0.0101)), False),
        (((0.0, 0.0, 0.0102), (0.06, 0.06, 0.02)), False),
    )
    grid = generate_voxel_grid(mesh, 0.004).grid
    assert grid.mask[5, 5, 1:-1].all()  # the grid closes the gap
    assert [wall for wall in flat_walls(grid, mesh).walls if wall.axis == 2] == []


@pytest.mark.parametrize(
    ("mesh", "share"), [(t0.sphere(0.05).mesh, 0.0), (t0.cylinder(0.05, 0.1).mesh, 1.0 / 3.0)]
)
def test_curved_walls_are_left_out(mesh: SurfaceMesh, share: float) -> None:
    walls = flat_walls(generate_voxel_grid(mesh, 0.005).grid, mesh)
    assert walls.worst is None
    assert walls.surface_share == pytest.approx(share, abs=0.02)


def test_an_oblique_model_has_no_flat_wall() -> None:
    mesh = _union(*U_PROFILE)
    turned = mesh.vertices_m @ Rotation.from_euler("xyz", [20, 30, 40], degrees=True).as_matrix().T
    turned_mesh = SurfaceMesh.from_arrays(turned, mesh.faces, merge_vertices=False)
    walls = flat_walls(generate_voxel_grid(turned_mesh, 0.003).grid, turned_mesh)
    assert walls.walls == ()
    assert walls.surface_share == 0.0


def test_float32_coordinates_give_the_same_walls() -> None:
    mesh = _union(*U_PROFILE)
    single = SurfaceMesh.from_arrays(
        mesh.vertices_m.astype(np.float32).astype(np.float64), mesh.faces, merge_vertices=False
    )
    found = [
        [
            (w.axis, w.voxels, round(w.thickness_m, 6), round(w.area_m2, 8))
            for w in flat_walls(generate_voxel_grid(m, 0.0018).grid, m).walls
        ]
        for m in (mesh, single)
    ]
    assert found[0] == found[1]


def test_the_better_spacing_leaves_the_error_it_states() -> None:
    mesh = _union(*U_PROFILE)
    grid = generate_voxel_grid(mesh, 0.0018).grid
    walls = flat_walls(grid, mesh)
    better = better_spacing(walls, grid, mesh)
    assert better is not None
    assert max(grid.spacing_m) / 2.0 <= better.spacing_m < max(grid.spacing_m)
    assert better.spacing_m == float(f"{better.spacing_m:.4g}")
    finer = generate_voxel_grid(mesh, better.spacing_m).grid
    assert finer.mask.size == better.cell_count
    worst = flat_walls(finer, mesh).worst
    assert better.error == pytest.approx(0.0 if worst is None else abs(worst.error))
    assert walls.worst is not None
    assert better.error < abs(walls.worst.error)


def test_an_exact_grid_has_no_better_spacing() -> None:
    mesh = _union(*U_PROFILE)
    grid = generate_voxel_grid(mesh, 0.001).grid
    walls = flat_walls(grid, mesh)
    assert walls.worst is None
    assert better_spacing(walls, grid, mesh) is None
