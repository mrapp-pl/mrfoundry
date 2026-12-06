"""File > Export report writes the HTML report of the open project (``mrfoundry.report``)."""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001


@pytest.fixture
def qapp() -> "QApplication":
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def window(qapp: "QApplication", tmp_path: Path) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en")
    qapp.processEvents()
    yield created
    created.set_language("en")
    created.close()
    qapp.processEvents()


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job (create, export) has ended."""
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _project(window: "MainWindow", tmp_path: Path) -> Path:
    import trimesh

    model = tmp_path / "block.stl"
    trimesh.creation.box(extents=[100.0, 80.0, 50.0]).export(model, file_type="stl")
    project = tmp_path / "block.mrcast"
    assert window.create_project(model, "mm", project)
    _finish_job(window)
    assert window.project_path == project
    return project


def test_export_is_disabled_without_a_project(window: "MainWindow", tmp_path: Path) -> None:
    assert not window.export_report_action.isEnabled()
    assert not window.export_report(tmp_path / "r.html")
    _project(window, tmp_path)
    assert window.export_report_action.isEnabled()


def test_export_writes_the_rendered_report(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    from mrfoundry.report import render_project_file

    project = _project(window, tmp_path)
    output = tmp_path / "out.html"
    asked: list[str] = []

    def save_dialog(_parent: object, _title: str, start: str, _filters: str) -> tuple[str, str]:
        asked.append(start)
        return str(output), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_dialog)

    assert window.export_report_dialog()
    _finish_job(window)

    assert asked == [str(project.with_suffix(".html"))]
    assert output.read_text(encoding="utf-8") == render_project_file(project)
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []
    assert window.statusBar().currentMessage() == "Report written: out.html"


def test_cancelled_dialog_writes_nothing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _project(window, tmp_path)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: ("", ""))
    assert not window.export_report_dialog()
    assert not list(tmp_path.glob("*.html"))


def test_export_error_shows_a_message(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    project = _project(window, tmp_path)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text: shown.append((title, text))
    )

    for output in (tmp_path / "missing_dir" / "r.html", project):
        assert window.export_report(output)
        _finish_job(window)
    project.write_bytes(b"not a zip archive")
    assert window.export_report(tmp_path / "r.html")
    _finish_job(window)

    assert [title for title, _text in shown] == ["Cannot export report"] * 3
    assert "must differ from the project file" in shown[1][1]
    assert not (tmp_path / "r.html").exists()


def test_polish_texts(window: "MainWindow") -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    window.language_actions["pl"].trigger()
    text = translator.translate("MainWindow", "&Export report...")
    assert text
    assert text != "&Export report..."
    assert window.export_report_action.text() == text
