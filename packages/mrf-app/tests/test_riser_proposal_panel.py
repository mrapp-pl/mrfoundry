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
from mrfoundry.app.input_entries import Entry
from mrfoundry.app.riser_proposal_panel import RiserProposalPanel
from mrfoundry.app.riser_proposal_rows import UnfedReason, proposal_rows, unfed_zones
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import (
    FEEDING_DISTANCE_NOTE,
    TOO_COARSE_GRID_REASON,
    FeedingZoneAnalysis,
    NoRiserSize,
    RiserInputs,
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
