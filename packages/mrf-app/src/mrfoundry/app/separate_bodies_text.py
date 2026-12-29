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
    from mrfoundry.geometry.separate_bodies import MetalBody

__all__ = ["separate_bodies_line"]

_MAX_LISTED: Final = 4
"""With more bodies the line has only the largest and the smallest volume."""

_DIGITS: Final = 4
"""Significant digits of a volume."""


def separate_bodies_line(mesh: SurfaceMesh, warning_codes: Collection[str]) -> str | None:
    """The line for a model of more than one separate body, or ``None``.

    Bodies that touch or overlap count as one. The shells are those kept with ``mesh``, so they are
    not searched again.

    Args:
        mesh: The casting model.
        warning_codes: The codes of the import warnings about it. They tell which volumes the
            surface does not give.
    """
    from mrfoundry.geometry import ImportWarningCode
    from mrfoundry.geometry.separate_bodies import metal_bodies
    from mrfoundry.geometry.shells import count_shells

    # The shells are known, so most models end here at once.
    if count_shells(mesh) < 2 or not mesh.is_watertight:
        return None
    bodies = metal_bodies(mesh)
    if not bodies:
        return None
    start = f"separate bodies: {len(bodies)}"
    if ImportWarningCode.SELF_CROSSING in warning_codes:
        return f"{start}, volumes not available (see the warnings)"
    overlapping = ImportWarningCode.OVERLAPPING_SHELLS in warning_codes
    listed = sorted((_volume(body, overlapping) for body in bodies), reverse=True)
    texts = [
        f"{'at most ' if at_most else ''}{format_significant(m3_to_cm3(volume_m3), _DIGITS)} cm3"
        for volume_m3, at_most in listed
    ]
    if len(texts) > _MAX_LISTED:
        return f"{start}, the largest of {texts[0]} and the smallest of {texts[-1]}"
    return f"{start}, of {', '.join(texts[:-1])} and {texts[-1]}"


def _volume(body: MetalBody, overlapping: bool) -> tuple[float, bool]:
    """The volume of ``body`` and whether it is only an upper limit."""
    if overlapping and body.shell_count > 1:
        return body.max_volume_m3, True
    return body.volume_m3, False
