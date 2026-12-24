"""Reading a STEP file with OCCT in the current process, with all checks in their order.

:func:`_read_step_in_process` is the body of :func:`~mrfoundry.cad.step_io.read_step_with_unit`.
It runs in the reader process of :mod:`mrfoundry.cad.step_read_process`, because OCCT can hang or
crash on a damaged file. The check that the file exists and can be opened is here too; the caller
runs it first in its own process.
"""

from __future__ import annotations

import errno
import stat
from dataclasses import dataclass, replace
from pathlib import Path

from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad.step_damage import _reject_damaged_files
from mrfoundry.cad.step_dropped_solids import _dropped_solids, _transfer_losses, _transfer_results
from mrfoundry.cad.step_errors import StepError
from mrfoundry.cad.step_face_sides import transfer_on_right_side
from mrfoundry.cad.step_hidden_bodies import hidden_body_count
from mrfoundry.cad.step_missing_bodies import external_components, lost_solids
from mrfoundry.cad.step_occt import _occt_messages_silenced, _read_by_name_or_stream
from mrfoundry.cad.step_repeated_shapes import (
    overlapping_representations,
    without_repeated_shapes,
)
from mrfoundry.cad.step_shape_graph import _ShapeGraph
from mrfoundry.cad.step_units import (
    _SHAPE_UNIT_MM,
    StepLengthUnit,
    _declared_length_unit,
    _InvalidLengthFactorError,
    _replace_unresolved_contexts,
    _scaled,
    _some_numbers_in_meters,
)
from mrfoundry.core.units import length_unit_scale_to_m

# ``stat`` errors that mean "there is no file at this path", as in ``pathlib``'s own
# ``is_file``: a missing file or folder, a path through a regular file, a symbolic link loop.
# The Windows codes are ERROR_NOT_READY, ERROR_INVALID_NAME and ERROR_CANT_RESOLVE_FILENAME.
_STAT_NOT_FOUND_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
_STAT_NOT_FOUND_WINERRORS = frozenset({21, 123, 1921})


@dataclass(frozen=True)
class StepFindings:
    """What the user should know about a STEP file that was read."""

    hidden_bodies: int = 0
    """The number of bodies in the shape that are hidden in CAD
    (:func:`~mrfoundry.cad.step_hidden_bodies.hidden_body_count`)."""
    overlapping_representations: tuple[str, ...] = ()
    """Pairs of representations that may show the same part
    (:func:`~mrfoundry.cad.step_repeated_shapes.overlapping_representations`)."""


def _existing_step_file(path: str | Path) -> Path:
    """``path`` as a :class:`Path`; raise the errors of ``read_step`` if it is no file.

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
) -> tuple[TopoDS_Shape, StepLengthUnit, StepFindings]:
    """Read a STEP file with OCCT in this process, without a time limit.

    The body of :func:`~mrfoundry.cad.step_io.read_step_with_unit`, run in its reader process
    (:func:`~mrfoundry.cad.step_read_process._serve_step_reads`); the arguments and errors are the
    same. The return value has the findings for the user as a third part.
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
    if unit.partly_declared or not unit.declared:
        _replace_unresolved_contexts(reader)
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
    # Also holds the readers that are no longer used, until this function returns.
    checked = transfer_on_right_side(reader, _SHAPE_UNIT_MM, file_path)
    if checked.reader is not reader:
        reader = checked.reader
        shape = reader.OneShape()
    entities, built = _transfer_results(reader)
    if unit.partly_declared and _some_numbers_in_meters(entities, built):
        unit = replace(unit, partly_in_meters=True)
    dropped = _dropped_solids(entities, built, file_path)
    if dropped:
        raise StepError(
            f"STEP file has solids of a type OCCT does not translate ({len(dropped)} found, "
            f"first: {dropped[0]}); the geometry would be incomplete: {file_path}"
        )
    graph = _ShapeGraph(entities, built, file_path)
    external = external_components(graph)
    if external:
        raise StepError(
            f"STEP file has components whose shape is in another file ({len(external)} found, "
            f"first: {external[0]}); their geometry is not in this file, so export the assembly "
            f"as one file: {file_path}"
        )
    lost = lost_solids(graph)
    if lost:
        raise StepError(
            f"STEP file has solids behind entities OCCT does not follow ({len(lost)} found, "
            f"first: {lost[0]}); the geometry would be incomplete: {file_path}"
        )
    shape = without_repeated_shapes(reader, graph, shape)
    findings = StepFindings(hidden_body_count(graph), overlapping_representations(reader, graph))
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
    return shape, unit, findings
