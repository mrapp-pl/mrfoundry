"""Tests of the parametric T0 solids and their analytic properties."""

import math
import re
from collections.abc import Callable

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import t0


def test_cube_properties() -> None:
    solid = t0.cube(0.1)
    assert solid.volume_m3 == pytest.approx(1e-3)
    assert solid.area_m2 == pytest.approx(0.06)
    assert solid.modulus_m == pytest.approx(0.1 / 6)
    assert solid.inscribed_radius_m == pytest.approx(0.05)


def test_sphere_properties() -> None:
    solid = t0.sphere(0.05)
    assert solid.volume_m3 == pytest.approx(4 / 3 * math.pi * 0.05**3)
    assert solid.area_m2 == pytest.approx(4 * math.pi * 0.05**2)
    assert solid.modulus_m == pytest.approx(0.05 / 3)
    assert solid.inscribed_radius_m == pytest.approx(0.05)
    assert solid.parameters == {"radius_m": 0.05}


def test_cylinder_properties() -> None:
    solid = t0.cylinder(0.05, 0.3)
    assert solid.volume_m3 == pytest.approx(math.pi * 0.05**2 * 0.3)
    assert solid.area_m2 == pytest.approx(2 * math.pi * 0.05**2 + 2 * math.pi * 0.05 * 0.3)
    assert solid.inscribed_radius_m == pytest.approx(0.05)
    # A short cylinder is limited by its height.
    assert t0.cylinder(0.05, 0.04).inscribed_radius_m == pytest.approx(0.02)
    # 256 sides by default: 256 triangles in each cap and two in each side face.
    assert len(solid.mesh.faces) == 4 * 256


@pytest.mark.parametrize("radius_m", [0.05, 1e-3, 9e-4, 5e-4, 1e-4, 1e-6])
@pytest.mark.parametrize("sections", [3, 64, 256])
def test_cylinder_mesh_is_closed_at_every_radius(radius_m: float, sections: int) -> None:
    # Issue #239 finding 5: trimesh dropped the cap triangles, whose area in m^2 fell below
    # its merge tolerance, for radii below about 0.9 mm with 256 sections.
    height_m = 4.0 * radius_m
    mesh = t0.cylinder(radius_m, height_m, sections=sections).mesh
    assert mesh.is_watertight
    assert len(mesh.vertices_m) == 2 * sections + 2
    assert len(mesh.faces) == 4 * sections
    # The prism over the inscribed regular polygon, with outward normals.
    polygon_m2 = sections / 2.0 * math.sin(2.0 * math.pi / sections) * radius_m**2
    assert mesh.volume_m3 == pytest.approx(polygon_m2 * height_m, rel=1e-12)


def test_plate_properties() -> None:
    solid = t0.plate(0.02, 0.4, 0.3)
    assert solid.volume_m3 == pytest.approx(0.02 * 0.4 * 0.3)
    assert solid.area_m2 == pytest.approx(2 * (0.4 * 0.3 + 0.4 * 0.02 + 0.3 * 0.02))
    assert solid.inscribed_radius_m == pytest.approx(0.01)
    # Whichever dimension is the smallest limits the sphere.
    assert t0.plate(0.4, 0.02, 0.3).inscribed_radius_m == pytest.approx(0.01)
    assert t0.plate(0.4, 0.3, 0.02).inscribed_radius_m == pytest.approx(0.01)


@pytest.mark.parametrize(
    ("solid", "rel"),
    [
        # Box-based solids are represented exactly by their meshes.
        (t0.cube(0.1), 1e-12),
        (t0.plate(0.02, 0.2, 0.15), 1e-12),
        (t0.l_junction(0.02, 0.1, 0.08), 1e-12),
        (t0.t_junction(0.02, 0.12, 0.08, 0.1), 1e-12),
        (t0.x_junction(0.02, 0.12, 0.1), 1e-12),
        # Faceted approximations of curved solids.
        (t0.cylinder(0.05, 0.2), 2e-4),
        (t0.sphere(0.05), 3e-3),
    ],
    ids=lambda v: getattr(v, "name", str(v)),
)
def test_mesh_matches_analytic_volume_and_area(solid: t0.T0Solid, rel: float) -> None:
    assert solid.mesh.is_watertight
    assert solid.mesh.volume_m3 == pytest.approx(solid.volume_m3, rel=rel)
    assert solid.mesh.area_m2 == pytest.approx(solid.area_m2, rel=rel)


@pytest.mark.parametrize(
    ("solid", "corner_m", "extent_m", "parameters"),
    [
        (lambda: t0.cube(0.1), (-0.05, -0.05, -0.05), (0.1, 0.1, 0.1), {"edge_m": 0.1}),
        (
            lambda: t0.plate(0.02, 0.4, 0.3),
            (-0.2, -0.15, -0.01),
            (0.4, 0.3, 0.02),
            {"thickness_m": 0.02, "length_m": 0.4, "width_m": 0.3},
        ),
        (
            lambda: t0.cylinder(0.05, 0.3),
            (-0.05, -0.05, -0.15),
            (0.1, 0.1, 0.3),
            {"radius_m": 0.05, "height_m": 0.3},
        ),
        (
            lambda: t0.l_junction(0.02, 0.1, 0.08),
            (0.0, 0.0, 0.0),
            (0.1, 0.1, 0.08),
            {"thickness_m": 0.02, "leg_m": 0.1, "depth_m": 0.08},
        ),
        (
            # The web of 0.07 m stands on the flange of 0.02 m.
            lambda: t0.t_junction(0.02, 0.12, 0.07, 0.1),
            (-0.06, 0.0, 0.0),
            (0.12, 0.09, 0.1),
            {"thickness_m": 0.02, "flange_width_m": 0.12, "web_height_m": 0.07, "depth_m": 0.1},
        ),
        (
            lambda: t0.x_junction(0.02, 0.12, 0.1),
            (-0.06, -0.06, 0.0),
            (0.12, 0.12, 0.1),
            {"thickness_m": 0.02, "span_m": 0.12, "depth_m": 0.1},
        ),
    ],
    ids=["cube", "plate", "cylinder", "l_junction", "t_junction", "x_junction"],
)
def test_solids_lie_where_their_docstrings_say(
    solid: Callable[[], t0.T0Solid],
    corner_m: tuple[float, float, float],
    extent_m: tuple[float, float, float],
    parameters: dict[str, float],
) -> None:
    built = solid()
    np.testing.assert_allclose(built.mesh.bounds_m[0], corner_m, atol=1e-12)
    np.testing.assert_allclose(built.mesh.extent_m, extent_m, rtol=1e-12)
    assert built.parameters == parameters


def test_junction_inscribed_radius_closed_forms() -> None:
    t = 0.02
    assert t0.l_junction(t, 0.1, 0.1).inscribed_radius_m == pytest.approx((2 - math.sqrt(2)) * t)
    assert t0.t_junction(t, 0.12, 0.08, 0.1).inscribed_radius_m == pytest.approx(5 * t / 8)
    assert t0.x_junction(t, 0.12, 0.1).inscribed_radius_m == pytest.approx(t / math.sqrt(2))
    # A shallow extrusion limits the ball to half the depth.
    assert t0.x_junction(t, 0.12, 0.01).inscribed_radius_m == pytest.approx(0.005)
    assert t0.l_junction(t, 0.1, 0.01).inscribed_radius_m == pytest.approx(0.005)
    assert t0.t_junction(t, 0.12, 0.08, 0.01).inscribed_radius_m == pytest.approx(0.005)


def test_junction_inscribed_radius_with_the_shortest_arms_that_hold_the_circle() -> None:
    # T, thickness 8: the circle of radius 5 needs a flange of 10 and a height of 8 + 2 = 10.
    assert t0.t_junction(8.0, 10.0, 2.0, 20.0).inscribed_radius_m == 5.0
    assert t0.t_junction(8.0, 9.99, 2.0, 20.0).inscribed_radius_m is None
    assert t0.t_junction(8.0, 10.0, 1.99, 20.0).inscribed_radius_m is None
    # L: the legs must hold the diameter 2 (2 - sqrt(2)) t = 1.1716 t.
    assert t0.l_junction(1.0, 1.172, 2.0).inscribed_radius_m == pytest.approx(2 - math.sqrt(2))
    assert t0.l_junction(1.0, 1.171, 2.0).inscribed_radius_m is None
    # X: the span must hold the diameter sqrt(2) t = 1.4142 t.
    assert t0.x_junction(1.0, 1.415, 2.0).inscribed_radius_m == pytest.approx(1 / math.sqrt(2))
    assert t0.x_junction(1.0, 1.414, 2.0).inscribed_radius_m is None


def test_junction_inscribed_radius_is_none_when_arms_are_too_short() -> None:
    t = 0.02
    assert t0.l_junction(t, 1.1 * t, 0.1).inscribed_radius_m is None
    assert t0.t_junction(t, 1.2 * t, 0.08, 0.1).inscribed_radius_m is None
    assert t0.t_junction(t, 0.12, 0.1 * t, 0.1).inscribed_radius_m is None
    assert t0.x_junction(t, 1.2 * t, 0.1).inscribed_radius_m is None


@pytest.mark.parametrize(
    "make",
    [
        lambda: t0.cube(0.0),
        lambda: t0.cube(-1.0),
        lambda: t0.plate(0.01, math.inf, 0.1),
        lambda: t0.cylinder(0.05, 0.1, sections=2),
        lambda: t0.sphere(math.nan),
        lambda: t0.l_junction(0.02, 0.02, 0.1),
        lambda: t0.t_junction(0.02, 0.01, 0.05, 0.1),
        lambda: t0.t_junction(0.02, 0.02, 0.05, 0.1),
        lambda: t0.x_junction(0.02, 0.01, 0.1),
        lambda: t0.x_junction(0.02, 0.02, 0.1),
    ],
)
def test_invalid_parameters_raise(make: Callable[[], t0.T0Solid]) -> None:
    with pytest.raises(ValueError, match="must"):
        make()


@pytest.mark.parametrize("bad", [0.0, -0.05, math.nan, math.inf])
@pytest.mark.parametrize(
    ("build", "lengths_m"),
    [
        (t0.cube, {"edge_m": 0.1}),
        (t0.plate, {"thickness_m": 0.02, "length_m": 0.4, "width_m": 0.3}),
        (t0.cylinder, {"radius_m": 0.05, "height_m": 0.1}),
        (t0.sphere, {"radius_m": 0.05}),
        (t0.l_junction, {"thickness_m": 0.02, "leg_m": 0.1, "depth_m": 0.1}),
        (
            t0.t_junction,
            {"thickness_m": 0.02, "flange_width_m": 0.1, "web_height_m": 0.1, "depth_m": 0.1},
        ),
        (t0.x_junction, {"thickness_m": 0.02, "span_m": 0.1, "depth_m": 0.1}),
    ],
    ids=lambda value: getattr(value, "__name__", ""),
)
def test_every_length_must_be_positive_and_finite(
    build: Callable[..., t0.T0Solid], lengths_m: dict[str, float], bad: float
) -> None:
    # A cylinder or a sphere with a negative radius would get a mesh all the same, with a
    # negative area or volume as its analytic value.
    for name in lengths_m:
        with pytest.raises(ValueError, match=f"^{name} must be a positive finite length"):
            build(**{**lengths_m, name: bad})


def test_boxes_union_rejects_empty_and_degenerate_boxes() -> None:
    with pytest.raises(ValueError, match="at least one box"):
        t0.boxes_union_mesh([])
    with pytest.raises(ValueError, match="max_corner"):
        t0.boxes_union_mesh([((0.0, 0.0, 0.0), (1.0, 0.0, 1.0))])


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_boxes_union_rejects_non_finite_corners(bad: float) -> None:
    # Issue #242, finding 9: NaN slipped through the max_corner > min_corner check.
    with pytest.raises(ValueError, match="finite"):
        t0.boxes_union_mesh([((0.0, 0.0, 0.0), (bad, 1.0, 1.0))])
    with pytest.raises(ValueError, match="finite"):
        t0.boxes_union_mesh([((bad, 0.0, 0.0), (1.0, 1.0, 1.0))])


@pytest.mark.parametrize(
    "make",
    [
        lambda: t0.cube(1e-9),
        lambda: t0.boxes_union_mesh([((0.0, 0.0, 0.0), (1e-8, 1e-8, 1e-8))]),
        lambda: t0.plate(1e-9, 0.1, 0.1),
        lambda: t0.l_junction(0.02, 0.02 + 1e-9, 0.1),
        lambda: t0.boxes_union_mesh(
            [((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), ((1.0 + 5e-9, 0.0, 0.0), (2.0, 1.0, 1.0))]
        ),
    ],
    ids=[
        "tiny-cube",
        "cube-of-exactly-the-merge-tolerance",
        "tiny-plate",
        "tiny-leg-step",
        "tiny-gap",
    ],
)
def test_boxes_union_rejects_features_below_the_merge_tolerance(
    make: Callable[[], object],
) -> None:
    # Issue #242, finding 9: features below trimesh's vertex merge tolerance used to end in
    # RuntimeError("box union mesh is not watertight").
    with pytest.raises(ValueError, match="merge tolerance"):
        make()


@pytest.mark.parametrize(
    "boxes",
    [
        [((0.0, 0.0, 0.0), (1.01e-8, 1.01e-8, 1.01e-8))],
        [((0.0, 0.0, 0.0), (2e-8, 2e-8, 2e-8))],
        [((1.0, 1.0, 1.0), (1.0 + 2e-8, 1.0 + 2e-8, 1.0 + 2e-8))],
        [((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), ((1.0 + 2e-8, 0.0, 0.0), (2.0, 1.0, 1.0))],
    ],
    ids=["cube-1.01e-8", "cube-2e-8", "offset-cube-2e-8", "gap-2e-8"],
)
def test_boxes_union_accepts_features_just_above_the_merge_tolerance(
    boxes: list[t0.Box],
) -> None:
    # The merge tolerance of trimesh is 1e-8 m; the check rejects only features at or
    # below it.
    assert t0.boxes_union_mesh(boxes).is_watertight


@pytest.mark.parametrize("far_m", [1e11, -1e11, 1e12])
def test_boxes_union_rejects_corners_beyond_the_reach_of_the_vertex_merge(far_m: float) -> None:
    # trimesh merges vertices by rounding coordinate / 1e-8 m to int64, which overflows
    # past about 9.2e10 m; the mesh then came out open and boxes_union_mesh raised
    # RuntimeError("box union mesh is not watertight").
    lo, hi = sorted((far_m, 2.0 * far_m))
    boxes = [
        ((lo, 0.0, 0.0), (0.5 * (lo + hi), 1.0, 1.0)),
        ((0.5 * (lo + hi), 0.0, 0.0), (hi, 1.0, 1.0)),
    ]
    with pytest.raises(ValueError, match="from the origin"):
        t0.boxes_union_mesh(boxes)


@pytest.mark.parametrize("far_m", [2e11, -2e11])
def test_boxes_union_names_the_distance_of_a_far_corner_on_either_side(far_m: float) -> None:
    # One face near the origin and one far from it, which may be on the negative side.
    lo, hi = sorted((far_m, 1.0))
    with pytest.raises(ValueError, match=r"along x lies 2e\+11 m from the origin"):
        t0.boxes_union_mesh([((lo, 0.0, 0.0), (hi, 1.0, 1.0))])


@pytest.mark.parametrize(
    "make",
    [
        lambda: t0.cube(1e12),
        lambda: t0.cube(1e300),
        lambda: t0.plate(0.02, 1e12, 0.1),
        lambda: t0.l_junction(0.02, 1e12, 0.1),
        lambda: t0.t_junction(0.02, 0.1, 1e12, 0.1),
        lambda: t0.x_junction(0.02, 1e12, 0.1),
    ],
    ids=["cube-1e12", "cube-1e300", "plate", "l-junction", "t-junction", "x-junction"],
)
def test_box_solids_reject_sizes_beyond_the_reach_of_the_vertex_merge(
    make: Callable[[], object],
) -> None:
    # Issue #1121: before the range check, the cubes, the plate and the X junction ended in
    # RuntimeError("box union mesh is not watertight"), while the L and T junctions were built
    # despite an overflow in the vertex merge. The message names the limit, which follows from
    # the merge tolerance of trimesh and the int64 range.
    limit_m = np.iinfo(np.int64).max * trimesh.tol.merge
    with pytest.raises(ValueError, match=re.escape(f"beyond the {limit_m:.3g} m")):
        make()


def test_boxes_union_accepts_corners_within_the_reach_of_the_vertex_merge() -> None:
    boxes = [((0.0, 0.0, 0.0), (5e10, 1.0, 1.0)), ((5e10, 0.0, 0.0), (9e10, 1.0, 1.0))]
    assert t0.boxes_union_mesh(boxes).is_watertight


def test_boxes_union_rejects_face_planes_that_round_to_one_merge_grid_point() -> None:
    # The two planes are more than 1e-8 m apart, so they pass the spacing check, but far
    # from the origin the product with 1e8 rounds both to the same integer, and trimesh
    # merged their vertices into an open mesh (RuntimeError before the check).
    near_m, far_m = 366470.40061815496, 366470.40061816503
    assert far_m - near_m > trimesh.tol.merge
    boxes = [
        ((near_m - 1.0, 0.0, 0.0), (near_m, 1.0, 1.0)),
        ((far_m, 0.0, 0.0), (far_m + 1.0, 1.0, 1.0)),
        ((near_m - 1.0, 0.0, 0.0), (far_m + 1.0, 0.5, 1.0)),
    ]
    with pytest.raises(ValueError, match="same point of the vertex merge grid"):
        t0.boxes_union_mesh(boxes)


@pytest.mark.parametrize(
    ("boxes", "edge"),
    [
        (
            [((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), ((1.0, 1.0, 0.0), (2.0, 2.0, 1.0))],
            "parallel to z, at x = 1 m and y = 1 m",
        ),
        (
            [((0.1, 0.2, 0.0), (0.3, 0.4, 1.0)), ((0.3, 0.4, 0.0), (0.5, 0.6, 1.0))],
            "parallel to z, at x = 0.3 m and y = 0.4 m",
        ),
        (
            [((-2.0, 0.0, -3.0), (-1.0, 1.0, -2.0)), ((-1.0, 0.0, -2.0), (0.0, 1.0, -1.0))],
            "parallel to y, at z = -2 m and x = -1 m",
        ),
        ([((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), ((1.0, 0.0, 1.0), (2.0, 1.0, 2.0))], "parallel to y"),
        ([((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), ((0.0, 1.0, 1.0), (1.0, 2.0, 2.0))], "parallel to x"),
        (
            # A ring around an empty middle with an empty corner: the two empty cells meet
            # along an edge, and so do the two boxes that close the corner.
            [
                ((1.0, 0.0, 0.0), (3.0, 1.0, 1.0)),
                ((0.0, 1.0, 0.0), (1.0, 3.0, 1.0)),
                ((2.0, 0.0, 0.0), (3.0, 3.0, 1.0)),
                ((0.0, 2.0, 0.0), (3.0, 3.0, 1.0)),
            ],
            "parallel to z",
        ),
    ],
    ids=[
        "edge-along-z",
        "edge-along-z-off-the-origin",
        "edge-along-y-negative",
        "edge-along-y",
        "edge-along-x",
        "empty-cells-meet-along-an-edge",
    ],
)
def test_boxes_union_rejects_boxes_that_meet_only_along_an_edge(
    boxes: list[t0.Box], edge: str
) -> None:
    # Issue #1611: the faces of four cells meet at such an edge, so the union is not a
    # closed manifold there; this ended in RuntimeError("box union mesh is not watertight").
    with pytest.raises(ValueError, match=f"meet only along an edge {edge}"):
        t0.boxes_union_mesh(boxes)


@pytest.mark.parametrize(
    "boxes",
    [
        [((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), ((1.0, 1.0, 1.0), (2.0, 2.0, 2.0))],
        [((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), ((1.0, 0.0, 0.0), (2.0, 1.0, 1.0))],
        [((0.0, 0.0, 0.0), (2.0, 2.0, 1.0)), ((1.0, 1.0, 0.0), (3.0, 3.0, 1.0))],
        [((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)), ((1.0, 0.5, 0.0), (2.0, 2.0, 1.0))],
    ],
    ids=["corner-to-corner", "face-to-face", "overlapping", "partly-shared-face"],
)
def test_boxes_union_accepts_boxes_that_meet_at_a_corner_or_a_face(
    boxes: list[t0.Box],
) -> None:
    assert t0.boxes_union_mesh(boxes).is_watertight


@pytest.mark.parametrize("subdivisions", [-1, 1.5, 2.0, True, False, "2"])
def test_sphere_rejects_subdivisions_that_are_not_a_non_negative_integer(
    subdivisions: object,
) -> None:
    # Issue #1611: sphere(1.0, -1) returned the 20-face icosahedron of 0 subdivisions, and
    # sphere(1.0, 1.5) one of a single subdivision.
    with pytest.raises(ValueError, match="subdivisions must be a non-negative integer"):
        t0.sphere(1.0, subdivisions)  # type: ignore[arg-type]


@pytest.mark.parametrize("subdivisions", [0, 1, np.int64(2)])
def test_sphere_accepts_non_negative_integer_subdivisions(subdivisions: int) -> None:
    solid = t0.sphere(1.0, subdivisions)
    assert solid.mesh.is_watertight
    assert len(solid.mesh.faces) == 20 * 4**subdivisions
