"""Readers that turn casting model files into surface meshes in meters.

A reader reads one file format and returns a :class:`SurfaceMeshReadResult`: the surface
mesh in meters, the length unit the file was drawn in, the factor that converts that unit
to meters, and warnings. Readers are collected in a :class:`ReaderRegistry` keyed by file
suffix.

This package provides the STL reader. Readers for CAD formats live in higher layers, so
that the packages below ``mrfoundry.cad`` never import OCP. They reach a registry in one
of two ways:

- explicitly: ``mrfoundry.cad.register_step_reader(registry)``, for code that may import
  ``mrfoundry.cad``;
- as installed plugins: a distribution declares a reader class (or factory without
  arguments) in the entry point group :data:`READER_ENTRY_POINT_GROUP`, and
  :func:`installed_reader_registry` loads it. ``mrf-cad`` declares its STEP reader there,
  so callers above it (the CLI) read STEP without a static import of ``mrfoundry.cad``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Final, Protocol, runtime_checkable

import numpy as np
import trimesh

from mrfoundry.core.units import LENGTH_UNITS, length_unit_scale_to_m
from mrfoundry.geometry.surface_mesh import ImportWarning, SurfaceMesh, check_surface_mesh

__all__ = [
    "READER_ENTRY_POINT_GROUP",
    "ModelImportError",
    "ReaderRegistry",
    "StlReader",
    "SurfaceMeshReadResult",
    "SurfaceMeshReader",
    "UnsupportedFormatError",
    "default_reader_registry",
    "installed_reader_registry",
    "load_installed_readers",
]

READER_ENTRY_POINT_GROUP: Final = "mrfoundry.geometry.readers"
"""Entry point group where distributions declare additional surface mesh readers."""

ParameterValue = str | int | float | bool | None
"""Scalar types allowed in reader parameters (they end up in provenance JSON)."""


class ModelImportError(ValueError):
    """A casting model file cannot be imported."""


class UnsupportedFormatError(ModelImportError):
    """No registered reader handles the file's suffix."""


@dataclass(frozen=True)
class SurfaceMeshReadResult:
    """What a reader returns.

    Attributes:
        mesh: The surface in meters.
        source_unit: The length unit the file was drawn in, e.g. ``"mm"``.
        scale_to_m: Length of one ``source_unit`` in meters.
        reader: Name of the reader that produced the result.
        warnings: Problems found while reading; the import still succeeded.
        parameters: Reader settings that influenced the result (for provenance).
    """

    mesh: SurfaceMesh
    source_unit: str
    scale_to_m: float
    reader: str
    warnings: tuple[ImportWarning, ...] = ()
    parameters: Mapping[str, ParameterValue] = field(default_factory=dict)


@runtime_checkable
class SurfaceMeshReader(Protocol):
    """Reads casting model files of one format into surface meshes in meters."""

    @property
    def name(self) -> str:
        """Short name of the reader, e.g. ``"stl"``."""
        ...

    @property
    def suffixes(self) -> frozenset[str]:
        """Lower-case file suffixes the reader handles, e.g. ``{".stl"}``."""
        ...

    @property
    def declares_units(self) -> bool:
        """Whether files of this format declare their length unit themselves."""
        ...

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        """Read ``path`` and return the surface in meters.

        Args:
            path: The file to read.
            source_unit: The length unit the file is drawn in. Required by readers whose
                format does not declare units; readers that read the unit from the file
                ignore it and warn when it differs.

        Raises:
            ModelImportError: The file cannot be read or no unit is known.
        """
        ...


class ReaderRegistry:
    """Readers keyed by the file suffixes they handle."""

    def __init__(self, readers: Iterable[SurfaceMeshReader] = ()) -> None:
        self._by_suffix: dict[str, SurfaceMeshReader] = {}
        for reader in readers:
            self.register(reader)

    def register(self, reader: SurfaceMeshReader, *, replace: bool = False) -> None:
        """Add ``reader`` for each of its suffixes.

        Raises:
            ValueError: A suffix already has a reader and ``replace`` is false.
        """
        suffixes = {suffix.lower() for suffix in reader.suffixes}
        if not replace:
            taken = sorted(suffix for suffix in suffixes if suffix in self._by_suffix)
            if taken:
                raise ValueError(f"suffixes already have a reader: {', '.join(taken)}")
        for suffix in suffixes:
            self._by_suffix[suffix] = reader

    @property
    def suffixes(self) -> frozenset[str]:
        """All suffixes that have a reader."""
        return frozenset(self._by_suffix)

    def reader_for(self, path: str | Path) -> SurfaceMeshReader:
        """Return the reader for ``path``, chosen by its suffix (case-insensitive).

        Raises:
            UnsupportedFormatError: No reader handles the suffix.
        """
        suffix = Path(path).suffix.lower()
        reader = self._by_suffix.get(suffix)
        if reader is None:
            known = ", ".join(sorted(self._by_suffix)) or "none"
            raise UnsupportedFormatError(
                f"no reader for {suffix or 'files without a suffix'!r} files; supported: {known}"
            )
        return reader

    def read(self, path: str | Path, source_unit: str | None = None) -> SurfaceMeshReadResult:
        """Read ``path`` with the reader for its suffix.

        Raises:
            FileNotFoundError: ``path`` is not a file.
            UnsupportedFormatError: No reader handles the suffix.
            ModelImportError: The reader cannot import the file.
        """
        file_path = Path(path)
        reader = self.reader_for(file_path)
        if not file_path.is_file():
            raise FileNotFoundError(f"casting model file not found: {file_path}")
        return reader.read(file_path, source_unit)


class StlReader:
    """Reader for ASCII and binary STL files.

    STL stores bare numbers without a length unit, so the caller must say which unit the
    file was drawn in. The surface is checked for a plausible size (a wrong unit shows up
    as a model that is a thousand times too large or too small) and for watertightness.
    """

    name = "stl"
    suffixes = frozenset({".stl"})
    declares_units = False

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        """Read an STL file drawn in ``source_unit`` and return it in meters.

        Raises:
            ModelImportError: ``source_unit`` is missing or unknown, or the file holds no
                triangles or cannot be parsed.
        """
        if source_unit is None:
            raise ModelImportError(
                f"STL files carry no length unit; state the unit of {path.name} "
                f"(one of {', '.join(LENGTH_UNITS)})"
            )
        try:
            scale_to_m = length_unit_scale_to_m(source_unit)
        except ValueError as exc:
            raise ModelImportError(str(exc)) from exc
        try:
            loaded = trimesh.load(path, file_type="stl", force="mesh", process=False)
        except Exception as exc:  # trimesh raises many exception types on bad input
            raise ModelImportError(f"cannot parse STL file {path}: {exc}") from exc
        if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
            raise ModelImportError(f"{path} contains no triangles")
        try:
            mesh = SurfaceMesh.from_arrays(
                np.asarray(loaded.vertices, dtype=np.float64) * scale_to_m, loaded.faces
            )
        except ValueError as exc:
            raise ModelImportError(f"{path}: {exc}") from exc
        return SurfaceMeshReadResult(
            mesh=mesh,
            source_unit=source_unit,
            scale_to_m=scale_to_m,
            reader=self.name,
            warnings=tuple(check_surface_mesh(mesh, source_unit=source_unit)),
        )


def default_reader_registry() -> ReaderRegistry:
    """Return a new registry with the readers of this package (STL).

    Callers that may import CAD formats add their readers to it, e.g.
    ``mrfoundry.cad.register_step_reader(registry)``.
    """
    return ReaderRegistry([StlReader()])


def load_installed_readers(registry: ReaderRegistry) -> list[str]:
    """Add the readers declared in :data:`READER_ENTRY_POINT_GROUP` to ``registry``.

    Each entry point must name a reader class or a factory callable without arguments.
    Suffixes that already have a reader keep it, so built-in readers are never replaced.

    Returns:
        Names of the entry points whose readers were added.

    Raises:
        TypeError: An entry point does not produce a :class:`SurfaceMeshReader`.
    """
    added: list[str] = []
    for entry_point in sorted(
        metadata.entry_points(group=READER_ENTRY_POINT_GROUP), key=lambda ep: ep.name
    ):
        reader = entry_point.load()()
        if not isinstance(reader, SurfaceMeshReader):
            raise TypeError(
                f"entry point {entry_point.name!r} ({entry_point.value}) "
                "does not produce a surface mesh reader"
            )
        if {suffix.lower() for suffix in reader.suffixes} & registry.suffixes:
            continue
        registry.register(reader)
        added.append(entry_point.name)
    return added


def installed_reader_registry() -> ReaderRegistry:
    """Return a new registry with the built-in readers and all installed reader plugins.

    With ``mrf-cad`` installed this reads STL and STEP.
    """
    registry = default_reader_registry()
    load_installed_readers(registry)
    return registry
