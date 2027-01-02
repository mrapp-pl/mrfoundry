"""Where a chill stands, its shape for the 3D view, and why it cannot exist.

:func:`chill_shape` gives the corners and the flat faces of a chill of
:mod:`mrfoundry.app.chill_record`, or raises a
:class:`~mrfoundry.app.gating_part_geometry.PartError` that names the field. The corners are those
of the solid that ``mrfoundry.cad.chills`` builds; the tests compare the two. As for the gating
parts, that module is not called here, because it loads OCP and the chills are drawn again at every
change of a number, in the thread of the window.

There is no Qt and no text for the user here. Lengths are in meters and angles in radians.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.app.chill_record import BlockChill, Chill, CylinderChill
from mrfoundry.app.gating_part_geometry import (
    _unit,
    _unit_across,
    check_coordinate,
    check_length,
)
from mrfoundry.app.gating_part_record import Vector3

__all__ = [
    "SIDES",
    "ChillShape",
    "ContactPlace",
    "chill_shape",
    "length_direction",
    "reaches_bend",
    "unturned_direction",
]

_Floats = NDArray[np.float64]

SIDES: Final = 64
"""Flat sides of a drawn cylinder, as of a drawn riser. Its volume is not used."""

_NEAR_X_RAD: Final = math.radians(10.0)
"""Within this angle of the x axis, ``out`` leaves too little of that axis in the contact face to
give a direction there. Any angle well above rounding would do; this one keeps the faces of a
side wall with its draft on the same side of the limit. Files hold turns from this direction, so
another value needs a new version of the file."""


@dataclass(frozen=True)
class ChillShape:
    """The surface of one chill, around the center of its contact face.

    Attributes:
        corners_m: The corners, from the center of the contact face.
        faces: Flat convex faces, each as indices into ``corners_m``.
    """

    corners_m: tuple[Vector3, ...]
    faces: tuple[tuple[int, ...], ...]


def unturned_direction(out: Vector3) -> Vector3:
    """The direction of the length of a block with the turn 0, in the plane across ``out``.

    It is the x axis of the model as it lies in the contact face. Where ``out`` runs within 10
    degrees of the x axis, in either direction, it is the y axis instead.

    Raises:
        PartError: ``out`` is the zero vector.
    """
    normal = _unit("out", out)
    near_x = math.hypot(normal[1], normal[2]) < math.sin(_NEAR_X_RAD)
    axis = np.array((0.0, 1.0, 0.0) if near_x else (1.0, 0.0, 0.0))
    x, y, z = _unit_across(axis, normal).tolist()
    return x, y, z


def length_direction(out: Vector3, turn_rad: float) -> Vector3:
    """The direction of the length of a block that is turned by ``turn_rad`` about ``out``.

    Raises:
        PartError: ``out`` is the zero vector.
    """
    start = np.array(unturned_direction(out))
    left = np.cross(_unit("out", out), start)
    x, y, z = (math.cos(turn_rad) * start + math.sin(turn_rad) * left).tolist()
    return x, y, z


def chill_shape(chill: Chill) -> ChillShape:
    """Return the surface of ``chill``.

    Raises:
        PartError: The chill cannot exist.
    """
    for value_m in chill.contact_m:
        check_coordinate("contact_m", value_m)
    out = _unit("out", chill.out)
    match chill:
        case BlockChill():
            for field in ("length_m", "width_m", "thickness_m"):
                check_length(field, getattr(chill, field))
            along = np.array(length_direction(chill.out, chill.turn_rad))
            half_l = chill.length_m / 2.0 * along
            half_w = chill.width_m / 2.0 * np.cross(out, along)
            ring = np.array([-half_l - half_w, half_l - half_w, half_l + half_w, half_w - half_l])
            height_m = chill.thickness_m
        case CylinderChill():
            for field in ("diameter_m", "length_m"):
                check_length(field, getattr(chill, field))
            first = np.array(unturned_direction(chill.out))
            turn_rad = 2.0 * math.pi * np.arange(SIDES) / SIDES
            circle = np.outer(np.cos(turn_rad), first)
            circle += np.outer(np.sin(turn_rad), np.cross(out, first))
            ring = chill.diameter_m / 2.0 * circle
            height_m = chill.length_m
    return _prism(ring, height_m * out)


def _prism(ring: _Floats, way: _Floats) -> ChillShape:
    """The surface between ``ring``, counterclockwise seen against ``way``, and its copy there."""
    count = len(ring)
    sides = [
        (index, (index + 1) % count, count + (index + 1) % count, count + index)
        for index in range(count)
    ]
    ends = [tuple(reversed(range(count))), tuple(range(count, 2 * count))]
    corners = tuple((x, y, z) for x, y, z in np.concatenate([ring, ring + way]).tolist())
    return ChillShape(corners, (*sides, *ends))


@dataclass(frozen=True)
class ContactPlace:
    """A place on the surface of the casting for the contact face of a chill.

    Attributes:
        point_m: The place.
        normal: The normal of the surface there, out of the metal, of length 1.
        bend_m: How far from the place the surface bends, or ``None`` if that is not known. Only the
            edges of the triangle at the place are looked at, and no sharp edge, so the surface can
            bend nearer than this, and also where this is ``None``.
    """

    point_m: Vector3
    normal: Vector3
    bend_m: float | None


def reaches_bend(chill: Chill, place: ContactPlace) -> bool:
    """Whether the surface is known to bend under the contact face of ``chill`` at ``place``.

    The circle inside the contact face is compared, so that this holds at every turn.
    """
    if isinstance(chill, BlockChill):
        half_m = min(chill.length_m, chill.width_m) / 2.0
    else:
        half_m = chill.diameter_m / 2.0
    return place.bend_m is not None and place.bend_m < half_m
