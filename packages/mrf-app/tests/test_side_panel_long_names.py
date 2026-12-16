"""A long model or project name without spaces wraps in the side panels (issue #1125).

Before, a label broke lines only between words, so a name without spaces made the model and
project panels as wide as the name.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics, QGuiApplication, QTextDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.project_panel import ProjectPanel
from mrfoundry.app.side_panel import BREAK_OPPORTUNITY, WrapAnywhereLabel, break_long_words
from mrfoundry.project import Project

pytestmark = pytest.mark.gui

_LONG_NAME = "x" * 120
"""A name of 120 characters without a space, as in the issue."""


def _import_result(name: str) -> Any:
    """A stand-in with the attributes ``ModelPanel`` reads from an ``ImportResult``."""
    mesh = SimpleNamespace(
        is_watertight=True,
        volume_m3=1e-3,
        area_m2=0.01,
        extent_m=np.array([0.1, 0.08, 0.05]),
        faces=np.zeros((12, 3), dtype=int),
    )
    return SimpleNamespace(
        mesh=mesh, source_path=Path(name), reader="stl", source_unit="mm", warnings=[]
    )


def _project(name: str) -> Project:
    now = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    return Project(name=name, created_at=now, modified_at=now)


def _tool_tip_text(tool_tip: str) -> str:
    document = QTextDocument()
    document.setHtml(tool_tip)
    return document.toPlainText()


@pytest.fixture
def model_panel(qapp: QApplication) -> Iterator[ModelPanel]:
    panel = ModelPanel()
    yield panel
    panel.deleteLater()


@pytest.fixture
def project_panel(qapp: QApplication) -> Iterator[ProjectPanel]:
    panel = ProjectPanel()
    yield panel
    panel.deleteLater()


@pytest.fixture
def metrics(qapp: QApplication) -> QFontMetrics:
    return QFontMetrics(qapp.font())


# -- break_long_words ------------------------------------------------------------------


def test_a_text_without_long_words_is_unchanged(metrics: QFontMetrics) -> None:
    text = "Project: Pump  housing\nFile: part.mrcast\t"
    assert break_long_words(text, metrics, 200) == text


def test_a_long_word_gets_a_break_between_every_character(metrics: QFontMetrics) -> None:
    text = f"File: {_LONG_NAME}.stl\nFormat: STL"
    shown = break_long_words(text, metrics, 200)
    assert shown == f"File: {BREAK_OPPORTUNITY.join(_LONG_NAME + '.stl')}\nFormat: STL"
    assert shown.replace(BREAK_OPPORTUNITY, "") == text


def test_a_word_exactly_as_wide_as_the_limit_is_not_broken(metrics: QFontMetrics) -> None:
    word = "x" * 30
    assert break_long_words(word, metrics, metrics.horizontalAdvance(word)) == word


def test_a_letter_with_a_combining_accent_is_never_split(metrics: QFontMetrics) -> None:
    letter = "e\N{COMBINING ACUTE ACCENT}"
    shown = break_long_words(letter * 60, metrics, 50)
    assert shown.split(BREAK_OPPORTUNITY) == [letter] * 60


def test_breaks_go_between_whole_characters_after_an_emoji(metrics: QFontMetrics) -> None:
    # Qt counts positions in UTF-16; a character outside the BMP must not shift them.
    accented = "e\N{COMBINING ACUTE ACCENT}"
    family = "\N{MAN}\N{ZERO WIDTH JOINER}\N{WOMAN}\N{ZERO WIDTH JOINER}\N{GIRL}"
    flag = "\N{REGIONAL INDICATOR SYMBOL LETTER P}\N{REGIONAL INDICATOR SYMBOL LETTER L}"
    clusters = ["\N{MATHEMATICAL DOUBLE-STRUCK CAPITAL X}", family, "x", flag, *[accented] * 3]
    shown = break_long_words("".join(clusters), metrics, 1)
    assert shown.split(BREAK_OPPORTUNITY) == clusters


# -- the panels ------------------------------------------------------------------------


def test_a_long_file_name_does_not_widen_the_model_panel(model_panel: ModelPanel) -> None:
    model_panel.set_result(_import_result("block.stl"))
    normal = model_panel.scroll_area.minimumWidth()
    model_panel.set_result(_import_result(f"{_LONG_NAME}.stl"))
    assert model_panel.scroll_area.minimumWidth() == normal


def test_a_long_project_name_does_not_widen_the_project_panel(
    project_panel: ProjectPanel,
) -> None:
    project_panel.set_project(_project("housing"), Path("housing.mrcast"))
    normal = project_panel.scroll_area.minimumWidth()
    project_panel.set_project(_project(_LONG_NAME), Path(f"{_LONG_NAME}.mrcast"))
    assert project_panel.scroll_area.minimumWidth() == normal


def test_the_model_panel_wraps_a_long_name_and_shows_it_in_full_in_the_tool_tip(
    model_panel: ModelPanel,
) -> None:
    model_panel.set_result(_import_result(f"{_LONG_NAME}.stl"))
    label = model_panel.info_label
    full = model_panel.info_text()
    assert label.full_text() == full
    assert BREAK_OPPORTUNITY in label.text()
    assert label.text().replace(BREAK_OPPORTUNITY, "") == full
    width = model_panel.scroll_area.minimumWidth()
    assert label.heightForWidth(width) > label.heightForWidth(10 * width)
    assert f"File: {_LONG_NAME}.stl" in _tool_tip_text(label.toolTip()).split("\n")


def test_the_project_panel_wraps_a_long_name_and_shows_it_in_full_in_the_tool_tip(
    project_panel: ProjectPanel,
) -> None:
    project_panel.set_project(_project(_LONG_NAME), Path(f"{_LONG_NAME}.mrcast"))
    label = project_panel.info_label
    assert label.text().replace(BREAK_OPPORTUNITY, "") == project_panel.info_text()
    lines = _tool_tip_text(label.toolTip()).split("\n")
    assert f"Project: {_LONG_NAME}" in lines
    assert f"File: {_LONG_NAME}.mrcast" in lines


def test_normal_names_look_as_before(model_panel: ModelPanel, project_panel: ProjectPanel) -> None:
    model_panel.set_result(_import_result("block.stl"))
    project_panel.set_project(_project("Pump housing"), Path("pump housing.mrcast"))
    for label, text in (
        (model_panel.info_label, model_panel.info_text()),
        (project_panel.info_label, project_panel.info_text()),
    ):
        assert label.text() == text
        assert label.toolTip() == ""
        assert label.textFormat() == Qt.TextFormat.PlainText
        assert label.wordWrap()


def test_the_accessible_name_holds_the_full_text_of_a_broken_label(
    model_panel: ModelPanel,
) -> None:
    model_panel.set_result(_import_result(f"{_LONG_NAME}.stl"))
    assert model_panel.info_label.accessibleName() == model_panel.info_text()
    model_panel.set_result(_import_result("block.stl"))
    assert model_panel.info_label.accessibleName() == ""


def test_a_larger_font_breaks_a_word_that_fitted_before(qapp: QApplication) -> None:
    label = WrapAnywhereLabel()
    word = "x" * 25
    label.wrap_width_px = label.fontMetrics().horizontalAdvance(word)
    label.set_full_text(word)
    assert label.text() == word
    font = label.font()
    font.setPointSizeF(3 * font.pointSizeF())
    label.setFont(font)
    assert label.text() == BREAK_OPPORTUNITY.join(word)
    assert label.full_text() == word
    label.deleteLater()


# -- copying ---------------------------------------------------------------------------


def test_text_copied_from_the_label_has_no_break_opportunities(qapp: QApplication) -> None:
    label = WrapAnywhereLabel()
    label.setTextInteractionFlags(
        Qt.TextInteractionFlag.TextSelectableByMouse
        | Qt.TextInteractionFlag.TextSelectableByKeyboard
    )
    label.wrap_width_px = 100
    text = f"File: {_LONG_NAME}.stl"
    label.set_full_text(text)
    label.show()
    label.setFocus()
    label.setSelection(0, len(label.text()))
    QTest.keyClick(label, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QGuiApplication.clipboard().text() == text
    label.deleteLater()


def test_several_copied_lines_have_no_break_opportunities(model_panel: ModelPanel) -> None:
    model_panel.set_result(_import_result(f"{_LONG_NAME}.stl"))
    label = model_panel.info_label
    model_panel.show()
    label.setFocus()
    label.setSelection(0, len(label.text()))
    QTest.keyClick(label, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QGuiApplication.clipboard().text() == model_panel.info_text()


def test_other_clipboard_text_is_left_alone(qapp: QApplication) -> None:
    label = WrapAnywhereLabel()
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.wrap_width_px = 100
    label.set_full_text(_LONG_NAME)
    label.setSelection(0, len(label.text()))
    other = f"a{BREAK_OPPORTUNITY}b"
    QGuiApplication.clipboard().setText(other)
    assert QGuiApplication.clipboard().text() == other
    label.deleteLater()
