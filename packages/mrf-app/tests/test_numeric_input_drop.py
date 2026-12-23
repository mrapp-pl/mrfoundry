"""A file dragged over a ``DecimalSpinBox`` falls through to the window, and paste still works.

Qt's ``QAbstractSpinBox`` turns drops off on its line edit, so the spin box takes no text
drop and Qt hands the drag to the nearest parent that accepts drops: the main window, which
opens the dropped file (#470, #473). These tests pin that behavior, so a later change (for
example a custom line edit or ``setAcceptDrops(True)``) cannot make a numeric field in a
dock panel swallow the drop of a project or a casting model file.

The drag and drop events are synthesized and sent to the native window (``windowHandle()``),
so Qt routes them to the widget under the cursor as it does for a real drag. The mime data
carries a file URL and the same URL as ``text/plain``, as many file managers send it. The
file dialogs and questions are monkeypatched; the dropped file is a few bytes in
``tmp_path``.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.numeric_input import DecimalSpinBox

if TYPE_CHECKING:
    from PySide6.QtCore import QMimeData
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.main_window_drop import DroppedFile

pytestmark = pytest.mark.gui

_RANGE_M = (0.0, 0.05)
_OFFSET_M = 0.01


def _file_mime(path: Path) -> QMimeData:
    """A file URL with the same URL as plain text, as many file managers offer a file drag."""
    from PySide6.QtCore import QMimeData, QUrl

    url = QUrl.fromLocalFile(str(path))
    data = QMimeData()
    data.setUrls([url])
    data.setText(url.toString())
    assert data.hasText()
    return data


def _drag_and_drop_on(widget: QWidget, data: QMimeData) -> tuple[bool, bool]:
    """Drag ``data`` over the center of ``widget`` and drop it there, routed by Qt.

    The events go to the native window of ``widget``, which hands them to the widget under
    the point that accepts drops. Returns whether the drag-enter and the drop were accepted.
    """
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QApplication

    top = widget.window()
    handle = top.windowHandle()
    assert handle is not None
    point = QPointF(widget.mapTo(top, widget.rect().center()))
    assert top.childAt(point.toPoint()) is widget
    accepted: list[bool] = []
    for event_type in (QDragEnterEvent, QDropEvent):
        event = event_type(
            point,
            Qt.DropAction.CopyAction,
            data,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(handle, event)
        accepted.append(event.isAccepted())
    QApplication.processEvents()
    return accepted[0], accepted[1]


def test_a_decimal_spin_box_and_its_line_edit_take_no_drops(qapp: QApplication) -> None:
    spin = DecimalSpinBox()
    line_edit = spin.lineEdit()

    assert not spin.acceptDrops()
    assert line_edit is not None
    assert not line_edit.acceptDrops()


def test_a_drop_on_a_spin_box_reaches_the_parent_that_takes_drops(
    qapp: QApplication, tmp_path: Path
) -> None:
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    class DropHost(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.setAcceptDrops(True)
            self.received: list[str] = []

        def dragEnterEvent(self, event: QDragEnterEvent) -> None:
            self.received.append("enter")
            event.acceptProposedAction()

        def dropEvent(self, event: QDropEvent) -> None:
            self.received.append("drop")
            event.acceptProposedAction()

    host = DropHost()
    spin = DecimalSpinBox(host)
    QVBoxLayout(host).addWidget(spin)
    host.show()
    qapp.processEvents()
    line_edit = spin.lineEdit()
    assert line_edit is not None
    text_before = line_edit.text()
    try:
        accepted = _drag_and_drop_on(line_edit, _file_mime(tmp_path / "part.stl"))
    finally:
        host.close()
        host.deleteLater()

    assert accepted == (True, True)
    assert host.received == ["enter", "drop"]
    assert line_edit.text() == text_before  # the URL text was not dropped into the field


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en")
    main_window.show()
    qapp.processEvents()
    yield main_window
    dispose_window(qapp, main_window)


@pytest.mark.skipif(
    sys.platform == "win32",
    # As in test_app_drop.py: the Windows CI runners cannot create the VTK OpenGL context of
    # a shown window, and Qt routes a drag only to visible widgets.
    reason="needs a shown main window; the Windows CI runners cannot show it",
)
def test_a_file_dropped_on_the_parting_plane_spin_box_reaches_the_window(
    qapp: QApplication,
    window: MainWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

    from mrfoundry.app import main_window_drop

    def unexpected(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("no dialog expected")

    for owner, name in (
        (QFileDialog, "getOpenFileName"),
        (QFileDialog, "getSaveFileName"),
        (QInputDialog, "getItem"),
        (QMessageBox, "question"),
        (QMessageBox, "warning"),
        (QMessageBox, "information"),
        (QMessageBox, "exec"),
    ):
        monkeypatch.setattr(owner, name, unexpected)
    opened: list[DroppedFile] = []

    def record(_window: MainWindow, dropped: DroppedFile) -> bool:
        opened.append(dropped)
        return True

    # The window opens the dropped file after the drop event; recording it here keeps the
    # test to the routing (opening a dropped file is tested in test_app_drop.py).
    monkeypatch.setattr(main_window_drop, "open_dropped_file", record)
    panel = window.parting_plane_panel
    panel.set_state(_RANGE_M, _OFFSET_M, has_orientation=True, editable=True)
    panel.show()
    qapp.processEvents()
    spin = panel.offset_spin
    line_edit = spin.lineEdit()
    assert line_edit is not None
    assert line_edit.isVisible()
    assert line_edit.isEnabled()
    assert line_edit.window() is window
    value_before, text_before = spin.value(), line_edit.text()
    model = tmp_path / "part.stl"
    model.write_bytes(b"solid part\nendsolid part\n")

    accepted = _drag_and_drop_on(line_edit, _file_mime(model))

    assert accepted == (True, True)
    assert [(dropped.path, dropped.kind) for dropped in opened] == [
        (model, main_window_drop.DropKind.MODEL)
    ]
    assert (spin.value(), line_edit.text()) == (value_before, text_before)


def test_paste_into_a_decimal_spin_box_still_works(qapp: QApplication) -> None:
    from PySide6.QtGui import QGuiApplication

    spin = DecimalSpinBox()
    spin.setRange(0.0, 100.0)
    spin.setDecimals(2)
    spin.setValue(1.0)
    line_edit = spin.lineEdit()
    assert line_edit is not None
    clipboard = QGuiApplication.clipboard()
    # Only the text is put back afterwards (or the clipboard is cleared if it had none): a
    # QMimeData made in Python and left on the clipboard crashes the process at exit
    # (exit code 139 with PySide 6.12.1), so the formats cannot be copied back that way.
    saved_text = clipboard.text()
    try:
        clipboard.setText("12,5")
        line_edit.selectAll()
        line_edit.paste()
        spin.interpretText()
    finally:
        if saved_text:
            clipboard.setText(saved_text)
        else:
            clipboard.clear()

    assert spin.value() == pytest.approx(12.5)
