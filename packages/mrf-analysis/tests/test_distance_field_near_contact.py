"""The distance field of bodies that touch on a curved face (issue #1067).

Their facets do not match, so the surface meshes leave slits between them. The field must not cut
the metal apart there. Fictitious solids only.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.edt_field import DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import generate_voxel_grid

BAR_RADIUS_M = 0.03
RISER_RADIUS_M = 0.025
RISER_TOP_M = 0.09
SECTORS = 64
RINGS = 8


def _riser(saddled: bool) -> trimesh.Trimesh:
    """A round riser on a bar along y; its foot follows the bar, or is flat inside it."""
    angle = 2.0 * np.pi * np.arange(SECTORS) / SECTORS
    radius = RISER_RADIUS_M * np.repeat(np.arange(1, RINGS + 1), SECTORS) / RINGS
    x = np.r_[0.0, radius * np.tile(np.cos(angle), RINGS)]
    y = np.r_[0.0, radius * np.tile(np.sin(angle), RINGS)]
    foot = np.sqrt(BAR_RADIUS_M**2 - x**2) if saddled else np.zeros_like(x)
    k = np.arange(SECTORS)
    after = (k + 1) % SECTORS
    disc = [np.stack([0 * k, 1 + k, 1 + after], axis=1)]
    for ring in range(RINGS - 1):
        near, far = 1 + ring * SECTORS, 1 + (ring + 1) * SECTORS
        disc.append(np.stack([near + k, far + k, far + after], axis=1))
        disc.append(np.stack([near + k, far + after, near + after], axis=1))
    top = np.concatenate(disc)
    rim, n = 1 + (RINGS - 1) * SECTORS, len(x)
    faces = np.concatenate(
        [
            top[:, ::-1],
            top + n,
            np.stack([rim + k, rim + after, n + rim + after], axis=1),
            np.stack([rim + k, n + rim + after, n + rim + k], axis=1),
        ]
    )
    vertices = np.concatenate(
        [np.column_stack([x, y, foot]), np.column_stack([x, y, np.full(n, RISER_TOP_M)])]
    )
    return trimesh.Trimesh(vertices, faces, process=False)


def _on_bar(saddled: bool, length_m: float) -> SurfaceMesh:
    bar = trimesh.creation.cylinder(radius=BAR_RADIUS_M, height=length_m, sections=96)
    vertices = bar.vertices @ [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]]
    riser = _riser(saddled)
    assert riser.is_watertight
    return SurfaceMesh.from_arrays(
        np.concatenate([vertices, riser.vertices]),
        np.concatenate([bar.faces, riser.faces + len(bar.vertices)]),
        merge_vertices=False,
    )


@pytest.mark.parametrize("spacing_m", [0.004, 0.002])
@pytest.mark.parametrize("length_m", [0.3, 0.6])
def test_a_riser_saddled_on_a_bar_stays_joined_to_it(length_m: float, spacing_m: float) -> None:
    """The riser sunk into the bar is the same solid without slits: the reference."""
    fused_field = distance_field_m(generate_voxel_grid(_on_bar(False, length_m), spacing_m))
    assert fused_field.reference is DistanceReference.SURFACE
    grid = generate_voxel_grid(_on_bar(True, length_m), spacing_m)
    field = distance_field_m(grid)
    assert field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    assert field.triangle is None
    np.testing.assert_array_equal(field.values_m, distance_field_m(grid.grid).values_m)
    fused, saddled = find_hot_spots(fused_field), find_hot_spots(field)
    # No hot spot of the riser of its own, and so no neck, as in the fused solid. Measured to
    # the facets there were two, joined by a neck of 1 to 3 mm.
    assert len(fused.hot_spots) == len(saddled.hot_spots) == 1
    assert saddled.connections == ()
    diagonal_m = 3.0**0.5 * spacing_m
    assert field.max_m == pytest.approx(fused_field.max_m, abs=diagonal_m)


def test_bodies_in_flat_contact_keep_the_exact_field() -> None:
    boxes: list[t0.Box] = [
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
        ((0.02, 0.02, 0.1), (0.08, 0.08, 0.18)),
    ]
    solids = [t0.boxes_union_mesh([box]) for box in boxes]
    faces = np.concatenate([solids[0].faces, solids[1].faces + len(solids[0].vertices)])
    vertices = np.concatenate([solid.vertices for solid in solids])
    mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    field = distance_field_m(generate_voxel_grid(mesh, 0.004))
    assert field.reference is DistanceReference.SURFACE
    assert field.max_m == pytest.approx(0.05)

    # With a triangle turned over the contact faces cannot be told from the surface.
    turned = np.array(mesh.faces)
    turned[0] = turned[0, ::-1]
    mixed = SurfaceMesh.from_arrays(mesh.vertices_m, turned, merge_vertices=False)
    field = distance_field_m(generate_voxel_grid(mixed, 0.004))
    assert field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    assert len(find_hot_spots(field).hot_spots) == 1


def test_a_grid_of_another_mesh_is_refused_for_every_field() -> None:
    mesh = _on_bar(True, 0.3)
    moved = SurfaceMesh.from_arrays(mesh.vertices_m + 1.0, mesh.faces, merge_vertices=False)
    generated = dataclasses.replace(generate_voxel_grid(mesh, 0.01), surface_mesh=moved)
    with pytest.raises(ValueError, match="does not fit in the voxel grid"):
        distance_field_m(generated)
