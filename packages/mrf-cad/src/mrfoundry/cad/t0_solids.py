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

from collections.abc import Mapping, Sequence

from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopoDS import TopoDS_Solid

from mrfoundry.cad.solids import _occt_errors, _require_positive, fuse_solids
from mrfoundry.geometry.t0 import Box, T0Solid

__all__ = ["T0_SOLID_NAMES", "make_t0_solid"]

_PARAMETER_NAMES: dict[str, tuple[str, ...]] = {
    "cube": ("edge_m",),
    "plate": ("thickness_m", "length_m", "width_m"),
    "cylinder": ("radius_m", "height_m"),
    "sphere": ("radius_m",),
    "l_junction": ("thickness_m", "leg_m", "depth_m"),
    "t_junction": ("thickness_m", "flange_width_m", "web_height_m", "depth_m"),
    "x_junction": ("thickness_m", "span_m", "depth_m"),
}
"""The parameters each T0 solid needs, as :mod:`mrfoundry.geometry.t0` names them."""

T0_SOLID_NAMES = tuple(_PARAMETER_NAMES)
"""Names of the T0 solids that :func:`make_t0_solid` builds."""


def _checked_parameters(solid: T0Solid) -> Mapping[str, float]:
    """Return the parameters of ``solid`` after checking its name and every needed value.

    Raises:
        ValueError: The name is unknown, a needed parameter is missing, or one is not a
            finite, positive, normal float (the check of the other solid builders).
    """
    names = _PARAMETER_NAMES.get(solid.name)
    if names is None:
        raise ValueError(f"unknown T0 solid {solid.name!r}; expected one of {T0_SOLID_NAMES}")
    p = solid.parameters
    for name in names:
        if name not in p:
            raise ValueError(f"T0 {solid.name} is missing the parameter {name!r}")
        _require_positive(f"T0 {solid.name} parameter {name}", p[name])
    return p


def _box(box: Box, what: str) -> TopoDS_Solid:
    (x0, y0, z0), (x1, y1, z1) = box
    with _occt_errors(f"build a box of {what}"):
        return BRepPrimAPI_MakeBox(gp_Pnt(x0, y0, z0), gp_Pnt(x1, y1, z1)).Solid()


def _union(boxes: Sequence[Box], what: str) -> TopoDS_Solid:
    first, *rest = boxes
    solid = _box(first, what)
    for box in rest:
        solid = fuse_solids(solid, _box(box, what), what)
    return solid


def _boxes(name: str, p: Mapping[str, float]) -> list[Box]:
    """The boxes of a box-built T0 solid, as :mod:`mrfoundry.geometry.t0` places them."""
    if name == "cube":
        half = p["edge_m"] / 2.0
        return [((-half, -half, -half), (half, half, half))]
    if name == "plate":
        t, length, w = p["thickness_m"], p["length_m"], p["width_m"]
        return [((-length / 2, -w / 2, -t / 2), (length / 2, w / 2, t / 2))]
    if name == "l_junction":
        t, leg, d = p["thickness_m"], p["leg_m"], p["depth_m"]
        return [((0.0, 0.0, 0.0), (leg, t, d)), ((0.0, 0.0, 0.0), (t, leg, d))]
    if name == "t_junction":
        t, w, h, d = p["thickness_m"], p["flange_width_m"], p["web_height_m"], p["depth_m"]
        return [((-w / 2, 0.0, 0.0), (w / 2, t, d)), ((-t / 2, t, 0.0), (t / 2, t + h, d))]
    if name == "x_junction":
        t, s, d = p["thickness_m"], p["span_m"], p["depth_m"]
        return [
            ((-s / 2, -t / 2, 0.0), (s / 2, t / 2, d)),
            ((-t / 2, -s / 2, 0.0), (t / 2, s / 2, d)),
        ]
    raise AssertionError(f"no boxes for the T0 solid {name!r}")  # pragma: no cover


def make_t0_solid(solid: T0Solid) -> TopoDS_Solid:
    """Build the exact OCCT solid of a T0 solid, placed as its surface mesh.

    Args:
        solid: A T0 solid from :mod:`mrfoundry.geometry.t0`; its ``name`` and
            ``parameters`` define the shape.

    Raises:
        ValueError: The name is not one of :data:`T0_SOLID_NAMES`, a parameter that the
            solid needs is missing, or one is a ``bool``, not finite, or not positive and
            normal (below ``sys.float_info.min``).
        RuntimeError: OCCT fails to build the solid (an OCCT exception is wrapped and
            chained), for example for a box edge of ``1e300`` or ``1e-9``, or the OCCT
            boolean union of a junction fails.
    """
    p = _checked_parameters(solid)
    what = f"T0 {solid.name}"
    if solid.name == "cylinder":
        r, h = p["radius_m"], p["height_m"]
        axis = gp_Ax2(gp_Pnt(0.0, 0.0, -h / 2.0), gp_Dir(0.0, 0.0, 1.0))
        with _occt_errors(f"build the {what}"):
            return BRepPrimAPI_MakeCylinder(axis, r, h).Solid()
    if solid.name == "sphere":
        with _occt_errors(f"build the {what}"):
            return BRepPrimAPI_MakeSphere(gp_Pnt(0.0, 0.0, 0.0), p["radius_m"]).Solid()
    boxes = _boxes(solid.name, p)
    if len(boxes) == 1:
        return _box(boxes[0], what)
    return _union(boxes, what)
