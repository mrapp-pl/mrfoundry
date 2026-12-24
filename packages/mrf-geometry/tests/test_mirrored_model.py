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


def test_wrong_sides_are_refused() -> None:
    mesh = _mesh(_solid(*HALF))
    with pytest.raises(ValueError, match="only one side per axis"):
        mirrored_model(mesh, [ModelSide.Y_MIN, ModelSide.Y_MAX])
    with pytest.raises(ValueError, match="collection of sides"):
        mirrored_model(mesh, "y_min")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="left"):
        mirrored_model(mesh, ["left"])  # type: ignore[list-item]


def test_a_side_without_a_flat_face_is_refused() -> None:
    sphere = trimesh.creation.icosphere(subdivisions=2, radius=0.03)
    with pytest.raises(ValueError, match="no flat face on the side x_min"):
        mirrored_model(_mesh(sphere), [ModelSide.X_MIN])
    # Cut askew by a tenth of a degree: only an edge lies in the plane.
    solid = _solid(*HALF)
    vertices = np.array(solid.vertices)
    vertices[:, 1] += vertices[:, 0] * np.tan(np.radians(0.1))
    with pytest.raises(ValueError, match="no flat face on the side y_min"):
        mirrored_model(SurfaceMesh.from_arrays(vertices, solid.faces), [ModelSide.Y_MIN])


def test_a_cut_face_that_is_not_flat_throughout_is_refused() -> None:
    solid = _solid(*HALF)
    vertices = np.array(solid.vertices)
    corner = np.flatnonzero((vertices == (0.1, 0.0, 0.0)).all(axis=1))
    vertices[corner, 1] = 2e-5
    with pytest.raises(ValueError, match="side y_min is not flat"):
        mirrored_model(SurfaceMesh.from_arrays(vertices, solid.faces), [ModelSide.Y_MIN])


def test_an_open_surface_is_refused() -> None:
    solid = _solid(*HALF)
    with pytest.raises(ValueError, match="not closed"):
        mirrored_model(SurfaceMesh.from_arrays(solid.vertices, solid.faces[1:]), [ModelSide.Y_MIN])
