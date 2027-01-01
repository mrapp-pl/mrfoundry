"""The panel for the inputs of a gating calculation (needs Qt).

Every input is fictitious: round numbers that make the conversions easy to follow, not values of
a real alloy, foundry or filter, and source keys that name no real source.
"""

import dataclasses
import errno
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QWidget,
)

from mrfoundry.app import gating_input_panel
from mrfoundry.app.gating_input_file import (
    GatingInputFile,
    read_gating_input_file,
    write_gating_input_file,
)
from mrfoundry.app.gating_input_panel import GatingInputPanel
from mrfoundry.app.input_file_replacement import Unreadable, present_bytes, toml_comments
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.validity import ValidityRange
from mrfoundry.project import MoldOrientation
from mrfoundry.report.gating_words import (
    HEAD_METHOD_WORDS,
    MASS_BASIS_WORDS,
    MOLD_CLASS_WORDS,
    SYSTEM_TYPE_WORDS,
)
from mrfoundry.workflow import (
    ChartPourTime,
    FilterInput,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
)

pytestmark = pytest.mark.gui

_SETTLE_PASSES = 10
"""Event-loop passes after which the layout has its final sizes."""
_NOISE = 0.1 + 0.2
"""0.30000000000000004: a value that 15 digits round."""

_CHART = ChartPourTime(
    chart=PiecewiseLinearTable(x=(10.0, 20.0, 40.0), y=(4.0, 6.0, 12.0), x_unit="kg", y_unit="s"),
    mass_basis="casting",
    source_keys=("FakeChart2000",),
)
_FULL = GatingInputs(
    gate_level_m=-0.01,
    metal_level_m=0.2,
    density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
    density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000", "profile:fake@r1#density")),
    gating_mass_kg=5.0,
    loss_coefficient=LossCoefficientInput(
        value=0.5,
        source_keys=("FakeMu2000",),
        valid_range=ValidityRange(min=0.4, max=0.6, unit="1"),
        effective_head_method="two_heights",
    ),
    gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
    mold_class="permanent",
    pour_time=SqrtMassPourTime(
        coefficient_s_per_sqrt_kg=SourcedValue(1.6, ("FakeS2000",)), mass_basis="gross_poured"
    ),
    gating_ratio=GatingRatioInput(
        ratio=(1.0, 2.0, 3.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
    ),
    velocity_limit=VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.9, ("FakeLimit2000",)), verified=True
    ),
    ingates=(IngateInput((0.0, 0.05, -0.02), 0.0005), IngateInput((0.2, 0.05, 0.0), 0.0006)),
    riser_volumes_m3=(0.0003, 0.0002),
    flow_split=(0.25, 0.75),
    filters=FilterInput(
        count=2,
        capacity_kg_per_m2=SourcedValue(10_000.0, ("FakeFilter2000",)),
        filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)),
    ),
)
_SMALL = dataclasses.replace(
    _FULL,
    loss_coefficient=LossCoefficientInput(value=0.5, source_keys=()),
    pour_time=ManualPourTime(pour_time_s=12.0),
    velocity_limit=VelocityLimitInput(velocity_limit_m_per_s=SourcedValue(0.9, ()), verified=False),
    ingates=(IngateInput((0.0, 0.05, 0.0)),),
    riser_volumes_m3=(),
    flow_split=None,
    filters=None,
)
"""Every optional part left out."""
_ROUNDED = dataclasses.replace(
    _FULL,
    gate_level_m=-_NOISE,
    metal_level_m=1 / 3,
    density_liquid_kg_per_m3=SourcedValue(7000 + 1e-12, ()),
    gating_mass_kg=1e-20,
    pour_time=dataclasses.replace(
        _CHART,
        chart=PiecewiseLinearTable(x=(_NOISE, 1.0), y=(1 / 3, 1e300), x_unit="kg", y_unit="s"),
    ),
    ingates=(IngateInput((_NOISE, 1 / 7, -1 / 3), 1 / 7e4), IngateInput((1e-19, 0.0, 0.0), 1e-9)),
    riser_volumes_m3=(1 / 3e3,),
    flow_split=(1 / 3, 1 - 1 / 3),
)
"""Values with more digits than a field shows."""
_CASES = {
    "full": _FULL,
    "chart": dataclasses.replace(_FULL, pour_time=_CHART),
    "small": _SMALL,
    "rounded": _ROUNDED,
}


def _write(path: Path, inputs: GatingInputs, **changes: Any) -> Path:
    values = {field.name: getattr(inputs, field.name) for field in dataclasses.fields(inputs)}
    write_gating_input_file(GatingInputFile(path=path, **(values | changes)))
    return path


class _Window:
    """A main window with only the panel, wired as the app wires its panels."""

    def __init__(self, app: QApplication) -> None:
        self._app = app
        self.switcher = LanguageSwitcher(app)
        self.window = QMainWindow()
        self.window.setCentralWidget(QWidget())
        self.panel = GatingInputPanel(self.window)
        self.window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.panel)
        self.panel.decimal_point = lambda: language_decimal_point(self.switcher.language)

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


class _Dialogs:
    """Answers the dialogs of the panel and records what they said."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answer = QMessageBox.StandardButton.Cancel
        self.chosen = ""
        self.questions: list[str] = []
        self.buttons: list[tuple[Any, ...]] = []
        """The buttons that each question offered, and the default one."""
        self.errors: list[str] = []
        self.formats: list[Qt.TextFormat] = []
        self.losses: list[str] = []
        """The questions before a file is replaced that name what would be lost."""
        self.loss_answers: list[QMessageBox.ButtonRole] = []
        """The answers to them, in order; Cancel when there is none left."""
        self._clicked: QAbstractButton | None = None
        self.while_asking: Callable[[], object] = lambda: None
        self.file_dialogs = 0
        self.filters: list[str] = []
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self._message(box))
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: self._clicked)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", self._file)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", self._file)

    def _message(self, box: QMessageBox) -> None:
        self.formats.append(box.textFormat())
        if not box.buttons():
            self.errors.append(box.text())
            return
        self.losses.append(box.text())
        cancel = box.button(QMessageBox.StandardButton.Cancel)
        assert box.defaultButton() is cancel
        assert box.escapeButton() is cancel
        role = self.loss_answers.pop(0) if self.loss_answers else QMessageBox.ButtonRole.RejectRole
        (self._clicked,) = (button for button in box.buttons() if box.buttonRole(button) == role)
        self.while_asking()

    def _question(self, *args: Any) -> QMessageBox.StandardButton:
        self.questions.append(args[2])
        self.buttons.append(args[3:])
        return self.answer

    def _file(self, *args: Any) -> tuple[str, str]:
        self.file_dialogs += 1
        self.filters.append(args[3])
        return self.chosen, ""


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
def panel(shown: _Window) -> GatingInputPanel:
    return shown.panel


@pytest.fixture(autouse=True)
def dialogs(monkeypatch: pytest.MonkeyPatch) -> _Dialogs:
    return _Dialogs(monkeypatch)


def _assert_focus_in_view(shown: _Window, widget: QWidget) -> None:
    # Not hasFocus(), which also needs the window to be active: not guaranteed on Windows CI.
    assert shown.window.focusWidget() is widget
    viewport = shown.panel.scroll_area.viewport()
    # Qt scrolls to the text line, so the frame around it may touch the edge.
    middle = widget.mapTo(viewport, widget.rect().center()).y()
    half_line = widget.fontMetrics().height() // 2
    assert half_line <= middle <= viewport.height() - half_line


def _enter_full(panel: GatingInputPanel) -> None:
    """Type :data:`_FULL` into the fields, in the display units."""
    texts = [
        (panel.gate_level, "-10"),
        (panel.metal_level, "200"),
        (panel.density_liquid.number, "7000"),
        (panel.density_liquid.source, "FakeLiquid2000"),
        (panel.density_solid.number, "8000"),
        (panel.density_solid.source, "FakeSolid2000, profile:fake@r1#density"),
        (panel.gravity.number, "10"),
        (panel.gravity.source, "FakeGravity2000"),
        (panel.gating_mass, "5"),
        (panel.loss.number, "0.5"),
        (panel.loss.source, "FakeMu2000"),
        (panel.loss_min, "0,4"),
        (panel.loss_max, "0.6"),
        (panel.coefficient.number, "1.6"),
        (panel.coefficient.source, "FakeS2000"),
        (panel.ratio[0], "1"),
        (panel.ratio[1], "2"),
        (panel.ratio[2], "3"),
        (panel.ratio_source, "FakeRatio2000"),
        (panel.velocity_limit.number, "0.9"),
        (panel.velocity_limit.source, "FakeLimit2000"),
        (panel.filter_count, "2"),
        (panel.filter_capacity.number, "10000"),
        (panel.filter_capacity.source, "FakeFilter2000"),
        (panel.filter_ratio.number, "4"),
        (panel.filter_ratio.source, "FakeFilter2001"),
    ]
    panel.ingates.add_button.click()
    panel.risers.add_button.click()
    panel.risers.add_button.click()
    rows = [("0", "50", "-20", "5", "0.25"), ("200", "50", "0", "6", "0.75")]
    for row, row_texts in zip(panel.ingates.rows, rows, strict=True):
        texts += zip(row.entries, row_texts, strict=True)
    for riser, volume in zip(panel.risers.rows, ("300", "200"), strict=True):
        texts.append((riser.volume, volume))
    for entry, text in texts:
        QTest.keyClicks(entry.edit, text)
    panel.mold_class.set_choice("permanent")
    panel.head_method.set_choice("two_heights")
    panel.pour_time_method.set_choice("sqrt_mass")
    panel.coefficient_basis.set_choice("gross_poured")
    panel.system_type.set_choice("unpressurized")
    panel.verified.set_choice("verified")
    panel.filters_check.setChecked(True)


# -- entering --------------------------------------------------------------------------


def test_every_field_can_be_entered_in_its_display_unit(panel: GatingInputPanel) -> None:
    _enter_full(panel)
    assert panel.inputs() == _FULL


def test_the_example_leaves_no_field_of_the_inputs_at_its_default() -> None:
    """So that the test above covers every field, also one that is added later."""
    for value in (_FULL, _FULL.loss_coefficient, _FULL.filters, *_FULL.ingates):
        assert dataclasses.is_dataclass(value)
        for field in dataclasses.fields(value):
            assert getattr(value, field.name) != field.default, field.name


def test_the_chart_and_the_manual_pour_time_can_be_entered(panel: GatingInputPanel) -> None:
    _enter_full(panel)
    panel.pour_time_method.set_choice("chart")
    panel.chart_points.add_button.click()
    points = (("10", "4"), ("20", "6"), ("40", "12"))
    for row, texts in zip(panel.chart_points.rows, points, strict=True):
        for entry, text in zip(row.entries, texts, strict=True):
            entry.edit.setText(text)
    panel.chart_source.edit.setText("FakeChart2000")
    panel.chart_basis.set_choice("casting")
    assert panel.inputs() == dataclasses.replace(_FULL, pour_time=_CHART)

    panel.pour_time_method.set_choice("manual")
    assert panel.inputs() is None
    panel.manual_time.edit.setText("12")
    assert panel.inputs() == dataclasses.replace(_FULL, pour_time=ManualPourTime(pour_time_s=12.0))


@pytest.mark.parametrize("method", ["fill_profile", "two_heights", "other", None])
def test_the_head_method_of_mu_can_be_chosen_or_left_open(
    panel: GatingInputPanel, method: str | None
) -> None:
    _enter_full(panel)
    panel.head_method.set_choice(method)
    inputs = panel.inputs()
    assert inputs is not None
    assert inputs.loss_coefficient.effective_head_method == method
    assert panel.head_method.box.currentText() == {
        "fill_profile": "from the real shape",
        "two_heights": "from two heights",
        "other": "by another method",
        None: "not stated",
    }.get(method)


def test_the_choices_have_the_words_of_the_page_and_the_command(panel: GatingInputPanel) -> None:
    for entry, words in (
        (panel.head_method, HEAD_METHOD_WORDS),
        (panel.mold_class, MOLD_CLASS_WORDS),
        (panel.system_type, SYSTEM_TYPE_WORDS),
        (panel.coefficient_basis, MASS_BASIS_WORDS),
        (panel.chart_basis, MASS_BASIS_WORDS),
    ):
        # The first item stands for no choice.
        texts = [entry.box.itemText(index) for index in range(1, entry.box.count())]
        assert dict(zip(entry.choices, texts, strict=True)) == words


def test_every_field_starts_empty_and_a_needed_one_is_named_as_missing(
    shown: _Window,
) -> None:
    panel = shown.panel
    shown.show(640, 400)
    assert panel.inputs() is None
    assert not panel.is_modified
    assert all(edit.text() == "" for edit in panel.findChildren(QLineEdit))
    assert all(box.currentIndex() == 0 for box in panel.findChildren(QComboBox))
    needed = (
        panel.gate_level,
        panel.metal_level,
        panel.mold_class,
        panel.density_liquid.number,
        panel.density_solid.number,
        panel.gravity.number,
        panel.gating_mass,
        panel.loss.number,
        panel.pour_time_method,
        *panel.ratio,
        panel.system_type,
        panel.velocity_limit.number,
        panel.verified,
        *panel.ingates.rows[0].point,
    )
    named = [
        entry
        for entry in (*panel._fixed_entries(), *panel._row_entries())
        if entry.problem_label.isVisible()
    ]
    assert set(named) == set(needed)
    assert all(entry.problem.startswith("Missing") for entry in named)
    assert f": {len(needed)}." in panel.status_text()


@pytest.mark.parametrize(
    ("field", "text", "problem"),
    [
        ("metal_level", "1 234,5", "Not a number"),
        ("metal_level", "1.234,5", "Not a number"),
        ("metal_level", "2e1", "Not a number"),
        ("metal_level", "nan", "Not a number"),
        ("metal_level", "-10", "Must be above the reference gate level"),
        ("gating_mass", "-1", "Must not be negative"),
        ("manual_time", "0", "Must be greater than 0"),
        ("loss.number", "0", "Must be greater than 0 and at most 1"),
        ("loss.number", "1.01", "Must be greater than 0 and at most 1"),
        ("loss_min", "0.7", "Missing: give both ends"),
        ("density_liquid.number", "-7000", "Must be greater than 0"),
        ("density_liquid.source", "TODO(source)", "TODO(source) is not a valid source key"),
        ("filter_count", "1.5", "Must be a whole number"),
        ("filter_count", "0", "Must be a whole number"),
        ("filter_ratio.source", "FakeFilter2001", "Missing: a source is given"),
    ],
)
def test_a_wrong_value_is_named_next_to_its_field(
    shown: _Window, tmp_path: Path, field: str, text: str, problem: str
) -> None:
    panel = shown.panel
    filters = FilterInput(count=1, capacity_kg_per_m2=SourcedValue(1.0, ()))
    assert panel.load_file(_write(tmp_path / "a.toml", _SMALL, filters=filters))
    shown.show(640, 400)
    assert panel.inputs() is not None
    entry: Any = panel
    for name in field.split("."):
        entry = getattr(entry, name)
    entry.edit.setText(text)
    assert panel.inputs() is None
    if field == "loss_min":
        entry = panel.loss_max
    if field == "filter_ratio.source":
        entry = panel.filter_ratio.number
    assert entry.problem_label.isVisible()
    assert entry.problem.startswith(problem)
    assert entry.editor.accessibleDescription() == entry.problem
    assert ": 1." in panel.status_text()


@pytest.mark.parametrize(
    ("language", "field", "text", "note"),
    [
        ("en", "density_liquid.number", "7,000", ("7", "7000")),
        ("en", "density_liquid.number", " 7.000 ", ("7", "7000")),
        ("pl", "density_liquid.number", "7,000", ("7", "7000")),
        ("pl", "density_liquid.number", "7.000", ("7", "7000")),
        ("en", "density_liquid.number", "12,345", ("12.345", "12345")),
        ("pl", "density_liquid.number", "12.345", ("12,345", "12345")),
        ("en", "filter_capacity.number", "100,500", ("100.5", "100500")),
        ("en", "gate_level", "+1,250", ("1.25", "1250")),
        ("en", "gate_level", "-1,250", ("-1.25", "-1250")),
        ("en", "gate_level", "\N{MINUS SIGN}1,250", ("-1.25", "-1250")),
        ("en", "density_liquid.number", "7000", None),
        ("en", "density_liquid.number", "0,125", None),
        ("en", "density_liquid.number", "7,5", None),
        ("en", "density_liquid.number", "7,0000", None),
        ("en", "density_liquid.number", "7000,125", None),
        ("en", "density_liquid.number", "7,000.0", None),
        ("en", "loss.number", "1,000", None),  # 1000 is no loss coefficient
    ],
)
def test_a_number_that_could_be_grouped_says_what_it_was_read_as(
    shown: _Window,
    tmp_path: Path,
    language: str,
    field: str,
    text: str,
    note: tuple[str, str] | None,
) -> None:
    panel = shown.panel
    shown.set_language(language)
    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    shown.show(640, 400)
    entry: Any = panel
    for name in field.split("."):
        entry = getattr(entry, name)
    entry.edit.selectAll()
    entry.edit.insert(text)  # as pasted: QTest types no U+2212
    expected = ""
    if note is not None:
        expected = {
            "en": "Read as {}. Type {} without a separator if that is meant.",
            "pl": "Odczytano jako {}. Jeśli chodziło o {}, wpisz tę liczbę bez separatora.",
        }[language].format(*note)
        assert entry.problem == ""
        assert panel.inputs() is not None
        assert entry.editor.accessibleDescription() == expected
    assert entry.note == expected
    assert entry.note_label.isVisible() == (note is not None)
    entry.edit.setText("0.5")
    assert entry.note == entry.editor.accessibleDescription() == ""
    assert entry.note_label.isHidden()


def test_a_message_below_the_field_is_scrolled_into_view(shown: _Window, tmp_path: Path) -> None:
    panel = shown.panel
    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    shown.show(640, 400)
    shown.window.activateWindow()
    viewport = panel.scroll_area.viewport()
    bar = panel.scroll_area.verticalScrollBar()
    fields = (panel.density_liquid.number, panel.gate_level, panel.ingates.rows[0].point[0])
    for entry in fields:
        for text in ("7,000", "abc"):
            entry.edit.setText("7")
            entry.edit.setFocus()
            shown.settle()
            # The field stands at the lower edge, as after Tab, so there is no room below it.
            bottom = entry.edit.mapTo(viewport, QPoint(0, entry.edit.height())).y()
            bar.setValue(bar.value() + bottom - viewport.height())
            entry.edit.selectAll()
            QTest.keyClicks(entry.edit, text)
            shown.settle()
            label = entry.note_label if entry.note else entry.problem_label
            assert label.isVisible()
            end = label.mapTo(viewport, QPoint(0, label.height())).y()
            assert end <= viewport.height()
            _assert_focus_in_view(shown, entry.edit)


def test_the_note_about_a_reading_changes_no_value_and_blocks_nothing(
    shown: _Window, tmp_path: Path
) -> None:
    panel = shown.panel
    path = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(path)
    panel.density_liquid.number.edit.setText("7,000")
    typed = dataclasses.replace(
        _FULL, density_liquid_kg_per_m3=SourcedValue(7.0, ("FakeLiquid2000",))
    )
    assert panel.density_liquid.number.note
    assert panel.inputs() == typed
    assert panel.status_label.text() == "No value is missing or wrong."

    shown.set_language("pl")
    assert panel.density_liquid.number.note.startswith("Odczytano jako 7. ")
    shown.set_language("en")
    assert panel.save_file(path)
    assert panel.load_file(path)
    assert panel.inputs() == typed
    assert panel.density_liquid.number.note == ""


def test_a_value_from_a_file_or_the_window_has_no_note(shown: _Window, tmp_path: Path) -> None:
    panel = shown.panel
    density = SourcedValue(12.345, ())
    path = _write(tmp_path / "in.toml", _FULL, density_liquid_kg_per_m3=density)
    panel.load_file(path)
    panel.set_ingate_point(1, (0.012345, 0.0, 0.0))
    for language in ("pl", "en"):
        shown.set_language(language)
        entries = (*panel._fixed_entries(), *panel._row_entries())
        assert [entry.name for entry in entries if entry.note] == []
    assert panel.density_liquid.number.edit.text() == "12.345"
    assert panel.ingates.rows[0].point[0].edit.text() == "12.345"


def test_a_problem_and_the_note_about_a_reading_stand_together(
    shown: _Window, tmp_path: Path
) -> None:
    panel = shown.panel
    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    panel.gate_level.edit.setText("100")
    entry = panel.metal_level
    entry.edit.setText("1,200")
    assert entry.problem == "Must be above the reference gate level."
    assert entry.note.startswith("Read as 1.2. Type 1200 ")
    assert entry.editor.accessibleDescription() == f"{entry.problem} {entry.note}"
    assert ": 1." in panel.status_text()


def test_a_field_that_is_not_used_has_no_note(panel: GatingInputPanel) -> None:
    _enter_full(panel)
    panel.filter_capacity.number.edit.setText("10,000")
    assert panel.filter_capacity.number.note
    panel.filters_check.setChecked(False)
    assert panel.filter_capacity.number.note == ""


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("Fake 2015 p. 12", "Fake 2015 p. 12"),
        ("see handbook", "see handbook"),
        ("own measurement", "own measurement"),
        ("FakeA2000 FakeB2000", "FakeA2000 FakeB2000"),
        ("FakeA2000, see handbook ,FakeB2000", "see handbook"),
    ],
)
def test_a_source_typed_with_blanks_is_no_list_of_keys(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, text: str, wrong: str
) -> None:
    _enter_full(panel)
    assert panel.inputs() is not None
    panel.density_liquid.source.edit.setText(text)
    assert panel.density_liquid.source.problem == f"{wrong} is not a valid source key."
    assert panel.inputs() is None
    target = tmp_path / "out.toml"
    assert not panel.save_file(target)
    assert dialogs.errors
    assert not target.exists()


@pytest.mark.parametrize(
    "text",
    [
        "FakeA2000,FakeB2000",
        "FakeA2000, FakeB2000",
        "FakeA2000 , FakeB2000,",
        " ,FakeA2000,, \tFakeB2000 ",
    ],
)
def test_source_keys_are_separated_by_commas_with_or_without_blanks(
    panel: GatingInputPanel, tmp_path: Path, text: str
) -> None:
    _enter_full(panel)
    panel.density_liquid.source.edit.setText(text)
    assert panel.density_liquid.source.problem == ""
    target = tmp_path / "out.toml"
    assert panel.save_file(target)
    saved = read_gating_input_file(target).density_liquid_kg_per_m3
    assert saved.source_keys == ("FakeA2000", "FakeB2000")


def test_a_negative_mass_of_a_chart_point_is_named(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    assert panel.load_file(_write(tmp_path / "in.toml", _CASES["chart"]))
    mass = panel.chart_points.rows[0].mass
    mass.edit.setText("-10")
    assert mass.problem == "Must not be negative."
    assert panel.inputs() is None
    assert not panel.save_file(tmp_path / "out.toml")
    assert dialogs.errors
    mass.edit.setText("0")  # a chart may start at the origin of the mass axis
    assert mass.problem == ""
    assert panel.inputs() is not None

    # A file with such a mass is loaded, and the mass is named in the same way.
    chart = PiecewiseLinearTable(x=(-10.0, 20.0), y=(4.0, 6.0), x_unit="kg", y_unit="s")
    pour_time = dataclasses.replace(_CHART, chart=chart)
    assert panel.save_file(tmp_path / "saved.toml")
    assert panel.load_file(_write(tmp_path / "negative.toml", _FULL, pour_time=pour_time))
    assert panel.chart_points.rows[0].mass.problem == "Must not be negative."
    assert panel.inputs() is None


def test_a_placeholder_source_key_is_saved_as_typed_but_is_no_source(
    panel: GatingInputPanel, tmp_path: Path
) -> None:
    _enter_full(panel)
    panel.density_solid.source.edit.setText("TODO, FakeSolid2000")
    panel.gravity.source.edit.setText("unknown")
    inputs = panel.inputs()
    assert inputs is not None
    assert inputs.density_solid_kg_per_m3.source_keys == ("FakeSolid2000",)
    assert inputs.gravity_m_per_s2.source_keys == ()
    path = tmp_path / "typed.toml"
    assert panel.save_file(path)
    saved = read_gating_input_file(path)
    assert saved.density_solid_kg_per_m3.source_keys == ("TODO", "FakeSolid2000")
    assert saved.gravity_m_per_s2.source_keys == ("unknown",)


def test_values_that_do_not_fit_together_are_named(panel: GatingInputPanel) -> None:
    _enter_full(panel)
    first, second = panel.ingates.rows
    second.area.edit.clear()
    assert second.area.problem == "Missing: give an area for every ingate or for none."
    assert first.area.problem == ""
    first.area.edit.clear()
    assert second.area.problem == ""
    first.split.edit.clear()
    assert first.split.problem == "Missing: give a fraction for every ingate or for none."
    second.split.edit.clear()
    inputs = panel.inputs()
    assert inputs is not None
    assert inputs.flow_split is None
    assert [ingate.area_m2 for ingate in inputs.ingates] == [None, None]

    panel.loss_max.edit.setText("0.3")
    assert panel.loss_max.problem == "Must not be below the start of the range."
    panel.loss_max.edit.setText("0.4")
    assert panel.loss_max.problem == ""

    panel.velocity_limit.source.edit.clear()
    assert panel.velocity_limit.source.problem.startswith("Missing: a verified limit")
    panel.velocity_limit.source.edit.setText("TODO")  # the rule would refuse it later
    assert panel.velocity_limit.source.problem.startswith("Missing: a verified limit")
    panel.verified.set_choice("not_verified")
    assert panel.velocity_limit.source.problem == ""

    panel.filter_capacity.number.edit.clear()
    panel.filter_capacity.source.edit.clear()
    assert panel.inputs() is not None
    panel.filter_ratio.number.edit.clear()
    panel.filter_ratio.source.edit.clear()
    assert panel.filter_capacity.number.problem.startswith("Missing: give the filter capacity")

    panel.pour_time_method.set_choice("chart")
    before, after = panel.chart_points.rows
    before.mass.edit.setText("20")
    after.mass.edit.setText("20")
    assert after.mass.problem == "Must be above the mass of the point before it."


def test_a_field_that_is_not_used_is_hidden_and_not_checked(shown: _Window) -> None:
    panel = shown.panel
    _enter_full(panel)
    shown.show(640, 400)
    assert panel.coefficient.number.isVisible()
    assert not panel.chart_points.isVisible()
    assert not panel.manual_time.isVisible()
    panel.filter_count.edit.setText("x")
    assert panel.inputs() is None
    panel.filters_check.setChecked(False)
    assert not panel.filter_count.isVisible()
    assert panel.inputs() == dataclasses.replace(_FULL, filters=None)


def test_rows_are_removed_and_numbered_anew(panel: GatingInputPanel) -> None:
    _enter_full(panel)
    panel.ingates.rows[0].remove_button.click()
    (row,) = panel.ingates.rows
    assert row.heading.text() == "Ingate 1"
    assert row.point[0].edit.text() == "200"
    # A calculation needs at least one ingate, and a chart two points.
    assert not row.remove_button.isEnabled()
    assert not any(point.remove_button.isEnabled() for point in panel.chart_points.rows)
    for riser in tuple(panel.risers.rows):
        riser.remove_button.click()
    row.split.edit.setText("1")
    inputs = panel.inputs()
    assert inputs is not None
    assert inputs.ingates == (_FULL.ingates[1],)
    assert inputs.riser_volumes_m3 == ()


def test_the_mouse_wheel_does_not_change_a_choice(shown: _Window) -> None:
    panel = shown.panel
    shown.show(640, 400)
    box = panel.mold_class.box
    box.setFocus()
    center = QPointF(box.rect().center())
    event = QWheelEvent(
        center,
        QPointF(box.mapToGlobal(box.rect().center())),
        QPoint(),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(box, event)
    assert panel.mold_class.choice is None


# -- files -----------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("case", _CASES)
def test_a_file_comes_back_unchanged(
    shown: _Window, tmp_path: Path, case: str, language: str
) -> None:
    shown.set_language(language)
    panel, inputs = shown.panel, _CASES[case]
    source, target = _write(tmp_path / "in.toml", inputs), tmp_path / "out.toml"
    assert panel.load_file(source)
    assert not panel.is_modified
    assert panel.path == source
    assert panel.inputs() == inputs
    assert panel.save_file(target)
    assert target.read_bytes() == source.read_bytes()
    assert panel.path == target


def test_a_long_number_is_shown_rounded_and_an_edit_replaces_it(
    panel: GatingInputPanel, tmp_path: Path
) -> None:
    panel.load_file(_write(tmp_path / "in.toml", _ROUNDED))
    assert panel.gate_level.edit.text() == "-300"
    assert panel.gate_level.value == -_NOISE
    panel.gate_level.edit.setText("-301")
    assert panel.gate_level.value == -0.301


def test_a_loaded_file_replaces_every_field(
    panel: GatingInputPanel,
    tmp_path: Path,
    qapp: QApplication,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> None:
    full = _write(tmp_path / "full.toml", _FULL)
    chart = _write(tmp_path / "chart.toml", _CASES["chart"])
    small = _write(tmp_path / "small.toml", _SMALL)
    for path in (full, chart, small):
        assert panel.load_file(path)
    fresh = GatingInputPanel()
    fresh.load_file(small)
    assert panel._state() == fresh._state()
    dispose_window(qapp, fresh)


def test_a_missing_gate_level_is_the_only_gap_a_file_may_have(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    source = _write(tmp_path / "in.toml", _FULL, gate_level_m=None)
    assert panel.load_file(source)
    assert panel.inputs() is None
    assert panel.gate_level.problem.startswith("Missing. The file can be saved without it")
    target = tmp_path / "out.toml"
    assert panel.save_file(target)
    assert read_gating_input_file(target).gate_level_m is None
    panel.gate_level.edit.setText("abc")
    assert not panel.save_file(target)
    assert dialogs.errors


def test_a_file_with_an_error_shows_the_message_and_changes_nothing(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(path)
    before = panel._state()
    wrong = tmp_path / "a<b>.toml" if tmp_path.drive == "" else tmp_path / "wrong.toml"
    wrong.write_text(path.read_text("utf-8").replace('"permanent"', '"clay"'), "utf-8")
    assert not panel.load_file(wrong)
    (message,) = dialogs.errors
    assert "mold_class: must be one of sand, permanent, not 'clay'" in message
    assert wrong.name in message
    assert dialogs.formats == [Qt.TextFormat.PlainText]
    assert (panel._state(), panel.path, panel.is_modified) == (before, path, False)
    assert not panel.load_file(tmp_path / "missing.toml")
    assert "cannot read file" in dialogs.errors[-1]


@pytest.mark.parametrize(
    ("language", "unchanged", "not_saved", "lost", "in_english"),
    [
        (
            "en",
            "{name} was not loaded. The inputs in the panel did not change.",
            "{name} was not saved.",
            "{name} cannot be read, so changes by another program or comments in it may be lost.",
            "The reason, in English: ",
        ),
        (
            "pl",
            "Plik {name} nie został wczytany. Dane w panelu się nie zmieniły.",
            "Plik {name} nie został zapisany.",
            "Nie można odczytać pliku {name}, więc zmiany wprowadzone przez inny program lub "
            "komentarze w nim mogą zostać utracone.",
            "Powód, po angielsku: ",
        ),
    ],
)
def test_a_reason_in_english_is_announced(
    shown: _Window,
    tmp_path: Path,
    dialogs: _Dialogs,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    unchanged: str,
    not_saved: str,
    lost: str,
    in_english: str,
) -> None:
    shown.set_language(language)
    panel = shown.panel
    path = _write(tmp_path / "in.toml", _FULL)
    text = path.read_text("utf-8")
    assert panel.load_file(path)

    wrong = tmp_path / "wrong.toml"
    start = f"{unchanged.format(name=wrong.name)}\n\n{in_english}"
    wrong.write_text(text.replace("gating_mass_kg", "gating_mass"), "utf-8")
    assert not panel.load_file(wrong)
    assert dialogs.errors[-1].startswith(f"{start}gating_mass: unknown key")
    wrong.write_text(f"gate_level_m = 0.0\nx = \n{text}", "utf-8")
    assert not panel.load_file(wrong)
    assert dialogs.errors[-1].startswith(f"{start}invalid TOML: ")
    assert "line 2" in dialogs.errors[-1]

    assert not panel.save_file(tmp_path / "missing" / "out.toml")
    start = f"{not_saved.format(name='out.toml')}\n\n{in_english}"
    assert dialogs.errors[-1].startswith(f"{start}cannot write file: ")

    def refuse(_path: Path) -> bytes:
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", refuse)
    assert not panel.save_file(path)
    assert dialogs.losses[-1].startswith(
        f"{lost.format(name=path.name)} {in_english}Permission denied"
    )


@pytest.mark.parametrize("split", [(), (1.0,), (0.2, 0.3, 0.5)])
def test_a_flow_split_that_does_not_fit_the_ingates_is_not_loaded(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, split: tuple[float, ...]
) -> None:
    before = panel._state()
    assert not panel.load_file(_write(tmp_path / "in.toml", _FULL, flow_split=split))
    assert f"Fractions in the file: {len(split)}, ingates: 2." in dialogs.errors[0]
    assert panel._state() == before


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("count = 2", f"count = 0x{'f' * 4000}", "The number of filters is too large."),
        ('"FakeMu2000"', ", ".join(['"FakeMu2000"'] * 4000), "The source keys of a value"),
        ('"FakeMu2000"', '"\\ufeffFakeMu2000"', "The source keys of a value"),
    ],
    ids=["count", "many_keys", "byte_order_mark"],
)
def test_a_value_that_no_field_can_hold_is_not_loaded(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, old: str, new: str, reason: str
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    path.write_text(path.read_text("utf-8").replace(old, new), "utf-8")
    before = panel._state()
    assert not panel.load_file(path)
    assert reason in dialogs.errors[0]
    assert panel._state() == before


def test_a_flow_fraction_may_carry_rounding_noise(panel: GatingInputPanel, tmp_path: Path) -> None:
    inputs = dataclasses.replace(_SMALL, flow_split=(1.0000000005,))
    assert panel.load_file(_write(tmp_path / "in.toml", inputs))
    assert panel.inputs() == inputs
    panel.ingates.rows[0].split.edit.setText("75")
    assert panel.ingates.rows[0].split.problem == "Must be greater than 0 and at most 1."


def test_incomplete_inputs_are_not_saved(shown: _Window, tmp_path: Path, dialogs: _Dialogs) -> None:
    panel = shown.panel
    shown.show(640, 400)
    shown.window.activateWindow()
    target = tmp_path / "out.toml"
    dialogs.chosen = str(target)
    panel.save_button.click()
    assert dialogs.file_dialogs == 0
    assert "The first is: Metal level in the pouring basin (mm)" in dialogs.errors[0]
    assert shown.window.focusWidget() is panel.metal_level.edit
    assert not target.exists()

    # The first one is the uppermost one, and the panel scrolls to it.
    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    panel.ingates.rows[1].area.edit.setText("x")
    panel.filter_count.edit.setText("x")
    panel.save_button.click()
    shown.settle()
    assert "The first is: Ingate 2: Area (cm², optional)" in dialogs.errors[-1]
    _assert_focus_in_view(shown, panel.ingates.rows[1].area.edit)


def test_a_file_that_cannot_be_written_is_reported(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    _enter_full(panel)
    assert not panel.save_file(tmp_path / "missing" / "out.toml")
    assert "cannot write file" in dialogs.errors[0]
    assert panel.is_modified
    assert panel.path is None


def test_chart_points_too_far_apart_are_reported(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    panel.load_file(_write(tmp_path / "in.toml", _CASES["chart"]))
    huge = "9" * 308
    panel.chart_points.rows[0].mass.edit.setText(f"-{huge}")
    panel.chart_points.rows[2].mass.edit.setText(huge)
    panel.chart_points.rows[1].remove_button.click()
    assert panel.chart_points.rows[1].mass.problem.startswith("Too far from")
    assert panel.inputs() is None
    assert not panel.save_file(tmp_path / "out.toml")
    assert dialogs.errors


def test_the_save_dialog_adds_the_suffix_and_asks_before_it_replaces(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    _enter_full(panel)
    target = tmp_path / "out.toml"
    assert not panel.save_dialog()  # canceled
    assert panel.is_modified
    for name, saved in (("v1.2", "v1.2.toml"), ("A.TOML", "A.TOML"), (".toml", ".toml")):
        dialogs.chosen = str(tmp_path / name)
        assert panel.save_dialog()
        assert panel.path == tmp_path / saved
    dialogs.chosen = str(tmp_path / "out")
    assert panel.save_dialog()
    assert dialogs.questions == []
    assert target.exists()
    target = tmp_path / "other.toml"
    dialogs.chosen = str(tmp_path / "other")
    target.write_text("other", "utf-8")
    dialogs.answer = QMessageBox.StandardButton.No
    assert not panel.save_dialog()
    assert target.read_text("utf-8") == "other"
    dialogs.answer = QMessageBox.StandardButton.Yes
    assert panel.save_dialog()
    assert read_gating_input_file(target).to_inputs() == _FULL


# -- saving over a file ----------------------------------------------------------------

_REPLACE = QMessageBox.ButtonRole.AcceptRole
_OTHER_FILE = QMessageBox.ButtonRole.ActionRole
_CHANGED = "Another program changed in.toml"
_COMMENTS = "in.toml has comments."


def _edit_outside(path: Path, old: str = "metal_level_m = 0.2", new: str = "") -> bytes:
    """Change the file as another program does, with the same line ends; return its content."""
    text = path.read_text("utf-8")
    assert old in text
    path.write_text(text.replace(old, new or "metal_level_m = 0.5"), "utf-8", newline="\n")
    return path.read_bytes()


@pytest.mark.parametrize("saved_before", [False, True])
def test_a_save_asks_before_it_replaces_changes_of_another_program(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, saved_before: bool
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    dialogs.chosen = str(path)
    assert panel.load_file(path)
    if saved_before:
        panel.gating_mass.edit.setText("6")
        assert panel.save_dialog()
    changed = _edit_outside(path)
    panel.gating_mass.edit.setText("7")
    assert dialogs.losses == []

    assert not panel.save_dialog()
    (question,) = dialogs.losses
    assert _CHANGED in question
    assert "comments" not in question
    assert path.read_bytes() == changed
    assert panel.is_modified
    assert panel.gating_mass.edit.text() == "7"
    assert dialogs.formats == [Qt.TextFormat.PlainText]

    dialogs.loss_answers = [_REPLACE]
    assert panel.save_dialog()
    assert read_gating_input_file(path).to_inputs() == dataclasses.replace(
        _FULL, gating_mass_kg=7.0
    )
    panel.gating_mass.edit.setText("8")
    assert panel.save_dialog()
    assert len(dialogs.losses) == 2
    assert dialogs.errors == []


def test_saving_first_stops_at_changes_of_another_program(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(path)
    changed = _edit_outside(path)
    panel.gating_mass.edit.setText("7")
    dialogs.answer, dialogs.chosen = QMessageBox.StandardButton.Save, str(path)
    assert not panel.maybe_save_changes()
    assert len(dialogs.losses) == 1
    assert path.read_bytes() == changed
    assert panel.is_modified


def test_inputs_that_another_program_replaced_in_the_file_are_unsaved_after_cancel(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(path)
    _edit_outside(path)
    assert not panel.save_file(path)  # nothing was edited in the panel
    assert panel.is_modified
    assert panel.file_label.full_text() == "File: in.toml\nUnsaved changes"
    assert not panel.maybe_save_changes()
    assert dialogs.questions == ["The gating inputs have unsaved changes. Save them?"]
    dialogs.loss_answers = [_REPLACE]
    assert panel.save_file(path)
    assert not panel.is_modified


@pytest.mark.parametrize("taken", [False, True], ids=["folder renamed", "folder in its place"])
def test_inputs_are_unsaved_when_a_save_fails_because_their_file_is_gone(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, taken: bool
) -> None:
    folder = tmp_path / "inputs"
    folder.mkdir()
    path = _write(folder / "in.toml", _FULL)
    assert panel.load_file(path)
    if taken:
        path.unlink()
        path.mkdir()
    else:
        folder.rename(tmp_path / "renamed")
    assert not panel.is_modified  # nothing was edited, and no save has looked at the file yet

    assert not panel.save_file(path)
    (error,) = dialogs.errors
    assert error.startswith("in.toml was not saved.")
    assert dialogs.losses == []
    assert panel.is_modified
    assert panel.file_label.full_text() == "File: in.toml\nUnsaved changes"
    assert not panel.maybe_save_changes()
    assert dialogs.questions == ["The gating inputs have unsaved changes. Save them?"]

    if taken:
        path.rmdir()
    else:
        folder.mkdir()
    assert panel.save_file(path)
    assert not panel.is_modified
    assert panel.maybe_save_changes()
    assert len(dialogs.questions) == 1


def test_a_failed_save_to_another_file_looks_at_the_file_of_the_inputs(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    assert panel.load_file(path)
    elsewhere = tmp_path / "missing" / "out.toml"
    refused = tmp_path / "out.mrcast"
    for other in (elsewhere, refused):
        assert not panel.save_file(other)
        assert not panel.is_modified
        assert panel.maybe_save_changes()
    assert dialogs.questions == []

    path.unlink()
    assert not panel.save_file(elsewhere)
    assert panel.path == path
    assert panel.is_modified
    assert not panel.maybe_save_changes()
    assert len(dialogs.questions) == 1
    assert panel.save_file(tmp_path / "out.toml")
    assert not panel.is_modified
    assert len(dialogs.errors) == 3


def test_a_failed_save_to_another_file_finds_that_the_file_of_the_inputs_changed(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    before = path.read_bytes()
    assert panel.load_file(path)
    elsewhere = tmp_path / "missing" / "out.toml"
    _edit_outside(path)
    assert not panel.save_file(elsewhere)
    assert panel.is_modified

    path.write_bytes(before)
    assert not panel.save_file(elsewhere)
    assert not panel.is_modified
    assert panel.maybe_save_changes()
    assert dialogs.questions == []


def test_inputs_with_a_wrong_value_are_unsaved_when_their_file_is_gone(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL, gating_mass_kg=-5.0)
    assert panel.load_file(path)  # the reader takes it, the panel names the problem
    assert not panel.save_file(path)
    assert not panel.is_modified
    path.unlink()
    assert not panel.save_file(path)
    assert len(dialogs.errors) == 2
    assert panel.is_modified
    assert not panel.maybe_save_changes()
    assert len(dialogs.questions) == 1


@pytest.mark.parametrize("answer", ["cancel", "other file not chosen"])
def test_inputs_are_unsaved_when_their_file_cannot_be_read_and_is_not_replaced(
    panel: GatingInputPanel,
    tmp_path: Path,
    dialogs: _Dialogs,
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    assert panel.load_file(path)
    if answer == "other file not chosen":
        dialogs.loss_answers = [QMessageBox.ButtonRole.ActionRole]

    def refuse(_path: Path) -> bytes:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", refuse)

    assert not panel.save_file(path)
    assert "in.toml cannot be read" in dialogs.losses[0]
    assert dialogs.errors == []
    assert panel.is_modified
    assert not panel.maybe_save_changes()
    assert len(dialogs.questions) == 1


def test_a_folder_is_no_file_that_could_be_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "in.toml"
    file.write_bytes(b"")

    def refuse(_path: Path) -> bytes:  # what Windows raises for a folder, too
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", refuse)
    assert present_bytes(tmp_path) is None
    assert present_bytes(file) == Unreadable("Permission denied")

    def refuse_status(_path: Path) -> None:
        raise PermissionError(errno.EACCES, "No access")

    monkeypatch.setattr(Path, "stat", refuse_status)
    assert present_bytes(tmp_path) == Unreadable("Permission denied")


def test_a_name_that_is_too_long_gives_the_error_only(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enter_full(panel)

    def refuse(_path: Path) -> bytes:
        raise OSError(errno.ENAMETOOLONG, "File name too long")

    monkeypatch.setattr(Path, "read_bytes", refuse)
    assert not panel.save_file(tmp_path / f"{'x' * 300}.toml")
    assert dialogs.losses == []
    assert len(dialogs.errors) == 1


def test_every_hash_counts_in_a_text_that_is_not_toml() -> None:
    assert toml_comments("note = it's 5 # don't lose\n") == {"# don't lose"}


def test_a_file_without_a_loss_is_replaced_without_a_question(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)  # has a source key with "#"
    assert b"@r1#density" in path.read_bytes()
    panel.load_file(path)
    panel.gating_mass.edit.setText("6")
    assert panel.save_file(path)
    path.unlink()
    assert panel.save_file(path)
    # The other program entered the same change: nothing of it is lost.
    _edit_outside(path)
    panel.metal_level.edit.setText("500")
    assert panel.save_file(path)
    other = _write(tmp_path / "other.toml", _SMALL)
    assert panel.save_file(other)
    assert (dialogs.losses, dialogs.questions, dialogs.errors) == ([], [], [])


def test_a_save_asks_before_it_removes_comments(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    commented = _edit_outside(path, "metal_level_m = 0.2", "metal_level_m = 0.2  # see sheet 12")
    panel.load_file(path)
    panel.gating_mass.edit.setText("6")
    assert not panel.save_file(path)
    (question,) = dialogs.losses
    assert _COMMENTS in question
    assert _CHANGED not in question
    assert path.read_bytes() == commented
    assert panel.is_modified

    # Now not the file of the panel, and chosen by a name without the suffix.
    dialogs.answer = QMessageBox.StandardButton.Discard
    assert panel.load_file(_write(tmp_path / "loaded.toml", _SMALL))
    dialogs.questions.clear()
    dialogs.chosen = str(tmp_path / "in")
    assert not panel.save_dialog()
    assert len(dialogs.losses) == 2
    dialogs.loss_answers = [_REPLACE]
    assert panel.save_dialog()
    assert dialogs.questions == []  # asked once, in the same question
    assert "in.toml already exists. Do you want to replace it?" in dialogs.losses[-1]
    assert read_gating_input_file(path).to_inputs() == _SMALL


def test_both_losses_are_asked_about_once_and_another_file_can_be_chosen(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path, other = _write(tmp_path / "in.toml", _FULL), tmp_path / "other.toml"
    panel.load_file(path)
    changed = _edit_outside(path, new="metal_level_m = 0.5  # measured again")
    dialogs.chosen, dialogs.loss_answers = str(other), [_OTHER_FILE]
    assert panel.save_file(path)
    (question,) = dialogs.losses
    assert _CHANGED in question
    assert _COMMENTS in question
    assert path.read_bytes() == changed
    assert read_gating_input_file(other).to_inputs() == _FULL
    assert panel.path == other


def test_a_change_while_the_question_is_open_is_asked_about_too(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(path)
    _edit_outside(path)
    panel.gating_mass.edit.setText("7")

    def change_again() -> None:
        dialogs.while_asking = lambda: None
        _edit_outside(path, "metal_level_m = 0.5", "metal_level_m = 0.6")

    dialogs.while_asking, dialogs.loss_answers = change_again, [_REPLACE]
    assert not panel.save_file(path)
    assert len(dialogs.losses) == 2
    assert read_gating_input_file(path).metal_level_m == 0.6


def test_a_file_that_cannot_be_read_is_not_replaced_silently(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    before = path.read_bytes()
    panel.load_file(path)
    panel.gating_mass.edit.setText("7")

    def refuse(_path: Path) -> bytes:
        raise PermissionError(13, "Permission denied")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", refuse)
        assert not panel.save_file(path)
    (question,) = dialogs.losses
    assert question.startswith("in.toml cannot be read")
    assert " The reason, in English: Permission denied\n" in question
    assert path.read_bytes() == before
    assert panel.is_modified


def _link(link: Path, target: Path) -> Path:
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this system does not let the test create a symbolic link")
    return link


@pytest.mark.parametrize(
    ("language", "saved", "reason"),
    [
        (
            "en",
            "oth.toml was not saved.",
            "The name ends in .mrcast, the suffix of a project, or is a link to such a file.",
        ),
        (
            "pl",
            "Plik oth.toml nie został zapisany.",
            "Nazwa kończy się na .mrcast, czyli rozszerzeniem projektu, albo jest dowiązaniem do "
            "takiego pliku.",
        ),
    ],
)
@pytest.mark.parametrize("chosen", ["oth.toml", "oth"], ids=["suffix", "no_suffix"])
@pytest.mark.parametrize("links", [1, 2, 3])
def test_a_save_through_a_link_never_replaces_a_project(
    shown: _Window,
    tmp_path: Path,
    dialogs: _Dialogs,
    language: str,
    saved: str,
    reason: str,
    chosen: str,
    links: int,
) -> None:
    panel = shown.panel
    shown.set_language(language)
    loaded = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(loaded)
    panel.gating_mass.edit.setText("7")
    # The "#" reads as a comment: without the check the panel would ask about lost comments.
    before = b"PK another project # not a comment\n"
    target = tmp_path / "other.MRCAST"
    target.write_bytes(before)
    for number in range(1, links):
        target = _link(tmp_path / f"middle{number}", target)
    output = _link(tmp_path / "oth.toml", target)
    dialogs.chosen = str(tmp_path / chosen)
    dialogs.answer, dialogs.loss_answers = QMessageBox.StandardButton.Yes, [_REPLACE]

    assert not panel.save_dialog()
    assert dialogs.errors == [f"{saved}\n\n{reason}"]
    assert (dialogs.losses, dialogs.questions) == ([], [])
    assert (tmp_path / "other.MRCAST").read_bytes() == before
    assert output.is_symlink()
    assert panel.path == loaded
    assert panel.is_modified


def test_a_file_that_becomes_a_link_to_a_project_during_the_question_is_refused(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path, project = _write(tmp_path / "in.toml", _FULL), tmp_path / "other.mrcast"
    project.write_bytes(b"another project")
    _link(tmp_path / "probe", project)  # skips where links cannot be made
    panel.load_file(path)
    _edit_outside(path)

    def become_a_link() -> None:
        path.unlink()
        _link(path, project)

    dialogs.while_asking, dialogs.loss_answers = become_a_link, [_REPLACE, _REPLACE]
    assert not panel.save_file(path)
    assert len(dialogs.losses) == 1
    assert "The name ends in .mrcast" in dialogs.errors[0]
    assert project.read_bytes() == b"another project"


def test_the_name_of_a_project_itself_is_refused(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    _enter_full(panel)
    assert not panel.save_file(tmp_path / "new.mrcast")
    assert "The name ends in .mrcast" in dialogs.errors[0]
    assert list(tmp_path.iterdir()) == []


def test_a_name_with_a_nul_character_is_reported(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    _enter_full(panel)
    assert not panel.save_file(tmp_path / "a\0b.toml")
    assert len(dialogs.errors) == 1
    assert "cannot write file" in dialogs.errors[0]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("language", "saved", "reason"),
    [
        ("en", "was not saved.", "The output file must differ from the project file."),
        ("pl", "nie został zapisany.", "Plik wynikowy musi być inny niż plik projektu."),
    ],
)
@pytest.mark.parametrize("links", [0, 1, 2, 3])
@pytest.mark.parametrize("missing", [False, True], ids=["there", "deleted"])
def test_a_save_never_replaces_the_open_project_whatever_its_name(
    shown: _Window,
    tmp_path: Path,
    dialogs: _Dialogs,
    language: str,
    saved: str,
    reason: str,
    links: int,
    missing: bool,
) -> None:
    panel = shown.panel
    shown.set_language(language)
    loaded = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(loaded)
    panel.gating_mass.edit.setText("7")
    # The "#" reads as a comment: without the check the panel would ask about lost comments.
    before = b"PK the open project # not a comment\n"
    project = output = tmp_path / "box.zip"
    if not missing:
        project.write_bytes(before)
    for number in range(links):
        output = _link(tmp_path / f"link{number}.toml", output)
    panel.project_path = lambda: project
    dialogs.loss_answers = [_REPLACE]

    assert not panel.save_file(output)
    (error,) = dialogs.errors
    assert output.name in error
    assert f"{saved}\n\n{reason}" in error
    assert (dialogs.losses, dialogs.questions) == ([], [])
    assert not project.exists() if missing else project.read_bytes() == before
    assert panel.path == loaded
    assert panel.is_modified


def test_another_file_is_not_the_one_of_the_panel_after_that_was_deleted(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", _FULL)
    assert panel.load_file(path)
    path.unlink()
    other = _write(tmp_path / "other.toml", _SMALL)
    other.write_text(f"# A note.\n{other.read_text('utf-8')}", "utf-8")
    assert not panel.save_file(other)
    (question,) = dialogs.losses
    assert "other.toml has comments." in question
    assert "Another program changed" not in question
    assert not panel.is_modified


def test_a_target_that_cannot_be_checked_gives_the_error_without_a_question(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enter_full(panel)
    # Without the suffix, so the panel itself checks whether the file with it exists.
    dialogs.chosen = str(tmp_path / "missing" / "out")
    checked: list[Path] = []

    def refuse(path: Path) -> bool:
        checked.append(path)
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(gating_input_panel, "path_exists", refuse)
    assert not panel.save_dialog()
    assert checked == [tmp_path / "missing" / "out.toml"]
    assert (dialogs.losses, dialogs.questions) == ([], [])
    (error,) = dialogs.errors
    assert "out.toml" in error
    assert panel.path is None


@pytest.mark.parametrize("chosen", ["box.toml", "box"], ids=["suffix", "no_suffix"])
def test_the_save_dialog_refuses_the_open_project_before_any_question(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, chosen: str
) -> None:
    project = tmp_path / "box.toml"
    project.write_bytes(b"the open project")
    _enter_full(panel)
    panel.project_path = lambda: project
    dialogs.chosen = str(tmp_path / chosen)
    dialogs.answer = QMessageBox.StandardButton.Yes
    assert not panel.save_dialog()
    assert "must differ from the project file" in dialogs.errors[0]
    assert (dialogs.losses, dialogs.questions) == ([], [])
    assert project.read_bytes() == b"the open project"


@pytest.mark.parametrize("change", ["link", "project"])
def test_the_open_project_is_checked_again_after_the_question(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, change: str
) -> None:
    """The file becomes a link to the project, or a job opens the file as the project."""
    path = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(path)
    _edit_outside(path)
    before = path.read_bytes()
    project = tmp_path / "box.zip"
    project.write_bytes(before)  # the same content: only the check can tell
    _link(tmp_path / "probe", project)  # skips where links cannot be made
    opened = [project] if change == "link" else [tmp_path / "former.zip"]
    panel.project_path = lambda: opened[0]

    def while_asking() -> None:
        if change == "link":
            path.unlink()
            _link(path, project)
        else:
            opened[0] = path

    dialogs.while_asking, dialogs.loss_answers = while_asking, [_REPLACE, _REPLACE]
    assert not panel.save_file(path)
    assert len(dialogs.losses) == 1
    assert "must differ from the project file" in dialogs.errors[0]
    assert (path.read_bytes(), project.read_bytes()) == (before, before)


def test_an_existing_file_is_not_replaced_when_the_open_project_cannot_be_checked(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing, project = tmp_path / "old.toml", tmp_path / "box.zip"
    existing.write_bytes(b"maybe the open project")
    _enter_full(panel)
    panel.project_path = lambda: project
    stat = Path.stat

    def no_access(path: Path, **kwargs: Any) -> Any:
        if path == project:
            raise PermissionError(errno.EACCES, "no access")
        return stat(path, **kwargs)

    monkeypatch.setattr(Path, "stat", no_access)
    assert not panel.save_file(existing)
    assert dialogs.errors == ["old.toml was not saved.\n\nAccess to the file was denied."]
    assert existing.read_bytes() == b"maybe the open project"
    # A new file cannot be the project.
    assert panel.save_file(tmp_path / "new.toml")


def test_another_file_beside_the_open_project_is_saved(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    project = tmp_path / "box.zip"
    project.write_bytes(b"the open project")
    _enter_full(panel)
    panel.project_path = lambda: project
    assert panel.save_file(tmp_path / "in.toml")
    assert dialogs.errors == []
    assert read_gating_input_file(tmp_path / "in.toml").to_inputs() == _FULL
    assert not panel.save_file(tmp_path / "a\0b.toml")
    assert "cannot write file" in dialogs.errors[0]


def test_a_save_through_a_link_to_an_ordinary_file_replaces_that_file(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    target = _write(tmp_path / "real.toml", _SMALL)
    output = _link(tmp_path / "oth.toml", _link(tmp_path / "middle.toml", target))
    _enter_full(panel)
    dialogs.chosen = str(output)
    assert panel.save_dialog()
    assert (dialogs.losses, dialogs.questions, dialogs.errors) == ([], [], [])
    assert output.is_symlink()
    assert read_gating_input_file(target).to_inputs() == _FULL
    assert panel.path == output


def test_the_question_before_a_save_is_translated(
    shown: _Window, tmp_path: Path, dialogs: _Dialogs
) -> None:
    shown.set_language("pl")
    path = _write(tmp_path / "in.toml", _FULL)
    shown.panel.load_file(path)
    _edit_outside(path, new="metal_level_m = 0.5  # measured again")
    assert not shown.panel.save_file(path)
    (question,) = dialogs.losses
    assert "Inny program zmienił plik in.toml" in question
    assert "Plik in.toml zawiera komentarze." in question


@pytest.mark.parametrize(
    ("text", "comments"),
    [
        ("a = 1 # one\r\n#two\n", {"# one", "#two"}),
        ('a = "x # no" # yes', {"# yes"}),
        (r'a = "x \" # no" # yes', {"# yes"}),
        (r"a = 'x \' # yes", {"# yes"}),
        ('a = """\n# no "" # no\n\\""" # no""""" # yes', {"# yes"}),
        ("a = '''\n# no ' # no'''' # yes", {"# yes"}),
        ('a = "" # "yes', {'# "yes'}),
        ("a = 1", set()),
    ],
)
def test_comments_are_told_from_strings(text: str, comments: set[str]) -> None:
    tomllib.loads(text)
    assert toml_comments(text) == comments


# -- unsaved changes -------------------------------------------------------------------


def test_changes_are_told_from_saved_inputs(panel: GatingInputPanel, tmp_path: Path) -> None:
    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    assert panel.file_label.full_text() == "File: in.toml"
    panel.metal_level.edit.setText("201")
    assert panel.is_modified
    assert panel.file_label.full_text() == "File: in.toml\nUnsaved changes"
    panel.metal_level.edit.setText("200")
    assert not panel.is_modified
    panel.ingates.add_button.click()
    assert panel.is_modified
    panel.ingates.rows[-1].remove_button.click()
    panel.filters_check.setChecked(False)
    assert panel.is_modified
    assert panel.save_file(tmp_path / "out.toml")
    panel.filters_check.setChecked(True)
    assert panel.is_modified


def test_nothing_is_unsaved_after_a_save(panel: GatingInputPanel, tmp_path: Path) -> None:
    _enter_full(panel)
    assert panel.is_modified
    assert panel.save_file(tmp_path / "out.toml")
    assert not panel.is_modified
    assert panel.file_label.full_text() == "File: out.toml"


def test_values_that_the_file_leaves_out_are_not_lost_without_a_question(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    source, target = _write(tmp_path / "in.toml", _FULL), tmp_path / "out.toml"
    panel.load_file(source)
    panel.pour_time_method.set_choice("chart")
    panel.chart_points.rows[0].mass.edit.setText("10")
    panel.pour_time_method.set_choice("sqrt_mass")
    panel.filters_check.setChecked(False)
    assert panel.save_file(target)
    assert panel.is_modified
    assert "Not in the file: values of a pour time method" in panel.file_label.full_text()
    assert not panel.load_file(source)
    assert dialogs.questions[-1].endswith("Discard them?")
    assert panel.chart_points.rows[0].mass.edit.text() == "10"
    dialogs.answer = QMessageBox.StandardButton.Discard
    assert panel.load_file(source)
    assert not panel.is_modified


@pytest.mark.parametrize(
    ("language", "filters", "question_end", "unsaved"),
    [
        ("en", "Gating inputs (*.toml);;All files (*)", " Discard them?", "Unsaved changes"),
        (
            "pl",
            "Dane układu wlewowego (*.toml);;Wszystkie pliki (*)",
            " Czy je odrzucić?",
            "Niezapisane zmiany",
        ),
    ],
)
def test_the_texts_about_files_follow_the_language(
    shown: _Window,
    tmp_path: Path,
    dialogs: _Dialogs,
    language: str,
    filters: str,
    question_end: str,
    unsaved: str,
) -> None:
    shown.set_language(language)
    panel = shown.panel
    assert not panel.load_dialog()  # no file chosen
    assert dialogs.filters == [filters]

    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    panel.gating_mass.edit.setText("7")
    assert panel.file_label.full_text().splitlines()[1:] == [unsaved]

    panel.filters_check.setChecked(False)
    assert panel.save_file(tmp_path / "out.toml")
    assert not panel.maybe_save_changes()
    assert dialogs.questions == [panel._left_out_text() + question_end]


def test_loading_asks_about_unsaved_changes(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    source = _write(tmp_path / "in.toml", _SMALL)
    _enter_full(panel)
    before = panel._state()
    dialogs.chosen = str(source)

    dialogs.answer = QMessageBox.StandardButton.Cancel
    assert not panel.load_dialog()
    assert panel._state() == before
    assert dialogs.questions == ["The gating inputs have unsaved changes. Save them?"]

    dialogs.answer = QMessageBox.StandardButton.Discard
    assert panel.load_dialog()
    assert panel.inputs() == _SMALL


@pytest.mark.parametrize(
    ("language", "question"),
    [
        (
            "en",
            "The gating inputs have unsaved changes. They cannot be saved as they are. "
            "Values that are missing or wrong: {count}. Each one is named below its field. "
            "Discard the changes?",
        ),
        (
            "pl",
            "Dane układu wlewowego mają niezapisane zmiany. W obecnym stanie nie można ich "
            "zapisać. Wartości brakujące lub błędne: {count}. Każda jest opisana pod swoim polem. "
            "Czy odrzucić zmiany?",
        ),
    ],
)
def test_inputs_that_cannot_be_saved_are_not_offered_for_saving(
    shown: _Window, tmp_path: Path, dialogs: _Dialogs, language: str, question: str
) -> None:
    shown.set_language(language)
    panel, buttons = shown.panel, QMessageBox.StandardButton
    source = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(source)
    panel.metal_level.edit.setText("")
    panel.gating_mass.edit.setText("x")
    before = panel._state()

    assert not panel.maybe_save_changes()
    assert dialogs.questions == [question.format(count=2)]
    assert dialogs.buttons == [(buttons.Discard | buttons.Cancel, buttons.Cancel)]
    assert panel._state() == before

    dialogs.answer = buttons.Discard
    assert panel.maybe_save_changes()
    assert dialogs.file_dialogs == 0
    assert dialogs.errors == []


def test_inputs_without_a_gate_level_only_are_offered_for_saving(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    buttons = QMessageBox.StandardButton
    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    panel.gate_level.edit.setText("")
    assert not panel.maybe_save_changes()
    panel.gate_level.edit.setText("x")
    assert not panel.maybe_save_changes()
    assert dialogs.questions[0] == "The gating inputs have unsaved changes. Save them?"
    assert "Values that are missing or wrong: 1." in dialogs.questions[1]
    assert dialogs.buttons == [
        (buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save),
        (buttons.Discard | buttons.Cancel, buttons.Cancel),
    ]


def test_saving_first_keeps_the_changes_in_a_file(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    source, target = _write(tmp_path / "in.toml", _SMALL), tmp_path / "out.toml"
    _enter_full(panel)
    dialogs.answer = QMessageBox.StandardButton.Save
    assert not panel.load_file(source)  # the file dialog was canceled
    assert panel.is_modified
    dialogs.chosen = str(target)
    assert panel.load_file(source)
    assert read_gating_input_file(target).to_inputs() == _FULL
    assert panel.inputs() == _SMALL


def test_saving_first_to_the_file_to_load_gives_the_saved_inputs(
    panel: GatingInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    source = _write(tmp_path / "in.toml", _SMALL)
    _enter_full(panel)
    dialogs.answer, dialogs.chosen = QMessageBox.StandardButton.Save, str(source)
    assert panel.load_file(source)
    assert panel.inputs() == _FULL


def test_closing_the_panel_keeps_the_inputs(shown: _Window) -> None:
    shown.show(640, 400)
    _enter_full(shown.panel)
    shown.panel.close()
    shown.panel.show()
    assert shown.panel.inputs() == _FULL


def test_the_window_is_told_about_changes(panel: GatingInputPanel, tmp_path: Path) -> None:
    told: list[bool] = []
    panel.inputs_changed.connect(lambda: told.append(True))
    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    assert len(told) == 1
    panel.gating_mass.edit.setText("6")
    assert len(told) == 2


@pytest.mark.parametrize(
    ("range_m", "low", "high"),
    [
        ((-1e-9, 0.1), "0", "100"),  # below the shown digits: no minus sign
        ((-0.0123456, 2.512125), "-12.35", "2512.13"),  # as in the Parting plane panel
    ],
)
def test_the_range_of_the_casting_is_rounded(
    panel: GatingInputPanel, range_m: tuple[float, float], low: str, high: str
) -> None:
    panel.set_mold_top(MoldOrientation.from_axis("+z"), range_m)
    assert f"is at {low} mm, its top at {high} mm." in panel.levels_note.text()


# -- language and layout ---------------------------------------------------------------


def _texts(panel: GatingInputPanel) -> list[str]:
    boxes = panel.findChildren(QComboBox)
    return [
        *(label.text() for label in panel.scroll_area.findChildren(QLabel)),
        *(box.itemText(index) for box in boxes for index in range(box.count())),
        panel.windowTitle(),
        panel.load_button.text(),
        panel.save_button.text(),
        panel.ingates.add_button.text(),
        panel.risers.add_button.text(),
        panel.fill_risers_button.text(),
        panel.chart_points.add_button.text(),
        panel.ingates.rows[0].remove_button.text(),
        panel.filters_check.text(),
        panel.confirm_levels_button.text(),
    ]


_SAME_IN_POLISH = {"", "X (mm)", "Y (mm)", "Z (mm)"}


def test_the_language_changes_while_the_panel_is_open(shown: _Window, tmp_path: Path) -> None:
    panel = shown.panel
    panel.load_file(_write(tmp_path / "in.toml", _ROUNDED))
    panel.gating_mass.edit.setText("5.25")
    panel.metal_level.edit.setText("1 2.5")
    panel.set_mold_top(MoldOrientation.from_axis("+z"), (0.0, 0.1125))
    panel.set_mold_top(MoldOrientation.from_axis("-z"), (-0.1125, 0.0))
    assert panel.levels_check_label.text()
    state = panel._state()
    english = _texts(panel)
    shown.set_language("pl")
    polish = _texts(panel)
    same = {before for before, after in zip(english, polish, strict=True) if before == after}
    assert same <= _SAME_IN_POLISH
    assert panel.gating_mass.edit.text() == "5,25"
    assert panel.metal_level.edit.text() == "1 2.5"  # no number: left as typed
    assert panel.metal_level.problem.startswith("To nie jest liczba")
    assert panel._state() == state
    assert panel.gate_level.value == -_NOISE
    shown.set_language("en")
    assert _texts(panel) == english
    assert panel.gating_mass.edit.text() == "5.25"


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("case", [None, "full", "chart", "rounded"])
def test_nothing_is_cut_off_in_a_small_window(
    shown: _Window, tmp_path: Path, case: str | None, language: str
) -> None:
    panel = shown.panel
    shown.set_language(language)
    if case is not None:
        panel.load_file(_write(tmp_path / "in.toml", _CASES[case]))
        panel.gating_mass.edit.setText("-1")
        panel.density_liquid.number.edit.setText("123,456")
        assert panel.density_liquid.number.note
        panel.set_mold_top(MoldOrientation(up=(0.6, 0.0, 0.8)), (-1.2345, 12.345))
        panel.set_mold_top(MoldOrientation(up=(0.0, -0.6, 0.8)), (-12.345, 1.2345))
        assert panel.levels_need_check
        for row in panel.chart_points.rows if case == "chart" else ():
            row.mass.edit.setText("123,456")
            assert row.mass.note
    shown.show(640, 400)
    body = panel.scroll_area.widget()
    assert body is not None
    # The panel scrolls, and only down.
    bar = panel.scroll_area.verticalScrollBar()
    assert bar.maximum() > 0
    assert body.width() <= panel.scroll_area.viewport().width()
    labels = [label for label in body.findChildren(QLabel) if label.isVisible()]
    assert len(labels) > 20
    for label in labels:
        assert label.height() >= label.heightForWidth(label.width()), label.text()
        assert label.width() >= label.minimumSizeHint().width(), label.text()
    for box in body.findChildren(QComboBox):
        if box.isVisible():
            assert box.width() >= box.minimumSizeHint().width()
            widest = max(
                box.fontMetrics().horizontalAdvance(box.itemText(index))
                for index in range(box.count())
            )
            assert box.width() > widest
    for edit in body.findChildren(QLineEdit):
        if edit.isVisible():
            fits = edit.fontMetrics().horizontalAdvance(edit.text()) < edit.width()
            assert fits or edit.text() in edit.toolTip()
    for widget in body.findChildren(QWidget):
        parent = widget.parentWidget()
        if widget.isVisible() and parent is not None:
            assert widget.geometry().right() <= parent.width()
    # The last field can be reached.
    bar.setValue(bar.maximum())
    shown.settle()
    last = panel.filter_ratio.source if case is not None else panel.filters_note
    bottom = last.mapTo(panel.scroll_area.viewport(), QPoint(0, last.height()))
    assert 0 < bottom.y() <= panel.scroll_area.viewport().height()


def test_the_fields_follow_a_font_change(shown: _Window, tmp_path: Path) -> None:
    panel = shown.panel
    panel.load_file(_write(tmp_path / "in.toml", _ROUNDED))
    shown.show(640, 400)
    before = panel.metal_level.edit.minimumWidth()
    font = shown.window.font()
    font.setPointSizeF(1.7 * font.pointSizeF())
    shown.window.setFont(font)
    shown.settle()
    assert panel.metal_level.edit.minimumWidth() > before
    body = panel.scroll_area.widget()
    assert body is not None
    assert body.width() <= panel.scroll_area.viewport().width()


def test_tab_goes_down_the_panel(shown: _Window, tmp_path: Path) -> None:
    panel = shown.panel
    shown.show(640, 400)
    shown.window.activateWindow()
    panel.load_file(_write(tmp_path / "in.toml", _CASES["chart"]))
    panel.ingates.add_button.click()
    shown.settle()
    body = panel.scroll_area.widget()
    assert body is not None
    panel.gate_level.edit.setFocus()
    panel.scroll_area.verticalScrollBar().setValue(0)
    places = []
    while True:
        widget = shown.window.focusWidget()
        assert widget is not None
        place = widget.mapTo(body, QPoint(0, 0))
        places.append((place.y(), place.x()))
        _assert_focus_in_view(shown, widget)
        if widget is panel.filter_ratio.source.edit:
            break
        QTest.keyClick(widget, Qt.Key.Key_Tab)
        shown.settle()
        assert len(places) < 200
    assert places == sorted(places)
    fields = [edit for edit in body.findChildren(QLineEdit) if edit.isVisible()]
    assert len(places) > len(fields)


def _tab_stops(shown: _Window) -> list[QWidget]:
    """The widgets that Tab reaches, from the first text to the check box for the filter."""
    panel = shown.panel
    last: QWidget = panel.filters_check
    # Not from the first text itself: setFocus also works on a label that Tab skips.
    panel.file_label.setFocus()
    QTest.keyClick(panel.file_label, Qt.Key.Key_Backtab)
    shown.settle()
    panel.scroll_area.verticalScrollBar().setValue(0)
    stops: list[QWidget] = []
    while not stops or stops[-1] is not last:
        widget = shown.window.focusWidget()
        assert widget is not None
        assert widget not in stops
        _assert_focus_in_view(shown, widget)
        stops.append(widget)
        QTest.keyClick(widget, Qt.Key.Key_Tab)
        shown.settle()
    return stops


@pytest.mark.parametrize("language", ["en", "pl"])
def test_tab_reaches_the_texts_of_the_panel_in_their_place(shown: _Window, language: str) -> None:
    panel = shown.panel
    shown.set_language(language)
    shown.show(640, 400)
    shown.window.activateWindow()
    texts: set[QLabel] = {
        panel.stored_label,
        panel.status_label,
        panel.calculate_label,
        panel.levels_note,
        panel.levels_check_label,
    }
    always: set[QLabel] = {
        panel.stored_label,
        panel.file_label,
        panel.status_label,
        panel.levels_note,
        panel.profile_label,
    }

    def assert_reached(expected: set[QLabel]) -> None:
        stops = _tab_stops(shown)
        # No heading, and no problem or note that a field has as its description.
        assert {stop for stop in stops if isinstance(stop, QLabel)} == expected
        body = panel.scroll_area.widget()
        assert body is not None
        places = [stop.mapTo(body, QPoint(0, 0)) for stop in stops]
        assert places == sorted(places, key=lambda place: (place.y(), place.x()))

    # The two texts that are not shown are no Tab stops.
    assert panel.calculate_label.isHidden()
    assert panel.levels_check_label.isHidden()
    assert_reached(always)

    # They get their place when they are shown, without a new row that sets the order again.
    panel.set_calculation_state(False, "Reason")
    panel.gate_level.edit.setText("10")
    panel.set_mold_top(MoldOrientation.from_axis("+z"), (0.0, 0.1))
    panel.set_mold_top(MoldOrientation.from_axis("-z"), (-0.1, 0.0))
    shown.settle()
    assert_reached(always | texts)

    for change in (panel.ingates.add_button, panel.ingates.rows[0].remove_button):
        change.click()
        shown.settle()
        assert_reached(always | texts)

    panel.confirm_levels()
    panel.set_calculation_state(True, "")
    shown.settle()
    assert_reached(always)


def test_the_keyboard_selects_the_texts_of_the_panel(shown: _Window) -> None:
    panel = shown.panel
    shown.show(640, 400)
    shown.window.activateWindow()
    panel.set_calculation_state(False, "Reason")
    panel.gate_level.edit.setText("10")
    panel.set_mold_top(MoldOrientation.from_axis("+z"), (0.0, 0.1))
    panel.set_mold_top(MoldOrientation.from_axis("-z"), (-0.1, 0.0))
    shown.settle()
    stops = _tab_stops(shown)
    for label in (
        panel.stored_label,
        panel.status_label,
        panel.calculate_label,
        panel.levels_note,
        panel.levels_check_label,
    ):
        # Without this the test would pass for any label: one gets the keys sent to it here.
        assert label in stops
        label.setFocus()
        QTest.keyClick(label, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyRelease(label, Qt.Key.Key_Shift)  # no modifier stays held
        assert label.selectedText() == label.text() != ""


def test_the_focus_goes_to_no_field_when_the_text_about_the_levels_hides(shown: _Window) -> None:
    panel = shown.panel
    shown.show(640, 400)
    panel.gate_level.edit.setText("10")
    panel.set_mold_top(MoldOrientation.from_axis("+z"), None)
    panel.set_mold_top(MoldOrientation.from_axis("-z"), None)
    # The focus moves on only in the active window, and another one may have become active.
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(shown.window)
    panel.levels_check_label.setFocus()
    assert shown.window.focusWidget() is panel.levels_check_label
    panel.set_mold_top(MoldOrientation.from_axis("+z"), None)
    assert panel.levels_check_label.isHidden()
    # A field would select its text, and the next key would replace it.
    assert shown.window.focusWidget() is panel.scroll_area


def test_the_focus_goes_to_no_field_when_the_reason_hides(shown: _Window) -> None:
    panel = shown.panel
    shown.show(640, 400)
    panel.set_calculation_state(False, "Reason")
    # The focus moves on only in the active window, and another one may have become active.
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(shown.window)
    panel.calculate_label.setFocus()
    assert shown.window.focusWidget() is panel.calculate_label
    panel.set_calculation_state(True, "")
    assert panel.calculate_label.isHidden()
    # The next text takes the focus: a key pressed there changes no input.
    assert shown.window.focusWidget() is panel.levels_note


def test_the_focus_stays_in_view_when_rows_come_and_go(shown: _Window) -> None:
    panel = shown.panel
    shown.show(640, 400)
    shown.window.activateWindow()
    for rows in (panel.ingates, panel.risers):
        for _ in range(4):
            rows.add_button.click()
            shown.settle()
            _assert_focus_in_view(shown, rows.rows[-1].entries[0].edit)
        first, second = rows.rows[:2]
        first.remove_button.click()
        shown.settle()
        _assert_focus_in_view(shown, second.entries[0].edit)
        rows.rows[-1].remove_button.click()
        shown.settle()
        _assert_focus_in_view(shown, rows.rows[-1].entries[0].edit)
    while panel.risers.rows:
        panel.risers.rows[0].remove_button.click()
    shown.settle()
    _assert_focus_in_view(shown, panel.risers.add_button)


def test_a_loaded_file_is_shown_from_the_top(shown: _Window, tmp_path: Path) -> None:
    panel = shown.panel
    shown.show(640, 400)
    bar = panel.scroll_area.verticalScrollBar()
    bar.setValue(bar.maximum())
    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    shown.settle()
    assert bar.value() == 0


@pytest.mark.parametrize("language", ["en", "pl"])
def test_no_two_fields_share_a_name(shown: _Window, tmp_path: Path, language: str) -> None:
    panel = shown.panel
    panel.load_file(_write(tmp_path / "in.toml", _CASES["chart"]))
    shown.set_language(language)
    names = [entry.name for entry in (*panel._fixed_entries(), *panel._row_entries())]
    assert len(set(names)) == len(names)


def test_an_offered_gate_level_stands_in_for_an_empty_field_only(
    shown: _Window, tmp_path: Path
) -> None:
    panel = shown.panel
    panel.load_file(_write(tmp_path / "inputs.toml", _FULL, gate_level_m=None))
    assert not panel.takes_offered_gate_level
    assert panel.gate_level_note.isHidden()
    panel.set_offered_gate_level(0.0125)
    assert panel.takes_offered_gate_level
    assert panel.inputs() == dataclasses.replace(_FULL, gate_level_m=0.0125)
    assert "12.5 mm" in panel.gate_level_note.text()
    assert panel.status_label.text() == "No value is missing or wrong."
    assert not panel.is_modified
    shown.set_language("pl")
    assert "12,5 mm" in panel.gate_level_note.text()

    panel.gate_level.edit.setText("abc")
    assert panel.inputs() is None
    panel.gate_level.edit.setText("-10")
    assert not panel.takes_offered_gate_level
    assert panel.gate_level_note.isHidden()
    assert panel.inputs() == _FULL
    panel.gate_level.edit.setText("")
    panel.set_offered_gate_level(None)
    assert panel.inputs() is None


_EMPTY_LEVEL = {
    "en": (
        "Empty: the calculation takes the height of the parting plane of the project, 12.5 mm. "
        "The file is saved without a gate level."
    ),
    "pl": (
        "Puste pole: obliczenie przyjmuje wysokość płaszczyzny podziału z projektu, 12,5 mm. "
        "Plik jest zapisywany bez poziomu odniesienia."
    ),
}
_CHECK_START = {
    "en": "The mold top was +Z when the levels were entered, and is \N{MINUS SIGN}Z now.",
    "pl": "Gdy wpisywano poziomy, górą formy był kierunek +Z, a teraz jest \N{MINUS SIGN}Z.",
}
_METHOD_NOTE = {
    "en": "Only the values of the chosen method are saved.",
    "pl": "Zapisywane są tylko wartości wybranej metody.",
}
_INGATES_START = {
    "en": "The point where the ingate meets the casting, in model coordinates.",
    "pl": "Punkt, w którym wlew doprowadzający łączy się z odlewem, we współrzędnych modelu.",
}
_FILTERS_NOTE = {
    "en": "The values of the filter are saved only while this is checked.",
    "pl": "Wartości filtra są zapisywane tylko wtedy, gdy to pole jest zaznaczone.",
}
_PLACING_START = {
    "en": "Click on the casting to place an ingate.",
    "pl": "Kliknij odlew, aby umieścić wlew doprowadzający.",
}


def _other(language: str) -> str:
    return "pl" if language == "en" else "en"


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_screen_reader_is_told_which_level_an_empty_field_stands_for(
    shown: _Window, tmp_path: Path, language: str
) -> None:
    panel = shown.panel
    shown.set_language(language)
    panel.load_file(_write(tmp_path / "in.toml", _FULL, gate_level_m=None))
    editor = panel.gate_level.editor
    assert editor.accessibleDescription() == panel.gate_level.problem != ""
    panel.set_offered_gate_level(0.0125)
    assert editor.accessibleDescription() == _EMPTY_LEVEL[language]
    assert panel.gate_level_note.text() == _EMPTY_LEVEL[language]
    shown.set_language(_other(language))
    assert editor.accessibleDescription() == _EMPTY_LEVEL[_other(language)]
    shown.set_language(language)

    panel.gate_level.edit.setText("-10")
    assert editor.accessibleDescription() == ""
    panel.gate_level.edit.setText("")
    assert editor.accessibleDescription() == _EMPTY_LEVEL[language]
    panel.set_offered_gate_level(None)
    assert editor.accessibleDescription() == panel.gate_level.problem != ""


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_screen_reader_is_told_what_is_confirmed_about_the_levels(
    shown: _Window, tmp_path: Path, language: str
) -> None:
    panel = shown.panel
    shown.set_language(language)
    panel.set_mold_top(MoldOrientation.from_axis("+z"), None)
    panel.load_file(_write(tmp_path / "in.toml", _FULL))
    controls = (panel.confirm_levels_button, panel.gate_level.editor, panel.metal_level.editor)
    assert [control.accessibleDescription() for control in controls] == ["", "", ""]

    panel.set_mold_top(MoldOrientation.from_axis("-z"), None)
    for now in (_other(language), language):
        shown.set_language(now)
        check = panel.levels_check_label.text()
        assert check.startswith(_CHECK_START[now])
        assert [control.accessibleDescription() for control in controls] == [check] * 3

    # A problem, the note about a reading and the note about the empty field stay.
    panel.gate_level.edit.setText("100")
    panel.metal_level.edit.setText("1,200")
    entry = panel.metal_level
    assert entry.problem
    assert entry.note
    panel.set_mold_top(MoldOrientation.from_axis("+z"), None)
    panel.set_mold_top(MoldOrientation.from_axis("-x"), None)
    check = panel.levels_check_label.text()
    assert check
    assert entry.editor.accessibleDescription() == f"{entry.problem} {entry.note} {check}"
    panel.gate_level.edit.setText("")
    panel.set_offered_gate_level(0.0125)
    panel.set_mold_top(MoldOrientation.from_axis("+x"), None)
    check = panel.levels_check_label.text()
    assert check
    empty = _EMPTY_LEVEL[language]
    assert panel.gate_level.editor.accessibleDescription() == f"{empty} {check}"

    panel.confirm_levels_button.click()
    assert panel.levels_check_label.isHidden()
    assert panel.confirm_levels_button.accessibleDescription() == ""
    assert panel.gate_level.editor.accessibleDescription() == empty
    assert panel.metal_level.editor.accessibleDescription() == " ".join(
        filter(None, (entry.problem, entry.note))
    )


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_screen_reader_is_told_how_to_place_while_placing(shown: _Window, language: str) -> None:
    panel = shown.panel
    shown.set_language(language)
    button = panel.place_button
    panel.set_placing_state(available=True, active=False)
    assert button.accessibleDescription() == ""
    panel.set_placing_state(available=True, active=True)
    for now in (_other(language), language):
        shown.set_language(now)
        assert button.accessibleDescription() == panel.place_note.text()
        assert button.accessibleDescription().startswith(_PLACING_START[now])
    panel.set_placing_state(available=True, active=False)
    assert button.accessibleDescription() == ""
    shown.set_language(_other(language))
    assert button.accessibleDescription() == "", "a language switch brings no hidden note back"


def _described_by(panel: GatingInputPanel, text: str) -> list[QWidget]:
    """The controls of the panel in use that have ``text`` in their description."""
    body = panel.scroll_area.widget()
    assert body is not None
    return [
        widget
        for widget in body.findChildren(QWidget)
        if text in widget.accessibleDescription() and widget.isVisibleTo(body)
    ]


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_screen_reader_is_told_what_is_saved_of_the_pour_time_and_the_filter(
    shown: _Window, language: str
) -> None:
    panel = shown.panel
    for now in (language, _other(language), language):
        shown.set_language(now)
        assert panel.pour_time_note.text() == _METHOD_NOTE[now]
        assert panel.filters_note.text() == _FILTERS_NOTE[now]
        # The problem of the field stays, and comes first.
        method = panel.pour_time_method
        assert method.problem
        assert method.editor.accessibleDescription() == f"{method.problem} {_METHOD_NOTE[now]}"
        assert panel.filters_check.accessibleDescription() == _FILTERS_NOTE[now]

    method.set_choice(method.choices[0])
    panel.filters_check.click()
    assert method.editor.accessibleDescription() == _METHOD_NOTE[language]
    assert panel.filters_check.accessibleDescription() == _FILTERS_NOTE[language]
    assert _described_by(panel, _METHOD_NOTE[language]) == [method.editor]
    assert _described_by(panel, _FILTERS_NOTE[language]) == [panel.filters_check]


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_screen_reader_is_told_what_an_ingate_needs_at_its_first_field(
    shown: _Window, language: str
) -> None:
    panel = shown.panel
    shown.set_language(language)

    def assert_told(count: int) -> None:
        note = panel.ingates_note.text()
        firsts = [row.point[0] for row in panel.ingates.rows]
        assert len(firsts) == count
        assert _described_by(panel, note) == [first.editor for first in firsts]
        for first in firsts:
            expected = " ".join(filter(None, (first.problem, first.note, note)))
            assert first.editor.accessibleDescription() == expected

    assert panel.ingates_note.text().startswith(_INGATES_START[language])
    assert_told(1)
    panel.ingates.add_button.click()
    assert_told(2)
    # A problem and the note about a reading come first.
    panel.ingates.rows[0].point[0].edit.setText("abc")
    panel.ingates.rows[1].point[0].edit.setText("1,200")
    assert panel.ingates.rows[0].point[0].problem
    assert panel.ingates.rows[1].point[0].note
    assert_told(2)
    shown.set_language(_other(language))
    assert panel.ingates_note.text().startswith(_INGATES_START[_other(language)])
    assert_told(2)
    panel.ingates.rows[0].remove_button.click()
    assert_told(1)
    # The 3D view adds and removes rows too.
    panel.set_ingate_point(2, (0.0, 0.0, 0.0))
    assert_told(2)
    panel.remove_ingate(1)
    assert_told(1)


def test_ingate_points_come_and_go_from_outside(panel: GatingInputPanel, tmp_path: Path) -> None:
    panel.load_file(_write(tmp_path / "inputs.toml", _FULL))
    first, second = (ingate.point_m for ingate in _FULL.ingates)
    assert list(panel.ingate_points_m) == [first, second]
    changes: list[int] = []
    panel.inputs_changed.connect(lambda: changes.append(1))

    third = (_NOISE, 1 / 3, -1 / 7)
    panel.set_ingate_point(3, third)
    assert list(panel.ingate_points_m) == [first, second, third], "every digit is kept"
    assert panel.ingates.rows[2].heading.text() == "Ingate 3"
    assert panel.is_modified
    panel.set_ingate_point(1, third)
    assert list(panel.ingate_points_m) == [third, second, third]
    assert panel.ingates.rows[0].area.value == pytest.approx(0.0005)
    panel.remove_ingate(1)
    assert list(panel.ingate_points_m) == [second, third]
    assert panel.ingates.rows[0].heading.text() == "Ingate 1"
    assert panel.ingates.rows[0].area.value == pytest.approx(0.0006)
    panel.remove_ingate(2)
    panel.remove_ingate(1)
    assert list(panel.ingate_points_m) == [None]
    assert panel.ingates.rows[0].area.is_blank
    assert len(changes) == 5


@pytest.mark.parametrize("case", ["full", "chart"])
def test_clear_empties_every_field(panel: GatingInputPanel, tmp_path: Path, case: str) -> None:
    empty = panel._state()
    panel.load_file(_write(tmp_path / "inputs.toml", _CASES[case]))
    panel.gating_mass.edit.setText("7")
    panel.clear()
    assert panel._state() == empty
    assert not panel.is_modified
    assert panel.path is None
    assert panel.file_text() == "File: none yet"


def test_the_buttons_only_ask_the_window(panel: GatingInputPanel) -> None:
    asked: list[object] = []
    panel.calculation_requested.connect(lambda: asked.append("calculate"))
    panel.placing_requested.connect(asked.append)
    panel.calculate_button.click()
    assert not asked, "disabled until the window can calculate"
    assert panel.place_button.isHidden()
    panel.set_calculation_state(True, "")
    panel.set_placing_state(available=True, active=False)
    panel.calculate_button.click()
    panel.place_button.click()
    assert asked == ["calculate", True]
    panel.set_placing_state(available=True, active=True)
    assert not panel.place_note.isHidden()
    panel.set_calculation_state(False, "a reason")
    assert panel.calculate_label.text() == "a reason"


# -- volumes of the list of risers -----------------------------------------------------


def _volumes(panel: GatingInputPanel) -> list[float | None]:
    return [row.volume.value for row in panel.risers.rows]


def test_the_volumes_of_the_list_count_as_typed(
    panel: GatingInputPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    path = _write(tmp_path / "in.toml", _SMALL)
    panel.load_file(path)
    changes: list[None] = []
    panel.inputs_changed.connect(lambda: changes.append(None))
    volumes_m3 = (1 / 3e3, 0.0002)  # the first one is shown rounded
    panel.take_riser_volumes(volumes_m3)
    assert changes == [None]
    assert [row.heading.text() for row in panel.risers.rows] == ["Riser 1", "Riser 2"]
    assert panel.risers.rows[1].volume.edit.text() == "200"
    assert panel.is_modified
    inputs = panel.inputs()
    assert inputs is not None
    assert inputs.riser_volumes_m3 == volumes_m3

    assert not panel.maybe_save_changes()  # the answer is Cancel
    assert dialogs.questions == ["The gating inputs have unsaved changes. Save them?"]
    assert panel.save_file(path)
    assert not panel.is_modified
    assert read_gating_input_file(path).riser_volumes_m3 == volumes_m3


def test_volumes_are_replaced_only_after_a_question(
    panel: GatingInputPanel, dialogs: _Dialogs
) -> None:
    buttons = QMessageBox.StandardButton
    assert panel.may_replace_riser_volumes((0.0003,))
    panel.risers.add_button.click()  # an empty field holds nothing to lose
    assert panel.may_replace_riser_volumes((0.0003,))
    panel.risers.rows[0].volume.edit.setText("300")
    assert panel.may_replace_riser_volumes((0.0003,))  # the same volume
    assert dialogs.questions == []

    dialogs.answer = buttons.No
    assert not panel.may_replace_riser_volumes((0.0004,))
    assert not panel.may_replace_riser_volumes((0.0003, 0.0003))
    dialogs.answer = buttons.Yes
    assert panel.may_replace_riser_volumes((0.0004,))
    panel.risers.rows[0].volume.edit.setText("3oo")  # no number, but typed
    assert panel.may_replace_riser_volumes((0.0004,))
    assert len(dialogs.questions) == 4
    assert dialogs.buttons == [(buttons.Yes | buttons.No, buttons.No)] * 4


def test_the_note_about_an_earlier_list_belongs_to_the_volumes_from_it(
    panel: GatingInputPanel, tmp_path: Path
) -> None:
    def shows_note() -> bool:
        assert panel.riser_list_label.isHidden() == (not panel.riser_list_label.text())
        return not panel.riser_list_label.isHidden()

    path = _write(tmp_path / "in.toml", _FULL)
    panel.load_file(path)
    panel.set_listed_riser_volumes((0.0005,))
    assert not shows_note()  # the volumes of the file never came from a list

    panel.take_riser_volumes((0.0005, 0.0006))
    assert not shows_note()
    panel.set_listed_riser_volumes((0.0005, 0.0007))
    assert shows_note()
    note = panel.riser_list_label.text()
    assert _volumes(panel) == [0.0005, 0.0006]
    first, second = panel.risers.rows
    assert note in panel.fill_risers_button.accessibleDescription()
    assert first.volume.editor.accessibleDescription() == note
    panel.set_listed_riser_volumes((0.0005, 0.0006))  # the change was taken back
    assert not shows_note()

    panel.set_listed_riser_volumes(())
    first.volume.edit.setText("1")
    assert shows_note()  # the second one is still from the list
    assert first.volume.editor.accessibleDescription() == ""
    second.volume.edit.setText("2")
    assert not shows_note()

    panel.take_riser_volumes((0.0005, 0.0006))
    panel.set_listed_riser_volumes((0.0005,))
    assert shows_note()
    panel.risers.rows[1].remove_button.click()
    panel.risers.rows[0].remove_button.click()
    assert not shows_note()

    for empty in (panel.clear, lambda: panel._show_content(read_gating_input_file(path))):
        panel.take_riser_volumes(_FULL.riser_volumes_m3)
        panel.set_listed_riser_volumes((0.0005,))
        assert shows_note()
        empty()
        panel.set_listed_riser_volumes((0.0008,))
        assert not shows_note()
