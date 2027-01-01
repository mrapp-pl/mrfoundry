"""The shape of a gating part for the 3D view, and why a part cannot exist.

:func:`part_shape` gives the corners and the flat faces of a part of
:mod:`mrfoundry.app.gating_part_record`, or raises a :class:`PartError` that names the field. The
corners are those of the solid that ``mrfoundry.cad.gating_parts`` builds, and what that module
refuses is refused here; the tests compare the two. The module repeats that math instead of calling
it, because it loads OCP: the parts are drawn again at every change of a number, in the thread of
the window. A sprue is drawn with :data:`SPRUE_SIDES` flat sides; its volume is not used.

There is no Qt and no text for the user here. Lengths are in meters and angles in radians.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from enum import Enum, auto
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingPart,
    IngatePart,
    PartKind,
    RunnerPart,
    SpruePart,
    Vector3,
)

__all__ = [
    "SAME_POINT_M",
    "SPRUE_SIDES",
    "PartError",
    "PartProblem",
    "PartShape",
    "check_angle",
    "check_coordinate",
    "check_direction",
    "check_length",
    "circle_area_m2",
    "level_along_m",
    "middle_of_runner_m",
    "part_shape",
    "section_area_m2",
    "seen_in_plane_m",
]

_Floats = NDArray[np.float64]

SAME_POINT_M: Final = 1e-7
"""Points closer than this are one point to OCCT (``Precision::Confusion``), so ``mrfoundry.cad``
builds no solid with a shorter length. A numerical tolerance; a test compares it with that value."""

_PARALLEL_RAD: Final = 1e-12
"""Directions closer than this are parallel to OCCT (``Precision::Angular``); tested as above."""

_LARGEST_M: Final = 1e6
"""A larger number is a typing error. It keeps the squares below far from the float64 limit."""

_LEAST_SLOPE_RAD: Final = math.radians(5.0)
"""A plane seen at a smaller angle than this takes no click: there one pixel moves the point by more
than eleven times its size. A limit of the mouse, not of a gating system."""

SPRUE_SIDES: Final = 120
"""Flat sides of a drawn sprue: a multiple of 4, so that a sprue along an axis of the model has the
exact bounds. Between its corners a side is at most 0.04 % of the radius inside the circle."""


class PartProblem(Enum):
    """Why a part cannot exist."""

    NOT_POSITIVE = auto()
    TOO_SMALL = auto()
    """A length above 0 that is not larger than :data:`SAME_POINT_M`."""
    TOO_LARGE = auto()
    BAD_ANGLE = auto()
    """The draft is not from 0 to less than a right angle."""
    CLOSED_SECTION = auto()
    """The draft leaves no width at the top of the section."""
    ZERO_DIRECTION = auto()
    UP_ALONG_INGATE = auto()
    UP_ALONG_FILTER = auto()
    SAME_ENDS = auto()
    """The two points of an ingate are the same."""
    TOO_FEW_POINTS = auto()
    SAME_POINTS = auto()
    """Two neighboring points of the runner are the same."""
    NO_PLANE = auto()
    UP_NOT_PERPENDICULAR = auto()
    TURNS_BACK = auto()
    """The line of the runner turns back on itself at a point."""
    LINE_MEETS_ITSELF = auto()
    """The pieces of the line that start at the two points cross or touch."""
    PIECE_TOO_SHORT = auto()
    """The piece between the two points is too short for its corners."""
    SIDES_MEET = auto()
    """Two parts of the runner meet away from a corner."""


class PartError(ValueError):
    """A part cannot exist.

    Attributes:
        problem: What is wrong.
        fields: The fields of the record that it is about.
        points: Indices into ``points_m`` of a runner that it is about, from 0.
    """

    def __init__(self, problem: PartProblem, *fields: str, points: tuple[int, ...] = ()) -> None:
        super().__init__(f"{problem.name}: {', '.join(fields)} {points or ''}".rstrip())
        self.problem = problem
        self.fields = fields
        self.points = points


@dataclass(frozen=True, eq=False)
class PartShape:
    """The surface of one part.

    Attributes:
        kind: What the part is.
        points_m: The corners, one row each.
        faces: Flat convex faces, each as indices into ``points_m``.
    """

    kind: PartKind
    points_m: _Floats
    faces: tuple[tuple[int, ...], ...]


# -- single values -----------------------------------------------------------------------


def check_length(field: str, length_m: float) -> None:
    """Refuse a size that no solid can have."""
    if not length_m > 0.0:
        raise PartError(PartProblem.NOT_POSITIVE, field)
    if length_m <= SAME_POINT_M:
        raise PartError(PartProblem.TOO_SMALL, field)
    check_coordinate(field, length_m)


def check_coordinate(field: str, value_m: float) -> None:
    """Refuse a coordinate that can only be a typing error."""
    if not abs(value_m) <= _LARGEST_M:
        raise PartError(PartProblem.TOO_LARGE, field)


def check_angle(field: str, angle_rad: float) -> None:
    """Refuse a draft that is not from 0 to less than a right angle."""
    if not 0.0 <= angle_rad < math.pi / 2.0:
        raise PartError(PartProblem.BAD_ANGLE, field)


def check_direction(field: str, vector: Vector3) -> None:
    """Refuse the zero vector."""
    _unit(field, vector)


def circle_area_m2(diameter_m: float) -> float:
    """Area of a round section."""
    return math.pi * diameter_m**2 / 4.0


def section_area_m2(width_m: float, height_m: float, draft_angle_rad: float) -> float:
    """Area of the section of a runner or an ingate; its three values are checked."""
    return (width_m + _top_width_m(width_m, height_m, draft_angle_rad)) / 2.0 * height_m


def _top_width_m(width_m: float, height_m: float, draft_angle_rad: float) -> float:
    check_length("width_m", width_m)
    check_length("height_m", height_m)
    check_angle("draft_angle_rad", draft_angle_rad)
    top_width_m = width_m - 2.0 * height_m * math.tan(draft_angle_rad)
    if top_width_m <= SAME_POINT_M:
        raise PartError(PartProblem.CLOSED_SECTION, "draft_angle_rad")
    return top_width_m


# -- placing with the mouse --------------------------------------------------------------


def level_along_m(point_m: Vector3, direction: Vector3) -> float:
    """How far ``point_m`` lies along ``direction`` from the origin of the model."""
    return float(np.array(point_m) @ _unit("direction", direction))


def seen_in_plane_m(
    eye_m: Vector3, way: Vector3, direction: Vector3, level_m: float
) -> Vector3 | None:
    """The point that is seen from ``eye_m`` along ``way`` in a plane, if there is one.

    The plane is perpendicular to ``direction`` at ``level_m`` (:func:`level_along_m`). There is no
    point behind the eye, and none when the plane is seen nearly from the side.
    """
    normal, sight = _unit("direction", direction), _unit("way", way)
    slope = float(sight @ normal)
    if abs(slope) < math.sin(_LEAST_SLOPE_RAD):
        return None
    eye = np.array(eye_m)
    distance_m = (level_m - float(eye @ normal)) / slope
    if distance_m <= 0.0:
        return None
    point = eye + distance_m * sight
    point -= (float(point @ normal) - level_m) * normal  # what rounding left
    x_m, y_m, z_m = point.tolist()
    return x_m, y_m, z_m


def middle_of_runner_m(runner: RunnerPart, point_m: Vector3) -> Vector3:
    """The middle of the section of ``runner`` that is nearest to ``point_m``.

    That is the point at half the height above the line, where the line comes closest to
    ``point_m``. The runner is one that :func:`part_shape` accepts.
    """
    up = _unit("up", runner.up)
    point = np.array(point_m)
    feet = []
    for first, second in itertools.pairwise(np.array(runner.points_m)):
        way = second - first
        share = min(1.0, max(0.0, float((point - first) @ way) / float(way @ way)))
        feet.append(first + share * way)
    foot = min(feet, key=lambda foot: math.dist(foot, point))
    x_m, y_m, z_m = (foot + runner.height_m / 2.0 * up).tolist()
    return x_m, y_m, z_m


# -- the parts ---------------------------------------------------------------------------


def part_shape(part: GatingPart) -> PartShape:
    """Return the surface of ``part``.

    Raises:
        PartError: The part cannot exist.
    """
    match part:
        case SpruePart():
            return _sprue_shape(part)
        case RunnerPart():
            return _runner_shape(part)
        case IngatePart():
            return _ingate_shape(part)
        case FilterPart():
            return _filter_shape(part)


def _sprue_shape(part: SpruePart) -> PartShape:
    for field in ("top_d_m", "bottom_d_m", "height_m"):
        check_length(field, getattr(part, field))
    bottom = _point("bottom_m", part.bottom_m)
    axis = _unit("axis", part.axis)
    first = np.zeros(3)
    first[int(np.argmin(np.abs(axis)))] = 1.0
    first = _unit_across(first, axis)
    turn_rad = 2.0 * math.pi * np.arange(SPRUE_SIDES) / SPRUE_SIDES
    ring = np.outer(np.cos(turn_rad), first) + np.outer(np.sin(turn_rad), np.cross(axis, first))
    points_m = np.concatenate(
        [
            bottom + part.bottom_d_m / 2.0 * ring,
            bottom + part.height_m * axis + part.top_d_m / 2.0 * ring,
        ]
    )
    count = SPRUE_SIDES
    sides = [
        (index, (index + 1) % count, count + (index + 1) % count, count + index)
        for index in range(count)
    ]
    ends = [tuple(reversed(range(count))), tuple(range(count, 2 * count))]
    return PartShape(part.kind, points_m, (*sides, *ends))


def _runner_shape(part: RunnerPart) -> PartShape:
    top_width_m = _top_width_m(part.width_m, part.height_m, part.draft_angle_rad)
    up = _unit("up", part.up)
    line = _line_in_plane(part.points_m, up)
    base = _band(line, up, part.width_m)
    top = _band(line, up, top_width_m)
    _check_sides(base, up)
    return _between(part.kind, base, top + part.height_m * up)


def _ingate_shape(part: IngatePart) -> PartShape:
    top_width_m = _top_width_m(part.width_m, part.height_m, part.draft_angle_rad)
    check_length("runner_overlap_m", part.runner_overlap_m)
    check_length("casting_overlap_m", part.casting_overlap_m)
    start = _point("runner_point_m", part.runner_point_m)
    end = _point("casting_point_m", part.casting_point_m)
    distance_m = math.dist(start, end)
    if distance_m <= SAME_POINT_M:
        raise PartError(PartProblem.SAME_ENDS, "runner_point_m", "casting_point_m")
    along = (end - start) / distance_m
    up = _up_across(part.up, along, PartProblem.UP_ALONG_INGATE)
    line = np.array([start - part.runner_overlap_m * along, end + part.casting_overlap_m * along])
    base = _band(line, up, part.width_m)
    return _between(part.kind, base, _band(line, up, top_width_m) + part.height_m * up)


def _filter_shape(part: FilterPart) -> PartShape:
    for field in ("face_width_m", "face_height_m", "thickness_m"):
        check_length(field, getattr(part, field))
    center = _point("center_m", part.center_m)
    along = _unit("direction", part.direction)
    up = _up_across(part.up, along, PartProblem.UP_ALONG_FILTER)
    bottom = center - part.face_height_m / 2.0 * up
    half = part.thickness_m / 2.0 * along
    base = _band(np.array([bottom - half, bottom + half]), up, part.face_width_m)
    return _between(part.kind, base, base + part.face_height_m * up)


# -- vectors -----------------------------------------------------------------------------


def _point(field: str, point_m: Vector3) -> _Floats:
    for value_m in point_m:
        check_coordinate(field, value_m)
    return np.array(point_m, dtype=np.float64)


def _unit(field: str, vector: Vector3) -> _Floats:
    components = np.array(vector, dtype=np.float64)
    # Scale by the largest component first, so that the length does not overflow.
    largest = float(np.abs(components).max())
    if largest == 0.0:
        raise PartError(PartProblem.ZERO_DIRECTION, field)
    scaled = components / largest
    unit: _Floats = scaled / math.hypot(*scaled)
    return unit


def _unit_across(vector: _Floats, along: _Floats) -> _Floats:
    """The unit vector of the part of ``vector`` perpendicular to ``along``."""
    across = vector - float(vector @ along) * along
    across /= math.hypot(*across)
    # Once more: for a nearly parallel vector the first difference is mostly rounding.
    across -= float(across @ along) * along
    unit: _Floats = across / math.hypot(*across)
    return unit


def _up_across(up: Vector3, along: _Floats, parallel: PartProblem) -> _Floats:
    unit = _unit("up", up)
    if math.hypot(*(unit - float(unit @ along) * along)) <= _PARALLEL_RAD:
        raise PartError(parallel, "up")
    return _unit_across(unit, along)


# -- the line of a runner ----------------------------------------------------------------


def _line_in_plane(points_m: tuple[Vector3, ...], up: _Floats) -> _Floats:
    """The points of the line on the plane perpendicular to ``up``, once the line is checked."""
    if len(points_m) < 2:
        raise PartError(PartProblem.TOO_FEW_POINTS, "points_m")
    points = np.array([_point("points_m", point) for point in points_m])
    for index, (first, second) in enumerate(itertools.pairwise(points)):
        if math.dist(first, second) <= SAME_POINT_M:
            raise PartError(PartProblem.SAME_POINTS, "points_m", points=(index, index + 1))
    from_first = points - points[0]
    off_plane_m = from_first @ up
    if float(np.abs(off_plane_m).max()) > SAME_POINT_M:
        centered = from_first - from_first.mean(axis=0)
        normal = np.linalg.svd(centered)[2][2]
        if float(np.abs(centered @ normal).max()) > SAME_POINT_M:
            raise PartError(PartProblem.NO_PLANE, "points_m")
        raise PartError(PartProblem.UP_NOT_PERPENDICULAR, "up")
    line: _Floats = points - np.outer(off_plane_m, up)
    for index, (before, after) in enumerate(itertools.pairwise(_directions(line)), start=1):
        if before @ after < 0.0 and math.hypot(*np.cross(before, after)) <= _PARALLEL_RAD:
            raise PartError(PartProblem.TURNS_BACK, "points_m", points=(index,))
    pieces = list(itertools.pairwise(_in_plane(line, up)))
    for first, second in itertools.combinations(range(len(pieces)), 2):
        if second > first + 1 and _segments_meet(*pieces[first], *pieces[second]):
            raise PartError(PartProblem.LINE_MEETS_ITSELF, "points_m", points=(first, second))
    return line


def _directions(points: _Floats) -> _Floats:
    steps = np.diff(points, axis=0)
    directions: _Floats = steps / np.linalg.norm(steps, axis=1)[:, np.newaxis]
    return directions


def _in_plane(points: _Floats, up: _Floats) -> _Floats:
    """2D coordinates of ``points`` in the plane perpendicular to ``up``."""
    first = _directions(points[:2])[0]
    flat: _Floats = (points - points[0]) @ np.array([first, np.cross(up, first)]).T
    return flat


def _band(line: _Floats, up: _Floats, width_m: float) -> _Floats:
    """The outline of a band of ``width_m`` around ``line``: its right side, then its left side.

    Both sides run along the line. At a corner they meet on the plane that halves the angle.
    """
    directions = _directions(line)
    left = np.cross(up, directions)
    offsets = [left[0]]
    offsets += [
        (before + after) / (1.0 + float(before @ after))
        for before, after in itertools.pairwise(left)
    ]
    offsets.append(left[-1])
    shift = width_m / 2.0 * np.array(offsets)
    for side in (line - shift, line + shift):
        lengths_m = np.einsum("ij,ij->i", np.diff(side, axis=0), directions)
        short = np.flatnonzero(lengths_m <= SAME_POINT_M)
        if short.size:
            index = int(short[0])
            raise PartError(PartProblem.PIECE_TOO_SHORT, "points_m", points=(index, index + 1))
    band: _Floats = np.concatenate([line - shift, line + shift])
    return band


def _check_sides(band: _Floats, up: _Floats) -> None:
    """Refuse a band whose outline crosses or touches itself."""
    half = len(band) // 2
    outline = _in_plane(np.concatenate([band[:half], band[half:][::-1]]), up)
    count = len(outline)
    for first, second in itertools.combinations(range(count), 2):
        if second == first + 1 or (second + 1) % count == first:
            continue
        if _segments_meet(
            outline[first], outline[first + 1], outline[second], outline[(second + 1) % count]
        ):
            raise PartError(PartProblem.SIDES_MEET, "width_m")


def _segments_meet(a: _Floats, b: _Floats, c: _Floats, d: _Floats) -> bool:
    """Whether two segments in 2D cross, or come closer than :data:`SAME_POINT_M`."""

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
    return nearest_m <= SAME_POINT_M


def _between(kind: PartKind, base: _Floats, top: _Floats) -> PartShape:
    """The surface between two bands around the same line, in quadrilaterals.

    One quadrilateral for each straight piece keeps every face convex, also around a corner.
    """
    half, count = len(base) // 2, len(base)
    faces: list[tuple[int, ...]] = []
    for right in range(half - 1):
        left = half + right
        faces.append((right, left, left + 1, right + 1))
        faces.append((count + right, count + right + 1, count + left + 1, count + left))
        faces.append((right, right + 1, count + right + 1, count + right))
        faces.append((left, count + left, count + left + 1, left + 1))
    for right, turned in ((0, False), (half - 1, True)):
        left = half + right
        end = (right, count + right, count + left, left)
        faces.append(end[::-1] if turned else end)
    return PartShape(kind, np.concatenate([base, top]), tuple(faces))
