"""The modulus of a casting whose bodies may touch where the surface mesh has a narrow gap.

Two bodies that touch along a curved face, a round neck in its hole for example, seldom have
facets that match. Narrow slits stay open between them, and the surface on both sides of a slit
counts as cooling surface (:mod:`mrfoundry.mesh.surface_attribution`, "Internal surface"). The
cooling area ``A`` is then too large and the modulus ``V/A`` too small, at every voxel spacing.
Measured on a neck of 10, 20 and 35 mm radius in a through hole of a 50 mm plate, its facets
turned by 7 degrees: 7, 12 and 18 % too small. A real gap of the same width gives the same surface
mesh, and there the modulus is right. Nothing in the model tells the two apart.

A STEP import records the error of its tessellation, and gaps no wider than that count as contact in
the modulus (:func:`mrfoundry.geometry.surface_mesh.contact_gap_m`), with a warning of their own.
This module is about the gaps that are left: all of them where no error is recorded, as for an STL
file. There the result stays as it is, and :func:`closed_gap_warning` gives both values: the
modulus, which holds when the gaps are real, and ``V/(A - G)``, which is close to the right one when
the bodies touch there and the slits are narrower than a voxel. ``G`` is the cooling surface in the
gaps between two bodies that the grid closes (:func:`mrfoundry.mesh.shell_gaps.closed_gap_area_m2`,
which says what counts; a slot in one body does not). On the necks above, turned by 3 and 7 degrees,
at voxels of 1.25 to 5 mm, ``A - G`` is within about 0.1 % of the exact area and ``V/(A - G)``
within 0.25 % of the exact modulus. At 7 mm voxels, which do not divide the casting, it is 0.5 % and
0.6 %. Part of that is the facets, whose volume is up to 0.13 % smaller than that of the CAD model.

The second value is no bound. It is too large when some of the gaps are real and some are contacts,
and too small when the slits are wider than a voxel in places, because only gaps that the grid can
close count. A neck of 35 mm radius with 16 facets has slits up to 0.67 mm deep: at 0.22 mm voxels
the two values are 11.1 and 11.8 mm, the exact modulus 13.5 mm. So the warning says that wider parts
still count, and advises to join the bodies. Slits wider than a voxel in most places give no
warning.

Two ways to draw the neck give the right modulus without a warning, measured on the same models:
one body, and a neck that overlaps the casting, because there is no hole for it or because it is
larger than its hole.

The warning is given when ``G/A`` exceeds
:data:`~mrfoundry.mesh.fill_check.UNRESOLVED_SURFACE_TOLERANCE`, the limit for the share of the
cooling area that can be missing in :mod:`mrfoundry.analysis.modulus`.

Bodies that touch nowhere are left to the warning about near bodies
(:mod:`mrfoundry.mesh.near_bodies`): one gap, one warning. It gives the width of the gap and the
same remedy. The turned neck above touches: its facets cross those of the hole.

It concerns the whole casting. The modulus of a feeding zone next to such a gap has the same error,
and no warning of its own.

All quantities are SI. Nothing here is a physical constant.
"""

from __future__ import annotations

from typing import Final

from mrfoundry.analysis.modulus import RegionModulus
from mrfoundry.core.limit_text import percent_above_limit_text
from mrfoundry.core.units import format_significant, m2_to_cm2, m_to_mm
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_TOLERANCE

__all__ = ["MODULUS_CLOSED_GAPS_QUANTITY", "closed_gap_warning"]

MODULUS_CLOSED_GAPS_QUANTITY: Final = "modulus_without_closed_gaps"
"""Quantity of the warning that cooling surface lies in gaps between bodies that the grid closes.
Its value is the modulus without that surface, and the upper end of its range is the modulus of the
result. The share of the surface in the gaps is one minus the ratio of the second to the first."""


def closed_gap_warning(modulus: RegionModulus, gap_area_m2: float) -> RuleWarning | None:
    """The warning that part of the cooling area lies in closed gaps (rule 11), or ``None``.

    Args:
        modulus: The modulus of the whole casting.
        gap_area_m2: The part of its cooling area in closed gaps,
            :func:`mrfoundry.mesh.shell_gaps.closed_gap_area_m2`.
    """
    remaining_m2 = modulus.cooling_area_m2 - gap_area_m2
    # A casting always has surface outside its gaps.
    if modulus.modulus_m is None or remaining_m2 <= 0.0:
        return None
    share = gap_area_m2 / modulus.cooling_area_m2
    if share <= UNRESOLVED_SURFACE_TOLERANCE:
        return None
    joined_m = modulus.volume_m3 / remaining_m2
    given, joined = (format_significant(m_to_mm(m), 4) for m in (modulus.modulus_m, joined_m))
    return RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity=MODULUS_CLOSED_GAPS_QUANTITY,
        value=joined_m,
        valid_range=ValidityRange(min=0.0, max=modulus.modulus_m, unit="m"),
        message=(
            f"{format_significant(m2_to_cm2(gap_area_m2), 3)} cm2 of the cooling area "
            f"({percent_above_limit_text(share, UNRESOLVED_SURFACE_TOLERANCE)}) lies in gaps "
            f"narrower than a voxel between bodies that the voxel grid joins; if the gaps are "
            f"real, the modulus of {given} mm holds, but if the bodies touch there, it is too "
            f"small: without that area it is {joined} mm, where wider parts of the gaps still "
            f"count; join the bodies into one in the CAD program, or draw one of them so that it "
            f"reaches into the other, without a hole for it; a finer voxel spacing does not "
            f"correct this"
        ),
    )
