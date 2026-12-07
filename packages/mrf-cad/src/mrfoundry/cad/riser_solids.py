"""Cylindrical risers as OCCT solids, built from plain numbers.

This module is a thin adapter over :func:`mrfoundry.cad.solids.make_cylindrical_riser`.
Every input is an explicit keyword argument in meters: there are no default dimensions.
``mrf-cad`` does not depend on ``mrf-rules``, so it does not import ``CylindricalRiser``;
the layer above reads the riser diameter and height from it and passes the numbers here
(the mapping lives outside this package).

The neck dimensions are explicit inputs too. No neck rule exists on ``main``:
TODO(source) for how a caller should choose ``neck_diameter_m`` and ``neck_height_m``.
"""

from __future__ import annotations

from OCP.TopoDS import TopoDS_Shape, TopoDS_Solid

from mrfoundry.cad.solids import Vector3, fuse_with_casting, make_cylindrical_riser

__all__ = ["make_casting_with_riser", "make_riser_solid"]


def make_riser_solid(
    *,
    diameter_m: float,
    height_m: float,
    neck_diameter_m: float,
    neck_height_m: float,
    position_m: Vector3,
    axis: Vector3,
) -> TopoDS_Solid:
    """Build one riser solid: a neck and the cylindrical riser body on top of it.

    Args:
        diameter_m: riser body diameter.
        height_m: riser body height.
        neck_diameter_m: neck diameter.
        neck_height_m: neck height; ``0`` builds the body with no neck.
        position_m: center of the neck base, where the riser meets the casting (the
            hot spot).
        axis: direction from the casting into the riser (for example the mold's
            up direction); any non-zero length.

    The volume is ``pi * (diameter_m / 2)**2 * height_m`` plus the neck volume
    ``pi * (neck_diameter_m / 2)**2 * neck_height_m``.

    Raises:
        ValueError: a dimension is not finite and positive (``neck_height_m`` may be
            ``0``), or ``axis`` is zero.
    """
    return make_cylindrical_riser(
        diameter_m, height_m, neck_diameter_m, neck_height_m, position_m, axis
    )


def make_casting_with_riser(
    casting: TopoDS_Shape,
    *,
    diameter_m: float,
    height_m: float,
    neck_diameter_m: float,
    neck_height_m: float,
    position_m: Vector3,
    axis: Vector3,
) -> TopoDS_Solid:
    """Fuse a riser (see :func:`make_riser_solid`) with ``casting`` into one solid.

    The riser must touch or overlap the casting at ``position_m``; the volume of the
    overlap is not counted twice.

    Raises:
        ValueError: as :func:`make_riser_solid`, or the union is not exactly one solid
            (the riser does not touch the casting).
        RuntimeError: the OCCT boolean operation fails.
    """
    riser = make_riser_solid(
        diameter_m=diameter_m,
        height_m=height_m,
        neck_diameter_m=neck_diameter_m,
        neck_height_m=neck_height_m,
        position_m=position_m,
        axis=axis,
    )
    return fuse_with_casting(casting, riser)
