"""Tessellation of OCCT shapes into triangle arrays in meters."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.Geom2d import Geom2d_Line, Geom2d_TrimmedCurve
from OCP.Precision import Precision
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Face, TopoDS_Shape

__all__ = ["Tessellation", "TessellationError", "UntriangulatedFaceError", "tessellate"]

# OCP 8 exposes the casts as ``TopoDS.Face``; OCP 7.x as ``TopoDS.Face_s``.
_to_face = getattr(TopoDS, "Face", None) or TopoDS.Face_s
_to_edge = getattr(TopoDS, "Edge", None) or TopoDS.Edge_s


class TessellationError(RuntimeError):
    """A shape could not be tessellated."""


class UntriangulatedFaceError(TessellationError):
    """OCCT left at least one face of a shape without triangles.

    Attributes:
        missing: Number of faces without triangles.
        total: Number of faces of the shape.
        corners_m: Two opposite corners of the box around the first face without triangles, in
            meters: the smallest and the largest coordinates. ``None`` when OCCT cannot
            measure the face.
    """

    def __init__(
        self,
        missing: int,
        total: int,
        corners_m: tuple[tuple[float, float, float], tuple[float, float, float]] | None,
    ) -> None:
        super().__init__(f"OCCT made no triangles for {missing} of the {total} faces")
        self.missing = missing
        self.total = total
        self.corners_m = corners_m

    def __reduce__(self) -> tuple[object, ...]:
        # The default passes only the message to ``__init__``, so a copy would fail.
        return type(self), (self.missing, self.total, self.corners_m)


@dataclass(frozen=True)
class Tessellation:
    """Triangles of a tessellated shape.

    Attributes:
        vertices_m: Node coordinates in meters, shape ``(n, 3)``. Nodes on an edge shared
            by two faces appear once per face.
        faces: Node indices of the triangles, shape ``(m, 3)``, oriented counterclockwise
            when seen from outside the solid.
    """

    vertices_m: NDArray[np.float64]
    faces: NDArray[np.int64]


def tessellate(
    shape: TopoDS_Shape, linear_deflection_m: float, angular_deflection_rad: float
) -> Tessellation:
    """Triangulate the faces of ``shape`` (in meters).

    Args:
        shape: The shape to triangulate, in meters. OCCT stores the triangulation on the
            shape's faces, so this changes ``shape``. A triangulation that records a linear
            deflection is kept if OCCT finds that deflection fine enough for
            ``linear_deflection_m`` (OCCT allows a small margin), and the face is
            triangulated again otherwise. A triangulation that records no deflection (for
            example one read from a file, such as an AP242 tessellation embedded in a STEP
            file next to the B-rep) is removed from every face that has a surface, even if
            meshing then fails, and replaced by one at the requested deflection. A face
            without a surface (a tessellation-only file) cannot be triangulated again and
            keeps its triangulation as it is. When OCCT gives a face no triangles, the
            straight seams of that face are given ends and the face is meshed once more (see
            :func:`_bound_seam_lines`); the geometry stays the same.
        linear_deflection_m: Largest distance between a triangle and the exact surface.
        angular_deflection_rad: Largest angle between the normals of neighboring
            triangles on a curved face.

    Raises:
        ValueError: A deflection is a ``bool`` or not positive and finite, or the shape is
            empty.
        UntriangulatedFaceError: A face gets no triangulation.
        TessellationError: OCCT fails in another way (an OCCT exception is wrapped), or the
            shape has no faces.
    """
    for name, value in (
        ("linear_deflection_m", linear_deflection_m),
        ("angular_deflection_rad", angular_deflection_rad),
    ):
        # ``bool`` is an ``int`` subclass, so ``True`` would pass as ``1``.
        if isinstance(value, bool):
            raise ValueError(f"{name} must be a number, not a bool, got {value!r}")
        try:
            finite = math.isfinite(value)
        except OverflowError:
            # An ``int`` beyond the ``float`` range cannot be converted to test it.
            finite = False
        if not (finite and value > 0.0):
            raise ValueError(f"{name} must be positive and finite, got {value!r}")
    if shape.IsNull():
        raise ValueError("cannot tessellate an empty shape")

    try:
        _drop_unmeasured_triangulations(shape)
        mesher = BRepMesh_IncrementalMesh(
            shape, linear_deflection_m, False, angular_deflection_rad, False
        )
        if mesher.IsDone() and _bound_seam_lines(_faces_without_triangles(shape)):
            # The other faces and the edges they share with these keep their triangulation.
            mesher = BRepMesh_IncrementalMesh(
                shape, linear_deflection_m, False, angular_deflection_rad, False
            )
    except Exception as exc:
        # OCP raises OCCT exceptions as classes that derive directly from ``Exception``
        # (``Standard_NumericError`` for a deflection below OCCT's tolerance, for example),
        # with no common OCCT base class to catch instead.
        raise TessellationError(f"OCCT meshing failed: {type(exc).__name__}: {exc}") from exc
    if not mesher.IsDone():
        raise TessellationError("OCCT meshing failed")
    if untriangulated := _faces_without_triangles(shape):
        raise UntriangulatedFaceError(
            len(untriangulated), len(_faces(shape)), _corners_m(untriangulated[0])
        )

    vertex_blocks: list[NDArray[np.float64]] = []
    face_blocks: list[NDArray[np.int64]] = []
    offset = 0
    for face in _faces(shape):
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        transformation = location.Transformation()
        nodes = np.array(
            [
                triangulation.Node(i).Transformed(transformation).Coord()
                for i in range(1, triangulation.NbNodes() + 1)
            ],
            dtype=np.float64,
        ).reshape(-1, 3)
        # OCCT node indices start at 1.
        corners = [
            triangulation.Triangle(i).Get() for i in range(1, triangulation.NbTriangles() + 1)
        ]
        triangles = np.array(corners, dtype=np.int64).reshape(-1, 3) - 1
        if face.Orientation() == TopAbs_REVERSED:
            triangles = triangles[:, ::-1]
        vertex_blocks.append(nodes)
        face_blocks.append(triangles + offset)
        offset += len(nodes)
    if not face_blocks:
        raise TessellationError("the shape has no faces")
    return Tessellation(vertices_m=np.concatenate(vertex_blocks), faces=np.concatenate(face_blocks))


def _faces(shape: TopoDS_Shape) -> list[TopoDS_Face]:
    faces: list[TopoDS_Face] = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        faces.append(_to_face(explorer.Current()))
        explorer.Next()
    return faces


def _faces_without_triangles(shape: TopoDS_Shape) -> list[TopoDS_Face]:
    return [
        face for face in _faces(shape) if BRep_Tool.Triangulation_s(face, TopLoc_Location()) is None
    ]


def _corners_m(
    face: TopoDS_Face,
) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
    """The corners of the box around ``face`` in meters, ``None`` when it has no finite box."""
    box = Bnd_Box()
    try:
        # Without the triangulation (there is none) and without the tolerance of the shape.
        BRepBndLib.AddOptimal_s(face, box, False, False)
    except Exception:
        # Only for a message: a face that OCCT cannot mesh may be one it cannot measure.
        return None
    if box.IsVoid() or box.IsOpen():
        return None
    low, high = box.CornerMin().Coord(), box.CornerMax().Coord()
    # An unbounded face can give a closed box with corners at the "infinite" value of OCCT.
    if any(Precision.IsInfinite_s(value_m) for value_m in (*low, *high)):
        return None
    return low, high


def _bound_seam_lines(faces: list[TopoDS_Face]) -> bool:
    """Give the straight seams of ``faces`` ends in the parameters of the surface.

    A seam is the edge where a closed surface, such as a cone, starts and ends. OCCT splits the
    seam of a cone before it meshes the face, and that can fail when the seam is stored as a line
    without ends that is not exactly parallel to the parameter axis. A rounding error of 1e-17
    in the direction is enough, and CAD programs write such numbers (issue #3090). The same line
    with ends can be split.

    The ends are those that the edge has already, so the edge and the face stay the same.

    Returns:
        Whether an edge was changed.
    """
    builder = BRep_Builder()
    changed = False
    for located_face in faces:
        # The first curve of a seam belongs to the forward edge on the forward face.
        face = _to_face(located_face.Oriented(TopAbs_FORWARD))
        explorer = TopExp_Explorer(face, TopAbs_EDGE)
        while explorer.More():
            edge = _to_edge(explorer.Current().Oriented(TopAbs_FORWARD))
            explorer.Next()
            if not BRep_Tool.IsClosed_s(edge, face):
                continue
            first, last = BRep_Tool.Range_s(edge, face)
            curves = [
                BRep_Tool.CurveOnSurface_s(_to_edge(edge.Oriented(side)), face, first, last)
                for side in (TopAbs_FORWARD, TopAbs_REVERSED)
            ]
            # A seam is met twice on its face; the second time its curves have ends.
            if not all(isinstance(curve, Geom2d_Line) for curve in curves):
                continue
            continuity = BRep_Tool.Continuity_s(edge, face, face)
            forward, backward = (Geom2d_TrimmedCurve(curve, first, last) for curve in curves)
            builder.UpdateEdge(edge, forward, backward, face, BRep_Tool.Tolerance_s(edge))
            builder.Range(edge, face, first, last)
            builder.Continuity(edge, face, face, continuity)
            changed = True
    return changed


def _drop_unmeasured_triangulations(shape: TopoDS_Shape) -> None:
    """Remove triangulations that record no deflection from the faces that have a surface.

    OCCT reads a tessellation stored in a file onto the faces with a deflection of ``0.0``,
    and ``BRepMesh_IncrementalMesh`` keeps such a triangulation as fine enough for any
    requested deflection. A face without a surface has nothing to triangulate again, so it
    keeps its triangulation.
    """
    builder = BRep_Builder()
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = _to_face(explorer.Current())
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        if (
            triangulation is not None
            and triangulation.Deflection() <= 0.0
            and BRep_Tool.Surface_s(face, location) is not None
        ):
            builder.UpdateFace(face, None)
        explorer.Next()
