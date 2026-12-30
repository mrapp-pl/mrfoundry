"""The panel with the result of a gating calculation (needs Qt).

Every input is fictitious: round numbers that make the arithmetic easy to follow, not values of
a real alloy, foundry or filter, and source keys that name no real source.
"""

import dataclasses
import re
from collections.abc import Callable, Iterator
from functools import cache
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QTableWidget, QWidget

from mrfoundry.app import gating_result_panel
from mrfoundry.app.feeding_zone_rows import MISSING
from mrfoundry.app.field_panel import FieldPanel
from mrfoundry.app.gating_result_panel import GatingResultPanel
from mrfoundry.app.gating_rows import (
    GatingQuantity,
    GatingRowGroup,
    MissingSizing,
    gating_rows,
)
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.rules import gating as rules
from mrfoundry.workflow import (
    ENTERED_INGATE_AREA_QUANTITY,
    OPEN_INGATE_AREA_QUANTITY,
    ChartPourTime,
    FilterInput,
    GatingCalculation,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    PourTimeMethod,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
    calculate_gating,
)

pytestmark = pytest.mark.gui

_LEFT, _RIGHT = (0.0, 0.05, 0.0), (0.2, 0.05, 0.0)
_SETTLE_PASSES = 10
"""Event-loop passes after which the layout has its final sizes."""
_ROW_SLACK_PX = 12
"""Less than one more line of text: a row must not be higher than its text either."""

_FAKE_CHART = PiecewiseLinearTable(x=(1.0, 20.0), y=(5.0, 15.0), x_unit="kg", y_unit="s")
"""Fictitious chart that ends below the poured mass of 25 kg."""
_CHART_TOO_SMALL = ChartPourTime(
    chart=_FAKE_CHART, mass_basis="gross_poured", source_keys=("FakeChart2000",)
)
_SMALL_INGATES = (IngateInput(_LEFT, 1.0e-4), IngateInput(_RIGHT, 1.0e-4))
"""Fictitious entered areas: 2 cm2 in total, less than the choke of 5.23 cm2."""

_INGATE_CHOKE = GatingRatioInput(
    ratio=(4.0, 3.0, 1.0), system_type="pressurized", source_keys=("FakeRatio2000",)
)
"""Fictitious ratio with the choke at the ingates."""


def _entered_area_warning(value: float | None, valid_range: ValidityRange | None) -> RuleWarning:
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=ENTERED_INGATE_AREA_QUANTITY,
        value=value,
        valid_range=valid_range,
        message="English message",
    )


@cache
def _result(**changes: Any) -> Result[GatingCalculation]:
    """A calculation without a warning, except that the volume profile leaves out the risers.

    The same changes give the same object: many tests show the same few results, and the
    inputs and the result are immutable.
    """
    inputs = GatingInputs(
        gate_level_m=0.0,
        metal_level_m=0.2,
        density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
        density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000",)),
        gating_mass_kg=5.0,
        loss_coefficient=LossCoefficientInput(
            value=0.5, source_keys=("FakeMu2000",), effective_head_method="fill_profile"
        ),
        gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
        mold_class="sand",
        pour_time=SqrtMassPourTime(
            coefficient_s_per_sqrt_kg=SourcedValue(1.6, ("FakeS2000",)),
            mass_basis="gross_poured",
        ),
        gating_ratio=GatingRatioInput(
            ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
        ),
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(0.5, ("FakeLimit2000",)), verified=True
        ),
        ingates=(IngateInput(_LEFT), IngateInput(_RIGHT)),
        riser_volumes_m3=(0.0003, 0.0002),
        filters=FilterInput(
            count=1,
            capacity_kg_per_m2=SourcedValue(10_000.0, ("FakeFilter2000",)),
            filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)),
        ),
    )
    mesh = boxes_union_mesh([((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))])
    surface = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)
    return calculate_gating(surface, (0.0, 0.0, 1.0), dataclasses.replace(inputs, **changes))


def _unverified_limit() -> Result[GatingCalculation]:
    """A velocity limit with a source that is not verified for the alloy family."""
    return _result(
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(0.25, ("FakeLimit2000",)), verified=False
        )
    )


def _without_sources() -> Result[GatingCalculation]:
    """Every parameter without a source, in a permanent mold, above an unverified limit."""
    return _result(
        density_liquid_kg_per_m3=SourcedValue(7000.0, ()),
        density_solid_kg_per_m3=SourcedValue(8000.0, ()),
        loss_coefficient=LossCoefficientInput(
            value=0.5, source_keys=(), valid_range=ValidityRange(min=0.6, max=0.8, unit="1")
        ),
        gravity_m_per_s2=SourcedValue(10.0, ()),
        mold_class="permanent",
        pour_time=SqrtMassPourTime(
            coefficient_s_per_sqrt_kg=SourcedValue(1.6, ()), mass_basis="gross_poured"
        ),
        gating_ratio=GatingRatioInput(
            ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=()
        ),
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(0.25, ()), verified=False
        ),
        filters=FilterInput(
            count=1,
            capacity_kg_per_m2=SourcedValue(10_000.0, ()),
            filter_to_choke_ratio=SourcedValue(4.0, ()),
        ),
    )


def _low_metal() -> Result[GatingCalculation]:
    """The metal level below the top, one ingate above it, and too small entered ingates."""
    return _result(
        metal_level_m=0.08,
        ingates=(IngateInput(_LEFT, 1.0e-4), IngateInput((0.2, 0.05, 0.09), 1.0e-4)),
    )


def _chart_too_small() -> Result[GatingCalculation]:
    return _result(
        pour_time=dataclasses.replace(_CHART_TOO_SMALL, source_keys=()), gate_level_m=-0.01
    )


def _ratio_areas_too_large() -> Result[GatingCalculation]:
    """A riser of 150 cm3 entered as 150 m3."""
    return _result(riser_volumes_m3=(150.0,))


def _areas_too_large() -> Result[GatingCalculation]:
    """Entered ingates that are together larger than the whole surface of the box."""
    return _result(ingates=(IngateInput(_LEFT, 5.0), IngateInput(_RIGHT, 6.0)))


def _far_ingate() -> Result[GatingCalculation]:
    """A point in the wrong unit, 123.4 m beside the casting: the widest usual distance."""
    return _result(ingates=(IngateInput((-123.4, 0.05, 0.0)), IngateInput(_RIGHT)))


def _open_ingates_too_narrow() -> Result[GatingCalculation]:
    """The metal level and one of two ingates at the top; the other has half the choke."""
    return _result(
        metal_level_m=0.1,
        gating_ratio=_INGATE_CHOKE,
        ingates=(IngateInput(_LEFT), IngateInput((0.2, 0.05, 0.1))),
    )


_CASES: tuple[Callable[[], Result[GatingCalculation]], ...] = (
    _result,
    _without_sources,
    _unverified_limit,
    _low_metal,
    _chart_too_small,
    _areas_too_large,
    _ratio_areas_too_large,
    _open_ingates_too_narrow,
    _far_ingate,
)


class _Window:
    """A main window with only the panel, wired as the app wires the feeding zone panel."""

    def __init__(self, app: QApplication) -> None:
        self._app = app
        self.switcher = LanguageSwitcher(app)
        self.window = QMainWindow()
        self.window.setCentralWidget(QWidget())
        self.field_panel = FieldPanel(self.window)
        self.field_panel.hide()
        self.panel = GatingResultPanel(self.window)
        self.window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.panel)
        self.panel.warning_text = self.field_panel.warning_message
        for panel in (self.panel, self.field_panel):
            panel.decimal_point = lambda: language_decimal_point(self.switcher.language)

    def set_language(self, language: str) -> None:
        self.switcher.set_language(language)
        self.settle()

    def show(self, width: int, height: int) -> None:
        self.window.resize(width, height)
        self.window.show()
        self.settle()

    def settle(self) -> None:
        for _ in range(_SETTLE_PASSES):
            self._app.processEvents()


@pytest.fixture
def shown(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[_Window]:
    window = _Window(qapp)
    window.settle()
    yield window
    # The window is really deleted, and before the language changes: every window that is left
    # alive is translated and laid out again at each change of the language in a later test.
    try:
        dispose_window(qapp, window.window)
    finally:
        window.set_language("en")


@pytest.fixture
def panel(shown: _Window) -> GatingResultPanel:
    return shown.panel


def _cells(table: QTableWidget) -> list[list[str]]:
    """The texts of the rows; a cell without an item (in a spanned heading) is empty."""
    rows = []
    for row in range(table.rowCount()):
        items = [table.item(row, column) for column in range(table.columnCount())]
        rows.append(["" if item is None else item.text() for item in items])
    return rows


def _headers(table: QTableWidget) -> list[str]:
    items = [table.horizontalHeaderItem(column) for column in range(table.columnCount())]
    return ["" if item is None else item.text() for item in items]


def _warning_lines(panel: GatingResultPanel) -> list[str]:
    return [line for line in panel.warnings_label.full_text().splitlines() if line[:1] == "•"]


# -- labels ----------------------------------------------------------------------------


def _labels(panel: GatingResultPanel) -> dict[str, str]:
    """The label of every name the rows can hold; an unknown one raises ``KeyError``."""
    labels: dict[str, str] = {f"quantity {q}": panel.quantity_label(q) for q in GatingQuantity}
    labels |= {f"group {g}": panel.group_label(g) for g in GatingRowGroup}
    labels |= {f"reason {r}": panel.missing_sizing_text(r) for r in MissingSizing}
    labels |= {f"method {m}": panel.pour_time_method_text(m) for m in PourTimeMethod}
    labels |= {f"element {e}": panel.choke_element_text(e.value) for e in rules.GatingElement}
    labels |= {f"filter {c}": panel.filter_criterion_text(c.value) for c in rules.FilterCriterion}
    return labels


def test_every_name_of_the_rows_has_an_english_and_a_polish_label(shown: _Window) -> None:
    english = _labels(shown.panel)
    shown.set_language("pl")
    polish = _labels(shown.panel)
    assert all(text.strip() for text in (*english.values(), *polish.values()))
    assert [name for name in english if english[name] == polish[name]] == []


def test_polish_keeps_a_validated_model_apart_from_a_verified_source(shown: _Window) -> None:
    # Validation compares the model with measurements; "verified" ("zweryfikowane") is the
    # word for the source of the velocity limit, in the warnings of the same panel.
    shown.set_language("pl")
    text = shown.panel.validation_text()
    assert text.startswith("Ten model nie został zwalidowany pomiarami rzeczywistych zalewań.")
    assert "zweryfikowan" not in text


@pytest.mark.parametrize("language", ["en", "pl"])
def test_no_two_names_share_a_label(shown: _Window, language: str) -> None:
    shown.set_language(language)
    panel = shown.panel
    for labels in (
        [panel.quantity_label(quantity) for quantity in GatingQuantity],
        [panel.group_label(group) for group in GatingRowGroup],
        [panel.pour_time_method_text(method) for method in PourTimeMethod],
        [panel.choke_element_text(element.value) for element in rules.GatingElement],
        [panel.filter_criterion_text(criterion.value) for criterion in rules.FilterCriterion],
    ):
        assert len(set(labels)) == len(labels)


def test_the_warning_quantities_are_those_of_the_rules() -> None:
    own = {
        name: value
        for name, value in vars(gating_result_panel).items()
        if name.endswith("_QUANTITY") and hasattr(rules, name)
    }
    assert own
    assert own == {name: getattr(rules, name) for name in own}
    # These belong to checks that the calculation does not make (see the workflow module) ...
    not_called = {
        "RISER_TOP_QUANTITY",
        "FILTER_POSITION_QUANTITY",
        "VELOCITY_REDUCER_QUANTITY",
        "RUNNER_TYPE_QUANTITY",
    }
    # ... and this one is translated by the field panel.
    elsewhere = {"CASTING_HEIGHT_ABOVE_GATE_QUANTITY"}
    of_rules = {name for name in vars(rules) if name.endswith("_QUANTITY")}
    assert of_rules - set(own) == not_called | elsewhere


# -- the result ------------------------------------------------------------------------


def test_the_value_table_shows_every_row_with_its_label_value_and_unit(
    panel: GatingResultPanel,
) -> None:
    result = _result()
    panel.set_result(result)
    expected = []
    rows = gating_rows(result.value)
    for group in GatingRowGroup:
        expected.append([panel.group_label(group), "", ""])
        for row in rows.group(group):
            unit = {"cm2": "cm²", "cm3/s": "cm³/s"}.get(row.cell.unit, row.cell.unit)
            expected.append([panel.row_label(row), row.cell.text, unit])
    cells = _cells(panel.value_table)
    assert cells == expected
    # A few of them by hand (the numbers of test_gating_rows.py).
    assert ["Effective head from the real shape", "145.7", "mm"] in cells
    assert ["Riser mass, no. 2", "1.6", "kg"] in cells
    assert ["Mean volume flow", "446.4", "cm³/s"] in cells
    assert ["Choke area", "5.23", "cm²"] in cells
    assert ["Yield", "64", "%"] in cells


def test_the_literature_values_are_marked_as_a_comparison(shown: _Window) -> None:
    shown.panel.set_result(_result())

    def marked(mark: str) -> list[str]:
        return [row[0] for row in _cells(shown.panel.value_table) if mark in row[0]]

    assert marked("comparison") == [
        "Literature effective head (for comparison only)",
        "Choke area from the literature effective head (for comparison only)",
        "Choke area over that from the literature effective head (for comparison only)",
    ]
    shown.set_language("pl")
    assert len(marked("tylko do porównania")) == 3


def test_the_ingate_table_and_an_exceeded_limit_in_words(panel: GatingResultPanel) -> None:
    ingates = (IngateInput(_LEFT, 4.0e-4), IngateInput((0.2, 0.05, 0.05), 8.0e-4))
    panel.set_result(_result(ingates=ingates, flow_split=(0.5, 0.5)))
    # Half of 446.4 cm3/s through 4 cm2 and through 8 cm2.
    assert _cells(panel.ingate_table) == [
        ["1", "0", "0", "4", "223.2", "0.558", "0.5", "above the limit"],
        ["2", "0", "50", "8", "223.2", "0.279", "0.5", "within the limit"],
    ]
    assert "• Ingate 1: the velocity of 0.558 m/s is above the limit of 0.5 m/s." in (
        _warning_lines(panel)
    )


def test_the_ingate_table_says_how_far_each_point_was_moved(shown: _Window) -> None:
    # 0.25 m beside the casting, and 0.5 mm: both are moved to the side face without a warning.
    panel = shown.panel
    ingates = (IngateInput((-0.25, 0.05, 0.0)), IngateInput((0.2005, 0.05, 0.0)))
    result = _result(ingates=ingates)
    assert result.warnings == _result().warnings
    panel.set_result(result)
    column = _headers(panel.ingate_table).index("Moved\n(mm)")
    assert [row[column] for row in _cells(panel.ingate_table)] == ["250", "0.5"]
    assert "distance of the entered point from the casting surface" in panel.ingates_text()
    shown.set_language("pl")
    assert _headers(panel.ingate_table)[column] == "Odstęp\n(mm)"
    assert [row[column] for row in _cells(panel.ingate_table)] == ["250", "0,5"]
    assert "odległość podanego punktu od powierzchni odlewu" in panel.ingates_text()


def test_the_ingate_headers_have_the_units_of_the_rows(panel: GatingResultPanel) -> None:
    result = _result()
    panel.set_result(result)
    ingate = gating_rows(result.value).ingates[0]
    cells = (
        ingate.snap_distance,
        ingate.level_above_gate,
        ingate.area,
        ingate.flow,
        ingate.velocity,
        ingate.velocity_limit,
    )
    units = [header.partition("\n")[2] for header in _headers(panel.ingate_table)[1:7]]
    ascii_units = [unit.replace("²", "2").replace("³", "3") for unit in units]
    assert ascii_units == [f"({cell.unit})" for cell in cells]


def test_the_notes_on_validation_and_storage_are_always_shown(shown: _Window) -> None:
    shown.show(900, 700)
    for result in (None, _result()):
        shown.panel.set_result(result)
        assert "not validated against measured pours" in shown.panel.validation_label.text()
        assert "Not stored in the project" in shown.panel.stored_label.text()
        assert shown.panel.validation_label.isVisible()
        assert shown.panel.stored_label.isVisible()


def test_the_methods_and_the_criterion_are_named(panel: GatingResultPanel) -> None:
    panel.set_result(_result())
    summary = panel.summary_label.text()
    assert "Pour time: from the square root of the mass." in summary
    assert "Choke by the gating ratio: sprue bottom." in summary
    assert "The filter area follows from the filter capacity." in summary
    panel.set_result(_result(pour_time=ManualPourTime(pour_time_s=12.5), filters=None))
    summary = panel.summary_label.text()
    assert "Pour time: entered by the engineer." in summary
    assert "filter" not in summary
    assert [panel.group_label(GatingRowGroup.FILTERS), "", ""] not in _cells(panel.value_table)


def test_the_choke_of_entered_ingates_stands_with_its_warning(panel: GatingResultPanel) -> None:
    panel.set_result(_result(ingates=_SMALL_INGATES))
    lines = panel.summary_label.text().splitlines()
    choke = lines.index("Choke by the gating ratio: sprue bottom.")
    assert lines[choke + 1].startswith(
        "The entered ingate areas change this: another element can be the smallest, or the choke "
        "has another size. With the entered ingate areas"
    )
    panel.set_result(_result())
    assert "another element" not in panel.summary_label.text()


_ENTERED_AREAS = {
    "en": (
        "With the entered ingate areas, {total} cm² in total, the smallest element of the gating "
        "system is {side} than the calculated choke of {choke} cm², so at the calculated "
        "effective head the flow is {flow} than the calculated flow."
    ),
    "pl": (
        "Przy podanych polach przekroju wlewów doprowadzających, łącznie {total} cm², najmniejszy "
        "element układu wlewowego ma przekrój {side} niż przekrój obliczonej zwężki, {choke} cm², "
        "więc przy obliczonej efektywnej wysokości ciśnienia metalostatycznego przepływ jest "
        "{flow} niż obliczony."
    ),
}


@pytest.mark.parametrize(
    ("language", "area_m2", "total", "choke", "side", "flow"),
    [
        ("en", 1.0e-4, "2", "4.79359", "narrower", "smaller"),
        ("en", 9.0e-4, "18", "4.79359", "wider", "larger"),
        ("pl", 1.0e-4, "2", "4,79359", "mniejszy", "mniejszy"),
        ("pl", 9.0e-4, "18", "4,79359", "większy", "większy"),
    ],
)
def test_entered_ingates_too_small_or_too_large_are_told_apart(
    shown: _Window,
    language: str,
    area_m2: float,
    total: str,
    choke: str,
    side: str,
    flow: str,
) -> None:
    """The choke is at the ingates, so that areas above it change it too.

    Without risers 21 kg are poured instead of 25 kg, and the choke is sqrt(21 / 25) of that with
    them, 5.23024 cm2.
    """
    ingates = (IngateInput(_LEFT, area_m2), IngateInput(_RIGHT, area_m2))
    shown.set_language(language)
    shown.panel.set_result(
        _result(gating_ratio=_INGATE_CHOKE, ingates=ingates, riser_volumes_m3=())
    )
    sentence = _ENTERED_AREAS[language].format(total=total, choke=choke, side=side, flow=flow)
    assert f"• {sentence}" in _warning_lines(shown.panel)
    assert sentence in shown.panel.summary_label.text()


_OPEN_ENTERED_AREAS = {
    "en": _ENTERED_AREAS["en"].replace(
        "the entered ingate areas", "the entered areas of the ingates below the metal level"
    ),
    "pl": _ENTERED_AREAS["pl"].replace(
        "doprowadzających,", "doprowadzających leżących poniżej poziomu metalu,"
    ),
}


@pytest.mark.parametrize(
    ("language", "area_m2", "total", "side", "flow"),
    [
        ("en", 2.0e-4, "4", "narrower", "smaller"),
        ("en", 9.0e-4, "18", "wider", "larger"),
        ("pl", 2.0e-4, "4", "mniejszy", "mniejszy"),
        ("pl", 9.0e-4, "18", "większy", "większy"),
    ],
)
def test_the_total_of_entered_areas_says_that_a_left_out_ingate_is_not_in_it(
    shown: _Window, language: str, area_m2: float, total: str, side: str, flow: str
) -> None:
    """Two open ingates of ``area_m2``; the 6 cm2 of the one above the metal do not count."""
    above = IngateInput((0.1, 0.05, 0.09), 6.0e-4)
    ingates = (IngateInput(_LEFT, area_m2), above, IngateInput(_RIGHT, area_m2))
    result = _result(metal_level_m=0.08, gating_ratio=_INGATE_CHOKE, ingates=ingates)
    (warning,) = [w for w in result.warnings if w.quantity == ENTERED_INGATE_AREA_QUANTITY]
    assert warning.valid_range is not None
    choke = f"{warning.valid_range.min * 1e4:.6g}"
    shown.set_language(language)
    shown.panel.set_result(result)
    sentence = _OPEN_ENTERED_AREAS[language].format(
        total=total,
        choke=choke.replace(".", ",") if language == "pl" else choke,
        side=side,
        flow=flow,
    )
    assert f"• {sentence}" in _warning_lines(shown.panel)
    assert sentence in shown.panel.summary_label.text()


_OPEN_AREAS = {
    "en": (
        "The ingates below the metal level, with their areas from the gating ratio {total} cm² in "
        "total, are narrower than the calculated choke of {choke} cm². They are the smallest "
        "element of the gating system, because the choke by the gating ratio counts all ingates, "
        "also those left out. At the calculated effective head the flow is smaller than the "
        "calculated flow, for which the ingate velocities are given."
    ),
    "pl": (
        "Wlewy doprowadzające leżące poniżej poziomu metalu, o polach przekroju wynikających z "
        "przełożenia układu, łącznie {total} cm², mają przekrój mniejszy niż przekrój obliczonej "
        "zwężki, {choke} cm². Są najmniejszym elementem układu wlewowego, bo zwężka według "
        "przełożenia układu uwzględnia wszystkie wlewy doprowadzające, także pominięte. Przy "
        "obliczonej efektywnej wysokości ciśnienia metalostatycznego przepływ jest mniejszy niż "
        "obliczony, dla którego podano prędkości we wlewach doprowadzających."
    ),
}


@pytest.mark.parametrize(
    ("language", "total", "choke"),
    [
        ("en", "6.31345", "12.6269"),
        ("pl", "6,31345", "12,6269"),
    ],
)
def test_ratio_ingates_that_are_left_and_too_narrow_are_shown_with_both_areas(
    shown: _Window, language: str, total: str, choke: str
) -> None:
    """25 kg in 8 s are 25 / (7000 * 8) = 4.4642857e-4 m3/s. With H = C = 0.1 m the effective head
    is 0.025 m, so the choke is that flow over 0.5 sqrt(0.5) m/s, 12.6269 cm2; half of it is left.
    """
    shown.set_language(language)
    shown.panel.set_result(_open_ingates_too_narrow())
    sentence = _OPEN_AREAS[language].format(total=total, choke=choke)
    assert f"• {sentence}" in _warning_lines(shown.panel)
    lines = shown.panel.summary_label.text().splitlines()
    index = lines.index(sentence)
    # It stands below the choke by the gating ratio.
    assert index > 0
    assert shown.panel.choke_element_text("ingate") in lines[index - 1]


def test_open_ingates_next_to_the_choke_do_not_read_as_the_choke(panel: GatingResultPanel) -> None:
    choke_m2 = 5.23e-4
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=OPEN_INGATE_AREA_QUANTITY,
        value=choke_m2 * (1.0 - 1e-7),
        valid_range=ValidityRange(min=choke_m2, max=float("inf"), unit="m2"),
        message="English message",
    )
    panel.set_result(_result().with_warnings(warning))
    # 5.23 (1 - 1e-7) = 5.229999477: 5.23 with six digits, 5.229999 with seven.
    assert "ratio 5.229999 cm² in total" in _warning_lines(panel)[-1]
    assert "calculated choke of 5.23 cm²" in _warning_lines(panel)[-1]


_PARTIAL_FILL = {
    "en": (
        "• The metal level is too low to fill the casting, but the poured mass is that of the "
        "whole casting."
    ),
    "pl": (
        "• Poziom metalu jest za niski, aby wypełnić cały odlew, a masa zalewana dotyczy całego "
        "odlewu."
    ),
}


@pytest.mark.parametrize(
    ("language", "levels_m", "has_pour_time", "effect"),
    [
        (
            "en",
            (0.0, 0.09),
            True,
            " At the calculated effective head the choke, the flow and the ingate velocities are "
            "larger than needed to fill the part that fills in the pour time.",
        ),
        (
            "en",
            (0.09, 0.09),
            True,
            " At the calculated effective head the choke and the flow are larger than needed to "
            "fill the part that fills in the pour time.",
        ),
        ("en", (0.0, 0.09), False, ""),
        (
            "pl",
            (0.0, 0.09),
            True,
            " Przy obliczonej efektywnej wysokości ciśnienia metalostatycznego "
            "zwężka, przepływ i prędkości we wlewach doprowadzających są większe, niż potrzeba, "
            "aby w czasie zalewania wypełnić tę część odlewu, która się wypełnia.",
        ),
        (
            "pl",
            (0.09, 0.09),
            True,
            " Przy obliczonej efektywnej wysokości ciśnienia metalostatycznego "
            "zwężka i przepływ są większe, niż potrzeba, aby w czasie zalewania wypełnić tę część "
            "odlewu, która się wypełnia.",
        ),
        ("pl", (0.09, 0.09), False, ""),
    ],
)
def test_a_partial_fill_names_only_what_the_result_has(
    shown: _Window, language: str, levels_m: tuple[float, float], has_pour_time: bool, effect: str
) -> None:
    ingates = tuple(IngateInput((x, 0.05, z)) for x, z in zip((0.0, 0.2), levels_m, strict=True))
    changes = {} if has_pour_time else {"pour_time": _CHART_TOO_SMALL}
    shown.set_language(language)
    shown.panel.set_result(_result(metal_level_m=0.08, ingates=ingates, **changes))
    assert f"{_PARTIAL_FILL[language]}{effect}" in _warning_lines(shown.panel)


def test_entered_ingates_below_a_choke_at_the_sprue_name_the_choke(
    panel: GatingResultPanel,
) -> None:
    """The range is then open above, and its lower end is the choke."""
    result = _result(ingates=_SMALL_INGATES, riser_volumes_m3=())
    (warning,) = [w for w in result.warnings if w.quantity == ENTERED_INGATE_AREA_QUANTITY]
    assert warning.valid_range is not None
    assert warning.valid_range.max == float("inf")
    panel.set_result(result)
    sentence = _ENTERED_AREAS["en"].format(
        total="2", choke="4.79359", side="narrower", flow="smaller"
    )
    assert f"• {sentence}" in _warning_lines(panel)


def test_entered_ingates_next_to_the_choke_do_not_read_as_the_choke(
    panel: GatingResultPanel,
) -> None:
    choke_m2 = 5.23e-4
    warning = _entered_area_warning(
        choke_m2 * (1.0 + 1e-7), ValidityRange(min=choke_m2, max=choke_m2, unit="m2")
    )
    panel.set_result(_result().with_warnings(warning))
    assert "areas, 5.230001 cm² in total" in _warning_lines(panel)[-1]
    assert "wider than the calculated choke of 5.23 cm²" in _warning_lines(panel)[-1]


@pytest.mark.parametrize(
    ("value", "valid_range"),
    [
        (None, ValidityRange(min=5.0e-4, max=5.0e-4, unit="m2")),
        (2.0e-4, None),
        (None, None),
        # Inside the range: neither direction can be said.
        (5.0e-4, ValidityRange(min=5.0e-4, max=5.0e-4, unit="m2")),
    ],
)
def test_entered_ingates_without_a_direction_keep_the_general_sentence(
    panel: GatingResultPanel, value: float | None, valid_range: ValidityRange | None
) -> None:
    panel.set_result(_result().with_warnings(_entered_area_warning(value, valid_range)))
    assert _warning_lines(panel)[-1] == (
        "• With the entered ingate areas the smallest element of the gating system is not the "
        "calculated choke, so at the calculated effective head the flow is not the calculated flow."
    )


_ABOVE_SURFACE = {
    "en": (
        "• The entered areas of all ingates together, {total} cm², are larger than the whole "
        "surface of the casting, {surface} cm². Ingates of this size cannot exist: check the unit "
        "in which the areas were entered (cm² in the input panel, m² in the input file). An "
        "ingate velocity calculated from a wrong area, and its velocity check, have no meaning "
        "until the areas are corrected."
    ),
    "pl": (
        "• Podane pola przekroju wszystkich wlewów doprowadzających, łącznie {total} cm², są "
        "większe niż cała powierzchnia odlewu, {surface} cm². Wlewy doprowadzające tej wielkości "
        "nie mogą istnieć: sprawdź jednostkę, w której podano pola przekroju (cm² w panelu danych "
        "układu wlewowego, m² w pliku danych). Prędkość we wlewie doprowadzającym obliczona z "
        "błędnego pola i jej ocena nie mają znaczenia, dopóki pola nie zostaną poprawione."
    ),
}


_RATIO_ABOVE_SURFACE = {
    "en": (
        r"• The areas of all ingates together from the gating ratio, (?P<total>[\d.]+) cm², are "
        r"larger than the whole surface of the casting, 1000 cm²\. .*above all the riser volumes"
    ),
    "pl": (
        r"• Pola przekroju wszystkich wlewów doprowadzających wynikające z przełożenia układu, "
        r"łącznie (?P<total>[\d,]+) cm², są większe niż cała powierzchnia odlewu, 1000 cm²\. "
        r".*przede wszystkim objętości nadlewów"
    ),
}


@pytest.mark.parametrize("language", ["en", "pl"])
def test_areas_of_the_ratio_larger_than_the_casting_are_shown_with_both_areas(
    shown: _Window, language: str
) -> None:
    """The box has 1000 cm2 of surface."""
    result = _ratio_areas_too_large()
    (warning,) = [w for w in result.warnings if w.quantity == "ratio_ingate_area_on_casting_m2"]
    assert warning.value is not None
    shown.set_language(language)
    shown.panel.set_result(result)
    (line,) = [text for text in _warning_lines(shown.panel) if "1000 cm²" in text]
    found = re.match(_RATIO_ABOVE_SURFACE[language], line)
    assert found is not None, line
    shown_cm2 = float(found["total"].replace(",", "."))
    assert shown_cm2 == pytest.approx(warning.value * 1e4, rel=1e-3)


@pytest.mark.parametrize("language", ["en", "pl"])
def test_entered_areas_larger_than_the_casting_are_shown_with_both_areas(
    shown: _Window, language: str
) -> None:
    """The box has 2 (20 * 10 + 20 * 10 + 10 * 10) = 1000 cm2; 5 and 6 m2 are 110000 cm2."""
    ingates = (IngateInput(_LEFT, 5.0), IngateInput(_RIGHT, 6.0))
    shown.set_language(language)
    shown.panel.set_result(_result(ingates=ingates))
    assert _ABOVE_SURFACE[language].format(total="110000", surface="1000") in _warning_lines(
        shown.panel
    )


def test_areas_too_large_for_the_casting_and_the_choke_give_both_sentences(
    panel: GatingResultPanel,
) -> None:
    ingates = (IngateInput(_LEFT, 5.0), IngateInput(_RIGHT, 6.0))
    panel.set_result(_result(gating_ratio=_INGATE_CHOKE, ingates=ingates))
    lines = _warning_lines(panel)
    surface = lines.index(_ABOVE_SURFACE["en"].format(total="110000", surface="1000"))
    assert lines[surface + 1].startswith("• With the entered ingate areas, 110000 cm² in total, ")
    # The line below the choke is about the choke alone.
    assert "whole surface" not in panel.summary_label.text()


def test_without_a_sizing_the_rows_that_exist_and_the_reason(panel: GatingResultPanel) -> None:
    panel.set_result(_result(pour_time=_CHART_TOO_SMALL))
    summary = panel.summary_label.text()
    assert summary.startswith("The pour time chart does not cover the mass")
    assert "Pour time:" not in summary
    assert "Choke by the gating ratio" not in summary
    headings = [row[0] for row in _cells(panel.value_table) if row[1:] == ["", ""]]
    assert headings == ["Levels and heights", "Effective head", "Masses"]
    assert ["Gross poured mass", "25", "kg"] in _cells(panel.value_table)
    assert _cells(panel.ingate_table) == [
        ["1", "0", "0", *[MISSING] * 5],
        ["2", "0", "0", *[MISSING] * 5],
    ]
    assert (
        "• The mass of 25 kg is outside the pour time chart, which covers 1 to 20 kg, and a "
        "chart is never extrapolated."
    ) in _warning_lines(panel)


# -- warnings --------------------------------------------------------------------------


@pytest.mark.parametrize("case", _CASES)
@pytest.mark.parametrize("language", ["en", "pl"])
def test_every_warning_is_shown_in_the_ui_language(
    shown: _Window, case: Callable[[], Result[GatingCalculation]], language: str
) -> None:
    result = case()
    assert result.warnings
    shown.set_language(language)
    shown.panel.set_result(result)
    lines = _warning_lines(shown.panel)
    assert len(lines) == len(result.warnings)
    assert len(set(lines)) == len(lines)
    text = shown.panel.warnings_label.full_text()
    assert [w.message for w in result.warnings if w.message in text] == []
    assert str(len(result.warnings)) in shown.panel.summary_label.text().splitlines()[-1]


def test_the_cases_cover_every_warning_of_the_rules_that_the_calculation_gives() -> None:
    given = {warning.quantity for case in _CASES for warning in case().warnings}
    own = {
        value
        for name, value in vars(gating_result_panel).items()
        if name.endswith("_QUANTITY") and isinstance(value, str)
    }
    assert own - given == set()


def test_the_sentences_of_the_rules_have_the_right_names_and_numbers(
    panel: GatingResultPanel,
) -> None:
    def source(parameter: str) -> str:
        return f"• Given without a source: {parameter}. The result has low confidence."

    panel.set_result(_without_sources())
    lines = _warning_lines(panel)
    expected = {
        source("density of the liquid metal, 7000 kg/m³"),
        source("density of the solid metal, 8000 kg/m³"),
        source("pour time coefficient, 1.6 s/√kg"),
        source("loss coefficient, 0.5"),
        source("gravitational acceleration, 10 m/s²"),
        source("gating ratio"),
        source("ingate velocity limit, 0.25 m/s"),
        source("filter capacity, 10000 kg/m²"),
        source("ratio of the filter area to the choke area, 4"),
    }
    assert expected - set(lines) == set()
    assert [line for line in lines if "Given without" in line and line not in expected] == []
    # A limit without a source is not also named as unverified (issue #3044).
    unverified = (
        "• The ingate velocity limit of 0.25 m/s has no verified source for this alloy family, so "
        "the velocity check has low confidence."
    )
    assert unverified not in lines
    panel.set_result(_unverified_limit())
    assert unverified in _warning_lines(panel)
    panel.set_result(_low_metal())
    text = panel.warnings_text()
    assert "above the reference gate level is 0.8, below 1.5." in text
    assert "the metal head is 80 mm, and the top is 100 mm above" in text


def test_a_filter_with_the_choke_at_the_ingates(panel: GatingResultPanel) -> None:
    ratio = GatingRatioInput(
        ratio=(2.0, 1.5, 1.0), system_type="pressurized", source_keys=("FakeRatio2000",)
    )
    panel.set_result(_result(gating_ratio=ratio))
    assert "Choke by the gating ratio: ingates (their total area)." in panel.summary_label.text()
    assert "With a filter the sprue bottom must remain the choke." in panel.warnings_text()


def test_the_warnings_of_the_loss_coefficient_are_not_those_of_a_calibration(
    panel: GatingResultPanel,
) -> None:
    panel.set_result(_without_sources())
    text = panel.warnings_text()
    assert "loss coefficient, 0.5. The result has low confidence." in text
    assert (
        "The loss coefficient of 0.5 is outside the validity range stated with it, 0.6 to" in text
    )
    assert "calibration" not in text
    # A code the panel does not know keeps its message and is not handed to the window either.
    odd = RuleWarning(
        code=WarningCode.NON_FINITE, quantity="loss_coefficient", value=0.5, message="odd message"
    )
    panel.set_result(_result().with_warnings(odd))
    assert _warning_lines(panel)[-1] == "• odd message"


def test_each_ingate_of_a_warning_is_named(panel: GatingResultPanel) -> None:
    # Two equal velocities above the limit, and an ingate above the metal level between them.
    first, last = _SMALL_INGATES
    above = IngateInput((0.2, 0.05, 0.09), 1.0e-4)
    panel.set_result(_result(metal_level_m=0.08, ingates=(first, above, last)))
    lines = _warning_lines(panel)
    assert [line[:11] for line in lines if "is above the limit" in line] == [
        "• Ingate 1:",
        "• Ingate 3:",
    ]
    (line,) = [line for line in lines if "at the metal level or above it" in line]
    assert line.startswith("• Ingate 2:")
    assert "left out" in line
    # Its row stays, with its distance and its level only.
    assert _cells(panel.ingate_table)[1] == ["2", "0", "90", *[MISSING] * 4, "left out"]


def test_a_head_next_to_the_top_does_not_read_as_the_top(panel: GatingResultPanel) -> None:
    panel.set_result(_result(metal_level_m=0.1 - 1e-10))
    (line,) = [line for line in _warning_lines(panel) if "cannot fill" in line]
    assert "the metal head is 99.9999999 mm, and the top is 100 mm" in line


def test_an_open_end_of_a_range_is_infinity(panel: GatingResultPanel) -> None:
    loss = LossCoefficientInput(
        value=0.5,
        source_keys=("FakeMu2000",),
        valid_range=ValidityRange(min=0.6, max=float("inf"), unit="1"),
        effective_head_method="fill_profile",
    )
    panel.set_result(_result(loss_coefficient=loss))
    assert "stated with it, 0.6 to ∞." in panel.warnings_text()


def test_a_warning_nobody_translates_keeps_its_message_as_plain_text(
    panel: GatingResultPanel,
) -> None:
    message = "<b>new</b> warning of " + "x" * 400
    odd = RuleWarning(code=WarningCode.LOW_CONFIDENCE, quantity="new", message=message)
    panel.set_result(_result().with_warnings(odd))
    width = panel.scroll_area.minimumWidth()
    assert _warning_lines(panel)[-1] == f"• {message}"
    assert panel.warnings_label.textFormat() is Qt.TextFormat.PlainText
    panel.warning_text = None
    panel.set_result(_result())
    assert _warning_lines(panel) == [f"• {warning.message}" for warning in _result().warnings]
    assert panel.scroll_area.minimumWidth() == width


def test_no_warnings(panel: GatingResultPanel) -> None:
    panel.set_result(_result(riser_volumes_m3=()))
    assert panel.warnings_label.full_text() == "No warnings."
    assert "Number of warnings" not in panel.summary_label.text()


# -- language and clearing -------------------------------------------------------------


def _all_texts(panel: GatingResultPanel) -> list[str]:
    tables = (panel.value_table, panel.ingate_table)
    return [
        panel.windowTitle(),
        panel.validation_label.text(),
        panel.stored_label.text(),
        *panel.summary_label.text().splitlines(),
        panel.ingates_label.text(),
        *panel.warnings_label.full_text().splitlines(),
        *(table.accessibleName() for table in tables),
        *(text for table in tables for text in _headers(table)),
        *(row[0] for row in _cells(panel.value_table)),
        *(row[-1] for row in _cells(panel.ingate_table)),
    ]


def test_all_texts_and_the_decimal_separator_follow_the_language(shown: _Window) -> None:
    panel = shown.panel
    panel.set_result(_without_sources())
    english = _all_texts(panel)
    assert ["Effective head from the real shape", "145.7", "mm"] in _cells(panel.value_table)

    shown.set_language("pl")
    polish = _all_texts(panel)
    assert len(polish) == len(english)
    same = {old for old, new in zip(english, polish, strict=True) if old == new}
    assert same == {"Limit\n(m/s)"}  # the same word in Polish
    assert ["Efektywna wysokość ciśnienia z rzeczywistego kształtu", "145,7", "mm"] in _cells(
        panel.value_table
    )
    assert _cells(panel.ingate_table)[0][5] == "0,4268"
    assert "Współczynnik wydatku 0,5 leży poza" in panel.warnings_text()

    shown.set_language("en")
    assert _all_texts(panel) == english


def test_clearing_the_panel_removes_the_old_result(shown: _Window) -> None:
    panel = shown.panel
    shown.show(900, 700)
    empty = _all_texts(panel)
    result = _without_sources()
    panel.set_result(result)
    assert panel.result is result
    assert panel.value_table.isVisible()

    panel.set_result(None)
    shown.settle()
    assert panel.result is None
    assert _all_texts(panel) == empty
    assert panel.summary_label.text() == "No gating calculation yet."
    assert panel.value_table.rowCount() == panel.ingate_table.rowCount() == 0
    assert panel.warnings_label.full_text() == panel.ingates_label.text() == ""
    for widget in (
        panel.value_table,
        panel.ingate_table,
        panel.ingates_label,
        panel.warnings_label,
    ):
        assert not widget.isVisible()


def test_a_new_result_replaces_the_old_one(panel: GatingResultPanel) -> None:
    panel.set_result(_result(pour_time=_CHART_TOO_SMALL))
    short = _cells(panel.value_table)
    panel.set_result(_result())
    assert len(_cells(panel.value_table)) > len(short)
    panel.set_result(_result(pour_time=_CHART_TOO_SMALL))
    assert _cells(panel.value_table) == short
    # Only the headings span the columns.
    for row, texts in enumerate(short):
        assert panel.value_table.columnSpan(row, 0) == (3 if texts[1:] == ["", ""] else 1)


# -- layout ----------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("case", _CASES)
def test_nothing_is_cut_off_in_a_small_window(
    shown: _Window, case: Callable[[], Result[GatingCalculation]], language: str
) -> None:
    panel = shown.panel
    shown.set_language(language)
    panel.set_result(case())
    shown.show(640, 400)
    body = panel.scroll_area.widget()
    assert body is not None
    # The panel scrolls, and only down: the body is as wide as the view.
    assert panel.scroll_area.verticalScrollBar().maximum() > 0
    assert body.width() <= panel.scroll_area.viewport().width()
    for label in (
        panel.validation_label,
        panel.stored_label,
        panel.summary_label,
        panel.ingates_label,
        panel.warnings_label,
    ):
        assert label.height() >= label.heightForWidth(label.width())
    for table in (panel.value_table, panel.ingate_table):
        # Every row and column is inside the table, so the table has nothing to scroll.
        assert table.verticalHeader().length() <= table.viewport().height()
        assert table.horizontalHeader().length() <= table.viewport().width()
        for column in range(1, table.columnCount()):
            assert table.columnWidth(column) >= table.sizeHintForColumn(column)
        for row in range(table.rowCount()):
            heading = table.columnSpan(row, 0) > 1  # one line, on the width of the table
            lowest = table.fontMetrics().height() if heading else table.sizeHintForRow(row)
            assert lowest <= table.rowHeight(row) <= lowest + _ROW_SLACK_PX
    # The last line of the warnings can be reached.
    bar = panel.scroll_area.verticalScrollBar()
    bar.setValue(bar.maximum())
    shown.settle()
    bottom = panel.warnings_label.mapTo(
        panel.scroll_area.viewport(), QPoint(0, panel.warnings_label.height())
    )
    assert bottom.y() <= panel.scroll_area.viewport().height()


def test_the_tables_follow_a_font_change(shown: _Window) -> None:
    panel = shown.panel
    shown.set_language("pl")
    panel.set_result(_without_sources())
    shown.show(640, 400)
    before = panel.ingate_table.minimumWidth()
    font = shown.window.font()
    font.setPointSizeF(1.7 * font.pointSizeF())
    shown.window.setFont(font)
    shown.settle()
    assert panel.ingate_table.minimumWidth() > before
    for table in (panel.value_table, panel.ingate_table):
        assert table.verticalHeader().length() <= table.viewport().height()
        assert table.horizontalHeader().length() <= table.viewport().width()
        for column in range(1, table.columnCount()):
            assert table.columnWidth(column) >= table.sizeHintForColumn(column)
            assert table.columnWidth(column) >= table.horizontalHeader().sectionSizeHint(column)


def test_the_tables_follow_the_width_of_the_panel(shown: _Window) -> None:
    panel = shown.panel
    shown.set_language("pl")
    panel.set_result(_result())
    shown.show(1200, 600)
    heights = []
    for width in (420, 800, 420):
        shown.window.resizeDocks([panel], [width], Qt.Orientation.Horizontal)
        shown.settle()
        heights.append(panel.value_table.height())
        assert panel.value_table.verticalHeader().length() <= panel.value_table.viewport().height()
    # Fewer labels wrap in a wide panel.
    assert heights[0] == heights[2] > heights[1]


def test_the_panel_follows_the_keyboard_through_a_table(shown: _Window) -> None:
    panel = shown.panel
    panel.set_result(_result())
    shown.show(640, 400)
    table = panel.value_table
    # The panel scrolls to the current cell only while the table has the focus, and that needs the
    # active window. Another window of the desktop can become active at any time, but Qt hears of
    # it only when it processes events: there must be none from here to the key.
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(shown.window)
    table.setFocus()
    assert table.hasFocus()
    assert panel.scroll_area.verticalScrollBar().value() == 0
    QTest.keyClick(table, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
    QTest.keyRelease(table, Qt.Key.Key_Shift)  # no modifier stays held
    shown.settle()
    item = table.currentItem()
    assert item is not None
    assert item.row() == table.rowCount() - 1
    rect = table.visualItemRect(item)
    viewport = panel.scroll_area.viewport()
    seen = QRect(table.viewport().mapTo(viewport, rect.topLeft()), rect.size())
    assert viewport.rect().top() <= seen.top()
    assert seen.bottom() <= viewport.rect().bottom()
