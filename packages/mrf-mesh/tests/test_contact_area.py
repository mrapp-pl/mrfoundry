"""Tests of the local ratio of casting surface to voxel faces (prototype, issue #2408)."""

import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    DomainBody,
    GeneratedMaterialDomain,
    MaterialCategory,
    MaterialDomain,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.mesh.contact_area import ContactAreaFactors, contact_area_factors
from mrfoundry.mesh.voxel_grid import VoxelGrid

DX = 0.0025
SUM_RTOL = 0.03
"""How far the sums over sample points may lie from the exact ratio of a flat wall."""


def moved(
    mesh: SurfaceMesh, *, turn_deg: float = 0.0, shift_m: Sequence[float] = (0, 0, 0)
) -> SurfaceMesh:
    a = math.radians(turn_deg)
    turn = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    return SurfaceMesh.from_arrays(mesh.vertices_m @ turn.T + np.asarray(shift_m), mesh.faces)


def domain_of(
    meshes: Sequence[SurfaceMesh], sand_m: Any = 0.01, lattice: VoxelGrid | None = None
) -> GeneratedMaterialDomain:
    grid = generate_voxel_grid(meshes[0], spacing_m=DX).grid if lattice is None else lattice
    bodies = [
        DomainBody(f"body {n}", MaterialCategory.CASTING, "alloy", mesh)
        for n, mesh in enumerate(meshes)
    ]
    return generate_material_domain(bodies, grid, sand_thickness_m=sand_m, sand_material="sand")


def on_interface(
    domain: GeneratedMaterialDomain | MaterialDomain, factors: ContactAreaFactors
) -> NDArray[Any]:
    cells = domain.domain if isinstance(domain, GeneratedMaterialDomain) else domain
    metal = cells.material_ids == 1
    return np.concatenate(
        [factors.by_axis[a][np.diff(metal.astype(int), axis=a) != 0] for a in range(3)]
    )


def test_the_faces_of_a_wall_on_the_grid_keep_their_area() -> None:
    cube = t0.cube(0.04).mesh
    domain = domain_of([cube])
    factors = contact_area_factors(domain.domain, [cube])
    np.testing.assert_allclose(on_interface(domain, factors), 1.0, rtol=SUM_RTOL)
    assert factors.surface_area_m2 == pytest.approx(6 * 0.04**2, rel=1e-9)


@pytest.mark.parametrize("turn_deg", [20.0, 45.0])
def test_a_turned_wall_gets_the_ratio_of_its_normal(turn_deg: float) -> None:
    plate = moved(t0.cube(0.06).mesh, turn_deg=turn_deg)
    domain = domain_of([plate])
    factors = contact_area_factors(domain.domain, [plate], limited=False)
    a = math.radians(turn_deg)
    expected = 1.0 / (math.cos(a) + math.sin(a))
    metal = domain.domain.material_ids == 1
    # Edges and the two walls on the grid have other values; most faces belong to turned walls.
    sides = np.concatenate(
        [factors.by_axis[axis][np.diff(metal.astype(int), axis=axis) != 0] for axis in (0, 1)]
    )
    assert np.median(sides) == pytest.approx(expected, rel=0.04)


@pytest.mark.parametrize("radius_voxels", [1.5, 2.5, 3.5])
def test_the_corrected_area_of_a_sphere_is_close_to_its_surface(radius_voxels: float) -> None:
    sphere = t0.sphere(0.02).mesh
    domain = domain_of([sphere])
    ratio = domain.interfaces[0].area_ratio
    assert ratio is not None
    assert ratio > 1.45
    factors = contact_area_factors(domain.domain, [sphere], radius_voxels=radius_voxels)
    assert factors.voxel_area_m2 == pytest.approx(domain.interfaces[0].voxel_area_m2)
    assert factors.corrected_area_m2 == pytest.approx(factors.surface_area_m2, rel=0.07)


def test_every_factor_stays_between_an_inclined_and_a_flat_wall() -> None:
    sphere = t0.sphere(0.02).mesh
    domain = domain_of([sphere])
    values = on_interface(domain, contact_area_factors(domain.domain, [sphere]))
    assert values.min() >= 1.0 / math.sqrt(3.0)
    assert values.max() <= 1.0


def test_two_touching_bodies_have_the_factors_of_one() -> None:
    whole = moved(t0.plate(0.02, 0.04, 0.04).mesh, turn_deg=30.0)
    low, high = whole.bounds_m
    grid = generate_voxel_grid(whole, spacing_m=DX).grid
    one = domain_of([whole], lattice=grid)
    # Two halves that touch in the plane z = middle.
    middle = 0.5 * (low[2] + high[2])
    halves = []
    for sign in (-1.0, 1.0):
        vertices = whole.vertices_m.copy()
        far = (vertices[:, 2] - middle) * sign < 0
        vertices[far, 2] = middle
        halves.append(SurfaceMesh.from_arrays(vertices, whole.faces))
    two = domain_of(halves, lattice=grid)
    np.testing.assert_array_equal(one.domain.material_ids, two.domain.material_ids)
    first = contact_area_factors(one.domain, [whole])
    second = contact_area_factors(two.domain, halves)
    assert second.surface_area_m2 == pytest.approx(first.surface_area_m2, rel=1e-6)
    np.testing.assert_allclose(on_interface(two, second), on_interface(one, first), rtol=0.04)


def test_the_cut_of_a_symmetry_plane_is_no_surface_towards_the_mold() -> None:
    half = t0.cube(0.04).mesh
    full = domain_of([half])
    cells = full.domain
    first = int(np.flatnonzero((cells.material_ids == 1).any(axis=(1, 2)))[0])
    origin = (cells.origin_m[0] + first * cells.spacing_m[0], *cells.origin_m[1:])
    cut = MaterialDomain(
        cells.material_ids[first:].copy(), origin, cells.spacing_m, cells.table, cells.alignment
    )
    factors = contact_area_factors(cut, [half])
    assert factors.surface_area_m2 == pytest.approx(5 * 0.04**2, rel=1e-9)
    np.testing.assert_allclose(on_interface(cut, factors), 1.0, rtol=SUM_RTOL)
    whole = contact_area_factors(full.domain, [half])
    assert whole.surface_area_m2 == pytest.approx(6 * 0.04**2, rel=1e-9)


@pytest.mark.parametrize("radius", [0.5, math.nan, math.inf])
def test_the_radius_is_checked(radius: float) -> None:
    cube = t0.cube(0.04).mesh
    with pytest.raises(ValueError, match="radius_voxels"):
        contact_area_factors(domain_of([cube]).domain, [cube], radius_voxels=radius)
