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
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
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
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Sphere
from OCP.gp import gp_Ax1, gp_Ax2, gp_Ax3, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d, gp_Trsf
from OCP.GProp import GProp_GProps
from OCP.Interface import Interface_Static
from OCP.Poly import Poly_Triangulation
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.StepGeom import StepGeom_SurfaceCurve
from OCP.StepShape import StepShape_EdgeCurve
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Face, TopoDS_Shape, TopoDS_Shell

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
MIRROR_NORMALS = [
    (0.0, 0.0, 1.0),
    (1.0, 1.0, 0.0),
    (1.0, 0.0, 1.0),
    (1.0, 2.0, 3.0),
    (3.0, 5.0, 8.0),
]
SOME_POSES = [POSES[0], POSES[2], POSES[3], POSES[10], POSES[11]]
# In these the default repair misplaces a face of the ball with one hole or one stalk.
POSES_FOR_ANOTHER_REPAIR = [POSES[2], POSES[11]]
RIGHT_REPAIR = {"FixDegeneratedMode": "0"}
# Puts every face of that ball where the file does, but BRepCheck finds the ball invalid.
INVALID_REPAIR = {"FixDegeneratedMode": "0", "FixAddPCurveMode": "0"}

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


def _mirrored(
    shape: TopoDS_Shape, normal: tuple[float, float, float] = (3.0, 5.0, 8.0)
) -> TopoDS_Shape:
    mirror = gp_Trsf()
    mirror.SetMirror(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(*normal)))
    return BRepBuilderAPI_Transform(shape, mirror, True).Shape()


def _two_holes_on_the_seam() -> TopoDS_Shape:
    upper, lower = _arm(0.0, 20.0, 0.005), _arm(0.0, -20.0, 0.005)
    return _cut(_cut(_ball(), upper), lower)


def _one_arm_volume_m3(joined: Callable[[TopoDS_Shape, TopoDS_Shape], TopoDS_Shape]) -> float:
    """The volume of the ball with one arm cut out of it or fused to it, from the geometry."""
    depth = math.sqrt(BALL_RADIUS_M**2 - ARM_RADIUS_M**2)
    height = BALL_RADIUS_M - depth
    cap = math.pi * height**2 * (3.0 * BALL_RADIUS_M - height) / 3.0
    ball = 4.0 / 3.0 * math.pi * BALL_RADIUS_M**3
    # The part of the arm inside the ball is a cylinder and a cap.
    inside = math.pi * ARM_RADIUS_M**2 * depth + cap
    if joined is _cut:
        return ball - inside
    return ball + math.pi * ARM_RADIUS_M**2 * ARM_LENGTH_M - inside


@contextmanager
def _writer_static(name: str, value: int) -> Iterator[None]:
    STEPControl_Writer()  # initializes the STEP statics
    previous = Interface_Static.IVal_s(name)
    assert Interface_Static.SetIVal_s(name, value)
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
    """Write ``shape`` with a box in one of ``TRIANGLE_FORMS`` as a second body of its last part.

    A compound is written as an assembly, with a part for each solid.
    """
    with _writer_static("write.step.assembly", 1):
        text = _written(shape, path).read_text()
    parts = re.findall(
        r"(#\d+) = ADVANCED_BREP_SHAPE_REPRESENTATION\('',\((#\d+),#\d+\),(#\d+)\)", text
    )
    representation, axes, context = parts[-1]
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

    read = read_step(_written(shape, tmp_path / "stalk.step"))

    assert volume_m3(read) == pytest.approx(_one_arm_volume_m3(_fused), rel=1e-6)


@pytest.mark.parametrize(("axis", "angle_deg"), POSES)
def test_a_ball_with_a_hole_across_its_seam_is_read(
    axis: tuple[float, float, float], angle_deg: float, tmp_path: Path
) -> None:
    shape = _turned(_cut(_ball(), _arm()), axis, angle_deg)

    read = read_step(_written(shape, tmp_path / "hole.step"))

    assert volume_m3(read) == pytest.approx(_one_arm_volume_m3(_cut), rel=1e-6)


@pytest.mark.parametrize("normal", MIRROR_NORMALS)
@pytest.mark.parametrize("joined", [_cut, _fused])
def test_a_mirrored_ball_with_one_hole_or_stalk_is_read(
    joined: Callable[[TopoDS_Shape, TopoDS_Shape], TopoDS_Shape],
    normal: tuple[float, float, float],
    tmp_path: Path,
) -> None:
    """Some poses are read right only without the parameter curves of the file (#2627)."""
    mirrored = _mirrored(joined(_ball(), _arm()), normal)

    volumes = [
        volume_m3(read_step(_written(_turned(mirrored, *pose), tmp_path / f"{index}.step")))
        for index, pose in enumerate(POSES)
    ]

    assert volumes == pytest.approx([_one_arm_volume_m3(joined)] * len(POSES), rel=1e-6)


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
        with _writer_static("write.surfacecurve.mode", 0):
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
    path = _written(_mirrored(_two_holes_on_the_seam()), tmp_path / "a.step")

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


def _boxes_and(shape: TopoDS_Shape, levels: int) -> TopoDS_Shape:
    """An exact box before ``shape``, in as many compounds inside one another as ``levels``."""
    both: TopoDS_Shape = shape
    for level in range(levels):
        corner = gp_Pnt(-0.2 - 0.1 * level, 0.0, 0.0)
        compound = TopoDS_Compound()
        builder = BRep_Builder()
        builder.MakeCompound(compound)
        builder.Add(compound, BRepPrimAPI_MakeBox(corner, 0.06, 0.05, 0.08).Shape())
        builder.Add(compound, both)
        both = compound
    return both


def _refused_without_another_repair(path: Path, monkeypatch: pytest.MonkeyPatch) -> bool:
    with monkeypatch.context() as patch:
        patch.setattr(step_face_sides, "_OTHER_REPAIRS", ())
        patch.setattr(step_face_sides, "_drop_parameter_curves", lambda _reader: False)
        # In this process: read_step reads in another one, without the change above.
        try:
            _read_step_in_process(path, None)
        except StepError as error:
            return "on the wrong side of their edges" in str(error)
    return False


@pytest.mark.parametrize("pose", POSES_FOR_ANOTHER_REPAIR)
@pytest.mark.parametrize("form", TRIANGLE_FORMS)
@pytest.mark.parametrize("joined", [_cut, _fused])
def test_a_body_of_triangles_does_not_stop_another_repair(
    joined: Callable[[TopoDS_Shape, TopoDS_Shape], TopoDS_Shape],
    form: str,
    pose: tuple[tuple[float, float, float], float],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """``BRepCheck`` finds a face without a surface invalid with every repair (#2626)."""
    ball = _turned(joined(_ball(), _arm()), *pose)
    path = _written_with_triangle_box(ball, tmp_path / "ball.step", form)
    assert _refused_without_another_repair(path, monkeypatch)

    read = read_step(path)

    expected = volume_m3(ball) + TRIANGLE_BOX_VOLUME_M3
    assert volume_m3(read) == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("form", TRIANGLE_FORMS)
def test_a_body_of_triangles_in_a_nested_assembly_does_not_stop_another_repair(
    form: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ball = _turned(_cut(_ball(), _arm()), *POSES_FOR_ANOTHER_REPAIR[0])
    shape = _boxes_and(ball, levels=2)
    path = _written_with_triangle_box(shape, tmp_path / "nested.step", form)
    # More uses than the three parts: there is an assembly inside the assembly.
    assert path.read_text().count("NEXT_ASSEMBLY_USAGE_OCCURRENCE") > 3
    assert _refused_without_another_repair(path, monkeypatch)

    read = read_step(path)

    expected = volume_m3(shape) + TRIANGLE_BOX_VOLUME_M3
    assert volume_m3(read) == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("form", ["solid", "shell"])
def test_a_body_with_some_faces_of_triangles_does_not_stop_another_repair(
    form: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """One face of the triangles is linked to a flat exact face, so it has a surface."""
    ball = _turned(_cut(_ball(), _arm()), *POSES_FOR_ANOTHER_REPAIR[0])
    path = _written_with_triangle_box(_boxes_and(ball, levels=1), tmp_path / "ball.step", form)
    text = path.read_text()
    exact_face = re.search(r"(#\d+) = ADVANCED_FACE", text)
    assert exact_face is not None
    path.write_text(text.replace("((0.,0.,-1.)),$,", f"((0.,0.,-1.)),{exact_face[1]},"))
    assert _refused_without_another_repair(path, monkeypatch)

    read = read_step(path)

    bodies = step_face_sides._bodies(read)
    counts = [
        (len(step_face_sides._parts(body, TopAbs_FACE)), len(step_face_sides._faces(body)))
        for body in bodies
    ]
    # All faces and those with a surface: the exact box, the ball with its hole, the triangles.
    assert counts == [(6, 6), (3, 3), (6, 1)]
    assert volume_m3(bodies[1]) == pytest.approx(volume_m3(ball), rel=1e-6)


@pytest.mark.parametrize(("repair", "valid"), [(RIGHT_REPAIR, True), (INVALID_REPAIR, False)])
def test_the_exact_faces_of_a_body_with_triangles_are_checked(
    repair: dict[str, str], valid: bool, tmp_path: Path
) -> None:
    ball = _turned(_cut(_ball(), _arm()), *POSES_FOR_ANOTHER_REPAIR[0])
    reader = STEPControl_Reader()
    reader.ReadFile(str(_written(ball, tmp_path / "ball.step")))
    # OCCT empties the model when one of its readers is deleted, so keep both.
    again = step_face_sides._transferred_again(reader, 1000.0, repair)
    builder = BRep_Builder()
    triangles = TopoDS_Face()
    builder.MakeFace(triangles, Poly_Triangulation(3, 1, False))
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    for face in (triangles, *step_face_sides._faces(again.OneShape())):
        builder.Add(shell, face)

    assert step_face_sides._is_valid(shell) is valid


@pytest.mark.parametrize("fault", ["invalid", "incomplete"])
@pytest.mark.parametrize("form", [None, *TRIANGLE_FORMS])
def test_another_repair_that_spoils_a_body_with_surfaces_is_not_accepted(
    form: str | None, fault: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The valid box comes first and must not decide for the ball.
    ball = _turned(_cut(_ball(), _arm()), *POSES_FOR_ANOTHER_REPAIR[0])
    shape = _boxes_and(ball, levels=1)
    path = tmp_path / "ball.step"
    if form is None:
        _written(shape, path)
    else:
        _written_with_triangle_box(shape, path, form)
    if fault == "invalid":
        monkeypatch.setattr(step_face_sides, "_OTHER_REPAIRS", (INVALID_REPAIR,))
        # The first repair without the parameter curves of the file.
        monkeypatch.setattr(step_face_sides, "_DEFAULT_REPAIR", INVALID_REPAIR)
    else:
        monkeypatch.setattr(step_face_sides, "_transfer_losses", lambda _reader: ["a lost face"])

    # In this process: read_step reads in another one, without the changes above.
    with pytest.raises(StepError, match="on the wrong side of their edges"):
        _read_step_in_process(path, None)


def _refused_with_the_parameter_curves(path: Path, monkeypatch: pytest.MonkeyPatch) -> bool:
    with monkeypatch.context() as patch:
        patch.setattr(step_face_sides, "_drop_parameter_curves", lambda _reader: False)
        # In this process: read_step reads in another one, without the change above.
        try:
            _read_step_in_process(path, None)
        except StepError as error:
            return "on the wrong side of their edges" in str(error)
    return False


@pytest.mark.parametrize("pose", [POSES[2], POSES[4]])
def test_each_repair_is_tried_without_the_parameter_curves(
    pose: tuple[tuple[float, float, float], float],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The first pose needs the second repair of that attempt and the other pose the third."""
    shape = _turned(_mirrored(_two_holes_on_the_seam(), (1.0, 0.0, 1.0)), *pose)
    assert _refused_with_the_parameter_curves(_written(shape, tmp_path / "a.step"), monkeypatch)

    _assert_read(shape, tmp_path / "a.step")


def test_the_parameter_curves_are_used_before_they_are_dropped(tmp_path: Path) -> None:
    """This ball with three holes is read right only with the curves."""
    three_holes = _cut(_two_holes_on_the_seam(), _arm(radius_m=0.004))

    _assert_read(_turned(_mirrored(three_holes), *POSES[12]), tmp_path / "a.step")


@pytest.mark.parametrize("form", TRIANGLE_FORMS)
@pytest.mark.parametrize("joined", [_cut, _fused])
def test_a_body_of_triangles_does_not_stop_the_read_without_parameter_curves(
    joined: Callable[[TopoDS_Shape, TopoDS_Shape], TopoDS_Shape],
    form: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    ball = _mirrored(joined(_ball(), _arm()))
    path = _written_with_triangle_box(ball, tmp_path / "ball.step", form)
    assert _refused_with_the_parameter_curves(path, monkeypatch)

    read = read_step(path)

    expected = _one_arm_volume_m3(joined) + TRIANGLE_BOX_VOLUME_M3
    assert volume_m3(read) == pytest.approx(expected, rel=1e-6)


def test_dropping_the_parameter_curves_keeps_the_entities_in_their_order(tmp_path: Path) -> None:
    """Later checks find an entity by its position in the file."""
    reader = STEPControl_Reader()
    reader.ReadFile(str(_written(_mirrored(_cut(_ball(), _arm())), tmp_path / "ball.step")))
    model = reader.WS().Model()
    before = [model.Value(index) for index in range(1, model.NbEntities() + 1)]
    edges = [entity for entity in before if isinstance(entity, StepShape_EdgeCurve)]
    assert any(isinstance(edge.EdgeGeometry(), StepGeom_SurfaceCurve) for edge in edges)

    assert step_face_sides._drop_parameter_curves(reader)

    after = [model.Value(index) for index in range(1, model.NbEntities() + 1)]
    assert len(after) == len(before)
    assert all(new is old for new, old in zip(after, before, strict=True))
    assert not any(isinstance(edge.EdgeGeometry(), StepGeom_SurfaceCurve) for edge in edges)
    # Nothing is left to drop, so another transfer would give the same shape.
    assert not step_face_sides._drop_parameter_curves(reader)


def _spherical_face(shape: TopoDS_Shape) -> TopoDS_Face:
    (face,) = (
        face
        for face in step_face_sides._faces(shape)
        if BRepAdaptor_Surface(face).GetType() == GeomAbs_Sphere
    )
    return face


def test_a_face_on_another_surface_does_not_stand_for_a_face_of_the_file() -> None:
    """Seen from the center, both spheres have the same hole."""
    axes = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 1.0, 0.0))
    cone = BRepPrimAPI_MakeCone(axes, 0.0, 0.5 * ARM_LENGTH_M, ARM_LENGTH_M).Shape()
    ball = _cut(_ball(), cone)
    shrink = gp_Trsf()
    shrink.SetScale(gp_Pnt(0.0, 0.0, 0.0), 0.5)
    face = _spherical_face(ball)
    smaller = _spherical_face(BRepBuilderAPI_Transform(ball, shrink, True).Shape())

    assert step_face_sides._misplaced_faces([face], [face]) == []
    assert step_face_sides._misplaced_faces([face], [smaller]) == [face]


@pytest.mark.parametrize(("part_of_first_step", "known"), [(0.99, True), (1.01, False)])
def test_an_edge_shorter_than_its_tolerance_allows_has_no_known_side(
    part_of_first_step: float, known: bool
) -> None:
    """The cap that a hole cuts out of a ball and the rest of the ball share one edge."""
    arm = _arm(90.0)
    cap = _spherical_face(BRepAlgoAPI_Common(_ball(), arm).Shape())
    rest = _spherical_face(_cut(_ball(), arm))
    ((edge),) = step_face_sides._parts(cap, TopAbs_EDGE)
    length_m = 2.0 * math.pi * ARM_RADIUS_M
    tolerance_m = part_of_first_step * length_m * step_face_sides._FIRST_STEP
    BRep_Builder().UpdateEdge(TopoDS.Edge(edge), tolerance_m)

    assert step_face_sides._misplaced_faces([cap], [rest]) == ([cap] if known else [])


def test_another_repair_without_a_shape_is_not_complete() -> None:
    # Without the check for it, looking for the bodies of the null shape crashes the interpreter.
    assert not step_face_sides._is_complete(STEPControl_Reader())
