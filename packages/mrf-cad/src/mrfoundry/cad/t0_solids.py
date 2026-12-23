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
from itertools import pairwise, product
from typing import Final

from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.Precision import Precision
from OCP.TopoDS import TopoDS_Solid

from mrfoundry.cad.solids import (
    _checked_build,
    _occt_errors,
    _require_positive,
    fuse_solids,
    is_valid,
    shape_signature,
)
from mrfoundry.cad.step_io import STEP_VERIFY_RTOL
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

_OCCT_CONFUSION_M: Final = Precision.Confusion_s()
"""OCCT's confusion tolerance (``Precision::Confusion``), read from OCCT; in meters here,
as OCCT works in the units of the model. OCCT treats points closer than this as one, so
a shorter length or gap gives an invalid solid or a solid with the wrong volume."""

_AXES: Final = ("x", "y", "z")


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
    for name in names:
        # Every T0 parameter is a length of the solid.
        if p[name] <= _OCCT_CONFUSION_M:
            raise ValueError(
                f"T0 {solid.name} parameter {name} is {p[name]!r} m, not larger than the "
                f"OCCT confusion tolerance of {_OCCT_CONFUSION_M!r} m"
            )
    return p


def _check_box_gaps(boxes: Sequence[Box], what: str) -> None:
    """Require every gap between two distinct box face planes to exceed the OCCT tolerance.

    Along each axis, the face planes of all boxes are sorted; two neighboring planes that
    are distinct but not more than :data:`_OCCT_CONFUSION_M` apart (for example a junction
    leg only slightly longer than its thickness) would be welded by OCCT.

    Raises:
        ValueError: A gap is positive but not larger than the tolerance.
    """
    for axis, name in enumerate(_AXES):
        planes = sorted({corner[axis] for box in boxes for corner in box})
        for low, high in pairwise(planes):
            gap = high - low
            if gap <= _OCCT_CONFUSION_M:
                raise ValueError(
                    f"{what}: the distance {gap!r} m between the box faces at {name} = "
                    f"{low!r} m and {name} = {high!r} m is not larger than the OCCT "
                    f"confusion tolerance of {_OCCT_CONFUSION_M!r} m"
                )


def _box(box: Box, what: str) -> TopoDS_Solid:
    (x0, y0, z0), (x1, y1, z1) = box
    with _occt_errors(f"build a box of {what}"):
        return BRepPrimAPI_MakeBox(gp_Pnt(x0, y0, z0), gp_Pnt(x1, y1, z1)).Solid()


def _smallest_gap(boxes: Sequence[Box]) -> tuple[float, str, float, float]:
    """The smallest distance between two distinct box face planes along any axis.

    Every length of a junction (a thickness, a depth, or a leg minus a thickness) is such
    a distance, so this names the length that is closest to the OCCT tolerance.

    Returns:
        The distance, the axis name and the two plane coordinates, all in meters.
    """
    gaps = [
        (high - low, name, low, high)
        for axis, name in enumerate(_AXES)
        for low, high in pairwise(sorted({corner[axis] for box in boxes for corner in box}))
    ]
    return min(gaps)


def _union_cells(boxes: Sequence[Box]) -> tuple[list[list[float]], set[tuple[int, int, int]]]:
    """Split space by every box face plane and return the planes and the cells inside.

    Along each axis the sorted face planes of all boxes cut space into slabs; a cell is
    one slab per axis, and it lies inside the union exactly when its center lies inside a
    box. Cells are keyed by their slab index along x, y and z.
    """
    planes = [sorted({corner[axis] for box in boxes for corner in box}) for axis in range(3)]
    inside: set[tuple[int, int, int]] = set()
    for cell in product(*(range(len(p) - 1) for p in planes)):
        center = [(planes[a][cell[a]] + planes[a][cell[a] + 1]) / 2.0 for a in range(3)]
        if any(all(lo[a] < center[a] < hi[a] for a in range(3)) for lo, hi in boxes):
            inside.add((cell[0], cell[1], cell[2]))
    return planes, inside


def _union_volume_m3(planes: Sequence[Sequence[float]], inside: set[tuple[int, int, int]]) -> float:
    """Exact volume of the box union from its cells (see :func:`_union_cells`)."""
    return sum(
        (planes[0][i + 1] - planes[0][i])
        * (planes[1][j + 1] - planes[1][j])
        * (planes[2][k + 1] - planes[2][k])
        for i, j, k in inside
    )


def _union_face_count(planes: Sequence[Sequence[float]], inside: set[tuple[int, int, int]]) -> int:
    """Number of faces of the box union, with coplanar neighboring faces merged.

    A cell side is on the boundary when exactly one of the two cells it separates is
    inside. A face of the union is a set of boundary sides in the same plane, facing the
    same way, joined through shared edges: what ``ShapeUpgrade_UnifySameDomain`` merges
    into one face in :func:`~mrfoundry.cad.fuse_solids`.
    """
    sizes = [len(p) - 1 for p in planes]
    faces = 0
    for axis in range(3):
        u, v = (a for a in range(3) if a != axis)

        def cell(index: int, iu: int, iv: int, axis: int = axis, u: int = u, v: int = v) -> bool:
            key = [0, 0, 0]
            key[axis], key[u], key[v] = index, iu, iv
            return (key[0], key[1], key[2]) in inside

        for index in range(sizes[axis] + 1):
            sides: dict[tuple[int, int], bool] = {}
            for iu, iv in product(range(sizes[u]), range(sizes[v])):
                below = index > 0 and cell(index - 1, iu, iv)
                above = index < sizes[axis] and cell(index, iu, iv)
                if below != above:
                    sides[(iu, iv)] = above
            # Count the edge-connected groups of sides that face the same way.
            seen: set[tuple[int, int]] = set()
            for start, facing in sides.items():
                if start in seen:
                    continue
                faces += 1
                stack = [start]
                seen.add(start)
                while stack:
                    iu, iv = stack.pop()
                    for nxt in ((iu + 1, iv), (iu - 1, iv), (iu, iv + 1), (iu, iv - 1)):
                        if nxt not in seen and sides.get(nxt) is facing:
                            seen.add(nxt)
                            stack.append(nxt)
    return faces


def _union(boxes: Sequence[Box], what: str) -> TopoDS_Solid:
    """Fuse the boxes into one solid and check it against the exact union of the boxes.

    A gap between box faces just above OCCT's confusion tolerance can still make the
    boolean union weld a step shut (fewer faces, wrong volume) or fall apart (no solid or
    several solids) without an OCCT error, so the result is checked here.

    Raises:
        RuntimeError: OCCT fails to build a box or the union, the union is not exactly
            one solid, or the solid is invalid, has another number of faces than the
            union of the boxes, or a volume that differs from the exact union volume by
            more than :data:`~mrfoundry.cad.step_io.STEP_VERIFY_RTOL` (relative).
    """
    gap, axis, low, high = _smallest_gap(boxes)
    near_tolerance = (
        f"the smallest distance between box faces is {gap!r} m (at {axis} = {low!r} m and "
        f"{axis} = {high!r} m), against an OCCT confusion tolerance of "
        f"{_OCCT_CONFUSION_M!r} m"
    )
    first, *rest = boxes
    solid = _box(first, what)
    for box in rest:
        try:
            solid = fuse_solids(solid, _box(box, what), what)
        except ValueError as exc:
            # The boxes of a junction always overlap, so a union that is not one solid
            # is OCCT losing or splitting parts.
            raise RuntimeError(f"{exc}: {near_tolerance}") from exc
    planes, inside = _union_cells(boxes)
    expected_volume_m3 = _union_volume_m3(planes, inside)
    expected_faces = _union_face_count(planes, inside)
    signature = shape_signature(solid)
    problems = []
    if not is_valid(solid):
        problems.append("is not a valid solid")
    if signature.faces != expected_faces:
        problems.append(f"has {signature.faces} faces, expected {expected_faces}")
    if abs(signature.volume_m3 - expected_volume_m3) > STEP_VERIFY_RTOL * expected_volume_m3:
        problems.append(
            f"has the volume {signature.volume_m3!r} m^3, expected {expected_volume_m3!r} m^3 "
            f"within a relative {STEP_VERIFY_RTOL!r}"
        )
    if problems:
        raise RuntimeError(f"{what} {' and '.join(problems)}: {near_tolerance}")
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
            normal (below ``sys.float_info.min``). Also raised, before anything is built,
            when a parameter (every one is a length) or a distance between two distinct
            box face planes along an axis (such as ``leg_m - thickness_m`` of an L
            junction) is not larger than OCCT's confusion tolerance
            (``Precision::Confusion``, ``1e-7`` m), which OCCT would build into an
            invalid solid or one with the wrong volume.
        RuntimeError: OCCT fails to build the solid (an OCCT exception is wrapped and
            chained), for example for a box edge of ``1e300``, or the OCCT boolean union
            of a junction fails. Also raised after the union of an L, T or X junction
            when the result is not exactly one valid solid with the faces and, within a
            relative :data:`~mrfoundry.cad.step_io.STEP_VERIFY_RTOL`, the volume of the
            exact union of its boxes. OCCT can weld a step shut or lose parts of the
            union without an error for a length or gap a few times its confusion
            tolerance (seen up to about ``7e-7`` m, such as ``web_height_m=3e-7`` of a
            T junction, ``thickness_m=5e-7`` of an X junction or ``depth_m=6.7e-7`` of
            an L junction), and its volume integral can miss the tolerance on extremely
            slender junctions (a leg about ``1e11`` times its thickness); the message
            names the smallest distance between box faces and the tolerance. Also raised
            after the build of a cylinder or a sphere when the result is invalid or its
            volume differs from the analytic ``solid.volume_m3`` by more than
            :data:`~mrfoundry.cad.step_io.STEP_VERIFY_RTOL` relative; OCCT builds both
            invalid without an error for a radius far outside any casting scale (seen
            from about ``3e8`` m upward, such as ``t0.cylinder(1e50, 1.0)`` or
            ``t0.sphere(1e50)``). The message names the solid.
    """
    p = _checked_parameters(solid)
    what = f"T0 {solid.name}"
    if solid.name == "cylinder":
        r, h = p["radius_m"], p["height_m"]
        axis = gp_Ax2(gp_Pnt(0.0, 0.0, -h / 2.0), gp_Dir(0.0, 0.0, 1.0))
        with _occt_errors(f"build the {what}"):
            built = BRepPrimAPI_MakeCylinder(axis, r, h).Solid()
        return _checked_build(built, what, solid.volume_m3)
    if solid.name == "sphere":
        with _occt_errors(f"build the {what}"):
            built = BRepPrimAPI_MakeSphere(gp_Pnt(0.0, 0.0, 0.0), p["radius_m"]).Solid()
        return _checked_build(built, what, solid.volume_m3)
    boxes = _boxes(solid.name, p)
    _check_box_gaps(boxes, what)
    if len(boxes) == 1:
        return _box(boxes[0], what)
    return _union(boxes, what)
