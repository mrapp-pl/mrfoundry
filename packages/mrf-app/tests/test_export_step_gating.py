"""File > Export STEP with the parts of the panel Gating system (needs Qt and OCP).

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
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLabel, QMessageBox

from mrfoundry.app import step_export
from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingParts,
    IngatePart,
    PartKind,
    RunnerPart,
    SpruePart,
)
from mrfoundry.app.gating_parts_file import write_gating_parts_file
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.step_contents_dialog import StepContentsDialog
from mrfoundry.cad import (
    STEP_VERIFY_RTOL,
    gating_solids,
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
_OLD: Final = b"an earlier file"
_UP: Final = (0.0, 0.0, 1.0)
# A cube centered at the origin. The runner lies beside its face y = -0.1, and the ingates go in.
_EDGE_M = 0.2
_CASTING_M3 = _EDGE_M**3
_BODY_D_MM, _BODY_H_MM = 40, 60
_RISER_M3 = math.pi / 4 * (_BODY_D_MM / 1000) ** 2 * (_BODY_H_MM / 1000)


def _ingate(x_m: float, casting_y_m: float = -0.1) -> IngatePart:
    return IngatePart(
        runner_point_m=(x_m, -0.135, 0.0),
        casting_point_m=(x_m, casting_y_m, 0.0),
        runner_overlap_m=0.005,
        casting_overlap_m=0.002,
        up=_UP,
        width_m=0.03,
        height_m=0.01,
        draft_angle_rad=0.0,
    )


_SPRUE = SpruePart(
    top_d_m=0.04, bottom_d_m=0.03, height_m=0.12, bottom_m=(-0.08, -0.15, 0.015), axis=_UP
)
_RUNNER = RunnerPart(
    points_m=((-0.1, -0.15, 0.0), (0.1, -0.15, 0.0)),
    up=_UP,
    width_m=0.03,
    height_m=0.02,
    draft_angle_rad=0.0,
)
_FILTER = FilterPart(
    face_width_m=0.04,
    face_height_m=0.03,
    thickness_m=0.015,
    center_m=(-0.055, -0.15, 0.01),
    direction=(1.0, 0.0, 0.0),
    up=_UP,
)
_PARTS = GatingParts(
    sprue=_SPRUE, runner=_RUNNER, ingates=(_ingate(0.0), _ingate(0.06)), filter=_FILTER
)
_FAR_SPRUE = _SPRUE.model_copy(update={"bottom_m": (-0.08, -0.15, 0.05)})
"""It stands 30 mm above the runner."""
_SPRUE_M3 = math.pi * 0.12 / 3 * (0.02**2 + 0.02 * 0.015 + 0.015**2)
_INGATE_M3 = 0.03 * 0.01 * (0.005 + 0.035 + 0.002)
_PARTS_M3 = _SPRUE_M3 + 0.03 * 0.02 * 0.2 + 2 * _INGATE_M3 + 0.04 * 0.03 * 0.015


class _Session:
    """One window whose dialogs answer with what the test put in, and keep what they said."""

    def __init__(self, app: QApplication, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.folder = folder
        self.output = folder / "out.step"
        self.with_risers = True
        self.with_gating = True
        self.accept = True
        self.save_to: str | None = None
        self.asked: list[str] = []
        """The texts of the dialog that asks what the file holds, once for each dialog."""
        self.can_export: list[bool] = []
        self.boxes: list[tuple[str, str]] = []
        self.details: list[str] = []
        self.suggested: list[str] = []
        monkeypatch.setattr(StepContentsDialog, "exec", lambda dialog: self._choose(dialog))
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self._exec(box))
        monkeypatch.setattr(QMessageBox, "warning", self._warning)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", self._save_name)
        settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        self.window: MainWindow = create_main_window(app, settings, language="en", view_3d=False)

    def _choose(self, dialog: StepContentsDialog) -> QDialog.DialogCode:
        shown = [box for box in (dialog.risers_box, dialog.gating_box) if not box.isHidden()]
        assert all(box.isChecked() for box in shown), "everything there is is offered as chosen"
        labels = [label.text() for label in dialog.findChildren(QLabel)]
        self.asked.append("\n".join([*(box.text() for box in shown), *labels]))
        if not dialog.risers_box.isHidden():
            dialog.risers_box.setChecked(self.with_risers)
        dialog.gating_box.setChecked(self.with_gating)
        self.can_export.append(dialog.export_button.isEnabled())
        return QDialog.DialogCode.Accepted if self.accept else QDialog.DialogCode.Rejected

    def _exec(self, box: QMessageBox) -> None:
        self.boxes.append((box.windowTitle(), box.text()))
        self.details.append(box.detailedText())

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
            trimesh.creation.box(extents=[_EDGE_M * 1000] * 3).export(model, file_type="stl")
        return self.open_model(model)

    def open_model(self, model: Path) -> Path:
        project = self.folder / "block.mrcast"
        unit = None if model.suffix == ".step" else "mm"
        assert self.window.create_project(model, unit, project)
        self.finish_job()
        return project

    def show_parts(self, parts: GatingParts = _PARTS) -> None:
        path = self.folder / "parts.json"
        write_gating_parts_file(path, parts)
        self.window.gating_parts_panel.clear()
        assert self.window.gating_parts_panel.open_file(path)

    def add_riser(self, base_mm: tuple[str, str, str] = ("0", "0", "100")) -> None:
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

    def check_file(self, solids: int, volume_m3: float) -> None:
        shape = read_step(self.output)
        written = shape_signature(shape)
        assert is_valid(shape)
        assert written.solids == solids
        assert written.volume_m3 == pytest.approx(volume_m3, rel=STEP_VERIFY_RTOL)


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
        started.window.gating_parts_panel.clear()
        dispose_window(qapp, started.window)
    finally:
        started.window._switcher.set_language("en")


def test_the_casting_and_every_part_are_separate_solids(session: _Session) -> None:
    project = session.open_block()
    session.show_parts()
    session.window.gating_parts_panel.forms[0].fields["height_m"][0].edit.setText("120.0")
    before = project.read_bytes()

    session.export()

    assert "The file will hold the casting." in session.asked[0]
    assert "Risers" not in session.asked[0], "the list has none"
    assert "Parts: 5." in session.asked[0]
    assert session.suggested == ["block-with-gating.step"]
    session.check_file(6, _CASTING_M3 + _PARTS_M3)
    expected = "STEP file written: out.step (parts of the gating system: 5, separate solids)"
    assert session.status() == expected
    title, text = session.boxes[-1]
    assert title == "Export STEP"
    assert "out.step holds the casting and the gating system (parts: 5)." in text
    assert "is a separate solid, not fused with anything" in text
    assert "nothing is cut out of the runner" in text
    assert "It was not checked" not in text
    assert "Not all parts are connected" not in text
    assert project.read_bytes() == before, "nothing is stored in the project"


def test_the_risers_are_fused_with_the_casting_and_the_parts_are_not(session: _Session) -> None:
    session.open_block()
    session.add_riser()
    session.show_parts()

    session.export()

    assert "Risers, fused with the casting into one solid" in session.asked[0]
    assert session.suggested == ["block-with-risers-and-gating.step"]
    session.check_file(6, _CASTING_M3 + _RISER_M3 + _PARTS_M3)
    assert "holds the casting fused with the risers (risers: 1)" in session.boxes[-1][1]


@pytest.mark.parametrize("risers", [False, True])
def test_an_stl_project_gives_the_added_parts_alone_and_says_why(
    session: _Session, risers: bool
) -> None:
    session.open_block(".stl")
    assert not session.window.export_step_action.isEnabled()
    if risers:
        session.add_riser()
    session.show_parts()

    session.export()

    assert "not a STEP file" in session.asked[0]
    assert "cannot be checked without the solid of the casting" in session.asked[0]
    ending = "-risers-and-gating" if risers else "-gating"
    assert session.suggested == [f"block{ending}.step"]
    session.check_file(5 + risers, _PARTS_M3 + risers * _RISER_M3)
    assert "without the casting." in session.boxes[-1][1]
    assert "It was not checked whether the gating system touches" in session.boxes[-1][1]

    session.window.riser_panel.clear()
    session.window.gating_parts_panel.clear()
    assert not session.window.export_step_action.isEnabled()
    assert not session.window.export_step_dialog()


def test_each_choice_of_the_dialog(session: _Session) -> None:
    session.open_block()
    session.add_riser()
    session.show_parts()

    session.with_risers = False
    session.export()
    session.check_file(6, _CASTING_M3 + _PARTS_M3)

    session.with_risers, session.with_gating = True, False
    session.export()
    session.check_file(1, _CASTING_M3 + _RISER_M3)
    assert "risers: 1, fused with the casting" in session.status()

    session.with_risers = False
    session.export()
    session.check_file(1, _CASTING_M3)
    assert session.status() == "STEP file written: out.step"

    names = ["block-with-gating.step", "block-with-risers.step", "block-export.step"]
    assert session.suggested == names
    assert session.can_export == [True] * 3


def test_nothing_chosen_cannot_be_exported_without_a_stored_solid(session: _Session) -> None:
    session.open_block(".stl")
    session.show_parts()
    session.with_gating = session.accept = False
    session.export()
    assert session.can_export == [False]


def test_a_part_that_is_not_complete_is_named_and_nothing_is_written(session: _Session) -> None:
    session.open_block()
    session.show_parts()
    form = session.window.gating_parts_panel.forms_of(PartKind.INGATE)[1]
    form.fields["width_m"][0].edit.setText("")

    session.export()

    title, text = session.boxes[-1]
    assert title == "Cannot export STEP"
    assert "missing or wrong value: Ingate 2." in text
    assert "only when every part is complete" in text
    assert session.suggested == []

    session.with_gating = False  # no matter without the gating system
    session.export()
    session.check_file(1, _CASTING_M3)


def test_a_riser_that_is_not_complete_is_refused_too(session: _Session) -> None:
    session.open_block()
    session.show_parts()
    session.window.riser_panel.add_button.click()
    session.export()
    assert "The risers are exported only when every riser is complete." in session.boxes[-1][1]
    assert session.suggested == []


_APART: Final = [
    pytest.param(
        ".step",
        _PARTS.model_copy(update={"sprue": _FAR_SPRUE}),
        ["or at a point: Sprue."],
        id="sprue",
    ),
    pytest.param(
        ".stl",
        _PARTS.model_copy(update={"sprue": _FAR_SPRUE}),
        ["or at a point: Sprue.", "Whether they touch the casting or a riser could not be checked"],
        id="sprue, STL",
    ),
    pytest.param(
        ".step",
        _PARTS.model_copy(update={"ingates": (_ingate(0.0, -0.11), _ingate(0.06, -0.11))}),
        ["No part of the gating system touches the casting."],
        id="casting",
    ),
    pytest.param(
        ".step",
        GatingParts(sprue=_SPRUE, ingates=(_ingate(0.0, -0.11),)),
        ["or at a point: Sprue, Ingate 1.", "No part of the gating system touches the casting."],
        id="all",
    ),
]


@pytest.mark.parametrize(("suffix", "parts", "said"), _APART)
def test_a_part_without_contact_is_named_and_no_file_is_written(
    session: _Session, suffix: str, parts: GatingParts, said: list[str]
) -> None:
    session.open_block(suffix)
    session.show_parts(parts)
    session.output.write_bytes(_OLD)

    session.export()

    title, text = session.boxes[-1]
    assert title == "Cannot export STEP"
    assert all(sentence in text for sentence in said)
    assert ("touch nothing else" in text) == (suffix == ".step" and "Sprue" in text)
    assert ("touches the casting" in text) == any("touches the casting" in s for s in said)
    assert "no contact with any other part" in session.details[-1]
    assert session.output.read_bytes() == _OLD


@pytest.mark.parametrize(
    ("suffix", "solids"),
    [(".step", 5), (".stl", 4)],
)
def test_groups_with_a_gap_between_them_are_written_and_named(
    session: _Session, suffix: str, solids: int
) -> None:
    """The sprue stands on the runner, and 30 mm away the ingates touch the casting."""
    session.open_block(suffix)
    ingates = tuple(
        _ingate(x_m).model_copy(update={"runner_point_m": (x_m, -0.12, 0.0)}) for x_m in (0.0, 0.02)
    )
    runner = _RUNNER.model_copy(update={"points_m": ((-0.1, -0.165, 0.0), (0.1, -0.165, 0.0))})
    session.show_parts(GatingParts(sprue=_SPRUE, runner=runner, ingates=ingates))

    session.export()

    text = session.boxes[-1][1]
    casting = "casting, " if suffix == ".step" else ""
    first, second = "(Sprue, Runner)", f"({casting}Ingate 1, Ingate 2)"
    groups = f"{second}; {first}" if casting else f"{first}; {second}"
    assert "Not all parts are connected." in text
    assert groups in text
    assert shape_signature(read_step(session.output)).solids == solids


def test_an_ingate_into_a_riser_touches_the_casting(session: _Session) -> None:
    """The riser stands beside the runner, so the casting is reached only through it."""
    session.open_block()
    session.add_riser(("0", "0", "100"))
    ingate = IngatePart(
        runner_point_m=(0.0, -0.135, 0.13),
        casting_point_m=(0.0, -0.02, 0.13),
        runner_overlap_m=0.005,
        casting_overlap_m=0.01,
        up=_UP,
        width_m=0.03,
        height_m=0.01,
        draft_angle_rad=0.0,
    )
    points = ((-0.1, -0.15, 0.13), (0.1, -0.15, 0.13))
    runner = _RUNNER.model_copy(update={"points_m": points})
    session.show_parts(GatingParts(runner=runner, ingates=(ingate,)))

    session.export()
    assert shape_signature(read_step(session.output)).solids == 3

    session.with_risers = False
    session.export()
    assert "No part of the gating system touches the casting." in session.boxes[-1][1]


@pytest.mark.parametrize("error", [ValueError("no"), RuntimeError("no")])
def test_a_part_that_cannot_be_built_is_named(
    session: _Session, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    session.open_block()
    session.show_parts()

    def fail(parts: Any) -> Any:
        if "ingate_2" in parts:
            raise type(error)(f"ingate_2: {error}")
        return gating_solids(parts)

    monkeypatch.setattr(step_export, "gating_solids", fail)
    session.export()
    assert "could not be built or checked: Ingate 2." in session.boxes[-1][1]
    assert not session.output.exists()


def test_a_contact_that_occt_cannot_check_names_both_parts(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.open_block()
    session.show_parts()

    def fail(_first: Any, _second: Any, what: str) -> bool:
        if what == "runner and ingate_1":
            raise RuntimeError(f"OCCT boolean intersection failed for {what}")
        return True

    monkeypatch.setattr("mrfoundry.cad.gating_parts._meet", fail)
    session.export()
    assert "could not be built or checked: Runner, Ingate 1." in session.boxes[-1][1]
    assert not session.output.exists()


def test_a_casting_of_two_bodies_is_named_as_the_reason(session: _Session) -> None:
    model = session.folder / "bodies.step"
    far = CylinderRiserGeometry(0.1, 0.1, 0.1, 0.0, (1.0, 0.0, 0.0), _UP)
    near = CylinderRiserGeometry(0.1, 0.1, 0.1, 0.0, (0.0, 0.0, 0.0), _UP)
    write_step(riser_solids([near, far]), model)
    session.open_model(model)
    session.show_parts()
    session.export()
    assert "The casting has several separate solids" in session.boxes[-1][1]
    assert not session.output.exists()


@pytest.mark.parametrize("canceled", ["question", "file dialog"])
def test_cancel_leaves_an_existing_file_as_it_was(session: _Session, canceled: str) -> None:
    session.open_block()
    session.show_parts()
    session.output.write_bytes(_OLD)
    if canceled == "question":
        session.accept = False
    else:
        session.save_to = ""

    session.export()

    assert len(session.suggested) == (canceled == "file dialog")
    assert session.boxes == []
    assert session.output.read_bytes() == _OLD


@pytest.mark.parametrize(
    "error", [OSError(28, "No space left on device"), PermissionError(13, "The file is in use")]
)
def test_a_full_disk_or_a_locked_file_leaves_an_existing_file_as_it_was(
    session: _Session, monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    session.open_block()
    session.show_parts()
    session.output.write_bytes(_OLD)
    tried: list[Path] = []

    def replace(_source: Any, target: Any) -> None:
        tried.append(Path(target))
        raise error

    monkeypatch.setattr(os, "replace", replace)
    session.export()
    monkeypatch.undo()

    assert tried == [session.output]
    assert [title for title, _text in session.boxes] == ["Cannot export STEP"]
    assert session.output.read_bytes() == _OLD
    assert not list(session.folder.glob(".*.tmp"))


def test_the_parts_at_the_click_are_exported(session: _Session) -> None:
    """The panel stays editable while the job runs; the file gets the parts of the click."""
    session.open_block()
    session.show_parts()
    session.window.export_step_action.trigger()
    assert session.window.is_busy
    session.window.gating_parts_panel.delete_part(0)
    assert not session.window.export_step_action.isEnabled(), "a job still runs"
    session.finish_job()
    session.check_file(6, _CASTING_M3 + _PARTS_M3)


def test_polish_texts(session: _Session) -> None:
    session.open_block()
    session.window._switcher.set_language("pl")
    session.show_parts()
    session.export()
    assert "Układ wlewowy, każdy element jako osobna bryła" in session.asked[0]
    assert "z belki wlewowej nic wokół niego nie wycięto" in session.boxes[-1][1]
    session.show_parts(_PARTS.model_copy(update={"sprue": _FAR_SPRUE}))
    session.export()
    assert "w punkcie: Wlew główny." in session.boxes[-1][1]
