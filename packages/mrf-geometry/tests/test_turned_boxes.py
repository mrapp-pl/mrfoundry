"""Tests of the boxes in a frame along a turned part (fictitious solids only)."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.geometry import shells
from mrfoundry.geometry.shells import _box_pair_cost
from mrfoundry.geometry.turned_boxes import near_pairs_of_one_shell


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
        for rows, others in near_pairs_of_one_shell(*_arrays(mesh), distance_m)[1]
        for a, b in zip(rows, others, strict=True)
    }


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


def test_triangles_without_area_or_without_a_second_direction_have_their_pairs() -> None:
    rng = np.random.default_rng(3)
    flat = rng.uniform(size=(20, 3, 3))
    flat[:, :, 2] = 0.25  # all in one plane: there is no normal across the first
    points = np.repeat(flat[:, :1], 3, axis=1)
    for triangles, normals in (
        (flat, np.tile([0.0, 0.0, 1.0], (20, 1))),
        (points, np.zeros((20, 3))),
    ):
        low, high = triangles.min(axis=1), triangles.max(axis=1)
        meet = np.all((low[:, None] <= high[None]) & (low[None] <= high[:, None]), axis=2)
        _, chunks = near_pairs_of_one_shell(triangles, normals, 0.0)
        found = np.zeros((20, 20), dtype=bool)
        for rows, others in chunks:
            found[rows, others] = True
        np.testing.assert_array_equal(found, meet)


def test_a_fan_of_triangles_is_not_searched_in_a_frame_where_it_fills_the_grid() -> None:
    # Issue #2711: in the turned frame the ends are flat and the walls narrow, so that every cell
    # across the ends holds most of the fan: 13 times as many boxes to compare as along the axes.
    turn, _ = np.linalg.qr(np.random.default_rng(1).normal(size=(3, 3)))
    cylinder = trimesh.creation.cylinder(radius=0.03, height=0.05, sections=250)
    cylinder.vertices = cylinder.vertices @ turn.T
    triangles, normals = _arrays(cylinder)
    cost, chunks = near_pairs_of_one_shell(triangles, normals, 1e-7)
    along_axes = np.stack([triangles.min(axis=1), triangles.max(axis=1)], axis=1)
    assert cost <= _box_pair_cost(along_axes, along_axes, 1e-7)
    assert sum(len(rows) for rows, _ in chunks) <= cost


def test_the_second_triangle_of_a_pair_stands_for_the_points_given_with_it() -> None:
    triangle = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    triangles = np.array([triangle, triangle + np.array([5.0, 0.0, 0.0])])
    normals = np.tile([0.0, 0.0, 1.0], (2, 1))
    reach = triangles.copy()
    reach[0, 1, 0] = 5.5
    _, chunks = near_pairs_of_one_shell(triangles, normals, 1e-3, reach)
    pairs = {(int(a), int(b)) for rows, others in chunks for a, b in zip(rows, others, strict=True)}
    assert pairs == {(0, 0), (1, 1), (1, 0)}


@pytest.mark.parametrize("sections", [200, 1200])
def test_the_estimate_of_the_work_is_near_the_count(
    sections: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only a sample of the boxes is counted: for a fan as good as for a bar, whatever its size.
    cylinder = trimesh.creation.cylinder(radius=0.03, height=0.05, sections=sections)
    turn, _ = np.linalg.qr(np.random.default_rng(1).normal(size=(3, 3)))
    cylinder.vertices = cylinder.vertices @ turn.T
    triangles, _ = _arrays(cylinder)
    boxes = np.stack([triangles.min(axis=1), triangles.max(axis=1)], axis=1)
    estimates = []
    for entries in (20_000, 10**9):
        monkeypatch.setattr(shells, "_COST_ENTRIES", entries)
        estimates.append(_box_pair_cost(boxes, boxes, 1e-7))
    assert estimates[0] == pytest.approx(estimates[1], rel=0.3)
