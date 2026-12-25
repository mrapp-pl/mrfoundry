"""STEP import and export.

Shapes inside mrFOUNDRY are in meters (SI, AGENTS.md rule 1). STEP files are written in
millimeters, the unit CAD programs expect. The conversion happens only at the import/export
boundary, in this module and the ones it uses:

- :func:`read_step` tells the OCCT reader to return the shape in meters, whatever length
  unit the file declares. :func:`read_step_with_unit` also reports that unit.
- :func:`write_step` tells the OCCT writer that the shape is in meters and that the file
  must be written in millimeters.

OCCT reads a STEP file in a separate process with a time limit (:data:`STEP_READ_TIMEOUT_S`):
on some damaged files OCCT's parser hangs or crashes the process (#830), and neither must
take the caller down.

This module holds the public functions and the writing. The reading is in modules of its own:

- :mod:`~mrfoundry.cad.step_read_process`: the reader process and the pipe to it;
- :mod:`~mrfoundry.cad.step_read`: one read in that process, with the order of the checks;
- :mod:`~mrfoundry.cad.step_damage` and :mod:`~mrfoundry.cad.step_placements`: the checks before
  OCCT reads the file;
- :mod:`~mrfoundry.cad.step_dropped_solids`, :mod:`~mrfoundry.cad.step_shape_graph` and
  :mod:`~mrfoundry.cad.step_missing_bodies`: the checks for bodies OCCT left out;
- :mod:`~mrfoundry.cad.step_repeated_shapes`: parts stored in two representations;
- :mod:`~mrfoundry.cad.step_hidden_bodies`: the bodies that are hidden in CAD;
- :mod:`~mrfoundry.cad.step_units`: the length unit of the file.

:mod:`~mrfoundry.cad.step_errors`, :mod:`~mrfoundry.cad.step_occt` and
:mod:`~mrfoundry.cad.step_entities` hold what several of them share.
"""

from __future__ import annotations

import contextlib
import datetime
import errno
import io
import math
import numbers
import os
import re
import threading
from pathlib import Path
from typing import Literal

from OCP.APIHeaderSection import APIHeaderSection_MakeHeader
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TCollection import TCollection_HAsciiString
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad.solids import ShapeSignature, area_m2, is_valid, shape_signature, volume_m3
from mrfoundry.cad.step_errors import (
    InvalidShapeError,
    StepError,
    StepReadCrashError,
    StepReadTimeoutError,
    StepVerificationError,
)
from mrfoundry.cad.step_occt import _occt_messages_silenced
from mrfoundry.cad.step_read import StepFindings, _existing_step_file
from mrfoundry.cad.step_read_process import _return_step_reader, _shape_from_brep, _take_step_reader
from mrfoundry.cad.step_units import _SHAPE_UNIT_MM, StepLengthUnit
from mrfoundry.core.tempfiles import create_temp_file
from mrfoundry.core.units import format_significant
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
_FILE_LENGTH_UNIT = "MM"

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
            when OCCT did not finish within ``timeout_s``, :class:`StepReadCrashError` when the
            reader process could not start or crashed.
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
            process could not start or crashed. Each names the file.
        ValueError: the file declares no length unit and ``assumed_unit`` is not a known
            length unit, or ``timeout_s`` is not a positive finite number (an ``int`` too
            large to convert to ``float`` included). Any positive finite limit is honored: a
            limit longer than one wait of the platform allows is waited for in several waits.
    """
    return _read_step_with_findings(path, assumed_unit, timeout_s)[:2]


def _read_step_with_findings(
    path: str | Path, assumed_unit: str | None = None, timeout_s: float = STEP_READ_TIMEOUT_S
) -> tuple[TopoDS_Shape, StepLengthUnit, StepFindings]:
    """:func:`read_step_with_unit`, and what the user should know about the file."""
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
    brep, unit, findings = reply
    return _shape_from_brep(brep, file_path), unit, findings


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
        OSError: ``path`` is a symbolic link that loops (``errno.ELOOP``) or a device, a named
            pipe or a socket, which is never replaced (``errno.EINVAL``), the status of the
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

    Use them only to compare a shape with its copy: they come from OCCT's fixed Gauss rule,
    which is inexact for free-form faces (see :func:`mrfoundry.cad.solids.volume_m3`). The
    error is nearly the same on both sides: for 30 bodies written to STEP and read back, 29 of
    them NURBS, both stayed within the tolerances of :func:`verify_step_file` (#2658). The
    adaptive rule took about 10 times as long for them.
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
