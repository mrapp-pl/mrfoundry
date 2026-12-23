"""Tessellation of OCCT shapes into triangle arrays in meters."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape

__all__ = ["Tessellation", "TessellationError", "tessellate"]

# OCP 8 exposes the cast as ``TopoDS.Face``; OCP 7.x as ``TopoDS.Face_s``.
_to_face = getattr(TopoDS, "Face", None) or TopoDS.Face_s


class TessellationError(RuntimeError):
    """A shape could not be tessellated."""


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
            keeps its triangulation as it is.
        linear_deflection_m: Largest distance between a triangle and the exact surface.
        angular_deflection_rad: Largest angle between the normals of neighboring
            triangles on a curved face.

    Raises:
        ValueError: A deflection is a ``bool`` or not positive and finite, or the shape is
            empty.
        TessellationError: OCCT fails (an OCCT exception is wrapped), or a face gets no
            triangulation.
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
    except Exception as exc:
        # OCP raises OCCT exceptions as classes that derive directly from ``Exception``
        # (``Standard_NumericError`` for a deflection below OCCT's tolerance, for example),
        # with no common OCCT base class to catch instead.
        raise TessellationError(f"OCCT meshing failed: {type(exc).__name__}: {exc}") from exc
    if not mesher.IsDone():
        raise TessellationError("OCCT meshing failed")

    vertex_blocks: list[NDArray[np.float64]] = []
    face_blocks: list[NDArray[np.int64]] = []
    offset = 0
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    face_index = 0
    while explorer.More():
        face = _to_face(explorer.Current())
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        if triangulation is None:
            raise TessellationError(f"face {face_index} has no triangulation")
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
        face_index += 1
        explorer.Next()
    if not face_blocks:
        raise TessellationError("the shape has no faces")
    return Tessellation(vertices_m=np.concatenate(vertex_blocks), faces=np.concatenate(face_blocks))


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
