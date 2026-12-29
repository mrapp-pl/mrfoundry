"""Gaps no wider than the tessellation error of a STEP import count as contact (issue #2673)."""

import math
from datetime import UTC, datetime

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.closed_gaps import MODULUS_CLOSED_GAPS_QUANTITY
from mrfoundry.analysis.modulus import MODULUS_CONTACT_GAPS_QUANTITY
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.geometry.surface_mesh import contact_gap_m
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.surface_attribution import attribute_surface
from mrfoundry.project import ProvenanceStep
from mrfoundry.workflow.distance_analysis import CastingModelAnalysis, analyze_casting_model

SIDE_M, HEIGHT_M = 0.05, 0.05
AREA_RTOL = 2e-3
"""The area in the gaps is that of sample points. A numerical tolerance, not a physical constant."""


def _joined(*parts: trimesh.Trimesh, deflection_m: float | None = None) -> SurfaceMesh:
    """The parts as bodies of one model, as a STEP import with this deflection or without one."""
    offsets = np.cumsum([0] + [len(part.vertices) for part in parts[:-1]])
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + n for part, n in zip(parts, offsets, strict=True)]),
        merge_vertices=False,
    )
    if deflection_m is None:
        return mesh
    step = ProvenanceStep(
        name="import",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        parameters={"reader_linear_deflection_m": deflection_m},
    )
    return mesh.with_import("mm", step)


def _ring(inner_m: float, outer_m: float, sides: int) -> trimesh.Trimesh:
    ring: trimesh.Trimesh = trimesh.creation.annulus(inner_m, outer_m, HEIGHT_M, sections=sides)
    return ring


def _core(radius_m: float, sides: int, turn: float) -> trimesh.Trimesh:
    """A cylinder of the height of the ring, turned by a part of a facet."""
    core: trimesh.Trimesh = trimesh.creation.cylinder(radius_m, HEIGHT_M, sections=sides)
    core.apply_transform(
        trimesh.transformations.rotation_matrix(  # type: ignore[no-untyped-call]
            turn * 2.0 * math.pi / sides, (0, 0, 1)
        )
    )
    return core


RADIUS_M, OUTER_M, SIDES = 0.02, 0.04, 32
SAGITTA_M = RADIUS_M * (1.0 - math.cos(math.pi / SIDES))
"""How far a facet of the core or of the hole is from the cylinder at most: the deflection."""


def _core_in_its_hole(deflection_m: float | None) -> SurfaceMesh:
    return _joined(
        _ring(RADIUS_M, OUTER_M, SIDES),
        _core(RADIUS_M, SIDES, 0.5),
        deflection_m=deflection_m,
    )


def _solid_area_m2() -> float:
    return float(_core(OUTER_M, SIDES, 0.0).area)


def _warnings(result: CastingModelAnalysis, quantity: str) -> list[str]:
    return [w.message for w in result.warnings if w.quantity == quantity]


@pytest.mark.parametrize("spacing_m", [0.004, 0.002])
def test_the_slits_of_a_step_model_are_no_cooling_surface(spacing_m: float) -> None:
    result = analyze_casting_model(_core_in_its_hole(SAGITTA_M), spacing_m)
    modulus = result.modulus
    assert modulus.cooling_area_m2 == pytest.approx(_solid_area_m2(), rel=AREA_RTOL)
    assert modulus.modulus_m == modulus.volume_m3 / modulus.cooling_area_m2
    # The warning gives the area and the modulus with it, which is that of a model without a record.
    [warning] = [w for w in result.warnings if w.quantity == MODULUS_CONTACT_GAPS_QUANTITY]
    bare = analyze_casting_model(_core_in_its_hole(None), spacing_m)
    assert bare.modulus.cooling_area_m2 > 1.2 * modulus.cooling_area_m2
    assert warning.value == pytest.approx(bare.modulus.modulus_m, rel=1e-9)
    assert "they count as contact" in warning.message
    # One gap, one warning.
    assert not _warnings(result, MODULUS_CLOSED_GAPS_QUANTITY)
    assert not _warnings(bare, MODULUS_CONTACT_GAPS_QUANTITY)
    assert _warnings(bare, MODULUS_CLOSED_GAPS_QUANTITY)


def test_a_model_without_a_recorded_deflection_has_no_contact_gap() -> None:
    assert contact_gap_m(_core_in_its_hole(None)) == 0.0
    assert contact_gap_m(_core_in_its_hole(1e-4)) == 1e-4


def _plates(gap_m: float, deflection_m: float | None) -> SurfaceMesh:
    low = trimesh.creation.box(bounds=[(0, 0, 0), (SIDE_M, SIDE_M, 0.02)])
    high = trimesh.creation.box(bounds=[(0, 0, 0.02 + gap_m), (SIDE_M, SIDE_M, 0.04 + gap_m)])
    return _joined(low, high, deflection_m=deflection_m)


@pytest.mark.parametrize(
    ("gap_m", "is_contact"), [(0.00005, True), (0.000099, True), (0.000101, False), (0.0005, False)]
)
def test_the_limit_is_the_recorded_deflection(gap_m: float, is_contact: bool) -> None:
    mesh = _plates(gap_m, 1e-4)
    result = analyze_casting_model(mesh, 0.0025)
    outside_m2 = 2.0 * (2.0 * SIDE_M**2 + 4.0 * SIDE_M * 0.02)
    in_gap_m2 = 2.0 * SIDE_M**2
    expected_m2 = outside_m2 - (in_gap_m2 if is_contact else 0.0)
    assert result.modulus.cooling_area_m2 == pytest.approx(expected_m2, rel=1e-6)
    messages = _warnings(result, MODULUS_CONTACT_GAPS_QUANTITY)
    assert len(messages) == is_contact
    if is_contact:
        # A real gap this narrow is lost, and the warning has the numbers for it.
        assert messages[0].startswith("50 cm2 of the surface of the casting lies in gaps")
        assert "at most 0.1 mm wide" in messages[0]


@pytest.mark.parametrize("gap_m", [0.00005, 0.0005])
def test_the_bodies_of_the_regions_follow_the_same_limit(gap_m: float) -> None:
    mesh = _plates(gap_m, 1e-4)
    is_contact = gap_m < contact_gap_m(mesh)
    assert separate_bodies(mesh, contact_gap_m=contact_gap_m(mesh)).max() == (not is_contact)
    grid = generate_voxel_grid(mesh, 0.0025, thinnest_wall_m=0.02).grid
    middle = grid.origin_m[2] + (np.arange(grid.shape[2]) + 0.5) * grid.spacing_m[2]
    labels = np.where(middle < 0.02 + 0.5 * gap_m, 1, 2)[None, None, :] * grid.mask
    split = attribute_surface(grid, labels, mesh, contact_gap_m=contact_gap_m(mesh))
    side_m2 = SIDE_M**2
    assert split.unattributed_area_m2 == 0.0
    whole_m2 = split.area_by_label_m2[1] + split.area_by_label_m2[2] + split.internal_area_m2
    assert whole_m2 == pytest.approx(split.total_area_m2)
    in_gaps_m2 = sum(split.contact_gap_area_by_label_m2.values())
    assert in_gaps_m2 == pytest.approx(2.0 * side_m2 if is_contact else 0.0)
    assert split.internal_area_m2 == pytest.approx(in_gaps_m2)


def test_without_a_width_nothing_changes() -> None:
    mesh = _core_in_its_hole(SAGITTA_M)
    grid = generate_voxel_grid(mesh, 0.002, thinnest_wall_m=0.02).grid
    plain = attribute_surface(grid, grid.mask, mesh)
    assert plain.contact_gap_area_by_label_m2 == {}
    assert plain.area_by_label_m2[1] > 1.2 * _solid_area_m2()


def test_a_thin_wall_beside_a_void_keeps_its_surface() -> None:
    gap_m, deflection_m = 0.00005, 0.0001
    block = trimesh.creation.box(bounds=[(0, 0, 0), (SIDE_M, SIDE_M, SIDE_M)])
    void = trimesh.creation.box(bounds=[(gap_m, 0.01, 0.01), (0.03, 0.04, 0.04)])
    void.invert()
    result = analyze_casting_model(_joined(block, void, deflection_m=deflection_m), 0.0025)
    # The wall is too thin for a voxel, so part of its surface has no region, but none is internal.
    assert result.modulus.internal_area_m2 == 0.0
    assert result.modulus.surface_area_m2 == pytest.approx(block.area + void.area, rel=1e-9)
    assert not _warnings(result, MODULUS_CONTACT_GAPS_QUANTITY)
