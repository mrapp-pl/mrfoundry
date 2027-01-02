"""CAD solids and STEP export built on OCP (OpenCASCADE).

This is the only mrFOUNDRY package that imports OCP. Shapes are in meters; STEP files
are in millimeters and are converted in :mod:`mrfoundry.cad.step_io`.
:class:`StepReader` reads STEP files into ``mrfoundry.geometry.SurfaceMesh``; the
composition root in ``mrf-app`` registers it in the reader registry (ADR 0008).
:mod:`mrfoundry.cad.project_solids` stores STEP solids in the ``cad/`` folder of a
``.mrcast`` project and reads them back. :func:`build_risers` and
:func:`riser_solids_from_specs` turn ``mrfoundry.core.risers.RiserSpec`` into riser solids.
:mod:`mrfoundry.cad.gating_parts` builds the parts of a gating system as solids, and
:mod:`mrfoundry.cad.chills` the chills.
"""

from mrfoundry.cad.chills import (
    BlockChillGeometry,
    ChillGeometry,
    CylinderChillGeometry,
    chill_solids,
    solid_distance_m,
)
from mrfoundry.cad.gating_parts import (
    FilterGeometry,
    GatingPartGeometry,
    IngateGeometry,
    RunnerGeometry,
    SprueGeometry,
    gating_contacts,
    gating_solids,
)
from mrfoundry.cad.project_solids import (
    STEP_SUFFIXES,
    NotClosedSolidError,
    add_cad_solid,
    casting_model_to_cad,
    read_cad_solid,
    shape_from_step_bytes,
    shape_to_step_bytes,
)
from mrfoundry.cad.risers import build_risers, riser_solids_from_specs
from mrfoundry.cad.solids import (
    ShapeSignature,
    Vector3,
    area_m2,
    compound_of,
    fuse_solids,
    fuse_with_casting,
    is_closed_solid,
    is_valid,
    make_box_with_cylinder,
    make_cylindrical_riser,
    shape_signature,
    volume_m3,
)
from mrfoundry.cad.step_io import (
    STEP_READ_TIMEOUT_S,
    STEP_VERIFY_RTOL,
    InvalidShapeError,
    StepError,
    StepLengthUnit,
    StepReadCrashError,
    StepReadTimeoutError,
    StepSchema,
    StepVerificationError,
    read_step,
    read_step_with_unit,
    verify_step_file,
    write_step,
)
from mrfoundry.cad.step_read_process import close_idle_step_readers
from mrfoundry.cad.step_reader import StepReader, register_step_reader
from mrfoundry.cad.t0_solids import T0_SOLID_NAMES, make_t0_solid
from mrfoundry.cad.tessellation import (
    Tessellation,
    TessellationError,
    UntriangulatedFaceError,
    tessellate,
)

__all__ = [
    "STEP_READ_TIMEOUT_S",
    "STEP_SUFFIXES",
    "STEP_VERIFY_RTOL",
    "T0_SOLID_NAMES",
    "BlockChillGeometry",
    "ChillGeometry",
    "CylinderChillGeometry",
    "FilterGeometry",
    "GatingPartGeometry",
    "IngateGeometry",
    "InvalidShapeError",
    "NotClosedSolidError",
    "RunnerGeometry",
    "ShapeSignature",
    "SprueGeometry",
    "StepError",
    "StepLengthUnit",
    "StepReadCrashError",
    "StepReadTimeoutError",
    "StepReader",
    "StepSchema",
    "StepVerificationError",
    "Tessellation",
    "TessellationError",
    "UntriangulatedFaceError",
    "Vector3",
    "add_cad_solid",
    "area_m2",
    "build_risers",
    "casting_model_to_cad",
    "chill_solids",
    "close_idle_step_readers",
    "compound_of",
    "fuse_solids",
    "fuse_with_casting",
    "gating_contacts",
    "gating_solids",
    "is_closed_solid",
    "is_valid",
    "make_box_with_cylinder",
    "make_cylindrical_riser",
    "make_t0_solid",
    "read_cad_solid",
    "read_step",
    "read_step_with_unit",
    "register_step_reader",
    "riser_solids_from_specs",
    "shape_from_step_bytes",
    "shape_signature",
    "shape_to_step_bytes",
    "solid_distance_m",
    "tessellate",
    "verify_step_file",
    "volume_m3",
    "write_step",
]
