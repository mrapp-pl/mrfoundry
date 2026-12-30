"""The window says what an exported report has otherwise than the window (issue #2941).

The report is made from the project file. When another program changed the file while the window has
it open, the report has the settings and the analyses of the file, and the window keeps its own.
"""

import dataclasses
import logging
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import trimesh

from mrfoundry.app import analysis_worker, cli
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.project import LoadedProject, load_project, save_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_COARSE = AnalysisResolution(spacing_mm=5.0)
_NAME = "box.mrcast"
_ALLOY = "fictitious_steel_a"

_TITLE = "Report differs from the window"
_INTRO = (
    "Another program changed the project file {name} while it was open here. The report {report} "
    "was made from the file, so it differs from this window."
)
_SETTINGS = "The report has the values of the file for these settings:"
_VALUES = "{setting}\n- in this window: {window}\n- in the file: {file}"
_KEPT = (
    "The window keeps its values. File > Save takes over a setting changed only in the file, and "
    "asks about one changed both in this window and in the file."
)
_SET_AGAIN = (
    "To get the mold top, parting plane or alloy of this window into the report, use File > Save, "
    "set it again if the save took over the value of the file, save, and export the report again."
)
_ANALYSIS = (
    "The report does not contain the analysis shown in the window, because it is no longer in the "
    "file. To get it into the report, use File > Save, which stores it again, and then export the "
    "report again."
)
_GO_ON = ("Export saved version", "Export without this analysis")
_MOLD = "Mold top and parting plane"
_WITH_PLANE = "mold top {direction}, parting plane at {offset} mm"
_WITHOUT_PLANE = "mold top {direction}, no parting plane"
_NOT_SET = "not set"
_MINUS_Z = "\N{MINUS SIGN}Z"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    stl = tmp_path / "box.stl"
    trimesh.creation.box(extents=(60.0, 40.0, 30.0)).export(stl, file_type="stl")
    path = tmp_path / _NAME
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(path)]) == cli.EXIT_OK
    return path


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    project: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    assert window.open_project(project)
    _finish_job(window)
    yield window
    window.language_actions["en"].trigger()  # the translator belongs to the application
    dispose_window(qapp, window)


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The title and text of every message box; clicks the button that goes on with an export."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []

    def answer(box: QMessageBox) -> int:
        assert box.textFormat() == Qt.TextFormat.PlainText  # a name may look like markup
        shown.append((box.windowTitle(), box.text()))
        for button in box.buttons():
            if button.text().replace("&", "") in _GO_ON:
                button.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", answer)
    return shown


@pytest.fixture(params=["en", "pl"])
def tr(
    request: pytest.FixtureRequest, qapp: "QApplication", window: "MainWindow"
) -> Callable[[str], str]:
    """Switch the window to a language and return its texts (rule 0: no Polish in the tests)."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    if request.param == "en":
        return _english
    window.language_actions["pl"].trigger()
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))

    def translate(source: str) -> str:
        text = translator.translate("MainWindow", source)
        assert text, f"no Polish translation for {source!r}"
        assert text != source
        return text

    return translate


def _english(source: str) -> str:
    return source


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


def _set_and_save(window: "MainWindow") -> None:
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.01)
    _save(window)


def _save(window: "MainWindow") -> None:
    assert window.save_current_project()
    _finish_job(window)


def _analyze(window: "MainWindow") -> None:
    assert window.start_analysis(_COARSE)
    _finish_job(window)
    assert window.shown_analysis is not None


def _export(window: "MainWindow", name: str = "report.html") -> Path:
    path = window.project_path
    assert path is not None
    report = path.with_name(name)
    assert window.export_report(report)
    _finish_job(window)
    assert report.is_file()
    return report


def _export_with_dialog(window: "MainWindow", monkeypatch: pytest.MonkeyPatch) -> None:
    """Export through the menu's function, which asks about unsaved changes first."""
    from PySide6.QtWidgets import QFileDialog

    path = window.project_path
    assert path is not None
    report = path.with_name("report.html")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(report), ""))
    assert window.export_report_dialog()
    _finish_job(window)
    assert report.is_file()


def _turn_mold(path: Path) -> None:
    assert cli.main(["set-mold", str(path), "--top=-z"]) == cli.EXIT_OK


def _write(loaded: LoadedProject, path: Path, **update: object) -> None:
    """Another program writes ``loaded``, with the project fields ``update``, to ``path``."""
    changed = dataclasses.replace(loaded, project=loaded.project.model_copy(update=update))
    save_project(changed.project, path, changed.files, provenance=changed.provenance)


def _text(
    tr: Callable[[str], str],
    *settings: tuple[str, str, str],
    report: str = "report.html",
    analysis: bool = False,
    set_again: bool = False,
) -> str:
    parts = [tr(_INTRO).format(name=_NAME, report=report)]
    if settings:
        parts.append(tr(_SETTINGS))
        parts += [
            tr(_VALUES).format(setting=tr(setting), window=window, file=file)
            for setting, window, file in settings
        ]
        parts.append(tr(_KEPT))
    if set_again:
        parts.append(tr(_SET_AGAIN))
    if analysis:
        parts.append(tr(_ANALYSIS))
    return "\n\n".join(parts)


@pytest.mark.parametrize("name", ["report.html", "report.pdf"])
def test_a_mold_top_that_differs_in_the_report_is_named(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    caplog: pytest.LogCaptureFixture,
    tr: Callable[[str], str],
    name: str,
) -> None:
    _set_and_save(window)
    _turn_mold(project)
    before = project.read_bytes()

    with caplog.at_level(logging.WARNING):
        report = _export(window, name)

    held = tr(_WITH_PLANE).format(direction="+Z", offset="10")
    in_file = tr(_WITHOUT_PLANE).format(direction=_MINUS_Z)
    text = _text(tr, (_MOLD, held, in_file), report=name, set_again=True)
    assert dialogs == [(tr(_TITLE), text)]
    assert f"another program changed {_NAME}, the report {name} differs" in caplog.text
    if name.endswith(".html"):
        assert "-z axis" in report.read_text(encoding="utf-8")
    assert window.statusBar().currentMessage() == tr("Report written: {file}").format(file=name)
    # An export changes neither the project shown nor the file.
    assert window.mold_orientation is not None
    assert window.mold_orientation.axis == "+z"
    assert window.parting_plane is not None
    assert not window.is_modified
    assert project.read_bytes() == before


def test_the_missing_analysis_is_named_and_the_advice_works(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]], tr: Callable[[str], str]
) -> None:
    older = load_project(project)
    _analyze(window)
    _write(older, project)

    _export(window)
    assert dialogs == [(tr(_TITLE), _text(tr, analysis=True))]
    assert window.shown_analysis is not None

    _save(window)
    _export(window)
    assert len(dialogs) == 1
    assert len(load_project(project).project.analyses) == 1


def test_the_advice_brings_the_mold_top_of_the_window_into_the_report(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]]
) -> None:
    _set_and_save(window)
    _turn_mold(project)
    _export(window)

    _save(window)  # takes over the mold top of the file
    _set_and_save(window)
    report = _export(window)

    assert [title for title, _ in dialogs] == [_TITLE, "Project settings changed"]
    assert "+z axis" in report.read_text(encoding="utf-8")


def test_an_analysis_the_user_was_asked_about_is_not_named_again(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    older = load_project(project)

    def read_back(path: Path) -> LoadedProject:
        _write(older, path)  # right after the analysis was stored
        return load_project(path)

    with monkeypatch.context() as patch:
        patch.setattr(analysis_worker, "load_project", read_back)
        _analyze(window)
    assert [title for title, _ in dialogs] == ["Analysis not stored"]
    dialogs.clear()

    _export_with_dialog(window, monkeypatch)
    assert [title for title, _ in dialogs] == ["Analysis not in the report"]


def test_one_message_names_all_settings_and_the_missing_analysis(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]]
) -> None:
    older = load_project(project)
    _set_and_save(window)
    _analyze(window)
    _write(older, project, alloy_id=_ALLOY, name="<b>Lever</b>")

    _export(window)

    held = _WITH_PLANE.format(direction="+Z", offset="10")
    text = _text(
        _english,
        (_MOLD, held, _NOT_SET),
        ("Alloy", _NOT_SET, _ALLOY),
        ("Project name", "box", "<b>Lever</b>"),
        analysis=True,
        set_again=True,
    )
    assert dialogs == [(_TITLE, text)]
    _save(window)  # no question about the missing analysis on closing


def test_no_second_message_about_the_unsaved_changes(
    window: "MainWindow",
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_and_save(window)
    assert window.set_mold_top("+x")

    _export_with_dialog(window, monkeypatch)

    assert [title for title, _ in dialogs] == ["Unsaved changes"]
    assert window.is_modified
    _save(window)  # no question about unsaved changes on closing


def test_with_unsaved_changes_only_the_changes_of_the_other_program_are_named(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_and_save(window)
    assert window.set_mold_top("+x")
    _write(load_project(project), project, alloy_id=_ALLOY)

    _export_with_dialog(window, monkeypatch)

    assert [title for title, _ in dialogs] == ["Unsaved changes", _TITLE]
    assert dialogs[1][1] == _text(_english, ("Alloy", _NOT_SET, _ALLOY))
    _save(window)


def test_a_setting_changed_in_the_window_and_in_the_file_is_named(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert window.set_mold_top("+z")
    _save(window)
    assert window.set_mold_top("+x")
    _turn_mold(project)

    _export_with_dialog(window, monkeypatch)

    held = _WITHOUT_PLANE.format(direction="+X")
    in_file = _WITHOUT_PLANE.format(direction=_MINUS_Z)
    assert dialogs[1:] == [(_TITLE, _text(_english, (_MOLD, held, in_file), set_again=True))]
    assert window.set_mold_top("-z")  # as in the file, so that the save has no conflict
    _save(window)


@pytest.mark.parametrize("change", ["none", "analysis added", "results file renamed"])
def test_no_message_when_the_report_has_what_the_window_shows(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]], change: str
) -> None:
    _set_and_save(window)
    _analyze(window)
    if change == "analysis added":
        assert cli.main(["analyze", str(project), "--spacing-mm", "4"]) == cli.EXIT_OK
    elif change == "results file renamed":  # as a merge does when the name is taken
        loaded = load_project(project)
        [record] = loaded.project.analyses
        assert record.results_file is not None
        files = dict(loaded.files)
        new_name = "results/analysis-0042.npz"
        files[new_name] = files.pop(record.results_file)
        renamed = record.model_copy(update={"results_file": new_name})
        steps = [
            step.model_copy(
                update={
                    "outputs": [new_name if o == record.results_file else o for o in step.outputs]
                }
            )
            for step in loaded.provenance.steps
        ]
        save_project(
            loaded.project.model_copy(update={"analyses": [renamed]}),
            project,
            files,
            provenance=loaded.provenance.model_copy(update={"steps": steps}),
        )

    _export(window)
    _export(window, "report.pdf")

    assert dialogs == []
