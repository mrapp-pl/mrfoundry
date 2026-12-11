"""A keyboard user can select and copy the texts of the model panel (issue #779)."""

from collections.abc import Iterator

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from mrfoundry.app.model_panel import ModelPanel

pytestmark = pytest.mark.gui


@pytest.fixture
def model_panel(qapp: QApplication) -> Iterator[ModelPanel]:
    panel = ModelPanel()
    yield panel
    panel.deleteLater()


@pytest.mark.parametrize("name", ["info_label", "warnings_label"])
def test_label_text_is_selectable_by_mouse_and_keyboard(model_panel: ModelPanel, name: str) -> None:
    label: QLabel = getattr(model_panel, name)
    flags = label.textInteractionFlags()
    assert flags & Qt.TextInteractionFlag.TextSelectableByMouse
    assert flags & Qt.TextInteractionFlag.TextSelectableByKeyboard
    # Qt gives a keyboard-selectable label only click focus; Tab must reach it too.
    assert label.focusPolicy() & Qt.FocusPolicy.TabFocus
