"""One whole session of a casting engineer in one main window, in English and in Polish.

``test_a_whole_engineer_session`` goes through File > New project from model (a T junction, one
of the T0 reference solids, written to STEP in ``tmp_path``), the mold top, the parting plane,
the foundry profile and the alloy, Analysis > Analyze, Find hot spots, Save, Open project and
both exports. It triggers the actions of the menus and answers the real dialogs, so the slots,
the dialogs and the panels run as they do for a user. Two things are replaced: the native file
dialogs, by the path the user would choose, and ``exec`` of a dialog, by showing the dialog and
giving the user's answer.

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
import logging
import math
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree

import numpy as np
import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QDialog, QWidget

    from mrfoundry.app.main_window import MainWindow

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
_TRACEBACK = "Traceback (most recent call last)"

_DATA_WORDS = ("mrFOUNDRY Cast Design", "mrFOUNDRY", "English", "Polski", "mm", "cm")
"""Words that are the same in both languages: the product, the language names and units."""
_QT_TEXTS = {
    "en": (
        *("OK", "Cancel", "Float", "Close"),
        *("Undocks and re-attaches the dock widget", "Closes the dock widget"),
    ),
    "pl": (
        *("OK", "Anuluj", "Uwolnij", "Zamknij"),
        *("Uwalnia i ponownie dokuje widżet",),
    ),
}
"""Texts of Qt's own buttons; their translations are not in the app's translation file."""
_ALLOY_TEXTS = (
    *("FICTITIOUS cast steel A, not a real material.", "cast_steel", "medium"),
    *("foundry_measurement", "user"),
)
"""What the alloy dialog shows as the material files hold it, on purpose untranslated
(``AlloyDialog._row``): the description, family, confidence, layer and origin of the alloy.
Only a cell or tool tip that is one of them as a whole is let through."""
_KNOWN_UNTRANSLATED = {"en": frozenset[str](), "pl": frozenset({"Closes the dock widget"})}
"""Texts that stay in the other language because of an open bug. The session fails when one of
them is not there any more: remove it here with the fix. ``Closes the dock widget``: #2053."""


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
    rest = _without(rest, (*_DATA_WORDS, *_QT_TEXTS[language]))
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
        for kind in ("warning", "critical", "information", "question", "about", "aboutQt"):
            monkeypatch.setattr(QMessageBox, kind, self._refuse(f"QMessageBox.{kind}", no_button))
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
        self.problems += [f"the dialog did not open: {kind}" for kind, _path in self._files]
        self.problems += [f"the dialog did not open: {kind}" for kind, _answer in self._dialogs]
        self._fail_on_problems(step)

    def start_closing(self) -> None:
        """Stop checking the texts: the teardown switches the window to English."""
        self._closing = True

    def finish_session(self) -> None:
        """Fail when something went wrong after the last step or while the window closed."""
        self.check_open_dialogs()
        self._check_tracebacks()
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
        watch = SessionWatch(language, (*data, *names, "junction"), caplog, capfd)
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

    The summary of the hot spots ends with the time they took, which differs in each run.
    """
    shown, panel = window.shown_analysis, window.feeding_zone_panel
    assert window.loaded_project is not None
    assert shown is not None
    assert panel.analysis is not None
    return {
        "analyses": window.loaded_project.project.analyses,
        "shown analysis": shown.record,
        "field panel": window.field_panel.info_text(),
        "hot spots": panel.analysis.hot_spots.hot_spots,
        "zones": _table(panel.zone_table),
        "necks": _table(panel.neck_table),
        "summary": re.sub(r"[\d.,]+ s\.$", "", panel.summary_text()),
        "warnings": panel.warnings_text(),
    }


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
    held = window.loaded_project

    watch.expect_file("getOpenFileName", project)
    window.open_project_action.trigger()
    watch.finish_step("open the project again")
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
