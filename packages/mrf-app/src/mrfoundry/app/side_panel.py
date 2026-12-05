"""Scrollable bodies of the side panels (dock widgets).

A panel's text lines wrap at the panel width, and a wrapped line needs more height than the
dock layout plans for, so a fixed body would cut its last lines. Each panel therefore puts
its body in a vertical scroll area: the panel is never narrower than its body needs, it
asks the dock layout for the full height of its wrapped lines, and when it still gets less
height than that, a scroll bar reaches the rest.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QDockWidget, QFrame, QScrollArea, QWidget

__all__ = ["BodyScrollArea", "fit_width_to_body", "set_scrollable_body"]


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
