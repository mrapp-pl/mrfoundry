"""Side panel of the parting plane (workflow step 3, MVP: a flat plane).

The plane is perpendicular to the mold-top direction chosen in step 2. The technologist
switches it on and moves it along the mold-top direction with a slider or a spin box. Its
position is the signed offset from the model origin along the mold-top direction, as
:class:`mrfoundry.project.PartingPlane` stores it; the panel shows it in millimeters and
converts to and from meters here, for display only (rule 1).

When the plane is switched on it starts at mid-height of the model along the mold-top
direction: halfway between the lowest and the highest point of the model. That is a plain
starting point for the technologist to move, not a proposal of the program.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QLocale, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.numeric_input import DecimalSpinBox
from mrfoundry.app.parting_range import PARTING_HEIGHT_DECIMALS, parting_height_in_range
from mrfoundry.app.shortcuts import without_mnemonic
from mrfoundry.app.side_panel import fit_width_to_body, set_scrollable_body
from mrfoundry.core.units import LENGTH_ZERO_BELOW_M, display_zero, m_to_mm, mm_to_m

__all__ = ["PartingPlanePanel", "mid_height_m"]

_PANEL_MIN_WIDTH_PX = 260
_SLIDER_STEPS = 1000
"""Positions of the slider between the ends of the range (display resolution only)."""
_SPIN_DECIMALS = PARTING_HEIGHT_DECIMALS
_SPIN_STEPS_MM = (1.0, 0.1, 0.01)
"""Steps of the arrows of the height field, the ordinary one first (see _spin_step_mm).

The last one is the smallest height the field shows at ``_SPIN_DECIMALS``.
"""
_MIN_STEPS_PER_MODEL = 10
"""Steps that must fit into the height of the model, unless the smallest step is too large.

For display only, like the steps themselves.
"""
_NO_HEIGHT_TEXT = "\u2013"
"""U+2013 EN DASH: what the spin box shows while no plane is on, instead of a height.

Qt shows a spin box's special-value text at its minimum, and needs a non-empty one; a dash
is the same in every UI language, so it is not translated.
"""


def mid_height_m(range_m: tuple[float, float]) -> float:
    """Return the middle of ``range_m``, the lowest and highest offset of the model."""
    low_m, high_m = range_m
    return 0.5 * (low_m + high_m)


def _spin_step_mm(range_m: tuple[float, float] | None) -> float:
    """Return the step of the arrows for a model that spans ``range_m`` along the mold top.

    It is the largest of ``_SPIN_STEPS_MM`` that fits ``_MIN_STEPS_PER_MODEL`` times into the
    height of the model: 1 mm from a height of 10 mm on. A model too low for all of them gets
    the smallest one, and without a known range the step is the ordinary one. The height is
    rounded as the field shows it, so float32 noise on a 10 mm part does not change the step.
    """
    if range_m is None:
        return _SPIN_STEPS_MM[0]
    low_m, high_m = range_m
    height_mm = round(m_to_mm(high_m - low_m), _SPIN_DECIMALS)
    for step_mm in _SPIN_STEPS_MM:
        if step_mm * _MIN_STEPS_PER_MODEL <= height_mm:
            return step_mm
    return _SPIN_STEPS_MM[-1]


class PartingPlanePanel(QDockWidget):
    """Dock widget that switches the flat parting plane on and moves it.

    The window tells the panel the state with :meth:`set_state`; the panel reports what the
    user chooses with :attr:`offset_chosen`. Every translated string is set in
    :meth:`retranslate_ui`; the dash shown instead of a height while no plane is on
    (``_NO_HEIGHT_TEXT``) is the same in every language and is set with the state.
    """

    offset_chosen = Signal(object)
    """The user chose a parting plane: its offset in meters (``float``), or ``None`` for none."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("partingPlanePanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._range_m: tuple[float, float] | None = None
        self._offset_m: float | None = None
        self._has_orientation = False
        # The range of the slider and spin box in mm. It stays fixed while the user moves
        # the plane, so the slider is not rescaled under the user (see _update_controls_range).
        self._controls_mm: tuple[float, float] | None = None
        # True while a slider move is being applied: the handle then stays where it is.
        self._slider_driven = False

        body = QWidget(self)
        body.setMinimumWidth(_PANEL_MIN_WIDTH_PX)
        layout = QVBoxLayout(body)
        self.enabled_check = QCheckBox(body)
        layout.addWidget(self.enabled_check)
        self.offset_label = QLabel(body)
        layout.addWidget(self.offset_label)
        self.offset_slider = QSlider(Qt.Orientation.Horizontal, body)
        self.offset_slider.setRange(0, _SLIDER_STEPS)
        layout.addWidget(self.offset_slider)
        self.offset_spin = DecimalSpinBox(body)
        self.offset_spin.setDecimals(_SPIN_DECIMALS)
        self.offset_spin.setKeyboardTracking(False)
        self.offset_label.setBuddy(self.offset_spin)
        layout.addWidget(self.offset_spin)
        self.mid_height_button = QPushButton(body)
        layout.addWidget(self.mid_height_button)
        self.hint_label = QLabel(body)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)
        layout.addStretch(1)
        self.scroll_area = set_scrollable_body(self, body)

        self.enabled_check.toggled.connect(self._on_enabled_toggled)
        self.offset_slider.valueChanged.connect(self._on_slider_moved)
        self.offset_spin.valueChanged.connect(self._on_spin_changed)
        self.mid_height_button.clicked.connect(self._on_mid_height)
        self._sync_widgets()
        self.retranslate_ui()

    def set_ui_language(self, language: str) -> None:
        """Show the spin box number with the decimal separator of the UI language.

        Typing accepts both ``.`` and ``,`` (see :class:`DecimalSpinBox`).
        """
        self.offset_spin.setLocale(QLocale(language))

    def commit_pending_input(self) -> None:
        """Commit a value typed into the spin box but not yet confirmed (no Enter, no focus-out).

        The spin box does not track the keyboard, so without this a value typed just before
        a job starts (for example Ctrl+S) would be lost when the panel is disabled.
        """
        self.offset_spin.interpretText()

    # -- state -------------------------------------------------------------------------

    def set_state(
        self,
        range_m: tuple[float, float] | None,
        offset_m: float | None,
        *,
        has_orientation: bool,
        editable: bool,
    ) -> None:
        """Show the parting plane at ``offset_m`` (or none) without emitting any signal.

        ``range_m`` is the lowest and highest offset of the model along the mold-top
        direction, or ``None`` when no model or mold top is known. ``editable`` is
        ``False`` while the window does not accept changes (for example during an
        analysis). A stored offset outside the range is shown as it is: the range of the
        controls grows to include it rather than moving the plane, and the hint warns that
        the plane lies outside the model (AGENTS.md rule 11). When the state repeats the
        model range and the offset the panel already shows (as the window does after
        :attr:`offset_chosen`), the range of the controls is kept, so a slider that the
        user moves does not rescale under the user; any other state recomputes it. A newly
        opened project may repeat both as well: call :meth:`forget_controls_range` first.
        """
        same_model_range = range_m == self._range_m and offset_m == self._offset_m
        self._range_m = range_m
        self._offset_m = offset_m
        self._update_controls_range(keep=same_model_range)
        self._has_orientation = has_orientation
        self.setEnabled(editable)
        self._sync_widgets()
        self.retranslate_ui()

    def forget_controls_range(self) -> None:
        """Make the next :meth:`set_state` compute the range of the controls anew.

        The window calls this when it opens or closes a project. The model range and offset of
        a newly opened project can equal those of the one before, whose controls may have been
        widened for a plane stored outside the model.
        """
        self._controls_mm = None

    @property
    def offset_m(self) -> float | None:
        """The offset of the shown parting plane in meters, or ``None`` when there is none."""
        return self._offset_m

    def _needed_controls_range_mm(self) -> tuple[float, float] | None:
        """Return the model range widened to include the current offset, in mm."""
        if self._range_m is None:
            return None
        low_m, high_m = self._range_m
        if self._offset_m is not None:
            low_m, high_m = min(low_m, self._offset_m), max(high_m, self._offset_m)
        return m_to_mm(low_m), m_to_mm(high_m)

    def _update_controls_range(self, *, keep: bool) -> None:
        """Set the range of the controls for the current model range and offset.

        With ``keep`` the current range stays as long as it still contains the needed one
        and a plane is on, so moving a plane that started outside the model does not
        shrink the range (and jump the slider) at every step; otherwise it is recomputed.
        """
        needed = self._needed_controls_range_mm()
        current = self._controls_mm
        if (
            keep
            and self._offset_m is not None
            and needed is not None
            and current is not None
            and current[0] <= needed[0]
            and needed[1] <= current[1]
        ):
            return
        self._controls_mm = needed

    def _sync_widgets(self) -> None:
        """Put the state into the widgets with their signals blocked."""
        widgets = (self.enabled_check, self.offset_slider, self.offset_spin)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            available = self._has_orientation and self._range_m is not None
            on = available and self._offset_m is not None
            self.enabled_check.setEnabled(available)
            self.enabled_check.setChecked(on)
            for control in (self.offset_slider, self.offset_spin, self.mid_height_button):
                control.setEnabled(on)
            controls = self._controls_mm
            # Without a known range (no model or no mold top) the box keeps no range of a
            # previous project either.
            self.offset_spin.setRange(*(controls if controls is not None else (0.0, 0.0)))
            # The step follows the model, not the controls: a plane stored far outside a
            # small model widens the controls but does not make the model any higher.
            self.offset_spin.setSingleStep(_spin_step_mm(self._range_m))
            if on and self._offset_m is not None:
                self.offset_spin.setSpecialValueText("")
                self.offset_spin.setValue(
                    m_to_mm(display_zero(self._offset_m, LENGTH_ZERO_BELOW_M))
                )
                if not self._slider_driven:
                    self.offset_slider.setValue(self._slider_position(self.offset_spin.value()))
            else:
                # No plane: show no height (not the one of a previous project) and put the
                # slider at its start.
                self.offset_spin.setSpecialValueText(_NO_HEIGHT_TEXT)
                self.offset_spin.setValue(self.offset_spin.minimum())
                self.offset_slider.setValue(self.offset_slider.minimum())
        finally:
            for widget in widgets:
                widget.blockSignals(False)

    def _slider_position(self, value_mm: float) -> int:
        low, high = self.offset_spin.minimum(), self.offset_spin.maximum()
        if high <= low:
            return 0
        return round((value_mm - low) / (high - low) * _SLIDER_STEPS)

    # -- user input --------------------------------------------------------------------

    def _choose(self, offset_m: float | None) -> None:
        if offset_m == self._offset_m:
            return
        self._offset_m = offset_m
        self._update_controls_range(keep=True)
        self._sync_widgets()
        self.hint_label.setText(self.hint_text())
        fit_width_to_body(self.scroll_area)
        self.offset_chosen.emit(offset_m)

    def _on_enabled_toggled(self, checked: bool) -> None:
        if checked and self._range_m is not None:
            self._choose(mid_height_m(self._range_m))
        else:
            self._choose(None)

    def _on_slider_moved(self, position: int) -> None:
        low, high = self.offset_spin.minimum(), self.offset_spin.maximum()
        self._slider_driven = True
        try:
            self.offset_spin.setValue(low + (high - low) * position / _SLIDER_STEPS)
        finally:
            self._slider_driven = False

    def _on_spin_changed(self, value_mm: float) -> None:
        self._choose(mm_to_m(value_mm))

    def _on_mid_height(self) -> None:
        if self._range_m is not None:
            self._choose(mid_height_m(self._range_m))

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Parting plane"))
        self.enabled_check.setText(self.tr("Flat &parting plane"))
        self.enabled_check.setToolTip(
            self.tr("A flat parting plane perpendicular to the mold-top direction")
        )
        self.offset_label.setText(self.tr("Height along the mold &top:"))
        # Screen readers name the slider after the label above it (the label's buddy is the
        # spin box), without its mnemonic and colon.
        self.offset_slider.setAccessibleName(
            without_mnemonic(self.offset_label.text()).removesuffix(":")
        )
        self.offset_spin.setSuffix(self.tr(" mm"))
        self.offset_spin.setToolTip(
            self.tr("Distance from the model origin to the plane, along the mold-top direction")
        )
        self.offset_slider.setToolTip(self.offset_spin.toolTip())
        self.mid_height_button.setText(self.tr("&Mid-height"))
        self.mid_height_button.setToolTip(
            self.tr("Move the plane halfway between the lowest and highest point of the model")
        )
        self.hint_label.setText(self.hint_text())
        fit_width_to_body(self.scroll_area)

    def hint_text(self) -> str:
        """Return what the user has to do next, or what the plane is not checked for.

        A plane outside the model along the mold top (the comparison of ``mrf set-mold``,
        :func:`parting_height_in_range`) is named first, with the model's range in mm.
        """
        if not self._has_orientation:
            return self.tr("Choose the mold top first (Orientation menu).")
        # TODO(undercut-check, A): workflow step 3 has the program check the parting plane
        # for undercuts. That geometry analysis belongs to partner A; show its result here.
        undercuts = self.tr("Undercuts are not checked yet.")
        outside = self._outside_model_text()
        return undercuts if outside is None else f"{outside}\n{undercuts}"

    def _outside_model_text(self) -> str | None:
        """Return the warning for a plane outside the model, or ``None`` when it is inside."""
        if self._range_m is None or self._offset_m is None:
            return None
        low_m, high_m = self._range_m
        if parting_height_in_range(self._offset_m, low_m, high_m):
            return None
        return self.tr(
            "The plane lies outside the model along the mold top: {low} to {high} mm."
        ).format(low=self._format_mm(low_m), high=self._format_mm(high_m))

    def _format_mm(self, length_m: float) -> str:
        """Return a length in meters as millimeters (no unit), as the spin box shows it.

        A length that rounds to zero at the spin box's decimals (e.g. a model end a few
        nanometers below the origin) is shown as zero without a minus sign, as the spin box
        shows it, not as ``-0.00``.
        """
        spin = self.offset_spin
        length_mm = m_to_mm(display_zero(length_m, LENGTH_ZERO_BELOW_M))
        if spin.textFromValue(abs(length_mm)) == spin.textFromValue(0.0):
            length_mm = 0.0
        return spin.textFromValue(length_mm)
