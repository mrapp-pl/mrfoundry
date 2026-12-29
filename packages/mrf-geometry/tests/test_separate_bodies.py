"""Which triangles of a mesh bound the same piece of metal. Fictitious solids only."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import separate_bodies as module
from mrfoundry.geometry.separate_bodies import (
    MetalBody,
    gap_between_m,
    metal_bodies,
    separate_bodies,
)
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


@pytest.mark.parametrize(("gap", "labels"), [(5e-9, [0, 0]), (5e-7, [0, 1])])
def test_the_contact_tolerance(gap: float, labels: list[int]) -> None:
    # The tolerance is 1e-6 of the diagonal of 0.098 m.
    assert _labels(_mesh(_box(ORIGIN, 0.04), _box((0.04 + gap, 0, 0), 0.04))) == labels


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


def test_the_gap_between_triangles_at_corners_and_crossing_edges() -> None:
    # A large triangle in z = 0, and one that points at its inside with a corner 0.3 above.
    flat = np.array([[[-1.0, -1.0, 0.0], [3.0, -1.0, 0.0], [-1.0, 3.0, 0.0]]])
    pointing = np.array([[[0.0, 0.0, 0.3], [0.1, 0.0, 1.0], [0.0, 0.1, 1.0]]])
    # Two upright triangles whose edges cross: along x at z = 0 below, along y at z = 0.2 above.
    # Their corners are at least 1 apart.
    below = np.array([[[-1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, -1.0]]])
    above = np.array([[[0.0, -1.0, 0.2], [0.0, 1.0, 0.2], [0.0, 0.0, 1.2]]])
    for first, second, gap in ((flat, pointing, 0.3), (below, above, 0.2)):
        for turns in range(3):  # Every edge and corner has its turn.
            a, b = np.roll(first, turns, axis=1), np.roll(second, turns, axis=1)
            assert gap_between_m(a, b, 0.9) == pytest.approx(gap, rel=1e-12)
            assert gap_between_m(b, a, 0.9) == pytest.approx(gap, rel=1e-12)
    # Farther apart than the limit: the limit.
    assert gap_between_m(flat, pointing, 0.25) == 0.25


def test_metal_bodies_have_their_volume_without_voids_and_sheets() -> None:
    block = trimesh.creation.box(bounds=((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)))
    void = trimesh.creation.box(bounds=((0.04, 0.04, 0.04), (0.06, 0.06, 0.06)))
    void.invert()
    cube = trimesh.creation.box(bounds=((0.2, 0.0, 0.0), (0.21, 0.01, 0.01)))
    sheet = trimesh.creation.box(bounds=((0.3, 0.0, 0.0), (0.4, 0.1, 1e-10)))

    def bodies(*parts: trimesh.Trimesh) -> tuple[MetalBody, ...]:
        model = trimesh.util.concatenate(parts)
        assert isinstance(model, trimesh.Trimesh)
        return metal_bodies(
            SurfaceMesh.from_arrays(model.vertices, model.faces, merge_vertices=False)
        )

    assert bodies(block) == ()
    assert bodies(block, void) == ()
    assert bodies(block, sheet) == ()
    first, second = bodies(block, cube, void, sheet)
    assert first.volume_m3 == pytest.approx(1e-3 - 8e-6)
    assert first.max_volume_m3 == pytest.approx(1e-3)
    assert first.shell_count == 2
    assert second.volume_m3 == second.max_volume_m3 == pytest.approx(1e-6)
    assert second.shell_count == 1
