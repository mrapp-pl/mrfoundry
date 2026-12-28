"""Tests of the boxes in a frame along a turned part (fictitious solids only)."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.geometry.turned_boxes import near_pairs_of_one_shell, turned_boxes


def _bar(angle_seed: int | None, rings: int = 60) -> trimesh.Trimesh:
    """A square bar of many narrow rings, turned against the axes with a seed."""
    corners = np.array([(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)]) * 0.01
    vertices = np.array([(0.001 * k, y, z) for k in range(rings) for y, z in corners])
    faces = [(0, 2, 1), (0, 3, 2)]
    for k in range(rings - 1):
        for j in range(4):
            a, b = 4 * k + j, 4 * k + (j + 1) % 4
            faces += [(a, b, b + 4), (a, b + 4, a + 4)]
    last = 4 * (rings - 1)
    faces += [(last, last + 1, last + 2), (last, last + 2, last + 3)]
    mesh = trimesh.Trimesh(vertices, faces, process=False)
    if angle_seed is not None:
        q, _ = np.linalg.qr(np.random.default_rng(angle_seed).normal(size=(3, 3)))
        mesh.vertices = mesh.vertices @ q.T
    return mesh


def _arrays(mesh: trimesh.Trimesh) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    triangles = np.asarray(mesh.triangles, dtype=np.float64)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    return triangles, normals / np.linalg.norm(normals, axis=1)[:, None]


def _pairs(mesh: trimesh.Trimesh, distance_m: float) -> set[tuple[int, int]]:
    return {
        (int(a), int(b))
        for rows, others in near_pairs_of_one_shell(*_arrays(mesh), distance_m)
        for a, b in zip(rows, others, strict=True)
    }


def test_a_part_along_the_axes_keeps_its_boxes() -> None:
    triangles, normals = _arrays(_bar(None))
    boxes = turned_boxes(triangles, normals)
    sizes = np.sort(boxes[:, 1] - boxes[:, 0], axis=1)
    expected = np.sort(np.ptp(triangles, axis=1), axis=1)
    np.testing.assert_allclose(sizes, expected, atol=1e-15)


@pytest.mark.parametrize("seed", range(5))
def test_a_turned_part_has_about_as_few_pairs_as_one_along_the_axes(seed: int) -> None:
    straight, turned = (len(_pairs(_bar(s), 1e-7)) for s in (None, seed))
    assert turned < 1.5 * straight


@pytest.mark.parametrize("seed", range(5))
def test_every_pair_of_triangles_that_touch_is_found(seed: int) -> None:
    mesh = _bar(seed) if seed < 3 else trimesh.creation.icosphere(subdivisions=2, radius=0.05)
    pairs = _pairs(mesh, 1e-9)
    faces = np.asarray(mesh.faces)
    touching = {
        (a, b)
        for a in range(len(faces))
        for b in np.flatnonzero(np.isin(faces, faces[a]).any(axis=1)).tolist()
    }
    assert touching <= pairs


def test_triangles_without_area_or_without_a_second_direction_keep_their_boxes() -> None:
    rng = np.random.default_rng(3)
    flat = rng.uniform(size=(20, 3, 3))
    flat[:, :, 2] = 0.25  # all in one plane: there is no normal across the first
    for triangles, normals in (
        (flat, np.tile([0.0, 0.0, 1.0], (20, 1))),
        (np.repeat(flat[:, :1], 3, axis=1), np.zeros((20, 3))),
    ):
        boxes = turned_boxes(triangles, normals)
        np.testing.assert_array_equal(boxes[:, 0], triangles.min(axis=1))
        np.testing.assert_array_equal(boxes[:, 1], triangles.max(axis=1))
