"""File > Export STEP: the dialog that asks what the file holds beside the casting.

The window shows :class:`StepContentsDialog` when the panel "Gating system" holds parts. It offers
these parts and, if there are any, the risers of the panel "Risers", in any combination. Its texts
say which of them are fused with the casting, or why the file will not hold the casting.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

__all__ = ["StepContentsDialog"]

_TEXT_MIN_WIDTH_PX: Final = 420


class StepContentsDialog(QDialog):
    """Modal dialog with a check box for the risers and one for the parts of the gating system.

    Args:
        parent: The window.
        no_casting: Why the file will not hold the casting; empty when it will.
        risers: How many risers the panel holds and what they lack; ``None`` when it has none.
        gating: The same for the parts of the gating system.
        has_solid: Whether there is a stored solid to write when neither is chosen.
    """

    def __init__(
        self,
        parent: QWidget | None,
        *,
        no_casting: str,
        risers: str | None,
        gating: str,
        has_solid: bool,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("stepContentsDialog")
        self.setWindowTitle(self.tr("Export STEP"))
        self._has_solid = has_solid
        self._layout = QVBoxLayout(self)
        self.intro_label = self._add_text(
            no_casting or self.tr("The file will hold the casting. What else should it hold?")
        )
        self.risers_box = QCheckBox(
            self.tr("Risers, each as a separate solid")
            if no_casting
            else self.tr("Risers, fused with the casting into one solid"),
            self,
        )
        self._add_choice(self.risers_box, risers)
        self.gating_box = QCheckBox(self.tr("Gating system, each part as a separate solid"), self)
        self._add_choice(self.gating_box, gating)
        if no_casting:
            self._add_text(
                self.tr(
                    "Whether the gating system touches the casting cannot be checked without the "
                    "solid of the casting."
                )
            )
            if has_solid:
                self._add_text(
                    self.tr(
                        "With nothing chosen, the file will hold the solid stored in the project."
                    )
                )
        self._layout.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.export_button = QPushButton(self.tr("Choose the file..."), self)
        self.buttons.addButton(self.export_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.export_button.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._layout.addWidget(self.buttons)
        self.risers_box.toggled.connect(self._update_button)
        self.gating_box.toggled.connect(self._update_button)

    @property
    def with_risers(self) -> bool:
        """Whether the file gets the risers."""
        return self.risers_box.isChecked()

    @property
    def with_gating(self) -> bool:
        """Whether the file gets the parts of the gating system."""
        return self.gating_box.isChecked()

    def _add_text(self, text: str) -> QLabel:
        label = QLabel(text, self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setMinimumWidth(_TEXT_MIN_WIDTH_PX)
        self._layout.addWidget(label)
        return label

    def _add_choice(self, box: QCheckBox, state: str | None) -> None:
        """Add ``box``, checked, with ``state`` below it; without a state it is hidden and off."""
        self._layout.addWidget(box)
        box.setChecked(state is not None)
        box.setVisible(state is not None)
        if state is not None:
            box.setAccessibleDescription(state)
            self._add_text(state)

    def _update_button(self) -> None:
        self.export_button.setEnabled(self._has_solid or self.with_risers or self.with_gating)
