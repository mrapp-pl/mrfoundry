"""Solids of chills: a block and a cylinder that stand on the casting with one flat face.

All lengths are in meters (AGENTS.md rule 1), in the coordinates of the casting model. Each chill
is a frozen dataclass that holds geometry and position only; it is not a tool contract and is not
stored in the project file. The sizes have the names of ``mrfoundry.core.profile.ChillRecord``. No
size has a default: the caller gives every one.

``contact_m`` is the center of the contact face, which is the flat face toward the metal, and
``out`` points from there out of the metal. The thickness of a block and the length of a cylinder
run along ``out``. Building a chill does not check whether it touches the casting or reaches
into it; :func:`solid_distance_m` tells how far the two are apart.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2
from OCP.TopoDS import TopoDS_Shape, TopoDS_Solid

from mrfoundry.cad.gating_parts import (
    _direction,
    _perpendicular_unit,
    _point,
    _require_length,
    _require_vector,
    _unit,
)
from mrfoundry.cad.solids import Vector3, _checked_build, _occt_errors, _to_solid

__all__ = [
    "BlockChillGeometry",
    "ChillGeometry",
    "CylinderChillGeometry",
    "chill_solids",
    "solid_distance_m",
]


@dataclass(frozen=True)
class BlockChillGeometry:
    """A chill as a box.

    Attributes:
        length_m: size of the contact face along ``along``.
        width_m: size of the contact face across ``along``.
        thickness_m: size along ``out``.
        contact_m: center of the contact face.
        out: direction out of the metal, perpendicular to the contact face; any non-zero finite
            length.
        along: direction of the length; the part of it perpendicular to ``out`` is used. Any
            non-zero finite length, not parallel to ``out``.
    """

    length_m: float
    width_m: float
    thickness_m: float
    contact_m: Vector3
    out: Vector3
    along: Vector3

    def contact_area_m2(self) -> float:
        """Area of the contact face."""
        _require_length("length_m", self.length_m)
        _require_length("width_m", self.width_m)
        return self.length_m * self.width_m

    def solid(self) -> TopoDS_Solid:
        """Build the chill as one box.

        Raises:
            ValueError: a size or a vector is impossible, or ``along`` is parallel to ``out``; the
                message names the field.
            RuntimeError: OCCT fails, or built an invalid solid or a wrong volume.
        """
        area_m2 = self.contact_area_m2()
        _require_length("thickness_m", self.thickness_m)
        _require_vector("contact_m", self.contact_m)
        out = _unit("out", self.out)
        along = _perpendicular_unit("along", self.along, out, "out")
        across = np.cross(out, along)
        corner = (
            np.array(self.contact_m, dtype=np.float64)
            - self.length_m / 2.0 * along
            - self.width_m / 2.0 * across
        )
        with _occt_errors("build the chill"):
            place = gp_Ax2(_point(corner), _direction(out), _direction(along))
            shape = BRepPrimAPI_MakeBox(
                place, self.length_m, self.width_m, self.thickness_m
            ).Shape()
        return _checked_build(_to_solid(shape), "chill", area_m2 * self.thickness_m)


@dataclass(frozen=True)
class CylinderChillGeometry:
    """A chill as a round bar that stands on the casting with one end.

    Attributes:
        diameter_m: diameter of the contact face.
        length_m: size along ``out``.
        contact_m: center of the contact face.
        out: direction out of the metal, along the axis; any non-zero finite length.
    """

    diameter_m: float
    length_m: float
    contact_m: Vector3
    out: Vector3

    def contact_area_m2(self) -> float:
        """Area of the contact face."""
        _require_length("diameter_m", self.diameter_m)
        return math.pi * self.diameter_m**2 / 4.0

    def solid(self) -> TopoDS_Solid:
        """Build the chill as one cylinder.

        Raises:
            ValueError: a size or a vector is impossible; the message names the field.
            RuntimeError: OCCT fails, or built an invalid solid or a wrong volume.
        """
        area_m2 = self.contact_area_m2()
        _require_length("length_m", self.length_m)
        _require_vector("contact_m", self.contact_m)
        out = _unit("out", self.out)
        with _occt_errors("build the chill"):
            place = gp_Ax2(_point(np.array(self.contact_m, dtype=np.float64)), _direction(out))
            shape = BRepPrimAPI_MakeCylinder(place, self.diameter_m / 2.0, self.length_m).Shape()
        return _checked_build(_to_solid(shape), "chill", area_m2 * self.length_m)


ChillGeometry = BlockChillGeometry | CylinderChillGeometry
"""Any chill that this module can build."""


def chill_solids(chills: Mapping[str, ChillGeometry]) -> dict[str, TopoDS_Solid]:
    """Build every chill and return the solids under the same names, in the same order.

    Raises:
        ValueError: a chill has an impossible size or position; the message names the chill and
            the field.
        RuntimeError: OCCT fails to build a chill, or built it invalid or with a wrong volume; the
            message names the chill.
    """
    solids: dict[str, TopoDS_Solid] = {}
    for name, chill in chills.items():
        try:
            solids[name] = chill.solid()
        except ValueError as error:
            raise ValueError(f"{name}: {error}") from error
        except RuntimeError as error:
            raise RuntimeError(f"{name}: {error}") from error
    return solids


def solid_distance_m(first: TopoDS_Shape, second: TopoDS_Shape) -> float:
    """Return the smallest distance between two solids; 0 when they touch or share a volume.

    Unlike a boolean operation, this also holds for two round faces that touch along a line or at a
    point, or reach into each other by a few micrometers only.

    Raises:
        RuntimeError: OCCT cannot find the distance.
    """
    with _occt_errors("measure the distance between two solids"):
        measured = BRepExtrema_DistShapeShape(first, second)
        done = measured.IsDone()
        distance_m = float(measured.Value()) if done else math.nan
    if not done:
        raise RuntimeError("OCCT found no distance between two solids")
    return distance_m
