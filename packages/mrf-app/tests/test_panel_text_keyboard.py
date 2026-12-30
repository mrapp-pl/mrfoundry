"""The text lines of the side panels: selectable by mouse and keyboard, reached by Tab (#1180).

The Casting model panel got this in #779; the Distance field and Project panels follow here,
and the Feeding zones panel in #1246. An empty label is no Tab stop (#1257). The Gating inputs
panel follows in #2364 and #2450; ``test_gating_input_panel.py`` checks where its texts stand in
the chain.
"""

from collections.abc import Callable, Iterator

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QLineEdit, QMainWindow, QWidget

from mrfoundry.app.feeding_zone_panel import FeedingZonePanel
from mrfoundry.app.field_panel import FieldPanel
from mrfoundry.app.gating_input_panel import GatingInputPanel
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
# Two of these are hidden until they have something to say, so they are not in the list above.
_GATING_INPUT_LABELS = [
    (GatingInputPanel, "stored_label"),
    (GatingInputPanel, "status_label"),
    (GatingInputPanel, "calculate_label"),
    (GatingInputPanel, "levels_note"),
    (GatingInputPanel, "levels_check_label"),
]


@pytest.fixture(
    params=[*_PANEL_LABELS, *_GATING_INPUT_LABELS], ids=lambda p: f"{p[0].__name__}.{p[1]}"
)
def panel_label(
    request: pytest.FixtureRequest,
    qapp: QApplication,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> Iterator[QLabel]:
    panel_class, name = request.param
    panel: QDockWidget = panel_class()
    yield getattr(panel, name)
    dispose_window(qapp, panel)


def test_label_text_is_selectable_by_mouse_and_keyboard(panel_label: QLabel) -> None:
    flags = panel_label.textInteractionFlags()
    assert flags & Qt.TextInteractionFlag.TextSelectableByMouse
    assert flags & Qt.TextInteractionFlag.TextSelectableByKeyboard


def test_tab_reaches_the_label_while_it_shows_text(panel_label: QLabel) -> None:
    # Qt gives a keyboard-selectable label only click focus; Tab must reach it too.
    panel_label.setText("Text")
    assert panel_label.focusPolicy() & Qt.FocusPolicy.TabFocus


def test_selectable_label_takes_tab_focus_only_while_it_shows_text(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> None:
    # Imported here so that the panel tests above also run (and fail) without the class.
    from mrfoundry.app.side_panel import SELECTABLE_TEXT, SelectableLabel

    label = SelectableLabel()
    assert label.textInteractionFlags() == SELECTABLE_TEXT
    # Empty: click focus, which Qt gives a selectable label, keeps it off the Tab chain.
    assert label.focusPolicy() == Qt.FocusPolicy.ClickFocus
    label.setText("Volume: 1 cm³")
    assert label.focusPolicy() == Qt.FocusPolicy.StrongFocus
    label.setText(" \n")
    assert label.focusPolicy() == Qt.FocusPolicy.ClickFocus
    label.setText("Text")
    label.clear()
    assert label.focusPolicy() == Qt.FocusPolicy.ClickFocus
    assert label.textInteractionFlags() == SELECTABLE_TEXT
    dispose_window(qapp, label)


@pytest.fixture
def host(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[QMainWindow]:
    """Main window with a line edit before the dock area, so that Tab has a start."""
    window = QMainWindow()
    window.setCentralWidget(QLineEdit(window))
    yield window
    dispose_window(qapp, window)


def _tab_chain(host: QMainWindow, qapp: QApplication) -> list[QWidget | None]:
    """Return the widgets Tab reaches in ``host``, once around from its line edit."""
    field = host.centralWidget()
    assert field is not None
    host.show()
    field.setFocus()
    qapp.processEvents()
    # Not qapp.focusWidget(), which also needs the window to be active: not guaranteed on
    # Windows CI. Tab moves the focus inside the window either way.
    assert host.focusWidget() is field
    reached: list[QWidget | None] = []
    # One press per widget of the window goes once around the whole chain.
    for _press in range(len(host.findChildren(QWidget))):
        widget = host.focusWidget()
        assert widget is not None
        QTest.keyClick(widget, Qt.Key.Key_Tab)
        qapp.processEvents()
        reached.append(host.focusWidget())
    # Tab left the line edit and came back to it: the chain went all the way around.
    assert reached[0] is not field
    assert field in reached
    return reached


# The labels that are empty in a panel just built, before any model, field or analysis.
_EMPTY_AT_START = [
    (ModelPanel, "warnings_label"),
    (FieldPanel, "warnings_label"),
    (FeedingZonePanel, "necks_label"),
    (FeedingZonePanel, "warnings_label"),
]


@pytest.mark.parametrize(
    ("panel_class", "name"),
    [*_PANEL_LABELS, (FeedingZonePanel, "necks_label"), (FeedingZonePanel, "warnings_label")],
    ids=lambda p: p if isinstance(p, str) else p.__name__,
)
def test_tab_skips_an_empty_label_and_reaches_it_once_it_shows_text(
    panel_class: type[QDockWidget], name: str, host: QMainWindow, qapp: QApplication
) -> None:
    panel = panel_class(host)
    host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, panel)
    label: QLabel = getattr(panel, name)
    start_text = label.text()
    if (panel_class, name) in _EMPTY_AT_START:
        assert start_text == ""
    label.setText("")
    assert label not in _tab_chain(host, qapp)
    label.setText(start_text or "Text")
    assert label in _tab_chain(host, qapp)
    label.clear()
    assert label not in _tab_chain(host, qapp)


def test_the_panels_build_their_empty_labels_off_the_tab_chain(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> None:
    for panel_class, name in _EMPTY_AT_START:
        panel = panel_class()
        label: QLabel = getattr(panel, name)
        assert label.text() == "", name
        assert not label.focusPolicy() & Qt.FocusPolicy.TabFocus, name
        dispose_window(qapp, panel)


# Every label the Feeding zones panel builds with ``FeedingZonePanel._label``.
_FEEDING_ZONE_LABELS = (
    "method_label",
    "stored_label",
    "summary_label",
    "radius_note_label",
    "necks_label",
    "warnings_label",
    "risers_label",
    "convergence_label",
    "neck_comparison_label",
    "routes_label",
    "routes_warnings_label",
    "route_comparison_label",
    "route_comparison_warnings_label",
)


def test_feeding_zone_panel_labels_are_selectable_by_keyboard_and_reached_by_tab(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> None:
    from mrfoundry.app.side_panel import SELECTABLE_TEXT

    panel = FeedingZonePanel()
    labels = [getattr(panel, name) for name in _FEEDING_ZONE_LABELS]
    # The list covers every label of the panel, so a new one cannot miss the check.
    assert set(panel.findChildren(QLabel)) == set(labels)
    for name, label in zip(_FEEDING_ZONE_LABELS, labels, strict=True):
        # The exact flags and focus policy of SelectableLabel, as in the other panels.
        assert label.textInteractionFlags() == SELECTABLE_TEXT, name
        label.setText("Text")
        assert label.focusPolicy() == Qt.FocusPolicy.StrongFocus, name
        label.setText("")
        assert label.focusPolicy() == Qt.FocusPolicy.ClickFocus, name
        assert label.wordWrap(), name
    dispose_window(qapp, panel)
