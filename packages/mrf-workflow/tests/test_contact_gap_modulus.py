"""Gaps no wider than the tessellation error of a STEP import count as contact (issue #2673)."""

import math
from dataclasses import replace
from datetime import UTC, datetime

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.closed_gaps import MODULUS_CLOSED_GAPS_QUANTITY
from mrfoundry.analysis.hot_spots import contact_gap_zones_warning
from mrfoundry.analysis.modulus import (
    MODULUS_CONTACT_GAPS_QUANTITY,
    MODULUS_CONTACT_GAPS_ZONES_QUANTITY,
    region_modulus,
)
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.geometry.surface_mesh import contact_gap_m
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.contact_gaps import ContactGaps
from mrfoundry.mesh.surface_attribution import attribute_surface
from mrfoundry.project import ProvenanceStep
from mrfoundry.workflow.distance_analysis import CastingModelAnalysis, analyze_casting_model
from mrfoundry.workflow.hot_spots import analyze_hot_spots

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


def _box(low: tuple[float, ...], high: tuple[float, ...]) -> trimesh.Trimesh:
    box: trimesh.Trimesh = trimesh.creation.box(bounds=[low, high])
    return box


@pytest.mark.parametrize("spacing_m", [0.002, 0.0033])
def test_zones_on_both_sides_of_a_contact_gap_keep_their_own_metal(spacing_m: float) -> None:
    side_m, gap_m = 0.06, 0.00005
    cubes = _joined(
        _box((0.0, 0.0, 0.0), (side_m,) * 3),
        _box((side_m + gap_m, 0.0, 0.0), (2.0 * side_m + gap_m, side_m, side_m)),
        deflection_m=1.2 * gap_m,
    )
    zones = analyze_hot_spots(analyze_casting_model(cubes, spacing_m), cubes)
    assert [z.volume_m3 for z in zones.zones] == pytest.approx([side_m**3] * 2, rel=1e-9)
    # Five of the six faces of each cube cool.
    assert [z.modulus_m for z in zones.zones] == pytest.approx([side_m / 5.0] * 2, rel=1e-6)
    gap_warnings = [w for w in zones.warnings if w.quantity == MODULUS_CONTACT_GAPS_QUANTITY]
    assert [w.value for w in gap_warnings] == pytest.approx([side_m / 6.0] * 2, rel=1e-6)


@pytest.mark.parametrize("count", [4, 5])
def test_more_than_four_zones_with_contact_gaps_give_one_warning(count: int) -> None:
    """A row of cubes with a bar between each two, every one a body of its own."""
    side_m, bar_m, gap_m = 0.06, 0.02, 0.00005
    low_m, high_m = 0.018, 0.042
    step_m = side_m + bar_m + 2.0 * gap_m
    lefts = [i * step_m for i in range(count)]
    starts = [x + side_m + gap_m for x in lefts[:-1]]
    cubes = _joined(
        *(_box((x, 0.0, 0.0), (x + side_m, side_m, side_m)) for x in lefts),
        *(_box((x, low_m, low_m), (x + bar_m, high_m, high_m)) for x in starts),
        deflection_m=1.2 * gap_m,
    )
    result = analyze_hot_spots(analyze_casting_model(cubes, 0.005), cubes)
    assert len(result.zones) == count
    shares = []
    for zone in result.zones:
        (own,) = [w for w in zone.warnings if w.quantity == MODULUS_CONTACT_GAPS_QUANTITY]
        assert own.value is not None
        assert zone.modulus_m is not None
        shares.append(1.0 - own.value / zone.modulus_m)
    kinds = [w.quantity for w in result.warnings]
    if count == 4:
        assert kinds.count(MODULUS_CONTACT_GAPS_QUANTITY) == 4
        assert MODULUS_CONTACT_GAPS_ZONES_QUANTITY not in kinds
        return
    assert MODULUS_CONTACT_GAPS_QUANTITY not in kinds
    (warning,) = [w for w in result.warnings if w.quantity == MODULUS_CONTACT_GAPS_ZONES_QUANTITY]
    # Two bars at a cube in the middle: the four faces of 24 mm in the gaps, against six faces of
    # 60 mm, the two faces of the bars and the sides of two half bars.
    bar_face, bar_sides = 24.0**2, 4.0 * 24.0 * 10.0
    by_hand = 4.0 * bar_face / (6.0 * 60.0**2 + 2.0 * bar_face + 2.0 * bar_sides)
    assert max(shares) == pytest.approx(by_hand, rel=0.03)
    assert warning.value == pytest.approx(max(shares))
    assert "in 5 zones (1, 2, 3, 4, 5) surface lies in gaps at most" in warning.message
    assert f"in zone {1 + shares.index(max(shares))};" in warning.message
    # The assistant cuts a stored text after 500 characters.
    assert len(warning.message) <= 500


def test_the_warning_for_many_zones_names_a_zone_without_other_surface() -> None:
    """One zone has all its surface in the gaps, so it has no modulus."""
    void = _box((0.01,) * 3, (0.04,) * 3)
    void.invert()
    body = _box((0.01005,) * 3, (0.03995,) * 3)
    mesh = _joined(_box((0.0,) * 3, (0.05,) * 3), void, body, deflection_m=1e-4)
    grid = generate_voxel_grid(mesh, 0.0025, thinnest_wall_m=0.01).grid
    axes = [
        o + (np.arange(n) + 0.5) * h
        for o, n, h in zip(grid.origin_m, grid.shape, grid.spacing_m, strict=True)
    ]
    inside = np.logical_and.reduce(
        [(c > 0.01) & (c < 0.04) for c in np.meshgrid(*axes, indexing="ij")]
    )
    labels = np.where(grid.mask, np.where(inside, 2, 1), 0)
    moduli = [region_modulus(grid, labels, region, mesh) for region in (1, 2)]
    assert moduli[1].modulus_m is None
    warning = contact_gap_zones_warning(moduli, 2e-4)
    # The share is that of zone 1: zone 2 has no modulus that could be too large.
    (own,) = [w for w in moduli[0].warnings if w.quantity == MODULUS_CONTACT_GAPS_QUANTITY]
    assert own.value is not None
    assert moduli[0].modulus_m is not None
    assert warning.value == pytest.approx(1.0 - own.value / moduli[0].modulus_m)
    assert warning.value is not None
    assert 0.0 < warning.value < 1.0
    assert "in 2 zones (1, 2)" in warning.message
    assert "% in zone 1; zone 2 has no other surface, so no modulus; " in warning.message

    alone = contact_gap_zones_warning(moduli[1:], 2e-4)
    assert alone.value == 1.0
    assert "too large" not in alone.message

    # Two zones without a modulus before one that has it: in order, and they are counted.
    of_three = [replace(moduli[1], region=n) for n in (1, 2)] + [replace(moduli[0], region=3)]
    three = contact_gap_zones_warning(of_three, 2e-4)
    assert "in 3 zones (1, 2, 3)" in three.message
    assert "% in zone 3; 2 of them have no other surface, so no modulus; " in three.message


def test_a_region_with_all_its_surface_in_contact_gaps_gives_a_warning() -> None:
    """A body that fills a void: its region has no other surface, so no modulus."""
    void = _box((0.01,) * 3, (0.04,) * 3)
    void.invert()
    inner_m, gap_m = 0.0299, 0.00005
    body = _box((0.01 + gap_m,) * 3, (0.01 + gap_m + inner_m,) * 3)
    mesh = _joined(_box((0.0,) * 3, (0.05,) * 3), void, body, deflection_m=1e-4)
    grid = generate_voxel_grid(mesh, 0.0025, thinnest_wall_m=0.01).grid
    axes = [
        o + (np.arange(n) + 0.5) * h
        for o, n, h in zip(grid.origin_m, grid.shape, grid.spacing_m, strict=True)
    ]
    inside = [(a > 0.01) & (a < 0.04) for a in axes]
    labels = np.where(inside[0][:, None, None] & inside[1][:, None] & inside[2], 2, 1) * grid.mask
    result = region_modulus(grid, labels, 2, mesh)
    assert result.modulus_m is None
    [warning] = [w for w in result.warnings if w.quantity == MODULUS_CONTACT_GAPS_QUANTITY]
    assert warning.value == pytest.approx(inner_m / 6.0, rel=0.01)
    assert warning.valid_range is None
    assert (
        "it has no other surface, so its modulus is undefined; if the gaps are real"
        in warning.message
    )


def test_a_copy_or_a_void_near_the_face_does_not_hide_the_gap() -> None:
    """The nearest other shell is then not the one on the other side of the gap."""
    gap_m, side_m = 0.00005, SIDE_M
    low, high = (
        _box((0, 0, 0), (side_m, side_m, 0.02)),
        _box((0, 0, 0.02 + gap_m), (side_m, side_m, 0.04 + gap_m)),
    )
    walls_m2 = 2.0 * 4.0 * side_m * 0.02
    twice = analyze_casting_model(_joined(low, low.copy(), high, deflection_m=1e-4), 0.0025)
    expected_m2 = 2.0 * side_m**2 + walls_m2
    assert twice.modulus.cooling_area_m2 == pytest.approx(expected_m2, rel=1e-6)
    # A void 0.02 mm under the top of the lower plate: its own surface is no gap.
    void = _box((0.01, 0.01, 0.005), (0.04, 0.04, 0.02 - 0.00002))
    void.invert()
    hollow = analyze_casting_model(_joined(low, void, high, deflection_m=1e-4), 0.0025).modulus
    assert hollow.internal_area_m2 == pytest.approx(2.0 * side_m**2, rel=1e-6)


def test_faces_at_an_angle_to_each_other_are_no_contact() -> None:
    """The tip of a slender cone is within the width of the plate, but its side does not face it."""
    plate = _box((0, 0, 0), (SIDE_M, SIDE_M, 0.02))
    cone = trimesh.creation.cone(0.002, 0.02, sections=16)
    cone.vertices = cone.vertices * (1.0, -1.0, -1.0) + (0.025, 0.025, 0.04 + 0.0005)
    assert cone.volume > 0.0
    assert cone.bounds[0][2] == pytest.approx(0.0205)
    result = analyze_casting_model(_joined(plate, cone, deflection_m=0.002), 0.0025)
    assert result.modulus.internal_area_m2 == 0.0


def test_a_void_alone_makes_no_border(monkeypatch: pytest.MonkeyPatch) -> None:
    """The box of a void meets that of its body, but there is no gap and one region."""
    block, void = _box((0.0,) * 3, (0.05,) * 3), _box((0.01,) * 3, (0.04,) * 3)
    void.invert()
    monkeypatch.setattr("mrfoundry.mesh.surface_attribution.MAX_SURFACE_SAMPLES", 500)
    hollow = _joined(block, void, deflection_m=1e-4)
    grid = generate_voxel_grid(hollow, 0.0025, thinnest_wall_m=0.01).grid
    assert attribute_surface(grid, grid.mask, hollow, contact_gap_m=1e-4).border_width_voxels == 1.0
    # With a real border between cooling surface and surface in a gap the width is reported.
    plates = _plates(0.00005, 1e-4)
    grid = generate_voxel_grid(plates, 0.0025, thinnest_wall_m=0.02).grid
    assert attribute_surface(grid, grid.mask, plates, contact_gap_m=1e-4).border_width_voxels > 1.0


def test_bare_triangles_with_some_of_no_area_give_the_same_gaps() -> None:
    gap_m = 0.004  # so wide that the bodies count as apart from each other otherwise
    mesh = _plates(gap_m, None)
    grid = generate_voxel_grid(mesh, 0.0025, thinnest_wall_m=0.02).grid
    triangles_m = mesh.triangles_m
    flat = np.repeat(triangles_m[:1, :1], 3, axis=1)
    bare = np.concatenate([flat, triangles_m[:5], flat, flat, triangles_m[5:]])
    split = attribute_surface(grid, grid.mask, bare, contact_gap_m=1.01 * gap_m)
    assert split.internal_area_m2 == pytest.approx(2.0 * SIDE_M**2, rel=1e-6)
    assert split.contact_gap_area_by_label_m2 == {1: pytest.approx(2.0 * SIDE_M**2, rel=1e-6)}


def test_an_open_surface_has_no_contact_gaps() -> None:
    mesh = _plates(0.00005, 1e-4)
    assert ContactGaps.of(mesh, 1e-4) is not None
    opened = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[1:], merge_vertices=False)
    assert ContactGaps.of(opened, 1e-4) is None


def test_a_region_without_a_voxel_gives_no_gap_warning() -> None:
    mesh = _plates(0.00005, 1e-4)
    grid = generate_voxel_grid(mesh, 0.0025, thinnest_wall_m=0.02).grid
    result = region_modulus(grid, grid.mask.astype(np.int64), 2, mesh)
    assert MODULUS_CONTACT_GAPS_QUANTITY not in [w.quantity for w in result.warnings]


GAP_M = 0.00005
"""Distance of the two fins of :func:`_blocks_with_fins`."""


def _blocks_with_fins() -> SurfaceMesh:
    """Two blocks, each with a 2 mm fin that no voxel center lies in, the fins one on the other."""
    fins = []
    for block, fin in (
        (((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)), ((0.06, 0.0, 0.021), (0.12, 0.06, 0.023))),
        (
            ((0.13, 0.0, 0.0), (0.19, 0.06, 0.06)),
            ((0.07, 0.0, 0.023 + GAP_M), (0.13, 0.06, 0.023 + GAP_M + 0.002)),
        ),
    ):
        body = boxes_union_mesh([block, fin])
        fins.append(trimesh.Trimesh(body.vertices, body.faces, process=False))
    return _joined(*fins, deflection_m=1e-4)


def test_a_gap_between_walls_that_the_grid_loses_belongs_to_the_nearest_region() -> None:
    model = _blocks_with_fins()
    analysis = analyze_casting_model(model, 0.02)
    grid = generate_voxel_grid(model, 0.02, thinnest_wall_m=0.002).grid
    in_gap_m2 = 2.0 * 0.05 * 0.06

    split = attribute_surface(grid, grid.mask, model, contact_gap_m=1e-4)
    assert 0.0 < split.contact_gap_area_by_label_m2[0] <= in_gap_m2 * 1.001
    whole = split.with_far_surface()
    total_m2 = sum(split.contact_gap_area_by_label_m2.values())
    assert whole.contact_gap_area_by_label_m2[1] == pytest.approx(total_m2, rel=1e-9)
    assert total_m2 == pytest.approx(in_gap_m2, rel=0.05)  # few sample points on this grid
    assert whole.contact_gap_area_by_label_m2[0] == pytest.approx(0.0, abs=1e-12)

    (warning,) = (
        w for w in analysis.modulus.warnings if w.quantity == MODULUS_CONTACT_GAPS_QUANTITY
    )
    assert warning.value == pytest.approx(model.volume_m3 / model.area_m2, rel=1e-6)


def test_each_region_gets_its_own_walls_and_gaps_that_the_grid_loses() -> None:
    """The bodies keep to their own voxels, and their areas are added up."""
    model = _blocks_with_fins()
    grid = generate_voxel_grid(model, 0.02, thinnest_wall_m=0.002).grid
    labels = grid.mask.astype(np.int32)
    labels[grid.shape[0] // 2 :][grid.mask[grid.shape[0] // 2 :]] = 2

    split = attribute_surface(grid, labels, model, contact_gap_m=1e-4)
    whole = split.with_far_surface()

    assert set(split.far_area_by_label_m2) == set(split.far_contact_gap_area_by_label_m2) == {1, 2}
    in_gap_m2 = 0.05 * 0.06
    body_m2 = 6 * 0.06**2 + 2 * 0.06 * (0.06 + 0.002)  # the end of the fin covers its root
    for region in (1, 2):
        gap_m2 = whole.contact_gap_area_by_label_m2[region]
        assert gap_m2 == pytest.approx(in_gap_m2, rel=0.05)  # few sample points on this grid
        assert whole.area_by_label_m2[region] + gap_m2 == pytest.approx(body_m2, rel=1e-6)
    assert whole.unattributed_area_m2 == pytest.approx(0.0, abs=1e-12)
