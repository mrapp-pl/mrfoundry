"""Scrollable bodies of the side panels (dock widgets).

A panel's text lines wrap at the panel width, and a wrapped line needs more height than the
dock layout plans for, so a fixed body would cut its last lines. Each panel therefore puts
its body in a vertical scroll area: the panel is never narrower than its body needs, it
asks the dock layout for the full height of its wrapped lines, and when it still gets less
height than that, a scroll bar reaches the rest.

The module also gives the title-bar buttons of a panel their screen-reader texts again after
a language switch (:func:`retranslate_title_bar_buttons`), and lets the mouse and the keyboard
select the text lines of a panel (:func:`make_text_selectable`).
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QDockWidget,
    QFrame,
    QLabel,
    QScrollArea,
    QWidget,
)

__all__ = [
    "SELECTABLE_TEXT",
    "BodyScrollArea",
    "fit_width_to_body",
    "make_text_selectable",
    "retranslate_title_bar_buttons",
    "set_scrollable_body",
]

# Qt names the title-bar buttons of a dock widget and gives them an accessible name and
# description from its own ``qtbase`` catalog (context ``QDockWidget``) when the dock is
# created, but does not set them again on a language change. These are Qt's object names
# and source texts. They are kept out of literal ``translate()`` calls on purpose: the texts
# belong to Qt's catalog, not to the app's ``.ts`` file, so lupdate must not collect them.
_DOCK_CONTEXT = "QDockWidget"
_TITLE_BAR_BUTTONS = (
    ("qt_dockwidget_floatbutton", "Float", "Undocks and re-attaches the dock widget"),
    ("qt_dockwidget_closebutton", "Close", "Closes the dock widget"),
)

SELECTABLE_TEXT = (
    Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
)
"""Text a user can select and copy with the mouse and the keyboard.

Qt gives such a label only click focus, so :func:`make_text_selectable` also gives it Tab
focus: a keyboard user can then reach the label, select its text and copy it.
"""


def make_text_selectable(label: QLabel) -> None:
    """Let the mouse and the keyboard select the text of ``label`` (Tab reaches it)."""
    label.setTextInteractionFlags(SELECTABLE_TEXT)
    label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)


class BodyScrollArea(QScrollArea):
    """Vertical scroll area whose size hint is the full height of its body at its width.

    A plain :class:`QScrollArea` caps its size hint and ignores the extra height of wrapped
    lines, so the dock layout would give the panel too little height.
    """

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        body = self.widget()
        if body is None:
            return hint
        width = max(self.width(), self.minimumWidth()) - self.verticalScrollBar().sizeHint().width()
        width = max(width, body.minimumSizeHint().width())
        if body.hasHeightForWidth():
            height = body.heightForWidth(width)
        else:
            height = body.sizeHint().height()
        return QSize(hint.width(), height + 2 * self.frameWidth())


def set_scrollable_body(dock: QDockWidget, body: QWidget) -> BodyScrollArea:
    """Make ``body`` the content of ``dock``, inside a vertical scroll area."""
    area = BodyScrollArea(dock)
    area.setObjectName(f"{dock.objectName()}ScrollArea")
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(body)
    dock.setWidget(area)
    fit_width_to_body(area)
    return area


def fit_width_to_body(area: QScrollArea) -> None:
    """Keep ``area`` at least as wide as its body needs, with room for the scroll bar.

    Call again when the body's content changes (for example after a language switch).
    """
    body = area.widget()
    if body is None:
        return
    width = max(body.minimumWidth(), body.minimumSizeHint().width())
    area.setMinimumWidth(width + area.verticalScrollBar().sizeHint().width())
    area.updateGeometry()


def retranslate_title_bar_buttons(dock: QDockWidget) -> None:
    """Set the accessible name and description of the title-bar buttons of ``dock`` again.

    Call after a language switch, so screen readers announce the buttons in the new
    language. A button that is not found (a custom title bar, another Qt version) is skipped.
    """
    for object_name, name, description in _TITLE_BAR_BUTTONS:
        button = dock.findChild(QAbstractButton, object_name)
        if button is None:
            continue
        button.setAccessibleName(QCoreApplication.translate(_DOCK_CONTEXT, name))
        button.setAccessibleDescription(QCoreApplication.translate(_DOCK_CONTEXT, description))
