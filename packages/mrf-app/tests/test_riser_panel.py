"""The panel with the list of the risers (needs Qt).

Every size and position is a test value that is easy to follow, not an engineering value.
"""

import math
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox, QWidget

from mrfoundry.app import riser_panel
from mrfoundry.app.input_entries import Entry
from mrfoundry.app.input_file_replacement import Replace, Unreadable
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.riser_file import read_riser_file, write_riser_file
from mrfoundry.app.riser_panel import RiserPanel
from mrfoundry.app.riser_rows import (
    RiserProblem,
    RiserRow,
    RiserRowMessage,
    duplicate_id_messages,
    row_from_spec,
    spec_from_row,
)
from mrfoundry.core.constants import SourceRef
from mrfoundry.core.risers import RiserDimensions, RiserNeck, RiserPlacement, RiserSpec
from mrfoundry.core.units import m_to_mm, mm_to_m
from mrfoundry.project import MoldOrientation

pytestmark = pytest.mark.gui

_BUTTONS = QMessageBox.StandardButton
_UP = MoldOrientation(up=(0.0, 0.0, 1.0))
_SIDE = MoldOrientation(up=(1.0, 0.0, 0.0))
_THIRD = 1 / 3
"""A length in meters that 15 digits round."""
_DRIFTING = next(n / 997 for n in range(1, 997) if mm_to_m(m_to_mm(n / 997)) != n / 997)
"""A length in meters that a conversion to millimeters and back changes."""

_NECKED = RiserSpec(
    id="top",
    kind="blind",
    dimensions=RiserDimensions(
        body_d_m=_THIRD, body_h_m=_DRIFTING, neck=RiserNeck(d_m=0.03, h_m=0.01)
    ),
    placement=RiserPlacement(base_m=(_THIRD, -0.05, 0.1), axis=(0.6, 0.0, 0.8)),
    sleeve_id="sleeve_a",
    sources=(SourceRef(bibtex_key="Fixture2000", page="12"),),
)


class _Dialogs:
    """Answers the dialogs and records what they said."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answers: list[QMessageBox.StandardButton] = []
        self.replace = Replace.CANCEL
        self.questions: list[str] = []
        self.errors: list[str] = []
        self.losses: list[str] = []
        self.save_to = ""
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self.errors.append(box.text()))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (self.save_to, ""))
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (self.save_to, ""))
        monkeypatch.setattr(RiserPanel, "_ask_about_loss", self._loss)

    def _question(self, *args: Any) -> QMessageBox.StandardButton:
        self.questions.append(args[2])
        return self.answers.pop(0)

    def _loss(self, texts: list[str]) -> Replace:
        self.losses.extend(texts)
        return self.replace


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> _Dialogs:
    return _Dialogs(monkeypatch)


@pytest.fixture
def switch(qapp: QApplication) -> Iterator[Callable[[str], None]]:
    switcher = LanguageSwitcher(qapp)

    def set_language(language: str) -> None:
        switcher.set_language(language)
        qapp.processEvents()  # the widgets get the change as an event

    yield set_language
    switcher.set_language("en")


@pytest.fixture
def panel(qapp: QApplication, dialogs: _Dialogs) -> Iterator[RiserPanel]:
    window = QMainWindow()
    created = RiserPanel(window)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, created)
    created.set_mold_top(_UP)
    window.show()
    qapp.processEvents()
    yield created
    window.close()
    window.deleteLater()


def _fill(panel: RiserPanel, **texts: str) -> None:
    """Type a riser of 80 x 120 mm on (100, 50, 100) mm; ``texts`` replaces what is typed."""
    form = panel.forms[-1]
    typed = {"body_d": "80", "body_h": "120", "x": "100", "y": "50", "z": "100"} | texts
    form.kind.set_choice(typed.pop("kind", "open"))
    if "id" in typed:
        form.id.edit.setText(typed.pop("id"))
    for entry, name in zip(form.base, "xyz", strict=True):
        entry.edit.setText(typed.pop(name))
    for name, text in typed.items():
        getattr(form, name).edit.setText(text)


def _add(panel: RiserPanel, **texts: str) -> None:
    panel.add_button.click()
    _fill(panel, **texts)


def _bold(panel: RiserPanel, index: int = 0) -> list[Entry]:
    return [entry for entry in panel.forms[index].entries if entry.label.font().bold()]


# -- a new riser -----------------------------------------------------------------------


def test_a_new_riser_has_no_size_and_says_what_is_missing(panel: RiserPanel) -> None:
    panel.add_button.click()
    [form] = panel.forms
    sizes = (form.body_d, form.body_h, form.neck_d, form.neck_h, *form.base)
    assert all(entry.is_blank for entry in sizes)
    assert form.kind.choice is None
    assert form.body_line.problem_label.text() == (
        "The body diameter is missing.\nThe body height is missing."
    )
    assert form.id_line.problem_label.text() == "The kind is missing."
    assert form.base_line.problem_label.text() == "Missing from the base point: x, y, z."
    assert form.neck_line.problem_label.text() == "", "a riser needs no neck"
    assert _bold(panel) == [form.kind, form.body_d, form.body_h, *form.base]
    assert "The body height is missing." in form.body_h.editor.accessibleDescription()
    assert "The body height" not in form.body_d.editor.accessibleDescription()
    assert panel.riser_specs() == ()
    assert not panel.is_complete
    assert panel.status_text() == "Risers: 1. Risers with a missing or wrong value: 1."


def test_the_axis_starts_as_the_mold_top_and_says_so(panel: RiserPanel) -> None:
    panel.add_button.click()
    [form] = panel.forms
    assert [entry.value for entry in form.axis] == [0.0, 0.0, 1.0]
    assert form.axis_note.text() == "The axis is the mold top of the project: +Z."
    panel.set_mold_top(_SIDE)
    assert [entry.value for entry in form.axis] == [0.0, 0.0, 1.0], "it is the user's to change"
    assert "taken from the mold top +Z, but the mold top is now +X" in form.axis_note.text()
    panel.set_mold_top(None)
    assert "+Z, which the project no longer has" in form.axis_note.text()
    form.axis[0].edit.setText("1")
    form.axis[2].edit.setText("0")
    assert form.axis_note.isHidden()


def test_without_a_mold_top_the_axis_starts_empty(panel: RiserPanel) -> None:
    panel.set_mold_top(None)
    panel.add_button.click()
    [form] = panel.forms
    assert all(entry.is_blank for entry in form.axis)
    assert form.axis_note.text() == "The axis is empty because no mold top is chosen."
    assert form.axis_line.problem_label.text() == "Missing from the axis: x, y, z."


def test_new_ids_are_free_ones(panel: RiserPanel) -> None:
    for _ in range(3):
        panel.add_button.click()
    panel.delete_riser(1)
    panel.add_button.click()
    assert [form.id.edit.text() for form in panel.forms] == ["riser_1", "riser_3", "riser_2"]


# -- the values ------------------------------------------------------------------------


@pytest.mark.parametrize("height", ["12.5", "12,5"])
def test_typed_millimeters_become_a_record_in_meters(panel: RiserPanel, height: str) -> None:
    _add(panel, neck_d="40", neck_h=height)
    [spec] = panel.riser_specs()
    assert spec == RiserSpec(
        id="riser_1",
        kind="open",
        dimensions=RiserDimensions(
            body_d_m=0.08, body_h_m=0.12, neck=RiserNeck(d_m=0.04, h_m=0.0125)
        ),
        placement=RiserPlacement(base_m=(0.1, 0.05, 0.1), axis=(0.0, 0.0, 1.0)),
    )
    assert panel.is_complete


def test_a_number_with_a_possible_thousands_separator_says_how_it_was_read(
    panel: RiserPanel,
) -> None:
    _add(panel, body_h="1,200")
    note = panel.forms[0].body_line.note_label.text()
    assert note == "Read as 1.2. Type 1200 without a separator if that is meant."
    assert panel.riser_specs()[0].dimensions.body_h_m == 0.0012


def test_a_text_that_is_no_number_is_never_a_missing_neck(panel: RiserPanel) -> None:
    _add(panel, neck_d="4o")
    form = panel.forms[0]
    assert form.neck_line.problem_label.text().startswith("Not a number.")
    assert panel.riser_specs() == ()
    form.neck_h.edit.setText("10")
    assert _bold(panel) == [form.neck_d]


def test_components_without_a_number_and_empty_ones_are_told_apart(panel: RiserPanel) -> None:
    _add(panel, x="a", y="")
    first, second = panel.forms[0].base_line.problem_label.text().split("\n")
    assert first.startswith("Not a number.")
    assert second == "Missing from the base point: y."


def test_an_id_can_be_used_once(panel: RiserPanel) -> None:
    _add(panel)
    _add(panel, id="riser_1")
    assert panel.forms[1].id_line.problem_label.text() == (
        "The id 'riser_1' is also the id of riser 1: every riser needs an id of its own."
    )
    assert len(panel.riser_specs()) == 1
    assert "wrong value: 2." in panel.status_text()
    panel.forms[1].id.edit.setText("side")
    assert [spec.id for spec in panel.riser_specs()] == ["riser_1", "side"]


def test_an_axis_of_any_length_is_shown_as_a_unit_vector_once_it_is_left(
    panel: RiserPanel, qapp: QApplication
) -> None:
    _add(panel)
    form = panel.forms[0]
    panel.activateWindow()
    x, y, z = (entry.edit for entry in form.axis)
    for edit, text in ((x, "1"), (y, "0"), (z, "1")):
        edit.setFocus()
        qapp.processEvents()
        edit.selectAll()
        QTest.keyClicks(edit, text)
    assert [edit.text() for edit in (x, y, z)] == ["1", "0", "1"], "not while it is typed"
    half = math.sqrt(0.5)
    assert panel.riser_specs()[0].placement.axis == pytest.approx((half, 0.0, half))
    before = panel.riser_specs()
    form.id.edit.setFocus()
    qapp.processEvents()
    assert [edit.text() for edit in (x, y, z)] == ["0.707106781186547", "0", "0.707106781186547"]
    assert panel.riser_specs() == before


def test_enter_and_a_save_show_the_unit_vector(panel: RiserPanel, tmp_path: Path) -> None:
    _add(panel)
    form = panel.forms[0]
    form.axis[2].edit.setText("5")
    QTest.keyClick(form.axis[2].edit, Qt.Key.Key_Return)
    assert form.axis[2].edit.text() == "1"
    form.axis[2].edit.setText("7")
    assert panel.save_file(tmp_path / "risers.json")
    assert form.axis[2].edit.text() == "1"
    assert not panel.is_modified


def test_a_zero_axis_is_refused(panel: RiserPanel) -> None:
    _add(panel)
    form = panel.forms[0]
    form.axis[2].edit.setText("0")
    assert form.axis_line.problem_label.text() == "The riser axis must not be the zero vector."
    assert _bold(panel) == list(form.axis)


def test_a_long_word_does_not_widen_the_panel(panel: RiserPanel, qapp: QApplication) -> None:
    _add(panel, id="riser")
    for _ in range(5):
        qapp.processEvents()
    width = panel.scroll_area.minimumWidth()
    panel.forms[0].id.edit.setText("X" * 200)
    for _ in range(5):
        qapp.processEvents()
    assert panel.scroll_area.minimumWidth() <= width + 100, "the field grows up to a limit"
    assert "lowercase" in panel.forms[0].id_line.problem_label.text()


def test_tab_goes_through_a_new_riser_in_order_and_delete_moves_the_focus(
    panel: RiserPanel,
) -> None:
    _add(panel)
    _add(panel)
    first, second = panel.forms
    stops = []
    widget: QWidget | None = first.id.editor
    while widget is not None and widget is not panel.add_button:
        if any(widget is entry.editor for form in panel.forms for entry in form.entries):
            stops.append(widget)
        widget = widget.nextInFocusChain()
    assert stops == [entry.editor for form in panel.forms for entry in form.entries]
    first.delete_button.click()
    assert panel.focusWidget() is second.id.editor
    second.delete_button.click()
    assert panel.focusWidget() is panel.add_button


# -- the list for the other parts of the window ----------------------------------------


def test_the_signal_comes_only_when_the_valid_risers_change(panel: RiserPanel) -> None:
    seen: list[tuple[str, ...]] = []
    panel.risers_changed.connect(
        lambda: seen.append(tuple(spec.id for spec in panel.riser_specs()))
    )
    panel.add_button.click()
    assert seen == [], "a riser without a size is no valid one"
    _fill(panel)
    assert seen == [("riser_1",)]
    panel.forms[0].body_d.edit.setText("80.0")
    assert len(seen) == 1, "the same value"
    panel.forms[0].body_d.edit.setText("90")
    panel.forms[0].body_d.edit.setText("")
    assert seen[1:] == [("riser_1",), ()]
    panel.forms[0].body_d.edit.setText("90")
    panel.forms[0].delete_button.click()
    assert seen[3:] == [("riser_1",), ()]


# -- files -----------------------------------------------------------------------------


def test_a_typed_list_saved_and_opened_again_gives_the_same_records(
    panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    _add(panel, body_d="33,3", x="0,1", neck_d="7.77", neck_h="1.1")
    _add(panel, kind="blind", y="-1234.5678")
    typed = panel.riser_specs()
    dialogs.save_to = str(tmp_path / "risers")
    panel.save_button.click()
    path = tmp_path / "risers.json"
    assert panel.path == path
    assert not panel.is_modified
    assert read_riser_file(path) == typed
    panel.clear()
    assert panel.riser_specs() == ()
    dialogs.save_to = str(path)
    panel.open_button.click()
    assert panel.riser_specs() == typed
    assert not panel.is_modified
    assert dialogs.questions == dialogs.errors == []


def test_opening_and_saving_changes_nothing_in_a_record(
    panel: RiserPanel, tmp_path: Path, switch: Callable[[str], None]
) -> None:
    path = tmp_path / "risers.json"
    write_riser_file(path, [_NECKED])
    before = path.read_bytes()
    assert panel.open_file(path)
    assert panel.forms[0].body_d.edit.text() == "333.333333333333"
    assert "sleeve_a" in panel.forms[0].kept_note.text()
    assert "Fixture2000 (12)" in panel.forms[0].kept_note.text()
    panel.decimal_point = lambda: language_decimal_point("pl")
    switch("pl")
    assert panel.forms[0].body_d.edit.text() == "333,333333333333"
    assert not panel.is_modified
    assert panel.save_file(path)
    assert path.read_bytes() == before
    panel.forms[0].body_d.edit.setText("75")
    [changed] = panel.riser_specs()
    assert changed.dimensions.body_h_m == _DRIFTING
    assert (changed.sleeve_id, changed.sources) == (_NECKED.sleeve_id, _NECKED.sources)


def test_a_list_with_a_wrong_riser_is_not_saved(
    panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    _add(panel)
    _add(panel, body_h="-5")
    path = tmp_path / "risers.json"
    assert not panel.save_file(path)
    assert not path.exists()
    [error] = dialogs.errors
    assert "Risers with a missing or wrong value: 2." in error
    assert "Riser 2: Body height (mm)" in error
    assert panel.focusWidget() is panel.forms[1].body_h.editor


def test_an_empty_list_is_not_saved_but_its_changes_are_asked_about(
    panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    path = tmp_path / "risers.json"
    write_riser_file(path, [_NECKED])
    assert not panel.save_file(tmp_path / "other.json")
    assert dialogs.errors == ["There is no riser to save."]
    assert panel.maybe_save_changes(), "an empty new list is no change"
    assert panel.open_file(path)
    panel.delete_riser(0)
    dialogs.answers = [_BUTTONS.Cancel]
    assert not panel.maybe_save_changes()
    assert "There is no riser to save." in dialogs.questions[0]


def test_a_file_with_an_error_leaves_the_list(
    panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    path = tmp_path / "risers.json"
    write_riser_file(path, [_NECKED])
    assert panel.open_file(path)
    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    assert not panel.open_file(bad)
    assert "bad.json was not opened." in dialogs.errors[0]
    assert "holds no riser" in dialogs.errors[0]
    assert panel.path == path
    assert panel.riser_specs() == (_NECKED,)


def test_a_file_with_one_id_twice_is_shown_to_correct_it(panel: RiserPanel, tmp_path: Path) -> None:
    path = tmp_path / "risers.json"
    write_riser_file(path, [_NECKED, _NECKED])
    assert panel.open_file(path)
    assert len(panel.forms) == 2
    assert not panel.is_complete


def test_unsaved_risers_are_asked_about_before_another_list(
    panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    path, saved = tmp_path / "risers.json", tmp_path / "saved.json"
    write_riser_file(path, [_NECKED])
    _add(panel)
    [typed] = panel.riser_specs()
    dialogs.answers = [_BUTTONS.Cancel]
    assert not panel.open_file(path)
    assert panel.riser_specs() == (typed,)
    dialogs.answers = [_BUTTONS.Save]
    dialogs.save_to = str(saved)
    assert panel.open_file(path)
    assert read_riser_file(saved) == (typed,)
    assert panel.riser_specs() == (_NECKED,)
    panel.forms[0].body_h.edit.setText("")
    dialogs.answers = [_BUTTONS.Discard]
    assert panel.open_file(path)
    assert "cannot be saved as they are" in dialogs.questions[-1]
    assert panel.riser_specs() == (_NECKED,)


def test_changes_of_another_program_are_not_replaced_without_a_question(
    panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    path = tmp_path / "risers.json"
    write_riser_file(path, [_NECKED])
    assert panel.open_file(path)
    other = _NECKED.model_copy(update={"id": "other"})
    write_riser_file(path, [other])
    assert not panel.save_file(path)
    assert dialogs.losses[0].startswith("Another program changed risers.json")
    assert read_riser_file(path) == (other,)
    assert panel.is_modified, "the risers of the panel are in no file any more"
    dialogs.replace = Replace.YES
    assert panel.save_file(path)
    assert read_riser_file(path) == (_NECKED,)
    assert not panel.is_modified


def test_a_file_changed_while_the_question_is_open_is_asked_about_again(
    panel: RiserPanel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "risers.json"
    write_riser_file(path, [_NECKED])
    assert panel.open_file(path)
    path.write_text("first", encoding="utf-8")
    asked: list[object] = []

    def answer(texts: object) -> Replace:
        asked.append(texts)
        path.write_text("second", encoding="utf-8")
        return Replace.YES if len(asked) == 1 else Replace.CANCEL

    monkeypatch.setattr(RiserPanel, "_ask_about_loss", staticmethod(answer))
    assert not panel.save_file(path)
    assert len(asked) == 2
    assert path.read_text(encoding="utf-8") == "second"


def test_a_file_that_cannot_be_read_is_asked_about(
    panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add(panel)
    monkeypatch.setattr(riser_panel, "present_bytes", lambda _path: Unreadable("no access"))
    assert not panel.save_file(tmp_path / "risers.json")
    assert "no access" in dialogs.losses[0]


def test_an_added_suffix_asks_before_it_replaces_a_file(
    panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    path = tmp_path / "risers.json"
    path.write_text("mine", encoding="utf-8")
    _add(panel)
    dialogs.save_to = str(tmp_path / "risers")
    dialogs.answers = [_BUTTONS.No]
    assert not panel.save_dialog()
    assert path.read_text(encoding="utf-8") == "mine"
    assert dialogs.questions == ["risers.json already exists. Do you want to replace it?"]


def test_a_project_is_never_replaced(panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path) -> None:
    project = tmp_path / "project.json"
    project.write_text("project", encoding="utf-8")
    panel.project_path = lambda: project
    _add(panel)
    assert not panel.save_file(project)
    assert not panel.save_file(tmp_path / "new.mrcast")
    assert len(dialogs.errors) == 2
    assert project.read_text(encoding="utf-8") == "project"
    assert not (tmp_path / "new.mrcast").exists()


def test_a_save_that_fails_leaves_the_risers_unsaved(
    panel: RiserPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    _add(panel)
    assert not panel.save_file(tmp_path / "missing" / "risers.json")
    assert "was not saved" in dialogs.errors[0]
    assert panel.is_modified
    assert panel.path is None


# -- texts -----------------------------------------------------------------------------


def _every_message() -> list[RiserRowMessage]:
    """At least one message of every problem that :mod:`mrfoundry.app.riser_rows` knows."""
    row = row_from_spec(_NECKED)
    changes: list[dict[str, Any]] = [
        {"id": "Bad", "kind": "side", "body_d_mm": None, "body_h_mm": -1.5, "neck_h_mm": None},
        {"kind": "", "body_d_mm": math.inf, "neck_d_mm": None, "base_mm": (None, 0.0, None)},
        {"base_mm": (math.nan, 0.0, 0.0), "axis": (0.0, 0.0, 0.0)},
        {"sleeve_id": 5},
    ]
    messages = list(duplicate_id_messages(["a", "a"]).values())
    for change in changes:
        checked = spec_from_row(RiserRow(**(vars(row) | change)))
        assert isinstance(checked, list)
        messages += checked
    return messages


def test_every_message_of_the_rows_is_shown_in_english_and_polish(
    panel: RiserPanel, switch: Callable[[str], None]
) -> None:
    messages = _every_message()
    assert {message.problem for message in messages} == set(RiserProblem)
    for message in messages:
        assert message.text in panel._message_text(message, dict(message.values))
    english = [panel._message_text(message, dict(message.values)) for message in messages]
    switch("pl")
    panel.decimal_point = lambda: language_decimal_point("pl")
    for message, text in zip(messages, english, strict=True):
        polish = panel._message_text(message, dict(message.values))
        assert polish != text
        assert "{" not in polish
        for value in message.values.values():
            assert value in polish or value.replace(".", ",") in polish


def test_the_panel_follows_the_language(panel: RiserPanel, switch: Callable[[str], None]) -> None:
    panel.add_button.click()
    switch("pl")
    assert panel.windowTitle() == "Nadlewy"
    assert panel.forms[0].heading.text() == "Nadlew 1"
    assert panel.forms[0].body_line.problem_label.text() == (
        "Brakuje wartości: średnica korpusu.\nBrakuje wartości: wysokość korpusu."
    )
    assert "projekcie" in panel.stored_label.text()
