"""The chills of the panel as bodies of a simulation: the main window, the form and the run.

What the chills share with the risers of the list is tested in more detail in
``test_main_window_riser_bodies.py``. The casting and the chills are invented, and every value is
FICTITIOUS.
"""

from __future__ import annotations

import importlib
import math
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app.chill_record import BlockChill, CylinderChill
from mrfoundry.app.gating_part_record import GatingParts, IngatePart
from mrfoundry.core.risers import RiserDimensions, RiserPlacement, RiserSpec
from mrfoundry.solid import load_solidification_result
from mrfoundry.workflow import BodyRole

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
bodies = importlib.import_module("taken_bodies_helpers")

_MATERIAL = helpers.fake.CHILL
_TOP_M = bodies.BLOCK_M[2]
_UP = (0.0, 0.0, 1.0)


def _plate(name: str = "top plate", *, x_m: float = 0.03, z_m: float = _TOP_M) -> BlockChill:
    return BlockChill(
        name=name,
        material_id=_MATERIAL,
        contact_m=(x_m, 0.02, z_m),
        out=_UP,
        length_m=0.02,
        width_m=0.016,
        thickness_m=0.01,
        turn_rad=0.0,
    )


_PLATE = _plate()
_BAR = CylinderChill(
    name="bar",
    material_id=_MATERIAL,
    contact_m=(0.0, 0.02, 0.02),
    out=(-1.0, 0.0, 0.0),
    diameter_m=0.016,
    length_m=0.012,
)
_MOVED = _plate(x_m=0.02)

type _Session = Any  # taken_bodies_helpers.Session

boxes = bodies.boxes
make_session = bodies.make_session


@pytest.fixture
def session(make_session: Callable[[str], _Session]) -> _Session:
    """With an STL casting, which needs no STEP reader."""
    return make_session(".stl")


def _take_and_save(session: _Session, *chills: BlockChill | CylinderChill) -> None:
    session.show_chills(*chills)
    session.take_chills()
    assert session.panel.save()


@pytest.mark.parametrize("suffix", [".step", ".stl"])
def test_from_the_panel_to_a_finished_simulation(
    make_session: Callable[[str], _Session], suffix: str
) -> None:
    session = make_session(suffix)
    session.open()
    before = session.files().keys()
    session.show_chills(_PLATE, _BAR)
    assert session.files().keys() == before  # nothing without the click
    assert "counts the shared volume as metal" in session.form.chills_note.text()

    assert session.take_chills() == []

    assert session.names() == ["top plate", "bar"]
    assert session.files().keys() == before | {"in-chill_top_plate.step", "in-chill_bar.step"}
    assert "counts the shared volume as metal" in session.form.chills_note.text()
    assert session.panel.save()
    written = tomllib.loads(session.inputs.read_text("utf-8"))["bodies"]
    assert [(body["name"], body["role"], body["material"], body["file"]) for body in written] == [
        ("top plate", "chill", _MATERIAL, "in-chill_top_plate.step"),
        ("bar", "chill", _MATERIAL, "in-chill_bar.step"),
    ]
    results = session.run()

    record = load_solidification_result(results).workflow_provenance
    assert record is not None
    assert record["bodies"][0]["last_solidification_time_s"] > 0.0
    # Both stand on a flat face: no warning names one of them, as one about a gap would.
    details = session.dialog.details_text.toPlainText()
    assert "Warnings, in English" in details
    assert "'top plate'" not in details
    assert "'bar'" not in details
    assert "chills" not in session.dialog.message_label.text()


def test_a_missing_heat_transfer_coefficient_is_named_by_the_estimate(
    session: _Session,
) -> None:
    (session.folder / "profile" / "materials" / f"contact_{_MATERIAL}.toml").unlink()
    session.open()
    _take_and_save(session, _PLATE)
    session.estimate()
    assert not session.dialog.can_start
    details = session.dialog.details_text.toPlainText()
    assert f"{_MATERIAL}: heat_transfer_coefficient_w_per_m2_k" in details


def test_an_overlap_with_the_metal_is_taken_and_the_estimate_warns(session: _Session) -> None:
    session.open()
    session.show_chills(_plate(z_m=_TOP_M - 0.004))
    assert session.take_chills() == []
    assert session.panel.save()
    session.estimate()
    assert session.dialog.can_start
    details = session.dialog.details_text.toPlainText()
    assert "metal keeps the cells where these mold bodies overlap it: 'top plate'" in details


@pytest.mark.parametrize("suffix", [".step", ".stl"])
def test_a_chill_that_does_not_touch_is_refused_with_its_name(
    make_session: Callable[[str], _Session], suffix: str
) -> None:
    session = make_session(suffix)
    session.open()
    session.show_chills(_BAR, _plate("floating", z_m=_TOP_M + 0.002))
    files = session.files()
    [text] = session.take_chills()
    assert "The chill floating does not touch the casting" in text
    assert "No file was written" in text
    assert session.names() == []
    assert session.files() == files
    assert not session.panel.is_modified


def test_chills_that_overlap_are_refused_with_their_names(session: _Session) -> None:
    session.open()
    session.show_chills(_PLATE, _BAR, _plate("other", x_m=0.045))
    [text] = session.take_chills()
    assert "The chills top plate and other overlap" in text
    assert session.names() == []
    assert not session.files()


def test_a_chill_that_cannot_be_built_is_refused_with_its_name(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.cad import CylinderChillGeometry

    def fail(_self: object) -> None:
        raise RuntimeError("OCCT failed")

    monkeypatch.setattr(CylinderChillGeometry, "solid", fail)
    session.open()
    session.show_chills(_PLATE, _BAR)
    [text] = session.take_chills()
    assert "The model of the chill could not be made: bar." in text
    assert session.names() == []


def test_chills_that_are_missing_or_have_no_material_are_refused(session: _Session) -> None:
    session.open()
    assert "There is no chill yet." in session.take_chills()[0]
    session.show_chills(_BAR, _PLATE)
    session.window.chill_panel.forms[1].material.edit.setText(" ")
    [text] = session.take_chills()
    assert "Chills with a missing or wrong value: 2. Block top plate." in text
    assert "every chill is complete, with its material" in text
    assert session.names() == []
    assert not session.files()


def test_the_next_click_replaces_only_the_chills(session: _Session) -> None:
    session.open(bodies.INPUTS + bodies.HAND)
    riser = RiserSpec(
        id="top",
        kind="blind",
        dimensions=RiserDimensions(body_d_m=0.01, body_h_m=0.02, neck=None),
        placement=RiserPlacement(base_m=(0.01, 0.02, _TOP_M), axis=_UP),
        sleeve_id=None,
        sources=(),
    )
    ingate = IngatePart(
        runner_point_m=(0.03, -0.022, 0.0),
        casting_point_m=(0.03, 0.0, 0.0),
        runner_overlap_m=0.004,
        casting_overlap_m=0.004,
        up=_UP,
        width_m=0.012,
        height_m=0.008,
        draft_angle_rad=0.0,
    )
    session.show_list(riser)
    session.take()
    session.show_parts(GatingParts(ingates=(ingate,)))
    session.take_gating()
    session.show_chills(_PLATE, _BAR)
    assert session.take_chills() == []
    others = ["plate", "old riser", "top", "ingate_1"]
    assert session.names() == [*others, "top plate", "bar"]
    by_hand = session.form.bodies.rows[0]
    assert by_hand.file.path.name == "chill.stl"

    session.show_chills(_BAR)
    assert session.take_chills() == []
    assert session.names() == [*others, "bar"]
    assert session.take() == []  # the other two leave the chills
    assert session.take_gating() == []
    assert session.names() == [*others, "bar"]


def test_a_changed_list_drops_the_estimate_and_marks_the_result(session: _Session) -> None:
    session.open()
    _take_and_save(session, _PLATE)
    session.run()
    dialog = session.dialog

    session.show_chills(_MOVED)
    assert "they come from an older list" in session.form.chills_note.text()
    text = dialog.message_label.text()
    assert "The chills of the panel are not the ones of this simulation any more" in text
    assert "The chill bodies of the input file are not the present chills" in text
    assert "The chills were changed after the estimate" in text
    assert "gating" not in text
    assert "risers" not in text
    assert not dialog.can_start
    session.show_chills(_PLATE)  # as in the simulation
    assert "not the ones of this simulation" not in dialog.message_label.text()
    assert "older list" not in session.form.chills_note.text()

    session.show_chills(_PLATE.model_copy(update={"material_id": "other"}))
    assert "older list" in session.form.chills_note.text()
    assert session.take_chills() == []  # the same model, so there is no question
    assert [row.material.value for row in session.form.bodies.rows] == ["other"]
    assert session.panel.is_modified


def test_chills_that_change_during_the_estimate_drop_it(session: _Session) -> None:
    session.open()
    _take_and_save(session, _PLATE)
    assert session.dialog.estimate()
    session.show_chills(_MOVED)
    helpers.wait_until(session.app, lambda: not session.dialog.is_busy)
    assert not session.dialog.can_start
    assert "The chills were changed after the estimate" in session.dialog.message_label.text()


def test_a_file_is_replaced_only_after_a_question(session: _Session) -> None:
    session.open()
    _take_and_save(session, _PLATE, _BAR)
    first = session.files()

    session.show_chills(_MOVED, _BAR)
    [text] = session.take_chills("Cancel")
    assert "in-chill_top_plate.step" in text
    assert "in-chill_bar.step" not in text  # it has the same content
    assert "models of the chills" in text
    assert session.files() == first
    assert not session.panel.is_modified

    session.take_chills("Replace the files")
    after = session.files()
    assert {name for name in first if after[name] != first[name]} == {"in-chill_top_plate.step"}
    assert "older list" not in session.form.chills_note.text()


def test_a_failed_write_changes_neither_the_files_nor_the_inputs(session: _Session) -> None:
    session.open(bodies.INPUTS + bodies.HAND)
    (session.folder / "in-chill_bar.step").mkdir()  # no file can be written there
    session.show_chills(_PLATE, _BAR)
    text = session.take_chills("Replace the files")[-1]
    assert "in-chill_bar.step could not be written" in text
    (session.folder / "in-chill_bar.step").rmdir()
    assert not session.files()  # the file before it is gone again
    assert session.names() == ["plate", "old riser"]
    assert not session.panel.is_modified


def test_after_the_file_was_opened_again_the_app_asks_which_bodies_to_replace(
    session: _Session,
) -> None:
    session.open(bodies.INPUTS + bodies.HAND)
    _take_and_save(session, _PLATE, _BAR)
    session.window._solidification.saved_bodies[BodyRole.CHILL].clear()  # as after a new start
    assert session.panel.open_file(session.inputs)
    assert "does not say which chills" in session.form.chills_note.text()
    [text] = session.take_chills("Cancel")
    assert "it is not certain: top plate, bar." in text  # not the chill that was entered by hand
    session.take_chills("Replace them")
    assert session.names() == ["plate", "old riser", "top plate", "bar"]


def test_inputs_without_a_file_are_saved_first(session: _Session) -> None:
    session.open()
    session.dialog.new_inputs()
    session.show_chills(_PLATE)
    [text] = session.take_chills("Cancel")
    assert "have no file yet" in text
    assert session.names() == []
    session.boxes.save_to = str(session.folder / "new.toml")
    session.take_chills("Save the inputs...")
    assert session.names() == ["top plate"]
    assert (session.folder / "new-chill_top_plate.step").exists()


def test_another_casting_stops_it(session: _Session) -> None:
    session.open()
    session.show_chills(_PLATE)
    session.window._solidification.form_model = ("another", 1.0)
    [text] = session.take_chills()
    assert "The chills of the panel belong to that other model" in text


def test_a_chill_turned_with_any_name_gets_a_safe_file(session: _Session) -> None:
    session.open()
    turned = _PLATE.model_copy(update={"name": "../Żebro <1>", "turn_rad": math.radians(30.0)})
    session.show_chills(turned)
    session.take_chills()
    assert session.names() == ["../Żebro <1>"]
    assert session.files().keys() == {"in-chill____Żebro__1_.step"}


def test_the_texts_follow_the_language(session: _Session) -> None:
    session.open()
    session.show_chills(_PLATE)
    session.take_chills()
    session.window.set_language("pl")
    session.app.processEvents()
    assert session.form.take_chills_button.text() == "Weź ochładzalniki"
    assert "symulacja zalicza wspólną objętość do metalu" in session.form.chills_note.text()
