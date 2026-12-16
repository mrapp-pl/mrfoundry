"""The text lines of the side panels: selectable by mouse and keyboard, reached by Tab (#1180).

The Casting model panel got this in #779; the Distance field and Project panels follow here,
and the Feeding zones panel in #1246.
"""

from collections.abc import Iterator

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel

from mrfoundry.app.feeding_zone_panel import FeedingZonePanel
from mrfoundry.app.field_panel import FieldPanel
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.project_panel import ProjectPanel

pytestmark = pytest.mark.gui

_PANEL_LABELS = [
    (ModelPanel, "info_label"),
    (ModelPanel, "warnings_label"),
    (FieldPanel, "info_label"),
    (FieldPanel, "warnings_label"),
    (ProjectPanel, "info_label"),
]


@pytest.fixture(params=_PANEL_LABELS, ids=lambda p: f"{p[0].__name__}.{p[1]}")
def panel_label(request: pytest.FixtureRequest, qapp: QApplication) -> Iterator[QLabel]:
    panel_class, name = request.param
    panel: QDockWidget = panel_class()
    yield getattr(panel, name)
    panel.deleteLater()


def test_label_text_is_selectable_by_mouse_and_keyboard(panel_label: QLabel) -> None:
    flags = panel_label.textInteractionFlags()
    assert flags & Qt.TextInteractionFlag.TextSelectableByMouse
    assert flags & Qt.TextInteractionFlag.TextSelectableByKeyboard


def test_tab_reaches_the_label(panel_label: QLabel) -> None:
    # Qt gives a keyboard-selectable label only click focus; Tab must reach it too.
    assert panel_label.focusPolicy() & Qt.FocusPolicy.TabFocus


def test_make_text_selectable_sets_the_flags_and_tab_focus(qapp: QApplication) -> None:
    # Imported here so that the panel tests above also run (and fail) without the helper.
    from mrfoundry.app.side_panel import SELECTABLE_TEXT, make_text_selectable

    label = QLabel()
    make_text_selectable(label)
    assert label.textInteractionFlags() == SELECTABLE_TEXT
    assert label.focusPolicy() == Qt.FocusPolicy.StrongFocus
    label.deleteLater()


# Every label the Feeding zones panel builds with ``FeedingZonePanel._label``.
_FEEDING_ZONE_LABELS = (
    "method_label",
    "stored_label",
    "summary_label",
    "necks_label",
    "warnings_label",
    "risers_label",
    "convergence_label",
    "routes_label",
    "routes_warnings_label",
)


def test_feeding_zone_panel_labels_are_selectable_by_keyboard_and_reached_by_tab(
    qapp: QApplication,
) -> None:
    from mrfoundry.app.side_panel import SELECTABLE_TEXT

    panel = FeedingZonePanel()
    labels = [getattr(panel, name) for name in _FEEDING_ZONE_LABELS]
    # The list covers every label of the panel, so a new one cannot miss the check.
    assert set(panel.findChildren(QLabel)) == set(labels)
    for name, label in zip(_FEEDING_ZONE_LABELS, labels, strict=True):
        # The exact flags and focus policy of make_text_selectable, as in the other panels.
        assert label.textInteractionFlags() == SELECTABLE_TEXT, name
        assert label.focusPolicy() == Qt.FocusPolicy.StrongFocus, name
        assert label.wordWrap(), name
    panel.deleteLater()
