"""Which triangles of a mesh bound the same piece of metal. Fictitious solids only."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray
from scipy.spatial.transform import Rotation

from mrfoundry.geometry.separate_bodies import separate_bodies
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


def test_a_mesh_without_a_consistent_orientation_follows_the_parity_rule() -> None:
    mesh = _mesh(*NESTED)
    faces = np.array(mesh.faces)
    faces[::5] = faces[::5, ::-1]
    mixed = SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)
    assert _labels(mixed) == [0, 0, 1, 1, 2]


@pytest.mark.parametrize(("gap", "labels"), [(5e-9, [0, 0]), (5e-7, [0, 1])])
def test_the_contact_tolerance(gap: float, labels: list[int]) -> None:
    # The tolerance is 1e-6 of the diagonal of 0.098 m.
    assert _labels(_mesh(_box(ORIGIN, 0.04), _box((0.04 + gap, 0, 0), 0.04))) == labels
