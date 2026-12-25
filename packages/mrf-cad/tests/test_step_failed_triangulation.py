"""The message for a sound STEP solid whose triangulation by OCCT is not watertight (#2525).

The files are generated in ``tmp_path`` with OCP, in millimeters; no CAD files are committed.
"""

import math
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_MakeWire,
)
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeRevol,
    BRepPrimAPI_MakeSphere,
)
from OCP.gp import gp_Ax1, gp_Ax2, gp_Circ, gp_Dir, gp_Pnt
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape, TopoDS_Shell

from mrfoundry.cad import StepReader
from mrfoundry.cad.solids import is_closed_solid, is_valid, volume_m3
from mrfoundry.geometry.model_readers import SurfaceMeshReadResult
from mrfoundry.geometry.surface_mesh import ImportWarningCode

# The elbow of the issue, in millimeters: a quarter bend with a straight pipe and a flange at
# each end.
OUTER_RADIUS_MM = 50.0
INNER_RADIUS_MM = 40.0
BEND_RADIUS_MM = 75.0
PIPE_LENGTH_MM = 30.0
FLANGE_RADIUS_MM = 90.0
FLANGE_THICKNESS_MM = 20.0

# Where the circle that is revolved into the bend starts. The seam of the torus lies there, and
# only its place decides whether OCCT meshes the bend correctly: the solid is the same.
SEAM_ON_CROWN = gp_Dir(0.0, 0.0, 1.0)
SEAM_ON_OUTSIDE = gp_Dir(1.0, 0.0, 0.0)

REPAIR_ADVICE = "repair the model in CAD"
SOUND_TEXT = "making triangles from"

# End of the bend and direction of the pipe that starts there.
_ENDS = (
    ((BEND_RADIUS_MM, 0.0, 0.0), (0.0, -1.0, 0.0)),
    ((0.0, BEND_RADIUS_MM, 0.0), (-1.0, 0.0, 0.0)),
)


def _fuse(first: TopoDS_Shape, second: TopoDS_Shape) -> TopoDS_Shape:
    return BRepAlgoAPI_Fuse(first, second).Shape()


def _cylinder(end: int, start_mm: float, radius_mm: float, length_mm: float) -> TopoDS_Shape:
    """A cylinder along the pipe at ``end``, from ``start_mm`` after the bend."""
    point, direction = _ENDS[end]
    base = gp_Pnt(*(p + start_mm * d for p, d in zip(point, direction, strict=True)))
    return BRepPrimAPI_MakeCylinder(gp_Ax2(base, gp_Dir(*direction)), radius_mm, length_mm).Shape()


def _pipe_run(radius_mm: float, straight_mm: float, seam: gp_Dir) -> TopoDS_Shape:
    """A solid bend with a straight cylinder at each end."""
    circle = gp_Circ(
        gp_Ax2(gp_Pnt(BEND_RADIUS_MM, 0.0, 0.0), gp_Dir(0.0, 1.0, 0.0), seam), radius_mm
    )
    wire = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circle).Edge()).Wire()
    axis = gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    run = BRepPrimAPI_MakeRevol(BRepBuilderAPI_MakeFace(wire).Face(), axis, math.pi / 2).Shape()
    for end in range(len(_ENDS)):
        run = _fuse(run, _cylinder(end, 0.0, radius_mm, straight_mm))
    return run


def _elbow(seam: gp_Dir) -> TopoDS_Shape:
    body = _pipe_run(OUTER_RADIUS_MM, PIPE_LENGTH_MM, seam)
    for end in range(len(_ENDS)):
        flange = _cylinder(end, PIPE_LENGTH_MM, FLANGE_RADIUS_MM, FLANGE_THICKNESS_MM)
        body = _fuse(body, flange)
    bore = _pipe_run(INNER_RADIUS_MM, PIPE_LENGTH_MM + FLANGE_THICKNESS_MM, seam)
    return BRepAlgoAPI_Cut(body, bore).Shape()


def _box(x_mm: float) -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(gp_Pnt(x_mm, 0.0, 0.0), 50.0, 50.0, 50.0).Shape()


def _open_box(x_mm: float, *, as_solid: bool) -> TopoDS_Shape:
    """A box without one of its faces, as a solid with an open shell or as a bare shell."""
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    faces = TopExp_Explorer(_box(x_mm), TopAbs_FACE)
    faces.Next()  # leaves the first face out
    while faces.More():
        builder.Add(shell, faces.Current())
        faces.Next()
    return BRepBuilderAPI_MakeSolid(shell).Solid() if as_solid else shell


def _compound(*shapes: TopoDS_Shape) -> TopoDS_Shape:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def _read(shape: TopoDS_Shape, folder: Path) -> SurfaceMeshReadResult:
    path = folder / "part.step"
    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    writer.Write(str(path))
    return StepReader().read(path, None)


def _open_surface_message(result: SurfaceMeshReadResult) -> str:
    """The message of the only warning, which must be ``NOT_WATERTIGHT``."""
    assert not result.mesh.is_watertight
    assert [warning.code for warning in result.warnings] == [ImportWarningCode.NOT_WATERTIGHT]
    return result.warnings[0].message


def test_a_sound_elbow_that_occt_meshes_wrongly_is_not_blamed_on_the_model(tmp_path: Path) -> None:
    elbow = _elbow(SEAM_ON_CROWN)
    assert is_valid(elbow)
    assert is_closed_solid(elbow)

    message = _open_surface_message(_read(elbow, tmp_path))

    assert REPAIR_ADVICE not in message
    assert message.startswith("the solid in the file is sound, but making triangles from it failed")
    assert "(52 edges are not shared by exactly two triangles)" in message
    assert "export it as STL from the CAD program" in message
    assert "overlapping bodies" not in message


def test_the_same_elbow_with_another_seam_is_read_without_a_warning(tmp_path: Path) -> None:
    elbow = _elbow(SEAM_ON_OUTSIDE)
    result = _read(elbow, tmp_path)

    assert result.mesh.is_watertight
    assert result.warnings == ()
    # The shape is in millimeters, so its "volume_m3" is in mm3. The chords of the triangles cut
    # off a little of the volume.
    assert result.mesh.volume_m3 == pytest.approx(volume_m3(elbow) * 1e-9, rel=0.01)


def test_the_message_counts_the_failed_solids_of_several(tmp_path: Path) -> None:
    message = _open_surface_message(
        _read(_compound(_elbow(SEAM_ON_CROWN), _box(500.0), _box(700.0)), tmp_path)
    )

    assert "the 3 solids in the file are sound" in message
    assert "making triangles from 1 of them failed" in message
    assert message.endswith("; overlapping bodies were not checked")
    assert REPAIR_ADVICE not in message


@pytest.mark.parametrize("as_solid", [True, False], ids=["open solid", "open shell"])
def test_an_open_body_keeps_the_advice_to_repair_it(tmp_path: Path, as_solid: bool) -> None:
    message = _open_surface_message(_read(_open_box(0.0, as_solid=as_solid), tmp_path))

    assert REPAIR_ADVICE in message
    assert SOUND_TEXT not in message


@pytest.mark.parametrize("as_solid", [True, False], ids=["open solid", "open shell"])
def test_an_open_body_next_to_a_wrongly_meshed_solid_keeps_the_advice(
    tmp_path: Path, as_solid: bool
) -> None:
    shape = _compound(_elbow(SEAM_ON_CROWN), _open_box(500.0, as_solid=as_solid))
    message = _open_surface_message(_read(shape, tmp_path))

    assert REPAIR_ADVICE in message
    assert SOUND_TEXT not in message


def test_sound_solids_that_mesh_well_alone_keep_the_general_text(tmp_path: Path) -> None:
    """A ball in a matching socket (#2258): each solid has watertight triangles of its own."""
    center = gp_Pnt(50.0, 50.0, 50.0)
    ball = BRepPrimAPI_MakeSphere(center, 30.0).Shape()
    block = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 100.0, 100.0, 50.0).Shape()
    socket = BRepAlgoAPI_Cut(block, BRepPrimAPI_MakeSphere(center, 30.0).Shape()).Shape()
    result = _read(_compound(ball, socket), tmp_path)

    # Other changes may make this surface watertight (#2264); the triangulation is never blamed.
    assert not any(SOUND_TEXT in warning.message for warning in result.warnings)
