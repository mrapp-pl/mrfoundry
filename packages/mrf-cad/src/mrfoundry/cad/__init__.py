"""CAD solids and STEP export built on OCP (OpenCASCADE).

This is the only mrFOUNDRY package that imports OCP. Shapes are in meters; STEP files
are in millimeters and are converted in :mod:`mrfoundry.cad.step_io`.
"""

from mrfoundry.cad.solids import (
    Vector3,
    area_m2,
    fuse_with_casting,
    is_valid,
    make_box_with_cylinder,
    make_cylindrical_riser,
    volume_m3,
)
from mrfoundry.cad.step_io import StepError, StepSchema, read_step, write_step

__all__ = [
    "StepError",
    "StepSchema",
    "Vector3",
    "area_m2",
    "fuse_with_casting",
    "is_valid",
    "make_box_with_cylinder",
    "make_cylindrical_riser",
    "read_step",
    "volume_m3",
    "write_step",
]
