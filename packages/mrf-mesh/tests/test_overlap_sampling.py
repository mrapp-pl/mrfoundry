"""Volume of bodies whose surfaces pass through the same voxel (issue #1070), exact in the tests."""

from __future__ import annotations

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid, overlap_sampling
from mrfoundry.mesh.volume_attribution import VolumeAttribution, attribute_volume

Corner = tuple[float, float, float]
Box = tuple[Corner, Corner]

ERROR = 1e-3
"""Largest error of a volume in these tests, as a share of it. The voxel count that was used
before is up to 13 % off, the lower bound of the volume fractions up to 2 %."""

LARGEST_ESTIMATE = 1e-3
"""Largest estimated error of the models below, so that none of them has a warning."""


def _joined(*parts: tuple[NDArray[np.float64], NDArray[np.int64]]) -> SurfaceMesh:
    first = np.cumsum([0, *(len(vertices) for vertices, _ in parts[:-1])])
    return SurfaceMesh.from_arrays(
        np.concatenate([vertices for vertices, _ in parts]),
        np.concatenate([faces + start for (_, faces), start in zip(parts, first, strict=True)]),
        merge_vertices=False,
    )


def _box(box: Box) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    cube = t0.cube(1.0).mesh
    low, high = (np.asarray(corner) / 1e3 for corner in box)
    unit = cube.vertices_m - cube.bounds_m[0]
    return low + unit * (high - low), cube.faces.astype(np.int64)


def _prism(
    radius_mm: float, low_mm: Corner, height_mm: float, sides: int = 48
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """A round riser as the prism of a tessellated cylinder."""
    angle = 2.0 * np.pi * np.arange(sides) / sides
    ring = np.stack([radius_mm * np.cos(angle), radius_mm * np.sin(angle)], axis=1)
    bottom = np.column_stack([ring, np.zeros(sides)])
    top = np.column_stack([ring, np.full(sides, height_mm)])
    vertices = np.concatenate([bottom, top, [(0, 0, 0), (0, 0, height_mm)]]) + low_mm
    a = np.arange(sides)
    b = (a + 1) % sides
    faces = np.concatenate(
        [
            np.stack([a, b, b + sides], axis=1),
            np.stack([a, b + sides, a + sides], axis=1),
            np.stack([b, a, np.full(sides, 2 * sides)], axis=1),
            np.stack([a + sides, b + sides, np.full(sides, 2 * sides + 1)], axis=1),
        ]
    )
    return vertices / 1e3, faces


def _prism_mm3(radius_mm: float, height_mm: float, sides: int = 48) -> float:
    return 0.5 * sides * radius_mm**2 * math.sin(2.0 * math.pi / sides) * height_mm


def _rotation(seed: int) -> NDArray[np.float64]:
    q, r = np.linalg.qr(np.random.default_rng(seed).normal(size=(3, 3)))
    q = q * np.sign(np.diag(r))
    if np.linalg.det(q) < 0.0:
        q[:, 0] *= -1.0
    rotation: NDArray[np.float64] = q
    return rotation


def _turned(mesh: SurfaceMesh, seed: int | None) -> SurfaceMesh:
    """In a random orientation with the single precision of an STL file; as it is without seed."""
    if seed is None:
        return mesh
    vertices = (mesh.vertices_m @ _rotation(seed).T).astype(np.float32).astype(np.float64)
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


PLATE: Box = ((0, 0, 0), (100, 80, 30))
MODELS_MM3 = {
    "box_riser_10_mm_into_a_plate": (
        _joined(_box(PLATE), _box(((30, 20, 20), (70, 55, 90)))),
        240_000 + 40 * 35 * 60,
    ),
    "box_riser_a_hair_into_a_plate": (
        _joined(_box(PLATE), _box(((30, 20, 29.9), (70, 55, 90)))),
        240_000 + 40 * 35 * 60,
    ),
    "box_riser_on_a_plate": (
        _joined(_box(PLATE), _box(((30, 20, 30), (70, 55, 90)))),
        240_000 + 40 * 35 * 60,
    ),
    "round_riser_12_mm_into_a_plate": (
        _joined(_box(PLATE), _prism(18, (50, 40, 18), 72)),
        240_000 + _prism_mm3(18, 60),
    ),
    "crossing_bars": (
        _joined(_box(((-90, 0, 0), (90, 24, 30))), _box(((0, -90, 5), (28, 90, 41)))),
        180 * 24 * 30 + 28 * 180 * 36 - 28 * 24 * 25,
    ),
    "two_bars_with_flush_sides": (
        _joined(_box(((0, 0, 0), (80, 40, 30))), _box(((50, 0, 0), (130, 40, 30)))),
        130 * 40 * 30,
    ),
    # Within 5 mm along the bar all three bodies are cut in the same voxels.
    "three_bars_in_one_voxel": (
        _joined(
            _box(((0, 0, 0), (60, 40, 30))),
            _box(((58, 0, 0), (64, 40, 30))),
            _box(((59, 0, 0), (130, 40, 30))),
        ),
        130 * 40 * 30,
    ),
    "three_walls_around_a_corner": (
        _joined(
            _box(((0, 0, 0), (15, 80, 80))),
            _box(((-2, -2, 1), (80, 12, 79))),
            _box(((-4, -4, -4), (76, 77, 9))),
        ),
        # Inclusion and exclusion.
        15 * 80 * 80
        + 82 * 14 * 78
        + 80 * 81 * 13
        - 15 * 12 * 78
        - 15 * 77 * 9
        - 78 * 14 * 8
        + 15 * 12 * 8,
    ),
}
"""Overlapping bodies with the volume of their union."""


def _attributed(
    mesh: SurfaceMesh, spacing_mm: float = 3.7
) -> tuple[VolumeAttribution, float, float]:
    grid = generate_voxel_grid(mesh, spacing_mm / 1e3).grid
    volumes = attribute_volume(grid, grid.mask, mesh)
    assert volumes.fallback is None
    volume_m3 = volumes.attributed_volume_m3 + volumes.unattributed_cells * volumes.cell_volume_m3
    return volumes, volume_m3, volumes.region_uncertain_share(1)


@pytest.mark.parametrize("seed", [None, 11, 12, 13], ids=lambda s: f"turn={s}")
@pytest.mark.parametrize("name", MODELS_MM3)
def test_the_volume_is_that_of_the_union(name: str, seed: int | None) -> None:
    mesh, volume_mm3 = MODELS_MM3[name]
    _, volume_m3, error = _attributed(_turned(mesh, seed))
    assert volume_m3 == pytest.approx(volume_mm3 * 1e-9, rel=ERROR)
    # The estimated error covers the real one, up to rounding.
    assert abs(volume_m3 / (volume_mm3 * 1e-9) - 1.0) <= error + 1e-6
    assert error <= LARGEST_ESTIMATE


@pytest.mark.parametrize("spacing_mm", [10.0, 13.0, 20.0])
@pytest.mark.parametrize("offset", [(1.0, 1.0, 1.0), (1.5, 0.9, 1.1), (-0.4, 0.3, 1.7)])
def test_a_block_and_its_shifted_copy_on_a_coarse_grid(offset: Corner, spacing_mm: float) -> None:
    # Along the axes, every edge of the block has the same thin slivers in all its voxels, so an
    # error of the same sign in each adds up: the volume was 0.16 % too small, with an estimate of
    # 0.08 % and no warning.
    size = (100.0, 90.0, 40.0)
    copy = tuple(a + b for a, b in zip(size, offset, strict=True))
    mesh = _joined(_box(((0, 0, 0), size)), _box((offset, (copy[0], copy[1], copy[2]))))
    common = math.prod(a - abs(b) for a, b in zip(size, offset, strict=True))
    volume_mm3 = 2 * math.prod(size) - common
    _, volume_m3, error = _attributed(mesh, spacing_mm)
    off = abs(volume_m3 / (volume_mm3 * 1e-9) - 1.0)
    assert off <= error
    assert off <= 2e-3


@pytest.mark.parametrize("name", ["box_riser_on_a_plate", "two_bars_with_flush_sides"])
def test_coinciding_faces_are_exact(name: str) -> None:
    # Along the axes, where no rounding pulls the faces apart.
    mesh, volume_mm3 = MODELS_MM3[name]
    _, volume_m3, error = _attributed(mesh)
    assert volume_m3 == pytest.approx(volume_mm3 * 1e-9, rel=1e-9)
    assert error <= 1e-9


@pytest.mark.parametrize("seed", [None, 21, 22], ids=lambda s: f"turn={s}")
def test_the_volumes_of_single_regions(seed: int | None) -> None:
    # Two plates with a sunk riser each, 40 mm apart, so the regions have an exact volume.
    mesh = _turned(
        _joined(
            _box(PLATE),
            _box(((30, 20, 20), (70, 55, 90))),
            _box(((140, 0, 0), (220, 80, 25))),
            _box(((160, 30, 24.9), (190, 60, 70))),
        ),
        seed,
    )
    grid = generate_voxel_grid(mesh, 0.0037).grid
    centers = [
        grid.origin_m[axis] + (np.arange(grid.shape[axis]) + 0.5) * grid.spacing_m[axis]
        for axis in range(3)
    ]
    points = np.stack(np.meshgrid(*centers, indexing="ij"), axis=-1)
    x_m = points[..., 0] if seed is None else points @ _rotation(seed)[:, 0]
    volumes = attribute_volume(grid, np.where(grid.mask, 1 + (x_m > 0.12), 0), mesh)
    for region, volume_mm3 in ((1, 240_000 + 40 * 35 * 60), (2, 160_000 + 30 * 30 * 45)):
        volume_m3 = volumes.region_volume_m3(region)
        assert volume_m3 == pytest.approx(volume_mm3 * 1e-9, rel=ERROR)
        # The two castings are taken one by one, and the estimates of both have to be kept.
        error = volumes.region_uncertain_share(region)
        assert error > 0.0
        assert abs(volume_m3 / (volume_mm3 * 1e-9) - 1.0) <= error + 1e-6


def test_the_order_of_the_triangles_and_the_size_of_the_blocks_do_not_matter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mesh = _turned(MODELS_MM3["round_riser_12_mm_into_a_plate"][0], 5)
    _, volume_m3, error = _attributed(mesh)
    assert _attributed(mesh)[1:] == (volume_m3, error)
    shuffled = SurfaceMesh.from_arrays(
        mesh.vertices_m,
        np.random.default_rng(1).permutation(mesh.faces, axis=0),
        merge_vertices=False,
    )
    monkeypatch.setattr(overlap_sampling, "_BLOCK_VOXELS", 100)
    monkeypatch.setattr(overlap_sampling, "_BLOCK_LINES", 77 * 256)
    _, again_m3, again = _attributed(shuffled)
    assert again_m3 == pytest.approx(volume_m3, rel=1e-9)
    assert again == pytest.approx(error, rel=1e-6)


def test_a_void_next_to_overlapping_bodies_stays_empty() -> None:
    # The void of the plate ends 1 mm below the riser that reaches into the plate.
    void_vertices, void_faces = _box(((35, 25, 5), (65, 50, 19)))
    mesh = _joined(
        _box(PLATE), (void_vertices, void_faces[:, ::-1]), _box(((30, 20, 20), (70, 55, 90)))
    )
    volume_mm3 = 240_000 + 40 * 35 * 60 - 30 * 25 * 14
    for seed in (None, 3):
        _, volume_m3, _ = _attributed(_turned(mesh, seed))
        assert volume_m3 == pytest.approx(volume_mm3 * 1e-9, rel=ERROR)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_void_in_the_voxels_of_two_bodies(seed: int) -> None:
    # The riser starts 0.5 mm above the void of the plate and reaches 0.5 mm over its sides, so on
    # this grid the void lies in voxels that both bodies cut. With the rule for voxels without a
    # void the volume is 0.12 to 0.17 % too small.
    void_vertices, void_faces = _box(((5, 5, 5), (75, 60, 25)))
    mesh = _joined(
        _box(((0, 0, 0), (80, 65, 30))),
        (void_vertices, void_faces[:, ::-1]),
        _box(((4.5, 4.5, 25.5), (75.5, 60.5, 60))),
    )
    volume_mm3 = 80 * 65 * 30 + 71 * 56 * 30 - 70 * 55 * 20
    _, volume_m3, error = _attributed(_turned(mesh, seed), 6.0)
    assert volume_m3 == pytest.approx(volume_mm3 * 1e-9, rel=ERROR)
    assert abs(volume_m3 / (volume_mm3 * 1e-9) - 1.0) <= error
