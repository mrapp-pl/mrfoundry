"""A window, the form of an input file and answers to its questions, for tests of the bodies that
come from a panel of the main window: the risers of the list, the gating system and the chills.

The casting is an invented block, and every value is FICTITIOUS.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.chill_file import write_chill_file
from mrfoundry.app.chill_record import Chill, Chills
from mrfoundry.app.gating_parts_file import write_gating_parts_file
from mrfoundry.app.riser_file import write_riser_file

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QPushButton

    from mrfoundry.app.gating_part_record import GatingParts
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_dialog import SolidificationDialog
    from mrfoundry.app.solidification_input_form import SolidificationInputForm
    from mrfoundry.app.solidification_input_panel import SolidificationInputPanel
    from mrfoundry.core.risers import RiserSpec

# The test module has put this directory on ``sys.path``.
helpers = importlib.import_module("solidification_dialog_helpers")

BLOCK_M = (0.06, 0.04, 0.04)
INPUTS: str = "\n".join(  # without the comment, about whose loss the form would ask
    line.replace("spacing_m = 0.005", "spacing_m = 0.002")
    for line in helpers.fake.INPUTS.splitlines()
    if not line.startswith("#")
)
HAND = """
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


class Boxes:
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


class Session:
    """A window with a project, the window of the simulation and the form of an input file."""

    def __init__(self, app: QApplication, folder: Path, boxes: Boxes) -> None:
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
        size_mm = [1000 * size for size in BLOCK_M]
        if suffix == ".stl":
            trimesh.creation.box(bounds=[(0, 0, 0), size_mm]).export(block)
        else:
            from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

            from mrfoundry.cad import write_step

            write_step(BRepPrimAPI_MakeBox(*BLOCK_M).Solid(), block)
        trimesh.creation.box(bounds=[(60, 5, 5), (66, 35, 35)]).export(self.folder / "chill.stl")
        trimesh.creation.box(bounds=[(27, 17, 40), (33, 23, 46)]).export(self.folder / "hand.stl")
        project = self.folder / "block.mrcast"
        unit = ("--unit", "mm") if suffix == ".stl" else ()
        alloy = ("--alloy", helpers.fake.ALLOY, "--profile", self.folder / "profile")
        for args in (("import", block, "-o", project, *unit), ("set-alloy", project, *alloy)):
            assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK
        self.inputs.write_text(INPUTS, "utf-8")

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

    def show_parts(self, parts: GatingParts) -> None:
        """Show ``parts`` in the panel "Gating system", as the user does with a file."""
        file = self.folder / "parts.json"
        write_gating_parts_file(file, parts)
        panel = self.window.gating_parts_panel
        assert panel.open_file(file)
        assert panel.is_complete

    def show_chills(self, *chills: Chill) -> None:
        """Show ``chills`` in the panel "Chills", as the user does with a file."""
        file = self.folder / "chills.json"
        write_chill_file(file, Chills(chills=chills))
        assert self.window.chill_panel.open_file(file)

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
        """Take the risers; press the buttons ``press`` of the questions, and return the texts."""
        return self.press_and_answer(self.form.take_risers_button, *press)

    def take_gating(self, *press: str) -> list[str]:
        """The same for the parts of the gating system."""
        return self.press_and_answer(self.form.take_gating_button, *press)

    def take_chills(self, *press: str) -> list[str]:
        """The same for the chills."""
        return self.press_and_answer(self.form.take_chills_button, *press)

    def press_and_answer(self, button: QPushButton, *press: str) -> list[str]:
        self.boxes.press, self.boxes.texts = list(press), []
        assert button.isEnabled()
        button.click()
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
def boxes(monkeypatch: pytest.MonkeyPatch) -> Boxes:
    return Boxes(monkeypatch)


@pytest.fixture
def make_session(
    qapp: QApplication,
    tmp_path: Path,
    boxes: Boxes,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[Callable[[str], Session]]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window
    from mrfoundry.app.profile_setting import save_profile_dir

    made: list[Session] = []

    def make(suffix: str) -> Session:
        session = Session(qapp, tmp_path / "work", boxes)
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
        session.window.gating_parts_panel.clear()
        session.window.chill_panel.clear()
        form = session.window._solidification.form
        if form is not None:
            form._show(form._saved_content)  # nothing is unsaved
        dispose_window(qapp, session.window)
