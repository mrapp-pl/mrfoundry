"""The form for the inputs of a solidification run (needs Qt).

Every value is FICTITIOUS: round numbers that make the conversions easy to follow, or numbers with
many digits, and source keys that name no real source.
"""

from __future__ import annotations

import dataclasses
import importlib
import os
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QStyle,
    QStyleOptionFrame,
    QWidget,
)

from mrfoundry.app.input_entries import Entry
from mrfoundry.app.input_file_replacement import Unreadable
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.side_panel import plain_tool_tip
from mrfoundry.app.solidification_input_file import (
    SolidificationInputFile,
    read_solidification_input_file,
)
from mrfoundry.app.solidification_input_form import SolidificationInputForm, empty_content
from mrfoundry.app.solidification_input_panel import SolidificationInputPanel
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.core.profile import ProfileResolver, load_profile
from mrfoundry.geometry import t0
from mrfoundry.solid import Convection, Side
from mrfoundry.workflow import BodyRole, SourcedValue, prepare_solidification

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
fake = importlib.import_module("fictitious_solidification")

pytestmark = pytest.mark.gui

FULL = """
end_time_s = 1000.5
stop_when_solid = false
output_times_s = [10, 20.5]
safety_factor = 0.25
alloy_id = "fake_alloy"
sand_material = " fake_sand "
mold_type = "fake_mold"
pour_temperature_k = { value = 1000.0, source_keys = ["Fake2000", "Fake2001"] }
mold_temperature_k = { value = 300 }
sand_thickness_m = [[0, 0.02], [0.03, 0.04], [0.05, 0.06]]
spacing_m = 0.005
thinnest_wall_m = 0.01
metal_contents = false
open_casting_top = true
up = [0, 0.6, 0.8]
mold_above_open_top_m = 0

[[bodies]]
name = "riser 1"
role = "riser"
file = "models/riser.stl"
unit = "mm"
open_top = true

[[bodies]]
name = "chill 1"
role = "chill"
file = "chill.step"
material = "fake_chill"

[outer.open_metal]
kind = "convection"
heat_transfer_coefficient_w_per_m2_k = 10
environment_temperature_k = 300
source = "FakeCooling2000"

[outer.sides.x_min]
kind = "symmetry_plane"

[outer.sides.z_max]
kind = "convection"
heat_transfer_coefficient_w_per_m2_k = 20
environment_temperature_k = 310

[outer.sides.outside]
kind = "adiabatic"

[[thermocouples]]
name = "center"
position_m = [0.01, -0.02, 0.03]
"""
"""FICTITIOUS. Every key but ``time_step_s``, which excludes ``safety_factor``."""

REQUIRED = """
[[bodies]]
name = "core"
role = "core"
file = "core.step"

[outer.sides.y_max]
kind = "convection"
heat_transfer_coefficient_w_per_m2_k = 10
environment_temperature_k = 300

[[thermocouples]]
name = "center"
position_m = [0, 0, 0]
"""
"""FICTITIOUS. Only the keys that the reader demands in a table."""

DIGITS = """
end_time_s = 1000.0000000000001
output_times_s = [0.30000000000000004, 0.3333333333333333]
time_step_s = 0.1428571428571428492127
pour_temperature_k = { value = 1000.1000000000001, source_keys = ["Fake2000"] }
mold_temperature_k = { value = 1e-20 }
sand_thickness_m = 0.030000000000000002
spacing_m = 0.0033333333333333335
thinnest_wall_m = 1e-19
up = [0.1, 0.30000000000000004, -0.0]
mold_above_open_top_m = 1e300

[outer.open_metal]
kind = "convection"
heat_transfer_coefficient_w_per_m2_k = 10.000000000000002
environment_temperature_k = 300.00000000000006

[[thermocouples]]
name = "center"
position_m = [0.1111111111111111, -0.30000000000000004, 1e-17]
"""
"""FICTITIOUS. Numbers with more digits than a field shows, or that a conversion rounds."""

REFUSED_BY_A_RUN = """
safety_factor = 2
time_step_s = -1
output_times_s = [3, 2]
pour_temperature_k = { value = -5 }
sand_thickness_m = -0.1
spacing_m = 0
up = [0, 0, 0]
mold_above_open_top_m = -1

[outer]
"""
"""FICTITIOUS. What the reader takes, although a run does not."""

CASES = {
    "empty": "",
    "full": FULL,
    "time step": FULL.replace("safety_factor", "time_step_s"),
    "required": REQUIRED,
    "digits": DIGITS,
    "refused by a run": REFUSED_BY_A_RUN,
}


class _Window:
    """The panel, wired as the app wires its panels."""

    def __init__(self, app: QApplication) -> None:
        self._app = app
        self.switcher = LanguageSwitcher(app)
        self.panel = SolidificationInputPanel()
        self.panel.decimal_point = lambda: language_decimal_point(self.switcher.language)

    def set_language(self, language: str) -> None:
        self.switcher.set_language(language)
        self.settle()

    def show(self) -> None:
        self.panel.resize(640, 480)
        self.panel.show()
        self.settle()

    def settle(self) -> None:
        for _ in range(10):
            self._app.processEvents()


class _Dialogs:
    """Answers the dialogs of the panel and records what they said."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answer = QMessageBox.StandardButton.Cancel
        self.chosen: list[str] = []
        """The answers of the file dialogs, in order; none is chosen when there is none left."""
        self.starts: list[str] = []
        self.questions: list[str] = []
        self.offered: list[QMessageBox.StandardButton] = []
        self.errors: list[str] = []
        self.losses: list[str] = []
        self.loss_answers: list[QMessageBox.ButtonRole] = []
        self.while_asking: Callable[[], object] = lambda: None
        self._clicked: QAbstractButton | None = None
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self._message(box))
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: self._clicked)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", self._file)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", self._file)

    def _message(self, box: QMessageBox) -> None:
        assert box.textFormat() == Qt.TextFormat.PlainText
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
        offered, default = args[3:]
        self.offered.append(offered)
        # The Enter key never discards the inputs.
        buttons = QMessageBox.StandardButton
        assert default == (buttons.Save if offered & buttons.Save else buttons.Cancel)
        return self.answer

    def _file(self, *args: Any) -> tuple[str, str]:
        self.starts.append(args[2])
        return (self.chosen.pop(0) if self.chosen else ""), ""


@pytest.fixture
def shown(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[_Window]:
    window = _Window(qapp)
    yield window
    try:
        dispose_window(qapp, window.panel)
    finally:
        window.set_language("en")


@pytest.fixture
def panel(shown: _Window) -> SolidificationInputPanel:
    return shown.panel


@pytest.fixture
def form(panel: SolidificationInputPanel) -> SolidificationInputForm:
    return panel.form


@pytest.fixture(autouse=True)
def dialogs(monkeypatch: pytest.MonkeyPatch) -> _Dialogs:
    return _Dialogs(monkeypatch)


def _write(path: Path, text: str) -> Path:
    path.write_text(text, "utf-8")
    return path


def _digits(content: SolidificationInputFile) -> str:
    """The content without its path, as a text that tells -0.0 from 0.0 and holds every digit."""
    return repr(dataclasses.replace(content, path=Path()))


def _entry(form: SolidificationInputForm, name: str) -> Any:
    entry: Any = form
    for part in name.split("."):
        if part.isdigit():
            entry = entry[int(part)]
        elif part in tuple(Side):
            entry = entry[Side(part)]
        else:
            entry = getattr(entry, part)
    return entry


# -- open and save ---------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("case", CASES)
def test_an_untouched_file_is_saved_with_exactly_its_content(
    shown: _Window, tmp_path: Path, case: str, language: str
) -> None:
    panel = shown.panel
    path = _write(tmp_path / "in.toml", CASES[case])
    before = read_solidification_input_file(path)
    shown.set_language(language)
    assert panel.open_file(path)
    shown.set_language("en" if language == "pl" else "pl")
    assert panel.form.problems() == {}
    assert not panel.is_modified

    other = tmp_path / "saved.toml"
    assert panel.save_file(other)
    after = read_solidification_input_file(other)
    assert after == dataclasses.replace(before, path=other)
    assert _digits(after) == _digits(before)
    assert panel.path == other
    assert not panel.is_modified

    assert panel.open_file(other)
    assert _digits(panel.form.content(other)) == _digits(before)


def test_the_full_example_sets_every_key(tmp_path: Path) -> None:
    empty = empty_content(tmp_path)
    contents = [
        read_solidification_input_file(_write(tmp_path / "in.toml", CASES[case]))
        for case in ("full", "time step")
    ]
    for field in dataclasses.fields(SolidificationInputFile):
        assert any(
            getattr(content, field.name) != getattr(empty, field.name) for content in contents
        ), field.name


def test_the_empty_content_is_that_of_an_empty_file(tmp_path: Path) -> None:
    path = _write(tmp_path / "in.toml", "")
    assert read_solidification_input_file(path) == empty_content(path)


def test_an_edited_field_changes_only_its_own_value(
    panel: SolidificationInputPanel, tmp_path: Path
) -> None:
    path = _write(tmp_path / "in.toml", DIGITS)
    before = read_solidification_input_file(path)
    assert panel.open_file(path)
    panel.form.spacing.edit.setText("5")
    assert panel.is_modified
    assert panel.save()
    after = read_solidification_input_file(path)
    assert _digits(after) == _digits(dataclasses.replace(before, spacing_m=0.005))


def test_a_field_with_its_old_text_again_has_its_exact_number_again(
    panel: SolidificationInputPanel, tmp_path: Path
) -> None:
    assert panel.open_file(_write(tmp_path / "in.toml", DIGITS))
    spacing = panel.form.spacing
    shown_text = spacing.edit.text()
    spacing.edit.setText("5")
    spacing.edit.setText(shown_text)
    assert spacing.value == 0.0033333333333333335
    assert not panel.is_modified


def test_every_field_shows_the_unit_of_the_foundry(shown: _Window, tmp_path: Path) -> None:
    form = shown.panel.form
    assert shown.panel.open_file(_write(tmp_path / "in.toml", FULL))
    texts = {
        "end_time": "1000.5",
        "output_times": "10; 20.5",
        "pour_temperature.number": "726.85",
        "pour_temperature.source": "Fake2000, Fake2001",
        "sand_sides.1": "20",
        "spacing": "5",
        "open_metal.environment": "26.85",
        "sides.z_max.coefficient": "20",
        "thermocouples.rows.0.position.1": "-20",
        "up_vector.1": "0.6",
    }
    for name, text in texts.items():
        assert _entry(form, name).edit.text() == text, name
    shown.set_language("pl")
    for name, text in texts.items():
        if not name.endswith("source"):
            assert _entry(form, name).edit.text() == text.replace(".", ","), name
    assert not shown.panel.is_modified


# -- entering --------------------------------------------------------------------------


def test_every_input_can_be_entered(
    shown: _Window, tmp_path: Path, dialogs: _Dialogs, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel, form = shown.panel, shown.panel.form
    form.bodies.add_button.click()
    form.bodies.add_button.click()
    form.thermocouples.add_button.click()
    form.stop_when_solid.box.setChecked(False)
    form.metal_contents.box.setChecked(False)
    form.sand_by_side.box.setChecked(True)
    form.open_casting_top.box.setChecked(True)
    form.up.set_choice("other")
    riser, chill = form.bodies.rows
    riser.role.set_choice("riser")
    riser.unit.set_choice("mm")
    riser.open_top.box.setChecked(True)
    chill.role.set_choice("chill")
    form.open_metal.kind.set_choice("convection")
    form.sides[Side.X_MIN].kind.set_choice("symmetry_plane")
    form.sides[Side.Z_MAX].kind.set_choice("convection")
    form.sides[Side.OUTSIDE].kind.set_choice("adiabatic")
    dialogs.chosen = [str(tmp_path / "models/riser.stl"), str(tmp_path / "chill.step")]
    riser.file.button.click()
    chill.file.button.click()
    for name, text in {
        "end_time": "1000,5",
        "output_times": "10; 20.5",
        "safety_factor": "0.25",
        "alloy": "fake_alloy",
        "sand_material": "fake_sand",
        "mold_type": "fake_mold",
        "pour_temperature.number": "726.85",
        "pour_temperature.source": "Fake2000,Fake2001",
        "mold_temperature.number": "26.85",
        "sand_sides.0": "0",
        "sand_sides.1": "20",
        "sand_sides.2": "30",
        "sand_sides.3": "40",
        "sand_sides.4": "50",
        "sand_sides.5": "60",
        "spacing": "5",
        "thinnest_wall": "10",
        "up_vector.0": "0",
        "up_vector.1": "0.6",
        "up_vector.2": "0.8",
        "mold_above": "0",
        "bodies.rows.0.name": "riser 1",
        "bodies.rows.1.name": "chill 1",
        "bodies.rows.1.material": "fake_chill",
        "open_metal.coefficient": "10",
        "open_metal.environment": "26.85",
        "open_metal.source": "FakeCooling2000",
        "sides.z_max.coefficient": "20",
        "sides.z_max.environment": "36.85",
        "thermocouples.rows.0.name": "center",
        "thermocouples.rows.0.position.0": "10",
        "thermocouples.rows.0.position.1": "-20",
        "thermocouples.rows.0.position.2": "30",
    }.items():
        QTest.keyClicks(_entry(form, name).edit, text)
    assert form.problems() == {}

    path = tmp_path / "in.toml"
    assert panel.save_file(path)
    entered = read_solidification_input_file(path)
    expected = read_solidification_input_file(
        _write(tmp_path / "expected.toml", FULL.replace('" fake_sand "', '"fake_sand"'))
    )
    assert entered == dataclasses.replace(expected, path=path)


@pytest.mark.parametrize("language", ["en", "pl"])
def test_every_field_starts_empty_without_an_example(shown: _Window, language: str) -> None:
    shown.set_language(language)
    panel = shown.panel
    panel.form.bodies.add_button.click()
    panel.form.thermocouples.add_button.click()
    edits = panel.findChildren(QLineEdit)
    assert len(edits) > 40
    assert all(edit.text() == edit.placeholderText() == "" for edit in edits)
    assert all(box.currentIndex() == 0 for box in panel.findChildren(QComboBox))
    checked = [box for box in panel.findChildren(QCheckBox) if box.isChecked()]
    assert checked == [panel.form.stop_when_solid.box, panel.form.metal_contents.box]


def test_empty_fields_stay_out_of_the_file(panel: SolidificationInputPanel, tmp_path: Path) -> None:
    path = tmp_path / "in.toml"
    assert panel.save_file(path)
    lines = path.read_text("utf-8").splitlines()
    assert [line for line in lines if line and not line.startswith("#")] == []


def test_a_cleared_field_leaves_the_file(panel: SolidificationInputPanel, tmp_path: Path) -> None:
    path = _write(tmp_path / "in.toml", FULL)
    assert panel.open_file(path)
    form = panel.form
    for entry in (form.spacing, form.alloy, form.output_times, form.pour_temperature.source):
        entry.edit.clear()
    form.up.set_choice(None)
    form.open_metal.kind.set_choice(None)
    form.sand_by_side.box.setChecked(False)
    assert panel.save()
    given = read_solidification_input_file(path)
    for value in (given.spacing_m, given.alloy_id, given.up, given.sand_thickness_m):
        assert value is None
    assert given.output_times_s == ()
    assert given.pour_temperature_k == SourcedValue(1000.0, ())
    assert given.outer is not None
    assert given.outer.open_metal is None


def test_a_missing_source_is_never_filled_in(
    panel: SolidificationInputPanel, tmp_path: Path
) -> None:
    path = _write(tmp_path / "in.toml", REQUIRED + "[outer.open_metal]\nkind = 'adiabatic'\n")
    assert panel.open_file(path)
    side = panel.form.sides[Side.Y_MAX]
    assert side.source.edit.text() == ""
    side.coefficient.edit.setText("15")
    assert panel.save()
    assert "source" not in path.read_text("utf-8")
    outer = read_solidification_input_file(path).outer
    assert outer is not None
    assert outer.sides[Side.Y_MAX] == Convection(15.0, 300.0, TODO_SOURCE)


@pytest.mark.parametrize(
    ("choice", "vector"),
    [
        ("+x", (1.0, 0.0, 0.0)),
        ("-x", (-1.0, 0.0, 0.0)),
        ("+y", (0.0, 1.0, 0.0)),
        ("-y", (0.0, -1.0, 0.0)),
        ("+z", (0.0, 0.0, 1.0)),
        ("-z", (0.0, 0.0, -1.0)),
    ],
)
def test_the_direction_that_is_up_can_be_chosen(
    panel: SolidificationInputPanel,
    tmp_path: Path,
    choice: str,
    vector: tuple[float, float, float],
) -> None:
    panel.form.up.set_choice(choice)
    assert all(entry.isHidden() for entry in panel.form.up_vector)
    path = tmp_path / "in.toml"
    assert panel.save_file(path)
    assert read_solidification_input_file(path).up == vector
    assert panel.open_file(path)
    assert panel.form.up.choice == choice


def test_every_kind_of_body_and_unit_can_be_chosen(form: SolidificationInputForm) -> None:
    form.bodies.add_button.click()
    (row,) = form.bodies.rows
    assert set(row.role.choices) == {role.value for role in BodyRole} - {"casting"}
    assert row.unit.choices == ("mm", "cm", "m", "in")


def test_the_file_dialog_of_a_body_starts_next_to_its_file(
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    form = panel.form
    form.bodies.add_button.click()
    form.bodies.rows[0].file.button.click()
    assert form.bodies.rows[0].file.path is None
    assert panel.open_file(_write(tmp_path / "in.toml", FULL)) is False  # unsaved: canceled
    dialogs.answer = QMessageBox.StandardButton.Discard
    assert panel.open_file(tmp_path / "in.toml")
    form.bodies.rows[0].file.button.click()
    form.bodies.add_button.click()
    form.bodies.rows[2].file.button.click()
    assert dialogs.starts == ["", str(tmp_path / "models"), str(tmp_path)]


# -- refused input ---------------------------------------------------------------------

_REFUSED = [
    ("end_time", "abc", "Not a number", "To nie jest liczba"),
    ("end_time", "0", "Must be greater than 0", "Wartość musi być większa od 0"),
    ("output_times", "10, 20", "Not a list of numbers", "To nie jest lista liczb"),
    ("output_times", "20; 10", "Every time must be greater", "Każdy czas musi być większy"),
    ("output_times", "10; 2000", "Every time must lie between", "Każdy czas musi leżeć"),
    ("safety_factor", "1.5", "Must be greater than 0 and at", "Wartość musi być większa od 0 i"),
    ("time_step", "1", "Give either", "Podaj albo"),
    ("pour_temperature.number", "", "Missing: a source", "Brak: podano źródło"),
    ("pour_temperature.source", "TODO(source)", "TODO(source) is not", "TODO(source) nie jest"),
    ("sand_sides.2", "", "Missing: give a value for every", "Brak: podaj wartość dla każdej"),
    ("spacing", "1 000", "Not a number", "To nie jest liczba"),
    ("up_vector.0", "", "Missing.", "Brak wartości."),
    ("bodies.rows.0.name", " ", "Missing.", "Brak wartości."),
    ("open_metal.coefficient", "0", "Must be greater than 0", "Wartość musi być większa od 0"),
    ("open_metal.coefficient", "", "Missing.", "Brak wartości."),
    ("open_metal.environment", "-300", "Must be above absolute", "Temperatura musi być wyższa"),
    ("open_metal.source", "Fake1, Fake2", "Only one source key", "Można tu podać tylko jeden"),
    ("thermocouples.rows.0.position.1", "", "Missing.", "Brak wartości."),
]


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize(("name", "text", "english", "polish"), _REFUSED)
def test_refused_input_is_named_at_its_field_and_nothing_is_written(
    shown: _Window,
    tmp_path: Path,
    dialogs: _Dialogs,
    name: str,
    text: str,
    english: str,
    polish: str,
    language: str,
) -> None:
    panel = shown.panel
    path = _write(tmp_path / "in.toml", FULL)
    shown.set_language(language)
    assert panel.open_file(path)
    shown.show()
    entry = _entry(panel.form, name)
    entry.edit.setText(text)
    expected = english if language == "en" else polish
    assert list(panel.form.problems()) == [entry]
    assert entry.problem.startswith(expected)
    assert entry.problem_label.isVisible()
    assert entry.editor.accessibleDescription() == entry.problem
    assert ": 1." in panel.status_text()

    assert not panel.save()
    assert path.read_text("utf-8") == FULL
    (error,) = dialogs.errors
    assert entry.name in error
    assert entry.problem in error
    assert panel.form.focusWidget() is entry.editor


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_body_needs_a_kind_a_file_and_for_stl_a_unit(
    shown: _Window, tmp_path: Path, dialogs: _Dialogs, language: str
) -> None:
    shown.set_language(language)
    form = shown.panel.form
    form.bodies.add_button.click()
    (row,) = form.bodies.rows
    row.name.edit.setText("b")
    assert set(form.problems()) == {row.role, row.file}
    row.role.set_choice("riser")
    dialogs.chosen = [str(tmp_path / "b.STL")]
    row.file.button.click()
    assert list(form.problems()) == [row.unit]
    start = "Missing: an STL file" if language == "en" else "Brak: plik STL"
    assert row.unit.problem.startswith(start)
    assert not shown.panel.save_file(tmp_path / "in.toml")
    assert not (tmp_path / "in.toml").exists()
    row.unit.set_choice("cm")
    assert form.problems() == {}
    row.unit.set_choice(None)
    dialogs.chosen = [str(tmp_path / "b.stp")]
    row.file.button.click()
    assert form.problems() == {}


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file name")
def test_a_file_name_that_is_no_text_is_refused(form: SolidificationInputForm) -> None:
    form.bodies.add_button.click()
    (row,) = form.bodies.rows
    row.file.set_path(Path(os.fsdecode(b"/fake/\xff.step")))
    assert row.file.problem.startswith("The path has a character")


def test_what_only_a_run_refuses_is_a_note(shown: _Window, tmp_path: Path) -> None:
    shown.panel.open_file(_write(tmp_path / "in.toml", REFUSED_BY_A_RUN))
    form = shown.panel.form
    refused = (
        form.safety_factor,
        form.output_times,
        form.pour_temperature.number,
        form.sand_thickness,
        form.spacing,
        form.mold_above,
    )
    assert form.problems() == {}
    for entry in refused:
        assert entry.note.startswith("A run refuses"), entry.name
        assert entry.editor.accessibleDescription() == entry.note
    # The direction has length 0 too, but without an open top a run does not use it.
    assert form.up_vector[0].note == ""
    assert form.pour_temperature.number.edit.text() == "-278.15"
    # With an end time the reader checks the settings, so they keep the file from being saved.
    form.end_time.edit.setText("10")
    assert set(form.problems()) == {form.safety_factor, form.output_times, form.time_step}


def test_what_a_run_needs_is_noted(form: SolidificationInputForm) -> None:
    needed = (form.end_time, form.sand_material, form.sand_thickness)
    assert all(entry.note.startswith("Missing. The file can be saved") for entry in needed)
    assert form.open_metal.kind.note == ""
    form.open_casting_top.box.setChecked(True)
    assert form.open_metal.kind.note.startswith("Missing. A run with an open top")
    form.bodies.add_button.click()
    form.bodies.add_button.click()
    first, second = form.bodies.rows
    first.role.set_choice("chill")
    first.open_top.box.setChecked(True)
    first.file.set_path(Path("chill.obj"))
    for row in (first, second):
        row.name.edit.setText("same")
    assert first.material.note.startswith("Missing. A run needs the material")
    assert first.open_top.note.startswith("Only a riser")
    assert first.file.note.startswith("A run reads only STL")
    assert first.name.note == ""
    assert second.name.note.startswith("Another entry has this name")


@pytest.mark.parametrize(
    ("name", "text", "note"),
    [
        ("spacing", "1,500", "Read as 1.5. Type 1500 without"),
        ("spacing", "1,5", ""),
        ("output_times", "10,20", "Read as 10.2. Only a semicolon"),
        ("output_times", "1.500; 2.000", "Read as 1.5; 2. Only a semicolon"),
        ("output_times", "1.5; 2", ""),
    ],
)
def test_a_separator_that_could_be_misread_is_explained(
    form: SolidificationInputForm, name: str, text: str, note: str
) -> None:
    form.end_time.edit.setText("1000")
    entry = _entry(form, name)
    entry.edit.setText(text)
    assert entry.problem == ""
    assert entry.note.startswith(note)
    assert bool(entry.note) == bool(note)


# -- files -----------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_file_with_an_error_leaves_the_form_as_it_was(
    shown: _Window, tmp_path: Path, dialogs: _Dialogs, language: str
) -> None:
    shown.set_language(language)
    panel = shown.panel
    good = _write(tmp_path / "in.toml", FULL)
    assert panel.open_file(good)
    assert not panel.open_file(_write(tmp_path / "wrong.toml", "spacing = 1\n"))
    (error,) = dialogs.errors
    assert "wrong.toml" in error
    assert ("in English: spacing" if language == "en" else "po angielsku: spacing") in error
    assert panel.path == good
    assert panel.form.spacing.value == 0.005


@pytest.mark.parametrize("language", ["en", "pl"])
def test_comments_are_only_lost_after_a_question(
    shown: _Window, tmp_path: Path, dialogs: _Dialogs, language: str
) -> None:
    shown.set_language(language)
    panel = shown.panel
    text = "# a note of the engineer\n" + FULL
    path = _write(tmp_path / "in.toml", text)
    assert panel.open_file(path)
    panel.form.spacing.edit.setText("6")
    assert not panel.save()
    assert path.read_text("utf-8") == text
    assert panel.is_modified
    (loss,) = dialogs.losses
    assert ("layout of the file will be lost" if language == "en" else "układ pliku") in loss

    dialogs.loss_answers = [QMessageBox.ButtonRole.AcceptRole]
    assert panel.save()
    assert read_solidification_input_file(path).spacing_m == 0.006
    # The program wrote the file, so there is nothing more to lose.
    panel.form.spacing.edit.setText("7")
    assert panel.save()
    assert len(dialogs.losses) == 2


def test_another_file_can_be_chosen_instead(
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", "# a note\n" + FULL)
    assert panel.open_file(path)
    dialogs.loss_answers = [QMessageBox.ButtonRole.ActionRole]
    dialogs.chosen = [str(tmp_path / "other")]
    assert panel.save()
    assert panel.path == tmp_path / "other.toml"
    assert path.read_text("utf-8").startswith("# a note")


def test_a_change_of_another_program_is_only_lost_after_a_question(
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", FULL)
    assert panel.open_file(path)
    changed = FULL.replace("0.005", "0.004")
    _write(path, changed)
    assert not panel.save()
    assert "Another program changed in.toml" in dialogs.losses[0]
    assert path.read_text("utf-8") == changed
    assert panel.is_modified

    # A change while the question is open leads to another question.
    dialogs.loss_answers = [QMessageBox.ButtonRole.AcceptRole]
    dialogs.while_asking = lambda: _write(path, changed + f"# {len(dialogs.losses)}\n")
    assert not panel.save()
    assert len(dialogs.losses) == 3


def test_a_file_that_cannot_be_read_is_only_replaced_after_a_question(
    panel: SolidificationInputPanel,
    tmp_path: Path,
    dialogs: _Dialogs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _write(tmp_path / "in.toml", FULL)
    assert panel.open_file(path)
    panel.form.spacing.edit.setText("6")
    monkeypatch.setattr(
        "mrfoundry.app.solidification_input_panel._present_bytes",
        lambda _path: Unreadable("fictitious reason"),
    )
    assert not panel.save()
    (loss,) = dialogs.losses
    assert "in.toml cannot be read" in loss
    assert "fictitious reason" in loss
    assert path.read_text("utf-8") == FULL
    assert panel.is_modified

    other = _write(tmp_path / "other.toml", REQUIRED)
    assert not panel.save_file(other)
    assert "other.toml cannot be read" in dialogs.losses[1]
    assert other.read_text("utf-8") == REQUIRED

    dialogs.loss_answers = [QMessageBox.ButtonRole.AcceptRole]
    assert panel.save()
    assert len(dialogs.losses) == 3
    assert read_solidification_input_file(path).spacing_m == 0.006


def test_a_name_without_the_suffix_gets_it_and_an_existing_file_is_asked_about(
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", "")
    dialogs.chosen = [str(tmp_path / "in")] * 2
    assert not panel.save()
    assert "in.toml already exists" in dialogs.losses[0]
    dialogs.loss_answers = [QMessageBox.ButtonRole.AcceptRole]
    panel.form.spacing.edit.setText("5")
    assert panel.save_as_dialog()
    assert read_solidification_input_file(path).spacing_m == 0.005


def test_a_project_and_the_model_of_a_body_are_never_replaced(
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    assert panel.open_file(_write(tmp_path / "in.toml", FULL))
    (tmp_path / "models").mkdir()
    project = _write(tmp_path / "project.toml", "p")
    model = _write(tmp_path / "models/riser.stl", "m")
    panel.project_path = lambda: project
    for path in (project, tmp_path / "new.mrcast", model):
        assert not panel.save_file(path)
    assert (project.read_text("utf-8"), model.read_text("utf-8")) == ("p", "m")
    assert not (tmp_path / "new.mrcast").exists()
    assert len(dialogs.errors) == 3
    row = panel.form.bodies.rows[0]
    assert row.file.name in dialogs.errors[2]
    assert panel.form.focusWidget() is row.file.editor


def test_a_failed_write_is_named_and_keeps_the_changes(
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    panel.form.spacing.edit.setText("5")
    assert not panel.save_file(tmp_path / "missing" / "in.toml")
    assert dialogs.errors[0].startswith("in.toml was not saved.")
    assert panel.is_modified
    assert panel.path is None


@pytest.mark.parametrize("taken", [False, True], ids=["folder renamed", "folder in its place"])
def test_inputs_are_unsaved_when_a_save_fails_because_their_file_is_gone(
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs, taken: bool
) -> None:
    folder = tmp_path / "inputs"
    folder.mkdir()
    path = _write(folder / "in.toml", FULL)
    assert panel.open_file(path)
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
    assert dialogs.questions == ["The inputs have unsaved changes. Save them?"]

    if taken:
        path.rmdir()
    else:
        folder.mkdir()
    assert panel.save_file(path)
    assert not panel.is_modified
    assert panel.maybe_save_changes()
    assert len(dialogs.questions) == 1


def test_a_failed_save_to_another_file_looks_at_the_file_of_the_inputs(
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", FULL)
    assert panel.open_file(path)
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
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", FULL)
    before = path.read_bytes()
    assert panel.open_file(path)
    elsewhere = tmp_path / "missing" / "out.toml"
    _write(path, FULL.replace("0.005", "0.004"))
    assert not panel.save_file(elsewhere)
    assert panel.is_modified

    path.write_bytes(before)
    assert not panel.save_file(elsewhere)
    assert not panel.is_modified
    assert panel.maybe_save_changes()
    assert dialogs.questions == []


@pytest.mark.parametrize("answer", ["cancel", "other file not chosen"])
def test_inputs_are_unsaved_when_their_file_cannot_be_read_and_is_not_replaced(
    panel: SolidificationInputPanel,
    tmp_path: Path,
    dialogs: _Dialogs,
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
) -> None:
    path = _write(tmp_path / "in.toml", FULL)
    assert panel.open_file(path)
    if answer == "other file not chosen":
        dialogs.loss_answers = [QMessageBox.ButtonRole.ActionRole]
    monkeypatch.setattr(
        "mrfoundry.app.solidification_input_panel._present_bytes",
        lambda _path: Unreadable("fictitious reason"),
    )

    assert not panel.save_file(path)
    assert "in.toml cannot be read" in dialogs.losses[0]
    assert dialogs.errors == []
    assert panel.is_modified
    assert not panel.maybe_save_changes()
    assert len(dialogs.questions) == 1


@pytest.mark.parametrize("language", ["en", "pl"])
def test_unsaved_changes_are_asked_about(
    shown: _Window, tmp_path: Path, dialogs: _Dialogs, language: str
) -> None:
    shown.set_language(language)
    panel = shown.panel
    path = _write(tmp_path / "in.toml", FULL)
    other = _write(tmp_path / "other.toml", REQUIRED)
    assert panel.open_file(path)
    shown.show()
    spacing = panel.form.spacing
    spacing.edit.setText("6")

    assert not panel.open_file(other)
    assert not panel.close()
    assert spacing.edit.text() == "6"
    start = "The inputs have unsaved" if language == "en" else "Dane mają niezapisane"
    assert [question.startswith(start) for question in dialogs.questions] == [True, True]
    assert all(offer & QMessageBox.StandardButton.Save for offer in dialogs.offered)

    dialogs.answer = QMessageBox.StandardButton.Save
    assert panel.open_file(other)
    assert read_solidification_input_file(path).spacing_m == 0.006

    # A wrong value cannot be saved, so saving is not offered.
    spacing.edit.setText("abc")
    dialogs.answer = QMessageBox.StandardButton.Discard
    assert panel.close()
    assert not dialogs.offered[-1] & QMessageBox.StandardButton.Save
    assert not panel.is_modified
    assert spacing.edit.text() == ""


@pytest.mark.parametrize(
    "failure", ["question canceled", "other file not chosen", "first file not chosen", "write"]
)
def test_a_save_that_was_not_done_keeps_the_typed_inputs(
    shown: _Window, tmp_path: Path, dialogs: _Dialogs, failure: str
) -> None:
    panel = shown.panel
    folder = tmp_path / "inputs"
    folder.mkdir()
    other = _write(tmp_path / "other.toml", REQUIRED)
    path = None
    if failure != "first file not chosen":
        path = _write(folder / "in.toml", "# a note\n" + FULL)
        assert panel.open_file(path)
    shown.show()
    spacing = panel.form.spacing
    spacing.edit.setText("6")
    if failure == "write":
        shutil.rmtree(folder)
    if failure == "other file not chosen":
        dialogs.loss_answers = [QMessageBox.ButtonRole.ActionRole] * 3

    dialogs.answer = QMessageBox.StandardButton.Save
    ways_to_leave: list[Callable[[], bool]] = [
        lambda: panel.open_file(other),
        panel.new_file,
        panel.close,
    ]
    for leave in ways_to_leave:
        assert not leave()
        assert panel.path == path
        assert panel.isVisible()
        assert panel.is_modified
        assert spacing.edit.text() == "6"
    assert len(dialogs.questions) == 3
    # What the save itself showed, each time: a question, a message or a file dialog.
    assert (len(dialogs.losses), len(dialogs.errors), len(dialogs.starts)) == {
        "question canceled": (3, 0, 0),
        "other file not chosen": (3, 0, 3),
        "first file not chosen": (0, 0, 3),
        "write": (0, 3, 0),
    }[failure]


# -- keyboard and screen reader ----------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "pl"])
def test_every_field_has_a_name_of_its_own(shown: _Window, tmp_path: Path, language: str) -> None:
    shown.set_language(language)
    panel = shown.panel
    assert panel.open_file(_write(tmp_path / "in.toml", FULL))
    entries = [entry for entry in panel.form.findChildren(Entry)]
    names = [entry.editor.accessibleName() for entry in entries]
    assert all(names)
    assert len(set(names)) == len(names)
    assert all(entry.label.buddy() is entry.editor for entry in entries)
    buttons = [button for button in panel.findChildren(QAbstractButton) if button.text()]
    described = [button.accessibleName() or button.text() for button in buttons]
    assert len(set(described)) == len(described)


def test_tab_goes_down_the_form_through_every_field(shown: _Window, tmp_path: Path) -> None:
    panel, form = shown.panel, shown.panel.form
    assert panel.open_file(_write(tmp_path / "in.toml", FULL))
    form.bodies.add_button.click()
    shown.show()
    form.end_time.editor.setFocus()
    reached = [form.end_time.editor]
    for _ in range(200):
        assert form.focusNextChild()
        focused = panel.focusWidget()
        assert focused is not None
        if focused is reached[0] or not form.isAncestorOf(focused):
            break
        reached.append(focused)
    fields = [entry.editor for entry in form.entries()]
    assert [widget for widget in reached if widget in fields] == fields
    for button in (form.bodies.rows[2].file.button, form.bodies.rows[2].remove_button):
        assert button in reached
    assert reached[-1] is form.thermocouples.add_button


def test_the_focus_stays_in_a_list_when_a_row_is_added_or_removed(shown: _Window) -> None:
    form = shown.panel.form
    shown.show()
    bodies = form.bodies
    for _ in range(3):
        QTest.keyClick(bodies.add_button, Qt.Key.Key_Space)
    first, second, third = bodies.rows
    assert form.focusWidget() is third.name.editor
    second.name.edit.setText("b")
    QTest.keyClick(second.remove_button, Qt.Key.Key_Space)
    assert bodies.rows == [first, third]
    assert form.focusWidget() is third.name.editor
    assert third.heading.text() == "Body 2"
    third.remove_button.click()
    assert form.focusWidget() is first.name.editor
    first.remove_button.click()
    assert form.focusWidget() is bodies.add_button
    assert not shown.panel.is_modified


def test_a_field_with_the_focus_is_scrolled_into_view(shown: _Window) -> None:
    panel = shown.panel
    shown.show()
    panel.form.thermocouples.add_button.click()
    shown.settle()
    editor = panel.form.thermocouples.rows[0].name.editor
    viewport = panel.scroll_area.viewport()
    middle = editor.mapTo(viewport, editor.rect().center()).y()
    assert 0 <= middle <= viewport.height()


def _visible(edit: QLineEdit) -> str:
    """The part of the text that the field shows, to half a character at both ends."""
    edit.grab()  # Qt scrolls the text when it paints the field
    option = QStyleOptionFrame()
    edit.initStyleOption(option)
    contents = edit.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option, edit)
    middle = contents.center().y()
    first, last = (
        edit.cursorPositionAt(QPoint(x, middle)) for x in (contents.left(), contents.right())
    )
    units = edit.text().encode("utf-16-le")  # Qt counts UTF-16 units, 2 bytes each
    return units[2 * first : 2 * last].decode("utf-16-le", "replace")


@pytest.mark.parametrize("width", [680, 400])
@pytest.mark.parametrize(
    "deep", ["deep folder with a long name", "deep folder \U0001f600\U0001f600"]
)
def test_the_name_of_a_model_file_is_visible_in_a_deep_folder(
    shown: _Window, tmp_path: Path, deep: str, width: int
) -> None:
    folder = "/".join([deep] * 8)  # the form does not need the files
    names = ["riser on the flange.stl", "riser on the hub.stl"]
    bodies = [
        f'[[bodies]]\nname = "{name}"\nrole = "riser"\nfile = "{folder}/{name}"' for name in names
    ]
    path = _write(tmp_path / "in.toml", "\n".join(bodies))
    panel = shown.panel
    shown.show()
    panel.resize(width, 480)

    def check() -> None:
        shown.settle()
        for row, name in zip(panel.form.bodies.rows, names, strict=True):
            edit = row.file.edit
            assert edit.text() == str(tmp_path / folder / name)
            assert _visible(edit).endswith(name)
            assert _visible(edit) != edit.text()
            assert edit.toolTip() == plain_tool_tip(edit.text())

    assert panel.open_file(path)
    check()
    shown.set_language("pl")
    check()
    panel.resize(width - 60, 480)
    check()
    assert panel.open_file(path)
    check()

    edit = panel.form.bodies.rows[0].file.edit
    edit.setFocus()
    QTest.keyClick(edit, Qt.Key.Key_Home)
    assert edit.text().startswith(_visible(edit))
    QTest.keyClick(edit, Qt.Key.Key_End)
    assert _visible(edit).endswith(names[0])


def test_a_short_path_of_a_model_file_is_visible_from_its_start(shown: _Window) -> None:
    form = shown.panel.form
    form.bodies.add_button.click()
    shown.show()
    entry = form.bodies.rows[0].file
    entry.set_path(Path("riser.stl"))
    shown.settle()
    assert _visible(entry.edit) == "riser.stl"


# -- labels, notes and layout ------------------------------------------------------------

_LABELS = {
    "end_time": ("(s)", "(s)"),
    "output_times": ("(s,", "(s,"),
    "time_step": ("(s,", "(s,"),
    "pour_temperature.number": ("Pouring temperature (°C", "Temperatura zalewania (°C"),
    "mold_temperature.number": ("Mold temperature at the start (°C", "Temperatura formy na"),
    "sand_thickness": ("Sand thickness around all metal (mm)", "Grubość masy wokół"),
    "spacing": ("Voxel size (mm", "Rozmiar woksela (mm"),
    "thinnest_wall": ("Thickness of the thinnest wall (mm", "Grubość najcieńszej ścianki (mm"),
    "mold_above": ("Mold above the highest open top (mm", "Forma nad najwyższą"),
    "open_metal.kind": ("Open metal surface", "Otwarta powierzchnia metalu"),
    "open_metal.coefficient": ("(W/(m²·K))", "(W/(m²·K))"),
    "open_metal.environment": ("Temperature of the environment (°C)", "Temperatura otoczenia (°C)"),
    "sides.outside.kind": ("Mold beside the shaft", "Ściana formy obok szybu"),
    **{f"sand_sides.{number}": (f"{side} (mm)",) * 2 for number, side in enumerate(list(Side)[:6])},
    **{f"sides.{side}.kind": (f"Side {side}", f"Strona {side}") for side in list(Side)[:6]},
    **{f"up_vector.{number}": (axis, axis) for number, axis in enumerate("XYZ")},
    **{
        f"thermocouples.rows.0.position.{number}": (f"{axis} (mm)",) * 2
        for number, axis in enumerate("XYZ")
    },
}


@pytest.mark.parametrize("language", ["en", "pl"])
def test_every_quantity_has_its_own_label_with_its_unit(shown: _Window, language: str) -> None:
    form = shown.panel.form
    form.thermocouples.add_button.click()
    shown.set_language(language)
    for name, texts in _LABELS.items():
        assert texts[language == "pl"] in _entry(form, name).label.text(), name


@pytest.mark.parametrize("language", ["en", "pl"])
def test_every_choice_has_its_own_word(shown: _Window, language: str) -> None:
    form = shown.panel.form
    form.bodies.add_button.click()
    shown.set_language(language)
    polish = language == "pl"
    kinds = {
        "convection": ("heat transfer to the environment", "wymiana ciepła z otoczeniem"),
        "adiabatic": ("no heat passes", "brak przepływu ciepła"),
        "symmetry_plane": ("plane of symmetry", "płaszczyzna symetrii"),
    }
    roles = {
        "riser": ("riser", "nadlew"),
        "gating": ("gating system", "układ wlewowy"),
        "chill": ("chill", "ochładzalnik"),
        "sleeve": ("sleeve", "otulina"),
        "core": ("core", "rdzeń"),
    }
    directions = {"+x": "+X", "-x": "−X", "+y": "+Y", "-y": "−Y", "+z": "+Z", "-z": "−Z"}  # noqa: RUF001
    for choice, words in kinds.items():
        form.sides[Side.X_MIN].kind.set_choice(choice)
        assert form.sides[Side.X_MIN].kind.box.currentText() == words[polish]
    role = form.bodies.rows[0].role
    for choice, words in roles.items():
        role.set_choice(choice)
        assert role.box.currentText() == words[polish]
    for choice, word in directions.items():
        form.up.set_choice(choice)
        assert form.up.box.currentText() == word


def test_a_new_row_with_a_wide_text_is_not_cut_off(
    shown: _Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = shown.panel
    label_rows = SolidificationInputForm._retranslate_rows

    def with_wide_text(form: SolidificationInputForm) -> None:
        label_rows(form)
        for row in form.bodies.rows:
            row.open_top.box.setText("wide " * 20)  # a check box does not wrap

    monkeypatch.setattr(SolidificationInputForm, "_retranslate_rows", with_wide_text)
    panel.resize(320, 700)
    panel.show()
    shown.settle()
    assert panel.open_file(_write(tmp_path / "in.toml", FULL))
    shown.settle()
    assert panel.form.width() <= panel.scroll_area.viewport().width()
    width = panel.width()
    assert width > 320
    panel.form.spacing.edit.setText("6")
    shown.settle()
    assert panel.width() == width


def test_a_path_with_a_nul_character_is_named_at_its_field(
    panel: SolidificationInputPanel, tmp_path: Path, dialogs: _Dialogs
) -> None:
    path = _write(tmp_path / "in.toml", REQUIRED.replace("core.step", "a\\u0000.step"))
    assert panel.open_file(path)
    assert list(panel.form.problems()) == [panel.form.bodies.rows[0].file]
    assert not panel.save()
    assert len(dialogs.errors) == 1


def test_the_other_times_of_a_list_keep_their_digits(form: SolidificationInputForm) -> None:
    times = (0.30000000000000004, 0.3333333333333333)
    form.output_times.set_values(times, ",")
    edit = form.output_times.edit
    edit.setText(f"{edit.text()}; 5")
    assert form.output_times.values == (*times, 5.0)


def test_a_text_that_a_line_edit_cannot_show_is_kept(
    panel: SolidificationInputPanel, tmp_path: Path
) -> None:
    text = 'alloy_id = "\\uFEFFa"\npour_temperature_k = {value = 1000, source_keys = ["\\uFEFFb"]}'
    path = _write(tmp_path / "in.toml", text)
    before = read_solidification_input_file(path)
    assert panel.open_file(path)
    assert _digits(panel.form.content(path)) == _digits(before)


def test_a_negative_zero_in_the_direction_is_kept(
    panel: SolidificationInputPanel, tmp_path: Path
) -> None:
    path = _write(tmp_path / "in.toml", "up = [-0.0, 0, 1]")
    assert panel.open_file(path)
    assert repr(panel.form.content(path).up) == "(-0.0, 0.0, 1.0)"


def test_what_belongs_to_an_open_top_is_noted_without_one(form: SolidificationInputForm) -> None:
    form.mold_above.edit.setText("5")
    entries = (form.mold_above, form.open_metal.kind, form.sides[Side.OUTSIDE].kind)
    for entry in entries[1:]:
        entry.set_choice("adiabatic")
    assert all("because nothing has an open top" in entry.note for entry in entries)
    form.open_casting_top.box.setChecked(True)
    assert all(entry.note == "" for entry in entries[1:])
    assert "because nothing has an open top" not in form.mold_above.note


_UP_NOTE = {
    "en": "This height replaces the sand thickness on the {side}. The thickness entered there must "
    "still be above 0.",
    "pl": "Ta wysokość zastępuje grubość masy po {side}. Podana tam grubość i tak musi być "
    "większa od 0.",
}
_UNNAMED = {"en": "upper side", "pl": "górnej stronie"}
_NAMED = {"en": "side {side}", "pl": "stronie {side}"}
_NOT_USED = {"en": "Not used: the mold height", "pl": "Nieużywana: zastępuje ją"}
_NOT_USED_ABOVE = {"en": "Not used on the upper side", "pl": "Nieużywana po górnej stronie"}


def _enter_sides(form: SolidificationInputForm, *texts: str) -> None:
    form.sand_by_side.box.setChecked(True)
    for entry, text in zip(form.sand_sides, texts, strict=True):
        entry.edit.setText(text)


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize(
    ("up", "vector", "side"),
    [
        ("+z", None, "z_max"),
        ("-x", None, "x_min"),
        ("other", ("0", "-2", "0"), "y_min"),
        ("other", ("0", "1", "1"), None),  # along no axis: a run refuses it
        (None, None, None),  # the project gives the direction
    ],
)
def test_a_mold_height_says_that_it_replaces_the_sand_of_the_upper_side(
    shown: _Window,
    language: str,
    up: str | None,
    vector: tuple[str, ...] | None,
    side: str | None,
) -> None:
    shown.set_language(language)
    form = shown.panel.form
    _enter_sides(form, *["20"] * 5, "40")
    form.up.set_choice(up)
    for entry, text in zip(form.up_vector, vector or (), strict=False):
        entry.edit.setText(text)
    form.bodies.add_button.click()
    form.bodies.rows[0].open_top.box.setChecked(True)
    assert [entry.note for entry in (form.mold_above, *form.sand_sides)] == [""] * 7

    form.mold_above.edit.setText("10")
    named = _UNNAMED[language] if side is None else _NAMED[language].format(side=side)
    assert form.mold_above.note == _UP_NOTE[language].format(side=named)
    noted = [name for name, entry in zip(Side, form.sand_sides, strict=False) if entry.note]
    assert noted == ([] if side is None else [side])
    for name in noted:
        note = form.sand_sides[list(Side).index(name)].note
        assert note.startswith(_NOT_USED[language])

    form.sand_by_side.box.setChecked(False)
    form.sand_thickness.edit.setText("20")
    assert form.sand_thickness.note.startswith(_NOT_USED_ABOVE[language])
    form.bodies.rows[0].open_top.box.setChecked(False)
    assert form.sand_thickness.note == ""


def test_a_replaced_thickness_still_says_how_it_was_read_and_what_is_refused(
    form: SolidificationInputForm,
) -> None:
    form.open_casting_top.box.setChecked(True)
    form.mold_above.edit.setText("1,500")
    form.sand_thickness.edit.setText("2,500")
    assert form.mold_above.note.startswith("This height replaces")
    assert "Read as 1.5. Type 1500" in form.mold_above.note
    assert form.sand_thickness.note.startswith("Not used on the upper side")
    assert "Read as 2.5. Type 2500" in form.sand_thickness.note
    form.sand_thickness.edit.setText("-1")
    assert form.sand_thickness.note == "A run refuses this value. Must not be negative."
    form.sand_thickness.edit.clear()
    assert form.sand_thickness.note.startswith("Missing.")
    form.sand_thickness.edit.setText("20")
    form.mold_above.edit.setText("-1")
    assert form.mold_above.note == "A run refuses this value. Must not be negative."
    assert form.sand_thickness.note == ""


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_thickness_of_0_that_a_run_refuses_is_noted(shown: _Window, language: str) -> None:
    shown.set_language(language)
    form = shown.panel.form
    perhaps = {"en": "If the open top points", "pl": "Jeśli otwarta górna powierzchnia"}[language]
    refused, no_sand, not_cut, upper = {
        "en": ("A run refuses this value.", "At least one", "0 is only for a side", "The open top"),
        "pl": ("Symulacja nie przyjmie", "Przynajmniej po", "0 jest tylko dla", "Otwarta górna"),
    }[language]
    form.sand_thickness.edit.setText("0")
    assert form.sand_thickness.note.startswith(refused)
    assert no_sand in form.sand_thickness.note
    _enter_sides(form, *["0"] * 6)
    assert no_sand in form.sand_sides[0].note

    _enter_sides(form, *["20"] * 5, "0")
    top = form.sand_sides[5]
    assert top.note.startswith(refused)
    assert not_cut in top.note
    form.sides[Side.Z_MAX].kind.set_choice("symmetry_plane")
    assert top.note == ""
    # An open surface is no plane of symmetry, also without a mold height.
    form.open_casting_top.box.setChecked(True)
    form.up.set_choice("+z")
    assert top.note.startswith(refused)
    assert upper in top.note
    form.mold_above.edit.setText("10")
    assert upper in top.note
    form.up.set_choice("-z")
    assert top.note == ""
    # The project gives the direction, so the form cannot tell whether the run refuses it.
    form.up.set_choice(None)
    assert top.note.startswith(perhaps)
    form.sides[Side.Z_MAX].kind.set_choice(None)
    assert top.note.startswith(refused)
    assert not_cut in top.note
    assert perhaps in top.note
    top.edit.setText("20")
    assert top.note == ""
    assert form.problems() == {}


_CLOSED = {
    "en": "A run refuses a plane of symmetry here, because the open top points to this side",
    "pl": "Symulacja nie przyjmie tu płaszczyzny symetrii, ponieważ otwarta górna powierzchnia",
}
_PERHAPS_CLOSED = {
    "en": "If the open top points to this side, a run refuses a plane of symmetry here",
    "pl": "Jeśli otwarta górna powierzchnia jest zwrócona w tę stronę, symulacja nie przyjmie tu",
}
_UPPER_CONDITION = {
    "en": "Choose the condition of the upper surface of the mold",
    "pl": "warunek górnej powierzchni formy, na przykład wymianę ciepła z otoczeniem",
}
_WITH_HEIGHT = {
    "en": "with the mold height given above it",
    "pl": "przy podanej wysokości formy nad",
}


@pytest.fixture(scope="module")
def resolver(tmp_path_factory: pytest.TempPathFactory) -> ProfileResolver:
    folder = tmp_path_factory.mktemp("profile") / "profile"
    public = Path(__file__).resolve().parents[3] / "data" / "materials"
    return ProfileResolver(load_profile(fake.write_profile(folder), public_materials_dir=public))


def _run_refuses_the_plane(
    content: SolidificationInputFile,
    resolver: ProfileResolver,
    project_up: tuple[float, float, float] | None = None,
) -> bool:
    """Whether the run refuses the plane of symmetry; it must accept everything else."""
    inputs = dataclasses.replace(content.to_inputs(()), up=content.up or project_up)
    try:
        prepare_solidification(t0.cube(0.04).mesh, inputs, resolver=resolver)
    except ValueError as error:
        if "would close the open top" not in str(error):
            raise
        return True
    return False


def _enter_an_open_casting(panel: SolidificationInputPanel, tmp_path: Path) -> None:
    _comment, text = fake.INPUTS.split("\n", 1)  # a save would ask about losing it
    text = text.replace("spacing_m = 0.005", "spacing_m = 0.01")
    panel.open_file(_write(tmp_path / "in.toml", f'{text}alloy_id = "{fake.ALLOY}"\n'))
    panel.form.open_casting_top.box.setChecked(True)
    panel.form.open_metal.kind.set_choice("adiabatic")


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize(
    ("up", "plane", "height", "refused"),
    [
        ("+z", "z_max", "10", True),
        ("+z", "z_max", "0", True),
        ("-x", "x_min", "10", True),
        ("+z", "z_max", "", False),
        ("+z", "z_min", "10", False),
        ("+z", "x_max", "10", False),
        ("+z", None, "10", False),
    ],
)
def test_a_plane_of_symmetry_that_closes_an_open_top_is_noted_as_a_run_refuses_it(
    shown: _Window,
    tmp_path: Path,
    resolver: ProfileResolver,
    language: str,
    up: str,
    plane: str | None,
    height: str,
    refused: bool,
) -> None:
    shown.set_language(language)
    form = shown.panel.form
    _enter_an_open_casting(shown.panel, tmp_path)
    form.up.set_choice(up)
    form.mold_above.edit.setText(height)
    if plane is not None:
        form.sides[Side(plane)].kind.set_choice("symmetry_plane")

    noted = {side: entry.kind.note for side, entry in form.sides.items() if entry.kind.note}
    assert list(noted) == ([plane] if refused else [])
    for note in noted.values():
        assert note.startswith(_CLOSED[language])
        assert _UPPER_CONDITION[language] in note
        assert _WITH_HEIGHT[language] in note
    # Only a note: the inputs can be saved, and the run gets exactly what was saved.
    assert form.problems() == {}
    assert shown.panel.save()
    saved = read_solidification_input_file(tmp_path / "in.toml")
    assert _run_refuses_the_plane(saved, resolver) is refused

    if refused:
        assert plane is not None
        form.sides[Side(plane)].kind.set_choice("adiabatic")
        assert form.sides[Side(plane)].kind.note == ""
        assert not _run_refuses_the_plane(form.content(tmp_path / "in.toml"), resolver)
        form.sides[Side(plane)].kind.set_choice("symmetry_plane")
        assert form.sides[Side(plane)].kind.note != ""
        form.mold_above.edit.setText("-1")  # refused itself
        assert form.sides[Side(plane)].kind.note == ""


def test_a_plane_of_symmetry_without_an_open_top_is_not_noted(
    form: SolidificationInputForm,
) -> None:
    kind = form.sides[Side.Z_MAX].kind
    form.up.set_choice("+z")
    form.mold_above.edit.setText("10")
    kind.set_choice("symmetry_plane")
    assert kind.note == ""
    form.bodies.add_button.click()
    form.bodies.rows[0].open_top.box.setChecked(True)
    assert kind.note.startswith(_CLOSED["en"])


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_note_about_a_plane_of_symmetry_is_conditional_when_the_project_says_what_is_up(
    shown: _Window, tmp_path: Path, resolver: ProfileResolver, language: str
) -> None:
    shown.set_language(language)
    form = shown.panel.form
    _enter_an_open_casting(shown.panel, tmp_path)
    form.sides[Side.Z_MAX].kind.set_choice("symmetry_plane")
    assert form.sides[Side.Z_MAX].kind.note == ""
    form.mold_above.edit.setText("10")

    noted = {side: entry.kind.note for side, entry in form.sides.items() if entry.kind.note}
    assert list(noted) == [Side.Z_MAX]
    assert noted[Side.Z_MAX].startswith(_PERHAPS_CLOSED[language])
    assert _UPPER_CONDITION[language] in noted[Side.Z_MAX]
    assert _WITH_HEIGHT[language] in noted[Side.Z_MAX]
    # The same inputs are refused in one project and accepted in another.
    content = form.content(tmp_path / "in.toml")
    assert content.up is None
    assert _run_refuses_the_plane(content, resolver, (0.0, 0.0, 1.0))
    assert not _run_refuses_the_plane(content, resolver, (1.0, 0.0, 0.0))


_NO_AXIS = {
    "en": "With an open top, a run refuses a direction that lies along no axis. Turn the model "
    "first, or choose an axis.",
    "pl": "Przy otwartej górnej powierzchni symulacja nie przyjmie kierunku, który nie leży wzdłuż "
    "żadnej osi. Najpierw obróć model albo wybierz oś.",
}


_NO_LENGTH = {
    "en": "A run refuses a direction of length 0.",
    "pl": "Symulacja nie przyjmie kierunku o długości 0.",
}


def _enter_direction(form: SolidificationInputForm, *texts: str) -> None:
    form.up.set_choice("other")
    for entry, text in zip(form.up_vector, texts, strict=True):
        entry.edit.setText(text)


def _run_refuses_the_direction(
    content: SolidificationInputFile,
    resolver: ProfileResolver,
    reason: str = "up must lie along an axis",
) -> bool:
    """Whether the run refuses the direction; it must accept everything else."""
    try:
        prepare_solidification(t0.cube(0.04).mesh, content.to_inputs(()), resolver=resolver)
    except ValueError as error:
        if reason not in str(error):
            raise
        return True
    return False


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize(
    ("vector", "refused"),
    [
        (("0", "1", "1"), True),
        (("0.6", "0", "-0.8"), True),
        (("1", "1", "1"), True),
        (("0", "0", "1"), False),
        (("0", "-2", "0"), False),
        # The run allows a part across the axis of 32 float32 eps (3.8e-6) of the largest one.
        (("0", "0.000003", "1"), False),
        (("0", "0.000005", "1"), True),
        (("0.003", "0", "-1000"), False),
        (("0.005", "0", "-1000"), True),
    ],
)
def test_a_direction_along_no_axis_is_noted_as_a_run_refuses_it(
    shown: _Window,
    tmp_path: Path,
    resolver: ProfileResolver,
    language: str,
    vector: tuple[str, str, str],
    refused: bool,
) -> None:
    shown.set_language(language)
    form = shown.panel.form
    _enter_an_open_casting(shown.panel, tmp_path)
    _enter_direction(form, *vector)

    notes = [entry.note for entry in (form.up, *form.up_vector)]
    assert notes == ["", _NO_AXIS[language] if refused else "", "", ""]
    # Only a note: the inputs can be saved, and the run gets exactly what was saved.
    assert form.problems() == {}
    assert shown.panel.save()
    saved = read_solidification_input_file(tmp_path / "in.toml")
    assert saved.up == tuple(float(text) for text in vector)
    assert _run_refuses_the_direction(saved, resolver) is refused

    form.open_casting_top.box.setChecked(False)
    assert form.up_vector[0].note == ""


def test_a_direction_along_no_axis_is_noted_only_when_it_is_complete(
    form: SolidificationInputForm,
) -> None:
    first = form.up_vector[0]
    _enter_direction(form, "0", "1", "1")
    assert first.note == ""  # nothing has an open top
    form.bodies.add_button.click()
    form.bodies.rows[0].open_top.box.setChecked(True)
    assert first.note == _NO_AXIS["en"]
    for number, entry in enumerate(form.up_vector):
        _enter_direction(form, "1", "1", "1")
        assert first.note == _NO_AXIS["en"]
        entry.edit.clear()
        assert _NO_AXIS["en"] not in first.note, number
    _enter_direction(form, "0", "0", "0")
    assert first.note == _NO_LENGTH["en"]
    _enter_direction(form, "1,500", "1", "1")
    assert first.note.startswith(_NO_AXIS["en"])
    assert "Read as 1.5. Type 1500" in first.note
    form.up.set_choice("+z")
    assert first.isHidden()
    assert first.note == ""


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("vector", [("0", "0", "0"), ("-0", "0", "0")])
def test_a_direction_of_length_0_is_noted_as_a_run_refuses_it(
    shown: _Window,
    tmp_path: Path,
    resolver: ProfileResolver,
    language: str,
    vector: tuple[str, str, str],
) -> None:
    shown.set_language(language)
    form = shown.panel.form
    _enter_an_open_casting(shown.panel, tmp_path)
    _enter_direction(form, *vector)

    for is_open in (True, False, True):
        form.open_casting_top.box.setChecked(is_open)
        # A run refuses the condition of the open metal when nothing has an open top.
        form.open_metal.kind.set_choice("adiabatic" if is_open else None)
        notes = [entry.note for entry in (form.up, *form.up_vector)]
        assert notes == ["", _NO_LENGTH[language] if is_open else "", "", ""]
        assert form.problems() == {}
        assert shown.panel.save()
        saved = read_solidification_input_file(tmp_path / "in.toml")
        assert saved.up == (0.0, 0.0, 0.0)
        assert _run_refuses_the_direction(saved, resolver, "other than zero") is is_open


def test_a_direction_of_length_0_is_noted_with_the_open_top_of_a_body(
    form: SolidificationInputForm,
) -> None:
    first = form.up_vector[0]
    _enter_direction(form, "0", "0", "0")
    assert first.note == ""
    form.bodies.add_button.click()
    assert first.note == ""
    form.bodies.rows[0].open_top.box.setChecked(True)
    assert first.note == _NO_LENGTH["en"]
    form.bodies.rows[0].open_top.box.setChecked(False)
    assert first.note == ""


def test_a_direction_that_is_nearly_along_an_axis_names_the_upper_side(
    form: SolidificationInputForm,
) -> None:
    form.open_casting_top.box.setChecked(True)
    form.mold_above.edit.setText("10")
    form.sides[Side.Y_MIN].kind.set_choice("symmetry_plane")
    _enter_direction(form, "0.000003", "-1", "0")
    assert form.mold_above.note == _UP_NOTE["en"].format(side="side y_min")
    assert form.sides[Side.Y_MIN].kind.note.startswith(_CLOSED["en"])


def test_a_hidden_thickness_and_the_name_of_the_casting_are_noted(
    form: SolidificationInputForm,
) -> None:
    form.sand_thickness.edit.setText("30")
    assert form.sand_by_side.note == ""
    form.sand_by_side.box.setChecked(True)
    assert "will not be saved" in form.sand_by_side.note
    form.bodies.add_button.click()
    form.bodies.rows[0].name.edit.setText("casting")
    assert form.bodies.rows[0].name.note.startswith("A run refuses this name")


def test_a_save_tells_the_owner(panel: SolidificationInputPanel, tmp_path: Path) -> None:
    saved: list[object] = []
    panel.saved.connect(saved.append)
    assert not panel.save()
    assert saved == []
    assert panel.save_file(tmp_path / "in.toml")
    assert saved == [tmp_path / "in.toml"]
