"""CAD solids and STEP export built on OCP (OpenCASCADE).

This is the only mrFOUNDRY package that imports OCP. Shapes are in meters; STEP files
are in millimeters and are converted in :mod:`mrfoundry.cad.step_io`.
:class:`StepReader` reads STEP files into ``mrfoundry.geometry.SurfaceMesh``; the
composition root in ``mrf-app`` registers it in the reader registry (ADR 0008).
"""

from mrfoundry.cad.solids import (
    ShapeSignature,
    Vector3,
    area_m2,
    fuse_solids,
    fuse_with_casting,
    is_valid,
    make_box_with_cylinder,
    make_cylindrical_riser,
    shape_signature,
    volume_m3,
)
from mrfoundry.cad.step_io import (
    InvalidShapeError,
    StepError,
    StepLengthUnit,
    StepSchema,
    read_step,
    read_step_with_unit,
    write_step,
)
from mrfoundry.cad.step_reader import StepReader, register_step_reader
from mrfoundry.cad.t0_solids import T0_SOLID_NAMES, make_t0_solid
from mrfoundry.cad.tessellation import Tessellation, TessellationError, tessellate

__all__ = [
    "T0_SOLID_NAMES",
    "InvalidShapeError",
    "ShapeSignature",
    "StepError",
    "StepLengthUnit",
    "StepReader",
    "StepSchema",
    "Tessellation",
    "TessellationError",
    "Vector3",
    "area_m2",
    "fuse_solids",
    "fuse_with_casting",
    "is_valid",
    "make_box_with_cylinder",
    "make_cylindrical_riser",
    "make_t0_solid",
    "read_step",
    "read_step_with_unit",
    "register_step_reader",
    "shape_signature",
    "tessellate",
    "volume_m3",
    "write_step",
]
