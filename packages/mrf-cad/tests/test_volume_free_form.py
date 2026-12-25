"""``volume_m3`` of bodies whose faces are not planes, cylinders, cones, spheres or tori (#2658).

OCCT's fixed Gauss rule was up to 1 % off for primitives converted to NURBS and 6 % off for a
revolved spline.
"""

import itertools
import math
from collections.abc import Callable
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_NurbsConvert,
)
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeRevol,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.BRepTools import BRepTools
from OCP.collections import Array1_gp_Pnt, Array2_gp_Pnt
from OCP.Geom import Geom_BSplineCurve, Geom_Curve
from OCP.GeomAbs import GeomAbs_C2
from OCP.GeomAPI import GeomAPI_PointsToBSpline, GeomAPI_PointsToBSplineSurface
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pln, gp_Pnt, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.TopoDS import TopoDS_Compound, TopoDS_Edge, TopoDS_Face, TopoDS_Shape

from mrfoundry.cad import volume_m3
from mrfoundry.cad.step_io import STEP_VERIFY_RTOL, read_step, write_step


def _fixed_rule_volume_m3(shape: TopoDS_Shape) -> float:
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return float(properties.Mass())


def _drill(body: TopoDS_Shape, center: gp_Pnt, axis: gp_Dir, d_m: float) -> TopoDS_Shape:
    """Cut a hole of 0.3 m, longer than every body here, centered on ``center``."""
    start = center.Translated(gp_Vec(axis).Multiplied(-0.15))
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(start, axis), d_m / 2.0, 0.3).Shape()
    return BRepAlgoAPI_Cut(body, hole).Shape()


def _to_nurbs(shape: TopoDS_Shape) -> TopoDS_Shape:
    return BRepBuilderAPI_NurbsConvert(shape, True).Shape()


def _ball() -> TopoDS_Shape:
    return BRepPrimAPI_MakeSphere(0.03).Shape()


def _ball_with_hole() -> TopoDS_Shape:
    return _drill(_ball(), gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1), 0.02)


def _cone_with_blind_hole() -> TopoDS_Shape:
    """The body of the script in #2658, whose hole starts inside the cone."""
    axis = gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(1, 0.6, 0.2))
    hole = BRepPrimAPI_MakeCylinder(axis, 0.004, 0.06).Shape()
    return BRepAlgoAPI_Cut(BRepPrimAPI_MakeCone(0.03, 0.0, 0.05).Shape(), hole).Shape()


def _torus_with_hole() -> TopoDS_Shape:
    axis = gp_Ax2(gp_Pnt(0.04, 0, 0), gp_Dir(0.3, 0.2, 1))
    hole = BRepPrimAPI_MakeCylinder(axis, 0.004, 0.05).Shape()
    return BRepAlgoAPI_Cut(BRepPrimAPI_MakeTorus(0.04, 0.012).Shape(), hole).Shape()


def _cylinder_with_hole() -> TopoDS_Shape:
    body = BRepPrimAPI_MakeCylinder(0.025, 0.05).Shape()
    return _drill(body, gp_Pnt(0, 0, 0.025), gp_Dir(1, 0.6, 0.2), 0.008)


BODIES = pytest.mark.parametrize(
    "build",
    [_ball, _ball_with_hole, _cone_with_blind_hole, _torus_with_hole, _cylinder_with_hole],
)


@BODIES
def test_a_nurbs_body_has_the_volume_of_its_exact_surfaces(
    build: Callable[[], TopoDS_Shape],
) -> None:
    exact = build()
    nurbs = _to_nurbs(exact)

    expected_m3 = volume_m3(exact)
    assert volume_m3(nurbs) == pytest.approx(expected_m3, rel=STEP_VERIFY_RTOL)
    # The bodies are chosen so that the fixed rule fails; otherwise this test shows nothing.
    assert _fixed_rule_volume_m3(nurbs) != pytest.approx(expected_m3, rel=1e-4)


@BODIES
def test_a_body_with_exact_surfaces_keeps_its_volume(build: Callable[[], TopoDS_Shape]) -> None:
    body = build()

    assert volume_m3(body) == _fixed_rule_volume_m3(body)


def test_a_reversed_nurbs_ball_has_a_negative_volume() -> None:
    expected_m3 = -4.0 / 3.0 * math.pi * 0.03**3

    volume = volume_m3(_to_nurbs(_ball()).Reversed())

    assert volume == pytest.approx(expected_m3, rel=STEP_VERIFY_RTOL)


def test_a_slab_under_a_spline_surface_with_many_knots() -> None:
    """OCCT's ``VolumeProperties_s`` with a precision ignores the knots: 44 % off here."""
    count, side_m, thickness_m = 15, 0.6, 0.1
    points = Array2_gp_Pnt(1, count, 1, count)
    for i in range(count):
        for j in range(count):
            x, y = i / (count - 1), j / (count - 1)
            waves = 2.0 * math.pi * count / 6.0
            z_m = 0.05 + 0.01 * math.sin(waves * x) * math.cos(waves * y)
            points.SetValue(i + 1, j + 1, gp_Pnt(side_m * x, side_m * y, z_m))
    surface = GeomAPI_PointsToBSplineSurface(points, 3, 8, GeomAbs_C2, 1e-6).Surface()
    top = BRepBuilderAPI_MakeFace(surface, 1e-6).Face()
    slab = BRepPrimAPI_MakePrism(top, gp_Vec(0, 0, -thickness_m)).Shape()

    # The outline is a square and the thickness is constant along z.
    expected_m3 = side_m**2 * thickness_m
    assert volume_m3(slab) == pytest.approx(expected_m3, rel=STEP_VERIFY_RTOL)


def _wavy_curve() -> Geom_BSplineCurve:
    """Spline in the plane y = 0 from z = 0 to z = 0.1 m, with x near 0.05 m."""
    count = 60
    points = Array1_gp_Pnt(1, count + 1)
    for i in range(count + 1):
        x_m = 0.05 + 0.01 * math.sin(3.0 * 2.0 * math.pi * i / count)
        points.SetValue(i + 1, gp_Pnt(x_m, 0.0, 0.1 * i / count))
    return GeomAPI_PointsToBSpline(points, 3, 8, GeomAbs_C2, 1e-7).Curve()


def _profile(curve: Geom_Curve) -> TopoDS_Face:
    """The face between the z axis and ``curve``."""

    def line(start: gp_Pnt, end: gp_Pnt) -> TopoDS_Edge:
        return BRepBuilderAPI_MakeEdge(start, end).Edge()

    first, last = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
    low, high = gp_Pnt(0, 0, first.Z()), gp_Pnt(0, 0, last.Z())
    wire = BRepBuilderAPI_MakeWire()
    for edge in (
        BRepBuilderAPI_MakeEdge(curve).Edge(),
        line(last, high),
        line(high, low),
        line(low, first),
    ):
        wire.Add(edge)
    return BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()


def _integral_dz(curve: Geom_Curve, of_x: Callable[[float], float]) -> float:
    """Integral of ``of_x(x)`` over z along ``curve``, by the trapezoidal rule."""
    steps = 20_000
    start, end = curve.FirstParameter(), curve.LastParameter()
    points = [curve.Value(start + (end - start) * i / steps) for i in range(steps + 1)]
    return math.fsum(
        (of_x(a.X()) + of_x(b.X())) / 2.0 * (b.Z() - a.Z()) for a, b in itertools.pairwise(points)
    )


def test_an_extruded_spline_profile() -> None:
    curve = _wavy_curve()
    body = BRepPrimAPI_MakePrism(_profile(curve), gp_Vec(0, 0.08, 0)).Shape()

    expected_m3 = 0.08 * _integral_dz(curve, lambda x_m: x_m)
    assert abs(volume_m3(body)) == pytest.approx(expected_m3, rel=STEP_VERIFY_RTOL)


def test_a_revolved_spline_profile() -> None:
    curve = _wavy_curve()
    z_axis = gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
    body = BRepPrimAPI_MakeRevol(_profile(curve), z_axis).Shape()

    expected_m3 = _integral_dz(curve, lambda x_m: math.pi * x_m * x_m)
    assert abs(volume_m3(body)) == pytest.approx(expected_m3, rel=STEP_VERIFY_RTOL)


def test_a_nurbs_body_keeps_its_volume_through_a_step_file(tmp_path: Path) -> None:
    """With the fixed rule the two volumes differed by 5e-6, more than ``verify`` allows."""
    body = _to_nurbs(_cone_with_blind_hole())
    path = tmp_path / "cone.step"
    # Not ``verify=True``: it still refuses this file for its area, which has the same error.
    write_step(body, path, verify=False)

    assert volume_m3(read_step(path)) == pytest.approx(volume_m3(body), rel=STEP_VERIFY_RTOL)


def test_an_unbounded_face_does_not_start_the_adaptive_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """That integration does not return for an unbounded face, so it must not be called."""

    def fail(*args: object) -> float:
        raise AssertionError("adaptive integration of an unbounded face")

    body = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(body)
    builder.Add(body, _to_nurbs(BRepPrimAPI_MakeBox(0.1, 0.1, 0.1).Shape()))
    plane = gp_Pln(gp_Pnt(0.1, 0.2, 0.3), gp_Dir(1, 2, 3))
    builder.Add(body, BRepBuilderAPI_MakeFace(plane).Shape())
    monkeypatch.setattr(BRepGProp, "VolumePropertiesGK_s", fail)

    assert volume_m3(body) == pytest.approx(1e-3, rel=STEP_VERIFY_RTOL)


def test_a_body_of_triangles_next_to_a_nurbs_body_is_counted() -> None:
    """The adaptive integration leaves out faces that have triangles and no surface."""
    triangles = BRepPrimAPI_MakeBox(0.1, 0.1, 0.1).Shape()
    BRepMesh_IncrementalMesh(triangles, 0.001)
    BRepTools.CleanGeometry_s(triangles)
    body = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(body)
    builder.Add(body, triangles)
    builder.Add(body, _to_nurbs(BRepPrimAPI_MakeBox(gp_Pnt(1, 0, 0), 0.1, 0.1, 0.1).Shape()))

    assert volume_m3(body) == pytest.approx(2e-3, rel=STEP_VERIFY_RTOL)


@pytest.mark.parametrize(("error", "density"), [(-1.0, 2.0), (math.nan, 2.0), (0.0, math.inf)])
def test_a_failed_adaptive_integration_falls_back_to_the_fixed_rule(
    monkeypatch: pytest.MonkeyPatch, error: float, density: float
) -> None:
    ball = _to_nurbs(_ball())
    fixed_m3 = _fixed_rule_volume_m3(ball)

    def fail(shape: TopoDS_Shape, properties: GProp_GProps, *args: object) -> float:
        fixed = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, fixed)
        properties.Add(fixed, density)  # a wrong volume: twice the fixed one, or infinite
        return error

    monkeypatch.setattr(BRepGProp, "VolumePropertiesGK_s", fail)

    assert volume_m3(ball) == fixed_m3
