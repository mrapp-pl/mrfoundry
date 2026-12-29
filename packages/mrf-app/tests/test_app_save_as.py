"""File > Save as writes the open project to a new file, or keeps a model opened without one.

The STL and STEP models are generated in ``tmp_path``; no CAD files are committed. The file
dialogs and questions are monkeypatched.
"""

import io
import os
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import redirect_stdout
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (100.0, 80.0, 50.0)
_TITLE_SUFFIX = " - mrFOUNDRY Cast Design"


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make() -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en")
        # As in test_app_projects.py: the Windows CI runners cannot create the VTK OpenGL
        # context, so there the tests check the unshown window.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    # A test may leave unsaved changes: answer the "Unsaved changes" question with Discard.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        for window in windows:
            window.set_language("en")
            dispose_window(qapp, window)


@pytest.fixture
def window(make_window: Callable[[], "MainWindow"]) -> "MainWindow":
    return make_window()


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job has ended."""
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _stl_file(path: Path) -> Path:
    import trimesh

    trimesh.creation.box(extents=list(_BOX_MM)).export(path, file_type="stl")
    return path


def _stl_project(window: "MainWindow", tmp_path: Path) -> Path:
    project = tmp_path / "block.mrcast"
    assert window.create_project(_stl_file(tmp_path / "block.stl"), "mm", project)
    _finish_job(window)
    assert window.project_path == project
    return project


def _open_stl_model(window: "MainWindow", tmp_path: Path) -> Path:
    model = _stl_file(tmp_path / "block.stl")
    assert window.load_model(model, "mm")
    _finish_job(window)
    assert window.project_path is None
    return model


def _answer_save_dialog(
    monkeypatch: pytest.MonkeyPatch, answer: str | None
) -> list[tuple[str, str, str]]:
    """Make the save dialogs return ``answer`` (``None`` cancels); return how they were opened."""
    from PySide6.QtWidgets import QFileDialog

    seen: list[tuple[str, str, str]] = []

    def fake_save(_parent: object, title: str, start: str, filters: str) -> tuple[str, str]:
        seen.append((title, start, filters))
        return ("" if answer is None else answer), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", fake_save)
    return seen


def _no_error_dialog(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Record the message boxes the window would show instead of showing them."""
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    return shown


def test_save_as_action_uses_the_standard_key_and_needs_something_to_save(
    window: "MainWindow", tmp_path: Path
) -> None:
    from PySide6.QtGui import QKeySequence

    action = window.save_project_as_action
    assert action in window.file_menu.actions()
    assert action.text() == "Save &as..."
    standard = QKeySequence.keyBindings(QKeySequence.StandardKey.SaveAs)
    # The platform's Save As keys, or Ctrl+Shift+S where Qt has none (Windows).
    assert action.shortcuts() == (standard or [QKeySequence("Ctrl+Shift+S")])
    assert action.shortcuts()
    # The demo solid is shown: there is nothing to save.
    assert not action.isEnabled()
    assert not window.save_as_dialog()

    _open_stl_model(window, tmp_path)
    assert action.isEnabled()
    assert not window.save_project_action.isEnabled()


def test_save_as_writes_the_open_project_to_a_new_file_and_leaves_the_old_one(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    window.mold_top_actions["+y"].trigger()  # an unsaved change
    orientation = window.mold_orientation
    assert orientation is not None
    assert window.is_modified
    old_bytes = project.read_bytes()
    copy_dir = tmp_path / "copies"
    copy_dir.mkdir()
    seen = _answer_save_dialog(monkeypatch, str(copy_dir / "variant"))

    window.save_project_as_action.trigger()
    _finish_job(window)

    new = copy_dir / "variant.mrcast"
    assert seen == [("Save project as", str(project), ";;".join(window.project_file_filters()))]
    assert project.read_bytes() == old_bytes
    assert window.project_path == new
    assert window.windowTitle() == "variant.mrcast" + _TITLE_SUFFIX
    assert not window.is_modified
    assert window.statusBar().currentMessage() == "Project saved: variant.mrcast"
    saved = load_project(new)
    old = load_project(project)
    assert saved.project.casting_model is not None
    assert saved.project.casting_model.mold_orientation == orientation
    assert dict(saved.files) == dict(old.files)
    assert saved.provenance == old.provenance

    # File > Save now writes the new file; the old one stays as it was.
    window.mold_top_actions["+z"].trigger()
    window.save_project_action.trigger()
    _finish_job(window)
    assert project.read_bytes() == old_bytes
    held = window.loaded_project
    assert held is not None
    assert load_project(new).project.casting_model == held.project.casting_model
    assert window.statusBar().currentMessage() == "Project saved: variant.mrcast"


def test_save_as_keeps_analyses_another_program_stored_in_the_open_file(
    window: "MainWindow", tmp_path: Path
) -> None:
    from mrfoundry.app.cli import main as mrf
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    # "mrf analyze" adds an analysis to the file while the window holds the project.
    with redirect_stdout(io.StringIO()):
        assert mrf(["analyze", str(project)]) == 0
    old_bytes = project.read_bytes()

    new = tmp_path / "copy.mrcast"
    assert window.save_project_as(new)
    _finish_job(window)

    assert project.read_bytes() == old_bytes
    assert len(load_project(new).project.analyses) == 1
    assert window.project_panel.analyses_list.topLevelItemCount() == 1


def test_save_as_onto_the_open_file_is_a_plain_save(window: "MainWindow", tmp_path: Path) -> None:
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    window.mold_top_actions["+x"].trigger()

    assert window.save_project_as(tmp_path / "block")  # ".mrcast" is added
    _finish_job(window)

    assert window.project_path == project
    assert not window.is_modified
    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.mold_orientation == window.mold_orientation


def test_save_as_after_open_model_creates_a_project_holding_the_model(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.project import load_project

    model = _open_stl_model(window, tmp_path)
    seen = _answer_save_dialog(monkeypatch, str(tmp_path / "kept"))

    window.save_project_as_action.trigger()
    _finish_job(window)

    target = tmp_path / "kept.mrcast"
    assert seen == [
        (
            "Save project as",
            str(tmp_path / "block.mrcast"),
            ";;".join(window.project_file_filters()),
        )
    ]
    assert window.project_path == target
    assert window.windowTitle() == "kept.mrcast" + _TITLE_SUFFIX
    assert not window.project_panel.isHidden()
    assert window.save_project_action.isEnabled()
    assert window.statusBar().currentMessage() == "Project saved: kept.mrcast"
    loaded = load_project(target)
    reference = loaded.project.casting_model
    assert reference is not None
    assert reference.original_units == "mm"
    assert loaded.files[reference.path] == model.read_bytes()
    assert loaded.project.analyses == []


@pytest.mark.parametrize(
    ("model_name", "suggested_name"),
    [
        ("..stl", "..mrcast"),
        ("x..stl", "x..mrcast"),
        ("cube.stl", "cube.mrcast"),
        # Only the model's suffix is replaced, as in New project: ``.mrcast`` is not collapsed.
        ("a.mrcast.stl", "a.mrcast.mrcast"),
    ],
)
def test_save_as_after_open_model_suggests_the_name_new_project_suggests(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    model_name: str,
    suggested_name: str,
) -> None:
    # A model named ``..stl`` has the stem ``.``: ``Path.with_suffix("")`` raises for it.
    model = _stl_file(tmp_path / model_name)
    assert window.load_model(model, "mm")
    _finish_job(window)
    assert window.project_path is None
    seen = _answer_save_dialog(monkeypatch, None)

    assert not window.save_as_dialog()
    assert window.ask_project_target(model) is None

    suggested = str(tmp_path / suggested_name)
    assert [start for _title, start, _filters in seen] == [suggested, suggested]
    assert list(tmp_path.glob("*.mrcast")) == []


@pytest.mark.parametrize("damage", ["garbage", "another model", "unreadable"])
def test_save_as_rescues_unsaved_changes_when_the_open_file_cannot_be_read(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    window.mold_top_actions["+y"].trigger()
    orientation = window.mold_orientation
    if damage == "garbage":
        project.write_bytes(b"not a project")
    elif damage == "unreadable":  # the disk fails while Save as reads the open file
        from mrfoundry.app import background_jobs

        disk_error = OSError(5, "Input/output error", str(project))

        def unreadable(_path: Path) -> object:
            raise disk_error

        monkeypatch.setattr(background_jobs, "load_project", unreadable)
    else:  # another program replaced the file with a project of another model
        other = tmp_path / "other"
        other.mkdir()
        import trimesh

        trimesh.creation.box(extents=[10.0, 20.0, 30.0]).export(
            other / "block.stl", file_type="stl"
        )
        from mrfoundry.app.model_readers import build_reader_registry
        from mrfoundry.workflow import create_project_from_import, import_casting_model

        result = import_casting_model(other / "block.stl", "mm", registry=build_reader_registry())
        create_project_from_import(result, project, overwrite=True)
    old_bytes = project.read_bytes()
    # (title, text, "Show Details..." text). A plain QMessageBox.warning has no details.
    warnings: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        "PySide6.QtWidgets.QMessageBox.warning",
        lambda _parent, title, text, *_args: warnings.append((title, text, "")),
    )
    monkeypatch.setattr(
        "PySide6.QtWidgets.QMessageBox.exec",
        lambda box: warnings.append((box.windowTitle(), box.text(), box.detailedText())),
    )
    rescue = tmp_path / "rescue.mrcast"

    assert window.save_project_as(rescue)
    _finish_job(window)

    assert project.read_bytes() == old_bytes
    assert window.project_path == rescue
    stored = load_project(rescue).project.casting_model
    assert stored is not None
    assert stored.mold_orientation == orientation
    could_not_read = (
        "The project was saved as rescue.mrcast, but the open file block.mrcast could not be "
        "read, so analyses and settings another program may have changed in it are not in "
        "rescue.mrcast:\n"
    )
    if damage == "garbage":
        expected = could_not_read + "The file is damaged or is not a valid mrFOUNDRY project."
        error_class = "CorruptedProjectError"
        detail_part = "block.mrcast"
    elif damage == "unreadable":
        expected = (
            could_not_read + "A file operation failed (disk, permissions, or the file is in use)."
        )
        error_class = "OSError"
        detail_part = str(disk_error)  # quotes the path with repr, as Windows paths need
    else:  # the file was read: it holds another model, and Save as never writes it
        expected = (
            "The project was saved as rescue.mrcast, but the open file block.mrcast now holds "
            "another casting model, so its analyses are not in rescue.mrcast."
        )
        error_class = "ProjectMismatchError"
        detail_part = "another casting model"
    assert [(title, text) for title, text, _details in warnings] == [
        ("Analyses not merged", expected)
    ]
    # The technical detail of the error is under "Show Details...", not in the main text.
    details = warnings[0][2]
    assert details.startswith(f"{error_class}: ")
    assert detail_part in details
    assert details not in expected


def test_save_as_rescues_unsaved_changes_when_the_open_file_cannot_be_checked(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    window.mold_top_actions["+y"].trigger()
    orientation = window.mold_orientation
    # The system refuses the status of a file in a folder without access (issue #1813). Raised
    # here by a patch: the superuser and Windows do not follow chmod. Path.stat is patched, not
    # Path.exists: on Python 3.14 the latter returns False instead of raising (issue #1826).
    denied = PermissionError(13, "Permission denied", str(project))
    path_stat = Path.stat

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path == project:
            raise denied
        return path_stat(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", stat)
    shown = _no_error_dialog(monkeypatch)
    rescue = tmp_path / "rescue.mrcast"

    assert window.save_project_as(rescue)
    _finish_job(window)

    assert window.project_path == rescue
    assert not window.is_modified
    stored = load_project(rescue).project.casting_model
    assert stored is not None
    assert stored.mold_orientation == orientation
    assert shown == [
        (
            "Analyses not merged",
            "The project was saved as rescue.mrcast, but the open file block.mrcast could not be "
            "read, so analyses and settings another program may have changed in it are not in "
            "rescue.mrcast:\n"
            "Access to the file was denied.",
        )
    ]


def test_save_as_gives_no_warning_when_the_open_file_is_gone(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    window.mold_top_actions["+y"].trigger()
    orientation = window.mold_orientation
    project.unlink()
    shown = _no_error_dialog(monkeypatch)
    rescue = tmp_path / "rescue.mrcast"

    assert window.save_project_as(rescue)
    _finish_job(window)

    assert shown == []
    assert window.project_path == rescue
    assert not project.exists()
    stored = load_project(rescue).project.casting_model
    assert stored is not None
    assert stored.mold_orientation == orientation


def test_save_as_after_open_model_drops_the_unstored_analysis(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.project import load_project

    _open_stl_model(window, tmp_path)
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    _finish_job(window)
    assert finished == [True]
    assert window.shown_analysis is not None
    asked = _no_error_dialog(monkeypatch)

    assert window.save_project_as(tmp_path / "kept.mrcast")
    _finish_job(window)

    assert asked == []  # only the dialog of File > Save as asks
    # The workflow stores an analysis only while it runs on a project.
    assert load_project(tmp_path / "kept.mrcast").project.analyses == []
    assert window.shown_analysis is None
    assert window.project_panel.analyses_list.topLevelItemCount() == 0


def _analyze(window: "MainWindow", *, hot_spots: bool = False) -> None:
    """Run an analysis, and find the hot spots on it when ``hot_spots``."""
    assert window.start_analysis()
    _finish_job(window)
    assert window.shown_analysis is not None
    if hot_spots:
        assert window.find_hot_spots()
        _finish_job(window)
        assert window.feeding_zone_panel.analysis is not None


def _answer_question(
    monkeypatch: pytest.MonkeyPatch, button_text: str
) -> list[tuple[str, str, list[str]]]:
    """Click the button ``button_text`` of each message box; return title, text and buttons."""
    from PySide6.QtWidgets import QMessageBox

    asked: list[tuple[str, str, list[str]]] = []

    def click(box: QMessageBox) -> int:
        buttons = {button.text().replace("&", ""): button for button in box.buttons()}
        asked.append((box.windowTitle(), box.text(), sorted(buttons)))
        buttons[button_text].click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", click)
    return asked


def test_save_as_asks_before_the_results_of_an_opened_model_are_lost(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.project import load_project

    _open_stl_model(window, tmp_path)
    _analyze(window, hot_spots=True)
    shown, zones = window.shown_analysis, window.feeding_zone_panel.analysis
    dialogs = _answer_save_dialog(monkeypatch, str(tmp_path / "kept"))
    question = (
        "Analysis results will be lost",
        "The analysis of block.stl was run without a project. Its results are not stored in "
        "the new project and are cleared from the window: you have to run the analysis again "
        "in the new project.",
        ["Cancel", "Save without results"],
    )

    asked = _answer_question(monkeypatch, "Cancel")
    window.save_project_as_action.trigger()

    assert asked == [question]
    assert dialogs == []  # asked before the file dialog
    assert not window.is_busy
    assert list(tmp_path.glob("*.mrcast")) == []
    assert window.project_path is None
    assert window.shown_analysis is shown
    assert window.feeding_zone_panel.analysis is zones

    asked = _answer_question(monkeypatch, "Save without results")
    window.save_project_as_action.trigger()
    _finish_job(window)

    assert asked == [question]
    assert len(dialogs) == 1
    assert window.project_path == tmp_path / "kept.mrcast"
    assert load_project(tmp_path / "kept.mrcast").project.analyses == []
    assert window.shown_analysis is None
    assert window.feeding_zone_panel.analysis is None


@pytest.mark.parametrize("key_name", ["Key_Escape", "Key_Return"])
def test_save_as_question_about_lost_results_cancels_by_default(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key_name: str
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    _open_stl_model(window, tmp_path)
    _analyze(window)
    dialogs = _answer_save_dialog(monkeypatch, str(tmp_path / "kept"))
    pressed: list[str] = []

    def press_key(box: QMessageBox) -> int:
        box.show()
        pressed.append(box.windowTitle())
        default = box.defaultButton()
        assert default is not None
        QTest.keyClick(default, getattr(Qt.Key, key_name))
        assert not box.isVisible()
        return box.result()

    monkeypatch.setattr(QMessageBox, "exec", press_key)
    assert not window.save_as_dialog()

    assert pressed == ["Analysis results will be lost"]
    assert dialogs == []
    assert window.shown_analysis is not None


def test_save_as_does_not_ask_when_no_results_are_lost(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _no_error_dialog(monkeypatch)
    _answer_save_dialog(monkeypatch, str(tmp_path / "first"))

    _open_stl_model(window, tmp_path)  # no analysis yet
    assert window.save_as_dialog()
    _finish_job(window)
    assert window.project_path == tmp_path / "first.mrcast"

    _analyze(window)  # stored in the open project
    _answer_save_dialog(monkeypatch, str(tmp_path / "second"))
    assert window.save_as_dialog()
    _finish_job(window)
    assert window.project_path == tmp_path / "second.mrcast"
    assert window.shown_analysis is not None

    # The results of a model shown before the current one are gone already.
    other = _stl_file(tmp_path / "other.stl")
    assert window.load_model(other, "mm")
    _finish_job(window)
    _answer_save_dialog(monkeypatch, str(tmp_path / "third"))
    assert window.save_as_dialog()
    _finish_job(window)
    assert window.project_path == tmp_path / "third.mrcast"
    assert asked == []


def test_save_as_question_about_lost_results_is_translated(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_stl_model(window, tmp_path)
    _analyze(window)
    window.set_language("pl")
    asked = _answer_question(monkeypatch, "Anuluj")

    assert not window.save_as_dialog()

    assert asked == [
        (
            "Wyniki analizy zostaną utracone",
            "Analizę modelu block.stl wykonano bez projektu. Jej wyniki nie zostaną zapisane w "
            "nowym projekcie i znikną z okna: w nowym projekcie trzeba uruchomić analizę "
            "ponownie.",
            ["Anuluj", "Zapisz bez wyników"],
        )
    ]


def test_save_as_after_open_model_does_not_store_a_changed_model(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _open_stl_model(window, tmp_path)
    model.write_bytes(model.read_bytes() + b"\n")
    shown = _no_error_dialog(monkeypatch)

    assert window.save_project_as(tmp_path / "kept.mrcast")
    _finish_job(window)

    assert not (tmp_path / "kept.mrcast").exists()
    assert window.project_path is None
    assert [title for title, _text in shown] == ["Cannot save project"]
    # Issue #1223: the reason names the casting model, not "The data is not valid ...".
    assert "The casting model could not be imported." in shown[0][1]


def test_save_as_after_open_model_reports_a_deleted_model(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _open_stl_model(window, tmp_path)
    model.unlink()
    shown = _no_error_dialog(monkeypatch)

    assert window.save_project_as(tmp_path / "kept.mrcast")
    _finish_job(window)

    assert not (tmp_path / "kept.mrcast").exists()
    assert window.project_path is None
    assert [title for title, _text in shown] == ["Cannot save project"]
    # Issue #1223: not "The file was not found.", which reads as if the project was missing.
    assert "The casting model could not be imported." in shown[0][1]


def test_save_as_after_open_model_stores_the_step_solid(
    window: "MainWindow", tmp_path: Path
) -> None:
    from mrfoundry.cad import make_box_with_cylinder, write_step

    step = tmp_path / "housing.step"
    write_step(make_box_with_cylinder(), step)
    assert window.load_model(step)
    _finish_job(window)
    assert not window.has_step_solid

    assert window.save_project_as(tmp_path / "housing.mrcast")
    _finish_job(window)

    assert window.project_path == tmp_path / "housing.mrcast"
    assert window.has_step_solid
    assert window.export_step_action.isEnabled()


def test_save_as_asks_before_replacing_a_file_the_suffix_led_to(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    project = _stl_project(window, tmp_path)
    existing = tmp_path / "x.mrcast"
    existing.write_bytes(b"precious")
    asked: list[str] = []

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        asked.append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", question)
    _answer_save_dialog(monkeypatch, str(tmp_path / "x"))

    assert not window.save_as_dialog()

    assert asked == ["x.mrcast already exists. Do you want to replace it?"]
    assert existing.read_bytes() == b"precious"
    assert window.project_path == project


def test_save_as_replaces_a_confirmed_existing_file(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.project import load_project

    _stl_project(window, tmp_path)
    existing = tmp_path / "x.mrcast"
    existing.write_bytes(b"old")
    # The system dialog confirmed "x.mrcast" itself: no second question.
    _answer_save_dialog(monkeypatch, str(existing))

    assert window.save_as_dialog()
    _finish_job(window)

    assert window.project_path == existing
    assert load_project(existing).project.casting_model is not None


def test_save_as_cancelled_writes_nothing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _stl_project(window, tmp_path)
    _answer_save_dialog(monkeypatch, None)

    assert not window.save_as_dialog()

    assert sorted(path.name for path in tmp_path.glob("*.mrcast")) == ["block.mrcast"]
    assert window.project_path == project


def test_save_as_texts_are_translated(window: "MainWindow") -> None:
    window.set_language("pl")
    assert window.save_project_as_action.text() == "Zapisz j&ako..."
    assert window.save_project_as_action.statusTip().startswith("Zapisz otwarty projekt")
