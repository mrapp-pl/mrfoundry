"""Texts of the project panel: PL decimal separator, edge values and its list API.

Builds the panel on its own (no main window); the language is set through the panel's
``decimal_point`` callable, as the main window does. The panel's strings stay in English
here: no translator is installed.
"""

import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.analysis.modulus import MODULUS_METHOD, MODULUS_METHOD_VERSION
from mrfoundry.app.project_panel import (
    DATE_FORMAT,
    DATE_TIME_FORMAT,
    MOLD_TOP_LABELS,
    UTC_SUFFIX,
    ProjectPanel,
    format_analysis_time,
    mold_top_label,
)
from mrfoundry.mesh.fill_check import VOLUME_DEVIATION_QUANTITY
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    ModulusRecord,
    MoldOrientation,
    Project,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

_EN_DASH = "\N{EN DASH}"
_MINUS = "\N{MINUS SIGN}"
_PLUS_MINUS = "\N{PLUS-MINUS SIGN}"


def _modulus(**overrides: Any) -> ModulusRecord:
    values: dict[str, Any] = {
        "method": MODULUS_METHOD,
        "version": MODULUS_METHOD_VERSION,
        "modulus_m": 0.0125,
        "volume_m3": 1.235e-5,
        "cooling_area_m2": 0.00125,
        "reference_volume_m3": 1.2e-5,
    }
    values.update(overrides)
    return ModulusRecord(**values)


def _record(**overrides: Any) -> AnalysisRecord:
    values: dict[str, Any] = {
        "name": "mrfoundry.analysis.distance_field",
        "version": "3",
        "created_at": datetime(2026, 11, 2, 9, 0, tzinfo=UTC),
        "input_model": AnalysisInputRef(
            path="input/housing.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        "grid": {"shape": [3, 3, 3]},
        "spacing_m": (0.0125, 0.0125, 0.0135),
        "max_distance_m": 0.0125,
        "thinnest_wall_m": 0.0384655,
        "thinnest_wall_uncertainty_m": 0.0032,
        "thinnest_wall_source": "estimated",
        "voxels_across_thinnest_wall": 12.5,
        "min_voxels_across_wall": 4.0,
        "timings_s": {"distance_field": 1.25},
        "modulus": _modulus(),
    }
    values.update(overrides)
    return AnalysisRecord(**values)


def _project(*records: AnalysisRecord) -> Project:
    now = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    return Project(name="housing", created_at=now, modified_at=now, analyses=list(records))


@pytest.fixture
def panel(qapp: "QApplication") -> Iterator[ProjectPanel]:
    widget = ProjectPanel()
    yield widget
    widget.deleteLater()


def _polish(panel: ProjectPanel) -> None:
    panel.decimal_point = lambda: ","


# -- mold_top_label --------------------------------------------------------------------


@pytest.mark.parametrize("axis", sorted(MOLD_TOP_LABELS))
def test_axis_aligned_mold_top_uses_the_axis_name(axis: Any) -> None:
    assert mold_top_label(MoldOrientation.from_axis(axis)) == MOLD_TOP_LABELS[axis]


def test_negative_axes_use_a_real_minus_sign() -> None:
    assert mold_top_label(MoldOrientation.from_axis("-x")) == f"{_MINUS}X"
    assert "-" not in mold_top_label(MoldOrientation.from_axis("-z"))


def test_oblique_mold_top_shows_its_vector_with_three_digits() -> None:
    label = mold_top_label(MoldOrientation(up=(0.6, 0.8, 0.0)))
    assert label == "(0.6, 0.8, 0)"
    assert "e" not in label


_RESIDUE = 6.123233995736766e-17  # cos(90 degrees)


def test_vector_residue_and_negative_zero_are_shown_as_zero() -> None:
    label = mold_top_label(MoldOrientation(up=(_RESIDUE, -0.0, 1.0)))
    assert label == "(0, 0, 1)"


def test_vector_residue_and_negative_zero_in_polish() -> None:
    label = mold_top_label(MoldOrientation(up=(_RESIDUE, -0.0, 1.0)), ",")
    assert label == "(0; 0; 1)"


def test_oblique_vector_keeps_its_components_next_to_a_residue() -> None:
    up = (_RESIDUE, 0.6, -0.8)
    assert mold_top_label(MoldOrientation(up=up)) == "(0, 0.6, -0.8)"
    assert mold_top_label(MoldOrientation(up=up), ",") == "(0; 0,6; -0,8)"


# -- list API --------------------------------------------------------------------------


def test_empty_panel_says_no_project_and_has_no_rows(panel: ProjectPanel) -> None:
    assert panel.info_text() == "No project is open."
    assert panel.selected_index is None
    assert panel.analyses_list.topLevelItemCount() == 0


def test_row_texts_of_a_missing_analysis_raise_index_error(panel: ProjectPanel) -> None:
    panel.set_project(_project(_record()), None)
    with pytest.raises(IndexError, match="no analysis 1"):
        panel.row_texts(1)


def test_select_emits_only_when_asked_and_none_clears(panel: ProjectPanel) -> None:
    panel.set_project(_project(_record(), _record()), None)
    seen: list[int] = []
    panel.analysis_selected.connect(seen.append)
    panel.select(1)
    assert (panel.selected_index, seen) == (1, [1])
    panel.select(0, notify=False)
    assert (panel.selected_index, seen) == (0, [1])
    panel.select(None)
    assert panel.selected_index is None
    assert seen == [1]
    panel.select(7)  # outside the list: nothing is selected, nothing raises
    assert panel.selected_index is None


def test_arrow_keys_emit_nothing_and_enter_emits_the_selected_row(panel: ProjectPanel) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    panel.set_project(_project(_record(), _record(), _record()), None)
    panel.select(0, notify=False)
    seen: list[int] = []
    panel.analysis_selected.connect(seen.append)

    QTest.keyClick(panel.analyses_list, Qt.Key.Key_Down)
    QTest.keyClick(panel.analyses_list, Qt.Key.Key_Down)
    QTest.keyClick(panel.analyses_list, Qt.Key.Key_Up)

    assert (panel.selected_index, seen) == (1, [])

    QTest.keyClick(panel.analyses_list, Qt.Key.Key_Return)
    QTest.keyClick(panel.analyses_list, Qt.Key.Key_Down)
    QTest.keyClick(panel.analyses_list, Qt.Key.Key_Enter)

    assert (panel.selected_index, seen) == (2, [1, 2])


def test_list_tool_tip_says_how_to_show_an_analysis(panel: ProjectPanel) -> None:
    assert panel.analyses_list.toolTip() == (
        "Click an analysis or press Enter to show its stored distance field"
    )


def test_a_click_on_the_shown_row_is_found_again_after_the_list_is_refilled(
    panel: ProjectPanel,
) -> None:
    first, second = _record(), _record(created_at=datetime(2026, 11, 2, 10, 0, tzinfo=UTC))
    panel.set_project(_project(first, second), None)
    assert [panel.shown_index] == [None]
    panel.set_shown(1)
    assert (panel.shown_index, panel.selected_index) == (1, 1)
    panel.set_project(_project(second), None)  # the shown entry moved to row 0
    assert panel.shown_index == 0
    panel.set_project(_project(first), None)  # and now it is gone
    assert panel.shown_index is None
    panel.set_shown(5)  # outside the list: nothing is shown
    assert panel.shown_index is None


def test_info_label_shows_tag_like_names_as_plain_text(panel: ProjectPanel) -> None:
    from PySide6.QtGui import Qt

    now = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    project = Project(
        name="Pump <p> housing", created_at=now, modified_at=now, alloy_id="AlSi7Mg<br>T6"
    )
    panel.set_project(project, Path("part.mrcast"))
    label = panel.info_label
    assert label.textFormat() == Qt.TextFormat.PlainText
    # The text is one that AutoText would render as HTML, dropping tags and line breaks.
    assert Qt.mightBeRichText(label.text())
    # With PlainText the label shows its text as set: the tags and every line break stay.
    assert label.text().splitlines() == [
        "Project: Pump <p> housing",
        "File: part.mrcast",
        "Alloy: AlSi7Mg<br>T6",
        "No analyses yet. Use Analyze to run one.",
    ]


def test_no_analyses_adds_a_hint_line(panel: ProjectPanel) -> None:
    panel.set_project(_project(), None)
    assert panel.info_text().splitlines()[-1] == "No analyses yet. Use Analyze to run one."


# -- decimal separator and edge values -------------------------------------------------


def test_english_row_uses_dots(panel: ProjectPanel) -> None:
    panel.set_project(_project(_record()), None)
    _date, spacing, wall, modulus, warnings = panel.row_texts(0)
    assert "," not in spacing + wall + modulus
    assert wall == f"38.5 {_PLUS_MINUS} 3.2"
    assert modulus == "12.5"
    assert warnings == "0"


def test_polish_row_uses_commas_for_every_figure(panel: ProjectPanel) -> None:
    _polish(panel)
    panel.set_project(_project(_record()), None)
    _date, spacing, wall, modulus, _warnings = panel.row_texts(0)
    assert wall == f"38,5 {_PLUS_MINUS} 3,2"
    assert modulus == "12,5"
    assert "." not in spacing
    assert "," in spacing
    tool_tip = _modulus_tip(panel)
    assert "V = 12,35 cm³" in tool_tip
    assert "A = 12,5 cm²" in tool_tip


def test_polish_does_not_change_the_text_around_the_numbers(panel: ProjectPanel) -> None:
    _polish(panel)
    panel.set_project(_project(_record()), None)
    tool_tip = _modulus_tip(panel)
    assert tool_tip.startswith("Solidification modulus of the whole casting, V/A: ")


def test_given_wall_is_shown_without_uncertainty(panel: ProjectPanel) -> None:
    _polish(panel)
    record = _record(thinnest_wall_source="given", thinnest_wall_uncertainty_m=None)
    assert panel.wall_cell_text(record) == "38,47"


def test_estimate_without_a_stated_uncertainty_shows_the_value_alone(
    panel: ProjectPanel,
) -> None:
    record = _record(thinnest_wall_uncertainty_m=None)
    assert panel.wall_cell_text(record) == "38.47"


def test_estimate_with_zero_uncertainty_shows_the_value_alone(panel: ProjectPanel) -> None:
    assert panel.wall_cell_text(_record(thinnest_wall_uncertainty_m=0.0)) == "38.47"


def test_wall_that_was_not_found_says_so(panel: ProjectPanel) -> None:
    record = _record(
        thinnest_wall_m=None, thinnest_wall_source=None, thinnest_wall_uncertainty_m=None
    )
    assert panel.wall_cell_text(record) == "not found"


def test_unresolved_solid_makes_the_wall_not_determined(panel: ProjectPanel) -> None:
    warning = AnalysisWarning(
        code="out_of_range", message="x", quantity=VOLUME_DEVIATION_QUANTITY, value=0.125
    )
    assert panel.wall_cell_text(_record(warnings=[warning])) == "not determined"


def test_very_large_wall_is_never_in_exponent_notation(panel: ProjectPanel) -> None:
    record = _record(
        thinnest_wall_m=12.3456, thinnest_wall_source="given", thinnest_wall_uncertainty_m=None
    )
    assert panel.wall_cell_text(record) == "12346"


def test_modulus_edge_values(panel: ProjectPanel) -> None:
    _polish(panel)
    assert panel.modulus_cell_text(_record(modulus=None)) == _EN_DASH
    assert panel.modulus_cell_text(_record(modulus=_modulus(modulus_m=None))) == "undefined"
    assert panel.modulus_tool_tip(_record(modulus=None)).startswith("Not computed")
    assert panel.modulus_cell_text(_record(modulus=_modulus(modulus_m=0.000125))) == "0,125"


def test_warning_count_is_the_number_of_warnings(panel: ProjectPanel) -> None:
    warning = AnalysisWarning(code="out_of_range", message="x", quantity="spacing_m", value=0.0125)
    panel.set_project(_project(_record(warnings=[warning, warning])), None)
    assert panel.row_texts(0)[4] == "2"


def _modulus_tip(panel: ProjectPanel) -> str:
    item = panel.analyses_list.topLevelItem(0)
    assert item is not None
    return item.toolTip(3)


# -- analysis time in a non-UTC local time zone --------------------------------------------

_EARLIEST = datetime.fromisoformat("0001-01-01T00:00:00Z")
"""A stored time that cannot be shown west of UTC: local time would fall before year 1."""


@pytest.fixture
def local_time_zone(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], None]]:
    """Set the process's local time zone from a POSIX ``TZ`` string (no tz database needed)."""
    tzset = getattr(time, "tzset", None)
    if tzset is None:
        pytest.skip("time.tzset is not available on this platform (Windows)")

    def set_zone(zone: str) -> None:
        monkeypatch.setenv("TZ", zone)
        tzset()

    yield set_zone
    monkeypatch.undo()
    tzset()


def test_earliest_time_west_of_utc_is_shown_in_utc_labeled_utc(
    panel: ProjectPanel, local_time_zone: Callable[[str], None]
) -> None:
    local_time_zone("EST+5")
    with pytest.raises(OverflowError):
        _EARLIEST.astimezone()
    panel.set_project(_project(_record(created_at=_EARLIEST)), None)
    # Compared with strftime itself: "%Y" pads year 1 to "0001" on Windows and macOS
    # but not with glibc ("1-01-01"), so a literal would pin one platform's output.
    assert panel.row_texts(0)[0] == _EARLIEST.strftime(DATE_FORMAT) + UTC_SUFFIX
    item = panel.analyses_list.topLevelItem(0)
    assert item is not None
    assert item.toolTip(0) == _EARLIEST.strftime(DATE_TIME_FORMAT) + UTC_SUFFIX
    assert item.toolTip(0).endswith(" UTC")


def test_latest_time_east_of_utc_is_shown_in_utc_labeled_utc(
    local_time_zone: Callable[[str], None],
) -> None:
    local_time_zone("JST-9")
    latest = datetime(9999, 12, 31, 23, 59, tzinfo=UTC)
    assert format_analysis_time(latest, DATE_FORMAT) == "9999-12-31 23:59 UTC"


def test_time_that_cannot_be_shown_in_utc_either_is_shown_as_its_iso_text(
    local_time_zone: Callable[[str], None],
) -> None:
    # AnalysisRecord only accepts UTC times; this guards the helper for other callers.
    local_time_zone("EST+5")
    stored = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=1)))
    assert format_analysis_time(stored, DATE_TIME_FORMAT) == "0001-01-01T00:00:00+01:00"


def test_normal_time_is_still_shown_in_local_time_without_a_label(
    panel: ProjectPanel, local_time_zone: Callable[[str], None]
) -> None:
    local_time_zone("EST+5")
    panel.set_project(_project(_record()), None)
    assert panel.row_texts(0)[0] == "2026-11-02 04:00"
    item = panel.analyses_list.topLevelItem(0)
    assert item is not None
    assert item.toolTip(0) == "2026-11-02 04:00:00"
