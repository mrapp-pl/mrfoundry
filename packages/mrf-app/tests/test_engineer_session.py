"""One whole session of a casting engineer in one main window, in English and in Polish.

``test_a_whole_engineer_session`` goes through File > New project from model (a T junction, one
of the T0 reference solids, written to STEP in ``tmp_path``), the mold top, the parting plane,
the foundry profile and the alloy, Analysis > Analyze, Find hot spots, Save, the gating inputs
and the gating calculation, Open project, both exports and Quit. It triggers the actions of the
menus and answers the real dialogs, so the slots, the dialogs and the panels run as they do for a
user. Three things are replaced: the native file dialogs, by the path the user would choose,
``exec`` of a dialog, by showing the dialog and giving the user's answer, and
``QMessageBox.question``, by the user's answer.

All inputs of the gating calculation are fictitious: round numbers, not values of a real alloy,
foundry or filter, and source keys that name no real source.

:class:`SessionWatch` watches the session and fails it, at the step where it happened, on:

- a traceback: an exception that left a slot, a thread or a destructor, a log record with a
  traceback, and a traceback printed to stdout or stderr;
- a dialog the step did not announce, modal or not;
- a visible text that is not in the language of the session. Every text of the window and of
  the dialogs, tool tips, status tips and accessible names included, must be made of texts of
  the translation file in that language and of the data of the session (file names, units, ...).
  A text that never went through ``tr()`` is therefore found in the Polish session as well.
  Not read: labels drawn in the 3D view other than the color legend, nested rows of a tree,
  tab titles, and whether a number has the decimal separator of the language.

The other tests of this module check that the watch really reports each of the three.
"""

import html
import json
import logging
import math
import re
import sys
import threading
import time
import traceback
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree

import numpy as np
import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.workflow import GatingCalculation, GatingInputs

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001

# A T junction with a hot spot where the web meets the flange. The voxel edge gives five voxels
# across the 20 mm plates: coarse enough for the fast test run.
_THICKNESS_M = 0.020
_FLANGE_WIDTH_M = 0.100
_WEB_HEIGHT_M = 0.060
_DEPTH_M = 0.080
_SPACING_MM = 4.0
_PLANE_MOVE_MM = 5.0
_VOLUME_REL_TOL = 1e-3

_REPO_ROOT = Path(__file__).resolve().parents[3]
_PROFILE = _REPO_ROOT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_a"
_PROFILE_NAME = "Fictitious Foundry A (test fixture)"
_ALLOY = "fictitious_steel_a"
_PROFILE_ENTRIES = (
    *("a_loss_coefficient_steel", "a_pour_time_coefficient_steel", "a_filter_1"),
    *("steel_unpressurized_filtered", "a_steel_pressurized"),
    "a_loss_coefficient_steel_green_sand_filtered",
    "a_chart_stopper_to_riser/a_mass_time_chart_steel",
    "a_green_sand",
)
"""Ids of the profile's values and mold types that the gating input panel names."""
_TRACEBACK = "Traceback (most recent call last)"

_GATING_FILE = "gating.toml"
_GATING_SOURCES = ("FakeLiquid2000", "FakeGravity2000", "FakeMu2000", "FakeTime2000")
"""The source keys typed into the gating inputs; the other values are given without a source."""

_DATA_WORDS = (
    *("mrFOUNDRY Cast Design", "mrFOUNDRY", "English", "Polski", "mm", "cm"),
    *("kg", "cm²", "cm³/s", "kg/m²", "s/√kg"),
)
"""Words that are the same in both languages: the product, the language names and units."""
_QT_TEXTS = {
    "en": (
        *("OK", "Cancel", "Float", "Close"),
        *("Undocks and re-attaches the dock widget", "Closes the dock widget"),
        *("Scroll Left", "Scroll Right"),
    ),
    "pl": (
        *("OK", "Anuluj", "Uwolnij", "Zamknij"),
        *("Uwalnia i ponownie dokuje widżet", "Przewiń w lewo", "Przewiń w prawo"),
    ),
}
"""Texts of Qt's own buttons; their translations are not in the app's translation file. The two
about scrolling belong to tabs that do not fit, as in the unshown window of the Windows CI."""
_ALLOY_TEXTS = (
    *("FICTITIOUS cast steel A, not a real material.", "cast_steel", "medium"),
    *("foundry_measurement", "user"),
)
"""What the alloy dialog shows as the material files hold it, on purpose untranslated
(``AlloyDialog._row``): the description, family, confidence, layer and origin of the alloy.
Only a cell or tool tip that is one of them as a whole is let through."""
_LIMIT_TEXTS = {
    "en": ["above the limit", "within the limit"],
    "pl": ["ponad limit", "w limicie"],
}
_INPUTS_QUESTION = {
    "en": "The gating inputs have unsaved changes.",
    "pl": "Dane układu wlewowego",
}
_PROJECT_QUESTION = {
    "en": "The project junction.mrcast has unsaved changes.",
    "pl": "Projekt junction.mrcast",
}
_KNOWN_UNTRANSLATED: dict[str, frozenset[str]] = {
    "en": frozenset(),
    "pl": frozenset(),
}
"""Texts that are not in the translation file, or stay in the other language, because of an open
bug. The session fails when one of them is not there any more: remove it here with the fix."""


# -- the language of a text --------------------------------------------------------------


def _plain(text: str) -> str:
    """``text`` as the user reads it: no markup, no mnemonics, single spaces.

    ``...`` goes too, as Qt drops it from a menu text that it shows as the tool tip, and so do
    the ``(mm)`` and the colon of a field label, which its accessible name leaves out.
    """
    if re.search(r"<(?:/?\w+[^<>]*)>", text):
        text = html.unescape(re.sub(r"<[^<>]*>", " ", text))
    text = re.sub(r"&(.)", r"\1", text)
    text = re.sub(r"\.\.\.|\(mm\)|:", " ", text)
    return " ".join(text.split())


@cache
def _templates(language: str) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """The texts of the app in ``language``: the longest literal part and a pattern of each.

    A placeholder such as ``{name}`` is a group of the pattern. The longest texts come first,
    so a short one cannot take a word out of a longer one.
    """
    from mrfoundry.app.languages import SOURCE_LANGUAGE, translation_source

    element = "source" if language == SOURCE_LANGUAGE else "translation"
    found: dict[str, tuple[int, str, re.Pattern[str]]] = {}
    for message in ElementTree.parse(translation_source("pl")).iter("message"):
        text = _plain(message.findtext(element) or "")
        literals = re.split(r"\{[^{}]*\}", text)
        if not re.search(r"[^\W\d_]", "".join(literals)):
            continue
        pattern = "(.+?)".join(re.escape(literal) for literal in literals)
        found[text] = (
            len("".join(literals)),
            max(literals, key=len),
            re.compile(rf"(?<!\w){pattern}(?!\w)"),
        )
    ordered = sorted(found.values(), key=lambda entry: -entry[0])
    return tuple((literal, pattern) for _length, literal, pattern in ordered)


def _foreign_words(text: str, language: str, data: tuple[str, ...]) -> list[str]:
    """The words of ``text`` that are neither a text of the app in ``language`` nor data.

    What a placeholder stands for is checked like the rest of the text.
    """
    rest = _plain(text)
    rest = _without(rest, data)  # a file name may hold a word of the app
    for literal, pattern in _templates(language):
        if literal in rest:
            rest = pattern.sub(lambda match: " | ".join(("", *match.groups(), "")), rest)
    rest = _without(rest, (*_DATA_WORDS, *_PROFILE_ENTRIES, *_QT_TEXTS[language]))
    return re.findall(r"[^\W\d_]{2,}", rest)


def _without(text: str, known: tuple[str, ...]) -> str:
    """``text`` with every text of ``known`` in it, the longest first, replaced by a bar."""
    for part in sorted(map(_plain, known), key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(part)}(?!\w)", " | ", text)
    return text


def _widget_texts(widget: "QWidget") -> Iterator[str]:
    """The texts ``widget`` itself shows, its tool tip and what a screen reader says."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QAbstractButton,
        QAbstractItemView,
        QAbstractSpinBox,
        QComboBox,
        QDockWidget,
        QGroupBox,
        QHeaderView,
        QLabel,
        QLineEdit,
        QPlainTextEdit,
        QProgressBar,
        QStatusBar,
        QTextEdit,
        QToolBar,
    )

    yield from (widget.toolTip(), widget.statusTip(), widget.whatsThis())
    yield from (widget.accessibleName(), widget.accessibleDescription())
    if widget.isWindow() or isinstance(widget, QDockWidget | QToolBar):
        yield widget.windowTitle()
    if isinstance(widget, QLabel | QAbstractButton | QLineEdit | QAbstractSpinBox | QProgressBar):
        yield widget.text()
    if isinstance(widget, QLineEdit):
        yield widget.placeholderText()
    if isinstance(widget, QPlainTextEdit | QTextEdit):
        yield widget.toPlainText()
    if isinstance(widget, QGroupBox):
        yield widget.title()
    if isinstance(widget, QStatusBar):
        yield widget.currentMessage()
    if isinstance(widget, QComboBox):
        yield from (widget.itemText(index) for index in range(widget.count()))
    if isinstance(widget, QAbstractItemView) and not isinstance(widget, QHeaderView):
        model = widget.model()
        roles = (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole)
        for role in roles if model is not None else ():
            for column in range(model.columnCount()):
                yield str(model.headerData(column, Qt.Orientation.Horizontal, role) or "")
                for row in range(model.rowCount()):
                    yield str(model.index(row, column).data(role) or "")


def _draws_title(drawn: str, title: str) -> bool:
    """Whether ``drawn`` is the legend ``title``, wrapped or shortened for a narrow 3D view.

    It has the same words when the line breaks are taken out, or the start of them before the
    ellipsis and the same unit after it.
    """
    drawn = " ".join(drawn.split())
    start, ellipsis, unit = drawn.partition("\u2026")
    if not ellipsis:
        # The unit alone is drawn where nothing more fits.
        return drawn in (title, title[title.rindex("[") :])
    return bool(start) and title.startswith(start) and title.endswith(unit) and "[" in unit


def _visible_texts(window: "QWidget") -> set[str]:
    """Every text ``window`` and its menus show, or show when the user points at something."""
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QWidget

    texts = set(_widget_texts(window))
    for child in window.findChildren(QWidget):
        if child.isVisibleTo(window) and child.window() is window:
            texts.update(_widget_texts(child))
    for action in window.findChildren(QAction):  # the menu titles are actions too
        if action.isVisible():
            texts.update((action.text(), action.toolTip(), action.statusTip()))
    return {text for text in texts if text.strip()}


# -- the watch -----------------------------------------------------------------------------


@dataclass
class SessionWatch:
    """Answers the dialogs a session announces and collects what must not happen in it."""

    language: str
    data: tuple[str, ...]
    """Texts of the session itself, the same in both languages (file names, the alloy, ...)."""
    caplog: pytest.LogCaptureFixture
    capfd: pytest.CaptureFixture[str]
    window: "MainWindow | None" = None
    problems: list[str] = field(default_factory=list)
    _files: list[tuple[str, Path]] = field(default_factory=list)
    _dialogs: list[tuple[type, "Callable[[Any], None]"]] = field(default_factory=list)
    _questions: list[tuple[str, "QMessageBox.StandardButton"]] = field(default_factory=list)
    known_untranslated_seen: set[str] = field(default_factory=set)
    _texts_seen: set[str] = field(default_factory=set)
    _records_seen: int = 0
    _closing: bool = False
    _answering: "QDialog | None" = None

    # -- set up ---------------------------------------------------------------------------

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the exception hooks and the modal calls of Qt for the test."""
        from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

        monkeypatch.setattr(sys, "excepthook", self._on_exception)
        monkeypatch.setattr(
            threading,
            "excepthook",
            lambda args: self._on_exception(args.exc_type, args.exc_value, args.exc_traceback),
        )
        monkeypatch.setattr(
            sys,
            "unraisablehook",
            lambda args: self._on_exception(args.exc_type, args.exc_value, args.exc_traceback),
        )
        for owner in (QDialog, QMessageBox):  # a function, so that it gets the dialog as self
            monkeypatch.setattr(owner, "exec", lambda dialog, *_args: self._exec(dialog))
        for kind in ("getOpenFileName", "getSaveFileName", "getExistingDirectory"):
            monkeypatch.setattr(QFileDialog, kind, self._file_dialog(kind))
        no_button = QMessageBox.StandardButton.NoButton
        for kind in ("warning", "critical", "information", "about", "aboutQt"):
            monkeypatch.setattr(QMessageBox, kind, self._refuse(f"QMessageBox.{kind}", no_button))
        monkeypatch.setattr(QMessageBox, "question", self._question)
        for kind in ("getText", "getMultiLineText", "getInt", "getDouble", "getItem"):
            refuse = self._refuse(f"QInputDialog.{kind}", ("", False))
            monkeypatch.setattr(QInputDialog, kind, refuse)

    def watch_window(self, window: "MainWindow") -> None:
        """Check every message of the status bar, also one that a later message replaces."""
        self.window = window
        window.statusBar().messageChanged.connect(lambda text: self.check_text(text, "status bar"))

    # -- dialogs --------------------------------------------------------------------------

    def expect_file(self, kind: str, path: Path) -> None:
        """The next file dialog is ``QFileDialog.<kind>``, and the user chooses ``path``."""
        self._files.append((kind, path))

    def expect_dialog(self, dialog_type: type, answer: "Callable[[Any], None]") -> None:
        """The next dialog is a ``dialog_type``; ``answer`` fills it in and closes it."""
        self._dialogs.append((dialog_type, answer))

    def expect_question(self, start: str, answer: "QMessageBox.StandardButton") -> None:
        """The next question begins with ``start``, and the user answers with ``answer``."""
        self._questions.append((start, answer))

    def _question(
        self, _parent: object, title: str, text: str, buttons: Any = None, *_rest: object
    ) -> "QMessageBox.StandardButton":
        from PySide6.QtWidgets import QMessageBox

        if not self._questions or not text.startswith(self._questions[0][0]):
            self.problems.append(f"unexpected dialog: QMessageBox.question {title!r} {text!r}")
            return QMessageBox.StandardButton.NoButton
        _start, answer = self._questions.pop(0)
        for shown in (title, text):
            self.check_text(shown, "QMessageBox.question")
        if buttons is None or answer not in buttons:
            self.problems.append(f"the question {text!r} does not offer {answer.name}")
        return answer

    def _file_dialog(self, kind: str) -> Callable[..., object]:
        def choose(
            _parent: object, title: str = "", _start: str = "", filters: str = "", *_rest: object
        ) -> object:
            if self._files and self._files[0][0] == kind:
                path = str(self._files.pop(0)[1])
                for text in (title, *filters.split(";;")):
                    self.check_text(text, f"QFileDialog.{kind}")
            else:
                self.problems.append(f"unexpected dialog: QFileDialog.{kind} {title!r}")
                path = ""
            return path if kind == "getExistingDirectory" else (path, filters.split(";;")[0])

        return choose

    def _refuse(self, name: str, answer: object) -> Callable[..., object]:
        def refuse(*args: object, **kwargs: object) -> object:
            shown = [arg for arg in (*args, *kwargs.values()) if isinstance(arg, str)]
            self.problems.append(f"unexpected dialog: {name} {shown}")
            return answer

        return refuse

    def _exec(self, dialog: "QDialog") -> int:
        """Show ``dialog`` as ``exec`` does, let the test answer it and return the result."""
        from PySide6.QtWidgets import QApplication, QMessageBox

        if not self._dialogs or not isinstance(dialog, self._dialogs[0][0]):
            text = dialog.text() if isinstance(dialog, QMessageBox) else ""
            self.problems.append(
                f"unexpected dialog: {type(dialog).__name__} {dialog.windowTitle()!r} {text!r}"
            )
            return 0
        _type, answer = self._dialogs.pop(0)
        self._answering = dialog
        try:
            dialog.show()
            QApplication.processEvents()
            self.check_visible_texts(dialog)
            answer(dialog)
            if dialog.isVisible():
                self.problems.append(f"{type(dialog).__name__} stayed open after the answer")
                dialog.reject()
        finally:
            self._answering = None
        return dialog.result()

    def check_open_dialogs(self) -> None:
        """Report a dialog that was opened without ``exec``, and close it."""
        from PySide6.QtWidgets import QApplication, QDialog

        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QDialog) and widget.isVisible() and widget != self._answering:
                self.problems.append(
                    f"unexpected dialog: {type(widget).__name__} {widget.windowTitle()!r}"
                )
                widget.close()

    # -- tracebacks -----------------------------------------------------------------------

    def _on_exception(self, exc_type: type, error: BaseException | None, trace: Any) -> None:
        self.problems.append("".join(traceback.format_exception(exc_type, error, trace)))

    def _check_tracebacks(self) -> None:
        records = self.caplog.get_records("call")[self._records_seen :]
        self._records_seen += len(records)
        if self._closing:  # pytest keeps the records of the teardown apart
            records = [*records, *self.caplog.get_records("teardown")]
        for record in records:
            text = logging.Formatter("%(name)s: %(message)s").format(record)
            if record.exc_info or _TRACEBACK in text:
                self.problems.append(f"logged traceback: {text}")
        for stream, text in zip(("stdout", "stderr"), self.capfd.readouterr(), strict=True):
            if _TRACEBACK in text:
                self.problems.append(f"traceback printed to {stream}: {text}")

    # -- texts ----------------------------------------------------------------------------

    def check_text(self, text: str, where: str) -> None:
        """Report ``text`` when it has words that are not in the language of the session."""
        if self._closing or text in self._texts_seen:
            return
        if where == "AlloyDialog" and _plain(text) in _ALLOY_TEXTS:
            return
        self._texts_seen.add(text)
        words = _foreign_words(text, self.language, self.data)
        if words and text in _KNOWN_UNTRANSLATED[self.language]:
            self.known_untranslated_seen.add(text)
        elif words:
            self.problems.append(f"not in {self.language!r} ({where}): {text!r}: {words}")

    def check_visible_texts(self, window: "QWidget") -> None:
        for text in sorted(_visible_texts(window)):
            self.check_text(text, type(window).__name__)

    # -- the session ----------------------------------------------------------------------

    def finish_step(self, step: str) -> None:
        """Wait for the background job of ``step``; fail when anything went wrong in it."""
        from PySide6.QtWidgets import QApplication

        window = self.window
        assert window is not None
        deadline = time.monotonic() + _WAIT_TIMEOUT_S
        while True:
            QApplication.processEvents()
            self.check_open_dialogs()
            if not window.is_busy:
                break
            for shown in _widget_texts(window.progress_bar):  # hidden again after the job
                self.check_text(shown, "progress bar")
            assert time.monotonic() < deadline, f"{step}: the background job did not finish"
            time.sleep(_POLL_INTERVAL_S)
        self.check_visible_texts(window)
        drawn = window.shown_legend_title()
        if drawn is not None:
            # A shortened title is no text of the app: check the whole one for the language
            # and the drawn one against it.
            title = window.legend_title()
            self.check_text(title, "color legend")
            if not _draws_title(drawn, title):
                self.problems.append(f"the color legend draws {drawn!r}, not {title!r}")
        for text in window.shown_legend_labels():
            self.check_text(text, "color legend")
        self._check_tracebacks()
        self._check_answers_given()
        self._fail_on_problems(step)

    def _check_answers_given(self) -> None:
        """Report every announced dialog or question that did not come, and forget it."""
        self.problems += [f"the dialog did not open: {kind}" for kind, _path in self._files]
        self.problems += [f"the dialog did not open: {kind}" for kind, _answer in self._dialogs]
        self.problems += [f"not asked: {start}" for start, _answer in self._questions]
        for announced in (self._files, self._dialogs, self._questions):
            announced.clear()

    def start_closing(self) -> None:
        """Stop checking the texts: the teardown switches the window to English."""
        self._closing = True

    def finish_session(self) -> None:
        """Fail when something went wrong after the last step or while the window closed."""
        self.check_open_dialogs()
        self._check_tracebacks()
        self._check_answers_given()
        self._fail_on_problems("after the last step")

    def _fail_on_problems(self, step: str) -> None:
        """Fail with the problems so far, and forget them: each one is reported once."""
        found = "\n".join(self.problems)
        self.problems.clear()
        if found:
            pytest.fail(f"{step}:\n{found}")


MakeWatch = Callable[[str], SessionWatch]


@pytest.fixture
def start_session(
    qapp: "QApplication",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[MakeWatch]:
    """Start a session in one language: a new main window and the watch that looks at it."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []
    watches: list[SessionWatch] = []

    def start(language: str) -> SessionWatch:
        data = (str(tmp_path), str(_PROFILE), _PROFILE_NAME, _ALLOY)
        names = ("junction.mrcast", "junction.step", "junction.html", "junction-export.step")
        gating = (_GATING_FILE, "*.toml", *_GATING_SOURCES)
        watch = SessionWatch(language, (*data, *names, *gating, "junction"), caplog, capfd)
        caplog.set_level(logging.INFO)
        caplog.set_level(logging.INFO, logger="mrfoundry")
        watch.install(monkeypatch)
        watches.append(watch)
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language=language)
        windows.append(window)
        # As in test_app_projects.py: the Windows CI runners cannot create the VTK OpenGL
        # context, so there the session runs in the unshown window.
        if sys.platform != "win32":
            window.show()
        watch.watch_window(window)
        return watch

    yield start
    for watch in watches:
        watch.start_closing()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        for window in windows:
            # Translators are installed application-wide: leave the next test in English.
            window.set_language("en")
            dispose_window(qapp, window)
    for watch in watches:
        watch.finish_session()


# -- the session -----------------------------------------------------------------------------


def _button(name: str) -> "QMessageBox.StandardButton":
    from PySide6.QtWidgets import QMessageBox

    return QMessageBox.StandardButton[name]


def _choose_spacing(dialog: Any) -> None:
    from PySide6.QtWidgets import QDialogButtonBox

    dialog.spacing_check.click()
    dialog.spacing_edit.setText(f"{_SPACING_MM:g}")
    dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()


def _choose_alloy(dialog: Any) -> None:
    from PySide6.QtWidgets import QDialogButtonBox

    assert dialog.select_alloy(_ALLOY)
    dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()


def _settings_of(window: "MainWindow") -> dict[str, object]:
    """The settings of the open project, and the panel that shows them."""
    loaded = window.loaded_project
    assert loaded is not None
    return {
        "mold": window.mold_orientation,
        "parting plane": window.parting_plane,
        "alloy": loaded.project.alloy_id,
        "steps": [(status.step, status.state) for status in window.workflow_steps_panel.statuses],
        "parting plane shown": window.parting_plane_panel.offset_spin.text(),
        "mold top shown": [a for a, act in window.mold_top_actions.items() if act.isChecked()],
    }


def _table(table: Any) -> list[list[str]]:
    model = table.model()
    return [
        [str(model.index(row, column).data() or "") for column in range(model.columnCount())]
        for row in range(model.rowCount())
    ]


def _results_of(window: "MainWindow") -> dict[str, object]:
    """The analysis and the hot spots the window shows, as values and as texts.

    The summary of the hot spots ends with the time they took, which differs in each run. The lines
    about the flat walls are left out: a project does not store their figures.
    """
    shown, panel = window.shown_analysis, window.feeding_zone_panel
    assert window.loaded_project is not None
    assert shown is not None
    assert panel.analysis is not None
    info = window.field_panel.info_text().splitlines()
    for line in window.field_panel.flat_wall_texts(shown):
        info.remove(line)
    return {
        "analyses": window.loaded_project.project.analyses,
        "shown analysis": shown.record,
        "field panel": info,
        "hot spots": panel.analysis.hot_spots.hot_spots,
        "zones": _table(panel.zone_table),
        "necks": _table(panel.neck_table),
        "summary": re.sub(r"[\d.,]+ s\.$", "", panel.summary_text()),
        "warnings": panel.warnings_text(),
    }


def _type(edit: Any, text: str) -> None:
    """Replace what stands in the line edit ``edit`` by typing ``text``."""
    from PySide6.QtTest import QTest

    edit.selectAll()
    QTest.keyClicks(edit, text)
    assert edit.text() == text


def _pick(entry: Any, choice: str) -> None:
    """Choose ``choice`` in the combo box of ``entry`` with the arrow key."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    assert entry.choice is None
    for _ in range(1 + entry.choices.index(choice)):
        QTest.keyClick(entry.box, Qt.Key.Key_Down)
    assert entry.choice == choice


def _type_gating_inputs(window: "MainWindow") -> None:
    """Type the inputs of :func:`_gating_inputs` into the panel, all but the gate level."""
    panel = window.gating_input_panel
    liquid, gravity, loss, pour_time = _GATING_SOURCES
    panel.ingates.add_button.click()
    panel.risers.add_button.click()
    panel.filters_check.click()
    _pick(panel.mold_class, "sand")
    _pick(panel.head_method, "fill_profile")
    _pick(panel.pour_time_method, "sqrt_mass")
    _pick(panel.coefficient_basis, "gross_poured")
    _pick(panel.system_type, "unpressurized")
    _pick(panel.verified, "not_verified")

    first, second = panel.ingates.rows
    [riser] = panel.risers.rows
    numbers = {
        panel.metal_level: "162.5",
        panel.density_liquid.number: "7000",
        panel.density_solid.number: "8000",
        panel.gravity.number: "10",
        panel.gating_mass: "1.5",
        panel.loss.number: "0.5",
        panel.loss_min: "0.25",
        panel.loss_max: "0.75",
        panel.coefficient.number: "2.5",
        **dict(zip(panel.ratio, ("1", "1.5", "2"), strict=True)),
        panel.velocity_limit.number: "0.5",
        **dict(zip(first.point, ("50", "10", "45"), strict=True)),
        **dict(zip(second.point, ("-50", "10", "42.5"), strict=True)),
        first.split: "0.75",
        second.split: "0.25",
        riser.volume: "12.5",
        panel.filter_capacity.number: "2000",
        panel.filter_ratio.number: "4.5",
    }
    for entry, number in numbers.items():
        _type(entry.edit, number.replace(".", window.decimal_point()))
    _type(panel.filter_count.edit, "2")
    _type(panel.density_liquid.source.edit, liquid)
    _type(panel.gravity.source.edit, gravity)
    _type(panel.loss.source.edit, loss)
    _type(panel.coefficient.source.edit, f"{pour_time}, {loss}")


def _gating_inputs(gate_level_m: float) -> "GatingInputs":
    """What :func:`_type_gating_inputs` types, in SI units."""
    from mrfoundry.core.units import cm3_to_m3, mm_to_m
    from mrfoundry.core.validity import ValidityRange
    from mrfoundry.workflow import (
        FilterInput,
        GatingInputs,
        GatingRatioInput,
        IngateInput,
        LossCoefficientInput,
        SourcedValue,
        SqrtMassPourTime,
        VelocityLimitInput,
    )

    liquid, gravity, loss, pour_time = _GATING_SOURCES
    return GatingInputs(
        gate_level_m=gate_level_m,
        metal_level_m=mm_to_m(162.5),
        density_liquid_kg_per_m3=SourcedValue(7000.0, (liquid,)),
        density_solid_kg_per_m3=SourcedValue(8000.0, ()),
        gating_mass_kg=1.5,
        loss_coefficient=LossCoefficientInput(
            value=0.5,
            source_keys=(loss,),
            valid_range=ValidityRange(min=0.25, max=0.75, unit="1"),
            effective_head_method="fill_profile",
        ),
        gravity_m_per_s2=SourcedValue(10.0, (gravity,)),
        mold_class="sand",
        pour_time=SqrtMassPourTime(
            coefficient_s_per_sqrt_kg=SourcedValue(2.5, (pour_time, loss)),
            mass_basis="gross_poured",
        ),
        gating_ratio=GatingRatioInput(
            ratio=(1.0, 1.5, 2.0), system_type="unpressurized", source_keys=()
        ),
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(0.5, ()), verified=False
        ),
        ingates=(
            IngateInput((mm_to_m(50.0), mm_to_m(10.0), mm_to_m(45.0))),
            IngateInput((mm_to_m(-50.0), mm_to_m(10.0), mm_to_m(42.5))),
        ),
        riser_volumes_m3=(cm3_to_m3(12.5),),
        flow_split=(0.75, 0.25),
        filters=FilterInput(
            count=2,
            capacity_kg_per_m2=SourcedValue(2000.0, ()),
            filter_to_choke_ratio=SourcedValue(4.5, ()),
        ),
    )


def _gating_of(window: "MainWindow") -> dict[str, object]:
    """The gating result the window shows, as numbers and as texts."""
    panel = window.gating_result_panel
    assert panel.result is not None
    return {
        "result": _all_digits(panel.result),
        "values": _table(panel.value_table),
        "ingates": _table(panel.ingate_table),
        "note": panel.note_label.text(),
        "summary": panel.summary_text(),
        "warnings": panel.warnings_text(),
    }


def _assert_shows(watch: SessionWatch, expected: "GatingCalculation", warnings: int) -> None:
    """The result panel shows the numbers of ``expected`` in the units and the language."""
    from mrfoundry.core.units import format_significant, m2_to_cm2

    window = watch.window
    assert window is not None

    def text(value: float) -> str:
        return format_significant(value, 4).replace(".", window.decimal_point())

    panel, sizing = window.gating_result_panel, expected.sizing
    assert sizing is not None
    values = [row[1:] for row in _table(panel.value_table)]
    assert [text(m2_to_cm2(sizing.choke_area_m2)), "cm²"] in values
    assert [text(sizing.pour_time_s), "s"] in values
    assert sizing.velocities is not None
    velocities = [text(ingate.velocity_m_per_s) for ingate in sizing.velocities.ingates]
    rows = _table(panel.ingate_table)
    assert [row[5] for row in rows] == velocities
    # The first ingate gets three quarters of the flow, which is too fast; the second does not.
    assert [row[7] for row in rows] == _LIMIT_TEXTS[watch.language]
    heading, *lines = panel.warnings_text().splitlines()
    assert heading
    assert len(lines) == warnings
    assert any(velocities[0] in line for line in lines)


def _all_digits(value: object) -> str:
    """``value`` with every number in full: a result holds arrays, which ``==`` cannot compare."""
    with np.printoptions(threshold=sys.maxsize, floatmode="unique"):
        return repr(value)


def _project_content(project: Path) -> tuple[dict[str, bytes], dict[str, Any]]:
    """The files in the project file, and its description without the time of the last change."""
    with zipfile.ZipFile(project) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    description = json.loads(files.pop("project.json"))
    del description["modified_at"]
    return files, description


def _run_gating_steps(watch: SessionWatch, project: Path) -> None:
    """Enter, calculate, save, change and load again; the project file ends as it was."""
    from mrfoundry.app.gating_input_file import read_gating_input_file
    from mrfoundry.workflow import calculate_gating

    window = watch.window
    assert window is not None
    panel, shown = window.gating_input_panel, window.gating_result_panel
    plane, mesh = window.parting_plane, window.surface_mesh
    assert plane is not None
    assert mesh is not None
    stored = _project_content(project)
    plane_mm = window.parting_plane_panel.offset_spin.value()

    window.gating_inputs_action.trigger()
    watch.finish_step("gating inputs opened")
    assert not panel.isHidden()
    assert not window.calculate_gating_action.isEnabled()
    if not panel.place_button.isHidden():  # there is a 3D view
        panel.place_button.click()
        watch.finish_step("placing the ingates started")
        assert not panel.place_note.isHidden()
        panel.place_button.click()
        assert panel.place_note.isHidden()
    _type_gating_inputs(window)
    watch.finish_step("gating inputs typed")
    inputs = _gating_inputs(plane.offset_m)
    assert panel.inputs() == inputs
    picker = window._gating.picker
    if window.plotter is not None:
        assert picker is not None
        assert list(picker.points_m) == [ingate.point_m for ingate in inputs.ingates]
    assert panel.gate_level.edit.text() == ""
    assert not panel.gate_level_note.isHidden()

    window.calculate_gating_action.trigger()
    watch.finish_step("gating calculation")
    assert not shown.isHidden()
    results = _gating_of(window)
    expected = calculate_gating(mesh, (0.0, 0.0, 1.0), inputs)
    assert results["result"] == _all_digits(expected)
    _assert_shows(watch, expected.value, len(expected.warnings))
    assert not window.is_modified

    gating_file = project.with_name(_GATING_FILE)
    watch.expect_file("getSaveFileName", gating_file)
    panel.save_button.click()
    watch.finish_step("gating inputs saved")
    assert not panel.is_modified
    assert read_gating_input_file(gating_file).gate_level_m is None  # it is of the project

    window.mold_top_actions["-z"].trigger()
    watch.finish_step("mold top changed")
    assert shown.result is None
    assert not shown.note_label.isHidden()

    # Back to the first settings: the other mold top has removed the parting plane.
    window.mold_top_actions["+z"].trigger()
    window.parting_plane_panel.enabled_check.click()
    window.parting_plane_panel.offset_spin.setValue(plane_mm)
    watch.finish_step("mold top and parting plane as before")
    assert window.parting_plane == plane
    assert shown.result is None
    _type(panel.gating_mass.edit, "3")
    watch.expect_file("getOpenFileName", gating_file)
    watch.expect_question(_INPUTS_QUESTION[watch.language], _button("Discard"))
    panel.load_button.click()
    watch.finish_step("gating inputs loaded")
    assert not panel.is_modified
    assert panel.inputs() == inputs
    panel.calculate_button.click()
    watch.finish_step("gating calculation with the loaded inputs")
    assert _gating_of(window) == results

    window.save_project_action.trigger()
    watch.finish_step("save after the gating calculation")
    assert _gating_of(window) == results
    assert _project_content(project) == stored


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_whole_engineer_session(start_session: MakeWatch, tmp_path: Path, language: str) -> None:
    from mrfoundry.app.alloy_dialog import AlloyDialog
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog
    from mrfoundry.cad import make_t0_solid, read_step, volume_m3, write_step
    from mrfoundry.core.units import mm_to_m
    from mrfoundry.geometry import t0
    from mrfoundry.project import load_project

    solid = t0.t_junction(_THICKNESS_M, _FLANGE_WIDTH_M, _WEB_HEIGHT_M, _DEPTH_M)
    model = tmp_path / "junction.step"
    write_step(make_t0_solid(solid), model)
    project = tmp_path / "junction.mrcast"

    watch = start_session(language)
    window = watch.window
    assert window is not None
    watch.finish_step("start")

    watch.expect_file("getOpenFileName", model)
    watch.expect_file("getSaveFileName", project)
    window.new_project_action.trigger()
    watch.finish_step("new project from the model")
    assert window.project_path == project

    window.mold_top_actions["+z"].trigger()
    watch.finish_step("mold top")
    window.parting_plane_panel.enabled_check.click()
    window.parting_plane_panel.mid_height_button.click()
    watch.finish_step("parting plane")

    watch.expect_file("getExistingDirectory", _PROFILE)
    window.choose_profile_action.trigger()
    watch.finish_step("foundry profile")
    watch.expect_dialog(AlloyDialog, _choose_alloy)
    window.choose_alloy_action.trigger()
    watch.finish_step("alloy")
    assert window.is_modified

    watch.expect_dialog(AnalysisResolutionDialog, _choose_spacing)
    window.analyze_action.trigger()
    watch.finish_step("analysis")
    window.find_hot_spots_action.trigger()
    watch.finish_step("hot spots")
    # The analysis has saved the settings itself: move the plane, so that Save has work to do.
    spin = window.parting_plane_panel.offset_spin
    spin.setValue(spin.value() + _PLANE_MOVE_MM)
    watch.finish_step("parting plane moved")
    assert window.is_modified
    settings = _settings_of(window)  # before Save, which hands the window what it wrote
    window.save_project_action.trigger()
    watch.finish_step("save")
    assert not window.is_modified

    assert _settings_of(window) == settings
    results = _results_of(window)
    assert window.shown_analysis is not None
    record = window.shown_analysis.record
    np.testing.assert_allclose(record.grid["spacing_m"], mm_to_m(_SPACING_MM))  # as chosen
    field_m = window.shown_analysis.field.values_m.copy()
    assert None not in settings.values()
    assert results["hot spots"]

    _run_gating_steps(watch, project)
    held = window.loaded_project

    # Neither change is saved, so opening asks about both: the inputs first, then the project.
    panel = window.gating_input_panel
    _type(panel.gating_mass.edit, "3")
    spin.setValue(spin.value() + _PLANE_MOVE_MM)
    watch.finish_step("unsaved changes")
    assert window.gating_result_panel.result is None
    inputs_question, project_question = _INPUTS_QUESTION[language], _PROJECT_QUESTION[language]
    unsaved = window.loaded_project
    watch.expect_file("getOpenFileName", project)
    watch.expect_question(inputs_question, _button("Cancel"))
    window.open_project_action.trigger()
    watch.finish_step("opening canceled at the inputs")
    watch.expect_file("getOpenFileName", project)
    watch.expect_question(inputs_question, _button("Discard"))
    watch.expect_question(project_question, _button("Cancel"))
    window.open_project_action.trigger()
    watch.finish_step("opening canceled at the project")
    assert window.loaded_project is unsaved
    assert window.is_modified
    assert panel.gating_mass.edit.text() == "3"

    watch.expect_file("getOpenFileName", project)
    watch.expect_question(inputs_question, _button("Discard"))
    watch.expect_question(project_question, _button("Discard"))
    window.open_project_action.trigger()
    watch.finish_step("open the project again")
    assert panel.path is None
    assert panel.metal_level.is_blank
    assert panel.ingate_points_m == (None,)
    assert window.gating_result_panel.result is None
    assert window.loaded_project is not held  # read from the file
    assert window.shown_analysis is None
    assert _settings_of(window) == settings
    window.project_panel.select(0)  # as a click on the row
    watch.finish_step("show the stored analysis")
    window.find_hot_spots_action.trigger()  # the hot spots are not stored in the project
    watch.finish_step("hot spots of the stored analysis")
    assert _results_of(window) == results
    np.testing.assert_array_equal(window.shown_analysis.field.values_m, field_m)

    report = tmp_path / "junction.html"
    watch.expect_file("getSaveFileName", report)
    window.export_report_action.trigger()
    watch.finish_step("report export")
    printed = " ".join(re.sub(r"<[^<>]*>", " ", report.read_text(encoding="utf-8")).split())
    assert _ALLOY in printed
    assert f"Parting plane flat, {spin.value():g} mm from the model origin" in printed
    assert f"{_SPACING_MM:g} mm x {_SPACING_MM:g} mm x {_SPACING_MM:g} mm" in printed
    assert record.results_file is not None
    assert record.results_file in printed

    step = tmp_path / "junction-export.step"
    watch.expect_file("getSaveFileName", step)
    window.export_step_action.trigger()
    watch.finish_step("STEP export")
    assert math.isclose(volume_m3(read_step(step)), solid.volume_m3, rel_tol=_VOLUME_REL_TOL)

    assert not window.is_modified
    assert load_project(project).project.alloy_id == _ALLOY
    assert watch.known_untranslated_seen == _KNOWN_UNTRANSLATED[language]

    # The gating inputs are asked about although the project has no change.
    _type(panel.metal_level.edit, "200")
    watch.expect_question(inputs_question, _button("Cancel"))
    window.quit_action.trigger()
    watch.finish_step("quit canceled")
    assert panel.metal_level.edit.text() == "200"
    watch.expect_question(inputs_question, _button("Discard"))
    assert window.close()
    watch.finish_session()


# -- the watch reports what it is there for ----------------------------------------------------


def _assert_reported(watch: SessionWatch, cause: Callable[[], object], message: str) -> None:
    """``cause``, run as a slot of the event loop, fails the step with ``message``."""
    from PySide6.QtCore import QTimer

    watch.finish_step("before")
    QTimer.singleShot(0, cause)
    with pytest.raises(pytest.fail.Exception, match=re.escape(message)):
        watch.finish_step("cause")


def test_the_watch_reports_every_kind_of_traceback(start_session: MakeWatch) -> None:
    watch = start_session("en")
    error = RuntimeError("session error")

    def fail() -> None:
        raise error

    def print_it() -> None:
        try:
            fail()
        except RuntimeError:
            traceback.print_exc()

    def fail_in_a_thread() -> None:
        thread = threading.Thread(target=fail)
        thread.start()
        thread.join()

    log = logging.getLogger("mrfoundry.app.session")
    _assert_reported(watch, fail, "RuntimeError: session error")
    _assert_reported(watch, fail_in_a_thread, "RuntimeError: session error")
    _assert_reported(watch, print_it, "traceback printed to stderr")
    _assert_reported(watch, lambda: log.error("it failed", exc_info=error), "logged traceback")
    _assert_reported(watch, lambda: log.info(f"{_TRACEBACK}:\n..."), "logged traceback")


def test_the_watch_reports_an_unexpected_dialog(start_session: MakeWatch, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

    watch = start_session("en")
    window = watch.window
    assert window is not None
    message = "unexpected dialog: "
    warning = QMessageBox(QMessageBox.Icon.Warning, "Title", "text", parent=window)
    _assert_reported(watch, warning.exec, f"{message}QMessageBox")
    _assert_reported(watch, warning.open, f"{message}QMessageBox")
    _assert_reported(watch, QDialog(window).show, f"{message}QDialog")
    _assert_reported(
        watch, lambda: QMessageBox.question(window, "Title", "text"), f"{message}QMessageBox.quest"
    )
    _assert_reported(
        watch, lambda: QFileDialog.getSaveFileName(window, "Save"), f"{message}QFileDialog.getSave"
    )
    watch.expect_file("getOpenFileName", tmp_path)
    with pytest.raises(pytest.fail.Exception, match="the dialog did not open: getOpenFileName"):
        watch.finish_step("no dialog")


def test_the_watch_reports_a_question_with_another_text_or_answer(
    start_session: MakeWatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    watch = start_session("en")
    yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No

    def ask(expected: str) -> None:
        watch.expect_question(expected, yes)
        QMessageBox.question(watch.window, "Unsaved changes", "Discard them?", no)

    _assert_reported(watch, partial(ask, "Discard"), "'Discard them?' does not offer Yes")
    _assert_reported(watch, partial(ask, "Save"), "unexpected dialog: QMessageBox.question")
    watch.expect_question("Save", yes)
    with pytest.raises(pytest.fail.Exception, match="not asked: Save"):
        watch.finish_step("no question")


def test_the_watch_reports_what_happens_after_the_last_step(start_session: MakeWatch) -> None:
    watch = start_session("en")
    watch.finish_step("last step")
    logging.getLogger("mrfoundry.app.session").error("it failed", exc_info=RuntimeError("late"))
    with pytest.raises(pytest.fail.Exception, match="logged traceback"):
        watch.finish_session()


@pytest.mark.parametrize(
    ("drawn", "expected"),
    [
        ("Odległość od powierzchni [mm]", True),
        ("Odległość od\npowierzchni [mm]", True),
        ("Odległość\nod powi\u2026\n[mm]", True),
        ("[mm]", True),
        ("Distance to the surface [mm]", False),
        ("Dist\u2026\n[mm]", False),
        ("Odległość\u2026\n[cm]", False),
        ("Odległość\u2026", False),
        ("Odległość od", False),
        ("", False),
    ],
)
def test_the_watch_knows_a_wrapped_or_shortened_legend_title(drawn: str, expected: bool) -> None:
    assert _draws_title(drawn, "Odległość od powierzchni [mm]") is expected


@pytest.mark.parametrize(
    ("language", "own", "foreign"),
    [
        ("en", "Project saved: junction.mrcast", "Zapisano projekt: junction.mrcast"),
        ("pl", "Zapisano projekt: junction.mrcast", "Project saved: junction.mrcast"),
        ("pl", "Zapisano projekt: junction.mrcast", "A text without tr()"),
    ],
)
def test_the_watch_reports_a_text_in_the_other_language(
    start_session: MakeWatch, language: str, own: str, foreign: str
) -> None:
    watch = start_session(language)
    window = watch.window
    assert window is not None
    places: list[Callable[[str], object]] = [
        window.statusBar().showMessage,
        window.save_project_action.setText,
        window.save_project_action.setStatusTip,
        window.parting_plane_panel.hint_label.setText,
        window.profile_label.setToolTip,
        window.setWindowTitle,
    ]
    window.parting_plane_panel.show()
    for place in places:
        place(own)
        watch._texts_seen.clear()
        _assert_reported(watch, partial(place, foreign), f"not in {language!r}")
        place(own)
