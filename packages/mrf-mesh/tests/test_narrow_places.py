"""Narrow places found on the surface mesh, which the voxel grid does not show.

All shapes are made here, and every expected thickness is their own dimension.
"""

import itertools
import math
from collections.abc import Sequence

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray
from scipy.optimize import nnls

from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import GeneratedVoxelGrid, generate_voxel_grid
from mrfoundry.mesh.narrow_places import (
    NARROW_PLACE_QUANTITY,
    PLACE_RESOLVED,
    NarrowPlace,
    _closest_on,
    _foot_starts,
    _Lines,
    _shortest,
    _Surface,
    narrow_place_warning,
    narrow_place_warning_on,
    narrowest_low_place,
    narrowest_place,
    read_narrow_place_message,
)
from mrfoundry.mesh.resolution import HIDDEN_SECTION_QUANTITY

DRILL_TIP_M = 0.012
"""Metal under the tip of the drilled hole of :func:`drilled_cylinder`."""


def turned(profile: Sequence[tuple[float, float]], sections: int = 48) -> trimesh.Trimesh:
    """A turned solid. The profile holds ``(radius, height)`` from the lower to the upper point on
    the axis, with the metal on its inner side."""
    points: list[tuple[float, float, float]] = []
    rings: list[list[int]] = []
    for radius, height in profile:
        steps = 1 if radius == 0.0 else sections
        rings.append(list(range(len(points), len(points) + steps)))
        for k in range(steps):
            angle = 2.0 * math.pi * k / steps
            points.append((radius * math.cos(angle), radius * math.sin(angle), height))
    faces = []
    for low, high in itertools.pairwise(rings):
        for k in range(sections):
            a, b = low[k % len(low)], low[(k + 1) % len(low)]
            c, d = high[k % len(high)], high[(k + 1) % len(high)]
            if a != b:
                faces.append((a, b, d))
            if c != d:
                faces.append((a, d, c))
    mesh = trimesh.Trimesh(points, faces, process=False)
    assert mesh.is_watertight
    assert mesh.volume > 0.0
    return mesh


def drilled_cylinder(tip_m: float = DRILL_TIP_M) -> trimesh.Trimesh:
    """100 mm in diameter and 80 mm tall, with a hole of 16 mm whose cone ends ``tip_m`` above the
    lower face."""
    return turned(
        [
            (0.0, 0.0),
            (0.05, 0.0),
            (0.05, 0.08),
            (0.008, 0.08),
            (0.008, tip_m + 0.0048),
            (0.0, tip_m),
        ]
    )


def with_voids(solid: trimesh.Trimesh, *voids: trimesh.Trimesh) -> SurfaceMesh:
    for void in voids:
        void.invert()
    return surface(trimesh.util.concatenate([solid, *voids]))


def ball(radius_m: float, x_m: float, subdivisions: int = 3) -> trimesh.Trimesh:
    mesh: trimesh.Trimesh = trimesh.creation.icosphere(subdivisions=subdivisions, radius=radius_m)
    mesh.apply_translation((x_m, 0.0, 0.0))
    return mesh


def surface(mesh: trimesh.Geometry | SurfaceMesh) -> SurfaceMesh:
    if isinstance(mesh, SurfaceMesh):
        return mesh
    assert isinstance(mesh, trimesh.Trimesh)
    return SurfaceMesh.from_arrays(np.asarray(mesh.vertices), np.asarray(mesh.faces))


def inward(mesh: SurfaceMesh) -> NDArray[np.float64]:
    corners = mesh.triangles_m
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    unit: NDArray[np.float64] = -normal / np.linalg.norm(normal, axis=1)[:, None]
    return unit


def place_in(
    mesh: trimesh.Trimesh | SurfaceMesh, limit_m: float, threads: int = 1
) -> NarrowPlace | None:
    one = surface(mesh)
    return narrowest_place(one, limit_m, inward(one), threads=threads)


def low_place_in(
    mesh: SurfaceMesh, limit_m: float, spacing_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
) -> NarrowPlace | None:
    return narrowest_low_place(mesh, limit_m, inward(mesh), spacing_m)


def warning_of(generated: GeneratedVoxelGrid) -> RuleWarning | None:
    found = [w for w in generated.warnings if w.quantity == NARROW_PLACE_QUANTITY]
    assert len(found) <= 1
    return found[0] if found else None


POSES = [(0.0, 0.0, 0.0), (0.3, 0.5, 0.7), (1.1, -0.4, 2.0)]


@pytest.mark.parametrize("pose", POSES)
def test_the_metal_under_a_drill_tip_is_found_with_its_place(
    pose: tuple[float, float, float],
) -> None:
    mesh = drilled_cylinder()
    turn = trimesh.transformations.euler_matrix(*pose)  # type: ignore[no-untyped-call]
    turn[:3, 3] = (0.2, -0.1, 0.05)
    mesh.apply_transform(turn)
    place = place_in(mesh, 0.05)
    assert place is not None
    assert place.thickness_m == pytest.approx(DRILL_TIP_M, rel=1e-3)
    expected = turn[:3, :3] @ (0.0, 0.0, 0.5 * DRILL_TIP_M) + turn[:3, 3]
    assert place.center_m == pytest.approx(expected.tolist(), abs=1e-4)


def test_the_metal_beside_a_small_pore_is_found() -> None:
    mesh = with_voids(ball(0.05, 0.0, 4), ball(0.005, 0.042))
    place = place_in(mesh, 0.02)
    assert place is not None
    assert place.thickness_m == pytest.approx(0.003, rel=0.02)


def test_the_search_slides_to_the_narrowest_place_between_two_round_faces() -> None:
    # No start lies at the narrowest place: the balls are turned against each other.
    second = ball(0.02, 0.0)
    turn = trimesh.transformations.euler_matrix(0.4, 0.9, 0.2)  # type: ignore[no-untyped-call]
    second.apply_transform(turn)
    second.apply_translation((0.044, 0.0, 0.0))
    block = trimesh.creation.box((0.3, 0.2, 0.2))
    place = place_in(with_voids(block, ball(0.02, 0.0), second), 0.03)
    assert place is not None
    assert place.thickness_m == pytest.approx(0.004, rel=0.05)


def distance_of_hulls(first: trimesh.Trimesh, second: trimesh.Trimesh) -> float:
    """Exact distance of two convex bodies: the point nearest to 0 of all vertex differences."""
    apart = (np.asarray(first.vertices)[:, None] - np.asarray(second.vertices)[None]).reshape(-1, 3)
    weights, _ = nnls(np.vstack([apart.T, np.ones(len(apart))]), np.array([0.0, 0.0, 0.0, 1.0]))
    return float(np.linalg.norm(weights @ apart / weights.sum()))


@pytest.mark.parametrize("seed", [33, 41, 43])
def test_the_search_slides_along_coarse_faces(seed: int) -> None:
    # Of 43 random pairs none came out more than 2.6 % too thick. These need the slide, or the line
    # to a face that is only nearly opposite: without it they are 4 % to 10 % too thick.
    rng = np.random.default_rng(seed)
    voids = []
    for radius_m in (0.02, 0.015):
        void = trimesh.creation.icosahedron()
        void.apply_scale(radius_m)  # type: ignore[no-untyped-call]
        turn = trimesh.transformations.random_rotation_matrix(rng.random(3))
        void.apply_transform(turn)
        voids.append(void)
    voids[1].apply_translation((0.03, 0.022 * rng.random(), 0.022 * rng.random()))
    expected_m = distance_of_hulls(*voids)
    place = place_in(with_voids(trimesh.creation.box((0.3, 0.2, 0.2)), *voids), 0.02)
    assert place is not None
    assert place.thickness_m == pytest.approx(expected_m, rel=0.03)


def random_void(rng: np.random.Generator) -> trimesh.Trimesh:
    """A convex void of random shape and size, turned at random, with its middle in the origin."""
    size_m = rng.uniform(0.006, 0.02)
    kind = rng.integers(5)
    if kind == 0:
        points = trimesh.creation.box(rng.uniform(0.4, 2.0, 3) * size_m).vertices
    elif kind == 1:
        points = trimesh.creation.icosphere(subdivisions=1, radius=size_m).vertices
    elif kind == 2:
        sides = int(rng.integers(3, 24))
        points = trimesh.creation.cone(size_m, 2.0 * size_m, sections=sides).vertices
    elif kind == 3:
        sides = int(rng.integers(3, 24))
        points = trimesh.creation.cylinder(0.5 * size_m, 3.0 * size_m, sections=sides).vertices
    else:
        points = 0.6 * size_m * rng.normal(size=(int(rng.integers(4, 9)), 3))
    turn = trimesh.transformations.random_rotation_matrix(rng.random(3))[:3, :3]
    points = np.asarray(points) @ turn.T
    hull: trimesh.Trimesh = trimesh.convex.convex_hull(points - points.mean(axis=0))
    return hull


def two_voids_in_a_block(seed: int) -> tuple[SurfaceMesh, float]:
    """A block with two random voids at least 1 mm apart, and their true distance."""
    rng = np.random.default_rng(seed)
    one, two = random_void(rng), random_void(rng)
    way = rng.normal(size=3)
    way /= np.linalg.norm(way)
    aside = rng.uniform(-0.004, 0.004, 3)
    apart_m = (one.vertices @ way).max() - (two.vertices @ way).min() + rng.uniform(0.001, 0.01)
    two.apply_translation(apart_m * way + aside - (aside @ way) * way)
    thickness_m = distance_of_hulls(one, two)
    return with_voids(trimesh.creation.box((0.3, 0.3, 0.3)), one, two), thickness_m


@pytest.mark.parametrize("seed", [141, 143, 317, 386])
def test_the_metal_between_two_voids_of_any_shape_is_their_distance(seed: int) -> None:
    # Of many such blocks, these four show the most wrong ways to take a start or to slide. Not
    # every one is as close: some places are missed (module docstring of narrow_places, "Limits").
    mesh, thickness_m = two_voids_in_a_block(seed)
    place = place_in(mesh, 0.012)
    assert place is not None
    assert place.thickness_m == pytest.approx(thickness_m, rel=0.01)


def on_a_block(width_m: float, height_m: float) -> SurfaceMesh:
    """A square pin on a block of 120 x 120 x 50 mm."""
    low, high = 0.06 - 0.5 * width_m, 0.06 + 0.5 * width_m
    return surface(
        t0.boxes_union_mesh(
            [
                ((0.0, 0.0, 0.0), (0.12, 0.12, 0.05)),
                ((low, low, 0.05), (high, high, 0.05 + height_m)),
            ]
        )
    )


@pytest.mark.parametrize("height_m", [0.01, 0.03])
def test_a_small_square_pin_is_found_at_the_middle_of_its_faces(height_m: float) -> None:
    place = place_in(on_a_block(0.01, height_m), 0.03)
    assert place is not None
    assert place.thickness_m == pytest.approx(0.01, rel=1e-6)


@pytest.mark.parametrize("pose", POSES)
def test_a_raised_mark_is_no_narrow_place(pose: tuple[float, float, float]) -> None:
    mesh = on_a_block(0.002, 0.001)
    turn = trimesh.transformations.euler_matrix(*pose)  # type: ignore[no-untyped-call]
    turned_mesh = SurfaceMesh.from_arrays(mesh.vertices_m @ turn[:3, :3].T, mesh.faces)
    assert place_in(turned_mesh, 0.03) is None
    assert low_place_in(turned_mesh, 0.03, (0.01, 0.01, 0.01)) is None


@pytest.mark.parametrize("pose", POSES)
@pytest.mark.parametrize("height_m", [0.0055, 0.007, 0.009])
def test_a_square_pin_lower_than_wide_is_found_at_its_foot(
    height_m: float, pose: tuple[float, float, float]
) -> None:
    mesh = on_a_block(0.01, height_m)
    turn = trimesh.transformations.euler_matrix(*pose)  # type: ignore[no-untyped-call]
    mesh = SurfaceMesh.from_arrays(mesh.vertices_m @ turn[:3, :3].T, mesh.faces)
    assert place_in(mesh, 0.028) is None
    place = low_place_in(mesh, 0.028)
    assert place is not None
    assert place.thickness_m == pytest.approx(0.01, rel=1e-6)


@pytest.mark.parametrize("cuts", [(0.4,), (0.2,), (0.03,), (0.1, 0.45, 0.6)])
@pytest.mark.parametrize("pose", POSES)
def test_a_low_square_pin_is_found_however_the_mesh_divides_its_foot(
    pose: tuple[float, float, float], cuts: tuple[float, ...]
) -> None:
    mesh = on_a_block(0.01, 0.007)
    vertices, faces = mesh.vertices_m.tolist(), mesh.faces.tolist()
    low, high = 0.055, 0.065
    foot = {
        i
        for i, (x, y, z) in enumerate(vertices)
        if z == 0.05 and all(low - 1e-9 < one < high + 1e-9 for one in (x, y))
    }
    assert len(foot) == 4
    for x_or_y, at in itertools.product((0, 1), (low, high)):
        ends = [i for i in foot if vertices[i][x_or_y] == pytest.approx(at)]
        a, b = sorted(ends, key=lambda i: vertices[i][1 - x_or_y])
        start, way = np.array(vertices[a]), np.array(vertices[b]) - np.array(vertices[a])
        new = range(len(vertices), len(vertices) + len(cuts))
        vertices += [(start + cut * way).tolist() for cut in cuts]
        for face in [f for f in faces if a in f and b in f]:
            faces.remove(face)
            (c,) = set(face) - {a, b}
            chain = [a, *new, b]
            forward = face[(face.index(a) + 1) % 3] == b
            faces += [[p, q, c] if forward else [q, p, c] for p, q in itertools.pairwise(chain)]
    turn = trimesh.transformations.euler_matrix(*pose)  # type: ignore[no-untyped-call]
    divided = SurfaceMesh.from_arrays(np.array(vertices) @ turn[:3, :3].T, np.array(faces))
    assert divided.is_watertight
    place = low_place_in(divided, 0.028, (0.002, 0.002, 0.002))
    assert place is not None
    assert place.thickness_m == pytest.approx(0.01, rel=1e-6)


def test_every_start_beside_a_foot_lies_on_its_triangle() -> None:
    # A void with slanted faces: the corners of its triangles do not lie above the edges opposite.
    void = trimesh.creation.box((0.02, 0.02, 0.02))
    void.vertices[:, 0] += 3.0 * void.vertices[:, 2] + 2.0 * void.vertices[:, 1]
    mesh = with_voids(trimesh.creation.box((0.3, 0.3, 0.3)), void)
    starts = _foot_starts(mesh, inward(mesh), 0.012, (0.01, 0.01, 0.01))
    assert len(starts.points) > 0
    on_triangle = _closest_on(starts.points, mesh.triangles_m[starts.triangle])
    assert np.linalg.norm(on_triangle - starts.points, axis=1).max() < 1e-9


def test_a_square_pin_lower_than_half_its_width_is_no_narrow_place() -> None:
    mesh = on_a_block(0.01, 0.0045)
    assert place_in(mesh, 0.028) is None
    assert low_place_in(mesh, 0.028) is None


LOW_PIN_HEIGHT_M = 0.007


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_a_low_pin_has_to_be_half_the_voxel_edge_along_its_height(axis: int) -> None:
    mesh = on_a_block(0.01, LOW_PIN_HEIGHT_M)
    mesh = SurfaceMesh.from_arrays(np.roll(mesh.vertices_m, axis + 1, axis=1), mesh.faces)

    def found(edge_m: float, other_m: float) -> bool:
        x, y, z = (edge_m if k == axis else other_m for k in range(3))
        return low_place_in(mesh, 0.028, (x, y, z)) is not None

    assert found(1.98 * LOW_PIN_HEIGHT_M, 0.03)
    assert not found(2.02 * LOW_PIN_HEIGHT_M, 0.001)


def test_the_height_of_a_turned_low_pin_is_measured_across_the_grid() -> None:
    mesh = on_a_block(0.01, LOW_PIN_HEIGHT_M)
    turn = trimesh.transformations.euler_matrix(0.6, 0.0, 0.0)  # type: ignore[no-untyped-call]
    turned_mesh = SurfaceMesh.from_arrays(mesh.vertices_m @ turn[:3, :3].T, mesh.faces)
    spacing = np.array([0.03, 0.012, 0.016])
    edge_m = float(np.linalg.norm(turn[:3, 2] * spacing))
    for factor, named in ((1.98, True), (2.02, False)):
        x, y, z = (factor * LOW_PIN_HEIGHT_M / edge_m * spacing).tolist()
        place = low_place_in(turned_mesh, 0.028, (x, y, z))
        assert (place is not None) == named


def test_a_tall_pin_with_a_draft_is_not_taken_for_a_low_one() -> None:
    # 6 mm wide, 15 mm tall and 10 degrees of draft: a way along one side ends at the other side.
    mesh = on_a_block(0.006, 0.015)
    vertices = mesh.vertices_m.copy()
    top = vertices[:, 2] > 0.064
    vertices[top, :2] += np.sign(0.06 - vertices[top, :2]) * 0.015 * math.tan(math.radians(10.0))
    drafted = SurfaceMesh.from_arrays(vertices, mesh.faces)
    for edge_m, named in ((0.028, True), (0.032, False)):
        assert (low_place_in(drafted, 0.03, (edge_m,) * 3) is not None) == named


@pytest.mark.parametrize("first", ["low", "tall"])
def test_each_pin_is_measured_with_its_own_height(first: str) -> None:
    pins = {
        "low": ((0.03, 0.03, 0.05), (0.036, 0.036, 0.0535)),
        "tall": ((0.07, 0.07, 0.05), (0.08, 0.08, 0.058)),
    }
    second = "tall" if first == "low" else "low"
    block = ((0.0, 0.0, 0.0), (0.12, 0.12, 0.05))
    mesh = surface(t0.boxes_union_mesh([block, pins[first], pins[second]]))
    for edge_m, width_m in ((0.006, 0.006), (0.01, 0.01)):
        place = low_place_in(mesh, 0.028, (edge_m,) * 3)
        assert place is not None
        assert place.thickness_m == pytest.approx(width_m, rel=1e-6)


def test_a_low_pin_is_told_besides_the_place_that_was_named_before() -> None:
    block = ((0.0, 0.0, 0.0), (0.12, 0.12, 0.05))
    tall = ((0.08, 0.08, 0.05), (0.09, 0.09, 0.062))
    low = ((0.03, 0.03, 0.05), (0.036, 0.036, 0.0545))
    before = generate_voxel_grid(surface(t0.boxes_union_mesh([block, tall])), 0.008)
    after = generate_voxel_grid(surface(t0.boxes_union_mesh([block, tall, low])), 0.008)
    (named,) = (w for w in before.warnings if w.quantity == NARROW_PLACE_QUANTITY)
    first, second = (w for w in after.warnings if w.quantity == NARROW_PLACE_QUANTITY)
    assert named.value == pytest.approx(0.01, rel=1e-6)
    assert first.value == pytest.approx(0.01, rel=1e-6)
    assert second.value == pytest.approx(0.006, rel=1e-6)
    middle = read_narrow_place_message(first.message)
    assert middle is not None
    assert middle[:2] == ("85", "85")


def test_a_low_pin_replaces_only_the_hidden_section_that_it_is() -> None:
    # 20 mm wide and 12 mm tall on voxels of 8 mm: found as a section, too, and named once.
    pin = generate_voxel_grid(on_a_block(0.02, 0.012), 0.008)
    assert [w.quantity for w in pin.warnings if "thickness" in str(w.quantity)] == [
        NARROW_PLACE_QUANTITY
    ]
    # Beside a pin of 10 mm it stays, although 2 voxels are more than the difference.
    block = ((0.0, 0.0, 0.0), (0.12, 0.12, 0.05))
    wide = ((0.07, 0.07, 0.05), (0.09, 0.09, 0.062))
    small = ((0.03, 0.03, 0.05), (0.04, 0.04, 0.057))
    both = generate_voxel_grid(surface(t0.boxes_union_mesh([block, wide, small])), 0.008)
    values = {w.quantity: w.value for w in both.warnings}
    assert values[NARROW_PLACE_QUANTITY] == pytest.approx(0.01, rel=1e-6)
    assert values[HIDDEN_SECTION_QUANTITY] == pytest.approx(0.02, rel=0.02)


def test_a_low_pin_as_wide_as_the_place_that_was_named_before_brings_no_second_warning() -> None:
    block = ((0.0, 0.0, 0.0), (0.12, 0.12, 0.05))
    tall = ((0.08, 0.08, 0.05), (0.09, 0.09, 0.062))
    low = ((0.03, 0.03, 0.05), (0.0399, 0.0399, 0.057))
    generated = generate_voxel_grid(surface(t0.boxes_union_mesh([block, tall, low])), 0.008)
    warning = warning_of(generated)
    assert warning is not None
    assert warning.value == pytest.approx(0.01, rel=1e-6)


def test_the_warning_about_a_low_pin_does_not_change_the_grid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mesh = on_a_block(0.01, LOW_PIN_HEIGHT_M)
    generated = generate_voxel_grid(mesh)
    warning = warning_of(generated)
    assert warning is not None
    assert warning.value == pytest.approx(0.01, rel=0.02)
    monkeypatch.setattr("mrfoundry.mesh.generate.narrowest_low_place", lambda *_, **__: None)
    without = generate_voxel_grid(mesh)
    assert warning_of(without) is None
    assert without.grid.spacing_m == generated.grid.spacing_m
    assert without.grid.shape == generated.grid.shape
    assert without.wall_estimate == generated.wall_estimate
    assert without.estimate_stable == generated.estimate_stable


def test_a_low_pin_is_named_when_only_the_refined_grid_contains_it() -> None:
    # The grid that shows the wall of 50 mm has voxels of 8.6 mm: the pin is lower than half of one.
    mesh = on_a_block(0.005, 0.003)
    plain = generate_voxel_grid(mesh)
    assert 0.5 * plain.grid.max_spacing_m > 0.003
    assert warning_of(plain) is None
    refined = generate_voxel_grid(mesh, refine_to_cells=1_000_000)
    assert refined.grid.max_spacing_m < 0.0015
    warning = warning_of(refined)
    assert warning is not None
    assert warning.value == pytest.approx(0.005, rel=0.02)
    assert refined.thinnest_wall_uncertainty_m is None
    assert refined.wall_estimate == plain.wall_estimate


def test_a_round_raised_mark_is_no_narrow_place() -> None:
    # 2 mm wide and 1 mm tall, on a turned plate.
    profile = [(0.0, 0.0), (0.06, 0.0), (0.06, 0.05), (0.001, 0.05), (0.001, 0.051), (0.0, 0.051)]
    assert place_in(turned(profile, 24), 0.03) is None


def prism(
    outline: Sequence[tuple[float, float]], cap: Sequence[tuple[int, int, int]], depth_m: float
) -> SurfaceMesh:
    """The outline, listed counterclockwise and split into the triangles ``cap``, drawn along z."""
    count = len(outline)
    points = [(x, y, z) for z in (0.0, depth_m) for x, y in outline]
    faces = [(a, c, b) for a, b, c in cap]
    faces += [(count + a, count + b, count + c) for a, b, c in cap]
    for k in range(count):
        n = (k + 1) % count
        faces += [(k, n, count + n), (k, count + n, count + k)]
    mesh = trimesh.Trimesh(points, faces, process=False)
    assert mesh.is_watertight
    assert mesh.volume > 0.0
    return surface(mesh)


def test_the_metal_under_the_root_of_a_groove_is_found() -> None:
    outline = [(0.05, 0.007), (0.045, 0.04), (0.0, 0.04), (0.0, 0.0), (0.1, 0.0), (0.1, 0.04)]
    outline.append((0.055, 0.04))
    # The root sees the whole outline.
    place = place_in(prism(outline, [(0, k, k + 1) for k in range(1, 6)], 0.08), 0.03)
    assert place is not None
    assert place.thickness_m == pytest.approx(0.007, rel=1e-3)


def test_the_metal_between_the_roots_of_two_grooves_that_do_not_face_each_other_is_found() -> None:
    # The roots are 4 mm apart sideways and 3 mm in height, so 5 mm: far off both mean normals.
    lower, upper = (0.044, 0.05), (0.04, 0.053)
    outline = [(0.0, 0.0), (0.034, 0.0), lower, (0.054, 0.0), (0.16, 0.0)]
    outline += [(0.16, 0.1), (0.05, 0.1), upper, (0.03, 0.1), (0.0, 0.1)]
    cap = [(7, 9, 0), (7, 0, 1), (7, 1, 2), (7, 8, 9), (2, 3, 4), (2, 4, 5), (2, 5, 7), (7, 5, 6)]
    place = place_in(prism(outline, cap, 0.04), 0.025)
    assert place is not None
    assert place.thickness_m == pytest.approx(0.005, rel=1e-3)
    assert place.center_m[:2] == pytest.approx((0.042, 0.0515), abs=1e-5)


def crossed_grooves(length_m: float, half_width_m: float, at_m: float) -> SurfaceMesh:
    """A block, 60 x 50 mm in section, with a V groove along its upper face and one across its
    lower face. Their roots pass each other 2 mm apart above ``at_m``."""
    # Listed by hand: the section across the long groove at both ends and at the cross groove.
    low, high = at_m - half_width_m, at_m + half_width_m
    middle, root, tip = 0.03, 0.026, 0.024
    left, right = middle - half_width_m, middle + half_width_m
    points = [
        *(
            (x, y, z)
            for x in (0.0, length_m)
            for y, z in ((left, 0.05), (middle, root), (right, 0.05))
        ),
        *((x, y, 0.05) for x in (0.0, length_m) for y in (0.0, 0.06)),
        *(
            (x, y, z)
            for y in (0.0, 0.06)
            for x, z in ((0.0, 0.0), (low, 0.0), (at_m, tip), (high, 0.0), (length_m, 0.0))
        ),
    ]
    a0, a1, a2, b0, b1, b2, c0, c1, d0, d1 = range(10)
    e = list(range(10, 15))
    f = list(range(15, 20))
    faces = [
        *((a0, b0, b1), (a0, b1, a1), (a1, b1, b2), (a1, b2, a2)),  # the long groove
        *((c0, d0, b0), (c0, b0, a0), (a2, b2, d1), (a2, d1, c1)),  # the upper face
        *((c0, a0, a1), (c0, a1, e[0]), (e[0], a1, f[0]), (f[0], a1, c1), (a1, a2, c1)),
        *((d0, b1, b0), (d0, e[4], b1), (e[4], f[4], b1), (f[4], d1, b1), (b1, d1, b2)),
        *((c0, e[0], e[1]), (c0, e[1], e[2]), (c0, e[2], d0), (d0, e[2], e[3]), (d0, e[3], e[4])),
        *((c1, f[1], f[0]), (c1, f[2], f[1]), (c1, d1, f[2]), (d1, f[3], f[2]), (d1, f[4], f[3])),
    ]
    for k in range(4):  # the lower face and the cross groove
        faces += [(e[k], f[k], f[k + 1]), (e[k], f[k + 1], e[k + 1])]
    mesh = trimesh.Trimesh(points, faces, process=False)
    assert mesh.is_watertight
    assert mesh.volume > 0.0
    return surface(mesh)


@pytest.mark.parametrize("at_m", [0.05, 0.2, 0.31])
def test_the_metal_between_two_crossing_grooves_is_found_beside_a_second_body(at_m: float) -> None:
    # The triangles along the grooves are long and thin: toward their middle a step off the edge
    # stays on the edge. The roots cross between two starts.
    block = crossed_grooves(0.6, 0.01, at_m)
    far = ball(0.02, 0.3)
    far.apply_translation((0.0, 0.2, 0.0))
    joined = SurfaceMesh.from_arrays(
        np.concatenate([block.vertices_m, far.vertices]),
        np.concatenate([block.faces, far.faces + len(block.vertices_m)]),
    )
    warning = warning_of(generate_voxel_grid(joined, 0.004))
    assert warning is not None
    assert warning.value == pytest.approx(0.002, rel=1e-3)


@pytest.mark.parametrize(("lean_deg", "found"), [(5.0, True), (10.0, True), (15.0, False)])
def test_faces_that_lean_to_each_other_count_up_to_the_tolerance_of_the_ball(
    lean_deg: float, found: bool
) -> None:
    # 30 mm thick in the middle; the ball there is cut by 1 - cos(lean): 0.4 %, 1.5 % and 3.4 %.
    step = 0.015 * math.tan(math.radians(lean_deg))
    outline = [(0.0, step - 0.015), (0.03, -step - 0.015), (0.03, step + 0.015)]
    outline.append((0.0, 0.015 - step))
    place = place_in(prism(outline, [(0, 1, 2), (0, 2, 3)], 0.2), 0.034)
    assert (place is not None) == found
    if place is not None:
        assert place.thickness_m == pytest.approx(0.03, rel=1e-6)


def test_a_small_void_under_one_of_many_triangles_is_found() -> None:
    # The starts are taken in batches, and hardly any of the first one lies near the void.
    block = trimesh.creation.box((0.1, 0.1, 0.1))
    for _ in range(6):
        block = block.subdivide()
    void = trimesh.creation.icosahedron()
    void.apply_scale(0.002)  # type: ignore[no-untyped-call]
    void.apply_translation((0.0113, 0.0071, 0.045))
    thickness_m = 0.05 - float(void.vertices[:, 2].max())
    place = place_in(with_voids(block, void), 0.05)
    assert place is not None
    assert place.thickness_m == pytest.approx(thickness_m, rel=1e-3)


def crossing_bores(angle: float) -> SurfaceMesh:
    """Two bores of 20 mm whose axes are 23 mm apart, in a block."""
    bores = []
    for turn, height_m, sections in ((0.0, 0.0, 24), (angle, 0.023, 20)):
        bore = trimesh.creation.cylinder(radius=0.01, height=0.08, sections=sections)
        bore.apply_transform(
            trimesh.transformations.euler_matrix(0.0, 0.5 * math.pi, turn)  # type: ignore[no-untyped-call]
        )
        bore.apply_translation((0.0, 0.0, height_m))
        bores.append(bore)
    return with_voids(trimesh.creation.box((0.2, 0.2, 0.1)), *bores)


@pytest.mark.parametrize("angle", [0.5, 1.0, 1.57])
def test_the_metal_between_two_crossing_bores_is_found(angle: float) -> None:
    place = place_in(crossing_bores(angle), 0.015)
    assert place is not None
    # 3 mm between the round bores; the flat facets take away up to 0.22 mm more metal.
    assert 0.003 <= place.thickness_m <= 0.00325


def test_a_wide_limit_does_not_hide_a_much_thinner_place() -> None:
    # A ball of 30 mm first meets the lower face, 24 mm below the root of the long groove.
    place = place_in(crossed_grooves(0.6, 0.01, 0.2), 0.03)
    assert place is not None
    assert place.thickness_m == pytest.approx(0.002, rel=1e-3)


def closed_core_on_its_corner() -> SurfaceMesh:
    """A cube of 40 mm inside a cube of 100 mm, its lowest corner 5 mm above the lower face."""
    core = trimesh.creation.box((0.04, 0.04, 0.04))
    down = -np.ones(3) / math.sqrt(3.0)
    core.apply_transform(
        trimesh.geometry.align_vectors(down, (0.0, 0.0, -1.0))  # type: ignore[no-untyped-call]
    )
    core.apply_translation((0.0, 0.0, 0.005 + 0.02 * math.sqrt(3.0) - 0.05))
    return with_voids(trimesh.creation.box((0.1, 0.1, 0.1)), core)


def test_a_sharp_corner_of_a_closed_core_lies_on_the_boundary_of_the_metal() -> None:
    # One step off its faces the corner already has the metal behind it.
    warning = warning_of(generate_voxel_grid(closed_core_on_its_corner(), 0.004))
    assert warning is not None
    assert warning.value == pytest.approx(0.005, rel=1e-3)


@pytest.mark.parametrize(
    ("mesh", "thickness_m"),
    [
        (t0.plate(0.02, 0.2, 0.15).mesh, 0.02),
        (t0.cube(0.05).mesh, 0.05),
        (t0.l_junction(0.02, 0.1, 0.08).mesh, 0.02),
        (t0.cylinder(0.05, 0.2, 64).mesh, 0.1),
        (t0.sphere(0.05).mesh, 0.1),
    ],
)
def test_nothing_thinner_than_the_wall_is_found(mesh: trimesh.Trimesh, thickness_m: float) -> None:
    # The inscribed diameter of the faceted round shapes is up to 1 % smaller.
    assert place_in(mesh, 0.97 * thickness_m) is None
    place = place_in(mesh, 1.1 * thickness_m)
    assert place is not None
    assert place.thickness_m == pytest.approx(thickness_m, rel=0.02)


def test_the_result_does_not_depend_on_threads_and_hardly_on_the_order() -> None:
    mesh = with_voids(ball(0.05, 0.0, 4), ball(0.005, 0.042))
    first = place_in(mesh, 0.02)
    assert first is not None
    assert place_in(mesh, 0.02, threads=3) == first
    # More than the native code takes: as many as it takes are used, as in the other gap checks.
    assert place_in(mesh, 0.02, threads=5000) == first
    order = np.random.default_rng(1).permutation(len(mesh.faces))
    other = place_in(SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[order]), 0.02)
    assert other is not None
    assert other.thickness_m == pytest.approx(first.thickness_m, rel=0.02)


def test_the_middle_of_a_place_lies_in_the_metal() -> None:
    mesh = with_voids(trimesh.creation.box((0.1, 0.1, 0.1)), ball(0.02, 0.0))
    seen = _Surface(mesh, inward(mesh), threads=1)
    assert seen.in_metal(np.array([0.035, 0.001, 0.002]))
    assert not seen.in_metal(np.array([0.001, 0.002, 0.003]))  # in the void
    assert not seen.in_metal(np.array([0.0501, 0.001, 0.002]))  # outside


def test_a_line_that_would_leave_the_metal_is_not_shortened() -> None:
    # The second triangle stands over the first one, but its lowest corner lies beside the end of
    # the first one and on its other side: that is the shortest distance, through the air.
    corners = [(0.0, 0.0, 0.0), (0.0, 2.0, 0.0), (2.0, 0.0, 0.0)]
    corners += [(2.3, 0.0, -0.1), (6.0, 0.0, 5.0), (6.0, 2.0, 5.0)]
    mesh = SurfaceMesh.from_arrays(np.array(corners), np.array([(0, 1, 2), (3, 4, 5)]))
    normals = np.array([(0.0, 0.0, 1.0), (5.1, 0.0, -3.7)])
    normals[1] /= np.linalg.norm(normals[1])
    seen = _Surface(mesh, normals, threads=1)
    line = _Lines(
        np.array([(0.5, 0.5, 0.0)]), np.array([0]), np.array([(6.0, 0.0, 5.0)]), np.array([1])
    )
    moved = _shortest(seen, line)
    assert moved.start.tolist() == line.start.tolist()
    assert moved.end.tolist() == line.end.tolist()


def test_a_limit_of_nothing_finds_nothing() -> None:
    assert place_in(t0.cube(0.05).mesh, 0.0) is None
    assert place_in(t0.cube(0.05).mesh, -0.01) is None


def test_the_warning_names_thickness_and_place_and_the_estimate_loses_its_uncertainty() -> None:
    # On this given grid the tip shows no ridge.
    generated = generate_voxel_grid(surface(drilled_cylinder()), 0.003)
    warning = warning_of(generated)
    assert warning is not None
    assert warning.value == pytest.approx(DRILL_TIP_M, rel=1e-3)
    assert "only about 12 mm thick at (0, 0, 6) mm" in warning.message
    # The place is no measured wall: the estimate and the grid stay.
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_m > 0.03
    assert generated.thinnest_wall_uncertainty_m is None


def test_a_place_is_named_when_it_is_thinner_than_the_estimate_less_its_uncertainty() -> None:
    for tip_m, named in ((0.028, True), (0.0295, False)):
        generated = generate_voxel_grid(surface(drilled_cylinder(tip_m)), 0.005)
        estimate_m = generated.thinnest_wall_m
        assert estimate_m is not None
        assert (tip_m < estimate_m - 2.0 * 0.005) == named
        assert (warning_of(generated) is not None) == named


def test_a_right_estimate_keeps_its_uncertainty() -> None:
    generated = generate_voxel_grid(surface(t0.l_junction(0.02, 0.1, 0.08).mesh))
    assert warning_of(generated) is None
    assert generated.thinnest_wall_uncertainty_m is not None


def test_a_given_wall_is_not_checked() -> None:
    generated = generate_voxel_grid(surface(drilled_cylinder()), thinnest_wall_m=0.03)
    assert warning_of(generated) is None


def test_the_narrow_place_replaces_a_hidden_section_that_is_not_thinner() -> None:
    # A web of 12 mm, 6 mm tall, between two flanges of 30 mm (issue #306).
    mesh = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.1, 0.1, 0.03)),
            ((0.044, 0.0, 0.03), (0.056, 0.1, 0.036)),
            ((0.0, 0.0, 0.036), (0.1, 0.1, 0.066)),
        ]
    )
    # On this given grid the web has too few voxels for a ridge of its own.
    generated = generate_voxel_grid(surface(mesh), 0.003)
    warning = warning_of(generated)
    assert warning is not None
    assert warning.value == pytest.approx(0.012, rel=1e-6)
    assert HIDDEN_SECTION_QUANTITY not in {w.quantity for w in generated.warnings}


def test_a_hidden_section_of_another_thickness_keeps_its_warning() -> None:
    # The web of 12 mm, and 1 mm of metal over a pore of 3 mm in the upper flange.
    mesh = t0.boxes_union_mesh(
        [
            ((-0.05, -0.05, 0.0), (0.05, 0.05, 0.03)),
            ((-0.006, -0.05, 0.03), (0.006, 0.05, 0.036)),
            ((-0.05, -0.05, 0.036), (0.05, 0.05, 0.066)),
        ]
    )
    pore = ball(0.0015, 0.0)
    pore.apply_translation((0.03, 0.03, 0.0635))
    generated = generate_voxel_grid(with_voids(mesh, pore), 0.003)
    narrow = warning_of(generated)
    assert narrow is not None
    assert narrow.value == pytest.approx(0.001, rel=0.02)
    (hidden,) = (w for w in generated.warnings if w.quantity == HIDDEN_SECTION_QUANTITY)
    assert hidden.value == pytest.approx(0.012, abs=0.003)  # a voxel


@pytest.mark.parametrize("depth_m", [0.001, 0.005])
def test_the_overlap_of_two_bodies_is_no_narrow_place(depth_m: float) -> None:
    first = trimesh.creation.box((0.1, 0.1, 0.02))
    second = first.copy()
    second.apply_translation((0.0, 0.0, 0.02 - depth_m))
    joined = trimesh.util.concatenate([first, second])
    assert warning_of(generate_voxel_grid(surface(joined))) is None


def test_the_message_gives_the_place_back() -> None:
    warning = narrow_place_warning(NarrowPlace(0.0049996, (0.1, -0.00004, 0.03852)), 0.08, 0.002)
    assert "only about 5 mm thick at (100, 0, 38.5) mm" in warning.message
    assert "(80 mm)" in warning.message
    assert read_narrow_place_message(warning.message) == ("100", "0", "38.5")
    assert read_narrow_place_message("another text") is None


def test_a_place_with_enough_voxels_across_it_asks_for_nothing() -> None:
    place = NarrowPlace(0.02, (0.065, 0.013, 0.01))
    coarse = narrow_place_warning(place, 0.04, 0.0051)
    fine = narrow_place_warning(place, 0.04, 0.005)
    assert coarse.message.endswith("give its thickness as the thinnest wall")
    assert "about 4 across that place (at least 4 are needed)" in fine.message
    assert fine.message.endswith(PLACE_RESOLVED)
    # The same warning for another grid is that of the other grid.
    assert narrow_place_warning_on(coarse, 0.005) == fine
    assert narrow_place_warning_on(fine, 0.0051) == coarse
    other = coarse.model_copy(update={"quantity": HIDDEN_SECTION_QUANTITY})
    with pytest.raises(ValueError, match="not a warning about a narrow place"):
        narrow_place_warning_on(other, 0.005)
