"""The automatic grid follows from the casting, not the order of its triangles (issue #2702)."""

from collections.abc import Callable

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.mesh import GeneratedVoxelGrid, generate_voxel_grid
from mrfoundry.mesh.generate import locate_grid_quality

SIZE_M = np.array([0.1, 0.08])
HEIGHT_M = 0.04
CENTER_M = np.array([0.015, 0.04])
RADIUS_M = 0.008
SECTORS = 48


def _box_with_a_hole() -> SurfaceMesh:
    """A box of 100 x 80 x 40 mm with a through hole, 7 mm of metal between it and one side."""
    corners = SIZE_M * np.array([[0, 0], [1, 0], [0, 1], [1, 1]]) - CENTER_M
    angles = np.concatenate(
        [2 * np.pi * np.arange(SECTORS) / SECTORS, np.arctan2(corners[:, 1], corners[:, 0])]
    )
    angles = np.unique(angles % (2 * np.pi))
    rays = np.column_stack([np.cos(angles), np.sin(angles)])
    with np.errstate(divide="ignore"):
        reach = np.where(rays > 0, (SIZE_M - CENTER_M) / rays, -CENTER_M / rays)
    outer = CENTER_M + rays * np.where(rays == 0, np.inf, reach).min(axis=1)[:, None]
    flat = np.vstack([outer, CENTER_M + rays * RADIUS_M])
    count = len(rays)
    points = np.vstack(
        [np.c_[flat, np.zeros(2 * count)], np.c_[flat, np.full(2 * count, HEIGHT_M)]]
    )
    o = np.arange(count)
    p, top = (o + 1) % count, 2 * count
    q, r = o + count, p + count
    triples = [(o, q, r), (o, r, p), (o + top, r + top, q + top), (o + top, p + top, r + top)]
    triples += [(o, p, p + top), (o, p + top, o + top), (q, r + top, r), (q, q + top, r + top)]
    return SurfaceMesh.from_arrays(points, np.vstack([np.column_stack(t) for t in triples]))


def _overlapping_bodies() -> SurfaceMesh:
    block = trimesh.creation.box((0.1, 0.06, 0.03))
    riser = trimesh.creation.cylinder(0.02, 0.06, sections=48)
    riser.apply_translation((0.013, 0.004, 0.03))
    return SurfaceMesh.from_arrays(
        np.concatenate([block.vertices, riser.vertices]),
        np.concatenate([block.faces, riser.faces + len(block.vertices)]),
        merge_vertices=False,
    )


def _listed_anew(mesh: SurfaceMesh, rng: np.random.Generator) -> SurfaceMesh:
    """The same triangles in another order, each from another corner, on renumbered vertices."""
    order = rng.permutation(len(mesh.vertices_m))
    faces = np.argsort(order)[mesh.faces][rng.permutation(len(mesh.faces))]
    first = rng.integers(3, size=len(faces))[:, None]
    faces = np.take_along_axis(faces, (first + np.arange(3)) % 3, axis=1)
    return SurfaceMesh.from_arrays(mesh.vertices_m[order], faces, merge_vertices=False)


def _result(found: GeneratedVoxelGrid) -> tuple[object, ...]:
    grid = found.grid
    return (
        grid.shape,
        grid.origin_m,
        grid.spacing_m,
        grid.mask.tobytes(),
        found.thinnest_wall_m,
        found.thinnest_wall_uncertainty_m,
        tuple(warning.message for warning in found.warnings),
    )


@pytest.mark.parametrize("casting", [_box_with_a_hole, _overlapping_bodies])
def test_every_order_of_the_triangles_gives_the_same_grid(
    casting: Callable[[], SurfaceMesh],
) -> None:
    mesh = casting()
    assert mesh.is_watertight
    rng = np.random.default_rng(2702)
    meshes = [mesh, *(_listed_anew(mesh, rng) for _ in range(7))]
    results = {_result(generate_voxel_grid(m, max_cells=4_000_000)) for m in meshes}
    assert len(results) == 1


def test_every_order_gives_the_same_sections_where_the_sample_count_is_a_round_number() -> None:
    # All sizes are whole voxels, so the number of samples calculated from the area is a whole
    # number too, and the rounding of the sum decides between it and the next one. With one sample
    # more, the 0.25 mm slot counted as a closed gap and the thinnest wall was lost.
    boxes_mm = [
        ((0, 0, 0), (60, 71, 27)),
        ((0, 0, 27), (10, 14, 35)),
        ((10.25, 0, 27), (60, 14, 35)),
    ]
    solid = boxes_union_mesh(
        [
            (
                (low[0] / 1e3, low[1] / 1e3, low[2] / 1e3),
                (high[0] / 1e3, high[1] / 1e3, high[2] / 1e3),
            )
            for low, high in boxes_mm
        ]
    )
    mesh = SurfaceMesh.from_arrays(solid.vertices, solid.faces, merge_vertices=False)
    rng = np.random.default_rng(0)
    orders = [rng.permutation(len(mesh.faces)) for _ in range(12)]
    listed = [
        SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[order], merge_vertices=False)
        for order in orders
    ]
    assert len({_result(generate_voxel_grid(m, 1e-3)) for m in listed}) == 1


def test_the_located_check_names_the_same_triangles_for_every_order() -> None:
    mesh = _box_with_a_hole()
    generated = generate_voxel_grid(mesh, 0.004)
    located = locate_grid_quality(mesh, generated)
    order = np.random.default_rng(1).permutation(len(mesh.faces))
    listed = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[order], merge_vertices=False)
    other = locate_grid_quality(listed, generated)
    assert located.samples.sum() > 0
    assert np.array_equal(other.samples, located.samples[order])
