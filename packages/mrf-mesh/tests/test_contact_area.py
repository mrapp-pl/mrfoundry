"""Tests of the local ratio of the metal surface to its staircase (issue #2408)."""

import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    DomainBody,
    GeneratedMaterialDomain,
    MaterialCategory,
    VoxelGrid,
    contact_area,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.mesh.contact_area import ContactAreaFactors

DX = 0.0025
CASTING, RISER = MaterialCategory.CASTING, MaterialCategory.RISER


def placed(
    mesh: SurfaceMesh,
    *,
    turn_deg: Sequence[float] = (0, 0, 0),
    shift_m: Sequence[float] = (0, 0, 0),
) -> SurfaceMesh:
    turn = Rotation.from_euler("xyz", turn_deg, degrees=True).as_matrix()
    return SurfaceMesh.from_arrays(mesh.vertices_m @ turn.T + np.asarray(shift_m), mesh.faces)


def box(low: Sequence[float], high: Sequence[float]) -> SurfaceMesh:
    """A box between two corners in voxels."""
    size = (np.asarray(high) - np.asarray(low)) * DX
    unit = t0.cube(1.0).mesh
    corner = unit.bounds_m[0]
    return SurfaceMesh.from_arrays(
        (unit.vertices_m - corner) * size + np.asarray(low) * DX, unit.faces
    )


def lattice() -> VoxelGrid:
    return generate_voxel_grid(box((0, 0, 0), (4, 4, 4)), spacing_m=DX).grid


def domain_of(
    *meshes: SurfaceMesh, sand_m: Any = 0.01, grid: VoxelGrid | None = None, **options: Any
) -> GeneratedMaterialDomain:
    bodies = [
        DomainBody(f"body {n}", CASTING if n == 0 else RISER, "alloy", mesh)
        for n, mesh in enumerate(meshes)
    ]
    return generate_material_domain(
        bodies,
        lattice() if grid is None else grid,
        sand_thickness_m=sand_m,
        sand_material="sand",
        **options,
    )


def factors_of(domain: GeneratedMaterialDomain) -> ContactAreaFactors:
    assert domain.contact_area is not None
    return domain.contact_area


def on_faces(domain: GeneratedMaterialDomain) -> list[NDArray[np.float64]]:
    """The factor of every face along each axis: NaN on one that is not between metal and mold."""
    ids = domain.domain.material_ids
    metal = np.isin(ids, domain.domain.table.metal_ids)
    result = []
    for axis, (cells, factors) in enumerate(
        zip(factors_of(domain).cells, factors_of(domain).factors, strict=True)
    ):
        values = np.ones(ids.shape)
        values.reshape(-1)[cells] = factors
        lower = tuple(slice(None, -1) if a == axis else slice(None) for a in range(3))
        upper = tuple(slice(1, None) if a == axis else slice(None) for a in range(3))
        between = (metal[lower] != metal[upper]) & (ids[lower] != 0) & (ids[upper] != 0)
        everywhere = np.zeros(ids.shape, dtype=bool)
        everywhere[lower] = between
        assert not np.any(everywhere.reshape(-1)[cells] == 0)  # no other face has a factor
        result.append(np.where(between, values[lower], np.nan))
    return result


def corrected_ratio(domain: GeneratedMaterialDomain) -> float:
    corrected = math.fsum(i.contact_area_m2 or math.nan for i in domain.interfaces)
    return corrected / math.fsum(i.surface_area_m2 or math.nan for i in domain.interfaces)


def test_a_casting_along_the_grid_has_no_factor() -> None:
    union = t0.boxes_union_mesh(
        [((0.0, 0.0, 0.0), (0.04, 0.04, 0.01)), ((0.0, 0.0, 0.01), (0.01, 0.04, 0.03))]
    )
    steps = SurfaceMesh.from_arrays(union.vertices, union.faces)
    domain = domain_of(steps, box((8, 4, 4), (12, 8, 10)))
    assert [len(cells) for cells in factors_of(domain).cells] == [0, 0, 0]


@pytest.mark.parametrize("turn_deg", [(0, 0, 20), (0, 0, 45), (20, 30, 10), (0, 0, 0.5)])
def test_a_flat_wall_gets_the_ratio_of_its_normal(turn_deg: Sequence[float]) -> None:
    # Large faces: the middle of each is out of reach of the edges.
    domain = domain_of(placed(t0.cube(0.06).mesh, turn_deg=turn_deg))
    normals = Rotation.from_euler("xyz", turn_deg, degrees=True).as_matrix().T
    expected = 1.0 / np.abs(normals).sum(axis=1)
    values = np.concatenate([f[np.isfinite(f)] for f in on_faces(domain)])
    near = np.min(np.abs(values[:, None] - expected), axis=1) < 1e-9
    assert np.count_nonzero(near) > 0.4 * len(values)
    assert values.min() >= expected.min() - 1e-12
    assert values.max() <= expected.max() + 1e-12


@pytest.mark.parametrize("diameter_voxels", [8, 10, 16, 24])
def test_the_corrected_area_of_a_ball_is_its_surface(diameter_voxels: int) -> None:
    domain = domain_of(t0.sphere(diameter_voxels / 2 * DX, 5).mesh)
    assert domain.interfaces[0].area_ratio == pytest.approx(1.5, rel=0.05)
    assert corrected_ratio(domain) == pytest.approx(1.0, abs=0.04)
    values = np.concatenate(factors_of(domain).factors)
    assert values.min() >= 1.0 / math.sqrt(3.0)
    assert values.max() < 1.0


def test_unequal_cell_widths_are_allowed() -> None:
    ball = t0.sphere(0.02, 5).mesh
    grid = generate_voxel_grid(ball, spacing_m=(0.0025, 0.002, 0.004)).grid
    assert corrected_ratio(domain_of(ball, grid=grid)) == pytest.approx(1.0, abs=0.03)


@pytest.mark.parametrize("cells", [1, 5000])
def test_the_slabs_do_not_change_the_factors(cells: int, monkeypatch: pytest.MonkeyPatch) -> None:
    turned = placed(t0.cube(0.03).mesh, turn_deg=(20, 30, 10))
    whole = factors_of(domain_of(turned))
    monkeypatch.setattr(contact_area, "_SLAB_CELLS", cells)
    parts = factors_of(domain_of(turned))
    for a, b in zip((*whole.cells, *whole.factors), (*parts.cells, *parts.factors), strict=True):
        np.testing.assert_array_equal(a, b)


def round_bar(quarter: bool) -> SurfaceMesh:
    """A round bar of 16 voxels, 12 voxels high from z = 0, or its quarter in x, y >= 0."""
    count = 65 if quarter else 256
    angles = 2.0 * math.pi * np.arange(count) / 256
    corners = np.round(8 * np.column_stack([np.cos(angles), np.sin(angles)]), 12) + 0.0
    if quarter:
        corners = np.concatenate([[[0.0, 0.0]], corners])
    n = len(corners)
    vertices = np.array([(x * DX, y * DX, z * DX) for z in (0, 12) for x, y in corners])
    faces = [(0, i + 1, i) for i in range(1, n - 1)]
    faces += [(n, n + i, n + i + 1) for i in range(1, n - 1)]
    for i in range(n):
        j = (i + 1) % n
        faces += [(i, j, n + j), (i, n + j, n + i)]
    return SurfaceMesh.from_arrays(vertices, faces)


def test_a_model_cut_at_symmetry_planes_has_the_factors_of_the_whole() -> None:
    whole = domain_of(round_bar(quarter=False))
    part = domain_of(round_bar(quarter=True), sand_m=((0.0, 0.01), (0.0, 0.01), (0.01, 0.01)))
    nx, ny = (n // 2 for n in whole.domain.shape[:2])
    np.testing.assert_array_equal(
        part.domain.material_ids != 1, whole.domain.material_ids[nx:, ny:] != 1
    )
    for a, b in zip(on_faces(part), on_faces(whole), strict=True):
        there = b[b.shape[0] - a.shape[0] :, b.shape[1] - a.shape[1] :]
        assert np.nanmin(there) < 0.9
        np.testing.assert_allclose(a, there, rtol=2e-3)


def test_an_open_top_and_the_contact_of_two_bodies_are_no_surface_toward_the_mold() -> None:
    # A round riser of 16 cells on a plate, once closed and once open at the top. Were the open
    # top or the contact with the plate counted, the factors next to them would be larger.
    plate = box((-20, -20, -8), (20, 20, 0))
    riser = placed(t0.cylinder(8 * DX, 20 * DX).mesh)
    riser = placed(riser, shift_m=(0, 0, -riser.bounds_m[0][2]))
    closed = domain_of(plate, riser)
    opened = domain_of(plate, riser, open_tops=("body 1",), up=(0, 0, 1), mold_above_open_top_m=0.0)
    for domain in (closed, opened):
        side = next(i for i in domain.interfaces if i.category is RISER)
        assert side.contact_area_m2 == pytest.approx(side.surface_area_m2, rel=0.01)
    level = 19 + int(np.flatnonzero(np.isin(opened.domain.material_ids, (1, 2)).any((0, 1)))[0]) + 8
    x_faces = on_faces(opened)[0][:, :, level]
    middle = on_faces(opened)[0][:, :, level - 9]
    np.testing.assert_allclose(x_faces, middle, rtol=2e-3)
    assert np.nanmean(on_faces(closed)[0][:, :, level]) > np.nanmean(middle) + 0.02


def test_the_side_below_an_open_top_does_not_count_the_top() -> None:
    # The mold goes on above the top here, but not over the open metal.
    plate = box((-20, -20, -8), (20, 20, 0))
    riser = t0.cylinder(8 * DX, 20 * DX).mesh
    riser = placed(riser, shift_m=(0, 0, -riser.bounds_m[0][2]))
    opened = domain_of(plate, riser, open_tops=("body 1",), up=(0, 0, 1))
    faces = on_faces(opened)[0]
    levels = [k for k in range(faces.shape[2]) if np.isfinite(faces[:, :, k]).any()]
    np.testing.assert_allclose(faces[:, :, levels[-1]], faces[:, :, levels[-10]], rtol=0.015)


def ring_and_plug(ring_facets: int, plug_facets: int) -> tuple[SurfaceMesh, SurfaceMesh]:
    """A square plate of 40 x 40 x 8 cells with a round hole, and a plug flush in the hole."""
    corners = []
    for facets in (ring_facets, plug_facets):
        angle = 2.0 * math.pi * np.arange(facets) / facets
        corners.append(np.column_stack([np.cos(angle), np.sin(angle)]))
    hole, plug = corners[0] * 10, corners[1] * 10
    square = np.clip(20 * corners[0] / np.abs(corners[0]).max(axis=1, keepdims=True), -20, 20)

    def at(z: float, *rings: NDArray[np.float64]) -> NDArray[np.float64]:
        points = np.concatenate(rings)
        return np.column_stack([points, np.full(len(points), z)]) * DX

    n, m = ring_facets, plug_facets
    ring_faces = []
    for i in range(n):
        j = (i + 1) % n
        ring_faces += [(i, n + j, n + i), (i, j, n + j)]
        ring_faces += [(2 * n + i, 3 * n + i, 3 * n + j), (2 * n + i, 3 * n + j, 2 * n + j)]
        ring_faces += [(n + i, n + j, 3 * n + j), (n + i, 3 * n + j, 3 * n + i)]
        ring_faces += [(i, 2 * n + j, j), (i, 2 * n + i, 2 * n + j)]
    plug_faces = [(0, i + 1, i) for i in range(1, m - 1)]
    plug_faces += [(m, m + i, m + i + 1) for i in range(1, m - 1)]
    for i in range(m):
        j = (i + 1) % m
        plug_faces += [(i, j, m + j), (i, m + j, m + i)]
    return (
        SurfaceMesh.from_arrays(
            np.concatenate([at(-8, hole, square), at(0, hole, square)]), ring_faces
        ),
        SurfaceMesh.from_arrays(np.concatenate([at(-8, plug), at(0, plug)]), plug_faces),
    )


@pytest.mark.parametrize(("ring", "plug"), [(64, 64), (64, 48), (32, 40), (24, 28)])
def test_slits_in_a_round_joint_are_no_surface_toward_the_mold(ring: int, plug: int) -> None:
    # All faces toward the sand lie along the grid. The triangles of hole and plug do not meet.
    factors = factors_of(domain_of(*ring_and_plug(ring, plug)))
    assert [len(cells) for cells in factors.cells] == [0, 0, 0]


def test_a_surface_that_two_bodies_share_counts_once() -> None:
    # A turned block on a plate, and a second body that covers the plate beside it again.
    plate, side = box((-16, -16, -8), (16, 16, 0)), box((-16, -16, -8), (-9, 16, 0))
    block = placed(box((-6, -6, -4), (6, 6, 12)), turn_deg=(0, 0, 30))
    once, twice = domain_of(plate, block), domain_of(plate, block, side)
    # The plate is cut into other triangles, so its samples lie elsewhere: 0.008 of difference.
    # Counted twice, the shared surface gives 0.020.
    for a, b in zip(on_faces(twice), on_faces(once), strict=True):
        np.testing.assert_allclose(a, b, rtol=0.012)


def test_a_wall_that_is_oblique_by_rounding_has_no_factor() -> None:
    block = placed(box((-8, -8, -8), (8, 8, 8)), turn_deg=(0, 0, 1e-5))
    assert [len(cells) for cells in factors_of(domain_of(block)).cells] == [0, 0, 0]


def test_two_touching_bodies_have_the_factors_of_one() -> None:
    # A turned block, once whole and once as two bodies that touch or overlap in its middle.
    turn = (0, 0, 30)
    whole = domain_of(placed(box((-8, -8, -8), (8, 8, 8)), turn_deg=turn))
    for middle in (0, 2):
        parts = [box((-8, -8, -8), (8, 8, middle)), box((-8, -8, 0), (8, 8, 8))]
        two = domain_of(*(placed(part, turn_deg=turn) for part in parts))
        np.testing.assert_array_equal(two.domain.material_ids != 0, whole.domain.material_ids != 0)
        for a, b in zip(on_faces(two), on_faces(whole), strict=True):
            np.testing.assert_allclose(a, b, rtol=0.02)


def test_a_body_turned_inside_out_has_the_same_factors() -> None:
    ball = t0.sphere(0.02, 4).mesh
    inverted = SurfaceMesh.from_arrays(ball.vertices_m, ball.faces[:, ::-1])
    first, second = factors_of(domain_of(ball)), factors_of(domain_of(inverted))
    for a, b in zip(first.factors, second.factors, strict=True):
        np.testing.assert_allclose(a, b, rtol=1e-12)


def test_the_wall_of_a_cavity_is_corrected_too() -> None:
    outer, inner = box((-16, -16, -16), (16, 16, 16)), t0.sphere(8 * DX, 5).mesh
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([outer.vertices_m, inner.vertices_m]),
        np.concatenate([outer.faces, inner.faces[:, ::-1] + len(outer.vertices_m)]),
    )
    domain = domain_of(mesh)
    block, ball = 6 * 32**2, 4 * math.pi * 8**2
    by_hand = (block + 1.5 * ball) / (block + ball)
    assert domain.interfaces[0].area_ratio == pytest.approx(by_hand, abs=0.01)
    assert corrected_ratio(domain) == pytest.approx(1.0, abs=0.005)


@pytest.mark.parametrize(
    ("cells", "factors", "text"),
    [
        ([0, 0], [0.7, 0.7], "ascending"),
        ([-1], [0.7], "in the domain"),
        ([8], [0.7], "in the domain"),
        ([1], [0.0], "above 0"),
        ([1], [1.1], "above 0"),
        ([1], [math.nan], "above 0"),
        ([1, 2], [0.7], "one cell and one factor"),
    ],
)
def test_wrong_factors_are_refused(cells: list[int], factors: list[float], text: str) -> None:
    none, one = np.zeros(0, dtype=np.int64), np.zeros(0)
    with pytest.raises(ValueError, match=text):
        ContactAreaFactors(
            (2, 2, 2), (np.array(cells), none, none.copy()), (np.array(factors), one, one.copy())
        )


def test_the_factors_of_some_planes_leave_out_the_faces_across_the_cuts() -> None:
    """Each plane has 2 x 3 cells. A face belongs to the cell on its lower side."""
    cells = (np.array([1, 7, 13]), np.array([5, 6, 12]), np.array([0, 16, 18]))
    factors = (np.array([0.1, 0.2, 0.3]), np.array([0.4, 0.5, 0.6]), np.array([0.7, 0.8, 0.9]))
    whole = ContactAreaFactors((4, 2, 3), cells, factors)

    middle = whole.of_planes(1, 3)

    assert middle.shape == (2, 2, 3)
    assert [list(c) for c in middle.cells] == [[1], [0, 6], [10]]
    assert [list(f) for f in middle.factors] == [[0.2], [0.5, 0.6], [0.8]]
