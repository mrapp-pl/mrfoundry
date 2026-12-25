"""Bodies that face each other across a gap a grid cannot show (fictitious solids only)."""

from __future__ import annotations

import math

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.geometry.shells import find_shells
from mrfoundry.mesh.shell_gaps import _sample, shells_face_across_gap

type Point = tuple[float, float, float]

H = 0.004
DIAGONAL_M = math.sqrt(3.0) * H


def _box(lo: Point, hi: Point) -> trimesh.Trimesh:
    return t0.boxes_union_mesh([(lo, hi)])


CUBE = _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))


def _bodies(*solids: trimesh.Trimesh, seed: int | None = None) -> SurfaceMesh:
    offsets = np.cumsum([0, *(len(s.vertices) for s in solids[:-1])])
    vertices = np.concatenate([s.vertices for s in solids])
    if seed is not None:
        rng = np.random.default_rng(seed)
        q, _ = np.linalg.qr(rng.normal(size=(3, 3)))
        vertices = vertices @ (q * np.sign(np.linalg.det(q))).T + rng.uniform(-0.1, 0.1, 3)
    faces = np.concatenate([s.faces + o for s, o in zip(solids, offsets, strict=True)])
    return SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)


def _bore_and_pin(sections: int, pin_sections: int, turn_rad: float) -> list[trimesh.Trimesh]:
    """A thick tube whose bore is filled by a pin of the same radius."""
    pin = trimesh.creation.cylinder(0.02, 0.1, sections=pin_sections)
    pin.apply_transform(trimesh.transformations.rotation_matrix(turn_rad, [0, 0, 1]))  # type: ignore[no-untyped-call]
    return [trimesh.creation.annulus(0.02, 0.05, 0.1, sections=sections), pin]


def _gap(mesh: SurfaceMesh, width_m: float = DIAGONAL_M, threads: int = 1) -> bool:
    structure = find_shells(mesh)
    surface = material_surface(mesh, structure)
    return shells_face_across_gap(mesh, structure, surface, width_m, H, threads=threads)


@pytest.mark.parametrize("seed", [None, 1, 2])
@pytest.mark.parametrize(
    ("sections", "pin_sections", "half_turns"), [(64, 64, 1), (200, 200, 1), (64, 48, 0)]
)
def test_facets_that_do_not_match_leave_a_gap(
    sections: int, pin_sections: int, half_turns: int, seed: int | None
) -> None:
    solids = _bore_and_pin(sections, pin_sections, half_turns * math.pi / sections)
    mesh = _bodies(*solids, seed=seed)
    assert _gap(mesh)
    assert _gap(mesh, threads=5000)  # more than the query takes


@pytest.mark.parametrize("seed", [None, 1, 2])
def test_a_slit_with_one_side_in_contact_is_found(seed: int | None) -> None:
    """The fine facets of the pin leave 0.3 um at the edges of the coarse bore, about the contact
    tolerance: the bore keeps strips there, and the pin does not."""
    assert _gap(_bodies(*_bore_and_pin(16, 542, 0.277389), seed=seed))


@pytest.mark.parametrize("seed", [None, 1, 2])
def test_facets_that_match_leave_none(seed: int | None) -> None:
    assert not _gap(_bodies(*_bore_and_pin(64, 64, 0.0), seed=seed))


@pytest.mark.parametrize("seed", [None, 1, 2])
@pytest.mark.parametrize(
    "other",
    [
        _box((0.02, 0.03, 0.1), (0.08, 0.07, 0.17)),  # stands on the cube
        _box((0.05, 0.03, 0.1), (0.15, 0.07, 0.17)),  # stands on it and reaches over its side
        _box((0.05, 0.05, 0.05), (0.15, 0.13, 0.17)),  # overlaps it
        _box((0.1, 0.1, 0.0), (0.2, 0.2, 0.1)),  # shares an edge with it
        _box((0.0, 0.0, 0.12), (0.1, 0.1, 0.15)),  # 20 mm away
        _box((0.3, 0.0, 0.0), (0.4, 0.1, 0.1)),  # far away
        _box((0.04, 0.04, 0.04), (0.06, 0.06, 0.06)),  # inside it
    ],
)
def test_bodies_without_a_narrow_gap(other: trimesh.Trimesh, seed: int | None) -> None:
    assert not _gap(_bodies(CUBE, other, seed=seed))


@pytest.mark.parametrize(("gap_m", "narrow"), [(1e-5, True), (0.0065, True), (0.0075, False)])
@pytest.mark.parametrize("seed", [None, 3])
def test_a_gap_counts_below_the_width(gap_m: float, narrow: bool, seed: int | None) -> None:
    lid = _box((0.02, 0.02, 0.1 + gap_m), (0.08, 0.08, 0.15))
    assert _gap(_bodies(CUBE, lid, seed=seed)) is narrow


def _with_reversed_faces(mesh: SurfaceMesh, reverse: slice) -> SurfaceMesh:
    faces = np.array(mesh.faces)
    faces[reverse] = faces[reverse, ::-1]
    return SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)


@pytest.mark.parametrize("reverse", [slice(None), slice(len(CUBE.faces))], ids=["both", "cube"])
@pytest.mark.parametrize(("gap_m", "narrow"), [(0.0065, True), (0.0075, False)])
def test_a_gap_is_found_whichever_way_a_body_is_oriented(
    gap_m: float, narrow: bool, reverse: slice
) -> None:
    lid = _box((0.02, 0.02, 0.1 + gap_m), (0.08, 0.08, 0.15))
    mesh = _with_reversed_faces(_bodies(CUBE, lid), reverse)
    assert find_shells(mesh).face_weights is not None
    assert _gap(mesh) is narrow


def _on_its_corner(tip: Point) -> trimesh.Trimesh:
    """A 50 mm cube that stands on one corner, its space diagonal along z."""
    cube = _box((0.0, 0.0, 0.0), (0.05, 0.05, 0.05))
    turn = trimesh.geometry.align_vectors([1.0, 1.0, 1.0], [0.0, 0.0, 1.0])  # type: ignore[no-untyped-call]
    cube.apply_transform(turn)
    cube.apply_translation(tip)
    return cube


@pytest.mark.parametrize("oriented", [True, False])
@pytest.mark.parametrize(
    ("other", "narrow"),
    [
        (_box((0.02, 0.02, 0.1065), (0.08, 0.08, 0.15)), True),
        (_box((0.02, 0.02, 0.1075), (0.08, 0.08, 0.15)), False),
        (_box((0.106, 0.0, 0.0), (0.2, 0.1, 0.1)), True),  # side by side, 6 mm apart
        (_box((0.1035, 0.1035, 0.1035), (0.2, 0.2, 0.2)), False),  # corner to corner
        (_box((0.1, 0.1, 0.0), (0.2, 0.2, 0.1)), False),  # shares an edge
        # The faces at the tip are 54.7 degrees from horizontal (cosine 1 / sqrt(3)).
        (_on_its_corner((0.05, 0.05, 0.103)), False),
    ],
)
def test_the_faces_must_be_opposite_and_in_front_of_each_other(
    other: trimesh.Trimesh, narrow: bool, oriented: bool
) -> None:
    mesh = _bodies(CUBE, other)
    if not oriented:  # every normal but one points into the metal
        mesh = _with_reversed_faces(mesh, slice(1, None))
    assert (find_shells(mesh).face_weights is not None) is oriented
    assert _gap(mesh) is narrow


def test_bars_that_cross_at_a_small_distance_have_a_gap() -> None:
    """Each bar, and each of its long triangles, reaches far beyond the other one."""
    bar = _box((-0.1, -0.01, 0.0), (0.1, 0.01, 0.02))
    across = _box((-0.01, -0.1, 0.023), (0.01, 0.1, 0.043))
    assert _gap(_bodies(bar, across))


def test_the_samples_follow_the_area_and_hold_every_centroid() -> None:
    # Two right triangles of 30 x 40 mm away from the origin: 2 * 6e-4 m^2 at two points per
    # (11 mm)^2 are 19.8, so 20 points besides the two centroids.
    triangle = np.array([[0.0, 0.0, 0.0], [0.03, 0.0, 0.0], [0.0, 0.04, 0.0]])
    triangles = triangle + np.array([[[1.0, 2.0, 3.0]], [[2.0, 2.0, 3.0]]])
    points, row = _sample(triangles, 0.011)
    np.testing.assert_allclose(points[:2], triangles.mean(axis=1))
    assert row[:2].tolist() == [0, 1]
    assert np.bincount(row[2:]).tolist() == [10, 10]


@pytest.mark.parametrize(("angle_deg", "narrow"), [(30.0, True), (60.0, False), (90.0, False)])
@pytest.mark.parametrize("width_m", [DIAGONAL_M, DIAGONAL_M / 10])
def test_a_sharp_notch_between_overlapping_bodies_counts(
    angle_deg: float, narrow: bool, width_m: float
) -> None:
    """Two ribs that cross: next to the edge of a sharp notch the gap is below any width."""
    rib = _box((-0.05, -0.01, 0.0), (0.05, 0.01, 0.05))
    turned = rib.copy()
    turned.apply_transform(
        trimesh.transformations.rotation_matrix(math.radians(angle_deg), [0, 0, 1])  # type: ignore[no-untyped-call]
    )
    mesh = _bodies(rib, turned)
    structure = find_shells(mesh)
    surface = material_surface(mesh, structure)
    step_m = width_m / math.sqrt(3)
    assert shells_face_across_gap(mesh, structure, surface, width_m, step_m) is narrow


@pytest.mark.parametrize(("angle_deg", "narrow"), [(30.0, True), (60.0, False)])
@pytest.mark.parametrize("width_m", [DIAGONAL_M, DIAGONAL_M / 10])
def test_a_sharp_notch_between_touching_bodies_counts(
    angle_deg: float, narrow: bool, width_m: float
) -> None:
    """A leaning rib whose flat foot stands on a plate."""
    plate = _box((-0.1, -0.05, -0.02), (0.1, 0.05, 0.0))
    rib = _box((-0.02, -0.02, 0.0), (0.02, 0.02, 0.03))
    vertices = np.array(rib.vertices)
    vertices[:, 0] += vertices[:, 2] / math.tan(math.radians(angle_deg))
    rib = trimesh.Trimesh(vertices, rib.faces, process=False)
    mesh = _bodies(plate, rib)
    structure = find_shells(mesh)
    surface = material_surface(mesh, structure)
    step_m = width_m / math.sqrt(3)
    assert shells_face_across_gap(mesh, structure, surface, width_m, step_m) is narrow


def test_the_wall_between_a_void_and_the_outside_is_no_gap() -> None:
    void = _box((0.002, 0.002, 0.002), (0.098, 0.098, 0.098))
    void.invert()
    assert not _gap(_bodies(CUBE, void))


def test_a_body_that_nearly_fills_a_void() -> None:
    void = _box((0.03, 0.03, 0.03), (0.07, 0.07, 0.07))
    void.invert()
    core = _box((0.031, 0.031, 0.031), (0.069, 0.069, 0.069))
    assert _gap(_bodies(CUBE, void, core))


def test_a_slot_in_one_body_is_no_gap_between_bodies() -> None:
    c_section = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.1, 0.1, 0.04)),
            ((0.0, 0.0, 0.042), (0.1, 0.1, 0.08)),
            ((0.0, 0.0, 0.0), (0.03, 0.1, 0.08)),
        ]
    )
    assert not _gap(_bodies(c_section))


def test_contact_counts_where_the_triangles_are_not_oriented_alike() -> None:
    """The contact faces of such a mesh are not taken out of its surface."""
    mesh = _bodies(CUBE, _box((0.02, 0.03, 0.1), (0.08, 0.07, 0.17)))
    faces = np.array(mesh.faces)
    faces[0] = faces[0, ::-1]
    mixed = SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)
    assert find_shells(mixed).face_weights is None
    assert _gap(mixed)
