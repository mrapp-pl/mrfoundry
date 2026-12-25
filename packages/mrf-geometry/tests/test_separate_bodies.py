"""Which triangles of a mesh bound the same piece of metal. Fictitious solids only."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import separate_bodies as module
from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.geometry.shells import Shell, ShellRole, ShellStructure, find_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]

TILTS = [None, (20.0, 33.0, 41.0)]


def _box(center: tuple[float, float, float], size: float | tuple[float, float, float]) -> Box:
    """Center and edge lengths of a box."""
    return center, size if isinstance(size, tuple) else (size, size, size)


def _mesh(
    *boxes: Box, voids: tuple[int, ...] = (), tilt: tuple[float, float, float] | None = None
) -> SurfaceMesh:
    """Boxes as separate shells of 12 triangles each; those in ``voids`` face inwards."""
    vertices, faces = [], []
    for number, (center, size) in enumerate(boxes):
        box = trimesh.creation.box(size)
        corners = np.asarray(box.faces)
        vertices.append(np.asarray(box.vertices) + center)
        faces.append((corners[:, ::-1] if number in voids else corners) + 8 * number)
    points = np.vstack(vertices)
    if tilt is not None:
        points = Rotation.from_euler("xyz", tilt, degrees=True).apply(points)
    return SurfaceMesh.from_arrays(points, np.vstack(faces), merge_vertices=False)


def _labels(mesh: SurfaceMesh) -> list[int]:
    """The label of every shell; all its triangles have the same."""
    label: NDArray[np.int64] = separate_bodies(mesh).reshape(-1, 12)
    assert np.all(label == label[:, :1])
    return [int(row[0]) for row in label]


ORIGIN = (0.0, 0.0, 0.0)


@pytest.mark.parametrize("tilt", TILTS)
@pytest.mark.parametrize(
    ("boxes", "labels"),
    [
        pytest.param([_box(ORIGIN, 0.04)], [0], id="one"),
        pytest.param([_box(ORIGIN, 0.04), _box((0.041, 0, 0), 0.04)], [0, 1], id="gap"),
        pytest.param(
            [_box(ORIGIN, 0.04), _box((0.041, 0.041, 0), 0.04)], [0, 1], id="diagonal_gap"
        ),
        pytest.param([_box(ORIGIN, 0.04), _box((0.04, 0, 0), 0.04)], [0, 0], id="equal_faces"),
        pytest.param([_box(ORIGIN, 0.04), _box((0.021, 0.013, 0.007), 0.002)], [0, 0], id="patch"),
        pytest.param([_box(ORIGIN, 0.04), _box((0.04, 0.04, 0), 0.04)], [0, 0], id="edge"),
        pytest.param([_box(ORIGIN, 0.04), _box((0.03, 0.01, 0.01), 0.04)], [0, 0], id="overlap"),
        pytest.param(
            [_box(ORIGIN, (0.1, 0.01, 0.01)), _box((0, 0, 0.01), (0.01, 0.1, 0.01))],
            [0, 0],
            id="crossed_bars_that_touch",
        ),
        pytest.param(
            [_box(ORIGIN, (0.1, 0.01, 0.01)), _box((0, 0, 0.005), (0.01, 0.1, 0.01))],
            [0, 0],
            id="crossed_bars_that_overlap",
        ),
        pytest.param([_box(ORIGIN, 0.04), _box(ORIGIN, 0.01)], [0, 0], id="inside_the_metal"),
        pytest.param(
            [_box((0.1, 0, 0), 0.04), _box(ORIGIN, 0.04), _box((0.12, 0, 0), 0.04)],
            [0, 1, 0],
            id="labels_in_the_order_of_the_triangles",
        ),
        # The last box touches the first two, which are apart from each other.
        pytest.param(
            [_box(ORIGIN, 0.04), _box((0.08, 0, 0), 0.04), _box((0.04, 0, 0), 0.04)],
            [0, 0, 0],
            id="joined_by_the_last_box",
        ),
    ],
)
def test_bodies(
    boxes: list[Box], labels: list[int], tilt: tuple[float, float, float] | None
) -> None:
    assert _labels(_mesh(*boxes, tilt=tilt)) == labels


# A hollow box, a hollow box in its cavity, and a box in the cavity of that one.
NESTED = tuple(_box(ORIGIN, edge) for edge in (0.1, 0.08, 0.06, 0.04, 0.02))


@pytest.mark.parametrize("tilt", TILTS)
def test_a_cavity_belongs_to_its_body_and_a_body_in_it_does_not(
    tilt: tuple[float, float, float] | None,
) -> None:
    assert _labels(_mesh(*NESTED, voids=(1, 3), tilt=tilt)) == [0, 0, 1, 1, 2]


def test_the_order_of_nested_shells_does_not_matter() -> None:
    # The same five shells from the inside out: the box in the middle, the hollow box around it
    # (cavity wall and outside), the hollow box around that.
    assert _labels(_mesh(*NESTED[::-1], voids=(1, 3))) == [0, 1, 1, 2, 2]
    # The outside of the outer box in the middle of the file.
    shuffled = [NESTED[k] for k in (3, 1, 0, 4, 2)]
    assert _labels(_mesh(*shuffled, voids=(0, 1))) == [0, 1, 1, 2, 0]


def test_a_body_that_touches_the_cavity_wall_is_joined_to_it() -> None:
    boxes = [_box(ORIGIN, 0.1), _box(ORIGIN, 0.08), _box((0.03, 0, 0), 0.02)]
    assert _labels(_mesh(*boxes, voids=(1,))) == [0, 0, 0]


def test_a_shell_that_crosses_itself_counts_its_overlap_twice() -> None:
    # Two overlapping boxes taken as one shell, a void of one of them in the overlap, and a box in
    # the void. The other box fills the void (2 - 1 = 1), so all of it is one body. The same void
    # where there is only one box is empty, and the box in it is a body of its own.
    outer = [_box(ORIGIN, 0.1), _box((0.05, 0, 0), 0.1)]
    for x, labels in ((0.025, [0, 0, 0, 0]), (-0.03, [0, 0, 0, 1])):
        mesh = _mesh(*outer, _box((x, 0, 0), 0.03), _box((x, 0, 0), 0.01), voids=(2,))
        apart = find_shells(mesh)
        both = Shell(np.arange(24), 2e-3, ShellRole.BODY)
        structure = ShellStructure(
            (both, *apart.shells[2:]), np.repeat([0, 1, 2], [24, 12, 12]), oriented=True
        )
        assert separate_bodies(mesh, structure)[::12].tolist() == labels
        assert _labels(mesh) == labels


def test_a_mesh_without_a_consistent_orientation_follows_the_parity_rule() -> None:
    mesh = _mesh(*NESTED)
    faces = np.array(mesh.faces)
    faces[::5] = faces[::5, ::-1]
    mixed = SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)
    assert _labels(mixed) == [0, 0, 1, 1, 2]
    # A small box below a slanted face of a larger one, inside its bounding box. That face is
    # turned round, so both crossings of a ray upwards have the same sign, but they are still two.
    turned = _mesh(_box((0, 0.02, -0.02), 0.002), _box(ORIGIN, 0.04))
    vertices, faces = np.array(turned.vertices_m), np.array(turned.faces)
    slanted = np.all(turned.triangles_m[:, :, 2] == -0.02, axis=1)
    faces[slanted] = faces[slanted, ::-1]
    vertices[8:] = Rotation.from_euler("x", 45.0, degrees=True).apply(vertices[8:])
    mixed = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    assert _labels(mixed) == [0, 1]


@pytest.mark.parametrize(("gap", "labels"), [(5e-9, [0, 0]), (9e-8, [0, 0]), (1.07e-7, [0, 1])])
def test_the_contact_tolerance(gap: float, labels: list[int]) -> None:
    # The tolerance is 1e-6 of the diagonal of 0.098 m. The order of the boxes does not matter.
    boxes = [_box(ORIGIN, 0.04), _box((0.04 + gap, 0, 0), 0.04)]
    assert _labels(_mesh(*boxes)) == labels
    assert _labels(_mesh(*boxes[::-1])) == labels


CONTACT_M = 1e-7


def _random_pairs(rng: np.random.Generator, count: int) -> tuple[np.ndarray, np.ndarray]:
    """Pairs of triangles of about 10 mm: any position, near-parallel planes at a height around
    the contact tolerance, exactly that height, and triangles without an area."""
    first = rng.uniform(0.0, 0.01, (count, 3, 3))
    second = rng.uniform(0.0, 0.01, (count, 3, 3)) + rng.uniform(-0.008, 0.008, (count, 1, 3))
    kind = np.arange(count) % 6
    flat = (kind == 1) | (kind == 2)
    first[flat, :, 2] = second[flat, :, 2] = 0.0
    low = kind == 1
    second[low, :, 2] = CONTACT_M * rng.uniform(0.0, 4.0, (np.count_nonzero(low), 3))
    second[kind == 2, :, 2] = CONTACT_M
    first[kind == 3, 2] = first[kind == 3, 1]  # a segment
    second[kind == 4] = second[kind == 4, :1]  # a point
    onto = (kind == 4) & (rng.random(count) < 0.5)
    second[onto] = first[onto].mean(axis=1, keepdims=True)
    # A sliver: the third corner on the side between the others, up to rounding.
    sliver = kind == 5
    along = rng.random((np.count_nonzero(sliver), 1))
    first[sliver, 2] = first[sliver, 0] + along * (first[sliver, 1] - first[sliver, 0])
    rotation = Rotation.random(count, rng=rng)
    for corner in range(3):
        first[:, corner] = rotation.apply(first[:, corner])
        second[:, corner] = rotation.apply(second[:, corner])
    return first, second


def test_the_quick_test_drops_no_pair_that_meets(monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = _random_pairs(np.random.default_rng(2190), 3000)
    near = module._not_separated(first, second, CONTACT_M)
    assert 0.1 < len(near) / len(first) < 0.9  # it does drop pairs

    def answers() -> list[bool]:
        return [
            module._any_pair_meets(first[k : k + 1], second[k : k + 1], CONTACT_M)
            for k in range(len(first))
        ]

    quick = answers()
    monkeypatch.setattr(module, "_not_separated", lambda a, b, contact_m: np.arange(len(a)))
    exact = answers()
    assert quick == exact
    for kind in range(6):
        assert len(set(exact[kind::6])) == 2  # both answers occur


@pytest.mark.parametrize(("height", "meets"), [(1.0, True), (1.001, False), (1.9, False)])
def test_contact_at_the_tolerance(height: float, meets: bool) -> None:
    lower = np.array([[[0.0, 0.0, 0.0], [0.01, 0.0, 0.0], [0.0, 0.01, 0.0]]])
    upper = lower + np.array([0.0, 0.0, height * CONTACT_M])
    assert module._any_pair_meets(lower, upper, CONTACT_M) is meets


# Away from the origin, so that no corner is a zero vector.
SHIFT_M = np.array([0.3, -0.2, 0.5])
# Corners at (0, 0), (30, 0) and (0, 40) mm: the long side is 50 mm.
TRIANGLE_M = np.array([[0.0, 0.0, 0.0], [0.03, 0.0, 0.0], [0.0, 0.04, 0.0]])


@pytest.mark.parametrize("turn", range(3))
@pytest.mark.parametrize(
    ("point_m", "distance_m"),
    [
        ((0.01, 0.01, 0.007), 0.007),  # above the inside
        ((0.01, -0.006, 0.008), 0.010),  # beside the side along x: 6, 8, 10
        ((-0.005, 0.01, 0.012), 0.013),  # beside the side along y: 5, 12, 13
        ((0.031, 0.032, 0.0), 0.020),  # beside the long side: (4 * 31 + 3 * 32 - 120) / 5 = 20
        ((-0.003, -0.004, 0.0), 0.005),  # past the corner at the origin
        ((0.042, 0.0, 0.005), 0.013),  # past the corner on x: 12, 5, 13
        ((0.0, 0.046, 0.008), 0.010),  # past the corner on y: 6, 8, 10
    ],
)
def test_distance_from_a_point_to_a_triangle(
    point_m: tuple[float, float, float], distance_m: float, turn: int
) -> None:
    point = np.array([point_m]) + SHIFT_M
    triangle = np.roll(TRIANGLE_M, turn, axis=0)[None] + SHIFT_M
    assert module._point_triangle_m(point, triangle)[0] == pytest.approx(distance_m, rel=1e-9)


@pytest.mark.parametrize(
    ("foot_m", "way_m", "crosses"),
    [
        ((0.01, 0.01), ((0.002, 0.001, 0.02), (0.002, 0.001, -0.03)), True),
        ((-0.001, 0.01), ((0.002, 0.001, 0.02), (0.002, 0.001, -0.03)), False),  # beside it
        ((0.02, 0.02), ((0.002, 0.001, 0.02), (0.002, 0.001, -0.03)), False),  # past the long side
        ((0.01, 0.01), ((0.002, 0.001, 0.02), (0.002, 0.001, 0.001)), False),  # ends above it
        ((0.01, 0.01), ((0.002, 0.001, -0.001), (0.002, 0.001, -0.03)), False),  # starts below it
        ((0.01, 0.01), ((0.002, 0.001, 0.0), (0.002, 0.001, -0.03)), True),  # starts on it
    ],
)
def test_a_segment_passes_through_a_triangle(
    foot_m: tuple[float, float], way_m: tuple[tuple[float, float, float], ...], crosses: bool
) -> None:
    # The way of a slanted segment is given from the point where its line meets the plane: a
    # point at height z is z / 0.02 of the first offset away.
    start, end = (
        np.array([[foot_m[0] + x * z / 0.02, foot_m[1] + y * z / 0.02, z]]) + SHIFT_M
        for x, y, z in way_m
    )
    for turn in range(3):
        triangle = np.roll(TRIANGLE_M, turn, axis=0)[None] + SHIFT_M
        assert module._passes_through(start, end, triangle, CONTACT_M)[0] == crosses
        assert module._passes_through(end, start, triangle, CONTACT_M)[0] == crosses


@pytest.mark.parametrize(
    ("ends_mm", "gap_m"),
    [
        # Along x from 0 to 40, and 5 above it across x = 10 from y = -6 to 24 (slanted in x).
        (((0, 0, 0), (40, 0, 0), (7, -6, 5), (22, 24, 5)), 0.005),
        # The same lines, with the second segment ending before it reaches the first.
        (((0, 0, 0), (40, 0, 0), (7, -6, 5), (9, -2, 5)), np.inf),
        (((0, 0, 0), (40, 0, 0), (11, 2, 5), (22, 24, 5)), np.inf),
        # The same lines, with the first segment beside the crossing.
        (((12, 0, 0), (40, 0, 0), (7, -6, 5), (22, 24, 5)), np.inf),
        (((0, 0, 0), (8, 0, 0), (7, -6, 5), (22, 24, 5)), np.inf),
        # Parallel lines have no closest points of their own.
        (((0, 0, 0), (40, 0, 0), (0, 5, 0), (40, 5, 0)), np.inf),
    ],
)
def test_distance_between_two_sides(
    ends_mm: tuple[tuple[float, float, float], ...], gap_m: float
) -> None:
    p, q, r, s = (np.array([end]) * 1e-3 + SHIFT_M for end in ends_mm)
    assert module._between_lines_m(p, q, r, s)[0] == pytest.approx(gap_m, rel=1e-9)
    assert module._between_lines_m(r, s, p, q)[0] == pytest.approx(gap_m, rel=1e-9)


@pytest.mark.parametrize(("height", "meets"), [(0.9, True), (1.1, False), (2.5, False)])
def test_two_sides_at_the_contact_tolerance(height: float, meets: bool) -> None:
    # Two upright triangles, one below and one above, whose level sides cross at right angles in
    # their middles: no corner is near the other triangle and no side passes through it. The
    # pair is the second of two; the first pair is 5 mm apart, but upright planes do not show it.
    lower = np.array([[-0.01, 0.0, 0.0], [0.01, 0.0, 0.0], [0.0, 0.0, -0.01]])
    upper = np.array([[0.0, -0.01, 0.0], [0.0, 0.01, 0.0], [0.0, 0.0, 0.01]])
    upper[:, 2] += height * CONTACT_M
    first = np.stack([lower, lower]) + SHIFT_M
    second = np.stack([upper + np.array([0.0, 0.0, 0.005]), upper]) + SHIFT_M
    for turn, other_turn in np.ndindex(3, 3):  # any side of each triangle may be the one
        a, b = np.roll(first, turn, axis=1), np.roll(second, other_turn, axis=1)
        assert module._any_pair_meets(a, b, CONTACT_M) is meets
        assert module._any_pair_meets(b, a, CONTACT_M) is meets


@pytest.mark.parametrize("turn", range(3))
@pytest.mark.parametrize(("height", "meets"), [(0.9, True), (1.1, False)])
def test_any_corner_at_the_contact_tolerance(height: float, meets: bool, turn: int) -> None:
    # An upright triangle that stands on its tip above the inside of a level one.
    tip = np.array([[0.01, 0.01, 0.0], [0.03, 0.01, 0.02], [0.0, 0.01, 0.02]])
    tip[:, 2] += height * CONTACT_M
    level, above = TRIANGLE_M[None] + SHIFT_M, np.roll(tip, turn, axis=0)[None] + SHIFT_M
    assert module._any_pair_meets(level, above, CONTACT_M) is meets
    assert module._any_pair_meets(above, level, CONTACT_M) is meets


@pytest.mark.parametrize("block", [1, 2, 50_000])
@pytest.mark.parametrize("place", [None, 0, 1, 2])
def test_every_pair_of_two_shells_is_tested(
    monkeypatch: pytest.MonkeyPatch, place: int | None, block: int
) -> None:
    # Three equal triangles against one level triangle in the middle of their boxes. They stand
    # upright along the line x + y = 30 mm; the level one ends 10 mm before it, but one of the
    # three may be moved onto it. The size of the blocks does not matter.
    monkeypatch.setattr(module, "_PAIR_BLOCK", block)
    upright = np.array([[0.03, 0.0, -0.01], [0.0, 0.03, -0.01], [0.015, 0.015, 0.01]])
    level = np.array([[[0.001, 0.001, 0.0], [0.014, 0.001, 0.0], [0.001, 0.014, 0.0]]])
    three = np.stack([upright] * 3)
    if place is not None:
        three[place] -= np.array([0.01, 0.01, 0.0])

    def boxes(triangles: NDArray[np.float64]) -> NDArray[np.float64]:
        return np.stack([triangles.min(axis=1), triangles.max(axis=1)], axis=1)

    meets = place is not None
    assert module._meet(three, level, boxes(three), boxes(level), CONTACT_M) is meets
    assert module._meet(level, three, boxes(level), boxes(three), CONTACT_M) is meets


def test_tilted_long_triangles_get_boxes_along_them() -> None:
    cylinder = trimesh.creation.cylinder(0.03, 0.2, sections=60)
    rotation = Rotation.from_euler("xyz", (20.0, 33.0, 41.0), degrees=True)
    straight = np.asarray(cylinder.triangles)
    tilted = rotation.apply(straight.reshape(-1, 3)).reshape(-1, 3, 3)

    def footprints(boxes: np.ndarray) -> float:
        x, y, z = (boxes[:, 1] - boxes[:, 0]).T
        return float(np.sum(x * y + y * z + z * x))

    along = footprints(module._tight_boxes(straight))
    assert footprints(module._tight_boxes(tilted)) == pytest.approx(along, rel=0.05)
    around = footprints(np.stack([tilted.min(axis=1), tilted.max(axis=1)], axis=1))
    assert along < 0.5 * around
