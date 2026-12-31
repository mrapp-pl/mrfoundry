"""The risers of the list as bodies of a simulation: the main window, the form and the run.

The casting is an invented block, and every value is FICTITIOUS.
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.riser_file import write_riser_file
from mrfoundry.core.risers import RiserDimensions, RiserNeck, RiserPlacement, RiserSpec
from mrfoundry.solid import load_solidification_result

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_dialog import SolidificationDialog
    from mrfoundry.app.solidification_input_form import SolidificationInputForm
    from mrfoundry.app.solidification_input_panel import SolidificationInputPanel

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")

_BLOCK_M = (0.06, 0.04, 0.04)
_TOP_M = _BLOCK_M[2]
_INPUTS: str = "\n".join(  # without the comment, about whose loss the form would ask
    line.replace("spacing_m = 0.005", "spacing_m = 0.002")
    for line in helpers.fake.INPUTS.splitlines()
    if not line.startswith("#")
)
_HAND = """
[[bodies]]
name = "plate"
role = "chill"
file = "chill.stl"
unit = "mm"
material = "fictitious_chill"

[[bodies]]
name = "old riser"
role = "riser"
file = "hand.stl"
unit = "mm"
"""
"""Two bodies that no list has made."""


def _riser(
    name: str,
    x_m: float,
    *,
    d_m: float = 0.016,
    z_m: float = _TOP_M,
    kind: Any = "blind",
    neck: RiserNeck | None = None,
    sleeve: str | None = None,
) -> RiserSpec:
    return RiserSpec(
        id=name,
        kind=kind,
        dimensions=RiserDimensions(body_d_m=d_m, body_h_m=0.02, neck=neck),
        placement=RiserPlacement(base_m=(x_m, 0.02, z_m), axis=(0.0, 0.0, 1.0)),
        sleeve_id=sleeve,
        sources=(),
    )


_PLAIN = _riser("plain", 0.015)
_NECKED = _riser("necked", 0.045, neck=RiserNeck(d_m=0.01, h_m=0.006))


class _Boxes:
    """Presses a button of each message box, by its text, and records what the boxes said."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        self.texts: list[str] = []
        self.press: list[str] = []
        self.meanwhile: Callable[[], object] = lambda: None
        """Called while a box is open."""
        self.save_to = ""
        pressed: dict[int, object] = {}

        def run(box: QMessageBox) -> int:
            self.texts.append(box.text())
            self.meanwhile()
            names = {button.text().replace("&", ""): button for button in box.buttons()}
            if len(names) > 1:
                pressed[id(box)] = names[self.press.pop(0)]
            return 0

        monkeypatch.setattr(QMessageBox, "exec", run)
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: pressed[id(box)])
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (self.save_to, ""))


class _Session:
    """A window with a project, the window of the simulation and the form of an input file."""

    def __init__(self, app: QApplication, folder: Path, boxes: _Boxes) -> None:
        self.app = app
        self.folder = folder
        self.boxes = boxes
        self.inputs = folder / "in.toml"
        self.window: MainWindow
        self.dialog: SolidificationDialog

    def make(self, suffix: str) -> None:
        self.folder.mkdir()
        helpers.fake.write_profile(self.folder / "profile")
        block = self.folder / f"block{suffix}"
        size_mm = [1000 * size for size in _BLOCK_M]
        if suffix == ".stl":
            trimesh.creation.box(bounds=[(0, 0, 0), size_mm]).export(block)
        else:
            from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

            from mrfoundry.cad import write_step

            write_step(BRepPrimAPI_MakeBox(*_BLOCK_M).Solid(), block)
        trimesh.creation.box(bounds=[(60, 5, 5), (66, 35, 35)]).export(self.folder / "chill.stl")
        trimesh.creation.box(bounds=[(27, 17, 40), (33, 23, 46)]).export(self.folder / "hand.stl")
        project = self.folder / "block.mrcast"
        unit = ("--unit", "mm") if suffix == ".stl" else ()
        alloy = ("--alloy", helpers.fake.ALLOY, "--profile", self.folder / "profile")
        for args in (("import", block, "-o", project, *unit), ("set-alloy", project, *alloy)):
            assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK
        self.inputs.write_text(_INPUTS, "utf-8")

    def open(self, inputs: str | None = None) -> None:
        if inputs is not None:
            self.inputs.write_text(inputs, "utf-8")
        assert self.window.open_project(self.folder / "block.mrcast")
        self.wait()
        self.window.solidification_action.trigger()
        dialog = self.window._solidification.dialog
        assert dialog is not None
        self.dialog = dialog
        dialog.set_inputs(self.inputs)
        dialog.edit_inputs()

    def show_list(self, *risers: RiserSpec) -> None:
        """Show ``risers`` in the panel, as the user does with a file."""
        file = self.folder / "risers.json"
        write_riser_file(file, risers)
        panel = self.window.riser_panel
        assert panel.open_file(file)
        assert panel.is_complete

    def wait(self) -> None:
        helpers.wait_until(self.app, lambda: not self.window.is_busy)
        self.app.processEvents()

    @property
    def panel(self) -> SolidificationInputPanel:
        form = self.window._solidification.form
        assert form is not None
        return form

    @property
    def form(self) -> SolidificationInputForm:
        return self.panel.form

    def take(self, *press: str) -> list[str]:
        """Press the button and the buttons ``press`` of the questions; return the texts."""
        self.boxes.press, self.boxes.texts = list(press), []
        assert self.form.take_risers_button.isEnabled()
        self.form.take_risers_button.click()
        self.wait()
        assert not self.boxes.press
        return self.boxes.texts

    def names(self) -> list[str | None]:
        return [row.name.value for row in self.form.bodies.rows]

    def files(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in self.folder.glob("*.step")}

    def estimate(self) -> None:
        assert self.dialog.estimate(), self.dialog.message_label.text()
        helpers.wait_until(self.app, lambda: not self.dialog.is_busy)

    def run(self) -> Path:
        self.estimate()
        assert self.dialog.can_start, self.dialog.details_text.toPlainText()
        results = self.folder / "out.h5"
        self.dialog._results = results
        assert self.dialog.start()
        helpers.wait_until(self.app, lambda: not self.dialog.is_busy)
        assert self.dialog._error is None, self.dialog._error
        return results


@pytest.fixture
def boxes(monkeypatch: pytest.MonkeyPatch) -> _Boxes:
    return _Boxes(monkeypatch)


@pytest.fixture
def make_session(
    qapp: QApplication,
    tmp_path: Path,
    boxes: _Boxes,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[Callable[[str], _Session]]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window
    from mrfoundry.app.profile_setting import save_profile_dir

    made: list[_Session] = []

    def make(suffix: str) -> _Session:
        session = _Session(qapp, tmp_path / "work", boxes)
        session.make(suffix)
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        save_profile_dir(settings, session.folder / "profile")
        session.window = create_main_window(qapp, settings, language="en", view_3d=False)
        session.window.show()
        made.append(session)
        return session

    yield make
    for session in made:
        session.window.set_language("en")
        session.window.riser_panel.clear()
        form = session.window._solidification.form
        if form is not None:
            form._show(form._saved_content)  # nothing is unsaved
        dispose_window(qapp, session.window)


@pytest.fixture
def session(make_session: Callable[[str], _Session]) -> _Session:
    """With an STL casting, which needs no STEP reader."""
    return make_session(".stl")


def test_from_the_list_to_a_finished_simulation(make_session: Callable[[str], _Session]) -> None:
    from mrfoundry.cad import volume_m3
    from mrfoundry.cad.risers import geometry_from_spec

    session = make_session(".step")
    session.open()
    session.show_list(_PLAIN, _NECKED)
    assert not session.files().keys() - {"block.step"}  # nothing without the click

    assert session.take() == []

    assert session.names() == ["plain", "necked"]
    assert session.files().keys() == {"block.step", "in-plain.step", "in-necked.step"}
    assert not session.form.risers_note.text()  # a solid casting was checked in full
    assert session.panel.is_modified
    assert session.panel.save()
    assert session.dialog.inputs_edit.text() == str(session.inputs)
    results = session.run()

    record = load_solidification_result(results).workflow_provenance
    assert record is not None
    volumes = {body["name"]: body["volume_m3"] for body in record["bodies"]}
    for spec in (_PLAIN, _NECKED):
        exact_m3 = volume_m3(geometry_from_spec(spec).solid())
        # Whole voxels of 2 mm in a circle of 16 mm: 4.5 % too small without a neck, 6.0 % with one.
        assert volumes[spec.id] == pytest.approx(exact_m3, rel=0.08)
    assert "not those of the present list" not in session.dialog.message_label.text()


def test_the_bodies_have_all_that_the_list_knows(session: _Session) -> None:
    session.open(_INPUTS + _HAND)
    session.show_list(_riser("top", 0.015, kind="open"), _PLAIN.model_copy(update={"id": "closed"}))
    # Two risers in one place: they overlap, and nothing changes.
    before = session.names()
    [text] = session.take()
    assert "The risers top and closed overlap" in text
    assert session.names() == before
    assert not session.files()

    session.show_list(_riser("top", 0.015, kind="open"), _NECKED)
    assert session.take() == []

    rows = session.form.bodies.rows
    assert session.names() == ["plate", "old riser", "top", "necked"]
    assert [row.role.choice for row in rows[2:]] == ["riser", "riser"]
    assert [row.unit.choice for row in rows[2:]] == ["mm", "mm"]
    assert [row.open_top.box.isChecked() for row in rows[2:]] == [True, False]
    assert [row.file.path for row in rows[2:]] == [
        session.folder / "in-top.step",
        session.folder / "in-necked.step",
    ]
    # The condition of the open surface is missing: the form says so and invents nothing.
    assert session.form.open_metal.kind.choice is None
    assert "Missing. A run with an open top" in session.form.open_metal.kind.note
    assert session.panel.save()
    assert "in-top.step" in session.inputs.read_text("utf-8")


def test_an_stl_casting_says_what_was_not_checked(session: _Session) -> None:
    session.open()
    session.show_list(_riser("top", 0.015, sleeve="sleeve_a"))
    session.take()
    note = session.form.risers_note.text()
    assert session.form.risers_note.isVisible()
    assert "Not checked: whether a riser meets the casting along a face" in note
    assert "Not taken: the sleeves of the risers top" in note
    session.window.set_language("pl")
    session.app.processEvents()
    assert "Nie sprawdzono, czy nadlew styka się z odlewem" in session.form.risers_note.text()
    assert session.form.take_risers_button.text() == "Weź nadlewy z listy"


@pytest.mark.parametrize("suffix", [".step", ".stl"])
def test_a_riser_that_does_not_touch_is_refused_with_its_name(
    make_session: Callable[[str], _Session], suffix: str
) -> None:
    session = make_session(suffix)
    session.open()
    session.show_list(_PLAIN, _riser("floating", 0.045, z_m=_TOP_M + 0.002))
    files = session.files()
    [text] = session.take()
    assert "The riser floating does not touch the casting" in text
    assert "No file was written" in text
    assert session.names() == []
    assert session.files() == files
    assert not session.panel.is_modified


def test_a_list_that_is_empty_or_not_complete_is_refused(session: _Session) -> None:
    session.open()
    assert "There is no riser yet." in session.take()[0]
    session.show_list(_PLAIN)
    session.window.riser_panel.add_button.click()
    [text] = session.take()
    assert "Risers with a missing or wrong value: 2." in text
    assert "every riser is complete" in text
    assert not session.files()


def test_the_next_click_replaces_the_risers_of_the_list_only(session: _Session) -> None:
    session.open(_INPUTS + _HAND)
    session.show_list(_PLAIN, _NECKED)
    assert session.take() == []
    assert session.panel.save()

    session.show_list(_riser("other", 0.045))
    assert session.take() == []
    assert session.names() == ["plate", "old riser", "other"]

    session.show_list(_PLAIN, _riser("other", 0.045), _riser("third", 0.0, d_m=0.008))
    # Both files are there already with this very content, so there is no question.
    assert session.take() == []
    assert session.names() == ["plate", "old riser", "plain", "other", "third"]


def test_a_file_is_replaced_only_after_a_question(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    first = session.files()

    session.show_list(_riser("plain", 0.02))
    [text] = session.take("Cancel")
    assert "in-plain.step" in text
    assert str(session.folder) in text
    assert session.files() == first
    assert not session.panel.is_modified
    assert "not those of the present list" in session.form.risers_note.text()

    session.take("Replace the files")
    assert session.files().keys() == first.keys()
    assert session.files() != first
    # The input file names the same bodies as before, so there is nothing to save.
    assert not session.panel.is_modified
    assert "not those of the present list" not in session.form.risers_note.text()
    assert "not those of the present list" not in session.dialog.message_label.text()


def test_a_file_that_appears_during_the_question_is_asked_about(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN, _NECKED)
    plain, necked = (session.folder / f"in-{name}.step" for name in ("plain", "necked"))
    plain.write_bytes(b"mine")
    session.boxes.meanwhile = lambda: necked.write_bytes(b"mine too")
    first, second = session.take("Replace the files", "Cancel")
    assert "in-necked.step" not in first
    assert "in-necked.step" in second
    assert plain.read_bytes() == b"mine"
    assert session.names() == []


def test_a_failed_write_changes_neither_the_files_nor_the_inputs(session: _Session) -> None:
    session.open(_INPUTS + _HAND)
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    before, names = session.files(), session.names()
    (session.folder / "in-necked.step").mkdir()  # no file can be written there

    session.show_list(_riser("plain", 0.02), _NECKED)
    texts = session.take("Replace the files")

    assert "in-necked.step could not be written" in texts[-1]
    assert "as they were before" in texts[-1]
    (session.folder / "in-necked.step").rmdir()
    assert session.files() == before
    assert session.names() == names
    assert not session.panel.is_modified


def test_after_the_file_was_opened_again_the_app_asks_which_bodies_to_replace(
    session: _Session,
) -> None:
    session.open(_INPUTS + _HAND)
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    assert session.panel.open_file(session.inputs)

    session.show_list(_NECKED)
    assert "not those of the present list" in session.form.risers_note.text()  # known for this file
    [text] = session.take("Cancel")
    assert "it is not certain: plain." in text  # neither the chill nor the riser of the user
    assert session.names() == ["plate", "old riser", "plain"]
    assert not (session.folder / "in-necked.step").exists()

    session.take("Keep them")
    assert session.names() == ["plate", "old riser", "plain", "necked"]
    session.take("Replace them")
    assert session.names() == ["plate", "old riser", "necked"]


def test_a_riser_that_the_user_changed_is_asked_about(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN)
    session.take()
    session.form.bodies.rows[0].open_top.box.setChecked(True)
    [text] = session.take("Replace them")
    assert "changed or read from a file" in text
    assert not session.form.bodies.rows[0].open_top.box.isChecked()
    assert session.names() == ["plain"]


def test_the_model_of_a_body_that_stays_is_not_replaced(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    assert session.panel.open_file(session.inputs)
    session.show_list(_riser("plain", 0.02))
    files = session.files()
    _question, text = session.take("Keep them")
    assert "in-plain.step is the model of the body plain, which stays" in text
    assert session.files() == files
    assert session.names() == ["plain"]


def test_a_link_to_a_project_is_not_followed(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN)
    project = session.folder / "block.mrcast"
    content = project.read_bytes()
    try:
        os.symlink(project, session.folder / "in-plain.step")
    except OSError:
        pytest.skip("no links here")
    [text] = session.take()
    assert "link to a project" in text
    assert project.read_bytes() == content


def test_inputs_without_a_file_are_saved_first(session: _Session) -> None:
    session.open()
    session.dialog.new_inputs()
    session.show_list(_PLAIN)
    [text] = session.take("Cancel")
    assert "have no file yet" in text
    session.boxes.save_to = ""
    session.take("Save the inputs...")  # and Cancel in the dialog for the file
    assert session.names() == []
    assert not session.files()

    folder = session.folder / "variant"
    folder.mkdir()
    session.boxes.save_to = str(folder / "new.toml")
    session.take("Save the inputs...")
    assert session.names() == ["plain"]
    assert (folder / "new-plain.step").exists()
    assert session.panel.path == folder / "new.toml"


def test_another_casting_or_other_inputs_stop_it(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN)
    session.form.take_risers_button.click()
    assert not session.form.take_risers_button.isEnabled()  # the job runs
    assert "Please wait" in session.form.take_risers_button.toolTip()
    session.dialog.new_inputs()
    session.boxes.texts = []
    session.wait()
    assert "does not show the inputs in.toml any more" in session.boxes.texts[0]
    assert session.names() == []
    assert not session.files()

    session.window._solidification.form_model = ("another", 1.0)
    assert "another casting model" in session.take()[0]


def test_a_changed_list_drops_the_estimate_and_marks_the_result(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    session.run()
    dialog = session.dialog
    assert dialog._outcome is not None
    assert "list of risers" not in dialog.message_label.text()

    session.show_list(_riser("plain", 0.02))
    text = dialog.message_label.text()
    assert "The list of risers is not the one of this simulation any more" in text
    assert "The riser bodies of the input file are not those of the present list" in text
    assert "The list of risers was changed after the estimate" in text
    assert not dialog.can_start
    session.show_list(_PLAIN)  # as in the simulation
    assert "list of risers is not the one" not in dialog.message_label.text()

    session.show_list(_riser("plain", 0.02))
    session.take("Replace the files")
    text = dialog.message_label.text()
    assert "The list of risers is not the one of this simulation any more" in text
    assert "not those of the present list" not in text


def test_a_list_that_changes_during_the_estimate_drops_it(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    assert session.dialog.estimate()
    session.show_list(_NECKED)
    helpers.wait_until(session.app, lambda: not session.dialog.is_busy)
    assert not session.dialog.can_start
    assert "The list of risers was changed after the estimate" in (
        session.dialog.message_label.text()
    )
    session.estimate()  # the bodies of the earlier list can be simulated, and the window says so
    assert session.dialog.can_start
    assert "not those of the present list" in session.dialog.message_label.text()


def test_new_models_of_a_list_that_was_not_known_do_not_go_unnoticed(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    session.window._solidification.riser_lists.clear()  # as after a new start of the program
    session.run()
    session.show_list(_riser("plain", 0.02))
    dialog = session.dialog
    assert dialog.can_start
    session.take("Replace the files")
    assert not dialog.can_start
    text = dialog.message_label.text()
    assert "The model file of a body was changed after this simulation" in text
    assert "The model file of a body was changed after the estimate" in text


def test_a_model_changed_by_another_program_stops_the_run(session: _Session) -> None:
    from mrfoundry.app.solidification_job import InputsChangedError

    session.open()
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    session.estimate()
    model = session.folder / "in-plain.step"
    model.write_bytes(model.read_bytes() + b"\n")
    session.dialog._results = session.folder / "out.h5"
    assert session.dialog.start()
    helpers.wait_until(session.app, lambda: not session.dialog.is_busy)
    assert isinstance(session.dialog._error, InputsChangedError)
    assert not session.dialog.can_start


def test_inputs_without_risers_of_the_list_say_nothing_about_it(session: _Session) -> None:
    session.open(_INPUTS + _HAND)
    session.show_list(_PLAIN)
    session.estimate()
    session.show_list(_NECKED)
    assert session.dialog.can_start
    assert "list" not in session.dialog.message_label.text()
    session.take()
    assert session.panel.save()
    session.form.bodies.rows[-1].remove_button.click()
    assert not session.form.risers_note.text()
    assert session.panel.save()
    session.show_list(_PLAIN)
    assert "list" not in session.dialog.message_label.text()


def _take_over_saved_inputs(session: _Session) -> None:
    """The saved inputs have one list, and then the models of another one replace theirs."""
    session.open()
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    session.show_list(_riser("plain", 0.02, d_m=0.02), _riser("other", 0.045))
    session.take("Replace the files")
    assert session.panel.is_modified


@pytest.mark.parametrize("is_known", [True, False])
def test_discarded_bodies_leave_a_note_about_the_new_models(
    session: _Session, monkeypatch: pytest.MonkeyPatch, is_known: bool
) -> None:
    from PySide6.QtWidgets import QMessageBox

    if is_known:
        _take_over_saved_inputs(session)
    else:
        session.open()
        session.show_list(_PLAIN)
        session.take()
        assert session.panel.save()
        session.window._solidification.riser_lists.clear()  # as after a new start of the program
        assert session.panel.open_file(session.inputs)
        assert "does not say of which one" in session.form.risers_note.text()
        session.show_list(_riser("plain", 0.02, d_m=0.02), _riser("other", 0.045))
        session.take("Replace them", "Replace the files")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    assert session.panel.close()

    session.show_list(_PLAIN)  # the list of the saved inputs, but not of the models
    session.estimate()
    assert "not those of the present list" in session.dialog.message_label.text()
    session.dialog.edit_inputs()
    assert "not those of the present list" in session.form.risers_note.text()
    session.take("Replace them", "Replace the files")
    if session.panel.is_modified:
        assert session.panel.save()
    session.estimate()
    assert "not those of the present list" not in session.dialog.message_label.text()


def test_an_input_file_saved_under_another_name_shares_the_models(session: _Session) -> None:
    _take_over_saved_inputs(session)
    assert session.panel.save_file(session.folder / "in2.toml")
    assert "not those of the present list" not in session.dialog.message_label.text()

    session.show_list(_PLAIN)
    session.dialog.set_inputs(session.inputs)
    assert "not those of the present list" in session.dialog.message_label.text()


def test_an_estimate_finds_a_model_of_another_program(session: _Session) -> None:
    session.open()
    session.show_list(_PLAIN)
    session.take()
    assert session.panel.save()
    model = session.folder / "in-plain.step"
    model.write_bytes(model.read_bytes() + b"\n")
    session.estimate()
    assert "not those of the present list" in session.dialog.message_label.text()
    assert "not those of the present list" in session.form.risers_note.text()


def test_a_riser_of_the_list_with_another_name_is_asked_about(session: _Session) -> None:
    session.open(_INPUTS + _HAND)
    session.show_list(_PLAIN)
    session.take()
    session.form.bodies.rows[-1].name.set_value("big riser")
    assert session.panel.save()
    assert session.panel.open_file(session.inputs)
    session.show_list(_NECKED)
    [text] = session.take("Replace them")
    assert "it is not certain: big riser." in text
    assert session.names() == ["plate", "old riser", "necked"]
