"""Tests of the thickness of flat walls on the voxel grid (issue #2480)."""

from __future__ import annotations

from collections import Counter

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VoxelGrid, better_spacing, flat_walls, generate_voxel_grid
from mrfoundry.mesh.voxelization import sample_shift_m
from mrfoundry.mesh.wall_thickness import _is_metal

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
    # Bodies that touch keep corners of their own.
    return SurfaceMesh.from_arrays(
        np.concatenate(vertices), np.concatenate(faces), merge_vertices=False
    )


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


def _expected(
    boxes: list[tuple[Box, bool]], grid: VoxelGrid, mesh: SurfaceMesh
) -> Counter[tuple[int, float, float, int]]:
    """The walls of ``boxes`` (metal, or a void when the flag is set) with their columns.

    From the intervals of the boxes on every sampling line, without the triangles.
    """
    shift = sample_shift_m(mesh.triangles_m, np.asarray(grid.spacing_m))
    samples = [
        grid.origin_m[axis] + (np.arange(grid.mask.shape[axis]) + 0.5) * grid.spacing_m[axis] + s
        for axis, s in enumerate(shift)
    ]
    found: Counter[tuple[int, float, float, int]] = Counter()
    for axis in range(3):
        a, b = (other for other in range(3) if other != axis)
        for i, j in np.ndindex(grid.mask.shape[a], grid.mask.shape[b]):
            met = [
                (low[axis], high[axis], void)
                for (low, high), void in boxes
                if low[a] < samples[a][i] <= high[a] and low[b] < samples[b][j] <= high[b]
            ]
            metal: list[list[float]] = []
            for start, end, _ in sorted(one for one in met if not one[2]):
                if metal and start <= metal[-1][1]:
                    metal[-1][1] = max(metal[-1][1], end)
                else:
                    metal.append([start, end])
            for start, end, _ in (one for one in met if one[2]):
                (around,) = (one for one in metal if one[0] < start and end < one[1])
                metal += [[around[0], start], [end, around[1]]]
                metal.remove(around)
            line = np.moveaxis(grid.mask, axis, 2)[i, j]
            for start, end in metal:
                first, stop = np.searchsorted(samples[axis], (start, end))
                if line[first:stop].all() and not line[first - 1] and not line[stop]:
                    found[axis, round(start, 9), round(end, 9), int(stop - first)] += 1
    return found


@pytest.mark.parametrize("kind", ["bodies", "stack", "void", "inward"])
def test_random_bodies_give_the_walls_of_their_boxes(kind: str) -> None:
    random = np.random.default_rng(2480)

    def box(low_mm: int, high_mm: int, least_mm: int = 1, most_mm: int = 25) -> Box:
        low = random.integers(low_mm, high_mm, 3)
        high = low + random.integers(least_mm, most_mm, 3)
        first, second = (tuple(float(v) * 1e-3 for v in corner) for corner in (low, high))
        return (first[0], first[1], first[2]), (second[0], second[1], second[2])

    for _ in range(25):
        if kind == "void":
            boxes = [(((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), False), (box(2, 12), True)]
        elif kind == "stack":  # touching, or a gap or overlap of 1 mm
            boxes, z = [], 0
            for _ in range(3):
                (x0, y0, _), (x1, y1, _) = box(0, 8, 10, 25)
                z += int(random.integers(-1, 2))
                top = z + int(random.integers(3, 9))
                boxes.append((((x0, y0, z * 1e-3), (x1, y1, top * 1e-3)), False))
                z = top
        else:
            boxes = [(box(0, 20), False) for _ in range(int(random.integers(2, 5)))]
        mesh = _bodies(*[(one, void != (kind == "inward")) for one, void in boxes])
        # 2 mm and 1 mm put voxel centers on many faces: only the shift of the samples decides.
        grid = generate_voxel_grid(mesh, float(random.choice([0.001, 0.002, 0.0027]))).grid
        found: Counter[tuple[int, float, float, int]] = Counter()
        for wall in flat_walls(grid, mesh).walls:
            others = [grid.spacing_m[axis] for axis in range(3) if axis != wall.axis]
            key = (wall.axis, round(wall.start_m, 9), round(wall.end_m, 9), wall.voxels)
            found[key] = round(wall.area_m2 / (others[0] * others[1]))
        assert found == _expected(boxes, grid, mesh)


def test_a_wall_between_two_voxel_centers_is_missing() -> None:
    mesh = _union(((0.0, 0.0, 0.0), (0.08, 0.06, 0.02)), ((0.0402, 0.0, 0.0), (0.0409, 0.06, 0.06)))
    walls = flat_walls(generate_voxel_grid(mesh, 0.004).grid, mesh)
    (missing,) = walls.missing
    assert missing.voxels == 0
    assert missing.thickness_m == pytest.approx(0.0007)
    # It does not hide the other walls, which are exact here, and is not in the share.
    assert walls.worst is None
    assert missing not in walls.on_grid
    assert walls.surface_share == pytest.approx(0.76, abs=0.02)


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


def test_columns_that_meet_an_oblique_face_are_no_part_of_a_wall() -> None:
    def hull(*corners_mm: tuple[int, int, int], inward: bool = False) -> trimesh.Trimesh:
        body: trimesh.Trimesh = trimesh.convex.convex_hull(np.array(corners_mm) * 1e-3)
        if inward:
            body.invert()
        return body

    block = [(x, y, z) for x in (-40, 40) for y in (0, 40) for z in (0, 30)]
    # Two voids in the block, a pyramid with a flat base and a diamond without a flat face, and a
    # wedge beside it: flat below, sloping above.
    void = hull((10, 10, 8), (30, 10, 8), (10, 30, 8), (30, 30, 8), (20, 20, 25), inward=True)
    diamond = hull(
        *((-30, 20, 15), (-10, 20, 15), (-20, 10, 15), (-20, 30, 15), (-20, 20, 5), (-20, 20, 25)),
        inward=True,
    )
    wedge = hull(*((x, y, z) for y in (0, 40) for x, z in ((50, 0), (90, 0), (50, 6), (90, 30))))
    parts = [hull(*block), void, diamond, wedge]
    offsets = np.cumsum([0, *(len(part.vertices) for part in parts[:-1])])
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + start for part, start in zip(parts, offsets, strict=True)]),
        merge_vertices=False,
    )
    grid = generate_voxel_grid(mesh, 0.001).grid
    walls = [wall for wall in flat_walls(grid, mesh).walls if wall.axis == 2]
    areas = {(round(w.start_m, 9), round(w.end_m, 9)): w.area_m2 for w in walls}
    # The block is 8 mm thick below the pyramid and 30 mm beside both voids. No wall above the
    # pyramid or in the wedge is flat on both sides.
    assert areas == {
        (0.0, 0.008): pytest.approx(20e-3 * 20e-3, rel=0.06),
        (0.0, 0.03): pytest.approx(0.08 * 0.04 - 0.02**2 - 0.02**2 / 2.0, rel=0.02),
    }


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


def test_the_better_spacing_keeps_to_the_cell_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    mesh = _union(*U_PROFILE)
    grid = generate_voxel_grid(mesh, 0.0016).grid
    walls = flat_walls(grid, mesh)
    better = better_spacing(walls, grid, mesh)
    assert better is not None
    assert better.spacing_m == 0.001  # the only one without an error; it divides 9 and 12 mm
    assert better.error == 0.0
    monkeypatch.setattr("mrfoundry.mesh.wall_thickness.MAX_CELLS", better.cell_count - 1)
    within = better_spacing(walls, grid, mesh)
    assert within is None or within.cell_count < better.cell_count


def test_a_better_spacing_is_rounded_up_so_that_the_cells_stay() -> None:
    # 100 mm in 30 cells are 3.3333 mm: 3.333 mm would give 31 cells.
    mesh = _union(((0.0, 0.0, 0.0), (0.1, 0.02, 0.01)), ((0.04, 0.0, 0.0), (0.06, 0.02, 0.05)))
    grid = generate_voxel_grid(mesh, 0.0036).grid
    better = better_spacing(flat_walls(grid, mesh), grid, mesh)
    assert better is not None
    assert better.spacing_m == 0.003334
    assert better.error == 0.0
    assert generate_voxel_grid(mesh, better.spacing_m).grid.mask.size == better.cell_count


def test_the_larger_of_two_walls_with_the_same_error_is_named() -> None:
    mesh = _union(
        ((0.0, 0.0, 0.0), (0.08, 0.06, 0.012)),
        ((0.0, 0.0, 0.0), (0.009, 0.06, 0.03)),
        ((0.071, 0.0, 0.0), (0.08, 0.06, 0.05)),
    )
    worst = flat_walls(generate_voxel_grid(mesh, 0.0016).grid, mesh).worst
    assert worst is not None
    assert worst.start_m == pytest.approx(0.071)


def test_an_exact_grid_has_no_better_spacing() -> None:
    mesh = _union(*U_PROFILE)
    grid = generate_voxel_grid(mesh, 0.001).grid
    walls = flat_walls(grid, mesh)
    assert walls.worst is None
    assert better_spacing(walls, grid, mesh) is None


@pytest.mark.parametrize(("wall_m", "proposed"), [(0.0402, False), (0.0403, True)])
def test_a_small_error_brings_no_better_spacing(
    wall_m: float, proposed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #3249: 40 voxels of 1 mm are 0.498 % and 0.74 % too few for the wall."""
    mesh = _union(((0.0, 0.0, 0.0), (0.1, 0.03, 0.01)), ((0.0, 0.0, 0.0), (wall_m, 0.03, 0.05)))
    grid = generate_voxel_grid(mesh, 0.001).grid
    walls = flat_walls(grid, mesh)
    assert walls.worst is not None
    assert walls.worst.error == pytest.approx(0.04 / wall_m - 1.0)
    assert (better_spacing(walls, grid, mesh) is not None) == proposed
    # The limit alone makes the difference: a better spacing exists for both walls.
    monkeypatch.setattr("mrfoundry.mesh.wall_thickness.LEAST_ERROR_TO_IMPROVE", 0.0)
    assert better_spacing(walls, grid, mesh) is not None


def test_the_metal_of_ranges_of_voxels_is_that_of_every_voxel() -> None:
    rng = np.random.default_rng(1)
    last = 0
    for _ in range(400):
        columns = rng.random((rng.integers(1, 9), rng.integers(1, 12))) < rng.choice([0.5, 0.95])
        layers = columns.shape[1]
        column = np.sort(rng.integers(0, len(columns), 6))
        first, stop = rng.integers(0, layers, 6), rng.integers(0, layers + 1, 6)
        expected = [columns[c, a:b].all() for c, a, b in zip(column, first, stop, strict=True)]
        assert _is_metal(columns, column, first, stop).tolist() == expected
        last += bool(np.any((column == len(columns) - 1) & (stop == layers) & (first < stop)))
    assert last > 50  # ranges up to the last voxel of the last column
