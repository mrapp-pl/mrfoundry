"""Solid construction and measurement on OCCT shapes.

All lengths are in meters, areas in square meters and volumes in cubic meters
(AGENTS.md rule 1). STEP files are converted at the boundary in :mod:`.step_io`.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import (
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_ShapeEnum,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopAbs_VERTEX,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape, TopoDS_Solid

from mrfoundry.core.validity import is_normal_positive

__all__ = [
    "ShapeSignature",
    "Vector3",
    "area_m2",
    "fuse_solids",
    "fuse_with_casting",
    "is_closed_solid",
    "is_valid",
    "make_box_with_cylinder",
    "make_cylindrical_riser",
    "shape_signature",
    "volume_m3",
]

Vector3 = tuple[float, float, float]
"""A point or direction in 3D, in meters for points."""


def _require_number(name: str, value: object) -> None:
    """Reject ``bool``: it is an ``int`` subclass, so ``True`` would pass as ``1``."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number, not a bool, got {value!r}")


def _require_normal(name: str, value: float) -> None:
    """Reject a positive subnormal ``value``, with the same message as the rules."""
    if not is_normal_positive(value):
        raise ValueError(
            f"{name} = {value} must be a normal float, not subnormal (below the smallest "
            "normal float, so it has lost precision)"
        )


def _is_finite(value: float) -> bool:
    """Return ``math.isfinite(value)``, but ``False`` for an ``int`` beyond the float range.

    ``math.isfinite`` converts an ``int`` to ``float`` and raises ``OverflowError`` for one
    such as ``10**400``; this module reports that as its own ``ValueError`` instead.
    """
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _safe_repr(value: object) -> str:
    """Return ``repr(value)``, or a short form when ``repr`` itself raises ``ValueError``.

    ``repr`` raises ``ValueError`` for an ``int`` with more digits than
    ``sys.int_max_str_digits``. That error would hide this module's own message, which
    names the argument.
    """
    try:
        return repr(value)
    except ValueError:
        if isinstance(value, tuple | list):
            return "(" + ", ".join(_safe_repr(item) for item in value) + ")"
        if isinstance(value, int):
            return f"<int with {value.bit_length()} bits>"
        return f"<{type(value).__name__}>"


def _require_positive(name: str, value: float) -> None:
    """Require a finite, positive, normal float (at least ``sys.float_info.min``).

    Subnormal values are not usable as solid dimensions: OCCT either fails later with a
    misleading error or does not return at all.
    """
    _require_number(name, value)
    if not (_is_finite(value) and value > 0.0):
        raise ValueError(f"{name} must be a finite positive number, got {_safe_repr(value)}")
    _require_normal(name, value)


def _require_zero_or_positive(name: str, value: float) -> None:
    """Require ``0`` or a finite, positive, normal float (see :func:`_require_positive`)."""
    _require_number(name, value)
    if not (_is_finite(value) and value >= 0.0):
        raise ValueError(f"{name} must be a finite non-negative number, got {_safe_repr(value)}")
    if value != 0.0:
        _require_normal(name, value)


def _require_finite_vector(name: str, vector: Vector3) -> None:
    if len(vector) != 3 or not all(
        not isinstance(component, bool) and _is_finite(component) for component in vector
    ):
        raise ValueError(
            f"{name} must be three finite numbers (not bools), got {_safe_repr(vector)}"
        )


@contextmanager
def _occt_errors(action: str) -> Iterator[None]:
    """Turn an OCCT exception raised inside the block into a chained ``RuntimeError``.

    OCP raises OCCT exceptions as classes that derive directly from ``Exception``
    (``Standard_DomainError`` for a box edge of ``1e300``, for example), with no common
    OCCT base class to catch instead. Keep only OCCT calls inside the block, so that this
    module's own ``ValueError`` is not turned into a ``RuntimeError``.
    """
    try:
        yield
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        raise RuntimeError(f"OCCT failed to {action}: {detail}") from exc


def _to_solid(shape: TopoDS_Shape) -> TopoDS_Solid:
    """Downcast a shape whose type is ``TopAbs_SOLID`` to ``TopoDS_Solid``."""
    # OCP 8 exposes the cast as ``TopoDS.Solid``; OCP 7.x as ``TopoDS.Solid_s``.
    cast = getattr(TopoDS, "Solid", None) or TopoDS.Solid_s
    return cast(shape)


def _single_solid(shape: TopoDS_Shape, what: str) -> TopoDS_Solid:
    """Return the only solid in ``shape``; raise ``ValueError`` if there is not exactly one."""
    solids: list[TopoDS_Shape] = []
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    while explorer.More():
        solids.append(explorer.Current())
        explorer.Next()
    if len(solids) != 1:
        raise ValueError(f"{what} has {len(solids)} solids, expected exactly 1")
    return _to_solid(solids[0])


def _fuse(first: TopoDS_Shape, second: TopoDS_Shape, what: str) -> TopoDS_Solid:
    """Boolean union of two shapes, with coplanar faces merged, as one solid."""
    with _occt_errors(f"build the boolean union for {what}"):
        fuse = BRepAlgoAPI_Fuse(first, second)
        done = fuse.IsDone()
    if not done:
        raise RuntimeError(f"OCCT boolean union failed for {what}")
    with _occt_errors(f"merge the coplanar faces of {what}"):
        unify = ShapeUpgrade_UnifySameDomain(fuse.Shape(), True, True, False)
        unify.Build()
        unified = unify.Shape()
    return _single_solid(unified, what)


def make_box_with_cylinder(
    box_size_m: Vector3 = (0.1, 0.08, 0.05),
    cylinder_d_m: float = 0.04,
    cylinder_h_m: float = 0.04,
) -> TopoDS_Solid:
    """Demo solid for the stack "hello world": a box with a cylinder on its top face.

    The box has one corner at the origin and spans ``box_size_m`` along +x, +y and +z.
    The cylinder stands on the center of the top face (z = box height) along +z. The
    default dimensions are arbitrary demo geometry.

    Raises:
        ValueError: a ``box_size_m`` component is a ``bool`` or not finite, or a
            dimension is a ``bool``, not finite, or not positive and normal (below
            ``sys.float_info.min``).
        RuntimeError: OCCT fails to build the box or the cylinder (an OCCT exception
            is wrapped and chained), for example for a box edge of ``1e300`` or
            ``1e-300``, or the OCCT boolean union fails.
    """
    _require_finite_vector("box_size_m", box_size_m)
    size_x, size_y, size_z = box_size_m
    for name, value in (("box x", size_x), ("box y", size_y), ("box z", size_z)):
        _require_positive(name, value)
    _require_positive("cylinder_d_m", cylinder_d_m)
    _require_positive("cylinder_h_m", cylinder_h_m)

    with _occt_errors("build the box"):
        box = BRepPrimAPI_MakeBox(size_x, size_y, size_z).Shape()
    with _occt_errors("build the cylinder"):
        cylinder_axis = gp_Ax2(gp_Pnt(size_x / 2.0, size_y / 2.0, size_z), gp_Dir(0.0, 0.0, 1.0))
        cylinder = BRepPrimAPI_MakeCylinder(cylinder_axis, cylinder_d_m / 2.0, cylinder_h_m).Shape()
    return _fuse(box, cylinder, "box with cylinder")


def make_cylindrical_riser(
    d_m: float,
    h_m: float,
    neck_d_m: float,
    neck_h_m: float,
    position_m: Vector3,
    axis: Vector3,
) -> TopoDS_Solid:
    """Build a cylindrical riser as one solid: a neck and the riser body on top of it.

    Args:
        d_m: riser body diameter.
        h_m: riser body height.
        neck_d_m: neck diameter.
        neck_h_m: neck height; ``0`` builds the body without a neck.
        position_m: center of the neck base, the point where the riser meets the casting.
        axis: direction from the casting into the riser; any non-zero finite length.

    The neck spans ``[0, neck_h_m]`` along ``axis`` from ``position_m`` and the body
    spans ``[neck_h_m, neck_h_m + h_m]``.

    Raises:
        ValueError: a dimension is a ``bool``, not finite, or not positive and normal
            (below ``sys.float_info.min``; ``neck_h_m`` may also be ``0``), a vector
            component is a ``bool`` or not finite, or ``axis`` is zero.
        RuntimeError: OCCT fails to build the neck or the body (an OCCT exception is
            wrapped and chained), or the OCCT boolean union of the neck and the body
            fails, for example for a diameter far outside any casting scale such as
            ``1e300``.
    """
    _require_positive("d_m", d_m)
    _require_positive("h_m", h_m)
    _require_positive("neck_d_m", neck_d_m)
    _require_zero_or_positive("neck_h_m", neck_h_m)
    _require_finite_vector("position_m", position_m)
    _require_finite_vector("axis", axis)
    # Scale by the largest absolute component first, so that the length of a finite axis
    # such as (1.5e308, 1.5e308, 1.5e308) does not overflow to inf.
    components = tuple(float(component) for component in axis)
    scale = max(abs(component) for component in components)
    if scale == 0.0:
        raise ValueError("axis must be a non-zero vector")
    scaled = tuple(component / scale for component in components)
    length = math.hypot(*scaled)
    ux, uy, uz = (component / length for component in scaled)
    px, py, pz = position_m

    with _occt_errors("build the riser body"):
        direction = gp_Dir(ux, uy, uz)
        body_base = gp_Pnt(px + ux * neck_h_m, py + uy * neck_h_m, pz + uz * neck_h_m)
        body = BRepPrimAPI_MakeCylinder(gp_Ax2(body_base, direction), d_m / 2.0, h_m).Shape()
    if neck_h_m == 0.0:
        return _to_solid(body)

    with _occt_errors("build the riser neck"):
        neck_axis = gp_Ax2(gp_Pnt(px, py, pz), direction)
        neck = BRepPrimAPI_MakeCylinder(neck_axis, neck_d_m / 2.0, neck_h_m).Shape()
    return _fuse(neck, body, "riser")


def fuse_solids(
    first: TopoDS_Shape, second: TopoDS_Shape, what: str = "union of two solids"
) -> TopoDS_Solid:
    """Boolean union of two touching or overlapping solids, returned as one solid.

    Coplanar faces of the result are merged, so two boxes that share a face give a solid
    with the faces of their union and no inner seam.

    Args:
        first: The first solid.
        second: The second solid.
        what: What is being fused, for the error messages.

    Raises:
        ValueError: the union is not exactly one solid, for example because the solids
            do not touch.
        RuntimeError: the OCCT boolean operation fails (an OCCT exception is wrapped
            and chained).
    """
    return _fuse(first, second, what)


def fuse_with_casting(casting: TopoDS_Shape, riser: TopoDS_Shape) -> TopoDS_Solid:
    """Boolean union of a casting and a riser, returned as one solid.

    Raises:
        ValueError: the union is not exactly one solid, for example because the riser
            does not touch the casting.
        RuntimeError: the OCCT boolean operation fails (an OCCT exception is wrapped
            and chained).
    """
    return _fuse(casting, riser, "casting with riser")


def is_valid(shape: TopoDS_Shape) -> bool:
    """Return ``True`` when OCCT's ``BRepCheck_Analyzer`` finds no topological or
    geometric error in ``shape``."""
    if shape.IsNull():
        return False
    return bool(BRepCheck_Analyzer(shape).IsValid())


def is_closed_solid(shape: TopoDS_Shape) -> bool:
    """Return ``True`` when ``shape`` contains at least one SOLID whose shells are all closed.

    ``BRepCheck_Analyzer`` accepts a valid open shell, so :func:`is_valid` alone does not
    tell a solid from a surface. A shell is closed when ``BRep_Tool.IsClosed_s`` finds every
    edge shared by two faces. A bare shell or face (an open surface model) is not a solid.
    """
    if shape.IsNull():
        return False
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    while solids.More():
        shells = TopExp_Explorer(solids.Current(), TopAbs_SHELL)
        found_shell = False
        all_closed = True
        while shells.More():
            found_shell = True
            if not BRep_Tool.IsClosed_s(shells.Current()):
                all_closed = False
                break
            shells.Next()
        if found_shell and all_closed:
            return True
        solids.Next()
    return False


def volume_m3(shape: TopoDS_Shape) -> float:
    """Volume of ``shape`` in cubic meters (the shape must be in meters)."""
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return float(properties.Mass())


def area_m2(shape: TopoDS_Shape) -> float:
    """Total surface area of ``shape`` in square meters (the shape must be in meters)."""
    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, properties)
    return float(properties.Mass())


@dataclass(frozen=True)
class ShapeSignature:
    """Volume, area and topology counts of a shape, for reproducibility checks.

    Counts are of unique sub-shapes: a face shared by two solids counts once.
    """

    volume_m3: float
    area_m2: float
    solids: int
    shells: int
    faces: int
    edges: int
    vertices: int


def _count_unique(shape: TopoDS_Shape, kind: TopAbs_ShapeEnum) -> int:
    shapes = IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher()
    TopExp.MapShapes_s(shape, kind, shapes)
    return int(shapes.Extent())


def shape_signature(shape: TopoDS_Shape) -> ShapeSignature:
    """Measure ``shape`` (in meters): volume, area and numbers of solids, shells, faces,
    edges and vertices."""
    return ShapeSignature(
        volume_m3=volume_m3(shape),
        area_m2=area_m2(shape),
        solids=_count_unique(shape, TopAbs_SOLID),
        shells=_count_unique(shape, TopAbs_SHELL),
        faces=_count_unique(shape, TopAbs_FACE),
        edges=_count_unique(shape, TopAbs_EDGE),
        vertices=_count_unique(shape, TopAbs_VERTEX),
    )
