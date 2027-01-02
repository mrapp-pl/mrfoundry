"""Side panel of the distance-field preview: slice controls, grid parameters and warnings.

Lengths are shown in millimeters; the values come in meters from the workflow's result
object (see :class:`~mrfoundry.app.field_analysis.ShownAnalysis`) and are converted here,
for display only (rule 1).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Sequence
from typing import Final

from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFormLayout,
    QLabel,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.analysis.calibration import LOSS_COEFFICIENT_QUANTITY
from mrfoundry.analysis.closed_gaps import MODULUS_CLOSED_GAPS_QUANTITY
from mrfoundry.analysis.convergence import DISTANCE_REFERENCE_QUANTITY, VOLUME_COUNTED_QUANTITY
from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION, BODY_GAP_QUANTITY
from mrfoundry.analysis.feeding import (
    FEEDING_ACROSS_GAP_QUANTITY,
    FEEDING_HEUVERS_DEFICIT_QUANTITY,
    FEEDING_RISER_GAP_QUANTITY,
    FEEDING_UNFED_ZONE_QUANTITY,
)
from mrfoundry.analysis.feeding_convergence import (
    FEEDING_DEFICIT_CHANGE_ACROSS_GAP_QUANTITY,
    FEEDING_DEFICIT_CHANGE_QUANTITY,
    FEEDING_FED_ON_ONE_GRID_QUANTITY,
    FEEDING_GAP_ON_ONE_GRID_QUANTITY,
    FEEDING_ROUTES_UNCHECKED_QUANTITY,
)
from mrfoundry.analysis.fill_order import (
    FILL_FALL_QUANTITY,
    FILL_FLAT_QUANTITY,
    FILL_INGATES_QUANTITY,
    FILL_JET_QUANTITY,
    FILL_JET_UNKNOWN_QUANTITY,
    FILL_REFUSED_QUANTITY,
    FILL_UNREACHED_QUANTITY,
    FLOW_INGATE_AREA_QUANTITY,
    FLOW_MODEL_QUANTITY,
    FLOW_VOLUME_QUANTITY,
)
from mrfoundry.analysis.fill_profile import FILL_HEAD_ERROR_QUANTITY, FILL_VOLUME_QUANTITY
from mrfoundry.analysis.gating_inputs import CASTING_HEIGHT_ABOVE_GATE_QUANTITY
from mrfoundry.analysis.hot_spot_convergence import (
    HOT_SPOT_COUNT_CHANGE_QUANTITY,
    HOT_SPOT_POSITION_OFFSET_QUANTITY,
    HOT_SPOT_UNMATCHED_QUANTITY,
    NECK_RADIUS_CHANGE_QUANTITY,
    NECK_RADIUS_UNCHECKED_QUANTITY,
    NECK_UNMATCHED_QUANTITY,
)
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
    HOT_SPOT_UNDECIDED_ZONES_QUANTITY,
    HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
)
from mrfoundry.analysis.inscribed_radius import INSCRIBED_RADIUS_ERROR_QUANTITY
from mrfoundry.analysis.modulus import (
    MODULUS_CONTACT_GAPS_QUANTITY,
    MODULUS_CONTACT_GAPS_ZONES_QUANTITY,
    MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
    MODULUS_REFERENCE_VOLUME_QUANTITY,
    MODULUS_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
    MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_QUANTITY,
    MODULUS_VOLUME_SAMPLED_QUANTITY,
    VolumeFallback,
)
from mrfoundry.analysis.stored_analysis import OLDER_CLOSED_GAPS_QUANTITY
from mrfoundry.analysis.zone_block import ZONE_BLOCK_MODULUS_QUANTITY, ZONE_BLOCK_ZONES_QUANTITY
from mrfoundry.analysis.zone_radius import (
    ZONE_ABOVE_RADIUS_QUANTITY,
    ZONES_ABOVE_RADIUS_QUANTITY,
)
from mrfoundry.app.analysis_version_text import (
    GRID_CHECKS_QUANTITY,
    NEWER_DISTANCE_ANALYSIS_QUANTITY,
    OLD_DISTANCE_ANALYSIS_QUANTITY,
    OTHER_SIZE_QUANTITY,
    UNTURNED_TRIANGLES_QUANTITY,
    OtherSize,
    lacks_grid_checks,
    listed_warnings,
    newer_analysis_version,
    outdated_analysis_version,
    predates_triangle_repair,
    turned_since_stored,
)
from mrfoundry.app.field_analysis import AXIS_NAMES, ShownAnalysis, slice_position_m
from mrfoundry.app.flat_walls_text import FlatWallText
from mrfoundry.app.modulus_text import (
    DEVIATION_LIMIT_PERCENT,
    comparison_mm,
    current_modulus_version,
    deviation_percent,
    has_volume,
    modulus_texts,
    newer_modulus_version,
    outdated_modulus_version,
    volume_count_reason,
    volume_is_counted,
    volume_is_sampled,
)
from mrfoundry.app.near_bodies_advice import (
    diagonal_spacing_exceeds_cell_limit,
    diagonal_spacing_mm,
    gap_spacing_exceeds_cell_limit,
)
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.position_text import format_position_mm
from mrfoundry.app.side_panel import (
    SelectableLabel,
    fit_width_to_body,
    set_scrollable_body,
)
from mrfoundry.app.time_text import format_seconds
from mrfoundry.app.wall_text import (
    format_length_mm,
    format_with_uncertainty_mm,
    voxel_count_below,
    voxels_across_wall_text,
    wall_hidden_by_near_bodies,
    wall_not_determined,
)
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    display_zero,
    format_significant,
    m3_to_cm3,
    m_to_mm,
    mm_to_m,
)
from mrfoundry.geometry.surface_mesh import ImportWarning
from mrfoundry.mesh.fill_check import (
    SURFACE_ORIENTATION_QUANTITY,
    THIN_SECTION_QUANTITY,
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_QUANTITY,
    UNRESOLVED_SURFACE_TOLERANCE,
    VOLUME_DEVIATION_QUANTITY,
    VOLUME_DEVIATION_RTOL,
)
from mrfoundry.mesh.generate import CELL_LIMIT_QUANTITY, WALL_ESTIMATE_QUANTITY
from mrfoundry.mesh.material_domain import (
    BODY_CELLS_QUANTITY,
    BODY_GAP_CLOSED_QUANTITY,
    BODY_GAP_OPENED_QUANTITY,
    BODY_ORIENTATION_QUANTITY,
    BODY_WITHOUT_METAL_QUANTITY,
    CONTACT_AREA_RATIO_QUANTITY,
    CUT_BODY_QUANTITY,
    CUT_GAP_QUANTITY,
    DISPUTED_CELLS_QUANTITY,
    INTERFACE_AREA_RATIO_QUANTITY,
    INTERFACE_RATIO_UNCERTAINTY_QUANTITY,
    LOST_CELLS_QUANTITY,
    METAL_ABOVE_TOP_QUANTITY,
    METAL_ADDED_QUANTITY,
    METAL_CONTENTS_UNKNOWN_QUANTITY,
    METAL_UNDECIDED_QUANTITY,
    METAL_WITHOUT_CELL_QUANTITY,
    OPEN_TOP_AREA_RATIO_QUANTITY,
    SECOND_TOP_QUANTITY,
    THIN_CUT_END_QUANTITY,
    WHOLE_BODY_QUANTITY,
)
from mrfoundry.mesh.narrow_places import (
    NARROW_PLACE_QUANTITY,
    PLACE_RESOLVED,
    read_narrow_place_message,
)
from mrfoundry.mesh.near_bodies import (
    JOINED_BODIES_QUANTITY,
    NEAR_BODIES_QUANTITY,
    NearBodiesText,
    read_near_bodies_message,
)
from mrfoundry.mesh.resolution import (
    DISTANCE_FIELD_RTOL,
    GIVEN_WALL_ABOVE_EXTENT_QUANTITY,
    HIDDEN_SECTION_QUANTITY,
    SECTION_RESOLVED,
    VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
    VOXELS_ACROSS_WALL_QUANTITY,
)
from mrfoundry.mesh.surface_attribution import (
    SURFACE_BODIES_QUANTITY,
    SURFACE_BORDER_WIDTH_QUANTITY,
)
from mrfoundry.project import AnalysisRecord, AnalysisWarning
from mrfoundry.workflow.distance_analysis import FINER_GRID_MEMORY_QUANTITY
from mrfoundry.workflow.gating import (
    ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY,
    ENTERED_INGATE_AREA_QUANTITY,
    INGATE_ABOVE_METAL_QUANTITY,
    INGATE_LEVEL_QUANTITY,
    LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY,
    OPEN_INGATE_AREA_QUANTITY,
    POURED_MASS_QUANTITY,
    RATIO_INGATE_AREA_ABOVE_SURFACE_QUANTITY,
    RISER_VOLUME_QUANTITY,
)
from mrfoundry.workflow.hot_spot_check import (
    CONNECTIVITY_QUANTITY,
    CUT_FACE_QUANTITY,
    MELTED_AGAIN_QUANTITY,
    NOT_SOLID_QUANTITY,
    ORDER_QUANTITY,
    UNMATCHED_HOT_SPOTS_QUANTITY,
    UNMATCHED_REGIONS_QUANTITY,
    UNTESTED_QUANTITY,
)
from mrfoundry.workflow.hot_spots import ZONE_REFERENCE_VOLUME_QUANTITY
from mrfoundry.workflow.solidification import (
    MOLD_HEIGHT_QUANTITY,
    OBSERVER_FAILED_QUANTITY,
    PROFILE_MATERIALS_QUANTITY,
    SEPARATE_CASTINGS_QUANTITY,
    SEPARATE_RISERS_QUANTITY,
    SYMMETRY_PLANE_QUANTITY,
    UNCUT_CASTING_QUANTITY,
)

__all__ = [
    "DEFAULT_SLICE_AXIS",
    "FieldPanel",
    "format_mm",
    "format_spacing_mm",
    "format_spacing_range_mm",
]

DEFAULT_SLICE_AXIS = 1
"""Axis of the first slice shown after an analysis: Y, a vertical section through the middle."""

_PANEL_MIN_WIDTH_PX = 260

_SEPARATE_RISER_NAME_RE: Final = re.compile(
    r"the model of riser (?P<name>'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\") holds "
)
"""The quoted name of the riser in the message of a :data:`SEPARATE_RISERS_QUANTITY` warning."""

_FIRST_LAYER_NUMBER = 1
"""Number of the first voxel layer on the slice slider and in the line below it (counted from 1)."""

_FINER_SPACING_QUANTITIES = frozenset(
    {
        VOXELS_ACROSS_WALL_QUANTITY,
        VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
        VOLUME_DEVIATION_QUANTITY,
        UNRESOLVED_SURFACE_QUANTITY,
        UNRESOLVED_GAP_QUANTITY,
        MODULUS_VOLUME_DEVIATION_QUANTITY,
        MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
        MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
        MODULUS_UNRESOLVED_WALLS_QUANTITY,
        MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
        HOT_SPOT_VOXELS_ACROSS_QUANTITY,
        HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
        METAL_ADDED_QUANTITY,
        METAL_UNDECIDED_QUANTITY,
        METAL_WITHOUT_CELL_QUANTITY,
        FLOW_INGATE_AREA_QUANTITY,
        FLOW_VOLUME_QUANTITY,
    }
)
"""Quantities of the warnings whose text ends, in every language, in one sentence with the advice to
give a finer voxel spacing (:meth:`FieldPanel.warning_message` replaces it at the cell limit)."""

GAP_DIGITS = 3
"""Significant digits of the gap between two bodies, as in the warning about near bodies."""

_OLD_BODY_GAP_START = "separate bodies of the model lie less than one voxel diagonal"
"""Start of the message of :data:`BODY_GAP_QUANTITY` in analyses of earlier versions."""

# Quantity names that mrf-mesh uses in its warnings, with the matching translated message.
_INSIDE_CELLS_QUANTITY = "inside_cells"
_COORDINATE_BAND_QUANTITY = "coordinate_band_voxels"
# Quantity of the import warnings that a stored analysis carries (mrfoundry.workflow).
_IMPORT_QUANTITY = "import"
_TIMES = " \u00d7 "
# Significant digits of a length shown by format_length_mm (wall_text._SIGNIFICANT_DIGITS), the
# start of a longer wall text in the warning on a given wall thicker than the model.
_WALL_SIGNIFICANT_DIGITS = 4
# Upper bound of those digits, against a loop over float noise: ten reach the relative
# tolerance (1e-9) of the mesh check on a given wall.
_WALL_MAX_SIGNIFICANT_DIGITS = 12
# Significant digits of the voxel spacing proposed by the thin-section warning: all of those the
# mesh check gives. It is an upper limit that was rounded down, so it must not be rounded up here.
_PROPOSED_SPACING_SIGNIFICANT_DIGITS = 6
_EN_DASH = "\u2013"


def _fixed_significant(value: float, digits: int = 2) -> str:
    """Return ``value`` with ``digits`` significant digits in fixed-point notation.

    Never uses an exponent: 0.0123 gives ``0.012`` and 123.4 gives ``123``. Only a positive
    value is expected; any other value is shown with two decimals.
    """
    if value <= 0 or not math.isfinite(value):
        return f"{value:.2f}"
    decimals = max(0, digits - 1 - math.floor(math.log10(value)))
    return f"{value:.{decimals}f}"


def _fixed_significant_above(value: float, limit: float, digits: int = 3) -> str:
    """Return ``value`` in fixed-point notation, with enough digits to read as above ``limit``.

    A value just above the limit would round to the limit itself ("0.0100" for a limit of 0.01),
    so digits are added until the shown number is larger than ``limit``.
    """
    text = _fixed_significant(value, digits)
    for extra in range(1, 7):
        if not (value > limit) or float(text) > limit:
            break
        text = _fixed_significant(value, digits + extra)
    return text


def _strip_zeros(text: str) -> str:
    """Return a fixed-point number without trailing zeros after the decimal point."""
    return text.rstrip("0").rstrip(".") if "." in text else text


def _wall_above_extent_mm(wall_m: float, extent_m: float) -> tuple[str, str]:
    """Return a given wall and the smallest extent in millimeters (dot separator).

    Both lengths are shown with :func:`format_length_mm` (4 significant digits), so a wall just
    above the smallest extent of the model (100.01 mm against 100 mm, or 99.997 mm against
    99.996 mm, which both read as 100) would read the same as the extent and the warning would
    contradict itself. Digits are then added to the wall, and to the extent while its shown text
    is above its true value, until the wall reads larger; never with an exponent. Any other
    pair keeps its usual text.
    """
    wall_text = format_length_mm(wall_m)
    extent_text = format_length_mm(extent_m)
    if not wall_m > extent_m or float(wall_text) > float(extent_text):
        return wall_text, extent_text
    wall_mm, extent_mm = m_to_mm(wall_m), m_to_mm(extent_m)
    for digits in range(_WALL_SIGNIFICANT_DIGITS + 1, _WALL_MAX_SIGNIFICANT_DIGITS + 1):
        if float(extent_text) > extent_mm:
            extent_text = _strip_zeros(_fixed_significant(extent_mm, digits))
        wall_text = _strip_zeros(_fixed_significant(wall_mm, digits))
        if float(wall_text) > float(extent_text):
            break
    return wall_text, extent_text


def format_mm(length_m: float, *, decimal_point: str = C_DECIMAL_POINT) -> str:
    """Format a length given in meters as a number of millimeters (without the unit).

    ``decimal_point`` is the decimal separator of the UI language (a dot by default). A float
    residue (below :data:`~mrfoundry.core.units.LENGTH_ZERO_BELOW_M`, e.g. the ``-6.9e-18`` m
    of a layer in the middle of a centered model) and negative zero are shown as ``0``, as the
    command line does.
    """
    shown_m = display_zero(length_m, LENGTH_ZERO_BELOW_M)
    return localize_number(format_length_mm(shown_m), decimal_point)


def format_spacing_mm(spacing_m: Sequence[float], *, decimal_point: str = C_DECIMAL_POINT) -> str:
    """Format the voxel spacing along x, y and z in millimeters (without the unit).

    One number when the three edges show the same, otherwise all three, joined by
    multiplication signs.
    """
    texts = [format_mm(edge_m, decimal_point=decimal_point) for edge_m in spacing_m]
    if len(set(texts)) == 1:
        return texts[0]
    return _TIMES.join(texts)


def format_other_size(
    size: OtherSize, *, advise: bool, decimal_point: str = C_DECIMAL_POINT
) -> str:
    """The notice about an analysis of the model in another size.

    With ``advise`` it ends with the advice to run the analysis again.
    """
    grid, model = (
        _TIMES.join(format_mm(side_m, decimal_point=decimal_point) for side_m in sides)
        for sides in (size.grid_m, size.model_m)
    )
    text = (
        QCoreApplication.translate(
            "FieldPanel",
            "Calculated with the model in another size: the voxel grid measures {grid} mm, the "
            "model as it is read today {model} mm. Do not use the results. Run the analysis again.",
        )
        if advise
        else QCoreApplication.translate(
            "FieldPanel",
            "Calculated with the model in another size: the voxel grid measures {grid} mm, the "
            "model as it is read today {model} mm. Do not use the results.",
        )
    )
    return text.format(grid=grid, model=model)


def format_spacing_range_mm(
    spacing_m: Sequence[float], *, decimal_point: str = C_DECIMAL_POINT
) -> str:
    """Format the voxel spacing as its range in millimeters (without the unit).

    One number when the three edges show the same, otherwise the smallest and the largest
    joined by an en dash, for a narrow table column; :func:`format_spacing_mm` gives all
    three.
    """
    smallest = format_mm(min(spacing_m), decimal_point=decimal_point)
    largest = format_mm(max(spacing_m), decimal_point=decimal_point)
    if smallest == largest:
        return smallest
    return f"{smallest}{_EN_DASH}{largest}"


_SECTION_SHARE: Final = re.compile(
    r"\((?P<share>[\d.]+)% of the surface lies on sections thinner than "
    r"(?P<thickness>[-+\d.e]+) (?P<unit>mm|m), at most (?P<limit>[\d.]+)% is tolerated\)"
)
"""The part of the hidden-section warning that says how much of the surface is concerned
(:attr:`mrfoundry.mesh.fill_check.SectionShare.limit_text`). Projects stored by an earlier version
have the thickness in meters."""


class FieldPanel(QDockWidget):
    """Dock widget with the slice axis, the slice slider and the grid information.

    Every user-visible string is set in :meth:`retranslate_ui`.
    """

    slice_changed = Signal(int, int)
    """The user chose another slice: (axis 0..2, voxel layer index)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("fieldPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._result: ShownAnalysis | None = None
        self._import_warnings: tuple[ImportWarning, ...] = ()
        self._surface_turned = False
        self._other_size: OtherSize | None = None
        self._current_analysis: tuple[int, str] | None = None
        self._current_is_checked = False
        self.import_warning_text: Callable[[str], str | None] | None = None
        """Translates the code of an import warning (set by the window), or ``None``."""
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""

        body = QWidget(self)
        body.setMinimumWidth(_PANEL_MIN_WIDTH_PX)
        layout = QVBoxLayout(body)
        form = QFormLayout()
        self.axis_label = QLabel(body)
        self.axis_combo = QComboBox(body)
        self.axis_combo.addItems(list(AXIS_NAMES))
        self.axis_combo.setCurrentIndex(DEFAULT_SLICE_AXIS)
        self.axis_label.setBuddy(self.axis_combo)
        form.addRow(self.axis_label, self.axis_combo)
        layout.addLayout(form)

        # The slider counts layers from 1, as the line below it does, so that a screen reader
        # announces the layer the panel shows; :attr:`index` stays 0-based.
        self.slider = QSlider(Qt.Orientation.Horizontal, body)
        self.slider.setRange(_FIRST_LAYER_NUMBER, _FIRST_LAYER_NUMBER)
        self.slider.setTracking(True)
        layout.addWidget(self.slider)
        self.position_label = QLabel(body)
        layout.addWidget(self.position_label)

        self.info_label = SelectableLabel(body)
        self.info_label.setWordWrap(True)
        layout.addWidget(self.info_label)

        self.warnings_label = SelectableLabel(body)
        self.warnings_label.setWordWrap(True)
        # A warning can hold a name the user gave, which is never markup.
        self.warnings_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.warnings_label)
        layout.addStretch(1)
        self.scroll_area = set_scrollable_body(self, body)
        # The texts wrap, so the panel leaves the width to the 3D view when it appears.
        self.scroll_area.prefers_minimum_width = True

        self.axis_combo.currentIndexChanged.connect(self._on_axis_changed)
        self.slider.valueChanged.connect(self._on_slider_changed)
        self.retranslate_ui()

    # -- state -------------------------------------------------------------------------

    @property
    def axis(self) -> int:
        """The slice axis (0 = x, 1 = y, 2 = z)."""
        return self.axis_combo.currentIndex()

    @property
    def index(self) -> int:
        """The voxel layer shown along :attr:`axis`, counted from 0."""
        return self.slider.value() - _FIRST_LAYER_NUMBER

    @property
    def result(self) -> ShownAnalysis | None:
        """The shown analysis, or ``None``."""
        return self._result

    def set_result(
        self,
        result: ShownAnalysis | None,
        import_warnings: Iterable[ImportWarning] = (),
        *,
        surface_turned: bool = False,
        other_size: OtherSize | None = None,
    ) -> None:
        """Show the controls for ``result`` (or clear them), starting at the middle layer.

        ``import_warnings`` are those of reading the model now. They tell whether the import turns
        triangles that it did not turn when an older version stored ``result``. ``surface_turned``
        says that this is why the surface is not the one of the stored grid
        (:func:`~mrfoundry.app.analysis_version_text.surface_turned_since_stored`). ``other_size``
        is given when ``result`` was calculated with the model in another size
        (:func:`~mrfoundry.app.analysis_version_text.analyzed_in_another_size`).
        """
        self._result = result
        self._import_warnings = tuple(import_warnings)
        self._surface_turned = surface_turned
        self._other_size = other_size
        self._reset_slider()
        self.retranslate_ui()

    @property
    def other_size(self) -> OtherSize | None:
        """The two sizes when the analysis shown was calculated with the model in another size."""
        return self._other_size

    def set_current_analysis(
        self, row: int | None, date: str = "", *, checked: bool = True
    ) -> bool:
        """Name the analysis to show instead of an older one; return whether it changed.

        ``row`` is its row in the list of the Project panel, counted from 1, and ``date`` the text
        in the column "Date" of that row. With ``None`` the notices about an older analysis ask for
        a new one. The Feeding zones panel takes its texts from :meth:`warning_message`, so it needs
        an update too when the analysis changed. ``checked`` says that the analysis has all checks
        of the voxel grid; the notice that a check is missing names no other.
        """
        current = None if row is None else (row, date)
        checked = checked and current is not None
        if (current, checked) == (self._current_analysis, self._current_is_checked):
            return False
        self._current_is_checked = checked
        self._current_analysis = current
        self.retranslate_ui()
        return True

    def update_result(self, result: ShownAnalysis) -> None:
        """Show the texts of ``result``, the same analysis with other notes; the slice stays."""
        self._result = result
        self.retranslate_ui()

    def set_slice_controls_visible(self, visible: bool) -> None:
        """Show or hide the slice axis and position controls (hidden without a 3D view)."""
        for widget in (self.axis_label, self.axis_combo, self.slider, self.position_label):
            widget.setVisible(visible)

    def _reset_slider(self) -> None:
        count = self._result.field.grid.shape[self.axis] if self._result is not None else 1
        self.slider.blockSignals(True)
        self.slider.setRange(_FIRST_LAYER_NUMBER, count - 1 + _FIRST_LAYER_NUMBER)
        self.slider.setValue(count // 2 + _FIRST_LAYER_NUMBER)
        self.slider.blockSignals(False)

    def _on_axis_changed(self, _index: int) -> None:
        self._reset_slider()
        self._update_position()
        self.slice_changed.emit(self.axis, self.index)

    def _on_slider_changed(self, _value: int) -> None:
        self._update_position()
        self.slice_changed.emit(self.axis, self.index)

    # -- texts -------------------------------------------------------------------------

    def number(self, text: str) -> str:
        """Return the number ``text`` with the decimal separator of the UI language."""
        return localize_number(text, self.decimal_point())

    def mm(self, length_m: float) -> str:
        """Return a length in meters as millimeters (no unit), as :func:`format_mm`."""
        return format_mm(length_m, decimal_point=self.decimal_point())

    def _above_mm(self, value_m: float, limit_m: float | None) -> tuple[str, str]:
        """A length above its limit and the limit, in millimeters; they never read the same."""
        if limit_m is None:
            return self.mm(value_m), "?"
        value, limit = outside_limit_texts(
            m_to_mm(value_m), m_to_mm(limit_m), side="above", value_spec=".4g", limit_spec=".4g"
        )
        return self.number(value), self.number(limit)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Distance field"))
        self.axis_label.setText(self.tr("&Slice axis:"))
        self.slider.setToolTip(self.tr("Move the slice through the voxel grid"))
        # No label names the slider (the line below it shows the layer), so it gets its own.
        self.slider.setAccessibleName(self.tr("Slice layer"))
        self._update_position()
        self.info_label.setText(self.info_text())
        self.warnings_label.setText(self.warnings_text())
        fit_width_to_body(self.scroll_area)

    def _update_position(self) -> None:
        self.position_label.setText(self.position_text())

    def position_text(self) -> str:
        """Return the text that describes the current slice."""
        if self._result is None:
            return ""
        field = self._result.field
        return self.tr("Layer {index} of {count}, {axis} = {position} mm").format(
            index=self.index + _FIRST_LAYER_NUMBER,
            count=field.grid.shape[self.axis],
            axis=AXIS_NAMES[self.axis],
            position=format_position_mm(
                slice_position_m(field, self.axis, self.index),
                field.grid.spacing_m[self.axis],
                decimal_point=self.decimal_point(),
            ),
        )

    def info_text(self) -> str:
        """Return the grid parameters and the field summary, one item per line."""
        if self._result is None:
            return self.tr("No distance field yet. Use Analyze to compute it.")
        analysis = self._result
        spacing_m, shape = analysis.spacing_m, analysis.shape
        lines = [
            self.tr("Voxel spacing: {x} × {y} × {z} mm").format(  # noqa: RUF001
                x=self.mm(spacing_m[0]),
                y=self.mm(spacing_m[1]),
                z=self.mm(spacing_m[2]),
            ),
            self.tr("Voxel grid: {nx} × {ny} × {nz} cells").format(  # noqa: RUF001
                nx=shape[0], ny=shape[1], nz=shape[2]
            ),
            self.tr("Voxels inside the solid: {count}").format(count=analysis.inside_count),
        ]
        if analysis.first_spacing_m is not None:
            lines.append(
                self.tr(
                    "Second, finer grid: hot spots were unclear on the first one, with voxels of "
                    "{spacing} mm"
                ).format(spacing=self.mm(analysis.first_spacing_m))
            )
        undetermined = wall_not_determined(
            analysis.thinnest_wall_m, analysis.thinnest_wall_source, analysis.warnings
        )
        if undetermined:
            lines.append(
                self.tr("Thinnest wall: not determined (separate bodies nearly touch)")
                if wall_hidden_by_near_bodies(analysis.warnings)
                else self.tr("Thinnest wall: not determined (part of the solid is not resolved)")
            )
        elif analysis.thinnest_wall_m is None:
            lines.append(self.tr("Thinnest wall: not found"))
        else:
            lines.append(self.wall_text(analysis))
        if analysis.voxels_across_thinnest_wall is not None and not undetermined:
            lines.append(
                self.tr("Voxels across the thinnest wall: {count} (at least {minimum})").format(
                    count=self.number(
                        voxels_across_wall_text(
                            analysis.voxels_across_thinnest_wall,
                            analysis.min_voxels_across_wall,
                            analysis.warnings,
                        )
                    ),
                    minimum=self.number(format_significant(analysis.min_voxels_across_wall)),
                )
            )
        lines.append(
            self.tr("Maximum distance: {distance} mm").format(
                distance=self.mm(analysis.max_distance_m)
            )
            if analysis.sampled_max_distance_m is None
            else self.tr(
                "Maximum distance: {distance} mm (at a voxel center: {sampled} mm)"
            ).format(
                distance=self.mm(analysis.max_distance_m),
                sampled=self.mm(analysis.sampled_max_distance_m),
            )
        )
        lines += self.flat_wall_texts(analysis)
        unturned = predates_triangle_repair(analysis.record)
        instead = self.current_analysis_text()
        size_notice = self.other_size_text()
        if size_notice:
            lines.append(size_notice)
        # One line asks for a new analysis: the one about the size, when there is one.
        asked = bool(instead or size_notice)
        notice = self._old_analysis_text(analysis.record, named=asked)
        if notice:
            lines.append(notice)
        newer_analysis = newer_analysis_version(analysis.record)
        if newer_analysis is not None:
            lines.append(self._newer_analysis_text(newer_analysis))
        lines.append(self.modulus_text(analysis))
        newer_modulus = newer_modulus_version(analysis.modulus)
        if newer_modulus is not None:
            lines.append(self._newer_modulus_text(newer_modulus))
        stored = outdated_modulus_version(analysis.modulus)
        if stored is not None:
            # The line about the triangles asks for the new analysis; no line asks for one when
            # another analysis is current.
            if unturned or asked:
                text = self.tr(
                    "Computed with an older modulus method (v{stored}, current v{current})."
                )
            else:
                text = self.tr(
                    "Computed with an older modulus method (v{stored}, current v{current}); "
                    "run the analysis again."
                )
            lines.append(text.format(stored=stored, current=current_modulus_version()))
        if instead and (size_notice or notice or stored is not None):
            lines.append(instead)
        if stored is None and not size_notice and lacks_grid_checks(analysis.record):
            lines.append(self._grid_checks_text())
        lines += self.volume_texts(analysis)
        lines.append(self.comparison_text(analysis))
        lines.append(
            self.tr("Computed in {seconds} s").format(
                seconds=self.number(format_seconds(analysis.elapsed_s))
            )
        )
        if analysis.record is None:
            lines.append(self.tr("Not saved: no project is open."))
        elif analysis.overwritten:
            lines.append(self.tr("Not stored in the project: run the analysis again to store it."))
        else:
            lines.append(self.tr("Stored in the project."))
        return "\n".join(lines)

    def current_analysis_text(self) -> str:
        """Return which analysis to show instead of an older one, or ``""`` without one."""
        if self._current_analysis is None:
            return ""
        row, date = self._current_analysis
        return self.tr(
            "The analysis in row {row} of the Project panel ({date}) is current: show that one "
            "instead."
        ).format(row=row, date=date)

    def other_size_text(self) -> str:
        """Return the notice about an analysis of the model in another size, or ``""``.

        It asks for a new analysis unless a current one is named or a newer program stored this one.
        """
        if self._result is None or self._other_size is None:
            return ""
        newer = newer_analysis_version(self._result.record) is not None
        return format_other_size(
            self._other_size,
            advise=self._current_analysis is None and not newer,
            decimal_point=self.decimal_point(),
        )

    def _names_current_analysis(self) -> bool:
        """Whether a notice about the older analysis shown names the current one."""
        if self._result is None or self._current_analysis is None:
            return False
        record = self._result.record
        return (
            self._has_old_field(record)
            or outdated_modulus_version(self._result.modulus) is not None
            or self._grid_checks_name_current(record)
        )

    def _grid_checks_name_current(self, record: AnalysisRecord | None) -> bool:
        return self._current_is_checked and lacks_grid_checks(record)

    def _grid_checks_text(self) -> str:
        """Return the notice that a check of the voxel grid is newer than the analysis shown."""
        if self._current_is_checked:
            text = self.tr(
                "Stored before a check of the voxel grid was added, so a warning can be missing; "
                "the missing check does not change the numbers."
            )
            return f"{text} {self.current_analysis_text()}"
        return self.tr(
            "Stored before a check of the voxel grid was added, so a warning can be missing; the "
            "missing check does not change the numbers. Run the analysis again."
        )

    @staticmethod
    def _has_old_field(record: AnalysisRecord | None) -> bool:
        return outdated_analysis_version(record) is not None or predates_triangle_repair(record)

    def _old_analysis_text(self, record: AnalysisRecord | None, *, named: bool) -> str:
        """Return the notice about an older distance analysis or grid, or ``""``.

        It asks for a new analysis unless a current one is ``named``.
        """
        stored = outdated_analysis_version(record)
        unturned = predates_triangle_repair(record)
        if stored is not None and unturned:
            text = (
                self.tr(
                    "Computed with an older distance analysis (v{stored}, current v{current}), "
                    "before the program turned triangles that face the wrong way at import; the "
                    "modulus, the hot spots and the necks can be wrong."
                )
                if named
                else self.tr(
                    "Computed with an older distance analysis (v{stored}, current v{current}), "
                    "before the program turned triangles that face the wrong way at import; the "
                    "modulus, the hot spots and the necks can be wrong. Run the analysis again."
                )
            )
        elif stored is not None:
            text = (
                self.tr("Computed with an older distance analysis (v{stored}, current v{current}).")
                if named
                else self.tr(
                    "Computed with an older distance analysis (v{stored}, current v{current}); "
                    "run the analysis again."
                )
            )
        elif unturned:
            return (
                self.tr(
                    "Stored before the program turned triangles that face the wrong way at import; "
                    "the modulus, the hot spots and the necks can be wrong."
                )
                if named
                else self.tr(
                    "Stored before the program turned triangles that face the wrong way at import; "
                    "the modulus, the hot spots and the necks can be wrong. Run the analysis again."
                )
            )
        else:
            return ""
        return text.format(stored=stored, current=ANALYSIS_VERSION)

    def _newer_analysis_text(self, stored: str) -> str:
        """Return the notice about a distance analysis of a newer version of the program.

        It does not ask for a new analysis: that would only add a result of an older method.
        """
        return self.tr(
            "Computed with a newer version of mrFOUNDRY (distance analysis v{stored}, this program "
            "v{current}). Update mrFOUNDRY."
        ).format(stored=stored, current=ANALYSIS_VERSION)

    def _newer_modulus_text(self, stored: str) -> str:
        """Return the notice about a modulus of a newer version of the program."""
        return self.tr(
            "Computed with a newer version of mrFOUNDRY (modulus method v{stored}, this program "
            "v{current}). Update mrFOUNDRY."
        ).format(stored=stored, current=current_modulus_version())

    def modulus_text(self, analysis: ShownAnalysis) -> str:
        """Return the solidification-modulus line: M = V/A of the whole casting."""
        if analysis.modulus is None:
            return self.tr("Solidification modulus: not computed (stored before it was added)")
        texts = modulus_texts(analysis.modulus, warnings=analysis.warnings)
        if texts.modulus_mm is None:
            return self.tr(
                "Solidification modulus: undefined (V = {volume} cm³, A = {area} cm²)"
            ).format(volume=self.number(texts.volume_cm3), area=self.number(texts.area_cm2))
        if texts.not_for_riser:
            return self.tr(
                "Solidification modulus: {modulus} mm (V = {volume} cm³, A = {area} cm²); not "
                "for a riser, see the warning"
            ).format(
                modulus=self.number(texts.modulus_mm),
                volume=self.number(texts.volume_cm3),
                area=self.number(texts.area_cm2),
            )
        return self.tr(
            "Solidification modulus: {modulus} mm (V = {volume} cm³, A = {area} cm²)"
        ).format(
            modulus=self.number(texts.modulus_mm),
            volume=self.number(texts.volume_cm3),
            area=self.number(texts.area_cm2),
        )

    def volume_texts(self, analysis: ShownAnalysis) -> list[str]:
        """Return how the volume of the modulus was taken and the error it can have, one per line.

        For an exact volume the interval of the modulus, where cooling surface is missing; for
        one counted in whole voxels its deviation, where there is a reference volume. Nothing
        without a modulus record or without a voxel in the casting.
        """
        if analysis.modulus is None or not has_volume(analysis.modulus):
            return []
        counted = volume_is_counted(analysis.modulus, analysis.warnings)
        texts = modulus_texts(analysis.modulus, counted=counted, warnings=analysis.warnings)
        if not counted:
            lines = [self.tr("Volume V: exact, from the part of every voxel that is metal")]
            if volume_is_sampled(analysis.warnings):
                lines = [
                    self.tr(
                        "Volume V: from the part of every voxel that is metal, estimated where "
                        "bodies overlap (see the warnings)"
                    )
                ]
            if texts.interval is not None:
                lines.append(
                    self.tr(
                        "The modulus lies between {low} mm and {high} mm: {share} % of the "
                        "casting surface has no voxel near it and is missing from A"
                    ).format(
                        low=self.number(texts.interval.low_mm),
                        high=self.number(texts.interval.high_mm),
                        share=self.number(texts.interval.missing_percent),
                    )
                )
            return lines
        lines = [self.tr("Volume V: counted in whole voxels")]
        # In another size the volume was compared with that of the model in that size.
        if texts.volume_deviation_percent is not None and self._other_size is None:
            lines.append(
                self.tr(
                    "Voxel volume vs model volume: {deviation} % (the modulus carries this error; "
                    "tolerance {limit} %)"
                ).format(
                    deviation=self.number(texts.volume_deviation_percent),
                    limit=self.number(DEVIATION_LIMIT_PERCENT),
                )
            )
        return lines

    def comparison_text(self, analysis: ShownAnalysis) -> str:
        """Return the shape-factor comparison r/k (ADR 0005, option 2), not the modulus."""
        values = {
            shape: self.number(value) for shape, _k, value in comparison_mm(analysis.max_distance_m)
        }
        return self.tr(
            "For comparison only, r/k with r = maximum distance: plate {plate} mm, "
            "cylinder {cylinder} mm, sphere {sphere} mm"
        ).format(plate=values["plate"], cylinder=values["cylinder"], sphere=values["sphere"])

    def wall_text(self, analysis: ShownAnalysis) -> str:
        """Return the thinnest-wall line: given, or estimated with its uncertainty."""
        assert analysis.thinnest_wall_m is not None
        if analysis.thinnest_wall_source == "given":
            return self.tr("Thinnest wall (given): {thickness} mm").format(
                thickness=self.mm(analysis.thinnest_wall_m)
            )
        uncertainty = analysis.thinnest_wall_uncertainty_m
        if uncertainty is not None and uncertainty > 0.0:
            try:
                value, plus_minus = format_with_uncertainty_mm(
                    analysis.thinnest_wall_m, uncertainty
                )
            except ValueError:
                # In practice too large for millimeters (the project accepts any finite
                # length; the uncertainty is positive here): the value alone below,
                # instead of an exception.
                pass
            else:
                return self.tr(
                    "Thinnest wall (estimate): {thickness} mm ± {uncertainty} mm"
                ).format(thickness=self.number(value), uncertainty=self.number(plus_minus))
        # No stated uncertainty (fewer than four voxels, with a warning), stored before the
        # uncertainty was recorded, or too large for millimeters: the value alone.
        return self.tr("Thinnest wall (estimate): {thickness} mm").format(
            thickness=self.mm(analysis.thinnest_wall_m)
        )

    def flat_wall_texts(self, analysis: ShownAnalysis) -> list[str]:
        """Return the lines about the flat walls on the grid, with the figures of ``mrf analyze``.

        They are information and not a warning: there is no limit for them. The share of the surface
        is in the same line as the error, because curved and oblique walls are not compared.
        Without figures one line says so. A panel that says nothing looks like a grid without an
        error, above all when a click on the analysis that just ran replaces its figures.
        """
        walls = analysis.flat_walls
        if analysis.flat_walls_failed:
            return [
                self.tr(
                    "Flat walls along the grid axes: the thickness error could not be calculated"
                )
            ]
        if walls is None:
            return [
                self.tr(
                    "Flat walls along the grid axes: thickness error not known (calculated only "
                    "during an analysis, not stored)"
                )
            ]
        if walls.share_percent is None:
            lines = [
                self.tr(
                    "Flat walls along the grid axes: none found, so no thickness error is stated"
                )
            ]
        elif walls.worst is None:
            lines = [
                self.tr(
                    "Flat walls along the grid axes: no thickness error on the grid; these walls "
                    "make up about {share} % of the surface"
                ).format(share=self.number(walls.share_percent))
            ]
        else:
            worst = walls.worst
            if worst.too_thin:
                text = self.tr(
                    "Flat walls along the grid axes: largest thickness error {error} %: the wall "
                    "from {axis} = {start} to {end} mm is too thin on the grid ({thickness} mm "
                    "thick, {grid} mm on the grid, voxels across it: {voxels}, area {area} cm²); "
                    "these walls make up about {share} % of the surface"
                )
            else:
                text = self.tr(
                    "Flat walls along the grid axes: largest thickness error {error} %: the wall "
                    "from {axis} = {start} to {end} mm is too thick on the grid ({thickness} mm "
                    "thick, {grid} mm on the grid, voxels across it: {voxels}, area {area} cm²); "
                    "these walls make up about {share} % of the surface"
                )
            lines = [
                text.format(
                    error=self.number(worst.error_percent),
                    grid=self.number(worst.grid_thickness_mm),
                    voxels=worst.voxels,
                    share=self.number(walls.share_percent),
                    **self._flat_wall_values(worst.wall),
                )
            ]
        better = walls.better
        if better is not None and better.error_percent is None:
            lines.append(
                self.tr(
                    "An explicit voxel spacing of {spacing} mm would leave no error on these "
                    "walls, with {factor} times as many voxels"
                ).format(
                    spacing=self.number(better.spacing_mm), factor=self.number(better.cell_factor)
                )
            )
        elif better is not None and better.error_percent is not None:
            lines.append(
                self.tr(
                    "An explicit voxel spacing of {spacing} mm would leave at most {error} % error "
                    "on these walls, with {factor} times as many voxels"
                ).format(
                    spacing=self.number(better.spacing_mm),
                    error=self.number(better.error_percent),
                    factor=self.number(better.cell_factor),
                )
            )
        if walls.largest_missing is not None:
            lines.append(
                self.tr(
                    "Flat walls missing on the grid: {count}, the one with the largest area from "
                    "{axis} = {start} to {end} mm ({thickness} mm thick, area {area} cm²)"
                ).format(count=walls.missing_count, **self._flat_wall_values(walls.largest_missing))
            )
        return lines

    def _flat_wall_values(self, wall: FlatWallText) -> dict[str, str]:
        return {
            "axis": wall.axis.upper(),  # as in the line about the slice
            "start": self.number(wall.start_mm),
            "end": self.number(wall.end_mm),
            "thickness": self.number(wall.thickness_mm),
            "area": self.number(wall.area_cm2),
        }

    def warnings_text(self) -> str:
        """Return the analysis warnings, or a note that there are none.

        Nothing is said when every warning is left out as needless next to the notice of
        :meth:`info_text`: the analysis did have warnings.
        """
        if self._result is None:
            return ""
        if not self._result.warnings:
            return self.tr("No warnings.")
        warnings = listed_warnings(
            self._result.warnings, self._result.record, self._import_warnings, self._other_size
        )
        if not warnings:
            return ""
        lines = [self.tr("Warnings:")]
        lines += [f"• {self.warning_message(warning)}" for warning in warnings]
        return "\n".join(lines)

    def _thin_section_advice(self) -> str:
        """Return the advice of the thin-section warning, with the voxel spacing it proposes."""
        if self._at_cell_limit():
            return self._no_finer_spacing_text()
        if self._result is None or self._result.denser_spacing_m is None:
            return self.tr("Give a finer voxel spacing or the thinnest wall thickness.")
        spacing_mm = m_to_mm(self._result.denser_spacing_m)
        spacing = self.number(
            _strip_zeros(_fixed_significant(spacing_mm, _PROPOSED_SPACING_SIGNIFICANT_DIGITS))
        )
        if self._result.denser_spacing_confirmed:
            return self.tr(
                "Give a voxel spacing of at most {spacing} mm or the thinnest wall thickness."
            ).format(spacing=spacing)
        return self.tr(
            "Give a voxel spacing of at most {spacing} mm (it may need a further refinement) or "
            "the thinnest wall thickness."
        ).format(spacing=spacing)

    def _counted_volume_text(self, reason: VolumeFallback) -> str:
        """The warning that the volume of the modulus is counted in whole voxels."""
        first = self.tr(
            "The volume of the solidification modulus is counted in whole voxels, so the modulus "
            "of a feeding zone can be several percent too large or too small."
        )
        if reason is VolumeFallback.OTHER_SOLID and self._surface_turned:
            # The notice about the old analysis says what to do.
            second = self.tr(
                "The triangles of the model were turned after the analysis was stored."
            )
            return f"{first} {second}"
        if reason is VolumeFallback.OTHER_SOLID and self._names_current_analysis():
            # The current analysis is of this model. The first warning about the hot spots names it,
            # except when only the modulus method is old, which does not concern them.
            second = self.tr("The surface mesh is not the one the voxel grid was made from.")
            record = None if self._result is None else self._result.record
            if self._has_old_field(record) or self._grid_checks_name_current(record):
                return f"{first} {second}"
            return f"{first} {second} {self.current_analysis_text()}"
        advice = {
            VolumeFallback.UNDETERMINED_CELLS: self.tr(
                "Overlapping bodies or voids of the model have surfaces in the same voxel, and how "
                "much metal it holds is not known. Join them into one in the CAD program."
            ),
            VolumeFallback.COUNT_OUT_OF_RANGE: self.tr(
                "A body of the model encloses part of the space twice or inside out. Join the "
                "bodies into one in the CAD program, or repair a body that crosses itself."
            ),
            VolumeFallback.OPEN_SURFACE: self.tr(
                "The surface of the model is not closed, or bodies that share edges cannot be "
                "told apart. Repair the model, or join the bodies into one in the CAD program."
            ),
            VolumeFallback.UNKNOWN_ORIENTATION: self.tr(
                "The triangles of the model are not consistently oriented. Repair the model."
            ),
            VolumeFallback.OTHER_SOLID: self.tr(
                "The surface mesh is not the one the voxel grid was made from. Run the analysis "
                "again on this model."
            ),
        }
        return f"{first} {advice[reason]}"

    def _body_gap_text(self, message: str, diagonal: str) -> str:
        """The text that the field is not measured to the surface, with the voxel diagonal."""
        if message.startswith(_OLD_BODY_GAP_START):
            # Before the warning about near bodies this one was given for a gap between them too.
            finer = (
                self._no_finer_spacing_text()
                if self._at_cell_limit()
                else self.tr("A finer voxel spacing may help with a gap, but not with a notch.")
            )
            return self.tr(
                "Separate bodies of the model lie less than one voxel diagonal ({diagonal} mm) "
                "apart, or touch or overlap and meet in a sharp notch, so the distance field of "
                "the whole casting is measured to voxel centers "
                "outside it and not to its surface: distances can be too large by up to about "
                "one voxel diagonal, and by more next to gaps, holes, voids and notches that the "
                "grid does not resolve. {finer} Merge the bodies in CAD if they form one casting."
            ).format(diagonal=diagonal, finer=finer)
        return self.tr(
            "Bodies of the model that touch or overlap meet in a sharp notch or leave slits "
            "between them, narrower than one voxel diagonal ({diagonal} mm), so the distance field "
            "of the whole casting is measured to voxel centers outside it and not to its surface: "
            "distances can be too large by up to about one voxel diagonal, and by more next to "
            "gaps, holes, voids and notches that the grid does not resolve. Merge the bodies in "
            "CAD if they form one casting."
        ).format(diagonal=diagonal)

    def _near_bodies_text(self, message: str, count: int) -> str:
        """The text about bodies that nearly touch; ``message`` lists the pairs."""
        parts = [
            self.tr(
                "Separate bodies of the casting model nearly touch but have a gap between them "
                "(pairs of bodies: {count})."
            ).format(count=count)
        ]
        read = read_near_bodies_message(message)
        if read is not None:
            parts.extend(self._near_bodies_details(read, count))
        parts.append(
            self.tr(
                "If bodies belong together, such as a riser and its casting, close the gap and "
                "merge them in CAD."
            )
        )
        if read is None or read.joined:
            parts.append(self._gap_spacing_advice(message))
        elif read.diagonal_mm is not None:
            parts.append(self._diagonal_spacing_advice(message))
        return " ".join(parts)

    def _gap_spacing_advice(self, message: str) -> str:
        """What a voxel spacing can do about gaps that are meant; ``message`` lists the pairs."""
        if self._result is not None and gap_spacing_exceeds_cell_limit(
            message, self._result.field.grid
        ):
            return self.tr(
                "If the gap is meant, no voxel spacing within the cell limit is sure to keep the "
                "bodies apart: close the gap, or accept that the grid joins the bodies."
            )
        if self._at_cell_limit():
            return self._no_finer_spacing_text()
        return self.tr(
            "If the gaps are meant, give a voxel spacing smaller than the narrowest one: "
            "the grid then keeps the bodies apart."
        )

    def _diagonal_spacing_advice(self, message: str) -> str:
        """What a voxel spacing can do about the distances when the grid joins no bodies.

        The grid keeps the bodies apart already, so only the voxel diagonal matters (issue #3252).
        """
        spacing_mm = diagonal_spacing_mm(message)
        if spacing_mm is None or (
            self._result is not None
            and diagonal_spacing_exceeds_cell_limit(message, self._result.field.grid)
        ):
            return self.tr(
                "If the gap is meant, no voxel spacing within the cell limit is sure to make the "
                "voxel diagonal smaller than the gap: close the gap, or accept that the distances "
                "can be too large."
            )
        if self._at_cell_limit():
            return self._no_finer_spacing_text()
        return self.tr(
            "If the gaps are meant, give a voxel spacing of at most {spacing} mm: the voxel "
            "diagonal is then smaller than the narrowest gap, and the gaps no longer make the "
            "distances too large."
        ).format(spacing=self.number(spacing_mm))

    def _near_bodies_details(self, read: NearBodiesText, count: int) -> list[str]:
        """The pairs, and what follows from those joined and those kept apart."""
        joined = self.tr("{gap} mm at ({place}) mm: bodies joined by the grid")
        through = self.tr("{gap} mm at ({place}) mm: bodies joined through another body")
        apart = self.tr("{gap} mm at ({place}) mm: bodies kept apart")
        pairs = " | ".join(
            (through if pair.through_another else joined if pair.joined else apart).format(
                gap=self.number(pair.gap_mm),
                place="; ".join(self.number(x) for x in pair.place_mm),
            )
            for pair in read.listed
        )
        if count > len(read.listed):
            parts = [self.tr("The narrowest gaps: {pairs}.").format(pairs=pairs)]
        else:
            parts = [self.tr("The gaps: {pairs}.").format(pairs=pairs)]
        if read.joined:
            parts.append(
                self.tr(
                    "Bodies joined by the grid count as one casting: a neck or a feeding route "
                    "between them can run through the mold, and it can be impossible to determine "
                    "the thinnest wall."
                )
            )
        if read.kept_apart:
            parts.append(self.tr("Bodies kept apart do not feed each other."))
        if read.contact_mm is not None:
            parts.append(
                self.tr(
                    "Where a gap is at most {width} mm wide, the error of the facets of this "
                    "model, the modulus takes it for contact: its surface does not count as "
                    "cooling surface, but no metal flows across it."
                ).format(width=self.number(read.contact_mm))
            )
        if read.diagonal_mm is not None:
            parts.append(
                self.tr(
                    "Where two bodies face each other across less than one voxel diagonal "
                    "({diagonal} mm), the distances in the whole casting can be too large by up to "
                    "about that, and by more next to the gap."
                ).format(diagonal=self.number(read.diagonal_mm))
            )
        return parts

    def _section_resolved(self, warning: AnalysisWarning) -> bool:
        """Whether the grid has enough voxels across the section of a hidden-section warning.

        Messages stored by earlier versions do not say it, so the shown analysis is asked too. That
        is right for a warning about the grid at h/2 as well: a section with too few voxels there
        has too few at h.
        """
        if warning.message.endswith(SECTION_RESOLVED):
            return True
        if self._result is None or warning.value is None:
            return False
        needed_m = self._result.min_voxels_across_wall * self._result.field.grid.max_spacing_m
        return warning.value >= needed_m * (1.0 - DISTANCE_FIELD_RTOL)

    def _section_share_text(self, message: str) -> str:
        """How much of the surface a thinner section concerns, with a leading space.

        The warning has no field for it, so it is read from the English message. Empty where
        the message does not say it, as in projects stored by an older version.
        """
        found = _SECTION_SHARE.search(message)
        if found is None:
            return ""
        thickness = float(found["thickness"])
        thickness_m = mm_to_m(thickness) if found["unit"] == "mm" else thickness
        return " " + self.tr(
            "{share} % of the surface lies on sections thinner than {thickness} mm; at most "
            "{limit} % is tolerated."
        ).format(
            share=self.number(found["share"]),
            thickness=self.mm(thickness_m),
            limit=self.number(found["limit"]),
        )

    def _old_field_text(self, warning: AnalysisWarning) -> str:
        """What can be wrong with an older analysis, without asking for a new one."""
        if warning.value is None or warning.valid_min is None:
            return self.tr(
                "The analysis was stored before mrFOUNDRY turned triangles that face the wrong way "
                "at import, and the model has such triangles: the modulus, the hot spots, the "
                "feeding zones and their moduli, the necks, the feeding routes and the padding "
                "advice can be wrong."
            )
        text = (
            self.tr(
                "The distance field was stored by an older distance analysis (v{stored}, current "
                "v{current}): the radii of the hot spots, the shape factors, the feeding zones "
                "and their moduli, the necks, the feeding routes and the padding advice taken from "
                "it can be wrong."
            )
            if warning.quantity == OLD_DISTANCE_ANALYSIS_QUANTITY
            else self.tr(
                "The distance field was stored by an older distance analysis (v{stored}, current "
                "v{current}), before mrFOUNDRY turned triangles that face the wrong way at import, "
                "and the model has such triangles: the modulus, the radii of the hot spots, the "
                "shape factors, the feeding zones and their moduli, the necks, the feeding routes "
                "and the padding advice can be wrong."
            )
        )
        return text.format(stored=f"{warning.value:.0f}", current=f"{warning.valid_min:.0f}")

    def warning_message(self, warning: AnalysisWarning, *, cause_known: bool = False) -> str:
        """Return a translated message for a known warning, or its English message.

        When the cell limit set the grid, no text advises a finer voxel spacing: it is not possible.
        With ``cause_known`` the caller names the cause of a changed feeding route itself, so the
        text does not guess at one.
        """
        if (
            cause_known
            and warning.quantity == FEEDING_DEFICIT_CHANGE_QUANTITY
            and warning.value is not None
        ):
            return self.tr(
                "When the voxel spacing is halved, the largest deficit on the feeding route of a "
                "zone changes by {change} mm, more than the grid error allows. Plan for at least "
                "the larger deficit, or check on a finer grid."
            ).format(change=self.mm(warning.value))
        text = self._warning_text(warning)
        if warning.quantity in _FINER_SPACING_QUANTITIES and self._at_cell_limit():
            kept, _, _ = text.rpartition(". ")
            if not kept:
                return f"{text} {self._no_finer_spacing_text()}"
            if warning.quantity == UNRESOLVED_SURFACE_QUANTITY:
                kept += ". " + self.tr("Walls thinner than a voxel can be missing")
            if warning.quantity == VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY and (
                self._result is None or self._result.thinnest_wall_source == "given"
            ):
                kept += ". " + self.tr("A given thinnest wall must not be thicker than the model")
            return f"{kept}. {self._no_finer_spacing_text()}"
        return text

    def _at_cell_limit(self) -> bool:
        """Whether the cell limit set the voxel spacing of the shown analysis."""
        return self._result is not None and any(
            warning.quantity == CELL_LIMIT_QUANTITY for warning in self._result.warnings
        )

    def _no_finer_spacing_text(self) -> str:
        return self.tr("The cell limit does not allow a finer voxel spacing.")

    def _warning_text(self, warning: AnalysisWarning) -> str:
        """The message of :meth:`warning_message`, whatever set the voxel spacing."""
        if warning.quantity == _IMPORT_QUANTITY and self.import_warning_text is not None:
            return self.import_warning_text(warning.code) or warning.message
        if warning.quantity == OTHER_SIZE_QUANTITY and self._other_size is not None:
            return " ".join(filter(None, (self.other_size_text(), self.current_analysis_text())))
        if warning.quantity == GRID_CHECKS_QUANTITY:
            return self._grid_checks_text()
        if warning.quantity == NEWER_DISTANCE_ANALYSIS_QUANTITY and self._result is not None:
            # The warning has no value (see the constant), so the version comes from the record.
            newer = newer_analysis_version(self._result.record)
            if newer is not None:
                return self.tr(
                    "The distance field was stored by a newer version of mrFOUNDRY (distance "
                    "analysis v{stored}, this program v{current}): the radii of the hot spots, the "
                    "shape factors, the feeding zones, the necks, the feeding routes and the "
                    "padding advice that this program takes from it can be wrong. Update mrFOUNDRY."
                ).format(stored=newer, current=ANALYSIS_VERSION)
        if warning.quantity in (OLD_DISTANCE_ANALYSIS_QUANTITY, UNTURNED_TRIANGLES_QUANTITY):
            instead = self.current_analysis_text()
            if instead:
                return f"{self._old_field_text(warning)} {instead}"
        if (
            warning.quantity == OLD_DISTANCE_ANALYSIS_QUANTITY
            and warning.value is not None
            and warning.valid_min is not None
        ):
            return self.tr(
                "The distance field was stored by an older distance analysis (v{stored}, current "
                "v{current}): the radii of the hot spots, the shape factors, the feeding zones "
                "and their moduli, the necks, the feeding routes and the padding advice taken from "
                "it can be wrong. Run the analysis again."
            ).format(stored=f"{warning.value:.0f}", current=f"{warning.valid_min:.0f}")
        if (
            warning.quantity == UNTURNED_TRIANGLES_QUANTITY
            and warning.value is not None
            and warning.valid_min is not None
        ):
            return self.tr(
                "The distance field was stored by an older distance analysis (v{stored}, current "
                "v{current}), before mrFOUNDRY turned triangles that face the wrong way at import, "
                "and the model has such triangles: the modulus, the radii of the hot spots, the "
                "shape factors, the feeding zones and their moduli, the necks, the feeding routes "
                "and the padding advice can be wrong. Run the analysis again."
            ).format(stored=f"{warning.value:.0f}", current=f"{warning.valid_min:.0f}")
        if warning.quantity == UNTURNED_TRIANGLES_QUANTITY:
            return self.tr(
                "The analysis was stored before mrFOUNDRY turned triangles that face the wrong way "
                "at import, and the model has such triangles: the modulus, the hot spots, the "
                "feeding zones and their moduli, the necks, the feeding routes and the padding "
                "advice can be wrong. Run the analysis again."
            )
        if warning.quantity == VOXELS_ACROSS_WALL_QUANTITY and warning.value is not None:
            minimum = warning.valid_min
            return self.tr(
                "Only {count} voxels across the thinnest wall (at least {minimum} are "
                "needed); the distance field may be inaccurate. Give a finer voxel spacing."
            ).format(
                count=self.number(voxel_count_below(warning.value, minimum)),
                minimum=self.number(format_significant(minimum)) if minimum is not None else "?",
            )
        if warning.quantity == VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY and warning.value is not None:
            minimum = warning.valid_min
            return self.tr(
                "Only {count} voxels across the smallest dimension of the model (at least "
                "{minimum} are needed); the distance field is unreliable. Give a thinnest "
                "wall no thicker than the model, or a finer voxel spacing."
            ).format(
                count=self.number(voxel_count_below(warning.value, minimum)),
                minimum=self.number(format_significant(minimum)) if minimum is not None else "?",
            )
        if warning.quantity == GIVEN_WALL_ABOVE_EXTENT_QUANTITY and warning.value is not None:
            extent = warning.valid_max
            if extent is None:
                wall_text, extent_text = self.mm(warning.value), "?"
            else:
                wall_text, extent_text = (
                    self.number(text) for text in _wall_above_extent_mm(warning.value, extent)
                )
            return self.tr(
                "The given thinnest wall of {wall} mm is thicker than the model ({extent} mm "
                "at its smallest dimension), so it cannot be its thinnest wall. Give the "
                "thinnest wall of the model itself."
            ).format(wall=wall_text, extent=extent_text)
        if warning.quantity == INSCRIBED_RADIUS_ERROR_QUANTITY and warning.value is not None:
            share = self.number(format_significant(warning.value, 2))
            if self._result is None:
                return self.tr(
                    "The maximum distance can be too small by up to {share} of a voxel edge."
                ).format(share=share)
            # The share is one of the longest voxel edge.
            error_mm = warning.value * max(self._result.spacing_m) * 1e3
            return self.tr(
                "The maximum distance can be too small by up to {error} mm ({share} of a voxel "
                "edge)."
            ).format(error=self.number(format_significant(error_mm, 2)), share=share)
        if warning.quantity == CELL_LIMIT_QUANTITY and warning.value is not None:
            return self.tr("The cell limit forces a coarser voxel spacing of {spacing} mm.").format(
                spacing=self.mm(warning.value)
            )
        if warning.quantity == _INSIDE_CELLS_QUANTITY:
            return self.tr("No voxel center lies inside the solid; the spacing is too coarse.")
        if warning.quantity == WALL_ESTIMATE_QUANTITY and self._at_cell_limit():
            return self.tr(
                "The thinnest-wall estimate is unreliable: the cell limit stopped the refinement "
                "of the voxel grid. Give the thinnest wall thickness explicitly."
            )
        if warning.quantity == WALL_ESTIMATE_QUANTITY:
            return self.tr(
                "The thinnest-wall estimate is unreliable: it did not settle when the voxel "
                "grid was refined. Give the thinnest wall thickness or the voxel spacing "
                "explicitly."
            )
        if (
            warning.quantity == SURFACE_ORIENTATION_QUANTITY
            and self._result is not None
            and self._result.thinnest_wall_source != "given"
        ):
            # A given thinnest wall leaves the thin-section check out on any model.
            return self.tr(
                "The voxel volume was not checked against the model: the triangles of the surface "
                "mesh are not consistently oriented, so the volume of the model is not known. "
                "Where bodies overlap, the voxel grid is empty, whatever its spacing. Thin "
                "sections were not checked either, so thin parts can be missing from the grid and "
                "an estimated thinnest wall can be too large. Repair the orientation in CAD."
            )
        if warning.quantity == SURFACE_ORIENTATION_QUANTITY:
            return self.tr(
                "The voxel volume was not checked against the model: the triangles of the surface "
                "mesh are not consistently oriented, so the volume of the model is not known. "
                "Where bodies overlap, the voxel grid is empty, whatever its spacing. Repair the "
                "orientation in CAD."
            )
        if warning.quantity == VOLUME_DEVIATION_QUANTITY and warning.value is not None:
            return self.tr(
                "Part of the solid is not resolved by the voxel grid: the voxel volume differs "
                "from the volume of the model by {deviation} %, so walls thinner than a voxel "
                "may be missing. Give a finer voxel spacing or the thinnest wall thickness."
            ).format(deviation=self.number(f"{100.0 * warning.value:+.1f}"))
        if (
            warning.quantity == UNRESOLVED_SURFACE_QUANTITY
            and warning.value is not None
            and self._result is not None
            and turned_since_stored(self._result.record, self._import_warnings)
        ):
            # The warning about the triangles, which the text below refers to, is left out.
            if self._current_analysis is not None:
                return self.tr(
                    "Part of the solid is not resolved by the voxel grid: {share} % of its surface "
                    "has no voxel inside the solid nearby. The triangles that faced the wrong way "
                    "can be the cause. If the current analysis gives this warning too, give a "
                    "finer voxel spacing or the thinnest wall thickness."
                ).format(share=self.number(f"{100.0 * warning.value:.1f}"))
            return self.tr(
                "Part of the solid is not resolved by the voxel grid: {share} % of its surface "
                "has no voxel inside the solid nearby. The triangles that faced the wrong way can "
                "be the cause, so run the analysis again first. If the new analysis gives this "
                "warning too, give a finer voxel spacing or the thinnest wall thickness."
            ).format(share=self.number(f"{100.0 * warning.value:.1f}"))
        if warning.quantity == UNRESOLVED_SURFACE_QUANTITY and warning.value is not None:
            return self.tr(
                "Part of the solid is not resolved by the voxel grid: {share} % of its surface "
                "has no voxel inside the solid nearby. If another warning says that the triangles "
                "are not consistently oriented, repair that first: a finer voxel spacing does not "
                "fill the overlap of bodies. Otherwise walls thinner than a voxel are missing: "
                "give a finer voxel spacing or the thinnest wall thickness."
            ).format(share=self.number(f"{100.0 * warning.value:.1f}"))
        if warning.quantity == UNRESOLVED_GAP_QUANTITY and warning.value is not None:
            return self.tr(
                "Part of the solid is not resolved by the voxel grid: {share} % of its surface "
                "has no voxel outside the solid nearby, so gaps narrower than a voxel are "
                "closed and the metal on both sides counts as one. Bodies that touch on a curved "
                "face can leave such gaps between them: merge them in CAD. If the gaps are real, "
                "give a finer voxel spacing."
            ).format(share=self.number(f"{100.0 * warning.value:.1f}"))
        if warning.quantity == BODY_GAP_QUANTITY and warning.valid_min is not None:
            return self._body_gap_text(warning.message, self.mm(warning.valid_min))
        if (
            warning.quantity in (NEAR_BODIES_QUANTITY, JOINED_BODIES_QUANTITY)
            and warning.value is not None
        ):
            return self._near_bodies_text(warning.message, round(warning.value))
        if warning.quantity == FINER_GRID_MEMORY_QUANTITY:
            return self.tr(
                "There was not enough memory for the finer grid that unclear hot spots may need, "
                "so the hot spots of this analysis can be incomplete. Close other programs and run "
                "the analysis again."
            )
        if warning.quantity == DISTANCE_REFERENCE_QUANTITY:
            return self.tr(
                "The distance fields at h and h/2 are not measured the same way: separate bodies "
                "lie less than one voxel diagonal apart on one of the two grids only, so part of "
                "the difference between the grids comes from that and not from the voxel size. "
                "Use a voxel spacing at which neither grid warns that the distances can be too "
                "large."
            )
        if warning.quantity == VOLUME_COUNTED_QUANTITY:
            return self.tr(
                "The volume at h and h/2 is counted in whole voxels, so its error depends on where "
                "the faces lie between the voxels and need not decrease."
            )
        if warning.quantity == THIN_SECTION_QUANTITY and warning.value is not None:
            text = self.tr(
                "{share} % of the surface lies on sections with fewer voxels across them than "
                "required, so the distance field there and the thinnest-wall estimate are "
                "unreliable."
            ).format(share=self.number(f"{100.0 * warning.value:.1f}"))
            return f"{text} {self._thin_section_advice()}"
        if warning.quantity == HIDDEN_SECTION_QUANTITY and warning.value is not None:
            # On a grid that resolves the section, its thickness could only make the grid coarser.
            resolved = self.tr(
                "A section of about {thickness} mm next to a thicker one is not counted as a "
                "wall, so the thinnest-wall estimate may be too large. The voxels are small "
                "enough for that section, so the grid needs no change for it."
            )
            unresolved = self.tr(
                "A section of about {thickness} mm next to a thicker one is not counted as a "
                "wall, so the thinnest-wall estimate may be too large. If that section "
                "matters, give the thinnest wall thickness explicitly."
            )
            text = resolved if self._section_resolved(warning) else unresolved
            text = text.format(thickness=self.mm(warning.value))
            return text + self._section_share_text(warning.message)
        if warning.quantity == NARROW_PLACE_QUANTITY and warning.value is not None:
            place = read_narrow_place_message(warning.message)
            resolved = self.tr(
                "The metal is only about {thickness} mm thick at ({place}) mm, a narrow place "
                "found on the surface of the model and not on the voxel grid, so the "
                "thinnest-wall estimate is too large there. The voxels are small enough for that "
                "place, so nothing has to be done for the grid."
            )
            unresolved = self.tr(
                "The metal is only about {thickness} mm thick at ({place}) mm, a narrow place "
                "found on the surface of the model and not on the voxel grid, so the "
                "thinnest-wall estimate is too large there. If that place matters, give its "
                "thickness as the thinnest wall."
            )
            text = resolved if warning.message.endswith(PLACE_RESOLVED) else unresolved
            return text.format(
                thickness=self.mm(warning.value),
                place="?" if place is None else "; ".join(self.number(x) for x in place),
            )
        if warning.quantity == MODULUS_VOLUME_DEVIATION_QUANTITY and warning.value is not None:
            limit = warning.valid_max
            return self.tr(
                "The solidification modulus is unreliable: the voxel volume differs from the "
                "volume of the model by {deviation} % (at most {limit} % allowed), and the "
                "modulus carries this error. Give a finer voxel spacing."
            ).format(
                deviation=self.number(deviation_percent(warning.value, limit)),
                limit=self.number(format_significant(100.0 * limit)) if limit is not None else "?",
            )
        if warning.quantity == ZONE_REFERENCE_VOLUME_QUANTITY:
            return self.tr(
                "The moduli of the feeding zones cannot be checked: the surface mesh is open or "
                "inverted, so it gives no reference volume for the voxel volume of the zones. "
                "Repair the model."
            )
        if warning.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY:
            # Only the overlap gives a (not positive) reference volume; inconsistently oriented
            # triangles give none. "Parts" are separate bodies, or parts of one body that runs
            # through itself: the warning does not tell which.
            if warning.value is None:
                return self.tr(
                    "The solidification modulus cannot be checked: the triangles of the surface "
                    "mesh are not consistently oriented, so the volume of the model is not known "
                    "and the voxel volume has no reference volume. Repair the model."
                )
            text = self.tr(
                "The solidification modulus cannot be checked: parts of the model overlap, "
                "and the voxel grid counts more overlap than the parts have volume, so the voxel "
                "volume has no reference volume."
            )
            advice = (
                self.tr("Repair the model.")
                if self._at_cell_limit()
                else self.tr("Repair the model or give a finer voxel spacing.")
            )
            return f"{text} {advice}"
        if warning.quantity == MODULUS_UNATTRIBUTED_SURFACE_QUANTITY and warning.value is not None:
            return self.tr(
                "The solidification modulus may be too large: up to {share} % of its cooling "
                "surface has no voxel of the casting nearby and is not counted, so the modulus "
                "can be up to {share} % lower. Give a finer voxel spacing."
            ).format(share=self.number(f"{100.0 * warning.value:.1f}"))
        if warning.quantity == MODULUS_VOLUME_SAMPLED_QUANTITY and warning.value is not None:
            return self.tr(
                "The solidification modulus is typically right within {share} %, not exact: bodies "
                "of the model overlap, and the volume where their surfaces meet is estimated. Join "
                "the bodies into one in the CAD program for the exact volume."
            ).format(share=self.number(f"{100.0 * warning.value:.1f}"))
        if (
            warning.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY
            and warning.value
            and warning.valid_max is not None
        ):
            return self.tr(
                "Size a riser from {without} mm or more, not from the solidification modulus "
                "V/A = {modulus} mm: more than {limit} % of the cooling surface is on walls that "
                "the voxel grid does not resolve, and a thick part beside them freezes later than "
                "V/A says. Beside many such walls the first value can be less than half of the "
                "right one. Give a finer voxel spacing, or none: the program then chooses it from "
                "the thinnest wall."
            ).format(
                without=self.mm(warning.value),
                modulus=self.mm(warning.valid_max),
                limit=self.number(format_significant(100.0 * UNRESOLVED_SURFACE_TOLERANCE)),
            )
        if (
            warning.quantity == MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY
            and warning.value is not None
        ):
            return self.tr(
                "The moduli V/A of many feeding zones are too small for a riser: more than {limit} "
                "% of the cooling surface is on walls that the voxel grid does not resolve, and a "
                "thick part beside them freezes later than V/A says. Size each riser from the "
                "modulus that the text for its zone names, or more; it is up to {percent} % higher "
                "than V/A. Beside many such walls it can be less than half of the right one. The "
                "last column of the zone table shows the text for each zone when you point at it. "
                "Give a finer voxel spacing, or none: the program then chooses it from the "
                "thinnest wall."
            ).format(
                limit=self.number(format_significant(100.0 * UNRESOLVED_SURFACE_TOLERANCE)),
                percent=self.number(f"{warning.value * 100.0:.0f}"),
            )
        if warning.quantity == MODULUS_FOR_RISER_UNKNOWN_QUANTITY and warning.value is not None:
            return self.tr(
                "Size no riser on this voxel grid, also not from the solidification modulus: "
                "{share} % of the metal has no voxel (at most {limit} % allowed), so the grid "
                "cannot tell the modulus of the thick part. Give a finer voxel spacing, or "
                "none: the program then chooses it from the thinnest wall."
            ).format(
                share=self.number(f"{100.0 * warning.value:.1f}"),
                limit=self.number(format_significant(100.0 * VOLUME_DEVIATION_RTOL)),
            )
        if warning.quantity in (
            MODULUS_UNRESOLVED_WALLS_QUANTITY,
            MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
        ):
            return self.tr(
                "Size no riser from the solidification modulus: more than {limit} % of the cooling "
                "surface is on walls that the voxel grid does not resolve, and a thick part beside "
                "them freezes later than V/A says. The feeding zones give a modulus for each "
                "riser where the grid allows it. Give a finer voxel spacing."
            ).format(limit=self.number(format_significant(100.0 * UNRESOLVED_SURFACE_TOLERANCE)))
        if (
            warning.quantity == MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY
            and warning.value is not None
        ):
            return self.tr(
                "Up to {share} % of the cooling surface of the solidification modulus has no "
                "voxel of the casting nearby and is not counted, because it has no metal on "
                "either side, whatever the voxel spacing: a part of the model is turned inside "
                "out, voids overlap, or a void reaches the outside of its body. The modulus is "
                "wrong where a part is turned inside out. Repair such a part in CAD."
            ).format(share=self.number(f"{100.0 * warning.value:.1f}"))
        if (
            warning.quantity == MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY
            and warning.value is not None
        ):
            return self.tr(
                "The solidification modulus is unreliable: up to {share} % of its cooling surface "
                "has no voxel of the casting nearby and is not counted. The triangles of the "
                "model are not consistently oriented, so the voxel grid is empty where bodies "
                "overlap, whatever its spacing, and the modulus can be too large or too small. "
                "Repair the orientation in CAD."
            ).format(share=self.number(f"{100.0 * warning.value:.1f}"))
        if warning.quantity == MODULUS_CLOSED_GAPS_QUANTITY and warning.value:
            given_m = warning.valid_max
            share = "?"
            if given_m is not None:
                share = self.number(f"{100.0 * (1.0 - given_m / warning.value):.1f}")
            return self.tr(
                "{share} % of the cooling area lies in gaps narrower than a voxel between bodies "
                "that the voxel grid joins. If the gaps are real, the solidification modulus of "
                "{modulus} mm holds. If the bodies touch there, it is too small: without that area "
                "it is {joined} mm, where wider parts of the gaps still count. Join the bodies "
                "into one in the CAD program, or draw one of them so that it reaches into the "
                "other, without a hole for it. A finer voxel spacing does not correct this."
            ).format(
                share=share,
                modulus=self.mm(given_m) if given_m is not None else "?",
                joined=self.mm(warning.value),
            )
        if warning.quantity == OLDER_CLOSED_GAPS_QUANTITY:
            instead = self.current_analysis_text()
            if instead:
                text = self.tr(
                    "An older modulus method warned of cooling area in closed gaps between bodies "
                    "of this model. Gaps no wider than the error of its facets count as contact "
                    "now. The current analysis tells whether wider ones are left: if the bodies "
                    "touch there, the solidification modulus is too small."
                )
                return f"{text} {instead}"
            return self.tr(
                "An older modulus method warned of cooling area in closed gaps between bodies "
                "of this model. Gaps no wider than the error of its facets count as contact "
                "now. Run the analysis again to see whether wider ones are left: if the bodies "
                "touch there, the solidification modulus is too small."
            )
        if warning.quantity == MODULUS_CONTACT_GAPS_QUANTITY and warning.value:
            given_m = warning.valid_min
            if not given_m:
                return self.tr(
                    "All of the surface here lies in gaps between bodies that are no wider than "
                    "the error of the facets of this model. They count as contact, so there is no "
                    "cooling area and no modulus. If the gaps are real, the solidification modulus "
                    "is {with_gaps} mm. Join bodies that touch into one in the CAD program."
                ).format(with_gaps=self.mm(warning.value))
            share = self.number(f"{100.0 * (1.0 - warning.value / given_m):.1f}")
            return self.tr(
                "{share} % of the surface lies in gaps between bodies that are no "
                "wider than the error of the facets of this model. They count as contact, so this "
                "surface is not in the cooling area. If the gaps are real, the solidification "
                "modulus of {modulus} mm is too large: with that surface it is {with_gaps} mm. "
                "Join bodies that touch into one in the CAD program."
            ).format(
                share=share,
                modulus=self.mm(given_m),
                with_gaps=self.mm(warning.value),
            )
        if warning.quantity == MODULUS_CONTACT_GAPS_ZONES_QUANTITY and warning.value is not None:
            if warning.value >= 1.0:
                return self.tr(
                    "All of the surface of many feeding zones lies in gaps between bodies that "
                    "are no wider than the error of the facets of this model. They count as "
                    "contact, so these zones have no cooling area and no modulus. Join bodies "
                    "that touch into one in the CAD program. The last column of the zone table "
                    "shows the text for each zone when you point at it."
                )
            return self.tr(
                "Surface of many feeding zones lies in gaps between bodies that are no wider "
                "than the error of the facets of this model. They count as contact, so this "
                "surface is not in the cooling area. If the gaps are real, the moduli of "
                "these zones are too large: with that surface each is lower by its share, by "
                "up to {share} %. A zone without other surface has no modulus. Join bodies "
                "that touch into one in the CAD program. The last column of the zone table "
                "shows the text for each zone when you point at it."
            ).format(share=self.number(f"{warning.value * 100.0:.1f}"))
        counted = volume_count_reason((warning,))
        if counted is not None:
            return self._counted_volume_text(counted)
        if warning.quantity == SURFACE_BORDER_WIDTH_QUANTITY and warning.value is not None:
            width, _ = outside_limit_texts(warning.value, 1.0, side="above", value_spec=".3g")
            return self.tr(
                "The surface of the casting is large for this voxel spacing: the borders "
                "between the parts of the surface are resolved to {width} voxel edges instead "
                "of 1, so the cooling area and the modulus of a small feeding zone can be wrong. "
                "A finer voxel spacing does not help."
            ).format(width=self.number(width))
        if warning.quantity == PROFILE_MATERIALS_QUANTITY:
            return self.tr(
                "The materials come from a foundry profile that is a draft: its values are not "
                "reviewed and released."
            )
        if warning.quantity == SYMMETRY_PLANE_QUANTITY:
            return self.tr(
                "The symmetry plane of the solidification simulation lies in the mold, not in the "
                "metal. If the model is a casting cut in half there, the calculated times can be "
                "much too short: give that side a sand thickness of 0. The plane is right only "
                "where the mold holds the mirror image of the casting on the other side of it."
            )
        if warning.quantity == MOLD_HEIGHT_QUANTITY and warning.value is not None:
            return self.tr(
                "The height of the mold above the open top was not given, so the sand thickness "
                "sets it: {height} mm above the highest open top. If the open top is level with "
                "the mold, the metal freezes sooner in the calculation than in reality. Give the "
                "real height of the mold above the open top."
            ).format(height=self.mm(warning.value))
        if warning.quantity == SEPARATE_CASTINGS_QUANTITY and warning.value is not None:
            return self.tr(
                "The model of the casting holds {count} separate bodies. They have one common "
                "solidification time, that of the last one, so a body that is solid earlier does "
                "not show. If they belong to one casting, join them in CAD, and delete stray "
                "fragments. If they are separate castings, every riser is compared with that one "
                "time: it can be reported as solid before the casting although its own casting "
                "was solid first. A results file has the time of every voxel."
            ).format(count=int(warning.value))
        if warning.quantity == SEPARATE_RISERS_QUANTITY and warning.value is not None:
            named = _SEPARATE_RISER_NAME_RE.match(warning.message)
            if named is not None:
                return self.tr(
                    "The model of riser {name} holds {count} separate bodies. They have one common "
                    "solidification time, that of the last one, so a riser that is solid earlier "
                    "does not show. Give each riser a file of its own."
                ).format(name=named["name"], count=int(warning.value))
            return self.tr(
                "The model of one riser holds {count} separate bodies. They have one common "
                "solidification time, that of the last one, so a riser that is solid earlier does "
                "not show. Give each riser a file of its own."
            ).format(count=int(warning.value))
        if warning.quantity == OBSERVER_FAILED_QUANTITY:
            return self.tr(
                "An additional calculation of the solidification simulation failed after its last "
                "step, so its results and warnings are missing. The times and temperatures of the "
                "simulation itself are not affected."
            )
        if warning.quantity == UNCUT_CASTING_QUANTITY:
            return self.tr(
                "On a side with a sand thickness of 0 only other metal reaches the symmetry plane, "
                "not the casting. If the casting is cut in half there, cut the risers and the "
                "gating at the same plane; otherwise the calculated times can be much too short."
            )
        if warning.quantity == SURFACE_BODIES_QUANTITY:
            return self.tr(
                "The bodies of the surface mesh cannot be told apart. Where they touch or "
                "overlap, faces inside the casting count as casting surface, so the cooling "
                "area can be too large and the solidification modulus too small. Join the "
                "bodies into one in the CAD program, or close the surface and repair the "
                "orientation of the triangles."
            )
        if warning.quantity == MODULUS_SURFACE_QUANTITY:
            return self.tr(
                "The solidification modulus is undefined: the region touches no casting surface."
            )
        if warning.quantity == MODULUS_VOLUME_QUANTITY:
            return self.tr("The solidification modulus is undefined: the region contains no voxel.")
        if warning.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY and warning.value is not None:
            minimum = warning.valid_min
            return self.tr(
                "A hot spot has an inscribed diameter of only {count} voxels (at least "
                "{minimum} are needed); its position and its existence depend on the grid. "
                "Give a finer voxel spacing."
            ).format(
                count=self.number(voxel_count_below(warning.value, minimum)),
                minimum=self.number(format_significant(minimum)) if minimum is not None else "?",
            )
        if (
            warning.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
            and warning.value is not None
        ):
            return self.tr(
                "A feeding zone holds a local maximum {prominence} mm high that is below the "
                "hot spot threshold; it may be a separate hot spot that the grid does not "
                "resolve. Repeat the analysis with a finer voxel spacing."
            ).format(prominence=self.mm(warning.value))
        if warning.quantity == ZONE_BLOCK_MODULUS_QUANTITY and warning.value is not None:
            return self.tr(
                "The modulus of a feeding zone includes its thinner parts (walls, bars or a "
                "taper): the thick part alone has a modulus of about {modulus} mm. A riser sized "
                "from the modulus of the zone can freeze before the thick part, so use the modulus "
                "of the thick part for the riser. That is usually on the safe side and can make "
                "the riser larger than needed, much larger where walls join the thick part on "
                "several sides. The volume to feed stays that of the whole zone. Thinner "
                "parts between zones are divided among them by the voxel grid, so the volume of "
                "one zone can be too small or too large; how they are divided does not change the "
                "total volume of the zones they join."
            ).format(modulus=self.mm(warning.value))
        if warning.quantity == HOT_SPOT_UNDECIDED_VOLUME_QUANTITY and warning.value is not None:
            return self.tr(
                "{share} % of the volume of a feeding zone could as well belong to another zone: "
                "the grid cannot tell to which one it is joined best. Equal parts of the casting "
                "can get different zones, so do not rely on the volume and the modulus of these "
                "zones. A finer voxel spacing may not change that."
            ).format(share=self.number(f"{warning.value * 100.0:.1f}"))
        if warning.quantity == ZONE_BLOCK_ZONES_QUANTITY and warning.value is not None:
            return self.tr(
                "The moduli of many feeding zones include their thinner parts (walls, bars or a "
                "taper): the thick part alone has a modulus up to {percent} % higher. A riser "
                "sized from the modulus of the zone can freeze before the thick part, so use the "
                "modulus of the thick part for the riser. That is usually on the safe side and can "
                "make the riser larger than needed, much larger where walls join the thick part "
                "on several sides. The volume to feed stays that of the whole zone. Thinner "
                "parts between zones are divided among them by the voxel grid, so the volume of "
                "one zone can be too small or too large; how they are divided does not change the "
                "total volume of the zones they join. The last "
                "column of the zone table shows the text for each zone when you point at it."
            ).format(percent=self.number(f"{warning.value * 100.0:.0f}"))
        if warning.quantity == FLOW_MODEL_QUANTITY:
            return self.tr(
                "The filling was calculated without friction at the walls, without air and "
                "without freezing, and the method was not compared with a casting or an "
                "experiment. Do not trust a time to fill through a sprue or a thin channel."
            )
        if warning.quantity == FLOW_VOLUME_QUANTITY and warning.value is not None:
            return self.tr(
                "On the voxel grid the casting has {ratio} % of its volume, and the times of "
                "the calculated filling change with it. Use a voxel spacing that divides its "
                "walls, or a finer one."
            ).format(ratio=self.number(f"{warning.value * 100.0:.3g}"))
        if warning.quantity == FLOW_INGATE_AREA_QUANTITY and warning.value is not None:
            return self.tr(
                "On the voxel grid an ingate has {ratio} % of its area, so the speed and the "
                "split of the flow in the calculated filling are not those of the areas you "
                "gave. Give a finer voxel spacing."
            ).format(ratio=self.number(f"{warning.value * 100.0:.3g}"))
        if warning.quantity == FILL_UNREACHED_QUANTITY and warning.value is not None:
            return self.tr(
                "No metal reaches {share} % of the casting in the preview of the filling: it is "
                "not joined to an ingate, or only over the edges of voxels. Give it an ingate, "
                "or use a finer voxel spacing if a thin wall leads to it."
            ).format(share=self.number(f"{warning.value * 100.0:.2g}"))
        if warning.quantity == FILL_REFUSED_QUANTITY and warning.value is not None:
            return self.tr(
                "In the preview of the filling, {share} % of the metal found no room: an ingate "
                "went on after everything joined to it was full. The split of the flow between "
                "the ingates does not fit the casting."
            ).format(share=self.number(f"{warning.value * 100.0:.2g}"))
        if warning.quantity == FILL_INGATES_QUANTITY and warning.value is not None:
            return self.tr(
                "The preview of the filling divides the flow between {count} ingates by a "
                "simple rule. The real split depends on speed and losses, so do not rely on "
                "where their metal meets."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == FILL_FALL_QUANTITY and warning.value is not None:
            return self.tr(
                "In the preview of the filling, metal falls or runs down by up to {height} mm "
                "from the point of an ingate or from a rim. The preview lets it "
                "arrive at once and without splashing."
            ).format(height=self.mm(warning.value))
        if warning.quantity == FILL_FLAT_QUANTITY and warning.value is not None:
            return self.tr(
                "The casting is flat as it lies in the mold: its height is {ratio} of its "
                "width. Metal can shoot over the floor, which the preview of the filling does "
                "not show. The limit comes from our own study, without a source."
            ).format(ratio=self.number(f"{warning.value:.2g}"))
        if warning.quantity == FILL_JET_QUANTITY and warning.value is not None:
            return self.tr(
                "The ingates are fast for the height of the casting (S = {ratio}). The metal "
                "jets and splashes, and the real order of filling can be quite different from "
                "the preview. The limit comes from our own study, without a source."
            ).format(ratio=self.number(f"{warning.value:.2g}"))
        if warning.quantity == FILL_JET_UNKNOWN_QUANTITY:
            return self.tr(
                "It was not checked whether the ingates are too fast for the preview of the "
                "filling. That needs the area of every ingate and the gravitational "
                "acceleration."
            )
        if warning.quantity == ZONE_ABOVE_RADIUS_QUANTITY and warning.value is not None:
            modulus, radius = self._above_mm(warning.value, warning.valid_max)
            return self.tr(
                "The modulus of a feeding zone, {modulus} mm, is larger than the radius of its "
                "largest sphere, at most {radius} mm. Where the zone joins other zones or bodies "
                "it has no cooling surface, which raises its modulus. This need not be an error, "
                "but compare the modulus, or the one for its thick part or its riser if another "
                "warning gives one, with those of the zones around it before you size a riser."
            ).format(modulus=modulus, radius=radius)
        if warning.quantity == ZONES_ABOVE_RADIUS_QUANTITY and warning.value is not None:
            modulus, radius = self._above_mm(warning.value, warning.valid_max)
            return self.tr(
                "The moduli of many feeding zones are larger than the radius of their largest "
                "sphere. The largest of these moduli is {modulus} mm, with a radius of at most "
                "{radius} mm. Where a zone joins other zones or bodies it has no cooling surface, "
                "which raises its modulus. This need not be an error, but compare the modulus, or "
                "the one for its thick part or its riser if another warning gives one, with those "
                "of the zones around it before you size a riser. The last column of "
                "the zone table shows the text for each zone when you point at it."
            ).format(modulus=modulus, radius=radius)
        if warning.quantity == HOT_SPOT_UNDECIDED_ZONES_QUANTITY and warning.value is not None:
            return self.tr(
                "Up to {share} % of the volume of many feeding zones could as well belong to other "
                "zones: the grid cannot tell to which one it is joined best. Equal parts of the "
                "casting can get different zones, so do not rely on the volume and the modulus of "
                "these zones. A finer voxel spacing may not change that."
            ).format(share=self.number(f"{warning.value * 100.0:.1f}"))
        if warning.quantity == FEEDING_UNFED_ZONE_QUANTITY and warning.value is not None:
            return self.tr(
                "A feeding zone whose hot spot has an inscribed radius of {radius} mm is in a "
                "part of the casting without a riser, so it is not fed. Add a riser to it."
            ).format(radius=self.mm(warning.value))
        if warning.quantity == FEEDING_RISER_GAP_QUANTITY and warning.value is not None:
            return self.tr(
                "There is a gap of {gap} mm between two separate bodies here. If they form one "
                "casting, such as a riser and the part it feeds, merge them in CAD and repeat the "
                "analysis. If the gap is meant, no metal flows across it."
            ).format(gap=self.number(format_significant(m_to_mm(warning.value), GAP_DIGITS)))
        if warning.quantity == FEEDING_ACROSS_GAP_QUANTITY:
            return self.tr(
                "The route from this feeding zone to the riser leads across a gap between two "
                "separate bodies that the voxel grid joined. If they form one casting, merge them "
                "in CAD and repeat the analysis. If the gap is meant, no metal flows across it: "
                "give the part behind it its own riser or put a chill on it."
            )
        if warning.quantity == FEEDING_HEUVERS_DEFICIT_QUANTITY and warning.value is not None:
            return self.tr(
                "A feeding zone without its own riser is an isolated hot spot: it can only be "
                "fed through necks thinner than the hot spot behind them, here by up to "
                "{deficit} mm of inscribed radius, so the inscribed spheres do not grow toward "
                "the riser (Heuvers criterion). Give the zone its own riser, pad the necks by "
                "that much, or put a chill on it."
            ).format(deficit=self.mm(warning.value))
        if warning.quantity == FEEDING_DEFICIT_CHANGE_QUANTITY and warning.value is not None:
            return self.tr(
                "When the voxel spacing is halved, the largest deficit on the feeding route of a "
                "zone changes by {change} mm, more than the grid error allows. This can happen "
                "when two ways to a riser are nearly equally wide. Plan for at least the larger "
                "deficit, or check on a finer grid."
            ).format(change=self.mm(warning.value))
        if (
            warning.quantity == FEEDING_DEFICIT_CHANGE_ACROSS_GAP_QUANTITY
            and warning.value is not None
        ):
            return self.tr(
                "The largest deficit on the feeding route of a zone changes by {change} mm between "
                "the two voxel spacings, more than the voxel grid explains. A route leads across a "
                "gap between two separate bodies that the grid joined, and padding does not close "
                "a gap. If they form one casting, merge them in CAD and repeat the analysis. If "
                "the gap is meant, give the zone a riser of its own."
            ).format(change=self.mm(warning.value))
        if warning.quantity == FEEDING_GAP_ON_ONE_GRID_QUANTITY:
            return self.tr(
                "A feeding zone is fed at one voxel spacing and unfed at the other, because its "
                "route leads across a gap between two separate bodies that only one of the grids "
                "joins. If they form one casting, merge them in CAD and repeat the analysis. If "
                "the gap is meant, give the zone a riser of its own."
            )
        if warning.quantity == FEEDING_FED_ON_ONE_GRID_QUANTITY:
            return self.tr(
                "A feeding zone is fed at one voxel spacing and unfed at the other. Give the zone "
                "a riser of its own."
            )
        if warning.quantity == FEEDING_ROUTES_UNCHECKED_QUANTITY and warning.value is not None:
            return self.tr(
                "The change of the feeding between the two voxel spacings was not checked "
                "(zones: {count})."
            ).format(count=self.number(f"{warning.value:.0f}"))
        # The panel of the hot spots adds the advice: it knows whether a grid joins separate bodies.
        if warning.quantity == HOT_SPOT_COUNT_CHANGE_QUANTITY:
            return self.tr(
                "The number of hot spots changes when the voxel spacing is halved; the "
                "hot spots depend on the grid."
            )
        if warning.quantity == HOT_SPOT_UNMATCHED_QUANTITY:
            return self.tr(
                "A hot spot found at one voxel spacing has no counterpart at the other; the "
                "hot spots depend on the grid."
            )
        if warning.quantity == HOT_SPOT_POSITION_OFFSET_QUANTITY and warning.value is not None:
            return self.tr(
                "When the voxel spacing is halved, a hot spot lies {offset} mm from where the "
                "finer grid places it, more than the two voxel sizes allow; its position "
                "depends on the grid."
            ).format(offset=self.mm(warning.value))
        if warning.quantity == NECK_RADIUS_CHANGE_QUANTITY and warning.value is not None:
            return self.tr(
                "When the voxel spacing is halved, the radius of a neck changes by {change} mm, "
                "more than the two voxel sizes allow; it depends on the grid."
            ).format(change=self.mm(warning.value))
        if warning.quantity == NECK_UNMATCHED_QUANTITY and warning.value is not None:
            return self.tr(
                "A neck with a radius of {radius} mm found at one voxel spacing does not exist at "
                "the other; the necks depend on the grid."
            ).format(radius=self.mm(warning.value))
        if warning.quantity == NECK_RADIUS_UNCHECKED_QUANTITY and warning.value is not None:
            return self.tr(
                "The change of the neck radius between the two voxel spacings was not checked "
                "(necks: {count}): the distances were not measured to the surface of the casting, "
                "so the uncertainty of the radius is not known."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == _COORDINATE_BAND_QUANTITY and warning.value is not None:
            limit = warning.valid_max
            return self.tr(
                "The model lies far from the origin compared with the voxel spacing: the "
                "rounding band of its coordinates is {band} (more than {limit}), in units of the "
                "voxel spacing. "
                "Rounding the coordinates to float32, as an STL file stores them, may move a "
                "face to the other side of a voxel center, so the same model stored with other "
                "precision may give a different voxel mask. Move the model nearer the origin."
            ).format(
                band=self.number(
                    _fixed_significant(warning.value, 3)
                    if limit is None
                    else _fixed_significant_above(warning.value, limit)
                ),
                limit=self.number(_fixed_significant(limit, 1)) if limit is not None else "?",
            )
        if warning.quantity == BODY_CELLS_QUANTITY:
            return self.tr(
                "A body has no voxel in the voxel grid of the casting and the mold: the spacing is "
                "too coarse for it, other bodies cover it, or it lies outside the sand thickness."
            )
        if warning.quantity == CUT_BODY_QUANTITY and warning.value is not None:
            return self.tr(
                "The voxel grid of the casting and the mold cuts off part of a chill or a sleeve "
                "(voxels: {count}). Give a larger sand thickness on that side, or a higher mold "
                "above the open top."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == CUT_GAP_QUANTITY:
            return self.tr(
                "A body, or a part of it, ends just before the plane where metal is cut, with mold "
                "between them. If it is cut at the same plane, make the faces of the cut lie in "
                "one plane."
            )
        if warning.quantity == THIN_CUT_END_QUANTITY:
            return self.tr(
                "A body is too thin for the grid at the plane where metal is cut, so it has no "
                "voxels there. Use a finer grid."
            )
        if warning.quantity == WHOLE_BODY_QUANTITY:
            return self.tr(
                "On a side with a sand thickness of 0 one metal body ends with a flat face at the "
                "middle of another. If that face is the plane of symmetry, the calculated times "
                "are wrong: cut all metal bodies there. If it is not, ignore this warning."
            )
        if warning.quantity == BODY_GAP_OPENED_QUANTITY:
            return self.tr(
                "On the grid there is mold between two bodies that touch or almost touch in "
                "the model, so less heat flows between them than through a contact. If they "
                "are meant to touch, make them touch in the model."
                " If a round body is meant to be sunk into "
                "the other one by less than about three voxels, ignore this."
            )
        if warning.quantity == BODY_GAP_CLOSED_QUANTITY:
            return self.tr(
                "Two bodies touch on the grid although the model has a gap narrower than a "
                "voxel between them. Heat flows between them as if there were no gap. If the "
                "gap is meant, use a finer grid."
                " If a round body is meant to be sunk into "
                "the other one by less than about three voxels, ignore this."
            )
        if warning.quantity == BODY_WITHOUT_METAL_QUANTITY:
            return self.tr(
                "On the grid a chill, a sleeve, a riser or gating has no contact with the "
                "casting. Check its position and the length unit."
            )
        if warning.quantity == LOST_CELLS_QUANTITY:
            return self.tr(
                "A chill, a sleeve or a core overlaps metal, and the metal keeps the shared "
                "voxels. This is right for a body drawn around the metal, such as a sleeve "
                "given as a full cylinder. But a core needs its hole in the casting, and a "
                "chill must not reach into the metal."
            )
        if warning.quantity == SECOND_TOP_QUANTITY:
            return self.tr(
                "Only the highest top of a body is open. This body has a lower one with mold "
                "above it. If they belong to two risers, give each as a body of its own."
            )
        if warning.quantity == METAL_ABOVE_TOP_QUANTITY:
            return self.tr(
                "Metal that is connected to an open top stands above its level, where the "
                "liquid would run out. Check the model and the direction up."
            )
        if warning.quantity == DISPUTED_CELLS_QUANTITY and warning.value is not None:
            return self.tr(
                "Bodies of different mold materials overlap, and no rule says which one comes "
                "first (voxels: {count}). The body given first keeps them. Make the bodies "
                "not overlap."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == BODY_ORIENTATION_QUANTITY:
            return self.tr(
                "The triangles of a body are not consistently oriented, so overlapping parts of it "
                "cancel out. If it is a metal body, the surface of the metal towards the mold is "
                "not known either, and the solidification times of curved and oblique walls can be "
                "too short. Repair the model."
            )
        if warning.quantity == CONTACT_AREA_RATIO_QUANTITY and warning.value is not None:
            return self.tr(
                "The voxel faces between the metal and the mold have {ratio} times the area of the "
                "metal surface, also after the correction for curved and oblique walls. A "
                "solidification simulation takes the heat transfer coefficient there wrong by "
                "this factor. Give a finer voxel spacing."
            ).format(ratio=self.number(_fixed_significant(warning.value, 3)))
        if warning.quantity == METAL_WITHOUT_CELL_QUANTITY and warning.value is not None:
            return self.tr(
                "Some metal lies in parts so thin that no voxel there is metal: {volume} cm³. "
                "A solidification simulation leaves this metal and its heat out. Give a finer "
                "voxel spacing."
            ).format(volume=self.number(_fixed_significant(m3_to_cm3(warning.value), 3)))
        if warning.quantity == METAL_ADDED_QUANTITY and warning.value is not None:
            return self.tr(
                "Parts much thinner than a voxel hold more metal in the grid than in the "
                "model: {volume} cm³ more. A nearly empty voxel would make a solidification "
                "simulation too slow. These parts freeze too late in it. Give a finer voxel "
                "spacing."
            ).format(volume=self.number(_fixed_significant(m3_to_cm3(warning.value), 3)))
        if warning.quantity == METAL_UNDECIDED_QUANTITY and warning.value is not None:
            return self.tr(
                "The surfaces of overlapping bodies pass through the same voxels. Each of "
                "these voxels counts as all metal or no metal, so the amount of metal can be "
                "wrong by up to {volume} cm³. Give a finer voxel spacing."
            ).format(volume=self.number(_fixed_significant(m3_to_cm3(warning.value), 3)))
        if warning.quantity == METAL_CONTENTS_UNKNOWN_QUANTITY:
            return self.tr(
                "How much metal the voxels at the surface hold is not known: the triangles of "
                "a body are not consistently oriented, a body encloses a part of space twice "
                "or is partly inside out, or a part without a metal voxel lies too far away. "
                "That part is left out. Every metal voxel counts as full, so in a "
                "solidification simulation a wall that does not fit the voxel grid freezes "
                "too early or too late. Repair the model."
            )
        # Results of older versions still have this one and the one on its uncertainty below.
        if warning.quantity == INTERFACE_AREA_RATIO_QUANTITY and warning.value is not None:
            return self.tr(
                "The voxel faces between the metal and the mold have {ratio} times the area of the "
                "metal surface, so a solidification simulation takes the heat transfer coefficient "
                "there wrong by this factor. A finer voxel spacing does not change the factor for "
                "an oblique or curved surface."
            ).format(ratio=self.number(_fixed_significant(warning.value, 3)))
        if warning.quantity == OPEN_TOP_AREA_RATIO_QUANTITY and warning.value is not None:
            return self.tr(
                "The voxel faces of an open riser or casting top have {ratio} times its area, so "
                "a solidification simulation takes the heat lost through it wrong by about this "
                "factor. A finer voxel spacing makes the difference smaller."
            ).format(ratio=self.number(_fixed_significant(warning.value, 3)))
        if warning.quantity == INTERFACE_RATIO_UNCERTAINTY_QUANTITY and warning.value is not None:
            return self.tr(
                "Where metal bodies meet, the metal surface is known only to {percent} %, so the "
                "area of the voxel faces between the metal and the mold cannot be checked "
                "against it. A solidification simulation may take the heat transfer coefficient "
                "there wrong without a number for the error. Give a finer voxel spacing."
            ).format(percent=self.number(format_significant(100.0 * warning.value, 2)))
        if warning.quantity == LOSS_COEFFICIENT_QUANTITY and warning.value is not None:
            low, high = warning.valid_min, warning.valid_max
            return self.tr(
                "The loss coefficient of a pour is {value}, outside ({low}, {high}], so its "
                "data are inconsistent; the pour is left out of the calibration."
            ).format(
                value=self.number(format_significant(warning.value)),
                low=self.number(format_significant(low)) if low is not None else "?",
                high=self.number(format_significant(high)) if high is not None else "?",
            )
        if warning.quantity == CASTING_HEIGHT_ABOVE_GATE_QUANTITY and warning.value is not None:
            height = warning.valid_max
            return self.tr(
                "The reference gate level lies outside the casting: the casting height above "
                "it is {value} mm, outside 0 to {height} mm (the casting height), so it was "
                "clamped to that range. Check the gate level."
            ).format(
                value=self.mm(warning.value),
                height=self.mm(height) if height is not None else "?",
            )
        if warning.quantity == FILL_VOLUME_QUANTITY:
            # Also for one body that runs through itself, as with the modulus above.
            return self.tr(
                "Parts or voids of the model overlap or are turned inside out, so the volumes of "
                "the fill profile, and an effective head computed from them, are not those of the "
                "casting. If a part inside the metal is meant as a void, its normals must point "
                "into the void; do not merge it. Join the other parts that overlap into one solid "
                "in CAD if they form one casting, or repair a part that is turned inside out."
            )
        if warning.quantity == FILL_HEAD_ERROR_QUANTITY and warning.value is not None:
            return self.tr(
                "The fill profile does not resolve all the flat or nearly flat parts of the "
                "casting, so an effective head computed from it can be too high or too "
                "low by up to {percent} %, and the choke too small or too large."
            ).format(percent=self.number(format_significant(100.0 * warning.value, 2)))
        if warning.quantity == RISER_VOLUME_QUANTITY:
            return self.tr(
                "The effective head leaves out the risers: only their volume is known, not their "
                "shape. Their mass is in the poured mass."
            )
        if warning.quantity == POURED_MASS_QUANTITY:
            # What is too large because of it depends on what the result has: the panel with the
            # gating result says that.
            return self.tr(
                "The metal level is too low to fill the casting, but the poured mass is that of "
                "the whole casting."
            )
        if warning.quantity == INGATE_LEVEL_QUANTITY and warning.value is not None:
            return self.tr(
                "Not every ingate lies at the reference gate level: the farthest is {offset} mm "
                "away from it. The effective head and the choke are those of the reference gate "
                "level alone."
            ).format(offset=self.mm(abs(warning.value)))
        if warning.quantity == INGATE_ABOVE_METAL_QUANTITY:
            return self.tr(
                "An ingate lies at the metal level or above it, so no metal flows through it. "
                "It is left out and has no velocity; a calculated flow is divided among the "
                "ingates below the metal level, if there are any. The pour time, the choke and "
                "the element areas from the gating ratio do not take this into account."
            )
        if warning.quantity == LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY:
            return self.tr(
                "The loss coefficient was calibrated with another method of the effective head "
                "than the one that sizes the choke, or its method is not stated. The choke area "
                "is right only if the two methods give the same effective head."
            )
        if warning.quantity == ENTERED_INGATE_AREA_QUANTITY:
            return self.tr(
                "With the entered ingate areas the smallest element of the gating system is not "
                "the calculated choke, so at the calculated effective head the flow is not the "
                "calculated flow."
            )
        if warning.quantity == OPEN_INGATE_AREA_QUANTITY:
            return self.tr(
                "The ingates below the metal level, with their areas from the gating ratio, are "
                "together narrower than the calculated choke. They are the smallest element of the "
                "gating system, because the choke by the gating ratio counts all ingates, also "
                "those left out. At the calculated effective head the flow is smaller than the "
                "calculated flow, for which the ingate velocities are given."
            )
        if warning.quantity == ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY:
            return self.tr(
                "The entered areas of all ingates together are larger than the whole surface of "
                "the casting. Ingates of this size cannot exist: check the unit in which the "
                "areas were entered. An ingate velocity calculated from a wrong area, and its "
                "velocity check, have no meaning until the areas are corrected."
            )
        if warning.quantity == RATIO_INGATE_AREA_ABOVE_SURFACE_QUANTITY:
            return self.tr(
                "The areas of all ingates together from the gating ratio are larger than the whole "
                "surface of the casting. Ingates of this size cannot exist: check the inputs and "
                "their units, above all the riser volumes, the mass of the gating system, the "
                "density of the liquid metal, the pour time and the size of the casting model. "
                "The calculated areas have no meaning until the wrong input is corrected."
            )
        if warning.quantity == UNMATCHED_HOT_SPOTS_QUANTITY and warning.value is not None:
            return self.tr(
                "Hot spots of the geometry near which no metal froze last in the simulation: "
                "{count}. The two disagree there."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == UNMATCHED_REGIONS_QUANTITY and warning.value is not None:
            return self.tr(
                "Regions that froze last in the simulation, away from every hot spot of the "
                "geometry: {count}. The two disagree there."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == ORDER_QUANTITY and warning.value is not None:
            return self.tr(
                "Pairs of hot spots in which the larger one froze earlier than the smaller one "
                "in the simulation: {count}."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == UNTESTED_QUANTITY and warning.value is not None:
            return self.tr(
                "Hot spots whose match with the simulation proves nothing: {count}. The "
                "geometry gives a plane or an axis there, most of the metal is within the "
                "tolerance, the size of the cells decides the match, or the metal melted again."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == MELTED_AGAIN_QUANTITY and warning.value is not None:
            return self.tr(
                "Regions of the simulation that melted again as a whole: {count}. They do not "
                "show where metal froze last."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == NOT_SOLID_QUANTITY and warning.value is not None:
            return self.tr(
                "Regions that were not solid when the simulation ended: {count}. Where they "
                "freeze last is not known."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == CUT_FACE_QUANTITY and warning.value is not None:
            return self.tr(
                "Hot spots whose feeding zone touches a face where the casting is cut: {count}. "
                "The geometric analysis takes that face for a cooling surface, so the radius and "
                "the solidification modulus there can be too small and the place can be wrong. "
                "Compare the hot spots of the whole casting with its simulation."
            ).format(count=self.number(f"{warning.value:.0f}"))
        if warning.quantity == CONNECTIVITY_QUANTITY:
            return self.tr(
                "The comparison of the hot spots with the simulation depends on whether liquid "
                "cells that touch only at an edge or a corner count as connected."
            )
        return warning.message
