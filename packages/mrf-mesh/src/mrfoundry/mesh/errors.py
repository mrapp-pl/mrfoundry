"""Errors of the mesh generation that a user can act on.

Both are ``ValueError`` subclasses, so callers that catch ``ValueError`` keep working; the
desktop app tells them apart to show a translated, actionable message.
"""

from __future__ import annotations

__all__ = ["CellLimitError", "OpenSurfaceError"]


class OpenSurfaceError(ValueError):
    """The surface mesh does not enclose a volume, so it cannot be voxelized."""


class CellLimitError(ValueError):
    """The voxel grid the analysis needs does not fit within the cell limit."""
