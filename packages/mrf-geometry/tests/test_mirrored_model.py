"""Tests of the whole model made from a half or a quarter (issue #2553; fictitious solids)."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh, check_surface_mesh, t0
from mrfoundry.geometry.mirrored_model import ModelSide, mirrored_model
from mrfoundry.geometry.shells import ShellRole, find_shells

type Point = tuple[float, float, float]
type Box = tuple[Point, Point]

# A plate with a block on its middle, cut at y = 0 and, for the quarter, at x = 0.
WHOLE: list[Box] = [
    ((-0.1, -0.06, 0.0), (0.1, 0.06, 0.03)),
    ((-0.03, -0.03, 0.03), (0.03, 0.03, 0.08)),
]
HALF: list[Box] = [((-0.1, 0.0, 0.0), (0.1, 0.06, 0.03)), ((-0.03, 0.0, 0.03), (0.03, 0.03, 0.08))]
QUARTER: list[Box] = [((0.0, 0.0, 0.0), (0.1, 0.06, 0.03)), ((0.0, 0.0, 0.03), (0.03, 0.03, 0.08))]


def _solid(*boxes: Box) -> trimesh.Trimesh:
    return t0.boxes_union_mesh(list(boxes))


def _mesh(*solids: trimesh.Trimesh) -> SurfaceMesh:
    """One mesh of separate closed bodies, each with vertices of its own."""
    offsets = np.cumsum([0, *(len(s.vertices) for s in solids[:-1])])
    return SurfaceMesh.from_arrays(
        np.concatenate([s.vertices for s in solids]),
        np.concatenate([s.faces + o for s, o in zip(solids, offsets, strict=True)]),
        merge_vertices=False,
        source_unit="mm",
    )


def _void(box: Box) -> trimesh.Trimesh:
    solid = _solid(box)
    solid.invert()
    return solid


def _assert_like(result: SurfaceMesh, whole: SurfaceMesh, rtol: float = 1e-12) -> None:
    assert result.is_watertight
    assert result.to_trimesh().is_winding_consistent
    assert result.volume_m3 == pytest.approx(whole.volume_m3, rel=rtol)
    assert result.area_m2 == pytest.approx(whole.area_m2, rel=rtol)
    np.testing.assert_allclose(result.bounds_m, whole.bounds_m, atol=1e-8)
    assert len(find_shells(result).shells) == len(find_shells(whole).shells)
    assert check_surface_mesh(result, source_unit="mm") == check_surface_mesh(
        whole, source_unit="mm"
    )


@pytest.mark.parametrize(
    ("part", "sides"),
    [
        (HALF, [ModelSide.Y_MIN]),
        (QUARTER, [ModelSide.X_MIN, ModelSide.Y_MIN]),
        (QUARTER, [ModelSide.Y_MIN, ModelSide.X_MIN]),
    ],
)
def test_a_half_and_a_quarter_give_the_whole(part: list[Box], sides: list[ModelSide]) -> None:
    _assert_like(mirrored_model(_mesh(_solid(*part)), sides), _mesh(_solid(*WHOLE)))


@pytest.mark.parametrize("side", list(ModelSide))
def test_every_side_can_be_the_cut_one(side: ModelSide) -> None:
    # A cube with a smaller block on the side opposite to the cut.
    solid = _solid(((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.01, 0.01, 0.04), (0.03, 0.03, 0.07)))
    # Turning the axes in a circle keeps the triangles the right way round, a reflection does not.
    vertices = np.roll(solid.vertices, side.axis - 2, axis=1)
    faces: np.ndarray = np.asarray(solid.faces)
    if side.at_maximum:
        vertices[:, side.axis] *= -1.0
        faces = np.asarray(faces)[:, ::-1]
    half = SurfaceMesh.from_arrays(vertices, faces)
    whole = mirrored_model(half, [side])
    assert whole.is_watertight
    assert whole.volume_m3 == pytest.approx(2.0 * half.volume_m3, rel=1e-12)
    assert whole.area_m2 == pytest.approx(2.0 * (half.area_m2 - 0.04**2), rel=1e-12)
    np.testing.assert_allclose(whole.bounds_m[:, side.axis], [-0.07, 0.07], atol=1e-15)


@pytest.mark.parametrize("offset_m", [0.0, 0.31, 40.0])
def test_corners_rounded_to_single_precision_leave_no_slit(offset_m: float) -> None:
    solid = _solid(*HALF)
    vertices = solid.vertices + np.array([0.0, offset_m, 0.0])
    rng = np.random.default_rng(2553)
    ulp_m = float(np.finfo(np.float32).eps) * max(np.abs(vertices).max(), 0.1)
    vertices[:, 1] += rng.integers(-1, 2, len(vertices)) * ulp_m
    half = SurfaceMesh.from_arrays(vertices, solid.faces, merge_vertices=False)
    whole = mirrored_model(half, [ModelSide.Y_MIN])
    assert whole.is_watertight
    assert len(find_shells(whole).shells) == 1
    assert whole.volume_m3 == pytest.approx(0.9e-3, rel=1e-3)
    assert whole.area_m2 == pytest.approx(0.0792, rel=1e-3)


def test_a_curved_half_gives_the_whole() -> None:
    # A ball, turned from its profile; the half has a flat disk at the bottom.
    angle = np.linspace(0.0, np.pi / 2.0, 17)
    arc = 0.03 * np.column_stack([np.cos(angle), np.sin(angle)])
    arc[-1, 0] = 0.0
    lower = arc[:0:-1] * np.array([1.0, -1.0])
    ball = trimesh.creation.revolve(np.vstack([lower, arc]), sections=48)
    half = trimesh.creation.revolve(np.vstack([[0.0, 0.0], arc]), sections=48)
    result = mirrored_model(_mesh(half), [ModelSide.Z_MIN])
    _assert_like(result, _mesh(ball))


def test_bodies_and_voids_apart_from_the_plane_exist_twice() -> None:
    half = _mesh(
        _solid(*HALF),
        _solid(((0.2, 0.02, 0.0), (0.24, 0.05, 0.04))),
        _void(((-0.08, 0.02, 0.01), (-0.05, 0.04, 0.02))),
    )
    whole = _mesh(
        _solid(*WHOLE),
        _solid(((0.2, 0.02, 0.0), (0.24, 0.05, 0.04))),
        _solid(((0.2, -0.05, 0.0), (0.24, -0.02, 0.04))),
        _void(((-0.08, 0.02, 0.01), (-0.05, 0.04, 0.02))),
        _void(((-0.08, -0.04, 0.01), (-0.05, -0.02, 0.02))),
    )
    result = mirrored_model(half, [ModelSide.Y_MIN])
    _assert_like(result, whole)
    roles = [shell.role for shell in find_shells(result).shells]
    assert roles.count(ShellRole.VOID) == 2


def test_a_void_cut_by_the_plane_is_one_void() -> None:
    # Drawn as the skin of a hollow half: the void is open at the plane.
    outer: Box = ((0.0, 0.0, 0.0), (0.05, 0.1, 0.1))
    half = _mesh(_solid(outer), _void(((0.0, 0.03, 0.03), (0.02, 0.07, 0.07))))
    result = mirrored_model(half, [ModelSide.X_MIN])
    whole = _mesh(
        _solid(((-0.05, 0.0, 0.0), (0.05, 0.1, 0.1))),
        _void(((-0.02, 0.03, 0.03), (0.02, 0.07, 0.07))),
    )
    _assert_like(result, whole)


def test_overlapping_bodies_are_both_mirrored() -> None:
    half = _mesh(_solid(HALF[0]), _solid(((-0.03, 0.0, 0.01), (0.03, 0.03, 0.08))))
    whole = _mesh(_solid(WHOLE[0]), _solid(((-0.03, -0.03, 0.01), (0.03, 0.03, 0.08))))
    _assert_like(mirrored_model(half, [ModelSide.Y_MIN]), whole)


def test_a_body_that_only_touches_the_plane_exists_twice() -> None:
    prism = trimesh.creation.box(extents=(0.02, 0.02, 0.02))
    c = np.sqrt(0.5)
    prism.vertices = prism.vertices @ np.array([[c, -c, 0.0], [c, c, 0.0], [0.0, 0.0, 1.0]])
    prism.vertices += (0.2, -float(prism.vertices[:, 1].min()), 0.01)
    half = _mesh(_solid(*HALF), prism)
    result = mirrored_model(half, [ModelSide.Y_MIN])
    assert result.is_watertight
    assert len(find_shells(result).shells) == 3
    assert result.volume_m3 == pytest.approx(2.0 * half.volume_m3, rel=1e-12)


def test_the_kept_triangles_come_first_and_the_input_stays() -> None:
    half = _mesh(_solid(*HALF))
    before = half.vertices_m.copy()
    result = mirrored_model(half, [ModelSide.Y_MIN])
    kept = half.triangles_m[~(half.triangles_m[:, :, 1] == 0.0).all(axis=1)]
    count = len(result.faces) // 2
    assert count == len(kept)
    np.testing.assert_array_equal(result.triangles_m[:count], kept)
    np.testing.assert_array_equal(
        result.triangles_m[count:], kept[:, ::-1] * np.array([1.0, -1.0, 1.0])
    )
    np.testing.assert_array_equal(half.vertices_m, before)
    assert result.source_unit == "mm"
    assert result.provenance is None


def test_no_side_gives_the_mesh_itself() -> None:
    mesh = _mesh(_solid(*HALF))
    assert mirrored_model(mesh, []) is mesh


def test_the_sides_may_come_from_a_generator() -> None:
    sides = (side for side in [ModelSide.Y_MIN])
    result = mirrored_model(_mesh(_solid(*HALF)), sides)  # type: ignore[arg-type]
    assert result.volume_m3 == pytest.approx(0.9e-3, rel=1e-12)


def test_wrong_sides_are_refused() -> None:
    mesh = _mesh(_solid(*HALF))
    with pytest.raises(ValueError, match="only one side per axis"):
        mirrored_model(mesh, [ModelSide.Y_MIN, ModelSide.Y_MAX])
    with pytest.raises(ValueError, match="collection of sides"):
        mirrored_model(mesh, "y_min")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="unknown side 'left'; the sides are x_min, x_max"):
        mirrored_model(mesh, ["left"])  # type: ignore[list-item]


def test_a_side_without_a_flat_face_is_refused() -> None:
    sphere = trimesh.creation.icosphere(subdivisions=2, radius=0.03)
    with pytest.raises(ValueError, match="no flat face on the side x_min"):
        mirrored_model(_mesh(sphere), [ModelSide.X_MIN])
    # Cut askew by a tenth of a degree: only an edge lies in the plane.
    solid = _solid(*HALF)
    vertices = np.array(solid.vertices)
    vertices[:, 1] += vertices[:, 0] * np.tan(np.radians(0.1))
    with pytest.raises(ValueError, match="mirrored at the side y_min: a face almost parallel"):
        mirrored_model(SurfaceMesh.from_arrays(vertices, solid.faces), [ModelSide.Y_MIN])


def test_a_cut_face_that_is_not_flat_throughout_is_refused() -> None:
    solid = _solid(*HALF)
    vertices = np.array(solid.vertices)
    corner = np.flatnonzero((vertices == (0.1, 0.0, 0.0)).all(axis=1))
    vertices[corner, 1] = 2e-5
    with pytest.raises(ValueError, match=r"mirrored at the side y_min.* 0\.02 mm away"):
        mirrored_model(SurfaceMesh.from_arrays(vertices, solid.faces), [ModelSide.Y_MIN])


def test_an_open_surface_is_refused() -> None:
    solid = _solid(*HALF)
    with pytest.raises(ValueError, match="so it cannot be mirrored"):
        mirrored_model(SurfaceMesh.from_arrays(solid.vertices, solid.faces[1:]), [ModelSide.Y_MIN])


@pytest.mark.parametrize("step_m", [-1e-4, -1e-6, 1e-7, 1e-6, 1e-5, 1e-4])
def test_a_second_cut_face_beside_the_plane_is_refused(step_m: float) -> None:
    # Two legs of a U, and a riser that is a body of its own. Mirrored, the second face would leave
    # a slit that cools the casting: the modulus was 5 % and more too small.
    legs = _solid(
        ((-0.1, 0.0, 0.0), (-0.04, 0.1, 0.06)),
        ((0.04, step_m, 0.0), (0.1, 0.1, 0.06)),
        ((-0.04, 0.06, 0.0), (0.04, 0.1, 0.06)),
    )
    riser = _solid(((-0.03, step_m, 0.03), (0.03, 0.03, 0.08)))
    for part in (_mesh(legs), _mesh(_solid(HALF[0]), riser)):
        with pytest.raises(ValueError, match="mirrored at the side y_min: a face almost parallel"):
            mirrored_model(part, [ModelSide.Y_MIN])


def test_a_void_that_ends_just_before_the_plane_is_refused() -> None:
    void = _void(((0.0, 1e-5, 0.01), (0.03, 0.03, 0.02)))
    with pytest.raises(ValueError, match=r" 0\.01 mm away"):
        mirrored_model(_mesh(_solid(*HALF), void), [ModelSide.Y_MIN])


@pytest.mark.parametrize("gap_m", [0.00013, 0.001])
def test_a_face_farther_from_the_plane_is_kept(gap_m: float) -> None:
    # Of a part of 200 mm, 0.12 mm is the limit. A second cut face beyond it is not noticed either.
    half = _mesh(_solid(HALF[0]), _solid(((-0.03, gap_m, 0.05), (0.03, 0.03, 0.08))))
    result = mirrored_model(half, [ModelSide.Y_MIN])
    assert len(find_shells(result).shells) == 3


@pytest.mark.parametrize(("angle_deg", "refused"), [(1.0, True), (1.3, False)])
def test_a_slope_that_runs_into_the_cut_face_almost_in_its_plane(
    angle_deg: float, refused: bool
) -> None:
    # The front face is the cut for x < 0 and leans back from it for x > 0.
    back_m = 0.1 * float(np.tan(np.radians(angle_deg)))
    outline = [(-0.1, 0.0), (0.0, 0.0), (0.1, back_m), (0.1, 0.06), (-0.1, 0.06)]
    count = len(outline)
    vertices = np.array([(x, y, z) for z in (0.0, 0.03) for x, y in outline])
    faces = [(0, k + 1, k) for k in range(1, count - 1)]
    faces += [(count, count + k, count + k + 1) for k in range(1, count - 1)]
    for k in range(count):
        following = (k + 1) % count
        faces += [(k, following, count + following), (k, count + following, count + k)]
    part = SurfaceMesh.from_arrays(vertices, np.array(faces))
    assert part.is_watertight
    if refused:
        with pytest.raises(ValueError, match="a face almost parallel"):
            mirrored_model(part, [ModelSide.Y_MIN])
    else:
        result = mirrored_model(part, [ModelSide.Y_MIN])
        assert result.volume_m3 == pytest.approx(2.0 * part.volume_m3, rel=1e-12)


def test_the_corners_of_the_cut_face_lie_exactly_in_the_plane() -> None:
    solid = _solid(*HALF)
    vertices = np.array(solid.vertices)
    vertices[np.flatnonzero(vertices[:, 1] == 0.0)[::2], 1] = 1e-9
    half = SurfaceMesh.from_arrays(vertices, solid.faces, merge_vertices=False)
    result = mirrored_model(half, [ModelSide.Y_MIN])
    near = np.abs(result.vertices_m[:, 1]) < 1e-6
    assert near.any()
    np.testing.assert_array_equal(result.vertices_m[near, 1], 0.0)


@pytest.mark.parametrize(("roundings", "accepted"), [(3.5, True), (4.5, False)])
def test_how_far_a_corner_may_lie_off_the_plane(roundings: float, accepted: bool) -> None:
    solid = _solid(*HALF)
    vertices = np.array(solid.vertices)
    corner = np.flatnonzero((vertices == (0.1, 0.0, 0.0)).all(axis=1))
    # The largest coordinate is 0.1 m.
    vertices[corner, 1] = roundings * float(np.finfo(np.float32).eps) * 0.1
    half = SurfaceMesh.from_arrays(vertices, solid.faces, merge_vertices=False)
    if accepted:
        assert mirrored_model(half, [ModelSide.Y_MIN]).is_watertight
    else:
        with pytest.raises(ValueError, match="a face almost parallel"):
            mirrored_model(half, [ModelSide.Y_MIN])


def test_a_corner_of_no_triangle_does_not_move_the_plane() -> None:
    solid = _solid(*HALF)
    vertices = np.vstack([solid.vertices, [[0.0, -0.5, 0.0]]])
    half = SurfaceMesh(vertices, np.asarray(solid.faces, dtype=np.int64))
    result = mirrored_model(half, [ModelSide.Y_MIN])
    assert result.volume_m3 == pytest.approx(0.9e-3, rel=1e-12)
    assert np.unique(result.faces).size == len(result.vertices_m)


def test_a_far_corner_of_no_triangle_does_not_close_a_recess() -> None:
    """The rounding at 900 m counted for all corners, so a face 0.2 mm off the plane was taken for
    a part of the cut and left out without an error."""
    half = t0.boxes_union_mesh(
        [((-0.1, 0.0, 0.0), (0.1, 0.06, 0.03)), ((-0.03, 2e-4, 0.03), (0.03, 0.03, 0.08))]
    )
    far = np.vstack([half.vertices, [[0.0, 900.0, 0.0]]])
    faces = np.asarray(half.faces, dtype=np.int64)
    expected = mirrored_model(SurfaceMesh(np.array(half.vertices), faces), [ModelSide.Y_MIN])
    result = mirrored_model(SurfaceMesh(far, faces), [ModelSide.Y_MIN])
    np.testing.assert_array_equal(result.triangles_m, expected.triangles_m)


def test_a_model_in_the_plane_is_refused() -> None:
    sheet = np.array([(0.0, 0.0, 0.0), (0.1, 0.0, 0.0), (0.0, 0.0, 0.1)])
    mesh = SurfaceMesh(sheet, np.array([(0, 1, 2), (0, 2, 1)], dtype=np.int64))
    with pytest.raises(ValueError, match="the whole model lies in the plane"):
        mirrored_model(mesh, [ModelSide.Y_MIN])


def test_a_part_that_touches_the_plane_along_an_edge_of_the_cut_face_is_refused() -> None:
    # Two blocks cut at the plane, joined by a prism whose lower edge lies in it. That edge then
    # belongs to four triangles, or to none that close the surface.
    polygons: list[list[Point]] = []
    for x0, x1, inner in ((0.0, 1.0, 1.0), (2.0, 3.0, 2.0)):
        outer = x0 + x1 - inner
        polygons += [
            [(x0, 1, 0), (x0, 1, 1), (x1, 1, 1), (x1, 1, 0)],
            [(x0, 0, 0), (x0, 1, 0), (x1, 1, 0), (x1, 0, 0)],
            [(x0, 0, 1), (x0, 1, 1), (x1, 1, 1), (x1, 0, 1)],
            [(outer, 0, 0), (outer, 1, 0), (outer, 1, 1), (outer, 0, 1)],
            [(outer, 0, 0), (inner, 0, 0), (inner, 0, 0.5), (inner, 0, 1), (outer, 0, 1)],
            [(inner, 0, 0), (inner, 1, 0), (inner, 0, 0.5)],
            [(inner, 0, 0.5), (inner, 1, 1), (inner, 0, 1)],
        ]
    corners = [(0.0, 0.5), (1.0, 0.0), (1.0, 1.0)]
    for (y0, z0), (y1, z1) in zip(corners, corners[1:] + corners[:1], strict=True):
        polygons.append([(1, y0, z0), (1, y1, z1), (2, y1, z1), (2, y0, z0)])
    points: list[Point] = []
    faces: list[tuple[int, int, int]] = []
    for polygon in polygons:
        first = len(points)
        points += polygon
        faces += [(first, first + k, first + k + 1) for k in range(1, len(polygon) - 1)]
    solid = trimesh.Trimesh(0.02 * np.array(points, dtype=float), faces)
    part = SurfaceMesh.from_arrays(solid.vertices, solid.faces)
    assert part.is_watertight
    with pytest.raises(ValueError, match="touches the plane of symmetry along an edge"):
        mirrored_model(part, [ModelSide.Y_MIN])
