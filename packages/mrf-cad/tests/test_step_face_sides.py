"""A face of a STEP file is read on the right side of its edges, or the file is refused (#2419).

Every file is a fictitious solid written by OCCT, whose reader misplaced faces of such files.
"""

import math
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_Transform,
)
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.Geom import Geom_CylindricalSurface
from OCP.Geom2d import Geom2d_Line
from OCP.GeomAbs import GeomAbs_Circle
from OCP.gp import gp_Ax1, gp_Ax2, gp_Ax3, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d, gp_Trsf
from OCP.GProp import GProp_GProps
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape

from mrfoundry.cad import StepError, read_step, step_face_sides, volume_m3
from mrfoundry.cad.step_read import _read_step_in_process

BALL_RADIUS_M = 0.03
ARM_RADIUS_M = 0.01
ARM_LENGTH_M = 0.06

# Axis and angle in degrees. A turn moves the seam of the ball, but not the shape.
POSES: list[tuple[tuple[float, float, float], float]] = [
    ((0.0, 0.0, 1.0), 0.0),
    ((0.0, 0.0, 1.0), 0.5),
    ((0.0, 0.0, 1.0), 15.0),
    ((0.0, 0.0, 1.0), 90.0),
    ((0.0, 0.0, 1.0), 137.0),
    ((0.0, 0.0, 1.0), 270.0),
    ((1.0, 0.0, 0.0), 15.0),
    ((1.0, 0.0, 0.0), 200.0),
    ((0.0, 1.0, 0.0), 15.0),
    ((0.0, 1.0, 0.0), 90.0),
    ((1.0, 2.0, 3.0), 40.0),
    ((-2.0, 1.0, 0.5), 110.0),
    ((1.0, -1.0, 1.0), 250.0),
]
SOME_POSES = [POSES[0], POSES[2], POSES[3], POSES[10], POSES[11]]

# A box of 60 x 50 x 80 mm next to the ball, as triangles without a surface (AP242).
TRIANGLE_BOX_VOLUME_M3 = 0.06 * 0.05 * 0.08
TRIANGLE_BOX = """\
#9510=COORDINATES_LIST('',8,((200.,0.,0.),(260.,0.,0.),(260.,50.,0.),(200.,50.,0.),
(200.,0.,80.),(260.,0.,80.),(260.,50.,80.),(200.,50.,80.)));
#9520=TRIANGULATED_FACE('',#9510,8,((0.,0.,-1.)),$,(1,2,3,4,5,6,7,8),((1,3,2),(1,4,3)));
#9521=TRIANGULATED_FACE('',#9510,8,((0.,0.,1.)),$,(1,2,3,4,5,6,7,8),((5,6,7),(5,7,8)));
#9522=TRIANGULATED_FACE('',#9510,8,((0.,-1.,0.)),$,(1,2,3,4,5,6,7,8),((1,2,6),(1,6,5)));
#9523=TRIANGULATED_FACE('',#9510,8,((0.,1.,0.)),$,(1,2,3,4,5,6,7,8),((4,7,3),(4,8,7)));
#9524=TRIANGULATED_FACE('',#9510,8,((-1.,0.,0.)),$,(1,2,3,4,5,6,7,8),((1,5,8),(1,8,4)));
#9525=TRIANGULATED_FACE('',#9510,8,((1.,0.,0.)),$,(1,2,3,4,5,6,7,8),((2,3,7),(2,7,6)));
"""
TRIANGLE_BOX_FACES = "#9520,#9521,#9522,#9523,#9524,#9525"
# The item that holds the triangles, and the references to it in the representation.
TRIANGLE_FORMS = {
    "solid": (f"#9530=TESSELLATED_SOLID('',({TRIANGLE_BOX_FACES}),$);\n", "#9530"),
    "shell": (f"#9530=TESSELLATED_SHELL('',({TRIANGLE_BOX_FACES}),$);\n", "#9530"),
    "faces": ("", TRIANGLE_BOX_FACES),
}


def _area_m2(shape: TopoDS_Shape) -> float:
    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, properties)
    return float(properties.Mass())


def _ball() -> TopoDS_Shape:
    return BRepPrimAPI_MakeSphere(BALL_RADIUS_M).Shape()


def _arm(
    azimuth_deg: float = 0.0, elevation_deg: float = 0.0, radius_m: float = ARM_RADIUS_M
) -> TopoDS_Shape:
    """A cylinder from the origin; at azimuth 0 it crosses the seam of the ball."""
    azimuth, elevation = math.radians(azimuth_deg), math.radians(elevation_deg)
    direction = gp_Dir(
        math.cos(azimuth) * math.cos(elevation),
        math.sin(azimuth) * math.cos(elevation),
        math.sin(elevation),
    )
    axes = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), direction)
    return BRepPrimAPI_MakeCylinder(axes, radius_m, ARM_LENGTH_M).Shape()


def _fused(first: TopoDS_Shape, second: TopoDS_Shape) -> TopoDS_Shape:
    return BRepAlgoAPI_Fuse(first, second).Shape()


def _cut(first: TopoDS_Shape, second: TopoDS_Shape) -> TopoDS_Shape:
    return BRepAlgoAPI_Cut(first, second).Shape()


def _turned(
    shape: TopoDS_Shape, axis: tuple[float, float, float], angle_deg: float
) -> TopoDS_Shape:
    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(*axis)), math.radians(angle_deg))
    return BRepBuilderAPI_Transform(shape, turn, True).Shape()


def _mirrored(shape: TopoDS_Shape) -> TopoDS_Shape:
    mirror = gp_Trsf()
    mirror.SetMirror(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(3.0, 5.0, 8.0)))
    return BRepBuilderAPI_Transform(shape, mirror, True).Shape()


def _two_holes_on_the_seam() -> TopoDS_Shape:
    upper, lower = _arm(0.0, 20.0, 0.005), _arm(0.0, -20.0, 0.005)
    return _cut(_cut(_ball(), upper), lower)


@contextmanager
def _without_parameter_curves() -> Iterator[None]:
    STEPControl_Writer()  # initializes the STEP statics
    name = "write.surfacecurve.mode"
    previous = Interface_Static.IVal_s(name)
    assert Interface_Static.SetIVal_s(name, 0)
    try:
        yield
    finally:
        Interface_Static.SetIVal_s(name, previous)


def _written(shape: TopoDS_Shape, path: Path) -> Path:
    """Write with OCCT itself: ``write_step`` reads the file back and would fail first."""
    writer = STEPControl_Writer()
    writer.Model().SetLocalLengthUnit(1000.0)
    writer.Transfer(shape, STEPControl_AsIs)
    writer.Write(str(path))
    return path


def _written_with_triangle_box(shape: TopoDS_Shape, path: Path, form: str) -> Path:
    """Write ``shape`` and, as a second body of the part, a box in one of ``TRIANGLE_FORMS``."""
    text = _written(shape, path).read_text()
    found = re.search(
        r"(#\d+) = ADVANCED_BREP_SHAPE_REPRESENTATION\('',\((#\d+),#\d+\),(#\d+)\)", text
    )
    assert found is not None
    representation, axes, context = found.groups()
    holder, items = TRIANGLE_FORMS[form]
    head, end, tail = text.rpartition("ENDSEC;")
    path.write_text(
        f"{head}{TRIANGLE_BOX}{holder}"
        f"#9600=TESSELLATED_SHAPE_REPRESENTATION('',({axes},{items}),{context});\n"
        f"#9601=SHAPE_REPRESENTATION_RELATIONSHIP('','',{representation},#9600);\n"
        f"{end}{tail}"
    )
    return path


def _assert_read(shape: TopoDS_Shape, path: Path) -> None:
    read = read_step(_written(shape, path))
    # OCCT fits the edges of a boolean operation to about 1e-7 m, far below 1e-4 of these sizes.
    assert volume_m3(read) == pytest.approx(volume_m3(shape), rel=1e-4)
    assert _area_m2(read) == pytest.approx(_area_m2(shape), rel=1e-4)


def _assert_read_or_refused(shape: TopoDS_Shape, path: Path) -> None:
    try:
        read_step(_written(shape, path))
    except StepError as error:
        message = str(error)
    else:
        _assert_read(shape, path)
        return
    assert "on the wrong side of their edges" in message


@pytest.mark.parametrize(("axis", "angle_deg"), POSES)
def test_a_ball_with_a_stalk_across_its_seam_is_read(
    axis: tuple[float, float, float], angle_deg: float, tmp_path: Path
) -> None:
    shape = _turned(_fused(_ball(), _arm()), axis, angle_deg)
    # The ball, and the arm without the part of it inside the ball: a cylinder and a cap.
    depth = math.sqrt(BALL_RADIUS_M**2 - ARM_RADIUS_M**2)
    height = BALL_RADIUS_M - depth
    cap = math.pi * height**2 * (3.0 * BALL_RADIUS_M - height) / 3.0
    ball = 4.0 / 3.0 * math.pi * BALL_RADIUS_M**3
    expected = ball + math.pi * ARM_RADIUS_M**2 * (ARM_LENGTH_M - depth) - cap

    read = read_step(_written(shape, tmp_path / "stalk.step"))

    assert volume_m3(read) == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize(("axis", "angle_deg"), POSES)
def test_a_ball_with_a_hole_across_its_seam_is_read(
    axis: tuple[float, float, float], angle_deg: float, tmp_path: Path
) -> None:
    shape = _turned(_cut(_ball(), _arm()), axis, angle_deg)
    depth = math.sqrt(BALL_RADIUS_M**2 - ARM_RADIUS_M**2)
    height = BALL_RADIUS_M - depth
    cap = math.pi * height**2 * (3.0 * BALL_RADIUS_M - height) / 3.0
    ball = 4.0 / 3.0 * math.pi * BALL_RADIUS_M**3
    expected = ball - math.pi * ARM_RADIUS_M**2 * depth - cap

    read = read_step(_written(shape, tmp_path / "hole.step"))

    assert volume_m3(read) == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize(("axis", "angle_deg"), SOME_POSES)
def test_a_wrong_side_is_never_read_without_an_error(
    axis: tuple[float, float, float], angle_deg: float, tmp_path: Path
) -> None:
    """Solids that OCCT also misreads as the rest of the surface, not only as twice a part."""
    wedge = BRepPrimAPI_MakeSphere(BALL_RADIUS_M, math.pi / 2.0).Shape()
    shapes = {
        "two-holes": _two_holes_on_the_seam(),
        "mirrored": _mirrored(_cut(_ball(), _arm())),
        "wedge": _cut(wedge, _arm(0.0, 30.0, 0.006)),
        "two-arms": _fused(_fused(_ball(), _arm()), _arm(180.0, 0.0, 0.008)),
    }
    for name, shape in shapes.items():
        turned = _turned(shape, axis, angle_deg)
        _assert_read_or_refused(turned, tmp_path / f"{name}.step")
        with _without_parameter_curves():
            _assert_read_or_refused(turned, tmp_path / f"{name}-no-curves.step")


@pytest.mark.parametrize("mold_seam_deg", [0.0, 180.0])
@pytest.mark.parametrize("joined", [_cut, _fused])
def test_a_mold_with_the_same_face_does_not_hide_a_misread_casting(
    joined: Callable[[TopoDS_Shape, TopoDS_Shape], TopoDS_Shape],
    mold_seam_deg: float,
    tmp_path: Path,
) -> None:
    casting = joined(_ball(), _arm())
    core = joined(_turned(_ball(), (0.0, 0.0, 1.0), mold_seam_deg), _arm())
    box = BRepPrimAPI_MakeBox(gp_Pnt(-0.08, -0.08, -0.08), 0.16, 0.16, 0.16).Shape()
    both = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(both)
    for solid in (casting, _cut(box, core)):
        builder.Add(both, solid)

    for index, pose in enumerate(SOME_POSES):
        _assert_read(_turned(both, *pose), tmp_path / f"{index}.step")


def test_a_face_that_no_repair_reads_right_is_refused_with_a_way_out(tmp_path: Path) -> None:
    path = _written(_turned(_two_holes_on_the_seam(), (0.0, 0.0, 1.0), 90.0), tmp_path / "a.step")

    with pytest.raises(StepError) as raised:
        read_step(path)

    message = str(raised.value)
    assert "on the wrong side of their edges (1 found, first: a spherical face)" in message
    assert "export the model as STL instead" in message
    assert str(path) in message


@pytest.mark.parametrize("azimuth_deg", [0.0, 90.0])
@pytest.mark.parametrize("kind", ["cylinder", "cone", "torus"])
def test_a_boss_and_a_hole_on_other_closed_surfaces_are_read(
    kind: str, azimuth_deg: float, tmp_path: Path
) -> None:
    base = {
        "cylinder": lambda: BRepPrimAPI_MakeCylinder(0.025, 0.05).Shape(),
        "cone": lambda: BRepPrimAPI_MakeCone(0.03, 0.0, 0.05).Shape(),
        "torus": lambda: BRepPrimAPI_MakeTorus(0.04, 0.012).Shape(),
    }[kind]()
    arm = _arm(azimuth_deg, 10.0, 0.004)
    for name, shape in {"plain": base, "boss": _fused(base, arm), "hole": _cut(base, arm)}.items():
        for index, pose in enumerate(SOME_POSES):
            _assert_read(_turned(shape, *pose), tmp_path / f"{name}-{index}.step")


def test_a_fillet_whose_loop_occt_writes_backward_is_read(tmp_path: Path) -> None:
    """The torus at the lower end of the hole has left-handed axes."""
    box = BRepPrimAPI_MakeBox(gp_Pnt(-0.02, -0.02, 0.0), 0.04, 0.04, 0.02).Shape()
    axes = gp_Ax2(gp_Pnt(0.0, 0.0, -0.02), gp_Dir(0.0, 0.0, 1.0))
    plate = _cut(box, BRepPrimAPI_MakeCylinder(axes, 0.006, 0.1).Shape())
    fillet = BRepFilletAPI_MakeFillet(plate)
    circles: list[TopoDS_Shape] = []
    edges = TopExp_Explorer(plate, TopAbs_EDGE)
    while edges.More():
        edge = TopoDS.Edge(edges.Current())
        is_circle = BRepAdaptor_Curve(edge).GetType() == GeomAbs_Circle
        if is_circle and not any(edge.IsSame(other) for other in circles):
            circles.append(edge)
            fillet.Add(0.001, edge)
        edges.Next()
    assert len(circles) == 2

    _assert_read(fillet.Shape(), tmp_path / "fillet.step")


def test_a_face_that_winds_around_a_cylinder_more_than_once_is_read(tmp_path: Path) -> None:
    """It spans more than a period of the surface, but covers no point twice."""
    radius_m, turns, width_m = 0.02, 1.5, 0.004
    cylinder = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), radius_m)
    around, rise_m = turns * 2.0 * math.pi, turns * 0.01
    corners = [(0.0, 0.0), (around, rise_m), (around, rise_m + width_m), (0.0, width_m)]
    wire = BRepBuilderAPI_MakeWire()
    for (u0, v0), (u1, v1) in zip(corners, corners[1:] + corners[:1], strict=True):
        line = Geom2d_Line(gp_Pnt2d(u0, v0), gp_Dir2d(u1 - u0, v1 - v0))
        length = math.hypot(u1 - u0, v1 - v0)
        wire.Add(BRepBuilderAPI_MakeEdge(line, cylinder, 0.0, length).Edge())
    band = BRepBuilderAPI_MakeFace(cylinder, wire.Wire()).Face()
    BRepLib.BuildCurves3d_s(band)

    read = read_step(_written(band, tmp_path / "band.step"))

    assert _area_m2(read) == pytest.approx(around * radius_m * width_m, rel=1e-6)


@pytest.mark.parametrize("form", TRIANGLE_FORMS)
@pytest.mark.parametrize("joined", [_cut, _fused])
def test_a_body_of_triangles_does_not_stop_another_repair(
    joined: Callable[[TopoDS_Shape, TopoDS_Shape], TopoDS_Shape], form: str, tmp_path: Path
) -> None:
    """``BRepCheck`` finds a face without a surface invalid with every repair (#2626)."""
    for index, pose in enumerate(SOME_POSES):
        ball = _turned(joined(_ball(), _arm()), *pose)
        path = _written_with_triangle_box(ball, tmp_path / f"{index}.step", form)

        read = read_step(path)

        expected = volume_m3(ball) + TRIANGLE_BOX_VOLUME_M3
        assert volume_m3(read) == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("fault", ["invalid", "incomplete"])
@pytest.mark.parametrize("form", [None, *TRIANGLE_FORMS])
def test_another_repair_that_spoils_a_body_with_surfaces_is_not_accepted(
    form: str | None, fault: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ball = _turned(_cut(_ball(), _arm()), (0.0, 0.0, 1.0), 15.0)
    path = tmp_path / "ball.step"
    if form is None:
        _written(ball, path)
    else:
        _written_with_triangle_box(ball, path, form)
    if fault == "invalid":
        # Every face is where the file puts it, but BRepCheck finds the ball invalid.
        repair = {"FixDegeneratedMode": "0", "FixAddPCurveMode": "0"}
        monkeypatch.setattr(step_face_sides, "_OTHER_REPAIRS", (repair,))
    else:
        monkeypatch.setattr(step_face_sides, "_transfer_losses", lambda _reader: ["a lost face"])

    # In this process: read_step reads in another one, without the changes above.
    with pytest.raises(StepError, match="on the wrong side of their edges"):
        _read_step_in_process(path, None)
