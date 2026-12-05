"""OCCT solids of the T0 reference solids, for STEP files of the same geometry.

:mod:`mrfoundry.geometry.t0` builds the T0 solids as surface meshes with analytic
properties. :func:`make_t0_solid` builds the exact B-rep solid of the same T0 solid, from
its name and parameters, in the same place: the cube, plate, cylinder and sphere are
centered at the origin (the cylinder axis along z), and the L, T and X junctions are the
unions of the same boxes as their meshes. Written with :func:`~mrfoundry.cad.write_step`,
it gives a STEP file of a T0 solid, so the STEP import path can be checked against the
analytic values without committing CAD files.

The cylinder and the sphere are exact here (B-rep surfaces), while their meshes in
:mod:`mrfoundry.geometry.t0` are faceted. All lengths are in meters; nothing here is a
physical constant.
"""

from __future__ import annotations

from collections.abc import Sequence

from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopoDS import TopoDS_Shape, TopoDS_Solid

from mrfoundry.cad.solids import _fuse, _to_solid
from mrfoundry.geometry.t0 import Box, T0Solid

__all__ = ["T0_SOLID_NAMES", "make_t0_solid"]

T0_SOLID_NAMES = ("cube", "plate", "cylinder", "sphere", "l_junction", "t_junction", "x_junction")
"""Names of the T0 solids that :func:`make_t0_solid` builds."""


def _box(box: Box) -> TopoDS_Shape:
    (x0, y0, z0), (x1, y1, z1) = box
    return BRepPrimAPI_MakeBox(gp_Pnt(x0, y0, z0), gp_Pnt(x1, y1, z1)).Shape()


def _union(boxes: Sequence[Box], what: str) -> TopoDS_Solid:
    first, *rest = boxes
    shape = _box(first)
    for box in rest:
        shape = _fuse(shape, _box(box), what)
    return _to_solid(shape)


def _boxes(solid: T0Solid) -> list[Box]:
    """The boxes of a box-built T0 solid, as :mod:`mrfoundry.geometry.t0` places them."""
    p = solid.parameters
    if solid.name == "cube":
        half = p["edge_m"] / 2.0
        return [((-half, -half, -half), (half, half, half))]
    if solid.name == "plate":
        t, length, w = p["thickness_m"], p["length_m"], p["width_m"]
        return [((-length / 2, -w / 2, -t / 2), (length / 2, w / 2, t / 2))]
    if solid.name == "l_junction":
        t, leg, d = p["thickness_m"], p["leg_m"], p["depth_m"]
        return [((0.0, 0.0, 0.0), (leg, t, d)), ((0.0, 0.0, 0.0), (t, leg, d))]
    if solid.name == "t_junction":
        t, w, h, d = p["thickness_m"], p["flange_width_m"], p["web_height_m"], p["depth_m"]
        return [((-w / 2, 0.0, 0.0), (w / 2, t, d)), ((-t / 2, t, 0.0), (t / 2, t + h, d))]
    if solid.name == "x_junction":
        t, s, d = p["thickness_m"], p["span_m"], p["depth_m"]
        return [
            ((-s / 2, -t / 2, 0.0), (s / 2, t / 2, d)),
            ((-t / 2, -s / 2, 0.0), (t / 2, s / 2, d)),
        ]
    raise ValueError(f"unknown T0 solid {solid.name!r}; expected one of {T0_SOLID_NAMES}")


def make_t0_solid(solid: T0Solid) -> TopoDS_Solid:
    """Build the exact OCCT solid of a T0 solid, placed as its surface mesh.

    Args:
        solid: A T0 solid from :mod:`mrfoundry.geometry.t0`; its ``name`` and
            ``parameters`` define the shape.

    Raises:
        ValueError: The name is not one of :data:`T0_SOLID_NAMES`.
    """
    p = solid.parameters
    if solid.name == "cylinder":
        r, h = p["radius_m"], p["height_m"]
        axis = gp_Ax2(gp_Pnt(0.0, 0.0, -h / 2.0), gp_Dir(0.0, 0.0, 1.0))
        return _to_solid(BRepPrimAPI_MakeCylinder(axis, r, h).Shape())
    if solid.name == "sphere":
        return _to_solid(BRepPrimAPI_MakeSphere(gp_Pnt(0.0, 0.0, 0.0), p["radius_m"]).Shape())
    boxes = _boxes(solid)
    if len(boxes) == 1:
        return _to_solid(_box(boxes[0]))
    return _union(boxes, f"T0 {solid.name}")
