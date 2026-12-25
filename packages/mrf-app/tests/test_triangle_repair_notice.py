"""An analysis from before the import turned triangles is not shown as current (issue #2752).

The stored project is made as an older version made it: the import leaves the turned triangle, so
the overlap of the two invented boxes is empty in the grid.
"""

import json
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.app import cli
from mrfoundry.app.analysis_version_text import (
    FIRST_TRIANGLE_REPAIR_GRID_VERSION,
    OLD_DISTANCE_ANALYSIS_QUANTITY,
    UNTURNED_TRIANGLES_QUANTITY,
    old_distance_analysis_warnings,
    predates_triangle_repair,
)
from mrfoundry.app.report_export import render_loaded_report_html
from mrfoundry.app.workflow_status import StepReason, StepState, WorkflowStep, workflow_status
from mrfoundry.geometry import model_readers
from mrfoundry.geometry.triangle_orientation import OrientedSurface
from mrfoundry.mesh import GENERATOR_VERSION
from mrfoundry.project import AnalysisRecord, LoadedProject, load_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

OLD_GRID = str(FIRST_TRIANGLE_REPAIR_GRID_VERSION - 1)
SPACING = ["--spacing-mm", "4"]
CAUSE = "before the program turned triangles that face the wrong way at import; "
NOTE = (
    f"stored {CAUSE}the modulus, the hot spots and the necks can be wrong; run the analysis again"
)
CLI_NOTE = f"  analysis note: {NOTE} (mrf analyze)"
HOT_SPOTS_NOTE = "warning: the analysis was stored before mrFOUNDRY turned triangles"
STEP_6 = "workflow step 6 modulus_analysis: "
MODULUS_COLUMN = 3


def _boxes(target: Path, *, turned: bool) -> Path:
    first = trimesh.creation.box((100.0, 60.0, 40.0)).subdivide()
    second = trimesh.creation.box((60.0, 60.0, 40.0)).subdivide()
    second.apply_translation((60.0, 0.0, 30.0))
    faces = np.array(first.faces)
    if turned:
        faces[0] = faces[0][::-1]
    first = trimesh.Trimesh(first.vertices, faces, process=False)
    both = trimesh.util.concatenate([first, second])
    assert isinstance(both, trimesh.Trimesh)
    both.export(target)
    return target


def _with_grid_version(project: Path, version: Any) -> None:
    with zipfile.ZipFile(project) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    data = json.loads(members["project.json"])
    data["analyses"][0]["grid"]["generator"]["version"] = version
    members["project.json"] = json.dumps(data).encode()
    with zipfile.ZipFile(project, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)


def _stored(folder: Path, *, turned: bool) -> Path:
    """The boxes, imported and analyzed without turning triangles, on a grid of version 16."""
    stl, project = _boxes(folder / "two.stl", turned=turned), folder / "two.mrcast"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(model_readers, "orient_triangles", OrientedSurface)
        assert cli.main(["import", str(stl), "-o", str(project), "--unit", "mm"]) == cli.EXIT_OK
        assert cli.main(["analyze", str(project), *SPACING]) == cli.EXIT_OK
    _with_grid_version(project, OLD_GRID)
    return project


@pytest.fixture(scope="module")
def old(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _stored(tmp_path_factory.mktemp("turned"), turned=True)


@pytest.fixture(scope="module")
def sound(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """As old, but no triangle was turned: the results are the same today."""
    return _stored(tmp_path_factory.mktemp("sound"), turned=False)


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
    both = old_distance_analysis_warnings(record.model_copy(update={"version": "4"}))
    assert [w.quantity for w in both] == [
        OLD_DISTANCE_ANALYSIS_QUANTITY,
        UNTURNED_TRIANGLES_QUANTITY,
    ]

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
        ("17", False),
        ("18", False),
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
    assert f"{STEP_6}done" in lines

    lines = _run("info", repeated, capsys)[0].splitlines()
    assert lines.count(CLI_NOTE) == 1
    assert lines.index(CLI_NOTE) < lines.index("analysis 2:")  # the old one is still in the file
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
    row = f"<th>Analysis note</th><td>{NOTE}</td>"
    for project, count in ((old, 1), (sound, 0), (repeated, 1)):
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
    assert step_6(sound) == (StepState.DONE, None)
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


# -- the reason of step 6 and the mark in the project panel (issue #2769) ---------------

STEP_6_TRIANGLES = (
    "Analysis stored before the import turned triangles facing the wrong way; run it again."
)
STEP_6_OTHER = (
    "No stored analysis fits the current model and modulus method; run the analysis again."
)
STEP_6_TRIANGLES_PL = (
    "Analizę zapisano, zanim import zaczął odwracać trójkąty o złej orientacji; "
    "uruchom ją ponownie."
)
MODULUS_NOTE = f"Stored {CAUSE}the modulus can be wrong. Run the analysis again."
MODULUS_NOTE_PL = (
    "Zapisano, zanim program zaczął odwracać przy imporcie trójkąty o złej orientacji; "
    "moduł może być błędny. Uruchom analizę ponownie."
)


def _step_6_reason(loaded: LoadedProject) -> str:
    from mrfoundry.app.workflow_steps_panel import WorkflowStepsPanel

    panel = WorkflowStepsPanel()
    panel.set_project(loaded)
    return panel.row_texts(WorkflowStep.MODULUS_ANALYSIS)[2]


def _with_analyses(loaded: LoadedProject, *records: AnalysisRecord) -> LoadedProject:
    project = loaded.project.model_copy(update={"analyses": list(records)})
    return replace(loaded, project=project)


def _older_method(record: AnalysisRecord) -> AnalysisRecord:
    assert record.modulus is not None
    modulus = record.modulus.model_copy(update={"version": "1"})
    return record.model_copy(update={"modulus": modulus})


def _other_model(record: AnalysisRecord) -> AnalysisRecord:
    model = record.input_model.model_copy(update={"sha256": "0" * 64})
    return record.model_copy(update={"input_model": model})


@pytest.mark.gui
def test_the_reason_of_step_6_names_the_triangles_only_when_they_are_the_cause(
    qapp: "QApplication", old: Path, sound: Path, repeated: Path
) -> None:
    loaded = load_project(old)
    record = _record(old)
    assert _step_6_reason(loaded) == STEP_6_TRIANGLES
    # Another outdated analysis next to it changes nothing, also one of today's grid.
    today = _older_method(_record(repeated))
    assert not predates_triangle_repair(today)
    both = _with_analyses(loaded, record, _older_method(record), _other_model(record), today)
    assert _step_6_reason(both) == STEP_6_TRIANGLES

    # The analysis would not count with turned triangles either: the reason stays as it was.
    for change in (_older_method, _other_model):
        assert _step_6_reason(_with_analyses(loaded, change(record))) == STEP_6_OTHER
    fine = load_project(sound)
    assert _step_6_reason(_with_analyses(fine, _older_method(_record(sound)))) == STEP_6_OTHER

    assert _step_6_reason(fine) == ""
    assert _step_6_reason(load_project(repeated)) == ""
    assert _step_6_reason(_with_analyses(loaded)) == ""


@pytest.mark.gui
def test_the_reason_of_step_6_follows_the_shown_project(qapp: "QApplication", old: Path) -> None:
    from mrfoundry.app.workflow_steps_panel import WorkflowStepsPanel

    loaded = load_project(old)
    panel = WorkflowStepsPanel()
    for shown, reason in (
        (loaded, STEP_6_TRIANGLES),
        (_with_analyses(loaded, _older_method(_record(old))), STEP_6_OTHER),
        (loaded, STEP_6_TRIANGLES),
        (None, ""),
    ):
        panel.set_project(shown)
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
    assert panel.modulus_tool_tip(record).splitlines()[1:] == [MODULUS_NOTE]
    assert len(panel.modulus_tool_tip(_record(sound)).splitlines()) == 1

    # Both causes: one sign, two notices.
    both = _older_method(record)
    assert panel.modulus_cell_text(both).count("⚠") == 1
    notices = panel.modulus_tool_tip(both).splitlines()[1:]
    assert notices[0].startswith("Computed with an older modulus method (v1, ")
    assert notices[1:] == [MODULUS_NOTE]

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
    outdated = _older_method(project.analyses[1])
    analyses = [*project.analyses, outdated, _older_method(project.analyses[0])]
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
        assert spoken(0, column) == MODULUS_NOTE
        assert spoken(1, column) == ""
        assert spoken(2, column).startswith("Computed with an older modulus method (v1, ")
        assert spoken(3, column) == f"{spoken(2, column)}\n{MODULUS_NOTE}"


@pytest.mark.gui
def test_the_reason_and_the_mark_follow_a_language_switch(qapp: "QApplication", old: Path) -> None:
    from PySide6.QtCore import Qt, QTranslator

    from mrfoundry.app.languages import ensure_translation_binary
    from mrfoundry.app.project_panel import ProjectPanel
    from mrfoundry.app.workflow_steps_panel import WorkflowStepsPanel

    loaded = load_project(old)
    steps, panel = WorkflowStepsPanel(), ProjectPanel()
    steps.set_project(loaded)
    panel.set_project(loaded.project, old)

    def shown() -> tuple[str, str, str]:
        qapp.processEvents()
        item = panel.analyses_list.topLevelItem(0)
        assert item is not None
        return (
            steps.row_texts(WorkflowStep.MODULUS_ANALYSIS)[2],
            item.toolTip(MODULUS_COLUMN).splitlines()[-1],
            item.data(0, Qt.ItemDataRole.AccessibleDescriptionRole),
        )

    english = (STEP_6_TRIANGLES, MODULUS_NOTE, MODULUS_NOTE)
    assert shown() == english
    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    qapp.installTranslator(translator)
    try:
        assert shown() == (STEP_6_TRIANGLES_PL, MODULUS_NOTE_PL, MODULUS_NOTE_PL)
        assert panel.row_texts(0)[MODULUS_COLUMN].endswith(" ⚠")
    finally:
        qapp.removeTranslator(translator)
    assert shown() == english
