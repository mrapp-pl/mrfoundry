"""Import of a casting model (STL, STEP, ...) and creation of a project from it.

The reader for each format comes from a :class:`~mrfoundry.geometry.model_readers.ReaderRegistry`.
The default registry reads STL only; callers allowed to import ``mrfoundry.cad`` add the
STEP reader with ``mrfoundry.cad.register_step_reader`` and pass the registry in.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

from mrfoundry.geometry.model_readers import ReaderRegistry, default_reader_registry
from mrfoundry.geometry.surface_mesh import ImportWarning, SurfaceMesh
from mrfoundry.project import (
    CastingModelRef,
    LoadedProject,
    Project,
    Provenance,
    ProvenanceStep,
    save_project,
)
from mrfoundry.project.paths import INPUT_DIR

__all__ = [
    "IMPORT_STEP_NAME",
    "ImportResult",
    "create_project_from_import",
    "import_casting_model",
    "import_casting_model_from_project",
]

IMPORT_STEP_NAME = "import"
"""Name of the provenance step recorded by :func:`import_casting_model`."""

_HASH_CHUNK_BYTES = 1024**2
_UNSAFE_FILE_NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
# Distributions whose versions are recorded in the provenance of an import.
_TRACKED_DISTRIBUTIONS = ("mrf-core", "mrf-geometry", "mrf-project", "mrf-workflow", "trimesh")


@dataclass(frozen=True)
class ImportResult:
    """A casting model imported into SI units.

    Attributes:
        source_path: The file that was read.
        mesh: The model's surface in meters.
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


def import_casting_model(
    path: str | os.PathLike[str],
    source_unit: str | None = None,
    registry: ReaderRegistry | None = None,
    *,
    now: datetime | None = None,
) -> ImportResult:
    """Read a casting model file and convert it to a surface mesh in meters.

    Args:
        path: The model file; its suffix selects the reader.
        source_unit: Length unit the file is drawn in (``"mm"``, ``"cm"``, ``"m"`` or
            ``"in"``). Required for formats without units, such as STL; formats that
            declare their unit, such as STEP, use the file's unit and warn if it differs.
        registry: Readers to choose from; :func:`default_reader_registry` (STL only) when
            ``None``.
        now: Timestamp of the provenance step; the current UTC time when ``None``.

    Raises:
        FileNotFoundError: ``path`` is not a file.
        mrfoundry.geometry.model_readers.UnsupportedFormatError: No reader for the suffix.
        mrfoundry.geometry.model_readers.ModelImportError: The file cannot be imported,
            for example an STL file without ``source_unit``.
    """
    file_path = Path(path)
    readers = registry if registry is not None else default_reader_registry()
    read = readers.read(file_path, source_unit)
    digest = _sha256(file_path)
    mesh = read.mesh
    extent_m = mesh.extent_m
    parameters: dict[str, str | int | float | bool | None] = {
        "source_file": file_path.name,
        "source_sha256": digest,
        "reader": read.reader,
        "requested_unit": source_unit,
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
        mesh=mesh,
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
        name: Project name; the model's file name without suffix when ``None``.
        now: Creation time of the project; the current UTC time when ``None``.
        overwrite: Replace an existing file at ``project_path``.

    Returns:
        The saved project.

    Raises:
        FileExistsError: ``project_path`` exists and ``overwrite`` is false.
        ValueError: The model file changed since it was imported.
    """
    target = Path(project_path)
    if target.exists() and not overwrite:
        raise FileExistsError(f"project file already exists: {target}")
    content = result.source_path.read_bytes()
    if hashlib.sha256(content).hexdigest() != result.sha256:
        raise ValueError(f"{result.source_path} changed after it was imported; import it again")

    created_at = now if now is not None else datetime.now(UTC)
    member = INPUT_DIR + _safe_file_name(result.source_path.name)
    project = Project(
        name=name if name is not None else result.source_path.stem or "casting",
        casting_model=CastingModelRef(
            path=member, original_units=result.source_unit, scale_to_m=result.scale_to_m
        ),
        created_at=created_at,
        modified_at=created_at,
    )
    import_step = result.provenance.model_copy(update={"outputs": [member]})
    provenance = Provenance(tool_versions=_tool_versions(), steps=[import_step])
    save_project(project, target, {member: content}, provenance=provenance)
    return project


def import_casting_model_from_project(
    loaded: LoadedProject,
    registry: ReaderRegistry | None = None,
    *,
    now: datetime | None = None,
) -> ImportResult:
    """Import the casting model stored in a loaded project again.

    Formats without units are read in the project's recorded ``original_units``.

    Raises:
        ValueError: The project has no casting model.
        mrfoundry.geometry.model_readers.ModelImportError: The stored model cannot be
            imported (for STEP, pass a registry with the STEP reader).
    """
    reference = loaded.project.casting_model
    if reference is None:
        raise ValueError(f"project {loaded.project.name!r} has no casting model")
    readers = registry if registry is not None else default_reader_registry()
    file_name = reference.path.removeprefix(INPUT_DIR).rsplit("/", 1)[-1]
    reader = readers.reader_for(file_name)
    unit = None if reader.declares_units else reference.original_units
    with tempfile.TemporaryDirectory(prefix="mrfoundry-model-") as directory:
        model_path = Path(directory) / file_name
        model_path.write_bytes(loaded.files[reference.path])
        return import_casting_model(model_path, unit, readers, now=now)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_file_name(name: str) -> str:
    """Reduce ``name`` to characters that are safe in an archive entry on every system."""
    cleaned = _UNSAFE_FILE_NAME_CHARS.sub("_", name).strip("._")
    suffix = Path(name).suffix.lower()
    if not cleaned:
        cleaned = "casting_model" + suffix
    return cleaned


def _tool_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    for distribution in _TRACKED_DISTRIBUTIONS:
        try:
            versions[distribution] = metadata.version(distribution)
        except metadata.PackageNotFoundError:
            continue
    return versions
