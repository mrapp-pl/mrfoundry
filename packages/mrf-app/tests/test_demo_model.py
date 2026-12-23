"""The demo solid shown at start-up is one closed surface, and its modulus is right (#244).

The solid used to be two closed shells (a box and a cylinder) merged into one mesh, so the
cylinder's bottom cap lay inside the box's top face and was counted as casting surface by the
modulus (``V/A``). These tests check the surface against formulas and the modulus of the
whole analysis against a value computed by hand.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from mrfoundry.app.demo_model import (
    DEMO_BOX_SIZE_M,
    DEMO_CYLINDER_HEIGHT_M,
    DEMO_CYLINDER_RADIUS_M,
    DEMO_CYLINDER_RESOLUTION,
    demo_solid,
)
from mrfoundry.app.field_analysis import surface_mesh_from_polydata
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.workflow import analyze_casting_model, import_casting_model

_BOX_X_M, _BOX_Y_M, _BOX_Z_M = DEMO_BOX_SIZE_M
_R_M = DEMO_CYLINDER_RADIUS_M
_H_M = DEMO_CYLINDER_HEIGHT_M
_SIDES = DEMO_CYLINDER_RESOLUTION

# Hand computation (SI, meters), for a box 0.12 x 0.08 x 0.04, a cylinder of radius 0.02 and
# height 0.05 standing on the top face, taken as the true circle:
#
#   V_box = 0.12 * 0.08 * 0.04                     = 3.84e-4 m^3
#   V_cyl = pi * 0.02^2 * 0.05 = pi * 4e-4 * 0.05  = 6.2832e-5 m^3
#   V     = 3.84e-4 + 6.2832e-5                    = 4.46832e-4 m^3
#
#   A_box = 2 * (0.12*0.08 + 0.12*0.04 + 0.08*0.04)
#         = 2 * (0.0096 + 0.0048 + 0.0032)         = 0.0352 m^2
#   The cylinder covers a circle pi * 0.02^2 = 1.2566e-3 m^2 of the top face (that part of the
#   box is not surface any more) and adds its top cap, the same area, so the two cancel:
#   A_cyl = 2 * pi * 0.02 * 0.05                   = 6.2832e-3 m^2   (side only)
#   A     = 0.0352 + 6.2832e-3                     = 0.0414832 m^2
#
#   M = V / A = 4.46832e-4 / 0.0414832             = 0.0107715 m  (10.77 mm)
#
# With the cylinder's bottom cap left inside the box (the old demo solid) the area would be
# A + 2 * 1.2566e-3 = 0.0439964 m^2 and M = 10.16 mm, 5.7 percent too small.
_V_HAND_M3 = _BOX_X_M * _BOX_Y_M * _BOX_Z_M + math.pi * _R_M**2 * _H_M
_A_HAND_M2 = (
    2 * (_BOX_X_M * _BOX_Y_M + _BOX_X_M * _BOX_Z_M + _BOX_Y_M * _BOX_Z_M)
    + 2 * math.pi * _R_M * _H_M
)
_M_HAND_M = _V_HAND_M3 / _A_HAND_M2

# The surface has a 64-sided polygon instead of the circle, inscribed in it. Its area is
# smaller than the circle's by the factor sin(2 pi / n) / (2 pi / n) = 1 - (2 pi / n)^2 / 6
# = 0.9984 (n = 64) and its perimeter by sin(pi / n) / (pi / n) = 0.99960. The circle's
# area enters V (0.0628 of 0.4468 e-3, 14 percent) and its perimeter A (15 percent), so the
# polygon moves V by 0.022 percent and A by 0.006 percent. The mesh checks below allow 0.1
# percent, which covers both.
_POLYGON_TOLERANCE = 1e-3

# The modulus of the analysis takes V from voxels (A stays that of the triangles). The voxel
# grid cuts the surface at about 7 mm, and the volume of a staircase body differs from the
# smooth one by the voxels cut by the surface; the observed volume error is 0.96 percent and
# the modulus error 0.94 percent. 1.5 percent leaves room for a different voxel size without
# hiding a missing or doubled face: a cap of 1.26e-3 m^2 is 3 percent of A.
_VOXEL_TOLERANCE = 1.5e-2


def test_the_demo_solid_is_one_closed_surface() -> None:
    mesh = surface_mesh_from_polydata(demo_solid())
    assert mesh.is_watertight
    trimesh_mesh = mesh.to_trimesh()
    assert trimesh_mesh.is_winding_consistent
    assert trimesh_mesh.is_volume
    # One connected piece, not two shells.
    assert len(trimesh_mesh.split(only_watertight=False)) == 1


def test_the_demo_solid_has_no_wall_inside() -> None:
    """The area has the box without the circle under the cylinder, and the cylinder's side."""
    mesh = surface_mesh_from_polydata(demo_solid())
    assert mesh.area_m2 == pytest.approx(_A_HAND_M2, rel=_POLYGON_TOLERANCE)
    # The exact area of the inscribed polygon, to tell a hole from a cap in the wrong place.
    half_angle = math.pi / _SIDES
    polygon_perimeter_m = 2 * _SIDES * _R_M * math.sin(half_angle)
    box_area_m2 = 2 * (_BOX_X_M * _BOX_Y_M + _BOX_X_M * _BOX_Z_M + _BOX_Y_M * _BOX_Z_M)
    exact_m2 = box_area_m2 + polygon_perimeter_m * _H_M  # the cap replaces the hole
    assert mesh.area_m2 == pytest.approx(exact_m2, rel=1e-9)


def test_the_demo_solid_volume_is_the_box_plus_the_cylinder() -> None:
    volume_m3 = surface_mesh_from_polydata(demo_solid()).to_trimesh().volume
    assert volume_m3 == pytest.approx(_V_HAND_M3, rel=_POLYGON_TOLERANCE)
    polygon_area_m2 = 0.5 * _SIDES * _R_M**2 * math.sin(2 * math.pi / _SIDES)
    exact_m3 = _BOX_X_M * _BOX_Y_M * _BOX_Z_M + polygon_area_m2 * _H_M
    assert volume_m3 == pytest.approx(exact_m3, rel=1e-9)


def test_the_demo_solid_normals_point_out() -> None:
    mesh = surface_mesh_from_polydata(demo_solid())
    triangles = mesh.triangles_m
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    # Every cap of the solid is on its top or bottom plane; the top of the box (z = 0.04)
    # and the cap (z = 0.09) face up, the bottom (z = 0) faces down.
    z = triangles[:, :, 2]
    assert np.all(normals[np.all(np.isclose(z, 0.0), axis=1), 2] < 0)
    up = np.all(np.isclose(z, _BOX_Z_M), axis=1) | np.all(np.isclose(z, _BOX_Z_M + _H_M), axis=1)
    assert np.all(normals[up, 2] > 0)


def test_the_modulus_of_the_demo_solid_matches_the_hand_value() -> None:
    result = analyze_casting_model(surface_mesh_from_polydata(demo_solid()))
    modulus = result.modulus
    assert modulus.modulus_m is not None
    assert modulus.modulus_m == pytest.approx(_M_HAND_M, rel=_VOXEL_TOLERANCE)
    assert modulus.cooling_area_m2 == pytest.approx(_A_HAND_M2, rel=_POLYGON_TOLERANCE)
    assert modulus.volume_m3 == pytest.approx(_V_HAND_M3, rel=_VOXEL_TOLERANCE)
    # Whole surface of the mesh: the old two-shell solid had 2.5e-3 m^2 of internal wall here
    # (#377 keeps it out of the cooling area, but the solid itself must not contain it).
    assert modulus.surface_area_m2 == pytest.approx(_A_HAND_M2, rel=_POLYGON_TOLERANCE)
    assert modulus.internal_area_m2 == 0.0
    assert modulus.warnings == ()


def test_the_demo_solid_imports_without_warnings(tmp_path: Path) -> None:
    path = tmp_path / "demo.stl"
    demo_solid().save(str(path))
    imported = import_casting_model(path, "m", registry=build_reader_registry())
    assert imported.warnings == ()
    assert imported.mesh.is_watertight
    assert imported.mesh.area_m2 == pytest.approx(_A_HAND_M2, rel=_POLYGON_TOLERANCE)
