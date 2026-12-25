"""``center_and_inertia`` of bodies with faces that are not planes, cylinders, cones, spheres or
tori (#2716).

OCCT's fixed Gauss rule was up to 1e-4 m off for primitives with holes converted to NURBS, and
``verify_step_file`` refused good STEP files because of it.
"""

import math
import random
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_NurbsConvert,
    BRepBuilderAPI_Transform,
)
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeRevol,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.collections import Array1_double, Array1_gp_Pnt, Array1_int, Array2_gp_Pnt
from OCP.Geom import Geom_BSplineSurface, Geom_OffsetSurface
from OCP.Geom2d import Geom2d_Circle
from OCP.GeomAPI import GeomAPI_PointsToBSpline
from OCP.gp import gp_Ax1, gp_Ax2, gp_Ax2d, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_DomainError
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape

from mrfoundry.cad import solids
from mrfoundry.cad.solids import area_m2, center_and_inertia, volume_m3
from mrfoundry.cad.step_io import (
    STEP_VERIFY_RTOL,
    StepVerificationError,
    verify_step_file,
    write_step,
)

_Array = NDArray[np.float64]

_SIZE_M = 0.05
"""Not larger than any of the bodies below, so that the tolerances are not larger than those of
``verify_step_file``."""


def _fixed_rule(shape: TopoDS_Shape, of_surface: bool) -> tuple[_Array, _Array]:
    properties = GProp_GProps()
    if of_surface:
        BRepGProp.SurfaceProperties_s(shape, properties)
    else:
        BRepGProp.VolumeProperties_s(shape, properties)
    center, inertia = properties.CentreOfMass(), properties.MatrixOfInertia()
    return (
        np.array([center.X(), center.Y(), center.Z()]),
        np.array([[inertia.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)]),
    )


def _measured(shape: TopoDS_Shape, of_surface: bool) -> tuple[_Array, _Array]:
    center, inertia = center_and_inertia(shape, of_surface=of_surface)
    return np.array(center), np.array(inertia).reshape(3, 3)


def _assert_same(
    shape: TopoDS_Shape,
    of_surface: bool,
    got: tuple[_Array, _Array],
    want: tuple[_Array, _Array],
    rtol: float = STEP_VERIFY_RTOL,
) -> None:
    mass = area_m2(shape) if of_surface else abs(volume_m3(shape))
    assert np.abs(got[0] - want[0]).max() <= rtol * _SIZE_M
    assert np.abs(got[1] - want[1]).max() <= rtol * mass * _SIZE_M**2


def _cut_hole(
    body: TopoDS_Shape, start: gp_Pnt, axis: gp_Dir, r_m: float, length_m: float
) -> TopoDS_Shape:
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(start, axis), r_m, length_m).Shape()
    return BRepAlgoAPI_Cut(body, hole).Shape()


def _to_nurbs(shape: TopoDS_Shape) -> TopoDS_Shape:
    return BRepBuilderAPI_NurbsConvert(shape, True).Shape()


def _ball_with_hole() -> TopoDS_Shape:
    ball = BRepPrimAPI_MakeSphere(0.03).Shape()
    return _cut_hole(ball, gp_Pnt(0.004, 0, -0.1), gp_Dir(0, 0, 1), 0.01, 0.2)


def _cone_with_blind_hole() -> TopoDS_Shape:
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
    [_ball_with_hole, _cone_with_blind_hole, _torus_with_hole, _cylinder_with_blind_hole],
)
OF_SURFACE = pytest.mark.parametrize("of_surface", [False, True])


@OF_SURFACE
@BODIES
def test_a_nurbs_body_has_the_center_and_inertia_of_its_exact_surfaces(
    build: Callable[[], TopoDS_Shape], of_surface: bool
) -> None:
    exact = build()
    nurbs = _to_nurbs(exact)

    want = _measured(exact, of_surface)
    _assert_same(exact, of_surface, _measured(nurbs, of_surface), want)
    # The bodies are chosen so that the fixed rule fails; otherwise this test shows nothing.
    assert np.abs(_fixed_rule(nurbs, of_surface)[0] - want[0]).max() > 5e-6


@OF_SURFACE
@BODIES
def test_a_body_with_exact_surfaces_keeps_its_values(
    build: Callable[[], TopoDS_Shape], of_surface: bool
) -> None:
    body = build()

    center, inertia = _measured(body, of_surface)
    fixed_center, fixed_inertia = _fixed_rule(body, of_surface)
    assert center.tolist() == fixed_center.tolist()
    assert inertia.tolist() == fixed_inertia.tolist()


def _spline_profile() -> TopoDS_Shape:
    """A face in the plane y = 0 between the z axis and a wavy spline."""
    count = 30
    points = Array1_gp_Pnt(1, count + 1)
    for i in range(count + 1):
        x_m = 0.05 + 0.01 * math.sin(3.0 * 2.0 * math.pi * i / count)
        points.SetValue(i + 1, gp_Pnt(x_m, 0.0, 0.1 * i / count))
    curve = GeomAPI_PointsToBSpline(points).Curve()
    first, last = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
    low, high = gp_Pnt(0, 0, first.Z()), gp_Pnt(0, 0, last.Z())
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(curve).Edge())
    for start, end in ((last, high), (high, low), (low, first)):
        wire.Add(BRepBuilderAPI_MakeEdge(start, end).Edge())
    return BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()


def _extruded() -> TopoDS_Shape:
    return BRepPrimAPI_MakePrism(_spline_profile(), gp_Vec(0.01, 0.08, 0)).Shape()


def _revolved() -> TopoDS_Shape:
    z_axis = gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
    return BRepPrimAPI_MakeRevol(_spline_profile(), z_axis).Shape()


@OF_SURFACE
@pytest.mark.parametrize("build", [_extruded, _revolved])
def test_a_swept_spline_has_the_values_of_its_nurbs_copy(
    build: Callable[[], TopoDS_Shape], of_surface: bool
) -> None:
    """Sweeps are evaluated from a few points of OCCT, NURBS from their poles."""
    body = build()

    center, inertia = _measured(body, of_surface)
    _assert_same(body, of_surface, (center, inertia), _measured(_to_nurbs(body), of_surface))
    if build is _revolved:
        assert np.abs(center[:2]).max() < 1e-9
    else:  # the middle of the sweep, for the volume and for the ends and sides together
        assert center[1] == pytest.approx(0.04, abs=1e-9)


@OF_SURFACE
@pytest.mark.parametrize("mirrored", [False, True])
def test_the_values_follow_a_body_that_is_placed_elsewhere(
    of_surface: bool, mirrored: bool
) -> None:
    body = _to_nurbs(_cone_with_blind_hole())
    turn, shift, mirror = gp_Trsf(), gp_Trsf(), gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 2, 3)), 1.1)
    shift.SetTranslation(gp_Vec(3.0, -2.0, 5.0))
    move = shift.Multiplied(turn)
    if mirrored:
        mirror.SetMirror(gp_Ax2(gp_Pnt(0.1, 0.2, 0.3), gp_Dir(1, 2, 3)))
        move = move.Multiplied(mirror)
    linear = np.array([[move.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])
    offset = np.array([move.Value(i, 4) for i in (1, 2, 3)])
    center, inertia = _measured(body, of_surface)

    moved = BRepBuilderAPI_Transform(body, move, True).Shape()

    want = (linear @ center + offset, linear @ inertia @ linear.T)
    # The faces of the body miss each other by up to the tolerance of their edges, so its volume
    # and center depend a little on the reference point, the middle of the bounding box.
    _assert_same(body, of_surface, _measured(moved, of_surface), want)


def test_a_body_that_is_inside_out_has_the_same_center_and_the_opposite_inertia() -> None:
    body = _to_nurbs(_ball_with_hole())
    center, inertia = _measured(body, False)

    got = _measured(body.Reversed(), False)

    _assert_same(body, False, got, (center, -inertia), rtol=1e-9)


@OF_SURFACE
def test_an_occt_failure_keeps_the_fixed_rule(
    of_surface: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object) -> None:
        raise Standard_DomainError

    body = _to_nurbs(_torus_with_hole())
    monkeypatch.setattr(solids, "_face_moments", fail)

    got, want = _measured(body, of_surface), _fixed_rule(body, of_surface)
    if of_surface:
        _assert_same(body, of_surface, got, want, rtol=1e-9)
    else:  # another reference point gives the fixed rule another error
        _assert_same(body, of_surface, got, want, rtol=1e-1)


def test_an_open_sheet_keeps_the_fixed_rule_for_its_volume() -> None:
    """The volume is a number that depends on the reference point, and so is its center."""
    sheet = TopExp_Explorer(_to_nurbs(_ball_with_hole()), TopAbs_FACE).Current()

    assert _measured(sheet, False)[0].tolist() == _fixed_rule(sheet, False)[0].tolist()


def _never(self: object) -> bool:
    return False


def test_an_offset_face_is_evaluated_from_its_poles(monkeypatch: pytest.MonkeyPatch) -> None:
    nurbs = solids._to_face(TopExp_Explorer(_to_nurbs(_torus_with_hole()), TopAbs_FACE).Current())
    surface = Geom_OffsetSurface(BRep_Tool.Surface_s(nurbs), 0.002)
    face = BRepBuilderAPI_MakeFace(surface, 1e-6).Face()

    from_poles = _measured(face, True)
    monkeypatch.setattr(solids._AreaDensity, "_agrees_with_surface", _never)

    _assert_same(face, True, from_poles, _measured(face, True), rtol=1e-8)


@pytest.mark.parametrize("offset_m", [0.0, 0.002])
@pytest.mark.parametrize(
    "build",
    [_cone_with_blind_hole, _torus_with_hole, _ball_with_hole, _extruded, _revolved],
)
def test_the_points_of_a_surface_come_from_few_calls_of_occt(
    build: Callable[[], TopoDS_Shape], offset_m: float
) -> None:
    faces = TopExp_Explorer(build(), TopAbs_FACE)
    while faces.More():
        surface = BRep_Tool.Surface_s(solids._to_face(faces.Current()))
        faces.Next()
        if offset_m:
            surface = Geom_OffsetSurface(surface, offset_m)
        adaptor = BRepAdaptor_Surface(BRepBuilderAPI_MakeFace(surface, 1e-6).Face(), True)
        if math.isinf(adaptor.LastVParameter()) or abs(adaptor.LastVParameter()) > 1e50:
            continue
        density = solids._MomentDensity(adaptor, np.zeros(3), 1.0, of_surface=False)
        p = np.linspace(density.p_knots[0], density.p_knots[-1], 7) + np.array([[0.0], [0.01]])
        q = density.q_knots[0] + np.ptp(density.q_knots) * np.array([0.3, 0.8])

        area = solids._AreaDensity(adaptor).at(p, q)
        np.testing.assert_allclose(
            solids._MomentDensity(adaptor, np.zeros(3), 1.0, of_surface=True).at(p, q)[..., 0],
            area,
            rtol=1e-9,
        )
        few = density._derivatives(p, q)
        assert density._p_shifts or density._p_turns
        every = solids._AreaDensity._derivatives(density, p, q)

        for some, exact in zip(few, every, strict=True):
            np.testing.assert_allclose(some, exact, rtol=0.0, atol=1e-12)


def _rough_sheet(spans: int) -> Geom_BSplineSurface:
    """A sheet 0.2 m wide with evenly spaced knots and a roughness of 0.1 mm."""
    r = random.Random(1)
    poles = Array2_gp_Pnt(1, spans + 3, 1, spans + 3)
    for i in range(spans + 3):
        for j in range(spans + 3):
            x_m, y_m = 0.2 * i / (spans + 2), 0.2 * j / (spans + 2)
            poles.SetValue(i + 1, j + 1, gp_Pnt(x_m, y_m, r.uniform(-1e-4, 1e-4)))
    knots, counts = Array1_double(1, spans + 1), Array1_int(1, spans + 1)
    for i in range(spans + 1):
        knots.SetValue(i + 1, i / spans)
        counts.SetValue(i + 1, 4 if i in (0, spans) else 1)
    return Geom_BSplineSurface(poles, knots, knots, counts, counts, 3, 3)


@pytest.mark.parametrize("spans", [30, 64])
def test_a_dense_sheet_is_the_sum_of_its_parts(spans: int) -> None:
    """The outer edges cross many knots, also where evenly spaced samples would fall on them.

    With nine holes the points ran out before the edges were split there: 3e-5 of the area.
    """
    surface = _rough_sheet(spans)
    whole = BRepBuilderAPI_MakeFace(surface, 1e-7).Face()
    pierced = BRepBuilderAPI_MakeFace(surface, 1e-7)
    parts = []
    for i in range(3):
        for j in range(3):
            middle = gp_Pnt2d((i + 0.7) / 3.5, (j + 0.6) / 3.5)
            circle = Geom2d_Circle(gp_Ax2d(middle, gp_Dir2d(1, 0)), 0.02)
            edge = BRepBuilderAPI_MakeEdge(circle, surface).Edge()
            BRepLib.BuildCurves3d_s(edge)
            wire = BRepBuilderAPI_MakeWire(edge).Wire()
            parts.append(BRepBuilderAPI_MakeFace(surface, wire).Face())
            pierced.Add(TopoDS.Wire(wire.Reversed()))
    parts.append(pierced.Face())

    # Gauss points in every knot cell, on a density that other tests check.
    density = solids._AreaDensity(BRepAdaptor_Surface(whole, True))
    nodes, weights = np.polynomial.legendre.leggauss(8)
    at = ((np.arange(spans)[:, None] + (nodes + 1.0) / 2.0) / spans).ravel()
    weight = np.tile(weights / (2.0 * spans), spans)
    whole_m2 = float(weight @ density.at(at, at) @ weight)
    areas_m2 = np.array([area_m2(part) for part in parts])
    centers = np.array([_measured(part, True)[0] for part in parts])

    assert areas_m2.sum() == pytest.approx(whole_m2, rel=1e-7)
    assert area_m2(whole) == pytest.approx(whole_m2, rel=1e-7)
    center = areas_m2 @ centers / areas_m2.sum()
    assert np.abs(center - _measured(whole, True)[0]).max() < 1e-8


def _body_with_three_holes(seed: int) -> TopoDS_Shape:
    """An invented body of #2716."""
    r = random.Random(seed)
    primitives: list[Callable[[], TopoDS_Shape]] = [
        lambda: BRepPrimAPI_MakeSphere(0.03).Shape(),
        lambda: BRepPrimAPI_MakeCone(0.03, 0.01, 0.05).Shape(),
        lambda: BRepPrimAPI_MakeTorus(0.04, 0.012).Shape(),
        lambda: BRepPrimAPI_MakeCylinder(0.025, 0.05).Shape(),
    ]
    body = r.choice(primitives)()
    for _ in range(3):
        body = _cut_hole(
            body,
            gp_Pnt(*[r.uniform(-0.03, 0.03) for _ in range(3)]),
            gp_Dir(*[r.uniform(-1, 1) for _ in range(3)]),
            r.uniform(0.003, 0.008),
            0.1,
        )
    return body


@pytest.mark.parametrize("seed", [1, 20, 50])
def test_a_nurbs_body_that_was_refused_passes_the_step_check(seed: int, tmp_path: Path) -> None:
    """The fixed rule moved the center of mass by 2e-7 to 5e-7 m between the body and its file."""
    write_step(_to_nurbs(_body_with_three_holes(seed)), tmp_path / "body.step", verify=True)


@pytest.mark.parametrize("change", ["moved", "mirrored"])
def test_a_changed_nurbs_body_is_still_refused(change: str, tmp_path: Path) -> None:
    body = _to_nurbs(_cone_with_blind_hole())
    trsf = gp_Trsf()
    if change == "moved":
        trsf.SetTranslation(gp_Vec(2e-7, 0, 0))
    else:
        trsf.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)))
    path = tmp_path / "body.step"
    write_step(BRepBuilderAPI_Transform(body, trsf, True).Shape(), path, verify=False)

    with pytest.raises(StepVerificationError) as raised:
        verify_step_file(body, path)

    message = str(raised.value)
    assert "center of mass moved" in message
    assert "volume" not in message
    assert "area" not in message
