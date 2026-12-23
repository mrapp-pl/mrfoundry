"""Help > Keyboard shortcuts: a window that lists the keyboard shortcuts of the main window.

The list is :data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS` (or another table given to
the dialog), in table order: one row per action, with the action's menu text without its
``&`` mnemonic and its keys on this platform (:func:`~mrfoundry.app.shortcuts.key_sequences`)
in the platform's native text. An action with no key on this platform says so instead of
showing an empty cell. A third column says which keys act only while the 3D view has the
focus (:attr:`~mrfoundry.app.shortcuts.Shortcut.view_3d_only`). The arrow keys move only
through the first column, so the action's cell has the same text as its accessible
description: a screen reader gives it with the action.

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
            item.setText(1, self.keys_text(keys))
            condition = self.condition_text(view_3d_only)
            item.setText(2, condition)
            item.setData(0, Qt.ItemDataRole.AccessibleDescriptionRole, condition)
        for column in range(_COLUMN_COUNT):
            self.shortcut_list.resizeColumnToContents(column)
        self.shortcut_list.setMinimumWidth(max(_LIST_MIN_WIDTH_PX, self._columns_width_px()))

    def _columns_width_px(self) -> int:
        """Return the width of the list that shows every column in full."""
        columns = self.shortcut_list
        header = columns.header()
        width_px = sum(
            max(columns.sizeHintForColumn(column), header.sectionSizeHint(column))
            for column in range(_COLUMN_COUNT)
        )
        scroll_bar_px = columns.verticalScrollBar().sizeHint().width()
        return width_px + scroll_bar_px + 2 * columns.frameWidth()

    def keys_text(self, keys: list[QKeySequence]) -> str:
        """Return ``keys`` in the platform's native text, or say that there is no key."""
        if not keys:
            return self.tr("No key on this system")
        return QKeySequence.listToString(keys, QKeySequence.SequenceFormat.NativeText)

    def condition_text(self, view_3d_only: bool) -> str:
        """Return when the keys act: only in the focused 3D view, or "" for no condition."""
        return self.tr("Only while the 3D view has the focus") if view_3d_only else ""
