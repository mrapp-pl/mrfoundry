"""The window says when it takes over settings another program changed in the file (issue #2831).

The window saves its settings before an analysis. A program that writes the project file after that
replaces them, and the window shows the values of the file when it reads the project back. The other
program runs here at a fixed point of the job, so the tests wait for no race.
"""

import dataclasses
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import trimesh

from mrfoundry.app import analysis_worker, child_jobs, cli
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.project import LoadedProject, load_project, save_project
from mrfoundry.workflow import run_distance_analysis

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_COARSE = AnalysisResolution(spacing_mm=5.0)
_NAME = "box.mrcast"

_TITLE = "Project settings changed"
_INTRO = (
    "Another program changed the project file {name} while it was open here. The window now uses "
    "the settings of the file:"
)
_CHANGE = "{setting}\n- before: {before}\n- now: {now}"
_ADVICE = (
    "To go back to the earlier mold top, parting plane or alloy, set it again in this window and "
    "save the project."
)
_MOLD = "Mold top and parting plane"
_WITH_PLANE = "mold top {direction}, parting plane at {offset} mm"
_WITHOUT_PLANE = "mold top {direction}, no parting plane"
_NOT_SET = "not set"

_LOST_TITLE = "Analysis not stored"
_LOST_TEXT = (
    "The analysis finished, but another program replaced the project file {name} while the "
    "result was being stored. The analysis shown is not stored in the project.\n"
    "Run the analysis again to store it."
)
_NOT_RESTORED = "Running the analysis again does not restore the earlier settings."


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
    """The title and text of every message box, which closes at once."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []

    def close_at_once(box: QMessageBox) -> int:
        assert box.textFormat() == Qt.TextFormat.PlainText  # a name may look like markup
        shown.append((box.windowTitle(), box.text()))
        return 0

    monkeypatch.setattr(QMessageBox, "exec", close_at_once)
    return shown


@pytest.fixture(params=["en", "pl"])
def tr(
    request: pytest.FixtureRequest, qapp: "QApplication", window: "MainWindow"
) -> Callable[[str], str]:
    """Switch the window to a language and return its texts (rule 0: no Polish in the tests)."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    if request.param == "en":
        return lambda source: source
    window.language_actions["pl"].trigger()
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))

    def translate(source: str) -> str:
        text = translator.translate("MainWindow", source)
        assert text, f"no Polish translation for {source!r}"
        assert text != source
        return text

    return translate


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


def _analyze(window: "MainWindow") -> None:
    results: list[bool] = []
    window.analysis_finished.connect(results.append)
    assert window.start_analysis(_COARSE)
    _finish_job(window)
    window.analysis_finished.disconnect(results.append)
    assert results == [True]


def _save(window: "MainWindow") -> None:
    assert window.save_current_project()
    _finish_job(window)


def _set_in_window(window: "MainWindow") -> None:
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.01)


def _turn_mold(path: Path) -> None:
    assert cli.main(["set-mold", str(path), "--top=-z"]) == cli.EXIT_OK


def _write(other: LoadedProject) -> Callable[[Path], object]:
    """A program that read the project earlier as ``other`` and writes it now."""
    return lambda path: save_project(other.project, path, other.files, provenance=other.provenance)


def _with(loaded: LoadedProject, **update: object) -> LoadedProject:
    return dataclasses.replace(loaded, project=loaded.project.model_copy(update=update))


def _while_computing(
    monkeypatch: pytest.MonkeyPatch, project: Path, other_program: Callable[[Path], object]
) -> None:
    """Let ``other_program`` run after the window has saved and before the analysis is stored."""

    def run_after_the_other_program(*args: Any, **kwargs: Any) -> Any:
        other_program(project)
        return run_distance_analysis(*args, **kwargs)

    monkeypatch.setattr(child_jobs, "run_distance_analysis", run_after_the_other_program)


def _before_reading_back(
    monkeypatch: pytest.MonkeyPatch, other_program: Callable[[Path], object]
) -> None:
    """Let ``other_program`` run after the analysis is stored and before it is read back."""

    def read_back(path: Path) -> LoadedProject:
        other_program(path)
        return load_project(path)

    monkeypatch.setattr(analysis_worker, "load_project", read_back)


def _settings_text(tr: Callable[[str], str], *changes: tuple[str, str, str]) -> str:
    """The text that names ``changes``: the setting, its old and its new value."""
    named = [
        tr(_CHANGE).format(setting=tr(setting), before=before, now=now)
        for setting, before, now in changes
    ]
    return "\n\n".join([tr(_INTRO).format(name=_NAME), *named, tr(_ADVICE)])


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_a_mold_top_set_by_another_program_during_the_analysis_is_named(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
) -> None:
    """Case A of the issue: ``mrf set-mold`` while the window computes."""
    _set_in_window(window)
    _while_computing(monkeypatch, project, _turn_mold)

    _analyze(window)

    before = tr(_WITH_PLANE).format(direction="+Z", offset="10")
    now = tr(_WITHOUT_PLANE).format(direction="\N{MINUS SIGN}Z")
    assert dialogs == [(tr(_TITLE), _settings_text(tr, (_MOLD, before, now)))]
    # The values of the file stay, in the window and in the file.
    assert window.mold_orientation is not None
    assert window.mold_orientation.axis == "-z"
    assert not window.is_modified
    stored = load_project(project).project
    assert stored.casting_model is not None
    assert stored.casting_model.mold_orientation == window.mold_orientation
    assert len(stored.analyses) == 1

    _save(window)
    assert len(dialogs) == 1  # said once


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_settings_dropped_by_a_program_with_an_older_state_are_named(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
) -> None:
    """Case B of the issue: another program writes what it read before the window saved."""
    other = load_project(project)
    _set_in_window(window)
    _while_computing(monkeypatch, project, _write(other))

    _analyze(window)

    before = tr(_WITH_PLANE).format(direction="+Z", offset="10")
    assert dialogs == [(tr(_TITLE), _settings_text(tr, (_MOLD, before, tr(_NOT_SET))))]
    assert window.mold_orientation is None
    assert len(load_project(project).project.analyses) == 1


def test_one_message_names_the_lost_analysis_and_the_lost_settings(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
) -> None:
    """Case C of the issue: as B, but after the analysis was stored."""
    other = load_project(project)
    _set_in_window(window)
    _before_reading_back(monkeypatch, _write(other))

    _analyze(window)

    before = tr(_WITH_PLANE).format(direction="+Z", offset="10")
    text = "\n\n".join(
        [
            tr(_LOST_TEXT).format(name=_NAME),
            _settings_text(tr, (_MOLD, before, tr(_NOT_SET))),
            tr(_NOT_RESTORED),
        ]
    )
    assert dialogs == [(tr(_LOST_TITLE), text)]
    assert load_project(project).project.analyses == []


def test_save_gives_the_same_message(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]], tr: Callable[[str], str]
) -> None:
    _set_in_window(window)
    _save(window)
    assert dialogs == []
    _turn_mold(project)

    _save(window)

    before = tr(_WITH_PLANE).format(direction="+Z", offset="10")
    now = tr(_WITHOUT_PLANE).format(direction="\N{MINUS SIGN}Z")
    assert dialogs == [(tr(_TITLE), _settings_text(tr, (_MOLD, before, now)))]
    assert window.statusBar().currentMessage() == tr("Project saved: {file}").format(file=_NAME)
    assert not window.is_modified

    _save(window)
    assert len(dialogs) == 1


def test_save_as_gives_the_same_message(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]], tr: Callable[[str], str]
) -> None:
    _set_in_window(window)
    _save(window)
    _turn_mold(project)
    copy = project.with_name("copy.mrcast")

    assert window.save_project_as(copy)
    _finish_job(window)

    before = tr(_WITH_PLANE).format(direction="+Z", offset="10")
    now = tr(_WITHOUT_PLANE).format(direction="\N{MINUS SIGN}Z")
    # The text names the file another program changed, not the new one.
    assert dialogs == [(tr(_TITLE), _settings_text(tr, (_MOLD, before, now)))]
    assert window.project_path == copy
    message = tr("Project saved: {file}").format(file=copy.name)
    assert window.statusBar().currentMessage() == message
    stored = load_project(copy).project.casting_model
    assert stored is not None
    assert stored.mold_orientation == window.mold_orientation

    # The new file is the one compared from now on, and it has not changed.
    assert window.save_project_as(project.with_name("second.mrcast"))
    _finish_job(window)
    assert len(dialogs) == 1


def test_save_as_gives_no_message_for_a_setting_changed_only_in_the_window(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]]
) -> None:
    _set_in_window(window)

    assert window.save_project_as(project.with_name("copy.mrcast"))
    _finish_job(window)

    assert dialogs == []


def test_the_save_before_an_analysis_gives_the_message_once(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]]
) -> None:
    _write(_with(load_project(project), alloy_id="fictitious_steel_a"))(project)
    _set_in_window(window)

    _analyze(window)

    # Without the advice: the window has no command that clears an alloy.
    assert dialogs == [
        (
            _TITLE,
            f"{_INTRO.format(name=_NAME)}\n\nAlloy\n- before: not set\n- now: fictitious_steel_a",
        )
    ]
    stored = load_project(project).project
    assert stored.alloy_id == "fictitious_steel_a"
    assert stored.casting_model is not None
    assert stored.casting_model.parting_plane is not None
    assert len(stored.analyses) == 1


def test_every_changed_setting_is_named(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]]
) -> None:
    _set_in_window(window)
    _save(window)
    _write(_with(load_project(project), alloy_id="fictitious_steel_a", name="<b>Lever</b>"))(
        project
    )
    # Less than the panels show, so the message gives all digits.
    assert cli.main(["set-mold", str(project), "--parting-height", "10.000001"]) == cli.EXIT_OK

    _analyze(window)

    [(title, text)] = dialogs
    assert title == _TITLE
    assert text == _settings_text(
        lambda source: source,
        (
            _MOLD,
            _WITH_PLANE.format(direction="+Z", offset="10"),
            _WITH_PLANE.format(direction="+Z", offset="10.000001"),
        ),
        ("Alloy", _NOT_SET, "fictitious_steel_a"),
        ("Project name", "box", "<b>Lever</b>"),
    )


def test_a_mold_top_set_for_the_first_time_comes_without_advice(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]]
) -> None:
    _turn_mold(project)

    _save(window)

    [(_, text)] = dialogs
    assert text.endswith("- before: not set\n- now: mold top \N{MINUS SIGN}Z, no parting plane")


def test_a_new_project_name_comes_without_advice_the_window_cannot_follow(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]]
) -> None:
    _write(_with(load_project(project), name="Lever"))(project)

    _analyze(window)

    [(_, text)] = dialogs
    assert text.endswith("Project name\n- before: box\n- now: Lever")


@pytest.mark.parametrize("added", [False, True])
def test_no_message_when_no_setting_changed(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    added: bool,
) -> None:
    _set_in_window(window)
    _save(window)
    if added:
        assert cli.main(["analyze", str(project), "--spacing-mm", "4"]) == cli.EXIT_OK

    _analyze(window)
    _save(window)

    assert dialogs == []
    assert len(load_project(project).project.analyses) == (2 if added else 1)
