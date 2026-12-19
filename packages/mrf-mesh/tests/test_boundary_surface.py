"""Tests of the voxel boundary surface: the exposed faces of the inside voxels (issue #1146)."""

from collections import Counter
from itertools import product

import numpy as np
import pytest
from numpy.typing import ArrayLike, NDArray

from mrfoundry.mesh import FaceDirection, VoxelBoundarySurface, voxel_boundary_surface

UNIT = (1.0, 1.0, 1.0)
ZERO = (0.0, 0.0, 0.0)


def _directed_edges(triangles: NDArray[np.int64]) -> Counter[tuple[int, int]]:
    edges: Counter[tuple[int, int]] = Counter()
    for a, b, c in triangles.tolist():
        edges.update([(a, b), (b, c), (c, a)])
    return edges


def _assert_watertight(surface: VoxelBoundarySurface) -> None:
    """Every directed edge is matched by its reverse, so the surface is closed and oriented.

    The count of an edge and of its reverse must be equal (two voxels that touch only along
    an edge give an edge of four triangles), and no triangle is degenerate.
    """
    edges = _directed_edges(surface.triangles)
    for (a, b), count in edges.items():
        assert a != b
        assert edges[(b, a)] == count, f"edge {(a, b)} is open"


def _euler_characteristic(surface: VoxelBoundarySurface) -> int:
    undirected = {tuple(sorted(edge)) for edge in _directed_edges(surface.triangles)}
    return surface.vertex_count - len(undirected) + surface.triangle_count


def _enclosed_volume_m3(surface: VoxelBoundarySurface) -> float:
    """Signed volume by the divergence theorem; positive when the triangles face outward."""
    corners = surface.vertices_m[surface.triangles]
    return (
        float(np.einsum("ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])).sum())
        / 6.0
    )


def _brute_force_faces(mask: NDArray[np.bool_]) -> set[tuple[int, int, int, int]]:
    """Exposed faces as (i, j, k, direction), found voxel by voxel."""
    offsets = {
        FaceDirection.MINUS_X: (-1, 0, 0),
        FaceDirection.PLUS_X: (1, 0, 0),
        FaceDirection.MINUS_Y: (0, -1, 0),
        FaceDirection.PLUS_Y: (0, 1, 0),
        FaceDirection.MINUS_Z: (0, 0, -1),
        FaceDirection.PLUS_Z: (0, 0, 1),
    }
    faces = set()
    for i, j, k in zip(*np.nonzero(mask), strict=True):
        for direction, (di, dj, dk) in offsets.items():
            n = (int(i) + di, int(j) + dj, int(k) + dk)
            inside_grid = all(0 <= n[a] < mask.shape[a] for a in range(3))
            if not (inside_grid and mask[n]):
                faces.add((int(i), int(j), int(k), int(direction)))
    return faces


def _surface_faces(surface: VoxelBoundarySurface) -> set[tuple[int, int, int, int]]:
    pairs: Counter[tuple[int, int, int, int]] = Counter(
        (int(i), int(j), int(k), int(d))
        for (i, j, k), d in zip(
            surface.triangle_voxels.tolist(), surface.triangle_directions.tolist(), strict=True
        )
    )
    assert set(pairs.values()) == {2}, "each face is split into exactly two triangles"
    return set(pairs)


def test_single_voxel() -> None:
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    surface = voxel_boundary_surface(mask, ZERO, UNIT)

    assert surface.vertex_count == 8
    assert surface.triangle_count == 12
    assert surface.face_count == 6
    np.testing.assert_array_equal(surface.vertices_m.min(axis=0), [1.0, 1.0, 1.0])
    np.testing.assert_array_equal(surface.vertices_m.max(axis=0), [2.0, 2.0, 2.0])
    assert (surface.triangle_voxels == [1, 1, 1]).all()
    assert sorted(Counter(surface.triangle_directions.tolist()).items()) == [
        (int(d), 2) for d in FaceDirection
    ]
    _assert_watertight(surface)
    assert _euler_characteristic(surface) == 2
    assert _enclosed_volume_m3(surface) == pytest.approx(1.0)


def test_block_2x2x2() -> None:
    mask = np.zeros((4, 4, 4), dtype=bool)
    mask[1:3, 1:3, 1:3] = True
    surface = voxel_boundary_surface(mask, ZERO, UNIT)

    # 4 faces on each of the 6 sides; the 3 x 3 x 3 lattice points less the hidden center.
    assert surface.face_count == 24
    assert surface.triangle_count == 48
    assert surface.vertex_count == 26
    _assert_watertight(surface)
    assert _euler_characteristic(surface) == 2
    assert _enclosed_volume_m3(surface) == pytest.approx(8.0)


def test_mask_with_a_cavity() -> None:
    mask = np.ones((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = False
    surface = voxel_boundary_surface(mask, ZERO, UNIT)

    # 9 faces on each outer side plus the 6 faces of the closed cavity.
    assert surface.face_count == 6 * 9 + 6
    _assert_watertight(surface)
    assert _euler_characteristic(surface) == 4  # two spheres
    assert _enclosed_volume_m3(surface) == pytest.approx(26.0)


def test_mask_with_a_through_hole() -> None:
    mask = np.ones((3, 3, 1), dtype=bool)
    mask[1, 1, 0] = False  # a ring of eight voxels
    surface = voxel_boundary_surface(mask, ZERO, UNIT)

    assert surface.face_count == 8 * 6 - 2 * 8
    _assert_watertight(surface)
    assert _euler_characteristic(surface) == 0  # a torus
    assert _enclosed_volume_m3(surface) == pytest.approx(8.0)


def test_mask_touching_the_grid_border() -> None:
    mask = np.ones((2, 3, 4), dtype=bool)
    origin = (0.25, -0.5, 1.0)
    surface = voxel_boundary_surface(mask, origin, UNIT)

    assert surface.face_count == 2 * (2 * 3 + 3 * 4 + 2 * 4)
    _assert_watertight(surface)
    assert _enclosed_volume_m3(surface) == pytest.approx(24.0)

    # The same solid inside a padded grid gives the same faces at the same places.
    padded = np.pad(mask, 1)
    padded_origin = tuple(o - 1.0 for o in origin)
    reference = voxel_boundary_surface(padded, padded_origin, UNIT)
    np.testing.assert_allclose(surface.vertices_m, reference.vertices_m, rtol=0, atol=1e-12)
    np.testing.assert_array_equal(surface.triangles, reference.triangles)
    np.testing.assert_array_equal(surface.triangle_voxels + 1, reference.triangle_voxels)
    np.testing.assert_array_equal(surface.triangle_directions, reference.triangle_directions)


def test_anisotropic_spacing() -> None:
    mask = np.ones((1, 1, 1), dtype=bool)
    origin = (0.1, -0.2, 0.3)
    spacing = (0.001, 0.002, 0.003)
    surface = voxel_boundary_surface(mask, origin, spacing)

    np.testing.assert_allclose(surface.vertices_m.min(axis=0), origin)
    np.testing.assert_allclose(surface.vertices_m.max(axis=0), np.add(origin, spacing))
    corners = surface.vertices_m[surface.triangles]
    cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    area = 0.5 * np.linalg.norm(cross, axis=1).sum()
    dx, dy, dz = spacing
    assert area == pytest.approx(2 * (dx * dy + dy * dz + dz * dx))
    assert _enclosed_volume_m3(surface) == pytest.approx(dx * dy * dz)
    # Every triangle faces along its face direction.
    normals = cross / np.linalg.norm(cross, axis=1, keepdims=True)
    expected = np.array([FaceDirection(d).normal for d in surface.triangle_directions])
    np.testing.assert_allclose(normals, expected, atol=1e-12)


@pytest.mark.parametrize("seed", range(5))
def test_random_masks_match_brute_force(seed: int) -> None:
    rng = np.random.default_rng(seed)
    shape = tuple(int(n) for n in rng.integers(1, 7, size=3))
    mask = rng.random(shape) < 0.5
    spacing = (0.002, 0.003, 0.005)
    origin = (-0.01, 0.02, 0.0)
    surface = voxel_boundary_surface(mask, origin, spacing)

    expected = _brute_force_faces(mask)
    assert surface.face_count == len(expected)
    assert _surface_faces(surface) == expected
    _assert_watertight(surface)
    voxel_volume = float(np.prod(spacing))
    assert _enclosed_volume_m3(surface) == pytest.approx(np.count_nonzero(mask) * voxel_volume)

    # Each triangle lies on the named face of its voxel.
    centroids = surface.vertices_m[surface.triangles].mean(axis=1)
    lower = np.asarray(origin) + surface.triangle_voxels * np.asarray(spacing)
    upper = lower + np.asarray(spacing)
    normals = np.array([FaceDirection(d).normal for d in surface.triangle_directions])
    plane = np.where(normals > 0, upper, lower)
    on_axis = normals != 0
    np.testing.assert_allclose(centroids[on_axis], plane[on_axis], atol=1e-12)
    assert ((centroids >= lower - 1e-12) & (centroids <= upper + 1e-12)).all()
    # Only vertices that are used are returned.
    assert np.array_equal(np.unique(surface.triangles), np.arange(surface.vertex_count))


def test_edge_and_corner_contacts_stay_watertight() -> None:
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[0, 0, 0] = mask[1, 1, 0] = mask[2, 2, 1] = True  # edge contact, corner contact
    surface = voxel_boundary_surface(mask, ZERO, UNIT)
    assert surface.face_count == 18
    _assert_watertight(surface)
    assert _enclosed_volume_m3(surface) == pytest.approx(3.0)


def test_output_is_deterministic() -> None:
    rng = np.random.default_rng(7)
    mask = rng.random((5, 4, 6)) < 0.4
    first = voxel_boundary_surface(mask, ZERO, (0.1, 0.2, 0.3))
    second = voxel_boundary_surface(np.asfortranarray(mask), ZERO, (0.1, 0.2, 0.3))
    for name in ("vertices_m", "triangles", "triangle_voxels", "triangle_directions"):
        np.testing.assert_array_equal(getattr(first, name), getattr(second, name))
    # Triangles are grouped by voxel in C order, then by face direction.
    flat_voxels = np.ravel_multi_index(tuple(first.triangle_voxels.T), mask.shape)
    order = np.lexsort((first.triangle_directions, flat_voxels))
    np.testing.assert_array_equal(order, np.arange(first.triangle_count))


@pytest.mark.parametrize("shape", [(3, 3, 3), (0, 2, 2)])
def test_empty_mask_gives_an_empty_surface(shape: tuple[int, int, int]) -> None:
    surface = voxel_boundary_surface(np.zeros(shape, dtype=bool), ZERO, UNIT)
    assert surface.vertices_m.shape == (0, 3)
    assert surface.triangles.shape == (0, 3)
    assert surface.triangle_voxels.shape == (0, 3)
    assert surface.triangle_directions.shape == (0,)
    assert surface.face_count == 0


def test_output_arrays_are_read_only_and_typed() -> None:
    surface = voxel_boundary_surface(np.ones((1, 1, 1), dtype=bool), ZERO, UNIT)
    assert surface.vertices_m.dtype == np.float64
    assert surface.triangles.dtype == np.int64
    assert surface.triangle_voxels.dtype == np.int64
    assert surface.triangle_directions.dtype == np.int8
    for array in (
        surface.vertices_m,
        surface.triangles,
        surface.triangle_voxels,
        surface.triangle_directions,
    ):
        with pytest.raises(ValueError, match="read-only"):
            array[0] = 0


def test_face_direction_normals() -> None:
    normals = {d: d.normal for d in FaceDirection}
    for d, normal in normals.items():
        assert sum(abs(c) for c in normal) == 1
        assert normal[d.axis] == d.sign
    assert len(set(normals.values())) == 6


@pytest.mark.parametrize(
    ("mask", "origin", "spacing", "match"),
    [
        (np.ones((2, 2), dtype=bool), ZERO, UNIT, "3-D"),
        (np.ones((1, 1, 1), dtype=bool), ZERO, (1.0, 0.0, 1.0), "positive"),
        (np.ones((1, 1, 1), dtype=bool), ZERO, (1.0, -1.0, 1.0), "positive"),
        (np.ones((1, 1, 1), dtype=bool), ZERO, (1.0, float("inf"), 1.0), "finite"),
        (np.ones((1, 1, 1), dtype=bool), (0.0, float("nan"), 0.0), UNIT, "finite"),
    ],
)
def test_invalid_input_is_refused(
    mask: NDArray[np.bool_],
    origin: tuple[float, float, float],
    spacing: tuple[float, float, float],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        voxel_boundary_surface(mask, origin, spacing)


def test_grid_border_faces_for_every_direction() -> None:
    # One voxel in each corner of the grid exposes faces on the grid border on all sides.
    mask = np.zeros((2, 2, 2), dtype=bool)
    for i, j, k in product((0, 1), repeat=3):
        if (i + j + k) % 2 == 0:
            mask[i, j, k] = True
    surface = voxel_boundary_surface(mask, ZERO, UNIT)
    assert surface.face_count == 4 * 6
    _assert_watertight(surface)


@pytest.mark.parametrize(
    ("shape", "origin", "spacing", "match"),
    [
        # Finite inputs whose lattice points overflow to infinity.
        ((1, 1, 1), (1e308, 0.0, 0.0), (1e308, 1.0, 1.0), "finite"),
        ((3, 1, 1), (0.0, 0.0, 0.0), (1e308, 1.0, 1.0), "finite"),
        # A spacing too small to move away from the origin gives coincident lattice points.
        ((1, 1, 1), (1.0, 0.0, 0.0), (1e-20, 1.0, 1.0), "distinct"),
        ((2, 2, 2), (0.0, 0.0, 1e20), (1.0, 1.0, 1.0), "distinct"),
    ],
)
def test_grid_geometry_without_distinct_finite_lattice_points_is_refused(
    shape: tuple[int, int, int],
    origin: tuple[float, float, float],
    spacing: tuple[float, float, float],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        voxel_boundary_surface(np.ones(shape, dtype=bool), origin, spacing)


def test_lattice_check_covers_the_whole_grid_for_an_empty_mask() -> None:
    # The geometry is checked even when no face is drawn, so the answer does not depend
    # on the mask.
    with pytest.raises(ValueError, match="finite"):
        voxel_boundary_surface(np.zeros((3, 1, 1), dtype=bool), ZERO, (1e308, 1.0, 1.0))


@pytest.mark.parametrize(
    "mask",
    [
        # A NaN or a fraction is not an inside flag (issue #1579).
        np.array([[[np.nan, 0.3, 0.0]]]),
        np.array([[[0.5, 0.0, 1.0]]]),
        # A float mask is refused even when it holds only 0 and 1.
        np.array([[[1.0, 0.0, 1.0]]]),
        np.zeros((2, 2, 2)),
        [[[0.0, 1.0]]],
        # The dtype is checked even when the mask has no voxel at all.
        np.zeros((0, 2, 2)),
        [[[]]],
    ],
)
def test_float_mask_is_refused(mask: ArrayLike) -> None:
    with pytest.raises(ValueError, match="mask must be boolean or integer"):
        voxel_boundary_surface(mask, ZERO, UNIT)


@pytest.mark.parametrize(
    "mask",
    [
        np.array([[[-1, 0, 2]]]),
        np.array([[[0, 1, 2]]], dtype=np.uint8),
        np.array([[[0, 1, -1]]], dtype=np.int8),
        [[[1, 0, 3]]],
    ],
)
def test_integer_mask_with_values_other_than_0_and_1_is_refused(mask: ArrayLike) -> None:
    with pytest.raises(ValueError, match="only 0 and 1"):
        voxel_boundary_surface(mask, ZERO, UNIT)


@pytest.mark.parametrize(
    "mask",
    [
        np.array([[["a", "b"]]]),
        np.array([[[1 + 0j, 0j]]]),
        np.array([[[True, None]]], dtype=object),
    ],
)
def test_mask_of_another_dtype_is_refused(mask: ArrayLike) -> None:
    with pytest.raises(ValueError, match="mask must be boolean or integer"):
        voxel_boundary_surface(mask, ZERO, UNIT)


@pytest.mark.parametrize("dtype", [np.int8, np.uint8, np.int32, np.int64, np.uint64])
def test_integer_mask_of_0_and_1_matches_the_boolean_mask(dtype: type[np.integer]) -> None:
    rng = np.random.default_rng(3)
    mask = rng.random((4, 3, 5)) < 0.5
    reference = voxel_boundary_surface(mask, ZERO, (0.1, 0.2, 0.3))
    surface = voxel_boundary_surface(mask.astype(dtype), ZERO, (0.1, 0.2, 0.3))
    for name in ("vertices_m", "triangles", "triangle_voxels", "triangle_directions"):
        np.testing.assert_array_equal(getattr(surface, name), getattr(reference, name))


def test_nested_lists_of_bool_and_0_1_are_accepted() -> None:
    assert voxel_boundary_surface([[[True, False, True]]], ZERO, UNIT).face_count == 12
    assert voxel_boundary_surface([[[1, 0, 1]]], ZERO, UNIT).face_count == 12


def test_empty_integer_mask_gives_an_empty_surface() -> None:
    surface = voxel_boundary_surface(np.zeros((0, 2, 2), dtype=np.int64), ZERO, UNIT)
    assert surface.face_count == 0


@pytest.mark.parametrize(
    ("mask", "message"),
    [
        (np.array([[[0, 5, 1]]]), r"1 voxel holds another value, e\.g\. 5$"),
        (np.array([[[0, -2, 7, 1]]], dtype=np.int8), r"2 voxels hold other values, e\.g\. -2$"),
    ],
)
def test_refused_integer_mask_message_names_the_value_and_the_count(
    mask: ArrayLike, message: str
) -> None:
    with pytest.raises(ValueError, match=message) as error:
        voxel_boundary_surface(mask, ZERO, UNIT)
    assert "np." not in str(error.value)
