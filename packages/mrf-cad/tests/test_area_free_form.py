"""``area_m2`` of bodies whose faces are not planes, cylinders, cones, spheres or tori (#2710).

OCCT's fixed Gauss rule was up to 0.4 % off for primitives with holes converted to NURBS, and
``verify_step_file`` refused good STEP files because of it.
"""

import itertools
import math
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_NurbsConvert,
    BRepBuilderAPI_Transform,
)
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeRevol,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.collections import Array1_gp_Pnt, Array2_gp_Pnt
from OCP.Geom import Geom_BezierSurface, Geom_BSplineCurve, Geom_OffsetSurface
from OCP.GeomAbs import GeomAbs_C2
from OCP.GeomAPI import GeomAPI_PointsToBSpline, GeomAPI_PointsToBSplineSurface
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_DomainError
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound, TopoDS_Face, TopoDS_Shape

from mrfoundry.cad import area_m2, solids
from mrfoundry.cad.step_io import (
    STEP_VERIFY_RTOL,
    StepVerificationError,
    verify_step_file,
    write_step,
)


def _fixed_rule_area_m2(shape: TopoDS_Shape) -> float:
    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, properties)
    return float(properties.Mass())


def _cut_hole(
    body: TopoDS_Shape, start: gp_Pnt, axis: gp_Dir, r_m: float, length_m: float
) -> TopoDS_Shape:
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(start, axis), r_m, length_m).Shape()
    return BRepAlgoAPI_Cut(body, hole).Shape()


def _to_nurbs(shape: TopoDS_Shape) -> TopoDS_Shape:
    return BRepBuilderAPI_NurbsConvert(shape, True).Shape()


def _ball() -> TopoDS_Shape:
    return BRepPrimAPI_MakeSphere(0.03).Shape()


def _ball_with_hole() -> TopoDS_Shape:
    return _cut_hole(_ball(), gp_Pnt(0, 0, -0.1), gp_Dir(0, 0, 1), 0.01, 0.2)


def _ball_with_tilted_hole() -> TopoDS_Shape:
    return _cut_hole(_ball(), gp_Pnt(0, 0, -0.1), gp_Dir(0, 0.05, 1), 0.007, 0.3)


def _cone_with_blind_hole() -> TopoDS_Shape:
    """The body of the script in #2658, whose hole starts inside the cone."""
    cone = BRepPrimAPI_MakeCone(0.03, 0.0, 0.05).Shape()
    return _cut_hole(cone, gp_Pnt(0, 0, 0), gp_Dir(1, 0.6, 0.2), 0.004, 0.06)


def _torus_with_hole() -> TopoDS_Shape:
    torus = BRepPrimAPI_MakeTorus(0.04, 0.012).Shape()
    return _cut_hole(torus, gp_Pnt(0.04, 0, 0), gp_Dir(0.3, 0.2, 1), 0.004, 0.05)


def _cylinder_with_blind_hole() -> TopoDS_Shape:
    cylinder = BRepPrimAPI_MakeCylinder(0.025, 0.05).Shape()
    return _cut_hole(cylinder, gp_Pnt(0, 0, 0), gp_Dir(1, 0.6, 0.2), 0.004, 0.06)


BODIES = pytest.mark.parametrize(
    "build",
    [
        _ball,
        _ball_with_hole,
        _cone_with_blind_hole,
        _torus_with_hole,
        _cylinder_with_blind_hole,
    ],
)


@BODIES
def test_a_nurbs_body_has_the_area_of_its_exact_surfaces(
    build: Callable[[], TopoDS_Shape],
) -> None:
    exact = build()
    nurbs = _to_nurbs(exact)

    expected_m2 = area_m2(exact)
    assert area_m2(nurbs) == pytest.approx(expected_m2, rel=STEP_VERIFY_RTOL)
    # The bodies are chosen so that the fixed rule fails; otherwise this test shows nothing.
    assert _fixed_rule_area_m2(nurbs) != pytest.approx(expected_m2, rel=1e-4)


@BODIES
def test_a_body_with_exact_surfaces_keeps_its_area(build: Callable[[], TopoDS_Shape]) -> None:
    body = build()

    assert area_m2(body) == _fixed_rule_area_m2(body)


@pytest.mark.parametrize("build", [_ball_with_tilted_hole, _cone_with_blind_hole])
def test_a_nurbs_body_that_was_refused_passes_the_step_check(
    build: Callable[[], TopoDS_Shape], tmp_path: Path
) -> None:
    """The fixed rule gave areas that differ by 6e-6 and 3e-5 before and after the file."""
    write_step(_to_nurbs(build()), tmp_path / "body.step", verify=True)


def test_a_nurbs_body_with_another_area_is_still_refused(tmp_path: Path) -> None:
    path = tmp_path / "body.step"
    write_step(_to_nurbs(BRepPrimAPI_MakeSphere(0.03 * (1 + 2e-6)).Shape()), path, verify=False)

    with pytest.raises(StepVerificationError, match="area"):
        verify_step_file(_to_nurbs(_ball()), path)


def _wavy_curve() -> Geom_BSplineCurve:
    """Spline in the plane y = 0 from z = 0 to z = 0.1 m, with x near 0.05 m."""
    count = 60
    points = Array1_gp_Pnt(1, count + 1)
    for i in range(count + 1):
        x_m = 0.05 + 0.01 * math.sin(3.0 * 2.0 * math.pi * i / count)
        points.SetValue(i + 1, gp_Pnt(x_m, 0.0, 0.1 * i / count))
    return GeomAPI_PointsToBSpline(points, 3, 8, GeomAbs_C2, 1e-7).Curve()


def _profile(curve: Geom_BSplineCurve) -> TopoDS_Face:
    """The face between the z axis and ``curve``."""
    first, last = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
    low, high = gp_Pnt(0, 0, first.Z()), gp_Pnt(0, 0, last.Z())
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(curve).Edge())
    for start, end in ((last, high), (high, low), (low, first)):
        wire.Add(BRepBuilderAPI_MakeEdge(start, end).Edge())
    return BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()


def _sum_along(curve: Geom_BSplineCurve, part: Callable[[gp_Pnt, gp_Pnt], float]) -> float:
    steps = 20_000
    start, end = curve.FirstParameter(), curve.LastParameter()
    points = [curve.Value(start + (end - start) * i / steps) for i in range(steps + 1)]
    return math.fsum(part(a, b) for a, b in itertools.pairwise(points))


@pytest.mark.parametrize("nurbs", [False, True])
def test_an_extruded_spline_profile(nurbs: bool) -> None:
    """Without the conversion, the flat ends have a spline as an edge."""
    curve, width_m = _wavy_curve(), 0.08
    body = BRepPrimAPI_MakePrism(_profile(curve), gp_Vec(0, width_m, 0)).Shape()

    end_m2 = _sum_along(curve, lambda a, b: (a.X() + b.X()) / 2.0 * (b.Z() - a.Z()))
    x_ends_m = curve.StartPoint().X() + curve.EndPoint().X()
    outline_m = _sum_along(curve, lambda a, b: a.Distance(b)) + x_ends_m + 0.1
    expected_m2 = 2.0 * end_m2 + width_m * outline_m
    assert area_m2(_to_nurbs(body) if nurbs else body) == pytest.approx(
        expected_m2, rel=STEP_VERIFY_RTOL
    )


@pytest.mark.parametrize("nurbs", [False, True])
def test_a_revolved_spline_profile(nurbs: bool) -> None:
    curve = _wavy_curve()
    z_axis = gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
    body = BRepPrimAPI_MakeRevol(_profile(curve), z_axis).Shape()

    side_m2 = _sum_along(curve, lambda a, b: math.pi * (a.X() + b.X()) * a.Distance(b))
    ends_m2 = math.pi * (curve.StartPoint().X() ** 2 + curve.EndPoint().X() ** 2)
    assert area_m2(_to_nurbs(body) if nurbs else body) == pytest.approx(
        side_m2 + ends_m2, rel=STEP_VERIFY_RTOL
    )


def _saddle_poles(half_m: float) -> Array2_gp_Pnt:
    """Poles of z = x y / 1 m over a square."""
    poles = Array2_gp_Pnt(1, 2, 1, 2)
    for i, x_m in enumerate((-half_m, half_m), start=1):
        for j, y_m in enumerate((-half_m, half_m), start=1):
            poles.SetValue(i, j, gp_Pnt(x_m, y_m, x_m * y_m))
    return poles


def _saddle_area_m2(half_m: float) -> float:
    """Integral of sqrt(1 + x^2 + y^2) over the square, by the midpoint rule."""
    count = 1000
    step = half_m / count
    squares = [((i + 0.5) * step) ** 2 for i in range(count)]
    return 4.0 * step * step * math.fsum(math.sqrt(1.0 + x + y) for x in squares for y in squares)


def test_a_bezier_face() -> None:
    face = BRepBuilderAPI_MakeFace(Geom_BezierSurface(_saddle_poles(0.8)), 1e-6).Face()

    assert area_m2(face) == pytest.approx(_saddle_area_m2(0.8), rel=STEP_VERIFY_RTOL)


def test_an_offset_face() -> None:
    """An offset by d changes the area by -2 H d + K d^2 per area; H and K from z = x y."""
    half_m, offset_m = 0.5, 0.05
    surface = Geom_OffsetSurface(Geom_BezierSurface(_saddle_poles(half_m)), offset_m)
    face = BRepBuilderAPI_MakeFace(surface, 1e-6).Face()

    count = 400
    step = 2.0 * half_m / count
    centers = [-half_m + (i + 0.5) * step for i in range(count)]
    expected_m2 = 0.0
    for x in centers:
        for y in centers:
            metric = 1.0 + x * x + y * y
            # H = -x y / metric^1.5 and K = -1 / metric^2; H is odd, so its sign cancels.
            mean, gauss = -x * y / metric**1.5, -1.0 / metric**2
            share = 1.0 - 2.0 * mean * offset_m + gauss * offset_m**2
            expected_m2 += math.sqrt(metric) * share * step * step
    assert area_m2(face) == pytest.approx(expected_m2, rel=2e-6)


@pytest.mark.parametrize("offset_m", [0.002, -0.002, 0.2])
@pytest.mark.parametrize("build", [_ball, _torus_with_hole])
def test_an_offset_spline_is_evaluated_from_its_poles(
    build: Callable[[], TopoDS_Shape], offset_m: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One call of OCCT for each point took 7 s for a face with 21 x 4 knots."""
    nurbs = solids._to_face(TopExp_Explorer(_to_nurbs(build()), TopAbs_FACE).Current())
    surface = Geom_OffsetSurface(BRep_Tool.Surface_s(nurbs), offset_m)
    face = BRepBuilderAPI_MakeFace(surface, 1e-6).Face()
    mirror = gp_Trsf()
    mirror.SetMirror(gp_Ax2(gp_Pnt(0.1, 0.2, 0.3), gp_Dir(1, 2, 3)))
    mirrored = BRepBuilderAPI_Transform(face, mirror, True).Shape()
    calls = 0
    from_surface = solids._AreaDensity._from_surface

    def counted(
        self: solids._AreaDensity, *args: NDArray[np.float64]
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        nonlocal calls
        calls += 1
        return from_surface(self, *args)

    monkeypatch.setattr(solids._AreaDensity, "_from_surface", counted)
    from_poles_m2, mirrored_m2 = area_m2(face), area_m2(mirrored)
    assert calls == 2  # the check at a few points, once for each face

    monkeypatch.setattr(solids._AreaDensity, "_agrees_with_surface", lambda self: False)
    assert from_poles_m2 == pytest.approx(area_m2(face), rel=1e-9)
    assert mirrored_m2 == pytest.approx(from_poles_m2, rel=1e-9)


def test_the_area_does_not_depend_on_place_side_or_direction() -> None:
    body = _to_nurbs(_cone_with_blind_hole())
    expected_m2 = area_m2(body)
    rotation, translation = gp_Trsf(), gp_Trsf()
    rotation.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 2, 3)), 1.1)
    translation.SetTranslation(gp_Vec(1e4, 1.3e4, 1.7e4))
    far = BRepBuilderAPI_Transform(body, translation.Multiplied(rotation), True).Shape()

    assert area_m2(body.Reversed()) == pytest.approx(expected_m2, rel=1e-12)
    assert area_m2(far) == pytest.approx(expected_m2, rel=STEP_VERIFY_RTOL)


def _compound(*shapes: TopoDS_Shape) -> TopoDS_Compound:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def test_a_placed_copy_and_an_exact_body_count_too() -> None:
    ball = _to_nurbs(_ball())
    move = gp_Trsf()
    move.SetTranslation(gp_Vec(1, 2, 3))
    box = BRepPrimAPI_MakeBox(0.1, 0.1, 0.1).Shape()

    area = area_m2(_compound(ball, ball.Moved(TopLoc_Location(move)), box))

    assert area == pytest.approx(2 * 4.0 * math.pi * 0.03**2 + 0.06, rel=STEP_VERIFY_RTOL)


@pytest.mark.parametrize("swap", [False, True])
def test_a_face_without_wires_is_counted(swap: bool) -> None:
    """Such a face has the bounds of its surface as its outline."""
    nurbs = _to_nurbs(BRepPrimAPI_MakeTorus(0.04, 0.012).Shape())
    surface = BRep_Tool.Surface_s(solids._to_face(TopExp_Explorer(nurbs, TopAbs_FACE).Current()))
    if swap:
        surface = surface.Copy()
        surface.ExchangeUV()
    face = TopoDS_Face()
    BRep_Builder().MakeFace(face, surface, 1e-7)

    expected_m2 = 4.0 * math.pi**2 * 0.04 * 0.012
    assert area_m2(face) == pytest.approx(expected_m2, rel=STEP_VERIFY_RTOL)


def test_an_edge_that_crosses_a_knot_next_to_its_end() -> None:
    """The error estimate does not see such a crossing: the area was 2e-6 off without a check.

    The fixed rule is 2e-7 off for the exact surfaces here, so the area is computed: a ball
    without two caps, and the wall of a hole whose axis is about 5 mm from the center.
    """
    ball_r_m, hole_r_m = 0.03, 0.007
    axis_m = 0.1 * 0.05 / math.hypot(1.0, 0.05)  # from the center of the ball
    turns, rings = 200, 400
    wall_m2 = caps_m2 = 0.0
    for i in range(turns):
        cosine = math.cos(2.0 * math.pi * (i + 0.5) / turns)
        half_m = math.sqrt(ball_r_m**2 - axis_m**2 - hole_r_m**2 - 2 * axis_m * hole_r_m * cosine)
        wall_m2 += 2.0 * half_m * hole_r_m * 2.0 * math.pi / turns
        for j in range(rings):
            r_m = (j + 0.5) * hole_r_m / rings
            height_m = math.sqrt(ball_r_m**2 - axis_m**2 - r_m**2 - 2 * axis_m * r_m * cosine)
            ring_m2 = r_m * hole_r_m / rings * 2.0 * math.pi / turns
            caps_m2 += 2.0 * ball_r_m / height_m * ring_m2
    expected_m2 = 4.0 * math.pi * ball_r_m**2 - caps_m2 + wall_m2

    area = area_m2(_to_nurbs(_ball_with_tilted_hole()))

    assert area == pytest.approx(expected_m2, rel=3e-7)


def _saddle_with_edge(with_curve: bool) -> TopoDS_Face:
    """A free-form face whose only edge does not close its wire."""
    surface = Geom_BezierSurface(_saddle_poles(0.5))
    face = BRepBuilderAPI_MakeFace(surface, 1e-6).Face()
    if with_curve:
        wire = BRepBuilderAPI_MakeWire(
            solids._to_edge(TopExp_Explorer(face, TopAbs_EDGE).Current())
        )
    else:
        wire = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(surface.UIso(0.5)).Edge())
    open_face = TopoDS_Face()
    BRep_Builder().MakeFace(open_face, surface, 1e-6)
    BRep_Builder().Add(open_face, wire.Wire())
    return open_face


@pytest.mark.parametrize("with_curve", [False, True])
def test_a_face_without_a_closed_outline_keeps_the_fixed_rule(with_curve: bool) -> None:
    """An edge without a curve in the parameters must not reach OCCT's adaptor: it crashes."""
    face = _saddle_with_edge(with_curve)
    body = _compound(face, _to_nurbs(_ball()))

    # The other faces still get their exact area.
    expected_m2 = _fixed_rule_area_m2(face) + 4.0 * math.pi * 0.03**2
    assert area_m2(body) == pytest.approx(expected_m2, rel=STEP_VERIFY_RTOL)


def test_small_holes_in_a_face_with_many_knots(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hole takes only the knot spans it covers, not all from the edge of the face."""
    count, side_m, hole_r_m = 40, 0.4, 0.004
    points = Array2_gp_Pnt(1, count, 1, count)
    for i in range(count):
        for j in range(count):
            x_m, y_m = side_m * i / (count - 1), side_m * j / (count - 1)
            points.SetValue(i + 1, j + 1, gp_Pnt(x_m, y_m, 0.01 * math.sin(20.0 * x_m)))
    surface = GeomAPI_PointsToBSplineSurface(points, 3, 3, GeomAbs_C2, 1e-6).Surface()
    whole = BRepBuilderAPI_MakeFace(surface, 1e-6).Face()
    body: TopoDS_Shape = whole
    for i in range(3):
        for j in range(3):
            start = gp_Pnt(0.3 + 0.03 * i, 0.3 + 0.03 * j, -0.1)
            body = _cut_hole(body, start, gp_Dir(0, 0, 1), hole_r_m, 0.2)
    evaluated = 0
    at = solids._AreaDensity.at

    def counted(self: object, p: NDArray[np.float64], q: NDArray[np.float64]) -> object:
        nonlocal evaluated
        evaluated += p.size if p.ndim > 1 else p.size * len(q)
        return at(self, p, q)  # type: ignore[arg-type]

    whole_m2 = area_m2(whole)
    monkeypatch.setattr(solids._AreaDensity, "at", counted)
    area_m2(whole)
    evaluated_whole, evaluated = evaluated, 0
    area = area_m2(body)

    removed_m2 = 0.0
    rings, turns = 40, 64
    for k in range(3):
        for ring in range(rings):
            r_m = (ring + 0.5) * hole_r_m / rings
            for turn in range(turns):
                x_m = 0.3 + 0.03 * k + r_m * math.cos(2.0 * math.pi * (turn + 0.5) / turns)
                slope = 0.2 * math.cos(20.0 * x_m)
                part_m2 = r_m * hole_r_m / rings * 2.0 * math.pi / turns
                removed_m2 += 3 * math.sqrt(1.0 + slope**2) * part_m2
    assert area == pytest.approx(whole_m2 - removed_m2, rel=STEP_VERIFY_RTOL)
    assert evaluated < 4 * evaluated_whole


def test_an_occt_failure_keeps_the_fixed_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object) -> float:
        raise Standard_DomainError

    ball = _to_nurbs(_ball())
    monkeypatch.setattr(solids, "_face_area", fail)

    assert area_m2(ball) == pytest.approx(_fixed_rule_area_m2(ball), rel=1e-12)


def test_the_integration_ends_when_it_does_not_reach_the_precision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = _to_nurbs(_torus_with_hole())
    monkeypatch.setattr(solids, "_FREE_FORM_AREA_RTOL", 0.0)
    monkeypatch.setattr(solids, "_AREA_MAX_POINTS", 100_000)
    monkeypatch.setattr(solids, "_AREA_MIN_POINTS", 100_000)

    assert area_m2(body) == pytest.approx(area_m2(_torus_with_hole()), rel=STEP_VERIFY_RTOL)
