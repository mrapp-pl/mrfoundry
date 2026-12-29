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

from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import GeneratedVoxelGrid, generate_voxel_grid
from mrfoundry.mesh.narrow_places import (
    NARROW_PLACE_QUANTITY,
    NarrowPlace,
    narrow_place_warning,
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


def drilled_cylinder() -> trimesh.Trimesh:
    """100 mm in diameter and 80 mm tall, with a hole of 16 mm whose cone ends 12 mm above the
    lower face."""
    return turned(
        [
            (0.0, 0.0),
            (0.05, 0.0),
            (0.05, 0.08),
            (0.008, 0.08),
            (0.008, DRILL_TIP_M + 0.0048),
            (0.0, DRILL_TIP_M),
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


def test_a_raised_mark_is_no_narrow_place() -> None:
    assert place_in(on_a_block(0.002, 0.001), 0.03) is None


def test_the_metal_under_the_root_of_a_groove_is_found() -> None:
    outline = [(0.05, 0.007), (0.045, 0.04), (0.0, 0.04), (0.0, 0.0), (0.1, 0.0), (0.1, 0.04)]
    outline.append((0.055, 0.04))
    count = len(outline)
    points = [(x, y, z) for z in (0.0, 0.08) for x, y in outline]
    faces = [(0, k + 1, k) for k in range(1, count - 1)]  # the root sees the whole outline
    faces += [(count, count + k, count + k + 1) for k in range(1, count - 1)]
    for k in range(count):
        n = (k + 1) % count
        faces += [(k, n, count + n), (k, count + n, count + k)]
    mesh = trimesh.Trimesh(points, faces, process=False)
    assert mesh.is_watertight
    assert mesh.volume > 0.0
    place = place_in(mesh, 0.03)
    assert place is not None
    assert place.thickness_m == pytest.approx(0.007, rel=1e-3)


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
    order = np.random.default_rng(1).permutation(len(mesh.faces))
    other = place_in(SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[order]), 0.02)
    assert other is not None
    assert other.thickness_m == pytest.approx(first.thickness_m, rel=0.02)


def test_a_limit_of_nothing_finds_nothing() -> None:
    assert place_in(t0.cube(0.05).mesh, 0.0) is None
    assert place_in(t0.cube(0.05).mesh, -0.01) is None


def test_the_warning_names_thickness_and_place_and_the_estimate_loses_its_uncertainty() -> None:
    generated = generate_voxel_grid(surface(drilled_cylinder()))
    warning = warning_of(generated)
    assert warning is not None
    assert warning.value == pytest.approx(DRILL_TIP_M, rel=1e-3)
    assert "only about 12 mm thick at (0, 0, 6) mm" in warning.message
    # The place is no measured wall: the estimate and the grid stay.
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_m > 0.03
    assert generated.thinnest_wall_uncertainty_m is None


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
    generated = generate_voxel_grid(surface(mesh))
    warning = warning_of(generated)
    assert warning is not None
    assert warning.value == pytest.approx(0.012, rel=1e-6)
    assert HIDDEN_SECTION_QUANTITY not in {w.quantity for w in generated.warnings}


@pytest.mark.parametrize("depth_m", [0.001, 0.005])
def test_the_overlap_of_two_bodies_is_no_narrow_place(depth_m: float) -> None:
    first = trimesh.creation.box((0.1, 0.1, 0.02))
    second = first.copy()
    second.apply_translation((0.0, 0.0, 0.02 - depth_m))
    joined = trimesh.util.concatenate([first, second])
    assert warning_of(generate_voxel_grid(surface(joined))) is None


def test_the_message_gives_the_place_back() -> None:
    warning = narrow_place_warning(NarrowPlace(0.0049996, (0.1, -0.00004, 0.03852)), 0.08)
    assert "only about 5 mm thick at (100, 0, 38.5) mm" in warning.message
    assert "(80 mm)" in warning.message
    assert read_narrow_place_message(warning.message) == ("100", "0", "38.5")
    assert read_narrow_place_message("another text") is None
