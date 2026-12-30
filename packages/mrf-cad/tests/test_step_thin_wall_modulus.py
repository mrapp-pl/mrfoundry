"""A false self-crossing of a sound thin wall must not change the modulus (issue #2519).

The mesher does not always keep to its deflection. The chords of this thin cone cut through the
wall by a little more than the check allows, so the import takes it for a body that runs through
itself. The facets turn the wall inside out there; they do not put metal in the same place twice.
"""

import math
from pathlib import Path

import numpy as np
import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import StepReader
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.geometry.model_readers import ReaderRegistry
from mrfoundry.geometry.self_crossing import crossed_shells
from mrfoundry.geometry.shells import find_shells
from mrfoundry.geometry.surface_mesh import ImportWarningCode, recorded_deflection_m
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.surface_attribution import attribute_surface
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
)

WALL_MM = 3.0
RADIUS_MM = 505.5755
HEIGHT_MM = 750.6378
TOP = 0.511878064084539
"""Radius at the top as a share of that at the bottom."""
SEAM_RAD = 3.739330738578873
"""Where the seam of the inner face lies: it decides where the mesher puts the facets."""
HOLES = (
    (3.816436842969427, 154.4343, 47.8020),
    (5.098476701326221, 242.2107, 69.1161),
    (4.52434964608741, 220.6109, 88.1773),
)
"""Direction in radians, height and radius in millimeters of the round holes."""
MODEL_DIAGONAL_MM = 2392.1274
"""With the block beside the cone. It decides the deflection of the mesher."""

MODULUS_RTOL = 1e-6
"""Change of the modulus that a false alarm may cause. A numerical tolerance."""


def _cone() -> TopoDS_Shape:
    outer = BRepPrimAPI_MakeCone(RADIUS_MM, RADIUS_MM * TOP, HEIGHT_MM).Shape()
    seam = gp_Dir(math.cos(SEAM_RAD), math.sin(SEAM_RAD), 0.0)
    axes = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0), seam)
    inner = BRepPrimAPI_MakeCone(axes, RADIUS_MM - WALL_MM, RADIUS_MM * TOP - WALL_MM, HEIGHT_MM)
    shape = BRepAlgoAPI_Cut(outer, inner.Shape()).Shape()
    for angle, z, radius in HOLES:
        axis = gp_Ax2(gp_Pnt(0.0, 0.0, z), gp_Dir(math.cos(angle), math.sin(angle), 0.0))
        hole = BRepPrimAPI_MakeCylinder(axis, radius, 3.0 * RADIUS_MM).Shape()
        shape = BRepAlgoAPI_Cut(shape, hole).Shape()
    return shape


def _write(path: Path) -> Path:
    length = math.sqrt(MODEL_DIAGONAL_MM**2 - 4.0 * RADIUS_MM**2 - HEIGHT_MM**2)
    block = BRepPrimAPI_MakeBox(
        gp_Pnt(RADIUS_MM + 50.0, -RADIUS_MM, 0.0),
        gp_Pnt(length - RADIUS_MM, RADIUS_MM, HEIGHT_MM),
    ).Shape()
    writer = STEPControl_Writer()
    for shape in (_cone(), block):
        writer.Transfer(shape, STEPControl_AsIs)
    writer.Write(str(path))
    return path


def test_a_sound_cone_taken_for_a_crossing_keeps_its_modulus(tmp_path: Path) -> None:
    registry = ReaderRegistry([StepReader()])
    result = import_casting_model(_write(tmp_path / "cone.step"), registry=registry)
    mesh = result.mesh
    structure = find_shells(mesh)
    # The false alarm. If another version of the mesher ends it, look for another part.
    assert crossed_shells(mesh, structure).tolist() == [True, False]
    assert [warning.code for warning in result.warnings] == [ImportWarningCode.SELF_CROSSING]

    grid = generate_voxel_grid(mesh, 0.02).grid
    with_flag = attribute_surface(grid, grid.mask, mesh)
    # A deflection of 1 m takes every crossing for tessellation.
    without = attribute_surface(grid, grid.mask, mesh, deflection_m=1.0)
    assert with_flag.casting_area_m2 == pytest.approx(without.casting_area_m2, rel=MODULUS_RTOL)
    surface = material_surface(mesh, structure).triangles_m
    normals = np.cross(surface[:, 1] - surface[:, 0], surface[:, 2] - surface[:, 0])
    area_m2 = 0.5 * float(np.linalg.norm(normals, axis=1).sum())
    assert area_m2 == pytest.approx(mesh.area_m2, rel=MODULUS_RTOL)


def test_the_deflection_is_known_after_a_project_is_opened_again(tmp_path: Path) -> None:
    registry = ReaderRegistry([StepReader()])
    result = import_casting_model(_write(tmp_path / "cone.step"), registry=registry)
    project = tmp_path / "cone.mrcast"
    create_project_from_import(result, project)
    again = import_casting_model_from_project(load_project(project), registry)
    assert recorded_deflection_m(again.mesh) == recorded_deflection_m(result.mesh) > 0.0
