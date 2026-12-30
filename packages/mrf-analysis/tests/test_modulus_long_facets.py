"""Areas of a small region on a long body with many narrow facets (issue #2191).

The bar of 40 mm diameter and 1000 mm length has a boss of 24 mm diameter on its end. Its
side consists of facets 1000 mm long, which once asked for so many samples that the limit
made the samples of the small end faces coarse: with 360 facets the cooling area of the end
of the bar came out 14.6 % too large, without a warning.
"""

import math

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid
from mrfoundry.mesh import surface_attribution as attribution_module
from mrfoundry.mesh.surface_attribution import attribute_surface

BAR_RADIUS_M = 0.02
BAR_LENGTH_M = 1.0
BOSS_RADIUS_M = 0.012
BOSS_HEIGHT_M = 0.02
BOSS_SECTIONS = 48
ZONE_LENGTH_M = 0.02
SPACING_M = 0.004


def _polygon_area(radius_m: float, sections: int) -> float:
    return 0.5 * sections * radius_m**2 * math.sin(2.0 * math.pi / sections)


def _bar_with_boss(sections: int) -> SurfaceMesh:
    bar = trimesh.creation.cylinder(radius=BAR_RADIUS_M, height=BAR_LENGTH_M, sections=sections)
    bar.apply_translation([0.0, 0.0, 0.5 * BAR_LENGTH_M])
    boss = trimesh.creation.cylinder(
        radius=BOSS_RADIUS_M, height=BOSS_HEIGHT_M, sections=BOSS_SECTIONS
    )
    boss.apply_translation([0.0, 0.0, BAR_LENGTH_M + 0.5 * BOSS_HEIGHT_M])
    return SurfaceMesh.from_arrays(
        np.concatenate([bar.vertices, boss.vertices]),
        np.concatenate([bar.faces, boss.faces + len(bar.vertices)]),
        merge_vertices=False,
    )


def _labels(grid: VoxelGrid) -> NDArray[np.int64]:
    """1: the bar, 2: its last ``ZONE_LENGTH_M``, 3: the boss."""
    z = grid.centers_m(2)
    zone = np.where(z < BAR_LENGTH_M - ZONE_LENGTH_M, 1, np.where(z < BAR_LENGTH_M, 2, 3))
    return np.where(grid.mask, zone[None, None, :], 0).astype(np.int64)


@pytest.mark.parametrize("sections", [48, 180, 360])
def test_the_end_of_a_long_bar_keeps_its_area(sections: int) -> None:
    mesh = _bar_with_boss(sections)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = attribute_surface(grid, _labels(grid), mesh.triangles_m)
    contact = _polygon_area(BOSS_RADIUS_M, BOSS_SECTIONS)
    facet_m = 2.0 * BAR_RADIUS_M * math.sin(math.pi / sections)
    end = sections * facet_m * ZONE_LENGTH_M + _polygon_area(BAR_RADIUS_M, sections) - contact
    boss_facet_m = 2.0 * BOSS_RADIUS_M * math.sin(math.pi / BOSS_SECTIONS)
    boss = BOSS_SECTIONS * boss_facet_m * BOSS_HEIGHT_M + contact
    # The border of a region is resolved to a voxel; the samples on both sides of it average
    # out to a few percent. The contact faces of both bodies are internal; their edge is
    # resolved to a voxel per triangle, a sixth of the boss diameter here.
    assert result.area_by_label_m2[2] == pytest.approx(end, rel=0.03)
    assert result.area_by_label_m2[3] == pytest.approx(boss, rel=0.03)
    assert result.internal_area_m2 == pytest.approx(2.0 * contact, rel=0.1)
    assert result.unattributed_area_m2 == 0.0
    assert result.border_width_voxels == 1.0
    parts = [*result.area_by_label_m2.values(), result.internal_area_m2]
    assert math.fsum(parts) == pytest.approx(mesh.area_m2, rel=1e-9)


@pytest.mark.parametrize("chunk", [None, 1000])
def test_the_contact_of_stacked_cylinders_is_all_internal(
    monkeypatch: pytest.MonkeyPatch, chunk: int | None
) -> None:
    # The longest edge of a facet is its diagonal, so the first strip at a corner is a sliver
    # along the contact. It must not make the side beside the contact internal surface.
    sections, radius_m, length_m = 720, 0.02, 0.1
    turn = trimesh.transformations.random_rotation_matrix(np.array([0.2, 0.5, 0.7]))
    parts = []
    for level in (0.0, length_m):
        part = trimesh.creation.cylinder(radius_m, length_m, sections=sections)
        part.apply_translation([0.0, 0.0, level])
        parts.append(part.apply_transform(turn))
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([parts[0].faces, parts[1].faces + len(parts[0].vertices)]),
        merge_vertices=False,
    )
    if chunk is not None:
        monkeypatch.setattr(attribution_module, "_CHUNK", chunk)
    grid = generate_voxel_grid(mesh, 0.003).grid
    found = attribute_surface(grid, grid.mask.astype(np.int64), mesh.triangles_m)
    contact_m2 = 2.0 * _polygon_area(radius_m, sections)
    assert found.internal_area_m2 == pytest.approx(contact_m2, rel=1e-3)
