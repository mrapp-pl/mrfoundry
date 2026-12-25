"""The cooling area of bodies that share a curved surface but mesh it differently (issue #2601).

The facets of the two copies do not match, so parts of each lie inside the other. The reference is
the same shape as one body: the area of the union is between that of its facets and that of the
ideal shape, give or take the narrow steps where the facets cross.
"""

import math

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.modulus import (
    MODULUS_SMALLEST_AREA_QUANTITY,
    RegionModulus,
    _smallest_area_warning,
    casting_modulus,
)
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

RADIUS_M = 0.03
HEIGHT_M = 0.08

AREA_RTOL = 0.01
"""Error of the facets against the ideal shape, and of the steps between them. A numerical
tolerance, not a physical constant."""

SPACINGS_M = (0.01, 0.005, 0.0025)


def _joined(*parts: trimesh.Trimesh) -> SurfaceMesh:
    offsets = np.cumsum([0] + [len(part.vertices) for part in parts[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + n for part, n in zip(parts, offsets, strict=True)]),
        merge_vertices=False,
    )


def _turned(
    part: trimesh.Trimesh, degrees: float, axis: tuple[float, float, float]
) -> trimesh.Trimesh:
    copy = part.copy()
    matrix = trimesh.transformations.rotation_matrix(  # type: ignore[no-untyped-call]
        math.radians(degrees), axis
    )
    copy.apply_transform(matrix)
    return copy


def _modulus(mesh: SurfaceMesh, spacing_m: float) -> RegionModulus:
    grid = generate_voxel_grid(mesh, spacing_m, thinnest_wall_m=RADIUS_M).grid
    return casting_modulus(grid, mesh)


def _ball() -> trimesh.Trimesh:
    # Rows of facets from pole to pole, as a CAD program meshes a ball.
    ball: trimesh.Trimesh = trimesh.creation.uv_sphere(RADIUS_M, count=[24, 48])
    return ball


def _cylinder(height_m: float = HEIGHT_M, sections: int = 48) -> trimesh.Trimesh:
    part: trimesh.Trimesh = trimesh.creation.cylinder(RADIUS_M, height_m, sections=sections)
    return part


@pytest.mark.parametrize("spacing_m", SPACINGS_M)
@pytest.mark.parametrize(
    ("degrees", "axis"),
    [(90.0, (1, 0, 0)), (180.0, (1, 0, 0)), (37.0, (1, 2, 3)), (3.0, (0, 0, 1))],
)
def test_a_ball_stored_twice_cools_like_one_ball(
    degrees: float, axis: tuple[float, float, float], spacing_m: float
) -> None:
    ball = _ball()
    result = _modulus(_joined(ball, _turned(ball, degrees, axis)), spacing_m)
    assert result.cooling_area_m2 == pytest.approx(4.0 * math.pi * RADIUS_M**2, rel=AREA_RTOL)


@pytest.mark.parametrize("spacing_m", SPACINGS_M)
def test_a_cylinder_in_a_longer_one_cools_like_the_longer_one(spacing_m: float) -> None:
    # Only a part of the curved surface is shared.
    longer = _cylinder(1.5 * HEIGHT_M)
    mesh = _joined(_turned(_cylinder(), 2.0, (0, 0, 1)), longer)
    result = _modulus(mesh, spacing_m)
    assert result.cooling_area_m2 == pytest.approx(longer.area, rel=AREA_RTOL)


@pytest.mark.parametrize("sections", [47, 64])
def test_a_cylinder_meshed_twice_as_fine_or_coarse(sections: int) -> None:
    mesh = _joined(_cylinder(), _cylinder(sections=sections))
    areas = [_modulus(mesh, spacing_m).cooling_area_m2 for spacing_m in SPACINGS_M]
    ideal = 2.0 * math.pi * RADIUS_M * (RADIUS_M + HEIGHT_M)
    # The flat ends are drawn twice, with triangles that do not match: they count once.
    assert areas == pytest.approx([ideal] * len(areas), rel=AREA_RTOL)


def test_the_area_does_not_depend_on_the_voxel_spacing() -> None:
    # A neck that reaches into a casting. The cut was resolved to a voxel.
    casting = trimesh.creation.box(bounds=[(-0.06, -0.06, 0.0), (0.06, 0.06, 0.04)])
    neck = trimesh.creation.cylinder(0.015, segment=[(0, 0, 0.02), (0, 0, 0.09)], sections=48)
    mesh = _joined(casting, _turned(neck, 5.0, (0, 0, 1)))
    outside = 0.05 * 48 * 2.0 * 0.015 * math.sin(math.pi / 48)
    expected = casting.area + outside
    for spacing_m in SPACINGS_M:
        assert _modulus(mesh, spacing_m).cooling_area_m2 == pytest.approx(expected, rel=1e-9)


def test_no_region_has_less_surface_than_a_ball_of_its_volume() -> None:
    volume = 4.0 / 3.0 * math.pi * RADIUS_M**3
    area = 4.0 * math.pi * RADIUS_M**2
    assert _smallest_area_warning(1, volume, area) is None
    # The volume can be counted in voxels, up to the tolerance of the modulus.
    assert _smallest_area_warning(1, 1.079 * volume, area) is None
    warning = _smallest_area_warning(1, 1.081 * volume, area)
    assert warning is not None
    assert warning.quantity == MODULUS_SMALLEST_AREA_QUANTITY
    assert warning.value is not None
    assert warning.value < 1.0

    # The numbers of the issue.
    warning = _smallest_area_warning(1, 112.3e-6, 3.1e-4)
    assert warning is not None
    assert "cooling area" in warning.message
    assert "do not use the modulus" in warning.message
    assert "0.029 times" in warning.message


def test_a_ball_gives_no_warning_of_its_area() -> None:
    ball = _ball()
    # At 10 mm the volume counted in voxels is more than 8 % too large.
    for spacing_m in SPACINGS_M[1:]:
        for mesh in (_joined(ball), _joined(ball, _turned(ball, 90.0, (1, 0, 0)))):
            quantities = {warning.quantity for warning in _modulus(mesh, spacing_m).warnings}
            assert MODULUS_SMALLEST_AREA_QUANTITY not in quantities
