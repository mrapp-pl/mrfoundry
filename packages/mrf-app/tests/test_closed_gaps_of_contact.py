"""The stored warning of an older modulus method about closed gaps that count as contact today.

Before version 19 the gaps between the facets of two touching bodies of a STEP import counted as
cooling surface (issue #2673), and the warning of the analysis says that this modulus holds if the
gaps are real. The hot spot step has the modulus of today and a warning of its own. All models are
invented.
"""

import math
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.analysis.closed_gaps import MODULUS_CLOSED_GAPS_QUANTITY
from mrfoundry.analysis.modulus import MODULUS_CONTACT_GAPS_QUANTITY, MODULUS_METHOD_VERSION
from mrfoundry.analysis.stored_analysis import (
    FIRST_CONTACT_GAP_MODULUS_VERSION,
    OLDER_CLOSED_GAPS_QUANTITY,
)
from mrfoundry.app import cli
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.assistant.call_log import CallLog
from mrfoundry.assistant.read_tools import read_only_registry
from mrfoundry.assistant.tools import ToolContext, execute
from mrfoundry.project import AnalysisWarning, load_project, save_project
from mrfoundry.workflow import analyze_hot_spots, load_distance_field

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

OLD = str(int(FIRST_CONTACT_GAP_MODULUS_VERSION) - 1)
OLD_MESSAGE = "94.2 cm2 of the cooling area lies in gaps; if the gaps are real, the modulus holds"
OLD_WARNING = AnalysisWarning(
    code="low_confidence",
    quantity=MODULUS_CLOSED_GAPS_QUANTITY,
    value=0.01295,
    message=OLD_MESSAGE,
)


def _cylinder(z_mm: float, height_mm: float, turn_deg: float = 0.0) -> TopoDS_Shape:
    turn = math.radians(turn_deg)
    axes = gp_Ax2(
        gp_Pnt(50.0, 50.0, z_mm),
        gp_Dir(0.0, 0.0, 1.0),
        gp_Dir(math.cos(turn), math.sin(turn), 0.0),
    )
    return BRepPrimAPI_MakeCylinder(axes, 30.0, height_mm).Shape()


def _neck_in_its_hole() -> tuple[TopoDS_Shape, ...]:
    """The neck fills the hole. It is turned, so its facets do not match those of the hole."""
    block = BRepPrimAPI_MakeBox(100.0, 100.0, 50.0).Shape()
    hole = BRepAlgoAPI_Cut(block, _cylinder(-10.0, 70.0)).Shape()
    return hole, _cylinder(0.0, 100.0, 7.0)


def _plates_apart() -> tuple[TopoDS_Shape, ...]:
    """A real gap of 1 mm, wider than the error of the facets and narrower than a voxel."""
    lower = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(100, 100, 20)).Shape()
    return lower, BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 21), gp_Pnt(100, 100, 41)).Shape()


def _analyzed(folder: Path, shapes: tuple[TopoDS_Shape, ...]) -> Path:
    writer = STEPControl_Writer()
    for shape in shapes:
        writer.Transfer(shape, STEPControl_AsIs)
    step, project = folder / "casting.step", folder / "casting.mrcast"
    writer.Write(str(step))
    assert cli.main(["import", str(step), "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "4"]) == cli.EXIT_OK
    return project


@pytest.fixture(scope="module")
def neck(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _analyzed(tmp_path_factory.mktemp("neck"), _neck_in_its_hole())


@pytest.fixture(scope="module")
def plates(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _analyzed(tmp_path_factory.mktemp("plates"), _plates_apart())


def _stored_by(project: Path, version: str, folder: Path, *, with_current: bool = False) -> Path:
    """A copy whose modulus has this version and the old warning, instead of those of today.

    ``with_current`` keeps the analysis of today as a second one.
    """
    loaded = load_project(project)
    today = record = loaded.project.analyses[-1]
    assert record.modulus is not None
    kept = [w for w in record.warnings if not (w.quantity or "").startswith("modulus_with")]
    record = record.model_copy(
        update={
            "modulus": record.modulus.model_copy(update={"version": version}),
            "warnings": [*kept, OLD_WARNING],
        }
    )
    analyses = [record, today] if with_current else [record]
    changed = loaded.project.model_copy(update={"analyses": analyses})
    target = folder / f"stored_{version}.mrcast"
    save_project(changed, target, loaded.files)
    return target


CASES = pytest.mark.parametrize(
    ("model", "version", "kept"),
    [
        ("neck", OLD, False),
        # A method that knows the contact warns of closed gaps only where they are wider.
        ("neck", FIRST_CONTACT_GAP_MODULUS_VERSION, True),
        ("plates", OLD, True),
    ],
)


@CASES
def test_the_command_does_not_contradict_the_contact(
    model: str,
    version: str,
    kept: bool,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = _stored_by(request.getfixturevalue(model), version, tmp_path)
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert ("M with the gaps = " in captured.out) == (model == "neck")
    assert (OLD_MESSAGE in captured.err) is kept
    assert ("an older modulus method warned" in captured.err) is not kept


@CASES
def test_the_assistant_does_not_contradict_the_contact(
    model: str, version: str, kept: bool, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    project = _stored_by(request.getfixturevalue(model), version, tmp_path)
    context = ToolContext(
        loaded=load_project(project),
        readers=build_reader_registry(),
        max_grid_check_voxels=10**9,
    )
    result = execute(read_only_registry(), CallLog(), context, "feeding_zones", {})
    assert result.error is None
    messages = [warning.message for warning in result.warnings]
    assert any("not in the cooling area" in text for text in messages) == (model == "neck")
    assert any(OLD_MESSAGE in text for text in messages) is kept
    replaced = [w for w in result.warnings if w.quantity == OLDER_CLOSED_GAPS_QUANTITY]
    assert len(replaced) == (0 if kept else 1)


@pytest.mark.gui
@CASES
def test_the_panel_does_not_contradict_the_contact(
    qapp: "QApplication",
    model: str,
    version: str,
    kept: bool,
    tmp_path: Path,
    request: pytest.FixtureRequest,
) -> None:
    from mrfoundry.app.feeding_zone_panel import FeedingZonePanel
    from mrfoundry.workflow import import_casting_model_from_project

    loaded = load_project(_stored_by(request.getfixturevalue(model), version, tmp_path))
    record = loaded.project.analyses[-1]
    mesh = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    zones = analyze_hot_spots(load_distance_field(loaded, record), mesh)
    found = {w.quantity for zone in zones.zones for w in zone.warnings}
    assert (MODULUS_CONTACT_GAPS_QUANTITY in found) == (model == "neck")
    panel = FeedingZonePanel()
    panel.set_analysis(zones, record.warnings, record)
    assert (OLD_MESSAGE in panel.warnings_text()) is kept
    assert ("an older modulus method warned" in panel.warnings_text()) is not kept


def _closed_gaps_line(text: str) -> str:
    (line,) = (line for line in text.splitlines() if "an older modulus method" in line.lower())
    return line


def test_the_command_names_the_current_analysis(
    neck: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def line(*, with_current: bool) -> str:
        project = _stored_by(neck, OLD, tmp_path, with_current=with_current)
        capsys.readouterr()
        assert cli.main(["hot-spots", str(project), "--analysis", "1"]) == cli.EXIT_OK
        return _closed_gaps_line(capsys.readouterr().err)

    named = line(with_current=True)
    assert "the current analysis tells whether wider ones are left" in named
    assert named.endswith("; analysis 2 is current; use --analysis 2")
    assert "new analysis" not in named

    alone = line(with_current=False)
    assert "a new analysis tells whether wider ones are left" in alone
    assert "is current" not in alone


@pytest.mark.gui
@pytest.mark.usefixtures("child_jobs_in_thread")
def test_the_window_names_the_current_analysis(
    qapp: "QApplication",
    neck: Path,
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    def finish() -> None:
        deadline = time.monotonic() + 120.0
        while window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            qapp.processEvents()
            time.sleep(0.001)

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    try:
        assert window.open_project(_stored_by(neck, OLD, tmp_path))
        finish()
        assert window.show_stored_analysis(0)
        assert window.find_hot_spots()
        finish()
        zones = window.feeding_zone_panel
        alone = _closed_gaps_line(zones.warnings_label.text())
        assert "Run the analysis again to see whether wider ones are left" in alone
        assert "is current" not in alone

        # The current analysis arrives while the zones of the old one are shown.
        window._refresh_project(load_project(_stored_by(neck, OLD, tmp_path, with_current=True)))
        date = window.project_panel.row_texts(1)[0]
        named = _closed_gaps_line(zones.warnings_label.text())
        assert "The current analysis tells whether wider ones are left" in named
        assert named.endswith(
            f"The analysis in row 2 of the Project panel ({date}) is current: show that one "
            "instead."
        )
        assert "Run the analysis again" not in named

        window.set_language("pl")
        text = zones.warnings_label.text()
        assert "Aktualna analiza pokazuje, czy zostały szersze" in text
        assert f"Analiza w wierszu 2 panelu Projekt ({date}) jest aktualna" in text
        assert "ruchom analizę ponownie" not in text
    finally:
        window.set_language("en")
        dispose_window(qapp, window)


def test_the_version_of_the_contact_is_known() -> None:
    assert int(FIRST_CONTACT_GAP_MODULUS_VERSION) <= int(MODULUS_METHOD_VERSION)
