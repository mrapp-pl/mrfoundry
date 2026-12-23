"""Material > Alloy: choose the alloy of the open project in the window (:mod:`alloy_dialog`).

The windows use a temporary INI ``QSettings`` and the fictitious profiles of
``tests/fixtures/profiles`` (``a`` released, ``b`` draft), with no 3D view. The project is
made in ``tmp_path`` with ``mrf import`` called in-process. The dialog's ``exec`` is patched:
it selects an alloy (or none) and closes the dialog as the user would.
"""

import errno
import io
import os
import time
from collections.abc import Callable, Iterator
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest

from mrfoundry.app.workflow_status import WorkflowStep

if TYPE_CHECKING:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.alloy_dialog import AlloyDialog
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.profile_setting import ProfileSettingCheck

pytestmark = pytest.mark.gui

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
PROFILE_A = FIXTURES / "fictitious_foundry_a"
PROFILE_B = FIXTURES / "fictitious_foundry_b"
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"
ALLOY_A = "fictitious_steel_a"
ALLOY_B = "fictitious_steel_b"
DRAFT_WARNING = (
    "This foundry profile is a draft: it has not been released. Its alloys may still change."
)

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BLOCK_M = np.array([0.12, 0.08, 0.04])


def _settings(tmp_path: Path) -> "QSettings":
    from PySide6.QtCore import QSettings

    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make() -> "MainWindow":
        window = create_main_window(qapp, _settings(tmp_path), language="en", view_3d=False)
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        for window in windows:
            window.set_language("en")
            dispose_window(qapp, window)


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _block_project(tmp_path: Path) -> Path:
    """A project with an STL block, made by ``mrf import``."""
    import trimesh

    from mrfoundry.app import cli

    block = trimesh.creation.box(extents=_BLOCK_M)
    stl = tmp_path / "block.stl"
    trimesh.Trimesh(np.asarray(block.vertices), block.faces, process=False).export(
        stl, file_type="stl"
    )
    path = tmp_path / "block.mrcast"
    with redirect_stdout(io.StringIO()):
        assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    return path


def _open(window: "MainWindow", project: Path) -> None:
    assert window.open_project(project)
    _finish_job(window)
    assert window.project_path == project


def _patch_exec(monkeypatch: pytest.MonkeyPatch, pick: str | None) -> list["AlloyDialog"]:
    """Patch the dialog: it selects the alloy ``pick`` and presses OK, or cancels for ``None``."""
    from mrfoundry.app.alloy_dialog import AlloyDialog

    shown: list[AlloyDialog] = []

    def fake_exec(dialog: AlloyDialog) -> int:
        shown.append(dialog)
        dialog.retranslate_ui()
        if pick is None:
            dialog.reject()
        else:
            assert dialog.select_alloy(pick)
            dialog.accept()
        return dialog.result()

    monkeypatch.setattr(AlloyDialog, "exec", fake_exec)
    return shown


def _profile_check(directory: Path) -> "ProfileSettingCheck":
    from mrfoundry.app.profile_setting import ProfileSettingCheck
    from mrfoundry.core.profile import load_profile

    profile = load_profile(directory, public_materials_dir=PUBLIC_MATERIALS)
    return ProfileSettingCheck(directory, profile=profile)


# -- what the dialog offers --------------------------------------------------------------


def test_the_offer_lists_the_alloys_of_the_profile_or_says_why_there_are_none() -> None:
    from mrfoundry.app.alloy_dialog import AlloyProblem, alloy_offer
    from mrfoundry.app.profile_setting import ProfileProblem, ProfileSettingCheck

    released = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True)
    assert [choice.alloy_id for choice in released.choices] == [ALLOY_A]
    assert released.problem is None
    assert not released.is_draft

    draft = alloy_offer(_profile_check(PROFILE_B), has_public_materials=True)
    assert [choice.alloy_id for choice in draft.choices] == [ALLOY_B]
    assert draft.is_draft

    no_profile = ProfileSettingCheck(None, problem=ProfileProblem.NOT_SET)
    assert alloy_offer(no_profile, has_public_materials=True).problem is AlloyProblem.NO_PROFILE
    broken = ProfileSettingCheck(Path("x"), problem=ProfileProblem.LOAD_ERROR, message="bad")
    assert alloy_offer(broken, has_public_materials=True).problem is AlloyProblem.NO_PROFILE
    for check in (None, no_profile):
        offer = alloy_offer(check, has_public_materials=False)
        assert offer.problem is AlloyProblem.NO_PUBLIC_MATERIALS
        assert offer.choices == ()


def _shown_tool_tip(tool_tip: str) -> str:
    """The text Qt shows for ``tool_tip``: it reads a text that looks like markup as rich text."""
    from PySide6.QtGui import QTextDocument

    document = QTextDocument()
    document.setHtml(tool_tip)
    return document.toPlainText()


def test_the_dialog_shows_each_alloy_as_the_registry_gives_it(qapp: "QApplication") -> None:
    from PySide6.QtWidgets import QDialogButtonBox

    from mrfoundry.app.alloy_dialog import AlloyDialog, alloy_offer

    offer = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True)
    dialog = AlloyDialog(offer, profile_text=lambda: "profile", current_alloy_id=None)
    try:
        assert dialog.windowTitle() == "Alloy of the project"
        assert dialog.row_texts(0) == [
            ALLOY_A,
            "cast_steel",
            "medium",
            "user",
            "foundry_measurement",
            "none cited",
        ]
        item = dialog.alloy_list.topLevelItem(0)
        assert item is not None
        assert _shown_tool_tip(item.toolTip(0)) == offer.choices[0].description
        assert not dialog.notice_text()
        assert dialog.current_text() == "Alloy of the project: not set"
        ok = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
        assert ok is not None
        assert not ok.isEnabled()  # nothing selected yet
        assert dialog.select_alloy(ALLOY_A)
        assert ok.isEnabled()
        assert not dialog.select_alloy("not_an_alloy")
    finally:
        dialog.deleteLater()


def test_a_source_that_is_still_missing_is_marked(qapp: "QApplication") -> None:
    from dataclasses import replace

    from mrfoundry.app.alloy_dialog import AlloyDialog, AlloyOffer, alloy_offer

    offer = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True)
    choice = replace(offer.choices[0], source_keys=("key2020",), needs_source=True)
    dialog = AlloyDialog(
        AlloyOffer((choice,), None, is_draft=False),
        profile_text=lambda: "profile",
        current_alloy_id="gone_alloy",
    )
    try:
        assert dialog.row_texts(0)[5] == "key2020 (TODO(source))"
        assert dialog.current_text() == (
            "Alloy of the project: gone_alloy (not in the loaded materials)"
        )
        assert dialog.selected_choice is None
    finally:
        dialog.deleteLater()


@pytest.mark.parametrize(
    "description",
    ["Cu <i>max 0.05 %, Mg 0.3 %", "Fe 0.1 %<br>Mn &amp; Zn", "<b>AlSi7Mg</b>"],
)
def test_the_description_tool_tip_is_shown_literally(
    make_window: Callable[[], "MainWindow"], qapp: "QApplication", description: str
) -> None:
    from dataclasses import replace

    from mrfoundry.app.alloy_dialog import AlloyDialog, AlloyOffer, alloy_offer

    window = make_window()
    first = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True).choices[0]
    choice = replace(first, description=description)
    dialog = AlloyDialog(
        AlloyOffer((choice,), None, is_draft=False),
        profile_text=lambda: "profile",
        current_alloy_id=None,
        parent=window,
    )
    try:
        item = dialog.alloy_list.topLevelItem(0)
        assert item is not None
        assert _shown_tool_tip(item.toolTip(0)) == description
        window.set_language("pl")
        qapp.processEvents()  # the LanguageChange event runs retranslate_ui again
        assert dialog.windowTitle() == "Stop projektu"
        assert _shown_tool_tip(item.toolTip(0)) == description
    finally:
        dialog.deleteLater()


def test_an_alloy_without_a_description_has_no_tool_tip(qapp: "QApplication") -> None:
    from dataclasses import replace

    from mrfoundry.app.alloy_dialog import AlloyDialog, AlloyOffer, alloy_offer

    first = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True).choices[0]
    dialog = AlloyDialog(
        AlloyOffer((replace(first, description=""),), None, is_draft=False),
        profile_text=lambda: "profile",
        current_alloy_id=None,
    )
    try:
        item = dialog.alloy_list.topLevelItem(0)
        assert item is not None
        assert item.toolTip(0) == ""
    finally:
        dialog.deleteLater()


def _two_alloy_dialog(current_alloy_id: str | None) -> "AlloyDialog":
    """A shown dialog with two alloys whose list has the keyboard focus."""
    from dataclasses import replace

    from mrfoundry.app.alloy_dialog import AlloyDialog, AlloyOffer, alloy_offer

    first = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True).choices[0]
    offer = AlloyOffer((first, replace(first, alloy_id=ALLOY_B)), None, is_draft=False)
    dialog = AlloyDialog(offer, profile_text=lambda: "profile", current_alloy_id=current_alloy_id)
    dialog.show()
    dialog.alloy_list.setFocus()  # focus-in may set a current row, as when the user tabs in
    return dialog


@pytest.mark.parametrize("key_name", ["Key_Down", "Key_Space"])
@pytest.mark.parametrize("current_alloy_id", [None, "gone_alloy"])
def test_with_no_current_alloy_the_first_key_selects_the_first_alloy(
    qapp: "QApplication", key_name: str, current_alloy_id: str | None
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    dialog = _two_alloy_dialog(current_alloy_id)
    try:
        qapp.processEvents()
        assert dialog.selected_choice is None
        QTest.keyClick(dialog.alloy_list, getattr(Qt.Key, key_name))
        choice = dialog.selected_choice
        assert choice is not None
        assert choice.alloy_id == ALLOY_A
    finally:
        dialog.close()
        dialog.deleteLater()


@pytest.mark.parametrize("key_name", ["Key_End", "Key_PageDown"])
def test_with_no_current_alloy_end_and_page_down_select_the_last_alloy(
    qapp: "QApplication", key_name: str
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    dialog = _two_alloy_dialog(None)
    try:
        qapp.processEvents()
        QTest.keyClick(dialog.alloy_list, getattr(Qt.Key, key_name))
        choice = dialog.selected_choice
        assert choice is not None
        assert choice.alloy_id == ALLOY_B
    finally:
        dialog.close()
        dialog.deleteLater()


def test_the_current_alloy_stays_preselected_and_down_moves_on(qapp: "QApplication") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    dialog = _two_alloy_dialog(ALLOY_A)
    try:
        qapp.processEvents()
        assert dialog.alloy_list.hasFocus()
        choice = dialog.selected_choice
        assert choice is not None
        assert choice.alloy_id == ALLOY_A
        QTest.keyClick(dialog.alloy_list, Qt.Key.Key_Down)
        choice = dialog.selected_choice
        assert choice is not None
        assert choice.alloy_id == ALLOY_B
    finally:
        dialog.close()
        dialog.deleteLater()


# -- the window ----------------------------------------------------------------------------


def test_choosing_the_alloy_sets_it_in_the_project_and_save_writes_it(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from mrfoundry.project import load_project

    project = _block_project(tmp_path)
    window = make_window()
    assert not window.choose_alloy_action.isEnabled()  # no project
    assert window.material_menu.menuAction() in window.menuBar().actions()
    assert window.set_profile_dir(PROFILE_A) is not None
    _open(window, project)
    assert window.choose_alloy_action.isEnabled()
    steps = window.workflow_steps_panel
    assert "Alloy: not set" in window.project_panel.info_text()
    assert steps.row_texts(WorkflowStep.ALLOY_AND_MOLD)[1] == "Not set"

    shown = _patch_exec(monkeypatch, ALLOY_A)
    window.choose_alloy_action.trigger()
    assert len(shown) == 1
    assert (
        shown[0].profile_label.text() == "Foundry profile: Fictitious Foundry A (test fixture) (r2)"
    )
    assert not shown[0].notice_label.isVisibleTo(shown[0])
    loaded = window.loaded_project
    assert loaded is not None
    assert loaded.project.alloy_id == ALLOY_A
    assert window.is_modified
    assert window.windowTitle().startswith("*")
    assert f"Alloy: {ALLOY_A}" in window.project_panel.info_text()
    assert steps.row_texts(WorkflowStep.ALLOY_AND_MOLD)[1:] == ["Done", ""]
    assert load_project(project).project.alloy_id is None  # not written before File > Save

    window.save_project_action.trigger()
    _finish_job(window)
    assert not window.is_modified
    assert load_project(project).project.alloy_id == ALLOY_A

    other = make_window()
    _open(other, project)
    assert f"Alloy: {ALLOY_A}" in other.project_panel.info_text()
    assert other.workflow_steps_panel.row_texts(WorkflowStep.ALLOY_AND_MOLD)[1] == "Done"
    shown_again = _patch_exec(monkeypatch, None)
    assert not other.choose_alloy_dialog()  # cancelled
    assert shown_again[0].selected_choice is not None  # the project's alloy was preselected
    assert shown_again[0].current_text() == f"Alloy of the project: {ALLOY_A}"
    assert not other.is_modified


def test_a_draft_profile_shows_the_draft_warning(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    project = _block_project(tmp_path)
    window = make_window()
    window.set_profile_dir(PROFILE_B)
    _open(window, project)
    shown = _patch_exec(monkeypatch, ALLOY_B)
    assert window.choose_alloy_dialog()
    dialog = shown[0]
    assert dialog.profile_label.text() == (
        "DRAFT foundry profile: Fictitious Foundry B (test fixture) (r1), not released"
    )
    assert dialog.notice_label.text() == DRAFT_WARNING
    assert dialog.notice_label.isVisibleTo(dialog)
    loaded = window.loaded_project
    assert loaded is not None
    assert loaded.project.alloy_id == ALLOY_B


def test_the_dialog_checks_the_profile_again_when_it_opens(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A profile directory deleted (or back) while the app runs is seen when the dialog opens."""
    import shutil

    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    project = _block_project(tmp_path)
    window = make_window()
    assert window.set_profile_dir(profile) is not None
    _open(window, project)
    released = "Foundry profile: Fictitious Foundry A (test fixture) (r2)"

    def status_text() -> str:
        """The whole status bar text: the label may cut it, its tool tip starts with it."""
        return _shown_tool_tip(window.profile_label.toolTip()).splitlines()[0]

    assert status_text() == released

    shutil.rmtree(profile)  # deleted while the app runs
    shown = _patch_exec(monkeypatch, None)
    assert not window.choose_alloy_dialog()
    dialog = shown[0]
    not_found = f"Foundry profile directory not found: {profile}"
    assert dialog.profile_label.text() == not_found
    assert status_text() == not_found
    assert dialog.offer.choices == ()
    assert dialog.notice_label.text() == (
        "There is no alloy to choose: no foundry profile is loaded. Choose one with "
        "File > Foundry profile."
    )
    loaded = window.loaded_project
    assert loaded is not None
    assert loaded.project.alloy_id is None
    assert not window.is_modified

    shutil.copytree(PROFILE_A, profile)  # back again, as a share that reconnects
    shown = _patch_exec(monkeypatch, ALLOY_A)
    assert window.choose_alloy_dialog()
    assert shown[0].profile_label.text() == released
    assert status_text() == released
    loaded = window.loaded_project
    assert loaded is not None
    assert loaded.project.alloy_id == ALLOY_A


@pytest.mark.parametrize("bundle", [False, True])
def test_without_a_profile_or_public_materials_nothing_can_be_chosen(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bundle: bool,
) -> None:
    from PySide6.QtWidgets import QDialogButtonBox

    from mrfoundry.app import alloy_dialog

    project = _block_project(tmp_path)
    window = make_window()
    _open(window, project)
    if bundle:
        monkeypatch.setattr(alloy_dialog, "public_layer", lambda: None)
    shown: list[alloy_dialog.AlloyDialog] = []

    def fake_exec(dialog: alloy_dialog.AlloyDialog) -> int:
        shown.append(dialog)
        dialog.accept()  # OK pressed with nothing to choose: the dialog stays open
        assert dialog.result() != dialog.DialogCode.Accepted
        dialog.reject()
        return dialog.result()

    monkeypatch.setattr(alloy_dialog.AlloyDialog, "exec", fake_exec)
    assert not window.choose_alloy_dialog()
    dialog = shown[0]
    expected = (
        "There is no alloy to choose: this installation has no public materials, so no "
        "foundry profile can be loaded."
        if bundle
        else "There is no alloy to choose: no foundry profile is loaded. Choose one with "
        "File > Foundry profile."
    )
    assert dialog.notice_label.text() == expected
    assert dialog.offer.choices == ()
    assert not dialog.alloy_list.isVisibleTo(dialog)
    ok = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert ok is not None
    assert not ok.isEnabled()
    loaded = window.loaded_project
    assert loaded is not None
    assert loaded.project.alloy_id is None
    assert not window.is_modified


@pytest.mark.parametrize("change", ["alloy", "mold top"])
def test_a_change_of_a_project_created_ahead_of_the_clock_can_be_saved(
    make_window: Callable[[], "MainWindow"], tmp_path: Path, change: str
) -> None:
    # The held project may be written without a merge (Save As of a file that is gone), so
    # its modified_at must not be earlier than created_at (#827).
    from mrfoundry.app.alloy_dialog import alloy_offer, set_alloy
    from mrfoundry.project import load_project, save_project

    path = _block_project(tmp_path)
    loaded = load_project(path)
    ahead = datetime(2999, 1, 1, tzinfo=UTC)
    project = loaded.project.model_copy(update={"created_at": ahead, "modified_at": ahead})
    save_project(project, path, loaded.files, provenance=loaded.provenance)
    window = make_window()
    _open(window, path)
    if change == "alloy":
        offer = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True)
        assert set_alloy(window, offer.choices[0])
    else:
        assert window.set_mold_top("+z")
    held = window._loaded_project
    assert held is not None
    assert held.project != project
    assert held.project.modified_at == ahead
    copy = tmp_path / "copy.mrcast"
    save_project(held.project, copy, held.files, provenance=held.provenance)
    assert load_project(copy).project == held.project


@pytest.mark.parametrize("stored", [False, True], ids=["no_profile", "stored_profile"])
def test_public_materials_that_cannot_be_read_offer_no_alloy(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    stored: bool,
) -> None:
    project = _block_project(tmp_path)
    window = make_window()
    if stored:
        assert window.set_profile_dir(PROFILE_A) is not None
    _open(window, project)
    shown = _patch_exec(monkeypatch, None)
    public = REPO_ROOT / "data"
    path_stat = Path.stat

    def refusing_stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path.is_relative_to(public):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return path_stat(path, follow_symlinks=follow_symlinks)

    caplog.clear()
    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", refusing_stat)
        assert not window.choose_alloy_dialog()
    [dialog] = shown
    assert dialog.offer.choices == ()
    assert dialog.notice_label.text() == (
        "There is no alloy to choose: this installation has no public materials, so no "
        "foundry profile can be loaded."
    )
    records = [r for r in caplog.records if r.name == "mrfoundry.app.main_window_profile"]
    assert len(records) == 1  # the reason, logged once
    error = PermissionError(errno.EACCES, "Permission denied", str(PUBLIC_MATERIALS))
    assert records[0].getMessage().endswith(f": {error}")
    assert not window.is_modified


def test_the_alloy_is_not_set_while_a_job_runs(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from mrfoundry.app.alloy_dialog import alloy_offer
    from mrfoundry.app.main_window import MainWindow

    project = _block_project(tmp_path)
    window = make_window()
    _open(window, project)
    choice = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True).choices[0]
    monkeypatch.setattr(MainWindow, "is_busy", property(lambda _self: True))
    window._update_actions()
    assert not window.choose_alloy_action.isEnabled()
    assert not window.choose_alloy_dialog()
    assert not window.set_alloy(choice)
    loaded = window.loaded_project
    assert loaded is not None
    assert loaded.project.alloy_id is None


def test_polish_texts(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    project = _block_project(tmp_path)
    window = make_window()
    window.set_profile_dir(PROFILE_A)
    _open(window, project)
    window.set_language("pl")
    assert window.material_menu.title() == "Mat&eriał"
    assert window.choose_alloy_action.text() == "&Stop..."
    assert "Stop: nie ustawiono" in window.project_panel.info_text()
    shown = _patch_exec(monkeypatch, ALLOY_A)
    assert window.choose_alloy_dialog()
    assert shown[0].windowTitle() == "Stop projektu"
    assert f"Stop: {ALLOY_A}" in window.project_panel.info_text()


def test_the_alloy_list_is_named_after_the_dialog_in_both_languages(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    qapp: "QApplication",
    tmp_path: Path,
) -> None:
    project = _block_project(tmp_path)
    window = make_window()
    window.set_profile_dir(PROFILE_A)
    _open(window, project)
    shown = _patch_exec(monkeypatch, ALLOY_A)
    assert window.choose_alloy_dialog()
    dialog = shown[0]
    assert dialog.alloy_list.accessibleName() == "Alloy of the project"
    assert dialog.alloy_list.accessibleName() == dialog.windowTitle()

    window.set_language("pl")
    shown_pl = _patch_exec(monkeypatch, ALLOY_A)
    assert window.choose_alloy_dialog()
    assert shown_pl[0].alloy_list.accessibleName() == "Stop projektu"
    assert shown_pl[0].alloy_list.accessibleName() == shown_pl[0].windowTitle()


def test_the_alloy_list_name_follows_a_language_switch_of_an_open_dialog(
    make_window: Callable[[], "MainWindow"],
    qapp: "QApplication",
) -> None:
    from mrfoundry.app.alloy_dialog import AlloyDialog, AlloyOffer, AlloyProblem

    window = make_window()
    nothing = AlloyOffer((), AlloyProblem.NO_PROFILE, is_draft=False)
    dialog = AlloyDialog(
        nothing, profile_text=lambda: "profile", current_alloy_id=None, parent=window
    )
    try:
        assert dialog.alloy_list.accessibleName() == "Alloy of the project"
        window.set_language("pl")
        qapp.processEvents()  # the LanguageChange event that reaches the dialog
        assert dialog.alloy_list.accessibleName() == "Stop projektu"
        assert dialog.alloy_list.accessibleName() == dialog.windowTitle()
    finally:
        dialog.deleteLater()


def test_the_current_alloy_line_without_materials_or_with_a_blank_id(
    qapp: "QApplication",
) -> None:
    from mrfoundry.app.alloy_dialog import AlloyDialog, AlloyOffer, AlloyProblem

    nothing = AlloyOffer((), AlloyProblem.NO_PROFILE, is_draft=False)
    for current, expected in (
        (ALLOY_A, f"Alloy of the project: {ALLOY_A}"),  # nothing loaded to compare with
        ("  ", "Alloy of the project: not set"),  # blank reads as not set, as in the panel
    ):
        dialog = AlloyDialog(nothing, profile_text=lambda: "profile", current_alloy_id=current)
        try:
            assert dialog.current_text() == expected
        finally:
            dialog.deleteLater()


# -- the width of the dialog -------------------------------------------------------------


def _set_screen(monkeypatch: pytest.MonkeyPatch, widget: "QWidget", width_px: int) -> None:
    """Let ``widget`` be on a screen ``width_px`` wide, whatever screen the test runs on."""
    from PySide6.QtCore import QRect

    class Screen:
        def availableGeometry(self) -> QRect:
            return QRect(0, 0, width_px, 800)

    monkeypatch.setattr(widget, "screen", Screen)


def _columns_width(dialog: "AlloyDialog") -> int:
    """The width all columns need for their headers and texts, in the font of the platform."""
    tree = dialog.alloy_list
    return sum(
        max(tree.sizeHintForColumn(column), tree.header().sectionSizeHint(column))
        for column in range(tree.columnCount())
    )


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_dialog_opens_wide_enough_for_all_columns_and_can_be_made_smaller(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    qapp: "QApplication",
    language: str,
) -> None:
    from PySide6.QtWidgets import QTreeWidget

    from mrfoundry.app.alloy_dialog import AlloyDialog, alloy_offer

    window = make_window()
    _set_screen(monkeypatch, window, 100_000)
    window.set_language(language)
    offer = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True)
    dialog = AlloyDialog(
        offer, profile_text=lambda: "profile", current_alloy_id=None, parent=window
    )
    try:
        # A larger font than the platform's, so the columns never fit the default width of a
        # list, however narrow the platform font is.
        font = dialog.font()
        font.setPixelSize(20)
        dialog.setFont(font)
        dialog.show()
        qapp.processEvents()
        tree = dialog.alloy_list
        assert _columns_width(dialog) > QTreeWidget().sizeHint().width()
        assert tree.viewport().width() >= _columns_width(dialog)
        assert tree.horizontalScrollBar().maximum() == 0

        opened_px = dialog.width()
        dialog.resize(1, dialog.height())  # as narrow as the dialog allows
        qapp.processEvents()
        narrow_px = dialog.width()
        assert narrow_px < opened_px
        assert tree.viewport().width() < _columns_width(dialog)
        dialog.hide()
        dialog.show()
        qapp.processEvents()
        assert dialog.width() == narrow_px  # shown again, it keeps the size the user gave it
    finally:
        dialog.close()
        dialog.deleteLater()


@pytest.mark.parametrize("long_text", ["sources", "alloy id", "profile", "profile, no alloys"])
def test_the_dialog_stays_within_the_screen_for_long_texts(
    monkeypatch: pytest.MonkeyPatch, qapp: "QApplication", long_text: str
) -> None:
    from mrfoundry.app.alloy_dialog import AlloyDialog, AlloyOffer, AlloyProblem, alloy_offer

    screen_px = 640
    word = "w" * 1000  # no place to wrap; wider than the screen in any readable font
    offer = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True)
    choice = offer.choices[0]
    current: str | None = None
    profile = "profile"
    if long_text == "sources":
        offer = replace(offer, choices=(replace(choice, source_keys=(word,)),))
    elif long_text == "alloy id":
        offer = replace(offer, choices=(replace(choice, alloy_id=word),))
        current = word
    else:
        profile = word
        if long_text == "profile, no alloys":
            offer = AlloyOffer((), AlloyProblem.NO_ALLOYS, is_draft=False)
    dialog = AlloyDialog(offer, profile_text=lambda: profile, current_alloy_id=current)
    _set_screen(monkeypatch, dialog, screen_px)
    try:
        dialog.show()
        qapp.processEvents()
        assert dialog.width() <= screen_px
        if long_text in ("sources", "alloy id"):  # the columns still take what there is
            assert dialog.width() > screen_px * 0.9
    finally:
        dialog.close()
        dialog.deleteLater()


def test_the_dialog_opens_centered_on_its_parent_within_the_screen_of_the_parent(
    monkeypatch: pytest.MonkeyPatch, qapp: "QApplication"
) -> None:
    from PySide6.QtWidgets import QWidget

    from mrfoundry.app.alloy_dialog import AlloyDialog, alloy_offer

    offer = alloy_offer(_profile_check(PROFILE_A), has_public_materials=True)
    offer = replace(offer, choices=(replace(offer.choices[0], source_keys=("w" * 1000,)),))
    parent = QWidget()
    parent.resize(300, 200)
    parent.move(parent.screen().availableGeometry().center() - parent.rect().center())
    parent.show()
    qapp.processEvents()
    dialog = AlloyDialog(
        offer, profile_text=lambda: "profile", current_alloy_id=None, parent=parent
    )
    # The parent is on the narrower of two screens; before it is shown, the dialog still
    # reports the primary one.
    _set_screen(monkeypatch, parent, 640)
    _set_screen(monkeypatch, dialog, 100_000)
    try:
        dialog.show()
        qapp.processEvents()
        assert 640 * 0.9 < dialog.width() <= 640
        # Centered by the width it opens with, not by the default width before the fit.
        offset_px = dialog.geometry().center().x() - parent.geometry().center().x()
        assert abs(offset_px) <= 20  # Qt allows for a window frame
    finally:
        dialog.close()
        parent.close()
        parent.deleteLater()
