"""The notice about an old analysis names the current one of the same project (issue #2775).

One small project with two analyses is made once; the tests give its entries the versions that an
older or a newer program stored. The model is invented.
"""

import json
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
from mrfoundry.app.workflow_status import (
    StepState,
    WorkflowStep,
    current_analyses,
    current_field_analysis,
    workflow_status,
)
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode
from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_QUANTITY
from mrfoundry.project import AnalysisWarning, load_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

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
