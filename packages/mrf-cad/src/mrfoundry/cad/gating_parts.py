"""Solids of the parts of a gating system: sprue, runner, ingate and filter.

All lengths are in meters and all angles in radians (AGENTS.md rule 1), in the coordinates
of the casting model. Each part is a frozen dataclass that holds geometry and position
only; it is not a tool contract and is not stored in the project file. No size has a
default and none is calculated from another one: the caller gives every size.

The runner and the ingate have the same kind of section: a rectangle, or a trapezoid that
is symmetric and becomes narrower along ``up``. ``width_m`` is the wide side at the bottom,
called the base, ``height_m`` the height, and ``draft_angle_rad`` the angle between each
side and ``up``; ``0`` gives a rectangle.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from numbers import Real
from typing import Final, cast

import numpy as np
from numpy.typing import NDArray
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_Sewing,
)
from OCP.BRepLib import BRepLib
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.Precision import Precision
from OCP.TopAbs import TopAbs_FACE, TopAbs_ShapeEnum, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape, TopoDS_Shell, TopoDS_Solid

from mrfoundry.cad.solids import (
    _OCCT_CONFUSION_M,
    Vector3,
    _checked_build,
    _count_unique,
    _occt_errors,
    _require_above_occt_tolerance,
    _require_finite_vector,
    _require_positive,
    _require_zero_or_positive,
    _to_solid,
    is_valid,
)

__all__ = [
    "FilterGeometry",
    "GatingPartGeometry",
    "IngateGeometry",
    "RunnerGeometry",
    "SprueGeometry",
    "gating_contacts",
    "gating_solids",
]

_Floats = NDArray[np.float64]

_OCCT_ANGULAR_RAD: Final = Precision.Angular_s()
"""OCCT's angular tolerance (``Precision::Angular``): directions closer than this are
parallel to OCCT."""


@dataclass(frozen=True)
class SprueGeometry:
    """A round sprue along a straight axis; equal diameters give a cylinder.

    Attributes:
        top_d_m: diameter at the top.
        bottom_d_m: diameter at the bottom.
        height_m: distance from the bottom to the top along ``axis``.
        bottom_m: center of the bottom.
        axis: direction from the bottom to the top; any non-zero finite length.
    """

    top_d_m: float
    bottom_d_m: float
    height_m: float
    bottom_m: Vector3
    axis: Vector3

    def top_area_m2(self) -> float:
        """Section area at the top."""
        _require_length("top_d_m", self.top_d_m)
        return math.pi * self.top_d_m**2 / 4.0

    def bottom_area_m2(self) -> float:
        """Section area at the bottom."""
        _require_length("bottom_d_m", self.bottom_d_m)
        return math.pi * self.bottom_d_m**2 / 4.0

    def solid(self) -> TopoDS_Solid:
        """Build the sprue as one solid.

        Two diameters that OCCT cannot tell apart (radii closer than its confusion
        tolerance, 1e-7 m) give a cylinder with their mean.

        Raises:
            ValueError: a size or a vector is impossible; the message names the field.
            RuntimeError: OCCT fails, or built an invalid solid or a wrong volume.
        """
        _require_length("top_d_m", self.top_d_m)
        _require_length("bottom_d_m", self.bottom_d_m)
        _require_length("height_m", self.height_m)
        _require_vector("bottom_m", self.bottom_m)
        axis = _unit("axis", self.axis)
        top_r_m = self.top_d_m / 2.0
        bottom_r_m = self.bottom_d_m / 2.0
        with _occt_errors("build the sprue"):
            place = gp_Ax2(_point(np.array(self.bottom_m, dtype=np.float64)), _direction(axis))
            if abs(top_r_m - bottom_r_m) <= _OCCT_CONFUSION_M:
                mean_r_m = (top_r_m + bottom_r_m) / 2.0
                shape = BRepPrimAPI_MakeCylinder(place, mean_r_m, self.height_m).Shape()
            else:
                shape = BRepPrimAPI_MakeCone(place, bottom_r_m, top_r_m, self.height_m).Shape()
        squares_m2 = top_r_m * top_r_m + top_r_m * bottom_r_m + bottom_r_m * bottom_r_m
        volume_m3 = math.pi * self.height_m * squares_m2 / 3.0
        return _checked_build(_to_solid(shape), "sprue", volume_m3)


@dataclass(frozen=True)
class RunnerGeometry:
    """A runner with a constant section along a line of straight pieces in one plane.

    The line runs through the middle of the base of the section, and the runner rises
    from it along ``up``. At a corner the two pieces are cut on the plane that halves the
    angle, so they meet without a gap and no metal is counted twice. The outer side of a
    sharp corner therefore reaches far past its point.

    Attributes:
        points_m: the points of the line, at least two, from one end to the other.
        up: direction of the height, perpendicular to the plane of the line; any non-zero
            finite length.
        width_m: width of the base.
        height_m: height of the section.
        draft_angle_rad: angle between each side and ``up``; ``0`` gives a rectangle.
    """

    points_m: tuple[Vector3, ...]
    up: Vector3
    width_m: float
    height_m: float
    draft_angle_rad: float

    def section_area_m2(self) -> float:
        """Area of the section perpendicular to the line."""
        return _section_area_m2(self.width_m, self.height_m, self.draft_angle_rad)

    def solid(self) -> TopoDS_Solid:
        """Build the runner as one solid.

        Raises:
            ValueError: a size or a vector is impossible, the draft closes the trapezoid,
                the line lies in no plane or in one that is not perpendicular to ``up``,
                two neighboring points are the same, the line turns back or crosses or
                touches itself, a piece is too short for its corners, or the sides of the
                runner meet away from a corner; the message names the field.
            RuntimeError: OCCT fails, or built an invalid solid or a wrong volume.
        """
        area_m2 = self.section_area_m2()
        up = _unit("up", self.up)
        points = _points_in_plane("points_m", self.points_m, up)
        base = _outline(points, up, self.width_m)
        top_width_m = _top_width_m(self.width_m, self.height_m, self.draft_angle_rad)
        top = _outline(points, up, top_width_m) + self.height_m * up
        length_m = float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())
        return _checked_build(_prismatoid(base, top, "runner"), "runner", area_m2 * length_m)


@dataclass(frozen=True)
class IngateGeometry:
    """A straight ingate from a point on the runner to a point on the casting.

    Both points are in the middle of the base of the section. The solid is longer than the
    distance between them by both overlaps, so that it shares a volume with the runner and
    with the casting. The section is perpendicular to the line between the points.

    Attributes:
        runner_point_m: the point on the surface of the runner.
        casting_point_m: the point on the surface of the casting.
        runner_overlap_m: how far the ingate goes past ``runner_point_m`` into the runner.
        casting_overlap_m: how far it goes past ``casting_point_m`` into the casting.
        up: direction of the height; the part of it perpendicular to the ingate is used.
            Any non-zero finite length, not parallel to the ingate.
        width_m: width of the base.
        height_m: height of the section.
        draft_angle_rad: angle between each side and the height; ``0`` gives a rectangle.
    """

    runner_point_m: Vector3
    casting_point_m: Vector3
    runner_overlap_m: float
    casting_overlap_m: float
    up: Vector3
    width_m: float
    height_m: float
    draft_angle_rad: float

    def section_area_m2(self) -> float:
        """Area of the section perpendicular to the ingate."""
        return _section_area_m2(self.width_m, self.height_m, self.draft_angle_rad)

    def solid(self) -> TopoDS_Solid:
        """Build the ingate as one solid.

        Raises:
            ValueError: a size or a vector is impossible, the draft closes the trapezoid,
                the two points are the same, or ``up`` is parallel to the ingate; the
                message names the field.
            RuntimeError: OCCT fails, or built an invalid solid or a wrong volume.
        """
        area_m2 = self.section_area_m2()
        _require_length("runner_overlap_m", self.runner_overlap_m)
        _require_length("casting_overlap_m", self.casting_overlap_m)
        _require_vector("runner_point_m", self.runner_point_m)
        _require_vector("casting_point_m", self.casting_point_m)
        start = np.array(self.runner_point_m, dtype=np.float64)
        end = np.array(self.casting_point_m, dtype=np.float64)
        distance_m = math.dist(start, end)
        if distance_m <= _OCCT_CONFUSION_M:
            raise ValueError("runner_point_m and casting_point_m are the same point")
        if not math.isfinite(distance_m):
            raise ValueError("runner_point_m and casting_point_m are too far apart")
        along = (end - start) / distance_m
        up = _perpendicular_unit("up", self.up, along, "the ingate")
        ends = np.array(
            [start - self.runner_overlap_m * along, end + self.casting_overlap_m * along]
        )
        top_width_m = _top_width_m(self.width_m, self.height_m, self.draft_angle_rad)
        base = _outline(ends, up, self.width_m)
        top = _outline(ends, up, top_width_m) + self.height_m * up
        length_m = self.runner_overlap_m + distance_m + self.casting_overlap_m
        return _checked_build(_prismatoid(base, top, "ingate"), "ingate", area_m2 * length_m)


@dataclass(frozen=True)
class FilterGeometry:
    """A filter as a box. Nothing is cut out of the runner around it.

    Attributes:
        face_width_m: width of the face that the metal enters.
        face_height_m: height of that face.
        thickness_m: thickness along ``direction``.
        center_m: center of the box.
        direction: direction of the metal through the filter, perpendicular to the face;
            any non-zero finite length.
        up: direction of the face height; the part of it perpendicular to ``direction`` is
            used. Any non-zero finite length, not parallel to ``direction``.
    """

    face_width_m: float
    face_height_m: float
    thickness_m: float
    center_m: Vector3
    direction: Vector3
    up: Vector3

    def face_area_m2(self) -> float:
        """Area of the face that the metal enters."""
        _require_length("face_width_m", self.face_width_m)
        _require_length("face_height_m", self.face_height_m)
        return self.face_width_m * self.face_height_m

    def solid(self) -> TopoDS_Solid:
        """Build the filter as one box.

        Raises:
            ValueError: a size or a vector is impossible, or ``up`` is parallel to
                ``direction``; the message names the field.
            RuntimeError: OCCT fails, or built an invalid solid or a wrong volume.
        """
        area_m2 = self.face_area_m2()
        _require_length("thickness_m", self.thickness_m)
        _require_vector("center_m", self.center_m)
        along = _unit("direction", self.direction)
        up = _perpendicular_unit("up", self.up, along, "direction")
        bottom = np.array(self.center_m, dtype=np.float64) - self.face_height_m / 2.0 * up
        half = self.thickness_m / 2.0 * along
        base = _outline(np.array([bottom - half, bottom + half]), up, self.face_width_m)
        box = _prismatoid(base, base + self.face_height_m * up, "filter")
        return _checked_build(box, "filter", area_m2 * self.thickness_m)


GatingPartGeometry = SprueGeometry | RunnerGeometry | IngateGeometry | FilterGeometry
"""Any part of a gating system that this module can build."""


def gating_solids(parts: Mapping[str, GatingPartGeometry]) -> dict[str, TopoDS_Solid]:
    """Build every part and return the solids under the same names, in the same order.

    The parts are not fused, and parts that share a volume keep it: the sum of their
    volumes counts it more than once. :func:`gating_contacts` checks which parts meet.

    Raises:
        ValueError: a part has an impossible size or position; the message names the part
            and the field.
        RuntimeError: OCCT fails to build a part, or built it invalid or with a wrong
            volume; the message names the part.
    """
    solids: dict[str, TopoDS_Solid] = {}
    for name, part in parts.items():
        try:
            solids[name] = part.solid()
        except ValueError as error:
            raise ValueError(f"{name}: {error}") from error
        except RuntimeError as error:
            raise RuntimeError(f"{name}: {error}") from error
    return solids


def gating_contacts(solids: Mapping[str, TopoDS_Shape]) -> list[tuple[str, str]]:
    """Return the pairs of names whose solids meet, and refuse a solid that meets none.

    Two solids meet when they have a volume or a part of a face in common. An edge, a
    point or a gap is not contact. OCCT takes a gap of up to a few times its confusion
    tolerance (1e-7 m) as closed. Put the casting into ``solids`` to check the contact of
    the ingates with it too.

    Only a solid without any contact is refused. Two groups of parts with a gap between
    the groups are not; the returned pairs show them.

    Raises:
        ValueError: a shape is not one valid solid, or a solid meets no other one; the
            message names every such solid.
        RuntimeError: an OCCT boolean operation fails; the message names both solids.
    """
    for name, solid in solids.items():
        if not is_valid(solid) or _count_unique(solid, TopAbs_SOLID) != 1:
            raise ValueError(f"{name} must be one valid solid")
    pairs: list[tuple[str, str]] = []
    for first, second in itertools.combinations(solids, 2):
        if _meet(solids[first], solids[second], f"{first} and {second}"):
            pairs.append((first, second))
    touching = {name for pair in pairs for name in pair}
    alone = [name for name in solids if name not in touching]
    if alone:
        raise ValueError(
            f"no contact with any other part (a face or a volume in common): {', '.join(alone)}"
        )
    return pairs


def _meet(first: TopoDS_Shape, second: TopoDS_Shape, what: str) -> bool:
    """Whether two solids have a volume or a part of a face in common.

    The union does not tell: for a cylinder that touches a flat face along a line OCCT may
    return one invalid solid.
    """
    if _has_common(first, second, TopAbs_SOLID, what):
        return True
    return _has_common(_faces_of(first), _faces_of(second), TopAbs_FACE, what)


def _has_common(
    first: TopoDS_Shape, second: TopoDS_Shape, kind: TopAbs_ShapeEnum, what: str
) -> bool:
    with _occt_errors(f"build the boolean intersection of {what}"):
        common = BRepAlgoAPI_Common(first, second)
        done = common.IsDone()
    if not done:
        raise RuntimeError(f"OCCT boolean intersection failed for {what}")
    with _occt_errors(f"read the boolean intersection of {what}"):
        return bool(TopExp_Explorer(common.Shape(), kind).More())


def _faces_of(solid: TopoDS_Shape) -> TopoDS_Compound:
    """Return the faces of ``solid`` without its volume, so that OCCT intersects surfaces."""
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    faces = TopExp_Explorer(solid, TopAbs_FACE)
    while faces.More():
        builder.Add(compound, faces.Current())
        faces.Next()
    return compound


def _require_real(name: str, value: object) -> None:
    """Refuse a missing size (``None``) or a text by the name of its field."""
    if not isinstance(value, Real):
        raise ValueError(f"{name} must be a number, got {value!r}")


def _require_vector(name: str, vector: object) -> None:
    """Refuse a missing vector or component, then a non-finite one, by the name of its field."""
    if not isinstance(vector, tuple | list) or not all(isinstance(c, Real) for c in vector):
        raise ValueError(f"{name} must be three finite numbers, got {vector!r}")
    _require_finite_vector(name, cast(Vector3, vector))


def _require_length(name: str, value: float) -> None:
    _require_real(name, value)
    _require_positive(name, value)
    _require_above_occt_tolerance(name, value)


def _unit(name: str, vector: Vector3) -> _Floats:
    """Return ``vector`` with length 1; refuse a zero or non-finite one."""
    _require_vector(name, vector)
    components = np.array([float(component) for component in vector], dtype=np.float64)
    # Scale by the largest component first, so that the length does not overflow.
    scale = float(np.abs(components).max())
    if scale == 0.0:
        raise ValueError(f"{name} must be a non-zero vector")
    scaled = components / scale
    unit: _Floats = scaled / math.hypot(*scaled)
    return unit


def _perpendicular_unit(name: str, vector: Vector3, along: _Floats, what: str) -> _Floats:
    """Return the unit vector of the part of ``vector`` perpendicular to ``along``."""
    unit = _unit(name, vector)
    across = unit - float(unit @ along) * along
    length = math.hypot(*across)
    if length <= _OCCT_ANGULAR_RAD:
        raise ValueError(f"{name} is parallel to {what}")
    across /= length
    # Once more: for a nearly parallel vector the first difference is mostly rounding.
    across -= float(across @ along) * along
    result: _Floats = across / math.hypot(*across)
    return result


def _point(xyz: _Floats) -> gp_Pnt:
    return gp_Pnt(float(xyz[0]), float(xyz[1]), float(xyz[2]))


def _direction(xyz: _Floats) -> gp_Dir:
    return gp_Dir(float(xyz[0]), float(xyz[1]), float(xyz[2]))


def _top_width_m(width_m: float, height_m: float, draft_angle_rad: float) -> float:
    """Width of the trapezoid at its top, after checking all three sizes."""
    _require_length("width_m", width_m)
    _require_length("height_m", height_m)
    _require_real("draft_angle_rad", draft_angle_rad)
    _require_zero_or_positive("draft_angle_rad", draft_angle_rad)
    if draft_angle_rad >= math.pi / 2.0:
        raise ValueError(f"draft_angle_rad must be below pi/2, got {draft_angle_rad!r}")
    top_width_m = width_m - 2.0 * height_m * math.tan(draft_angle_rad)
    if top_width_m <= _OCCT_CONFUSION_M:
        raise ValueError(
            f"draft_angle_rad = {draft_angle_rad!r} closes the trapezoid: with width_m = "
            f"{width_m!r} and height_m = {height_m!r} no width is left at the top"
        )
    return top_width_m


def _section_area_m2(width_m: float, height_m: float, draft_angle_rad: float) -> float:
    return (width_m + _top_width_m(width_m, height_m, draft_angle_rad)) / 2.0 * height_m


def _points_in_plane(name: str, points_m: Sequence[Vector3], up: _Floats) -> _Floats:
    """Check the line of a runner and return its points in the plane perpendicular to ``up``.

    A point may be off the plane by OCCT's confusion tolerance; it is moved onto it, so
    that the faces of the runner are flat.
    """
    if not isinstance(points_m, tuple | list):
        raise ValueError(f"{name} must hold at least two points, got {points_m!r}")
    if len(points_m) < 2:
        raise ValueError(f"{name} must hold at least two points, got {len(points_m)}")
    for index, point in enumerate(points_m):
        _require_vector(f"{name}[{index}]", point)
    points = np.array(points_m, dtype=np.float64)
    for index, (first, second) in enumerate(itertools.pairwise(points)):
        length_m = math.dist(first, second)
        if length_m <= _OCCT_CONFUSION_M:
            raise ValueError(f"{name}[{index}] and {name}[{index + 1}] are the same point")
        if not math.isfinite(length_m):
            raise ValueError(f"{name}[{index}] and {name}[{index + 1}] are too far apart")
    from_first = points - points[0]
    off_plane_m = from_first @ up
    if float(np.abs(off_plane_m).max()) > _OCCT_CONFUSION_M:
        centered = from_first - from_first.mean(axis=0)
        normal = np.linalg.svd(centered)[2][2]
        if float(np.abs(centered @ normal).max()) > _OCCT_CONFUSION_M:
            raise ValueError(f"{name}: the line lies in no plane")
        raise ValueError(f"up must be perpendicular to the line of {name}")
    flat: _Floats = points - np.outer(off_plane_m, up)
    _check_line(name, flat, up)
    return flat


def _check_line(name: str, points: _Floats, up: _Floats) -> None:
    """Refuse a line that turns back on itself or crosses or touches itself."""
    directions = _piece_directions(points)
    for index, (before, after) in enumerate(itertools.pairwise(directions), start=1):
        turned = float(before @ after) < 0.0
        if turned and math.hypot(*np.cross(before, after)) <= _OCCT_ANGULAR_RAD:
            raise ValueError(f"{name}: the line turns back on itself at {name}[{index}]")
    flat = _in_plane(points, up)
    pieces = list(itertools.pairwise(flat))
    for first in range(len(pieces)):
        for second in range(first + 2, len(pieces)):
            if _segments_meet(*pieces[first], *pieces[second]):
                raise ValueError(
                    f"{name}: the line crosses or touches itself: the piece from "
                    f"{name}[{first}] meets the piece from {name}[{second}]"
                )


def _piece_directions(points: _Floats) -> _Floats:
    steps = np.diff(points, axis=0)
    directions: _Floats = steps / np.linalg.norm(steps, axis=1)[:, np.newaxis]
    return directions


def _in_plane(points: _Floats, up: _Floats) -> _Floats:
    """Return 2D coordinates of ``points`` in the plane perpendicular to ``up``."""
    first = _piece_directions(points[:2])[0]
    axes = np.array([first, np.cross(up, first)])
    flat: _Floats = (points - points[0]) @ axes.T
    return flat


def _outline(points: _Floats, up: _Floats, width_m: float) -> _Floats:
    """Return the closed outline of a band of ``width_m`` around the line ``points``.

    The points run counterclockwise seen against ``up``: along the right side of the line
    and back along the left side.
    """
    directions = _piece_directions(points)
    left = np.cross(up, directions)
    offsets = [left[0]]
    for before, after in itertools.pairwise(left):
        offsets.append((before + after) / (1.0 + float(before @ after)))
    offsets.append(left[-1])
    shift = width_m / 2.0 * np.array(offsets)
    sides = (points - shift, points + shift)
    for side in sides:
        lengths_m = np.einsum("ij,ij->i", np.diff(side, axis=0), directions)
        short = np.flatnonzero(lengths_m <= _OCCT_CONFUSION_M)
        if short.size:
            index = int(short[0])
            raise ValueError(
                f"points_m: the piece from points_m[{index}] to points_m[{index + 1}] is too "
                "short for its corners at this width_m"
            )
    outline: _Floats = np.concatenate([sides[0], sides[1][::-1]])
    flat = _in_plane(outline, up)
    count = len(flat)
    for first in range(count):
        for second in range(first + 2, count):
            if (second + 1) % count == first:
                continue
            ends = (flat[first], flat[first + 1], flat[second], flat[(second + 1) % count])
            if _segments_meet(*ends):
                raise ValueError(
                    "points_m: two parts of the runner meet away from a corner at this width_m"
                )
    return outline


def _segments_meet(a: _Floats, b: _Floats, c: _Floats, d: _Floats) -> bool:
    """Whether two segments in 2D cross or come closer than OCCT's confusion tolerance."""

    def side(p: _Floats, q: _Floats, r: _Floats) -> float:
        return float((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]))

    def distance_m(p: _Floats, q: _Floats, r: _Floats) -> float:
        along = q - p
        share = min(1.0, max(0.0, float((r - p) @ along) / float(along @ along)))
        return math.dist(r, p + share * along)

    if side(a, b, c) * side(a, b, d) < 0.0 and side(c, d, a) * side(c, d, b) < 0.0:
        return True
    nearest_m = min(
        distance_m(a, b, c), distance_m(a, b, d), distance_m(c, d, a), distance_m(c, d, b)
    )
    return bool(nearest_m <= _OCCT_CONFUSION_M)


def _prismatoid(base: _Floats, top: _Floats, what: str) -> TopoDS_Solid:
    """Build the solid between two flat outlines with the same number of points.

    Each side face joins an edge of ``base`` with the same edge of ``top``; the two edges
    must be parallel, so that the face is flat.
    """
    following = np.roll(np.arange(len(base)), -1)
    faces = [base, top]
    faces += [
        np.array([base[index], base[after], top[after], top[index]])
        for index, after in enumerate(following)
    ]
    with _occt_errors(f"build the {what}"):
        sewing = BRepBuilderAPI_Sewing(_OCCT_CONFUSION_M)
        for corners in faces:
            polygon = BRepBuilderAPI_MakePolygon()
            for corner in corners:
                polygon.Add(_point(corner))
            polygon.Close()
            sewing.Add(BRepBuilderAPI_MakeFace(polygon.Wire(), True).Face())
        sewing.Perform()
        shells = TopExp_Explorer(sewing.SewedShape(), TopAbs_SHELL)
        solid = BRepBuilderAPI_MakeSolid(_to_shell(shells.Current())).Solid()
        BRepLib.OrientClosedSolid_s(solid)
    return solid


def _to_shell(shape: TopoDS_Shape) -> TopoDS_Shell:
    """Downcast a shape whose type is ``TopAbs_SHELL`` to ``TopoDS_Shell``."""
    # OCP 8 exposes the cast as ``TopoDS.Shell``; OCP 7.x as ``TopoDS.Shell_s``.
    cast = getattr(TopoDS, "Shell", None) or TopoDS.Shell_s
    return cast(shape)
