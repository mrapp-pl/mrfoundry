"""Tests for faces that OCCT leaves without triangles (issue #3090).

OCCT splits the seam of a cone before it meshes the face, and that can fail when the seam is stored
as a line without ends that is not exactly parallel to the parameter axis. The part here is
invented: a round block with a stepped bore and a countersink, whose cone gets such a seam. A
face that stays without triangles is simulated with a mesher that loses it.
"""

import copy
import math
from pathlib import Path

import numpy as np
import pytest
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeRevol
from OCP.Geom import Geom_ConicalSurface
from OCP.Geom2d import Geom2d_Line
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Dir2d, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Face, TopoDS_Shape

from mrfoundry.cad import (
    StepLengthUnit,
    StepReader,
    UntriangulatedFaceError,
    area_m2,
    tessellate,
    volume_m3,
)
from mrfoundry.cad import step_reader as step_reader_module
from mrfoundry.cad import tessellation as tessellation_module
from mrfoundry.cad.step_read import StepFindings
from mrfoundry.geometry.model_readers import ModelImportError, SurfaceMeshReadResult
from mrfoundry.geometry.surface_mesh import SurfaceMesh

_BORE_M, _MOUTH_M, _OUTSIDE_M = 0.005, 0.010, 0.014
_STRAIGHT_M, _HEIGHT_M = 0.002, 0.007
_CONE_M = _HEIGHT_M - _STRAIGHT_M
_VOLUME_M3 = math.pi * (
    _OUTSIDE_M**2 * _HEIGHT_M
    - _BORE_M**2 * _STRAIGHT_M
    - _CONE_M * (_BORE_M**2 + _BORE_M * _MOUTH_M + _MOUTH_M**2) / 3.0
)
_AREA_M2 = math.pi * (
    2.0 * _OUTSIDE_M * _HEIGHT_M
    + (_OUTSIDE_M**2 - _MOUTH_M**2)
    + (_OUTSIDE_M**2 - _BORE_M**2)
    + 2.0 * _BORE_M * _STRAIGHT_M
    + (_BORE_M + _MOUTH_M) * math.hypot(_MOUTH_M - _BORE_M, _CONE_M)
)
_DEFLECTION_M = 4e-5
_ANGULAR_DEFLECTION_RAD = 0.5
# Direction of the seam across the parameter axis, as the rounding of a CAD program leaves it.
_ROUNDING = 1e-12
_INCH = StepLengthUnit(name="in", scale_to_m=0.0254)

_to_face = getattr(TopoDS, "Face", None) or TopoDS.Face_s
_to_edge = getattr(TopoDS, "Edge", None) or TopoDS.Edge_s


def _faces(shape: TopoDS_Shape) -> list[TopoDS_Face]:
    faces = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        faces.append(_to_face(explorer.Current()))
        explorer.Next()
    return faces


def _countersunk_block(seam_slope: float = 0.0, axis: float = 1.0) -> TopoDS_Shape:
    """The block, revolved about z (``axis`` 1) or about -z (``axis`` -1).

    With a ``seam_slope`` the seam of the cone is stored as a line without ends and with that
    slope in the parameters of the cone, as OCCT computes it from a STEP file with rounding
    errors in its directions.
    """
    outline = BRepBuilderAPI_MakePolygon()
    for radius_m, height_m in (
        (_BORE_M, _HEIGHT_M),
        (_BORE_M, _CONE_M),
        (_MOUTH_M, 0.0),
        (_OUTSIDE_M, 0.0),
        (_OUTSIDE_M, _HEIGHT_M),
    ):
        outline.Add(gp_Pnt(radius_m, 0.0, height_m))
    outline.Close()
    section = BRepBuilderAPI_MakeFace(outline.Wire()).Face()
    block = BRepPrimAPI_MakeRevol(
        section, gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, axis))
    ).Shape()
    if seam_slope:
        _tilt_cone_seam(block, seam_slope)
    return block


def _tilt_cone_seam(block: TopoDS_Shape, slope: float) -> None:
    (cone,) = (
        _to_face(face.Oriented(TopAbs_FORWARD))
        for face in _faces(block)
        if isinstance(BRep_Tool.Surface_s(face), Geom_ConicalSurface)
    )
    explorer = TopExp_Explorer(cone, TopAbs_EDGE)
    while not BRep_Tool.IsClosed_s(_to_edge(explorer.Current()), cone):
        explorer.Next()
    seam = _to_edge(explorer.Current().Oriented(TopAbs_FORWARD))
    first, last = BRep_Tool.Range_s(seam, cone)
    lines = []
    for side in (TopAbs_FORWARD, TopAbs_REVERSED):
        curve = BRep_Tool.CurveOnSurface_s(_to_edge(seam.Oriented(side)), cone, first, last)
        along = curve.DN(first, 1).Y()
        lines.append(Geom2d_Line(curve.Value(0.0), gp_Dir2d(slope, along)))
    BRep_Builder().UpdateEdge(seam, *lines, cone, BRep_Tool.Tolerance_s(seam))
    BRep_Builder().Range(seam, cone, first, last)


def _surface(shape: TopoDS_Shape, deflection_m: float = _DEFLECTION_M) -> SurfaceMesh:
    triangles = tessellate(shape, deflection_m, _ANGULAR_DEFLECTION_RAD)
    return SurfaceMesh.from_arrays(triangles.vertices_m, triangles.faces)


def _read(
    shape: TopoDS_Shape, monkeypatch: pytest.MonkeyPatch, unit: StepLengthUnit = _INCH
) -> SurfaceMeshReadResult:
    monkeypatch.setattr(
        step_reader_module,
        "_read_step_with_findings",
        lambda _path, _unit: (shape, unit, StepFindings()),
    )
    return StepReader().read(Path("part.step"), None)


def _lose_faces(monkeypatch: pytest.MonkeyPatch, *lost: int) -> None:
    """Replace the mesher with one that leaves the faces with these positions empty."""

    def mesher(shape: TopoDS_Shape, *args: object) -> BRepMesh_IncrementalMesh:
        done = BRepMesh_IncrementalMesh(shape, *args)
        for index, face in enumerate(_faces(shape)):
            if index in lost:
                BRep_Builder().UpdateFace(face, None)
        return done

    monkeypatch.setattr(tessellation_module, "BRepMesh_IncrementalMesh", mesher)


def test_occt_leaves_a_cone_with_a_tilted_seam_without_triangles() -> None:
    # The reason for the repair. When this fails, OCCT can do it, and the repair can go.
    block = _countersunk_block(_ROUNDING)
    BRepMesh_IncrementalMesh(block, _DEFLECTION_M, False, _ANGULAR_DEFLECTION_RAD, False)
    empty = [
        face for face in _faces(block) if BRep_Tool.Triangulation_s(face, TopLoc_Location()) is None
    ]
    assert len(empty) == 1
    assert isinstance(BRep_Tool.Surface_s(empty[0]), Geom_ConicalSurface)


@pytest.mark.parametrize("axis", [1.0, -1.0])
@pytest.mark.parametrize("slope", [1e-17, _ROUNDING, -_ROUNDING, 1e-9])
def test_a_cone_with_a_tilted_seam_gets_the_mesh_of_a_straight_one(
    slope: float, axis: float
) -> None:
    straight = _surface(_countersunk_block(axis=axis))
    tilted = _surface(_countersunk_block(slope, axis=axis))

    assert tilted.is_watertight
    assert len(tilted.faces) == len(straight.faces)
    assert tilted.volume_m3 == pytest.approx(straight.volume_m3, rel=1e-6)
    assert tilted.area_m2 == pytest.approx(straight.area_m2, rel=1e-6)


def test_the_mesh_approaches_the_exact_volume_and_area() -> None:
    mesh = _surface(_countersunk_block(_ROUNDING), deflection_m=1e-6)
    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(_VOLUME_M3, rel=1e-3)
    assert mesh.area_m2 == pytest.approx(_AREA_M2, rel=1e-3)


def test_the_repair_does_not_change_the_shape() -> None:
    block = _countersunk_block(_ROUNDING)
    tessellate(block, _DEFLECTION_M, _ANGULAR_DEFLECTION_RAD)
    assert BRepCheck_Analyzer(block).IsValid()
    assert volume_m3(block) == pytest.approx(_VOLUME_M3, rel=1e-9)
    assert area_m2(block) == pytest.approx(_AREA_M2, rel=1e-9)


def test_a_part_used_twice_in_an_assembly_is_repaired_in_both_places() -> None:
    block = _countersunk_block(_ROUNDING)
    away = gp_Trsf()
    away.SetTranslation(gp_Vec(0.1, 0.0, 0.0))
    assembly = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(assembly)
    builder.Add(assembly, block)
    builder.Add(assembly, block.Moved(TopLoc_Location(away)))

    mesh = _surface(assembly)

    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(2.0 * _surface(_countersunk_block()).volume_m3, rel=1e-6)
    assert mesh.extent_m[0] == pytest.approx(0.1 + 2.0 * _OUTSIDE_M, rel=1e-3)


@pytest.mark.parametrize("change", ["rotated", "reversed", "mirrored"])
def test_a_placed_part_is_repaired(change: str) -> None:
    def placed(slope: float) -> TopoDS_Shape:
        block = _countersunk_block(slope)
        if change == "reversed":
            return block.Reversed()
        move = gp_Trsf()
        axis = gp_Ax1(gp_Pnt(0.01, 0.02, 0.03), gp_Dir(1.0, 2.0, 3.0))
        if change == "mirrored":
            move.SetMirror(gp_Ax2(axis.Location(), axis.Direction()))
        else:
            move.SetRotation(axis, 0.7)
        return block.Moved(TopLoc_Location(move), False)

    tilted, straight = _surface(placed(_ROUNDING)), _surface(placed(0.0))
    assert tilted.is_watertight
    assert tilted.volume_m3 == pytest.approx(straight.volume_m3, rel=1e-6)


def test_step_reader_reads_a_cone_with_a_tilted_seam(monkeypatch: pytest.MonkeyPatch) -> None:
    result = _read(_countersunk_block(_ROUNDING), monkeypatch)
    assert result.mesh.is_watertight
    assert result.mesh.volume_m3 == pytest.approx(_VOLUME_M3, rel=1e-2)
    assert result.warnings == ()


def test_a_face_without_triangles_is_never_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    _lose_faces(monkeypatch, 5)
    with pytest.raises(UntriangulatedFaceError) as caught:
        tessellate(BRepPrimAPI_MakeBox(0.0254, 0.0508, 0.0762).Shape(), 1e-3, 0.5)
    assert (caught.value.missing, caught.value.total) == (1, 6)
    assert caught.value.corners_m is not None
    # The last face of an OCCT box is its top.
    np.testing.assert_allclose(
        caught.value.corners_m, [(0.0, 0.0, 0.0762), (0.0254, 0.0508, 0.0762)], atol=1e-9
    )


def test_the_message_gives_the_place_of_the_face_and_what_to_do(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _lose_faces(monkeypatch, 5)
    with pytest.raises(ModelImportError) as caught:
        _read(BRepPrimAPI_MakeBox(0.0254, 0.0508, 0.0762).Shape(), monkeypatch)
    assert str(caught.value) == (
        "cannot tessellate part.step: OCCT made no triangles for 1 of the 6 faces; it lies "
        "between the points (0, 0, 3) and (1, 2, 3) of the model, measured in 'in'; export the "
        "model as STL instead, or repair that face in CAD and export it again"
    )


def test_the_place_of_a_thin_face_far_from_the_origin_is_not_rounded_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _lose_faces(monkeypatch, 5)
    box = BRepPrimAPI_MakeBox(gp_Pnt(1.23461, 0.06, 0.0), 0.0003, 0.02, 0.02).Shape()
    millimeter = StepLengthUnit(name="mm", scale_to_m=1e-3)
    with pytest.raises(ModelImportError) as caught:
        _read(box, monkeypatch, millimeter)
    assert "points (1234.61, 60, 20) and (1234.91, 80, 20) of the model" in str(caught.value)


def test_an_unbounded_face_has_no_place(monkeypatch: pytest.MonkeyPatch) -> None:
    _lose_faces(monkeypatch, 0)
    plane = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))).Face()
    with pytest.raises(UntriangulatedFaceError) as caught:
        tessellate(plane, 1e-3, 0.5)
    assert caught.value.corners_m is None


def test_the_error_can_be_copied() -> None:
    error = UntriangulatedFaceError(1, 6, ((0.0, 0.0, 0.0), (1.0, 2.0, 3.0)))
    twin = copy.copy(error)
    assert (str(twin), twin.missing, twin.total, twin.corners_m) == (
        str(error),
        1,
        6,
        error.corners_m,
    )


def test_the_message_names_the_first_of_several_faces(monkeypatch: pytest.MonkeyPatch) -> None:
    _lose_faces(monkeypatch, 4, 5)
    with pytest.raises(ModelImportError, match="for 2 of the 6 faces; the first one lies between"):
        _read(BRepPrimAPI_MakeBox(0.0254, 0.0508, 0.0762).Shape(), monkeypatch)


def test_the_message_has_no_place_when_occt_cannot_measure_the_face(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailingBox:
        @staticmethod
        def AddOptimal_s(*_args: object) -> None:
            raise RuntimeError("no box")

    _lose_faces(monkeypatch, 5)
    monkeypatch.setattr(tessellation_module, "BRepBndLib", FailingBox)
    with pytest.raises(ModelImportError, match="of the 6 faces; export the model as STL instead"):
        _read(BRepPrimAPI_MakeBox(0.0254, 0.0508, 0.0762).Shape(), monkeypatch)
