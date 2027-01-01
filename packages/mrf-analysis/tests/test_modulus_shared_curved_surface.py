"""The cooling area of bodies that share a curved surface but mesh it differently (issue #2601).

The facets of the two copies do not match, so parts of each lie inside the other. The reference is
the same shape as one body: the area of the union is between that of its facets and that of the
ideal shape, give or take the narrow steps where the facets cross.
"""

import functools
import itertools
import math
from datetime import UTC, datetime

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.modulus import (
    RegionModulus,
    casting_modulus,
    region_modulus,
)
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh import surface_attribution as attribution_module
from mrfoundry.mesh.surface_attribution import SURFACE_BODIES_QUANTITY
from mrfoundry.project import ProvenanceStep

RADIUS_M = 0.03
HEIGHT_M = 0.08

AREA_RTOL = 0.01
"""Error of the facets against the ideal shape, and of the steps between them. A numerical
tolerance, not a physical constant."""

SPACINGS_M = (0.01, 0.005, 0.0025, pytest.param(0.00125, marks=pytest.mark.slow))
SOME_SPACINGS_M = (0.01, 0.0025)


def _joined(*parts: trimesh.Trimesh) -> SurfaceMesh:
    offsets = np.cumsum([0] + [len(part.vertices) for part in parts[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + n for part, n in zip(parts, offsets, strict=True)]),
        merge_vertices=False,
    )


def _turned(
    part: trimesh.Trimesh, degrees: float, axis: tuple[float, float, float]
) -> trimesh.Trimesh:
    copy = part.copy()
    matrix = trimesh.transformations.rotation_matrix(  # type: ignore[no-untyped-call]
        math.radians(degrees), axis
    )
    copy.apply_transform(matrix)
    return copy


def _modulus(mesh: SurfaceMesh, spacing_m: float) -> RegionModulus:
    grid = generate_voxel_grid(mesh, spacing_m, thinnest_wall_m=RADIUS_M).grid
    return casting_modulus(grid, mesh)


def _ball() -> trimesh.Trimesh:
    # Rows of facets from pole to pole, as a CAD program meshes a ball.
    ball: trimesh.Trimesh = trimesh.creation.uv_sphere(RADIUS_M, count=[24, 48])
    return ball


@functools.cache
def _ball_drawn_twice(degrees: float, axis: tuple[float, float, float]) -> SurfaceMesh:
    """One mesh for all spacings: its surface is cut once per mesh, and that takes the longest."""
    ball = _ball()
    return _joined(ball, _turned(ball, degrees, axis))


def _cylinder(height_m: float = HEIGHT_M, sections: int = 48) -> trimesh.Trimesh:
    part: trimesh.Trimesh = trimesh.creation.cylinder(RADIUS_M, height_m, sections=sections)
    return part


@pytest.mark.parametrize("spacing_m", SPACINGS_M)
@pytest.mark.parametrize(
    ("degrees", "axis"),
    [(90.0, (1, 0, 0)), (180.0, (1, 0, 0)), (37.0, (1, 2, 3)), (3.0, (0, 0, 1))],
)
def test_a_ball_stored_twice_cools_like_one_ball(
    degrees: float, axis: tuple[float, float, float], spacing_m: float
) -> None:
    result = _modulus(_ball_drawn_twice(degrees, axis), spacing_m)
    assert result.cooling_area_m2 == pytest.approx(4.0 * math.pi * RADIUS_M**2, rel=AREA_RTOL)


@pytest.mark.parametrize("spacing_m", SPACINGS_M)
def test_a_cylinder_in_a_longer_one_cools_like_the_longer_one(spacing_m: float) -> None:
    # Only a part of the curved surface is shared.
    longer = _cylinder(1.5 * HEIGHT_M)
    mesh = _joined(_turned(_cylinder(), 2.0, (0, 0, 1)), longer)
    result = _modulus(mesh, spacing_m)
    assert result.cooling_area_m2 == pytest.approx(longer.area, rel=AREA_RTOL)


@pytest.mark.parametrize("sections", [47, 64])
def test_a_cylinder_drawn_twice_with_other_facets(sections: int) -> None:
    mesh = _joined(_cylinder(), _cylinder(sections=sections))
    areas = [_modulus(mesh, spacing_m).cooling_area_m2 for spacing_m in SOME_SPACINGS_M]
    ideal = 2.0 * math.pi * RADIUS_M * (RADIUS_M + HEIGHT_M)
    # The flat ends are drawn twice, with triangles that do not match: they count once.
    assert areas == pytest.approx([ideal] * len(areas), rel=AREA_RTOL)


def test_the_area_does_not_depend_on_the_voxel_spacing() -> None:
    # A neck that reaches into a casting. The cut was resolved to a voxel.
    casting = trimesh.creation.box(bounds=[(-0.06, -0.06, 0.0), (0.06, 0.06, 0.04)])
    neck = trimesh.creation.cylinder(0.015, segment=[(0, 0, 0.02), (0, 0, 0.09)], sections=48)
    mesh = _joined(casting, _turned(neck, 5.0, (0, 0, 1)))
    outside = 0.05 * 48 * 2.0 * 0.015 * math.sin(math.pi / 48)
    expected = casting.area + outside
    for spacing_m in SOME_SPACINGS_M:
        assert _modulus(mesh, spacing_m).cooling_area_m2 == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("spacing_m", SPACINGS_M)
def test_three_bodies_on_one_curved_surface_count_it_once(spacing_m: float) -> None:
    longer = _cylinder(1.5 * HEIGHT_M)
    parts = (longer, _turned(_cylinder(), 2.0, (0, 0, 1)), _cylinder(0.5 * HEIGHT_M, sections=61))
    result = _modulus(_joined(*parts), spacing_m)
    assert result.cooling_area_m2 == pytest.approx(longer.area, rel=AREA_RTOL)


def test_two_shared_bodies_beside_a_separate_one() -> None:
    ball = _ball()
    # The gap is smaller than a voxel.
    other = trimesh.creation.box(bounds=[(0.031, -0.02, -0.02), (0.071, 0.02, 0.02)])
    result = _modulus(_joined(ball, _turned(ball, 90.0, (1, 0, 0)), other), 0.0025)
    expected = 4.0 * math.pi * RADIUS_M**2 + other.area
    assert result.cooling_area_m2 == pytest.approx(expected, rel=AREA_RTOL)


def test_the_surface_of_one_body_is_not_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise AssertionError("one body has no internal surface")

    monkeypatch.setattr(attribution_module, "material_surface", fail)
    ball = _ball()
    result = _modulus(_joined(ball), 0.005)
    assert result.cooling_area_m2 == pytest.approx(ball.area, rel=1e-12)
    assert result.internal_area_m2 == 0.0


@pytest.mark.parametrize("damage", ["open", "orientation"])
def test_a_surface_that_cannot_be_cut_warns(damage: str) -> None:
    # An open surface gets no grid of its own, so the grid is that of the sound model.
    ball = _ball()
    other = _turned(ball, 90.0, (1, 0, 0))
    grid = generate_voxel_grid(_joined(ball, other), 0.005, thinnest_wall_m=RADIUS_M).grid
    faces = np.array(other.faces)
    if damage == "open":
        faces = faces[1:]
    else:
        faces[0] = faces[0][::-1]
    mesh = _joined(ball, trimesh.Trimesh(other.vertices, faces, process=False))
    result = casting_modulus(grid, mesh)
    assert SURFACE_BODIES_QUANTITY in {warning.quantity for warning in result.warnings}
    # Nothing is taken away then.
    assert result.internal_area_m2 == 0.0
    assert result.cooling_area_m2 == pytest.approx(mesh.area_m2, rel=1e-12)


def _bent_body() -> trimesh.Trimesh:
    """A C-shaped body, open to the side: a vertical ray, as the material test casts, passes it
    twice, so a missing triangle confuses inside and outside."""
    outline = [(0, 0), (60, 0), (60, 15), (15, 15), (15, 45), (60, 45), (60, 60), (0, 60)]
    count = len(outline)
    cap = [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 7), (4, 5, 6), (4, 6, 7)]
    faces = [(c, b, a) for a, b, c in cap] + [(a + count, b + count, c + count) for a, b, c in cap]
    for a in range(count):
        b = (a + 1) % count
        faces += [(a, b, b + count), (a, b + count, a + count)]
    vertices = [(x * 1e-3, -y * 1e-3, z * 1e-3) for y in (0, 30) for x, z in outline]
    return trimesh.Trimesh(vertices, faces, process=False)


@pytest.mark.parametrize("missing", [0, 1])
def test_a_body_far_away_takes_no_surface_from_a_body(missing: int) -> None:
    bent = _bent_body()
    far = trimesh.creation.box(bounds=[(0.2, 0.0, 0.0), (0.24, 0.04, 0.04)])
    grid = generate_voxel_grid(_joined(bent, far), 0.0025, thinnest_wall_m=0.015).grid
    for face in range(len(bent.faces) if missing else 1):
        faces = np.delete(np.array(bent.faces), slice(face, face + missing), axis=0)
        mesh = _joined(trimesh.Trimesh(bent.vertices, faces, process=False), far)
        result = casting_modulus(grid, mesh)
        assert result.internal_area_m2 == 0.0
        assert result.cooling_area_m2 == pytest.approx(mesh.area_m2, rel=1e-12)


def _crossed_bar() -> trimesh.Trimesh:
    """One closed shell: a square bar of 20 mm along a path that runs through itself, with a
    section every 5 mm, so that some of its triangles lie wholly inside it."""
    corners = np.array([(0.0, 0.0), (0.2, 0.0), (0.2, 0.1), (0.1, 0.1), (0.1, -0.08)])
    path, across = [corners[0]], [np.array([0.0, 1.0])]
    for start, end in itertools.pairwise(corners):
        step = (end - start) / np.linalg.norm(end - start)
        side = np.array([-step[1], step[0]])
        across[-1] = (across[-1] + side) / (1.0 + across[-1] @ side)  # mitered corner
        for t in np.arange(0.005, np.linalg.norm(end - start) + 1e-9, 0.005):
            path.append(start + t * step)
            across.append(side)
    vertices = [
        (*(point + 0.01 * x * side), 0.01 * z)
        for point, side in zip(path, across, strict=True)
        for x, z in ((-1, -1), (1, -1), (1, 1), (-1, 1))
    ]
    last = len(vertices) - 4
    faces = [(0, 2, 1), (0, 3, 2), (last, last + 1, last + 2), (last, last + 2, last + 3)]
    for near in range(last):
        far = near + 1 if near % 4 < 3 else near - 3
        faces += [(near, far, far + 4), (near, far + 4, near + 4)]
    bar = trimesh.Trimesh(vertices, faces, process=False)
    if bar.volume < 0.0:
        bar.invert()
    return bar


CROSSED_BAR_AREA_M2 = 4 * 0.02 * 0.58 + 2 * 0.02**2 - 6 * 0.02**2
"""Surface of ``_crossed_bar`` as one solid: the sides along 580 mm and both ends, less the four
faces inside the crossing and the second copy above and below it."""


@pytest.mark.parametrize("crossing_counts", [True, False])
def test_a_body_that_crosses_itself_beside_two_that_touch(crossing_counts: bool) -> None:
    # A crossing as thin as the error of the tessellation is not taken for one. The bar then keeps
    # all of its surface, as in a model of the bar alone, although the boxes are cut (issue #2519).
    bar = _crossed_bar()
    boxes = [
        trimesh.creation.box(bounds=[(x, 0.0, 0.0), (x + 0.05, 0.05, 0.05)]) for x in (0.5, 0.55)
    ]
    step = ProvenanceStep(
        name="import",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        parameters={"reader_linear_deflection_m": 0.0 if crossing_counts else 0.02},
    )
    mesh = _joined(bar, *boxes).with_import("mm", step)
    grid = generate_voxel_grid(mesh, 0.005, thinnest_wall_m=0.02).grid
    whole = casting_modulus(grid, mesh)
    of_bar_m2 = CROSSED_BAR_AREA_M2 if crossing_counts else bar.area
    # Which of two copies in one plane counts is told at the sample points.
    assert whole.cooling_area_m2 == pytest.approx(of_bar_m2 + 10 * 0.05**2, rel=1e-4)

    right = np.where(grid.centers_m(0) > 0.4, 2, 1)
    labels = np.where(grid.mask, right[:, None, None], 0)
    regions = [region_modulus(grid, labels, region, mesh) for region in (1, 2)]
    assert sum(region.cooling_area_m2 for region in regions) == pytest.approx(
        whole.cooling_area_m2, rel=1e-9
    )


def test_a_body_inside_the_loop_of_one_that_crosses_itself() -> None:
    # The box touches nothing, but its bounding box lies in that of the bar. The whole gave less
    # than the two regions.
    box = trimesh.creation.box(bounds=[(0.13, 0.03, -0.01), (0.17, 0.07, 0.01)])
    mesh = _joined(_crossed_bar(), box)
    grid = generate_voxel_grid(mesh, 0.005, thinnest_wall_m=0.02).grid
    expected_m2 = CROSSED_BAR_AREA_M2 + 2 * 0.04**2 + 4 * 0.04 * 0.02
    assert casting_modulus(grid, mesh).cooling_area_m2 == pytest.approx(expected_m2, rel=1e-4)
    x, y = grid.centers_m(0), grid.centers_m(1)
    in_box = ((x > 0.125) & (x < 0.175))[:, None, None] & ((y > 0.025) & (y < 0.075))[None, :, None]
    labels = np.where(grid.mask, np.where(in_box, 2, 1), 0)
    regions = [region_modulus(grid, labels, region, mesh) for region in (1, 2)]
    assert sum(region.cooling_area_m2 for region in regions) == pytest.approx(expected_m2, rel=1e-4)


@pytest.mark.parametrize("bare_triangles", [False, True])
def test_the_regions_share_the_area_of_the_union(bare_triangles: bool) -> None:
    mesh = _ball_drawn_twice(90.0, (1, 0, 0))
    grid = generate_voxel_grid(mesh, 0.0025, thinnest_wall_m=RADIUS_M).grid
    upper = np.where(grid.centers_m(2) > 0.0, 1, 2)
    labels = np.where(grid.mask, upper[None, None, :], 0)
    surface = mesh.triangles_m if bare_triangles else mesh
    halves = [region_modulus(grid, labels, region, surface) for region in (1, 2)]
    half_m2 = 2.0 * math.pi * RADIUS_M**2
    assert [half.cooling_area_m2 for half in halves] == pytest.approx([half_m2] * 2, rel=0.03)
    assert sum(half.cooling_area_m2 for half in halves) == pytest.approx(
        2.0 * half_m2, rel=AREA_RTOL
    )
