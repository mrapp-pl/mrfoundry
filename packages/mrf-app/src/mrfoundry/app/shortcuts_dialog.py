"""Help > Keyboard shortcuts: a window that lists the keyboard shortcuts of the main window.

The list is :data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS` (or another table given to
the dialog), in table order: one row per action, with the action's menu text without its
``&`` mnemonic and its keys on this platform (:func:`~mrfoundry.app.shortcuts.key_sequences`)
in the platform's native text. An action with no key on this platform says so instead of
showing an empty cell. A third column says which keys act only while the 3D view has the
focus (:attr:`~mrfoundry.app.shortcuts.Shortcut.view_3d_only`). The arrow keys move only
through the first column, so the action's cell has its keys and this condition as its
accessible description: a screen reader gives them with the action.

The dialog is not modal, so it can stay open next to the window. The menu texts are read
from the window's actions, so they follow the window's language; the window calls
:meth:`ShortcutsDialog.retranslate_ui` after its own texts change.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.shortcuts import (
    WINDOW_SHORTCUTS,
    Shortcut,
    key_sequences,
    without_mnemonic,
)

__all__ = ["ShortcutsDialog"]

_COLUMN_COUNT: Final = 3
_LIST_MIN_WIDTH_PX: Final = 360
_LIST_MIN_HEIGHT_PX: Final = 180
# Room for the window frame when the dialog is limited to the width of the screen.
_SCREEN_MARGIN_PX: Final = 16


class ShortcutsDialog(QDialog):
    """Non-modal dialog that lists the actions of ``actions`` with their keys.

    ``actions`` maps each name of ``shortcuts`` (by default
    :data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS`) to the window's action of that name.
    Every user-visible string is set in :meth:`retranslate_ui`.
    """

    def __init__(
        self,
        actions: Mapping[str, QAction],
        parent: QWidget | None = None,
        shortcuts: Mapping[str, Shortcut] = WINDOW_SHORTCUTS,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("shortcutsDialog")
        missing = [name for name in shortcuts if name not in actions]
        if missing:
            raise ValueError(f"no action for the shortcuts of {missing}")
        self._actions = [actions[name] for name in shortcuts]
        self._keys = [key_sequences(shortcut) for shortcut in shortcuts.values()]
        self._view_3d_only = [shortcut.view_3d_only for shortcut in shortcuts.values()]

        layout = QVBoxLayout(self)
        self.shortcut_list = QTreeWidget(self)
        self.shortcut_list.setColumnCount(_COLUMN_COUNT)
        self.shortcut_list.setRootIsDecorated(False)
        self.shortcut_list.setUniformRowHeights(True)
        self.shortcut_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.shortcut_list.setMinimumSize(_LIST_MIN_WIDTH_PX, _LIST_MIN_HEIGHT_PX)
        for _action in self._actions:
            self.shortcut_list.addTopLevelItem(QTreeWidgetItem())
        layout.addWidget(self.shortcut_list, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.retranslate_ui()

    def row_count(self) -> int:
        """Return the number of rows of the list."""
        return self.shortcut_list.topLevelItemCount()

    def row_texts(self, index: int) -> list[str]:
        """Return the texts of row ``index``: the action, its keys and when they act."""
        item = self.shortcut_list.topLevelItem(index)
        if item is None:
            raise IndexError(f"no row {index}")
        return [item.text(column) for column in range(_COLUMN_COUNT)]

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        title = self.tr("Keyboard shortcuts")
        self.setWindowTitle(title)
        self.shortcut_list.setAccessibleName(title)
        self.shortcut_list.setHeaderLabels(
            [self.tr("Action"), self.tr("Keys"), self.tr("Condition")]
        )
        for index, (action, keys, view_3d_only) in enumerate(
            zip(self._actions, self._keys, self._view_3d_only, strict=True)
        ):
            item = self.shortcut_list.topLevelItem(index)
            if item is None:
                continue
            item.setText(0, without_mnemonic(action.text()))
            texts = [self.keys_text(keys), self.condition_text(view_3d_only)]
            item.setText(1, texts[0])
            item.setText(2, texts[1])
            description = ". ".join(text for text in texts if text)
            item.setData(0, Qt.ItemDataRole.AccessibleDescriptionRole, description)
        for column in range(_COLUMN_COUNT):
            self.shortcut_list.resizeColumnToContents(column)
        self._fit_width()

    def _fit_width(self) -> None:
        """Widen the dialog to all columns of the list, but keep it within the screen.

        This sets the size and no minimum for the columns, so the user can make the dialog
        smaller again; the list then scrolls.
        """
        layout = self.layout()
        assert layout is not None  # set in __init__
        if not self.testAttribute(Qt.WidgetAttribute.WA_Resized):
            self.adjustSize()  # until it has a size of its own, Qt reports a default one
        tree = self.shortcut_list
        header = tree.header()
        margins = self.contentsMargins() + layout.contentsMargins()
        width_px = margins.left() + margins.right()
        width_px += 2 * tree.frameWidth() + tree.verticalScrollBar().sizeHint().width()
        for column in range(_COLUMN_COUNT):
            width_px += max(tree.sizeHintForColumn(column), header.sectionSizeHint(column))
        # Until the dialog is shown, Qt may report the primary screen and not its parent's.
        screen = (self.parentWidget() or self).screen()
        limit_px = screen.availableGeometry().width() - _SCREEN_MARGIN_PX
        if width_px > self.width():
            self.resize(max(self.width(), min(width_px, limit_px)), self.height())

    def keys_text(self, keys: list[QKeySequence]) -> str:
        """Return ``keys`` in the platform's native text, or say that there is no key."""
        if not keys:
            return self.tr("No key on this system")
        return QKeySequence.listToString(keys, QKeySequence.SequenceFormat.NativeText)

    def condition_text(self, view_3d_only: bool) -> str:
        """Return when the keys act: only in the focused 3D view, or "" for no condition."""
        return self.tr("Only while the 3D view has the focus") if view_3d_only else ""
