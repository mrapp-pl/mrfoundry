"""The recorded ``source_sha256`` is the hash of the bytes the reader imported (issue #702)."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
import trimesh

from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    StlReader,
    SurfaceMeshReadResult,
)
from mrfoundry.workflow import import_casting_model

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def _write_box_stl(path: Path, extent_mm: float) -> Path:
    box = trimesh.creation.box(extents=[extent_mm, extent_mm, extent_mm])
    box.export(path, file_type="stl")
    return path


class _ReaderThatRewritesTheFile:
    """Reads the file as STL, then replaces it with another model, as a concurrent save would."""

    name = "stl"
    suffixes = frozenset({".stl"})
    declares_units = False

    def __init__(self) -> None:
        self.read_bytes: bytes | None = None

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        self.read_bytes = path.read_bytes()
        result = StlReader().read(path, source_unit)
        _write_box_stl(path, 99.0)
        return result


class _ReaderThatRecordsTheBytes:
    """Reads the file as STL and keeps the bytes it saw."""

    name = "stl"
    suffixes = frozenset({".stl"})
    declares_units = False

    def __init__(self) -> None:
        self.read_bytes: bytes | None = None

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        self.read_bytes = path.read_bytes()
        return StlReader().read(path, source_unit)


def test_a_file_changed_during_the_import_is_refused(tmp_path: Path) -> None:
    path = _write_box_stl(tmp_path / "box.stl", 10.0)
    reader = _ReaderThatRewritesTheFile()

    with pytest.raises(ModelImportError, match="changed while it was imported"):
        import_casting_model(path, "mm", registry=ReaderRegistry([reader]), now=NOW)

    assert reader.read_bytes is not None
    assert path.read_bytes() != reader.read_bytes


def test_the_recorded_hash_is_the_hash_of_the_bytes_the_reader_read(tmp_path: Path) -> None:
    path = _write_box_stl(tmp_path / "box.stl", 10.0)
    reader = _ReaderThatRecordsTheBytes()

    result = import_casting_model(path, "mm", registry=ReaderRegistry([reader]), now=NOW)

    assert reader.read_bytes is not None
    expected = hashlib.sha256(reader.read_bytes).hexdigest()
    assert result.sha256 == expected
    assert result.provenance.parameters["source_sha256"] == expected
