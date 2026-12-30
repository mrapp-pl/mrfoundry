"""Edges of a STEP solid at which its faces do not meet.

Every edge of an OCCT shape has a tolerance: how far the curve of the edge may lie from the faces
it joins. A solid whose faces miss each other by millimeters is still closed and valid for OCCT
when that tolerance is large enough to cover the gap, so no check of the solid reports it, and only
the triangles show that something is open (issue #2525). :func:`widest_open_joint` finds the place.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Edge, TopoDS_Face, TopoDS_Shape

from mrfoundry.cad.tessellation import _to_edge, _to_face
from mrfoundry.core.units import LENGTH_ZERO_BELOW_M, display_zero, format_significant, mm_text

__all__ = ["OpenJoint", "widest_open_joint"]

_SAMPLES_PER_EDGE: Final = 33
"""Points along an edge at which the gap is measured, both ends included. A numerical setting: a
gap that is wide only between two of the points is measured too small."""


@dataclass(frozen=True)
class OpenJoint:
    """The widest gap between an edge and a face it should lie on.

    Attributes:
        gap_m: Distance between the edge and the outline of the face there.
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


def widest_open_joint(shape: TopoDS_Shape, linear_deflection_m: float) -> OpenJoint | None:
    """The widest gap at an edge of the solids of ``shape``, or ``None`` when their faces meet.

    Only edges with a tolerance above ``linear_deflection_m`` are measured, and only a gap above it
    counts: the triangles may lie that far from the exact surface, so a narrower gap can be their
    rounding. A large tolerance alone is no gap, because a program can write a loose one for faces
    that meet.

    Args:
        shape: The shape in meters.
        linear_deflection_m: The deflection ``shape`` was tessellated with.
    """
    widest: OpenJoint | None = None
    for edge, face in _edges_on_faces(shape):
        if BRep_Tool.Degenerated_s(edge) or BRep_Tool.Tolerance_s(edge) <= linear_deflection_m:
            continue
        joint = _gap(edge, face)
        if (
            joint is not None
            and joint.gap_m > linear_deflection_m
            and (widest is None or joint.gap_m > widest.gap_m)
        ):
            widest = joint
    return widest


def _edges_on_faces(shape: TopoDS_Shape) -> Iterator[tuple[TopoDS_Edge, TopoDS_Face]]:
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    while solids.More():
        faces = TopExp_Explorer(solids.Current(), TopAbs_FACE)
        while faces.More():
            face = _to_face(faces.Current())
            # A face without a surface holds only triangles, so there is nothing to measure.
            if BRep_Tool.Surface_s(face, TopLoc_Location()) is not None:
                edges = TopExp_Explorer(face, TopAbs_EDGE)
                while edges.More():
                    yield _to_edge(edges.Current()), face
                    edges.Next()
            faces.Next()
        solids.Next()


def _gap(edge: TopoDS_Edge, face: TopoDS_Face) -> OpenJoint | None:
    """The largest distance between ``edge`` and its curve on ``face``, ``None`` if unknown."""
    try:
        in_space, on_face = BRepAdaptor_Curve(edge), BRepAdaptor_Curve(edge, face)
        first, last = in_space.FirstParameter(), in_space.LastParameter()
        joints = []
        for i in range(_SAMPLES_PER_EDGE):
            parameter = first + (last - first) * i / (_SAMPLES_PER_EDGE - 1)
            point = in_space.Value(parameter)
            joints.append(OpenJoint(point.Distance(on_face.Value(parameter)), point.Coord()))
    except Exception:
        # OCP raises OCCT exceptions as classes with no common base. The gap only adds to a
        # message, so an edge that OCCT cannot measure must not stop the import.
        return None
    return max(joints, key=lambda joint: joint.gap_m)
