"""A stored distance field of an older analysis version is flagged, a current one is not.

Checked in the shared helper, ``mrf info``, ``mrf hot-spots``, the report the app writes, the field
panel and the feeding zone panel (issue #2579).
"""

import io
import json
import shutil
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.modulus import MODULUS_METHOD_VERSION, MODULUS_VOLUME_DEVIATION_QUANTITY
from mrfoundry.app import cli, cli_analysis
from mrfoundry.app.distance_text import (
    CONVERGENCE_NOTE,
    PADDING_NOTE,
    RADII_NOTE,
    current_analysis_version,
    distance_field_note,
    outdated_analysis_version,
)
from mrfoundry.app.feeding_zone_extras_job import run_feeding_routes, run_hot_spot_convergence
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.report_export import render_loaded_report_html
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.project import AnalysisRecord, load_project
from mrfoundry.workflow import (
    analyze_hot_spots,
    import_casting_model_from_project,
    load_distance_field,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.feeding_zone_panel import FeedingZonePanel

REPO = Path(__file__).resolve().parents[3]
STORED_BY_V4 = REPO / "packages/mrf-project/tests/data/v2_with_analysis.mrcast"
"""A 20 mm cube analyzed by a program of analysis version 4."""

_OLD = "4"
_VERSIONS = f"older version of the distance analysis (v{_OLD}, current v{ANALYSIS_VERSION})"
_NOTE = f"computed with an {_VERSIONS}; run the analysis again"
_NOTICE = f"The distance field was computed with an {_VERSIONS}; run the analysis again."
_DUMBBELL = [
    ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
    ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04)),
    ((0.04, 0.01, 0.01), (0.08, 0.03, 0.03)),
]
"""Two 40 mm cubes joined by a 20 mm bar: two zones, one neck."""


def _with_version(source: Path, target: Path, version: str) -> Path:
    """A copy of the project ``source`` whose analyses have the analysis version ``version``."""
    with zipfile.ZipFile(source) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    project = json.loads(members["project.json"])
    for analysis in project["analyses"]:
        analysis["version"] = version
    members["project.json"] = json.dumps(project).encode()
    with zipfile.ZipFile(target, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return target


@pytest.fixture(scope="module")
def current(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("field")
    stl = folder / "dumbbell.stl"
    boxes_union_mesh(_DUMBBELL).export(stl, file_type="stl")
    project = folder / "current.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "4"]) == cli.EXIT_OK
    return project


@pytest.fixture(scope="module")
def old(current: Path) -> Path:
    return _with_version(current, current.with_name("old.mrcast"), _OLD)


def _record(project: Path) -> AnalysisRecord:
    return load_project(project).project.analyses[-1]


# -- the helper -------------------------------------------------------------------------


def test_helper_reports_an_older_version_only(old: Path) -> None:
    record = _record(old)
    assert outdated_analysis_version(record) == _OLD
    newer = str(int(ANALYSIS_VERSION) + 1)
    for version in (ANALYSIS_VERSION, newer, "x"):
        other = record.model_copy(update={"version": version})
        assert outdated_analysis_version(other) is None
        assert distance_field_note(other) is None
    assert outdated_analysis_version(None) is None
    assert current_analysis_version() == ANALYSIS_VERSION


# -- the command line -------------------------------------------------------------------


def test_info_prints_the_note_below_the_largest_distance(old: Path, current: Path) -> None:
    def printed(project: Path) -> list[str]:
        out = io.StringIO()
        cli_analysis._print_analysis(_record(project), out, "  ")
        return out.getvalue().splitlines()

    lines = printed(old)
    note = lines.index(f"  distance field note: {_NOTE} (mrf analyze)")
    assert lines[note - 1].startswith("  max distance: ")
    assert not [line for line in printed(current) if "note" in line]


def _hot_spots(
    project: Path, capsys: pytest.CaptureFixture[str], *options: str
) -> tuple[list[str], list[str]]:
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), *options]) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert captured.out.replace(str(project), "").isascii()
    return captured.out.splitlines(), captured.err.splitlines()


def test_hot_spots_of_a_file_of_version_4_have_the_note_until_a_new_analysis(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "old.mrcast"
    shutil.copyfile(STORED_BY_V4, project)
    out, _err = _hot_spots(project, capsys)
    assert out[1] == f"distance field note: {_NOTE} (mrf analyze); {RADII_NOTE}"
    assert any("r = 13.33 mm" in line for line in out)

    args = ["analyze", str(project), "--spacing-mm", "8", "--thinnest-wall-mm", "20"]
    assert cli.main(args) == cli.EXIT_OK
    out, err = _hot_spots(project, capsys)
    assert any("r = 10 mm" in line for line in out)
    assert not [line for line in out + err if "note" in line]


def test_hot_spots_with_both_checks_say_what_the_old_field_means_for_them(
    old: Path, current: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = ("--riser-zone", "1", "--convergence")
    out, err = _hot_spots(old, capsys, *options)
    convergence = out.index(f"convergence note: {CONVERGENCE_NOTE}")
    assert out[convergence - 1].startswith("result: ")
    padding = out.index(f"padding note: {PADDING_NOTE}")
    assert out[padding - 1].startswith("unfed zones: ")
    assert "pad the necks" in err[-2]
    assert err[-1] == f"note: {PADDING_NOTE}"

    out, err = _hot_spots(current, capsys, *options)
    assert not [line for line in out + err if "note" in line]


def test_the_padding_note_needs_advice_to_pad(
    old: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for options in ((), ("--riser-zone", "1", "--riser-zone", "2")):  # no route, no neck to pad
        out, err = _hot_spots(old, capsys, *options)
        assert any(line.startswith("distance field note: ") for line in out)
        assert not [line for line in out + err if PADDING_NOTE in line]


# -- the report -------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["html", "pdf"])
def test_the_report_has_the_note_of_the_command(old: Path, current: Path, fmt: str) -> None:
    def report(project: Path) -> str:
        return render_loaded_report_html(load_project(project), "0" * 64, fmt)

    text = report(old)
    note = distance_field_note(_record(old))
    assert note == f"{_NOTE} (mrf analyze)"
    assert "Distance field note" in text
    assert f">{_NOTE}</td>" in text
    assert "Distance field note" not in report(current)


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


def _shown(project: Path) -> ShownAnalysis:
    loaded = load_project(project)
    record = loaded.project.analyses[-1]
    return ShownAnalysis.from_record(record, load_distance_field(loaded, record))


@pytest.fixture
def zone_panel(qapp: "QApplication") -> Callable[[Path], "FeedingZonePanel"]:
    """The feeding zone panel with the zones, both checks and the riser on zone 1."""
    from mrfoundry.app.feeding_zone_panel import FeedingZonePanel

    def make(project: Path) -> FeedingZonePanel:
        shown = _shown(project)
        mesh = import_casting_model_from_project(
            load_project(project), build_reader_registry()
        ).mesh
        zones = analyze_hot_spots(shown.field, mesh)
        panel = FeedingZonePanel()
        panel.set_analysis(zones, shown.warnings, shown.record)
        panel.set_convergence(run_hot_spot_convergence(shown, mesh, None, lambda _: None))
        panel.set_routes(run_feeding_routes(zones.hot_spots, [1], lambda _: None))
        return panel

    return make


@pytest.mark.gui
def test_the_field_panel_has_the_notice(qapp: "QApplication", old: Path, current: Path) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    def info(project: Path) -> list[str]:
        panel = FieldPanel()
        panel.set_result(_shown(project))
        return panel.info_text().splitlines()

    lines = info(old)
    assert lines[lines.index(_NOTICE) - 1].startswith("Maximum distance: ")
    lines.remove(_NOTICE)
    assert lines == info(current)


@pytest.mark.gui
def test_the_feeding_zone_panel_has_the_notices(
    zone_panel: Callable[[Path], "FeedingZonePanel"], old: Path, current: Path
) -> None:
    panel = zone_panel(old)
    assert not panel.old_field_label.isHidden()
    assert panel.old_field_label.text() == (
        f"{_NOTICE} The radii of the hot spots and necks can differ from those of a new analysis."
    )
    convergence = (
        "The check calculates new distance fields with the current version, so its numbers cannot "
        "be compared with those of the stored field."
    )
    padding = (
        "The deficits come from the old distance field, so the padding of the necks can be too "
        "small."
    )
    assert convergence in panel.convergence_label.text()
    assert padding in panel.routes_label.text()
    # The commands and the app say the same.
    assert convergence[1:-1] == CONVERGENCE_NOTE[1:]
    assert padding[1:-1] == PADDING_NOTE[1:]

    panel.set_analysis(None)
    assert panel.old_field_label.isHidden()

    fine = zone_panel(current)
    assert fine.old_field_label.isHidden()
    assert convergence not in fine.convergence_label.text()
    assert padding not in fine.routes_label.text()


@pytest.mark.gui
def test_the_notices_are_translated(
    polish: None, zone_panel: Callable[[Path], "FeedingZonePanel"], old: Path
) -> None:
    panel = zone_panel(old)
    assert panel.old_field_label.text() == (
        "Pole odległości obliczono starszą wersją analizy odległości "
        f"(v{_OLD}, obecnie v{ANALYSIS_VERSION}); uruchom analizę ponownie. "
        "Promienie gorących węzłów i przewężeń mogą się różnić od tych z nowej analizy."
    )
    assert "nie można porównywać z liczbami z zapisanego pola" in panel.convergence_label.text()
    assert "może być za małe" in panel.routes_label.text()


@pytest.mark.gui
def test_the_window_gives_the_stored_entry_to_the_feeding_zone_panel(
    qapp: "QApplication", old: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from mrfoundry.app import main_window_zones

    shown = _shown(old)
    mesh = import_casting_model_from_project(load_project(old), build_reader_registry()).mesh
    zones = analyze_hot_spots(shown.field, mesh)
    panel = MagicMock()
    window = SimpleNamespace(
        _shown=shown, feeding_zone_panel=panel, _zone_markers=None, plotter=None
    )
    monkeypatch.setattr(main_window_zones, "ZoneMarkerView", MagicMock())
    main_window_zones._on_hot_spots_succeeded(window, shown, zones)  # type: ignore[arg-type]
    panel.set_analysis.assert_called_once_with(zones, shown.warnings, shown.record)


# -- the voxel volume check of an older modulus method ----------------------------------


@pytest.mark.parametrize("version", ["6", MODULUS_METHOD_VERSION])
def test_hot_spots_leave_out_the_volume_check_of_an_older_modulus_only(
    current: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], version: str
) -> None:
    project = tmp_path / "volume.mrcast"
    with zipfile.ZipFile(current) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    stored = json.loads(members["project.json"])
    analysis = stored["analyses"][-1]
    analysis["modulus"]["version"] = version
    message = "the voxel volume deviates by -11.1 %"
    analysis["warnings"].append(
        {
            "code": "out_of_range",
            "message": message,
            "quantity": MODULUS_VOLUME_DEVIATION_QUANTITY,
            "value": -0.111,
        }
    )
    members["project.json"] = json.dumps(stored).encode()
    with zipfile.ZipFile(project, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    _out, err = _hot_spots(project, capsys)
    assert (f"warning: {message}" in err) == (version == MODULUS_METHOD_VERSION)
