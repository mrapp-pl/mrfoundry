"""Where a secondary window opens (:mod:`mrfoundry.app.window_placement`).

The size and the place of one window are tested with the windows themselves
(``test_help_viewer.py``, ``test_solidification_results_window.py``).
"""

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

pytestmark = pytest.mark.gui


@pytest.fixture
def parent(
    qapp: "QApplication", dispose_window: Callable[["QApplication", "QWidget"], None]
) -> Iterator["QWidget"]:
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QWidget

    class Parent(QWidget):
        """Keeps its place: a small real screen (a Windows CI runner) makes a wide window narrower
        when its first child is shown, which would move the center."""

        def frameGeometry(self) -> QRect:
            return QRect(0, 0, 1280, 680)

    parent = Parent()
    yield parent
    dispose_window(qapp, parent)


def _open_windows(
    parent: "QWidget", monkeypatch: pytest.MonkeyPatch, count: int, size_px: tuple[int, int]
) -> list["QWidget"]:
    """Open ``count`` windows, each while those before are shown."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtWidgets import QWidget

    from mrfoundry.app.window_placement import fit_to_screen

    screen = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 1280, 680))
    windows = []
    with monkeypatch.context() as patch:
        patch.setattr(parent, "screen", lambda: screen)
        for _ in range(count):
            window = QWidget(parent, Qt.WindowType.Window)
            fit_to_screen(window, size_px)
            window.show()
            windows.append(window)
    return windows


def test_a_second_window_does_not_hide_the_first(
    parent: "QWidget", monkeypatch: pytest.MonkeyPatch
) -> None:
    windows = _open_windows(parent, monkeypatch, 3, (400, 300))
    first = windows[0].pos()
    assert [(w.x() - first.x(), w.y() - first.y()) for w in windows] == [(0, 0), (32, 32), (64, 64)]


def test_the_steps_stay_within_the_screen(
    parent: "QWidget", monkeypatch: pytest.MonkeyPatch
) -> None:
    windows = _open_windows(parent, monkeypatch, 4, (1200, 640))  # 64 px of free width
    # The window is centered, so it can go 32 px to the right; after that there is no free place.
    assert [w.pos().toTuple() for w in windows] == [(32, 0), (64, 0), (32, 0), (32, 0)]


def test_a_larger_window_leaves_the_corner_of_a_smaller_one_in_sight(
    parent: "QWidget", monkeypatch: pytest.MonkeyPatch
) -> None:
    (small,) = _open_windows(parent, monkeypatch, 1, (760, 600))
    (large,) = _open_windows(parent, monkeypatch, 1, (900, 640))
    assert large.x() - small.x() >= 16


def test_a_place_that_qt_rounds_counts_as_taken(
    parent: "QWidget", monkeypatch: pytest.MonkeyPatch
) -> None:
    """At a scale such as 150 %, ``pos()`` can be 1 px away from the place given to ``move()``."""
    from PySide6.QtCore import QPoint

    (first,) = _open_windows(parent, monkeypatch, 1, (400, 300))
    place = first.pos()
    first.move(place - QPoint(1, 0))
    (second,) = _open_windows(parent, monkeypatch, 1, (400, 300))
    assert second.pos() == place + QPoint(32, 32)


def test_the_place_of_a_hidden_window_is_free(
    parent: "QWidget", monkeypatch: pytest.MonkeyPatch
) -> None:
    (first,) = _open_windows(parent, monkeypatch, 1, (400, 300))
    place = first.pos()
    first.hide()
    (second,) = _open_windows(parent, monkeypatch, 1, (400, 300))
    assert second.pos() == place
