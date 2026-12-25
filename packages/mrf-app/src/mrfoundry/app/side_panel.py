"""Scrollable bodies of the side panels (dock widgets).

A panel's text lines wrap at the panel width, and a wrapped line needs more height than the
dock layout plans for, so a fixed body would cut its last lines. Each panel therefore puts
its body in a vertical scroll area: the panel is never narrower than its body needs, it
asks the dock layout for the full height of its wrapped lines, and when it still gets less
height than that, a scroll bar reaches the rest.

A word wider than a panel, such as a model or project name without spaces, would still make
the panel as wide as that word, because a label breaks lines only between words.
:class:`WrapAnywhereLabel` therefore lets such a word break at any character and keeps the
full text in its tool tip.

A scroll area takes the keyboard focus, so it carries the title of its panel as its accessible
name (:func:`name_after_panel`).

The module also gives the title-bar buttons of a panel their screen-reader texts again after
a language switch (:func:`retranslate_title_bar_buttons`), and lets the mouse and the keyboard
select the text lines of a panel (:class:`SelectableLabel`).
"""

from __future__ import annotations

import re

from PySide6 import QtGui
from PySide6.QtCore import (
    QT_TRANSLATE_NOOP,
    QCoreApplication,
    QEvent,
    QSize,
    Qt,
    QTextBoundaryFinder,
)
from PySide6.QtGui import (
    QClipboard,
    QContextMenuEvent,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QDockWidget,
    QFrame,
    QLabel,
    QMenu,
    QScrollArea,
    QWidget,
)

__all__ = [
    "BREAK_OPPORTUNITY",
    "SELECTABLE_TEXT",
    "BodyScrollArea",
    "SelectableLabel",
    "WrapAnywhereLabel",
    "break_long_words",
    "fit_width_to_body",
    "name_after_panel",
    "plain_tool_tip",
    "retranslate_title_bar_buttons",
    "set_scrollable_body",
]

# Qt names the title-bar buttons of a dock widget and gives them an accessible name and
# description from its own ``qtbase`` catalog (context ``QDockWidget``) when the dock is
# created, but does not set them again on a language change. These are Qt's object names
# and source texts. They are kept out of literal ``translate()`` calls on purpose: the texts
# belong to Qt's catalog, not to the app's ``.ts`` file, so lupdate must not collect them.
# The description of the close button is the exception: Qt's Polish catalog (PySide6 6.12.1)
# does not translate it, so it is marked for lupdate and the app's ``.ts`` file translates it
# in Qt's context. ``str()`` is for mypy: PySide6 declares the marker as returning ``object``.
_DOCK_CONTEXT = "QDockWidget"
_TITLE_BAR_BUTTONS = (
    ("qt_dockwidget_floatbutton", "Float", "Undocks and re-attaches the dock widget"),
    (
        "qt_dockwidget_closebutton",
        "Close",
        str(QT_TRANSLATE_NOOP("QDockWidget", "Closes the dock widget")),
    ),
)

SELECTABLE_TEXT = (
    Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
)
"""Text a user can select and copy with the mouse and the keyboard.

Qt gives such a label only click focus, so :class:`SelectableLabel` also gives it Tab focus
while it shows text: a keyboard user can then reach the label, select its text and copy it.
"""


class SelectableLabel(QLabel):
    """Label whose text the mouse and the keyboard can select; Tab reaches it while it shows text.

    An empty label is no Tab stop: Tab would stop on a widget that shows nothing. The label
    takes Tab focus as soon as :meth:`setText` gives it text and loses it again when
    :meth:`setText` or :meth:`clear` empties it. Text with only white space shows nothing, so
    it counts as empty. Set the text only with :meth:`setText`: ``setNum``, ``setPixmap`` and
    ``setMovie`` do not go through it, so they leave the focus policy as it was. A label that
    has focus keeps it when its text is cleared; Tab then moves on and does not come back.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTextInteractionFlags(SELECTABLE_TEXT)
        self._update_tab_focus()

    def setText(self, text: str) -> None:
        super().setText(text)
        self._update_tab_focus()

    def clear(self) -> None:
        super().clear()
        self._update_tab_focus()

    def _update_tab_focus(self) -> None:
        # Click focus is what Qt itself gives a selectable label: it keeps it off the Tab chain.
        if self.text().strip():
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        else:
            self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)


# Qt's own context menu for selectable text: its context and source texts in Qt's catalog.
_TEXT_CONTROL_CONTEXT = "QWidgetTextControl"
_COPY_TEXT = "&Copy"
_SELECT_ALL_TEXT = "Select All"

BREAK_OPPORTUNITY = "\N{ZERO WIDTH SPACE}"
"""Invisible character after which a line may break, also inside a word."""

_WHITESPACE = re.compile(r"(\s+)")


def _utf16(text: str) -> bytes:
    """Return ``text`` in UTF-16 as Qt holds it, two bytes for each position Qt counts.

    A file name that is not valid UTF-8 reaches Python with lone surrogates (the
    ``surrogateescape`` error handler). Qt keeps them, but strict UTF-16 refuses them.
    """
    return text.encode("utf-16-le", "surrogatepass")


def break_long_words(text: str, metrics: QFontMetrics, width_px: int) -> str:
    """Return ``text`` with a break opportunity between the characters of every long word.

    A word is long when it is wider than ``width_px`` in ``metrics``; the other words, the
    whitespace and the line breaks are kept as they are, so a text without long words is
    returned unchanged. The breaks go between grapheme clusters, so a letter with its
    accents, or an emoji, is never split.
    """
    parts = _WHITESPACE.split(text)
    for index, part in enumerate(parts):
        if index % 2 == 0 and part and metrics.horizontalAdvance(part) > width_px:
            parts[index] = BREAK_OPPORTUNITY.join(_graphemes(part))
    return "".join(parts)


def _graphemes(word: str) -> list[str]:
    """Split ``word`` into its grapheme clusters (the characters a reader sees).

    Qt reports the boundaries as UTF-16 positions, which differ from Python's code point
    positions after a character outside the Basic Multilingual Plane (an emoji, a flag),
    so the word is cut in UTF-16 and each cluster decoded on its own.
    """
    utf16 = _utf16(word)
    finder = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, word)
    clusters: list[str] = []
    start = 0
    end = finder.toNextBoundary()
    while end != -1:
        if end > start:
            clusters.append(utf16[2 * start : 2 * end].decode("utf-16-le", "surrogatepass"))
        start = end
        end = finder.toNextBoundary()
    return clusters


class WrapAnywhereLabel(SelectableLabel):
    """Plain-text, word-wrapped, selectable label that also breaks a word too wide for the panel.

    Set the text with :meth:`set_full_text`. A word wider than :attr:`wrap_width_px` then
    gets a break opportunity between its characters, so it wraps instead of widening the
    panel, and the tool tip and the accessible name hold the full text. Text copied from
    the label (Ctrl+C, Copy in the context menu, or the X11 mouse selection) is the full
    text, without the break opportunities. The breaks are worked out again when the font changes.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.wrap_width_px = 0
        """Width the label always has at least; a wider word breaks at any character."""
        self._full_text = ""
        self._shown_text = ""
        # Only X11 has a mouse selection; elsewhere this signal is never sent.
        QGuiApplication.clipboard().selectionChanged.connect(self._clean_selection)

    def full_text(self) -> str:
        """Return the text as set, without the break opportunities."""
        return self._full_text

    def setText(self, text: str) -> None:
        self._shown_text = text
        super().setText(text)

    def set_full_text(self, text: str) -> None:
        """Show ``text``, breaking its words wider than :attr:`wrap_width_px` anywhere."""
        self._full_text = text
        shown = break_long_words(text, self.fontMetrics(), self.wrap_width_px)
        self.setText(shown)
        broken = shown != text
        self.setToolTip(plain_tool_tip(text) if broken else "")
        # An empty accessible name lets Qt use the label's text, as for any label.
        self.setAccessibleName(text if broken else "")

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # Qt may send a font change from the base constructor, before the text exists.
        if event.type() == QEvent.Type.FontChange and hasattr(self, "_full_text"):
            self.set_full_text(self._full_text)

    # -- copying -----------------------------------------------------------------------
    # Qt would copy the break opportunities with the text, and on Windows it tells the app
    # about a clipboard change only later, if at all. The label therefore copies by itself,
    # for Ctrl+C and for Copy in its context menu.

    def copyable_text(self) -> str:
        """Return the selected text as it is copied: full lines, no break opportunities."""
        # The selected text separates its lines with U+2029, the clipboard with "\n".
        selected = self.selectedText().replace("\N{PARAGRAPH SEPARATOR}", "\n")
        return selected.replace(BREAK_OPPORTUNITY, "")

    def copy(self) -> None:
        """Copy the selected text, without break opportunities, to the clipboard."""
        if self.hasSelectedText():
            QGuiApplication.clipboard().setText(self.copyable_text())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.matches(QKeySequence.StandardKey.Copy) and self.hasSelectedText():
            self.copy()
            event.accept()
            return
        super().keyPressEvent(event)

    def create_context_menu(self) -> QMenu:
        """Return the context menu of the selectable label: Copy and Select All.

        The texts are the ones of Qt's own menu for selectable text (its ``qtbase``
        catalog, context ``QWidgetTextControl``), so they follow the UI language as before.
        """
        menu = QMenu(self)
        copy = menu.addAction(QCoreApplication.translate(_TEXT_CONTROL_CONTEXT, _COPY_TEXT))
        copy.setShortcut(QKeySequence(QKeySequence.StandardKey.Copy))
        copy.setEnabled(self.hasSelectedText())
        copy.triggered.connect(self.copy)
        menu.addSeparator()
        select_all = menu.addAction(
            QCoreApplication.translate(_TEXT_CONTROL_CONTEXT, _SELECT_ALL_TEXT)
        )
        select_all.setEnabled(bool(self.text()))
        select_all.triggered.connect(self.select_all)
        return menu

    def select_all(self) -> None:
        """Select the whole text, as Select All in Qt's own menu does."""
        # setSelection counts UTF-16 code units, len() counts code points: every character
        # outside the BMP (an emoji) takes two units, so len() would leave the end out.
        # text() drops the lone surrogates that the label still counts, so the text is
        # measured as it was set.
        self.setSelection(0, len(_utf16(self._shown_text)) // 2)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        selectable = Qt.TextInteractionFlag.TextSelectableByMouse
        if (
            not self.textInteractionFlags() & selectable
            or self.contextMenuPolicy() != Qt.ContextMenuPolicy.DefaultContextMenu
        ):
            super().contextMenuEvent(event)
            return
        menu = self.create_context_menu()
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(event.globalPos())
        event.accept()

    def _clean_selection(self) -> None:
        """Remove the break opportunities from the X11 mouse selection made in this label."""
        if not self.hasSelectedText():
            return
        clipboard = QGuiApplication.clipboard()
        mode = QClipboard.Mode.Selection
        copied = clipboard.text(mode)
        selected = self.selectedText().replace("\N{PARAGRAPH SEPARATOR}", "\n")
        if BREAK_OPPORTUNITY in copied and copied == selected:
            clipboard.setText(self.copyable_text(), mode)


def plain_tool_tip(text: str) -> str:
    """Return ``text`` as a tool tip that Qt shows literally, line by line.

    Qt has no plain-text setting for tool tips and reads a text that looks like markup
    (a file name such as ``a<b>c.stl``) as rich text. The text is therefore escaped and
    its line breaks kept; long lines still wrap, as a plain-text tool tip does.
    """
    if not text:
        return ""
    return QtGui.Qt.convertFromPlainText(text, Qt.WhiteSpaceMode.WhiteSpaceNormal)


class BodyScrollArea(QScrollArea):
    """Vertical scroll area whose size hint is the full height of its body at its width.

    A plain :class:`QScrollArea` caps its size hint and ignores the extra height of wrapped
    lines, so the dock layout would give the panel too little height.

    The width of the hint is the preferred width of the body, which for wrapped text is wider
    than the text needs. With :attr:`prefers_minimum_width` it is the minimum width instead.
    """

    prefers_minimum_width = False
    """Ask for the minimum width, so that showing the panel does not widen its dock area."""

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
        hint_width = self.minimumWidth() if self.prefers_minimum_width else hint.width()
        return QSize(hint_width, height + 2 * self.frameWidth())


def set_scrollable_body(dock: QDockWidget, body: QWidget) -> BodyScrollArea:
    """Make ``body`` the content of ``dock``, inside a vertical scroll area."""
    area = BodyScrollArea(dock)
    area.setObjectName(f"{dock.objectName()}ScrollArea")
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(body)
    dock.setWidget(area)
    name_after_panel(area, dock)
    fit_width_to_body(area)
    return area


def name_after_panel(area: QScrollArea, dock: QDockWidget) -> None:
    """Give ``area`` the title of ``dock`` as its accessible name, now and after each change.

    The scroll area is a Tab stop, and the window gives it the focus to show a result, so a
    screen reader needs its name. A panel sets its title again after a language switch.
    """
    area.setAccessibleName(dock.windowTitle())
    dock.windowTitleChanged.connect(area.setAccessibleName)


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
