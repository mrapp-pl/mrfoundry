"""The cooling surface in gaps between bodies that the voxel grid closes (issue #2673)."""

import math

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.shell_gaps import closed_gap_area_m2
from mrfoundry.mesh.surface_attribution import attribute_surface

SIDE_M = 0.05
VOXEL_M = 0.0025

SAMPLING_RTOL = 0.02
"""The area is that of sample points. A numerical tolerance, not a physical constant."""


def _box(low: tuple[float, float, float], high: tuple[float, float, float]) -> trimesh.Trimesh:
    box: trimesh.Trimesh = trimesh.creation.box(bounds=[low, high])
    return box


def _joined(*parts: trimesh.Trimesh) -> SurfaceMesh:
    offsets = np.cumsum([0] + [len(part.vertices) for part in parts[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + n for part, n in zip(parts, offsets, strict=True)]),
        merge_vertices=False,
    )


def _area_m2(mesh: SurfaceMesh, spacing_m: float = VOXEL_M, threads: int = 1) -> float:
    grid = generate_voxel_grid(mesh, spacing_m, thinnest_wall_m=0.02).grid
    return closed_gap_area_m2(grid, mesh, threads=threads)


def _blocks(gap_m: float, first_m: float = SIDE_M) -> SurfaceMesh:
    """Two blocks with a gap between two square faces."""
    return _joined(
        _box((0, 0, 0), (first_m, SIDE_M, SIDE_M)),
        _box((first_m + gap_m, 0, 0), (0.12, SIDE_M, SIDE_M)),
    )


@pytest.mark.parametrize("gap_m", [0.0001, 0.0005, 0.001])
def test_both_sides_of_a_closed_gap_count(gap_m: float) -> None:
    assert _area_m2(_blocks(gap_m)) == pytest.approx(2.0 * SIDE_M**2, rel=SAMPLING_RTOL)


def test_the_threads_do_not_change_the_area() -> None:
    mesh = _blocks(0.001)
    assert _area_m2(mesh, threads=2) == _area_m2(mesh)


def test_a_gap_that_the_grid_keeps_open_does_not_count() -> None:
    # Narrower than a voxel, but a layer of voxel centers lies in it.
    assert _area_m2(_blocks(0.002)) == 0.0
    assert _area_m2(_blocks(0.002, SIDE_M + 0.0013)) > 0.0


def test_a_gap_wider_than_a_voxel_edge_does_not_count() -> None:
    # Within the voxel diagonal, where the distance field changes.
    assert _area_m2(_blocks(1.2 * VOXEL_M, SIDE_M + 0.0013)) == 0.0


def test_faces_that_touch_are_not_in_a_gap() -> None:
    assert _area_m2(_blocks(0.0)) == 0.0


def _slotted_block(width_m: float) -> trimesh.Trimesh:
    """One body with a slot from above."""
    low, high = SIDE_M, SIDE_M + width_m
    end = SIDE_M + high
    outline = np.array(
        [
            *[(0, 0), (end, 0), (end, 0.07), (high, 0.07)],
            *[(high, 0.02), (low, 0.02), (low, 0.07), (0, 0.07)],
        ]
    )
    n = len(outline)
    cap = np.array([(0, 1, 4), (1, 2, 4), (2, 3, 4), (0, 4, 5), (0, 5, 7), (5, 6, 7)])
    k = np.arange(n)
    after = (k + 1) % n
    faces = np.concatenate(
        [
            cap[:, ::-1],
            cap + n,
            np.column_stack([k, after, after + n]),
            np.column_stack([k, after + n, k + n]),
        ]
    )
    vertices = np.concatenate([np.column_stack([outline, np.full(n, z)]) for z in (0.0, SIDE_M)])
    block = trimesh.Trimesh(vertices, faces, process=False)
    assert block.is_watertight
    assert block.volume > 0.0
    return block


def test_a_slot_in_one_body_does_not_count() -> None:
    slot = _slotted_block(0.001)
    # Neither alone nor with another body beside it.
    assert _area_m2(_joined(slot)) == 0.0
    assert _area_m2(_joined(slot, _box((0.12, 0, 0), (0.17, 0.05, 0.05)))) == 0.0


def test_a_flat_void_in_one_body_does_not_count() -> None:
    void = _box((0.01, 0.01, 0.0251), (0.04, 0.04, 0.0261))
    void.invert()
    assert _area_m2(_joined(_box((0, 0, 0), (0.05, 0.05, 0.05)), void)) == 0.0


def test_a_face_that_two_bodies_share_is_missed() -> None:
    # The first two overlap and end in the same plane at the gap (module docstring).
    mesh = _joined(
        _box((0, 0, 0), (SIDE_M, SIDE_M, SIDE_M)),
        _box((0.02, 0, 0), (SIDE_M, SIDE_M, SIDE_M)),
        _box((SIDE_M + 0.001, 0, 0), (0.12, SIDE_M, SIDE_M)),
    )
    assert _area_m2(mesh) == pytest.approx(SIDE_M**2, rel=SAMPLING_RTOL)


def test_a_slit_counts_whole_where_a_voxel_center_falls_into_it() -> None:
    # A ball in a void of the same size, its facets turned.
    outer = trimesh.creation.uv_sphere(0.03, count=[24, 48])
    hollow = outer.copy()
    hollow.invert()
    block = _box((-0.05, -0.05, -0.05), (0.05, 0.05, 0.05))
    ball = outer.copy()
    turn = trimesh.transformations.rotation_matrix(  # type: ignore[no-untyped-call]
        math.radians(1.6), (0, 0, 1)
    )
    ball.apply_transform(turn)
    mesh = _joined(block, hollow, ball)
    for spacing_m in (0.005, 0.0025, 0.00125):
        grid = generate_voxel_grid(mesh, spacing_m, thinnest_wall_m=0.02).grid
        cooling = attribute_surface(grid, grid.mask, mesh).area_by_label_m2[1]
        gaps = closed_gap_area_m2(grid, mesh)
        assert gaps > 0.1 * block.area
        assert cooling - gaps == pytest.approx(block.area, rel=0.005)


def test_bodies_that_are_not_known_have_no_area_in_gaps() -> None:
    mesh = _blocks(0.001)
    grid = generate_voxel_grid(mesh, VOXEL_M, thinnest_wall_m=0.02).grid
    faces = mesh.faces.copy()
    faces[0] = faces[0][::-1]
    damaged = SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)
    assert closed_gap_area_m2(grid, damaged) == 0.0
