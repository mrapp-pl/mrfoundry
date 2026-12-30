"""Import of a casting model (STL, STEP, ...) and creation of a project from it.

:func:`import_casting_model` is the one path by which a casting model file becomes a
:class:`~mrfoundry.geometry.SurfaceMesh` (ADR 0008). The reader for each format comes from a
:class:`~mrfoundry.geometry.model_readers.ReaderRegistry` that the caller passes in; there is
no default. The composition root (the desktop app and the ``mrf`` CLI) builds it from the STL
reader of ``mrfoundry.geometry`` and the STEP reader of ``mrfoundry.cad``.
"""

from __future__ import annotations

import errno
import hashlib
import math
import os
import re
import tempfile
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

from mrfoundry.core.units import LENGTH_UNITS
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    split_model_file_name,
)
from mrfoundry.geometry.surface_mesh import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarning,
    SurfaceMesh,
)
from mrfoundry.project import (
    CastingModelRef,
    LoadedProject,
    Project,
    Provenance,
    ProvenanceStep,
    save_project,
)
from mrfoundry.project.build_identity import build_versions
from mrfoundry.project.paths import (
    INPUT_DIR,
    MAX_PATH_COMPONENT_BYTES,
    is_reserved_device_name,
)

__all__ = [
    "IMPORT_STEP_NAME",
    "ImportResult",
    "StoredModelScaleError",
    "TemporaryFolderError",
    "create_project_from_import",
    "import_casting_model",
    "import_casting_model_from_project",
    "require_casting_model_file",
    "tool_versions",
]

IMPORT_STEP_NAME = "import"
"""Name of the provenance step recorded by :func:`import_casting_model`."""

_HASH_CHUNK_BYTES = 1024**2
_UNSAFE_FILE_NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
# Code points that UTF-8 cannot encode: the surrogates. A file name with bytes that are not
# valid UTF-8 holds them after ``os.fsdecode`` ("surrogateescape").
_SURROGATES = re.compile(r"[\ud800-\udfff]")
# Runs of control characters (C0, DEL and C1) and the Unicode line and paragraph separators:
# every character that ``str.splitlines`` breaks at is among them. A project name derived
# from a file name gets one space for each run, so it stays on one line.
_NAME_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")
# Unicode general category of the format characters: most do not show, and some (U+202E
# RIGHT-TO-LEFT OVERRIDE, U+2066..U+2069 isolates) reorder the text around them on screen.
# A project name derived from a file name drops them.
_FORMAT_CATEGORY = "Cf"
# Project name when the model's file name gives no usable one.
_DEFAULT_PROJECT_NAME = "casting"
# Distributions whose versions are recorded in the provenance of an import.
_TRACKED_DISTRIBUTIONS = ("mrf-core", "mrf-geometry", "mrf-project", "mrf-workflow", "trimesh")
# Added when the reader is STEP: its geometry comes from OCCT through mrf-cad (not for STL).
_STEP_READER_NAME = "step"
_STEP_DISTRIBUTIONS = ("mrf-cad", "cadquery-ocp-novtk")
_SCALE_RTOL = 1e-9
# The unit in which a reader of a format with units reads a file that declares none, when no
# unit is requested (the STEP reader of mrf-cad).
_UNIT_WITHOUT_REQUEST = "mm"
# Errors of reading or writing a file that blame its disk. Python names no file in an error of
# ``read`` or ``write``. Any other error without a file is not blamed on the disk.
_DISK_ERRNOS = frozenset({errno.ENOSPC, errno.EDQUOT, errno.EFBIG, errno.EIO, errno.EROFS})


class StoredModelScaleError(ModelImportError):
    """The model of a project declares its unit, and its scale differs from the stored one.

    Either an earlier version read the unit wrong, and then the results stored in the project can
    be of a casting of the wrong size, or the project file was changed. The two look the same.
    """


class TemporaryFolderError(OSError):
    """The casting model of a project cannot be read because of the folder for temporary files.

    For example, the disk of that folder is full, or no folder for temporary files is usable.
    ``errno`` is that of the operating system's error, which is the ``__cause__``. This is
    never a :class:`FileNotFoundError` or a :class:`PermissionError`, whatever the cause is:
    those would tell the caller that the project file is missing or cannot be read.
    """


@dataclass(frozen=True)
class ImportResult:
    """A casting model imported into SI units.

    Attributes:
        source_path: The file that was read.
        mesh: The model's surface in meters, carrying its source unit and the provenance
            step of this import.
        source_unit: Length unit the file was drawn in, e.g. ``"mm"``.
        scale_to_m: Length of one ``source_unit`` in meters.
        reader: Name of the reader that read the file, e.g. ``"stl"``.
        warnings: Problems found during the import (the import still succeeded).
        provenance: The recorded import step: inputs, reader settings and results.
        sha256: SHA-256 of the file content, hex-encoded.
    """

    source_path: Path
    mesh: SurfaceMesh
    source_unit: str
    scale_to_m: float
    reader: str
    warnings: tuple[ImportWarning, ...]
    provenance: ProvenanceStep
    sha256: str

    @property
    def volume_m3(self) -> float | None:
        """Volume enclosed by the surface.

        ``None`` for a surface that is not watertight, or after a warning that says that this
        volume is not that of the casting
        (:data:`~mrfoundry.geometry.surface_mesh.VOLUME_UNRELIABLE_CODES`).
        """
        if not self.mesh.is_watertight:
            return None
        if any(warning.code in VOLUME_UNRELIABLE_CODES for warning in self.warnings):
            return None
        return self.mesh.volume_m3


def require_casting_model_file(path: Path) -> None:
    """Raise unless ``path`` is a regular file or a symbolic link to one.

    Each error names ``path``. The file is not opened, so a named pipe does not block.

    Raises:
        IsADirectoryError: ``path`` is a directory, or a symbolic link to one; its
            ``filename`` is ``path``.
        FileNotFoundError: ``path`` does not exist, or is a symbolic link whose target does
            not exist.
        OSError: ``path`` exists but is neither a regular file nor a directory, for example
            a named pipe, a device or a symbolic link that loops.
        PermissionError: ``path`` cannot be checked for lack of permission.
    """
    if path.is_dir():
        raise IsADirectoryError(
            errno.EISDIR, "casting model path is a directory, not a file", str(path)
        )
    if path.is_file():
        return
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        # Missing, a dangling link, or a parent that is a file: the path does not exist.
        raise FileNotFoundError(f"casting model file not found: {path}") from None
    except PermissionError:
        raise
    except OSError:
        # A link that loops (ELOOP; another error on Windows) leads nowhere. Only the path
        # itself counts: below a parent folder that loops, the path does not exist.
        if not os.path.lexists(path):
            raise FileNotFoundError(f"casting model file not found: {path}") from None
    raise OSError(f"casting model path is not a regular file: {path}")


def import_casting_model(
    path: str | os.PathLike[str],
    source_unit: str | None = None,
    *,
    registry: ReaderRegistry,
    now: datetime | None = None,
    unit_assumed: bool = False,
) -> ImportResult:
    """Read a casting model file and convert it to a surface mesh in meters.

    A file name that is not valid UTF-8 (possible on Linux and macOS) is recorded as
    ``source_file`` with each undecodable character replaced by U+FFFD; ``source_path``
    of the result keeps the real path.

    The STEP reader of ``mrf-cad`` starts a process of its own with :mod:`multiprocessing`
    (``spawn``), which imports the main script again. A script that imports a STEP file must
    therefore run its main code under ``if __name__ == "__main__":``.

    Args:
        path: The model file; its suffix selects the reader.
        source_unit: Length unit the file is drawn in (``"mm"``, ``"cm"``, ``"m"`` or
            ``"in"``). Required for formats without units, such as STL; formats that
            declare their unit, such as STEP, use the file's unit and warn if it differs.
        registry: Readers to choose from, keyed by file suffix. Built by the caller.
        now: Timestamp of the provenance step; the current UTC time when ``None``.
        unit_assumed: Whether ``source_unit`` is a default of the caller that the user did
            not give, for a format without units. The provenance step then has the parameter
            ``unit_assumed`` with the value ``True``; otherwise it does not have it.

    Raises:
        FileNotFoundError: ``path`` does not exist, or is a symbolic link whose target does
            not exist.
        IsADirectoryError: ``path`` is a directory, or a symbolic link to one; its
            ``filename`` is ``path``.
        OSError: ``path`` exists but is neither a regular file nor a directory, for example
            a named pipe or a symbolic link that loops; the message says it is not a regular
            file and names ``path``. A :class:`PermissionError` from checking ``path`` is
            raised as it is.
        mrfoundry.geometry.model_readers.UnsupportedFormatError: No reader in ``registry``
            handles the suffix; the message names the supported suffixes.
        mrfoundry.geometry.model_readers.ModelImportError: The file cannot be imported,
            for example an STL file without ``source_unit``, or a file whose content
            changed while it was read.
    """
    file_path = Path(path)
    # The reader API takes a path, so the file is hashed before and after the read: the
    # recorded hash is then the hash of the bytes the reader imported, or the import fails.
    registry.reader_for(file_path)  # an unsupported suffix fails before the file is hashed
    require_casting_model_file(file_path)
    digest = _sha256(file_path)
    read = registry.read(file_path, source_unit)
    if _sha256(file_path) != digest:
        raise ModelImportError(
            f"{file_path} changed while it was imported; save it completely and import it again"
        )
    mesh = read.mesh
    extent_m = mesh.extent_m
    parameters: dict[str, str | int | float | bool | None] = {
        "source_file": _valid_utf8(file_path.name),
        "source_sha256": digest,
        "reader": read.reader,
        "requested_unit": source_unit,
        **({"unit_assumed": True} if unit_assumed else {}),
        "source_unit": read.source_unit,
        "scale_to_m": read.scale_to_m,
        **{f"reader_{key}": value for key, value in read.parameters.items()},
        "vertex_count": len(mesh.vertices_m),
        "triangle_count": len(mesh.faces),
        "extent_x_m": float(extent_m[0]),
        "extent_y_m": float(extent_m[1]),
        "extent_z_m": float(extent_m[2]),
        "warnings": ",".join(warning.code.value for warning in read.warnings),
    }
    step = ProvenanceStep(
        name=IMPORT_STEP_NAME,
        timestamp=now if now is not None else datetime.now(UTC),
        parameters=parameters,
    )
    return ImportResult(
        source_path=file_path,
        mesh=mesh.with_import(read.source_unit, step),
        source_unit=read.source_unit,
        scale_to_m=read.scale_to_m,
        reader=read.reader,
        warnings=read.warnings,
        provenance=step,
        sha256=digest,
    )


def create_project_from_import(
    result: ImportResult,
    project_path: str | os.PathLike[str],
    *,
    name: str | None = None,
    now: datetime | None = None,
    overwrite: bool = False,
) -> Project:
    """Create a ``.mrcast`` project that holds the imported casting model.

    The original file is stored unchanged under ``input/``; ``project.json`` references
    it together with its length unit and scale to meters, and ``provenance.json`` records
    the import step.

    Args:
        result: The import to store.
        project_path: The ``.mrcast`` file to write.
        name: Project name, used as given. When ``None``, the model's file name without
            suffix, normalized to Unicode NFC, with each character of the file name that is
            not valid UTF-8 replaced by U+FFFD, each Unicode format character (category
            ``Cf``: zero-width space, byte order mark, bidirectional overrides, ...) dropped,
            each run of control characters (line breaks, tabs, ...) replaced by one space,
            and leading and trailing white space stripped; ``"casting"`` when nothing is
            left.
        now: Creation time of the project; the current UTC time when ``None``.
        overwrite: Replace an existing file at ``project_path``.

    Returns:
        The saved project.

    Raises:
        IsADirectoryError: ``project_path`` is a directory, or a symbolic link to one,
            whether or not ``overwrite`` is true; its ``filename`` is ``project_path``.
        FileExistsError: ``project_path`` exists and ``overwrite`` is false.
        ValueError: ``project_path`` is the model file itself, also through a symbolic
            link, whether or not ``overwrite`` is true (saving would replace the model with
            the project archive). No file is written.
        mrfoundry.geometry.model_readers.ModelImportError: The model file changed since it
            was imported, or it is gone or cannot be read (the ``OSError`` is its
            ``__cause__``). The message names the model file. It is a ``ValueError``. No
            file is written.
    """
    target = Path(project_path)
    if target.is_dir():
        raise IsADirectoryError(
            errno.EISDIR, "project path is a directory, not a file", str(target)
        )
    if _same_file(target, result.source_path):
        raise ValueError(f"the project file must differ from the casting model file: {target}")
    if target.exists() and not overwrite:
        raise FileExistsError(f"project file already exists: {target}")
    try:
        content = result.source_path.read_bytes()
    except OSError as error:
        reason = error.strerror or str(error)
        raise ModelImportError(
            f"{result.source_path} cannot be read after it was imported ({reason}); import it again"
        ) from error
    if hashlib.sha256(content).hexdigest() != result.sha256:
        raise ModelImportError(
            f"{result.source_path} changed after it was imported; import it again"
        )

    created_at = now if now is not None else datetime.now(UTC)
    # The same visible name arrives in NFC or NFD depending on the file system (macOS
    # HFS+ volumes return NFD), so both derived names start from the NFC form.
    source_name = unicodedata.normalize("NFC", result.source_path.name)
    member = INPUT_DIR + _safe_file_name(source_name)
    project = Project(
        name=name if name is not None else _name_from_stem(split_model_file_name(source_name)[0]),
        casting_model=CastingModelRef(
            path=member, original_units=result.source_unit, scale_to_m=result.scale_to_m
        ),
        created_at=created_at,
        modified_at=created_at,
    )
    import_step = result.provenance.model_copy(update={"outputs": [member]})
    provenance = Provenance(
        tool_versions=tool_versions(_import_distributions(result.reader)), steps=[import_step]
    )
    save_project(project, target, {member: content}, provenance=provenance)
    return project


def _same_file(first: Path, second: Path) -> bool:
    """Whether both paths name one existing file, following symbolic links."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        # One of them does not exist (or cannot be checked), so writing ``first`` cannot
        # replace ``second``; the caller reports a missing model when it reads it.
        return False


def import_casting_model_from_project(
    loaded: LoadedProject,
    registry: ReaderRegistry,
    *,
    now: datetime | None = None,
) -> ImportResult:
    """Import the casting model stored in a loaded project again.

    The model is read in the project's recorded ``original_units`` when that is one of
    :data:`mrfoundry.core.units.LENGTH_UNITS`: formats without units need it, and a STEP
    file that declares no length unit was read in it (the unit requested at import, or
    millimeters). A STEP file that declares a unit ignores it.

    When the stored import step says that no unit was requested, a format that declares its unit
    is read without a requested unit again, so that the warnings and the provenance step of the
    result do not say that the user requested millimeters.

    Args:
        loaded: The project.
        registry: Readers to choose from, as for :func:`import_casting_model`.
        now: Timestamp of the provenance step; the current UTC time when ``None``.

    Returns:
        The import. Its ``source_path`` is the temporary file the model was read from,
        which is deleted when this function returns; only its ``name`` is meaningful.

    Raises:
        ValueError: The project has no casting model.
        mrfoundry.geometry.model_readers.ModelImportError: The stored model cannot be
            imported (for STEP, the registry needs the STEP reader), or the unit or scale
            the import gives differs from the ``original_units`` and ``scale_to_m`` stored
            in the project. The message names the archive member, e.g. ``input/part.step``,
            not the temporary file the model is read from.
        StoredModelScaleError: The scale differs and the format of the model declares its unit
            (STEP). It is a ``ModelImportError``.
        TemporaryFolderError: The model cannot be written to or read from the folder for
            temporary files, for example because its disk is full. The message names the
            archive member and that folder, and no file in the folder.
        OSError: Another file cannot be opened, for example one of a library that the reader
            loads. The error of the operating system is raised as it is.
    """
    reference = loaded.project.casting_model
    if reference is None:
        raise ValueError(f"project {loaded.project.name!r} has no casting model")
    file_name = reference.path.removeprefix(INPUT_DIR).rsplit("/", 1)[-1]
    reader = registry.reader_for(file_name)
    known = reference.original_units in LENGTH_UNITS
    unit = reference.original_units if known or not reader.declares_units else None
    if reader.declares_units and unit == _UNIT_WITHOUT_REQUEST and _no_unit_requested(loaded):
        unit = None
    folder: str | None = None
    model_path: Path | None = None
    try:
        folder = tempfile.gettempdir()
        with tempfile.TemporaryDirectory(prefix="mrfoundry-model-", dir=folder) as directory:
            model_path = Path(directory) / file_name
            model_path.write_bytes(loaded.files[reference.path])
            try:
                result = import_casting_model(model_path, unit, registry=registry, now=now)
            except ModelImportError as error:
                # Same exception type, but naming the archive member instead of the temporary
                # file, which no longer exists when the caller shows the message.
                raise type(error)(_name_member(str(error), model_path, reference.path)) from error
    except OSError as error:
        if model_path is not None and not _blames_directory(error, str(model_path.parent)):
            raise  # for example a library file that a reader loads and cannot open
        raise _temporary_folder_error(error, reference.path, folder, model_path) from error
    _check_stored_scale(reference, result, declares_units=reader.declares_units)
    return result


def _no_unit_requested(loaded: LoadedProject) -> bool:
    """Whether the newest import step says that no unit was requested.

    A step without the parameter does not say it, and neither does a project without a step.
    """
    steps = [step for step in loaded.provenance.steps if step.name == IMPORT_STEP_NAME]
    if not steps:
        return False
    parameters = steps[-1].parameters
    return "requested_unit" in parameters and parameters["requested_unit"] is None


def _blames_directory(error: OSError, directory: str) -> bool:
    """Whether ``error`` comes from the temporary ``directory``, a file in it or its disk."""
    named = error.filename
    if isinstance(named, (str, bytes)):
        return Path(os.fsdecode(named)).is_relative_to(directory)
    return error.errno in _DISK_ERRNOS or directory in str(error)


def _temporary_folder_error(
    error: OSError, member: str, folder: str | None, model_path: Path | None
) -> TemporaryFolderError:
    """The error for ``error``, raised while ``member`` was read through ``folder``.

    ``folder`` and ``model_path`` are ``None`` when the error came before they were known.
    """
    reason = error.strerror or str(error)  # some errors have only a text
    if model_path is not None:
        reason = _name_member(reason, model_path, member)
    message = (
        f"reading the casting model {member!r} failed in the folder for temporary files: {reason}"
    )
    if error.errno is None:
        # Only a text: with a ``filename``, ``OSError`` would print "[Errno None]" before it.
        return TemporaryFolderError(message if folder is None else f"{message}: {folder!r}")
    if folder is None:
        return TemporaryFolderError(error.errno, message)
    return TemporaryFolderError(error.errno, message, folder)


def _name_member(message: str, model_path: Path, member: str) -> str:
    """Return ``message`` with the temporary ``model_path`` replaced by the archive ``member``.

    The path is replaced as written and as it appears inside a quoted ``repr`` (an
    ``OSError`` message), where a Windows path has doubled backslashes.
    """
    for written in dict.fromkeys((str(model_path), repr(str(model_path))[1:-1])):
        message = message.replace(written, member)
    return message


def _check_stored_scale(
    reference: CastingModelRef, result: ImportResult, *, declares_units: bool
) -> None:
    """Refuse a re-import whose unit or scale differs from what the project stored.

    ``declares_units`` tells whether files of the model's format declare their unit.
    """
    same_scale = math.isclose(result.scale_to_m, reference.scale_to_m, rel_tol=_SCALE_RTOL)
    if same_scale and result.source_unit == reference.original_units:
        return
    other_scale = declares_units and not same_scale
    raise (StoredModelScaleError if other_scale else ModelImportError)(
        f"the project stores the casting model as {reference.original_units!r} "
        f"(scale to meters {reference.scale_to_m!r}), but importing it again gives "
        f"{result.source_unit!r} (scale to meters {result.scale_to_m!r}); the project file "
        "is inconsistent or the model was changed, so it is not used in a different scale"
    )


def _import_distributions(reader: str) -> tuple[str, ...]:
    if reader == _STEP_READER_NAME:
        return _TRACKED_DISTRIBUTIONS + _STEP_DISTRIBUTIONS
    return _TRACKED_DISTRIBUTIONS


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_utf8(text: str) -> str:
    """Return ``text`` with each surrogate replaced by U+FFFD, so it encodes as UTF-8."""
    return _SURROGATES.sub("\ufffd", text)


def _name_from_stem(stem: str) -> str:
    """Return a non-blank, single-line project name without format characters from ``stem``."""
    visible = "".join(
        char for char in _valid_utf8(stem) if unicodedata.category(char) != _FORMAT_CATEGORY
    )
    name = _NAME_CONTROL_CHARS.sub(" ", visible).strip()
    return name or _DEFAULT_PROJECT_NAME


def _safe_file_name(name: str) -> str:
    """Reduce ``name`` to characters that are safe in an archive entry on every system.

    A name that Windows reserves for a device (``CON.stl``, ``com1.stl``) gets an underscore
    appended to its first dot-separated part (``CON_.stl``, ``CON_.tar.gz``). A long name
    is shortened to fit ``MAX_PATH_COMPONENT_BYTES``: the stem is cut first, the suffix only
    when it alone is too long. So the result is never rejected on save.
    """
    # The same split as in the reader registry, on every Python version.
    original_stem, original_suffix = split_model_file_name(name)
    # The result is ASCII, so its length in characters is its length in UTF-8 bytes. One
    # byte is kept free for the underscore that a reserved device name gets.
    max_length = MAX_PATH_COMPONENT_BYTES - 1
    # The suffix selects the reader on re-import, so it must survive sanitizing.
    suffix = _UNSAFE_FILE_NAME_CHARS.sub("_", original_suffix)[: max_length - 1].rstrip(".")
    # The fallback comes before the cut, so the length budget also holds for the fallback.
    stem = _UNSAFE_FILE_NAME_CHARS.sub("_", original_stem).strip("._") or "casting_model"
    # The stem starts with a character other than "." or "_" and keeps at least one
    # character, so it is never empty after the cut.
    stem = stem[: max_length - len(suffix)].rstrip("._")
    safe = stem + suffix
    if is_reserved_device_name(safe):
        head, dot, rest = safe.partition(".")
        safe = f"{head}_{dot}{rest}"
    return safe


def tool_versions(distributions: Iterable[str]) -> dict[str, str]:
    """Installed versions of ``distributions``, by name, and the build identity.

    A missing distribution is left out. The build identity (the git commit with its modified
    flag, and the app version) is always added, under the keys of
    :func:`mrfoundry.project.build_identity.build_versions`; an unknown commit is recorded as
    ``unknown``, never guessed.
    """
    versions: dict[str, str] = {}
    for distribution in distributions:
        try:
            versions[distribution] = metadata.version(distribution)
        except metadata.PackageNotFoundError:
            continue
    versions.update(build_versions())
    return versions
