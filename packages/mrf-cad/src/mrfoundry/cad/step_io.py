"""STEP import and export.

Shapes inside mrFOUNDRY are in meters (SI, AGENTS.md rule 1). STEP files are written in
millimeters, the unit CAD programs expect. The conversion happens only here, at the
import/export boundary:

- :func:`read_step` tells the OCCT reader to return the shape in meters, whatever length
  unit the file declares. :func:`read_step_with_unit` also reports that unit.
- :func:`write_step` tells the OCCT writer that the shape is in meters and that the file
  must be written in millimeters.

OCCT reads a STEP file in a separate process with a time limit (:data:`STEP_READ_TIMEOUT_S`):
on some damaged files OCCT's parser hangs or crashes the process (#830), and neither must
take the caller down.
"""

from __future__ import annotations

import contextlib
import datetime
import errno
import io
import math
import multiprocessing
import numbers
import os
import pickle
import re
import signal
import stat
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from multiprocessing.connection import Connection, wait
from pathlib import Path
from typing import Literal

from OCP.APIHeaderSection import APIHeaderSection_MakeHeader
from OCP.BinTools import BinTools
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepGProp import BRepGProp
from OCP.collections import HArray1_StepBasic_NamedUnit
from OCP.gp import gp_Pnt, gp_Trsf
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.Message import Message, Message_Printer
from OCP.StepBasic import (
    StepBasic_ProductDefinition,
    StepBasic_SiPrefix,
    StepBasic_SiUnitAndLengthUnit,
    StepBasic_SiUnitAndPlaneAngleUnit,
    StepBasic_SiUnitAndSolidAngleUnit,
    StepBasic_SiUnitName,
)
from OCP.STEPConstruct import STEPConstruct_UnitContext
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.StepData import StepData_StepModel, StepData_UndefinedEntity
from OCP.StepGeom import (
    StepGeom_Axis2Placement3d,
    StepGeom_CartesianPoint,
    StepGeom_CartesianTransformationOperator3d,
    StepGeom_Direction,
    StepGeom_GeometricRepresentationContext,
    StepGeom_GeometricRepresentationContextAndGlobalUnitAssignedContext,
    StepGeom_GeometricRepresentationContextAndParametricRepresentationContext,
    StepGeom_GeometricRepresentationItem,
    StepGeom_GeomRepContextAndGlobUnitAssCtxAndGlobUncertaintyAssCtx,
    StepGeom_Placement,
)
from OCP.StepRepr import (
    StepRepr_DefinitionalRepresentation,
    StepRepr_ItemDefinedTransformation,
    StepRepr_MappedItem,
    StepRepr_NextAssemblyUsageOccurrence,
    StepRepr_Representation,
    StepRepr_RepresentationContext,
    StepRepr_RepresentationMap,
    StepRepr_RepresentationRelationship,
    StepRepr_RepresentationRelationshipWithTransformation,
    StepRepr_ShapeRepresentationRelationship,
    StepRepr_ShapeRepresentationRelationshipWithTransformation,
)
from OCP.StepShape import (
    StepShape_Block,
    StepShape_BooleanResult,
    StepShape_ConnectedFaceSet,
    StepShape_ContextDependentShapeRepresentation,
    StepShape_Edge,
    StepShape_Face,
    StepShape_FaceBasedSurfaceModel,
    StepShape_HalfSpaceSolid,
    StepShape_ManifoldSolidBrep,
    StepShape_OrientedEdge,
    StepShape_RightAngularWedge,
    StepShape_RightCircularCone,
    StepShape_RightCircularCylinder,
    StepShape_ShapeDefinitionRepresentation,
    StepShape_ShapeRepresentation,
    StepShape_ShellBasedSurfaceModel,
    StepShape_SolidModel,
    StepShape_Sphere,
    StepShape_TopologicalRepresentationItem,
    StepShape_Torus,
    StepShape_VertexPoint,
)
from OCP.TCollection import TCollection_HAsciiString
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad.solids import ShapeSignature, area_m2, is_valid, shape_signature, volume_m3
from mrfoundry.core.tempfiles import create_temp_file
from mrfoundry.core.units import (
    LENGTH_UNITS,
    format_significant,
    length_unit_scale_to_m,
    m_to_mm,
    mm_to_m,
)
from mrfoundry.project.archive import existing_regular_file, keep_owner_and_mode

__all__ = [
    "STEP_READ_TIMEOUT_S",
    "STEP_VERIFY_RTOL",
    "InvalidShapeError",
    "StepError",
    "StepLengthUnit",
    "StepReadCrashError",
    "StepReadTimeoutError",
    "StepSchema",
    "StepVerificationError",
    "read_step",
    "read_step_with_unit",
    "verify_step_file",
    "write_step",
]

StepSchema = Literal["AP214", "AP242"]
"""STEP application protocols supported by :func:`write_step`."""

# Values of the OCCT ``write.step.schema`` parameter for each supported protocol. AP242 is
# written as ``AP242DIS``, the Draft International Standard version of AP242 (OCCT user
# guide, "Setting the translation parameters", ``write.step.schema``). The FILE_SCHEMA
# header of the file does not contain the token ``AP242DIS``; see :func:`write_step`.
_OCCT_SCHEMA: dict[str, str] = {
    "AP214": "AP214IS",
    "AP242": "AP242DIS",
}

STEP_DEFAULT_TIMESTAMP = "1970-01-01T00:00:00"
"""FILE_NAME time stamp written by :func:`write_step` unless the caller passes another."""

# STEP Part 21 time stamp: ISO 8601 date and time, no time zone (ISO 10303-21, FILE_NAME).
_TIMESTAMP_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")

# OCCT expresses the length unit of a shape as the size of that unit in millimeters; the
# shapes inside mrFOUNDRY are in meters, so their unit is one meter in millimeters.
_SHAPE_UNIT_MM = m_to_mm(1.0)
_FILE_LENGTH_UNIT = "MM"
# Relative tolerance for recognizing a declared unit as one of the known length units.
_UNIT_MATCH_RTOL = 1e-9

# Relative tolerance for the scale of a transformation operator to count as 1 (no scaling). The
# scale is a plain real in the file; the tolerance only absorbs a scale written with rounding
# (for example ``0.9999999999``), the same relative tolerance as :data:`_UNIT_MATCH_RTOL`.
_OPERATOR_SCALE_RTOL = 1e-9

# The default axes of a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` whose axis is omitted (ISO
# 10303-42, ``base_axis``): x, y and z of the frame of the operator.
_DEFAULT_OPERATOR_AXES = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

# The OCCT classes of a geometric context that assigns units: with an uncertainty block
# (``GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT``, as OCCT itself writes) and without one.
type _UnitContext = (
    StepGeom_GeomRepContextAndGlobUnitAssCtxAndGlobUncertaintyAssCtx
    | StepGeom_GeometricRepresentationContextAndGlobalUnitAssignedContext
)
_UNIT_CONTEXT_TYPES = (
    StepGeom_GeomRepContextAndGlobUnitAssCtxAndGlobUncertaintyAssCtx,
    StepGeom_GeometricRepresentationContextAndGlobalUnitAssignedContext,
)

# The OCCT classes of a geometric context, which states the dimension of its coordinate space.
_GEOMETRIC_CONTEXT_TYPES = (
    *_UNIT_CONTEXT_TYPES,
    StepGeom_GeometricRepresentationContext,
    StepGeom_GeometricRepresentationContextAndParametricRepresentationContext,
)

# The OCCT classes of the items of a representation that hold solids or faces, which are 3D
# whatever the context says.
_SOLID_ITEM_TYPES = (
    StepShape_SolidModel,
    StepShape_ShellBasedSurfaceModel,
    StepShape_FaceBasedSurfaceModel,
    StepShape_TopologicalRepresentationItem,
)

# The OCCT classes of the entities a shape is built from: points, curves, surfaces and solids
# (``GEOMETRIC_REPRESENTATION_ITEM``), vertices, edges, loops, faces and shells
# (``TOPOLOGICAL_REPRESENTATION_ITEM``), and the ``DEFINITIONAL_REPRESENTATION`` of a pcurve.
# A syntactic fail of one of them rejects the file before OCCT reads it; see
# :func:`_reject_damaged_files`. Shape representations are not in this list: OCCT records a
# fail for a context without a length unit, which the reader handles (undeclared unit).
_SHAPE_ITEM_TYPES = (
    StepGeom_GeometricRepresentationItem,
    StepShape_TopologicalRepresentationItem,
    StepRepr_DefinitionalRepresentation,
)

# The OCCT classes of the entities that hold the faces of a B-rep: solids, surface models,
# shells and the faces themselves. A message of the transfer about one of them can mean that
# faces are missing from the shape; see :func:`_transfer_losses`. Geometric sets and
# tessellated items are not in this list.
_FACE_HOLDER_TYPES = (
    StepShape_SolidModel,
    StepShape_ShellBasedSurfaceModel,
    StepShape_FaceBasedSurfaceModel,
    StepShape_ConnectedFaceSet,
    StepShape_Face,
)

# What OCCT writes when it leaves a part out of the shape, for example "a Face from Shell not
# mapped to TopoDS" or "OuterShell from ManifoldSolidBrep not mapped to TopoDS".
_NOT_MAPPED = "not mapped"

# The OCCT classes of the items of a representation that stand for a solid body. OCCT 8.0
# translates only ``MANIFOLD_SOLID_BREP`` and its subtypes ``FACETED_BREP`` and
# ``BREP_WITH_VOIDS``. It leaves the others out without a message: swept solids, ``CSG_SOLID``,
# ``SOLID_REPLICA``, half spaces, Boolean results and the CSG primitives (#2267).
_SOLID_TYPES = (
    StepShape_SolidModel,
    StepShape_HalfSpaceSolid,
    StepShape_BooleanResult,
    StepShape_Block,
    StepShape_RightAngularWedge,
    StepShape_RightCircularCone,
    StepShape_RightCircularCylinder,
    StepShape_Sphere,
    StepShape_Torus,
)

# The STEP names of the entities that stand for a solid body, for an entity OCCT does not
# resolve: a type it has no class for, or a complex entity of an unregistered combination.
# A complex B-rep solid is in the list, because OCCT does not translate it in that form.
# These are ``solid_model`` and ``half_space_solid`` with their subtypes, ``boolean_result``
# and the CSG primitives in the AP242 schema (ISO 10303-242,
# ``ap242_managed_model_based_3d_engineering_mim_lf``), without the 2D ones.
_SOLID_NAMES = frozenset(
    {
        "BLOCK",
        "BOOLEAN_RESULT",
        "BOXED_HALF_SPACE",
        "BREP_WITH_VOIDS",
        "COMPLEX_SHELLED_SOLID",
        "CONVEX_HEXAHEDRON",
        "CSG_SOLID",
        "CYCLIDE_SEGMENT_SOLID",
        "DOUBLE_OFFSET_SHELLED_SOLID",
        "ECCENTRIC_CONE",
        "EDGE_BLENDED_SOLID",
        "ELLIPSOID",
        "EXTRUDED_AREA_SOLID",
        "EXTRUDED_FACE_SOLID",
        "EXTRUDED_FACE_SOLID_WITH_DRAFT_ANGLE",
        "EXTRUDED_FACE_SOLID_WITH_MULTIPLE_DRAFT_ANGLES",
        "EXTRUDED_FACE_SOLID_WITH_TRIM_CONDITIONS",
        "FACETED_BREP",
        "FACETED_PRIMITIVE",
        "HALF_SPACE_SOLID",
        "MANIFOLD_SOLID_BREP",
        "MODIFIED_SOLID",
        "MODIFIED_SOLID_WITH_PLACED_CONFIGURATION",
        "RECTANGULAR_PYRAMID",
        "REVOLVED_AREA_SOLID",
        "REVOLVED_FACE_SOLID",
        "REVOLVED_FACE_SOLID_WITH_TRIM_CONDITIONS",
        "RIGHT_ANGULAR_WEDGE",
        "RIGHT_CIRCULAR_CONE",
        "RIGHT_CIRCULAR_CYLINDER",
        "RULED_SURFACE_SWEPT_AREA_SOLID",
        "SCULPTURED_SOLID",
        "SHELLED_SOLID",
        "SOLID_MODEL",
        "SOLID_REPLICA",
        "SOLID_WITH_ANGLE_BASED_CHAMFER",
        "SOLID_WITH_CHAMFERED_EDGES",
        "SOLID_WITH_CIRCULAR_PATTERN",
        "SOLID_WITH_CIRCULAR_POCKET",
        "SOLID_WITH_CIRCULAR_PROTRUSION",
        "SOLID_WITH_CONICAL_BOTTOM_ROUND_HOLE",
        "SOLID_WITH_CONSTANT_RADIUS_EDGE_BLEND",
        "SOLID_WITH_CURVED_SLOT",
        "SOLID_WITH_DEPRESSION",
        "SOLID_WITH_DOUBLE_OFFSET_CHAMFER",
        "SOLID_WITH_FLAT_BOTTOM_ROUND_HOLE",
        "SOLID_WITH_GENERAL_POCKET",
        "SOLID_WITH_GENERAL_PROTRUSION",
        "SOLID_WITH_GROOVE",
        "SOLID_WITH_HOLE",
        "SOLID_WITH_INCOMPLETE_CIRCULAR_PATTERN",
        "SOLID_WITH_INCOMPLETE_RECTANGULAR_PATTERN",
        "SOLID_WITH_POCKET",
        "SOLID_WITH_PROTRUSION",
        "SOLID_WITH_RECTANGULAR_PATTERN",
        "SOLID_WITH_RECTANGULAR_POCKET",
        "SOLID_WITH_RECTANGULAR_PROTRUSION",
        "SOLID_WITH_SHAPE_ELEMENT_PATTERN",
        "SOLID_WITH_SINGLE_OFFSET_CHAMFER",
        "SOLID_WITH_SLOT",
        "SOLID_WITH_SPHERICAL_BOTTOM_ROUND_HOLE",
        "SOLID_WITH_STEPPED_ROUND_HOLE",
        "SOLID_WITH_STEPPED_ROUND_HOLE_AND_CONICAL_TRANSITIONS",
        "SOLID_WITH_STRAIGHT_SLOT",
        "SOLID_WITH_TEE_SECTION_SLOT",
        "SOLID_WITH_THROUGH_DEPRESSION",
        "SOLID_WITH_TRAPEZOIDAL_SECTION_SLOT",
        "SOLID_WITH_VARIABLE_RADIUS_EDGE_BLEND",
        "SPHERE",
        "SURFACE_CURVE_SWEPT_AREA_SOLID",
        "SWEPT_AREA_SOLID",
        "SWEPT_DISK_SOLID",
        "SWEPT_FACE_SOLID",
        "TETRAHEDRON",
        "THICKENED_FACE_SOLID",
        "TORUS",
        "TRACK_BLENDED_SOLID",
        "TRACK_BLENDED_SOLID_WITH_END_CONDITIONS",
    }
)

# The STEP names of representations that hold no part of a product, even when a
# ``SHAPE_REPRESENTATION_RELATIONSHIP`` ties them to its shape: drawings and construction geometry.
_AUXILIARY_REPRESENTATIONS = frozenset({"DRAUGHTING_MODEL", "CONSTRUCTIVE_GEOMETRY_REPRESENTATION"})

# The entities OCCT follows when it builds a shape: those above, every representation, and the
# mapped items and representation maps that place one representation in another. A reference
# cycle through one of them rejects the file.
_SHAPE_GRAPH_TYPES = (
    *_SHAPE_ITEM_TYPES,
    StepRepr_Representation,
    StepRepr_MappedItem,
    StepRepr_RepresentationMap,
)

# A syntactic fail OCCT records for an entity name written as ``$`` (or another non-string)
# instead of a quoted string. The parser reads the name as an empty string and the geometry
# is complete, so such a fail does not reject the file (#705).
_NAME_NOT_A_STRING = re.compile(r"\((?:[a-z_]+\.)?name\) not a quoted String")

# Status of ``IFSelect_WorkLibrary::ReadFile`` for a file that was read ("0 is for
# Execution OK" in the OCCT documentation of the method).
_WORK_LIBRARY_READ_OK = 0

# Most file systems limit one name to 255 bytes (ext4, APFS, XFS) or 255 UTF-16 units (NTFS);
# a name never has fewer UTF-8 bytes than UTF-16 units, so 255 UTF-8 bytes fits both.
_MAX_NAME_BYTES = 255
_TEMP_RANDOM_BYTES = 16  # ``create_temp_file`` puts 16 hex digits between prefix and suffix
_PRIVATE_MODE = 0o600  # of the temporary file while it replaces an existing file
_TEMP_SUFFIX = ".tmp"


def _temp_prefix(target_name: str) -> str:
    """Return the prefix of the temporary file for ``target_name``, cut to fit one name.

    The temporary name is ``"." + name + "." + 16 hex digits + ".tmp"``, 22 bytes longer
    than ``target_name``, so a target name near the limit would make it too long (#893).
    The copied name is cut at whole characters until the full temporary name is at most
    255 bytes in the file-system encoding; the random part and the suffix stay.
    """
    budget = _MAX_NAME_BYTES - _TEMP_RANDOM_BYTES - len(_TEMP_SUFFIX) - len("..")
    name = target_name
    while len(os.fsencode(name)) > budget:
        name = name[:-1]
    return f".{name}."


class StepError(RuntimeError):
    """A STEP file could not be read or written."""


class InvalidShapeError(StepError):
    """The shape failed OCCT's validity check and was not exported."""


class StepVerificationError(StepError):
    """The STEP file just written, read back, differs from the shape that was written."""


class StepReadTimeoutError(StepError):
    """OCCT did not finish reading a STEP file within the time limit; the read was stopped."""


class StepReadCrashError(StepError):
    """The process that reads a STEP file with OCCT stopped (crashed) before it answered."""


STEP_READ_TIMEOUT_S = 300.0
"""Default time limit, in seconds, of :func:`read_step` and :func:`read_step_with_unit`.

On some damaged files OCCT's STEP parser never returns (#830: a box file mutated by the fuzz
of ``test_step_fuzz.py`` hung in about half of the processes that read it). The file is
therefore read in a separate process, which is stopped once this limit has passed; the
caller gets a :class:`StepReadTimeoutError` instead of a frozen program. A software setting,
not a physical constant: the limit only has to be far above the time a real file needs. The
test fixtures take about 10 ms; large assemblies can take minutes, so the default is
generous, and a caller can pass its own ``timeout_s``. The limit includes starting the
reader process (seconds, see :func:`read_step_with_unit`)."""

# Readers kept running between reads. Starting one costs seconds (a new Python process that
# imports OCP), so one stays ready; concurrent reads start more, which stop after their read.
_MAX_IDLE_STEP_READERS = 1

# Seconds to wait for a reader that closed its end of the pipe to exit, so its exit code can
# be reported; a process that closed the pipe is already exiting.
_STEP_READER_EXIT_WAIT_S = 5.0

# The longest single wait for a reader's answer, in seconds. A platform limit, not a physical
# constant: ``multiprocessing.connection.wait`` passes its timeout in whole milliseconds to
# ``poll`` (a C ``int``) on POSIX and to ``WaitForMultipleObjects`` (a 32-bit ``DWORD``) on
# Windows, and raises ``OverflowError`` beyond that (#1199). This is the largest whole number of
# seconds whose milliseconds fit a signed 32-bit integer (about 24.8 days); a longer time limit
# is waited for in several waits of at most this length.
_MAX_SINGLE_WAIT_S = float((2**31 - 1) // 1000)


STEP_VERIFY_RTOL = 1e-6
"""Relative tolerance of the read-back check of :func:`write_step` (``verify=True``) for volume
and area. B-rep volumes and areas are numerical integrals in OCCT. This is the repository's
existing bound for them: ``PROPERTY_RTOL`` in ``mrf-cad/tests/test_t0_solids.py`` and
``ROUND_TRIP_RTOL`` in ``mrf-cad/tests/test_step_roundtrip.py`` (measured round-trip change
there: at most 5e-14 relative). A numerical tolerance, not a physical constant.

The same value is used for position and orientation, scaled to the size of the shape: the
center of mass may differ by ``STEP_VERIFY_RTOL`` times the diagonal of the bounding box, and
each entry of the inertia matrix (about the center of mass) by ``STEP_VERIFY_RTOL`` times
volume times diagonal squared. The box is that of the faces: an edge outside any face, such as
an infinite construction line, does not count. The repository has no separate bound for these
quantities.

A shape without solids whose volume is at most ``STEP_VERIFY_RTOL`` times area times diagonal
(for example a flat open shell) counts as a shape without volume: its volume in OCCT is zero or
rounding noise. Its center of mass and inertia matrix are those of its surface, the inertia
tolerance uses the area instead of the volume, and the volume read back must be within that same
bound of the volume written."""


# Guards the detached printers of the default OCCT messenger, which is process-wide. The
# printers are detached when the first silenced block starts and attached again when the
# last one ends, so a block in one thread does not bring them back while another runs.
_SILENCE_LOCK = threading.Lock()
_silence_depth = 0
_detached_printers: list[Message_Printer] = []


@contextlib.contextmanager
def _occt_messages_silenced() -> Iterator[None]:
    """Keep OCCT's messages off stdout while the block runs.

    The default OCCT messenger (``Message::DefaultMessenger``) has a stream printer that
    writes to the C++ standard output with its own ANSI colors and the path of the file; the
    CLI would print it in the middle of its own output. Lowering the printers' trace level
    is not enough: the STEP file parser reports a syntax error, for example in an empty or
    truncated file, with the highest gravity ``Message_Fail``, which a printer prints at any
    trace level. The printers are therefore detached from the messenger
    (``Message_Messenger::RemovePrinter``) while the block runs and attached again in their
    original order afterwards. The messenger is process-wide, so OCCT messages from other
    threads are dropped too while a block runs; nothing else in mrFOUNDRY prints through
    it. Errors are reported by the return statuses of the reader and
    writer, which this module checks.
    """
    global _silence_depth
    messenger = Message.DefaultMessenger_s()
    with _SILENCE_LOCK:
        if _silence_depth == 0:
            _detached_printers[:] = list(messenger.Printers())
            for printer in _detached_printers:
                messenger.RemovePrinter(printer)
        _silence_depth += 1
    try:
        yield
    finally:
        with _SILENCE_LOCK:
            _silence_depth -= 1
            if _silence_depth == 0:
                for printer in _detached_printers:
                    messenger.AddPrinter(printer)
                _detached_printers.clear()


_BS = "\\"  # one backslash, the Part 21 escape character


def _part21_ascii(text: str) -> str:
    r"""Encode ``text`` as ASCII with the ISO 10303-21 escapes for other characters.

    Part 21 strings are ASCII; a character outside it is written as ``\X2\`` plus four
    hex digits (UTF-16 code unit) per character plus ``\X0\``, or ``\X4\`` plus eight hex
    digits (ISO 10646 code point) for characters above U+FFFF. OCCT writes such escapes
    through unchanged and decodes them when it reads the header (checked with OCCT 8.0).
    Backslashes and apostrophes in ``text`` are escaped by OCCT itself. A lone surrogate
    (a byte of a file name that is not valid UTF-8) is no ISO 10646 character; it is written
    as U+FFFD, the replacement character.
    """
    out: list[str] = []
    for char in text:
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            code = 0xFFFD
        if code < 0x80:
            out.append(char)
        elif code <= 0xFFFF:
            out.append(f"{_BS}X2{_BS}{code:04X}{_BS}X0{_BS}")
        else:
            out.append(f"{_BS}X4{_BS}{code:08X}{_BS}X0{_BS}")
    return "".join(out)


# The OCCT writer is configured through process-wide parameters; one writer at a time.
_WRITER_LOCK = threading.Lock()


@dataclass(frozen=True)
class StepLengthUnit:
    """The length unit declared in a STEP file.

    Attributes:
        name: ``"mm"``, ``"cm"``, ``"m"`` or ``"in"`` when the unit is one of those,
            otherwise the lower-case name from the file, e.g. ``"foot"``.
        scale_to_m: Length of one file unit in meters.
        declared: ``False`` when no context used by a shape representation declares a
            usable length unit. The coordinates are then taken in an assumed unit:
            millimeters, or the ``assumed_unit`` given to :func:`read_step_with_unit`;
            ``name`` and ``scale_to_m`` describe that assumed unit.
        consistent: ``False`` when representations in the file declare different units.
            OCCT converts each representation with its own unit; ``name`` and
            ``scale_to_m`` describe the first one.
        partly_declared: ``True`` when some shape representations reference a context
            with a usable length unit and others reference one without. ``name`` and
            ``scale_to_m`` describe the declared unit. :func:`_assign_missing_units` says in
            which unit the others are read.
        partly_in_meters: ``True`` when the numbers of a shape without a length unit were
            taken as meters, so a part drawn in millimeters comes out 1000 times too large.
            Only for a partly declared file. ``False`` when the representations without a
            unit only place other shapes, or are placed by one with a unit.
    """

    name: str
    scale_to_m: float
    declared: bool = True
    consistent: bool = True
    partly_declared: bool = False
    partly_in_meters: bool = False


def read_step(path: str | Path, *, timeout_s: float = STEP_READ_TIMEOUT_S) -> TopoDS_Shape:
    """Read a STEP file and return its geometry as one OCCT shape in meters.

    The length unit declared in the file (for example millimeters or meters) is converted
    to meters by the OCCT reader. OCCT reads the file in a separate process with the time
    limit ``timeout_s``; see :func:`read_step_with_unit`.

    Raises:
        FileNotFoundError: the file does not exist.
        IsADirectoryError: ``path`` is a directory, or a symbolic link to one; its
            ``filename`` is ``path``.
        PermissionError: the file cannot be opened for reading, or a folder on the way to
            it may not be searched; its ``filename`` is ``path``. Checked before OCCT reads
            the file.
        OSError: any other error of the operating system when checking or opening the
            file (for example a file name that is too long), unchanged.
        StepError: ``path`` exists but is not a regular file (a device, a named pipe or a
            socket); checked before OCCT reads the file. Also when the file cannot be parsed,
            has syntax errors in an entity, has geometry OCCT cannot read (for example a
            reference cycle) or reports as left out of the shape (a solid or a face it
            failed to build), has a solid of a type OCCT does not translate (for example a
            ``BLOCK`` or an ``EXTRUDED_AREA_SOLID``), has a solid behind an entity OCCT does not
            follow (for example an ``ELEMENTARY_BREP_SHAPE_REPRESENTATION`` or a component
            without a placement), or contains no transferable shape, or its
            length unit has a conversion factor that is zero, negative or not finite. Also when a
            ``MAPPED_ITEM`` or an assembly placement
            (``REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION``) places a shape with a
            ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` that scales or whose axes form a
            left-handed frame (a mirror), or with an operator OCCT does not resolve (for
            example one written as a complex entity): OCCT would build the shape with the
            wrong size, orientation or position (#1335, #1866). :class:`StepReadTimeoutError`
            when OCCT did not finish within ``timeout_s``, :class:`StepReadCrashError` when it
            crashed.
        ValueError: ``timeout_s`` is not a positive finite number (an ``int`` too large to
            convert to ``float`` included). Any positive finite limit is honored: a limit
            longer than one wait of the platform allows is waited for in several waits.
    """
    return read_step_with_unit(path, timeout_s=timeout_s)[0]


def read_step_with_unit(
    path: str | Path,
    *,
    assumed_unit: str | None = None,
    timeout_s: float = STEP_READ_TIMEOUT_S,
) -> tuple[TopoDS_Shape, StepLengthUnit]:
    """Read a STEP file; return its shape in meters and the length unit the file declares.

    OCCT reads the file in a separate process (#830): on some damaged files its parser hangs
    or crashes. The process is stopped when it has not answered within ``timeout_s``. The
    shape comes back in OCCT's binary BRep format (``BinTools``), which keeps the geometry,
    tolerances and embedded triangulations. One reader process is kept running for the next
    read; the first read in a program, and a read after a stopped one, also starts a new
    process (about 1.3 s measured in a cloud container), which counts towards ``timeout_s``.

    The reader process is started with :mod:`multiprocessing` (``spawn``). A script that
    calls this function at module level must therefore guard its main code with
    ``if __name__ == "__main__":``, and a frozen program must call
    :func:`multiprocessing.freeze_support` first (the PyInstaller entry scripts in
    ``installer/`` do).

    Args:
        path: the STEP file.
        assumed_unit: the length unit (one of
            :data:`mrfoundry.core.units.LENGTH_UNITS`) the coordinates are taken in when
            the file declares no length unit; ``None`` means millimeters. Not used when the
            file declares a unit.
        timeout_s: the time limit of the read in seconds; :data:`STEP_READ_TIMEOUT_S` by
            default.

    Raises:
        FileNotFoundError: the file does not exist.
        IsADirectoryError: ``path`` is a directory, or a symbolic link to one; its
            ``filename`` is ``path``.
        PermissionError: the file cannot be opened for reading, or a folder on the way to
            it may not be searched; its ``filename`` is ``path``. Checked before OCCT reads
            the file.
        OSError: any other error of the operating system when checking or opening the
            file (for example a file name that is too long), unchanged.
        StepError: ``path`` exists but is not a regular file (a device, a named pipe or a
            socket); checked before OCCT reads the file. Also when the file cannot be parsed,
            has syntax errors in an entity, has geometry OCCT cannot read (for example a
            reference cycle) or reports as left out of the shape (a solid or a face it
            failed to build), has a solid of a type OCCT does not translate (for example a
            ``BLOCK`` or an ``EXTRUDED_AREA_SOLID``), has a solid behind an entity OCCT does not
            follow (for example an ``ELEMENTARY_BREP_SHAPE_REPRESENTATION`` or a component
            without a placement), or contains no transferable shape, or its
            length unit has a conversion factor that is zero, negative or not finite, or a
            ``MAPPED_ITEM`` places a shape with a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` that
            scales or whose axes form a left-handed frame (a mirror), which OCCT would build with
            the wrong size or orientation (#1335). :class:`StepReadTimeoutError` when OCCT did
            not finish within ``timeout_s``, :class:`StepReadCrashError` when the reader
            process crashed. Each names the file.
        ValueError: the file declares no length unit and ``assumed_unit`` is not a known
            length unit, or ``timeout_s`` is not a positive finite number (an ``int`` too
            large to convert to ``float`` included). Any positive finite limit is honored: a
            limit longer than one wait of the platform allows is waited for in several waits.
    """
    limit_s = _checked_timeout_s(timeout_s)
    file_path = _existing_step_file(path)
    reader = _take_step_reader()
    try:
        reply = reader.read(file_path, assumed_unit, limit_s)
    except BaseException:
        # A reader that timed out, crashed or was interrupted is in an unknown state.
        reader.close()
        raise
    _return_step_reader(reader)
    if isinstance(reply, BaseException):
        raise reply
    brep, unit = reply
    return _shape_from_brep(brep, file_path), unit


def _checked_timeout_s(timeout_s: float) -> float:
    """``timeout_s`` as a ``float``; ``ValueError`` unless it is a positive finite number.

    Raises:
        TypeError: ``timeout_s`` is not a real number (a string, for example).
        ValueError: ``timeout_s`` is not a positive finite number.
    """
    if not isinstance(timeout_s, numbers.Real):
        raise TypeError(f"timeout_s must be a real number, got {type(timeout_s).__name__}")
    message = "timeout_s must be a positive finite number, got "
    # ``bool`` is an ``int`` subclass, so ``True`` would pass as one second.
    if isinstance(timeout_s, bool):
        raise ValueError(f"{message}{timeout_s!r}")
    try:
        limit_s = float(timeout_s)
    except OverflowError:
        # A number beyond the range of ``float`` (#1199); its repr can be thousands of digits.
        raise ValueError(f"{message}a number beyond the float range") from None
    if not (math.isfinite(limit_s) and limit_s > 0.0):
        raise ValueError(f"{message}{timeout_s!r}")
    return limit_s


# ``stat`` errors that mean "there is no file at this path", as in ``pathlib``'s own
# ``is_file``: a missing file or folder, a path through a regular file, a symbolic link loop.
# The Windows codes are ERROR_NOT_READY, ERROR_INVALID_NAME and ERROR_CANT_RESOLVE_FILENAME.
_STAT_NOT_FOUND_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
_STAT_NOT_FOUND_WINERRORS = frozenset({21, 123, 1921})


def _existing_step_file(path: str | Path) -> Path:
    """``path`` as a :class:`Path`; raise the errors of :func:`read_step` if it is no file.

    Checked here, before the reader process starts, so that a file the user may not read
    is reported as such and not as a file OCCT cannot parse (#1556).

    Raises:
        FileNotFoundError: nothing exists at ``path``.
        IsADirectoryError: ``path`` is a directory, or a symbolic link to one.
        PermissionError: ``path`` cannot be checked (no search permission on a folder on
            the way) or the file cannot be opened for reading; its ``filename`` is ``path``.
        StepError: ``path`` exists but is not a regular file (a device, a named pipe or a
            socket).
        OSError: any other error of the operating system when checking or opening ``path``.
    """
    file_path = Path(path)
    try:
        mode = file_path.stat().st_mode
    except PermissionError as error:
        raise _permission_error(error, file_path) from None
    except OSError as error:
        if (
            error.errno in _STAT_NOT_FOUND_ERRNOS
            or getattr(error, "winerror", None) in _STAT_NOT_FOUND_WINERRORS
        ):
            raise FileNotFoundError(f"STEP file not found: {file_path}") from None
        raise
    except ValueError:
        # A path the platform cannot encode, for example one with a NUL character.
        raise FileNotFoundError(f"STEP file not found: {file_path}") from None
    if stat.S_ISDIR(mode):
        raise IsADirectoryError(
            errno.EISDIR, "cannot read a STEP file: the path is a directory", str(file_path)
        )
    if not stat.S_ISREG(mode):
        # Checked before opening: opening a named pipe blocks until something writes to it.
        raise StepError(
            "cannot read a STEP file: the path is not a regular file (it is a device, a "
            f"named pipe or a socket): {file_path}"
        )
    try:
        with file_path.open("rb"):
            pass
    except PermissionError as error:
        raise _permission_error(error, file_path) from None
    return file_path


def _permission_error(error: PermissionError, file_path: Path) -> PermissionError:
    """A :class:`PermissionError` like ``error`` that says the STEP file cannot be read."""
    return PermissionError(
        error.errno,
        f"cannot read the STEP file: {error.strerror or 'permission denied'}",
        str(file_path),
    )


def _read_step_in_process(
    path: str | Path, assumed_unit: str | None
) -> tuple[TopoDS_Shape, StepLengthUnit]:
    """Read a STEP file with OCCT in this process, without a time limit.

    The body of :func:`read_step_with_unit`, run in its reader process
    (:func:`_serve_step_reads`); the arguments, return value and errors are the same.
    """
    file_path = _existing_step_file(path)
    reader = STEPControl_Reader()
    # Before ReadFile: OCCT can crash the interpreter on a damaged file, both in ReadFile and
    # in the transfer (#705).
    _reject_damaged_files(reader, file_path)
    with _occt_messages_silenced():
        read_status = _read_by_name_or_stream(file_path, reader.ReadFile, reader.ReadStream)
    if read_status != IFSelect_RetDone:
        raise StepError(f"cannot parse STEP file: {file_path}")
    try:
        unit = _declared_length_unit(reader)
    except _InvalidLengthFactorError as error:
        raise StepError(
            f"the length unit of STEP file {file_path} has an invalid conversion factor "
            f"({error.factor_mm!r} mm per file unit); it must be positive and finite"
        ) from None
    in_meters: list[StepShape_ShapeRepresentation] = []
    if unit.partly_declared or not unit.declared:
        in_meters = _assign_missing_units(reader)
    # Must be set after ReadFile: the reader then scales the file units to meters.
    reader.SetSystemLengthUnit(_SHAPE_UNIT_MM)
    with _occt_messages_silenced():
        transferred = reader.TransferRoots()
    if transferred == 0 or reader.NbShapes() == 0:
        raise StepError(f"STEP file contains no transferable shape: {file_path}")
    shape = reader.OneShape()
    if shape.IsNull():
        raise StepError(f"STEP file produced an empty shape: {file_path}")
    losses = _transfer_losses(reader)
    if losses:
        raise StepError(
            f"STEP file has geometry OCCT could not transfer ({len(losses)} reported, "
            f"first: {losses[0]}); the geometry would be incomplete: {file_path}"
        )
    entities, built = _transfer_results(reader)
    if unit.partly_declared and any(id(representation) in built for representation in in_meters):
        unit = replace(unit, partly_in_meters=True)
    dropped = _dropped_solids(entities, built, file_path)
    if dropped:
        raise StepError(
            f"STEP file has solids of a type OCCT does not translate ({len(dropped)} found, "
            f"first: {dropped[0]}); the geometry would be incomplete: {file_path}"
        )
    lost = _ShapeGraph(entities, built, file_path).lost_solids()
    if lost:
        raise StepError(
            f"STEP file has solids behind entities OCCT does not follow ({len(lost)} found, "
            f"first: {lost[0]}); the geometry would be incomplete: {file_path}"
        )
    if not unit.declared:
        if assumed_unit is not None:
            unit = StepLengthUnit(
                name=assumed_unit,
                scale_to_m=length_unit_scale_to_m(assumed_unit),
                declared=False,
            )
        # OCCT scales only declared units, so the coordinates come back unchanged: they are
        # in the assumed unit and must be converted to meters here.
        shape = _scaled(shape, unit.scale_to_m)
    return shape, unit


def _transfer_losses(reader: STEPControl_Reader) -> list[str]:
    """The solids and faces OCCT reports as left out of the shape, one text per message.

    ``TransferRoots`` counts a root as transferred even when a solid or a face of it is
    missing, and reports it only in the check list of the transfer (#2259). A fail alone is no
    sign of a loss: OCCT also records a fail for an edge of zero length, which it repairs, and
    warnings for a missing length uncertainty or a wire it corrected. An entry is a loss when
    it is on an entity that holds faces (:data:`_FACE_HOLDER_TYPES`) and is a fail (a solid
    whose translation raised an exception) or says that a part was not mapped
    (:data:`_NOT_MAPPED`; OCCT records a face it drops from a shell only as a warning).

    Not reported here: an edge OCCT could not build (its face stays in the shape but can lose
    its boundary, and the solid can fall apart into open shells), a surface of a geometric set,
    and a solid of a type OCCT does not translate, such as an ``EXTRUDED_AREA_SOLID``, for
    which the check list can be empty (:func:`_dropped_solids` finds it).
    """
    session = reader.WS()
    model = session.Model()
    checks = session.TransferReader().TransientProcess().CheckList(False)
    losses: list[str] = []
    checks.Start()
    while checks.More():
        # The number of the entity in the model; 0 for a check of the whole transfer.
        check, index = checks.Value(), checks.Number()
        checks.Next()
        if not 1 <= index <= model.NbEntities():
            continue
        entity = model.Value(index)
        if not isinstance(entity, _FACE_HOLDER_TYPES):
            continue
        messages = [check.CFail(number, True) for number in range(1, check.NbFails() + 1)]
        warnings = [check.CWarning(number, True) for number in range(1, check.NbWarnings() + 1)]
        messages.extend(warning for warning in warnings if _NOT_MAPPED in warning)
        losses.extend(f"{_entity_name(index, entity)}: {text.strip()}" for text in messages)
    return losses


def _transfer_results(reader: STEPControl_Reader) -> tuple[list[object], set[int]]:
    """The entities of the file in file order, and the ``id`` of each one OCCT built a shape from.

    Compared by ``id``: OCP returns the same Python object for the same OCCT entity while it is
    alive, and the list keeps all of them alive. Looking an entity up in the transfer (``Find``)
    or in the model (``Number``) finds nothing with the OCP build in uv.lock.
    """
    model = reader.StepModel()
    entities = [model.Value(index) for index in range(1, model.NbEntities() + 1)]
    process = reader.WS().TransferReader().TransientProcess()
    built: set[int] = set()
    for number in range(1, process.NbMapped() + 1):
        binder = process.MapItem(number)
        if binder is not None and binder.HasResult():
            built.add(id(process.Mapped(number)))
    return entities, built


def _dropped_solids(entities: list[object], built: set[int], file_path: Path) -> list[str]:
    """The solids a product of the file asks for and OCCT left without a result (#2267).

    OCCT records nothing at all for an item of a type it does not translate, so the items of
    the representations are compared with the results of the transfer. An item counts when it
    is of a type that stands for a solid (:data:`_SOLID_TYPES`, or :data:`_SOLID_NAMES` for one
    OCCT does not resolve). Curves, points, axes, annotations, surfaces and tessellated items
    are not compared, and neither is a B-rep solid, a type OCCT does translate
    (:func:`_transfer_losses` covers one it fails to build). A solid that only defines another
    one, such as the ``BLOCK`` in a ``CSG_SOLID``, is not an item itself.

    The representations are those OCCT built a shape from and those that define the shape of a
    product, with everything they place or relate to (:func:`_used_representations`). OCCT adds
    up all representations of a product. When one of them only repeats the part in another form
    (a CSG model next to its B-rep), the file is still rejected, because that is not visible in
    the file.

    Not found: a solid behind an entity OCCT does not resolve or does not follow, B-rep solids
    included. :class:`_ShapeGraph` looks for those. ``entities`` and ``built`` are the result of
    :func:`_transfer_results`.
    """
    position = {id(entity): index for index, entity in enumerate(entities, start=1)}
    dropped: dict[int, str] = {}
    unresolved: set[int] = set()
    for representation in _used_representations(entities, built):
        for number in range(1, representation.NbItems() + 1):
            item = representation.ItemsValue(number)
            if item is None:
                unresolved.add(position[id(representation)])
            elif (
                isinstance(item, _SOLID_TYPES)
                and not isinstance(item, StepShape_ManifoldSolidBrep)
                and id(item) not in built
            ):
                index = position[id(item)]
                dropped[index] = f"{_step_name(item)} (entity {index} in the file)"
    if unresolved:
        dropped.update(_unresolved_solids(entities, unresolved, file_path))
    return [dropped[index] for index in sorted(dropped)]


def _used_representations(entities: list[object], built: set[int]) -> list[StepRepr_Representation]:
    """The representations the shape of a product is made of.

    These are the shape representations OCCT built (their ``id`` is in ``built``), those a
    ``SHAPE_DEFINITION_REPRESENTATION`` gives to a product, and those a
    ``SHAPE_REPRESENTATION_RELATIONSHIP`` ties directly to one of the latter, in either
    direction, together with everything they place with mapped items. The ones of a product are
    needed because OCCT records nothing for a representation that holds only solids it does not
    translate. As in OCCT, a relationship is followed for one step only, and one with a
    transformation is not followed: it places a component, which is a product itself. A
    representation of a drawing, of construction geometry or of a feature (``SHAPE_ASPECT``) is
    not reached unless OCCT built a shape from it.
    """
    pending: list[StepRepr_Representation] = []
    defining: list[StepRepr_Representation] = []
    related: dict[int, list[StepRepr_Representation]] = {}
    for entity in entities:
        if isinstance(entity, StepShape_ShapeRepresentation) and id(entity) in built:
            pending.append(entity)
        elif isinstance(entity, StepShape_ShapeDefinitionRepresentation):
            used = entity.UsedRepresentation()
            definition = entity.Definition().PropertyDefinition()
            if (
                isinstance(used, StepShape_ShapeRepresentation)
                and definition is not None
                and isinstance(definition.Definition().Value(), StepBasic_ProductDefinition)
            ):
                defining.append(used)
        elif isinstance(entity, StepRepr_ShapeRepresentationRelationship) and not isinstance(
            entity, StepRepr_ShapeRepresentationRelationshipWithTransformation
        ):
            first, second = entity.Rep1(), entity.Rep2()
            if isinstance(first, StepShape_ShapeRepresentation) and isinstance(
                second, StepShape_ShapeRepresentation
            ):
                related.setdefault(id(first), []).append(second)
                related.setdefault(id(second), []).append(first)
    for used in defining:
        pending.extend([used, *related.get(id(used), [])])
    found: dict[int, StepRepr_Representation] = {}
    while pending:
        representation = pending.pop()
        if id(representation) in found:
            continue
        found[id(representation)] = representation
        pending.extend(
            mapped for _item, mapped in _mapped_items(representation) if mapped is not None
        )
    return list(found.values())


def _unresolved_solids(
    entities: list[object], representations: set[int], file_path: Path
) -> dict[int, str]:
    """The solids OCCT does not resolve among the items of ``representations``, by position.

    OCCT returns ``None`` for such an item, so its position is read from the text of the file:
    the k-th entity instance in the file is entity k of the model. ``representations`` holds
    positions too.
    """
    references = _instance_references(file_path.read_bytes())
    if len(references) != len(entities):
        return {}
    names = list(references)
    position = {name: index for index, name in enumerate(names, start=1)}
    solids: dict[int, str] = {}
    for representation in representations:
        for name in references[names[representation - 1]]:
            index = position.get(name)
            entity = entities[index - 1] if index is not None else None
            if index is None or not isinstance(entity, StepData_UndefinedEntity):
                continue
            solid = next((part for part in _type_names(entity) if part in _SOLID_NAMES), None)
            if solid is not None:
                solids[index] = f"{solid} (entity {index} in the file)"
    return solids


# The STEP types of the entities that give a product its representation, from the representation
# to the product; see :meth:`_ShapeGraph._shape_definitions`.
_DEFINITION_PATH = (
    "SHAPE_DEFINITION_REPRESENTATION",
    "PRODUCT_DEFINITION_SHAPE",
    "PRODUCT_DEFINITION",
)

_COMPONENT_USE = "NEXT_ASSEMBLY_USAGE_OCCURRENCE"

# A node of the graph in :meth:`_ShapeGraph._built_copies`: a kind and an entity.
type _Node = tuple[Literal["product", "shape", "items", "solid"], int]

# Numbers of copies stop growing here: with nested assemblies they can double at each level.
_MAX_COPIES = 2**62


class _ShapeGraph:
    """How the products of a STEP file lead to their solids, read from the text of the file (#2277).

    OCCT leaves out, without a message, everything behind an entity it does not resolve or does
    not follow, B-rep solids too. Its own entities do not show that way: they return ``None`` for
    what is not resolved. The references in the text do. Entities are named here by their
    position in the file (1 for the first one).

    Not found, because the file does not say that the solid is a part of the product: one behind a
    second relationship in a row, a plain ``REPRESENTATION_RELATIONSHIP`` or a plain
    ``PROPERTY_DEFINITION_REPRESENTATION``. OCCT leaves these out too.

    ``entities`` and ``built`` are the result of :func:`_transfer_results`. No step searches the
    file or a list of items again for each entity, so the time grows with the size of the file.
    """

    def __init__(self, entities: list[object], built: set[int], file_path: Path) -> None:
        self._entities = entities
        self._built = {index for index, entity in enumerate(entities, 1) if id(entity) in built}
        # The STEP names of the entities OCCT does not resolve.
        self._names = {
            index: frozenset(_type_names(entity))
            for index, entity in enumerate(entities, 1)
            if isinstance(entity, StepData_UndefinedEntity)
        }
        references = _instance_references(file_path.read_bytes())
        self._references: list[list[int]] = [[] for _ in range(len(entities) + 1)]
        # The k-th entity instance in the file is entity k of the model, as in
        # :func:`_shape_reference_cycle`.
        if len(references) == len(entities):
            position = {name: index for index, name in enumerate(references, 1)}
            for index, names in enumerate(references.values(), 1):
                self._references[index] = [position[name] for name in names if name in position]
        self._representations = self._of_kind(StepRepr_Representation) | {
            index
            for index, names in self._names.items()
            if any(name.endswith("REPRESENTATION") for name in names)
        }
        self._items = self._of_kind(StepRepr_MappedItem, "MAPPED_ITEM")
        self._maps = self._of_kind(StepRepr_RepresentationMap, "REPRESENTATION_MAP")
        self._products = self._of_kind(StepBasic_ProductDefinition, "PRODUCT_DEFINITION")
        self._solids = self._of_kind(_SOLID_TYPES, *_SOLID_NAMES)
        self._with_solid = self._representations_with_solid()
        self._definitions = self._shape_definitions()
        self._related = self._relationships()

    def _of_kind(self, resolved: type | tuple[type, ...], *names: str) -> set[int]:
        """The entities of an OCCT class, and the unresolved ones with one of the STEP names."""
        found = {
            index for index, entity in enumerate(self._entities, 1) if isinstance(entity, resolved)
        }
        found.update(index for index, own in self._names.items() if not own.isdisjoint(names))
        return found

    def _targets(self, index: int, kind: set[int]) -> list[int]:
        """The entities of ``kind`` that entity ``index`` references."""
        return [target for target in self._references[index] if target in kind]

    def _mapped(self, item: int) -> list[int]:
        """The representation that a mapped item places."""
        return [
            representation
            for source in self._targets(item, self._maps)
            for representation in self._targets(source, self._representations)
        ]

    def _representations_with_solid(self) -> set[int]:
        """The representations that hold a solid of any type, also through mapped items."""
        direct: list[int] = []
        placed_in: dict[int, list[int]] = {}
        for representation in self._representations:
            if self._targets(representation, self._solids):
                direct.append(representation)
            for item in self._targets(representation, self._items):
                for mapped in self._mapped(item):
                    placed_in.setdefault(mapped, []).append(representation)
        return _closure(direct, placed_in)

    def _shape_definitions(self) -> list[tuple[tuple[int, int, int], int]]:
        """The representations that define the shape of a product.

        Each comes with the entities that tie it to the product: the
        ``SHAPE_DEFINITION_REPRESENTATION``, the ``PRODUCT_DEFINITION_SHAPE`` and the
        ``PRODUCT_DEFINITION``. The shape of a feature (``SHAPE_ASPECT``) or of a placement has
        no product there and is left out.
        """
        definitions = self._of_kind(
            StepShape_ShapeDefinitionRepresentation, "SHAPE_DEFINITION_REPRESENTATION"
        )
        return [
            ((definition, shape, product), representation)
            for definition in sorted(definitions)
            for representation in self._targets(definition, self._representations)
            if self._is_part(representation)
            for shape in self._references[definition]
            if shape != representation
            for product in self._targets(shape, self._products)
        ]

    def _relationships(self) -> dict[int, list[tuple[int, int]]]:
        """Each related representation: the relationship and the representation at its other end."""
        related: dict[int, list[tuple[int, int]]] = {}
        for relationship in self._of_kind(
            StepRepr_ShapeRepresentationRelationship, "SHAPE_REPRESENTATION_RELATIONSHIP"
        ):
            ends = self._targets(relationship, self._representations)
            if len(ends) == 2 and all(self._is_part(end) for end in ends):
                related.setdefault(ends[0], []).append((relationship, ends[1]))
                related.setdefault(ends[1], []).append((relationship, ends[0]))
        return related

    def _is_part(self, representation: int) -> bool:
        """Whether a representation can be the shape of a part, not a drawing or an aid to one."""
        names = self._names.get(representation)
        if names is None:
            entity = self._entities[representation - 1]
            return (
                isinstance(entity, StepShape_ShapeRepresentation)
                or type(entity) is StepRepr_Representation
            )
        return names.isdisjoint(_AUXILIARY_REPRESENTATIONS) and any(
            "SHAPE_REPRESENTATION" in name for name in names
        )

    def _is_followed(self, representation: int) -> bool:
        """Whether OCCT builds a shape from a representation of this type."""
        return isinstance(self._entities[representation - 1], StepShape_ShapeRepresentation)

    def _with_transformation(self, relationship: int) -> bool:
        return isinstance(
            self._entities[relationship - 1],
            StepRepr_RepresentationRelationshipWithTransformation,
        ) or "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION" in self._names.get(relationship, ())

    def lost_solids(self) -> list[str]:
        """The entities that OCCT does not follow and that have a solid of a product behind them.

        In file order, each with its position. When a component is left out because of an entity
        inside it, only that entity is reported, not the component.
        """
        lost = self._lost_representations() or self._lost_components()
        return [lost[index] for index in sorted(lost)]

    def _lost_representations(self) -> dict[int, str]:
        """The lost entities on the way from a product to the representations with its solids.

        The way is the one OCCT takes: from the representations that define a product, through
        mapped items, and from each representation reached so for one step along its
        relationships. A second step is not taken, as in :func:`_used_representations`. Entities
        that only lead to a representation OCCT built another way have lost nothing, except a
        mapped item: each one places a copy.
        """
        lost: dict[int, str] = {}
        defining = {representation for _path, representation in self._definitions}
        pending: list[tuple[int, bool]] = []  # a representation, and whether to follow relations
        for path, representation in self._definitions:
            unresolved = [
                (index, name)
                for index, name in zip(path, _DEFINITION_PATH, strict=True)
                if index in self._names
            ]
            if (
                unresolved
                and self._is_followed(representation)
                and self._is_left_out(representation)
            ):
                index, name = unresolved[0]
                lost[index] = self._description(index, name)
                continue
            pending.append((representation, True))
        seen: set[tuple[int, bool]] = set()
        while pending:
            representation, with_relations = pending.pop()
            if (representation, with_relations) in seen:
                continue
            seen.add((representation, with_relations))
            if not self._is_followed(representation):
                if representation in self._with_solid:
                    lost[representation] = self._description(
                        representation, self._representation_type(representation)
                    )
                continue
            for item in self._targets(representation, self._items):
                mapped = self._mapped(item)
                if item not in self._names:
                    pending.extend((target, True) for target in mapped)
                elif not self._with_solid.isdisjoint(mapped):
                    lost[item] = self._description(item, "MAPPED_ITEM")
            for relationship, other in (
                self._related.get(representation, ()) if with_relations else ()
            ):
                placed = self._with_transformation(relationship)
                if relationship not in self._names and not placed:
                    pending.append((other, False))
                # A representation of another product is a component, see _lost_components.
                elif self._is_left_out(other) and not (placed and other in defining):
                    lost[relationship] = self._description(
                        relationship, "SHAPE_REPRESENTATION_RELATIONSHIP"
                    )
        return lost

    def _is_left_out(self, representation: int) -> bool:
        """Whether a representation holds a solid and OCCT built no shape from it."""
        return representation in self._with_solid and representation not in self._built

    def _lost_components(self) -> dict[int, str]:
        """The uses of a component (``NEXT_ASSEMBLY_USAGE_OCCURRENCE``) whose solids are missing.

        OCCT places a component only with a ``CONTEXT_DEPENDENT_SHAPE_REPRESENTATION`` it resolves,
        and drops the use otherwise. The use can still be complete, as an entry of a parts list:
        the assembly can hold the solids itself, or place them with mapped items. So the number of
        copies of each solid that OCCT built is compared with the number the uses ask for.
        """
        uses = {
            use: (ends[0], ends[1])
            for use in sorted(self._of_kind(StepRepr_NextAssemblyUsageOccurrence, _COMPONENT_USE))
            if len(ends := self._targets(use, self._products)) == 2
        }
        if self._built.issuperset(uses):
            return {}
        built, order, graph = self._built_copies(uses)
        wanted = self._wanted_copies(uses)
        uses_of: dict[int, list[int]] = {}
        for use, (_assembly, component) in uses.items():
            uses_of.setdefault(component, []).append(use)
        # The copies OCCT built of the rarest solid behind each node.
        rarest: dict[_Node, float] = {}
        for node in reversed(order):
            behind = [
                rarest.get(target, math.inf)
                for target in graph.get(node, ())
                if target[0] != "product"
            ]
            rarest[node] = built[node] if node[0] == "solid" else min(behind, default=math.inf)
        short = [
            product
            for product, count in wanted.items()
            if product in uses_of and rarest.get(("product", product), math.inf) < max(count, 1)
        ]
        sharing = set(self._short_of_shared_solids(uses, wanted, built, graph)).difference(short)
        short.extend(sharing)
        lost: dict[int, str] = {}
        seen: set[int] = set()
        while short:
            product = short.pop()
            if product in seen:
                continue
            seen.add(product)
            unplaced: list[int] = []
            placed = 0
            for use in uses_of.get(product, ()):
                assembly = uses[use][0]
                copies = built.get(("product", assembly), 0)
                if copies < max(wanted.get(assembly, 0), 1):
                    short.append(assembly)  # its own uses are missing, and this one with them
                if use in self._built:
                    placed += copies
                elif copies and (wanted.get(assembly, 0) or not wanted.get(product, 0)):
                    unplaced.append(use)
            # Copies that came another way, for example with mapped items, stand for some uses.
            # With a shared solid they can be those of the other component.
            found = rarest.get(("product", product), math.inf)
            other = 0 if found == math.inf or product in sharing else int(found) - placed
            for use in unplaced[max(other, 0) :]:
                lost[use] = (
                    f"{self._description(use, _COMPONENT_USE)}, a component OCCT does not place"
                )
        return lost

    def _built_copies(
        self, uses: dict[int, tuple[int, int]]
    ) -> tuple[dict[_Node, int], list[_Node], dict[_Node, list[_Node]]]:
        """How often OCCT built each product, representation and solid, with the graph of them.

        A representation has two nodes: ``"shape"`` with the representations related to it, and
        ``"items"`` without, because OCCT takes only one step along the relationships.
        """
        graph: dict[_Node, list[_Node]] = {}
        nodes: set[_Node] = {("product", product) for product in self._products}
        for product, representation in {(path[2], shape) for path, shape in self._definitions}:
            graph.setdefault(("product", product), []).append(("shape", representation))
        for representation in self._representations:
            related = {
                other
                for relationship, other in self._related.get(representation, ())
                if not self._with_transformation(relationship)
            }
            graph["shape", representation] = [
                ("items", shape) for shape in sorted({representation} | related)
            ]
            graph["items", representation] = [
                *(("solid", solid) for solid in self._targets(representation, self._solids)),
                *(
                    ("shape", mapped)
                    for item in self._targets(representation, self._items)
                    for mapped in self._mapped(item)
                ),
            ]
        # OCCT starts from the products no use it resolves has as a component.
        components: set[int] = set()
        for use, (assembly, component) in uses.items():
            if use not in self._names:
                components.add(component)
            if use in self._built:
                graph.setdefault(("product", assembly), []).append(("product", component))
        nodes.update(graph)
        nodes.update(target for targets in graph.values() for target in targets)
        start: dict[_Node, int] = {
            ("product", product): 1 for product in self._products - components
        }
        counts, order = _path_counts(nodes, graph, start)
        return counts, order, graph

    def _wanted_copies(self, uses: dict[int, tuple[int, int]]) -> dict[int, int]:
        """How often each product of an assembly is asked for, through all levels of the assembly.

        An assembly that has no shape and places nothing, such as another view of one that does,
        asks for no copies of its own.
        """
        graph: dict[int, list[int]] = {}
        for assembly, component in uses.values():
            graph.setdefault(assembly, []).append(component)
        with_shape = {path[2] for path, _representation in self._definitions}
        with_shape.update(uses[use][0] for use in uses if use in self._built)
        components = {component for _assembly, component in uses.values()}
        start = dict.fromkeys(with_shape - components, 1)
        counts, order = _path_counts(components | set(graph), graph, start)
        return {product: counts[product] for product in order}

    def _short_of_shared_solids(
        self,
        uses: dict[int, tuple[int, int]],
        wanted: dict[int, int],
        built: dict[_Node, int],
        graph: dict[_Node, list[_Node]],
    ) -> list[int]:
        """The components that share a solid with another one, when OCCT built too few copies.

        Only components without components: a subassembly can repeat the solids of its parts.
        """
        assemblies = {assembly for assembly, _component in uses.values()}
        parts: list[_Node] = [("product", part) for part in wanted if part not in assemblies]
        asked: dict[_Node, int] = {part: max(wanted[part[1]], 1) for part in parts}
        layers = [parts]
        for _layer in ("shape", "items", "solid"):
            following: dict[_Node, None] = {}
            for node in layers[-1]:
                for target in graph.get(node, ()):
                    if target[0] == _layer:
                        asked[target] = asked.get(target, 0) + asked[node]
                        following[target] = None
            layers.append(list(following))
        short = {solid for solid in layers[-1] if built.get(solid, 0) < asked[solid]}
        for layer in reversed(layers[:-1]):
            short |= {node for node in layer if not short.isdisjoint(graph.get(node, ()))}
        return [
            part[1]
            for part in parts
            if part in short and built.get(part, 0) < max(wanted[part[1]], 1)
        ]

    def _representation_type(self, representation: int) -> str:
        """The STEP type of a representation; the most specific one of a complex entity."""
        names = self._names.get(representation)
        if names is None:
            return _step_name(self._entities[representation - 1])
        return max(sorted(name for name in names if "REPRESENTATION" in name), key=len)

    @staticmethod
    def _description(index: int, step_type: str) -> str:
        return f"{step_type} (entity {index} in the file)"


def _closure(start: list[int], following: dict[int, list[int]]) -> set[int]:
    """Everything that can be reached from ``start`` along ``following``, ``start`` included."""
    found = set(start)
    pending = list(found)
    while pending:
        for index in following.get(pending.pop(), ()):
            if index not in found:
                found.add(index)
                pending.append(index)
    return found


def _path_counts[Node](
    nodes: set[Node], graph: dict[Node, list[Node]], start: dict[Node, int]
) -> tuple[dict[Node, int], list[Node]]:
    """The number of paths from ``start`` to each node, and the nodes with each before its targets.

    Nodes on a cycle or behind one are not in the order, and their counts mean nothing.
    """
    counts = dict.fromkeys(nodes, 0)
    counts.update(start)
    open_edges = dict.fromkeys(nodes, 0)
    for targets in graph.values():
        for target in targets:
            open_edges[target] += 1
    order = [node for node, count in open_edges.items() if not count]
    for node in order:  # grows while it runs
        for target in graph.get(node, ()):
            counts[target] = min(counts[target] + counts[node], _MAX_COPIES)
            open_edges[target] -= 1
            if not open_edges[target]:
                order.append(target)
    return counts, order


def _step_name(entity: object) -> str:
    """The STEP type name of an entity OCCT has a class for: ``BLOCK`` for ``StepShape_Block``."""
    name = type(entity).__name__.partition("_")[2]
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).upper()


def _type_names(entity: StepData_UndefinedEntity) -> Iterator[str]:
    """The STEP type names of an entity OCCT does not resolve; several for a complex entity."""
    part: StepData_UndefinedEntity | None = entity
    while part is not None:
        yield part.StepType()
        part = part.Next()


def _read_by_name_or_stream[Status](
    file_path: Path,
    by_name: Callable[[str], Status],
    by_stream: Callable[[str, io.BytesIO], Status],
) -> Status:
    """Let OCCT read ``file_path`` by its name, or from memory if OCCT cannot take the name.

    OCP passes a path to OCCT as UTF-8 and raises ``TypeError`` for a string with a lone
    surrogate, which is how Python spells a file name that is not valid UTF-8 (#1873). The
    content of such a file is given to OCCT as a stream instead; the name OCCT gets with it
    is only a label.
    """
    name = str(file_path)
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        label = name.encode("utf-8", "replace").decode("utf-8")
        return by_stream(label, io.BytesIO(file_path.read_bytes()))
    return by_name(name)


def _brep_bytes(shape: TopoDS_Shape) -> bytes:
    """``shape`` in OCCT's binary BRep format (``BinTools::Write``), triangulations included."""
    stream = io.BytesIO()
    BinTools.Write_s(shape, stream)
    return stream.getvalue()


def _shape_from_brep(data: bytes, file_path: Path) -> TopoDS_Shape:
    """The shape written by :func:`_brep_bytes`; ``file_path`` names the STEP file in errors."""
    shape = TopoDS_Shape()
    BinTools.Read_s(shape, io.BytesIO(data))
    if shape.IsNull():
        raise StepError(f"the shape read from the STEP file could not be restored: {file_path}")
    return shape


def _picklable(error: BaseException) -> BaseException:
    """``error`` if it survives pickling, else a :class:`StepError` with its type and text."""
    try:
        pickle.loads(pickle.dumps(error))
    except Exception:
        return StepError(f"{type(error).__name__}: {error}")
    return error


# The lowest descriptor on POSIX that is not stdin, stdout or stderr.
_FIRST_FREE_DESCRIPTOR = 3


def _duplicate_above_standard_streams(descriptor: int) -> int:
    """A duplicate of ``descriptor`` from 3 up (POSIX only), whatever other threads open."""
    if sys.platform == "win32":
        raise NotImplementedError("descriptors are not inherited on Windows")
    import fcntl

    return fcntl.fcntl(descriptor, fcntl.F_DUPFD_CLOEXEC, _FIRST_FREE_DESCRIPTOR)


def _silence_standard_streams(closed_at_start: tuple[int, ...] = ()) -> None:
    """Send this process's stdout and stderr (file descriptors 1 and 2) to the null device.

    Used in the reader process: OCCT may print there in spite of
    :func:`_occt_messages_silenced`, and so does a crash. The caller's output must stay clean.

    ``closed_at_start`` holds those of the two that were closed when the caller started. Such
    a descriptor can be a pipe of ``multiprocessing`` here: the caller sees the end of the one
    this process holds open as the end of this process, and would then wait for it without
    end (#1873). A duplicate, never closed, keeps the pipe open.
    """
    if sys.platform != "win32":
        for descriptor in closed_at_start:
            with contextlib.suppress(OSError):  # still closed
                _duplicate_above_standard_streams(descriptor)
    null = os.open(os.devnull, os.O_WRONLY)
    try:
        for descriptor in (1, 2):
            with contextlib.suppress(OSError):
                os.dup2(null, descriptor)
    finally:
        if null not in (1, 2):  # with closed streams the null device itself can be 1 or 2
            os.close(null)


def _serve_step_reads(connection: Connection, closed_at_start: tuple[int, ...]) -> None:
    """Main loop of a reader process: read the STEP files the parent sends, one at a time.

    Each request is ``(path, assumed_unit, working directory)``: the process changes to the
    caller's working directory first (``None``: the caller's no longer exists), so a relative
    path names the same file as in the caller and the messages name it the same way. The
    answer is ``(BRep bytes, unit)`` or the
    exception :func:`_read_step_in_process` raised. The loop ends when the parent closes the
    pipe. Ctrl+C is left to the parent, which stops this process if it is interrupted.
    ``closed_at_start``: see :func:`_silence_standard_streams`.
    """
    with contextlib.suppress(ValueError, OSError):  # no SIGINT outside the main thread
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    _silence_standard_streams(closed_at_start)
    while True:
        try:
            path, assumed_unit, working_directory = connection.recv()
        except EOFError:
            return
        reply: tuple[bytes, StepLengthUnit] | BaseException
        try:
            if working_directory is not None:
                os.chdir(working_directory)
            shape, unit = _read_step_in_process(path, assumed_unit)
            reply = (_brep_bytes(shape), unit)
        except Exception as error:
            reply = _picklable(error)
        finally:
            # Leave the caller's directory while idle: Windows cannot delete a directory that
            # is a process's working directory. The interpreter's directory stays while the
            # program runs.
            with contextlib.suppress(OSError):
                os.chdir(os.path.dirname(sys.executable))
        connection.send(reply)


_STEP_READ_CONTEXT = multiprocessing.get_context("spawn")


def _above_standard_streams(connection: Connection) -> Connection:
    """``connection``, moved to another descriptor if it has that of a standard stream.

    A program started with closed standard streams (``>&- 2>&-``) has the descriptors 0 to 2
    free, and the system gives the lowest free one to the next pipe. The reader process
    inherits its end of the pipe under the same number, and :func:`_silence_standard_streams`
    would replace it with the null device (#1873). POSIX only.
    """
    if connection.fileno() >= _FIRST_FREE_DESCRIPTOR:
        return connection
    try:
        moved = _duplicate_above_standard_streams(connection.fileno())
    finally:
        connection.close()
    return Connection(moved)


def _output_descriptors_closed_at_start() -> tuple[int, ...]:
    """Which of the descriptors 1 and 2 were closed when this program started.

    Python then sets ``sys.__stdout__`` or ``sys.__stderr__`` to ``None``. The descriptors
    themselves do not tell it: a file or pipe opened later can have the number.
    """
    streams = ((1, sys.__stdout__), (2, sys.__stderr__))
    return tuple(descriptor for descriptor, stream in streams if stream is None)


# One thread at a time fills the closed standard descriptors: a second one would see them open
# and lose them when the first one closes them again.
_STANDARD_DESCRIPTORS_LOCK = threading.Lock()


@contextlib.contextmanager
def _standard_descriptors_filled() -> Iterator[None]:
    """Keep closed standard descriptors on the null device while the block runs.

    So the pipes ``multiprocessing`` opens for a reader process do not stay on the closed
    standard streams of the program (#1873). It cannot be relied on alone: another thread can
    hold one of the descriptors while they are filled and close it right after. The reader
    works then too, see :func:`_above_standard_streams` and :func:`_silence_standard_streams`.

    Nothing to do on Windows, where ``multiprocessing`` passes handles, not descriptors.
    """
    if sys.platform == "win32":
        yield
        return
    with _STANDARD_DESCRIPTORS_LOCK:
        filled: list[int] = []
        try:
            while True:
                descriptor = os.open(os.devnull, os.O_RDWR)
                if descriptor >= _FIRST_FREE_DESCRIPTOR:
                    os.close(descriptor)
                    break
                filled.append(descriptor)
                os.set_inheritable(descriptor, True)
            yield
        finally:
            for descriptor in filled:
                os.close(descriptor)


class _StepReader:
    """A reader process (:func:`_serve_step_reads`) and the parent's end of its pipe.

    ``spawn`` is used on every platform: it is the only start method on Windows, and forking
    a process that runs threads (the Qt app) is unsafe.
    """

    def __init__(self) -> None:
        with _standard_descriptors_filled():
            here, there = _STEP_READ_CONTEXT.Pipe()
            if sys.platform != "win32":  # Windows passes handles to the process, not descriptors
                here, there = _above_standard_streams(here), _above_standard_streams(there)
            self._process = _STEP_READ_CONTEXT.Process(
                target=_serve_step_reads,
                args=(there, _output_descriptors_closed_at_start()),
                name="mrfoundry-step-reader",
                daemon=True,
            )
            self._process.start()
        there.close()
        self._connection = here

    def is_alive(self) -> bool:
        return self._process.is_alive()

    def read(
        self, file_path: Path, assumed_unit: str | None, timeout_s: float
    ) -> tuple[bytes, StepLengthUnit] | BaseException:
        """Send one read and wait for its answer; raise if there is none within ``timeout_s``.

        Raises:
            StepReadTimeoutError: no answer within ``timeout_s``.
            StepReadCrashError: the process ended without answering.
        """
        try:
            working_directory: str | None = os.getcwd()
        except OSError:  # deleted; an absolute path still names the file
            working_directory = None
        try:
            self._connection.send((str(file_path), assumed_unit, working_directory))
            ready = self._wait_for_answer(timeout_s)
            if not ready:
                raise StepReadTimeoutError(
                    f"STEP file could not be read within {format_significant(timeout_s)} s; "
                    f"the reader was stopped (export the file again from CAD): "
                    f"{file_path}"
                )
            if self._connection not in ready and not self._connection.poll():
                raise EOFError  # the process ended and left no answer
            reply: tuple[bytes, StepLengthUnit] | BaseException = self._connection.recv()
        except (EOFError, OSError):
            crashed = True
        else:
            return reply
        # Raised outside the handler, without the pipe error as its context: that traceback
        # holds a buffer of the pickler, and freeing it later printed "Exception ignored ...
        # BufferError" on stderr.
        assert crashed
        self._process.join(_STEP_READER_EXIT_WAIT_S)
        raise StepReadCrashError(
            f"the STEP reader stopped unexpectedly (exit code {self._process.exitcode}); "
            f"OCCT cannot read the file: {file_path}"
        )

    def _wait_for_answer(self, timeout_s: float) -> list[object]:
        """Wait up to ``timeout_s`` for an answer or the end of the process; what is ready.

        A limit longer than :data:`_MAX_SINGLE_WAIT_S` is waited for in several waits, so any
        finite limit works (#1199). An empty list means the limit has passed.
        """
        deadline = time.monotonic() + timeout_s
        remaining_s = timeout_s
        while True:
            # The process sentinel too: on Windows the pipe does not report a dead reader, so
            # a crash would otherwise wait out the whole time limit.
            ready: list[object] = list(
                wait(
                    [self._connection, self._process.sentinel],
                    min(remaining_s, _MAX_SINGLE_WAIT_S),
                )
            )
            if ready:
                return ready
            remaining_s = deadline - time.monotonic()
            if remaining_s <= 0.0:
                return []

    def close(self) -> None:
        """Close the pipe and stop the process if it still runs."""
        self._connection.close()
        if self._process.is_alive():
            self._process.kill()
        self._process.join()


_idle_step_readers: list[_StepReader] = []
_IDLE_STEP_READERS_LOCK = threading.Lock()


def _take_step_reader() -> _StepReader:
    """An idle reader process that still runs, or a new one."""
    with _IDLE_STEP_READERS_LOCK:
        while _idle_step_readers:
            reader = _idle_step_readers.pop()
            if reader.is_alive():
                return reader
            reader.close()
    return _StepReader()


def _return_step_reader(reader: _StepReader) -> None:
    """Keep ``reader`` for the next read, or stop it if enough readers are idle."""
    with _IDLE_STEP_READERS_LOCK:
        if len(_idle_step_readers) < _MAX_IDLE_STEP_READERS:
            _idle_step_readers.append(reader)
            return
    reader.close()


def _scaled(shape: TopoDS_Shape, factor: float) -> TopoDS_Shape:
    """Return a copy of ``shape`` scaled by ``factor`` about the origin."""
    transformation = gp_Trsf()
    transformation.SetScale(gp_Pnt(0.0, 0.0, 0.0), factor)
    return BRepBuilderAPI_Transform(shape, transformation, True).Shape()


def _reject_damaged_files(reader: STEPControl_Reader, file_path: Path) -> None:
    """Reject a file with syntax errors or with geometry OCCT crashes on, before ``ReadFile``.

    A file with a placement (a mapped item or an assembly placement) that OCCT applies wrong is
    rejected here too: OCCT reads it without a warning but with the wrong geometry
    (:func:`_placement_operator_problems`).

    ``ReadFile`` returns ``IFSelect_RetDone`` even when an entity has a syntax error (for
    example ``NaN`` as a coordinate); OCCT then drops the entity and the shape comes out
    wrong without a warning (#240). Worse, OCCT can crash the interpreter on a damaged file
    (#705), so the file is checked before the real read:

    - ``TransferRoots`` segfaults when an edge keeps an unresolved reference (a damaged
      ``CARTESIAN_POINT('',...)`` swallowed the next entity), when a ``VECTOR`` has the wrong
      number of parameters or a direction of the wrong type, and when a ``VERTEX_POINT``
      has a point that is not a 3D ``CARTESIAN_POINT``
      (``StepToTopoDS_TranslateVertex::Init``).
    - ``ReadFile`` itself segfaults in the semantic check it runs after parsing
      (``IFSelect_WorkSession::ComputeCheck`` calls ``StepShape_VertexPoint::VertexGeometry``)
      when an edge ends in a ``VERTEX`` that is not a ``VERTEX_POINT``, for example
      ``VERTEX('',#58)`` damaged from ``VERTEX_POINT('',#58)``.
    - OCCT recurses without end, until the stack overflows, on a reference cycle: an
      ``ORIENTED_EDGE`` that is its own edge element (``StepShape_OrientedEdge::EdgeStart``)
      or a ``SURFACE_CURVE`` that is its own 3D curve (``StepToGeom::MakeCurve``); a
      ``MAPPED_ITEM`` that maps its own representation crashes ``TransferRoots``. Cycles are
      found in the text of the file (:func:`_reference_cycle`), because the OCP build in
      uv.lock cannot list the entities one entity references.

    The file is therefore parsed into a separate model first with the reader's work library
    (``IFSelect_WorkLibrary::ReadFile``), which runs the parser but not the semantic check.
    A file that does not parse, or has no entity, is left to ``ReadFile``, which reports it.

    The parser records syntax errors, unresolved references included, as fails in the
    model's global check (``Interface_InterfaceModel::GlobalCheck``), each with the line
    number. Some damage leaves the global check empty and is recorded only as a syntactic
    fail of one entity (``Interface_InterfaceModel::Check``); a damaged pcurve, for
    example, leaves only a fail on its ``DEFINITIONAL_REPRESENTATION``. Entity-level fails
    are used only for the entities the shape is built from (:data:`_SHAPE_ITEM_TYPES`):
    OCCT also sets them on entities that do not hold geometry, for example a unit context
    whose unit lacks ``LENGTH_UNIT()``, which the reader handles by reporting the unit as
    undeclared. A name written as ``$`` is not rejected either (:data:`_NAME_NOT_A_STRING`).

    Every entity of the file is checked, also one no shape uses. OCCT's parser itself can
    still crash on some damage (for example a cut list of B-spline control points); that
    happens before any check is possible, here and in ``ReadFile`` alike.
    """
    model = _parsed_model(reader, file_path)
    # A file with no entity at all holds nothing OCCT could crash on; ReadFile and the
    # transfer report it as a file without a transferable shape.
    if model is None or model.NbEntities() == 0:
        return
    check = model.GlobalCheck()
    messages = [check.CFail(number, True) for number in range(1, check.NbFails() + 1)]
    messages.extend(_shape_item_fails(model))
    if messages:
        raise StepError(
            f"STEP file has syntax errors ({len(messages)} reported by the parser, "
            f"first: {messages[0]}); the geometry would be incomplete: {file_path}"
        )
    problems = _vertex_problems(model)
    cycle = _shape_reference_cycle(file_path, model)
    if cycle:
        problems.append(cycle)
    if problems:
        raise StepError(
            f"STEP file has invalid geometry ({len(problems)} found, first: {problems[0]}); "
            f"OCCT cannot read it: {file_path}"
        )
    transformations = _placement_operator_problems(model)
    if transformations:
        raise StepError(
            f"STEP file places a shape with a transformation OCCT does not apply correctly "
            f"({len(transformations)} found, first: {transformations[0]}); the geometry "
            f"would be wrong: {file_path}"
        )


def _parsed_model(reader: STEPControl_Reader, file_path: Path) -> StepData_StepModel | None:
    """Parse ``file_path`` into a new model without OCCT's semantic check; None if it fails.

    ``IFSelect_WorkLibrary::ReadFile`` runs the parser only; ``ReadFile`` of the reader also
    runs the semantic check, which can crash (see :func:`_reject_damaged_files`).
    """
    model = StepData_StepModel()
    workspace = reader.WS()
    library, protocol = workspace.WorkLibrary(), workspace.Protocol()
    with _occt_messages_silenced():
        status = _read_by_name_or_stream(
            file_path,
            lambda name: library.ReadFile(name, model, protocol),
            lambda name, stream: library.ReadStream(name, stream, model, protocol),
        )
    return model if status == _WORK_LIBRARY_READ_OK else None


def _entity_name(index: int, entity: object) -> str:
    """The OCCT class of an entity and its position in the file (1 for the first entity).

    The entity labels (``#23``) read back as 0 with the OCP build in uv.lock, as noted in
    :func:`_shape_contexts`, so the position is given instead.
    """
    return f"{type(entity).__name__} (entity {index} in the file)"


def _shape_item_fails(model: StepData_StepModel) -> list[str]:
    """Syntactic fails of the entities of ``model`` a shape is built from.

    A fail for a name that is not a quoted string (:data:`_NAME_NOT_A_STRING`) is left out.
    """
    messages: list[str] = []
    for index in range(1, model.NbEntities() + 1):
        if not model.IsErrorEntity(index):
            continue
        entity = model.Value(index)
        if not isinstance(entity, _SHAPE_ITEM_TYPES):
            continue
        check = model.Check(index, True)
        for number in range(1, check.NbFails() + 1):
            fail = check.CFail(number, True)
            if _NAME_NOT_A_STRING.search(fail) is None:
                messages.append(f"{_entity_name(index, entity)}: {fail}")
    return messages


def _vertex_problems(model: StepData_StepModel) -> list[str]:
    """Vertices of ``model`` that OCCT crashes on (see :func:`_reject_damaged_files`).

    An edge must end in ``VERTEX_POINT`` entities, and the point of each ``VERTEX_POINT``
    must be a ``CARTESIAN_POINT`` with three coordinates.
    """
    problems: list[str] = []
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        # An ORIENTED_EDGE takes its vertices from its edge element, which is checked itself;
        # asking it for them would dereference a missing edge element.
        if isinstance(entity, StepShape_Edge) and not isinstance(entity, StepShape_OrientedEdge):
            for end, vertex in (("start", entity.EdgeStart()), ("end", entity.EdgeEnd())):
                if not isinstance(vertex, StepShape_VertexPoint):
                    problems.append(
                        f"{_entity_name(index, entity)}: the {end} vertex is a "
                        f"{type(vertex).__name__}, not a VERTEX_POINT"
                    )
        elif isinstance(entity, StepShape_VertexPoint):
            point = entity.VertexGeometry()
            if not isinstance(point, StepGeom_CartesianPoint) or point.NbCoordinates() != 3:
                kind = (
                    f"a CARTESIAN_POINT with {point.NbCoordinates()} coordinates"
                    if isinstance(point, StepGeom_CartesianPoint)
                    else f"a {type(point).__name__}"
                )
                problems.append(
                    f"{_entity_name(index, entity)}: the point is {kind}, not a 3D CARTESIAN_POINT"
                )
    return problems


def _placement_operator_problems(model: StepData_StepModel) -> list[str]:
    """Placements of ``model`` whose transformation OCCT reads wrong (#1335, #1866, #1896).

    A ``MAPPED_ITEM`` places a representation with its mapping target, and a
    ``REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION`` places a component of an assembly with
    its transformation operator. A ``CONTEXT_DEPENDENT_SHAPE_REPRESENTATION`` ties that
    relationship to the component. OCCT builds the shape with the wrong transformation, or
    drops the component, and gives no warning, when:

    - the target or operator is a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` that scales or
      mirrors, or whose origin is not a 3D point (:func:`_operator_problems`);
    - OCCT does not resolve the target of the mapped item (it is ``None``), for example an
      operator written as a complex entity: OCCT leaves the whole transformation out;
    - the target of a mapped item that places a shape is of another type, or its origin is not
      one OCCT reads (:func:`_mapped_shape_problems`);
    - the operator of the relationship is something else than a
      ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` or an ``ITEM_DEFINED_TRANSFORMATION`` between
      two ``AXIS2_PLACEMENT_3D`` that OCCT resolved: OCCT leaves it out too
      (:func:`_relationship_problems`);
    - the relationship that places a component is itself not in the form OCCT reads
      (:func:`_component_problems`).

    Every placement of the file is checked, also one no shape uses, for example in a drawing
    next to the model. A mapped item with another resolved target is reported only if it
    places a 3D shape (:func:`_shape_placing_items`): a 2D operator, for example, is
    valid in a drawing. The transformation is not corrected, because OCCT builds the shape.
    """
    problems: list[str] = []
    placing = _shape_placing_items(model)
    placed = _placed_components(model)
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        found: list[str] = []
        if isinstance(entity, StepRepr_MappedItem):
            target = entity.MappingTarget()
            if target is None:
                found = [
                    "the transformation is missing or OCCT does not resolve it (for example an "
                    "operator written as a complex entity), so OCCT leaves it out"
                ]
            elif isinstance(target, StepGeom_CartesianTransformationOperator3d):
                found = _operator_problems(target)
            elif id(entity) in placing:
                found = _mapped_shape_problems(entity)
        elif isinstance(entity, StepRepr_RepresentationRelationshipWithTransformation):
            found = _relationship_problems(entity)
        elif isinstance(entity, StepShape_ContextDependentShapeRepresentation):
            found = _component_problems(entity, placed)
        problems.extend(f"{_entity_name(index, entity)}: {problem}" for problem in found)
    return problems


def _shape_placing_items(model: StepData_StepModel) -> dict[int, StepRepr_MappedItem]:
    """The mapped items of ``model`` that place a 3D shape, by the ``id`` of the Python object.

    OCCT builds a shape only from a mapped item in a shape representation that maps another
    shape representation. One in a drawing (``DRAUGHTING_MODEL``) or in a presentation view is
    left out, and so is one that maps a 2D drawing (:func:`_is_3d`), which may use a 2D
    operator. Whether a product of the file uses the representation is not checked.

    OCP returns the same Python object for the same OCCT entity while it is alive; the values
    of the result keep the items alive.
    """
    placing: dict[int, StepRepr_MappedItem] = {}
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        if not isinstance(entity, StepShape_ShapeRepresentation):
            continue
        for item, mapped in _mapped_items(entity):
            if isinstance(mapped, StepShape_ShapeRepresentation) and _is_3d(mapped):
                placing[id(item)] = item
    return placing


def _mapped_items(
    representation: StepRepr_Representation,
) -> Iterator[tuple[StepRepr_MappedItem, StepRepr_Representation | None]]:
    """The mapped items of ``representation``, each with the representation it maps."""
    for number in range(1, representation.NbItems() + 1):
        item = representation.ItemsValue(number)
        if isinstance(item, StepRepr_MappedItem):
            source = item.MappingSource()
            yield item, source.MappedRepresentation() if source is not None else None


def _is_3d(representation: StepRepr_Representation) -> bool:
    """Whether ``representation`` holds 3D geometry: by its context, or by a solid or a face.

    The context alone does not decide: OCCT does not resolve some contexts of a 2D drawing
    (for example one with both units and ``PARAMETRIC_REPRESENTATION_CONTEXT``), and it builds
    a solid also in a 2D context. A solid can be in a representation mapped by this one.
    """
    pending = [representation]
    seen: list[StepRepr_Representation] = []
    while pending:
        current = pending.pop()
        if any(current is other for other in seen):
            continue
        seen.append(current)
        context = current.ContextOfItems()
        if isinstance(context, _GEOMETRIC_CONTEXT_TYPES) and context.CoordinateSpaceDimension() > 2:
            return True
        if any(
            isinstance(current.ItemsValue(number), _SOLID_ITEM_TYPES)
            for number in range(1, current.NbItems() + 1)
        ):
            return True
        pending.extend(mapped for _item, mapped in _mapped_items(current) if mapped is not None)
    return False


def _mapped_shape_problems(item: StepRepr_MappedItem) -> list[str]:
    """Why OCCT leaves out the transformation of a mapped item that places a shape (#1896).

    For a target that is not a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D``. OCCT then reads only
    an ``AXIS2_PLACEMENT_3D``, which it combines with the mapping origin. (With an operator,
    OCCT does not use the mapping origin.)
    """
    target = item.MappingTarget()
    if not isinstance(target, StepGeom_Axis2Placement3d):
        return [
            f"the mapping target is {_kind(target)}, not a CARTESIAN_TRANSFORMATION_OPERATOR_3D "
            f"or an AXIS2_PLACEMENT_3D, so OCCT leaves the transformation out"
        ]
    origin = item.MappingSource().MappingOrigin()
    if not isinstance(origin, StepGeom_Axis2Placement3d):
        return [
            f"the mapping origin is {_kind(origin)}, not an AXIS2_PLACEMENT_3D, so OCCT leaves "
            f"the transformation out"
        ]
    return []


def _placed_components(model: StepData_StepModel) -> dict[int, object]:
    """The product relations of ``model`` that a relationship OCCT reads places, by ``id``.

    A second relationship for the same component that OCCT does not resolve then changes
    nothing. The values keep the Python objects alive, as in :func:`_shape_placing_items`.
    """
    placed: dict[int, object] = {}
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        if isinstance(entity, StepShape_ContextDependentShapeRepresentation) and isinstance(
            entity.RepresentationRelation(),
            StepRepr_ShapeRepresentationRelationshipWithTransformation,
        ):
            relation = entity.RepresentedProductRelation()
            if relation is not None:
                placed[id(relation)] = relation
    return placed


def _component_problems(
    component: StepShape_ContextDependentShapeRepresentation, placed: dict[int, object]
) -> list[str]:
    """Why OCCT does not place a component of an assembly with its relationship (#1896).

    OCCT resolves the relationship only as a complex entity of exactly the parts
    ``REPRESENTATION_RELATIONSHIP``, ``REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION`` and
    ``SHAPE_REPRESENTATION_RELATIONSHIP``. With another part, for example
    ``GEOMETRIC_REPRESENTATION_RELATIONSHIP``, it drops the component; from a simple
    ``REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION`` it leaves the transformation out. A
    relationship that places no component does not change the shape and is not reported, and
    neither is one without a transformation. ``placed`` holds the components that another
    relationship places (:func:`_placed_components`): OCCT skips an unresolved relationship of
    such a component, but a simple one can replace the right placement.
    """
    relationship = component.RepresentationRelation()
    if relationship is None:
        if id(component.RepresentedProductRelation()) in placed:
            return []
        return [
            "the relationship that places the component is missing or OCCT does not resolve it "
            "(for example a complex entity with an extra part), so OCCT drops the component"
        ]
    if isinstance(
        relationship, StepRepr_RepresentationRelationshipWithTransformation
    ) and not isinstance(relationship, StepRepr_ShapeRepresentationRelationshipWithTransformation):
        return [
            "the relationship that places the component is a simple "
            "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION, not one that is also a "
            "SHAPE_REPRESENTATION_RELATIONSHIP, so OCCT leaves the transformation out"
        ]
    return []


def _relationship_problems(
    relationship: StepRepr_RepresentationRelationshipWithTransformation,
) -> list[str]:
    """What OCCT applies wrong in the transformation of an assembly placement (#1866)."""
    operator = relationship.TransformationOperator().Value()
    if isinstance(operator, StepGeom_CartesianTransformationOperator3d):
        return _operator_problems(operator)
    if isinstance(operator, StepRepr_ItemDefinedTransformation):
        return [
            f"item {number} of the transformation is {_kind(item)}, not an AXIS2_PLACEMENT_3D, "
            f"so OCCT leaves the transformation out"
            for number, item in ((1, operator.TransformItem1()), (2, operator.TransformItem2()))
            if not isinstance(item, StepGeom_Axis2Placement3d)
        ]
    return [f"the transformation is {_kind(operator)}, which OCCT leaves out"]


def _kind(entity: object) -> str:
    """What ``entity`` is, for a message; OCCT returns ``None`` for one it does not resolve."""
    if entity is None:
        return "missing or not resolved by OCCT"
    if isinstance(entity, StepData_UndefinedEntity):
        return "an entity OCCT does not know (for example one written as a complex entity)"
    return f"a {type(entity).__name__}"


def _operator_problems(operator: StepGeom_CartesianTransformationOperator3d) -> list[str]:
    """What OCCT applies wrong in a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` (#1335, #1896).

    OCCT applies the inverse of a scale, to the translation too, and turns a mirror (axes that
    form a left-handed frame) into a rotation or drops it. When the ``local_origin`` does not
    have three coordinates, it leaves the whole transformation out.

    The scale counts as 1 within :data:`_OPERATOR_SCALE_RTOL`; an omitted scale is 1. The
    frame is left-handed when the determinant of its three axes is negative, an omitted axis
    taking its default from :data:`_DEFAULT_OPERATOR_AXES`. ISO 10303-42 (``base_axis``)
    builds the frame from axis3, then axis1, then axis2 by projection, and projection in that
    order keeps the sign of the determinant. A degenerate frame (determinant 0, for example
    two parallel axes) is not reported here. ISO takes (0,1,0) instead of (1,0,0) for an
    omitted axis1 when axis3 is along x; that case is not modeled and gives a determinant of
    0 here, and OCCT finds no transferable shape in such a file.
    """
    problems: list[str] = []
    origin = operator.LocalOrigin()
    if origin is None or origin.NbCoordinates() != 3:
        kind = (
            _kind(None) if origin is None else f"a point with {origin.NbCoordinates()} coordinates"
        )
        problems.append(
            f"the origin of the transformation is {kind}, not a 3D point, so OCCT leaves the "
            f"transformation out"
        )
    if operator.HasScale() and not math.isclose(
        operator.Scale(), 1.0, rel_tol=_OPERATOR_SCALE_RTOL
    ):
        problems.append(
            f"the transformation scales by {operator.Scale()!r}, which OCCT applies inverted"
        )
    axes = (
        _operator_axis(operator.Axis1() if operator.HasAxis1() else None, 0),
        _operator_axis(operator.Axis2() if operator.HasAxis2() else None, 1),
        _operator_axis(operator.Axis3() if operator.HasAxis3() else None, 2),
    )
    if _determinant(*axes) < 0.0:
        problems.append(
            "the axes of the transformation form a left-handed frame (a mirror), which OCCT "
            "does not apply"
        )
    return problems


def _operator_axis(direction: StepGeom_Direction | None, position: int) -> tuple[float, ...]:
    """The direction ratios of an operator axis, or the default axis at ``position``.

    A direction without three ratios (a 2D direction in a 3D operator) counts as omitted.
    """
    if direction is None or direction.NbDirectionRatios() != 3:
        return _DEFAULT_OPERATOR_AXES[position]
    return tuple(direction.DirectionRatiosValue(number) for number in (1, 2, 3))


def _determinant(a: tuple[float, ...], b: tuple[float, ...], c: tuple[float, ...]) -> float:
    """The determinant of the 3x3 matrix with rows ``a``, ``b`` and ``c``."""
    return (
        a[0] * (b[1] * c[2] - b[2] * c[1])
        - a[1] * (b[0] * c[2] - b[2] * c[0])
        + a[2] * (b[0] * c[1] - b[1] * c[0])
    )


# Part 21 tokens that matter for references (ISO 10303-21): a string (an apostrophe inside it
# is doubled), a comment, an instance name followed by ``=`` (the start of an entity
# instance), any other instance name (a reference), and the ``;`` that ends an instance.
_PART21_TOKEN = re.compile(rb"'(?:[^']|'')*'|/\*.*?\*/|#([0-9]+)\s*=|#([0-9]+)|;", re.DOTALL)


def _instance_references(data: bytes) -> dict[int, list[int]]:
    """The instance names each entity instance in Part 21 ``data`` references, in file order.

    Strings and comments are skipped, so a ``#`` inside them is not a reference. Header
    entities have no instance name and are not listed.
    """
    references: dict[int, list[int]] = {}
    current: list[int] | None = None
    for match in _PART21_TOKEN.finditer(data):
        name, reference = match.group(1), match.group(2)
        if name is not None:
            current = references.setdefault(int(name), [])
        elif reference is not None:
            if current is not None:
                current.append(int(reference))
        elif match.group(0) == b";":
            current = None
    return references


def _reference_cycle(
    references: dict[int, list[int]], wanted: Callable[[list[int]], bool]
) -> list[int] | None:
    """A cycle of instance names in ``references`` (first name repeated at the end), or None.

    An iterative depth-first search, so a long chain of references cannot exhaust Python's
    recursion limit. Each reference back to an instance on the current path closes a cycle;
    the first such cycle for which ``wanted`` is true is returned.
    """
    on_path: dict[int, int] = {}  # instance name -> position on the current path
    done: set[int] = set()
    for root in references:
        if root in done:
            continue
        path = [root]
        on_path[root] = 0
        pending = [iter(references[root])]
        while pending:
            child = next(pending[-1], None)
            if child is None:
                pending.pop()
                done.add(path[-1])
                del on_path[path.pop()]
                continue
            if child in on_path:
                cycle = [*path[on_path[child] :], child]
                if wanted(cycle):
                    return cycle
                continue
            if child in done or child not in references:
                continue
            on_path[child] = len(path)
            path.append(child)
            pending.append(iter(references[child]))
    return None


def _shape_reference_cycle(file_path: Path, model: StepData_StepModel) -> str | None:
    """Describe a reference cycle through an entity of :data:`_SHAPE_GRAPH_TYPES`, if any.

    The k-th entity instance in the file is entity k of ``model``. When the counts differ
    (which the parser would normally report as a syntax error first), every cycle is
    reported, because the entity types are not known.
    """
    references = _instance_references(file_path.read_bytes())
    typed = len(references) == model.NbEntities()
    position = {name: index for index, name in enumerate(references, start=1)}

    def through_shape_item(cycle: list[int]) -> bool:
        return not typed or any(
            isinstance(model.Value(position[name]), _SHAPE_GRAPH_TYPES) for name in cycle
        )

    cycle = _reference_cycle(references, through_shape_item)
    if cycle is None:
        return None
    labels = [
        f"#{name} ({type(model.Value(position[name])).__name__})" if typed else f"#{name}"
        for name in cycle
    ]
    return "reference cycle " + " -> ".join(labels)


def _shape_contexts(reader: STEPControl_Reader) -> list[StepRepr_RepresentationContext | None]:
    """Distinct contexts referenced by the shape representations of the file.

    OCCT converts the coordinates of each shape representation with the unit of the context
    it references; a context no shape representation references does not affect the shape.
    """
    model = reader.StepModel()
    contexts: list[StepRepr_RepresentationContext | None] = []
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        if not isinstance(entity, StepShape_ShapeRepresentation):
            continue
        context = entity.ContextOfItems()
        # OCP returns the same Python object for the same OCCT entity while it is alive (the
        # list keeps it alive). ``model.Number`` cannot be used: it returned 0 for every
        # entity with the OCP build in uv.lock.
        # A shape representation whose context OCCT could not resolve (``None``, e.g. a
        # complex entity of an unregistered combination) has no usable unit either.
        if context is None or not any(context is seen for seen in contexts):
            contexts.append(context)
    return contexts


class _InvalidLengthFactorError(Exception):
    """OCCT computed a length unit factor that is zero, negative or not finite."""

    def __init__(self, factor_mm: float) -> None:
        super().__init__(factor_mm)
        self.factor_mm = factor_mm


def _length_factor_mm(context: StepRepr_RepresentationContext | None) -> float | None:
    """The length unit of a context in millimeters as OCCT computes it; None without a unit."""
    if not isinstance(context, _UNIT_CONTEXT_TYPES):
        return None
    units = STEPConstruct_UnitContext()
    # The status is ignored on purpose: it is not 0 when the context also assigns a unit
    # other than a length or an angle (e.g. a mass), yet OCCT applies LengthFactor() then.
    units.ComputeFactors(context.GlobalUnitAssignedContext())
    return units.LengthFactor() if units.LengthDone() else None


def _declared_length_unit(reader: STEPControl_Reader) -> StepLengthUnit:
    """Find the length unit of the geometric contexts the shapes in a parsed STEP file use.

    A context assigns a unit with or without an uncertainty block; OCCT parses the two forms
    as different classes (:data:`_UNIT_CONTEXT_TYPES`) and applies the unit in both. OCCT
    computes the conversion factor of each context's unit (SI units with a prefix and
    conversion-based units such as the inch) as millimeters per file unit.

    Raises:
        _InvalidLengthFactorError: OCCT computed the length factor of a context, but it is
            zero, negative or not finite.
    """
    factors_mm: list[float] = []
    undeclared = 0
    for context in _shape_contexts(reader):
        factor_mm = _length_factor_mm(context)
        if factor_mm is None:
            undeclared += 1
            continue
        # OCCT applies a computed factor in the transfer whatever its value, so a zero,
        # negative or non-finite one is not an undeclared unit: scaling the shape again with
        # the assumed unit would give it the wrong size (#1198).
        if not (math.isfinite(factor_mm) and factor_mm > 0):
            raise _InvalidLengthFactorError(factor_mm)
        factors_mm.append(factor_mm)
    if not factors_mm:
        return StepLengthUnit(name="mm", scale_to_m=mm_to_m(1.0), declared=False)
    scale_to_m = mm_to_m(factors_mm[0])
    consistent = all(
        math.isclose(factor, factors_mm[0], rel_tol=_UNIT_MATCH_RTOL) for factor in factors_mm
    )
    return StepLengthUnit(
        name=_unit_name(scale_to_m, reader),
        scale_to_m=scale_to_m,
        consistent=consistent,
        partly_declared=undeclared > 0,
    )


def _assign_missing_units(reader: STEPControl_Reader) -> list[StepShape_ShapeRepresentation]:
    """Give the shape representations without a length unit one, before the transfer (#2295).

    Left alone, OCCT handles a context without units in two ways, both without a message. One it
    does not resolve (``ContextOfItems`` is ``None``, for example the complex entity
    ``( GEOMETRIC_REPRESENTATION_CONTEXT(3) REPRESENTATION_CONTEXT(...) )``) makes it drop the
    component of an assembly, and read the positions in an assembly as meters. With one it does
    resolve, it goes on with the unit it used last. So the unit is set here:

    - A representation that only places other shapes gets the unit of the nearest shape it is
      tied to (by a relationship or a ``MAPPED_ITEM``) that declares one: its numbers are
      positions of parts. Without such a shape it gets the first unit the file declares.
    - One with geometry of its own that others place with a ``MAPPED_ITEM`` gets the unit of
      those, if they agree.
    - Any other one is read as meters. So is everything in a file that declares no unit at all;
      the caller then scales the whole shape.

    A context with units but without a length keeps its angle units; OCCT reads it as meters.

    Returns:
        The representations with geometry of their own whose numbers are read as meters.
    """
    model = reader.StepModel()
    representations = [
        entity
        for index in range(1, model.NbEntities() + 1)
        if isinstance(entity := model.Value(index), StepShape_ShapeRepresentation)
    ]
    # By the ``id`` of the representation or context; the lists and the model keep them alive.
    contexts = {id(shape): shape.ContextOfItems() for shape in representations}
    factors_mm = {id(context): _length_factor_mm(context) for context in contexts.values()}
    declared = [context for context in contexts.values() if factors_mm[id(context)] is not None]
    placed_by: dict[int, list[int]] = {}
    tied: dict[int, list[int]] = {}
    ties = [
        (entity.Rep1(), entity.Rep2())
        for index in range(1, model.NbEntities() + 1)
        if isinstance(entity := model.Value(index), StepRepr_RepresentationRelationship)
    ]
    for shape in representations:
        for _item, mapped in _mapped_items(shape):
            placed_by.setdefault(id(mapped), []).append(id(shape))
            ties.append((shape, mapped))
    for first, second in ties:
        if id(first) in contexts and id(second) in contexts:
            tied.setdefault(id(first), []).append(id(second))
            tied.setdefault(id(second), []).append(id(first))

    meters = _meter_context()
    factors_mm[id(meters)] = _length_factor_mm(meters)
    # The context each representation is read with, for those where it is known.
    settled = {
        key: context for key, context in contexts.items() if factors_mm[id(context)] is not None
    }
    in_meters: list[StepShape_ShapeRepresentation] = []
    pending: list[StepShape_ShapeRepresentation] = []
    for shape in representations:
        if id(shape) in settled:
            continue
        if declared and not _has_own_geometry(shape):
            nearest = next(
                (
                    contexts[near]
                    for near in _by_distance(id(shape), tied)
                    if factors_mm[id(contexts[near])] is not None
                ),
                declared[0],
            )
            settled[id(shape)] = nearest
            shape.SetContextOfItems(nearest)
        elif isinstance(contexts[id(shape)], _UNIT_CONTEXT_TYPES):
            settled[id(shape)] = contexts[id(shape)]
            in_meters.append(shape)
        else:
            pending.append(shape)
    while pending:
        # Those whose placing representations are all settled. A reference cycle was rejected
        # before, so there is one; the rest is read as meters if there is none.
        ready = [
            shape
            for shape in pending
            if all(placing in settled for placing in placed_by.get(id(shape), ()))
        ] or pending
        for shape in ready:
            placing_contexts = [
                settled.get(placing, meters) for placing in placed_by.get(id(shape), ())
            ]
            # ``None`` is the factor of a context with units but without a length.
            agreed = len({factors_mm[id(context)] for context in placing_contexts}) == 1
            context = placing_contexts[0] if agreed else meters
            shape.SetContextOfItems(context)
            settled[id(shape)] = context
            if context is meters or factors_mm[id(context)] is None:
                in_meters.append(shape)
        pending = [shape for shape in pending if id(shape) not in settled]
    return in_meters


def _by_distance(start: int, tied: dict[int, list[int]]) -> Iterator[int]:
    """Everything ``tied`` connects to ``start``, the nearest first, without ``start``."""
    found = {start}
    order = [start]
    for key in order:  # grows while it runs
        for near in tied.get(key, ()):
            if near not in found:
                found.add(near)
                order.append(near)
                yield near


def _has_own_geometry(representation: StepRepr_Representation) -> bool:
    """Whether a representation holds more than placements and mapped items."""
    return any(
        not isinstance(representation.ItemsValue(number), (StepGeom_Placement, StepRepr_MappedItem))
        for number in range(1, representation.NbItems() + 1)
    )


def _meter_context() -> StepGeom_GeometricRepresentationContextAndGlobalUnitAssignedContext:
    """A 3D geometric context in meters, radians and steradians.

    The angle units matter: OCCT reads the angle of a cone in degrees when a context declares
    units but no angle, and in radians when it declares no units at all.
    """
    # The prefix is not used: ``Init`` takes one, but its first argument says there is none.
    no_prefix = (False, StepBasic_SiPrefix.StepBasic_spMilli)
    meter = StepBasic_SiUnitAndLengthUnit()
    meter.Init(*no_prefix, StepBasic_SiUnitName.StepBasic_sunMetre)
    radian = StepBasic_SiUnitAndPlaneAngleUnit()
    radian.Init(*no_prefix, StepBasic_SiUnitName.StepBasic_sunRadian)
    steradian = StepBasic_SiUnitAndSolidAngleUnit()
    steradian.Init(*no_prefix, StepBasic_SiUnitName.StepBasic_sunSteradian)
    units = HArray1_StepBasic_NamedUnit(1, 3)
    for number, named_unit in enumerate((meter, radian, steradian), start=1):
        units.SetValue(number, named_unit)
    context = StepGeom_GeometricRepresentationContextAndGlobalUnitAssignedContext()
    context.Init(TCollection_HAsciiString(""), TCollection_HAsciiString(""), 3, units)
    return context


def _unit_name(scale_to_m: float, reader: STEPControl_Reader) -> str:
    """Short name of a known unit, else the name the file uses, else the scale itself."""
    for unit in LENGTH_UNITS:
        if math.isclose(scale_to_m, length_unit_scale_to_m(unit), rel_tol=_UNIT_MATCH_RTOL):
            return unit
    names = _file_length_unit_names(reader)
    if len(names) == 1:
        return names[0].lower()
    return f"{scale_to_m:.12g} m"


def _file_length_unit_names(reader: STEPControl_Reader) -> list[str]:
    try:
        from OCP.collections import Sequence_TCollection_AsciiString as Sequence
    except ImportError:  # the sequence type lives elsewhere in older OCP builds
        return []
    lengths, angles, solid_angles = Sequence(), Sequence(), Sequence()
    reader.FileUnits(lengths, angles, solid_angles)
    return sorted({lengths.Value(i).ToCString() for i in range(1, lengths.Length() + 1)})


def write_step(
    shape: TopoDS_Shape,
    path: str | Path,
    schema: StepSchema = "AP214",
    timestamp: str = STEP_DEFAULT_TIMESTAMP,
    *,
    verify: bool = False,
    header_file_name: str | None = None,
) -> None:
    """Write ``shape`` (in meters) to a STEP file in millimeters.

    Args:
        shape: the shape to export, in meters.
        path: the output file; its parent directory must exist (otherwise
            :class:`FileNotFoundError` or :class:`NotADirectoryError`, see Raises).
        schema: ``"AP214"`` or ``"AP242"``. The OCCT ``write.step.schema`` value is
            ``AP214IS`` for AP214 and ``AP242DIS`` for AP242, the Draft International
            Standard version of AP242 (OCCT user guide, "Setting the translation
            parameters"). The header does not contain the token ``AP242DIS``.
        timestamp: the FILE_NAME time stamp, ``YYYY-MM-DDThh:mm:ss`` (ISO 8601, no time
            zone, as STEP Part 21 requires). It must be a real date and time: year 0001 to
            9999, month 01 to 12, a day that exists in that month, hour 00 to 23, minute
            and second 00 to 59.
            The default is a fixed value, not the current time, so exporting the same shape
            twice gives identical bytes.
        verify: read the written file back (before it is moved into place) and compare it
            with ``shape`` with :func:`verify_step_file`: valid, same number of solids, shells and
            faces, volume and area within :data:`STEP_VERIFY_RTOL`, and the center of
            mass and inertia matrix (position and orientation) within the tolerances described at
            :data:`STEP_VERIFY_RTOL` (for a shape without volume, those of its surface; see
            :func:`verify_step_file` for what is not checked). On a mismatch, or when the file
            cannot be read back, :class:`StepVerificationError` is raised and the target is
            left untouched. A
            shape with a face outside any shell is rejected with :class:`ValueError` before
            anything is written, because the read-back wraps that face in a shell.
        header_file_name: the file name written to the FILE_NAME header; ``None`` means
            the final name of ``path``. Use it when ``path`` is a temporary file and the
            bytes are stored under another name, e.g. a member of a ``.mrcast`` archive.

    The header is deterministic: the FILE_NAME time stamp is ``timestamp``, the file name
    in FILE_NAME is ``header_file_name`` or else the final name of ``path`` (not the
    temporary file), and the
    process-wide product counter OCCT appends to PRODUCT names is renumbered from 1.

    The FILE_SCHEMA header, as observed with OCCT, reads for AP242::

        FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF {1 0 10303 442 1 1 4 }'));

    and for AP214::

        FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));

    The shape is checked with :func:`mrfoundry.cad.solids.is_valid` first. The file is
    written to a temporary file in the target directory and moved into place with
    :func:`os.replace`, so a failure never leaves a partial file and never touches an
    existing target. If ``path`` is a symbolic link, the link is kept and the file it
    points to is written (a dangling link gets its target created); the temporary file
    then goes in that file's directory. The FILE_NAME header still holds the final name
    of ``path`` (the link), unless ``header_file_name`` is given.

    The temporary file is ``fsync``-ed before it is moved into place, as ``save_project``
    does, so a crash right after the rename cannot leave ``path`` empty or truncated. The
    folder itself is not synced, so after a power loss the rename may be lost and ``path``
    may keep its old contents.

    An existing regular file that is replaced (through a symbolic link, the link target)
    keeps its permission bits (not set-user-ID, set-group-ID or sticky), owner and group as
    far as the process may set them, as ``save_project`` does (see
    :func:`~mrfoundry.project.archive.keep_owner_and_mode`). If the group is not kept, the new
    group gets no more than the old bits for others (``0o660`` becomes ``0o600``). A read-only
    file is replaced and stays read-only. A process that may not keep the owner and replaces
    another user's ``0o600`` file leaves a ``0o600`` file of its own, which the original owner
    cannot read. The temporary file is set to ``0o600`` right after it is created, where the
    file system allows it, and gets its final mode just before it is moved into place. A new
    file follows the umask. On Windows nothing is copied.

    The OCCT writer is configured through process-wide parameters. They are restored
    after the call; access to them is serialized with a module-level lock.

    Raises:
        ValueError: unsupported schema, a malformed time stamp or one that is not a real
            date and time, a shape that is null or has no geometry at all (for example
            an empty compound), or, with ``verify``, a shape with a face that is not in a
            shell (a free face, alone or next to a solid; the read-back could never match).
            Nothing is written.
        InvalidShapeError: the shape fails the OCCT validity check.
        StepError: OCCT fails to translate or write the shape.
        StepVerificationError: ``verify`` is true and the file cannot be read back or differs
            from ``shape``.
        IsADirectoryError: ``path`` is an existing directory. Nothing is written.
        FileNotFoundError: the parent directory of ``path`` does not exist, or ``path`` is
            a symbolic link whose target's folder does not exist (the error names
            ``path``). Nothing is written.
        NotADirectoryError: the parent of ``path`` exists but is not a directory, or
            ``path`` is a symbolic link whose target's parent is not a directory (the error
            names ``path``). Nothing is written.
        OSError: ``path`` is a symbolic link that loops (``errno.ELOOP``), the status of the
            file to replace cannot be read, or the temporary file cannot be created, written,
            given the mode of the replaced file, synced or moved into place (for example no
            permission or a full disk). The class and ``errno`` are those of the operating
            system's error, and ``filename`` is ``path``, never the temporary file. An error
            without ``errno`` has ``path`` in its text only.
    """
    if schema not in _OCCT_SCHEMA:
        raise ValueError(f"unsupported STEP schema {schema!r}; use one of {sorted(_OCCT_SCHEMA)}")
    _check_timestamp(timestamp)
    if shape.IsNull():
        raise ValueError("cannot write an empty shape")
    if not _has_geometry(shape):
        raise ValueError(
            "cannot write a shape with no geometry (its bounding box is void), for example "
            "an empty compound or a compound with only empty shells or solids"
        )
    if not is_valid(shape):
        raise InvalidShapeError(
            "refusing to export an invalid shape to STEP (BRepCheck_Analyzer found errors); "
            "repair the geometry first"
        )
    if verify and _has_free_face(shape):
        raise ValueError(
            "cannot verify a STEP export of a shape with faces that are not in a shell or "
            "solid: the STEP reader wraps such faces in a shell, so the read-back cannot "
            "match; put the faces in a shell or write with verify=False"
        )

    file_path = Path(path)
    _check_target_path(file_path)
    target = _resolve_write_target(file_path)
    name = file_path.name if header_file_name is None else header_file_name
    # Created before the translation, which can take seconds: a folder that cannot be written
    # is reported at once.
    try:
        existing = existing_regular_file(target)
        fd, temp_name = create_temp_file(
            target.parent, prefix=_temp_prefix(target.name), suffix=_TEMP_SUFFIX
        )
    except OSError as error:
        raise _write_error(error, file_path) from error
    try:
        try:
            if existing is not None:
                # The final mode comes last, because it may stop the owner from reading the
                # file back. Until then the file is private, because the replaced one can be.
                # Best effort: ``keep_owner_and_mode`` reports an error that must stop the export.
                with contextlib.suppress(OSError):
                    os.fchmod(fd, _PRIVATE_MODE)
        finally:
            os.close(fd)
        content = _step_file_bytes(shape, file_path, schema, timestamp, name)
        Path(temp_name).write_bytes(content)
        if verify:
            verify_step_file(shape, temp_name)
        if existing is not None:
            # Read again: the user may have changed the mode during the translation.
            existing = existing_regular_file(target) or existing
        # Open for writing, because Windows does not sync a read-only descriptor. "ab" keeps
        # the content and, unlike "r+b", works when the umask removes the owner's read bit.
        with open(temp_name, "ab") as file:
            if existing is not None:
                keep_owner_and_mode(file.fileno(), existing)
            # The bytes must be on disk before the rename makes them the STEP file.
            os.fsync(file.fileno())
        os.replace(temp_name, target)
    except BaseException as error:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        if isinstance(error, StepVerificationError):
            message = str(error).replace(temp_name, str(file_path))
            raise StepVerificationError(message) from error
        if isinstance(error, OSError):
            raise _write_error(error, file_path, temp_name) from error
        raise


def _write_error(error: OSError, file_path: Path, temp_name: str | None = None) -> OSError:
    """An error like ``error`` that names ``file_path`` instead of the temporary file."""
    reason = error.strerror or str(error)  # some errors have only a text
    if temp_name is not None:
        reason = reason.replace(temp_name, str(file_path))
    if error.errno is None:
        # Only a text: with a ``filename``, ``OSError`` would print "[Errno None]" before it.
        return type(error)(f"cannot write the STEP file {file_path}: {reason}")
    return type(error)(error.errno, f"cannot write the STEP file: {reason}", str(file_path))


def _resolve_write_target(file_path: Path) -> Path:
    """Return the file a write to ``file_path`` must replace, following symbolic links.

    ``os.replace`` replaces a symbolic link itself, so a write through a link would turn
    the link into a regular file and leave the linked file unchanged. Writing to the
    link's target instead keeps the link and updates the file it points to; a dangling
    link gets its target created. The temporary file then goes in the target's
    directory, so the rename stays on one file system and atomic. This is the rule
    ``save_project`` in ``mrfoundry.project.archive`` follows.

    The folder of the link's target is checked too, so a dangling link into a missing
    folder raises an error naming ``file_path`` instead of the temporary file.

    Raises:
        OSError: ``file_path`` is a symbolic link that loops (``errno.ELOOP``).
        FileNotFoundError: the folder of the link's target does not exist.
        NotADirectoryError: the parent of the link's target exists but is not a directory.
    """
    target = Path(os.path.realpath(file_path))
    if target.is_symlink():
        # ``realpath`` stops at a link loop and returns a path that is still a link.
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), os.fspath(file_path))
    parent = target.parent
    if not parent.exists():
        raise FileNotFoundError(
            errno.ENOENT,
            f"cannot write a STEP file: the folder {str(parent)!r} of its link target "
            "does not exist",
            str(file_path),
        )
    if not parent.is_dir():
        raise NotADirectoryError(
            errno.ENOTDIR,
            f"cannot write a STEP file: the parent {str(parent)!r} of its link target "
            "is not a directory",
            str(file_path),
        )
    return target


def _check_target_path(file_path: Path) -> None:
    """Reject a STEP target that cannot be written, before any temporary file is created.

    The error says what is wrong with ``file_path`` itself. The check is not atomic: if the
    file system changes between it and the write, :func:`write_step` reports the later error
    of the operating system.

    Raises:
        IsADirectoryError: ``file_path`` is an existing directory.
        FileNotFoundError: the parent directory of ``file_path`` does not exist.
        NotADirectoryError: the parent of ``file_path`` exists but is not a directory.
    """
    if file_path.is_dir():
        raise IsADirectoryError(
            errno.EISDIR, "cannot write a STEP file: the target is a directory", str(file_path)
        )
    parent = file_path.parent
    if not parent.exists():
        raise FileNotFoundError(
            errno.ENOENT,
            f"cannot write a STEP file: its folder {str(parent)!r} does not exist",
            str(file_path),
        )
    if not parent.is_dir():
        raise NotADirectoryError(
            errno.ENOTDIR,
            f"cannot write a STEP file: its parent {str(parent)!r} is not a directory",
            str(file_path),
        )


def _has_free_face(shape: TopoDS_Shape) -> bool:
    """Whether ``shape`` has a face that is not inside a shell (a free face).

    OCCT reads such a face back from STEP wrapped in a shell, so the shell and face counts of
    the read-back never match ``shape``. A face inside a shell or solid is not free.
    """
    return bool(TopExp_Explorer(shape, TopAbs_FACE, TopAbs_SHELL).More())


def _has_geometry(shape: TopoDS_Shape) -> bool:
    """Whether ``shape`` has any geometry, i.e. a bounding box that is not void.

    The box is void for an empty compound (also a nested one) and for an empty shell or
    solid. OCCT writes such a shape as a STEP file without geometry, and the bounding box of
    the read-back check raises ``Standard_ConstructionError: Bnd_Box is void`` on it, so
    :func:`write_step` and :func:`verify_step_file` reject it first. An unbounded face or
    edge has an open, not a void, box and is not rejected here.
    """
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    return not box.IsVoid()


def _mass_properties(
    shape: TopoDS_Shape, *, of_surface: bool = False
) -> tuple[tuple[float, float, float], list[float], float]:
    """Center of mass, inertia matrix (row-major) and bounding-box diagonal.

    The first two are those of the volume of ``shape``, or of its faces with ``of_surface``.
    """
    properties = GProp_GProps()
    if of_surface:
        BRepGProp.SurfaceProperties_s(shape, properties)
    else:
        BRepGProp.VolumeProperties_s(shape, properties)
    center = properties.CentreOfMass()
    inertia = properties.MatrixOfInertia()
    return (
        (center.X(), center.Y(), center.Z()),
        [inertia.Value(row, column) for row in (1, 2, 3) for column in (1, 2, 3)],
        _bounding_box_diagonal_m(shape),
    )


def _bounding_box_diagonal_m(shape: TopoDS_Shape) -> float:
    """The diagonal of the bounding box of the faces of ``shape`` in meters.

    Only the faces have the volume, area, center of mass and inertia matrix that the
    tolerances scaled with this size are for, so only they are measured: an infinite
    construction line next to a solid would open the box, and OCCT puts the corners of an open
    box at its own "infinite" value, which made the tolerances too large to fail (#1866). A
    shape without faces is measured whole.
    """
    box = Bnd_Box()
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        BRepBndLib.Add_s(faces.Current(), box)
        faces.Next()
    if box.IsVoid():
        BRepBndLib.Add_s(shape, box)
    return float(box.CornerMin().Distance(box.CornerMax()))


def _no_volume_bound_m3(shape: TopoDS_Shape, signature: ShapeSignature) -> float | None:
    """Volume bound of a shape without volume, or ``None`` when ``shape`` has a volume.

    OCCT gives a flat open shell a volume of zero or of rounding noise, depending on its
    position and orientation, so the volume is compared with area times diagonal and not
    with zero. A shape with a solid always counts as having a volume, however thin it is.
    """
    if signature.solids:
        return None
    bound_m3 = STEP_VERIFY_RTOL * signature.area_m2 * _bounding_box_diagonal_m(shape)
    return bound_m3 if abs(signature.volume_m3) <= bound_m3 else None


def _placement_problems(
    shape: TopoDS_Shape, restored: TopoDS_Shape, *, of_surface: bool
) -> list[str]:
    """Differences in position and orientation: center of mass and inertia matrix.

    With ``of_surface`` they are those of the faces, for a shape without volume: OCCT returns
    a center of mass at the origin and a zero inertia matrix for a volume of zero, wherever
    the shape is.
    """
    want_center, want_inertia, diagonal = _mass_properties(shape, of_surface=of_surface)
    got_center, got_inertia, _ = _mass_properties(restored, of_surface=of_surface)
    problems: list[str] = []
    center_tolerance = STEP_VERIFY_RTOL * diagonal
    shift = math.dist(got_center, want_center)
    if shift > center_tolerance:
        problems.append(
            f"center of mass moved by {format_significant(shift, 3)} m "
            f"(tolerance {format_significant(center_tolerance, 3)} m)"
        )
    mass = area_m2(shape) if of_surface else abs(volume_m3(shape))
    inertia_tolerance = STEP_VERIFY_RTOL * mass * diagonal**2
    if any(
        abs(got - want) > inertia_tolerance
        for got, want in zip(got_inertia, want_inertia, strict=True)
    ):
        problems.append("inertia matrix differs (shape moved, rotated or mirrored)")
    return problems


def verify_step_file(shape: TopoDS_Shape, path: str | Path) -> ShapeSignature:
    """Read the STEP file ``path`` back and check that it holds ``shape`` (in meters).

    The file must be readable, pass :func:`mrfoundry.cad.solids.is_valid`, have the same
    number of solids, shells and faces as ``shape``, and agree in volume and area within
    :data:`STEP_VERIFY_RTOL`. Position and orientation are checked through the center of
    mass and the inertia matrix about it, within the tolerances described at
    :data:`STEP_VERIFY_RTOL`, so a moved, mirrored or shell-only result fails. For a shape
    without volume, such as a flat open shell, they are those of its surface.

    Not checked: the numbers of edges and vertices, the surface types, and the geometry between
    these integral quantities (a mirror through a plane that leaves the center of mass and all
    second moments unchanged is not seen, nor is a flat open shell with its normal reversed);
    ``passed`` does not mean the geometry is identical. Not reliably checked: the position of
    edges and vertices outside any face (a shape with no faces passes wherever it is), and the
    position of a flat open shell in a shape that also has a volume, because the shell may add
    nothing to the volume properties. The tolerances scale with the box of all faces, so a small
    move of one part passes when another face is far away.

    Returns:
        The signature of the shape read back.

    Raises:
        ValueError: ``shape`` is null or has no geometry at all (for example an empty
            compound), so there is nothing to compare the file with. The file is not read.
        FileNotFoundError: ``path`` does not exist (not wrapped, unlike other read errors).
        IsADirectoryError: ``path`` is a directory, or a symbolic link to one (not wrapped
            either).
        PermissionError: ``path`` cannot be opened for reading (not wrapped either); other
            :class:`OSError` subclasses from checking or opening ``path`` are not wrapped
            either.
        StepVerificationError: the file cannot be read back, the shape read back has no
            geometry (the message names the file), or the file differs from ``shape`` (the
            message lists every difference).
    """
    if shape.IsNull():
        raise ValueError("cannot verify a STEP file against an empty shape")
    if not _has_geometry(shape):
        raise ValueError(
            "cannot verify a STEP file against a shape with no geometry (its bounding box is "
            "void), for example an empty compound or a compound with only empty shells or solids"
        )
    try:
        restored = read_step(path)
    except StepError as exc:
        raise StepVerificationError(f"the STEP file written cannot be read back: {exc}") from exc
    if not _has_geometry(restored):
        raise StepVerificationError(
            f"the STEP file read back has no geometry (its bounding box is void): {Path(path)}"
        )
    problems: list[str] = []
    if not is_valid(restored):
        problems.append("the shape read back fails the OCCT validity check (BRepCheck_Analyzer)")
    expected, actual = shape_signature(shape), shape_signature(restored)
    for label, got_count, want_count in (
        ("solid count", actual.solids, expected.solids),
        ("shell count", actual.shells, expected.shells),
        ("face count", actual.faces, expected.faces),
    ):
        if got_count != want_count:
            problems.append(f"{label} {got_count}, expected {want_count}")
    no_volume_bound_m3 = _no_volume_bound_m3(shape, expected)
    for label, got, want, unit, abs_tol in (
        ("volume", actual.volume_m3, expected.volume_m3, "m3", no_volume_bound_m3 or 0.0),
        ("area", actual.area_m2, expected.area_m2, "m2", 0.0),
    ):
        if not math.isclose(got, want, rel_tol=STEP_VERIFY_RTOL, abs_tol=abs_tol):
            relative = abs(got - want) / abs(want) if want else math.inf
            problems.append(
                f"{label} {format_significant(got, 9)} {unit}, "
                f"expected {format_significant(want, 9)} {unit} "
                f"(relative difference {format_significant(relative, 3)})"
            )
    problems.extend(_placement_problems(shape, restored, of_surface=no_volume_bound_m3 is not None))
    if problems:
        raise StepVerificationError(
            "the STEP file written does not match the solid: "
            + "; ".join(problems)
            + f" (relative tolerance {format_significant(STEP_VERIFY_RTOL)})"
        )
    return actual


def _set_writer_parameter(name: str, value: str) -> None:
    """Set an OCCT writer parameter and check that OCCT accepted it.

    ``SetCVal_s`` returns ``False`` for a value it rejects and leaves the old one in place;
    the value is also read back, so an OCP version that ignores it silently cannot produce
    a file in the wrong schema or unit.
    """
    accepted = Interface_Static.SetCVal_s(name, value)
    actual = Interface_Static.CVal_s(name)
    if not accepted or actual != value:
        raise StepError(
            f"OCCT did not accept {name}={value!r} (SetCVal_s returned {accepted}, "
            f"current value {actual!r}); nothing was written"
        )


def _check_timestamp(timestamp: str) -> None:
    """Raise ``ValueError`` unless ``timestamp`` is a real ``YYYY-MM-DDThh:mm:ss`` date and time.

    The regular expression checks the shape of the text; :meth:`datetime.datetime.fromisoformat`
    then rejects values that do not exist, such as year 0000, month 13, February 30, hour 24
    or second 60.
    """
    if _TIMESTAMP_RE.fullmatch(timestamp) is None:
        raise ValueError(f"timestamp {timestamp!r} is not of the form YYYY-MM-DDThh:mm:ss")
    try:
        datetime.datetime.fromisoformat(timestamp)
    except ValueError as exc:
        raise ValueError(f"timestamp {timestamp!r} is not a valid date and time: {exc}") from None


def _set_header(writer: STEPControl_Writer, timestamp: str, file_name: str) -> None:
    """Set the FILE_NAME time stamp and name (``APIHeaderSection_MakeHeader``).

    OCCT otherwise writes the current time and, as name, ``Open CASCADE Shape Model``. A name
    with characters outside ASCII is written with Part 21 escapes (:func:`_part21_ascii`).
    """
    header = APIHeaderSection_MakeHeader(writer.Model())
    header.SetTimeStamp(TCollection_HAsciiString(timestamp))
    header.SetName(TCollection_HAsciiString(_part21_ascii(file_name)))


def _renumber_products(text: str, base: str) -> str:
    """Renumber the leading product counters ``{base} N`` as 1, 2, ... in file order.

    Equal counters stay equal (``N.k`` suffixes of nested products keep their parent's
    new number), distinct counters stay distinct.
    """
    pattern = re.compile(r"(?<=')" + re.escape(base) + r" (\d+)(?=[.'])")
    numbers: dict[str, int] = {}

    def replace(match: re.Match[str]) -> str:
        number = numbers.setdefault(match.group(1), len(numbers) + 1)
        return f"{base} {number}"

    return pattern.sub(replace, text)


def _normalize_product_index(content: bytes) -> bytes:
    """Make the product counters in PRODUCT names independent of earlier exports.

    OCCT appends a counter (``Open CASCADE STEP translator 8.0 7``) to the product name
    and keeps it in a shared actor for the lifetime of the process
    (``STEPConstruct_ContextTool::NextIndex``); the public API has no way to reset it.
    Without this step the second export in a process differs from the first. The leading
    counters are renumbered 1..n in order of first appearance (see
    :func:`_renumber_products`). The content is decoded and encoded as Latin-1, so every
    other byte is preserved exactly.
    """
    base = Interface_Static.CVal_s("write.step.product.name")
    return _renumber_products(content.decode("latin-1"), base).encode("latin-1")


def _step_file_bytes(
    shape: TopoDS_Shape, file_path: Path, schema: StepSchema, timestamp: str, file_name: str
) -> bytes:
    """The content of the STEP file of ``shape``; ``file_path`` only names it in errors.

    OCCT writes to memory and not to the file: when OCCT cannot write a file it returns a
    status without the reason (a full disk, for example), while Python's own write raises
    the error of the operating system (#1873).
    """
    with _WRITER_LOCK:
        writer = STEPControl_Writer()
        saved = {
            name: Interface_Static.CVal_s(name) for name in ("write.step.schema", "write.step.unit")
        }
        try:
            _set_writer_parameter("write.step.schema", _OCCT_SCHEMA[schema])
            _set_writer_parameter("write.step.unit", _FILE_LENGTH_UNIT)
            # The shape is in meters; the writer converts it to the file unit.
            writer.Model().SetLocalLengthUnit(_SHAPE_UNIT_MM)
            with _occt_messages_silenced():
                transfer_status = writer.Transfer(shape, STEPControl_AsIs)
            if transfer_status != IFSelect_RetDone:
                raise StepError(f"cannot translate shape to STEP {schema}")
            _set_header(writer, timestamp, file_name)
            stream = io.BytesIO()
            with _occt_messages_silenced():
                write_status = writer.WriteStream(stream)
            if write_status != IFSelect_RetDone:
                raise StepError(f"cannot write STEP file: {file_path}")
            return _normalize_product_index(stream.getvalue())
        finally:
            for name, value in saved.items():
                Interface_Static.SetCVal_s(name, value)
