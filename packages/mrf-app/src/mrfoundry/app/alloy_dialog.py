"""Material > Alloy: choose the alloy of the open project (workflow step 4) in the window.

The dialog lists the alloys of the foundry profile chosen with File > Foundry profile, as
:func:`~mrfoundry.app.alloy_choice.available_alloys` gives them from the profile's material
registry (the public layer with the profile's ``materials/`` on top): the id, family,
confidence, layers, origins and sources of each alloy, read only. ``mrf set-alloy`` lists the
same alloys on the command line. The dialog never adds, guesses or computes a material: without
a loaded profile, without the public materials (the Windows bundle has no ``data/``) or without
an alloy in the loaded materials it says why there is nothing to choose. A draft profile is
shown with the draft warning of the status bar (:mod:`mrfoundry.app.main_window_profile`).

Choosing an alloy changes only ``Project.alloy_id`` of the open project and marks the project as
modified; File > Save writes it, as for the mold top. The project panel shows the alloy and the
workflow steps panel turns step 4 to "Done".

The window side follows the pattern of :mod:`mrfoundry.app.main_window_profile`: module-level
functions that take the window as their first argument, ``MainWindow`` imported only for type
checking, and one-line public members in ``MainWindow`` that call them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication, QEvent, QItemSelectionModel, QModelIndex, QObject, Qt
from PySide6.QtGui import QKeyEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.alloy_choice import AlloyChoice, available_alloys
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.main_window_profile import profile_status_text
from mrfoundry.app.profile_setting import ProfileSettingCheck
from mrfoundry.app.side_panel import plain_tool_tip
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.project import modification_time

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

__all__ = [
    "AlloyDialog",
    "AlloyOffer",
    "AlloyProblem",
    "alloy_offer",
    "choose_alloy_dialog",
    "set_alloy",
]

_COLUMN_COUNT: Final = 6
_LIST_MIN_HEIGHT_PX: Final = 160
_SCREEN_MARGIN_PX: Final = 16
"""Width of the screen left free beside a dialog as wide as the screen, for its frame."""


class AlloyProblem(StrEnum):
    """Why the dialog has no alloy to offer."""

    NO_PUBLIC_MATERIALS = "no_public_materials"
    """This installation has no public materials, so no foundry profile can be loaded."""
    NO_PROFILE = "no_profile"
    """No foundry profile is loaded (none chosen, or the chosen one does not load)."""
    NO_ALLOYS = "no_alloys"
    """The profile loaded, but its materials hold no alloy."""


@dataclass(frozen=True)
class AlloyOffer:
    """The alloys the dialog offers, or why it offers none."""

    choices: tuple[AlloyChoice, ...]
    problem: AlloyProblem | None
    is_draft: bool
    """Whether the loaded profile is a draft."""


def alloy_offer(check: ProfileSettingCheck | None, *, has_public_materials: bool) -> AlloyOffer:
    """The alloys of the profile check ``check``, or why there are none.

    ``check`` is ``None`` when the window could not check the profile for lack of public
    materials; ``has_public_materials`` tells whether the public materials are there at all.
    """
    if not has_public_materials or check is None:
        return AlloyOffer((), AlloyProblem.NO_PUBLIC_MATERIALS, is_draft=False)
    profile = check.profile
    if profile is None:
        return AlloyOffer((), AlloyProblem.NO_PROFILE, is_draft=False)
    choices = available_alloys(profile.materials)
    return AlloyOffer(
        choices, None if choices else AlloyProblem.NO_ALLOYS, is_draft=profile.is_draft
    )


class AlloyDialog(QDialog):
    """Modal dialog that lists the offered alloys and lets the user pick one.

    ``profile_text`` gives the status bar text of the foundry profile in the current language.
    Every user-visible string is set in :meth:`retranslate_ui`.
    """

    def __init__(
        self,
        offer: AlloyOffer,
        *,
        profile_text: Callable[[], str],
        current_alloy_id: str | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("alloyDialog")
        self.offer = offer
        self._profile_text = profile_text
        self._current_alloy_id = current_alloy_id
        self._is_width_fitted = False

        layout = QVBoxLayout(self)
        self.profile_label = QLabel(self)
        # A profile name or path may contain "<": never read it as rich text.
        self.profile_label.setTextFormat(Qt.TextFormat.PlainText)
        self.profile_label.setWordWrap(True)
        layout.addWidget(self.profile_label)
        self.notice_label = QLabel(self)
        self.notice_label.setTextFormat(Qt.TextFormat.PlainText)
        self.notice_label.setWordWrap(True)
        layout.addWidget(self.notice_label)
        self.current_label = QLabel(self)
        self.current_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.current_label)
        self.alloy_list = QTreeWidget(self)
        self.alloy_list.setColumnCount(_COLUMN_COUNT)
        self.alloy_list.setRootIsDecorated(False)
        self.alloy_list.setUniformRowHeights(True)
        self.alloy_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.alloy_list.setMinimumHeight(_LIST_MIN_HEIGHT_PX)
        for _choice in offer.choices:
            self.alloy_list.addTopLevelItem(QTreeWidgetItem())
        self.alloy_list.setVisible(bool(offer.choices))
        layout.addWidget(self.alloy_list, 1)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.alloy_list.itemSelectionChanged.connect(self._update_ok_button)
        self.alloy_list.itemDoubleClicked.connect(lambda _item, _column: self.accept())
        if current_alloy_id is None or not self.select_alloy(current_alloy_id):
            # Left alone, focus-in makes row 0 current without selecting it, and the first
            # Down key then selects row 1. With an explicitly empty current index the first
            # Down selects row 0; Space, End and PageDown are handled in eventFilter.
            self.alloy_list.setCurrentIndex(QModelIndex())
        self.alloy_list.installEventFilter(self)
        self._update_ok_button()
        self.retranslate_ui()

    # -- state -------------------------------------------------------------------------

    @property
    def selected_choice(self) -> AlloyChoice | None:
        """The selected alloy, or ``None``."""
        items = self.alloy_list.selectedItems()
        if not items:
            return None
        return self.offer.choices[self.alloy_list.indexOfTopLevelItem(items[0])]

    def select_alloy(self, alloy_id: str) -> bool:
        """Select the alloy ``alloy_id``; return ``False`` when the dialog does not offer it."""
        for index, choice in enumerate(self.offer.choices):
            if choice.alloy_id == alloy_id:
                item = self.alloy_list.topLevelItem(index)
                if item is not None:
                    self.alloy_list.setCurrentItem(item)
                    return True
        return False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # With no current item the view would select nothing on Space and the first row on
        # End or PageDown. Select the first alloy on Space; start End and PageDown from it.
        if (
            watched is self.alloy_list
            and isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and self.alloy_list.currentItem() is None
        ):
            first = self.alloy_list.topLevelItem(0)
            if first is not None and event.key() == Qt.Key.Key_Space:
                self.alloy_list.setCurrentItem(first)
                return True
            if first is not None and event.key() in (Qt.Key.Key_End, Qt.Key.Key_PageDown):
                self.alloy_list.setCurrentItem(first, 0, QItemSelectionModel.SelectionFlag.NoUpdate)
        return super().eventFilter(watched, event)

    def row_texts(self, index: int) -> list[str]:
        """Return the texts of the row of alloy ``index``, one per column."""
        item = self.alloy_list.topLevelItem(index)
        if item is None:
            raise IndexError(f"no alloy {index}")
        return [item.text(column) for column in range(_COLUMN_COUNT)]

    def accept(self) -> None:
        if self.selected_choice is None:  # nothing to choose, or nothing chosen
            return
        super().accept()

    def _update_ok_button(self) -> None:
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok is not None:
            ok.setEnabled(self.selected_choice is not None)

    # -- size --------------------------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        # Only the first time: a dialog shown again keeps the size the user gave it. Before
        # the base class, which centers the dialog on its parent by its width.
        if not self._is_width_fitted:
            self._is_width_fitted = True
            self._fit_width()
        super().showEvent(event)

    def _fit_width(self) -> None:
        """Widen the dialog to all columns of the list, but keep it within the screen.

        This sets the size and no minimum for the columns, so the user can make the dialog
        smaller again; the list then scrolls.
        """
        layout = self.layout()
        assert layout is not None  # set in __init__
        width = self.width()
        if self.offer.choices:
            tree = self.alloy_list
            header = tree.header()
            margins = self.contentsMargins() + layout.contentsMargins()
            columns = margins.left() + margins.right()
            columns += 2 * tree.frameWidth() + tree.verticalScrollBar().sizeHint().width()
            for column in range(_COLUMN_COUNT):
                tree.resizeColumnToContents(column)
                columns += max(tree.sizeHintForColumn(column), header.sectionSizeHint(column))
            width = max(width, columns)
        # The dialog opens over its parent, but until it is shown Qt may still report the
        # primary screen for it.
        screen = (self.parentWidget() or self).screen()
        limit = screen.availableGeometry().width() - _SCREEN_MARGIN_PX
        if self.minimumSizeHint().width() > limit:
            # A label cannot wrap inside a word, so a long alloy id or profile path would
            # keep the dialog wider than the screen. Let the labels cut such a word off.
            for label in (self.profile_label, self.notice_label, self.current_label):
                label.setMinimumWidth(1)
            layout.activate()
        self.resize(min(width, limit), self.height())

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        title = self.tr("Alloy of the project")
        self.setWindowTitle(title)
        self.alloy_list.setAccessibleName(title)
        self.profile_label.setText(self._profile_text())
        notice = self.notice_text()
        self.notice_label.setText(notice)
        self.notice_label.setVisible(bool(notice))
        self.current_label.setText(self.current_text())
        self.alloy_list.setHeaderLabels(
            [
                self.tr("Alloy"),
                self.tr("Family"),
                self.tr("Confidence"),
                self.tr("Layers"),
                self.tr("Origins"),
                self.tr("Sources"),
            ]
        )
        for index, choice in enumerate(self.offer.choices):
            item = self.alloy_list.topLevelItem(index)
            if item is None:
                continue
            for column, text in enumerate(self._row(choice)):
                item.setText(column, text)
            # An alloy's description comes from the material files, a foundry profile's too,
            # and may look like markup (``Cu <i>max 0.05 %``): show it literally.
            item.setToolTip(0, plain_tool_tip(choice.description))
        for column in range(_COLUMN_COUNT):
            self.alloy_list.resizeColumnToContents(column)

    def notice_text(self) -> str:
        """Why there is nothing to choose, the draft warning, or an empty text."""
        problem = self.offer.problem
        if problem is AlloyProblem.NO_PUBLIC_MATERIALS:
            return self.tr(
                "There is no alloy to choose: this installation has no public materials, "
                "so no foundry profile can be loaded."
            )
        if problem is AlloyProblem.NO_PROFILE:
            return self.tr(
                "There is no alloy to choose: no foundry profile is loaded. Choose one with "
                "File > Foundry profile."
            )
        if problem is AlloyProblem.NO_ALLOYS:
            return self.tr("There is no alloy to choose: the loaded materials hold no alloy.")
        if self.offer.is_draft:
            return self.tr(
                "This foundry profile is a draft: it has not been released. Its alloys may "
                "still change."
            )
        return ""

    def current_text(self) -> str:
        """The alloy the project has now."""
        alloy_id = self._current_alloy_id
        if alloy_id is None or not alloy_id.strip():
            return self.tr("Alloy of the project: not set")
        if self.offer.problem is None and not any(
            choice.alloy_id == alloy_id for choice in self.offer.choices
        ):
            return self.tr("Alloy of the project: {alloy} (not in the loaded materials)").format(
                alloy=alloy_id
            )
        return self.tr("Alloy of the project: {alloy}").format(alloy=alloy_id)

    def _row(self, choice: AlloyChoice) -> list[str]:
        """The cells of one alloy: the values of :class:`AlloyChoice`, not translated."""
        sources = ", ".join(choice.source_keys) or self.tr("none cited")
        if choice.needs_source:
            sources = f"{sources} ({TODO_SOURCE})"
        return [
            choice.alloy_id,
            str(choice.family) if choice.family is not None else self.tr("not given"),
            str(choice.confidence) if choice.confidence is not None else self.tr("no entries"),
            ", ".join(choice.layers),
            ", ".join(choice.origins),
            sources,
        ]


# -- window ------------------------------------------------------------------------------


def choose_alloy_dialog(window: MainWindow) -> bool:
    """Show the alloy dialog for the open project and set the chosen alloy.

    The stored profile directory is checked again first (as at start), so the dialog and the
    status bar show the profile as it is now, not as it was at the last check.

    Returns whether an alloy was set: ``False`` without a project, while a background job
    runs, and when the dialog is cancelled or offers nothing.
    """
    loaded = window._loaded_project
    if loaded is None or window.is_busy:
        return False
    # Read the profile again: its directory may have been moved, deleted or changed (or come
    # back) since the last check, and the offer must match what `mrf set-alloy --profile`
    # would load now. This also updates the status bar.
    check = window.check_profile()
    try:
        has_public_materials = public_layer() is not None
    except OSError:  # cannot be read: check_profile() above has logged the reason
        has_public_materials = False
    offer = alloy_offer(check, has_public_materials=has_public_materials)
    dialog = AlloyDialog(
        offer,
        profile_text=lambda: profile_status_text(window),
        current_alloy_id=loaded.project.alloy_id,
        parent=window,
    )
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        choice = dialog.selected_choice
    finally:
        dialog.deleteLater()
    return choice is not None and set_alloy(window, choice)


def set_alloy(window: MainWindow, choice: AlloyChoice) -> bool:
    """Set the alloy of the open project to ``choice``.

    Only ``Project.alloy_id`` changes; the project is marked as modified until it is saved.
    Returns ``False`` without a project and while a background job runs (a running save would
    otherwise mark the change as saved).
    """
    loaded = window._loaded_project
    if loaded is None or window.is_busy:
        return False
    if loaded.project.alloy_id != choice.alloy_id:
        project = loaded.project.model_copy(
            update={"alloy_id": choice.alloy_id, "modified_at": modification_time(loaded.project)}
        )
        window._loaded_project = replace(loaded, project=project)
        selected = window.project_panel.selected_index
        window.project_panel.set_project(project, window._project_path)
        window.project_panel.select(selected, notify=False)
        window._set_modified(True)
    window.statusBar().showMessage(
        QCoreApplication.translate("AlloyDialog", "Alloy of the project: {alloy}").format(
            alloy=choice.alloy_id
        )
    )
    window._update_actions()
    return True
