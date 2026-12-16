"""A model import error is not called a damaged file (issue #873).

``ModelImportError`` is also raised for files that are not damaged at all: an STL without
a stated length unit, a file that changed while it was imported, an unreadable file, or a
re-import in another scale. The main text of the dialog must not blame the file; the
technical reason stays under "Show Details...".
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
import trimesh

from mrfoundry.app.error_texts import describe_error
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    StlReader,
    SurfaceMeshReadResult,
)
from mrfoundry.workflow import import_casting_model

pytestmark = pytest.mark.gui

_NEUTRAL_TEXT = "The casting model could not be imported. See the details."
_NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def _write_box_stl(path: Path, extent_mm: float) -> Path:
    trimesh.creation.box(extents=[extent_mm] * 3).export(path, file_type="stl")
    return path


class _ReaderThatRewritesTheFile:
    """Reads the file as STL, then replaces it with another model, as a concurrent save would."""

    name = "stl"
    suffixes = frozenset({".stl"})
    declares_units = False

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        result = StlReader().read(path, source_unit)
        _write_box_stl(path, 99.0)
        return result


def test_stl_without_unit_is_not_called_damaged(tmp_path: Path, qapp: object) -> None:
    path = _write_box_stl(tmp_path / "box.stl", 10.0)
    with pytest.raises(ModelImportError, match="no length unit") as caught:
        import_casting_model(path, None, registry=ReaderRegistry([StlReader()]), now=_NOW)

    text = describe_error(caught.value)

    assert "damaged" not in text
    assert text == _NEUTRAL_TEXT


def test_file_changed_during_import_is_not_called_damaged(tmp_path: Path, qapp: object) -> None:
    path = _write_box_stl(tmp_path / "box.stl", 10.0)
    registry = ReaderRegistry([_ReaderThatRewritesTheFile()])
    with pytest.raises(ModelImportError, match="changed while it was imported") as caught:
        import_casting_model(path, "mm", registry=registry, now=_NOW)

    text = describe_error(caught.value)

    assert "damaged" not in text
    assert text == _NEUTRAL_TEXT


def test_unsupported_format_keeps_its_own_text(qapp: object) -> None:
    # A subclass of ``ModelImportError`` that is checked first: its text is unchanged.
    with pytest.raises(ModelImportError) as caught:
        ReaderRegistry([StlReader()]).reader_for("part.obj")

    assert describe_error(caught.value) == "This file format is not supported."
