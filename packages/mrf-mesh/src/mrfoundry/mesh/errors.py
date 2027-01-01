"""Errors of the mesh generation that a user can act on.

All are ``ValueError`` subclasses, so callers that catch ``ValueError`` keep working; the
desktop app tells them apart to show a translated, actionable message.
"""

from __future__ import annotations

__all__ = ["CellLimitError", "NegativeMaterialError", "OpenSurfaceError"]


class OpenSurfaceError(ValueError):
    """The surface mesh does not enclose a volume, so it cannot be voxelized."""


class CellLimitError(ValueError):
    """The voxel grid the analysis needs does not fit within the cell limit."""


class NegativeMaterialError(ValueError):
    """Parts of the surface mesh take away more material than there is.

    Every void takes its volume away once, so the overlap of two voids is taken away twice. The same
    happens in a void that runs through itself and in a part of a body that is turned inside out. A
    whole body that is turned inside out is taken for a void of another one when at least half of
    its test points lie in it (:mod:`mrfoundry.geometry.shells`).
    """

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            message
            or "parts of the model take away more material than there is on this voxel grid: voids "
            "overlap, a void reaches out of its body, a part runs through itself, or a body is "
            "turned inside out and counts as a void; in CAD, join voids that overlap into one, "
            "keep every void inside its body, repair parts that run through themselves and turn "
            "bodies that are inside out, then import the model again"
        )
