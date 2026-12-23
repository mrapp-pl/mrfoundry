"""A failing folder for temporary files is not reported as a missing project (issue #1961)."""

import errno
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.error_texts import describe_error, technical_detail
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
)

_NOW = datetime(2026, 12, 23, 9, 30, tzinfo=UTC)
_STL_ONLY = ReaderRegistry([StlReader()])
_FAILED = "reading the casting model 'input/box.stl' failed in the folder for temporary files: "


@pytest.fixture
def project(tmp_path: Path) -> Path:
    source = tmp_path / "box.stl"
    trimesh.creation.box(extents=[10.0, 10.0, 10.0]).export(source, file_type="stl")
    path = tmp_path / "box.mrcast"
    result = import_casting_model(source, "mm", registry=_STL_ONLY, now=_NOW)
    create_project_from_import(result, path, now=_NOW)
    return path


@pytest.fixture(params=["full disk", "no folder", "refused"])
def reason(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Make the folder for temporary files fail; the reason the system gives."""

    def fail(code: int, text: str) -> None:
        raise OSError(code, text)

    if request.param == "full disk":
        text = os.strerror(errno.ENOSPC)
        monkeypatch.setattr(Path, "write_bytes", lambda *_: fail(errno.ENOSPC, text))
    elif request.param == "no folder":
        text = "No usable temporary directory found in ['/x']"
        monkeypatch.setattr(tempfile, "gettempdir", lambda: fail(errno.ENOENT, text))
    else:
        text = os.strerror(errno.EACCES)
        monkeypatch.setattr(tempfile, "mkdtemp", lambda *_, **__: fail(errno.EACCES, text))
    return text


@pytest.mark.gui
def test_the_window_does_not_say_that_a_file_is_missing(
    project: Path, qapp: object, reason: str
) -> None:
    loaded = load_project(project)
    with pytest.raises(OSError, match="folder for temporary files") as caught:
        import_casting_model_from_project(loaded, _STL_ONLY)

    assert describe_error(caught.value) == (
        "A file operation failed (disk, permissions, or the file is in use)."
    )
    assert _FAILED + reason in technical_detail(caught.value)


def test_info_names_the_model_and_the_folder(
    project: Path, reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["info", str(project)]) == 1
    error = capsys.readouterr().err
    assert _FAILED + reason in error
    assert "mrfoundry-model-" not in error
