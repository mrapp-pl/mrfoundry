"""The thinnest-wall estimate of the generator next to an acute edge (issue #2034).

The voxelized flank of an edge that is oblique to the grid has local maxima of the distance
field that the solid does not have. Taken for a wall or a hidden ridge, they refined a turned
wedge to the cell limit. The solids are extruded sections, turned by seeded random rotations.
"""

import math

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    GeneratedVoxelGrid,
    estimate_thinnest_wall,
    generate_voxel_grid,
    medial_growth,
)
from mrfoundry.mesh.generate import _FillSource
from mrfoundry.mesh.medial_growth import SurfaceContacts, _closest_points, growth_rate
from mrfoundry.mesh.resolution import EDGE_GROWTH_RATE

MAX_CELLS = 1_000_000
"""Cell limit of the runs: a grid that runs away ends just below it."""

SEED = 990017

type _Point = tuple[float, float]


def _extruded(points: list[_Point], pieces: list[list[int]], length_m: float) -> SurfaceMesh:
    """Prism over a section made of convex pieces (counterclockwise indices of ``points``)."""
    n = len(points)
    vertices = [(x, y, z) for z in (0.0, length_m) for x, y in points]
    caps = [(p[0], p[i], p[i + 1]) for p in pieces for i in range(1, len(p) - 1)]
    sides = {(p[i - 1], p[i]) for p in pieces for i in range(len(p))}
    faces = [(a, c, b) for a, b, c in caps] + [(a + n, b + n, c + n) for a, b, c in caps]
    for a, b in sorted(sides):
        if (b, a) not in sides:  # not the seam between two pieces
            faces += [(a, b, b + n), (a, b + n, a + n)]
    mesh = SurfaceMesh.from_arrays(np.array(vertices), np.array(faces), merge_vertices=False)
    assert mesh.is_watertight
    assert mesh.volume_m3 > 0.0
    return mesh


def _turned(mesh: SurfaceMesh, index: int) -> SurfaceMesh:
    """``mesh`` in the random orientation number ``index``."""
    rotations = Rotation.random(index + 1, random_state=np.random.default_rng(SEED))
    vertices = np.asarray(mesh.vertices_m)
    center = 0.5 * (vertices.min(axis=0) + vertices.max(axis=0))
    turned = rotations[index].apply(vertices - center) + center
    return SurfaceMesh.from_arrays(turned, np.asarray(mesh.faces), merge_vertices=False)


def _right_wedge() -> SurfaceMesh:
    """The wedge of the issue: right isosceles, legs and length 50 mm."""
    return _extruded([(0.0, 0.0), (0.05, 0.0), (0.0, 0.05)], [[0, 1, 2]], 0.05)


def _wedge(angle_deg: float) -> SurfaceMesh:
    """Isosceles wedge, 80 mm deep and 100 mm long."""
    half = 0.08 * math.tan(math.radians(angle_deg) / 2.0)
    return _extruded([(0.0, 0.0), (half, 0.08), (-half, 0.08)], [[0, 1, 2]], 0.1)


def _wedge_with_oblique_end() -> SurfaceMesh:
    """The wedge of the issue with one end face that rises by 0.5 toward the 45 degree edge."""
    wedge = _right_wedge()
    vertices = np.array(wedge.vertices_m)
    top = vertices[:, 2] > 0.0
    vertices[top, 2] += 0.5 * vertices[top, 0]
    return SurfaceMesh.from_arrays(vertices, np.asarray(wedge.faces), merge_vertices=False)


def _right_corner_tetrahedron() -> SurfaceMesh:
    """Three legs of 50 mm at right angles; the smallest edge angle is 54.7 degrees."""
    vertices = np.vstack([np.zeros(3), 0.05 * np.eye(3)])
    faces = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(0.05**3 / 6.0)
    return mesh


def _toe_with_rib() -> SurfaceMesh:
    """A body with a 45 degree toe and a rib 6 mm thick and 25 mm tall."""
    points = [(0.0, 0.0), (0.05, 0.0), (0.03, 0.02), (0.024, 0.02), (0.0, 0.02)]
    return _extruded(
        [*points, (0.03, 0.045), (0.024, 0.045)], [[0, 1, 2, 3, 4], [3, 2, 5, 6]], 0.04
    )


def _rib_on_block(
    tip_m: float, height_m: float, draft_deg: float, *, half_block_m: float, length_m: float
) -> SurfaceMesh:
    """A rib with ``draft_deg`` of draft per side on a block."""
    tip = tip_m / 2.0
    root = tip + height_m * math.tan(math.radians(draft_deg))
    b, depth = half_block_m, 0.03
    points = [(-b, -depth), (b, -depth), (b, 0.0), (root, 0.0), (-root, 0.0), (-b, 0.0)]
    return _extruded(
        [*points, (tip, height_m), (-tip, height_m)], [[0, 1, 2, 3, 4, 5], [4, 3, 6, 7]], length_m
    )


def _bar_on_block() -> SurfaceMesh:
    """An equilateral bar, 10 mm wide and 30 mm tall, standing on a 30 mm wide block."""
    b, r = 0.015, 0.01 / math.sqrt(3.0)
    square = [(b, b), (-b, b), (-b, -b), (b, -b)]
    bar = [(r * math.cos(a), r * math.sin(a)) for a in (0.0, math.tau / 3.0, 2.0 * math.tau / 3.0)]
    levels = ((square, -0.02), (square, 0.0), (bar, 0.0), (bar, 0.03))
    vertices = [(x, y, z) for section, z in levels for x, y in section]
    faces = [(0, 2, 1), (0, 3, 2), (11, 12, 13)]
    faces += [(7, 4, 8), (4, 9, 8), (4, 5, 9), (5, 10, 9), (5, 6, 10), (6, 8, 10), (6, 7, 8)]
    for first, n in ((0, 4), (8, 3)):
        for i in range(n):
            a, c = first + i, first + (i + 1) % n
            faces += [(a, c, c + n), (a, c + n, a + n)]
    mesh = SurfaceMesh.from_arrays(np.array(vertices), np.array(faces), merge_vertices=False)
    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(0.03**2 * 0.02 + math.sqrt(3.0) / 4.0 * 0.01**2 * 0.03)
    return mesh


def _plate_through_block() -> SurfaceMesh:
    """A 4 mm plate that overlaps a block (two bodies, with faces inside each other)."""
    bodies = [
        t0.boxes_union_mesh([box])
        for box in (
            ((0.0, 0.0, 0.0), (0.05, 0.04, 0.004)),
            ((-0.01, 0.005, 0.002), (0.06, 0.035, 0.03)),
        )
    ]
    offset = len(bodies[0].vertices)
    return SurfaceMesh.from_arrays(
        np.vstack([body.vertices for body in bodies]),
        np.vstack([bodies[0].faces, np.asarray(bodies[1].faces) + offset]),
        merge_vertices=False,
    )


def _without_edge_test(monkeypatch: pytest.MonkeyPatch, mesh: SurfaceMesh) -> GeneratedVoxelGrid:
    """The grid when the ridge test on the grid alone decides."""
    with monkeypatch.context() as patch:
        patch.setattr(_FillSource, "contacts", None)
        return generate_voxel_grid(mesh, max_cells=MAX_CELLS)


# Every orientation below ran to the cell limit, with warnings, before the fix.
@pytest.mark.parametrize(
    ("mesh", "index"),
    [
        (_right_wedge(), 0),
        (_right_wedge(), 14),
        (_wedge(46.0), 6),
        (_wedge(46.0), 22),
        (_wedge(50.0), 5),
        (_wedge(50.0), 14),
    ],
)
def test_a_turned_wedge_settles_on_a_small_grid(mesh: SurfaceMesh, index: int) -> None:
    generated = generate_voxel_grid(_turned(mesh, index), max_cells=MAX_CELLS)
    assert generated.estimate_stable is True
    assert generated.warnings == ()
    assert generated.grid.mask.size < 10_000


# A documented limit, not a wanted result ("Acute edges" in mrfoundry.mesh.resolution): when a
# change makes these solids settle, change this test and the docs together.
@pytest.mark.parametrize(
    ("mesh", "index"), [(_right_corner_tetrahedron(), 0), (_wedge_with_oblique_end(), 12)]
)
def test_a_corner_the_edge_test_does_not_cover_ends_at_the_limit_with_warnings(
    mesh: SurfaceMesh, index: int
) -> None:
    generated = generate_voxel_grid(_turned(mesh, index), max_cells=MAX_CELLS)
    assert generated.grid.mask.size > 0.9 * MAX_CELLS
    assert generated.estimate_stable is False
    # No thin section among them: the thinnest-wall estimate alone asks for the refinement.
    assert {warning.quantity for warning in generated.warnings} == {
        "spacing_m",
        "thinnest_wall_estimate_change_voxels",
        "voxels_across_thinnest_wall",
    }
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_m < 0.001  # false: both solids are over 20 mm thick


@pytest.mark.parametrize("index", range(6))
def test_the_wedge_of_the_issue_has_one_thickness_in_any_orientation(index: int) -> None:
    # The inscribed circle of the section has a diameter of 29.29 mm.
    diameter_m = 0.05 * (2.0 - math.sqrt(2.0))
    generated = generate_voxel_grid(_turned(_right_wedge(), index), max_cells=MAX_CELLS)
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_uncertainty_m is not None
    assert abs(generated.thinnest_wall_m - diameter_m) <= generated.thinnest_wall_uncertainty_m


def test_the_rib_next_to_an_acute_edge_is_still_the_thinnest_wall() -> None:
    generated = generate_voxel_grid(_turned(_toe_with_rib(), 7), max_cells=MAX_CELLS)
    assert generated.estimate_stable is True
    assert generated.warnings == ()
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_uncertainty_m is not None
    assert abs(generated.thinnest_wall_m - 0.006) <= generated.thinnest_wall_uncertainty_m


@pytest.mark.parametrize(("draft_deg", "index"), [(8.0, 7), (9.0, 7), (9.0, 14), (10.0, 1)])
def test_a_drafted_rib_is_found_as_without_the_edge_test(
    monkeypatch: pytest.MonkeyPatch, draft_deg: float, index: int
) -> None:
    # The faces of such a rib open by 16 to 20 degrees. The orientations are ones in which a
    # limit on the total rise s (D + 3 h), instead of on s, would lose the rib.
    mesh = _turned(_rib_on_block(0.004, 0.02, draft_deg, half_block_m=0.03, length_m=0.04), index)
    generated = generate_voxel_grid(mesh, max_cells=MAX_CELLS)
    estimate = generated.wall_estimate
    assert estimate is not None
    if draft_deg < 10.0:
        assert generated.warnings == ()
        rib_m = estimate.thickness_m
    else:  # the rib ends in the block within the window: a hidden ridge, with a warning
        assert estimate.hidden_thickness_m is not None
        rib_m = estimate.hidden_thickness_m
    assert 0.004 <= rib_m <= 0.006
    assert generated == _without_edge_test(monkeypatch, mesh)


def test_a_short_rib_stays_a_hidden_ridge(monkeypatch: pytest.MonkeyPatch) -> None:
    mesh = _turned(_rib_on_block(0.003, 0.003, 0.0, half_block_m=0.02, length_m=0.04), 0)
    generated = generate_voxel_grid(mesh, max_cells=MAX_CELLS)
    assert generated.wall_estimate is not None
    assert generated.wall_estimate.hidden_thickness_m == pytest.approx(0.003, abs=0.001)
    assert generated == _without_edge_test(monkeypatch, mesh)


def test_a_60_degree_bar_on_a_block_stays_the_thinnest_wall(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An equilateral bar, 10 mm wide: its inscribed circle has a diameter of 5.77 mm.
    mesh = _turned(_bar_on_block(), 0)
    generated = generate_voxel_grid(mesh, max_cells=MAX_CELLS)
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_m == pytest.approx(0.00577, abs=0.001)
    assert generated.warnings == ()
    assert generated == _without_edge_test(monkeypatch, mesh)


def test_faces_buried_in_another_body_are_no_contacts(monkeypatch: pytest.MonkeyPatch) -> None:
    mesh = _turned(_plate_through_block(), 2)
    generated = generate_voxel_grid(mesh, max_cells=MAX_CELLS)
    assert generated == _without_edge_test(monkeypatch, mesh)
    # Counted as contacts, the buried faces change the result in this orientation.
    source = _FillSource.of(mesh)
    assert source.on_boundary is not None
    assert source.inward_normals is not None
    every_face = SurfaceContacts(source.triangles_m, source.inward_normals)
    monkeypatch.setattr(_FillSource, "contacts", every_face)
    assert generate_voxel_grid(mesh, max_cells=MAX_CELLS) != generated


def test_a_bare_grid_keeps_the_steps_of_an_acute_edge() -> None:
    # Without the surface mesh the ridge test on the grid alone decides, as before.
    generated = generate_voxel_grid(_turned(_right_wedge(), 0), 0.0005)
    on_grid = estimate_thinnest_wall(generated.grid)
    assert on_grid is not None
    assert generated.wall_estimate is not None
    assert on_grid != generated.wall_estimate
    everything = estimate_thinnest_wall(generated.grid, is_edge=lambda index: False)
    assert everything == on_grid


def test_the_global_maximum_counts_when_every_candidate_is_an_edge() -> None:
    grid = generate_voxel_grid(_right_wedge(), 0.004).grid
    estimate = estimate_thinnest_wall(grid, is_edge=lambda index: True)
    unfiltered = estimate_thinnest_wall(grid)
    assert estimate is not None
    assert unfiltered is not None
    assert estimate.max_distance_m >= unfiltered.max_distance_m
    assert estimate.hidden_max_distance_m is None


@pytest.mark.parametrize("angle_deg", [20.0, 45.0, 60.0, 90.0, 180.0])
def test_growth_rate_at_an_edge_is_the_sine_of_half_its_angle(angle_deg: float) -> None:
    # The inward normals of two faces that open by the angle; 0 degrees is a wall (below).
    half = math.radians(angle_deg) / 2.0
    normals = np.array(
        [[math.sin(half), math.cos(half), 0.0], [math.sin(half), -math.cos(half), 0.0]]
    )
    assert growth_rate(normals) == pytest.approx(math.sin(half), abs=1e-12)
    # Many copies of the same faces, as on a finely divided surface, change nothing.
    assert growth_rate(np.repeat(normals, 50, axis=0)) == pytest.approx(math.sin(half), abs=1e-12)


def test_growth_rate_is_zero_where_the_contacts_surround_the_point() -> None:
    parallel = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, -1.0]])
    assert growth_rate(parallel) == pytest.approx(0.0, abs=1e-12)
    corners = np.array([[1.0, 1.0, 1.0], [1.0, -1.0, -1.0], [-1.0, 1.0, -1.0], [-1.0, -1.0, 1.0]])
    assert growth_rate(corners / math.sqrt(3.0)) == pytest.approx(0.0, abs=1e-12)


def _contacts(mesh: SurfaceMesh) -> SurfaceContacts:
    contacts = _FillSource.of(mesh).contacts
    assert contacts is not None
    return contacts


def test_growth_rate_next_to_the_faces_of_a_solid() -> None:
    voxel = 0.001
    wedge = _contacts(_right_wedge())
    # On the bisector plane of the 45 degree edge at (0.05, 0, z), 3 mm deep.
    depth = 3.0 * voxel
    x, y = 0.05 - depth / math.tan(math.radians(22.5)), depth
    middle = wedge.growth_rate(np.array([x, y, 0.025]), voxel)
    assert middle == pytest.approx(math.sin(math.radians(22.5)), abs=1e-9)
    # As deep from the end face: its normal n is at right angles to the bisector, so the
    # hull is nearest at 1 / sqrt(1 + 1 / sin(22.5 deg)^2).
    end = wedge.growth_rate(np.array([x, y, depth]), voxel)
    assert end == pytest.approx(0.35741, abs=1e-5)
    assert end is not None
    assert end > EDGE_GROWTH_RATE
    # The middle of a plate, off the mid-plane by half a voxel.
    plate = _contacts(t0.plate(0.01, 0.05, 0.05).mesh)
    corners = plate.triangles_m.reshape(-1, 3)
    center = 0.5 * (corners.min(axis=0) + corners.max(axis=0))
    assert plate.growth_rate(center + 0.5 * voxel, voxel) == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize(
    ("mesh", "corner_m", "normals", "expected"),
    [
        (
            _right_corner_tetrahedron(),
            (0.05, 0.0, 0.0),
            [(0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (-1.0, -1.0, -1.0)],
            0.25056,
        ),
        (
            _wedge_with_oblique_end(),
            (0.05, 0.0, 0.075),
            [(0.0, 1.0, 0.0), (-1.0, -1.0, 0.0), (0.5, 0.0, -1.0)],
            0.28589,
        ),
    ],
)
def test_growth_rate_at_a_corner_can_be_below_the_limit_of_the_edge_test(
    mesh: SurfaceMesh,
    corner_m: tuple[float, float, float],
    normals: list[tuple[float, float, float]],
    expected: float,
) -> None:
    # The points as deep from all three faces lie on the ray along v with n_i . v = 1; the
    # depth grows by 1 per |v| along it.
    inward = np.array(normals)
    inward /= np.linalg.norm(inward, axis=1)[:, None]
    ray = np.linalg.solve(inward, np.ones(3))
    voxel = 0.001
    rate = _contacts(mesh).growth_rate(np.array(corner_m) + 3.0 * voxel * ray, voxel)
    assert rate == pytest.approx(1.0 / np.linalg.norm(ray), abs=1e-9)
    assert rate == pytest.approx(expected, abs=1e-5)
    assert rate is not None
    assert rate < EDGE_GROWTH_RATE


def test_growth_rate_does_not_depend_on_how_the_faces_are_divided() -> None:
    mesh = _turned(_toe_with_rib(), 3)
    fine = trimesh.Trimesh(np.asarray(mesh.vertices_m), np.asarray(mesh.faces), process=False)
    for _ in range(4):
        fine = fine.subdivide()
    divided = SurfaceMesh.from_arrays(np.asarray(fine.vertices), np.asarray(fine.faces))
    generated = generate_voxel_grid(mesh, 0.002)
    assert generate_voxel_grid(divided, 0.002).wall_estimate == generated.wall_estimate


def test_a_triangle_without_area_is_no_contact() -> None:
    mesh = _contacts(_right_wedge())
    point = np.array([0.01, 0.01, 0.01])
    flat = np.array([[[0.01, 0.0, 0.01], [0.02, 0.0, 0.01], [0.03, 0.0, 0.01]]])
    with_flat = SurfaceContacts(
        np.vstack([mesh.triangles_m, flat]), np.vstack([mesh.inward_normals, np.zeros((1, 3))])
    )
    assert with_flat.growth_rate(point, 0.001) == mesh.growth_rate(point, 0.001)
    nothing = SurfaceContacts(flat, np.zeros((1, 3)))
    assert nothing.growth_rate(point, 0.001) is None


@pytest.mark.parametrize(
    ("point", "expected"),
    [
        ((0.2, 0.3, 0.5), (0.2, 0.3, 0.0)),  # over the inside
        ((0.2, 0.3, -0.5), (0.2, 0.3, 0.0)),
        ((0.95, -1.0, 1.0), (0.95, 0.0, 0.0)),  # beside each edge
        ((1.0, 1.0, 1.0), (0.5, 0.5, 0.0)),
        ((-1.0, 0.4, 1.0), (0.0, 0.4, 0.0)),
        ((-1.0, -2.0, 1.0), (0.0, 0.0, 0.0)),  # beyond each corner
        ((3.0, -1.0, 1.0), (1.0, 0.0, 0.0)),
        ((-1.0, 3.0, 1.0), (0.0, 1.0, 0.0)),
    ],
)
def test_the_closest_point_of_a_triangle(
    point: tuple[float, float, float], expected: tuple[float, float, float]
) -> None:
    triangle = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]])
    closest, height = _closest_points(np.array(point), triangle, np.array([[0.0, 0.0, 1.0]]))
    np.testing.assert_allclose(closest, [expected], atol=1e-15)
    assert height.tolist() == [point[2]]


@pytest.mark.parametrize("voxel_m", [0.001, 0.004])
@pytest.mark.parametrize(("farther_voxels", "expected"), [(1.72, 0.0), (1.74, 1.0)])
def test_a_face_is_a_contact_up_to_a_voxel_diagonal_beyond_the_nearest_one(
    voxel_m: float, farther_voxels: float, expected: float
) -> None:
    # Two parallel faces, 3 voxels below the point and so many more above it. Between two
    # contacts the rate is 0; with one, the depth grows as fast as the point moves away.
    face = np.array([[-1.0, -1.0, 0.0], [1.0, -1.0, 0.0], [0.0, 1.0, 0.0]])
    above_m = (3.0 + farther_voxels) * voxel_m
    triangles = np.stack(
        [face - [0.0, 0.0, 3.0 * voxel_m], face[::-1] + np.array([0.0, 0.0, above_m])]
    )
    contacts = SurfaceContacts(triangles, np.array([[0.0, 0.0, 1.0], [0.0, 0.0, -1.0]]))
    rate = contacts.growth_rate(np.zeros(3), voxel_m)
    assert rate == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize("floor_count", [1, 256, 700, 768])
def test_a_contact_beyond_many_nearer_triangles_is_found(floor_count: int) -> None:
    # The point is far from the origin and from the corners of the ceiling. The floor of
    # small triangles is 3 voxels away and the ceiling 4, both within the contact reach.
    voxel_m = 0.001
    point_m = np.array([-0.5, -0.3, 0.2])
    small = np.array([[-1e-4, -1e-4, 0.0], [1e-4, -1e-4, 0.0], [0.0, 1e-4, 0.0]])
    large = np.array([[-1.0, -1.0, 0.0], [0.0, 1.0, 0.0], [1.0, -1.0, 0.0]])
    floor = np.repeat((small - [0.0, 0.0, 3.0 * voxel_m])[None], floor_count, axis=0)
    ceiling = (large + np.array([0.0, 0.0, 4.0 * voxel_m]))[None]
    normals = np.repeat([[0.0, 0.0, 1.0], [0.0, 0.0, -1.0]], [floor_count, 1], axis=0)
    contacts = SurfaceContacts(np.concatenate([floor, ceiling]) + point_m, normals)
    assert contacts.growth_rate(point_m, voxel_m) == pytest.approx(0.0, abs=1e-9)


def test_a_face_seen_from_behind_pushes_away_from_its_closest_point() -> None:
    # The level face below shows its back to the point and pushes it straight up. The other
    # face pushes at 60 degrees from that, so the hull is cos(30 degrees) from the origin. The
    # normal of the level face, straight down, would give cos(60 degrees).
    voxel_m = 0.001
    level = np.array([[-1.0, -1.0, 0.0], [1.0, -1.0, 0.0], [0.0, 1.0, 0.0]])
    inclined = Rotation.from_euler("y", 60.0, degrees=True)
    normal = np.array([math.sin(math.pi / 3.0), 0.0, 0.5])
    triangles = np.stack(
        [
            level - np.array([0.0, 0.0, 3.0 * voxel_m]),
            inclined.apply(level) - 3.0 * voxel_m * normal,
        ]
    )
    contacts = SurfaceContacts(triangles, np.array([[0.0, 0.0, -1.0], normal]))
    expected = math.cos(math.pi / 6.0)
    assert contacts.growth_rate(np.zeros(3), voxel_m) == pytest.approx(expected)


def test_a_near_face_seen_from_behind_is_opposite_to_the_face_above() -> None:
    # Both faces have a normal that points down, but the lower one pushes the point up.
    voxel_m = 0.001
    face = np.array([[-1.0, -1.0, 0.0], [1.0, -1.0, 0.0], [0.0, 1.0, 0.0]])
    triangles = np.stack([face + np.array([0.0, 0.0, side * voxel_m]) for side in (-1.0, 1.0)])
    contacts = SurfaceContacts(triangles, np.array([[0.0, 0.0, -1.0], [0.0, 0.0, -1.0]]))
    assert contacts.growth_rate(np.zeros(3), voxel_m) == pytest.approx(0.0, abs=1e-9)


def _faces_below_and_above(
    below_voxels: list[float], above_voxels: float, voxel_m: float
) -> tuple[np.ndarray, np.ndarray]:
    """Large level faces at these distances from the origin, the one above last."""
    face = np.array([[-1.0, -1.0, 0.0], [1.0, -1.0, 0.0], [0.0, 1.0, 0.0]])
    heights_m = np.array([*(-below for below in below_voxels), above_voxels]) * voxel_m
    triangles = face + heights_m[:, None, None] * np.array([0.0, 0.0, 1.0])
    normals = np.array([[0.0, 0.0, 1.0]] * len(below_voxels) + [[0.0, 0.0, -1.0]])
    return triangles, normals


@pytest.mark.parametrize("above_voxels", [2.0, 4.0])  # nearer and farther than the face below
@pytest.mark.parametrize("below_count", [1, 100])
def test_a_buried_face_does_not_lower_the_growth_rate(
    below_count: int, above_voxels: float
) -> None:
    voxel_m = 0.001
    triangles, normals = _faces_below_and_above([3.0] * below_count, above_voxels, voxel_m)
    exposed = SurfaceContacts(triangles, normals)
    assert exposed.growth_rate(np.zeros(3), voxel_m) == pytest.approx(0.0, abs=1e-9)
    buried = SurfaceContacts(triangles, normals, lambda points, index: index < below_count)
    assert buried.growth_rate(np.zeros(3), voxel_m) == pytest.approx(1.0)
    assert buried.grows_faster(np.zeros(3), voxel_m, 0.5)


def test_the_contact_reach_starts_at_the_nearest_of_many_faces() -> None:
    # The face above is 2 voxels farther than the nearest one, beyond the reach of 1.73,
    # but within 1.73 voxels of the 99 other faces below.
    voxel_m = 0.001
    triangles, normals = _faces_below_and_above([3.0] + [3.9] * 99, 5.0, voxel_m)
    contacts = SurfaceContacts(
        triangles, normals, lambda points, index: np.ones(len(index), dtype=bool)
    )
    assert contacts.growth_rate(np.zeros(3), voxel_m) == pytest.approx(1.0)


def test_a_point_without_a_contact_has_no_growth_rate() -> None:
    triangle = np.array([[[-1.0, -1.0, 0.0], [1.0, -1.0, 0.0], [0.0, 1.0, 0.0]]])
    contacts = SurfaceContacts(
        triangle, np.array([[0.0, 0.0, 1.0]]), lambda points, index: np.zeros(len(points), bool)
    )
    point_m = np.array([0.0, 0.0, 0.003])
    assert contacts.growth_rate(point_m, 0.001) is None
    assert not contacts.grows_faster(point_m, 0.001, 0.0)


def _spheres(offset_m: float) -> SurfaceMesh:
    """Two finely divided spheres of 50 and 40 mm radius, the second one shifted in x."""
    first = trimesh.creation.icosphere(subdivisions=4, radius=0.05)
    second = trimesh.creation.icosphere(subdivisions=4, radius=0.04)
    vertices = np.vstack([first.vertices, second.vertices + np.array([offset_m, 0.0, 0.0])])
    faces = np.vstack([first.faces, second.faces + len(first.vertices)])
    return SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)


@pytest.mark.parametrize(
    "mesh",
    [_spheres(0.06), _turned(_plate_through_block(), 2)],
    ids=["spheres", "plate-through-block"],
)
def test_growth_rate_equals_the_rate_with_every_contact_tested(
    monkeypatch: pytest.MonkeyPatch, mesh: SurfaceMesh
) -> None:
    monkeypatch.setattr(medial_growth, "_SAMPLE", 5)
    monkeypatch.setattr(medial_growth, "_FIRST_BATCH", 2)
    source = _FillSource.of(mesh)
    assert source.on_boundary is not None
    assert source.inward_normals is not None
    contacts = source.contacts
    assert contacts is not None
    voxel = 0.004
    reach = medial_growth.CONTACT_REACH_VOXELS * voxel
    low, high = mesh.vertices_m.min(axis=0), mesh.vertices_m.max(axis=0)
    points = np.random.default_rng(SEED).uniform(low, high, (60, 3))
    different = 0
    for point in points:
        # The contacts by their definition: the closest point of every triangle, all tested.
        normals = source.inward_normals
        closest, height = _closest_points(point, source.triangles_m, normals)
        away = point - closest
        distance = np.linalg.norm(away, axis=1)
        flags = source.on_boundary(closest, np.arange(len(closest)))
        # Behind the plane of a triangle the push is along the line from its closest point.
        beside = height < -1e-9 * reach
        pushes = np.where(beside[:, None], away / distance[:, None], normals)
        rates = []
        for kept in (flags, np.ones_like(flags)):
            near = kept & (distance <= distance[kept].min() + reach)
            rates.append(growth_rate(pushes[near]))
        rate = contacts.growth_rate(point, voxel)
        assert rate is not None
        assert rate == pytest.approx(rates[0], abs=1e-9)
        # The bounds that save boundary tests decide as the rate does, on either side of it.
        for limit in (EDGE_GROWTH_RATE, 0.5 * rate, 0.5 * (1.0 + rate), rate):
            assert contacts.grows_faster(point, voxel, limit) == (rate > limit)
        different += rates[0] != pytest.approx(rates[1], abs=1e-9)
    assert different > 0  # buried contacts do change the rate of some of these points


def test_few_contacts_are_tested_where_none_is_buried(monkeypatch: pytest.MonkeyPatch) -> None:
    # Issue #2329: every triangle of the sphere is a contact of a point near its center.
    monkeypatch.setattr(medial_growth, "_SAMPLE", 200)
    source = _FillSource.of(_spheres(0.2))
    on_boundary = source.on_boundary
    assert on_boundary is not None
    assert source.inward_normals is not None
    asked = 0

    def counted(points: np.ndarray, index: np.ndarray) -> np.ndarray:
        nonlocal asked
        asked += len(points)
        return on_boundary(points, index)

    contacts = SurfaceContacts(source.triangles_m, source.inward_normals, counted)
    center = np.array([0.0003, 0.0002, 0.0001])
    assert not contacts.grows_faster(center, 0.004, EDGE_GROWTH_RATE)
    assert 0 < asked < len(source.triangles_m) / 10
