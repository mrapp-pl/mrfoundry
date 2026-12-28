"""The modulus and the automatic grid of touching bodies far from the origin (issue #2825)."""

import math
from pathlib import Path

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.modulus import casting_modulus
from mrfoundry.geometry.model_readers import StlReader
from mrfoundry.mesh import generate_voxel_grid


@pytest.mark.parametrize(
    ("distance_mm", "angle_deg"),
    [(0.0, 23.0), (5000.0, 3.0), (5000.0, 23.0), (10000.0, 23.0)],
)
def test_two_touching_cubes_have_the_modulus_of_one_casting(
    tmp_path: Path, distance_mm: float, angle_deg: float
) -> None:
    cubes = [
        trimesh.creation.box(bounds=[[x, 0.0, 0.0], [x + 60.0, 60.0, 60.0]]) for x in (0.0, 60.0)
    ]
    vertices = np.vstack([cube.vertices for cube in cubes])
    faces = np.vstack([cubes[0].faces, cubes[1].faces + len(cubes[0].vertices)])
    axis = np.array([1.0, 2.0, 3.0]) / math.sqrt(14.0)
    turn = Rotation.from_rotvec(math.radians(angle_deg) * axis).as_matrix()
    moved = vertices @ turn.T + distance_mm * np.array([1.0, -0.7, 0.3])
    path = tmp_path / "cubes.stl"
    trimesh.Trimesh(moved, faces, process=False).export(path)

    mesh = StlReader().read(path, "mm").mesh
    # The limit only keeps the test short when the contact is taken for a thin wall.
    result = generate_voxel_grid(mesh, max_cells=1_000_000)
    modulus = casting_modulus(result.grid, mesh)

    # The automatic grid resolves the cubes, not the rounding between them (0.2 mm before).
    assert min(result.grid.spacing_m) > 5e-3
    # By hand: V = 432 cm3, A = 360 cm2.
    assert modulus.volume_m3 == pytest.approx(432e-6, rel=1e-3)
    assert modulus.cooling_area_m2 == pytest.approx(360e-4, rel=1e-3)
    assert modulus.modulus_m == pytest.approx(12e-3, rel=1e-3)
