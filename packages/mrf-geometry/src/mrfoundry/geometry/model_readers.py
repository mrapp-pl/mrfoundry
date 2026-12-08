"""Readers that turn casting model files into surface meshes in meters.

A reader reads one file format and returns a :class:`SurfaceMeshReadResult`: the surface
mesh in meters, the length unit the file was drawn in, the factor that converts that unit
to meters, and warnings. Readers are collected in a :class:`ReaderRegistry` keyed by file
suffix.

This package provides the STL reader. Readers that need OCP (STEP) live in ``mrf-cad``, so
that the packages below ``mrfoundry.cad`` never import OCP. The composition root (the
desktop app and the ``mrf`` CLI, both in ``mrf-app``) builds the registry from the STL reader
and the STEP reader of ``mrf-cad`` and passes it to ``mrfoundry.workflow.import_casting_model``
(ADR 0008). Readers are not discovered at run time, so every import of OCP is a static
import that import-linter checks.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np
import trimesh

from mrfoundry.core.units import LENGTH_UNITS, length_unit_scale_to_m
from mrfoundry.geometry.mesh_cleanup import drop_collapsed_triangles, separate_touching_bodies
from mrfoundry.geometry.surface_mesh import ImportWarning, SurfaceMesh, check_surface_mesh

__all__ = [
    "ModelImportError",
    "ReaderRegistry",
    "StlReader",
    "SurfaceMeshReadResult",
    "SurfaceMeshReader",
    "UnsupportedFormatError",
]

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

    Equal vertices are merged across the whole file. Facets that collapse to a line or a
    point are then removed, and bodies that touch along shared edges get their own
    vertices again, so that each body is checked for watertightness on its own (see
    :mod:`mrfoundry.geometry.mesh_cleanup`).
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
                np.asarray(loaded.vertices, dtype=np.float64) * scale_to_m,
                loaded.faces,
                source_unit=source_unit,
            )
        except ValueError as exc:
            raise ModelImportError(f"{path}: {exc}") from exc
        mesh, collapsed = drop_collapsed_triangles(mesh)
        mesh, separated = separate_touching_bodies(mesh)
        return SurfaceMeshReadResult(
            mesh=mesh,
            source_unit=source_unit,
            scale_to_m=scale_to_m,
            reader=self.name,
            warnings=tuple(check_surface_mesh(mesh, source_unit=source_unit)),
            parameters={
                "collapsed_triangles_removed": collapsed,
                "touching_body_edges_separated": separated,
            },
        )
