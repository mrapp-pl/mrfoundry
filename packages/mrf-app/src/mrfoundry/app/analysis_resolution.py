"""Choice of the analysis resolution (workflow step 6: the technologist approves it).

Before the distance-field analysis the technologist decides how the voxel grid is chosen,
with the same options as ``mrf analyze``:

* automatic (neither value given): the grid generator chooses the spacing from the
  estimated thinnest wall,
* a given thinnest wall thickness in mm (used for the spacing, when it is chosen, and for
  the resolution check),
* an explicit voxel spacing in mm: the largest voxel edge, not necessarily the edge used.
  Each axis gets the largest edge not above it that fits the model's bounding box (see
  :mod:`mrfoundry.mesh.alignment`), so the edges can differ between the axes and be smaller,
* both: the spacing is explicit and the given thinnest wall is used for the check (the
  same meaning as ``--spacing-mm`` with ``--thinnest-wall-mm``).

The dialog proposes no value and sets no limit beyond the CLI's: a length must be a
positive, finite number (:func:`mrfoundry.app.cli_args.positive_length`). It converts the
millimeters to meters for the workflow call; it computes no spacing itself.

The dialog starts with the last choice of the project, read from the provenance step that
``run_distance_analysis`` stores with each analysis (:func:`last_resolution`). A stored value
whose text the dialog's own parser would reject is not prefilled: that option starts
unchecked.
"""

from __future__ import annotations

import argparse
import logging
import math
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.cli_args import positive_length
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.numeric_input import parse_decimal
from mrfoundry.app.shortcuts import without_mnemonic
from mrfoundry.core.units import format_significant, m_to_mm, mm_to_m
from mrfoundry.project import Provenance
from mrfoundry.workflow import ANALYSIS_STEP_NAME

_log = logging.getLogger(__name__)

__all__ = [
    "AUTOMATIC",
    "AnalysisResolution",
    "AnalysisResolutionDialog",
    "last_resolution",
    "parse_length_mm",
]


@dataclass(frozen=True)
class AnalysisResolution:
    """How the voxel grid of an analysis is chosen. Both fields ``None`` means automatic.

    Attributes:
        spacing_mm: Explicit largest voxel edge length in mm, or ``None``. Each axis gets an
            edge not above it that fits the model, so the edges used can be smaller.
        thinnest_wall_mm: Given thickness of the thinnest wall in mm, or ``None``.
    """

    spacing_mm: float | None = None
    thinnest_wall_mm: float | None = None

    @property
    def spacing_m(self) -> float | None:
        """The explicit largest voxel edge in meters, or ``None``.

        Each axis gets an edge not above it that fits the model (see ``spacing_mm``).
        """
        return None if self.spacing_mm is None else mm_to_m(self.spacing_mm)

    @property
    def thinnest_wall_m(self) -> float | None:
        """The given thinnest wall in meters, or ``None``."""
        return None if self.thinnest_wall_mm is None else mm_to_m(self.thinnest_wall_mm)


AUTOMATIC: Final = AnalysisResolution()
"""Automatic spacing from the estimated thinnest wall: the default."""


def parse_length_mm(text: str) -> float:
    """Return the length in mm that ``text`` states, with the CLI's validation.

    Both ``.`` and ``,`` are the decimal separator (see
    :func:`~mrfoundry.app.numeric_input.parse_decimal`); an exponent, a group separator or
    two separators (``1.234,5``) are rejected instead of guessed.

    Raises:
        ValueError: ``text`` is not a positive, finite number.
    """
    value = parse_decimal(text)
    if value is None:
        raise ValueError(f"not a number: {text.strip()!r}")
    try:
        return positive_length(repr(value))
    except argparse.ArgumentTypeError as error:
        raise ValueError(str(error)) from None


def last_resolution(provenance: Provenance) -> AnalysisResolution:
    """Return the resolution of the project's last analysis, or automatic.

    It is read from the ``requested_spacing_m`` and ``given_thinnest_wall_m`` parameters of
    the last :data:`~mrfoundry.workflow.ANALYSIS_STEP_NAME` provenance step. The analysis
    record holds only the grid actually used, which cannot tell an explicit spacing from a
    chosen one.
    """
    for step in reversed(provenance.steps):
        if step.name == ANALYSIS_STEP_NAME:
            return AnalysisResolution(
                spacing_mm=_mm_or_none(step.parameters.get("requested_spacing_m")),
                thinnest_wall_mm=_mm_or_none(step.parameters.get("given_thinnest_wall_m")),
            )
    return AUTOMATIC


def _mm_or_none(length_m: object) -> float | None:
    """The stored length in mm without float noise of the unit conversion, or ``None``.

    ``None`` for anything but a positive, finite length in mm, including an integer too
    large for a float (any JSON integer may be stored), so reading never raises.
    """
    if isinstance(length_m, bool) or not isinstance(length_m, int | float):
        return None
    try:
        length_mm = m_to_mm(float(length_m))
    except OverflowError:
        return None
    if not math.isfinite(length_mm) or length_mm <= 0.0:
        return None
    return float(f"{length_mm:.12g}")


def _focus_if_checked(edit: QLineEdit, checked: bool) -> None:
    """Move focus to ``edit`` when the user ticked its checkbox; unticking leaves it.

    A module function, not a method: a slot that captures the dialog would keep it alive.
    """
    if checked:
        edit.setFocus(Qt.FocusReason.OtherFocusReason)


class AnalysisResolutionDialog(QDialog):
    """Modal dialog that asks for the analysis resolution."""

    def __init__(
        self,
        parent: QWidget | None = None,
        initial: AnalysisResolution = AUTOMATIC,
        decimal_point: str = C_DECIMAL_POINT,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("analysisResolutionDialog")
        self._resolution = AUTOMATIC
        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        # A label of its own: one long hint would open the dialog wide, and on a small screen Qt
        # then narrows the dialog without making it higher, which clips the text.
        self.spacing_hint_label = QLabel()
        self.spacing_hint_label.setWordWrap(True)
        self.wall_check = QCheckBox()
        self.spacing_check = QCheckBox()
        for check in (self.wall_check, self.spacing_check):
            check.toggled.connect(self._sync_inputs)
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
        layout.addWidget(self.hint_label)
        layout.addWidget(self.wall_check)
        layout.addWidget(self.wall_edit)
        layout.addWidget(self.spacing_check)
        layout.addWidget(self.spacing_edit)
        layout.addWidget(self.spacing_hint_label)
        layout.addWidget(self.error_label)
        layout.addWidget(self.buttons)
        for value_mm, check, edit in (
            (initial.thinnest_wall_mm, self.wall_check, self.wall_edit),
            (initial.spacing_mm, self.spacing_check, self.spacing_edit),
        ):
            text = None if value_mm is None else self._prefill(value_mm, decimal_point)
            if text is not None:
                check.setChecked(True)
                edit.setText(text)
        self._sync_inputs()
        # ``clicked``, not ``toggled``: only a tick by the user moves focus, not the prefill.
        # Qt emits it after ``toggled``, so the field is already enabled and can take focus.
        for check, edit in (
            (self.wall_check, self.wall_edit),
            (self.spacing_check, self.spacing_edit),
        ):
            check.clicked.connect(lambda checked, edit=edit: _focus_if_checked(edit, checked))
        self.retranslate_ui()

    @staticmethod
    def _prefill(value_mm: float, decimal_point: str) -> str | None:
        """Return ``value_mm`` as text with the UI decimal separator, or ``None``.

        ``None`` when the text of :func:`~mrfoundry.core.units.format_significant` is one
        that :func:`parse_length_mm` rejects, such as the exponent notation it keeps for a
        very small or very large magnitude (``1e-16``, ``1e+16``): the option then stays
        unchecked, i.e. automatic, instead of starting with text the dialog cannot accept.
        """
        text = format_significant(value_mm, 12)
        try:
            parse_length_mm(text)
        except ValueError:
            _log.info("last analysis resolution of %r mm not prefilled", value_mm)
            return None
        return localize_number(text, decimal_point)

    @property
    def resolution(self) -> AnalysisResolution:
        """The accepted resolution; automatic until the dialog is accepted."""
        return self._resolution

    def _sync_inputs(self) -> None:
        self.wall_edit.setEnabled(self.wall_check.isChecked())
        self.spacing_edit.setEnabled(self.spacing_check.isChecked())

    def _length_or_none(self, check: QCheckBox, edit: QLineEdit) -> float | None:
        """Return the length in ``edit`` when ``check`` is ticked, else ``None``.

        Raises:
            ValueError: the ticked field's text is not a valid length. Focus then moves to
                that field and its text is selected, so the user can retype it at once.
        """
        if not check.isChecked():
            return None
        try:
            return parse_length_mm(edit.text())
        except ValueError:
            edit.setFocus(Qt.FocusReason.OtherFocusReason)
            edit.selectAll()
            raise

    def accept(self) -> None:
        """Validate the input; accept only a valid choice, else show the reason."""
        try:
            wall = self._length_or_none(self.wall_check, self.wall_edit)
            spacing = self._length_or_none(self.spacing_check, self.spacing_edit)
        except ValueError as error:
            # The reason is the CLI's English text: it goes to the log, not to the dialog.
            _log.info("invalid analysis resolution input: %s", error)
            self.error_label.setText(
                self.tr("Invalid length: enter a positive number, for example 2.5.")
            )
            self.error_label.show()
            return
        self._resolution = AnalysisResolution(spacing_mm=spacing, thinnest_wall_mm=wall)
        super().accept()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Analysis resolution"))
        self.hint_label.setText(
            self.tr(
                "With neither value given, the voxel spacing is chosen automatically from the "
                "estimated thinnest wall. With both, the explicit spacing sets the largest voxel "
                "edge and the given thinnest wall is used for the resolution check."
            )
        )
        self.spacing_hint_label.setText(
            self.tr(
                "An explicit voxel spacing is the largest voxel edge: each axis gets the largest "
                "edge not above it that fits the model, so the edges used can be smaller."
            )
        )
        self.wall_check.setText(self.tr("Given &thinnest wall thickness (mm):"))
        self.spacing_check.setText(self.tr("Explicit &voxel spacing (mm):"))
        # A screen reader names each field after its checkbox, in the same language.
        for check, edit in (
            (self.wall_check, self.wall_edit),
            (self.spacing_check, self.spacing_edit),
        ):
            edit.setAccessibleName(without_mnemonic(check.text()))
