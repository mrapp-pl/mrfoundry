"""More voxels across the thinnest wall never give a coarser automatic grid."""

from collections.abc import Callable

import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.resolution import DISTANCE_FIELD_RTOL, MIN_VOXELS_ACROSS_WALL

COUNTS = (MIN_VOXELS_ACROSS_WALL, 5.0, 6.0, 7.0, 8.0, 10.0)


def _surface(mesh: trimesh.Trimesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)


def _cross() -> trimesh.Trimesh:
    return t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.2, 0.022, 0.022)),
            ((0.09, -0.08, 0.0), (0.112, 0.1, 0.022)),
            ((0.0, -0.02, -0.02), (0.022, 0.05, 0.05)),
        ]
    )


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(lambda: trimesh.creation.icosphere(3, 0.05), id="ball"),
        pytest.param(
            lambda: trimesh.creation.torus(0.08, 0.02, major_sections=48, minor_sections=24),
            id="ring",
        ),
        pytest.param(lambda: trimesh.creation.cylinder(0.03, 0.15, sections=48), id="cylinder"),
        pytest.param(_cross, id="crossing bars"),
    ],
)
def test_more_voxels_never_give_a_coarser_grid(shape: Callable[[], trimesh.Trimesh]) -> None:
    surface = _surface(shape())
    grids = [generate_voxel_grid(surface, min_voxels_across_wall=n) for n in COUNTS]
    largest_m = [generated.grid.max_spacing_m for generated in grids]
    assert largest_m == sorted(largest_m, reverse=True)
    assert largest_m[-1] < largest_m[0]

    # At least the asked number across the wall that the first grid settled on.
    wall_m = grids[0].thinnest_wall_m
    assert wall_m is not None
    for count, edge_m in zip(COUNTS, largest_m, strict=True):
        assert edge_m <= wall_m / count * (1.0 + DISTANCE_FIELD_RTOL)
