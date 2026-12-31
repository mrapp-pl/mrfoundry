"""Solid construction and measurement on OCCT shapes.

All lengths are in meters, areas in square meters and volumes in cubic meters
(AGENTS.md rule 1). STEP files are converted at the boundary in :mod:`.step_io`.
"""

from __future__ import annotations

import itertools
import math
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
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
from OCP.collections import Array1_double, IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher
from OCP.Geom import Geom_BSplineSurface
from OCP.Geom2d import Geom2d_Line
from OCP.Geom2dAdaptor import Geom2dAdaptor_Curve
from OCP.GeomAbs import (
    GeomAbs_BezierSurface,
    GeomAbs_BSplineSurface,
    GeomAbs_CN,
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Line,
    GeomAbs_OffsetSurface,
    GeomAbs_Plane,
    GeomAbs_Sphere,
    GeomAbs_SurfaceOfExtrusion,
    GeomAbs_SurfaceOfRevolution,
    GeomAbs_Torus,
)
from OCP.GeomConvert import GeomConvert
from OCP.gp import gp_Ax2, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d, gp_Vec, gp_Vec2d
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
from OCP.TopoDS import (
    TopoDS,
    TopoDS_Compound,
    TopoDS_Edge,
    TopoDS_Face,
    TopoDS_Shape,
    TopoDS_Solid,
)

from mrfoundry.core.validity import is_normal_positive

__all__ = [
    "ShapeSignature",
    "Vector3",
    "area_m2",
    "center_and_inertia",
    "compound_of",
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

_Floats = NDArray[np.float64]

_FREE_FORM_AREA_RTOL: Final = 1e-7
"""Relative precision that :func:`area_m2` and :func:`center_and_inertia` ask for a shape with
free-form faces: a tenth of ``STEP_VERIFY_RTOL``, so that two values of the same shape agree
within that. A numerical tolerance, not a physical constant."""

_AREA_MAX_POINTS: Final = 3_000_000
"""After about how many points of a shape :func:`area_m2` and :func:`center_and_inertia` stop
splitting and take what they have, so that they always end. Each face has an equal share, but at
least :data:`_AREA_MIN_POINTS`. The first pass, split at the knots only, is always complete."""

_AREA_MIN_POINTS: Final = 300_000
"""The share of a face in a shape with many faces."""

_AREA_POINTS_AT_ONCE: Final = 100_000
"""About how many points of a face are evaluated in one step, to bound the memory."""

_SPLINE_ROUNDING: Final = 1e-10
"""Relative difference below which two poles or weights of a spline count as equal."""

_ON_KNOT: Final = 1e-10
"""Distance from a knot, as a share of the size of the face in the parameters, below which a
point counts as on the knot."""

_CROSSING_SAMPLES: Final = 9
"""At how many points of a smooth piece of an edge the crossings with the knots are looked for."""

_SAMPLE_SHIFT: Final = 1.0 / math.pi
"""How far the points along an edge are moved from even spacing, as a share of the spacing. Any
number that is not a simple fraction does."""

_OUTLINE_GAP: Final = 1e-2
"""How open a wire may be, as a share of the size of its face in the parameters."""


def _gauss_rules() -> tuple[_Floats, _Floats, _Floats]:
    """Nodes of two Gauss rules on (0, 1), the weights of the finer one, and those of the
    difference between the two, which estimates the error."""
    fine_nodes, fine_weights = np.polynomial.legendre.leggauss(11)
    coarse_nodes, coarse_weights = np.polynomial.legendre.leggauss(6)
    weights = np.concatenate((fine_weights, np.zeros(6))) / 2.0
    error_weights = np.concatenate((fine_weights, -coarse_weights)) / 2.0
    return (np.concatenate((fine_nodes, coarse_nodes)) + 1.0) / 2.0, weights, error_weights


_GAUSS_NODES, _GAUSS_WEIGHTS, _GAUSS_ERROR_WEIGHTS = _gauss_rules()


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


def compound_of(shapes: Iterable[TopoDS_Shape]) -> TopoDS_Compound:
    """Put every solid of ``shapes`` into one flat compound, in the order given.

    Nothing is fused, cut or checked: solids that share a volume keep it, and the volume of the
    compound counts it once for each of them.
    """
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for shape in shapes:
        solids = TopExp_Explorer(shape, TopAbs_SOLID)
        while solids.More():
            builder.Add(compound, solids.Current())
            solids.Next()
    return compound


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


def _to_edge(shape: TopoDS_Shape) -> TopoDS_Edge:
    """Downcast a shape whose type is ``TopAbs_EDGE`` to ``TopoDS_Edge``."""
    # The same two spellings as in :func:`_to_solid`.
    cast = getattr(TopoDS, "Edge", None) or TopoDS.Edge_s
    return cast(shape)


def _free_form_faces(shape: TopoDS_Shape) -> tuple[list[TopoDS_Face], Bnd_Box] | None:
    """The faces of ``shape`` and their box, or ``None`` when OCCT's fixed rule has to do.

    So it does when there are no free-form faces, when a face is unbounded, and when one has
    triangles but no surface.
    """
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
    return faces, box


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
    found = _free_form_faces(shape)
    if found is None:
        return None
    faces, box = found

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


def _xyz(point: gp_Pnt | gp_Vec) -> Vector3:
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


class _AreaDensity:
    """Area per unit of the parameters ``(p, q)`` of a face, where ``p`` is u or v.

    ``p`` is the direction along which the density is constant, when the type of the surface
    tells, otherwise the one with fewer knots.
    """

    def __init__(self, surface: BRepAdaptor_Surface, reference: _Floats | None = None) -> None:
        """``reference`` is the point that :meth:`_point_and_normal` measures from, by default
        the middle of the poles."""
        kind = surface.GetType()
        base = surface
        offset_m = 0.0
        if kind == GeomAbs_OffsetSurface:
            # The surface it is offset from tells the density, and is much faster to evaluate.
            base, offset_m = surface.BasisSurface(), surface.OffsetValue()
            kind = base.GetType()
        u_knots = _interval_ends(surface.NbUIntervals, surface.UIntervals)
        v_knots = _interval_ends(surface.NbVIntervals, surface.VIntervals)
        constant_in_u = kind in _ELEMENTARY_SURFACES or kind == GeomAbs_SurfaceOfRevolution
        constant_in_v = kind == GeomAbs_SurfaceOfExtrusion
        poles: _Floats | None = None
        if kind in (GeomAbs_BSplineSurface, GeomAbs_BezierSurface):
            if kind == GeomAbs_BSplineSurface:
                spline = base.BSpline()
            else:
                spline = GeomConvert.SurfaceToBSplineSurface_s(base.Bezier())
            u_basis, v_basis, poles, reference = _spline_parts(spline, reference)
            constant_in_u = _is_translated_line(poles)
            constant_in_v = _is_translated_line(poles.swapaxes(0, 1))
        self.is_constant_in_p = constant_in_u or constant_in_v
        self.p_is_u = constant_in_u or (not constant_in_v and len(u_knots) <= len(v_knots))
        self.p_knots, self.q_knots = (u_knots, v_knots) if self.p_is_u else (v_knots, u_knots)
        self._surface = surface
        self._reference = np.zeros(3) if reference is None else reference
        self._poles = poles
        if poles is not None:
            self._p_basis, self._q_basis = u_basis, v_basis
            if self.p_is_u:
                self._poles = poles.swapaxes(0, 1)
            else:
                self._p_basis, self._q_basis = v_basis, u_basis
        self._offset_m = offset_m if self.p_is_u else -offset_m  # the normal is along p x q
        if offset_m and poles is not None and not self._agrees_with_surface():
            self._poles = None

    def _agrees_with_surface(self) -> bool:
        """Whether the poles give the points and normals of the surface itself, at a few places."""
        p = self.p_knots[0] + np.ptp(self.p_knots) * np.array([0.21, 0.47, 0.83])
        q = self.q_knots[0] + np.ptp(self.q_knots) * np.array([0.17, 0.59, 0.88])
        return all(
            np.abs(mine - exact).max() <= 1e-6 * np.abs(exact).max()
            for mine, exact in zip(self._from_poles(p, q), self._from_surface(p, q), strict=True)
        )

    def at(self, p: _Floats, q: _Floats) -> _Floats:
        """Density at ``(p[i, k], q[i])``, or at ``(p[k], q[i])`` for a one-dimensional ``p``."""
        _, normal = self._point_and_normal(p, q)
        density: _Floats = np.sqrt((normal * normal).sum(axis=-1))
        return density

    def _point_and_normal(self, p: _Floats, q: _Floats) -> tuple[_Floats, _Floats]:
        """The point from the reference, and the cross product of its derivatives by p and q."""
        if self._poles is None:
            return self._from_surface(p, q)
        return self._from_poles(p, q)

    def _from_surface(self, p: _Floats, q: _Floats) -> tuple[_Floats, _Floats]:
        point, along_p, along_q = self._derivatives(np.broadcast_to(p, (len(q), p.shape[-1])), q)
        return point, _cross(along_p, along_q)

    def _derivatives(self, p: _Floats, q: _Floats) -> tuple[_Floats, _Floats, _Floats]:
        """The point from the reference and its derivatives by p and q, by OCCT."""
        values = np.empty((*p.shape, 9))
        point, along_u, along_v = gp_Pnt(), gp_Vec(), gp_Vec()
        along_p, along_q = (along_u, along_v) if self.p_is_u else (along_v, along_u)
        for i, q_i in enumerate(q.tolist()):
            for k, p_k in enumerate(p[i].tolist()):
                u, v = (p_k, q_i) if self.p_is_u else (q_i, p_k)
                self._surface.D1(u, v, point, along_u, along_v)
                values[i, k] = (*_xyz(point), *_xyz(along_p), *_xyz(along_q))
        return values[..., :3] - self._reference, values[..., 3:6], values[..., 6:]

    def _from_poles(self, p: _Floats, q: _Floats) -> tuple[_Floats, _Floats]:
        assert self._poles is not None
        # First the poles of the curves q = const and of their derivatives by q, then the points.
        columns, by_q = self._q_basis.at(q)
        near = self._poles[columns]
        orders = 3 if self._offset_m else 2
        curves = [np.einsum("id,idnc->inc", by_q[order], near) for order in range(orders)]
        columns, by_p = self._p_basis.at(p)
        if p.ndim == 1:
            picked = [curve[:, columns] for curve in curves]
            formula = "kd,ikdc->ikc"
        else:
            row = np.arange(len(q))[:, None, None]
            picked = [curve[row, columns] for curve in curves]
            formula = "ikd,ikdc->ikc"

        def derivative(p_order: int, q_order: int) -> tuple[_Floats, _Floats]:
            """Of the weighted point, and of the weight."""
            both = np.einsum(formula, by_p[p_order], picked[q_order])
            return both[..., :3], both[..., 3:]

        point, weight = derivative(0, 0)
        point = point / weight
        a, a_weight = derivative(1, 0)
        a = (a - point * a_weight) / weight
        b, b_weight = derivative(0, 1)
        b = (b - point * b_weight) / weight
        normal = _cross(a, b)
        if not self._offset_m:
            return point, normal

        # The offset moves the point along the unit normal n, so the derivatives a and b change
        # by the offset times those of n.
        length = np.sqrt((normal * normal).sum(axis=-1, keepdims=True))
        length = np.where(length > 0.0, length, np.inf)  # no normal at a pole
        unit = normal / length
        aa, aa_weight = derivative(2, 0)
        aa = (aa - 2.0 * a * a_weight - point * aa_weight) / weight
        bb, bb_weight = derivative(0, 2)
        bb = (bb - 2.0 * b * b_weight - point * bb_weight) / weight
        ab, ab_weight = derivative(1, 1)
        ab = (ab - a * b_weight - b * a_weight - point * ab_weight) / weight
        moved = []
        for side, change in (
            (a, _cross(aa, b) + _cross(a, ab)),
            (b, _cross(ab, b) + _cross(a, bb)),
        ):
            along = (change * unit).sum(axis=-1, keepdims=True)
            turn = (change - along * unit) / length
            moved.append(side + self._offset_m * turn)
        return point + self._offset_m * unit, _cross(moved[0], moved[1])


class _MomentDensity(_AreaDensity):
    """Mass, and first and second moments about ``reference``, per unit of ``(p, q)``.

    They are on a new last axis: 1, x, y, z, xx, yy, zz, xy, xz and yz. Lengths are divided by
    ``size_m``, so that one bound for the error suits them all. The mass is the area of the
    face, or the volume of the cone from ``reference`` to the face with its sign.
    """

    def __init__(
        self,
        surface: BRepAdaptor_Surface,
        reference: _Floats,
        size_m: float,
        *,
        of_surface: bool,
    ) -> None:
        kind = surface.GetType()
        if kind == GeomAbs_OffsetSurface:
            kind = surface.BasisSurface().GetType()
        self._p_shifts = kind in (GeomAbs_Plane, GeomAbs_SurfaceOfExtrusion)
        self._p_turns = not self._p_shifts and (
            kind in _ELEMENTARY_SURFACES or kind == GeomAbs_SurfaceOfRevolution
        )
        super().__init__(surface, reference)
        self._size_m, self._of_surface = size_m, of_surface
        # The point moves even where the area per unit of p does not change.
        self.is_constant_in_p = False

    def at(self, p: _Floats, q: _Floats) -> _Floats:
        point, normal = self._point_and_normal(p, q)
        x, y, z = np.moveaxis(point / self._size_m, -1, 0)
        normal = normal / self._size_m**2
        if self._of_surface:
            mass = first = second = np.sqrt((normal * normal).sum(axis=-1))
        else:
            # A cone over a small piece of the face at r: the integrals of 1, r and r r from the
            # apex to the piece are 1/3, 1/4 and 1/5 of their values at the piece.
            height = (point * normal).sum(axis=-1) / self._size_m
            if not self.p_is_u:
                height = -height  # the normal of the face is along u x v
            mass, first, second = height / 3.0, height / 4.0, height / 5.0
        return np.stack(
            (
                mass,
                *(first * x, first * y, first * z),
                *(second * x * x, second * y * y, second * z * z),
                *(second * x * y, second * x * z, second * y * z),
            ),
            axis=-1,
        )

    def _derivatives(self, p: _Floats, q: _Floats) -> tuple[_Floats, _Floats, _Floats]:
        """As in the base class, but where ``p`` only turns or shifts the point, OCCT is asked
        at three values of ``p`` or at one."""
        if not (self._p_shifts or self._p_turns):
            return super()._derivatives(p, q)
        if self._p_shifts:
            start = float(self.p_knots[0])
            point, along_p, along_q = super()._derivatives(np.full((len(q), 1), start), q)
            shape = (*p.shape, 3)
            return (
                point + (p - start)[..., None] * along_p,
                np.broadcast_to(along_p, shape),
                np.broadcast_to(along_q, shape),
            )
        angles = np.broadcast_to(np.array([0.0, math.pi / 2.0, math.pi]), (len(q), 3))
        cosine, sine = np.cos(p)[..., None], np.sin(p)[..., None]
        turned = []
        points, _, by_q = super()._derivatives(angles, q)
        for values in (points, by_q):
            middle = (values[:, :1] + values[:, 2:]) / 2.0
            to_cosine, to_sine = values[:, :1] - middle, values[:, 1:2] - middle
            turned.append(middle + to_cosine * cosine + to_sine * sine)
            if values is points:
                along_p = to_sine * cosine - to_cosine * sine
        return turned[0], along_p, turned[1]


def _cross(a: _Floats, b: _Floats) -> _Floats:
    """``numpy.cross`` on the last axis, but faster."""
    return np.stack(
        (
            a[..., 1] * b[..., 2] - a[..., 2] * b[..., 1],
            a[..., 2] * b[..., 0] - a[..., 0] * b[..., 2],
            a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0],
        ),
        axis=-1,
    )


class _BSplineBasis:
    """The B-spline functions of one direction that are not zero at a parameter."""

    def __init__(self, knots: _Floats, degree: int, period: float) -> None:
        self._knots, self._degree, self._period = knots, degree, period

    def at(self, x: _Floats) -> tuple[NDArray[np.intp], list[_Floats]]:
        """Index of the ``degree + 1`` functions, on a new last axis, and their derivatives of
        order 0, 1 and 2.

        The recursion of Cox and de Boor. Outside the knots the end pieces go on.
        """
        knots, degree = self._knots, self._degree
        if self._period:
            first = knots[degree]
            x = first + np.mod(x - first, self._period)
        span = np.searchsorted(knots, x, side="right") - 1
        span = np.clip(span, degree, len(knots) - degree - 2)
        values = [np.ones(x.shape)]
        slopes = [np.zeros(x.shape)]
        bends = [np.zeros(x.shape)]
        for order in range(1, degree + 1):
            raised = [np.zeros(x.shape) for _ in range(order + 1)]
            lower_slopes, slopes = slopes, [np.zeros(x.shape) for _ in range(order + 1)]
            bends = [np.zeros(x.shape) for _ in range(order + 1)]
            for i, value in enumerate(values):
                low, high = knots[span + 1 - order + i], knots[span + 1 + i]
                share = value / (high - low)
                raised[i] += (high - x) * share
                raised[i + 1] += (x - low) * share
                slopes[i] -= order * share
                slopes[i + 1] += order * share
                if order == degree:
                    bend = order * lower_slopes[i] / (high - low)
                    bends[i] -= bend
                    bends[i + 1] += bend
            values = raised
        index = span[..., None] + np.arange(-degree, 1)
        return index, [np.stack(part, axis=-1) for part in (values, slopes, bends)]


def _spline_parts(
    spline: Geom_BSplineSurface, reference: _Floats | None
) -> tuple[_BSplineBasis, _BSplineBasis, _Floats, _Floats]:
    """The functions along u and v, the poles by u and v as ``(w x, w y, w z, w)``, and the point
    they are measured from: ``reference``, or the middle of the poles."""
    u_period = spline.UPeriod() if spline.IsUPeriodic() else 0.0
    v_period = spline.VPeriod() if spline.IsVPeriodic() else 0.0
    if u_period or v_period:
        spline = spline.Copy()  # the original belongs to the face
        if u_period:
            spline.SetUNotPeriodic()
        if v_period:
            spline.SetVNotPeriodic()
    rows, columns = range(1, spline.NbUPoles() + 1), range(1, spline.NbVPoles() + 1)
    points = np.array([[_xyz(spline.Pole(i, j)) for j in columns] for i in rows])
    if reference is None:
        reference = points.mean(axis=(0, 1))
    points -= reference  # keeps the precision of a body far from the origin
    weights = np.ones((*points.shape[:2], 1))
    if spline.IsURational() or spline.IsVRational():
        weights[..., 0] = [[spline.Weight(i, j) for j in columns] for i in rows]
    return (
        _BSplineBasis(_to_array(spline.UKnotSequence()), spline.UDegree(), u_period),
        _BSplineBasis(_to_array(spline.VKnotSequence()), spline.VDegree(), v_period),
        np.concatenate((points * weights, weights), axis=2),
        reference,
    )


def _is_translated_line(poles: _Floats) -> bool:
    """Whether the first parameter only moves a point along one fixed vector.

    So it does on a plane, a cylinder or an extrusion written as a spline. The density is then
    constant along that parameter.
    """
    if len(poles) != 2:
        return False
    weights = poles[..., 3]
    points = poles[..., :3] / weights[..., None]
    lines = points[1] - points[0]
    rounding = _SPLINE_ROUNDING * float(np.ptp(points, axis=(0, 1)).max())
    return bool(
        np.allclose(weights[0], weights[1], rtol=_SPLINE_ROUNDING, atol=0.0)
        and np.abs(lines - lines[0]).max() <= rounding
    )


def _interval_ends(count: Callable[..., int], fill: Callable[..., None]) -> _Floats:
    """Ends of the intervals on which an OCCT adaptor is smooth, from its two methods."""
    ends = Array1_double(1, count(GeomAbs_CN) + 1)
    fill(ends, GeomAbs_CN)
    return _to_array(ends)


def _to_array(values: Array1_double) -> _Floats:
    # Iterating over an OCCT array has a fixed cost of about 0.2 ms.
    return np.array([values.Value(i) for i in range(values.Lower(), values.Upper() + 1)])


@dataclass(frozen=True)
class _Outline:
    """An edge of a face in the parameters ``(p, q)`` of :class:`_AreaDensity`."""

    curve: BRepAdaptor_Curve2d | Geom2dAdaptor_Curve
    sign: float
    p_is_u: bool

    def at(self, t: _Floats) -> _Floats:
        """``p``, ``q`` and the derivative of ``q``, on a new last axis."""
        point, tangent = gp_Pnt2d(), gp_Vec2d()
        if self.curve.GetType() == GeomAbs_Line:
            self.curve.D1(0.0, point, tangent)
            u, v = point.X() + t * tangent.X(), point.Y() + t * tangent.Y()
            if self.p_is_u:
                return np.stack((u, v, np.full(t.shape, tangent.Y())), axis=-1)
            return np.stack((v, u, np.full(t.shape, tangent.X())), axis=-1)
        rows = []
        for value in t.ravel().tolist():
            self.curve.D1(value, point, tangent)
            if self.p_is_u:
                rows.append((point.X(), point.Y(), tangent.Y()))
            else:
                rows.append((point.Y(), point.X(), tangent.X()))
        return np.array(rows).reshape(*t.shape, 3)

    def crossings(self, t: _Floats, points: _Floats, density: _AreaDensity) -> list[float]:
        """Parameters between the ascending ``t`` where the edge crosses a knot inside the face.

        One crossing at most is found between two neighbors in ``t``, and none next to a point
        that is on the knot but for rounding, as on an edge along the knot.
        """
        found = []
        point = gp_Pnt2d()
        for axis, ends in enumerate((density.p_knots, density.q_knots)):
            knots = ends[1:-1]
            coordinate = 1 if (axis == 0) == self.p_is_u else 2  # u or v
            side = np.searchsorted(knots, points[:, axis])
            rounding = _ON_KNOT * (ends[-1] - ends[0])
            for i in np.flatnonzero(side[1:] != side[:-1]):
                knot = float(knots[min(side[i], side[i + 1])])
                if np.abs(points[i : i + 2, axis] - knot).min() <= rounding:
                    continue
                low, high = float(t[i]), float(t[i + 1])
                low_is_below = bool(points[i, axis] < knot)
                while low < (middle := (low + high) / 2.0) < high:
                    self.curve.D0(middle, point)
                    if (point.Coord(coordinate) < knot) == low_is_below:
                        low = middle
                    else:
                        high = middle
                found.append(low)
        return found


def _outlines(face: TopoDS_Face, density: _AreaDensity) -> list[list[_Outline]] | None:
    """The edges of ``face`` by wire, or ``None`` when the parameters do not tell what they enclose.

    So it is when an edge has no curve in the parameters, and when a wire is not closed there,
    for example around a cylinder whose seam edge is missing.
    """
    p_is_u = density.p_is_u
    if not _has_wires(face):
        # The strips below start at the lowest p, so only the side at the highest p counts.
        p, low, high = density.p_knots[-1], density.q_knots[0], density.q_knots[-1]
        start, along = (p, low), (0.0, 1.0)
        if not p_is_u:
            start, along = start[::-1], along[::-1]
        side = Geom2dAdaptor_Curve(
            Geom2d_Line(gp_Pnt2d(*start), gp_Dir2d(*along)), 0.0, float(high - low)
        )
        return [[_Outline(side, 1.0 if p_is_u else -1.0, p_is_u)]]
    p_size, q_size = np.ptp(density.p_knots), np.ptp(density.q_knots)
    outlines: list[list[_Outline]] = []
    forward = face.Oriented(TopAbs_FORWARD)
    wires = TopExp_Explorer(forward, TopAbs_WIRE)
    while wires.More():
        gap = np.zeros(2)
        outlines.append([])
        edges = TopExp_Explorer(wires.Current(), TopAbs_EDGE)
        while edges.More():
            edge = _to_edge(edges.Current())
            if edge.Orientation() in (TopAbs_FORWARD, TopAbs_REVERSED):
                if BRep_Tool.CurveOnSurface_s(edge, _to_face(forward), 0.0, 0.0) is None:
                    return None  # OCCT's adaptor would crash the process
                sign = 1.0 if edge.Orientation() == TopAbs_FORWARD else -1.0
                outline = _Outline(BRepAdaptor_Curve2d(edge, _to_face(forward)), sign, p_is_u)
                ends = np.array([outline.curve.FirstParameter(), outline.curve.LastParameter()])
                first, last = outline.at(ends)[:, :2]
                gap += sign * (last - first)
                outlines[-1].append(outline)
            edges.Next()
        if abs(gap[0]) > _OUTLINE_GAP * p_size or abs(gap[1]) > _OUTLINE_GAP * q_size:
            return None
        wires.Next()
    return outlines


def _strip_integrals(density: _AreaDensity, ends: _Floats, q: _Floats, weights: _Floats) -> _Floats:
    """Weighted sums over ``ends[j]`` to ``ends[j + 1]`` at ``q[i]``, as ``[i, j]``.

    As in all functions below, the axes of a density with several values come after those.
    """
    size = np.diff(ends)
    p = (ends[:-1, None] + size[:, None] * _GAUSS_NODES).ravel()
    rows = max(1, _AREA_POINTS_AT_ONCE // len(p))
    sums = []
    for start in range(0, len(q), rows):
        values = density.at(p, q[start : start + rows])
        values = values.reshape(len(values), len(size), len(weights), *values.shape[2:])
        sums.append(_weighted(values, weights))
    return _times(np.concatenate(sums), size[None, :])


def _weighted(values: _Floats, weights: _Floats) -> _Floats:
    """The sum of ``values[i, j, k]`` times ``weights[k]``."""
    total: _Floats = np.tensordot(values, weights, axes=(2, 0))
    return total


def _times(values: _Floats, factors: _Floats) -> _Floats:
    """``values`` times ``factors``, which has the first axes of ``values`` only."""
    return values * factors.reshape(factors.shape + (1,) * (values.ndim - factors.ndim))


def _strip_ends(density: _AreaDensity, allowed_m2: float, max_strips: int) -> _Floats:
    """The knots along ``p``, with more points between them where the rule needs them.

    No points are added that would give more than ``max_strips`` strips.
    """
    ends = density.p_knots
    q_ends = density.q_knots
    middle = (q_ends[:-1] + q_ends[1:]) / 2.0
    offset = np.diff(q_ends) * 0.4
    q = np.concatenate((middle - offset, middle, middle + offset))
    q_size = float(q_ends[-1] - q_ends[0])
    while True:
        errors = np.abs(_strip_integrals(density, ends, q, _GAUSS_ERROR_WEIGHTS))
        error = np.moveaxis(errors, 1, 0).reshape(len(ends) - 1, -1).max(axis=1)
        poor = np.flatnonzero(error * q_size > allowed_m2 / len(error))
        if not len(poor) or len(error) + len(poor) > max_strips:
            return ends
        ends = np.sort(np.concatenate((ends, (ends[poor] + ends[poor + 1]) / 2.0)))


def _strips(density: _AreaDensity, ends: _Floats, p: _Floats, q: _Floats) -> _Floats:
    """Integral of ``density`` along ``p`` from ``ends[0]`` to ``p[i]``, at ``q[i]``."""
    if density.is_constant_in_p:
        strips: _Floats = density.at(ends[:1], q)[:, 0] * (p - ends[0])
        return strips
    ends = ends[: max(2, int(np.searchsorted(ends, p.max())) + 1)]  # no strips beyond the edges
    whole = _strip_integrals(density, ends, q, _GAUSS_WEIGHTS)
    before = np.concatenate((np.zeros_like(whole[:, :1]), np.cumsum(whole, axis=1)), axis=1)
    part = np.clip(np.searchsorted(ends, p, side="right") - 1, 0, len(ends) - 2)
    rest = p - ends[part]
    strips = before[np.arange(len(q)), part]
    rows = max(1, _AREA_POINTS_AT_ONCE // len(_GAUSS_NODES))
    for start in range(0, len(q), rows):
        some = slice(start, start + rows)
        nodes = ends[part[some]][:, None] + rest[some, None] * _GAUSS_NODES
        values = _weighted(density.at(nodes, q[some])[:, None], _GAUSS_WEIGHTS)[:, 0]
        strips[some] += _times(values, rest[some])
    return strips


def _face_integral(
    face: TopoDS_Face, density: _AreaDensity, allowed: float, max_points: int
) -> _Floats | None:
    """Integral of ``density`` over ``face`` with an error near ``allowed``, or ``None``: see
    :func:`_outlines`.

    Like OCCT's fixed rule: by Green's theorem it is the integral, along the edges, of the
    integral across the face (:func:`_strips`). Unlike it, both integrals are split at the
    knots, and further until two Gauss rules agree.
    """
    outlines = _outlines(face, density)
    if outlines is None:
        return None
    if density.is_constant_in_p:
        outlines = [[outline for wire in outlines for outline in wire]]  # nothing to save below
    wires = [_smooth_parts(wire, density) for wire in outlines]
    all_parts = max(1, sum(len(parts) for parts in wires))
    face_allowed = allowed
    allowed /= all_parts
    ends = density.p_knots
    if not density.is_constant_in_p:
        # So that the first pass along the edges takes a quarter of the points at most.
        edge_points = sum(len(parts) for parts in wires) * len(_GAUSS_NODES)
        strips = max_points // (4 * max(1, edge_points) * len(_GAUSS_NODES))
        ends = _strip_ends(density, face_allowed, strips)
    closed = _has_wires(face)
    total = np.zeros(())
    for parts in wires:
        if parts:
            share = max_points * len(parts) // all_parts
            total = total + _enclosed_integral(density, ends, parts, closed, allowed, share)
    return total if density.p_is_u else -total


_Part = tuple[_Outline, float, float]
"""A part of an edge, from one parameter to another."""


def _smooth_parts(wire: list[_Outline], density: _AreaDensity) -> list[_Part]:
    """The edges of ``wire``, split at their own knots and where they cross one of the face."""
    parts: list[_Part] = []
    for outline in wire:
        curve = outline.curve
        for low, high in itertools.pairwise(_interval_ends(curve.NbIntervals, curve.Intervals)):
            # With both ends: a knot next to an end is not seen by the nodes of the rule.
            cuts: list[float] = []
            if len(density.p_knots) > 2 or len(density.q_knots) > 2:
                t = _samples(low, high, _CROSSING_SAMPLES)
                points = outline.at(t)
                # One crossing is found between two neighbors, so none may be knots apart.
                most = _most_knots_between(points, density)
                if most > 1:
                    t = _samples(low, high, 2 * most * (_CROSSING_SAMPLES - 1) + 1)
                    points = outline.at(t)
                cuts = sorted(outline.crossings(t, points, density))
            parts += [(outline, a, b) for a, b in itertools.pairwise((low, *cuts, high))]
    return parts


def _samples(low: float, high: float, count: int) -> _Floats:
    """``low``, ``high`` and points between them that do not fall on evenly spaced knots, where
    :meth:`_Outline.crossings` finds none."""
    inside = (np.arange(1, count - 1) + _SAMPLE_SHIFT) / (count - 1)
    return np.concatenate(([low], low + (high - low) * inside, [high]))


def _most_knots_between(points: _Floats, density: _AreaDensity) -> int:
    """The largest number of knots of the face, in one direction, between two neighbors."""
    return max(
        int(np.abs(np.diff(np.searchsorted(ends[1:-1], points[:, axis]))).max())
        for axis, ends in enumerate((density.p_knots, density.q_knots))
    )


def _enclosed_integral(
    density: _AreaDensity,
    ends: _Floats,
    parts: list[_Part],
    closed: bool,
    allowed: float,
    max_points: int,
) -> _Floats:
    """Signed integral inside the wire of ``parts``, each with an error near ``allowed``.

    For a ``closed`` wire the strips may start anywhere. They start at its lowest ``p``, so
    that a small hole in a large face takes only the strips it covers.
    """
    integral = np.zeros(())
    points_used = 0
    from_wire: _Floats | None = None
    while parts:
        starts = np.array([part[1] for part in parts])
        size = np.array([part[2] for part in parts]) - starts
        t = starts[:, None] + size[:, None] * _GAUSS_NODES
        points = np.stack([part[0].at(row) for part, row in zip(parts, t, strict=True)])
        p, q, slope = np.moveaxis(points.reshape(-1, 3), 1, 0)
        if from_wire is None:
            first = int(np.searchsorted(ends, p.min())) - 1 if closed else 0
            from_wire = ends[min(max(first, 0), len(ends) - 2) :]
        # An edge at a constant q adds nothing.
        used = np.flatnonzero(slope)
        if not len(used):
            break
        strips = _strips(density, from_wire, p[used], q[used])
        values = np.zeros((len(p), *strips.shape[1:]))
        values[used] = _times(strips, slope[used])
        values = _times(values.reshape(*t.shape, *strips.shape[1:]), size[:, None])[:, None]
        totals = _weighted(values, _GAUSS_WEIGHTS)[:, 0]
        errors = np.abs(_weighted(values, _GAUSS_ERROR_WEIGHTS)[:, 0])
        poor = errors.reshape(len(parts), -1).max(axis=1) > allowed
        points_per_part = len(from_wire) * len(_GAUSS_NODES) ** 2
        points_used += len(parts) * points_per_part
        if points_used + 2 * int(poor.sum()) * points_per_part > max_points:
            poor[:] = False
        split: list[_Part] = []
        for i, (outline, start, end) in enumerate(parts):
            if not poor[i]:
                integral = integral + outline.sign * totals[i]
                continue
            order = np.argsort(t[i])
            cuts = sorted(outline.crossings(t[i][order], points[i][order], density)) or [
                (start + end) / 2.0
            ]
            split += [(outline, a, b) for a, b in itertools.pairwise((start, *cuts, end))]
        parts = split
    return integral


def _face_area(face: TopoDS_Face, allowed_m2: float, max_points: int) -> _Floats | None:
    density = _AreaDensity(BRepAdaptor_Surface(face, True))
    return _face_integral(face, density, allowed_m2, max_points)


def _or_none(integrate: Callable[..., _Floats | None], *args: object) -> _Floats | None:
    """The result of ``integrate``, or ``None`` when OCCT fails or it is not finite."""
    try:
        integral = integrate(*args)
    except Exception as exc:
        # OCCT exceptions have no common base class but Exception; see :func:`_occt_errors`.
        if not type(exc).__module__.startswith("OCP."):
            raise
        return None
    return integral if integral is not None and np.isfinite(integral).all() else None


def _fixed_area_m2(shape: TopoDS_Shape) -> float:
    """Area of ``shape`` by OCCT's fixed Gauss rule."""
    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, properties)
    return float(properties.Mass())


def _free_form_area_m2(shape: TopoDS_Shape) -> float | None:
    """Area of a ``shape`` with free-form faces, integrated adaptively, or ``None``.

    ``None`` means that OCCT's fixed rule has to do, as :func:`_free_form_faces` says. A single
    face keeps the fixed rule when :func:`_outlines` finds no outline for it, for example a
    sliver whose wire is not closed in the parameters, and when OCCT fails.
    """
    found = _free_form_faces(shape)
    if found is None:
        return None
    faces, _ = found
    fixed_m2 = [_fixed_area_m2(face) for face in faces]
    mean_m2 = math.fsum(abs(face_m2) for face_m2 in fixed_m2) / len(faces)
    if not (math.isfinite(mean_m2) and mean_m2 > 0.0):
        return None
    max_points = max(_AREA_MAX_POINTS // len(faces), _AREA_MIN_POINTS)
    areas_m2: list[float] = []
    for face, face_fixed_m2 in zip(faces, fixed_m2, strict=True):
        # These add up to the precision of the whole; a small face need not be as exact.
        allowed_m2 = _FREE_FORM_AREA_RTOL * (abs(face_fixed_m2) + mean_m2) / 2.0
        integral = _or_none(_face_area, face, allowed_m2, max_points)
        areas_m2.append(face_fixed_m2 if integral is None else float(integral))
    return math.fsum(areas_m2)


def area_m2(shape: TopoDS_Shape) -> float:
    """Total surface area of ``shape`` in square meters (the shape must be in meters).

    A shape with only planes, cylinders, cones, spheres and tori gets the area of OCCT's fixed
    Gauss rule. Free-form faces have the error that :func:`volume_m3` avoids: up to 0.4 % for
    primitives with holes converted to NURBS (#2658). OCCT has no adaptive form for areas that
    splits at the knots, so a shape with such faces is integrated here, face by face, with
    :data:`_FREE_FORM_AREA_RTOL` (#2710). It keeps the fixed rule, and its error, in the cases
    listed at :func:`_free_form_area_m2`.

    The faces are not split with OCCT (``ShapeUpgrade_ShapeConvertToBezier``) instead: that
    can lose the area of a whole face without an error.
    """
    free_form_m2 = _free_form_area_m2(shape)
    if free_form_m2 is not None:
        return free_form_m2
    return _fixed_area_m2(shape)


def _face_moments(
    face: TopoDS_Face,
    reference: gp_Pnt,
    size_m: float,
    of_surface: bool,
    allowed: float,
    max_points: int,
) -> _Floats | None:
    """The moments of :class:`_MomentDensity` over ``face``, or ``None``: see :func:`_outlines`."""
    density = _MomentDensity(
        BRepAdaptor_Surface(face, True), np.array(_xyz(reference)), size_m, of_surface=of_surface
    )
    moments = _face_integral(face, density, allowed, max_points)
    if moments is not None and not of_surface and face.Orientation() == TopAbs_REVERSED:
        return -moments
    return moments


def _fixed_face_moments(
    face: TopoDS_Face, reference: gp_Pnt, size_m: float, of_surface: bool
) -> _Floats:
    """The moments of :func:`_face_moments` by OCCT's fixed Gauss rule."""
    if of_surface:
        properties = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, properties)
    elif _has_wires(face):
        properties = BRepGProp_Vinert(BRepGProp_Face(face), BRepGProp_Domain(face), reference)
    else:
        properties = BRepGProp_Vinert(BRepGProp_Face(face), reference)
    mass = properties.Mass()
    center = np.array(_xyz(properties.CentreOfMass())) - _xyz(reference)
    inertia = properties.MatrixOfInertia()
    about_center = np.array([[inertia.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])
    # From the inertia matrix, trace(S) I - S, back to the matrix S of the second moments.
    second = np.trace(about_center) / 2.0 * np.eye(3) - about_center
    second += mass * np.outer(center, center)
    pairs = [second[i, j] for i, j in _SECOND_MOMENTS]
    unit = size_m**2 if of_surface else size_m**3
    scaled = [mass, *(mass * center / size_m), *(np.array(pairs) / size_m**2)]
    moments: _Floats = np.array(scaled) / unit
    return moments


_SECOND_MOMENTS: Final = ((0, 0), (1, 1), (2, 2), (0, 1), (0, 2), (1, 2))
"""The axes of the second moments of :class:`_MomentDensity`, in their order."""


def _free_form_center_and_inertia(
    shape: TopoDS_Shape, *, of_surface: bool
) -> tuple[Vector3, list[float]] | None:
    """As :func:`center_and_inertia`, integrated adaptively, or ``None`` when OCCT's fixed rule
    has to do, for the reasons of :func:`_free_form_volume_m3`.

    A single face keeps the fixed rule in the cases of :func:`_free_form_area_m2`.
    """
    if not of_surface and not _encloses_volume(shape):
        return None
    found = _free_form_faces(shape)
    if found is None:
        return None
    faces, box = found
    low, high = box.CornerMin(), box.CornerMax()
    reference = gp_Pnt(*((a + b) / 2.0 for a, b in zip(_xyz(low), _xyz(high), strict=True)))
    size_m = low.Distance(high)
    if not size_m > 0.0:
        return None
    fixed = [_fixed_face_moments(face, reference, size_m, of_surface) for face in faces]
    whole = math.fsum(abs(float(moments[0])) for moments in fixed)
    if not (math.isfinite(whole) and whole > 0.0):
        return None
    max_points = max(_AREA_MAX_POINTS // len(faces), _AREA_MIN_POINTS)
    total = np.zeros(10)
    for face, face_fixed in zip(faces, fixed, strict=True):
        # As in :func:`_free_form_area_m2`: these add up to the precision of the whole.
        allowed = _FREE_FORM_AREA_RTOL * (abs(float(face_fixed[0])) + whole / len(faces)) / 2.0
        moments = _or_none(_face_moments, face, reference, size_m, of_surface, allowed, max_points)
        total += face_fixed if moments is None else moments

    mass = float(total[0])
    if mass == 0.0:
        return None
    center = total[1:4] / mass
    second = np.empty((3, 3))
    for (i, j), value in zip(_SECOND_MOMENTS, total[4:], strict=True):
        second[i, j] = second[j, i] = value
    second -= mass * np.outer(center, center)
    inertia = (np.trace(second) * np.eye(3) - second) * size_m ** (4 if of_surface else 5)
    if not (np.isfinite(center).all() and np.isfinite(inertia).all()):
        return None
    x, y, z = (np.array(_xyz(reference)) + center * size_m).tolist()
    return (x, y, z), inertia.ravel().tolist()


def center_and_inertia(
    shape: TopoDS_Shape, *, of_surface: bool = False
) -> tuple[Vector3, list[float]]:
    """Center of mass of ``shape`` in meters, and its inertia matrix about that point, by rows.

    They are those of the volume for a density of 1 (the matrix in m5), or with ``of_surface``
    those of the faces for a mass of 1 per area (the matrix in m4).

    A shape with only planes, cylinders, cones, spheres and tori gets the values of OCCT's fixed
    Gauss rule. A shape with free-form faces is integrated as in :func:`area_m2`, because the
    fixed rule has the same error for them as for the area and the volume: up to 6e-5 m on
    primitives with holes converted to NURBS (#2716).
    """
    free_form = _free_form_center_and_inertia(shape, of_surface=of_surface)
    if free_form is not None:
        return free_form
    properties = GProp_GProps()
    if of_surface:
        BRepGProp.SurfaceProperties_s(shape, properties)
    else:
        BRepGProp.VolumeProperties_s(shape, properties)
    inertia = properties.MatrixOfInertia()
    return (
        _xyz(properties.CentreOfMass()),
        [inertia.Value(row, column) for row in (1, 2, 3) for column in (1, 2, 3)],
    )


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
