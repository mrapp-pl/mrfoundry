"""The distance field of bodies that touch on a curved face (issue #1067).

Their facets do not match, so the surface meshes leave slits between them. The field must not cut
the metal apart there. Fictitious solids only.
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.convergence import DISTANCE_REFERENCE_QUANTITY
from mrfoundry.analysis.distance_analysis import BODY_GAP_QUANTITY, analyze_distance_field
from mrfoundry.analysis.edt_field import DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY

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


def _two_blocks(gap_m: float) -> SurfaceMesh:
    """Two blocks of 20 mm side by side, as separate bodies."""
    boxes: list[t0.Box] = [
        ((0.0, 0.0, 0.0), (0.02, 0.02, 0.02)),
        ((0.02 + gap_m, 0.0, 0.0), (0.04 + gap_m, 0.02, 0.02)),
    ]
    solids = [t0.boxes_union_mesh([box]) for box in boxes]
    return SurfaceMesh.from_arrays(
        np.concatenate([solid.vertices for solid in solids]),
        np.concatenate([solids[0].faces, solids[1].faces + len(solids[0].vertices)]),
        merge_vertices=False,
    )


def test_a_gap_between_two_bodies_is_told_by_the_generator_alone() -> None:
    analysis = analyze_distance_field(generate_voxel_grid(_two_blocks(0.003), 0.0025))
    assert analysis.field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    (warning,) = [w for w in analysis.warnings if w.quantity == NEAR_BODIES_QUANTITY]
    # It says what the gap does to the distances; the voxels are 2.5 mm, the diagonal 4.33 mm.
    assert "across less than one voxel diagonal (4.33 mm), the distances in the" in warning.message
    assert BODY_GAP_QUANTITY not in [w.quantity for w in analysis.warnings]


def _with_a_notch(gap_m: float | None) -> SurfaceMesh:
    """A block on edge that touches a plate, so that they meet in notches of 30 degrees, and,
    ``gap_m`` beside the plate, another block."""
    plate = trimesh.creation.box(bounds=[(0.0, 0.0, 0.0), (0.1, 0.04, 0.02)])
    tilted = trimesh.creation.box(bounds=[(0.0, 0.0, 0.0), (0.05, 0.04, 0.03)])
    turn = np.eye(4)
    turn[:3, :3] = Rotation.from_euler("y", -30, degrees=True).as_matrix()
    tilted.apply_transform(turn)
    tilted.apply_translation((0.03, 0.0, 0.02 - 1e-4))
    solids = [plate, tilted]
    if gap_m is not None:
        solids.append(
            trimesh.creation.box(bounds=[(-0.03 - gap_m, 0.0, 0.0), (-gap_m, 0.04, 0.02)])
        )
    starts = np.cumsum([0, *(len(solid.vertices) for solid in solids[:-1])])
    return SurfaceMesh.from_arrays(
        np.concatenate([solid.vertices for solid in solids]),
        np.concatenate([s.faces + start for s, start in zip(solids, starts, strict=True)]),
        merge_vertices=False,
    )


@pytest.mark.parametrize("gap_m", [None, 0.003])
def test_the_analysis_warns_when_the_field_is_not_measured_to_the_surface(
    gap_m: float | None,
) -> None:
    # The notch has this warning also next to a gap between bodies, which has its own.
    grid = generate_voxel_grid(_with_a_notch(gap_m), 0.0025)
    analysis = analyze_distance_field(grid)
    assert analysis.field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    assert (NEAR_BODIES_QUANTITY in [w.quantity for w in analysis.warnings]) is (gap_m is not None)
    (warning,) = [w for w in analysis.warnings if w.quantity == BODY_GAP_QUANTITY]
    diagonal_m = math.hypot(*grid.grid.spacing_m)
    assert warning.value is None
    assert warning.valid_range is not None
    assert warning.valid_range.min == diagonal_m > 0.003
    assert f"({format_significant(m_to_mm(diagonal_m))} mm)" in warning.message
    assert BODY_GAP_QUANTITY in [
        w["quantity"] for w in analysis.to_provenance()["analysis"]["warnings"]
    ]


@pytest.mark.parametrize("gap_m", [0.0, 0.006])
def test_no_gap_warning_for_flat_contact_or_a_wide_gap(gap_m: float) -> None:
    analysis = analyze_distance_field(generate_voxel_grid(_two_blocks(gap_m), 0.0025))
    assert analysis.field.reference is DistanceReference.SURFACE
    assert BODY_GAP_QUANTITY not in [w.quantity for w in analysis.warnings]


def test_no_gap_warning_without_an_inside_voxel() -> None:
    """There is no distance the warning could be about; another warning says so."""
    analysis = analyze_distance_field(generate_voxel_grid(_two_blocks(0.09), 1.0))
    assert not analysis.field.grid.mask.any()
    assert BODY_GAP_QUANTITY not in [w.quantity for w in analysis.warnings]


def test_no_gap_warning_for_a_bare_grid() -> None:
    """The caller gave no surface, so the kind of field is no surprise."""
    analysis = analyze_distance_field(generate_voxel_grid(_two_blocks(0.003), 0.0025).grid)
    assert analysis.field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    assert BODY_GAP_QUANTITY not in [w.quantity for w in analysis.warnings]


@pytest.mark.parametrize(
    ("spacing_m", "references", "warns"),
    [
        # Voxel diagonals at h and h/2 against the gap of 3 mm: 4.3 and 2.2; 8.7 and 4.3;
        # 2.6 and 1.3 mm.
        (0.0025, ("outside_voxel_center", "surface"), True),
        (0.005, ("outside_voxel_center", "outside_voxel_center"), False),
        (0.0015, ("surface", "surface"), False),
    ],
)
def test_the_convergence_check_warns_when_the_two_fields_differ_in_kind(
    spacing_m: float, references: tuple[str, str], warns: bool
) -> None:
    result = hot_spot_convergence(_two_blocks(0.003), spacing_m)
    study = result.study
    assert (study.coarse.field.reference, study.fine.field.reference) == references
    quantities = [w.quantity for w in result.warnings]
    assert quantities.count(DISTANCE_REFERENCE_QUANTITY) == warns
    # The gap of 3 mm is listed on each grid with voxels above 1.5 mm.
    grids = (study.coarse.grid, study.fine.grid)
    listed = sum(2.0 * grid.max_spacing_m > 0.003 for grid in grids)
    assert quantities.count(NEAR_BODIES_QUANTITY) == listed
    assert BODY_GAP_QUANTITY not in quantities
    # The record has it too, apart from the warnings of the two grids.
    recorded = [w["quantity"] for w in study.to_provenance()["warnings"]]
    assert recorded == [DISTANCE_REFERENCE_QUANTITY] * warns
