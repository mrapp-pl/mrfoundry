"""The zone moduli of separate bodies with a narrow gap between them (issue #2598)."""

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots, zone_moduli
from mrfoundry.analysis.zone_block import block_moduli
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import VolumeMethod, generate_voxel_grid

# Fictitious cubes.
EDGE_M = 0.060


@pytest.mark.parametrize(
    ("other_edge_m", "gap_m"), [(EDGE_M, 0.0005), (EDGE_M, 0.003), (0.030, 0.003)]
)
def test_two_cubes_with_a_gap_have_the_moduli_of_the_cubes(
    other_edge_m: float, gap_m: float
) -> None:
    first = trimesh.creation.box((EDGE_M,) * 3)
    other = trimesh.creation.box((other_edge_m,) * 3)
    other.apply_translation(((EDGE_M + other_edge_m) / 2.0 + gap_m, 0.0, 0.0))
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([first.vertices, other.vertices]),
        np.concatenate([first.faces, other.faces + len(first.vertices)]),
        merge_vertices=False,
    )
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh)))  # automatic spacing
    # V/A of a cube is a sixth of its edge.
    expected_m = sorted((EDGE_M / 6.0, other_edge_m / 6.0), reverse=True)
    moduli = zone_moduli(analysis, mesh)
    assert [m.modulus_m for m in moduli] == pytest.approx(expected_m, rel=1e-9)
    assert {m.volume_method for m in moduli} == {VolumeMethod.CUT_CELL_FRACTIONS}
    # The block of a zone never holds metal of the other body.
    for block, zone in zip(block_moduli(analysis, mesh), moduli, strict=True):
        assert block.volume_m3 <= zone.volume_m3 * (1.0 + 1e-9)
