"""The parts of the gating system as bodies of a simulation: the main window, the form and the run.

What the gating system shares with the risers of the list is tested in more detail in
``test_main_window_riser_bodies.py``. The casting and the parts are invented, and every value is
FICTITIOUS.
"""

from __future__ import annotations

import importlib
import math
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingParts,
    IngatePart,
    PartKind,
    RunnerPart,
    SpruePart,
)
from mrfoundry.app.solidification_input_entries import ADIABATIC
from mrfoundry.core.risers import RiserDimensions, RiserPlacement, RiserSpec
from mrfoundry.solid import load_solidification_result
from mrfoundry.workflow import BodyRole

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
bodies = importlib.import_module("taken_bodies_helpers")

_UP = (0.0, 0.0, 1.0)
_TAKE = "Take the parts without the filter"
_NAMES = ["sprue", "runner", "ingate_1", "ingate_2"]


def _ingate(x_m: float, *, end_y_m: float = 0.0) -> IngatePart:
    return IngatePart(
        runner_point_m=(x_m, -0.022, 0.0),
        casting_point_m=(x_m, end_y_m, 0.0),
        runner_overlap_m=0.004,
        casting_overlap_m=0.004,
        up=_UP,
        width_m=0.012,
        height_m=0.008,
        draft_angle_rad=0.0,
    )


_PARTS = GatingParts(
    sprue=SpruePart(
        top_d_m=0.02, bottom_d_m=0.016, height_m=0.05, bottom_m=(0.03, -0.03, 0.008), axis=_UP
    ),
    runner=RunnerPart(
        points_m=((0.0, -0.03, 0.0), (0.06, -0.03, 0.0)),
        up=_UP,
        width_m=0.016,
        height_m=0.012,
        draft_angle_rad=0.1,
    ),
    ingates=(_ingate(0.012), _ingate(0.048)),
)
_FILTER = FilterPart(
    face_width_m=0.016,
    face_height_m=0.012,
    thickness_m=0.005,
    center_m=(0.02, -0.03, 0.006),
    direction=(1.0, 0.0, 0.0),
    up=_UP,
)
_FILTERED = _PARTS.model_copy(update={"filter": _FILTER})
_MOVED = _PARTS.model_copy(update={"ingates": (_ingate(0.014), _ingate(0.048))})

type _Session = Any  # taken_bodies_helpers.Session

boxes = bodies.boxes
make_session = bodies.make_session


@pytest.fixture
def session(make_session: Callable[[str], _Session]) -> _Session:
    """With an STL casting, which needs no STEP reader."""
    return make_session(".stl")


def _take_and_save(session: _Session, parts: GatingParts = _PARTS) -> None:
    session.show_parts(parts)
    session.take_gating()
    _give_open_surface(session)
    assert session.panel.save()


def _give_open_surface(session: _Session) -> None:
    session.form.up.set_choice("+z")
    session.form.open_metal.kind.set_choice(ADIABATIC)


def _fused_gating_m3(parts: GatingParts) -> float:
    """The exact volume of the parts without that inside the casting; shared volume counts once."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    from mrfoundry.cad import (
        IngateGeometry,
        RunnerGeometry,
        SprueGeometry,
        gating_solids,
        volume_m3,
    )

    assert parts.sprue is not None
    assert parts.runner is not None
    solids = gating_solids(
        {
            "sprue": SprueGeometry(**dict(parts.sprue)),
            "runner": RunnerGeometry(**dict(parts.runner)),
            **{
                f"ingate_{number}": IngateGeometry(**dict(ingate))
                for number, ingate in enumerate(parts.ingates, start=1)
            },
        }
    )
    fused = BRepPrimAPI_MakeBox(*bodies.BLOCK_M).Solid()
    for solid in solids.values():
        fused = BRepAlgoAPI_Fuse(fused, solid).Shape()
    gating_m3: float = volume_m3(fused) - math.prod(bodies.BLOCK_M)
    # The parts share enough volume to see whether it counts twice.
    assert sum(map(volume_m3, solids.values())) > 1.07 * gating_m3
    return gating_m3


def test_from_the_panel_to_a_finished_simulation(make_session: Callable[[str], _Session]) -> None:
    session = make_session(".step")
    session.open()
    session.show_parts(_PARTS)
    assert session.files().keys() == {"block.step"}  # nothing without the click

    assert session.take_gating() == []

    rows = session.form.bodies.rows
    assert session.names() == _NAMES
    assert [row.role.choice for row in rows] == ["gating"] * 4
    assert [row.unit.choice for row in rows] == ["mm"] * 4
    assert [row.file.path.name for row in rows] == [f"in-{name}.step" for name in _NAMES]
    assert session.files().keys() == {"block.step", *(f"in-{name}.step" for name in _NAMES)}
    # The sprue is open; the form says that the condition of the surface is missing.
    assert [row.open_top.box.isChecked() for row in rows] == [True, False, False, False]
    assert "The top of the sprue is taken as open" in session.form.gating_note.text()
    assert "Not checked" not in session.form.gating_note.text()
    assert session.form.open_metal.kind.choice is None
    assert "Missing. A run with an open top" in session.form.open_metal.kind.note
    _give_open_surface(session)
    assert session.panel.save()
    results = session.run()

    record = load_solidification_result(results).workflow_provenance
    assert record is not None
    volumes = {body["name"]: body["volume_m3"] for body in record["bodies"]}
    # Voxels of 2 mm: 0.24 % too small. With the shared volume twice it would be 8 % too large.
    gating_m3 = sum(volumes[name] for name in _NAMES)
    assert gating_m3 == pytest.approx(_fused_gating_m3(_PARTS), rel=0.01)
    details = session.dialog.details_text.toPlainText()
    assert "overlap" not in details  # one metal: nothing is in dispute between the bodies
    assert "contact with the casting" not in details
    assert "gating system" not in session.dialog.message_label.text()


def test_a_run_without_the_open_surface_is_refused(session: _Session) -> None:
    session.open()
    session.show_parts(_PARTS)
    session.take_gating()
    session.form.up.set_choice("+z")
    assert session.panel.save()
    session.estimate()
    assert not session.dialog.can_start


def test_the_filter_is_named_at_the_click_and_makes_no_body(session: _Session) -> None:
    session.open()
    session.show_parts(_FILTERED)
    [text] = session.take_gating("Cancel")
    assert "The filter does not become a body." in text
    assert "full of metal" in text
    assert session.names() == []
    assert not session.files()

    session.take_gating(_TAKE)
    assert session.names() == _NAMES
    assert "The filter does not become a body." in session.form.gating_note.text()
    session.show_parts(_PARTS)  # the same bodies without the filter
    assert "not those of the present" not in session.form.gating_note.text()
    assert "filter" not in session.form.gating_note.text()
    session.show_parts(_FILTERED)
    assert "The filter does not become a body." in session.form.gating_note.text()


def test_a_sprue_that_the_mold_covers_stays_covered(session: _Session) -> None:
    session.open()
    session.show_parts(_PARTS)
    session.take_gating()
    session.form.bodies.rows[0].open_top.box.setChecked(False)
    assert "taken as open" not in session.form.gating_note.text()
    assert session.panel.save()
    session.show_parts(_MOVED)
    session.take_gating("Replace them", "Replace the files")
    assert session.names() == _NAMES
    assert not session.form.bodies.rows[0].open_top.box.isChecked()
    assert "taken as open" not in session.form.gating_note.text()


@pytest.mark.parametrize(
    ("suffix", "text"),
    [
        (".step", "Not connected to the casting, also not through other parts: Sprue, Runner."),
        (".stl", "No ingate joins these parts to the casting: Sprue, Runner."),
    ],
)
def test_parts_with_a_gap_before_the_casting_are_named(
    make_session: Callable[[str], _Session], suffix: str, text: str
) -> None:
    session = make_session(suffix)
    session.open()
    apart = tuple(
        _ingate(x_m).model_copy(update={"runner_point_m": (x_m, -0.014, 0.0)})
        for x_m in (0.012, 0.048)
    )
    session.show_parts(_PARTS.model_copy(update={"ingates": apart}))
    assert session.take_gating() == []
    assert text in session.form.gating_note.text()


def test_an_stl_casting_says_what_was_not_checked(session: _Session) -> None:
    session.open()
    loose = _ingate(0.048).model_copy(update={"runner_point_m": (0.048, -0.01, 0.0)})
    session.show_parts(_PARTS.model_copy(update={"ingates": (_ingate(0.012), loose)}))
    assert session.take_gating() == []
    note = session.form.gating_note.text()
    assert session.form.gating_note.isVisible()
    assert "Not checked: whether a part touches the casting" in note
    assert "Without contact with any other part: Ingate 2." in note
    session.window.set_language("pl")
    session.app.processEvents()
    assert "Nie sprawdzono, czy element styka się z odlewem" in session.form.gating_note.text()
    assert session.form.take_gating_button.text() == "Weź układ wlewowy"


def test_parts_without_contact_are_refused_with_their_names(
    make_session: Callable[[str], _Session],
) -> None:
    session = make_session(".step")
    session.open()
    assert _PARTS.sprue is not None
    high = _PARTS.sprue.model_copy(update={"bottom_m": (0.03, -0.03, 0.02)})
    session.show_parts(_PARTS.model_copy(update={"sprue": high}))
    [text] = session.take_gating()
    assert "Without contact with any other part, or only along a line or at a point: Sprue." in text
    assert "No file was written" in text

    short = tuple(_ingate(x_m, end_y_m=-0.006) for x_m in (0.012, 0.048))
    session.show_parts(_PARTS.model_copy(update={"ingates": short}))
    [text] = session.take_gating()
    assert "No part touches the casting" in text
    assert "Ingate 1, Ingate 2" in text
    assert session.names() == []
    assert session.files().keys() == {"block.step"}
    assert not session.panel.is_modified


def test_a_part_that_cannot_be_built_is_refused_with_its_name(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.cad import RunnerGeometry

    def fail(_self: object) -> None:
        raise RuntimeError("OCCT failed")

    monkeypatch.setattr(RunnerGeometry, "solid", fail)
    session.open()
    session.show_parts(_PARTS)
    [text] = session.take_gating()
    assert "The model of the gating system could not be made: Runner." in text
    assert session.names() == []


def test_parts_that_are_missing_or_not_complete_are_refused(session: _Session) -> None:
    session.open()
    assert "There is no part yet." in session.take_gating()[0]
    session.show_parts(GatingParts(filter=_FILTER))
    [text] = session.take_gating()
    assert "a sprue, a runner or an ingate" in text
    session.show_parts(_PARTS)
    session.window.gating_parts_panel.add_part(PartKind.INGATE)
    [text] = session.take_gating()
    assert "Parts with a missing or wrong value: Ingate 3." in text
    assert "every part is complete" in text
    assert not session.files()


def test_the_next_click_replaces_only_the_parts(session: _Session) -> None:
    session.open(bodies.INPUTS + bodies.HAND)
    riser = RiserSpec(
        id="top",
        kind="blind",
        dimensions=RiserDimensions(body_d_m=0.016, body_h_m=0.02, neck=None),
        placement=RiserPlacement(base_m=(0.015, 0.02, bodies.BLOCK_M[2]), axis=_UP),
        sleeve_id=None,
        sources=(),
    )
    session.show_list(riser)
    session.take()
    session.show_parts(_PARTS)
    assert session.take_gating() == []
    others = ["plate", "old riser", "top"]
    assert session.names() == [*others, *_NAMES]

    session.show_parts(_PARTS.model_copy(update={"ingates": (_ingate(0.012),)}))
    assert session.take_gating() == []
    assert session.names() == [*others, *_NAMES[:3]]
    assert session.take() == []  # and the risers leave the parts
    assert session.names() == [*others, *_NAMES[:3]]


def test_a_file_is_replaced_only_after_a_question(session: _Session) -> None:
    session.open()
    _take_and_save(session)
    first = session.files()

    session.show_parts(_MOVED)
    [text] = session.take_gating("Cancel")
    assert "in-ingate_1.step" in text
    assert "in-runner.step" not in text  # it has the same content
    assert "models of the gating system" in text
    assert session.files() == first
    assert not session.panel.is_modified
    assert "they come from earlier parts" in session.form.gating_note.text()

    session.take_gating("Replace the files")
    after = session.files()
    assert {name for name in first if after[name] != first[name]} == {"in-ingate_1.step"}
    assert "they come from earlier parts" not in session.form.gating_note.text()
    assert "not those of the present" not in session.dialog.message_label.text()


def test_a_failed_write_changes_neither_the_files_nor_the_inputs(session: _Session) -> None:
    session.open(bodies.INPUTS + bodies.HAND)
    (session.folder / "in-ingate_2.step").mkdir()  # no file can be written there
    session.show_parts(_PARTS)
    text = session.take_gating("Replace the files")[-1]
    assert "in-ingate_2.step could not be written" in text
    assert "as they were before" in text
    (session.folder / "in-ingate_2.step").rmdir()
    assert not session.files()  # the three files before it are gone again
    assert session.names() == ["plate", "old riser"]
    assert not session.panel.is_modified


def test_after_the_file_was_opened_again_the_app_asks_which_bodies_to_replace(
    session: _Session,
) -> None:
    session.open(bodies.INPUTS + bodies.HAND)
    _take_and_save(session)
    session.window._solidification.saved_bodies[BodyRole.GATING].clear()  # as after a new start
    assert session.panel.open_file(session.inputs)
    assert "does not say of which one" in session.form.gating_note.text()
    assert not session.form.risers_note.text()
    [text] = session.take_gating("Cancel")
    assert "it is not certain: sprue, runner, ingate_1, ingate_2." in text
    session.take_gating("Replace them")
    assert session.names() == ["plate", "old riser", *_NAMES]


def test_inputs_without_a_file_are_saved_first(session: _Session) -> None:
    session.open()
    session.dialog.new_inputs()
    session.show_parts(_PARTS)
    [text] = session.take_gating("Cancel")
    assert "have no file yet" in text
    assert session.names() == []
    session.boxes.save_to = str(session.folder / "new.toml")
    session.take_gating("Save the inputs...")
    assert session.names() == _NAMES
    assert (session.folder / "new-sprue.step").exists()


def test_changed_parts_drop_the_estimate_and_mark_the_result(session: _Session) -> None:
    session.open()
    _take_and_save(session)
    session.run()
    dialog = session.dialog
    assert "gating system" not in dialog.message_label.text()

    session.show_parts(_FILTERED)  # the filter is no body, so nothing changes
    assert dialog.can_start

    session.show_parts(_MOVED)
    text = dialog.message_label.text()
    assert "The gating system is not the one of this simulation any more" in text
    assert "The gating bodies of the input file are not those of the present gating system" in text
    assert "The gating system was changed after the estimate" in text
    assert "risers" not in text
    assert not dialog.can_start
    session.show_parts(_PARTS)  # as in the simulation
    assert "not the one of this simulation" not in dialog.message_label.text()

    session.show_parts(_MOVED)
    session.take_gating("Replace the files")
    text = dialog.message_label.text()
    assert "The gating system is not the one of this simulation any more" in text
    assert "not those of the present" not in text


def test_parts_that_change_during_the_estimate_drop_it(session: _Session) -> None:
    session.open()
    _take_and_save(session)
    assert session.dialog.estimate()
    session.show_parts(_MOVED)
    helpers.wait_until(session.app, lambda: not session.dialog.is_busy)
    assert not session.dialog.can_start
    assert "The gating system was changed after the estimate" in session.dialog.message_label.text()
