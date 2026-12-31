"""Surface far from every voxel goes to the region that has its metal (issue #2528)."""

from __future__ import annotations

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import (
    SurfaceAttribution,
    VoxelGrid,
    attribute_surface,
    attribute_volume,
    generate_voxel_grid,
    surface_attribution,
)

RTOL = 1e-9
"""Rounding of sums and coordinates. A numerical tolerance, not a physical constant."""

SPACING_M = 0.01


def _boxes(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    solid = t0.boxes_union_mesh(list(boxes))
    return SurfaceMesh.from_arrays(solid.vertices, solid.faces, merge_vertices=False)


def _two_blocks_and_a_web() -> SurfaceMesh:
    """Two blocks joined by a wall of 4 mm that lies between the voxel centers."""
    return _boxes(
        ((0.0, 0.0, 0.0), (0.08, 0.08, 0.08)),
        ((0.08, 0.038, 0.0), (0.23, 0.042, 0.08)),
        ((0.23, 0.005, 0.005), (0.3, 0.075, 0.075)),
    )


def _halves(grid: VoxelGrid) -> NDArray[np.int64]:
    x = np.arange(grid.shape[0])[:, None, None]
    labels: NDArray[np.int64] = np.where(grid.mask, np.where(x < grid.shape[0] // 2, 1, 2), 0)
    return labels


def _sum(areas: dict[int, float]) -> float:
    return sum(areas.values())


def test_far_surface_goes_to_the_region_of_its_metal() -> None:
    mesh = _two_blocks_and_a_web()
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    labels = _halves(grid)
    surface = attribute_surface(grid, labels, mesh)
    assert surface.unattributed_area_m2 > 0.0
    assert _sum(surface.far_area_by_label_m2) == pytest.approx(
        surface.unattributed_area_m2, rel=RTOL
    )
    # The web runs from x = 80 to 230 mm, and the metal of its two halves goes to the block next
    # to each. Its two sides have 0.08 m2 per meter each; the two are symmetric up to a voxel.
    volume = attribute_volume(grid, labels, mesh)
    metal_m3 = [volume.region_volume_m3(1) - 0.08**3, volume.region_volume_m3(2) - 0.07**3]
    for label, volume_m3 in zip((1, 2), metal_m3, strict=True):
        near_m2 = surface.area_by_label_m2[label]
        far_m2 = surface.far_area_by_label_m2[label]
        # A length of web has a surface of 2 (4 mm + 80 mm) for every 4 mm x 80 mm of metal.
        length_m = volume_m3 / (0.004 * 0.08)
        block_m2 = 6 * (0.08**2 if label == 1 else 0.07**2)
        joined_m2 = 0.004 * (0.08 if label == 1 else 0.07)
        web_m2 = 2 * (0.004 + 0.08) * length_m
        # The web is 80 mm high and the second block 70 mm: 2 strips of 4 mm x 5 mm at its end.
        ends_m2 = 0.0 if label == 1 else 2 * 0.004 * 0.005
        expected_m2 = block_m2 - joined_m2 + web_m2 + ends_m2
        # The voxels that the surface samples lie in decide the middle of the web, to one sample.
        assert near_m2 + far_m2 == pytest.approx(expected_m2, rel=5e-3)


def test_the_area_of_all_regions_is_that_of_the_casting() -> None:
    mesh = _two_blocks_and_a_web()
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    surface = attribute_surface(grid, _halves(grid), mesh)
    whole = surface.with_far_surface()
    assert _sum(whole.area_by_label_m2) == pytest.approx(mesh.area_m2, rel=RTOL)
    assert whole.unattributed_area_m2 == pytest.approx(0.0, abs=RTOL * mesh.area_m2)
    assert whole.far_area_by_label_m2 == {}
    assert whole.with_far_surface() is whole


@pytest.mark.parametrize(("chunk", "far_voxels"), [(1000, 1), (1000, 1 << 18), (1 << 16, 50)])
def test_the_size_of_the_blocks_does_not_change_the_far_surface(
    monkeypatch: pytest.MonkeyPatch, chunk: int, far_voxels: int
) -> None:
    mesh = _two_blocks_and_a_web()
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    expected = attribute_surface(grid, _halves(grid), mesh).far_area_by_label_m2
    monkeypatch.setattr(surface_attribution, "_CHUNK", chunk)
    monkeypatch.setattr(surface_attribution, "FAR_VOXELS", far_voxels)
    found = attribute_surface(grid, _halves(grid), mesh).far_area_by_label_m2
    assert found == pytest.approx(expected, rel=RTOL)


def test_far_surface_next_to_a_part_without_a_region_stays_unattributed() -> None:
    mesh = _two_blocks_and_a_web()
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    both = attribute_surface(grid, _halves(grid), mesh)
    labels = np.where(_halves(grid) == 1, 1, 0)
    one = attribute_surface(grid, labels, mesh)
    assert one.far_area_by_label_m2 == pytest.approx({1: both.far_area_by_label_m2[1]}, rel=RTOL)
    second_m2 = both.area_by_label_m2[2] + both.far_area_by_label_m2[2]
    assert one.with_far_surface().unattributed_area_m2 == pytest.approx(second_m2, rel=RTOL)


def test_a_body_without_a_voxel_keeps_its_surface_to_itself() -> None:
    # A sheet between the voxel centers, apart from the block: no voxel is its own, and the block
    # must not get its surface.
    block, sheet = t0.cube(0.08).mesh, _boxes(((0.0, 0.038, 0.12), (0.08, 0.042, 0.2)))
    low_m = np.array([0.0, 0.0, 0.0]) - block.bounds_m[0]
    mesh = SurfaceMesh.from_arrays(
        np.vstack([block.vertices_m + low_m, sheet.vertices_m]),
        np.vstack([block.faces, sheet.faces + len(block.vertices_m)]),
        merge_vertices=False,
    )
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    labels = _halves(grid)
    surface = attribute_surface(grid, labels, mesh)
    assert surface.far_area_by_label_m2 == {}
    assert surface.unattributed_area_m2 == pytest.approx(sheet.area_m2, rel=RTOL)


def test_surface_without_metal_is_not_far_surface() -> None:
    # A void that reaches 40 mm out of its block: there it has metal on neither side.
    block = _boxes(((-0.05, -0.05, -0.03), (0.05, 0.05, 0.03)))
    void = _boxes(((-0.03, -0.01, -0.01), (0.09, 0.01, 0.01)))
    mesh = SurfaceMesh.from_arrays(
        np.vstack([block.vertices_m, void.vertices_m]),
        np.vstack([block.faces, void.faces[:, ::-1] + len(block.vertices_m)]),
        merge_vertices=False,
    )
    grid = generate_voxel_grid(mesh, 0.004).grid
    surface = attribute_surface(grid, grid.mask, mesh)
    assert surface.unattributed_without_metal_m2 > 0.0
    assert surface.unattributed_without_metal_m2 == pytest.approx(surface.unattributed_area_m2)
    assert surface.far_area_by_label_m2 == {}


def test_the_rest_is_never_below_the_surface_without_metal() -> None:
    surface = SurfaceAttribution(
        area_by_label_m2={1: 1.0},
        unattributed_area_m2=0.3,
        total_area_m2=1.3,
        unattributed_without_metal_m2=0.1,
        far_area_by_label_m2={1: 0.1, 2: 0.1 + 1e-17},
    ).with_far_surface()
    assert surface.area_by_label_m2 == pytest.approx({1: 1.1, 2: 0.1})
    assert surface.unattributed_area_m2 >= surface.unattributed_without_metal_m2
