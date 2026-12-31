"""Edges of a STEP solid at which its faces do not meet.

Every edge of an OCCT shape has a tolerance: how far the curve of the edge may lie from the faces
it joins. A solid whose faces miss each other by millimeters is still closed and valid for OCCT
when that tolerance is large enough to cover the gap, so no check of the solid reports it, and only
the triangles show that something is open (issue #2525). :func:`widest_open_joint` finds the place.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher
from OCP.Extrema import Extrema_ExtPC
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Edge, TopoDS_Face, TopoDS_Shape

from mrfoundry.cad.tessellation import _to_edge, _to_face, tessellate
from mrfoundry.core.units import LENGTH_ZERO_BELOW_M, display_zero, format_significant, mm_text
from mrfoundry.geometry.mesh_cleanup import drop_collapsed_triangles, separate_touching_bodies
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.geometry.triangle_orientation import orient_triangles

__all__ = ["OpenJoint", "widest_open_joint"]

_SAMPLES_PER_EDGE: Final = 33
"""Points along an edge at which the gap is measured, both ends included. A numerical setting: a
gap that is wide only between two of the points is measured too small."""


@dataclass(frozen=True)
class OpenJoint:
    """The widest gap between two faces that an edge should join.

    Attributes:
        gap_m: Distance between the outlines of the two faces there.
        point_m: The point of the edge where that distance was measured.
    """

    gap_m: float
    point_m: tuple[float, float, float]

    def message(self, unit_name: str, unit_scale_to_m: float) -> str:
        """The text for the import warning, with the place in the length unit of the file."""
        place = ", ".join(
            format_significant(display_zero(value_m, LENGTH_ZERO_BELOW_M) / unit_scale_to_m)
            for value_m in self.point_m
        )
        return (
            f"faces of the model do not meet near the point ({place}), measured in "
            f"'{unit_name}': the gap between them is {mm_text(self.gap_m, 3)} mm wide there; "
            "rebuild this joint in CAD"
        )

    def parameters(self) -> dict[str, float]:
        """The same numbers for the provenance; the model panel of the app shows them."""
        x_m, y_m, z_m = self.point_m
        return {
            "open_joint_gap_m": self.gap_m,
            "open_joint_x_m": x_m,
            "open_joint_y_m": y_m,
            "open_joint_z_m": z_m,
        }


def widest_open_joint(
    shape: TopoDS_Shape, linear_deflection_m: float, angular_deflection_rad: float
) -> OpenJoint | None:
    """The widest gap at an edge of the solids of ``shape``, or ``None`` when their faces meet.

    Only edges with a tolerance above ``linear_deflection_m`` are measured, and only a gap above it
    counts: the triangles may lie that far from the exact surface, so a narrower gap can be their
    rounding. A large tolerance alone is no gap, because a program can write a loose one for faces
    that meet. A solid whose own triangles are watertight is left out: its gap is closed in the
    mesh, so something else makes the surface open.

    Args:
        shape: The shape in meters.
        linear_deflection_m: The deflection ``shape`` was tessellated with; OCCT then keeps its
            triangles.
        angular_deflection_rad: The angular deflection it was tessellated with.
    """
    widest: OpenJoint | None = None
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    while solids.More():
        solid = solids.Current()
        solids.Next()
        joints = [_gap(edge, faces) for edge, faces in _loose_edges(solid, linear_deflection_m)]
        wide = [joint for joint in joints if joint and joint.gap_m > linear_deflection_m]
        if not wide or _is_watertight(solid, linear_deflection_m, angular_deflection_rad):
            continue
        widest = max([*wide, *([widest] if widest else [])], key=lambda joint: joint.gap_m)
    return widest


def _is_watertight(
    solid: TopoDS_Shape, linear_deflection_m: float, angular_deflection_rad: float
) -> bool:
    """Whether the triangles of ``solid`` alone, cleaned as the reader does, are watertight."""
    triangles = tessellate(solid, linear_deflection_m, angular_deflection_rad)
    mesh = SurfaceMesh.from_arrays(triangles.vertices_m, triangles.faces)
    facets = len(mesh.faces)
    mesh, collapsed = drop_collapsed_triangles(mesh)
    if collapsed == facets:
        return True  # nothing of this solid is in the surface
    mesh, _ = separate_touching_bodies(orient_triangles(mesh).mesh)
    return mesh.is_watertight


def _loose_edges(
    solid: TopoDS_Shape, tolerance_m: float
) -> Iterator[tuple[TopoDS_Edge, list[tuple[TopoDS_Edge, TopoDS_Face]]]]:
    """The edges with a tolerance above ``tolerance_m``, each with its uses on the faces.

    A seam is used twice on its face, once in each direction.
    """
    # The index of an edge in the map is the same for every use of it, in either direction.
    numbers = IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher()
    uses: dict[int, list[tuple[TopoDS_Edge, TopoDS_Face]]] = {}
    faces = TopExp_Explorer(solid, TopAbs_FACE)
    while faces.More():
        face = _to_face(faces.Current())
        faces.Next()
        # A face without a surface holds only triangles, so there is nothing to measure.
        if BRep_Tool.Surface_s(face, TopLoc_Location()) is None:
            continue
        edges = TopExp_Explorer(face, TopAbs_EDGE)
        while edges.More():
            edge = _to_edge(edges.Current())
            edges.Next()
            if BRep_Tool.Degenerated_s(edge) or BRep_Tool.Tolerance_s(edge) <= tolerance_m:
                continue
            uses.setdefault(numbers.Add(edge), []).append((edge, face))
    for used in uses.values():
        yield used[0][0], used


def _gap(edge: TopoDS_Edge, uses: list[tuple[TopoDS_Edge, TopoDS_Face]]) -> OpenJoint | None:
    """The widest gap between the outlines of the faces at ``edge``, ``None`` if unknown."""
    joints: list[OpenJoint] = []
    try:
        in_space = BRepAdaptor_Curve(edge)
        first, last = in_space.FirstParameter(), in_space.LastParameter()
        outlines = [BRepAdaptor_Curve(used, face) for used, face in uses]
        for outline, other in itertools.permutations(outlines, 2):
            for i in range(_SAMPLES_PER_EDGE):
                parameter = first + (last - first) * i / (_SAMPLES_PER_EDGE - 1)
                gap_m = _distance(outline.Value(parameter), other)
                joints.append(OpenJoint(gap_m, in_space.Value(parameter).Coord()))
    except Exception:
        # OCP raises OCCT exceptions as classes with no common base. The gap only adds to a
        # message, so an edge that OCCT cannot measure must not stop the import.
        return None
    return max(joints, key=lambda joint: joint.gap_m, default=None)


def _distance(point: gp_Pnt, curve: BRepAdaptor_Curve) -> float:
    """Distance from ``point`` to the nearest point of ``curve``."""
    ends = (curve.FirstParameter(), curve.LastParameter())
    distances = [point.Distance(curve.Value(end)) for end in ends]
    nearest = Extrema_ExtPC(point, curve)
    if nearest.IsDone():
        distances += [math.sqrt(nearest.SquareDistance(i)) for i in range(1, nearest.NbExt() + 1)]
    return float(min(distances))
