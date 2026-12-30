"""An analysis from before the import turned triangles is not shown as current (issue #2752), and
its warnings do not ask for a repair in CAD that a new analysis makes needless (issue #2774). The
result of the convergence check does not hold for it (issue #2908).

The stored project is made as an older version made it: the import leaves the turned triangle, so
the overlap of the two invented boxes is empty in the grid.
"""

import json
import re
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.app import cli
from mrfoundry.app.analysis_version_text import (
    CONVERGENCE_NOTE,
    FIRST_TRIANGLE_REPAIR_GRID_VERSION,
    TURNED_CONVERGENCE_NOTE,
    UNTURNED_TRIANGLES_QUANTITY,
    old_distance_analysis_warnings,
    predates_triangle_repair,
    without_unturned_triangles,
)
from mrfoundry.app.report_export import render_loaded_report_html
from mrfoundry.app.workflow_status import StepReason, StepState, WorkflowStep, workflow_status
from mrfoundry.geometry import model_readers
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode
from mrfoundry.geometry.triangle_orientation import OrientedSurface
from mrfoundry.mesh import GENERATOR_VERSION
from mrfoundry.project import AnalysisRecord, AnalysisWarning, load_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.usefixtures("child_jobs_in_thread")

OLD_GRID = "16"
"""The last version of the grid before the import turned any triangle."""
LAST_GRID = str(FIRST_TRIANGLE_REPAIR_GRID_VERSION - 1)
"""The last version before the import turned triangles of bodies that touch in an STL file."""
OLD_MODULUS = "9"
"""The newest modulus method that a version of the program had together with ``OLD_GRID``."""
SPACING = ["--spacing-mm", "4"]
CAUSE = "before the program turned triangles that face the wrong way at import; "
NOTE = (
    f"stored {CAUSE}the modulus, the hot spots and the necks can be wrong; run the analysis again"
)
REPORT_NOTE = (
    f"{NOTE} first, and repair the orientation in CAD only if the new analysis still asks for it"
)
CLI_NOTE = f"  analysis note: {NOTE} (mrf analyze)"
HOT_SPOTS_NOTE = "warning: the analysis was stored before mrFOUNDRY turned triangles"
STEP_6 = "workflow step 6 modulus_analysis: "
MODULUS_COLUMN = 3


def _boxes(target: Path, *, turned: int) -> Path:
    first = trimesh.creation.box((100.0, 60.0, 40.0)).subdivide()
    second = trimesh.creation.box((60.0, 60.0, 40.0)).subdivide()
    second.apply_translation((60.0, 0.0, 30.0))
    faces = np.array(first.faces)
    faces[:turned] = faces[:turned, ::-1]
    first = trimesh.Trimesh(first.vertices, faces, process=False)
    both = trimesh.util.concatenate([first, second])
    assert isinstance(both, trimesh.Trimesh)
    both.export(target)
    return target


def _boxes_sharing_an_edge(target: Path) -> Path:
    """Three equal boxes: one with a turned triangle, one that overlaps nearly all of it, and
    one that shares an edge with it."""
    boxes = [trimesh.creation.box((100.0, 60.0, 40.0)).subdivide() for _ in range(3)]
    faces = np.array(boxes[0].faces)
    faces[0] = faces[0, ::-1]
    boxes[0] = trimesh.Trimesh(boxes[0].vertices, faces, process=False)
    boxes[1].apply_translation((2.0, 2.0, 2.0))
    boxes[2].apply_translation((0.0, 60.0, -40.0))
    three = trimesh.util.concatenate(boxes)
    assert isinstance(three, trimesh.Trimesh)
    three.export(target)
    return target


def _with_old_versions(project: Path) -> None:
    def change(record: dict[str, Any]) -> None:
        record["modulus"]["version"] = OLD_MODULUS
        # No program with a grid before version 17 gave this warning.
        record["warnings"] = [
            w for w in record["warnings"] if w["quantity"] != "surface_orientation"
        ]

    _with_grid(project, OLD_GRID, change)


def _with_grid(
    project: Path, version: str, change: Callable[[dict[str, Any]], None] = lambda record: None
) -> None:
    """Give the stored analysis this version of the grid, and ``change`` its record."""
    with zipfile.ZipFile(project) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    data = json.loads(members["project.json"])
    record = data["analyses"][0]
    record["grid"]["generator"]["version"] = version
    change(record)
    members["project.json"] = json.dumps(data).encode()
    with zipfile.ZipFile(project, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)


def _stored(folder: Path, *, turned: int) -> Path:
    """The boxes, imported and analyzed without turning triangles, on a grid of version 16
    and with the modulus method of that time.

    ``turned`` triangles of one box face the wrong way.
    """
    return _stored_model(_boxes(folder / "two.stl", turned=turned), folder / "two.mrcast")


def _stored_model(stl: Path, project: Path, spacing_mm: str = SPACING[1]) -> Path:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(model_readers, "orient_triangles", OrientedSurface)
        assert cli.main(["import", str(stl), "-o", str(project), "--unit", "mm"]) == cli.EXIT_OK
        assert cli.main(["analyze", str(project), "--spacing-mm", spacing_mm]) == cli.EXIT_OK
    _with_old_versions(project)
    return project


@pytest.fixture(scope="module")
def old(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _stored(tmp_path_factory.mktemp("turned"), turned=1)


def _block_with_arm(target: Path, *, turned: tuple[int, ...]) -> Path:
    """A block and an arm that reaches into it: one hot spot, but two when the overlap is empty."""
    block, arm = trimesh.creation.box((60.0, 40.0, 30.0)), trimesh.creation.box((60.0, 20.0, 12.0))
    arm.apply_translation((50.0, 0.0, 0.0))
    faces = np.array(arm.faces)
    for face in turned:
        faces[face] = faces[face, ::-1]
    both = trimesh.util.concatenate([block, trimesh.Trimesh(arm.vertices, faces, process=False)])
    assert isinstance(both, trimesh.Trimesh)
    both.export(target)
    return target


@pytest.fixture(scope="module")
def arms(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """The block with the arm, analyzed before the import turned triangles, by the version of the
    distance analysis; ``sound`` ones have no triangle to turn (issue #2908)."""
    folder = tmp_path_factory.mktemp("arms")
    projects = {}
    for name, turned in (("turned", (0, 5, 7)), ("sound", ())):
        stl = _block_with_arm(folder / f"{name}.stl", turned=turned)
        for version in ("5", "4"):
            project = _stored_model(stl, folder / f"{name}_{version}.mrcast", "2")

            def change(record: dict[str, Any], version: str = version) -> None:
                record["version"] = version

            _with_grid(project, OLD_GRID, change)
            projects[f"{name} {version}"] = project
    return projects


@pytest.fixture(scope="module")
def sound(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """As old, but no triangle was turned: the results are the same today."""
    return _stored(tmp_path_factory.mktemp("sound"), turned=0)


@pytest.fixture(scope="module")
def unrepaired(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """As old, but half of a box faces the wrong way, which the import does not turn today."""
    return _stored(tmp_path_factory.mktemp("unrepaired"), turned=24)


@pytest.fixture(scope="module")
def shared_edge(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Boxes that share an edge, with the grid and all warnings of the version before the import
    turned triangles of such bodies (issue #2560)."""
    folder = tmp_path_factory.mktemp("shared")
    stl, project = _boxes_sharing_an_edge(folder / "three.stl"), folder / "three.mrcast"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(model_readers, "orient_triangles", OrientedSurface)
        assert cli.main(["import", str(stl), "-o", str(project), "--unit", "mm"]) == cli.EXIT_OK
        assert cli.main(["analyze", str(project), *SPACING]) == cli.EXIT_OK
    _with_grid(project, LAST_GRID)
    return project


@pytest.fixture(scope="module")
def repeated(old: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The old project after a new analysis, which is stored after the old one."""
    project = tmp_path_factory.mktemp("repeated") / "two.mrcast"
    project.write_bytes(old.read_bytes())
    assert cli.main(["analyze", str(project), *SPACING]) == cli.EXIT_OK
    return project


def _record(project: Path) -> AnalysisRecord:
    return load_project(project).project.analyses[-1]


def _run(command: str, project: Path, capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    capsys.readouterr()
    assert cli.main([command, str(project)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    return captured.out, captured.err


def test_the_present_grid_is_made_of_turned_triangles() -> None:
    assert int(GENERATOR_VERSION) >= FIRST_TRIANGLE_REPAIR_GRID_VERSION


def test_only_an_old_grid_of_a_surface_with_turned_triangles_is_reported(
    old: Path, sound: Path, repeated: Path
) -> None:
    record = _record(old)
    assert record.version == ANALYSIS_VERSION  # no other notice stands for this one
    assert predates_triangle_repair(record)
    (warning,) = old_distance_analysis_warnings(record)
    assert warning.quantity == UNTURNED_TRIANGLES_QUANTITY
    assert "the feeding zones and their moduli" in warning.message
    # One notice names both causes (issue #2862).
    (both,) = old_distance_analysis_warnings(record.model_copy(update={"version": "4"}))
    assert (both.quantity, both.value) == (UNTURNED_TRIANGLES_QUANTITY, 4.0)

    assert record.modulus is not None
    new = _record(repeated)
    assert new.modulus is not None
    assert record.modulus.modulus_m is not None
    assert new.modulus.modulus_m is not None
    assert record.modulus.modulus_m < 0.9 * new.modulus.modulus_m
    for fine in (_record(sound), new, None):
        assert not predates_triangle_repair(fine)
        assert old_distance_analysis_warnings(fine) == ()


@pytest.mark.parametrize(
    ("version", "reported"),
    [
        ("1", True),
        ("16", True),
        # Turned at import, but not yet where bodies share an edge (issue #2560).
        ("17", True),
        (str(FIRST_TRIANGLE_REPAIR_GRID_VERSION - 1), True),
        (str(FIRST_TRIANGLE_REPAIR_GRID_VERSION), False),
        (str(FIRST_TRIANGLE_REPAIR_GRID_VERSION + 1), False),
        ("x", False),
        ("9" * 5000, False),
        (16, False),
    ],
)
def test_a_grid_version_is_compared_only_when_it_is_a_whole_number_as_text(
    old: Path, version: Any, reported: bool
) -> None:
    record = _record(old)
    grid = {**record.grid, "generator": {"version": version}}
    assert predates_triangle_repair(record.model_copy(update={"grid": grid})) == reported


@pytest.mark.parametrize("grid", [{}, {"generator": None}, {"generator": "16"}])
def test_a_grid_without_a_version_is_not_reported(old: Path, grid: dict[str, Any]) -> None:
    assert not predates_triangle_repair(_record(old).model_copy(update={"grid": grid}))


def test_a_warning_that_is_not_of_the_import_does_not_count(old: Path) -> None:
    record = _record(old)
    others = [w.model_copy(update={"quantity": "other"}) for w in record.warnings]
    assert not predates_triangle_repair(record.model_copy(update={"warnings": others}))


def test_info_asks_for_a_new_analysis(
    old: Path, sound: Path, repeated: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = _run("info", old, capsys)[0].splitlines()
    assert lines[lines.index(CLI_NOTE) - 1].startswith("  analysis: ")
    assert f"{STEP_6}not_set (analysis_needs_rerun)" in lines

    lines = _run("info", sound, capsys)[0].splitlines()
    assert not any(CAUSE in line for line in lines)
    assert f"{STEP_6}not_set (analysis_needs_rerun)" in lines  # its modulus method is older too

    lines = _run("info", repeated, capsys)[0].splitlines()
    assert CLI_NOTE not in lines
    named = f"{CLI_NOTE.partition('; run the')[0]}; analysis 2 is current"
    assert lines.count(named) == 1
    assert lines.index(named) < lines.index("analysis 2:")  # the old one is still in the file
    assert f"{STEP_6}done" in lines


def test_hot_spots_warn_first_about_the_old_analysis(
    old: Path, sound: Path, repeated: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = old.read_bytes()
    warning = _run("hot-spots", old, capsys)[1].splitlines()[0]
    assert warning.startswith(HOT_SPOTS_NOTE)
    assert warning.endswith("run the analysis again (mrf analyze)")
    assert old.read_bytes() == before
    for fine in (sound, repeated):
        assert HOT_SPOTS_NOTE not in _run("hot-spots", fine, capsys)[1]


def test_the_report_has_a_note_at_the_old_analysis_only(
    old: Path, sound: Path, repeated: Path
) -> None:
    named = (
        f"{NOTE.partition('; run the')[0]}; analysis 2 is current; repair the orientation in CAD "
        "only if that one still asks for it"
    )
    for project, count, note in (
        (old, 1, REPORT_NOTE),
        (sound, 0, REPORT_NOTE),
        (repeated, 1, named),
    ):
        row = f"<th>Analysis note</th><td>{note}</td>"
        for fmt in ("html", "pdf"):
            report = render_loaded_report_html(load_project(project), "0" * 64, fmt)
            assert report.count(CAUSE) == count
            if fmt == "html":
                assert report.count(row) == count
                second = report.partition('<h2 id="analysis-2">')[2]
                assert bool(second) == (project == repeated)
                assert CAUSE not in second


def test_step_6_is_not_done_with_the_old_analysis_alone(
    old: Path, sound: Path, repeated: Path
) -> None:
    def step_6(project: Path) -> tuple[StepState, StepReason | None]:
        status = workflow_status(load_project(project))[WorkflowStep.MODULUS_ANALYSIS - 1]
        assert status.step is WorkflowStep.MODULUS_ANALYSIS
        return status.state, status.reason

    assert step_6(old) == (StepState.NOT_SET, StepReason.ANALYSIS_NEEDS_RERUN)
    assert step_6(sound) == (StepState.NOT_SET, StepReason.ANALYSIS_NEEDS_RERUN)
    assert step_6(repeated) == (StepState.DONE, None)


@pytest.fixture
def polish(qapp: "QApplication") -> Iterator[None]:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import ensure_translation_binary

    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    qapp.installTranslator(translator)
    yield
    qapp.removeTranslator(translator)


def _panel_texts(project: Path) -> tuple[str, str]:
    """What the distance field panel says about the last analysis, and the zones panel lists."""
    from functools import partial

    from mrfoundry.app.feeding_zone_panel import FeedingZonePanel
    from mrfoundry.app.field_analysis import ShownAnalysis
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.workflow import (
        analyze_hot_spots,
        import_casting_model_from_project,
        load_distance_field,
    )

    loaded = load_project(project)
    record = loaded.project.analyses[-1]
    field = load_distance_field(loaded, record)
    shown = ShownAnalysis.from_record(record, field)
    panel, zones = FieldPanel(), FeedingZonePanel()
    panel.set_result(shown)
    zones.warning_text = partial(panel.warning_message)
    mesh = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    # As main_window_zones gives them to the panel.
    warnings = (*old_distance_analysis_warnings(shown.record), *shown.warnings)
    zones.set_analysis(analyze_hot_spots(field, mesh), warnings)
    return panel.info_text(), zones.warnings_text()


@pytest.mark.gui
def test_both_panels_ask_for_a_new_analysis(
    qapp: "QApplication", old: Path, sound: Path, repeated: Path
) -> None:
    info, zones = _panel_texts(old)
    assert f"Stored {CAUSE}" in info
    assert "• The analysis was stored before mrFOUNDRY turned triangles" in zones.splitlines()[1]
    for fine in (sound, repeated):
        info, zones = _panel_texts(fine)
        assert CAUSE not in info
        assert "before mrFOUNDRY turned triangles" not in zones


@pytest.mark.gui
def test_the_texts_are_translated(qapp: "QApplication", polish: None, old: Path) -> None:
    info, zones = _panel_texts(old)
    assert "Zapisano, zanim program zaczął odwracać przy imporcie trójkąty" in info
    assert "Analizę zapisano, zanim mrFOUNDRY zaczął odwracać przy imporcie trójkąty" in zones


# -- the advice of the stored warnings (issue #2774) -------------------------------------

REPAIR_ADVICE = ("repair the orientation", "repair the model", "not consistently oriented")
GAP = "odies of the model that touch or overlap meet in a sharp notch"
TURNED = ImportWarning(ImportWarningCode.TRIANGLES_TURNED, "turned")


def _asks_for_a_repair(text: str) -> bool:
    return any(advice in text.lower() for advice in REPAIR_ADVICE)


def test_hot_spots_leave_out_the_warnings_that_a_new_analysis_makes_needless(
    old: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, err = _run("hot-spots", old, capsys)
    warnings = err.splitlines()
    assert warnings[0].startswith(HOT_SPOTS_NOTE)
    assert not _asks_for_a_repair(err)
    assert GAP in warnings[1]  # it can have another cause
    assert "was turned to match" in err  # of reading the model now
    assert f"warnings: {len(warnings)}" in out.splitlines()


def test_bodies_that_share_an_edge_get_the_notice_and_no_advice_to_repair(
    shared_edge: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = _record(shared_edge)
    assert predates_triangle_repair(record)
    stored = {w.quantity: w.message for w in record.warnings}
    assert "surface_orientation" in stored
    assert _asks_for_a_repair(stored["unresolved_surface_fraction"])
    err = _run("hot-spots", shared_edge, capsys)[1]
    assert err.startswith(HOT_SPOTS_NOTE)
    assert "was turned to match" in err
    assert not _asks_for_a_repair(err)
    # Thin walls can cause this one too, so it stays.
    assert "has no voxel inside the solid" in err
    assert "the triangles that faced the wrong way can be the cause" in err


def test_hot_spots_keep_the_advice_when_the_import_cannot_turn_the_triangles(
    unrepaired: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = _record(unrepaired)
    assert predates_triangle_repair(record)
    err = _run("hot-spots", unrepaired, capsys)[1]
    assert err.startswith(HOT_SPOTS_NOTE)
    for warning in record.warnings:
        assert f"warning: {warning.message}" in err.splitlines()
    assert _asks_for_a_repair(err)


def test_only_warnings_about_the_orientation_are_left_out(old: Path, repeated: Path) -> None:
    record = _record(old)
    kept = without_unturned_triangles(record.warnings, record, [TURNED])
    assert [w.quantity for w in kept] == ["body_gap_width"]

    def warning(quantity: str, code: str = "out_of_range", value: float | None = None) -> Any:
        return AnalysisWarning(code=code, message="m", quantity=quantity, value=value)

    others = (
        warning("import", "implausible_size"),
        warning("modulus_reference_volume", value=-1.0),  # more overlap than volume
        warning("modulus_volume_counted_undetermined_cells"),
        warning("unresolved_surface_fraction", value=0.2),
    )
    assert without_unturned_triangles(others, record, [TURNED]) == others

    for quantity in ("surface_orientation", "modulus_unattributed_surface_unknown_orientation"):
        assert without_unturned_triangles([warning(quantity)], record, [TURNED]) == ()

    unknown = warning("surface_bodies", "low_confidence")
    assert without_unturned_triangles([unknown], record, [TURNED]) == ()
    # The triangles are not turned now, or the analysis has no notice.
    assert without_unturned_triangles([unknown], record, []) == (unknown,)
    assert without_unturned_triangles([unknown], _record(repeated), [TURNED]) == (unknown,)
    assert without_unturned_triangles([unknown], None, [TURNED]) == (unknown,)


@pytest.fixture
def open_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[Path], "MainWindow"]]:
    """Opens a project, shows its first analysis and finds the hot spots in it."""
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def finish(window: "MainWindow") -> None:
        deadline = time.monotonic() + 120.0
        while window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            qapp.processEvents()
            time.sleep(0.001)

    def open_project(project: Path) -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en", view_3d=False)
        windows.append(window)
        assert window.open_project(project)
        finish(window)
        assert window.show_stored_analysis(0)
        assert window.find_hot_spots()
        finish(window)
        return window

    yield open_project
    for window in windows:
        dispose_window(qapp, window)


@pytest.mark.gui
def test_the_window_leaves_out_the_same_warnings(
    open_window: Callable[[Path], "MainWindow"], old: Path, unrepaired: Path
) -> None:
    window = open_window(old)
    field, zones = window.field_panel.warnings_text(), window.feeding_zone_panel.warnings_text()
    assert f"Stored {CAUSE}" in window.field_panel.info_text()
    assert len(field.splitlines()) == 2
    assert GAP in field
    assert "• The analysis was stored before mrFOUNDRY turned triangles" in zones.splitlines()[1]
    assert GAP in zones
    assert not _asks_for_a_repair(field + zones)
    # The lines about the volume still come from all stored warnings.
    assert "Volume V: counted in whole voxels" in window.field_panel.info_text()

    window = open_window(unrepaired)
    field, zones = window.field_panel.warnings_text(), window.feeding_zone_panel.warnings_text()
    assert len(field.splitlines()) == 1 + len(_record(unrepaired).warnings)
    assert _asks_for_a_repair(field)
    assert _asks_for_a_repair(zones)


def _warning_counts(window: "MainWindow", row: int) -> tuple[int, int, int]:
    """The warnings that the Distance field panel lists, and the counts of the other two places."""
    listed = sum(line.startswith("• ") for line in window.field_panel.warnings_text().splitlines())
    in_status_bar = re.search(r"warnings: (\d+)\.", window.statusBar().currentMessage())
    assert in_status_bar is not None
    return listed, int(in_status_bar[1]), int(window.project_panel.row_texts(row)[4])


@pytest.mark.gui
def test_the_status_bar_and_the_project_panel_count_the_listed_warnings(
    open_window: Callable[[Path], "MainWindow"],
    old: Path,
    sound: Path,
    unrepaired: Path,
    repeated: Path,
) -> None:
    """Issue #2861: the two counts still had the warnings that the panel leaves out."""
    from mrfoundry.app.main_window_analysis import AnalysisFailure

    window = open_window(old)
    assert len(_record(old).warnings) > 1
    assert _warning_counts(window, 0) == (1, 1, 1)

    # The sentence about an earlier analysis, after a later one that failed (issue #2848).
    window._analysis_failure = AnalysisFailure.NOT_FINISHED
    window.statusBar().showMessage(window.status_text())
    assert "The window shows the earlier stored analysis" in window.statusBar().currentMessage()
    assert _warning_counts(window, 0) == (1, 1, 1)

    # Listing the project again, as after a save, keeps the number.
    assert window._loaded_project is not None
    window._refresh_project(window._loaded_project)
    assert _warning_counts(window, 0) == (1, 1, 1)

    # Every row has its own number, not only the analysis shown.
    window = open_window(repeated)
    assert _warning_counts(window, 0) == (1, 1, 1)
    new = len(_record(repeated).warnings)
    assert window.project_panel.row_texts(1)[4] == str(new)
    assert window.show_stored_analysis(1)
    assert _warning_counts(window, 1) == (new, new, new)

    # Without the notice, or when the import cannot turn the triangles, all of them count.
    for project in (sound, unrepaired):
        stored = len(_record(project).warnings)
        assert _warning_counts(open_window(project), 0) == (stored, stored, stored)


@pytest.mark.gui
def test_the_project_panel_counts_for_the_model_opened_last(
    qapp: "QApplication", open_window: Callable[[Path], "MainWindow"], old: Path, unrepaired: Path
) -> None:
    """The import warnings of the project before must not change the numbers of the next one."""
    window = open_window(old)
    for project, count in ((unrepaired, len(_record(unrepaired).warnings)), (old, 1)):
        assert window.open_project(project)
        deadline = time.monotonic() + 120.0
        while window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            qapp.processEvents()
            time.sleep(0.001)
        assert window.project_panel.row_texts(0)[4] == str(count)


@pytest.mark.gui
def test_the_field_panel_does_not_say_that_there_were_no_warnings(
    qapp: "QApplication", old: Path
) -> None:
    from mrfoundry.app.field_analysis import ShownAnalysis
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.workflow import load_distance_field

    loaded = load_project(old)
    record = loaded.project.analyses[0]
    warnings = [w for w in record.warnings if w.quantity != "body_gap_width"]
    record = record.model_copy(update={"warnings": warnings})
    shown = ShownAnalysis.from_record(record, load_distance_field(loaded, record))
    panel = FieldPanel()
    panel.set_result(shown, [TURNED])
    assert panel.warnings_text() == ""
    panel.set_result(shown)
    assert len(panel.warnings_text().splitlines()) == 1 + len(warnings)

    # This one can have another cause, so it stays, but not with advice about a left out warning.
    unresolved = AnalysisWarning(
        code="out_of_range", message="m", quantity="unresolved_surface_fraction", value=0.059
    )
    assert "If another warning says" in panel.warning_message(unresolved)
    panel.set_result(shown, [TURNED])
    text = panel.warning_message(unresolved)
    assert "5.9 %" in text
    assert "run the analysis again first" in text
    assert "another warning" not in text


# -- the reason of step 6 and the mark in the project panel (issue #2769) ---------------

STEP_6_REASON = (
    "No stored analysis fits the current model and modulus method; run the analysis again."
)
MODULUS_NOTE = f"Stored {CAUSE}the modulus can be wrong. Run the analysis again."
MODULUS_NOTE_PL = (
    "Zapisano, zanim program zaczął odwracać przy imporcie trójkąty o złej orientacji; "
    "moduł może być błędny. Uruchom analizę ponownie."
)


OLDER_METHOD = f"Computed with an older modulus method (v{OLD_MODULUS}, "


def _older_method(record: AnalysisRecord) -> AnalysisRecord:
    assert record.modulus is not None
    modulus = record.modulus.model_copy(update={"version": OLD_MODULUS})
    return record.model_copy(update={"modulus": modulus})


@pytest.mark.gui
def test_step_6_gives_its_only_reason_for_the_old_analysis(
    qapp: "QApplication", old: Path, sound: Path, repeated: Path
) -> None:
    """The modulus method is older too, so the triangles are never the only cause (issue #2855)."""
    from mrfoundry.app.workflow_steps_panel import WorkflowStepsPanel

    panel = WorkflowStepsPanel()
    for project, reason in ((old, STEP_6_REASON), (sound, STEP_6_REASON), (repeated, "")):
        panel.set_project(load_project(project))
        assert panel.row_texts(WorkflowStep.MODULUS_ANALYSIS)[2] == reason


@pytest.mark.gui
def test_the_project_panel_marks_the_modulus_of_the_old_analysis_only(
    qapp: "QApplication", old: Path, sound: Path, repeated: Path
) -> None:
    from mrfoundry.app.project_panel import ProjectPanel

    panel = ProjectPanel()
    panel.set_project(load_project(repeated).project, repeated)
    assert panel.row_texts(0)[MODULUS_COLUMN].endswith(" ⚠")
    assert "⚠" not in panel.row_texts(1)[MODULUS_COLUMN]
    record = _record(old)
    # Its modulus method is older too: one sign, two notices, and only the last asks for a new
    # analysis (issue #3254).
    assert panel.modulus_cell_text(record).count("⚠") == 1
    method, triangles = panel.modulus_tool_tip(record).splitlines()[1:]
    assert method.startswith(OLDER_METHOD)
    assert method.endswith(").")
    assert triangles == MODULUS_NOTE
    assert panel.modulus_tool_tip(_record(sound)).splitlines()[1:] == [
        f"{method[:-1]}; run the analysis again."
    ]

    # Without a modulus there is nothing to mark.
    assert panel.modulus_notices(record.model_copy(update={"modulus": None})) == []


@pytest.mark.gui
def test_a_screen_reader_gets_the_mark_at_the_cell_that_the_arrow_keys_reach(
    qapp: "QApplication", repeated: Path
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QAccessible
    from PySide6.QtTest import QTest

    from mrfoundry.app.project_panel import ProjectPanel

    panel = ProjectPanel()
    project = load_project(repeated).project
    analyses = [*project.analyses, _older_method(project.analyses[1])]
    panel.set_project(project.model_copy(update={"analyses": analyses}), repeated)
    tree = panel.analyses_list
    assert tree.focusPolicy() & Qt.FocusPolicy.TabFocus == Qt.FocusPolicy.TabFocus
    interface = QAccessible.queryAccessibleInterface(tree)

    def spoken(row: int, column: int) -> str:
        cell = interface.child((row + 1) * tree.columnCount() + column)  # the header comes first
        assert cell.text(QAccessible.Text.Name) == panel.row_texts(row)[column]
        return str(cell.text(QAccessible.Text.Description))

    second = tree.topLevelItem(1)
    assert second is not None
    tree.setCurrentItem(second)
    QTest.keyClick(tree, Qt.Key.Key_Up)
    assert (tree.currentIndex().row(), tree.currentIndex().column()) == (0, 0)
    for column in (0, MODULUS_COLUMN):
        assert spoken(1, column) == ""
        assert spoken(2, column).startswith(OLDER_METHOD)
        method = spoken(2, column).removesuffix("; run the analysis again.")
        assert spoken(0, column) == f"{method}.\n{MODULUS_NOTE}"


@pytest.mark.gui
def test_the_mark_follows_a_language_switch(qapp: "QApplication", old: Path) -> None:
    from PySide6.QtCore import Qt, QTranslator

    from mrfoundry.app.languages import ensure_translation_binary
    from mrfoundry.app.project_panel import ProjectPanel

    panel = ProjectPanel()
    panel.set_project(load_project(old).project, old)

    def shown() -> tuple[str, str]:
        qapp.processEvents()
        item = panel.analyses_list.topLevelItem(0)
        assert item is not None
        return (
            item.toolTip(MODULUS_COLUMN).splitlines()[-1],
            item.data(0, Qt.ItemDataRole.AccessibleDescriptionRole).splitlines()[-1],
        )

    english = (MODULUS_NOTE, MODULUS_NOTE)
    assert shown() == english
    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    qapp.installTranslator(translator)
    try:
        assert shown() == (MODULUS_NOTE_PL, MODULUS_NOTE_PL)
        assert panel.row_texts(0)[MODULUS_COLUMN].endswith(" ⚠")
    finally:
        qapp.removeTranslator(translator)
    assert shown() == english


# -- the convergence check of such an analysis (issue #2908) ------------------------------


TURNED_TEXT = f"{TURNED_CONVERGENCE_NOTE[0].upper()}{TURNED_CONVERGENCE_NOTE[1:]}."
NEW_FIELDS_TEXT = f"{CONVERGENCE_NOTE[0].upper()}{CONVERGENCE_NOTE[1:]}."


def _check(project: Path, capsys: pytest.CaptureFixture[str]) -> tuple[list[str], list[str]]:
    capsys.readouterr()
    command = ["hot-spots", str(project), "--convergence", "--riser-zone", "1"]
    assert cli.main(command) == cli.EXIT_OK
    captured = capsys.readouterr()
    return captured.out.splitlines(), captured.err.splitlines()


def _after(lines: list[str], start: str) -> str:
    """The line after the only one that starts with ``start``."""
    (index,) = (i for i, line in enumerate(lines) if line.startswith(start))
    return lines[index + 1]


@pytest.mark.parametrize("version", ["5", "4"])
def test_the_check_of_turned_triangles_says_that_its_result_is_about_another_shape(
    arms: dict[str, Path], version: str, capsys: pytest.CaptureFixture[str]
) -> None:
    out, err = _check(arms[f"turned {version}"], capsys)
    # The list has two hot spots, and the check calls the only one of today converged.
    assert "zones: 2" in out
    assert "hot spots: 1 at h, 1 at h/2, 1 matched" in out
    assert any(line.startswith("result: converged") for line in out)
    assert _after(out, "result: ") == f"result note: {TURNED_CONVERGENCE_NOTE}"
    assert _after([*out, ""], "route result: ") == f"route result note: {TURNED_CONVERGENCE_NOTE}"
    assert err.count(f"note: {TURNED_CONVERGENCE_NOTE}") == 1
    # The note about a field of version 4 stays, also at the end.
    assert (out[-1] == f"convergence note: {CONVERGENCE_NOTE}") == (version == "4")
    assert err.count(f"note: {CONVERGENCE_NOTE}") == (version == "4")


@pytest.mark.parametrize("version", ["5", "4"])
def test_the_check_of_a_sound_old_analysis_has_no_note_about_the_shape(
    arms: dict[str, Path], version: str, capsys: pytest.CaptureFixture[str]
) -> None:
    out, err = _check(arms[f"sound {version}"], capsys)
    assert not [line for line in out + err if TURNED_CONVERGENCE_NOTE in line]
    assert (out[-1] == f"convergence note: {CONVERGENCE_NOTE}") == (version == "4")


def test_no_note_about_the_shape_without_the_check_or_with_a_new_analysis(
    arms: dict[str, Path], unrepaired: Path, repeated: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert TURNED_CONVERGENCE_NOTE not in "".join(_run("hot-spots", arms["turned 5"], capsys))
    for project in (repeated, unrepaired):  # the import still cannot turn those of the second
        out, err = _check(project, capsys)
        assert not [line for line in out + err if TURNED_CONVERGENCE_NOTE in line]


def _checked_window(window: "MainWindow", qapp: "QApplication") -> tuple[list[str], list[str]]:
    """The lines of the check and of the comparison of the routes to zone 1."""

    def finish(started: bool) -> None:
        assert started
        deadline = time.monotonic() + 120.0
        while window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            qapp.processEvents()
            time.sleep(0.001)

    panel = window.feeding_zone_panel
    finish(window.check_hot_spot_convergence())
    panel.zone_table.selectRow(0)
    finish(window.find_feeding_routes())
    return panel.convergence_text().splitlines(), panel.route_comparison_text().splitlines()


@pytest.mark.gui
def test_the_panel_says_the_same_as_the_command(
    qapp: "QApplication", open_window: Callable[[Path], "MainWindow"], arms: dict[str, Path]
) -> None:
    window = open_window(arms["turned 5"])
    check, routes = _checked_window(window, qapp)
    assert "position converged" in next(line for line in check if line.startswith("Result: "))
    assert _after(check, "Result: ") == TURNED_TEXT
    assert _after(routes, "Result: ") == TURNED_TEXT
    assert NEW_FIELDS_TEXT not in check + routes
    window.set_language("pl")
    text = window.feeding_zone_panel.convergence_text()
    assert "\nImport odwraca teraz trójkąty o złej orientacji" in text
    window.set_language("en")  # the language is that of the application

    check, routes = _checked_window(open_window(arms["turned 4"]), qapp)
    for lines in (check, routes):
        assert _after(lines, "Result: ") == TURNED_TEXT
        assert NEW_FIELDS_TEXT in lines


@pytest.mark.gui
def test_the_panel_has_no_note_about_the_shape_for_a_sound_old_analysis(
    qapp: "QApplication", open_window: Callable[[Path], "MainWindow"], arms: dict[str, Path]
) -> None:
    for version in ("5", "4"):
        check, routes = _checked_window(open_window(arms[f"sound {version}"]), qapp)
        assert TURNED_TEXT not in check + routes
        assert (NEW_FIELDS_TEXT in check) == (version == "4")
