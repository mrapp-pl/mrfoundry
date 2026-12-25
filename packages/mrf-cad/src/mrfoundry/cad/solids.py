"""Solid construction and measurement on OCCT shapes.

All lengths are in meters, areas in square meters and volumes in cubic meters
(AGENTS.md rule 1). STEP files are converted at the boundary in :mod:`.step_io`.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Final

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import (
    BRepGProp,
    BRepGProp_Domain,
    BRepGProp_Face,
    BRepGProp_Vinert,
    BRepGProp_VinertGK,
)
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher
from OCP.GeomAbs import (
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Plane,
    GeomAbs_Sphere,
    GeomAbs_Torus,
)
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.Precision import Precision
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import (
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_FORWARD,
    TopAbs_REVERSED,
    TopAbs_ShapeEnum,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopAbs_VERTEX,
    TopAbs_WIRE,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Face, TopoDS_Shape, TopoDS_Solid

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

_OCCT_CONFUSION_M: Final = Precision.Confusion_s()
"""OCCT's confusion tolerance (``Precision::Confusion``), read from OCCT; in meters here,
as OCCT works in the units of the model. OCCT treats points closer than this as one, so
a shorter length gives an invalid solid or a solid with the wrong volume. The same value
as ``_OCCT_CONFUSION_M`` in :mod:`.t0_solids`."""

_ELEMENTARY_SURFACES: Final = frozenset(
    {GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere, GeomAbs_Torus}
)
"""Surface types whose volume integral OCCT's fixed Gauss rule gets right (#2658)."""

_FREE_FORM_VOLUME_RTOL: Final = 1e-5
"""Relative precision that :func:`volume_m3` asks of OCCT for a body with free-form faces.
A numerical tolerance, not a physical constant.

The volume usually comes out much closer: within 3e-7 relative on the primitives with holes of
#2658 converted to NURBS, below ``STEP_VERIFY_RTOL`` (1e-6), the repository's bound for OCCT
volumes. That is measured, not guaranteed. The precision is a share of the size of the whole
shape, so the error was near 1e-6 for rough splines with many knots, up to 6e-5 for a ball
shell of 1 m radius with a wall of 0.1 mm, and 5e-6 for two small bodies 100 m apart."""

_ROUNDING_MARGIN: Final = 1e3
"""How many times the rounding error of a coordinate :func:`volume_m3` allows as the error of
a distance. Below that OCCT's adaptive integration follows noise and may not return. A
numerical tolerance, not a physical constant."""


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


def _require_above_occt_tolerance(name: str, value: float) -> None:
    """Require a length larger than :data:`_OCCT_CONFUSION_M`, checked before OCCT builds.

    Call it after :func:`_require_positive`, so ``value`` is already a finite float.
    """
    if value <= _OCCT_CONFUSION_M:
        raise ValueError(
            f"{name} is {value!r} m, not larger than the OCCT confusion tolerance of "
            f"{_OCCT_CONFUSION_M!r} m"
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


def _checked_build(solid: TopoDS_Solid, what: str, expected_volume_m3: float) -> TopoDS_Solid:
    """Return ``solid`` after checking that it is valid and has the closed-form volume.

    For dimensions a few times the OCCT confusion tolerance, OCCT can return a solid that
    is invalid, or a valid one that lacks one of the fused primitives (#1416); so it can
    for dimensions far outside any casting scale, such as a riser diameter of ``1e300``.
    The volume must match ``expected_volume_m3`` within ``STEP_VERIFY_RTOL``, the
    repository's bound for OCCT volumes.

    Raises:
        RuntimeError: ``solid`` is invalid or its volume differs from the closed form.
    """
    # Imported here: step_io imports this module.
    from mrfoundry.cad.step_io import STEP_VERIFY_RTOL

    hint = (
        "a dimension is probably too close to the OCCT confusion tolerance of "
        f"{_OCCT_CONFUSION_M!r} m or far outside any casting scale"
    )
    if not is_valid(solid):
        raise RuntimeError(
            f"OCCT built an invalid solid for {what} (BRepCheck_Analyzer found an error); " + hint
        )
    volume = volume_m3(solid)
    if not math.isclose(volume, expected_volume_m3, rel_tol=STEP_VERIFY_RTOL):
        raise RuntimeError(
            f"OCCT built {what} with a volume of {volume!r} m3 instead of "
            f"{expected_volume_m3!r} m3 (relative tolerance {STEP_VERIFY_RTOL!r}); " + hint
        )
    return solid


def _checked_fuse(
    first: TopoDS_Shape, second: TopoDS_Shape, what: str, expected_volume_m3: float
) -> TopoDS_Solid:
    """:func:`_fuse` for two primitives that touch by construction, with :func:`_checked_build`.

    Their union is always one solid, so a result with another number of solids is an OCCT
    failure: a ``RuntimeError`` here, not the ``ValueError`` of :func:`_fuse`.
    """
    try:
        solid = _fuse(first, second, what)
    except ValueError as exc:
        raise RuntimeError(f"OCCT boolean union for {what} is not one solid: {exc}") from exc
    return _checked_build(solid, what, expected_volume_m3)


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
            dimension is a ``bool``, not finite, not positive and normal (below
            ``sys.float_info.min``), or not larger than the OCCT confusion tolerance
            (``Precision::Confusion``, 1e-7 m), for example a ``cylinder_d_m`` of ``5e-8``.
        RuntimeError: OCCT fails to build the box or the cylinder (an OCCT exception
            is wrapped and chained), for example for a box edge of ``1e300``; the OCCT
            boolean union fails or is not one solid; or the result is invalid or its
            volume differs from the closed form (box plus cylinder) by more than
            ``STEP_VERIFY_RTOL`` relative, which OCCT gives for dimensions a few times
            its confusion tolerance, for example a box height of ``1.5e-7``.
    """
    _require_finite_vector("box_size_m", box_size_m)
    size_x, size_y, size_z = box_size_m
    dimensions = (
        ("box x", size_x),
        ("box y", size_y),
        ("box z", size_z),
        ("cylinder_d_m", cylinder_d_m),
        ("cylinder_h_m", cylinder_h_m),
    )
    for name, value in dimensions:
        _require_positive(name, value)
    for name, value in dimensions:
        _require_above_occt_tolerance(name, value)

    with _occt_errors("build the box"):
        box = BRepPrimAPI_MakeBox(size_x, size_y, size_z).Shape()
    with _occt_errors("build the cylinder"):
        cylinder_axis = gp_Ax2(gp_Pnt(size_x / 2.0, size_y / 2.0, size_z), gp_Dir(0.0, 0.0, 1.0))
        cylinder = BRepPrimAPI_MakeCylinder(cylinder_axis, cylinder_d_m / 2.0, cylinder_h_m).Shape()
    expected_volume_m3 = size_x * size_y * size_z + _cylinder_volume_m3(cylinder_d_m, cylinder_h_m)
    return _checked_fuse(box, cylinder, "box with cylinder", expected_volume_m3)


def _cylinder_volume_m3(d_m: float, h_m: float) -> float:
    """Closed-form volume of a cylinder of diameter ``d_m`` and height ``h_m``."""
    radius_m = d_m / 2.0
    # ``radius_m * radius_m`` gives ``inf`` for a huge radius; ``radius_m**2`` raises.
    return math.pi * radius_m * radius_m * h_m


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
            component is a ``bool`` or not finite, or ``axis`` is zero; or a dimension
            that is built (``neck_d_m`` only with a neck) is not larger than the OCCT
            confusion tolerance (``Precision::Confusion``, 1e-7 m), for example a
            ``d_m`` of ``1e-7``.
        RuntimeError: OCCT fails to build the neck or the body (an OCCT exception is
            wrapped and chained); the OCCT boolean union of the neck and the body fails,
            for example for a diameter far outside any casting scale such as ``1e300``
            or a ``neck_h_m`` of ``2e-7``, or is not one solid; or the result is invalid
            or its volume differs from the closed form (neck plus body) by more than
            ``STEP_VERIFY_RTOL`` relative, which OCCT gives for dimensions a few times
            its confusion tolerance, for example an ``h_m`` of ``2e-7`` or a
            ``neck_d_m`` of ``2e-7``, or far outside any casting scale, for example a
            ``d_m`` of ``1e300`` without a neck.
    """
    _require_positive("d_m", d_m)
    _require_positive("h_m", h_m)
    _require_positive("neck_d_m", neck_d_m)
    _require_zero_or_positive("neck_h_m", neck_h_m)
    _require_finite_vector("position_m", position_m)
    _require_finite_vector("axis", axis)
    built = [("d_m", d_m), ("h_m", h_m)]
    if neck_h_m != 0.0:
        built += [("neck_d_m", neck_d_m), ("neck_h_m", neck_h_m)]
    for name, value in built:
        _require_above_occt_tolerance(name, value)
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
    body_volume_m3 = _cylinder_volume_m3(d_m, h_m)
    if neck_h_m == 0.0:
        return _checked_build(_to_solid(body), "riser", body_volume_m3)

    with _occt_errors("build the riser neck"):
        neck_axis = gp_Ax2(gp_Pnt(px, py, pz), direction)
        neck = BRepPrimAPI_MakeCylinder(neck_axis, neck_d_m / 2.0, neck_h_m).Shape()
    expected_volume_m3 = body_volume_m3 + _cylinder_volume_m3(neck_d_m, neck_h_m)
    return _checked_fuse(neck, body, "riser", expected_volume_m3)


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


def _to_face(shape: TopoDS_Shape) -> TopoDS_Face:
    """Downcast a shape whose type is ``TopAbs_FACE`` to ``TopoDS_Face``."""
    # The same two spellings as in :func:`_to_solid`.
    cast = getattr(TopoDS, "Face", None) or TopoDS.Face_s
    return cast(shape)


def _free_form_volume_m3(shape: TopoDS_Shape) -> float | None:
    """Volume of a ``shape`` with free-form faces, integrated adaptively, or ``None``.

    Free-form faces are B-spline, Bezier and offset surfaces, and extrusions and revolutions
    of a curve. ``None`` means that OCCT's fixed rule has to do: there are no such faces, a
    face is unbounded (the adaptive integration does not return) or has triangles but no
    surface, or OCCT failed. So it does for a shape without a solid or a closed shell: the
    number for an open sheet depends on the reference point, and the STEP check needs the one
    that goes with the center of mass of the fixed rule.

    The volume is the sum over the faces of the cone from one common point to the face. The
    precision of each cone is absolute, a share of the whole sum. OCCT's own
    ``BRepGProp.VolumePropertiesGK_s`` makes it relative to each cone, and does not return when
    a cone is only rounding noise, as for a flat face in a plane through the common point.
    Elementary faces are integrated adaptively too: a free-form neighbor gives them a spline
    as an edge, where the fixed rule is also inexact.
    """
    if not _encloses_volume(shape):
        return None
    faces: list[TopoDS_Face] = []
    free_form = False
    box = Bnd_Box()
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = _to_face(explorer.Current())
        if BRep_Tool.Surface_s(face) is None:
            return None
        if face.Orientation() in (TopAbs_FORWARD, TopAbs_REVERSED):
            surface = BRepAdaptor_Surface(face, False)
            free_form = free_form or surface.GetType() not in _ELEMENTARY_SURFACES
            faces.append(face)
            BRepBndLib.Add_s(face, box)
        explorer.Next()
    if not free_form or box.IsOpen():
        return None

    low, high = box.CornerMin(), box.CornerMax()
    center = gp_Pnt(*((a + b) / 2.0 for a, b in zip(_xyz(low), _xyz(high), strict=True)))
    fixed_m3 = [_cone_volume_m3(face, center) for face in faces]
    whole_m3 = math.fsum(abs(cone_m3) for cone_m3 in fixed_m3)
    if not math.isfinite(whole_m3):
        return None
    largest_m = max(abs(value) for value in (*_xyz(low), *_xyz(high)))
    rounding_m3 = _ROUNDING_MARGIN * sys.float_info.epsilon * largest_m * low.SquareDistance(high)
    allowed_m3 = max(_FREE_FORM_VOLUME_RTOL * whole_m3, rounding_m3) / len(faces)

    cones_m3: list[float] = []
    for face, cone_m3 in zip(faces, fixed_m3, strict=True):
        # A cone within the error allowed needs no better value than the fixed rule's.
        if abs(cone_m3) > allowed_m3:
            rtol = max(_FREE_FORM_VOLUME_RTOL, allowed_m3 / abs(cone_m3))
            adaptive = BRepGProp_VinertGK()
            adaptive.SetLocation(center)
            use_spans = True
            surface = BRepGProp_Face(face, use_spans)
            if _has_wires(face):
                error = adaptive.Perform(surface, BRepGProp_Domain(face), rtol)
            else:
                error = adaptive.Perform(surface, rtol)
            # OCCT returns a negative error for a failure.
            if not error >= 0.0:
                return None
            cone_m3 = adaptive.Mass()
        cones_m3.append(cone_m3)
    volume = math.fsum(cones_m3)
    return volume if math.isfinite(volume) else None


def _xyz(point: gp_Pnt) -> Vector3:
    return point.X(), point.Y(), point.Z()


def _cone_volume_m3(face: TopoDS_Face, apex: gp_Pnt) -> float:
    """Signed volume between ``apex`` and ``face``, by OCCT's fixed Gauss rule."""
    surface = BRepGProp_Face(face)
    if _has_wires(face):
        return float(BRepGProp_Vinert(surface, BRepGProp_Domain(face), apex).Mass())
    return float(BRepGProp_Vinert(surface, apex).Mass())


def _has_wires(face: TopoDS_Face) -> bool:
    """Whether ``face`` has a wire. Without one its surface's own bounds are its outline."""
    return bool(TopExp_Explorer(face, TopAbs_WIRE).More())


def _encloses_volume(shape: TopoDS_Shape) -> bool:
    """Whether ``shape`` has a solid or a closed shell."""
    if TopExp_Explorer(shape, TopAbs_SOLID).More():
        return True
    shells = TopExp_Explorer(shape, TopAbs_SHELL)
    while shells.More():
        if BRep_Tool.IsClosed_s(shells.Current()):
            return True
        shells.Next()
    return False


def volume_m3(shape: TopoDS_Shape) -> float:
    """Volume of ``shape`` in cubic meters (the shape must be in meters).

    OCCT's default integration uses a fixed number of Gauss points. That is right for planes,
    cylinders, cones, spheres and tori, but it was 1 % off for a cone with a hole converted to
    NURBS and 6 % off for a revolved spline (#2658). A shape with such free-form faces is
    therefore integrated adaptively (Gauss-Kronrod, split at the knots of the surfaces) with
    :data:`_FREE_FORM_VOLUME_RTOL`.

    Do not use the ``Eps`` form of ``BRepGProp.VolumeProperties_s`` instead: it ignores the
    knots and was up to 44 % off for a slab under a spline surface.

    A shape keeps the fixed rule, and its error, in the cases listed at
    :func:`_free_form_volume_m3`.
    """
    free_form_m3 = _free_form_volume_m3(shape)
    if free_form_m3 is not None:
        return free_form_m3
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return float(properties.Mass())


def area_m2(shape: TopoDS_Shape) -> float:
    """Total surface area of ``shape`` in square meters (the shape must be in meters).

    For free-form faces the area has the error that :func:`volume_m3` avoids: OCCT has no
    adaptive form for areas that splits at the knots. Measured for #2658: up to 0.4 % for
    primitives with holes converted to NURBS, 1.1 % for a block with 400 dimples and holes.
    """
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
