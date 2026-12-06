"""``side_panel``: the scroll area that sizes itself to the wrapped body of a dock."""

import pytest
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QScrollArea, QVBoxLayout, QWidget

from mrfoundry.app.side_panel import BodyScrollArea, fit_width_to_body, set_scrollable_body


@pytest.fixture(scope="module", autouse=True)
def _app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


def _body(text: str) -> QWidget:
    body = QWidget()
    layout = QVBoxLayout(body)
    label = QLabel(text)
    label.setWordWrap(True)
    layout.addWidget(label)
    return body


def test_set_scrollable_body_wraps_the_body_in_a_vertical_scroll_area() -> None:
    dock = QDockWidget()
    dock.setObjectName("panel")
    body = _body("some text")
    area = set_scrollable_body(dock, body)

    assert isinstance(area, BodyScrollArea)
    assert dock.widget() is area
    assert area.widget() is body
    assert area.objectName() == "panelScrollArea"
    assert area.minimumWidth() >= body.minimumSizeHint().width()


def test_size_hint_without_a_body_is_the_plain_scroll_area_hint() -> None:
    area = BodyScrollArea()
    assert area.widget() is None
    assert area.sizeHint() == QScrollArea().sizeHint()


def test_fit_width_without_a_body_does_nothing() -> None:
    area = QScrollArea()
    fit_width_to_body(area)
    assert area.minimumWidth() == 0


def test_size_hint_height_follows_the_width_of_wrapped_text() -> None:
    dock = QDockWidget()
    area = set_scrollable_body(dock, _body("word " * 200))
    area.setMinimumWidth(0)
    area.resize(150, 100)
    narrow = area.sizeHint().height()
    area.resize(1200, 100)
    wide = area.sizeHint().height()
    assert narrow > wide
    assert dock.widget() is area
