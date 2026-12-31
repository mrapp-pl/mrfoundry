"""What an old stored distance field means for the padding, the convergence check and the stored
volume warning (issue #2579).

The general notice is tested in ``test_analysis_version_notice.py``.
"""

import json
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.feeding_convergence import compare_feeding_routes
from mrfoundry.analysis.modulus import (
    MODULUS_METHOD_VERSION,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
)
from mrfoundry.app import cli
from mrfoundry.app.analysis_version_text import (
    CONVERGENCE_NOTE,
    FIRST_SURFACE_DISTANCE_VERSION,
    PADDING_NOTE,
    measured_to_voxel_centers,
)
from mrfoundry.app.feeding_zone_extras_job import run_feeding_routes, run_hot_spot_convergence
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.mesh import VolumeFallback
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    analyze_hot_spots,
    import_casting_model_from_project,
    load_distance_field,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.feeding_zone_panel import FeedingZonePanel

OLD = "4"
SURFACE = "5"
"""Older than the present version too, but already measured to the surface (issue #2855)."""
GENERAL = f"(v{SURFACE}, current v{ANALYSIS_VERSION})"
"""In the general notice of a field of version ``SURFACE``."""
OLD_MODULUS = "6"
VOLUME_MESSAGE = "the voxel volume differs by -11.1%"
COUNTED_MESSAGE = "the volume V of the modulus V/A is counted in whole voxels"
CONVERGENCE_TEXT = (
    "The check calculates new distance fields with the current version, so its numbers cannot be "
    "compared with those of the stored field."
)
PADDING_TEXT = (
    "The deficits come from the old distance field, so the padding of the necks can be too small."
)
DUMBBELL = [
    ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
    ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04)),
    ((0.04, 0.01, 0.01), (0.08, 0.03, 0.03)),
]
"""Two 40 mm cubes joined by a 20 mm bar: two zones, one neck."""


def _changed(
    source: Path, name: str, *, analysis: str = ANALYSIS_VERSION, modulus: str | None = None
) -> Path:
    """A copy of ``source`` with other versions of its analysis; ``modulus`` also stores two
    warnings about the volume, as a method of that version could have given them."""
    with zipfile.ZipFile(source) as archive:
        members = {member: archive.read(member) for member in archive.namelist()}
    project = json.loads(members["project.json"])
    record = project["analyses"][-1]
    record["version"] = analysis
    if modulus is not None:
        record["modulus"]["version"] = modulus
        record["warnings"] += [
            {
                "code": "out_of_range",
                "message": VOLUME_MESSAGE,
                "quantity": MODULUS_VOLUME_DEVIATION_QUANTITY,
                "value": -0.111,
            },
            {
                "code": "low_confidence",
                "message": COUNTED_MESSAGE,
                "quantity": MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.UNDETERMINED_CELLS],
            },
        ]
    members["project.json"] = json.dumps(project).encode()
    target = source.with_name(name)
    with zipfile.ZipFile(target, "w") as archive:
        for member, content in members.items():
            archive.writestr(member, content)
    return target


@pytest.fixture(scope="module")
def current(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("field")
    stl = folder / "dumbbell.stl"
    boxes_union_mesh(DUMBBELL).export(stl, file_type="stl")
    project = folder / "current.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "4"]) == cli.EXIT_OK
    return project


@pytest.fixture(scope="module")
def old(current: Path) -> Path:
    return _changed(current, "old.mrcast", analysis=OLD)


@pytest.fixture(scope="module")
def surface(current: Path) -> Path:
    return _changed(current, "surface.mrcast", analysis=SURFACE)


@pytest.fixture(scope="module")
def newer(current: Path) -> Path:
    return _changed(current, "newer.mrcast", analysis=str(int(ANALYSIS_VERSION) + 1))


def test_only_a_field_before_version_5_was_measured_to_voxel_centers(current: Path) -> None:
    record = load_project(current).project.analyses[-1]
    versions = {"1": True, OLD: True, SURFACE: False, ANALYSIS_VERSION: False, "99": False}
    for version, expected in versions.items():
        changed = record.model_copy(update={"version": version})
        assert measured_to_voxel_centers(changed) == expected
    assert not measured_to_voxel_centers(None)
    assert str(FIRST_SURFACE_DISTANCE_VERSION) == SURFACE


# -- the command line -------------------------------------------------------------------


def _hot_spots(
    project: Path, capsys: pytest.CaptureFixture[str], *options: str
) -> tuple[list[str], list[str]]:
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), *options]) == cli.EXIT_OK
    captured = capsys.readouterr()
    return captured.out.splitlines(), captured.err.splitlines()


def test_the_command_has_both_notes_next_to_their_numbers(
    old: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, err = _hot_spots(old, capsys, "--riser-zone", "1", "--convergence")
    # after the comparison of the routes, which is a result of the check too
    assert out[-1] == f"convergence note: {CONVERGENCE_NOTE}"
    assert out[-2].startswith("route result: ")
    padding = out.index(f"padding note: {PADDING_NOTE}")
    assert out[padding - 1].startswith("unfed zones: ")
    assert any("pad the necks" in line for line in err)
    assert err[-2:] == [f"note: {CONVERGENCE_NOTE}", f"note: {PADDING_NOTE}"]
    # The general notice stays the only one.
    assert len([line for line in err if "older distance analysis" in line]) == 1


@pytest.mark.parametrize("project", ["current", "newer"])
def test_the_command_has_no_note_for_a_field_that_is_not_older(
    project: str, request: pytest.FixtureRequest, capsys: pytest.CaptureFixture[str]
) -> None:
    path = request.getfixturevalue(project)
    out, err = _hot_spots(path, capsys, "--riser-zone", "1", "--convergence")
    assert any("pad the necks" in line for line in err)
    assert not [line for line in out + err if CONVERGENCE_NOTE in line or PADDING_NOTE in line]


def test_the_command_has_only_the_general_notice_for_a_field_of_version_5(
    surface: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, err = _hot_spots(surface, capsys, "--riser-zone", "1", "--convergence")
    assert any("pad the necks" in line for line in err)
    assert len([line for line in err if GENERAL in line]) == 1
    assert not [line for line in out + err if CONVERGENCE_NOTE in line or PADDING_NOTE in line]


def test_the_command_has_no_note_without_the_check_and_the_advice(
    old: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for options in ((), ("--riser-zone", "1", "--riser-zone", "2")):  # no route, no neck to pad
        out, err = _hot_spots(old, capsys, *options)
        assert not [line for line in out + err if CONVERGENCE_NOTE in line or PADDING_NOTE in line]


@pytest.mark.parametrize("modulus", [OLD_MODULUS, MODULUS_METHOD_VERSION])
def test_the_command_leaves_out_the_volume_warning_of_an_older_modulus_only(
    current: Path, capsys: pytest.CaptureFixture[str], modulus: str
) -> None:
    project = _changed(current, f"volume_{modulus}.mrcast", modulus=modulus)
    _out, err = _hot_spots(project, capsys)
    for message in (VOLUME_MESSAGE, COUNTED_MESSAGE):  # the step takes its own volumes
        assert (f"warning: {message}" in err) == (modulus == MODULUS_METHOD_VERSION)


# -- the desktop app --------------------------------------------------------------------


@pytest.fixture
def polish(qapp: "QApplication") -> Iterator[None]:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    qapp.installTranslator(translator)
    yield
    qapp.removeTranslator(translator)


@pytest.fixture
def zone_panel(
    qapp: "QApplication", monkeypatch: pytest.MonkeyPatch
) -> Callable[..., "FeedingZonePanel"]:
    """The panel as the window fills it from a project, with both checks for the given risers."""
    from mrfoundry.app import main_window_zones
    from mrfoundry.app.feeding_zone_panel import FeedingZonePanel

    monkeypatch.setattr(main_window_zones, "ZoneMarkerView", MagicMock())
    monkeypatch.setattr(main_window_zones, "zones_changed", MagicMock())

    def make(project: Path, risers: tuple[int, ...] = (1,)) -> FeedingZonePanel:
        loaded = load_project(project)
        record = loaded.project.analyses[-1]
        shown = ShownAnalysis.from_record(record, load_distance_field(loaded, record))
        imported = import_casting_model_from_project(loaded, build_reader_registry())
        mesh = imported.mesh
        zones = analyze_hot_spots(shown.field, mesh)
        panel = FeedingZonePanel()
        window = SimpleNamespace(
            _shown=shown,
            _import_result=imported,
            feeding_zone_panel=panel,
            _zone_markers=None,
            plotter=None,
        )
        main_window_zones._on_hot_spots_succeeded(window, shown, zones)  # type: ignore[arg-type]
        panel.set_convergence(run_hot_spot_convergence(shown, mesh, None, lambda _: None))
        panel.set_routes(run_feeding_routes(zones.hot_spots, list(risers), lambda _: None))
        return panel

    return make


@pytest.mark.gui
def test_the_panel_has_both_notes(zone_panel: Callable[..., "FeedingZonePanel"], old: Path) -> None:
    panel = zone_panel(old)
    assert CONVERGENCE_TEXT in panel.convergence_label.text().splitlines()
    assert panel.routes_warnings_label.text().splitlines()[-1] == PADDING_TEXT
    # The command and the app say the same.
    assert CONVERGENCE_TEXT[1:-1] == CONVERGENCE_NOTE[1:]
    assert PADDING_TEXT[1:-1] == PADDING_NOTE[1:]
    # Without a neck to pad there is no note about the padding.
    assert PADDING_TEXT not in zone_panel(old, (1, 2)).routes_warnings_label.text()


@pytest.mark.gui
@pytest.mark.parametrize("project", ["current", "newer"])
def test_the_panel_has_no_note_for_a_field_that_is_not_older(
    zone_panel: Callable[..., "FeedingZonePanel"], project: str, request: pytest.FixtureRequest
) -> None:
    panel = zone_panel(request.getfixturevalue(project))
    assert CONVERGENCE_TEXT not in panel.convergence_label.text()
    assert PADDING_TEXT not in panel.routes_warnings_label.text()


@pytest.mark.gui
def test_the_panel_has_only_the_general_notice_for_a_field_of_version_5(
    zone_panel: Callable[..., "FeedingZonePanel"], surface: Path
) -> None:
    panel = zone_panel(surface)
    assert GENERAL in panel.warnings_text()
    assert panel.routes_warnings_label.text()  # the advice that the note would stand with
    assert CONVERGENCE_TEXT not in panel.convergence_label.text()
    assert PADDING_TEXT not in panel.routes_warnings_label.text()


@pytest.mark.gui
def test_a_new_result_in_the_same_panel_has_no_note(
    zone_panel: Callable[..., "FeedingZonePanel"], old: Path, current: Path
) -> None:
    panel, fresh = zone_panel(old), zone_panel(current)
    panel.set_analysis(fresh.analysis)
    panel.set_convergence(fresh.convergence)
    panel.set_routes(fresh.routes)
    assert CONVERGENCE_TEXT not in panel.convergence_label.text()
    assert PADDING_TEXT not in panel.routes_warnings_label.text()


@pytest.mark.gui
def test_the_comparison_of_the_routes_keeps_both_notes(
    zone_panel: Callable[..., "FeedingZonePanel"], old: Path, current: Path
) -> None:
    for project, noted in ((old, True), (current, False)):
        panel = zone_panel(project)
        convergence, routes = panel.convergence, panel.routes
        assert convergence is not None
        assert routes is not None
        panel.set_routes(routes, compare_feeding_routes(routes, convergence.comparison))
        assert (CONVERGENCE_TEXT in panel.convergence_label.text()) is noted
        assert (PADDING_TEXT in panel.routes_warnings_label.text()) is noted
        # The deficits of the comparison come from the new fields too.
        assert (CONVERGENCE_TEXT in panel.route_comparison_label.text()) is noted


@pytest.mark.gui
def test_the_notes_are_translated(
    polish: None, zone_panel: Callable[..., "FeedingZonePanel"], old: Path, surface: Path
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    convergence = "nie można porównywać z liczbami z zapisanego pola"
    padding = "może być za małe"
    panel = zone_panel(old)
    assert convergence in panel.convergence_label.text()
    assert padding in panel.routes_warnings_label.text()

    panel = zone_panel(surface)
    assert convergence not in panel.convergence_label.text()
    assert padding not in panel.routes_warnings_label.text()
    panel.warning_text = FieldPanel().warning_message  # as the window sets it
    panel.retranslate_ui()
    general = "Pole odległości zapisała starsza wersja analizy odległości " + GENERAL.replace(
        "current", "obecnie"
    )
    assert general in panel.warnings_text()


@pytest.mark.gui
@pytest.mark.parametrize("modulus", [OLD_MODULUS, MODULUS_METHOD_VERSION])
def test_the_panel_leaves_out_the_volume_warning_of_an_older_modulus_only(
    zone_panel: Callable[..., "FeedingZonePanel"], current: Path, modulus: str
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = zone_panel(_changed(current, f"panel_{modulus}.mrcast", modulus=modulus))
    panel.warning_text = FieldPanel().warning_message
    panel.retranslate_ui()
    shown = "-11.1" in panel.warnings_label.text()
    assert shown == (modulus == MODULUS_METHOD_VERSION)


@pytest.mark.gui
@pytest.mark.parametrize("project", ["current", "surface", "old", "newer"])
def test_the_panel_knows_the_uncertainty_of_r_when_the_command_does(
    zone_panel: Callable[..., "FeedingZonePanel"],
    project: str,
    request: pytest.FixtureRequest,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Issue #3078: the distances of an analysis of another version can be to another surface."""
    path = request.getfixturevalue(project)
    out, _err = _hot_spots(path, capsys)
    (radii,) = [line for line in out if line.startswith("radii: ")]
    panel = zone_panel(path)
    items = [panel.zone_table.item(row, 3) for row in range(panel.zone_table.rowCount())]
    cells = [item.text() for item in items if item is not None]
    note = panel.radius_note_text()
    assert panel.radius_note_label.text() == note
    if project == "current":
        assert f"up to {cells[0]} mm larger than r" in radii
        assert cells == [cells[0]] * 2
        assert note == ""
    else:
        assert "uncertainty of r not known" in radii
        assert cells == ["—", "—"]
        assert note.startswith("Uncertainty of r not known")
