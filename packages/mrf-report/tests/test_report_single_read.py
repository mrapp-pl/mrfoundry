"""``render_project_file`` hashes and renders the same bytes, read from the file once."""

import hashlib
import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.project import CastingModelRef, CorruptedProjectError, Project, save_project
from mrfoundry.report import render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _save(path: Path, name: str) -> bytes:
    project = Project(
        name=name,
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
    )
    save_project(project, path, {"input/part.stl": b"solid fake\nendsolid fake\n"})
    return path.read_bytes()


def test_hash_and_project_come_from_one_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "p.mrcast"
    replacement = _save(tmp_path / "other.mrcast", "Replacement")
    original = _save(path, "Original")
    real_open = io.open
    opens: list[object] = []

    # Every open of the project after the first sees another project, as if a program
    # replaced the file between two reads.
    def replacing_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(file, (str, Path)) and Path(file) == path:
            opens.append(file)
            if len(opens) > 1:
                return io.BytesIO(replacement)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", replacing_open)
    report = render_project_file(path)
    monkeypatch.undo()

    assert len(opens) == 1
    assert hashlib.sha256(original).hexdigest() in report
    assert hashlib.sha256(replacement).hexdigest() not in report
    assert "<h1>Original</h1>" in report
    assert "Replacement" not in report


def test_report_is_unchanged_for_an_unchanged_file(tmp_path: Path) -> None:
    path = tmp_path / "p.mrcast"
    content = _save(path, "Bracket")
    report = render_project_file(path)
    assert report == render_project_file(path)
    assert hashlib.sha256(content).hexdigest() in report


def test_directory_gives_is_a_directory_error_naming_the_path(tmp_path: Path) -> None:
    folder = tmp_path / "folder.mrcast"
    folder.mkdir()
    with pytest.raises(IsADirectoryError) as info:
        render_project_file(folder)
    assert info.value.filename == str(folder)


def test_invalid_project_error_names_the_path(tmp_path: Path) -> None:
    path = tmp_path / "broken.mrcast"
    path.write_bytes(b"not a zip archive")
    with pytest.raises(CorruptedProjectError, match=r"broken\.mrcast"):
        render_project_file(path)


def test_missing_file_error_names_the_path(tmp_path: Path) -> None:
    path = tmp_path / "nope.mrcast"
    with pytest.raises(FileNotFoundError) as info:
        render_project_file(path)
    assert info.value.filename == str(path)
