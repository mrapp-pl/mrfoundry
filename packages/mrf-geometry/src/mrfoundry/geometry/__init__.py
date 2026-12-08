"""Surface meshes of castings: the :class:`SurfaceMesh` type, T0 reference solids and readers.

:class:`SurfaceMesh` is the only surface-mesh type (ADR 0008). Model files are read through
the reader registry of :mod:`mrfoundry.geometry.model_readers`, which callers pass to
``mrfoundry.workflow.import_casting_model``.
"""

from mrfoundry.geometry.surface_mesh import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarning,
    ImportWarningCode,
    SurfaceMesh,
    check_surface_mesh,
)

__all__ = [
    "VOLUME_UNRELIABLE_CODES",
    "ImportWarning",
    "ImportWarningCode",
    "SurfaceMesh",
    "check_surface_mesh",
]
