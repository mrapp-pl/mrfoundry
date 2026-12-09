"""PLACEHOLDER solids of the test parts T1 and T4 (PLAN.md section 8, test set).

**These are placeholders, not the real parts.** PLAN.md gives only the envelope of T1
("Disc O300 x 40 with hub O100") and T4 ("Ribbed plate 600 x 400 x 30"). Every other
dimension (hub height, rib count, rib thickness, rib height, where the ribs stand) is a
``PLACEHOLDER_*`` constant below, chosen only so that a closed solid exists to exercise the
tool chain. Each is to be replaced by the casting engineer's drawing when it arrives.
Nothing computed from these solids is a validation result.

The solids are exact OCCT B-rep solids in meters, built like :mod:`mrfoundry.cad.t0_solids`
and written with :func:`~mrfoundry.cad.write_step`; the surface mesh comes from importing
the STEP file (``mrf import``), so nothing here touches the numerical path of
``mrf-geometry``.

Dimensions named ``*_MM`` are in millimeters as in PLAN.md and in the drawing; the builders
convert to meters. Nothing here is a physical constant.
"""

from __future__ import annotations

import math

from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopoDS import TopoDS_Solid

from mrfoundry.cad.solids import fuse_solids
from mrfoundry.core.units import mm_to_m

__all__ = [
    "PLACEHOLDER_NAMES",
    "PLACEHOLDER_T1_HUB_HEIGHT_MM",
    "PLACEHOLDER_T4_RIBS_ACROSS",
    "PLACEHOLDER_T4_RIBS_ALONG",
    "PLACEHOLDER_T4_RIB_HEIGHT_MM",
    "PLACEHOLDER_T4_RIB_THICKNESS_MM",
    "T1_DISC_DIAMETER_MM",
    "T1_DISC_THICKNESS_MM",
    "T1_HUB_DIAMETER_MM",
    "T4_PLATE_LENGTH_MM",
    "T4_PLATE_THICKNESS_MM",
    "T4_PLATE_WIDTH_MM",
    "make_placeholder_solid",
    "make_t1_placeholder",
    "make_t4_placeholder",
    "t1_placeholder_volume_m3",
    "t4_placeholder_volume_m3",
]

PLACEHOLDER_NAMES = ("t1", "t4")
"""Names of the placeholder parts that :func:`make_placeholder_solid` builds."""

# --- T1: "Disc O300 x 40 with hub O100" (PLAN.md:226) -------------------------------------

T1_DISC_DIAMETER_MM = 300.0
"""Disc diameter. From PLAN.md:226 (T1: "Disc O300 x 40 with hub O100")."""

T1_DISC_THICKNESS_MM = 40.0
"""Disc thickness. From PLAN.md:226."""

T1_HUB_DIAMETER_MM = 100.0
"""Hub diameter. From PLAN.md:226."""

PLACEHOLDER_T1_HUB_HEIGHT_MM = 60.0
"""PLACEHOLDER: how far the hub stands above the disc. PLAN.md gives no hub height; to be
replaced by the casting engineer's drawing. The hub is also assumed to stand on one side of
the disc only, coaxial with it, which is a placeholder too."""

# --- T4: "Ribbed plate 600 x 400 x 30" (PLAN.md:229) --------------------------------------

T4_PLATE_LENGTH_MM = 600.0
"""Plate length (x). From PLAN.md:229 (T4: "Ribbed plate 600 x 400 x 30")."""

T4_PLATE_WIDTH_MM = 400.0
"""Plate width (y). From PLAN.md:229."""

T4_PLATE_THICKNESS_MM = 30.0
"""Plate base thickness (z). The number is from PLAN.md:229; reading it as the thickness of
the plate without ribs, not as the height including ribs, is a PLACEHOLDER interpretation, to
be replaced by the casting engineer's drawing."""

PLACEHOLDER_T4_RIBS_ALONG = 2
"""PLACEHOLDER: number of ribs running along the length (x). Not in PLAN.md; to be replaced
by the casting engineer's drawing."""

PLACEHOLDER_T4_RIBS_ACROSS = 3
"""PLACEHOLDER: number of ribs running across the width (y). Not in PLAN.md; to be replaced
by the casting engineer's drawing."""

PLACEHOLDER_T4_RIB_THICKNESS_MM = 20.0
"""PLACEHOLDER: rib thickness. Not in PLAN.md; to be replaced by the casting engineer's
drawing."""

PLACEHOLDER_T4_RIB_HEIGHT_MM = 40.0
"""PLACEHOLDER: rib height above the plate surface. Not in PLAN.md; to be replaced by the
casting engineer's drawing. The ribs stand on one face, evenly spaced (rib ``i`` of ``n``
is centered at ``(i + 1) / (n + 1)`` of the width or length), which is a placeholder too."""


def make_t1_placeholder() -> TopoDS_Solid:
    """PLACEHOLDER T1: a disc with a coaxial hub on top; disc bottom at z = 0, axis along z."""
    disc_r = mm_to_m(T1_DISC_DIAMETER_MM) / 2.0
    disc_h = mm_to_m(T1_DISC_THICKNESS_MM)
    hub_r = mm_to_m(T1_HUB_DIAMETER_MM) / 2.0
    hub_h = mm_to_m(PLACEHOLDER_T1_HUB_HEIGHT_MM)
    up = gp_Dir(0.0, 0.0, 1.0)
    disc = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), up), disc_r, disc_h).Solid()
    hub = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, disc_h), up), hub_r, hub_h).Solid()
    return fuse_solids(disc, hub, "placeholder T1 disc with hub")


def make_t4_placeholder() -> TopoDS_Solid:
    """PLACEHOLDER T4: a plate with a rib grid on top; centered in x and y, bottom at z = 0."""
    length = mm_to_m(T4_PLATE_LENGTH_MM)
    width = mm_to_m(T4_PLATE_WIDTH_MM)
    base = mm_to_m(T4_PLATE_THICKNESS_MM)
    rib_t = mm_to_m(PLACEHOLDER_T4_RIB_THICKNESS_MM)
    rib_h = mm_to_m(PLACEHOLDER_T4_RIB_HEIGHT_MM)
    solid: TopoDS_Solid = BRepPrimAPI_MakeBox(
        gp_Pnt(-length / 2, -width / 2, 0.0), gp_Pnt(length / 2, width / 2, base)
    ).Solid()
    for i in range(PLACEHOLDER_T4_RIBS_ALONG):
        y = -width / 2 + width * (i + 1) / (PLACEHOLDER_T4_RIBS_ALONG + 1)
        rib = BRepPrimAPI_MakeBox(
            gp_Pnt(-length / 2, y - rib_t / 2, base),
            gp_Pnt(length / 2, y + rib_t / 2, base + rib_h),
        ).Solid()
        solid = fuse_solids(solid, rib, "placeholder T4 plate with rib")
    for i in range(PLACEHOLDER_T4_RIBS_ACROSS):
        x = -length / 2 + length * (i + 1) / (PLACEHOLDER_T4_RIBS_ACROSS + 1)
        rib = BRepPrimAPI_MakeBox(
            gp_Pnt(x - rib_t / 2, -width / 2, base),
            gp_Pnt(x + rib_t / 2, width / 2, base + rib_h),
        ).Solid()
        solid = fuse_solids(solid, rib, "placeholder T4 plate with rib")
    return solid


def make_placeholder_solid(name: str) -> TopoDS_Solid:
    """Build the PLACEHOLDER solid ``name`` (one of :data:`PLACEHOLDER_NAMES`).

    Raises:
        ValueError: The name is not one of :data:`PLACEHOLDER_NAMES`.
    """
    if name == "t1":
        return make_t1_placeholder()
    if name == "t4":
        return make_t4_placeholder()
    raise ValueError(f"unknown placeholder part {name!r}; expected one of {PLACEHOLDER_NAMES}")


def t1_placeholder_volume_m3() -> float:
    """Closed-form volume of the T1 placeholder (disc plus hub), from the same constants."""
    disc = math.pi * (mm_to_m(T1_DISC_DIAMETER_MM) / 2.0) ** 2 * mm_to_m(T1_DISC_THICKNESS_MM)
    hub = math.pi * (mm_to_m(T1_HUB_DIAMETER_MM) / 2.0) ** 2 * mm_to_m(PLACEHOLDER_T1_HUB_HEIGHT_MM)
    return disc + hub


def t4_placeholder_volume_m3() -> float:
    """Closed-form volume of the T4 placeholder: plate plus the rib grid.

    The ribs along and across overlap in ``ribs_along * ribs_across`` squares.
    """
    length = mm_to_m(T4_PLATE_LENGTH_MM)
    width = mm_to_m(T4_PLATE_WIDTH_MM)
    rib_t = mm_to_m(PLACEHOLDER_T4_RIB_THICKNESS_MM)
    rib_h = mm_to_m(PLACEHOLDER_T4_RIB_HEIGHT_MM)
    n_along, n_across = PLACEHOLDER_T4_RIBS_ALONG, PLACEHOLDER_T4_RIBS_ACROSS
    plate = length * width * mm_to_m(T4_PLATE_THICKNESS_MM)
    ribs = (n_along * length + n_across * width - n_along * n_across * rib_t) * rib_t * rib_h
    return plate + ribs
