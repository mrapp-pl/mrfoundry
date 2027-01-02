"""The panel "Chills" by itself (needs Qt). Every size and every material ID is invented."""

import math
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
import trimesh
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from mrfoundry.app.chill_file import read_chill_file
from mrfoundry.app.chill_form import ChillForm
from mrfoundry.app.chill_geometry import ContactPlace
from mrfoundry.app.chill_panel import ChillPanel
from mrfoundry.app.chill_record import BlockChill, CylinderChill
from mrfoundry.app.chill_solids import solids_of_chills
from mrfoundry.cad import volume_m3
from mrfoundry.cad.solids import center_and_inertia
from mrfoundry.geometry import SurfaceMesh

pytestmark = pytest.mark.gui

_BUTTONS = QMessageBox.StandardButton
_MM3 = 1e-9


class _Dialogs:
    """What the dialogs of the panel said, and how they answer."""

    def __init__(self) -> None:
        self.answers: list[QMessageBox.StandardButton] = []
        self.texts: list[str] = []
        self.save_to = ""

    def show(self, box: QMessageBox) -> int:
        self.texts.append(box.text())
        return 0

    def question(self, *args: object) -> QMessageBox.StandardButton:
        self.texts.append(str(args[2]))
        return self.answers.pop(0)


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> _Dialogs:
    shown = _Dialogs()
    monkeypatch.setattr(QMessageBox, "question", shown.question)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.show(box))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (shown.save_to, ""))
    return shown


@pytest.fixture
def panel(qapp: QApplication, dialogs: _Dialogs) -> Iterator[ChillPanel]:
    made = ChillPanel()
    yield made
    made.deleteLater()


def _type(form: ChillForm, **values: str) -> None:
    """Type texts as the user does; the numbers of a vector are separated by blanks."""
    for name, text in values.items():
        texts = text.split(" ") if name in ("contact_m", "out") else [text]
        for entry, typed in zip(form.fields[name], texts, strict=True):
            entry.edit.setText(typed)  # type: ignore[attr-defined]


def _add_block(panel: ChillPanel) -> ChillForm:
    panel.add_chill("block")
    form = panel.forms[-1]
    _type(form, material_id="fake_iron", length_m="60", width_m="40", thickness_m="20")
    _type(form, contact_m="100 50 100", out="0 0 1")
    return form


def _add_cylinder(panel: ChillPanel) -> ChillForm:
    panel.add_chill("cylinder")
    form = panel.forms[-1]
    _type(form, material_id="fake_iron", diameter_m="30", length_m="50")
    _type(form, contact_m="0 50 50", out="-1 0 0")
    return form


def test_the_panel_gives_solids_with_the_right_volume_and_place(panel: ChillPanel) -> None:
    _type(_add_block(panel), turn_rad="90")
    _add_cylinder(panel)
    assert panel.is_complete
    block, cylinder = panel.chills().chills
    assert isinstance(block, BlockChill)
    assert isinstance(cylinder, CylinderChill)
    assert (block.length_m, block.width_m, block.thickness_m) == (0.06, 0.04, 0.02)
    assert block.turn_rad == pytest.approx(math.pi / 2)
    assert (block.name, block.material_id) == ("chill_1", "fake_iron")

    solids = solids_of_chills(panel.chills().chills)
    assert list(solids) == ["chill_1", "chill_2"]
    assert volume_m3(solids["chill_1"]) == pytest.approx(60 * 40 * 20 * _MM3)
    assert volume_m3(solids["chill_2"]) == pytest.approx(math.pi * 15**2 * 50 * _MM3)
    centers_m = [center_and_inertia(solid)[0] for solid in solids.values()]
    assert np.array(centers_m) == pytest.approx(
        np.array([(0.1, 0.05, 0.11), (-0.025, 0.05, 0.05)]), abs=1e-9
    )
    # Turned by 90 degrees the length runs along y.
    [shape, _] = panel.shapes
    assert shape is not None
    assert np.ptp(shape.corners_m, axis=0) == pytest.approx((0.04, 0.06, 0.02))


def test_a_new_chill_has_no_size_and_no_material(panel: ChillPanel) -> None:
    for kind in ("block", "cylinder"):
        panel.add_chill(kind)
    for form in panel.forms:
        filled = [name for name, of in form.fields.items() if not any(e.is_blank for e in of)]
        assert filled == (["name", "turn_rad"] if form.kind == "block" else ["name"])
    assert [form.name.edit.text() for form in panel.forms] == ["chill_1", "chill_2"]
    assert not panel.chills().chills
    assert "1. Block chill_1, 2. Cylinder chill_2" in panel.status_text()
    assert panel.forms[0].lines[0].problem_label.text() == "Missing: Material ID."


@pytest.mark.parametrize(
    ("name", "text", "problem"),
    [
        ("length_m", "", "Missing: Length (mm)."),
        ("length_m", "0", "Length (mm): enter a number greater than 0."),
        ("width_m", "-5", "Width (mm): enter a number greater than 0."),
        ("thickness_m", "0.00001", "Thickness (mm): enter a number greater than 0.0001."),
        ("thickness_m", "10000000000", "Thickness (mm): the number is too large."),
        ("turn_rad", "x", "Not a number."),
        ("material_id", " ", "Missing: Material ID."),
        ("name", "", "Missing: Name."),
        ("contact_m", "1  3", "Missing: y."),
        ("out", "0 0 0", "Direction out of the metal: x, y and z must not all be 0."),
    ],
)
def test_a_missing_or_wrong_value_is_named(
    panel: ChillPanel, dialogs: _Dialogs, tmp_path: Path, name: str, text: str, problem: str
) -> None:
    form = _add_block(panel)
    assert panel.is_complete
    _type(form, **{name: text})
    assert not panel.is_complete
    assert not panel.chills().chills
    assert panel.shapes == (None,)
    [line] = [line for line in form.lines if form.fields[name][0] in line.entries]
    assert line.problem_label.text().startswith(problem)
    assert not panel.save_file(tmp_path / "chills.json")
    assert "The first field to correct is: Chill 1" in dialogs.texts[-1]
    assert not (tmp_path / "chills.json").exists()


def test_two_chills_with_one_name_are_not_complete(panel: ChillPanel) -> None:
    first, second = _add_block(panel), _add_cylinder(panel)
    _type(second, name=" chill_1 ")
    assert not panel.chills().chills
    for form in (first, second):
        assert form.lines[0].problem_label.text() == "Another chill has the same name."
    panel.delete_chill(0)
    assert [chill.name for chill in panel.chills().chills] == ["chill_1"]


def test_the_chills_are_saved_and_opened(
    panel: ChillPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    path = tmp_path / "chills.json"
    _type(_add_block(panel), turn_rad="33,3", contact_m="100.1 50 99.9")
    _add_cylinder(panel)
    saved = panel.chills()
    assert panel.is_modified
    dialogs.save_to = str(path.with_suffix(""))
    assert panel.save_dialog()
    assert not panel.is_modified
    assert read_chill_file(path) == saved

    panel.clear()
    assert (panel.forms, panel.path) == ([], None)
    assert panel.open_file(path)
    assert panel.chills() == saved
    assert not panel.is_modified
    panel.delete_chill(1)
    assert panel.is_modified


@pytest.mark.parametrize(
    ("content", "reason"),
    [("{", "not valid JSON"), ('{"format_version": 2}', "written by a newer program")],
)
def test_a_damaged_or_newer_file_leaves_the_panel(
    panel: ChillPanel, dialogs: _Dialogs, tmp_path: Path, content: str, reason: str
) -> None:
    _add_block(panel)
    assert panel.save_file(tmp_path / "chills.json")
    before = panel.chills()
    other = tmp_path / "other.json"
    other.write_text(content, encoding="utf-8")
    assert not panel.open_file(other)
    assert reason in dialogs.texts[-1]
    assert (panel.chills(), panel.path) == (before, tmp_path / "chills.json")


def test_a_file_with_an_impossible_size_can_be_corrected(panel: ChillPanel, tmp_path: Path) -> None:
    path = tmp_path / "chills.json"
    _add_block(panel)
    assert panel.save_file(path)
    path.write_text(path.read_text(encoding="utf-8").replace("0.06", "0.0"), encoding="utf-8")
    panel.clear()
    assert panel.open_file(path)
    assert not panel.is_complete
    _type(panel.forms[0], length_m="60")
    assert panel.is_complete


def test_unsaved_changes_are_asked_about(
    panel: ChillPanel, dialogs: _Dialogs, tmp_path: Path
) -> None:
    assert panel.maybe_save_changes(), "nothing was entered"
    form = _add_block(panel)
    dialogs.answers = [_BUTTONS.Cancel, _BUTTONS.Discard, _BUTTONS.Save]
    dialogs.save_to = str(tmp_path / "chills.json")
    assert not panel.maybe_save_changes()
    assert panel.maybe_save_changes()
    assert panel.maybe_save_changes()
    assert read_chill_file(tmp_path / "chills.json") == panel.chills()
    _type(form, length_m="")
    dialogs.answers = [_BUTTONS.Cancel]
    assert not panel.maybe_save_changes()
    assert "They cannot be saved as they are." in dialogs.texts[-1]


def test_a_change_of_another_program_is_not_lost_unasked(
    panel: ChillPanel, dialogs: _Dialogs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "chills.json"
    _add_block(panel)
    assert panel.save_file(path)
    path.write_text("changed", encoding="utf-8")
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda _box: None)  # closed: Cancel
    assert not panel.save_file(path)
    assert "Another program changed chills.json" in dialogs.texts[-1]
    assert path.read_text(encoding="utf-8") == "changed"


def test_the_panel_says_where_the_surface_is_known_to_bend(panel: ChillPanel) -> None:
    form = _add_block(panel)  # 60 x 40 mm
    place = ContactPlace((0.01, 0.02, 0.03), (0.0, 0.6, 0.8), 0.0195)
    panel.set_place(0, place)
    assert form.contact_point_m() == place.point_m
    assert "19.5 mm from the middle" in form.surface_note.text()
    _type(form, width_m="38")
    assert form.surface_note.text() == "", "the bend lies outside the contact face"
    _type(form, width_m="40")
    assert form.surface_note.text()
    _type(form, contact_m="10 20 31")
    assert form.surface_note.text() == "", "nothing is known about a typed place"
    panel.set_place(0, ContactPlace((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), None))
    assert form.surface_note.text() == ""


def test_a_chill_far_from_the_casting_is_not_drawn(panel: ChillPanel) -> None:
    box = trimesh.creation.box(extents=(0.2, 0.1, 0.1))
    panel.set_casting(SurfaceMesh.from_arrays(np.array(box.vertices), np.array(box.faces)))
    form = _add_block(panel)
    assert panel.shapes[0] is not None
    assert not form.far_note.text()
    _type(form, contact_m="100000 0 0")
    assert panel.shapes == (None,)
    assert form.far_note.text().startswith("Not drawn")
    assert panel.is_complete, "the chill can still be saved"
