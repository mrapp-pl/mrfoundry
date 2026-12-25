"""Reading the faces of a STEP file on the right side of their edges (#2419).

A closed loop on a sphere bounds two faces, one on each side. STEP says which one is meant: the
face lies to the left of its edges, seen against its normal. When OCCT repairs the faces it read
(``ShapeFix_Face``), it can lose that side on a surface that closes on itself, and the solid stays
valid for ``BRepCheck``. Three results were seen, mostly when an edge crosses the seam of a sphere:

- the face covers a part of the surface twice: a ball with a hole becomes a full ball and a cap;
- the face becomes the rest of the surface: only the cap that the hole cut out is left;
- the face loses the edges along the seam, and with them the larger part of its area.

They share one property, which :func:`_misplaced_faces` tests: next to an edge, the face that was
read is not where the file puts it. The side in the file comes from a second transfer of the same
model without the repair.

:func:`transfer_on_right_side` transfers a file again with other settings of the repair when a face
is misplaced. When no setting helps, it does the same without the parameter curves of the file
(#2627), and refuses the file when that does not help either.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Final

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.collections import DataMap_TCollection_AsciiString_TCollection_AsciiString
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAbs import (
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Sphere,
    GeomAbs_SurfaceOfRevolution,
    GeomAbs_SurfaceType,
    GeomAbs_Torus,
)
from OCP.gp import gp_Pnt, gp_Vec
from OCP.IntTools import IntTools_FClass2d
from OCP.Precision import Precision
from OCP.ShapeAnalysis import ShapeAnalysis_Surface
from OCP.STEPControl import STEPControl_Reader
from OCP.StepGeom import StepGeom_SurfaceCurve
from OCP.StepShape import StepShape_EdgeCurve
from OCP.TCollection import TCollection_AsciiString
from OCP.TopAbs import (
    TopAbs_COMPOUND,
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_IN,
    TopAbs_REVERSED,
    TopAbs_ShapeEnum,
)
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Edge, TopoDS_Face, TopoDS_Iterator, TopoDS_Shape

from mrfoundry.cad.step_dropped_solids import _transfer_losses
from mrfoundry.cad.step_errors import StepError
from mrfoundry.cad.step_occt import _occt_messages_silenced
from mrfoundry.cad.step_repeated_shapes import _Placed

type _FixModes = dict[str, str]

_DEFAULT_REPAIR: Final[_FixModes] = {}

# Parameters of ``ShapeFix_Shape`` that turn off every repair that changes a face or its edges. The
# faces then have the edges, directions and surfaces of the file.
_NO_REPAIR: Final[_FixModes] = {
    "FixSolidMode": "0",
    "FixFreeShellMode": "0",
    "FixFreeFaceMode": "0",
    "FixFreeWireMode": "0",
    "FixShellMode": "0",
    "FixFaceMode": "0",
    "FixSameParameterMode": "0",
    "FixVertexPositionMode": "0",
    "FixVertexToleranceMode": "0",
}

# Settings to try, in this order, when the default ones misplace a face. Without the repair of
# degenerated edges (a pole of a sphere) OCCT does not swap the two sides of a seam that an edge
# crosses; with the repair of seams it swaps them back. Neither one is right for every file, so
# the result of each is tested like the first one.
_OTHER_REPAIRS: Final[tuple[_FixModes, ...]] = (
    {"FixDegeneratedMode": "0"},
    {"FixSeamMode": "1"},
)

# Where on an edge the side is tested, as fractions of its parameter range. The edge passes when
# one of the points does: another face or edge can be very close to a single point.
_EDGE_FRACTIONS: Final = (0.5, 0.3, 0.8)

# The first step away from an edge is this part of the edge's length, and each further step is
# this part of the one before. An algorithm setting, not a tolerance: a step can be too long for a
# narrow face, and then a shorter one decides.
_FIRST_STEP: Final = 1 / 16
_STEP_RATIO: Final = 1 / 4

_SURFACE_NAMES: Final = {
    GeomAbs_Sphere: "a spherical face",
    GeomAbs_Torus: "a toroidal face",
    GeomAbs_Cylinder: "a cylindrical face",
    GeomAbs_Cone: "a conical face",
    GeomAbs_SurfaceOfRevolution: "a face on a surface of revolution",
}


@dataclass(frozen=True)
class CheckedTransfer:
    """A transfer in which every face lies where the file puts it."""

    reader: STEPControl_Reader
    """The reader with the result. The one passed in, unless another repair was needed."""
    others: tuple[STEPControl_Reader, ...]
    """The other readers of the same model. Keep them as long as ``reader`` is in use: OCCT empties
    the model when one of its readers is deleted."""


def transfer_on_right_side(
    reader: STEPControl_Reader, unit_mm: float, file_path: Path
) -> CheckedTransfer:
    """Check the finished transfer of ``reader``; transfer again when a face is misplaced.

    ``unit_mm`` is the length unit the reader was given with ``SetSystemLengthUnit``.

    When the settings of the repair do not help, the model loses its parameter curves
    (:func:`_drop_parameter_curves`); its entities keep their number and order.

    Raises:
        StepError: a face is misplaced with every setting of the repair, with the parameter curves
            of the file and without them.
    """
    faces = _faces(reader.OneShape())
    if not any(_closes_on_itself(BRepAdaptor_Surface(face, False)) for face in faces):
        return CheckedTransfer(reader, ())
    unrepaired = _transferred_again(reader, unit_mm, _NO_REPAIR)
    in_file = _faces(unrepaired.OneShape())
    misplaced = _misplaced_faces(in_file, faces)
    others = [unrepaired]
    if not misplaced:
        return CheckedTransfer(reader, tuple(others))
    others.append(reader)
    for repair in _OTHER_REPAIRS:
        candidate = _transferred_again(reader, unit_mm, repair)
        if _is_right(candidate, in_file):
            return CheckedTransfer(candidate, tuple(others))
        others.append(candidate)
    if _drop_parameter_curves(reader):
        for repair in (_DEFAULT_REPAIR, *_OTHER_REPAIRS):
            candidate = _transferred_again(reader, unit_mm, repair)
            if _is_right(candidate, in_file):
                return CheckedTransfer(candidate, tuple(others))
            others.append(candidate)
    raise StepError(
        f"STEP file has faces that OCCT reads on the wrong side of their edges ({len(misplaced)} "
        f"found, first: {_surface_name(misplaced[0])}); the shape and its volume would be wrong, "
        f"so export the model as STL instead: {file_path}"
    )


def _transferred_again(
    reader: STEPControl_Reader, unit_mm: float, repair: _FixModes
) -> STEPControl_Reader:
    """A new reader with the model of ``reader``, transferred with other settings of the repair.

    A second transfer in the same reader returns the first result or nothing.
    """
    parameters = DataMap_TCollection_AsciiString_TCollection_AsciiString()
    for name, value in repair.items():
        parameters.Bind(TCollection_AsciiString(f"FixShape.{name}"), TCollection_AsciiString(value))
    again = STEPControl_Reader()
    again.WS().SetModel(reader.WS().Model())
    again.SetSystemLengthUnit(unit_mm)
    again.SetShapeFixParameters(parameters)
    with _occt_messages_silenced():
        again.TransferRoots()
    return again


def _drop_parameter_curves(reader: STEPControl_Reader) -> bool:
    """Let each edge in the model of ``reader`` refer to its curve in space only.

    A file can also give an edge as a curve in the parameters of each of its two surfaces. With
    these curves OCCT puts a face of a mirrored ball on the wrong side with every setting of the
    repair; without them it computes them itself, and the face is right (#2627). The model is
    changed in place, so this works for every way to write the file. Transfers that are finished
    keep their shapes.

    Returns:
        Whether an edge had such curves. If not, another transfer would give the same shape.
    """
    model = reader.WS().Model()
    dropped = False
    for index in range(1, model.NbEntities() + 1):
        edge = model.Value(index)
        if not isinstance(edge, StepShape_EdgeCurve):
            continue
        curve = edge.EdgeGeometry()
        # A seam curve is a surface curve too.
        if isinstance(curve, StepGeom_SurfaceCurve) and curve.Curve3d() is not None:
            edge.SetEdgeGeometry(curve.Curve3d())
            dropped = True
    return dropped


def _is_right(reader: STEPControl_Reader, in_file: list[TopoDS_Face]) -> bool:
    """Whether another transfer is complete and has every face where the file puts it."""
    return _is_complete(reader) and not _misplaced_faces(in_file, _faces(reader.OneShape()))


def _is_complete(reader: STEPControl_Reader) -> bool:
    """Whether another repair left nothing out and gave valid bodies.

    The sides are tested only on surfaces that close on themselves, and the setting applies to all
    faces, so this looks at the others.
    """
    if reader.NbShapes() == 0 or _transfer_losses(reader):
        return False
    return all(_is_valid(body) for body in _bodies(reader.OneShape()))


def _is_valid(body: TopoDS_Shape) -> bool:
    """Whether ``BRepCheck_Analyzer`` finds ``body`` valid, apart from faces of triangles only.

    It finds every face without a surface invalid, and with it the whole body, with the default
    repair too (#2626). In a body with such faces only the faces that have a surface are checked.
    """
    faces = _faces(body)
    checked = [body] if len(faces) == len(_parts(body, TopAbs_FACE)) else faces
    return all(BRepCheck_Analyzer(shape).IsValid() for shape in checked)


def _misplaced_faces(in_file: list[TopoDS_Face], read: list[TopoDS_Face]) -> list[TopoDS_Face]:
    """The faces of the file that no face read lies in place of.

    Each face read stands for one face of the file only: a casting and its mold can have the same
    face, and the right one must not hide that the other is misplaced. The repair can change the
    order and the number of the faces, so the faces that do not agree with the one at their
    position are compared with all that are left.
    """
    unused = dict(enumerate(map(_ReadFace, read)))
    unmatched: list[tuple[TopoDS_Face, GeomAbs_SurfaceType, list[_EdgeSide]]] = []
    for index, face in enumerate(in_file):
        surface = BRepAdaptor_Surface(face, False)
        if not _closes_on_itself(surface):
            continue
        kind = surface.GetType()
        sides = _edge_sides(face, stated=_states_side(surface))
        if index in unused and _is_in_place(unused[index], kind, sides):
            del unused[index]
        else:
            unmatched.append((face, kind, sides))
    misplaced: list[TopoDS_Face] = []
    for face, kind, sides in unmatched:
        match = next((i for i, other in unused.items() if _is_in_place(other, kind, sides)), None)
        if match is None:
            misplaced.append(face)
        else:
            del unused[match]
    return misplaced


def _is_in_place(face: _ReadFace, kind: GeomAbs_SurfaceType, sides: list[_EdgeSide]) -> bool:
    return face.surface_type == kind and all(side.agrees(face) for side in sides)


class _FileSurface:
    """The surface of a face of the file."""

    def __init__(self, face: TopoDS_Face) -> None:
        self._surface = BRep_Tool.Surface_s(face)
        self._projection = ShapeAnalysis_Surface(self._surface)

    def nearest(self, point: gp_Pnt) -> gp_Pnt:
        uv = self._projection.ValueOfUV(point, Precision.Confusion_s())
        return self._surface.Value(uv.X(), uv.Y())

    def normal(self, point: gp_Pnt) -> gp_Vec:
        """The normal at ``point``, not normalized; zero where the surface has none."""
        uv = self._projection.ValueOfUV(point, Precision.Confusion_s())
        along_u, along_v = gp_Vec(), gp_Vec()
        self._surface.D1(uv.X(), uv.Y(), gp_Pnt(), along_u, along_v)
        return along_u.Crossed(along_v)


class _ReadFace:
    """A face that was read, to ask whether a point belongs to it."""

    def __init__(self, face: TopoDS_Face) -> None:
        self._face = face
        self.surface_type = BRepAdaptor_Surface(face, False).GetType()

    @cached_property
    def tolerance(self) -> float:
        edges = [TopoDS.Edge(edge) for edge in _parts(self._face, TopAbs_EDGE)]
        own = float(BRep_Tool.Tolerance_s(self._face))
        return max([own, *(float(BRep_Tool.Tolerance_s(edge)) for edge in edges)])

    @cached_property
    def _projection(self) -> ShapeAnalysis_Surface:
        return ShapeAnalysis_Surface(BRep_Tool.Surface_s(self._face))

    @cached_property
    def _classifier(self) -> IntTools_FClass2d:
        return IntTools_FClass2d(self._face, Precision.PConfusion_s())

    def is_on_surface(self, point: gp_Pnt) -> bool:
        """Whether the surface of the face goes through ``point``."""
        self._projection.ValueOfUV(point, Precision.Confusion_s())
        return bool(self._projection.Gap() <= Precision.Confusion_s())

    def contains(self, point: gp_Pnt) -> bool:
        """Whether a point of the surface is inside the face.

        The parameters are moved by whole periods until they are in the range of the face, so a
        point in a part that the face covers twice is inside.
        """
        uv = self._projection.ValueOfUV(point, Precision.Confusion_s())
        return bool(self._classifier.Perform(uv, True) == TopAbs_IN)


@dataclass(frozen=True)
class _EdgePoint:
    """A point on an edge of a face of the file."""

    point: gp_Pnt
    inward: gp_Vec
    """The unit vector along the surface, at a right angle to the edge, that points into the
    face."""


@dataclass(frozen=True)
class _EdgeSide:
    """On which side of one of its edges a face of the file lies."""

    surface: _FileSurface
    points: tuple[_EdgePoint, ...]
    length: float
    tolerance: float
    seam: bool
    """The face has the edge twice, once in each direction: it lies on both sides."""
    stated: bool
    """The file tells the side (:func:`_states_side`). If not, the face may lie on either side,
    but not on both."""

    def agrees(self, face: _ReadFace) -> bool:
        """Whether ``face`` is on the same surface and on the same side of the edge."""
        step = self.length * _FIRST_STEP
        if step <= self.tolerance:
            # The curve can be off by more than the step, so the edge has no known side.
            return True
        # Not tested on the edge, which is on the surface of the neighbor face too.
        if not all(face.is_on_surface(self._beside(point, step)) for point in self.points):
            return False
        # The edge in the file and the one that was read can each be off by their tolerance, so a
        # shorter step can end on the wrong side of a right face.
        shortest = self.tolerance + face.tolerance
        while True:
            if any(self._agrees_at(point, step, face) for point in self.points):
                return True
            step *= _STEP_RATIO
            if step <= shortest:
                return False

    def _beside(self, place: _EdgePoint, step: float) -> gp_Pnt:
        return self.surface.nearest(place.point.Translated(place.inward.Multiplied(step)))

    def _agrees_at(self, place: _EdgePoint, step: float, face: _ReadFace) -> bool:
        inside = face.contains(self._beside(place, step))
        outside = face.contains(self._beside(place, -step))
        if self.seam:
            return inside and outside
        if self.stated:
            return inside and not outside
        return inside != outside


def _edge_sides(face: TopoDS_Face, stated: bool) -> list[_EdgeSide]:
    """The edges of a face of the file, each with the side the face lies on.

    An edge without a curve in space (a pole) and an edge without a length have no side.
    """
    surface = _FileSurface(face)
    uses: dict[_Placed, list[TopoDS_Edge]] = {}
    for shape in _parts(face, TopAbs_EDGE):
        uses.setdefault(_Placed(shape), []).append(TopoDS.Edge(shape))
    sides: list[_EdgeSide] = []
    for edge, *again in uses.values():
        if BRep_Tool.Degenerated_s(edge) or not BRep_Tool.IsGeometric_s(edge):
            continue
        curve = BRepAdaptor_Curve(edge)
        # A face or an edge that is used against its own direction turns one of the two vectors.
        turned = (face.Orientation() == TopAbs_REVERSED) != (edge.Orientation() == TopAbs_REVERSED)
        points: list[_EdgePoint] = []
        first, last = curve.FirstParameter(), curve.LastParameter()
        for fraction in _EDGE_FRACTIONS:
            point, tangent = gp_Pnt(), gp_Vec()
            curve.D1(first + fraction * (last - first), point, tangent)
            inward = surface.normal(point).Crossed(tangent)
            if inward.Magnitude() > 0.0:
                inward.Normalize()
                points.append(_EdgePoint(point, inward.Reversed() if turned else inward))
        length = GCPnts_AbscissaPoint.Length_s(curve)
        if points and length > 0.0:
            tolerance = BRep_Tool.Tolerance_s(edge)
            sides.append(_EdgeSide(surface, tuple(points), length, tolerance, bool(again), stated))
    return sides


def _closes_on_itself(surface: BRepAdaptor_Surface) -> bool:
    return bool(surface.IsUClosed() or surface.IsVClosed())


def _states_side(surface: BRepAdaptor_Surface) -> bool:
    """Whether the direction of a loop on this surface tells reliably which side is the face.

    On an endless surface, such as a cylinder, only one side is finite. OCCT picks that one, also
    when a program wrote the loop in the wrong direction. On a torus both sides are finite, but the
    STEP writer of OCCT itself writes the loop in the wrong direction when the axes of the torus are
    left-handed, as on every second fillet around a hole.
    """
    limits = (
        surface.FirstUParameter(),
        surface.LastUParameter(),
        surface.FirstVParameter(),
        surface.LastVParameter(),
    )
    endless = any(Precision.IsInfinite_s(limit) for limit in limits)
    return not endless and surface.GetType() != GeomAbs_Torus


def _surface_name(face: TopoDS_Face) -> str:
    kind = BRepAdaptor_Surface(face, False).GetType()
    return _SURFACE_NAMES.get(kind, "a face on a closed surface")


def _faces(shape: TopoDS_Shape) -> list[TopoDS_Face]:
    """The faces of ``shape`` that have a surface. A face can also hold triangles only."""
    faces = [TopoDS.Face(face) for face in _parts(shape, TopAbs_FACE)]
    return [face for face in faces if BRep_Tool.Surface_s(face) is not None]


def _bodies(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    """The shapes in ``shape`` that are not compounds, taken out of all nested compounds."""
    if shape.ShapeType() != TopAbs_COMPOUND:
        return [shape]
    bodies: list[TopoDS_Shape] = []
    children = TopoDS_Iterator(shape)
    while children.More():
        bodies.extend(_bodies(children.Value()))
        children.Next()
    return bodies


def _parts(shape: TopoDS_Shape, kind: TopAbs_ShapeEnum) -> list[TopoDS_Shape]:
    parts: list[TopoDS_Shape] = []
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        parts.append(explorer.Current())
        explorer.Next()
    return parts
