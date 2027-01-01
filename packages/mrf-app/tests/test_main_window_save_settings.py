"""File > Save when another program changed settings in the open project file (issue #1986).

A setting changed only in the file is kept, shown and named in a message, one changed only in the
window is saved, and the user is asked before a value of the file is replaced. The 3D view need
not render for these tests: they read its actors.
"""

import dataclasses
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.project import CastingModelRef, Project, load_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QMessageBox

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_BOX_M = (0.10, 0.08, 0.05)
_PROFILES = Path(__file__).parents[3] / "tests/fixtures/profiles"
_STEEL_A = "fictitious_steel_a"
_STEEL_B = "fictitious_steel_b"
_SAVE = "Save this window's version"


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
        window = create_main_window(qapp, settings, language="en", view_3d=True)
        # The Windows CI runners cannot create the VTK OpenGL context: there the window is
        # not shown, and the tests read its actors only.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        for window in windows:
            dispose_window(qapp, window)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A box, its lower corner at the origin: mold top +Z, plane 10 mm, no alloy, analyzed."""
    box = trimesh.creation.box(extents=_BOX_M)
    box.apply_translation(np.array(_BOX_M) / 2)
    stl = tmp_path / "box.stl"
    box.export(stl, file_type="stl")
    path = tmp_path / "box.mrcast"
    _mrf("import", str(stl), "--unit", "m", "-o", str(path))
    _mrf("set-mold", str(path), "--top", "+z", "--parting-height", "10")
    _mrf("analyze", str(path), "--spacing-mm", "5")
    return path


@pytest.fixture
def window(make_window: Callable[[], "MainWindow"], project: Path) -> "MainWindow":
    """A window that has ``project`` open."""
    return _open(make_window(), project)


def _mrf(*arguments: str) -> None:
    assert cli.main(list(arguments)) == cli.EXIT_OK


def _set_alloy_in_file(path: Path, alloy: str) -> None:
    profile = _PROFILES / alloy.replace("steel", "foundry")
    _mrf("set-alloy", str(path), "--alloy", alloy, "--profile", str(profile))


def _set_alloy(window: "MainWindow", alloy: str) -> None:
    from mrfoundry.app.alloy_choice import AlloyChoice

    choice = AlloyChoice(
        alloy_id=alloy,
        family=None,
        description="",
        confidence=None,
        layers=(),
        origins=(),
        source_keys=(),
        needs_source=False,
    )
    assert window.set_alloy(choice)


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


def _open(window: "MainWindow", path: Path) -> "MainWindow":
    assert window.open_project(path)
    _finish_job(window)
    return window


def _save(window: "MainWindow") -> None:
    assert window.save_current_project()
    _finish_job(window)


def _settings(project: Project) -> tuple[str | None, float | None, str | None]:
    """Mold top, height of the parting plane in millimeters and alloy."""
    model = project.casting_model
    assert model is not None
    top = model.mold_orientation.axis if model.mold_orientation is not None else None
    plane = model.parting_plane
    height_mm = round(plane.offset_m * 1000, 6) if plane is not None else None
    return top, height_mm, project.alloy_id


def _assert_saved_and_shown(
    window: "MainWindow", path: Path, expected: tuple[str | None, float | None, str | None]
) -> None:
    """The file and every part of the window hold the settings ``expected``."""
    stored = load_project(path).project
    assert _settings(stored) == expected
    assert window.loaded_project is not None
    assert window.loaded_project.project == stored
    assert not window.is_modified
    top, height_mm, alloy = expected
    checked = [axis for axis, action in window.mold_top_actions.items() if action.isChecked()]
    assert checked == ([top] if top is not None else [])
    text = window.project_panel.info_text()
    assert f"Project: {stored.name}" in text
    assert (f"Alloy: {alloy}" if alloy is not None else "Alloy: not set") in text
    assert (window.mold_top_actor is None) == (top is None)
    actor = window.parting_plane_actor
    if height_mm is None:
        assert actor is None
    else:
        assert top is not None
        assert window.parting_plane_panel.offset_spin.value() == height_mm
        assert actor is not None
        axis = "xyz".index(top[1])
        np.testing.assert_allclose(
            actor.bounds[2 * axis : 2 * axis + 2], height_mm / 1000, atol=1e-7
        )


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The texts of the messages about settings taken over from the file, which close at once."""
    from PySide6.QtWidgets import QMessageBox

    texts: list[str] = []

    def close_at_once(box: QMessageBox) -> int:
        assert box.windowTitle() == "Project settings changed"
        texts.append(box.text())
        return 0

    monkeypatch.setattr(QMessageBox, "exec", close_at_once)
    return texts


class _Question:
    """Answers the question of the window with the button ``answer`` (``None``: Escape).

    ``told`` gets the texts of the messages about settings taken over from the file.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, answer: str | None = None) -> None:
        from PySide6.QtWidgets import QMessageBox

        self.answer = answer
        self.texts: list[str] = []
        self.told: list[str] = []
        self._clicked: object = None
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self.click(box))
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda _box: self._clicked)

    def click(self, box: "QMessageBox") -> int:
        from PySide6.QtWidgets import QMessageBox

        if box.windowTitle() == "Project settings changed":
            self.told.append(box.text())
            return 0
        assert box.windowTitle() == "Project file changed"
        cancel = box.button(QMessageBox.StandardButton.Cancel)
        assert box.defaultButton() is cancel
        assert box.escapeButton() is cancel
        self.texts.append(box.text())
        [self._clicked] = [
            button
            for button in box.buttons()
            if (button is cancel if self.answer is None else button.text() == self.answer)
        ]
        return 0


# -- a change on one side: no question, a message when the value of the file is taken over ----


def test_save_keeps_and_shows_an_alloy_set_in_the_file(
    window: "MainWindow", project: Path, told: list[str]
) -> None:
    _set_alloy_in_file(project, _STEEL_A)
    _save(window)
    _assert_saved_and_shown(window, project, ("+z", 10, _STEEL_A))
    assert window.statusBar().currentMessage() == "Project saved: box.mrcast"
    [text] = told
    assert text.endswith(f"Alloy\n- before: not set\n- now: {_STEEL_A}")
    assert "Mold top and parting plane\n" not in text


def test_save_keeps_and_shows_a_mold_top_and_plane_set_in_the_file(
    window: "MainWindow", project: Path, told: list[str]
) -> None:
    _mrf("set-mold", str(project), "--top", "+x", "--parting-height", "20")
    _save(window)
    _assert_saved_and_shown(window, project, ("+x", 20, None))
    [text] = told
    assert (
        "Mold top and parting plane\n"
        "- before: mold top +Z, parting plane at 10 mm\n"
        "- now: mold top +X, parting plane at 20 mm\n\n"
    ) in text


def test_save_keeps_and_shows_what_a_second_window_saved(
    make_window: Callable[[], "MainWindow"], window: "MainWindow", project: Path, told: list[str]
) -> None:
    second = _open(make_window(), project)
    _set_alloy(second, _STEEL_B)
    assert second.set_parting_plane(0.02)
    _save(second)
    _save(window)
    _assert_saved_and_shown(window, project, ("+z", 20, _STEEL_B))
    assert len(told) == 1  # by the first window only


def test_save_joins_different_settings_changed_on_both_sides(
    window: "MainWindow", project: Path, told: list[str]
) -> None:
    _set_alloy_in_file(project, _STEEL_A)
    assert window.set_parting_plane(0.015)
    _save(window)
    _assert_saved_and_shown(window, project, ("+z", 15, _STEEL_A))
    [text] = told
    assert "Mold top and parting plane\n" not in text  # the value of the window


def test_save_keeps_a_project_imported_again_and_its_new_name(
    window: "MainWindow", project: Path, told: list[str]
) -> None:
    stl = project.with_suffix(".stl")
    _mrf("import", str(stl), "--unit", "m", "-o", str(project), "--force", "--name", "Bracket")
    _save(window)
    _assert_saved_and_shown(window, project, (None, None, None))
    stored = load_project(project).project
    assert stored.name == "Bracket"
    assert len(stored.analyses) == 1  # the window's analysis is added back
    [text] = told
    assert "Project name\n- before: box\n- now: Bracket" in text


def test_save_asks_nothing_when_both_sides_chose_the_same_value(
    window: "MainWindow", project: Path, told: list[str]
) -> None:
    _mrf("set-mold", str(project), "--parting-height", "20")
    assert window.set_parting_plane(0.02)
    _save(window)
    _assert_saved_and_shown(window, project, ("+z", 20, None))
    assert told == []


def test_a_second_save_knows_what_the_first_one_wrote(
    window: "MainWindow", project: Path, told: list[str]
) -> None:
    _set_alloy(window, _STEEL_A)
    _save(window)
    _set_alloy_in_file(project, _STEEL_B)
    _save(window)
    _assert_saved_and_shown(window, project, ("+z", 10, _STEEL_B))
    [text] = told
    assert f"Alloy\n- before: {_STEEL_A}\n- now: {_STEEL_B}\n\n" in text


def test_save_as_keeps_and_shows_the_settings_of_the_open_file(
    window: "MainWindow", project: Path, tmp_path: Path
) -> None:
    _set_alloy_in_file(project, _STEEL_A)
    _mrf("set-mold", str(project), "--top", "+x", "--parting-height", "20")
    before = project.read_bytes()
    target = tmp_path / "copy.mrcast"
    assert window.save_project_as(target)
    _finish_job(window)
    _assert_saved_and_shown(window, target, ("+x", 20, _STEEL_A))
    assert project.read_bytes() == before


# -- the same setting changed on both sides ---------------------------------------------------


def test_cancel_writes_nothing_and_keeps_the_changes(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = _Question(monkeypatch)
    _set_alloy_in_file(project, _STEEL_A)
    _mrf("set-mold", str(project), "--top", "+x", "--parting-height", "20")
    _set_alloy(window, _STEEL_B)
    assert window.set_parting_plane(0.015)
    before = project.read_bytes()
    finished: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, succeeded: finished.append((kind, succeeded)))

    _save(window)

    [text] = question.texts
    assert (
        "Mold top and parting plane\n"
        "- in this window: mold top +Z, parting plane at 15 mm\n"
        "- in the file: mold top +X, parting plane at 20 mm"
    ) in text
    assert f"Alloy\n- in this window: {_STEEL_B}\n- in the file: {_STEEL_A}" in text
    assert project.read_bytes() == before
    assert window.is_modified
    assert window.loaded_project is not None
    assert _settings(window.loaded_project.project) == ("+z", 15, _STEEL_B)
    assert finished == [("save_project", False)]

    _save(window)  # the conflict is still there
    assert len(question.texts) == 2


def test_the_version_of_the_window_is_saved_when_the_user_says_so(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = _Question(monkeypatch, _SAVE)
    _set_alloy_in_file(project, _STEEL_A)
    _mrf("set-mold", str(project), "--no-parting-plane")
    _set_alloy(window, _STEEL_B)
    finished: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, succeeded: finished.append((kind, succeeded)))

    _save(window)

    assert len(question.texts) == 1
    assert "Mold top" not in question.texts[0]  # changed in the file only: kept, not asked
    [text] = question.told
    assert "- now: mold top +Z, no parting plane\n\n" in text
    assert "Alloy\n" not in text  # the window's version was saved
    _assert_saved_and_shown(window, project, ("+z", None, _STEEL_B))
    assert finished == [("save_project", True)]
    assert window.statusBar().currentMessage() == "Project saved: box.mrcast"


def test_a_file_changed_again_during_the_question_is_asked_about_again(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = _Question(monkeypatch, _SAVE)
    _mrf("set-mold", str(project), "--parting-height", "20")
    assert window.set_parting_plane(0.015)

    def change_then_answer(box: "QMessageBox") -> int:
        if not question.texts:
            _mrf("set-mold", str(project), "--parting-height", "30")
        return question.click(box)

    monkeypatch.setattr("PySide6.QtWidgets.QMessageBox.exec", change_then_answer)
    _save(window)

    assert ["at 20 mm" in text for text in question.texts] == [True, False]
    assert "at 30 mm" in question.texts[1]
    _assert_saved_and_shown(window, project, ("+z", 15, None))


@pytest.mark.parametrize("answer", [None, _SAVE])
def test_analyze_starts_only_after_the_window_was_saved(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch, answer: str | None
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    question = _Question(monkeypatch, answer)
    _set_alloy_in_file(project, _STEEL_A)
    _set_alloy(window, _STEEL_B)
    analyzed: list[bool] = []
    window.analysis_finished.connect(analyzed.append)

    assert window.start_analysis(AnalysisResolution(spacing_mm=5.0))
    _finish_job(window)

    assert len(question.texts) == 1
    stored = load_project(project).project
    if answer is None:
        assert analyzed == []
        assert (stored.alloy_id, len(stored.analyses)) == (_STEEL_A, 1)
        assert window.is_modified
    else:
        assert analyzed == [True]
        assert (stored.alloy_id, len(stored.analyses)) == (_STEEL_B, 2)


@pytest.mark.parametrize("answer", [None, _SAVE])
def test_the_window_closes_only_after_it_was_saved(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch, answer: str | None
) -> None:
    from PySide6.QtWidgets import QMessageBox

    question = _Question(monkeypatch, answer)
    _set_alloy_in_file(project, _STEEL_A)
    _set_alloy(window, _STEEL_B)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Save)

    assert not window.close()
    _finish_job(window)

    assert len(question.texts) == 1
    assert window._closed is (answer is not None)
    assert load_project(project).project.alloy_id == (_STEEL_A if answer is None else _STEEL_B)


@pytest.mark.parametrize("answer", [None, _SAVE])
def test_save_as_asks_too_and_leaves_the_open_file_alone(
    window: "MainWindow",
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answer: str | None,
) -> None:
    question = _Question(monkeypatch, answer)
    _set_alloy_in_file(project, _STEEL_A)
    _set_alloy(window, _STEEL_B)
    before = project.read_bytes()
    target = tmp_path / "copy.mrcast"

    assert window.save_project_as(target)
    _finish_job(window)

    [text] = question.texts
    assert "to copy.mrcast; box.mrcast keeps its own" in text
    assert project.read_bytes() == before
    if answer is None:
        assert not target.exists()
        assert window.project_path == project
        assert window.is_modified
    else:
        _assert_saved_and_shown(window, target, ("+z", 10, _STEEL_B))


def test_every_field_the_user_can_change_is_a_setting_of_the_merge() -> None:
    # A new field must be added to ``ProjectSetting`` or named here on purpose: otherwise
    # Save silently writes the old value of the window over a change made in the file.
    from mrfoundry.workflow import MODEL_IDENTITY_FIELDS

    merged_otherwise = {"schema_version", "units", "created_at", "modified_at", "analyses"}
    settings = {"casting_model", "alloy_id", "name"}
    # Nothing can enter a remark yet. merge_stored_analyses drops the remarks that only the file
    # has, so it must learn to merge them before anything can.
    not_written_yet = {"remarks"}
    assert set(Project.model_fields) == merged_otherwise | settings | not_written_yet
    mold = {"mold_orientation", "parting_plane"}
    assert set(CastingModelRef.model_fields) == MODEL_IDENTITY_FIELDS | mold


def test_heights_that_look_the_same_are_told_apart_in_the_question(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = _Question(monkeypatch)
    _mrf("set-mold", str(project), "--parting-height", "12.344")
    assert window.set_parting_plane(0.01234)
    _save(window)
    [text] = question.texts
    assert "in this window: mold top +Z, parting plane at 12.34 mm" in text
    assert "in the file: mold top +Z, parting plane at 12.344 mm" in text


def test_a_setting_that_the_file_no_longer_has_is_named_as_not_set(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = _Question(monkeypatch)
    _set_alloy_in_file(project, _STEEL_A)
    _open(window, project)
    # Importing the model again leaves a file without an alloy and without a mold top.
    stl = project.with_suffix(".stl")
    _mrf("import", str(stl), "--unit", "m", "-o", str(project), "--force")
    _set_alloy(window, _STEEL_B)
    assert window.set_parting_plane(0.015)
    _save(window)
    [text] = question.texts
    assert (
        "Mold top and parting plane\n"
        "- in this window: mold top +Z, parting plane at 15 mm\n"
        "- in the file: not set\n\n"
        f"Alloy\n- in this window: {_STEEL_B}\n- in the file: not set\n\n"
    ) in text


def test_a_project_name_changed_on_both_sides_is_named_in_the_question(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = _Question(monkeypatch)
    stl = project.with_suffix(".stl")
    _mrf("import", str(stl), "--unit", "m", "-o", str(project), "--force", "--name", "Bracket")
    # No menu of the window changes the name today, so the project it holds is replaced.
    loaded = window.loaded_project
    assert loaded is not None
    renamed = loaded.project.model_copy(update={"name": "Lever"})
    window._loaded_project = dataclasses.replace(loaded, project=renamed)
    _save(window)
    [text] = question.texts
    assert "Project name\n- in this window: Lever\n- in the file: Bracket\n\n" in text
