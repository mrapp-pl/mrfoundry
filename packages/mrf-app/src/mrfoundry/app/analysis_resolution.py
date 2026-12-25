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

It also says that a running analysis cannot be canceled, because the app has no way to stop the
job (:mod:`mrfoundry.app.background_jobs`) and a long one can only be waited for.

The dialog is always as high as its wrapped texts need at its width, up to the height of the
screen. On a lower screen the hints and fields scroll. The sentence about canceling, the
message about an invalid length and the buttons stay below them.
"""

from __future__ import annotations

import argparse
import logging
import math
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt
from PySide6.QtGui import QFocusEvent, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QLabel,
    QLineEdit,
    QScrollArea,
    QStyle,
    QStyleOptionFocusRect,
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

_FRAME_HEIGHT_PX: Final = 40
"""Height kept free on the screen for the title bar and the window frame, whose size is not
known until the dialog is shown. ``QDialog`` assumes the same when it places a dialog."""
_FOCUS_MARGIN_PX: Final = 3
"""Distance of the focus rectangle from the scroll area, inside the margin of the dialog."""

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


class _ScrollArea(QScrollArea):
    """Vertical scroll area that asks for the full height of its body, but can be lower.

    A plain :class:`QScrollArea` caps its size hint and has no height for width, so a layout
    cannot tell how high the wrapped texts in it are. It is a tab stop only while it scrolls, so
    that the keyboard reaches texts without a field next to them.
    """

    def __init__(self, body: QWidget) -> None:
        super().__init__()
        self._body = body
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setWidgetResizable(True)
        self.setWidget(body)

    def heightForWidth(self, width: int) -> int:
        return self._body.heightForWidth(width)

    def sizeHint(self) -> QSize:
        return self._body.sizeHint()

    def minimumSizeHint(self) -> QSize:
        width = self._body.minimumSizeHint().width()
        width += self.verticalScrollBar().sizeHint().width()
        return QSize(width, super().minimumSizeHint().height())

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.window().update()  # the dialog draws the focus rectangle around this area

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self.window().update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._sync_scroll_bar()
        super().resizeEvent(event)
        # The message about an invalid length can take height from this area.
        focused = self.window().focusWidget()
        if focused is not None and self._body.isAncestorOf(focused):
            self.show_whole(focused)

    def show_whole(self, widget: QWidget) -> None:
        """Scroll until all of ``widget``, a widget in the body, is visible.

        For a field with focus, ``ensureWidgetVisible`` shows only its text cursor.
        """
        center = widget.mapTo(self._body, widget.rect().center())
        self.ensureVisible(center.x(), center.y(), 0, widget.height() // 2 + 1)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # The body's texts changed: the layout around this area must ask for its size again.
        if event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
            self._sync_scroll_bar()
        return super().eventFilter(watched, event)

    def _sync_scroll_bar(self) -> None:
        """Show the scroll bar only where the body does not fit the full width of this area.

        Qt alone decides by the width beside a bar that is already shown. The texts can need one
        more line there, and the bar then stays although there is room without it.
        """
        fits = self.heightForWidth(self.width()) <= self.height()
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff if fits else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus if fits else Qt.FocusPolicy.StrongFocus)


def _focus_if_checked(area: _ScrollArea, edit: QLineEdit, checked: bool) -> None:
    """Move focus to ``edit`` in ``area`` when the user ticked its checkbox; unticking leaves it.

    A module function, not a method: a slot that captures the dialog would keep it alive.
    """
    if checked:
        edit.setFocus(Qt.FocusReason.OtherFocusReason)
        area.show_whole(edit)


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
        self.no_cancel_label = QLabel()
        self.no_cancel_label.setWordWrap(True)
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

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.addWidget(self.hint_label)
        body_layout.addWidget(self.wall_check)
        body_layout.addWidget(self.wall_edit)
        body_layout.addWidget(self.spacing_check)
        body_layout.addWidget(self.spacing_edit)
        body_layout.addWidget(self.spacing_hint_label)
        self.scroll_area = _ScrollArea(body)
        layout = QVBoxLayout(self)
        layout.addWidget(self.scroll_area)
        # Below the scroll area, so that it is in view next to OK also on a low screen.
        layout.addWidget(self.no_cancel_label)
        layout.addWidget(self.error_label)
        layout.addWidget(self.buttons)
        # After its fields, so that the dialog opens with focus on the first checkbox. Qt skips
        # a widget that is no tab stop here; the area stops being one when it is laid out.
        QWidget.setTabOrder(self.spacing_edit, self.scroll_area)
        self._limit_px = 0
        """The greatest height for the screen the dialog was last fitted to."""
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
            check.clicked.connect(
                lambda checked, area=self.scroll_area, edit=edit: _focus_if_checked(
                    area, edit, checked
                )
            )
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
            self.scroll_area.show_whole(edit)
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

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        # Qt sends LayoutRequest after a text changed or the message appeared. It does not count
        # the lines of word-wrapped text in the minimum height, so texts could be clipped.
        if event.type() == QEvent.Type.LayoutRequest:
            self._keep_texts_visible(keep_place=False)
        elif event.type() == QEvent.Type.Resize:
            self._keep_texts_visible(keep_place=True)
        elif event.type() == QEvent.Type.Move and self.isVisible():
            self._fit_to_another_screen()
        return handled

    def hasHeightForWidth(self) -> bool:
        """``False``: the dialog itself keeps its height, see :meth:`_keep_texts_visible`.

        On Windows, Qt makes a window with height for width as high as all its texts at every
        change of its size, also where the screen is lower than that.
        """
        return False

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self.scroll_area.hasFocus():  # it has no frame of its own to show that
            option = QStyleOptionFocusRect()
            option.initFrom(self)
            margin = _FOCUS_MARGIN_PX
            option.rect = self.scroll_area.geometry().adjusted(-margin, -margin, margin, margin)
            painter = QPainter(self)
            self.style().drawPrimitive(
                QStyle.PrimitiveElement.PE_FrameFocusRect, option, painter, self
            )
            painter.end()

    def _available(self) -> QRect:
        """The part of the dialog's screen that windows can use."""
        # Until the dialog is shown, Qt may report the primary screen and not its parent's.
        widget = self if self.isVisible() else (self.parentWidget() or self)
        return widget.screen().availableGeometry()

    def _height_limit(self) -> int:
        """The greatest height with which the dialog and its frame fit the screen."""
        frame_px = max(_FRAME_HEIGHT_PX, self.frameGeometry().height() - self.height())
        return self._available().height() - frame_px

    def _fit_to_another_screen(self) -> None:
        """After a move to a screen of another height, fit the dialog to that screen."""
        limit_px = self._height_limit()
        if limit_px != self._limit_px:
            self._keep_texts_visible(keep_place=True)
            if self.height() > limit_px:
                self.resize(self.width(), limit_px)

    def _keep_texts_visible(self, *, keep_place: bool) -> None:
        """Keep the dialog as high as its texts need at its width, but within the screen.

        The dialog grows downwards. It then moves up to stay on the screen, but with
        ``keep_place`` not when the user had put it partly below the screen before.
        """
        layout = self.layout()
        if layout is None:
            return
        self._limit_px = self._height_limit()
        available = self._available()
        height_before = self.height()
        was_below = self.frameGeometry().bottom() > available.bottom()
        self.setMinimumHeight(min(layout.totalHeightForWidth(self.width()), self._limit_px))
        layout.activate()
        below_px = self.frameGeometry().bottom() - available.bottom()
        if not self.isVisible() or self.height() <= height_before or below_px <= 0:
            return
        if not (keep_place and was_below):
            self.move(self.x(), max(available.top(), self.y() - below_px))

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Analysis resolution"))
        self.scroll_area.setAccessibleName(self.windowTitle())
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
        self.no_cancel_label.setText(
            self.tr("The analysis cannot be canceled once it has started.")
        )
        self.wall_check.setText(self.tr("Given &thinnest wall thickness (mm):"))
        self.spacing_check.setText(self.tr("Explicit &voxel spacing (mm):"))
        # A screen reader names each field after its checkbox, in the same language.
        for check, edit in (
            (self.wall_check, self.wall_edit),
            (self.spacing_check, self.spacing_edit),
        ):
            edit.setAccessibleName(without_mnemonic(check.text()))
