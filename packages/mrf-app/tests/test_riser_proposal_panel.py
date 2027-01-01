"""The panel "Riser proposals" on its own: its fields, its rows and its texts (needs Qt).

Every input is made up for the tests; none is a recommended value.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator

import pytest
from PySide6.QtWidgets import QApplication

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.modulus import MODULUS_FOR_RISER_UNKNOWN_QUANTITY
from mrfoundry.app import main_window_riser_proposals
from mrfoundry.app.input_entries import Entry
from mrfoundry.app.main_window_riser_proposals import ProposalRequest, _run
from mrfoundry.app.riser_proposal_panel import RiserProposalPanel
from mrfoundry.app.riser_proposal_rows import (
    ProposedPlaces,
    UnfedReason,
    proposal_rows,
    unfed_zones,
)
from mrfoundry.core.risers import RiserPlacement
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.project import AnalysisWarning, MoldOrientation
from mrfoundry.workflow import (
    FEEDING_DISTANCE_NOTE,
    TOO_COARSE_GRID_REASON,
    FeedingZoneAnalysis,
    NoRiserPlace,
    NoRiserSize,
    RiserInputs,
    RiserPlace,
    SourcedValue,
    analyze_hot_spots,
    propose_risers,
)

pytestmark = pytest.mark.gui

_KEYS = ("some_key",)
INPUTS = RiserInputs(
    margin=SourcedValue(1.2, _KEYS),
    margin_basis="modulus",
    chvorinov_exponent=None,
    height_to_diameter=SourcedValue(1.5, _KEYS),
    top_cools=True,
    bottom_cools=False,
    feed_efficiency=SourcedValue(0.2, _KEYS),
    shrinkage=SourcedValue(0.05, _KEYS),
)


@pytest.fixture(scope="module")
def zones() -> FeedingZoneAnalysis:
    """Cubes of 100 mm and 60 mm joined by a thin bar."""
    solid = boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
            ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
            ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
        ]
    )
    mesh = SurfaceMesh.from_arrays(solid.vertices, solid.faces, merge_vertices=False)
    return analyze_hot_spots(distance_field_m(generate_voxel_grid(mesh, 0.005)), mesh)


@pytest.fixture
def panel(qapp: QApplication) -> Iterator[RiserProposalPanel]:
    shown = RiserProposalPanel()
    yield shown
    shown.deleteLater()


def _cell(panel: RiserProposalPanel, row: int, column: int) -> str:
    item = panel.table.item(row, column)
    assert item is not None
    return item.text()


def _fill_in(panel: RiserProposalPanel) -> None:
    panel.margin.edit.setText("1.2")
    panel.margin_basis.set_choice("modulus")
    panel.cooling_faces.set_choice("top")
    panel.ratio.edit.setText("1.5")
    panel.efficiency.edit.setText("0.2")
    panel.shrinkage.edit.setText("0.05")
    for source in (
        panel.margin_source,
        panel.ratio_source,
        panel.efficiency_source,
        panel.shrinkage_source,
    ):
        source.edit.setText("some_key")


def test_no_value_has_a_default(panel: RiserProposalPanel) -> None:
    assert all(entry.is_blank for entry in panel.entries)
    assert panel.inputs() is None
    _fill_in(panel)
    assert panel.inputs() == INPUTS


@pytest.mark.parametrize("name", ["margin", "ratio", "efficiency", "shrinkage"])
@pytest.mark.parametrize(("text", "problem"), [("", "Missing."), ("abc", "Not a number.")])
def test_every_number_is_required(
    panel: RiserProposalPanel, name: str, text: str, problem: str
) -> None:
    _fill_in(panel)
    entry = getattr(panel, name)
    entry.edit.setText(text)
    assert entry.problem.startswith(problem)
    assert panel.inputs() is None


@pytest.mark.parametrize("name", ["margin_basis", "cooling_faces"])
def test_every_choice_is_required(panel: RiserProposalPanel, name: str) -> None:
    _fill_in(panel)
    entry = getattr(panel, name)
    entry.set_choice(None)
    assert entry.problem == "Missing: choose one."
    assert panel.inputs() is None


def test_the_exponent_counts_only_for_a_margin_on_the_time(panel: RiserProposalPanel) -> None:
    _fill_in(panel)
    assert panel.exponent.isHidden()
    panel.exponent.edit.setText("abc")  # hidden, so it stands in nobody's way
    assert panel.inputs() == INPUTS
    panel.margin_basis.set_choice("time")
    assert not panel.exponent.isHidden()
    panel.exponent.edit.setText("")
    assert panel.exponent.problem == "Missing."
    assert panel.inputs() is None
    panel.exponent.edit.setText("2")
    panel.exponent_source.edit.setText("one, two")
    assert panel.inputs() == dataclasses.replace(
        INPUTS, margin_basis="time", chvorinov_exponent=SourcedValue(2.0, ("one", "two"))
    )


@pytest.mark.parametrize(
    ("name", "text", "accepted"),
    [
        ("margin", "0", False),
        ("margin", "0.9", True),  # a warning of the rule, as in the command
        ("ratio", "-1", False),
        ("efficiency", "0", False),
        ("efficiency", "1", True),
        ("efficiency", "1.01", False),
        ("shrinkage", "0", True),
        ("shrinkage", "1", False),
        ("shrinkage", "-0.1", False),
        ("margin_source", "TODO(source)", False),
    ],
)
def test_the_accepted_values(
    panel: RiserProposalPanel, name: str, text: str, accepted: bool
) -> None:
    _fill_in(panel)
    entry: Entry = getattr(panel, name)
    getattr(panel, name).edit.setText(text)
    assert (panel.inputs() is not None) is accepted
    assert (entry.problem == "") is accepted


def test_the_rows(panel: RiserProposalPanel, zones: FeedingZoneAnalysis) -> None:
    _fill_in(panel)
    panel.set_proposals(propose_risers(zones, INPUTS))
    assert panel.table.rowCount() == 2
    cells = [_cell(panel, 0, column) for column in range(7)]
    assert cells[:2] == ["1", "1"]
    assert cells[4:] == ["modulus of zone 1", "no", ""]
    assert panel.unfed_label.text() == "Zones without feed: none."
    assert not panel.take_button.isEnabled()  # no row is chosen


def test_a_riser_without_a_size(panel: RiserProposalPanel, zones: FeedingZoneAnalysis) -> None:
    inputs = dataclasses.replace(INPUTS, margin=SourcedValue(2.0, _KEYS))
    proposals = propose_risers(zones, inputs)
    assert all(riser.riser is None for riser in proposals.risers)
    panel.set_proposals(proposals)
    assert panel.table.rowCount() == 2
    assert [_cell(panel, 0, column) for column in (2, 3, 4)] == ["—"] * 3
    assert _cell(panel, 0, 6).startswith("No size: with any diameter, a base that lies")
    panel.table.selectAll()
    assert panel.chosen_risers() == ()
    assert not panel.take_button.isEnabled()


@pytest.mark.parametrize(
    ("decided_by", "text"), [("feed volume", "the feed volume"), ("modulus", "another zone")]
)
def test_the_reason_for_too_wide_a_base(
    panel: RiserProposalPanel, zones: FeedingZoneAnalysis, decided_by: str, text: str
) -> None:
    proposals = propose_risers(zones, INPUTS)
    riser = dataclasses.replace(
        proposals.risers[0],
        riser=None,
        feed_volume=None,
        no_size=NoRiserSize(needed_diameter_m=0.09, largest_diameter_m=0.08),
    )
    object.__setattr__(riser, "decided_by", decided_by)
    panel.set_proposals(dataclasses.replace(proposals, risers=(riser,)))
    note = _cell(panel, 0, 6)
    assert note.startswith(f"No size: {text} asks for a diameter of 90 mm, but above 80 mm")


def _place(height_m: float) -> RiserPlace:
    """A made-up place, 12.34 mm beside the hot spot."""
    placement = RiserPlacement(base_m=(0.05, 0.05, 0.1), axis=(0.0, 0.0, 1.0))
    return RiserPlace(placement=placement, offset_m=0.01234, height_m=height_m)


def test_where_a_riser_stands(panel: RiserProposalPanel, zones: FeedingZoneAnalysis) -> None:
    places = ProposedPlaces(
        {1: _place(0.05), 2: _place(-0.02)}, overlaps=((1, 2),), below_the_top=(2,)
    )
    panel.set_proposals(propose_risers(zones, INPUTS), places)
    first, second = (_cell(panel, row, 6).split("\n") for row in range(2))
    assert first == [
        "Place: 12.3 mm beside and 50.0 mm above the hot spot.",
        "At these places it overlaps the riser on zone 2: move one of them if you take both.",
    ]
    assert second[0] == "Place: 12.3 mm beside and 20.0 mm below the hot spot."
    assert "overlaps the riser on zone 1:" in second[1]
    assert second[2].startswith("It ends below the highest point of the casting, but an open riser")
    assert "its base point and axis if it has a place" in panel.take_note.text()
    assert "when the project has a mold top" not in panel.take_note.text()
    panel.set_proposals(None)
    assert panel.places is None


@pytest.mark.parametrize(
    ("place", "note"),
    [
        (NoRiserPlace("no size"), ""),
        (
            NoRiserPlace("on a neck"),
            "No place: the riser stands on a neck, whose size is not known.",
        ),
        (
            NoRiserPlace("no flat face"),
            "No place: zone 1 has no flat face that points to the mold top with free space above "
            "it.",
        ),
        (
            NoRiserPlace("too wide", 0.04),
            "No place: the base is too wide for the flat faces of zone 1 that point to the mold "
            "top; the largest that fits has a diameter of 40.0 mm.",
        ),
    ],
)
def test_why_a_riser_has_no_place(
    panel: RiserProposalPanel, zones: FeedingZoneAnalysis, place: NoRiserPlace, note: str
) -> None:
    panel.set_proposals(propose_risers(zones, INPUTS), ProposedPlaces({1: place, 2: place}))
    assert _cell(panel, 0, 6) == note


def test_the_job_finds_the_warnings_of_the_places(monkeypatch: pytest.MonkeyPatch) -> None:
    # Two blocks joined by a thin bar, and a thin pin on the first one that is higher than both
    # risers: each ends below the top of the casting.
    solid = boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.12, 0.12, 0.05)),
            ((0.12, 0.05, 0.015), (0.2, 0.07, 0.035)),
            ((0.2, 0.01, 0.0), (0.3, 0.11, 0.04)),
            ((0.0, 0.0, 0.05), (0.01, 0.01, 0.3)),
        ]
    )
    mesh = SurfaceMesh.from_arrays(solid.vertices, solid.faces, merge_vertices=False)
    blocks = analyze_hot_spots(distance_field_m(generate_voxel_grid(mesh, 0.005)), mesh)
    top = MoldOrientation.from_axis("+z")
    request = ProposalRequest(blocks, INPUTS, top)
    places = _run(request, mesh, lambda _stage: None).places
    assert places is not None
    assert all(places.place(zone) for zone in (1, 2))
    assert places.below_the_top == (1, 2)
    assert places.overlaps == ()

    same = {1: _place(0.05), 2: _place(0.05)}
    monkeypatch.setattr(main_window_riser_proposals, "place_risers", lambda *_args: same)
    places = _run(request, mesh, lambda _stage: None).places
    assert places is not None
    assert places.overlaps == ((1, 2),)

    without = ProposalRequest(blocks, INPUTS, None)
    assert _run(without, mesh, lambda _stage: None).places is None


def test_zones_without_feed(panel: RiserProposalPanel, zones: FeedingZoneAnalysis) -> None:
    too_coarse = AnalysisWarning(
        code="made_up", message="made up", quantity=MODULUS_FOR_RISER_UNKNOWN_QUANTITY
    )
    first, second = zones.zones
    coarse = dataclasses.replace(
        zones, zones=(first, dataclasses.replace(second, warnings=(too_coarse,)))
    )
    proposals = propose_risers(coarse, INPUTS)
    assert [zone.reason for zone in unfed_zones(proposals)] == [UnfedReason.TOO_COARSE_GRID]
    panel.set_proposals(proposals)
    assert panel.table.rowCount() == 1
    assert "Zones without feed: 2." in panel.unfed_label.text()
    assert f"Zone 2: {TOO_COARSE_GRID_REASON}." in panel.unfed_label.text()

    without = dataclasses.replace(zones, zones=(first, dataclasses.replace(second, modulus_m=None)))
    panel.set_proposals(propose_risers(without, INPUTS))
    assert "Zone 2: the zone has no modulus" in panel.unfed_label.text()


def test_the_distance_note_is_always_shown(
    panel: RiserProposalPanel, zones: FeedingZoneAnalysis
) -> None:
    assert panel.distance_label.text() == f"Note: {FEEDING_DISTANCE_NOTE}."
    assert not panel.distance_label.isHidden()
    panel.set_proposals(propose_risers(zones, INPUTS))
    assert not panel.distance_label.isHidden()


def test_the_warnings(panel: RiserProposalPanel, zones: FeedingZoneAnalysis) -> None:
    _fill_in(panel)
    panel.margin.edit.setText("0.9")
    panel.margin_source.edit.setText("")
    panel.shrinkage_source.edit.setText("TODO")  # stands for no source
    panel.efficiency.edit.setText("0.05")
    inputs = panel.inputs()
    assert inputs is not None
    panel.set_proposals(propose_risers(zones, inputs))
    text = panel.warnings_label.text()
    assert "The margin of 0.9 is below 1: the riser solidifies before" in text
    assert "Given without a source, so the sizes have low confidence: margin, shrinkage." in text
    assert "no riser volume is enough" in _cell(panel, 0, 6)


def test_numbers_have_the_decimal_point_of_the_language(zones: FeedingZoneAnalysis) -> None:
    proposals = propose_risers(zones, INPUTS)
    dots, commas = proposal_rows(proposals, "."), proposal_rows(proposals, ",")
    assert dots[0].diameter_mm is not None
    assert commas[0].diameter_mm == dots[0].diameter_mm.replace(".", ",")
    row = proposal_rows(proposals, ",", ProposedPlaces({1: _place(0.05)}))[0]
    assert row.place is not None
    assert (row.place.beside_mm, row.place.height_mm) == ("12,3", "50,0")
