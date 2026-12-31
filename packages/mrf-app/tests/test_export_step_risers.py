"""File > Export STEP with the risers of the panel Risers (needs Qt and OCP).

The casting is an invented block and every size a test value, not an engineering value.
"""

import math
import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final

import pytest
import trimesh
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from mrfoundry.app.cli import main
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.cad import (
    STEP_VERIFY_RTOL,
    is_valid,
    make_t0_solid,
    read_step,
    shape_signature,
    write_step,
)
from mrfoundry.cad.risers import CylinderRiserGeometry, riser_solids
from mrfoundry.geometry.t0 import cube

pytestmark = pytest.mark.gui

_JOB_TIMEOUT_S = 60.0
_POLL_INTERVAL_S = 0.001
# A cube centered at the origin; the risers stand on its top face.
_EDGE_M = 0.2
_CASTING_M3 = _EDGE_M**3
_BODY_D_MM, _BODY_H_MM = 40, 60
_RISER_M3 = math.pi / 4 * (_BODY_D_MM / 1000) ** 2 * (_BODY_H_MM / 1000)
_LEFT: Final = ("-50", "0", "100")
_RIGHT: Final = ("50", "0", "100")
_OLD: Final = b"an earlier file"


class _Session:
    """One window whose dialogs answer with what the test put in, and keep what they said."""

    def __init__(self, app: QApplication, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.folder = folder
        self.output = folder / "out.step"
        self.answer = "With risers"
        self.boxes: list[tuple[str, str]] = []
        self.buttons: list[list[str]] = []
        self.details: list[str] = []
        self.suggested: list[str] = []
        self.save_to: str | None = None
        self._clicked: Any = None
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self._exec(box))
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda _box: self._clicked)
        monkeypatch.setattr(QMessageBox, "warning", self._warning)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", self._save_name)
        settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        self.window: MainWindow = create_main_window(app, settings, language="en", view_3d=False)

    def _exec(self, box: QMessageBox) -> None:
        self.boxes.append((box.windowTitle(), box.text()))
        texts = {button.text().replace("&", ""): button for button in box.buttons()}
        self.buttons.append(list(texts))
        self.details.append(box.detailedText())
        self._clicked = texts.get(self.answer)

    def _warning(self, _parent: Any, title: str, text: str, *_buttons: Any) -> None:
        self.boxes.append((title, text))

    def _save_name(self, _parent: Any, _title: str, start: str, _filters: str) -> tuple[str, str]:
        self.suggested.append(Path(start).name)
        return (str(self.output) if self.save_to is None else self.save_to), ""

    def open_block(self, suffix: str = ".step") -> Path:
        model = self.folder / f"block{suffix}"
        if suffix == ".step":
            write_step(make_t0_solid(cube(_EDGE_M)), model)
        else:
            edge_mm = _EDGE_M * 1000
            trimesh.creation.box(extents=[edge_mm] * 3).export(model, file_type="stl")
        project = self.folder / "block.mrcast"
        unit = None if suffix == ".step" else "mm"
        assert self.window.create_project(model, unit, project)
        self.finish_job()
        return project

    def add_riser(self, base_mm: tuple[str, str, str]) -> None:
        panel = self.window.riser_panel
        panel.add_button.click()
        form = panel.forms[-1]
        form.kind.set_choice("open")
        for entry, text in zip(
            (form.body_d, form.body_h, *form.base, *form.axis),
            (str(_BODY_D_MM), str(_BODY_H_MM), *base_mm, "0", "0", "1"),
            strict=True,
        ):
            entry.edit.setText(text)
        assert panel.is_complete

    def finish_job(self) -> None:
        deadline = time.monotonic() + _JOB_TIMEOUT_S
        while self.window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            self.app.processEvents()
            time.sleep(_POLL_INTERVAL_S)

    def export(self) -> None:
        """Export through the menu entry and wait for the end of the job."""
        assert self.window.export_step_action.isEnabled()
        self.window.export_step_action.trigger()
        self.finish_job()

    def status(self) -> str:
        return self.window.statusBar().currentMessage()


@pytest.fixture
def session(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[_Session]:
    started = _Session(qapp, tmp_path, monkeypatch)
    yield started
    try:
        started.window.riser_panel.clear()
        dispose_window(qapp, started.window)
    finally:
        started.window._switcher.set_language("en")


def test_the_casting_with_two_risers_is_one_solid_as_from_mrf_risers(session: _Session) -> None:
    project = session.open_block()
    session.add_riser(_LEFT)
    session.add_riser(_RIGHT)
    assert session.window.riser_panel.is_modified, "the list is in no file"
    before = project.read_bytes()

    session.export()

    assert len(session.boxes) == 1
    assert "Risers: 2." in session.boxes[0][1]
    assert session.suggested == ["block-with-risers.step"]
    shape = read_step(session.output)
    written = shape_signature(shape)
    assert is_valid(shape)
    assert written.solids == 1
    assert written.volume_m3 == pytest.approx(_CASTING_M3 + 2 * _RISER_M3, rel=STEP_VERIFY_RTOL)
    assert session.status() == "STEP file written: out.step (risers: 2, fused with the casting)"
    assert project.read_bytes() == before, "nothing is stored in the project"

    saved = session.folder / "risers.json"
    from_cli = session.folder / "cli.step"
    assert session.window.riser_panel.save_file(saved)
    assert main(["risers", str(project), str(saved), "-o", str(from_cli)]) == 0
    assert shape_signature(read_step(from_cli)) == written


def test_an_stl_project_gives_the_risers_alone_and_says_why(session: _Session) -> None:
    project = session.open_block(".stl")
    assert not session.window.export_step_action.isEnabled()
    session.add_riser(_LEFT)
    session.add_riser(_RIGHT)
    session.answer = "Export the risers alone"

    session.export()

    assert "not a STEP file" in session.boxes[0][1]
    assert session.buttons == [["Export the risers alone", "Cancel"]]
    assert session.suggested == ["block-risers.step"]
    shape = read_step(session.output)
    written = shape_signature(shape)
    assert is_valid(shape)
    assert written.solids == 2
    assert written.volume_m3 == pytest.approx(2 * _RISER_M3, rel=STEP_VERIFY_RTOL)
    assert session.status() == "STEP file written: out.step (risers: 2, without the casting)"

    saved = session.folder / "risers.json"
    from_cli = session.folder / "cli.step"
    assert session.window.riser_panel.save_file(saved)
    arguments = ["risers", str(project), str(saved), "--risers-only", "-o", str(from_cli)]
    assert main(arguments) == 0
    assert shape_signature(read_step(from_cli)) == written

    session.window.riser_panel.clear()
    assert not session.window.export_step_action.isEnabled()
    assert not session.window.export_step_dialog()


def test_the_casting_can_be_exported_without_the_risers(session: _Session) -> None:
    session.open_block()
    session.add_riser(_LEFT)
    session.window.riser_panel.add_button.click()  # not complete: no matter without the risers
    session.answer = "Without risers"

    session.export()

    assert session.suggested == ["block-export.step"]
    written = shape_signature(read_step(session.output))
    assert written.volume_m3 == pytest.approx(_CASTING_M3, rel=STEP_VERIFY_RTOL)
    assert session.status() == "STEP file written: out.step"


@pytest.mark.parametrize("stored", [1, 2])
def test_risers_stored_in_an_stl_project_are_not_the_casting(
    session: _Session, stored: int
) -> None:
    """``mrf risers --risers-only`` stores solids in ``cad/``: risers are not fused with them."""
    project = session.open_block(".stl")
    for base in (_LEFT, _RIGHT)[:stored]:
        session.add_riser(base)
    saved = session.folder / "risers.json"
    assert session.window.riser_panel.save_file(saved)
    assert main(["risers", str(project), str(saved), "--risers-only"]) == 0
    assert session.window.open_project(project)
    session.finish_job()
    assert session.window.has_step_solid
    session.add_riser(_LEFT)
    session.answer = "Export the risers alone"

    session.export()

    assert "Export the stored solid" in session.buttons[-1]
    assert session.suggested == ["block-risers.step"]
    written = shape_signature(read_step(session.output))
    assert written.solids == 1
    assert written.volume_m3 == pytest.approx(_RISER_M3, rel=STEP_VERIFY_RTOL)
    assert session.status() == "STEP file written: out.step (risers: 1, without the casting)"


def test_the_casting_is_found_among_several_stored_solids(session: _Session) -> None:
    project = session.open_block()
    session.add_riser(_LEFT)
    saved = session.folder / "risers.json"
    assert session.window.riser_panel.save_file(saved)
    assert main(["risers", str(project), str(saved)]) == 0
    assert session.window.open_project(project)
    session.finish_job()
    session.add_riser(_RIGHT)

    session.export()

    written = shape_signature(read_step(session.output))
    assert written.solids == 1
    assert written.volume_m3 == pytest.approx(_CASTING_M3 + _RISER_M3, rel=STEP_VERIFY_RTOL)
    assert session.status() == "STEP file written: out.step (risers: 1, fused with the casting)"


def test_a_riser_that_cannot_be_built_is_named(session: _Session) -> None:
    session.open_block()
    session.add_riser(_LEFT)
    form = session.window.riser_panel.forms[0]
    form.body_d.edit.setText("0.00001")
    assert session.window.riser_panel.is_complete
    session.export()
    assert "The riser riser_1 could not be built" in session.boxes[-1][1]
    assert not session.output.exists()


def test_a_casting_of_two_bodies_is_named_as_the_reason(session: _Session) -> None:
    model = session.folder / "block.step"
    far = CylinderRiserGeometry(0.1, 0.1, 0.1, 0.0, (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    near = CylinderRiserGeometry(0.1, 0.1, 0.1, 0.0, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    write_step(riser_solids([near, far]), model)
    assert session.window.create_project(model, None, session.folder / "block.mrcast")
    session.finish_job()
    session.add_riser(_LEFT)
    session.export()
    assert "The casting has several separate solids" in session.boxes[-1][1]
    assert not session.output.exists()


def test_an_empty_list_asks_nothing(session: _Session) -> None:
    session.open_block()
    session.export()
    assert session.boxes == []
    assert session.status() == "STEP file written: out.step"


@pytest.mark.parametrize("suffix", [".step", ".stl"])
def test_a_list_that_is_not_complete_is_refused_with_the_number_of_the_riser(
    session: _Session, suffix: str
) -> None:
    session.open_block(suffix)
    session.add_riser(_LEFT)
    session.window.riser_panel.add_button.click()
    session.answer = "With risers" if suffix == ".step" else "Export the risers alone"

    session.export()

    title, text = session.boxes[-1]
    assert title == "Cannot export STEP"
    assert "Risers with a missing or wrong value: 2." in text
    assert session.suggested == []
    assert not session.output.exists()


@pytest.mark.parametrize(
    ("bases", "said"),
    [
        ([_LEFT, ("50", "0", "101")], "The riser riser_2 does not touch the casting"),
        ([_LEFT, ("-40", "0", "100")], "The risers riser_1 and riser_2 overlap."),
    ],
)
def test_risers_that_cannot_be_fused_are_named_and_no_file_is_written(
    session: _Session, bases: list[tuple[str, str, str]], said: str
) -> None:
    session.open_block()
    for base in bases:
        session.add_riser(base)
    session.output.write_bytes(_OLD)

    session.export()

    title, text = session.boxes[-1]
    assert title == "Cannot export STEP"
    assert said in text
    assert "riser_2" in session.details[-1]
    assert session.output.read_bytes() == _OLD


def test_risers_that_overlap_are_refused_without_a_casting_too(session: _Session) -> None:
    session.open_block(".stl")
    session.add_riser(_LEFT)
    session.add_riser(_LEFT)
    session.answer = "Export the risers alone"
    session.export()
    assert "The risers riser_1 and riser_2 overlap." in session.boxes[-1][1]
    assert not session.output.exists()


@pytest.mark.parametrize("canceled", ["question", "file dialog"])
def test_cancel_leaves_an_existing_file_as_it_was(session: _Session, canceled: str) -> None:
    session.open_block()
    session.add_riser(_LEFT)
    session.output.write_bytes(_OLD)
    if canceled == "question":
        session.answer = "Cancel"
    else:
        session.save_to = ""

    session.export()

    assert len(session.suggested) == (canceled == "file dialog")
    assert session.output.read_bytes() == _OLD


@pytest.mark.parametrize(
    "error", [OSError(28, "No space left on device"), PermissionError(13, "The file is in use")]
)
def test_a_full_disk_or_a_locked_file_leaves_an_existing_file_as_it_was(
    session: _Session, monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    session.open_block()
    session.add_riser(_LEFT)
    session.output.write_bytes(_OLD)
    tried: list[Path] = []

    def replace(_source: Any, target: Any) -> None:
        tried.append(Path(target))
        raise error

    monkeypatch.setattr(os, "replace", replace)
    session.export()
    monkeypatch.undo()

    assert session.suggested == ["block-with-risers.step"]
    assert tried == [session.output]
    assert session.boxes[-1][0] == "Cannot export STEP"
    assert session.output.read_bytes() == _OLD
    assert not list(session.folder.glob(".*.tmp"))


def test_the_list_at_the_click_is_exported(session: _Session) -> None:
    """The panel stays editable while the job runs; the file gets the risers of the click."""
    session.open_block()
    session.add_riser(_LEFT)
    session.window.export_step_action.trigger()
    assert session.window.is_busy
    session.add_riser(_RIGHT)
    assert not session.window.export_step_action.isEnabled(), "a job still runs"
    session.finish_job()

    written = shape_signature(read_step(session.output))
    assert written.volume_m3 == pytest.approx(_CASTING_M3 + _RISER_M3, rel=STEP_VERIFY_RTOL)
    assert "risers: 1," in session.status()


def test_polish_texts(session: _Session) -> None:
    session.open_block()
    session.window._switcher.set_language("pl")
    session.add_riser(_LEFT)
    session.answer = "Z nadlewami"
    session.export()
    assert {"Z nadlewami", "Bez nadlewów"} < set(session.buttons[0])
    assert session.status() == "Zapisano plik STEP: out.step (nadlewy: 1, połączone z odlewem)"
