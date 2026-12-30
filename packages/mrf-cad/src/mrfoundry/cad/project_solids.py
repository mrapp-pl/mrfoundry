"""STEP solids in the ``cad/`` folder of a ``.mrcast`` project.

``mrfoundry.project`` stores the files under ``cad/`` as opaque bytes. This module turns
an OCCT shape into STEP bytes for that folder and reads it back, using
:func:`~mrfoundry.cad.step_io.write_step` and :func:`~mrfoundry.cad.step_io.read_step`
through a temporary directory. Shapes are in meters, the STEP files in millimeters, as in
:mod:`mrfoundry.cad.step_io`.

The format records no hash for ``cad/`` files, so nothing beyond the ZIP CRC-32 that
:func:`mrfoundry.project.load_project` already checks is verified on read.

Exporting the same shape under the same name twice gives identical bytes:
:func:`~mrfoundry.cad.step_io.write_step` writes a fixed header timestamp and renumbers
the products, so a project saved twice with the same solid is byte-identical. The
FILE_NAME header of a stored file names the file itself, e.g. ``'casting.step'`` for
``cad/casting.step``.
"""

from __future__ import annotations

import errno
import os
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad.solids import is_closed_solid
from mrfoundry.cad.step_io import StepError, StepSchema, read_step_with_unit, write_step
from mrfoundry.core.units import LENGTH_UNITS
from mrfoundry.project import CAD_DIR, LoadedProject, validate_cad_file_name

__all__ = [
    "STEP_SUFFIXES",
    "NotClosedSolidError",
    "add_cad_solid",
    "casting_model_to_cad",
    "read_cad_solid",
    "shape_from_step_bytes",
    "shape_to_step_bytes",
]

STEP_SUFFIXES = frozenset({".step", ".stp"})
"""File suffixes accepted for STEP files, the same as :class:`~mrfoundry.cad.StepReader`."""

_TEMP_STEP_NAME = "solid.step"
"""Name of the temporary file on disk, and the default FILE_NAME of written bytes.

The name given to :func:`shape_to_step_bytes` goes only into the header, never onto the
disk, so a long or unusual archive member name cannot fail as a file name.
"""

_DISK_ERRNOS = frozenset({errno.ENOSPC, errno.EDQUOT, errno.EFBIG, errno.EIO, errno.EROFS})
"""Errors of reading or writing a file that blame the disk it is on.

Python names no file in an error of ``read`` or ``write``. Any other error without a file, such
as too many open files when the STEP reader process starts, is not blamed on the disk.
"""


class NotClosedSolidError(StepError):
    """The shape is not a closed solid.

    Either it contains no SOLID with only closed shells (an open shell or a surface), or
    it has faces or shells outside its solids, which would otherwise be stored with it.
    """


def _has_faces_outside_solids(shape: TopoDS_Shape) -> bool:
    """Return ``True`` when ``shape`` has a shell or face that is not part of a SOLID.

    ``TopExp_Explorer`` with ``TopAbs_SOLID`` as the shape to avoid skips everything under a
    solid, so it finds only loose shells and faces, e.g. a free face in a compound next to
    a closed box.
    """
    return any(
        TopExp_Explorer(shape, kind, TopAbs_SOLID).More() for kind in (TopAbs_SHELL, TopAbs_FACE)
    )


@contextmanager
def _temporary_step_path(task: str) -> Iterator[Path]:
    """Give the path of a STEP file in a new temporary directory, removed afterwards.

    An error of the operating system in the ``with`` block, or while the directory is made or
    removed, is raised again with its class, ``errno`` and reason. It says that ``task``, e.g.
    ``"making the STEP file 'casting.step'"``, failed, and never names the temporary file, which
    the user did not choose. When the folder for temporary files is the cause, for example
    because its disk is full, the message says so and ``filename`` is that folder. Any other
    file the error names, e.g. a working directory the STEP reader cannot enter, is kept.
    """
    folder: str | None = None
    directory: str | None = None
    try:
        folder = tempfile.gettempdir()
        # ``write_step`` names the resolved path in some errors, so use that spelling here too.
        with tempfile.TemporaryDirectory(dir=os.path.realpath(folder)) as directory:
            yield Path(directory) / _TEMP_STEP_NAME
    except OSError as error:
        raise _temporary_step_error(error, task, folder, directory) from error


def _temporary_step_error(
    error: OSError, task: str, folder: str | None, directory: str | None
) -> OSError:
    """The error :func:`_temporary_step_path` raises for ``error``.

    ``folder`` is the folder for temporary files and ``directory`` the new one in it; ``None``
    when the error came before they were known.
    """
    # ``write_step`` puts its target in every error; the system's own error is the cause.
    original = error.__cause__ if isinstance(error.__cause__, OSError) else error
    named = original.filename
    named = os.fsdecode(named) if isinstance(named, (str, bytes)) else None
    reason = error.strerror or str(error)  # some errors have only a text
    if directory is None:
        folder_failed = True
    elif named is not None:
        folder_failed = named.startswith(directory)
    else:
        folder_failed = original.errno in _DISK_ERRNOS or directory in reason
    if directory is not None:
        reason = _without_temporary_path(reason, directory)
    place = " in the folder for temporary files" if folder_failed else ""
    culprit = folder if folder_failed else named
    message = f"{task} failed{place}: {reason}"
    if error.errno is None:
        # Only a text: with a ``filename``, ``OSError`` would print "[Errno None]" before it.
        return type(error)(message if culprit is None else f"{message}: {culprit!r}")
    if culprit is None:
        return type(error)(error.errno, message)
    return type(error)(error.errno, message, culprit)


def _without_temporary_path(text: str, directory: str) -> str:
    """Return ``text`` without the path of the temporary ``directory`` and the file in it."""
    text = text.replace(str(Path(directory) / _TEMP_STEP_NAME), "(temporary file)")
    # Some messages hold the ``repr`` of the folder, which doubles the backslashes on Windows.
    for spelling in (directory, repr(directory)[1:-1]):
        text = text.replace(spelling, "(temporary folder)")
    return text


def shape_to_step_bytes(
    shape: TopoDS_Shape, schema: StepSchema = "AP214", *, file_name: str = _TEMP_STEP_NAME
) -> bytes:
    """Return ``shape`` (in meters) as the bytes of a STEP file in millimeters.

    Args:
        shape: the shape to export, in meters.
        schema: ``"AP214"`` or ``"AP242"``.
        file_name: the name written to the FILE_NAME header, a plain file name without a
            directory, e.g. ``"casting.step"`` for the archive member ``cad/casting.step``.

    Raises:
        ValueError: unsupported schema, empty shape, a shape with a face that is not in a
            shell, or ``file_name`` is not a plain file name.
        StepError: the shape fails the OCCT validity check
            (:class:`~mrfoundry.cad.InvalidShapeError`), OCCT fails to translate or write it,
            or the file cannot be read back or differs from ``shape``
            (:class:`~mrfoundry.cad.StepVerificationError`). The message names ``file_name``.
        OSError: the temporary file cannot be created, written or read, for example because
            the disk is full, or the process that reads STEP files cannot be started. The class
            and ``errno`` are those of the operating system's error. The message names
            ``file_name``, and the folder for temporary files if that is the cause.
    """
    if file_name in {"", ".", ".."} or "/" in file_name or "\\" in file_name:
        msg = f"STEP file name {file_name!r} must be a plain file name without a directory"
        raise ValueError(msg)
    with _temporary_step_path(f"making the STEP file {file_name!r}") as path:
        try:
            write_step(shape, path, schema, verify=True, header_file_name=file_name)
        except StepError as error:
            reason = _without_temporary_path(str(error), str(path.parent))
            raise type(error)(f"cannot make the STEP file {file_name!r}: {reason}") from error
        return path.read_bytes()


def shape_from_step_bytes(
    content: bytes, *, assumed_unit: str | None = None, source: str | None = None
) -> TopoDS_Shape:
    """Read the bytes of a STEP file and return its geometry as one shape in meters.

    Args:
        content: the bytes of the STEP file.
        assumed_unit: the length unit the coordinates are taken in when the file declares
            none; ``None`` means millimeters (see :func:`~mrfoundry.cad.read_step_with_unit`).
        source: the name the error messages give the file, e.g. its archive path
            ``"cad/casting.step"``; ``None`` keeps the path of the temporary file in a
            :class:`~mrfoundry.cad.StepError`.

    Raises:
        StepError: the content cannot be parsed or contains no transferable shape.
        ValueError: the file declares no length unit and ``assumed_unit`` is not a known
            length unit.
        OSError: the temporary file cannot be created, written or read, for example because
            the disk is full, or the process that reads STEP files cannot be started. The class
            and ``errno`` are those of the operating system's error. The message names
            ``source``, and the folder for temporary files if that is the cause.
    """
    name = "a STEP file" if source is None else f"the STEP file {source!r}"
    with _temporary_step_path(f"reading {name}") as path:
        path.write_bytes(content)
        try:
            return read_step_with_unit(path, assumed_unit=assumed_unit)[0]
        except StepError as error:
            if source is None:
                raise
            # Same exception type, but naming the archive member instead of the temporary
            # file, which no longer exists once this function returns.
            raise type(error)(str(error).replace(str(path), source)) from error


def _check_step_name(name: str) -> None:
    validate_cad_file_name(name)
    if PurePosixPath(name).suffix.lower() not in STEP_SUFFIXES:
        msg = f"CAD solid {name!r} must have one of the suffixes {sorted(STEP_SUFFIXES)}"
        raise ValueError(msg)


def _check_new_step_name(files: Mapping[str, bytes], name: str) -> None:
    """Check that ``name`` is a valid STEP file name under ``cad/`` not yet in ``files``."""
    _check_step_name(name)
    if name in files:
        msg = f"project file {name!r} already exists"
        raise ValueError(msg)


def add_cad_solid(
    files: Mapping[str, bytes],
    name: str,
    shape: TopoDS_Shape,
    schema: StepSchema = "AP214",
) -> dict[str, bytes]:
    """Return a copy of the project ``files`` with ``shape`` added as the STEP file ``name``.

    Args:
        files: Data files of a project, as passed to :func:`mrfoundry.project.save_project`.
        name: Archive path of the new file, e.g. ``"cad/casting.step"``.
        shape: The shape to store, in meters.
        schema: ``"AP214"`` or ``"AP242"``.

    Raises:
        UnsafeArchiveError: ``name`` is unsafe (absolute, ``..`` and so on).
        ValueError: ``name`` is not a ``.step``/``.stp`` file under ``cad/``, a file
            with that name is already in ``files``, or the shape is empty or has a face
            that is not in a shell.
        StepError, OSError: the STEP file cannot be made, see :func:`shape_to_step_bytes`.
    """
    _check_new_step_name(files, name)
    content = shape_to_step_bytes(shape, schema, file_name=PurePosixPath(name).name)
    return {**files, name: content}


def read_cad_solid(files: Mapping[str, bytes], name: str) -> TopoDS_Shape:
    """Read the STEP file ``name`` from the project ``files`` as one shape in meters.

    Raises:
        UnsafeArchiveError: ``name`` is unsafe.
        ValueError: ``name`` is not a ``.step``/``.stp`` file under ``cad/``.
        KeyError: ``files`` has no file ``name``.
        StepError: the file cannot be parsed or contains no transferable shape.
        OSError: the temporary file the solid is read through cannot be created, written or
            read, see :func:`shape_from_step_bytes`.
    """
    _check_step_name(name)
    if name not in files:
        msg = f"project has no CAD file {name!r}"
        raise KeyError(msg)
    return shape_from_step_bytes(files[name], source=name)


def casting_model_to_cad(
    loaded: LoadedProject,
    name: str | None = None,
    schema: StepSchema = "AP214",
) -> tuple[str, dict[str, bytes]]:
    """Export the solid of the imported STEP casting model into the project's ``cad/``.

    The model file under ``input/`` is read with :func:`~mrfoundry.cad.read_step_with_unit`,
    which uses the length unit declared in the file, the same as the STEP import
    (:class:`~mrfoundry.cad.StepReader`), and written again with
    :func:`~mrfoundry.cad.write_step`. A file that declares no length unit is read in the
    project's recorded ``original_units`` (the unit requested at import, or millimeters), so
    the solid has the size of the imported surface.

    Args:
        loaded: The project, as returned by :func:`mrfoundry.project.load_project`.
        name: Archive path of the new file; by default ``cad/`` plus the file name of
            the model, e.g. ``input/part.stp`` becomes ``cad/part.stp``.
        schema: ``"AP214"`` or ``"AP242"``.

    Returns:
        The archive path of the new file and a copy of ``loaded.files`` that contains it.

    Raises:
        ValueError: the project has no casting model, the model is not a STEP file, or
            ``name`` is invalid or already taken (see :func:`add_cad_solid`).
        UnsafeArchiveError: ``name`` is unsafe (absolute, ``..`` and so on).
        NotClosedSolidError: the model contains no closed solid, e.g. it is an open shell
            (BRepCheck accepts those, so only a closed solid is stored), or it has faces or
            shells outside its closed solid. Nothing is written and nothing is dropped.
        StepError: the model cannot be read or the solid cannot be written.
        OSError: a temporary file for the model or the solid cannot be created, written or
            read (for example a full disk), see :func:`shape_from_step_bytes` and
            :func:`shape_to_step_bytes`.
    """
    model = loaded.project.casting_model
    if model is None:
        raise ValueError("the project has no casting model")
    source = PurePosixPath(model.path)
    if source.suffix.lower() not in STEP_SUFFIXES:
        msg = (
            f"the casting model {model.path!r} is not a STEP file "
            f"(expected one of the suffixes {sorted(STEP_SUFFIXES)})"
        )
        raise ValueError(msg)
    target = name if name is not None else f"{CAD_DIR}{source.name}"
    # Check the target before the model is read: a bad name fails fast and is not
    # hidden behind an error about the model.
    _check_new_step_name(loaded.files, target)
    assumed = model.original_units if model.original_units in LENGTH_UNITS else None
    shape = shape_from_step_bytes(loaded.files[model.path], assumed_unit=assumed, source=model.path)
    if not is_closed_solid(shape):
        raise NotClosedSolidError("the STEP model is not a closed solid")
    if _has_faces_outside_solids(shape):
        raise NotClosedSolidError(
            "the STEP model is not a closed solid: faces or shells lie outside a closed solid"
        )
    return target, add_cad_solid(loaded.files, target, shape, schema)
