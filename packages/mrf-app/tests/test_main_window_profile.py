"""File > Foundry profile and the profile shown in the status bar (:mod:`main_window_profile`).

The windows use a temporary INI ``QSettings`` and the fictitious profiles of
``tests/fixtures/profiles`` (``a`` released, ``b`` draft). The directory dialog is patched.
"""

import errno
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
PROFILE_A = FIXTURES / "fictitious_foundry_a"
PROFILE_B = FIXTURES / "fictitious_foundry_b"
NAME_A = "Fictitious Foundry A (test fixture)"
NAME_B = "Fictitious Foundry B (test fixture)"


def _settings(tmp_path: Path) -> "QSettings":
    from PySide6.QtCore import QSettings

    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


def _deny_public_layer(monkeypatch: pytest.MonkeyPatch) -> PermissionError:
    """Let the system refuse every check below ``data/``; return the error of the materials."""
    public = REPO_ROOT / "data"
    path_stat = Path.stat

    def refusing_stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path.is_relative_to(public):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return path_stat(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", refusing_stat)
    return PermissionError(errno.EACCES, "Permission denied", str(public / "materials"))


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make() -> "MainWindow":
        window = create_main_window(qapp, _settings(tmp_path), language="en", view_3d=False)
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.set_language("en")
        dispose_window(qapp, window)


def _patch_dialog(monkeypatch: pytest.MonkeyPatch, answer: str) -> list[tuple[object, ...]]:
    from PySide6.QtWidgets import QFileDialog

    calls: list[tuple[object, ...]] = []

    def fake(*args: object, **_kwargs: object) -> str:
        calls.append(args)
        return answer

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", fake)
    return calls


def _shown_tool_tip(window: "MainWindow") -> str:
    """The text Qt shows for the label's tool tip: it reads what looks like markup as rich text."""
    from PySide6.QtGui import Qt, QTextDocument

    tool_tip = window.profile_label.toolTip()
    if not Qt.mightBeRichText(tool_tip):
        return tool_tip
    document = QTextDocument()
    document.setHtml(tool_tip)
    return document.toPlainText()


def _label_text(window: "MainWindow") -> str:
    """The label text, checked to be the whole status text (short texts are not cut)."""
    from mrfoundry.app.main_window_profile import profile_status_text

    text = profile_status_text(window)
    if len(text) < _SHORT_TEXT_CHARS:
        assert window.profile_label.text() == text
    assert _shown_tool_tip(window).startswith(text)
    return text


_SHORT_TEXT_CHARS = 60
"""A status text this short fits the label without being cut."""


def test_without_a_stored_directory_the_status_bar_says_so(
    make_window: Callable[[], "MainWindow"],
) -> None:
    window = make_window()
    assert _label_text(window) == "No foundry profile"
    assert window.profile_label.isVisibleTo(window.statusBar())
    assert not window.forget_profile_action.isEnabled()
    assert window.choose_profile_action.isEnabled()
    assert window.profile_menu.menuAction() in window.file_menu.actions()


def test_choosing_a_directory_stores_it_and_shows_the_released_profile(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from mrfoundry.app.profile_setting import load_profile_dir

    window = make_window()
    calls = _patch_dialog(monkeypatch, str(PROFILE_A))
    window.choose_profile_action.trigger()
    assert len(calls) == 1
    assert load_profile_dir(_settings(tmp_path)) == PROFILE_A.resolve()
    assert _label_text(window) == f"Foundry profile: {NAME_A} (r2)"
    assert "draft" not in _label_text(window).lower()
    assert str(PROFILE_A.resolve()) in _shown_tool_tip(window)
    assert window.forget_profile_action.isEnabled()


def test_a_cancelled_dialog_changes_nothing(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from mrfoundry.app.profile_setting import load_profile_dir

    window = make_window()
    _patch_dialog(monkeypatch, "")
    assert not window.choose_profile_dialog()
    assert load_profile_dir(_settings(tmp_path)) is None
    assert _label_text(window) == "No foundry profile"


def test_the_dialog_starts_at_the_stored_directory(
    make_window: Callable[[], "MainWindow"], monkeypatch: pytest.MonkeyPatch
) -> None:
    window = make_window()
    window.set_profile_dir(PROFILE_A)
    calls = _patch_dialog(monkeypatch, "")
    window.choose_profile_dialog()
    assert calls[0][2] == str(PROFILE_A.resolve())


def test_the_stored_profile_is_shown_at_start(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    from mrfoundry.app.profile_setting import save_profile_dir

    save_profile_dir(_settings(tmp_path), PROFILE_A)
    window = make_window()
    assert _label_text(window) == f"Foundry profile: {NAME_A} (r2)"


def test_a_draft_profile_shows_the_draft_warning(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    from mrfoundry.app.profile_setting import save_profile_dir

    save_profile_dir(_settings(tmp_path), PROFILE_B)
    window = make_window()
    check = window._profile_check
    assert check is not None
    assert check.is_draft
    text = _label_text(window)
    assert text == f"DRAFT foundry profile: {NAME_B} (r1), not released"
    assert not text.startswith("Foundry profile:")
    assert "draft" in _shown_tool_tip(window)


def test_a_missing_directory_shows_the_problem(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    window = make_window()
    missing = tmp_path / "no_such_profile"
    check = window.set_profile_dir(missing)
    assert check is not None
    assert not check.ok
    assert _label_text(window) == f"Foundry profile directory not found: {missing.resolve()}"
    assert window.forget_profile_action.isEnabled()


# ``os.fsdecode`` makes the lone surrogate U+DCFF of the byte 0xFF, which UTF-8 never holds.
# The directory is not created, as not every file system accepts such a name. The angle
# brackets look like markup, which the message must show as they are.
_NON_UTF8_NAME = "<b>prof\udcff</b>"
_PRINTED_NAME = "<b>prof\\udcff</b>"


def _patch_message_box(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Answer every message box at once; return the title and the plain text of each."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []

    def fake_exec(box: QMessageBox) -> int:
        assert box.textFormat() == Qt.TextFormat.PlainText
        shown.append((box.windowTitle(), box.text()))
        return int(QMessageBox.StandardButton.Ok)

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    return shown


def test_a_directory_that_is_not_utf8_without_a_stored_one_says_that_none_is_set(
    make_window: Callable[[], "MainWindow"], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = make_window()
    shown = _patch_message_box(monkeypatch)
    check = window.set_profile_dir(tmp_path / _NON_UTF8_NAME)
    assert check is not None
    assert check.directory is None
    assert _label_text(window) == "No foundry profile"
    assert not window.forget_profile_action.isEnabled()
    printed = tmp_path / _PRINTED_NAME
    assert shown == [
        (
            "Foundry profile not changed",
            f"The foundry profile directory {printed} was not stored: its path contains "
            "characters that are not valid UTF-8.\n\nNo foundry profile is set.",
        )
    ]
    window.set_language("pl")
    window.set_profile_dir(tmp_path / _NON_UTF8_NAME)
    assert shown[1:] == [
        (
            "Profil odlewni nie został zmieniony",
            f"Katalog profilu odlewni {printed} nie został zapamiętany: jego ścieżka zawiera "
            "znaki, które nie są poprawnym UTF-8.\n\nNie jest ustawiony żaden profil odlewni.",
        )
    ]


def test_a_directory_that_is_not_utf8_leaves_the_stored_one_and_names_it(
    make_window: Callable[[], "MainWindow"], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mrfoundry.app.profile_setting import load_profile_dir

    window = make_window()
    shown = _patch_message_box(monkeypatch)
    window.set_profile_dir(PROFILE_A)
    assert shown == []  # a directory that is stored needs no message
    kept = PROFILE_A.resolve()
    status = f"Foundry profile: {NAME_A} (r2)"
    tool_tip = _shown_tool_tip(window)

    _patch_dialog(monkeypatch, str(tmp_path / _NON_UTF8_NAME))
    assert window.choose_profile_dialog()

    assert load_profile_dir(_settings(tmp_path)) == kept
    assert _label_text(window) == status
    assert _shown_tool_tip(window) == tool_tip
    printed = tmp_path / _PRINTED_NAME
    assert shown == [
        (
            "Foundry profile not changed",
            f"The foundry profile directory {printed} was not stored: its path contains "
            "characters that are not valid UTF-8.\n\nThe directory chosen before stays set: "
            f"{kept}\n{status}",
        )
    ]
    window.set_language("pl")
    window.choose_profile_dialog()
    assert shown[1:] == [
        (
            "Profil odlewni nie został zmieniony",
            f"Katalog profilu odlewni {printed} nie został zapamiętany: jego ścieżka zawiera "
            "znaki, które nie są poprawnym UTF-8.\n\nNadal ustawiony jest katalog wybrany "
            f"wcześniej: {kept}\nProfil odlewni: {NAME_A} (r2)",
        )
    ]


def test_a_path_that_qt_decoded_with_a_replacement_character_is_not_stored(
    make_window: Callable[[], "MainWindow"], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mrfoundry.app.profile_setting import load_profile_dir

    window = make_window()
    shown = _patch_message_box(monkeypatch)
    window.set_profile_dir(PROFILE_A)
    decoded = tmp_path / "prof\ufffd"
    _patch_dialog(monkeypatch, str(decoded))
    assert window.choose_profile_dialog()
    assert load_profile_dir(_settings(tmp_path)) == PROFILE_A.resolve()
    assert _label_text(window) == f"Foundry profile: {NAME_A} (r2)"
    [(_title, text)] = shown
    assert f"{decoded} was not stored" in text

    # A directory that really has this character in its name is stored.
    shutil.copytree(PROFILE_B, decoded)
    assert window.choose_profile_dialog()
    assert load_profile_dir(_settings(tmp_path)) == decoded.resolve()
    assert len(shown) == 1


def test_the_message_names_a_kept_profile_that_does_not_load_in_a_printable_form(
    make_window: Callable[[], "MainWindow"], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mrfoundry.app import main_window_profile

    window = make_window()
    shown = _patch_message_box(monkeypatch)
    missing = tmp_path.resolve() / "no_such_profile"
    window.set_profile_dir(missing)
    problem = f"Foundry profile directory not found: {missing}"
    window.set_profile_dir(tmp_path / _NON_UTF8_NAME)
    assert shown[0][1].endswith(f"stays set: {missing}\n{problem}")

    # The status can name a file of the profile, whose name need not be valid UTF-8 either.
    monkeypatch.setattr(main_window_profile, "profile_status_text", lambda _window: "m\udcff.toml")
    window.set_profile_dir(tmp_path / _NON_UTF8_NAME)
    assert shown[1][1].endswith("\nm\\udcff.toml")


def test_a_file_instead_of_a_directory_shows_the_problem(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    file = tmp_path / "profile.toml"
    file.write_text("", encoding="utf-8")
    window = make_window()
    check = window.set_profile_dir(file)
    assert check is not None
    assert not check.ok
    text = _label_text(window)
    assert text == f"Foundry profile path is not a directory: {file.resolve()}"
    assert "not found" not in text
    assert _shown_tool_tip(window) == "\n".join((text, f"Directory: {file.resolve()}"))
    assert window.forget_profile_action.isEnabled()
    window.set_language("pl")
    try:
        assert (
            _label_text(window) == f"Ścieżka profilu odlewni nie jest katalogiem: {file.resolve()}"
        )
    finally:
        window.set_language("en")


@pytest.mark.parametrize("as_file", [False, True], ids=["missing", "file"])
def test_the_polish_tool_tip_of_a_bad_directory_has_no_english_line(
    make_window: Callable[[], "MainWindow"], tmp_path: Path, as_file: bool
) -> None:
    path = tmp_path / ("profile.toml" if as_file else "no_such_profile")
    if as_file:
        path.write_text("", encoding="utf-8")
    window = make_window()
    window.set_profile_dir(path)
    window.set_language("pl")
    try:
        first = (
            "Ścieżka profilu odlewni nie jest katalogiem"
            if as_file
            else "Nie znaleziono katalogu profilu odlewni"
        )
        assert _shown_tool_tip(window) == "\n".join(
            (f"{first}: {path.resolve()}", f"Katalog: {path.resolve()}")
        )
    finally:
        window.set_language("en")


def test_a_directory_that_cannot_be_checked_keeps_the_error_in_the_tool_tip(
    make_window: Callable[[], "MainWindow"], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    share = tmp_path / "share"
    error = PermissionError(13, "Permission denied", str(share))
    path_stat = Path.stat

    def no_access(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if self == share.resolve():
            raise error
        return path_stat(self, follow_symlinks=follow_symlinks)

    window = make_window()
    monkeypatch.setattr(Path, "stat", no_access)
    window.set_profile_dir(share)
    tool_tip = _shown_tool_tip(window)
    monkeypatch.undo()
    assert tool_tip.splitlines()[-1] == str(error)


@pytest.mark.parametrize(
    ("language", "first", "directory", "last"),
    [
        (
            "en",
            "DRAFT foundry profile: {name} (r1), not released",
            "Directory: {directory}",
            "This profile is a draft: it has not been released.",
        ),
        (
            "pl",
            "WERSJA ROBOCZA profilu odlewni: {name} (r1), niewydana",
            "Katalog: {directory}",
            "Ten profil jest wersją roboczą: nie został wydany.",
        ),
    ],
    ids=["en", "pl"],
)
def test_the_tool_tip_shows_a_profile_name_with_markup_literally(
    make_window: Callable[[], "MainWindow"],
    tmp_path: Path,
    language: str,
    first: str,
    directory: str,
    last: str,
) -> None:
    from mrfoundry.core.profile import MANIFEST_FILE

    name = "Foundry <b>North</b> & Co"
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_B, profile)
    manifest = profile / MANIFEST_FILE
    text = manifest.read_text(encoding="utf-8")
    assert NAME_B in text
    manifest.write_text(text.replace(NAME_B, name), encoding="utf-8")
    window = make_window()
    window.set_profile_dir(profile)
    window.set_language(language)
    assert _shown_tool_tip(window).splitlines() == [
        first.format(name=name),
        directory.format(directory=profile.resolve()),
        last,
    ]


@pytest.mark.parametrize(
    ("language", "first", "directory"),
    [
        ("en", "Foundry profile directory not found: {directory}", "Directory: {directory}"),
        ("pl", "Nie znaleziono katalogu profilu odlewni: {directory}", "Katalog: {directory}"),
    ],
    ids=["en", "pl"],
)
def test_the_tool_tip_shows_a_directory_and_error_with_markup_literally(
    make_window: Callable[[], "MainWindow"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    first: str,
    directory: str,
) -> None:
    share = tmp_path / "<b>share"
    error = PermissionError(13, "Permission <i>denied</i>", str(share))
    path_stat = Path.stat

    def no_access(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if self == share.resolve():
            raise error
        return path_stat(self, follow_symlinks=follow_symlinks)

    window = make_window()
    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", no_access)
        window.set_profile_dir(share)
    window.set_language(language)
    lines = [
        first.format(directory=share.resolve()),
        directory.format(directory=share.resolve()),
        str(error),
    ]
    assert _shown_tool_tip(window).splitlines() == lines
    assert window.profile_label.accessibleDescription().splitlines() == lines


def test_a_broken_profile_shows_the_problem(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    from mrfoundry.core.profile import MANIFEST_FILE

    broken = tmp_path / "broken"
    shutil.copytree(PROFILE_A, broken)
    (broken / MANIFEST_FILE).write_text("this is = not [valid toml\n", encoding="utf-8")
    window = make_window()
    check = window.set_profile_dir(broken)
    assert check is not None
    assert check.message
    text = _label_text(window)
    assert text.startswith("Foundry profile cannot be loaded: ")
    assert text != "Foundry profile cannot be loaded: "
    assert check.message in _shown_tool_tip(window)


def test_a_deeply_nested_profile_does_not_stop_the_window_from_starting(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    from mrfoundry.app.profile_setting import ProfileProblem, save_profile_dir
    from mrfoundry.core.profile import MANIFEST_FILE

    nested = tmp_path / "nested"
    shutil.copytree(PROFILE_A, nested)
    (nested / MANIFEST_FILE).write_text("a = " + "[" * 200_000, encoding="utf-8")
    save_profile_dir(_settings(tmp_path), nested)
    window = make_window()  # the stored profile is checked while the window starts
    check = window._profile_check
    assert check is not None
    assert check.problem is ProfileProblem.LOAD_ERROR
    text = _label_text(window)
    assert text.startswith("Foundry profile cannot be loaded: ")
    assert text != "Foundry profile cannot be loaded: "


def test_forgetting_clears_the_directory(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    from mrfoundry.app.profile_setting import load_profile_dir

    window = make_window()
    window.set_profile_dir(PROFILE_A)
    window.forget_profile_action.trigger()
    assert load_profile_dir(_settings(tmp_path)) is None
    assert _label_text(window) == "No foundry profile"
    assert not window.forget_profile_action.isEnabled()


def test_without_the_public_layer_a_stored_profile_is_not_loaded(
    make_window: Callable[[], "MainWindow"], monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import main_window_profile

    window = make_window()
    monkeypatch.setattr(main_window_profile, "public_layer", lambda: None)
    assert window.check_profile() is not None  # nothing stored: nothing to load
    assert _label_text(window) == "No foundry profile"
    assert window.set_profile_dir(PROFILE_A) is None
    assert _label_text(window) == (
        "Foundry profile not loaded: this installation has no public materials"
    )


@pytest.mark.parametrize("stored", [False, True], ids=["no_profile", "stored_profile"])
def test_the_window_opens_when_the_public_layer_cannot_be_read(
    make_window: Callable[[], "MainWindow"],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    stored: bool,
) -> None:
    """Python 3.13 raises for ``data/`` without access, which kept the app from starting (#1882)."""
    from mrfoundry.app.profile_setting import load_profile_dir, save_profile_dir

    if stored:
        save_profile_dir(_settings(tmp_path), PROFILE_A)
    with monkeypatch.context() as patch:
        error = _deny_public_layer(patch)
        with caplog.at_level("WARNING", logger="mrfoundry.app.main_window_profile"):
            window = make_window()
    assert _label_text(window) == (
        "Foundry profile not loaded: this installation has no public materials"
        if stored
        else "No foundry profile"
    )
    [record] = [r for r in caplog.records if r.name == "mrfoundry.app.main_window_profile"]
    assert record.getMessage().endswith(f": {error}")

    assert window.check_profile() is not None  # readable again: checked as usual
    assert _label_text(window) == (
        f"Foundry profile: {NAME_A} (r2)" if stored else "No foundry profile"
    )
    assert load_profile_dir(_settings(tmp_path)) == (PROFILE_A.resolve() if stored else None)


def test_the_profile_text_follows_the_language(
    make_window: Callable[[], "MainWindow"],
) -> None:
    window = make_window()
    window.set_profile_dir(PROFILE_B)
    window.set_language("pl")
    assert _label_text(window) == (f"WERSJA ROBOCZA profilu odlewni: {NAME_B} (r1), niewydana")
    assert window.profile_menu.title() == "Profil o&dlewni"
    window.set_language("en")
    assert _label_text(window).startswith("DRAFT foundry profile: ")


def test_a_long_text_is_cut_and_never_read_as_rich_text(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    from PySide6.QtCore import Qt

    from mrfoundry.app.main_window_profile import PROFILE_LABEL_MAX_WIDTH_PX

    window = make_window()
    missing = tmp_path / ("<b>" + "x" * 200 + "</b>")
    window.set_profile_dir(missing)
    label = window.profile_label
    assert label.textFormat() is Qt.TextFormat.PlainText
    assert label.fontMetrics().horizontalAdvance(label.text()) <= PROFILE_LABEL_MAX_WIDTH_PX
    assert label.text() != _label_text(window)
    assert "\u2026" in label.text()
    assert str(missing.resolve()) in _shown_tool_tip(window)
