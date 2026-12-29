"""The line of ``mrf import``, ``mrf info`` and ``mrf analyze`` about separate bodies (issue #3043).

A fragment that was forgotten beside the casting sets the voxel grid of the whole analysis. The line
is a number and not a warning, because several castings in one file are allowed.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import TYPE_CHECKING, Final

from mrfoundry.core.units import format_significant, m3_to_cm3

if TYPE_CHECKING:
    from mrfoundry.geometry import SurfaceMesh

__all__ = ["separate_bodies_line"]

_MAX_LISTED: Final = 4
"""With more bodies the line has only the largest and the smallest volume."""

_DIGITS: Final = 4
"""Significant digits of a volume."""


def separate_bodies_line(mesh: SurfaceMesh, warning_codes: Collection[str]) -> str | None:
    """The line for a model of more than one separate body, or ``None``.

    Bodies that touch or overlap count as one, also where the tessellation of a STEP file left a gap
    between them (:func:`~mrfoundry.geometry.surface_mesh.contact_gap_m`). The shells are those
    kept with ``mesh``, so they are not searched again.

    Args:
        mesh: The casting model.
        warning_codes: The codes of the import warnings about it. They tell which volumes the
            surface does not give.
    """
    from mrfoundry.geometry import ImportWarningCode
    from mrfoundry.geometry.separate_bodies import metal_bodies
    from mrfoundry.geometry.shells import count_shells, find_shells, overlapping_shells
    from mrfoundry.geometry.surface_mesh import contact_gap_m

    # The shells are known, so most models end here at once.
    if count_shells(mesh) < 2 or not mesh.is_watertight:
        return None
    # The import has searched the overlaps and kept them with the shells.
    overlap = ImportWarningCode.OVERLAPPING_SHELLS in warning_codes
    bodies = metal_bodies(
        mesh,
        overlapping=overlapping_shells(mesh, find_shells(mesh)) if overlap else (),
        contact_gap_m=contact_gap_m(mesh),
    )
    if not bodies:
        return None
    start = f"separate bodies: {len(bodies)}"
    if ImportWarningCode.SELF_CROSSING in warning_codes:
        return f"{start}, volumes not available (see the warnings)"
    listed = sorted(
        ((b.max_volume_m3, True) if b.overlaps else (b.volume_m3, False) for b in bodies),
        reverse=True,
    )
    if len(listed) > _MAX_LISTED:
        # A limit does not tell which body is the largest. As limits, both numbers are right.
        at_most = any(limit for _, limit in listed)
        largest, smallest = (_text(listed[k][0], at_most) for k in (0, -1))
        return f"{start}, the largest of {largest} and the smallest of {smallest}"
    texts = [_text(volume_m3, at_most) for volume_m3, at_most in listed]
    return f"{start}, of {', '.join(texts[:-1])} and {texts[-1]}"


def _text(volume_m3: float, at_most: bool) -> str:
    return f"{'at most ' if at_most else ''}{format_significant(m3_to_cm3(volume_m3), _DIGITS)} cm3"
