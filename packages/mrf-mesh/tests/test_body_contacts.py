"""Tests of the warnings about how the bodies of a domain meet (issues #2500, #2501, #2502, #2504
and #2505).

The expected numbers are counted by hand on boxes. All materials are fictitious names.
"""

import re
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    Alignment,
    DomainBody,
    GeneratedMaterialDomain,
    GridLayout,
    MaterialCategory,
    body_contacts,
    generate_material_domain,
)
from mrfoundry.mesh import material_domain as md

CASTING, RISER, GATING = MaterialCategory.CASTING, MaterialCategory.RISER, MaterialCategory.GATING
CHILL, SLEEVE, SAND = MaterialCategory.CHILL, MaterialCategory.SLEEVE, MaterialCategory.SAND
H = 0.005
"""Cell edge in meters. All boxes are given in cells of this edge."""

Triple = tuple[float, float, float]
Box = tuple[Triple, Triple]
TOGETHER = {
    md.BODY_GAP_OPENED_QUANTITY,
    md.BODY_GAP_CLOSED_QUANTITY,
    md.BODY_WITHOUT_METAL_QUANTITY,
    md.LOST_CELLS_QUANTITY,
    md.SECOND_TOP_QUANTITY,
    md.METAL_ABOVE_TOP_QUANTITY,
}


def _boxes(*boxes: Box) -> SurfaceMesh:
    """One closed surface around the union of boxes."""
    scaled = [((H * a, H * b, H * c), (H * d, H * e, H * f)) for (a, b, c), (d, e, f) in boxes]
    mesh = t0.boxes_union_mesh(scaled)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _body(name: str, category: MaterialCategory, *boxes: Box) -> DomainBody:
    material = "fictitious_alloy" if category.is_metal else f"fictitious_{category.value}_stuff"
    return DomainBody(name, category, material, _boxes(*boxes))


def _domain(*bodies: DomainBody, sand_cells: float = 8, **changes: Any) -> GeneratedMaterialDomain:
    lattice = GridLayout((0.0, 0.0, 0.0), (H, H, H), (1, 1, 1), Alignment(), 0)
    return generate_material_domain(
        bodies,
        lattice,
        sand_thickness_m=sand_cells * H,
        sand_material="fictitious_sand",
        **changes,
    )


def _found(result: GeneratedMaterialDomain) -> dict[str, RuleWarning]:
    """The warnings of these checks by quantity: at most one of each kind."""
    warnings = [w for w in result.warnings if w.quantity in TOGETHER]
    found = {str(w.quantity): w for w in warnings}
    assert len(found) == len(warnings)
    return found


BLOCK: Box = ((0, 0, 0), (12, 12, 8))


def _chill_below(gap: float, thickness: float = 6) -> DomainBody:
    return _body("chill", CHILL, ((0, 0, -gap - thickness), (12, 12, -gap)))


# Gaps between two bodies (#2500) --------------------------------------------------------


@pytest.mark.parametrize("category", [CHILL, SLEEVE, RISER, GATING])
@pytest.mark.parametrize(
    ("gap", "expected"),
    [
        (0.0, None),
        (0.001, None),  # rounded coordinates
        (0.01, md.BODY_GAP_CLOSED_QUANTITY),  # flat faces leave no slits between facets
        (0.05, md.BODY_GAP_CLOSED_QUANTITY),
        (0.2, md.BODY_GAP_CLOSED_QUANTITY),
        (0.4, md.BODY_GAP_CLOSED_QUANTITY),
        (0.6, md.BODY_GAP_OPENED_QUANTITY),
        (0.9, md.BODY_GAP_OPENED_QUANTITY),
        (1.0, md.BODY_WITHOUT_METAL_QUANTITY),  # the grid shows this gap as it is
        (3.0, md.BODY_WITHOUT_METAL_QUANTITY),
    ],
)
def test_a_narrow_gap_between_two_bodies_gives_a_warning(
    category: MaterialCategory, gap: float, expected: str | None
) -> None:
    other = _body("other", category, ((0, 0, -gap - 6), (12, 12, -gap)))
    found = _found(_domain(_body("casting", CASTING, BLOCK), other))
    assert list(found) == ([] if expected is None else [expected])
    if expected is not None:
        assert "'other'" in found[expected].message
    if gap in (0.2, 0.6):
        assert expected is not None
        # The bodies face each other on 12 x 12 cells of 25 mm2.
        assert f"(gap {gap * H * 1000:.3g} mm on 36 of 36 cm2)" in found[expected].message


def test_the_warning_names_the_width_of_the_gap_and_the_voxel() -> None:
    riser = _body("riser", RISER, ((2, 2, 8.04), (10, 10, 16)))
    message = _found(_domain(_body("casting", CASTING, BLOCK), riser))[
        md.BODY_GAP_CLOSED_QUANTITY
    ].message
    assert "narrower than a voxel (5 mm)" in message
    assert "'casting' and 'riser' (gap 0.2 mm on " in message
    assert "as one piece of metal" in message


def _cylinder(radius_m: float, height_m: float, sections: int, turn: float) -> trimesh.Trimesh:
    mesh = trimesh.creation.cylinder(radius_m, height_m, sections=sections)
    x, y, z = np.asarray(mesh.vertices).T
    cos, sin = np.cos(turn), np.sin(turn)
    turned = np.column_stack([cos * x - sin * y, sin * x + cos * y, z])
    return trimesh.Trimesh(turned, mesh.faces, process=False)


def _from(name: str, category: MaterialCategory, mesh: trimesh.Trimesh) -> DomainBody:
    return DomainBody(
        name, category, "fictitious_alloy", SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)
    )


@pytest.mark.parametrize("radius_m", [0.02, 0.035])
@pytest.mark.parametrize("facets", [(16, 16), (24, 30), (32, 48), (64, 40), (128, 96)])
@pytest.mark.parametrize("turn", [0.0, 0.4])
def test_the_slits_of_a_round_neck_in_its_hole_give_no_warning(
    radius_m: float, facets: tuple[int, int], turn: float
) -> None:
    hole = trimesh.creation.annulus(radius_m, radius_m + 0.03, 0.05, sections=facets[1])
    neck = _cylinder(radius_m, 0.05, facets[0], turn * 2 * np.pi / facets[0])
    assert not _found(_domain(_from("casting", CASTING, hole), _from("neck", RISER, neck)))


@pytest.mark.parametrize(("gap_mm", "warns"), [(0.0, False), (0.2, True)])
def test_a_gap_around_a_finely_faceted_neck_gives_a_warning(gap_mm: float, warns: bool) -> None:
    # The facets of 128 sections leave slits of at most 0.01 mm on a radius of 35 mm.
    hole = trimesh.creation.annulus(0.035, 0.065, 0.05, sections=128)
    neck = _cylinder(0.035 - gap_mm / 1e3, 0.05, 128, 0.02)
    found = _found(_domain(_from("casting", CASTING, hole), _from("neck", RISER, neck)))
    assert list(found) == ([md.BODY_GAP_CLOSED_QUANTITY] if warns else [])


@pytest.mark.parametrize(("lift_mm", "warns"), [(0.0, False), (0.45, True)])
def test_a_small_riser_on_one_facet_of_a_pipe(lift_mm: float, warns: bool) -> None:
    # The pipe of 150 mm radius has 90 facets, 10.5 mm wide and at most 0.091 mm inside the true
    # cylinder. The riser is 8 mm wide and stands on the true cylinder: in the meshes the two never
    # meet. The facets next to that one lie outside the riser.
    pipe = _cylinder(0.15, 0.1, 90, np.pi / 90)
    foot = 0.15 + lift_mm / 1e3
    riser = trimesh.creation.box(bounds=((foot, -0.004, -0.02), (foot + 0.05, 0.004, 0.02)))
    found = _found(_domain(_from("casting", CASTING, pipe), _from("riser", RISER, riser)))
    assert list(found) == ([md.BODY_GAP_CLOSED_QUANTITY] if warns else [])


def _split(mesh: trimesh.Trimesh, times: int) -> trimesh.Trimesh:
    for _ in range(times):
        mesh = mesh.subdivide()
    return mesh


@pytest.mark.parametrize("facets", [(24, 30), (48, 64), (96, 128)])
@pytest.mark.parametrize("times", [1, 2])
def test_facets_cut_into_coplanar_triangles_give_no_warning(
    facets: tuple[int, int], times: int
) -> None:
    # Most of the triangles have only neighbors in their own plane then.
    hole = trimesh.creation.annulus(0.035, 0.065, 0.05, sections=facets[1])
    neck = _cylinder(0.035, 0.05, facets[0], np.pi / facets[0])
    casting = _from("casting", CASTING, _split(hole, times))
    assert not _found(_domain(casting, _from("neck", RISER, _split(neck, times))))


@pytest.mark.parametrize(("radius_mm", "sections"), [(5, 9), (5, 10), (8, 11)])
def test_a_neck_with_few_facets_in_its_hole_gives_no_warning(radius_mm: int, sections: int) -> None:
    radius_m = radius_mm / 1e3
    hole = trimesh.creation.annulus(radius_m, radius_m + 0.03, 0.05, sections=sections)
    neck = _cylinder(radius_m, 0.05, sections, np.pi / sections)
    assert not _found(_domain(_from("casting", CASTING, hole), _from("neck", RISER, neck)))


@pytest.mark.parametrize("times", [1, 3])
def test_facets_cut_into_triangles_with_rounded_corners_give_no_warning(times: int) -> None:
    def rounded(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
        mesh = _split(mesh, times)
        return trimesh.Trimesh(np.round(mesh.vertices, 5), mesh.faces, process=False)

    hole = trimesh.creation.annulus(0.035, 0.065, 0.05, sections=30)
    neck = _cylinder(0.035, 0.05, 24, 0.1)
    casting = _from("casting", CASTING, rounded(hole))
    assert not _found(_domain(casting, _from("neck", RISER, rounded(neck))))


@pytest.mark.parametrize("depth_m", [0.0, 1e-6, 5e-6])
def test_a_sliver_between_two_facets_does_not_make_them_flat(depth_m: float) -> None:
    # A square in the plane z = 0 beside one that is turned by 20 degrees, with a sliver between.
    slope = np.array([np.cos(np.radians(20)), 0.0, np.sin(np.radians(20))]) * 0.01
    a, b, c, d = np.array([(-0.01, 0, 0), (0, 0, 0), (0, 0.01, 0), (-0.01, 0.01, 0)])
    middle = (b + c) / 2 - (depth_m, 0, 0)
    e, f = b + slope, c + slope
    plain = np.array([(a, b, d), (b, c, d), (b, e, c), (e, f, c)])
    with_sliver = np.array(
        [(a, b, d), (b, c, d), (b, middle, c), (b, e, middle), (e, f, middle), (f, c, middle)]
    )
    expected = body_contacts._facet_slit_m(plain, 1e-5)
    assert expected == pytest.approx(expected[0])
    assert expected[0] > 0.5 * 0.01 * np.tan(np.radians(20) / 4)  # the height of the arc
    assert body_contacts._facet_slit_m(with_sliver, 1e-5) == pytest.approx(expected[0], rel=0.01)


@pytest.mark.parametrize("angle_deg", [10.0, 20.0, 45.0])
@pytest.mark.parametrize("gap_mm", [0.05, 0.4])
def test_a_bevel_beside_a_flat_face_does_not_hide_a_gap(angle_deg: float, gap_mm: float) -> None:
    drop = 0.005 * np.tan(np.radians(angle_deg))
    corners = [(x, y, z) for x in (-0.04, 0.04) for y in (-0.04, 0.04) for z in (0.0, 0.04 - drop)]
    corners += [(x, y, 0.04) for x in (-0.035, 0.035) for y in (-0.035, 0.035)]
    casting = trimesh.convex.convex_hull(np.array(corners))
    foot = 0.04 + gap_mm / 1e3
    riser = trimesh.creation.box(bounds=((-0.02, -0.02, foot), (0.02, 0.02, 0.08)))
    found = _found(_domain(_from("casting", CASTING, casting), _from("riser", RISER, riser)))
    assert list(found) == [md.BODY_GAP_CLOSED_QUANTITY]
    area = re.search(r"mm on ([\d.]+) of ([\d.]+) cm2", found[md.BODY_GAP_CLOSED_QUANTITY].message)
    assert area is not None
    assert area[1] == area[2]


def test_a_fillet_beside_a_flat_face_does_not_hide_a_gap() -> None:
    # The flat top is 40 mm wide, the first facet of its rounded edge 1 mm: the top is no chord.
    angle = np.linspace(0.0, 0.5 * np.pi, 11)
    arc = np.column_stack([0.02 + 0.006 * np.sin(angle), 0.034 + 0.006 * np.cos(angle)])
    outline = np.vstack([arc, [(0.026, 0.0), (-0.026, 0.0)], (arc * (-1, 1))[::-1]])
    casting = trimesh.convex.convex_hull(
        np.vstack([np.insert(outline, 1, y, axis=1) for y in (0.0, 0.06)])
    )
    riser = trimesh.creation.box(bounds=((-0.02, 0.0, 0.0402), (0.02, 0.06, 0.08)))
    found = _found(_domain(_from("casting", CASTING, casting), _from("riser", RISER, riser)))
    assert list(found) == [md.BODY_GAP_CLOSED_QUANTITY]


@pytest.mark.parametrize("gap", [0.3, 0.6])
@pytest.mark.parametrize(("foot", "warns"), [(3, True), (7, True), (10, False)])
def test_a_gap_beside_a_foot_that_touches_gives_a_warning(
    gap: float, foot: int, warns: bool
) -> None:
    # A plate above the chill beside a foot on it: 3 of 12 cells touch, or 7, or 10 (83 %).
    casting = _body("casting", CASTING, ((0, 0, gap), (12, 12, 8)), ((0, 0, 0), (foot, 12, gap)))
    found = _found(_domain(casting, _chill_below(0)))
    quantity = md.BODY_GAP_OPENED_QUANTITY if gap > 0.5 else md.BODY_GAP_CLOSED_QUANTITY
    assert list(found) == ([quantity] if warns else [])
    if warns:
        pattern = r"\(gap ([\d.]+) mm on ([\d.]+) of ([\d.]+) cm2\)"
        area = re.search(pattern, found[quantity].message)
        assert area is not None
        # The gap is that of the plate, not a mean with the foot.
        assert float(area[1]) == pytest.approx(5 * gap)
        # In a strip as wide as the gap the nearest point is on the foot.
        strip = gap * 12 * 0.25 + 0.3
        assert float(area[2]) == pytest.approx((12 - foot) * 12 * 0.25, abs=strip)
        assert float(area[3]) == pytest.approx(36, abs=strip)


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize(
    ("gap_mm", "quantity"), [(2.8, True), (4.0, True), (4.9, True), (5.1, False)]
)
def test_the_width_of_a_gap_counts_in_voxels_across_it(
    axis: int, gap_mm: float, quantity: bool
) -> None:
    # Voxels of 5 mm across the gap and of 2 and 3 mm along it. The casting ends at 47.6 mm, just
    # beyond a voxel center at 47.5 mm, so gaps up to 4.9 mm have no center in them.
    spacing_m = np.roll([0.005, 0.002, 0.003], axis).tolist()

    def slab(low_mm: float, high_mm: float) -> SurfaceMesh:
        low, high = np.array([low_mm, 0.0, 0.0]) / 1e3, np.array([high_mm, 60.0, 60.0]) / 1e3
        mesh = t0.boxes_union_mesh([(tuple(np.roll(low, axis)), tuple(np.roll(high, axis)))])
        return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)

    result = generate_material_domain(
        [
            DomainBody("casting", CASTING, "fictitious_alloy", slab(0.0, 47.6)),
            DomainBody("chill", CHILL, "fictitious_chill", slab(47.6 + gap_mm, 80.0)),
        ],
        GridLayout((0.0, 0.0, 0.0), tuple(spacing_m), (1, 1, 1), Alignment(), 0),
        sand_thickness_m=0.03,
        sand_material="fictitious_sand",
    )
    found = _found(result)
    assert list(found) == [
        md.BODY_GAP_CLOSED_QUANTITY if quantity else md.BODY_WITHOUT_METAL_QUANTITY
    ]
    if quantity:
        voxel = " x ".join(f"{1000.0 * h:.3g}" for h in spacing_m)
        assert f"narrower than a voxel ({voxel} mm)" in found[md.BODY_GAP_CLOSED_QUANTITY].message


def test_an_inverted_body_has_its_gap_reported() -> None:
    mesh = _boxes(((0, 0, -6.3), (12, 12, -0.3)))
    inverted = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:, ::-1], merge_vertices=False)
    chill = DomainBody("chill", CHILL, "fictitious_chill", inverted)
    found = _found(_domain(_body("casting", CASTING, BLOCK), chill))
    assert list(found) == [md.BODY_GAP_CLOSED_QUANTITY]


@pytest.mark.parametrize("thickness", [0.4, 0.6, 1.0])
def test_a_body_that_fills_the_space_between_two_others_is_no_gap(thickness: float) -> None:
    casting = _body("casting", CASTING, BLOCK)
    pad = _body("pad", SLEEVE, ((0, 0, -thickness), (12, 12, 0)))
    found = _found(_domain(casting, pad, _chill_below(thickness)))
    pairs = "".join(w.message for w in found.values())
    # A pad with cells lies between the two. One without cells is a warning of its own, and the
    # grid then closes the space.
    assert ("'casting' and 'chill'" in pairs) == (thickness < 0.5)


def test_one_warning_lists_all_pairs() -> None:
    chills = [
        _body(name, CHILL, ((x, 0, -6.3), (x + 4, 12, -0.3)))
        for name, x in (("left", 0), ("right", 8))
    ]
    found = _found(_domain(_body("casting", CASTING, BLOCK), *chills))
    assert list(found) == [md.BODY_GAP_CLOSED_QUANTITY]
    warning = found[md.BODY_GAP_CLOSED_QUANTITY]
    assert warning.value == 2
    assert "'left'" in warning.message
    assert "'right'" in warning.message


def test_a_body_can_reach_the_metal_through_another_one() -> None:
    casting = _body("casting", CASTING, BLOCK)
    second = _body("second", CHILL, ((0, 0, -9), (12, 12, -6)))
    assert not _found(_domain(casting, _chill_below(0), second, sand_cells=12))
    found = _found(_domain(casting, second, sand_cells=12))
    assert list(found) == [md.BODY_WITHOUT_METAL_QUANTITY]


def test_metal_that_reaches_no_casting_gives_a_warning() -> None:
    # A neck and a riser touch each other, but not the casting two cells below them.
    casting = _body("casting", CASTING, BLOCK)
    neck = _body("neck", GATING, ((4, 4, 10), (8, 8, 12)))
    riser = _body("riser", RISER, ((2, 2, 12), (10, 10, 20)))
    found = _found(_domain(casting, neck, riser))
    assert list(found) == [md.BODY_WITHOUT_METAL_QUANTITY]
    assert "'neck', 'riser'" in found[md.BODY_WITHOUT_METAL_QUANTITY].message


@pytest.mark.parametrize("sunk", [3.0, 5.0])
def test_a_round_riser_sunk_into_a_wall_gives_no_warning(sunk: float) -> None:
    # Beside the overlap the round side and the wall enclose an acute notch. For a riser sunk by
    # less than about three voxels the grid cannot tell the notch from a gap.
    mesh = trimesh.creation.cylinder(8 * H, 16 * H, sections=64)
    mesh.apply_translation((-(8 - sunk) * H, 6 * H, 0.0))
    riser = DomainBody(
        "riser", RISER, "fictitious_alloy", SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)
    )
    casting = _body("casting", CASTING, ((0, -12, -12), (10, 24, 12)))
    assert not _found(_domain(casting, riser))


@pytest.mark.parametrize("slack", [0.0, 0.3, 0.6])
def test_a_loose_sleeve_does_not_hide_that_a_riser_floats(slack: float) -> None:
    casting = _body("casting", CASTING, BLOCK)
    riser = _body("riser", RISER, ((2, 2, 14), (10, 10, 22)))
    sleeve = _body("sleeve", SLEEVE, ((10 + slack, 2, 14), (13 + slack, 10, 22)))
    found = _found(_domain(casting, riser, sleeve))
    assert "'riser'" in found[md.BODY_WITHOUT_METAL_QUANTITY].message
    assert "'sleeve'" not in found[md.BODY_WITHOUT_METAL_QUANTITY].message


@pytest.mark.parametrize("gap", [0.3, 0.6])
def test_a_gap_is_found_when_the_lattice_does_not_start_at_zero(gap: float) -> None:
    shift = (100.3, -40.7, 17.4)

    def moved(name: str, category: MaterialCategory, low: float, high: float) -> DomainBody:
        a, b, c = shift
        return _body(name, category, ((a, b, c + low), (a + 12, b + 12, c + high)))

    x, y, z = (H * s for s in shift)
    result = generate_material_domain(
        [moved("casting", CASTING, 0, 8), moved("chill", CHILL, -6 - gap, -gap)],
        GridLayout((x, y, z), (H, H, H), (1, 1, 1), Alignment(), 0),
        sand_thickness_m=8 * H,
        sand_material="fictitious_sand",
    )
    quantity = md.BODY_GAP_OPENED_QUANTITY if gap > 0.5 else md.BODY_GAP_CLOSED_QUANTITY
    assert list(_found(result)) == [quantity]


def test_the_area_of_a_large_gap_is_right() -> None:
    # 170 x 170 cells: more points than lines that are followed.
    casting = _body("casting", CASTING, ((0, 0, 0), (170, 170, 3)))
    chill = _body("chill", CHILL, ((0, 0, -3.3), (170, 170, -0.3)))
    found = _found(_domain(casting, chill, sand_cells=2))
    message = found[md.BODY_GAP_CLOSED_QUANTITY].message
    area = re.search(r"mm on ([\d.e+]+) of ([\d.e+]+) cm2", message)
    assert area is not None
    assert float(area[1]) == pytest.approx(170 * 170 * 0.25, rel=0.01)
    assert float(area[2]) == pytest.approx(170 * 170 * 0.25, rel=0.01)


def test_metal_is_not_connected_through_a_chill() -> None:
    casting = _body("casting", CASTING, BLOCK)
    chill = _body("chill", CHILL, ((0, 0, 8), (12, 12, 11)))
    riser = _body("riser", RISER, ((2, 2, 11), (10, 10, 18)))
    found = _found(_domain(casting, chill, riser))
    assert list(found) == [md.BODY_WITHOUT_METAL_QUANTITY]
    assert "'riser'" in found[md.BODY_WITHOUT_METAL_QUANTITY].message
    assert "'chill'" not in found[md.BODY_WITHOUT_METAL_QUANTITY].message


def test_two_floating_risers_with_a_gap_between_them_are_both_named() -> None:
    casting = _body("casting", CASTING, BLOCK)
    one = _body("one", RISER, ((0, 2, 14), (5, 10, 22)))
    other = _body("other", RISER, ((5.6, 2, 14), (11, 10, 22)))
    found = _found(_domain(casting, one, other))
    assert set(found) == {md.BODY_GAP_OPENED_QUANTITY, md.BODY_WITHOUT_METAL_QUANTITY}
    assert "'one', 'other'" in found[md.BODY_WITHOUT_METAL_QUANTITY].message


def test_a_riser_above_a_chill_on_the_casting_is_named() -> None:
    # The gap to the chill does not explain that the riser does not reach the casting.
    casting = _body("casting", CASTING, BLOCK)
    chill = _body("chill", CHILL, ((0, 0, 8), (12, 12, 11)))
    riser = _body("riser", RISER, ((2, 2, 11.6), (10, 10, 20)))
    found = _found(_domain(casting, chill, riser))
    assert set(found) == {md.BODY_GAP_OPENED_QUANTITY, md.BODY_WITHOUT_METAL_QUANTITY}
    assert "'riser'" in found[md.BODY_WITHOUT_METAL_QUANTITY].message


def test_a_gap_that_the_grid_opens_and_closes_in_parts_is_reported() -> None:
    # Of 12 rows 2 have a gap that is closed and 2 one that is opened: a third in all.
    casting = _body(
        "casting", CASTING, ((0, 0, 0.6), (12, 12, 8)), ((0, 0, 0.3), (10, 12, 0.6)),
        ((0, 0, 0), (8, 12, 0.3)),
    )  # fmt: skip
    found = _found(_domain(casting, _chill_below(0)))
    assert found
    assert set(found) <= {md.BODY_GAP_OPENED_QUANTITY, md.BODY_GAP_CLOSED_QUANTITY}


def test_a_riser_that_is_the_only_metal_needs_no_contact() -> None:
    assert not _found(_domain(_body("riser", RISER, BLOCK)))


def test_a_core_with_a_gap_gives_no_warning() -> None:
    # The gap is filled with sand, as on the grid.
    core = _body("core", SAND, ((0, 0, -6.6), (12, 12, -0.6)))
    assert not _found(_domain(_body("casting", CASTING, BLOCK), core))


@pytest.mark.parametrize("facets", [(24, 24), (24, 30), (64, 40)])
def test_a_round_riser_in_its_sleeve_gives_no_warning(facets: tuple[int, int]) -> None:
    # Different facets on the two sides of the contact leave slits, and overlaps, of 0.05 cells.
    def ring(outer: float, inner: float | None, sections: int) -> SurfaceMesh:
        height = 10 * H
        mesh = (
            trimesh.creation.cylinder(outer * H, height, sections=sections)
            if inner is None
            else trimesh.creation.annulus(inner * H, outer * H, height, sections=sections)
        )
        mesh.apply_translation((0.0, 0.0, 0.5 * height))
        return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)

    riser = DomainBody("riser", RISER, "fictitious_alloy", ring(6.03, None, facets[0]))
    sleeve = DomainBody("sleeve", SLEEVE, "fictitious_sleeve", ring(10.07, 6.03, facets[1]))
    casting = _body("casting", CASTING, ((-12, -12, -8), (12, 12, 0)))
    assert not _found(_domain(casting, riser, sleeve))


def test_a_sleeve_drawn_as_a_full_cylinder_gives_only_the_warning_about_its_cells() -> None:
    def cylinder(radius: float) -> SurfaceMesh:
        mesh = trimesh.creation.cylinder(radius * H, 10 * H, sections=48)
        mesh.apply_translation((0.0, 0.0, 5 * H))
        return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)

    casting = _body("casting", CASTING, ((-10, -10, -8), (10, 10, 0)))
    riser = DomainBody("riser", RISER, "fictitious_alloy", cylinder(5))
    sleeve = DomainBody("sleeve", SLEEVE, "fictitious_sleeve", cylinder(8))
    assert list(_found(_domain(casting, riser, sleeve))) == [md.LOST_CELLS_QUANTITY]


# Cells lost to metal (#2501) -------------------------------------------------------------


@pytest.mark.parametrize("inside", [0, 2, 3, 20])
def test_a_mold_body_that_overlaps_metal_gives_a_warning(inside: int) -> None:
    # A core of 41 layers, some of them in the casting: 2 layers are 4.9 % and 3 are 7.3 %.
    casting = _body("casting", CASTING, ((0, 0, 0), (12, 12, 24)))
    core = _body("core", SAND, ((4, 4, inside - 41), (8, 8, inside)))
    found = _found(_domain(casting, core, sand_cells=42))
    share = inside / 41
    assert (md.LOST_CELLS_QUANTITY in found) == (inside >= 3)
    if md.LOST_CELLS_QUANTITY in found:
        warning = found[md.LOST_CELLS_QUANTITY]
        assert warning.value == pytest.approx(share)
        assert f"'core' ({16 * inside} of {16 * 41} cells" in warning.message


def test_cells_lost_to_another_mold_body_or_the_box_do_not_count() -> None:
    casting = _body("casting", CASTING, BLOCK)
    core = _body("core", SAND, ((0, 0, -30), (12, 12, 0)))
    found = _found(_domain(casting, _chill_below(0), core))
    assert md.LOST_CELLS_QUANTITY not in found


# One coordinate band for all bodies (#2502) -----------------------------------------------


@pytest.mark.parametrize("step_mm", [42.5, 42.5002, 42.5005, 42.502, 42.503, 42.504, 42.51])
def test_bodies_that_touch_near_a_plane_of_voxel_centers_keep_their_contact(step_mm: float) -> None:
    # A casting 770 mm long and a chill of 100 mm: their own bands differ by a factor of 7.
    z = step_mm / 5.0
    casting = _body("casting", CASTING, ((0, 0, 0), (154, 12, z)), ((140, 0, z), (154, 12, 16)))
    chill = _body("chill", CHILL, ((0, 0, z), (20, 12, z + 6)))
    result = _domain(casting, chill, sand_cells=4)
    domain = result.domain
    ids = [domain.table.material_id(b.category, b.material) for b in (casting, chill)]
    assert domain.face_area_m2(ids[0], ids[1]) == pytest.approx(20 * 12 * H * H)
    assert not _found(result)


# Tops below the open one (#2504), and metal above it (#2505) -------------------------------

BASE: Box = ((0, 0, -6), (24, 8, 0))


def _open(*bodies: DomainBody, up: Triple = (0, 0, 1)) -> dict[str, RuleWarning]:
    return _found(_domain(*bodies, open_tops=["riser"], up=up))


@pytest.mark.parametrize("lower", [0, 0.4, 2, 5])
def test_a_second_top_of_an_open_body_gives_a_warning(lower: float) -> None:
    riser = _body("riser", RISER, ((0, 0, 0), (8, 8, 12)), ((16, 0, 0), (24, 8, 12 - lower)))
    found = _open(_body("casting", CASTING, BASE), riser)
    if lower < 0.5:
        assert not found
        return
    assert list(found) == [md.SECOND_TOP_QUANTITY]
    warning = found[md.SECOND_TOP_QUANTITY]
    assert warning.value == 64
    assert f"'riser' (16 cm2 about {5 * lower} mm lower)" in warning.message


@pytest.mark.parametrize("height", [0.0, 1.0, 5.0])
@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("lower", [0, 5])
def test_a_second_top_is_found_for_every_height_of_the_mold(
    height: float, sign: int, lower: int
) -> None:
    # With a height of 0 the box ends at the open top: there are no cells above it.
    def turned(low: Triple, high: Triple) -> Box:
        a, b = sign * low[2], sign * high[2]
        return (low[0], low[1], min(a, b)), (high[0], high[1], max(a, b))

    parts = turned((0, 0, 0), (8, 8, 12)), turned((16, 0, 0), (24, 8, 12 - lower))
    result = _domain(
        _body("casting", CASTING, turned(*BASE)),
        _body("riser", RISER, *parts),
        open_tops=["riser"],
        up=(0, 0, sign),
        mold_above_open_top_m=height * H,
    )
    found = _found(result)
    assert list(found) == ([md.SECOND_TOP_QUANTITY] if lower else [])
    if lower:
        assert "'riser' (16 cm2 about 25 mm lower)" in found[md.SECOND_TOP_QUANTITY].message


def test_a_shoulder_or_a_part_under_other_metal_is_no_second_top() -> None:
    casting = _body("casting", CASTING, BASE)
    shoulder = _body("riser", RISER, ((0, 0, 0), (16, 8, 6)), ((0, 0, 6), (8, 8, 12)))
    assert not _open(casting, shoulder)
    # A foot of the riser that carries the runner.
    foot = _body("riser", RISER, ((0, 0, 0), (8, 8, 12)), ((8, 0, 0), (24, 8, 2)))
    assert not _open(casting, foot, _body("runner", GATING, ((16, 0, 2), (24, 8, 8))))


def test_a_shoulder_that_meets_the_neck_at_an_edge_is_no_second_top() -> None:
    # The cells of the two parts meet at an edge; the parts themselves overlap by 0.4 cells.
    riser = _body("riser", RISER, ((0, 0, 0), (4.3, 4.3, 12)), ((3.9, 3.9, 0), (8, 8, 6)))
    assert not _open(_body("casting", CASTING, BASE), riser)


@pytest.mark.parametrize(("height", "above"), [(12, 0), (13, 1), (20, 8)])
def test_connected_metal_above_an_open_top_gives_a_warning(height: int, above: int) -> None:
    casting = _body("casting", CASTING, BASE, ((16, 0, 0), (24, 8, height)))
    found = _open(casting, _body("riser", RISER, ((0, 0, 0), (8, 8, 12))))
    assert list(found) == ([md.METAL_ABOVE_TOP_QUANTITY] if above else [])
    if above:
        warning = found[md.METAL_ABOVE_TOP_QUANTITY]
        assert warning.value == above
        assert f"'riser' (up to about {5 * above} mm higher)" in warning.message


def test_separate_metal_can_stand_above_an_open_top() -> None:
    casting = _body("casting", CASTING, BASE)
    tower = _body("tower", CASTING, ((32, 0, -6), (40, 8, 20)))
    assert not _open(casting, _body("riser", RISER, ((0, 0, 0), (8, 8, 12))), tower)


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("upwards", [True, False])
def test_the_levels_are_found_in_every_direction(axis: int, upwards: bool) -> None:
    sign = 1 if upwards else -1

    def turned(low: Triple, high: Triple) -> Box:
        corners = np.roll(np.array([low, high], dtype=float), axis - 2, axis=1)
        corners[:, axis] *= sign
        a, b = corners.min(axis=0).tolist(), corners.max(axis=0).tolist()
        return (a[0], a[1], a[2]), (b[0], b[1], b[2])

    casting = _body(
        "casting", CASTING, turned((0, 0, -6), (32, 8, 0)), turned((28, 0, 0), (32, 8, 15))
    )
    riser = _body("riser", RISER, turned((0, 0, 0), (8, 8, 12)), turned((16, 0, 0), (24, 8, 10)))
    up = [0.0, 0.0, 0.0]
    up[axis] = sign
    found = _open(casting, riser, up=(up[0], up[1], up[2]))
    assert set(found) == {md.SECOND_TOP_QUANTITY, md.METAL_ABOVE_TOP_QUANTITY}
    assert found[md.SECOND_TOP_QUANTITY].value == 64
    assert found[md.METAL_ABOVE_TOP_QUANTITY].value == 3
