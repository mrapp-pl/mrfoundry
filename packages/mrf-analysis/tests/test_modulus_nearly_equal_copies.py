"""Bodies drawn more than once, less than about a micrometer apart, cool once (issue #2684)."""

import itertools
import math

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.modulus import casting_modulus
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

SIZE_M = (0.06, 0.05, 0.03)
AREA_M2 = 2 * (0.06 * 0.05 + 0.05 * 0.03 + 0.03 * 0.06)
DIAGONAL_M = float(np.linalg.norm(SIZE_M))
OFFSET_M = 1e-6 * DIAGONAL_M
"""Offset of the material test for these models."""

AREA_RTOL = 2e-5
"""Above the shifts of these tests over the size of the box. A numerical tolerance, not a physical
constant."""


TILT_RTOL = 5e-3
"""Error at the lines where tilted copies cross, which the samples find to their own size. A
numerical tolerance, not a physical constant."""

TURN = trimesh.transformations.rotation_matrix(0.7, (1, 2, 3))  # type: ignore[no-untyped-call]


def _joined(solids: list[trimesh.Trimesh]) -> SurfaceMesh:
    offsets = np.cumsum([0] + [len(solid.vertices) for solid in solids[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([solid.vertices for solid in solids]),
        np.concatenate([solid.faces + n for solid, n in zip(solids, offsets, strict=True)]),
        merge_vertices=False,
    )


def _boxes(shifts_m: list[np.ndarray], turned: bool = False) -> SurfaceMesh:
    solids = []
    for shift in shifts_m:
        solid = trimesh.creation.box(SIZE_M)
        solid.apply_translation(shift)
        if turned:
            solid.apply_transform(TURN)
        solids.append(solid)
    return _joined(solids)


def _area_m2(mesh: SurfaceMesh) -> float:
    grid = generate_voxel_grid(mesh, 0.005, thinnest_wall_m=0.03).grid
    return casting_modulus(grid, mesh).cooling_area_m2


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("sign", [1.0, -1.0])
@pytest.mark.parametrize("step", [0.0, 0.3, 0.5, 0.7, 0.999, 1.0, 1.0005, 1.002, 1.5, 4.0])
def test_a_copy_at_any_distance_does_not_cool(step: float, sign: float, turned: bool) -> None:
    shift = sign * step * OFFSET_M * np.array([1.0, 0.5, 0.3])
    area_m2 = _area_m2(_boxes([np.zeros(3), shift], turned))
    assert area_m2 == pytest.approx(AREA_M2, rel=AREA_RTOL)


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
@pytest.mark.parametrize("step", [0.3, 0.7])
def test_copies_in_a_row_do_not_cancel_each_other(step: float, order: tuple[int, ...]) -> None:
    # Each is next to another one, and the first is inside the last.
    shifts = [k * step * OFFSET_M * np.ones(3) for k in order]
    assert _area_m2(_boxes(shifts)) == pytest.approx(AREA_M2, rel=AREA_RTOL)


def test_many_copies_in_a_row_do_not_cancel_each_other() -> None:
    shifts = [k * 0.45 * OFFSET_M * np.ones(3) for k in range(6)]
    assert _area_m2(_boxes(shifts)) == pytest.approx(AREA_M2, rel=AREA_RTOL)


@pytest.mark.parametrize("step", [0.0, 0.3, 0.7, 1.0])
def test_a_void_drawn_twice_cools_once(step: float) -> None:
    block = trimesh.creation.box((0.12, 0.11, 0.09))
    voids = []
    for shift in (0.0, step * 1e-6 * float(np.linalg.norm(block.extents))):
        void = trimesh.creation.box(SIZE_M)
        void.apply_translation((shift, shift, shift))
        void.invert()
        voids.append(void)
    area_m2 = _area_m2(_joined([block, *voids]))
    assert area_m2 == pytest.approx(block.area + AREA_M2, rel=AREA_RTOL)


@pytest.mark.parametrize("step", [-1.5, -0.7, 0.0, 0.7, 1.5])
def test_a_riser_nearly_flush_with_the_casting(step: float) -> None:
    # The sides of the riser lie a little inside or outside those of the casting.
    low = trimesh.creation.box(bounds=[(0.0, 0.0, 0.0), (0.1, 0.1, 0.1)])
    out = step * 1e-6 * float(np.linalg.norm((0.1, 0.1, 0.15)))
    riser = trimesh.creation.box(bounds=[(-out, -out, 0.05), (0.1 + out, 0.1 + out, 0.15)])
    assert _area_m2(_joined([low, riser])) == pytest.approx(0.08, rel=AREA_RTOL)


@pytest.mark.parametrize("angle", [1e-6, 3e-6, 5.6e-6, 1e-5, 3e-5])
def test_a_copy_tilted_by_a_hair_does_not_cool(angle: float) -> None:
    # The distance of the copies crosses the offset of the material test within one face.
    axis = np.array([1.0, 2.0, 3.0]) / math.sqrt(14.0)
    copy = trimesh.creation.box(SIZE_M)
    copy.vertices += angle * np.cross(axis, copy.vertices)
    for solids in ([trimesh.creation.box(SIZE_M), copy], [copy, trimesh.creation.box(SIZE_M)]):
        assert _area_m2(_joined(solids)) == pytest.approx(AREA_M2, rel=TILT_RTOL)


def test_several_tilted_copies_cool_once() -> None:
    rng = np.random.default_rng(2684)
    for count in (2, 3, 4):
        for _ in range(8):
            solids = [trimesh.creation.box(SIZE_M) for _ in range(count)]
            for solid in solids:
                turn, shift = rng.normal(scale=5e-6, size=3), rng.normal(size=3) * OFFSET_M
                solid.vertices += np.cross(turn, solid.vertices) + shift
            assert _area_m2(_joined(solids)) == pytest.approx(AREA_M2, rel=TILT_RTOL)
