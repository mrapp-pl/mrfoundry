"""The panel with the parts of a gating system (needs Qt).

Every size and position is a test value that is easy to follow, not an engineering value.
"""

import json
import math
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import trimesh
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox

from mrfoundry.app.gating_part_form import PartForm
from mrfoundry.app.gating_part_geometry import PartError, PartProblem
from mrfoundry.app.gating_part_record import GatingParts, IngatePart, PartKind, RunnerPart
from mrfoundry.app.gating_parts_file import read_gating_parts_file, write_gating_parts_file
from mrfoundry.app.gating_parts_panel import GatingPartsPanel
from mrfoundry.app.input_file_replacement import Replace
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.core.units import m_to_mm, mm_to_m
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import MoldOrientation

pytestmark = pytest.mark.gui

_BUTTONS = QMessageBox.StandardButton
_UP = MoldOrientation(up=(0.0, 0.0, 1.0))
_SIDE = MoldOrientation(up=(1.0, 0.0, 0.0))
_THIRD = 1 / 3
"""A length in meters that 15 digits round."""
_DRIFTING = next(n / 997 for n in range(1, 997) if mm_to_m(m_to_mm(n / 997)) != n / 997)
"""A length in meters that a conversion to millimeters and back changes."""

_TYPED: dict[PartKind, dict[str, str]] = {
    PartKind.SPRUE: {
        "top_d_m": "40",
        "bottom_d_m": "30",
        "height_m": "120",
        "bottom_m": "100 -80 20",
    },
    PartKind.RUNNER: {
        "width_m": "30",
        "height_m": "20",
        "draft_angle_rad": "10",
        "points_m[0]": "20 -80 0",
        "points_m[1]": "180 -80 0",
    },
    PartKind.INGATE: {
        "width_m": "30",
        "height_m": "8",
        "draft_angle_rad": "0",
        "runner_overlap_m": "5",
        "casting_overlap_m": "2",
        "runner_point_m": "50 -66 0",
        "casting_point_m": "50 0 0",
    },
    PartKind.FILTER: {
        "face_width_m": "40",
        "face_height_m": "30",
        "thickness_m": "15",
        "center_m": "70 -80 10",
        "direction": "1 0 0",
    },
}


class _Dialogs:
    """Answers the dialogs and records what they said."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answers: list[QMessageBox.StandardButton] = []
        self.replace = Replace.CANCEL
        self.questions: list[str] = []
        self.errors: list[str] = []
        self.losses: list[str] = []
        self.chosen = ""
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self.errors.append(box.text()))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (self.chosen, ""))
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (self.chosen, ""))
        monkeypatch.setattr(GatingPartsPanel, "_ask_about_loss", self._loss)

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
def panel(qapp: QApplication, dialogs: _Dialogs) -> Iterator[GatingPartsPanel]:
    window = QMainWindow()
    created = GatingPartsPanel(window)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, created)
    created.set_mold_top(_UP)
    window.show()
    qapp.processEvents()
    yield created
    window.close()
    window.deleteLater()


@pytest.fixture
def switch(qapp: QApplication) -> Iterator[Callable[[str], None]]:
    switcher = LanguageSwitcher(qapp)

    def set_language(language: str) -> None:
        switcher.set_language(language)
        qapp.processEvents()  # the widgets get the change as an event

    yield set_language
    switcher.set_language("en")


def _type(form: PartForm, **texts: str) -> None:
    for name, text in texts.items():
        for entry, value in zip(form.fields[name], text.split(), strict=True):
            entry.edit.setText(value)


def _add(panel: GatingPartsPanel, kind: PartKind, **changes: str) -> PartForm:
    panel.add_buttons[kind].click()
    form = panel.forms_of(kind)[-1]
    _type(form, **(_TYPED[kind] | changes))
    return form


def _add_all(panel: GatingPartsPanel) -> None:
    for kind in PartKind:
        _add(panel, kind)
    assert panel.is_complete


def _problems(form: PartForm) -> set[str]:
    return {line.problem_label.text() for line in form.lines.values()} - {""}


# -- new parts -------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(PartKind))
def test_a_new_part_has_no_size_and_says_what_is_missing(
    panel: GatingPartsPanel, kind: PartKind
) -> None:
    panel.add_buttons[kind].click()
    [form] = panel.forms
    filled = {name for name, entries in form.fields.items() if not entries[0].is_blank}
    assert filled == {form.direction_field}
    assert [entry.value for entry in form.fields[form.direction_field]] == [0.0, 0.0, 1.0]
    assert form.direction_note.text() == "The direction is the mold top of the project: +Z."
    for name, line in form.lines.items():
        if name not in filled:
            assert line.problem_label.text().startswith("Missing: "), name
    assert panel.parts() == GatingParts()
    assert panel.shapes() == {}
    assert not panel.is_complete
    assert panel.status_text().startswith("Parts: 1. Parts with a missing or wrong value: ")


def test_each_empty_field_is_named_alone(panel: GatingPartsPanel) -> None:
    for kind in PartKind:
        panel.clear()
        form = _add(panel, kind)
        assert panel.is_complete, kind
        for name, entries in form.fields.items():
            text = entries[0].edit.text()
            entries[0].edit.setText("")
            assert entries[0].label.text() in form.lines[name].problem_label.text()
            assert len(_problems(form)) == 1
            assert panel.shapes() == {}
            entries[0].edit.setText(text)
        assert panel.is_complete


def test_without_a_mold_top_the_direction_is_empty(panel: GatingPartsPanel) -> None:
    panel.set_mold_top(None)
    panel.add_part(PartKind.SPRUE)
    [form] = panel.forms
    assert all(entry.is_blank for entry in form.fields["axis"])
    assert form.direction_note.text() == "The direction is empty because no mold top is chosen."


def test_a_direction_never_follows_the_mold_top(panel: GatingPartsPanel) -> None:
    form = _add(panel, PartKind.SPRUE)
    before = panel.parts()
    panel.set_mold_top(_SIDE)
    assert panel.parts() == before
    assert "taken from the mold top +Z, but the mold top is now +X" in form.direction_note.text()
    panel.set_mold_top(None)
    assert "+Z, which the project no longer has" in form.direction_note.text()


def test_one_sprue_runner_and_filter_and_many_ingates(panel: GatingPartsPanel) -> None:
    for kind in (PartKind.FILTER, PartKind.INGATE, PartKind.RUNNER, PartKind.SPRUE):
        panel.add_part(kind)
        panel.add_part(kind)
    assert [form.heading.text() for form in panel.forms] == [
        "Sprue",
        "Runner",
        "Ingate 1",
        "Ingate 2",
        "Filter",
    ]
    assert [button.isEnabled() for button in panel.add_buttons.values()] == [
        False,
        False,
        True,
        False,
    ]
    panel.forms[0].delete_button.click()
    assert panel.add_buttons[PartKind.SPRUE].isEnabled()


# -- values ----------------------------------------------------------------------------


@pytest.mark.parametrize("height", ["12.5", "12,5"])
def test_typed_numbers_become_records_in_si(panel: GatingPartsPanel, height: str) -> None:
    _add(panel, PartKind.INGATE, height_m=height, draft_angle_rad="5")
    [ingate] = panel.parts().ingates
    assert ingate == IngatePart(
        runner_point_m=(0.05, -0.066, 0.0),
        casting_point_m=(0.05, 0.0, 0.0),
        runner_overlap_m=0.005,
        casting_overlap_m=0.002,
        up=(0.0, 0.0, 1.0),
        width_m=0.03,
        height_m=0.0125,
        draft_angle_rad=math.radians(5),
    )


def test_the_line_of_a_runner_gets_and_loses_points(panel: GatingPartsPanel) -> None:
    form = _add(panel, PartKind.RUNNER)
    assert not any(button.isEnabled() for button in form.point_buttons)
    form.add_point_button.click()
    assert panel.shapes() == {}
    assert form.lines["points_m[2]"].problem_label.text() == "Missing: x, y, z."
    _type(form, **{"points_m[2]": "180 50 0"})
    runner = panel.parts().runner
    assert runner is not None
    assert runner.points_m == ((0.02, -0.08, 0.0), (0.18, -0.08, 0.0), (0.18, 0.05, 0.0))
    form.point_buttons[0].click()
    runner = panel.parts().runner
    assert runner is not None
    assert runner.points_m == ((0.18, -0.08, 0.0), (0.18, 0.05, 0.0))
    assert form.lines["points_m[0]"].caption.text() == "Point 1 of the line (mm)"
    assert not any(button.isEnabled() for button in form.point_buttons)


@pytest.mark.parametrize(
    ("kind", "changes", "text"),
    [
        (PartKind.SPRUE, {"height_m": "0"}, "Height (mm): enter a number greater than 0."),
        (
            PartKind.SPRUE,
            {"height_m": "0.00005"},
            "Height (mm): enter a number greater than 0.0001.",
        ),
        (PartKind.SPRUE, {"height_m": "tall"}, "Not a number. "),
        (PartKind.SPRUE, {"height_m": "1000000000000"}, "Height (mm): the number is too large. "),
        (PartKind.SPRUE, {"axis": "0 0 0"}, "Axis from the bottom to the top: x, y and z must"),
        (PartKind.RUNNER, {"draft_angle_rad": "90"}, "Draft of each side (degrees): enter an angl"),
        (PartKind.RUNNER, {"draft_angle_rad": "45"}, "With this draft, width and height no width"),
        (PartKind.RUNNER, {"points_m[1]": "20 -80 0"}, "The points 1 and 2 are the same."),
        (PartKind.RUNNER, {"up": "1 0 1"}, "The direction of the height must be perpendicular"),
        (PartKind.INGATE, {"casting_point_m": "50 -66 0"}, "The point on the runner and the point"),
        (PartKind.INGATE, {"up": "0 1 0"}, "The direction of the height must not run along the i"),
        (PartKind.FILTER, {"up": "1 0 0"}, "The direction of the face height must not run along"),
    ],
)
def test_an_impossible_part_is_not_given_and_its_row_says_why(
    panel: GatingPartsPanel, kind: PartKind, changes: dict[str, str], text: str
) -> None:
    form = _add(panel, kind, **changes)
    [problem] = _problems(form)
    assert problem.startswith(text)
    assert panel.shapes() == {}
    assert panel.parts() == GatingParts()
    wrong = [entry for entry in form.entries if entry.label.font().bold()]
    assert wrong
    assert all(problem in entry.editor.accessibleDescription() for entry in wrong)


def test_every_problem_has_a_text_with_its_points(panel: GatingPartsPanel) -> None:
    form = _add(panel, PartKind.RUNNER)
    texts = {
        panel._error_text(form, PartError(problem, "width_m", points=(0, 2)))
        for problem in PartProblem
    }
    assert len(texts) == len(PartProblem)
    assert all("{" not in text for text in texts)


def test_a_later_ingate_keeps_its_number(panel: GatingPartsPanel) -> None:
    first = _add(panel, PartKind.INGATE)
    _add(panel, PartKind.INGATE, runner_point_m="150 -66 0", casting_point_m="150 0 0")
    changes: list[set[str]] = []
    panel.parts_changed.connect(lambda: changes.append(set(panel.shapes())))
    _type(first, width_m="0")
    assert set(panel.shapes()) == {"ingate_2"}
    panel.delete_part(0)
    assert set(panel.shapes()) == {"ingate_1"}
    assert changes == [{"ingate_2"}, {"ingate_1"}]


def test_a_part_far_from_the_casting_is_given_but_not_drawn(panel: GatingPartsPanel) -> None:
    box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [0.2, 0.1, 0.1]])
    panel.set_casting(SurfaceMesh(vertices_m=box.vertices, faces=box.faces))
    form = _add(panel, PartKind.SPRUE)
    assert set(panel.shapes()) == {"sprue"}
    assert form.part_note.isHidden()
    _type(form, bottom_m="100 -80 20000")
    assert panel.shapes() == {}
    assert panel.is_complete
    assert panel.parts().sprue is not None
    assert form.part_note.text().startswith("Not drawn: ")


def test_the_point_of_the_gating_inputs_is_taken_only_on_the_click(
    panel: GatingPartsPanel,
) -> None:
    first = _add(panel, PartKind.INGATE)
    second = _add(panel, PartKind.INGATE)
    assert not first.take_point_button.isEnabled()
    before = panel.parts()
    panel.set_ingate_points([None, (_THIRD, _DRIFTING, 0.0)])
    assert panel.parts() == before
    assert not first.take_point_button.isEnabled()
    assert second.take_point_button.isEnabled()
    assert second.take_point_button.text() == "Take the point of ingate 2 from Gating inputs"
    second.take_point_button.click()
    assert panel.parts().ingates[0] == before.ingates[0]
    assert panel.parts().ingates[1].casting_point_m == (_THIRD, _DRIFTING, 0.0)


# -- files -----------------------------------------------------------------------------


def test_a_saved_file_opens_with_the_same_values(
    panel: GatingPartsPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    _add_all(panel)
    _add(panel, PartKind.INGATE)
    panel.forms_of(PartKind.RUNNER)[0].add_point_button.click()
    _type(panel.forms_of(PartKind.RUNNER)[0], **{"points_m[2]": "180 50 0"})
    typed, state = panel.parts(), panel.entered()
    assert panel.is_modified
    dialogs.chosen = str(tmp_path / "parts")  # the panel adds the suffix
    assert panel.save_dialog()
    path = tmp_path / "parts.json"
    assert panel.path == path
    assert not panel.is_modified
    assert panel.file_text() == "File: parts.json"
    assert read_gating_parts_file(path) == typed
    panel.clear()
    assert panel.forms == []
    assert panel.open_file(path)
    assert panel.parts() == typed
    assert panel.entered() == state
    assert not panel.is_modified
    assert dialogs.questions == []


def test_a_value_that_is_shown_rounded_stays_exact(panel: GatingPartsPanel, tmp_path: Path) -> None:
    runner = RunnerPart(
        points_m=((_THIRD, 0.0, 0.0), (_DRIFTING + 1, 0.0, 0.0)),
        up=(0.0, _THIRD, 0.0),
        width_m=_THIRD,
        height_m=_DRIFTING,
        draft_angle_rad=0.1,
    )
    parts = GatingParts(runner=runner)
    path = tmp_path / "parts.json"
    write_gating_parts_file(path, parts)
    assert panel.open_file(path)
    assert panel.parts() == parts
    before = path.read_bytes()
    assert panel.save_file(path)
    assert path.read_bytes() == before


def test_only_complete_parts_are_saved(
    panel: GatingPartsPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    path = tmp_path / "parts.json"
    assert not panel.save_file(path)
    assert dialogs.errors.pop() == "There is no part to save."
    _add(panel, PartKind.SPRUE)
    panel.add_part(PartKind.INGATE)
    assert not panel.save_file(path)
    [error] = dialogs.errors
    assert "Parts with a missing or wrong value: Ingate 1." in error
    assert "The first field to correct is: Ingate 1: Width of the base (mm)" in error
    assert not path.exists()


def _damaged(path: Path) -> None:
    path.write_text('{"format_version": 1, "sprue": {}}', encoding="utf-8")


def _newer(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(data | {"format_version": 2}), encoding="utf-8")


@pytest.mark.parametrize(
    ("change", "reason"), [(_damaged, "Field required"), (_newer, "newer program")]
)
def test_a_damaged_or_newer_file_changes_nothing(
    panel: GatingPartsPanel,
    dialogs: _Dialogs,
    tmp_path: Path,
    change: Callable[[Path], None],
    reason: str,
) -> None:
    _add_all(panel)
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    assert panel.save_file(second)
    assert panel.save_file(first)
    change(second)
    typed = panel.parts()
    assert not panel.open_file(second)
    [error] = dialogs.errors
    assert error.startswith("second.json was not opened. The parts in the panel did not change.")
    assert reason in error
    assert panel.parts() == typed
    assert panel.path == first
    assert not panel.is_modified


def test_a_file_that_another_program_changed_is_asked_about(
    panel: GatingPartsPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    _add_all(panel)
    path = tmp_path / "parts.json"
    assert panel.save_file(path)
    path.write_text("changed elsewhere", encoding="utf-8")
    assert not panel.save_file(path)
    assert dialogs.losses.pop().startswith("Another program changed parts.json after it was opened")
    assert path.read_text(encoding="utf-8") == "changed elsewhere"
    assert panel.is_modified
    dialogs.replace = Replace.YES
    assert panel.save_file(path)
    assert read_gating_parts_file(path) == panel.parts()
    assert not panel.is_modified


def test_a_project_is_never_replaced(
    panel: GatingPartsPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    _add_all(panel)
    project = tmp_path / "project.json"
    project.write_bytes(b"project")
    panel.project_path = lambda: project
    assert not panel.save_file(project)
    assert not panel.save_file(tmp_path / "other.mrcast")
    assert project.read_bytes() == b"project"
    assert len(dialogs.errors) == 2


def test_unsaved_parts_are_asked_about(
    panel: GatingPartsPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    assert panel.maybe_save_changes()
    _add(panel, PartKind.SPRUE)
    dialogs.answers = [_BUTTONS.Cancel, _BUTTONS.Save, _BUTTONS.Discard]
    assert not panel.maybe_save_changes()
    assert not panel.maybe_save_changes(), "the file dialog was cancelled"
    assert panel.maybe_save_changes()
    panel.add_part(PartKind.RUNNER)
    dialogs.answers = [_BUTTONS.Cancel]
    assert not panel.maybe_save_changes()
    assert "cannot be saved as they are. Parts with a missing" in dialogs.questions[-1]
    panel.forms[1].delete_button.click()
    dialogs.answers = [_BUTTONS.Save]
    dialogs.chosen = str(tmp_path / "parts.json")
    assert panel.maybe_save_changes()
    assert panel.maybe_save_changes()


# -- languages -------------------------------------------------------------------------


def test_a_language_switch_translates_the_panel_and_keeps_the_values(
    panel: GatingPartsPanel, switch: Callable[[str], None]
) -> None:
    language = "en"
    panel.decimal_point = lambda: language_decimal_point(language)
    _add_all(panel)
    _type(panel.forms[0], height_m="120.5")
    typed, state = panel.parts(), panel.entered()
    language = "pl"
    switch("pl")
    assert panel.windowTitle() == "Układ wlewowy"
    assert panel.forms[0].fields["height_m"][0].edit.text() == "120,5"
    assert "7,069 cm²" in panel.forms[0].area_label.text()
    assert (panel.parts(), panel.entered()) == (typed, state)
