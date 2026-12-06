"""Choice of the analysis resolution (workflow step 5: the technologist approves it).

Before the distance-field analysis the technologist decides how the voxel grid is chosen,
with the same options as ``mrf analyze``:

* automatic: the grid generator chooses the spacing from the estimated thinnest wall,
* a given thinnest wall thickness in mm (used for the spacing and for the check),
* an explicit voxel spacing in mm.

The dialog proposes no value and sets no limit beyond the CLI's: a length must be a
positive, finite number (:func:`mrfoundry.app.cli.positive_length`). It converts the
millimeters to meters for the workflow call; it computes no spacing itself.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.cli import positive_length
from mrfoundry.core.units import mm_to_m

__all__ = [
    "AUTOMATIC",
    "AnalysisResolution",
    "AnalysisResolutionDialog",
    "parse_length_mm",
]


@dataclass(frozen=True)
class AnalysisResolution:
    """How the voxel grid of an analysis is chosen. Both fields ``None`` means automatic.

    Attributes:
        spacing_mm: Explicit voxel edge length in mm, or ``None``.
        thinnest_wall_mm: Given thickness of the thinnest wall in mm, or ``None``.
    """

    spacing_mm: float | None = None
    thinnest_wall_mm: float | None = None

    @property
    def spacing_m(self) -> float | None:
        """The explicit voxel spacing in meters, or ``None``."""
        return None if self.spacing_mm is None else mm_to_m(self.spacing_mm)

    @property
    def thinnest_wall_m(self) -> float | None:
        """The given thinnest wall in meters, or ``None``."""
        return None if self.thinnest_wall_mm is None else mm_to_m(self.thinnest_wall_mm)


AUTOMATIC: Final = AnalysisResolution()
"""Automatic spacing from the estimated thinnest wall: the default."""


def parse_length_mm(text: str) -> float:
    """Return the length in mm that ``text`` states, with the CLI's validation.

    A decimal comma is read as a decimal point.

    Raises:
        ValueError: ``text`` is not a positive, finite number.
    """
    try:
        return positive_length(text.strip().replace(",", "."))
    except argparse.ArgumentTypeError as error:
        raise ValueError(str(error)) from None


class AnalysisResolutionDialog(QDialog):
    """Modal dialog that asks for the analysis resolution."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("analysisResolutionDialog")
        self._resolution = AUTOMATIC
        self.automatic_radio = QRadioButton()
        self.wall_radio = QRadioButton()
        self.spacing_radio = QRadioButton()
        self.automatic_radio.setChecked(True)
        group = QButtonGroup(self)
        for radio in (self.automatic_radio, self.wall_radio, self.spacing_radio):
            group.addButton(radio)
            radio.toggled.connect(self._sync_inputs)
        self.wall_edit = QLineEdit()
        self.spacing_edit = QLineEdit()
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.automatic_radio)
        layout.addWidget(self.wall_radio)
        layout.addWidget(self.wall_edit)
        layout.addWidget(self.spacing_radio)
        layout.addWidget(self.spacing_edit)
        layout.addWidget(self.error_label)
        layout.addWidget(self.buttons)
        self._sync_inputs()
        self.retranslate_ui()

    @property
    def resolution(self) -> AnalysisResolution:
        """The accepted resolution; automatic until the dialog is accepted."""
        return self._resolution

    def _sync_inputs(self) -> None:
        self.wall_edit.setEnabled(self.wall_radio.isChecked())
        self.spacing_edit.setEnabled(self.spacing_radio.isChecked())

    def accept(self) -> None:
        """Validate the input; accept only a valid choice, else show the reason."""
        try:
            if self.wall_radio.isChecked():
                self._resolution = AnalysisResolution(
                    thinnest_wall_mm=parse_length_mm(self.wall_edit.text())
                )
            elif self.spacing_radio.isChecked():
                self._resolution = AnalysisResolution(
                    spacing_mm=parse_length_mm(self.spacing_edit.text())
                )
            else:
                self._resolution = AUTOMATIC
        except ValueError as error:
            self.error_label.setText(self.tr("Invalid length: {reason}").format(reason=error))
            self.error_label.show()
            return
        super().accept()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Analysis resolution"))
        self.automatic_radio.setText(
            self.tr("&Automatic: voxel spacing chosen from the estimated thinnest wall")
        )
        self.wall_radio.setText(self.tr("Given &thinnest wall thickness (mm):"))
        self.spacing_radio.setText(self.tr("Explicit &voxel spacing (mm):"))
