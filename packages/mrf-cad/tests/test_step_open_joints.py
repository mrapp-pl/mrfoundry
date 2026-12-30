"""The place where the faces of a STEP solid do not meet, in the import warning (issue #2525).

The elbow of the issue: OCCT joins the bend, the pipes and the flanges into a solid that it calls
closed and valid, but when the circle of the bend starts on its crown, the torus of the 40 mm bore
ends on the 50 mm circle of the outside. The files are made in ``tmp_path``, in millimeters.
"""

import math
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_Sewing,
    BRepBuilderAPI_Transform,
)
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeRevol
from OCP.gp import gp_Ax1, gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape, TopoDS_Shell

from mrfoundry.cad import StepReader
from mrfoundry.cad.solids import is_closed_solid, is_valid
from mrfoundry.cad.step_open_joints import OpenJoint, widest_open_joint
from mrfoundry.cad.tessellation import _to_edge
from mrfoundry.geometry.model_readers import SurfaceMeshReadResult
from mrfoundry.geometry.surface_mesh import ImportWarningCode

OUTER_RADIUS_MM = 50.0
INNER_RADIUS_MM = 40.0
BEND_RADIUS_MM = 75.0
PIPE_LENGTH_MM = 30.0
FLANGE_RADIUS_MM = 90.0
FLANGE_THICKNESS_MM = 20.0
# Where the circle that is revolved into the bend starts. The shape is the same for both.
SEAM_ON_CROWN = gp_Dir(0.0, 0.0, 1.0)
SEAM_ON_OUTSIDE = gp_Dir(1.0, 0.0, 0.0)
# End of the bend, and direction of the pipe that starts there.
ENDS = (
    ((BEND_RADIUS_MM, 0.0, 0.0), (0.0, -1.0, 0.0)),
    ((0.0, BEND_RADIUS_MM, 0.0), (-1.0, 0.0, 0.0)),
)
LID_GAP_MM = 2.0
LID_FACE = 5  # the top, in the order in which OCCT lists the faces of a box
ANGLE_RAD = 0.5
_to_shell = getattr(TopoDS, "Shell", None) or TopoDS.Shell_s
JOINT_TEXT = "faces of the model do not meet"


def _cylinder(end: int, start_mm: float, radius_mm: float, length_mm: float) -> TopoDS_Shape:
    """A cylinder along the pipe at ``end``, from ``start_mm`` after the bend."""
    point, direction = ENDS[end]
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
    for end in range(len(ENDS)):
        run = BRepAlgoAPI_Fuse(run, _cylinder(end, 0.0, radius_mm, straight_mm)).Shape()
    return run


def _elbow(seam: gp_Dir) -> TopoDS_Shape:
    body = _pipe_run(OUTER_RADIUS_MM, PIPE_LENGTH_MM, seam)
    for end in range(len(ENDS)):
        flange = _cylinder(end, PIPE_LENGTH_MM, FLANGE_RADIUS_MM, FLANGE_THICKNESS_MM)
        body = BRepAlgoAPI_Fuse(body, flange).Shape()
    bore = _pipe_run(INNER_RADIUS_MM, PIPE_LENGTH_MM + FLANGE_THICKNESS_MM, seam)
    return BRepAlgoAPI_Cut(body, bore).Shape()


def _cylinder_without_a_cap() -> TopoDS_Shape:
    """A solid with a hole in its shell; the side and the other cap share an edge and meet."""
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    explorer = TopExp_Explorer(BRepPrimAPI_MakeCylinder(30.0, 80.0).Shape(), TopAbs_FACE)
    faces = []
    while explorer.More():
        faces.append(explorer.Current())
        explorer.Next()
    for face in faces[:-1]:  # the side comes first, then the caps
        builder.Add(shell, face)
    return BRepBuilderAPI_MakeSolid(shell).Solid()


def _box_with_a_loose_lid(*, leave_out_a_side: bool = False) -> TopoDS_Shape:
    """A box sewn from its faces, with the lid ``LID_GAP_MM`` above the sides."""
    lift = gp_Trsf()
    lift.SetTranslation(gp_Vec(0.0, 0.0, LID_GAP_MM))
    sewing = BRepBuilderAPI_Sewing(2.0 * LID_GAP_MM)
    faces = TopExp_Explorer(
        BRepPrimAPI_MakeBox(gp_Pnt(200.0, 0.0, 0.0), 100.0, 100.0, 100.0).Shape(), TopAbs_FACE
    )
    index = 0
    while faces.More():
        face = faces.Current()
        if index == LID_FACE:
            face = BRepBuilderAPI_Transform(face, lift, True).Shape()
        if not (leave_out_a_side and index == 0):
            sewing.Add(face)
        index += 1
        faces.Next()
    sewing.Perform()
    shells = TopExp_Explorer(sewing.SewedShape(), TopAbs_SHELL)
    return BRepBuilderAPI_MakeSolid(_to_shell(shells.Current())).Solid()


def _loosen_every_edge(shape: TopoDS_Shape, tolerance: float) -> None:
    edges = TopExp_Explorer(shape, TopAbs_EDGE)
    while edges.More():
        BRep_Builder().UpdateEdge(_to_edge(edges.Current()), tolerance)
        edges.Next()


def _largest_tolerance(shape: TopoDS_Shape) -> float:
    tolerances: list[float] = []
    edges = TopExp_Explorer(shape, TopAbs_EDGE)
    while edges.More():
        tolerances.append(BRep_Tool.Tolerance_s(_to_edge(edges.Current())))
        edges.Next()
    return max(tolerances)


def _read(shape: TopoDS_Shape, folder: Path) -> SurfaceMeshReadResult:
    path = folder / "part.step"
    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    writer.Write(str(path))
    return StepReader().read(path, None)


def _not_watertight_message(result: SurfaceMeshReadResult) -> str:
    assert not result.mesh.is_watertight
    assert [warning.code for warning in result.warnings] == [ImportWarningCode.NOT_WATERTIGHT]
    return result.warnings[0].message


def test_the_warning_gives_the_gap_of_an_elbow_that_occt_calls_sound(tmp_path: Path) -> None:
    elbow = _elbow(SEAM_ON_CROWN)
    assert is_valid(elbow)
    assert is_closed_solid(elbow)

    result = _read(elbow, tmp_path)
    message = _not_watertight_message(result)

    assert message.startswith("the surface is not watertight (")
    assert JOINT_TEXT in message
    assert "measured in 'mm': the gap between them is 10 mm wide there" in message
    assert message.endswith("rebuild this joint in CAD")
    assert result.parameters["open_joint_gap_m"] == pytest.approx(
        1e-3 * (OUTER_RADIUS_MM - INNER_RADIUS_MM), rel=1e-6
    )
    # The point lies on the 50 mm circle at one of the two ends of the bend.
    x_mm, y_mm, z_mm = (
        1e3 * float(result.parameters[f"open_joint_{axis}_m"] or 0.0) for axis in "xyz"
    )
    along, across = min((abs(y_mm), x_mm), (abs(x_mm), y_mm))
    assert along == pytest.approx(0.0, abs=1e-3)
    assert math.hypot(across - BEND_RADIUS_MM, z_mm) == pytest.approx(OUTER_RADIUS_MM, abs=1e-3)


def test_the_same_elbow_with_faces_that_meet_gives_no_warning(tmp_path: Path) -> None:
    result = _read(_elbow(SEAM_ON_OUTSIDE), tmp_path)

    assert result.mesh.is_watertight
    assert result.warnings == ()
    assert not [name for name in result.parameters if name.startswith("open_joint")]


def test_a_missing_face_is_not_called_a_joint_that_does_not_meet() -> None:
    # In memory: OCCT reads an open solid from a file as a shell, which has no edges to measure.
    cylinder = _cylinder_without_a_cap()
    _loosen_every_edge(cylinder, 5.0)
    assert widest_open_joint(cylinder, 0.1, ANGLE_RAD) is None


def test_the_gap_is_measured_between_the_faces_not_from_the_edge() -> None:
    joint = widest_open_joint(_box_with_a_loose_lid(leave_out_a_side=True), 0.1, ANGLE_RAD)
    assert joint is not None
    assert joint.gap_m == pytest.approx(LID_GAP_MM, rel=1e-6)


def test_a_solid_with_a_closed_mesh_is_not_blamed_for_another_open_part(tmp_path: Path) -> None:
    box = _box_with_a_loose_lid()
    assert _read(box, tmp_path).mesh.is_watertight
    both = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(both)
    builder.Add(both, box)
    builder.Add(both, _cylinder_without_a_cap())

    assert JOINT_TEXT not in _not_watertight_message(_read(both, tmp_path))


def test_a_watertight_surface_is_not_searched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def search(*_args: object) -> None:
        raise AssertionError("the edges of a sound solid were measured")

    monkeypatch.setattr("mrfoundry.cad.step_reader.widest_open_joint", search)
    result = _read(BRepPrimAPI_MakeCylinder(30.0, 80.0).Shape(), tmp_path)
    assert result.mesh.is_watertight


def test_a_loose_tolerance_alone_is_no_gap() -> None:
    cylinder = BRepPrimAPI_MakeCylinder(30.0, 80.0).Shape()
    _loosen_every_edge(cylinder, 5.0)
    assert _largest_tolerance(cylinder) == 5.0
    assert widest_open_joint(cylinder, 0.1, ANGLE_RAD) is None


def test_a_gap_within_the_deflection_is_not_reported() -> None:
    elbow = _elbow(SEAM_ON_CROWN)  # in millimeters
    joint = widest_open_joint(elbow, 1.0, ANGLE_RAD)
    assert joint is not None
    assert widest_open_joint(elbow, 2.0 * joint.gap_m, ANGLE_RAD) is None


def test_the_place_is_in_the_unit_of_the_file_and_the_gap_in_millimeters() -> None:
    joint = OpenJoint(gap_m=0.0123456, point_m=(0.0254, -0.0508, 1e-19))
    message = joint.message("in", 0.0254)
    assert "near the point (1, -2, 0), measured in 'in'" in message
    assert "is 12.3 mm wide there" in message
