"""The notice about an old analysis names the current one of the same project (#2775, #2903).

One small project with two analyses is made once; the tests give its entries the versions that an
older or a newer program stored. The model is invented.
"""

import json
import re
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import trimesh

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.modulus import MODULUS_METHOD_VERSION
from mrfoundry.app import cli
from mrfoundry.app.report_export import render_loaded_report_html
from mrfoundry.app.workflow_status import (
    StepState,
    WorkflowStep,
    checked_field_analysis,
    current_analyses,
    current_field_analysis,
    workflow_status,
)
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode
from mrfoundry.mesh import GRID_CHECKS_VERSION
from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_QUANTITY
from mrfoundry.project import AnalysisWarning, load_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.usefixtures("child_jobs_in_thread")

OLD, OLD_MODULUS, OLD_GRID = "5", "9", "16"
VERSIONS = f"(v{OLD}, current v{ANALYSIS_VERSION})"
MODULUS_VERSIONS = f"(v{OLD_MODULUS}, current v{MODULUS_METHOD_VERSION})"
AGAIN = "un the analysis again"
SKIPPED = "stored no distance field (it was run with --no-field)"
NEW_ONE = "for the hot spots of a new analysis, run 'mrf analyze' without --no-field"

Edit = Callable[[dict[str, Any]], None]


def _current(_record: dict[str, Any]) -> None:
    """The entry stays as this program stored it."""


def _old(record: dict[str, Any]) -> None:
    record["version"] = OLD
    record["modulus"]["version"] = OLD_MODULUS


def _old_modulus(record: dict[str, Any]) -> None:
    record["modulus"]["version"] = OLD_MODULUS


def _old_distance(record: dict[str, Any]) -> None:
    """Step 6 counts it as current, but its field gets the notice about an older one."""
    record["version"] = OLD


def _newer(record: dict[str, Any]) -> None:
    record["version"] = str(int(ANALYSIS_VERSION) + 1)
    record["modulus"]["version"] = str(int(MODULUS_METHOD_VERSION) + 1)


def _unturned(record: dict[str, Any]) -> None:
    record["grid"]["generator"]["version"] = OLD_GRID
    code = ImportWarningCode.INCONSISTENT_WINDING.value
    record["warnings"].append({"code": code, "message": "turned", "quantity": "import"})


def _old_and_unturned(record: dict[str, Any]) -> None:
    _old(record)
    _unturned(record)


def _unchecked(record: dict[str, Any]) -> None:
    """As stored before the checks of the voxel grid had a version (issue #2678)."""
    del record["grid"]["generation"]["checks_version"]


def _fewer_checks(record: dict[str, Any]) -> None:
    record["grid"]["generation"]["checks_version"] = str(int(GRID_CHECKS_VERSION) - 1)


def _old_modulus_unchecked(record: dict[str, Any]) -> None:
    _old_modulus(record)
    _unchecked(record)


def _newer_modulus(record: dict[str, Any]) -> None:
    record["modulus"]["version"] = str(int(MODULUS_METHOD_VERSION) + 1)


def _other_size_unchecked(record: dict[str, Any]) -> None:
    record["spacing_m"] = [edge / 1000.0 for edge in record["spacing_m"]]
    _unchecked(record)


def _no_field(record: dict[str, Any]) -> None:
    record["results_file"] = None


def _other_model(record: dict[str, Any]) -> None:
    record["input_model"]["sha256"] = "a" * 64


@pytest.fixture(scope="module")
def analyzed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A box with two current analyses."""
    folder = tmp_path_factory.mktemp("analyzed")
    stl, project = folder / "box.stl", folder / "box.mrcast"
    trimesh.creation.box((60.0, 40.0, 30.0)).export(stl)
    assert cli.main(["import", str(stl), "-o", str(project), "--unit", "mm"]) == cli.EXIT_OK
    for spacing in ("4", "5"):
        assert cli.main(["analyze", str(project), "--spacing-mm", spacing]) == cli.EXIT_OK
    return project


@pytest.fixture
def make(analyzed: Path, tmp_path: Path) -> Callable[..., Path]:
    """Makes the project with one edit for each of its first analyses; the others are dropped."""

    def project(*edits: Edit) -> Path:
        with zipfile.ZipFile(analyzed) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        data = json.loads(members["project.json"])
        data["analyses"] = data["analyses"][: len(edits)]
        for record, edit in zip(data["analyses"], edits, strict=True):
            edit(record)
        kept = {record["results_file"] for record in data["analyses"]}
        members["project.json"] = json.dumps(data).encode()
        target = tmp_path / "box.mrcast"
        with zipfile.ZipFile(target, "w") as archive:
            for name, content in members.items():
                if not name.startswith("results/") or name in kept:
                    archive.writestr(name, content)
        return target

    return project


Make = Callable[..., Path]


def _hot_spots(
    project: Path, capsys: pytest.CaptureFixture[str], *options: str
) -> tuple[list[str], list[str]]:
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), *options]) == cli.EXIT_OK
    captured = capsys.readouterr()
    return captured.out.splitlines(), captured.err.splitlines()


def _step_6(project: Path) -> StepState:
    return workflow_status(load_project(project))[WorkflowStep.MODULUS_ANALYSIS - 1].state


@pytest.mark.parametrize("old", [_old, _unturned, _old_and_unturned])
def test_the_command_keeps_the_last_analysis_and_names_the_current_one(
    make: Make, old: Edit, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make(_current, old)
    assert _step_6(project) is StepState.DONE
    out, err = _hot_spots(project, capsys)
    assert "(analysis 2, geometric method)" in out[0]
    assert err[0].startswith("warning: ")
    assert err[0].endswith("can be wrong; analysis 1 is current; use --analysis 1")
    assert not any(AGAIN in line for line in err)
    assert f"warnings: {len(err)}" in out

    # The advice leads to an analysis without the notice.
    out, err = _hot_spots(project, capsys, "--analysis", "1")
    assert "(analysis 1, geometric method)" in out[0]
    assert not any("--analysis" in line or AGAIN in line for line in err)


def test_the_command_names_a_later_analysis_of_a_chosen_old_one(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    err = _hot_spots(make(_old, _current), capsys, "--analysis", "1")[1]
    assert err[0].endswith("; analysis 2 is current; use --analysis 2")


@pytest.mark.parametrize("other", [_old, _no_field, _old_distance, _newer, _other_model])
def test_an_analysis_that_is_no_way_out_is_not_named(
    make: Make, other: Edit, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make(other, _old)
    err = _hot_spots(project, capsys)[1]
    assert err[0].endswith("; run the analysis again (mrf analyze)")
    assert not any("is current" in line for line in err)
    assert current_field_analysis(load_project(project)) is None


def test_the_last_current_analysis_is_named(make: Make) -> None:
    loaded = load_project(make(_current, _current))
    assert current_analyses(loaded) == (0, 1)
    assert current_field_analysis(loaded) == 1
    loaded = load_project(make(_current, _no_field))
    assert current_analyses(loaded) == (0, 1)
    assert current_field_analysis(loaded) == 0


def test_the_command_says_that_the_last_analysis_stored_no_field(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make(_old, _no_field)
    assert _step_6(project) is StepState.DONE
    out, err = _hot_spots(project, capsys)
    assert "(analysis 1, geometric method)" in out[0]
    assert err[0] == (
        f"note: analysis 2, the last one, {SKIPPED}, so analysis 1 is used; {NEW_ONE}"
    )
    assert err[1].endswith("; run the analysis again (mrf analyze)")
    assert f"warnings: {len(err) - 1}" in out  # a note is no warning

    # Chosen by number, nothing was skipped.
    err = _hot_spots(project, capsys, "--analysis", "1")[1]
    assert not any(SKIPPED in line for line in err)


def test_the_note_stands_for_a_current_analysis_too(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    err = _hot_spots(make(_current, _no_field), capsys)[1]
    assert err[0].endswith(f"so analysis 1 is used; {NEW_ONE}")
    assert not any("is current" in line for line in err)


def test_the_note_asks_for_nothing_when_a_current_analysis_is_named(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make(_current, _old)
    command = ["analyze", str(project), "--spacing-mm", "5", "--no-field"]
    assert cli.main(command) == cli.EXIT_OK
    out, err = _hot_spots(project, capsys)
    assert "(analysis 2, geometric method)" in out[0]
    assert err[0] == f"note: analysis 3, the last one, {SKIPPED}, so analysis 2 is used"
    assert err[1].endswith("; analysis 1 is current; use --analysis 1")


def test_the_note_asks_for_no_older_method_next_to_a_newer_field(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    err = _hot_spots(make(_newer, _no_field), capsys)[1]
    assert err[0] == f"note: analysis 2, the last one, {SKIPPED}, so analysis 1 is used"
    assert err[1].endswith("update mrFOUNDRY")


def test_one_analysis_is_shown_as_before(make: Make, capsys: pytest.CaptureFixture[str]) -> None:
    err = _hot_spots(make(_old), capsys)[1]
    assert err[0].endswith("can be wrong; run the analysis again (mrf analyze)")
    err = _hot_spots(make(_current), capsys)[1]
    assert not any(text in line for line in err for text in (AGAIN, SKIPPED, "is current"))


def _info_notes(project: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The notes of ``mrf info``, each with the number of its analysis."""
    capsys.readouterr()
    assert cli.main(["info", str(project)]) == cli.EXIT_OK
    notes, number = [], ""
    for line in capsys.readouterr().out.splitlines():
        if line.startswith("analysis "):
            number = line
        if " note: " in line:
            notes.append(f"{number}{line}")
    return notes


ANALYSIS_NOTE = f"analysis note: computed with an older distance analysis {VERSIONS}"
MODULUS_NOTE = f"modulus note: computed with an older modulus method {MODULUS_VERSIONS}"
TRIANGLES = (
    "stored before the program turned triangles that face the wrong way at import; the modulus, "
    "the hot spots and the necks can be wrong"
)


def test_info_names_the_current_analysis(make: Make, capsys: pytest.CaptureFixture[str]) -> None:
    assert _info_notes(make(_old_and_unturned, _current), capsys) == [
        f"analysis 1:  {note}; analysis 2 is current"
        for note in (ANALYSIS_NOTE, f"analysis note: {TRIANGLES}", MODULUS_NOTE)
    ]


@pytest.mark.parametrize("edits", [(_old,), (_old, _no_field), (_old, _other_model)])
def test_info_asks_for_a_new_analysis_without_a_current_one(
    make: Make, edits: tuple[Edit, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _info_notes(make(*edits), capsys) == [
        f"analysis 1:  {note}; run the analysis again (mrf analyze)"
        for note in (ANALYSIS_NOTE, MODULUS_NOTE)
    ]


def test_info_does_not_name_an_analysis_next_to_a_newer_one(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = _info_notes(make(_newer, _current), capsys)
    assert len(notes) == 2
    assert all(note.endswith("; update mrFOUNDRY") for note in notes)


def _report_notes(project: Path, fmt: str) -> list[str]:
    report = render_loaded_report_html(load_project(project), "0" * 64, fmt)
    return re.findall(r">(?:Analysis|Modulus) note</th><td[^>]*>(.*?)</td>", report)


@pytest.mark.parametrize("fmt", ["html", "pdf"])
def test_the_report_names_the_current_analysis(make: Make, fmt: str) -> None:
    distance, modulus = (note.partition(": ")[2] for note in (ANALYSIS_NOTE, MODULUS_NOTE))
    assert _report_notes(make(_old_and_unturned, _current), fmt) == [
        f"{distance}; analysis 2 is current",
        f"{TRIANGLES}; analysis 2 is current; repair the orientation in CAD only if that one still "
        "asks for it",
        f"{modulus}; analysis 2 is current",
    ]
    for edits in ((_old_and_unturned,), (_old_and_unturned, _no_field)):
        assert _report_notes(make(*edits), fmt) == [
            f"{distance}; run the analysis again",
            f"{TRIANGLES}; run the analysis again first, and repair the orientation in CAD only if "
            "the new analysis still asks for it",
            f"{modulus}; run the analysis again",
        ]


@pytest.fixture
def other_model(make: Make, tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    """A project with an old analysis whose model file was replaced by a larger box."""
    stl = tmp_path / "larger.stl"
    trimesh.creation.box((90.0, 60.0, 50.0)).export(stl)
    project = make(request.param)
    with zipfile.ZipFile(project) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    model = load_project(project).project.casting_model
    assert model is not None
    members[model.path] = stl.read_bytes()
    with zipfile.ZipFile(project, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return project


@pytest.mark.parametrize(
    ("other_model", "end"),
    [
        (_old, ""),
        (_unturned, ""),
        (_unchecked, ""),
        # No other warning of the command names the current analysis then.
        (_old_modulus, "; analysis 2 is current; use --analysis 2"),
    ],
    indirect=["other_model"],
)
def test_an_old_analysis_of_another_model_asks_for_no_new_one(
    other_model: Path, end: str, capsys: pytest.CaptureFixture[str]
) -> None:
    def counted_line() -> str:
        err = _hot_spots(other_model, capsys, "--analysis", "1")[1]
        (line,) = (line for line in err if "whole voxels" in line)
        assert any(AGAIN in line for line in err) == (AGAIN in line)
        return line

    reason = "is not the one the voxel grid was made from"
    assert counted_line().endswith(f"{reason}; run the analysis again on this model")
    assert cli.main(["analyze", str(other_model), "--spacing-mm", "5"]) == cli.EXIT_OK
    assert counted_line().endswith(f"{reason}{end}")


OpenWindow = Callable[[Path, int], "MainWindow"]


def _finish(qapp: "QApplication", window: "MainWindow") -> None:
    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        qapp.processEvents()
        time.sleep(0.001)


@pytest.fixture
def open_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[OpenWindow]:
    """Opens a project, shows one of its analyses and finds the hot spots in it."""
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def open_project(project: Path, index: int) -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en", view_3d=False)
        windows.append(window)
        assert window.open_project(project)
        _finish(qapp, window)
        assert window.show_stored_analysis(index)
        assert window.find_hot_spots()
        _finish(qapp, window)
        return window

    yield open_project
    for window in windows:
        window.set_language("en")
        dispose_window(qapp, window)


def _pointer(window: "MainWindow", index: int) -> str:
    """The advice to show analysis ``index``, with the date that its row shows."""
    date = window.project_panel.row_texts(index)[0]
    return (
        f"The analysis in row {index + 1} of the Project panel ({date}) is current: show that one "
        "instead."
    )


@pytest.mark.gui
@pytest.mark.parametrize(
    ("old", "field_line", "zones_line"),
    [
        (
            _old,
            f"Computed with an older distance analysis {VERSIONS}.",
            f"• The distance field was stored by an older distance analysis {VERSIONS}: the radii",
        ),
        (
            _unturned,
            "Stored before the program turned triangles that face the wrong way at import; the "
            "modulus, the hot spots and the necks can be wrong.",
            "• The analysis was stored before mrFOUNDRY turned triangles",
        ),
        (
            _old_and_unturned,
            f"Computed with an older distance analysis {VERSIONS}, before the program turned "
            "triangles that face the wrong way at import; the modulus, the hot spots and the necks "
            "can be wrong.",
            "• The distance field was stored by an older distance analysis "
            f"{VERSIONS}, before mrFOUNDRY",
        ),
    ],
)
def test_the_window_names_the_row_of_the_current_analysis(
    open_window: OpenWindow, make: Make, old: Edit, field_line: str, zones_line: str
) -> None:
    window = open_window(make(_current, old), 1)
    pointer = _pointer(window, 0)
    info = window.field_panel.info_text().splitlines()
    assert field_line in info
    assert info.count(pointer) == 1
    assert (f"Computed with an older modulus method {MODULUS_VERSIONS}." in info) == (
        old is not _unturned
    )
    assert window.field_panel.info_label.text().splitlines() == info
    zones = window.feeding_zone_panel.warnings_text().splitlines()
    assert zones[1].startswith(zones_line)
    assert zones[1].endswith(f"can be wrong. {pointer}")
    assert not any(AGAIN in line for line in (*info, *zones))

    window.set_language("pl")
    texts = window.field_panel.info_text(), window.feeding_zone_panel.warnings_text()
    for text in texts:
        assert "Analiza w wierszu 1 panelu Projekt (" in text
        assert "ruchom analizę ponownie" not in text


@pytest.mark.gui
def test_missing_surface_refers_to_the_current_analysis(qapp: "QApplication", make: Make) -> None:
    from mrfoundry.app.field_analysis import ShownAnalysis
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.workflow import load_distance_field

    loaded = load_project(make(_current, _unturned))
    record = loaded.project.analyses[1]
    shown = ShownAnalysis.from_record(record, load_distance_field(loaded, record))
    panel = FieldPanel()
    panel.set_result(shown, [ImportWarning(ImportWarningCode.TRIANGLES_TURNED, "turned")])
    warning = AnalysisWarning(
        code="out_of_range", message="m", quantity=UNRESOLVED_SURFACE_QUANTITY, value=0.2
    )
    assert "so run the analysis again first" in panel.warning_message(warning)
    assert panel.set_current_analysis(1, "2026-12-28 10:00")
    text = panel.warning_message(warning)
    assert "If the current analysis gives this warning too" in text
    assert AGAIN not in text


@pytest.mark.gui
def test_an_old_modulus_alone_names_the_current_analysis_too(
    open_window: OpenWindow, make: Make
) -> None:
    window = open_window(make(_current, _old_modulus), 1)
    info = window.field_panel.info_text().splitlines()
    line = info.index(f"Computed with an older modulus method {MODULUS_VERSIONS}.")
    assert info[line + 1] == _pointer(window, 0)


@pytest.mark.gui
def test_the_window_asks_for_a_new_analysis_when_none_can_be_shown(
    open_window: OpenWindow, make: Make
) -> None:
    """Case B of the issue: the current analysis stored no field; Analyze always stores one."""
    window = open_window(make(_old, _no_field), 0)
    info = window.field_panel.info_text()
    assert f"Computed with an older distance analysis {VERSIONS}; run the analysis again." in info
    assert f"Computed with an older modulus method {MODULUS_VERSIONS}; run the" in info
    zones = window.feeding_zone_panel.warnings_text().splitlines()
    assert zones[1].endswith("can be wrong. Run the analysis again.")
    assert "is current" not in "\n".join((info, *zones))


@pytest.mark.gui
def test_a_current_analysis_is_shown_without_a_notice(open_window: OpenWindow, make: Make) -> None:
    window = open_window(make(_current, _old), 0)
    texts = window.field_panel.info_text(), window.feeding_zone_panel.warnings_text()
    assert not any("is current" in text or AGAIN in text for text in texts)


@pytest.mark.gui
def test_the_panels_follow_an_analysis_that_another_program_added(
    qapp: "QApplication", open_window: OpenWindow, make: Make
) -> None:
    project = make(_old)
    window = open_window(project, 0)
    assert AGAIN in window.field_panel.info_label.text()
    assert cli.main(["analyze", str(project), "--spacing-mm", "5"]) == cli.EXIT_OK
    window._refresh_project(load_project(project))
    pointer = _pointer(window, 1)
    assert pointer in window.field_panel.info_label.text()
    assert AGAIN not in window.field_panel.info_label.text()
    assert pointer in window.feeding_zone_panel.warnings_label.text()


def _modulus_tool_tip(window: "MainWindow", row: int) -> list[str]:
    from PySide6.QtCore import Qt

    item = window.project_panel.analyses_list.topLevelItem(row)
    assert item is not None
    lines = item.toolTip(3).splitlines()
    assert lines[0].startswith(("Solidification modulus", "Moduł krzepnięcia"))
    assert item.data(3, Qt.ItemDataRole.AccessibleDescriptionRole) == "\n".join(lines[1:])
    return lines[1:]


TRIANGLES_TIP = (
    "Stored before the program turned triangles that face the wrong way at import; the modulus can "
    "be wrong."
)


@pytest.mark.gui
def test_the_tool_tip_of_the_modulus_names_the_current_analysis(
    open_window: OpenWindow, make: Make
) -> None:
    window = open_window(make(_old_and_unturned, _current), 1)
    assert _modulus_tool_tip(window, 0) == [
        f"Computed with an older modulus method {MODULUS_VERSIONS}.",
        TRIANGLES_TIP,
        _pointer(window, 1),
    ]
    assert "⚠" in window.project_panel.row_texts(0)[3]
    assert _modulus_tool_tip(window, 1) == []

    window.set_language("pl")
    lines = _modulus_tool_tip(window, 0)
    assert lines[-1].startswith("Analiza w wierszu 2 panelu Projekt (")
    assert len(lines) == 3
    assert not any("ruchom analizę ponownie" in line for line in lines)


@pytest.mark.gui
@pytest.mark.parametrize("edits", [(_old_and_unturned,), (_old_and_unturned, _no_field)])
def test_the_tool_tip_asks_once_for_a_new_analysis_without_a_current_one(
    open_window: OpenWindow, make: Make, edits: tuple[Edit, ...]
) -> None:
    window = open_window(make(*edits), 0)
    assert _modulus_tool_tip(window, 0) == [
        f"Computed with an older modulus method {MODULUS_VERSIONS}.",
        f"{TRIANGLES_TIP} Run the analysis again.",
    ]
    window.set_language("pl")
    lines = _modulus_tool_tip(window, 0)
    assert ["ruchom analizę ponownie" in line for line in lines] == [False, True]


@pytest.mark.gui
def test_the_tool_tip_follows_the_project(
    qapp: "QApplication", open_window: OpenWindow, make: Make
) -> None:
    """Before any analysis is shown, after a change of the project and after a new analysis."""
    from mrfoundry.app.main_window_mold import _store_casting_model

    window = open_window(make(_old), 0)  # another project, so nothing is known of the next one
    assert window.open_project(make(_old, _current))
    _finish(qapp, window)
    assert window._shown is None
    pointer = _pointer(window, 1)
    assert _modulus_tool_tip(window, 0)[-1] == pointer
    _store_casting_model(window)  # lists the project again
    assert _modulus_tool_tip(window, 0)[-1] == pointer
    window._set_modified(False)  # nothing to save when the window closes
    window._refresh_project(load_project(make(_old)))
    assert AGAIN in _modulus_tool_tip(window, 0)[-1]
    window._refresh_project(load_project(make(_old, _current)))
    assert _modulus_tool_tip(window, 0)[-1] == pointer


@pytest.mark.gui
@pytest.mark.parametrize("other_model", [_old, _unturned, _old_modulus], indirect=True)
def test_the_panel_asks_for_no_new_analysis_of_another_model(
    open_window: OpenWindow, other_model: Path
) -> None:
    reason = "The surface mesh is not the one the voxel grid was made from."
    zones = open_window(other_model, 0).feeding_zone_panel.warnings_text()
    assert f"{reason} Run the analysis again on this model." in zones
    assert cli.main(["analyze", str(other_model), "--spacing-mm", "5"]) == cli.EXIT_OK
    window = open_window(other_model, 0)
    zones = window.feeding_zone_panel.warnings_text()
    assert reason in zones
    assert AGAIN not in zones
    assert zones.count(_pointer(window, 1)) == 1


@pytest.mark.gui
@pytest.mark.parametrize("other_model", [_current], indirect=True)
def test_an_analysis_without_a_notice_keeps_the_advice_about_another_model(
    open_window: OpenWindow, other_model: Path
) -> None:
    assert cli.main(["analyze", str(other_model), "--spacing-mm", "5"]) == cli.EXIT_OK
    zones = open_window(other_model, 0).feeding_zone_panel.warnings_text()
    assert "Run the analysis again on this model." in zones


@pytest.mark.parametrize("page", ["troubleshooting.md", "hot-spots-and-feeding-zones.md"])
def test_the_guide_quotes_the_new_texts(page: str) -> None:
    """``test_docs_ui_quotes.py`` compares the first quote with the text of the window."""
    guide = Path(__file__).resolve().parents[3] / "docs/user"
    text = " ".join((guide / page).read_text(encoding="utf-8").split())
    assert (
        '"The analysis in row 1 of the Project panel (2026-12-28 10:00) is current: show ' in text
    )
    assert "`analysis 1 is current; use --analysis 1`" in text


CHECKS = (
    "stored before a check of the voxel grid was added, so a warning can be missing; the missing "
    "check does not change the numbers"
)
CHECKS_LINE = f"S{CHECKS[1:]}."
CHECKS_LINE_PL = (
    "Zapisano, zanim dodano jedno ze sprawdzeń siatki wokselowej, więc może brakować ostrzeżenia; "
    "brak tego sprawdzenia nie zmienia wartości."
)


@pytest.mark.parametrize("fewer", [_unchecked, _fewer_checks])
def test_the_command_says_that_a_grid_check_was_added(
    make: Make, fewer: Edit, capsys: pytest.CaptureFixture[str]
) -> None:
    current_out, current_err = _hot_spots(make(_current), capsys)
    assert not any("check of the voxel grid" in line for line in current_err)
    out, err = _hot_spots(make(fewer), capsys)
    assert err[0] == f"warning: the analysis was {CHECKS}; run the analysis again (mrf analyze)"
    assert err[1:] == current_err
    assert f"warnings: {len(err)}" in out

    def numbers(lines: list[str]) -> list[str]:
        return [line for line in lines if not line.startswith(("warnings:", "total time:"))]

    assert numbers(out) == numbers(current_out)


def test_the_command_names_only_an_analysis_with_all_grid_checks(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    err = _hot_spots(make(_current, _unchecked), capsys)[1]
    assert err[0] == f"warning: the analysis was {CHECKS}; analysis 1 is current; use --analysis 1"
    assert not any(AGAIN in line for line in err)
    err = _hot_spots(make(_unchecked, _unchecked), capsys)[1]
    assert err[0].endswith(f"{CHECKS}; run the analysis again (mrf analyze)")
    assert not any("is current" in line for line in err)


def test_an_analysis_with_all_grid_checks_is_preferred(make: Make) -> None:
    loaded = load_project(make(_current, _unchecked))
    assert (current_field_analysis(loaded), checked_field_analysis(loaded)) == (0, 0)
    loaded = load_project(make(_unchecked, _unchecked))
    assert (current_field_analysis(loaded), checked_field_analysis(loaded)) == (1, None)
    loaded = load_project(make(_old, _no_field))
    assert checked_field_analysis(loaded) is None


@pytest.mark.parametrize("old", [_old_distance, _unturned, _newer, _newer_modulus])
def test_a_notice_about_the_version_is_enough(
    make: Make, old: Edit, capsys: pytest.CaptureFixture[str]
) -> None:
    def both(record: dict[str, Any]) -> None:
        old(record)
        _unchecked(record)

    project = make(both)
    assert not any("check of the voxel grid" in line for line in _hot_spots(project, capsys)[1])
    assert len(_info_notes(project, capsys)) == len(_report_notes(project, "html")) > 0
    for note in (*_info_notes(project, capsys), *_report_notes(project, "html")):
        assert "check of the voxel grid" not in note


def test_info_says_that_a_grid_check_was_added(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    again = f"  analysis note: {CHECKS}; run the analysis again (mrf analyze)"
    assert _info_notes(make(_current), capsys) == []
    assert _info_notes(make(_unchecked), capsys) == [f"analysis 1:{again}"]
    assert _info_notes(make(_unchecked, _current), capsys) == [
        f"analysis 1:  analysis note: {CHECKS}; analysis 2 is current"
    ]
    # The last one is current but lacks the check itself, so none is named for it.
    assert _info_notes(make(_unchecked, _unchecked), capsys) == [
        f"analysis 1:{again}",
        f"analysis 2:{again}",
    ]
    assert _info_notes(make(_old_modulus_unchecked), capsys) == [
        f"analysis 1:  {MODULUS_NOTE}; run the analysis again (mrf analyze)"
    ]
    (note,) = _info_notes(make(_other_size_unchecked), capsys)
    assert "calculated with the model in another size" in note


def test_a_new_analysis_has_no_note_about_grid_checks(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    command = ["analyze", str(make(_unchecked)), "--spacing-mm", "5"]
    assert cli.main(command) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "analysis: " in captured.out
    assert "check of the voxel grid" not in captured.out + captured.err


@pytest.mark.parametrize("fmt", ["html", "pdf"])
def test_the_report_says_that_a_grid_check_was_added(make: Make, fmt: str) -> None:
    again = f"{CHECKS}; run the analysis again"
    assert _report_notes(make(_current), fmt) == []
    assert _report_notes(make(_unchecked), fmt) == [again]
    assert _report_notes(make(_unchecked, _current), fmt) == [f"{CHECKS}; analysis 2 is current"]
    assert _report_notes(make(_unchecked, _unchecked), fmt) == [again, again]
    modulus = MODULUS_NOTE.partition(": ")[2]
    assert _report_notes(make(_old_modulus_unchecked), fmt) == [
        f"{modulus}; run the analysis again"
    ]


@pytest.mark.gui
def test_the_window_says_that_a_grid_check_was_added(open_window: OpenWindow, make: Make) -> None:
    window = open_window(make(_unchecked, _unchecked), 1)
    line = f"{CHECKS_LINE} Run the analysis again."
    assert window.field_panel.info_text().splitlines().count(line) == 1
    assert window.feeding_zone_panel.warnings_text().splitlines()[1] == f"• {line}"

    window.set_language("pl")
    line = f"{CHECKS_LINE_PL} Uruchom analizę ponownie."
    assert window.field_panel.info_text().splitlines().count(line) == 1
    assert window.feeding_zone_panel.warnings_text().splitlines()[1] == f"• {line}"


@pytest.mark.gui
def test_the_window_names_the_analysis_with_all_grid_checks(
    open_window: OpenWindow, make: Make
) -> None:
    window = open_window(make(_current, _unchecked), 1)
    line = f"{CHECKS_LINE} {_pointer(window, 0)}"
    info, zones = window.field_panel.info_text(), window.feeding_zone_panel.warnings_text()
    assert info.splitlines().count(line) == 1
    assert zones.splitlines()[1] == f"• {line}"
    assert AGAIN not in info + zones

    window.set_language("pl")
    for text in (window.field_panel.info_text(), window.feeding_zone_panel.warnings_text()):
        assert f"{CHECKS_LINE_PL} Analiza w wierszu 1 panelu Projekt (" in text

    window.set_language("en")
    assert window.show_stored_analysis(0)
    assert "check of the voxel grid" not in window.field_panel.info_text()


@pytest.mark.gui
def test_the_window_gives_no_second_notice(open_window: OpenWindow, make: Make) -> None:
    window = open_window(make(_old_modulus_unchecked), 0)
    info = window.field_panel.info_text()
    assert f"older modulus method {MODULUS_VERSIONS}; run the analysis again." in info
    assert "check of the voxel grid" not in info
    # This panel has no notice about the modulus method.
    assert f"{CHECKS_LINE} Run" in window.feeding_zone_panel.warnings_text()


def _newer_distance(record: dict[str, Any]) -> None:
    record["version"] = str(int(ANALYSIS_VERSION) + 1)


NEWER_VERSIONS = {
    "en": (
        f"distance analysis v{int(ANALYSIS_VERSION) + 1}, this program v{ANALYSIS_VERSION}",
        f"modulus method v{int(MODULUS_METHOD_VERSION) + 1}, this program "
        f"v{MODULUS_METHOD_VERSION}",
    ),
    "pl": (
        f"analiza odległości v{int(ANALYSIS_VERSION) + 1}, ten program v{ANALYSIS_VERSION}",
        f"metoda modułu v{int(MODULUS_METHOD_VERSION) + 1}, ten program v{MODULUS_METHOD_VERSION}",
    ),
}
NEWER_LINE = {
    "en": "Computed with a newer version of mrFOUNDRY ({}). Update mrFOUNDRY.",
    "pl": "Obliczono w nowszej wersji mrFOUNDRY ({}). Zaktualizuj mrFOUNDRY.",
}
MODULUS_LINE = {"en": "Solidification modulus: ", "pl": "Moduł krzepnięcia: "}
NEWER_WARNING = {
    "en": (
        "• The distance field was stored by a newer version of mrFOUNDRY ({}): the radii of the "
        "hot spots, the shape factors, the feeding zones, the necks, the feeding routes and the "
        "padding advice that this program takes from it can be wrong. Update mrFOUNDRY."
    ),
    "pl": (
        "• Pole odległości zapisała nowsza wersja mrFOUNDRY ({}): promienie gorących węzłów, "
        "współczynniki kształtu, strefy zasilania, przewężenia, drogi zasilania i zalecany "
        "naddatek technologiczny, które ten program z niego odczytuje, mogą być błędne. "
        "Zaktualizuj mrFOUNDRY."
    ),
}


@pytest.mark.gui
@pytest.mark.parametrize(
    ("edit", "noted"),
    [(_newer, (0, 1)), (_newer_distance, (0,)), (_newer_modulus, (1,))],
)
@pytest.mark.parametrize("others", [(), (_current,)])
def test_the_window_says_that_a_newer_version_stored_the_analysis(
    open_window: OpenWindow,
    make: Make,
    edit: Edit,
    noted: tuple[int, ...],
    others: tuple[Edit, ...],
) -> None:
    current = open_window(make(_current, *others), 0)
    window = open_window(make(edit, *others), 0)
    for language, again in (("en", AGAIN), ("pl", "ruchom analizę ponownie")):
        current.set_language(language)
        window.set_language(language)
        info = window.field_panel.info_text().splitlines()
        lines = [NEWER_LINE[language].format(NEWER_VERSIONS[language][index]) for index in noted]
        assert [line for line in info if line in lines] == lines
        # Each notice stands next to the modulus line, as in ``mrf info``.
        modulus = next(i for i, text in enumerate(info) if text.startswith(MODULUS_LINE[language]))
        around = {0: info[modulus - 1], 1: info[modulus + 1]}
        assert [around[index] for index in noted] == lines
        zones = window.feeding_zone_panel.warnings_text().splitlines()
        warnings = [
            NEWER_WARNING[language].format(NEWER_VERSIONS[language][index])
            for index in noted
            if index == 0
        ]
        assert zones[1 : 1 + len(warnings)] == warnings
        assert not any(again in line or "is current" in line for line in info + zones)
        # Everything else reads as for the analysis of this program.
        assert [line for line in info if line not in lines] == (
            current.field_panel.info_text().splitlines()
        )
        if not warnings:
            assert zones == current.feeding_zone_panel.warnings_text().splitlines()


@pytest.mark.gui
@pytest.mark.parametrize("edit", [_newer, _newer_modulus])
@pytest.mark.parametrize("others", [(), (_current,)])
def test_the_project_panel_says_that_a_newer_version_computed_the_modulus(
    open_window: OpenWindow, make: Make, edit: Edit, others: tuple[Edit, ...]
) -> None:
    from PySide6.QtCore import Qt

    current = open_window(make(_current, *others), 0)
    window = open_window(make(edit, *others), 0)
    for language in ("en", "pl"):
        current.set_language(language)
        window.set_language(language)
        line = NEWER_LINE[language].format(NEWER_VERSIONS[language][1])
        # No line asks for a new analysis or names the current one, a result of an older method.
        assert _modulus_tool_tip(window, 0) == [line]
        assert line in window.field_panel.info_text().splitlines()
        row, plain = window.project_panel.row_texts(0), current.project_panel.row_texts(0)
        assert row[3] == f"{plain[3]} ⚠"
        assert row[:3] == plain[:3]
        item = window.project_panel.analyses_list.topLevelItem(0)
        assert item is not None
        for column in (0, 3):
            assert item.data(column, Qt.ItemDataRole.AccessibleDescriptionRole) == line
        assert _modulus_tool_tip(current, 0) == []


@pytest.mark.gui
def test_the_project_panel_leaves_a_newer_distance_analysis_to_the_field_panel(
    open_window: OpenWindow, make: Make
) -> None:
    """The sign is about the modulus, and its method is the one of this program."""
    window = open_window(make(_newer_distance), 0)
    assert _modulus_tool_tip(window, 0) == []
    assert "⚠" not in window.project_panel.row_texts(0)[3]


@pytest.mark.gui
def test_another_notice_next_to_the_newer_modulus_still_names_the_current_analysis(
    open_window: OpenWindow, make: Make
) -> None:
    def newer_and_unturned(record: dict[str, Any]) -> None:
        _newer_modulus(record)
        _unturned(record)

    window = open_window(make(newer_and_unturned, _current), 1)
    assert _modulus_tool_tip(window, 0) == [
        NEWER_LINE["en"].format(NEWER_VERSIONS["en"][1]),
        TRIANGLES_TIP,
        _pointer(window, 1),
    ]
