"""Tests of the parametric T0 solids and their analytic properties."""

import math
from collections.abc import Callable

import pytest

from mrfoundry.geometry import t0


def test_cube_properties() -> None:
    solid = t0.cube(0.1)
    assert solid.volume_m3 == pytest.approx(1e-3)
    assert solid.area_m2 == pytest.approx(0.06)
    assert solid.modulus_m == pytest.approx(0.1 / 6)
    assert solid.inscribed_radius_m == pytest.approx(0.05)


def test_sphere_properties() -> None:
    solid = t0.sphere(0.05)
    assert solid.volume_m3 == pytest.approx(4 / 3 * math.pi * 0.05**3)
    assert solid.area_m2 == pytest.approx(4 * math.pi * 0.05**2)
    assert solid.modulus_m == pytest.approx(0.05 / 3)
    assert solid.inscribed_radius_m == pytest.approx(0.05)


def test_cylinder_properties() -> None:
    solid = t0.cylinder(0.05, 0.3)
    assert solid.volume_m3 == pytest.approx(math.pi * 0.05**2 * 0.3)
    assert solid.area_m2 == pytest.approx(2 * math.pi * 0.05**2 + 2 * math.pi * 0.05 * 0.3)
    assert solid.inscribed_radius_m == pytest.approx(0.05)
    # A short cylinder is limited by its height.
    assert t0.cylinder(0.05, 0.04).inscribed_radius_m == pytest.approx(0.02)


def test_plate_properties() -> None:
    solid = t0.plate(0.02, 0.4, 0.3)
    assert solid.volume_m3 == pytest.approx(0.02 * 0.4 * 0.3)
    assert solid.area_m2 == pytest.approx(2 * (0.4 * 0.3 + 0.4 * 0.02 + 0.3 * 0.02))
    assert solid.inscribed_radius_m == pytest.approx(0.01)


@pytest.mark.parametrize(
    ("solid", "rel"),
    [
        # Box-based solids are represented exactly by their meshes.
        (t0.cube(0.1), 1e-12),
        (t0.plate(0.02, 0.2, 0.15), 1e-12),
        (t0.l_junction(0.02, 0.1, 0.08), 1e-12),
        (t0.t_junction(0.02, 0.12, 0.08, 0.1), 1e-12),
        (t0.x_junction(0.02, 0.12, 0.1), 1e-12),
        # Faceted approximations of curved solids.
        (t0.cylinder(0.05, 0.2), 2e-4),
        (t0.sphere(0.05), 3e-3),
    ],
    ids=lambda v: getattr(v, "name", str(v)),
)
def test_mesh_matches_analytic_volume_and_area(solid: t0.T0Solid, rel: float) -> None:
    assert solid.mesh.is_watertight
    assert solid.mesh.volume_m3 == pytest.approx(solid.volume_m3, rel=rel)
    assert solid.mesh.area_m2 == pytest.approx(solid.area_m2, rel=rel)


def test_junction_inscribed_radius_closed_forms() -> None:
    t = 0.02
    assert t0.l_junction(t, 0.1, 0.1).inscribed_radius_m == pytest.approx((2 - math.sqrt(2)) * t)
    assert t0.t_junction(t, 0.12, 0.08, 0.1).inscribed_radius_m == pytest.approx(5 * t / 8)
    assert t0.x_junction(t, 0.12, 0.1).inscribed_radius_m == pytest.approx(t / math.sqrt(2))
    # A shallow extrusion limits the ball to half the depth.
    assert t0.x_junction(t, 0.12, 0.01).inscribed_radius_m == pytest.approx(0.005)


def test_junction_inscribed_radius_is_none_when_arms_are_too_short() -> None:
    t = 0.02
    assert t0.l_junction(t, 1.1 * t, 0.1).inscribed_radius_m is None
    assert t0.t_junction(t, 1.2 * t, 0.08, 0.1).inscribed_radius_m is None
    assert t0.t_junction(t, 0.12, 0.1 * t, 0.1).inscribed_radius_m is None
    assert t0.x_junction(t, 1.2 * t, 0.1).inscribed_radius_m is None


@pytest.mark.parametrize(
    "make",
    [
        lambda: t0.cube(0.0),
        lambda: t0.cube(-1.0),
        lambda: t0.plate(0.01, math.inf, 0.1),
        lambda: t0.cylinder(0.05, 0.1, sections=2),
        lambda: t0.sphere(math.nan),
        lambda: t0.l_junction(0.02, 0.02, 0.1),
        lambda: t0.t_junction(0.02, 0.01, 0.05, 0.1),
        lambda: t0.x_junction(0.02, 0.01, 0.1),
    ],
)
def test_invalid_parameters_raise(make: Callable[[], t0.T0Solid]) -> None:
    with pytest.raises(ValueError, match="must"):
        make()


def test_boxes_union_rejects_empty_and_degenerate_boxes() -> None:
    with pytest.raises(ValueError, match="at least one box"):
        t0.boxes_union_mesh([])
    with pytest.raises(ValueError, match="max_corner"):
        t0.boxes_union_mesh([((0.0, 0.0, 0.0), (1.0, 0.0, 1.0))])
