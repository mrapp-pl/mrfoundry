"""The faces of a section, compared with a search through every voxel of small random solids."""

from __future__ import annotations

import itertools
import subprocess
import sys

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.app.voxel_section import (
    FaceQuads,
    SolidEdges,
    SolidFaces,
    metal_layers,
    section_keeps_low,
    visible_directions,
)

_ORIGIN_M = (-0.02, 0.5, 0.003)
_SPACING_M = (0.01, 0.02, 0.005)

type _Face = tuple[tuple[int, int, int], int]
"""A voxel and one of its six directions, ``2 * axis + (1 toward higher coordinates)``."""


def _solid(seed: int = 0) -> NDArray[np.bool_]:
    solid = np.random.default_rng(seed).random((5, 4, 6)) < 0.7
    solid[:, 0, :] = False  # the first layer of the grid along y has no metal
    return solid


def _faces(solid: NDArray[np.bool_], quads: FaceQuads) -> list[_Face]:
    """The voxel and direction of each face, the direction read from its corners."""
    voxels = np.stack(np.unravel_index(quads.cells, solid.shape), axis=1)
    corners = (quads.points_m.reshape(-1, 4, 3) - _ORIGIN_M) / _SPACING_M
    np.testing.assert_allclose(corners, np.round(corners), atol=1e-9)
    faces = []
    for voxel, quad in zip(voxels, np.round(corners).astype(int), strict=True):
        offsets = quad - voxel
        (axis,) = np.flatnonzero(np.ptp(quad, axis=0) == 0)
        assert set(map(tuple, np.delete(offsets, axis, axis=1))) == {(0, 0), (0, 1), (1, 0), (1, 1)}
        side = int(offsets[0, axis])
        assert side in (0, 1)
        # Counterclockwise from outside.
        normal = np.cross(quad[1] - quad[0], quad[2] - quad[1])
        assert normal[axis] == (1 if side else -1)
        faces.append(((int(voxel[0]), int(voxel[1]), int(voxel[2])), 2 * int(axis) + side))
    return faces


def _expected(solid: NDArray[np.bool_], kept: NDArray[np.bool_]) -> set[_Face]:
    """The faces between a voxel that is kept and a place without one."""
    shown = np.pad(solid & kept, 1)
    faces = set()
    nx, ny, nz = solid.shape
    for voxel in itertools.product(range(nx), range(ny), range(nz)):
        for direction in range(6):
            neighbor = [index + 1 for index in voxel]
            neighbor[direction // 2] += 1 if direction % 2 else -1
            if (solid & kept)[voxel] and not shown[tuple(neighbor)]:
                faces.add((voxel, direction))
    return faces


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("keep_low", [True, False])
def test_a_section_shows_the_faces_of_the_kept_voxels(axis: int, keep_low: bool) -> None:
    solid = _solid()
    faces = SolidFaces(solid, _ORIGIN_M, _SPACING_M)
    for layer in range(solid.shape[axis]):
        cut, rest = faces.section(axis, layer, keep_low=keep_low)
        layers = np.arange(solid.shape[axis]).reshape([-1 if a == axis else 1 for a in range(3)])
        kept = np.broadcast_to(layers <= layer if keep_low else layers >= layer, solid.shape)
        on_section, behind = _faces(solid, cut), _faces(solid, rest)
        assert len(set(on_section + behind)) == len(on_section) + len(behind)  # none twice
        assert set(on_section + behind) == _expected(solid, kept)
        # Every voxel of the layer, and nothing else, has its face on the section.
        toward_viewer = 2 * axis + int(keep_low)
        assert {direction for _voxel, direction in on_section} <= {toward_viewer}
        assert {voxel[axis] for voxel, _direction in on_section} <= {layer}
        assert len(on_section) == np.take(solid, layer, axis=axis).sum()


def test_no_voxel_gives_no_face() -> None:
    faces = SolidFaces(np.zeros((2, 3, 4), dtype=bool), _ORIGIN_M, _SPACING_M)
    for quads in faces.section(1, 1, keep_low=True):
        assert quads.cells.size == 0
        assert quads.points_m.shape == (0, 3)
    assert SolidEdges(faces).outline_m(0b101010).shape == (0, 3)


def test_the_layers_with_metal() -> None:
    solid = np.zeros((5, 4, 6), dtype=bool)
    assert metal_layers(solid, 0) is None
    solid[1, 2, 0] = solid[3, 2, 5] = True
    assert [metal_layers(solid, axis) for axis in range(3)] == [(1, 3), (2, 2), (0, 5)]


@pytest.mark.parametrize(
    ("position_m", "toward_viewer", "before", "expected"),
    [
        (2.0, 0.0, False, True),
        (-2.0, 0.0, True, False),
        # Within the layer neither side of it can be seen: the picture stays as it is.
        (0.5, 0.0, True, True),
        (0.5, 0.0, False, False),
        # In a parallel projection the direction counts, wherever the camera is.
        (-2.0, 0.1, False, True),
        (2.0, -0.1, True, False),
    ],
)
def test_the_side_of_the_camera_is_hidden(
    position_m: float, toward_viewer: float, before: bool, expected: bool
) -> None:
    assert section_keeps_low(position_m, toward_viewer, (0.0, 1.0), before=before) is expected


def test_the_directions_that_the_camera_sees() -> None:
    bounds = [(0.0, 1.0)] * 3
    toward = (-1.0, 0.0, 0.5)
    assert visible_directions((2.0, 0.5, -1.0), toward, bounds, parallel=False) == 0b010010
    assert visible_directions((2.0, 0.5, -1.0), toward, bounds, parallel=True) == 0b100001
    # Inside the box no side of it is seen, and the direction decides.
    assert visible_directions((0.5, 0.5, 0.5), toward, bounds, parallel=False) == 0b100001


def test_the_outline_of_a_box_and_of_steps() -> None:
    def edges(solid: NDArray[np.bool_], visible: int) -> set[frozenset[tuple[float, ...]]]:
        ends = SolidEdges(SolidFaces(solid, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))).outline_m(visible)
        return {frozenset(map(tuple, pair)) for pair in ends.reshape(-1, 2, 3).tolist()}

    from_above = 0b101010
    box = edges(np.ones((2, 1, 1), dtype=bool), from_above)
    # The contour of a box seen from a corner: 6 of its 12 edges, 2 of them two voxels long.
    assert len(box) == 8
    corners = {corner for edge in box for corner in edge}
    assert (2.0, 1.0, 1.0) not in corners  # the near corner
    assert (0.0, 0.0, 0.0) not in corners  # the far corner

    steps = np.zeros((3, 3, 1), dtype=bool)
    steps[0, :], steps[1, :2], steps[2, 0] = True, True, True
    # The edges of the steps that look to the camera are inside the contour, so none is drawn.
    shown = edges(steps, from_above)
    assert frozenset({(2.0, 2.0, 0.0), (2.0, 2.0, 1.0)}) not in shown
    assert frozenset({(3.0, 0.0, 0.0), (3.0, 0.0, 1.0)}) in shown


def test_the_module_needs_no_qt() -> None:
    code = (
        "import sys, mrfoundry.app.voxel_section;"
        "assert not [name for name in sys.modules if name.startswith(('PySide6', 'vtk'))]"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
