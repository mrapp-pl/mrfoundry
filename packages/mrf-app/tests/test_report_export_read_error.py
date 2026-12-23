"""A read error of the project file in the report export is an ``OSError`` naming the project.

The error is injected into the open file, not into ``Path.read_bytes``: the operating system
gives an error from reading a file, unlike one from opening it, without a file name.
"""

import errno
import hashlib
import io
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app.background_jobs import export_report, export_step, render_report_pdf_source
from mrfoundry.app.cli import main
from mrfoundry.app.main_window_report import is_project_read_error
from mrfoundry.app.report_export import read_project_once, write_project_report
from mrfoundry.project import LoadedProject, Project, load_project, save_project


class _UnreadableFile(io.FileIO):
    """An open file whose every read fails with ``EIO``, as on a lost network share."""

    def read(self, _size: int | None = -1, /) -> bytes:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    def readall(self) -> bytes:
        raise OSError(errno.EIO, os.strerror(errno.EIO))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "bracket.mrcast"
    now = datetime(2026, 1, 1, tzinfo=UTC)
    save_project(Project(name="bracket", created_at=now, modified_at=now), path, {})
    return path


def _open_project_with(
    monkeypatch: pytest.MonkeyPatch, project: Path, open_project: Callable[[Path], object]
) -> None:
    """Make ``io.open``, which ``pathlib`` calls, use ``open_project`` for ``project``."""
    real_open = io.open

    def patched(file: Any, *args: Any, **kwargs: Any) -> Any:
        if file == project:
            return open_project(project)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", patched)


def _check_error(error: OSError, project: Path) -> None:
    assert error.errno == errno.EIO
    assert error.filename == str(project)
    assert is_project_read_error(project, error)


def _export_html(project: Path, held: LoadedProject, folder: Path) -> None:
    export_report(project, held, folder / "r.html", lambda _stage: None)


def _render_pdf_source(project: Path, held: LoadedProject, folder: Path) -> None:
    render_report_pdf_source(project, held, folder / "r.pdf", lambda _stage: None)


def _export_step(project: Path, held: LoadedProject, folder: Path) -> None:
    export_step(project, held, folder / "r.step", "AP242", lambda _stage: None)


def _write_report(project: Path, _held: LoadedProject, folder: Path) -> None:
    write_project_report(project, folder / "r.html", overwrite=False)


def _read_once(project: Path, _held: LoadedProject, _folder: Path) -> None:
    read_project_once(project)


@pytest.mark.parametrize(
    "export", [_read_once, _write_report, _export_html, _render_pdf_source, _export_step]
)
def test_a_read_error_names_the_project(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    export: Callable[[Path, LoadedProject, Path], None],
) -> None:
    held = load_project(project)
    _open_project_with(monkeypatch, project, _UnreadableFile)

    with pytest.raises(OSError, match=re.escape(os.strerror(errno.EIO))) as raised:
        export(project, held, tmp_path)

    _check_error(raised.value, project)
    assert [path.name for path in tmp_path.iterdir()] == [project.name]


def test_the_report_command_prints_the_project_it_cannot_read(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _open_project_with(monkeypatch, project, _UnreadableFile)

    code = main(["report", str(project), "-o", str(tmp_path / "r.html")])

    assert code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    expected = OSError(errno.EIO, os.strerror(errno.EIO), str(project))
    assert captured.err == f"error: {expected}\n"


def test_an_error_from_opening_the_project_is_not_changed(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    denied = PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(project))

    def refuse(_path: Path) -> object:
        raise denied

    _open_project_with(monkeypatch, project, refuse)

    with pytest.raises(PermissionError) as raised:
        read_project_once(project)

    assert raised.value is denied


def test_a_folder_is_reported_as_a_folder(tmp_path: Path) -> None:
    with pytest.raises(IsADirectoryError) as raised:
        read_project_once(tmp_path)

    assert raised.value.filename == str(tmp_path)


def test_the_report_command_reads_the_project_once(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = project.read_bytes()
    opened: list[Path] = []

    def count_and_open(path: Path) -> object:
        opened.append(path)
        return io.BytesIO(content)

    _open_project_with(monkeypatch, project, count_and_open)
    output = tmp_path / "r.html"

    write_project_report(project, output, overwrite=False)

    assert opened == [project]
    assert hashlib.sha256(content).hexdigest() in output.read_text(encoding="utf-8")
