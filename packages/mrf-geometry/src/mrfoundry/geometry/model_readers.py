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

import codecs
import io
import itertools
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Protocol, runtime_checkable

import numpy as np

from mrfoundry.core.units import LENGTH_UNITS, length_unit_scale_to_m
from mrfoundry.geometry.mesh_cleanup import drop_collapsed_triangles, separate_touching_bodies
from mrfoundry.geometry.surface_mesh import ImportWarning, SurfaceMesh, check_surface_mesh
from mrfoundry.geometry.triangle_orientation import orient_triangles, turned_triangles_warnings

__all__ = [
    "ModelImportError",
    "ReaderRegistry",
    "StlReader",
    "SurfaceMeshReadResult",
    "SurfaceMeshReader",
    "UnsupportedFormatError",
    "split_model_file_name",
]

ParameterValue = str | int | float | bool | None
"""Scalar types allowed in reader parameters (they end up in provenance JSON)."""


class ModelImportError(ValueError):
    """A casting model file cannot be imported."""


class UnsupportedFormatError(ModelImportError):
    """No registered reader handles the file's suffix."""


def split_model_file_name(path: str | PurePath) -> tuple[str, str]:
    """Return the stem and the last suffix of the name of ``path``, e.g. ``("part", ".stl")``.

    The two parts joined are the file name. The suffix keeps its dot and its case. It is
    empty for a name whose only dot is its first character (``.stl``) and for a name that ends
    in a dot. These are the rules of ``pathlib`` in Python 3.13, applied on every version: from
    Python 3.14 on, ``PurePath.suffix`` ignores all leading dots, so ``..stl`` has no suffix
    there.
    """
    name = PurePath(path).name
    dot = name.rfind(".")
    return (name[:dot], name[dot:]) if 0 < dot < len(name) - 1 else (name, "")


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

        The suffix is that of :func:`split_model_file_name`, the same on every Python version.

        Raises:
            UnsupportedFormatError: No reader handles the suffix.
        """
        suffix = split_model_file_name(path)[1].lower()
        reader = self._by_suffix.get(suffix)
        if reader is None:
            known = ", ".join(sorted(self._by_suffix)) or "none"
            wanted = f"{suffix!r} files" if suffix else "files without a suffix"
            raise UnsupportedFormatError(f"no reader for {wanted}; supported: {known}")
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
    :mod:`mrfoundry.geometry.mesh_cleanup`). Before that, triangles of a closed surface that
    face the other way than their neighbors are turned, with a warning (see
    :mod:`mrfoundry.geometry.triangle_orientation`).

    The file's structure is checked, so that a cut-off file is refused instead of imported
    in part: a binary file must hold as many triangle records as its header declares, and
    an ASCII file must close every solid it opens and yield a triangle for every facet.
    Padding after the last record of a binary file is ignored when it cannot hold a
    triangle, and so are zero bytes after the text of an ASCII file; the number of bytes
    ignored is recorded in the reader parameters.
    """

    name = "stl"
    suffixes = frozenset({".stl"})
    declares_units = False

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        """Read an STL file drawn in ``source_unit`` and return it in meters.

        Raises:
            ModelImportError: ``source_unit`` is missing or unknown, or the file holds no
                triangles (or only facets that collapse to a line or a point, such as
                all-zero binary records), cannot be parsed, or is truncated (a binary file
                shorter than its triangle count needs, an ASCII file whose ``solid`` and
                ``endsolid`` lines do not pair up or whose facets were not all read).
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
            data = path.read_bytes()
        except OSError as exc:
            raise ModelImportError(f"cannot read STL file {path}: {exc}") from exc
        is_ascii = not _is_binary_stl_of_exact_size(data) and _looks_like_ascii_stl(data)
        if is_ascii:
            # Zero padding and a byte order mark are not part of the text.
            text = data.rstrip(b"\x00")
            trailing_bytes = len(data) - len(text)
            data = _with_numbered_solids(text.removeprefix(codecs.BOM_UTF8))
        else:
            data, trailing_bytes = _binary_stl_records(path, data)
        import trimesh  # heavy: keep it off the import path of the CLI

        try:
            loaded = trimesh.load(
                file_obj=io.BytesIO(data), file_type="stl", force="mesh", process=False
            )
        except Exception as exc:  # trimesh raises many exception types on bad input
            raise ModelImportError(f"cannot parse STL file {path}: {exc}") from exc
        # The ASCII structure is checked after parsing, so that text the parser cannot read
        # at all gets the parser's message rather than a claim that it was cut off.
        ascii_facets = _count_ascii_stl_facets(path, data) if is_ascii else None
        triangles = len(loaded.faces) if isinstance(loaded, trimesh.Trimesh) else 0
        if ascii_facets is not None and ascii_facets != triangles:
            raise ModelImportError(
                f"{path} is malformed: it has {ascii_facets} 'facet' lines but {triangles} "
                "triangles were read"
            )
        if not isinstance(loaded, trimesh.Trimesh) or triangles == 0:
            raise ModelImportError(f"{path} contains no triangles")
        try:
            mesh = SurfaceMesh.from_arrays(
                np.asarray(loaded.vertices, dtype=np.float64) * scale_to_m,
                loaded.faces,
                source_unit=source_unit,
            )
        except ValueError as exc:
            raise ModelImportError(f"{path}: {exc}") from exc
        facets = len(mesh.faces)
        mesh, collapsed = drop_collapsed_triangles(mesh)
        # Compared with the count before the cleanup: the cleaned mesh holds only the
        # facets that were kept.
        if collapsed == facets:
            # Nothing is left to check (issue #1651): say so instead of reporting the size
            # and the holes of a surface without area.
            raise ModelImportError(
                f"{path} contains no triangles with an area: all {collapsed} facets collapse "
                "to a line or a point (two or three equal corners); export the model again"
            )
        mesh, turned = orient_triangles(mesh)
        mesh, separated = separate_touching_bodies(mesh)
        return SurfaceMeshReadResult(
            mesh=mesh,
            source_unit=source_unit,
            scale_to_m=scale_to_m,
            reader=self.name,
            warnings=(
                *turned_triangles_warnings(turned, len(mesh.faces)),
                *check_surface_mesh(mesh, source_unit=source_unit),
            ),
            parameters={
                "collapsed_triangles_removed": collapsed,
                "triangles_turned": turned,
                "touching_body_edges_separated": separated,
                "trailing_bytes_ignored": trailing_bytes,
            },
        )


# Layout of a binary STL: an 80-byte free-text header, a little-endian uint32 triangle
# count, then one 50-byte record per triangle (normal and three corners as 12 float32,
# and a 2-byte attribute). These are sizes of the file format, not physical constants.
_BINARY_HEADER_BYTES = 84
_BINARY_COUNT_OFFSET = 80
_BINARY_TRIANGLE_BYTES = 50

# Lines of an ASCII STL that open or close a solid, or open a facet.
_ASCII_KEYWORD_LINE = re.compile(rb"^[ \t]*(solid|endsolid|facet)\b", re.MULTILINE | re.IGNORECASE)

# A line that opens or closes a solid: the keyword, then free text. A line that also holds
# the end of a facet or a vertex with its three coordinates does not match: it lost its line
# ends, and the text after the keyword is geometry.
_ASCII_SOLID_LINE = re.compile(
    rb"^([ \t]*(?:solid|endsolid)\b)"
    rb"(?![^\r\n]*(?:endfacet|vertex[ \t]+[-+.\d]\S*[ \t]+[-+.\d]\S*[ \t]+[-+.\d]))[^\r\n]*",
    re.MULTILINE | re.IGNORECASE,
)


def _is_binary_stl_of_exact_size(data: bytes) -> bool:
    """Whether ``data`` has exactly the size its binary STL header declares."""
    if len(data) < _BINARY_HEADER_BYTES:
        return False
    count = int.from_bytes(data[_BINARY_COUNT_OFFSET:_BINARY_HEADER_BYTES], "little")
    return len(data) == _BINARY_HEADER_BYTES + _BINARY_TRIANGLE_BYTES * count


def _looks_like_ascii_stl(data: bytes) -> bool:
    """Whether ``data`` is text that starts with the ``solid`` keyword.

    A binary STL may also start with ``solid`` (its header is free text), but its float
    records and attribute bytes almost always contain zero bytes, which text does not.
    Zero bytes at the end are padding that some writers add, so they are not counted.
    """
    text = data.rstrip(b"\x00")
    start = text.removeprefix(codecs.BOM_UTF8).lstrip()
    return start[:5].lower() == b"solid" and b"\x00" not in text


def _binary_stl_records(path: Path, data: bytes) -> tuple[bytes, int]:
    """Check the size of a binary STL and return its header and records without padding.

    The triangle count in the header is the only structure a binary STL has. When fewer
    bytes follow the header than the count needs, the file was cut off or the count is
    wrong, and the reader refuses it. Bytes after the last declared record are ignored
    only when they cannot hold a lost triangle: fewer than one record, or all zero (some
    writers pad files to a block size; a zero record would be a triangle collapsed to the
    origin, which the reader removes anyway). Other extra bytes mean the count is wrong or
    the file holds more than one model, and reading only the declared triangles would drop
    geometry without notice, so the reader refuses the file.

    Returns:
        The header and the declared records, and the number of padding bytes ignored.

    Raises:
        ModelImportError: The file is too short, truncated, has extra data, or is text
            that is not an ASCII STL.
    """
    if len(data) < _BINARY_HEADER_BYTES:
        raise ModelImportError(
            f"{path} is too short to be an STL file: {len(data)} bytes, less than the "
            f"{_BINARY_HEADER_BYTES}-byte header of a binary STL, and it is not an ASCII STL"
        )
    count = int.from_bytes(data[_BINARY_COUNT_OFFSET:_BINARY_HEADER_BYTES], "little")
    needed = _BINARY_TRIANGLE_BYTES * count
    present = len(data) - _BINARY_HEADER_BYTES
    declared = (
        f"its binary STL header declares {count} triangles ({needed} bytes), but "
        f"{present} bytes follow the {_BINARY_HEADER_BYTES}-byte header"
    )
    if present < needed and b"\x00" not in data:
        # A triangle count below 2**24 has a zero high byte, so a file without any zero
        # byte would declare more than 16 million triangles: it is text, not a cut-off
        # binary STL.
        raise ModelImportError(
            f"{path} is not an STL file: it is text that does not start with 'solid' as an "
            "ASCII STL does"
        )
    if present < needed:
        raise ModelImportError(
            f"{path} is truncated or its triangle count is wrong: {declared}; export the "
            "model again"
        )
    end = _BINARY_HEADER_BYTES + needed
    padding = data[end:]
    if len(padding) >= _BINARY_TRIANGLE_BYTES and padding.count(0) != len(padding):
        raise ModelImportError(
            f"{path} has a wrong triangle count or extra data: {declared}; export the model again"
        )
    return data[:end], len(padding)


def _with_numbered_solids(text: bytes) -> bytes:
    """Return the text of an ASCII STL with numbers in place of the names of its solids.

    A name is free text and nothing uses it. trimesh looks for its keywords in the whole
    text, so a name that contains ``vertex`` or ``endsolid`` would make it refuse a sound
    file (issue #2251). Numbers, because trimesh is slow with thousands of equal names.
    """
    numbers = itertools.count(1)
    return _ASCII_SOLID_LINE.sub(lambda line: b"%s %d" % (line[1], next(numbers)), text)


def _count_ascii_stl_facets(path: Path, data: bytes) -> int:
    """Return the number of facets of an ASCII STL after checking that no solid is cut off.

    trimesh reads solids up to the last ``endsolid`` and drops the rest without notice, so
    a file cut off after its first solid would import as that solid alone.

    Raises:
        ModelImportError: The ``solid`` and ``endsolid`` lines do not pair up.
    """
    counts = Counter(match.lower() for match in _ASCII_KEYWORD_LINE.findall(data))
    opened, closed = counts[b"solid"], counts[b"endsolid"]
    if opened != closed:
        raise ModelImportError(
            f"{path} is truncated or malformed: it has {opened} 'solid' lines but {closed} "
            "'endsolid' lines; export the model again"
        )
    return counts[b"facet"]
