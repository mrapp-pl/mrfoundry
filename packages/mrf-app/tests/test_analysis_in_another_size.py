"""The notice about an analysis that was calculated with the model in another size (#2907).

An early version read some STEP files in millimeters 1000 times too small, and unit and scale match
today. The projects here are made without that version: a box is analyzed 1000 times too small, and
then the model file and its hash in the analysis become those of the box in its right size. The
model is invented.
"""

import gc
import hashlib
import json
import re
import time
import weakref
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.analysis_version_text import (
    analyzed_in_another_size,
    old_distance_analysis_warnings,
    other_size_warnings,
    without_other_size_results,
)
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.report_export import render_loaded_report_html
from mrfoundry.app.workflow_status import current_field_analysis
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import Alignment, layout_voxel_grid
from mrfoundry.project import AnalysisRecord, load_project
from mrfoundry.report import html
from mrfoundry.workflow import (
    ImportResult,
    analyze_hot_spots,
    import_casting_model_from_project,
    load_distance_field,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.usefixtures("child_jobs_in_thread")

SIDES_MM = (60.0, 40.0, 30.0)
SIZES = (
    "the voxel grid measures 0.06 x 0.04 x 0.03 mm, the model as it is read today 60 x 40 x 30 mm"
)
NOTE = f"calculated with the model in another size: {SIZES}; do not use the results"
PANEL_NOTE = (
    "Calculated with the model in another size: the voxel grid measures 0.06 × 0.04 × 0.03 mm, "  # noqa: RUF001
    "the model as it is read today 60 × 40 × 30 mm. Do not use the results."  # noqa: RUF001
)
AGAIN = "run the analysis again"
FINER = "finer voxel spacing"
UNIT_TEXT = "box.stl declares no length unit; millimeters were assumed"

Edit = Callable[[dict[str, Any]], None]


def _box(target: Path, factor: float, start_mm: float | None = None) -> Path:
    """The box around the origin, or with its lowest corner at ``start_mm`` on each axis."""
    box = trimesh.creation.box([side * factor for side in SIDES_MM])
    if start_mm is not None:
        box.apply_translation([(start_mm + side / 2.0) * factor for side in SIDES_MM])
    box.export(target)
    return target


def _old(record: dict[str, Any]) -> None:
    record["version"] = "4"
    record["modulus"]["version"] = "1"
    record["warnings"].append({"code": "unit_unknown", "message": UNIT_TEXT, "quantity": "import"})


def _present(_record: dict[str, Any]) -> None:
    """The versions stay: only the size tells that the analysis is wrong."""


def _newer(record: dict[str, Any]) -> None:
    record["version"] = str(int(record["version"]) + 1)


def _newer_modulus(record: dict[str, Any]) -> None:
    record["modulus"]["version"] = str(int(record["modulus"]["version"]) + 1)


def _newer_both(record: dict[str, Any]) -> None:
    _newer(record)
    _newer_modulus(record)


def _rewrite(source: Path, target: Path, model: bytes, *edits: Edit) -> Path:
    """``source`` with another model file; the first analyses get its hash and one edit each."""
    with zipfile.ZipFile(source) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    data = json.loads(members["project.json"])
    for record, edit in zip(data["analyses"], edits, strict=False):
        record["input_model"]["sha256"] = hashlib.sha256(model).hexdigest()
        edit(record)
    members |= {"project.json": json.dumps(data).encode(), "input/box.stl": model}
    with zipfile.ZipFile(target, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return target


def _analyzed_too_small(folder: Path, start_mm: float | None = None) -> Path:
    project = folder / "box.mrcast"
    stl = str(_box(folder / "box.stl", 0.001, start_mm))
    assert cli.main(["import", stl, "-o", str(project), "--unit", "mm"]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "0.005"]) == cli.EXIT_OK
    return project


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The box 1000 times too small, with one analysis."""
    return _analyzed_too_small(tmp_path_factory.mktemp("tiny"))


@pytest.fixture
def moved(tmp_path: Path) -> Path:
    """An old analysis of a box away from the origin: its grid lies outside the model."""
    folder = tmp_path / "moved"
    folder.mkdir()
    project = _analyzed_too_small(folder, 100.0)
    model = _box(folder / "right.stl", 1.0, 100.0).read_bytes()
    return _rewrite(project, folder / "old.mrcast", model, _old)


@pytest.fixture
def make(tiny: Path, tmp_path: Path) -> Callable[[Edit], Path]:
    model = _box(tmp_path / "box.stl", 1.0).read_bytes()
    return lambda edit: _rewrite(tiny, tmp_path / "box.mrcast", model, edit)


Make = Callable[[Edit], Path]


@pytest.fixture
def repeated(make: Make) -> Path:
    """The old analysis, and then a new one in the right size."""
    project = make(_old)
    assert cli.main(["analyze", str(project), "--spacing-mm", "5"]) == cli.EXIT_OK
    return project


def _read(project: Path) -> tuple[AnalysisRecord, ImportResult]:
    loaded = load_project(project)
    imported = import_casting_model_from_project(loaded, build_reader_registry())
    return loaded.project.analyses[0], imported


def _run(
    capsys: pytest.CaptureFixture[str], *arguments: str, code: int = cli.EXIT_OK
) -> tuple[list[str], list[str]]:
    capsys.readouterr()
    assert cli.main(list(arguments)) == code
    captured = capsys.readouterr()
    return captured.out.splitlines(), captured.err.splitlines()


def test_both_sizes_are_given(make: Make) -> None:
    record, imported = _read(make(_old))
    size = analyzed_in_another_size(record, imported)
    assert size is not None
    assert size.grid_m == pytest.approx([side * 1e-6 for side in SIDES_MM])
    assert size.model_m == pytest.approx([side * 1e-3 for side in SIDES_MM])


def test_what_cannot_be_compared_gets_no_notice(make: Make) -> None:
    record, imported = _read(make(_old))
    assert analyzed_in_another_size(None, imported) is None
    assert analyzed_in_another_size(record, None) is None
    # another model: the warnings about the surface mesh are about it
    assert analyzed_in_another_size(record, replace(imported, sha256="a" * 64)) is None
    for change in (
        {"shape": None},
        {"shape": [14, 10]},
        {"shape": [14, 10, "8"]},
        {"shape": [2, 10, 8]},
        {"padding_voxels": None},
        {"padding_voxels": True},
    ):
        changed = record.model_copy(update={"grid": record.grid | change})
        assert analyzed_in_another_size(changed, imported) is None, change


@pytest.mark.parametrize("aligned", [True, False])
@pytest.mark.parametrize("padding", [1, 3])
@pytest.mark.parametrize("spacing_mm", [200.0, 45.0, 31.0, 7.3, 1.9])
def test_a_grid_of_the_right_size_gets_no_notice(
    make: Make, aligned: bool, padding: int, spacing_mm: float
) -> None:
    """Also with voxels larger than the model, and with a grid that does not end at its faces."""
    record, imported = _read(make(_old))
    bounds = np.array([[0.0, 0.0, 0.0], [side * 1e-3 for side in SIDES_MM]])
    layout = layout_voxel_grid(
        bounds, spacing_mm * 1e-3, Alignment(bounding_box=aligned), padding_voxels=padding
    )
    grid = record.grid | {"shape": list(layout.shape), "padding_voxels": padding}
    right = record.model_copy(update={"grid": grid, "spacing_m": layout.spacing_m})
    assert analyzed_in_another_size(right, imported) is None
    for factor in (0.001, 0.0254, 1000.0):
        wrong = right.model_copy(
            update={"spacing_m": tuple(edge * factor for edge in layout.spacing_m)}
        )
        # one voxel larger than the model says only that the model is smaller
        if factor < 1.0 or min(layout.shape) - 2 * padding > 3:
            assert analyzed_in_another_size(wrong, imported) is not None, factor


def test_one_axis_is_enough_and_a_margin_of_one_voxel_is_left(make: Make) -> None:
    record, imported = _read(make(_old))
    edge = SIDES_MM[2] * 1e-3 / 6.0
    cells = [round(side * 1e-3 / edge) for side in SIDES_MM]

    def differs(x: int) -> bool:
        grid = record.grid | {"shape": [x + 2, cells[1] + 2, cells[2] + 2], "padding_voxels": 1}
        changed = record.model_copy(update={"grid": grid, "spacing_m": (edge, edge * 1.01, edge)})
        return analyzed_in_another_size(changed, imported) is not None

    assert [differs(cells[0] + more) for more in (-2, -1, 0, 2, 4)] == [
        True, False, False, False, True
    ]  # fmt: skip


@pytest.fixture
def measured(monkeypatch: pytest.MonkeyPatch) -> list[SurfaceMesh]:
    """The surface of every read of ``SurfaceMesh.bounds_m``, which goes through all vertices."""
    original = SurfaceMesh.bounds_m
    assert isinstance(original, property)
    read = original.fget
    assert read is not None
    surfaces: list[SurfaceMesh] = []

    def counted(mesh: SurfaceMesh) -> object:
        surfaces.append(mesh)
        return read(mesh)

    monkeypatch.setattr(SurfaceMesh, "bounds_m", property(counted))
    return surfaces


def test_the_size_of_a_surface_is_read_once(make: Make, measured: list[SurfaceMesh]) -> None:
    """Issue #3306: every analysis asks for it, and another surface has a size of its own."""
    record, imported = _read(make(_old))
    vertices = np.array(imported.mesh.vertices_m)
    larger = replace(imported, mesh=replace(imported.mesh, vertices_m=vertices * 2.0))
    measured.clear()
    for _ in range(3):
        for model, factor in ((imported, 1e-3), (larger, 2e-3)):
            size = analyzed_in_another_size(record, model)
            assert size is not None
            assert size.model_m == pytest.approx([side * factor for side in SIDES_MM])
    assert [id(mesh) for mesh in measured] == [id(imported.mesh), id(larger.mesh)]


def test_the_kept_size_does_not_keep_the_surface(make: Make) -> None:
    record, imported = _read(make(_old))
    assert analyzed_in_another_size(record, imported) is not None
    surface = weakref.ref(imported.mesh)
    del imported
    gc.collect()
    assert surface() is None


def test_hot_spots_of_a_grid_outside_the_model_give_the_size_as_the_reason(
    moved: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _out, err = _run(capsys, "hot-spots", str(moved), code=cli.EXIT_ERROR)
    assert err == [f"error: the analysis was {NOTE}; {AGAIN} (mrf analyze)"]
    assert cli.main(["analyze", str(moved), "--spacing-mm", "5"]) == cli.EXIT_OK
    _out, err = _run(capsys, "hot-spots", str(moved), "--analysis", "1", code=cli.EXIT_ERROR)
    assert err == [f"error: the analysis was {NOTE}; analysis 2 is current; use --analysis 2"]


@pytest.fixture
def two_wrong(tiny: Path, tmp_path: Path) -> Path:
    """An old analysis and one of this version, both in the wrong size."""
    twice = tmp_path / "twice.mrcast"
    twice.write_bytes(tiny.read_bytes())
    assert cli.main(["analyze", str(twice), "--spacing-mm", "0.005"]) == cli.EXIT_OK
    model = _box(tmp_path / "box.stl", 1.0).read_bytes()
    return _rewrite(twice, tmp_path / "two.mrcast", model, _old, _present)


def test_an_analysis_in_the_wrong_size_is_never_named_as_current(
    two_wrong: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, _err = _run(capsys, "info", str(two_wrong))
    assert len(_notes(out)) == 4
    assert all(note.endswith(f"; {AGAIN} (mrf analyze)") for note in _notes(out))
    _out, err = _run(capsys, "hot-spots", str(two_wrong), "--analysis", "1")
    assert err == [f"warning: the analysis was {NOTE}; {AGAIN} (mrf analyze)"]


def _notes(lines: list[str]) -> list[str]:
    return [line.strip() for line in lines if " note: " in line]


def test_info_says_it_before_the_other_notes(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    out, _err = _run(capsys, "info", str(make(_old)))
    notes = _notes(out)
    assert notes[0] == f"analysis note: {NOTE}; {AGAIN} (mrf analyze)"
    assert len(notes) == 3
    first = out.index("analysis 1:")
    assert out[first + 1].startswith("  analysis: ")
    assert out[first + 2].strip() == notes[0]


def test_info_names_the_current_analysis_instead(
    repeated: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, _err = _run(capsys, "info", str(repeated))
    notes = _notes(out)
    assert notes[0] == f"analysis note: {NOTE}; analysis 2 is current"
    assert len(notes) == 3
    assert not any(AGAIN in note for note in notes)


def test_hot_spots_give_one_reason_and_no_advice_about_the_spacing(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    out, err = _run(capsys, "hot-spots", str(make(_old)))
    assert err == [f"warning: the analysis was {NOTE}; {AGAIN} (mrf analyze)"]
    assert "warnings: 1" in out
    assert next(line for line in out if line.startswith("zone 1: ")).endswith("warnings: 0")


def test_hot_spots_name_the_current_analysis(
    repeated: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _out, err = _run(capsys, "hot-spots", str(repeated), "--analysis", "1")
    assert err == [f"warning: the analysis was {NOTE}; analysis 2 is current; use --analysis 2"]
    _out, err = _run(capsys, "hot-spots", str(repeated))
    assert err == []


def test_the_size_is_named_also_for_an_analysis_of_this_version(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    """The version does not tell it, and the analysis is not named as the current one."""
    project = make(_present)
    out, _err = _run(capsys, "info", str(project))
    assert _notes(out) == [f"analysis note: {NOTE}; {AGAIN} (mrf analyze)"]
    _out, err = _run(capsys, "hot-spots", str(project))
    assert err == [f"warning: the analysis was {NOTE}; {AGAIN} (mrf analyze)"]
    loaded = load_project(project)
    assert current_field_analysis(loaded) == 0
    assert current_field_analysis(loaded, _read(project)[1]) is None


def test_no_older_result_is_asked_for_next_to_a_newer_version(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make(_newer)
    out, _err = _run(capsys, "info", str(project))
    assert _notes(out)[0] == f"analysis note: {NOTE}"
    _out, err = _run(capsys, "hot-spots", str(project))
    assert err[0] == f"warning: the analysis was {NOTE}"
    assert "newer version of mrFOUNDRY" in err[1]
    assert not any(AGAIN in line for line in (*out, *err))


def test_the_convergence_check_is_not_run(make: Make, capsys: pytest.CaptureFixture[str]) -> None:
    """It would build a grid of the model, 1000 times larger, with the spacing of the analysis."""
    out, err = _run(
        capsys, "hot-spots", str(make(_old)), "--convergence", "--riser-zone", "1",
        code=cli.EXIT_ERROR,
    )  # fmt: skip
    assert err[-1].startswith("error: the convergence check was not run")
    assert not any("coarser" in line for line in err)
    assert any(line.startswith("zone 1: ") for line in out)
    assert any(line.startswith("feeding routes: ") for line in out)


def test_only_warnings_that_follow_from_the_size_are_left_out(make: Make) -> None:
    project = make(_old)
    record, imported = _read(project)
    result = analyze_hot_spots(load_distance_field(load_project(project), record), imported.mesh)
    assert any(FINER in warning.message for warning in result.warnings)
    other = result.warnings[0].model_copy(update={"quantity": "hot_spot_voxels_across"})
    zones = tuple(replace(z, warnings=(*z.warnings, other)) for z in result.zones)
    kept = without_other_size_results(
        replace(result, zones=zones, warnings=(*result.warnings, other))
    )
    assert kept.warnings == (other,)
    assert [zone.warnings for zone in kept.zones] == [(other,)] * len(zones)


def test_a_right_size_shows_what_it_showed(
    repeated: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The analysis in the right size gets the notices about its version only."""
    with zipfile.ZipFile(repeated) as archive:
        model = archive.read("input/box.stl")
    old = _rewrite(repeated, tmp_path / "old.mrcast", model, _old, _old)
    loaded = load_project(old)
    record, imported = loaded.project.analyses[1], _read(old)[1]
    assert analyzed_in_another_size(record, imported) is None
    assert other_size_warnings(None, record) == ()
    _out, err = _run(capsys, "hot-spots", str(old))
    assert err[0] == f"warning: {old_distance_analysis_warnings(record)[0].message}"
    assert f"warning: {UNIT_TEXT}" in err  # the stored import warnings stay


# --- report -----------------------------------------------------------------------------


def _step_model(record: dict[str, Any]) -> None:
    _old(record)
    record["input_model"]["path"] = "input/box.stp"


def _report_notes(project: Path, fmt: str = "html") -> list[str]:
    text = render_loaded_report_html(load_project(project), "0" * 64, fmt)
    return re.findall(r"<t[hd][^>]*>(?:Analysis|Modulus) note</t[hd]><td[^>]*>([^<]*)", text)


@pytest.mark.parametrize("fmt", ["html", "pdf"])
def test_the_report_does_not_only_ask_for_a_new_analysis(make: Make, fmt: str) -> None:
    notes = _report_notes(make(_step_model), fmt)
    assert notes[0].startswith("the length unit of the STEP file was assumed")
    assert "may have read the model in the wrong size" in notes[0]
    assert notes[0].endswith("create a new project from the STEP file")
    assert len(notes) == 3


def test_the_report_adds_nothing_without_the_two_warnings(make: Make) -> None:
    def without(code: str) -> Edit:
        def edit(record: dict[str, Any]) -> None:
            _step_model(record)
            record["warnings"] = [w for w in record["warnings"] if w["code"] != code]

        return edit

    def present(record: dict[str, Any]) -> None:
        versions = record["version"], record["modulus"]["version"]
        _step_model(record)
        record["version"], record["modulus"]["version"] = versions

    for edit in (_old, without("unit_unknown"), without("implausible_size"), present):
        assert not any("assumed" in note for note in _report_notes(make(edit)))


def test_the_report_names_the_current_analysis_only(repeated: Path, tmp_path: Path) -> None:
    with zipfile.ZipFile(repeated) as archive:
        model = archive.read("input/box.stl")
    notes = _report_notes(_rewrite(repeated, tmp_path / "step.mrcast", model, _step_model))
    assert len(notes) == 2
    assert all(note.endswith("; analysis 2 is current") for note in notes)


def test_the_report_knows_the_codes_of_the_import() -> None:
    from mrfoundry.geometry.surface_mesh import ImportWarningCode

    assert ImportWarningCode.UNIT_UNKNOWN.value == html._UNIT_UNKNOWN_CODE
    assert ImportWarningCode.IMPLAUSIBLE_SIZE.value == html._IMPLAUSIBLE_SIZE_CODE


# --- window -----------------------------------------------------------------------------


def _finish(qapp: "QApplication", window: "MainWindow") -> None:
    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        qapp.processEvents()
        time.sleep(0.001)


OpenWindow = Callable[[Path], "MainWindow"]


@pytest.fixture
def open_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[OpenWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def open_project(project: Path) -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en", view_3d=False)
        windows.append(window)
        assert window.open_project(project)
        _finish(qapp, window)
        return window

    yield open_project
    for window in windows:
        window.set_language("en")
        dispose_window(qapp, window)


def _tool_tip(window: "MainWindow", row: int) -> list[str]:
    item = window.project_panel.analyses_list.topLevelItem(row)
    assert item is not None
    return item.toolTip(3).splitlines()


def _show_hot_spots(qapp: "QApplication", window: "MainWindow", index: int) -> None:
    assert window.show_stored_analysis(index)
    assert window.find_hot_spots()
    _finish(qapp, window)


@pytest.mark.gui
def test_the_panels_say_it_and_ask_once_for_a_new_analysis(
    qapp: "QApplication", open_window: OpenWindow, make: Make
) -> None:
    window = open_window(make(_old))
    tip = _tool_tip(window, 0)  # already before the analysis is shown
    assert tip[1] == f"{PANEL_NOTE} Run the analysis again."
    assert window.project_panel.row_texts(0)[3].endswith("⚠")

    _show_hot_spots(qapp, window, 0)
    info = window.field_panel.info_text().splitlines()
    assert f"{PANEL_NOTE} Run the analysis again." in info
    assert not any("model volume" in line for line in info)
    for lines in (tip, info):
        assert sum(AGAIN in line.lower() for line in lines) == 1
    # both stored import warnings are about the model in the wrong size
    assert window.field_panel.warnings_text() == ""
    assert window.project_panel.row_texts(0)[4] == "0"
    assert "0 warnings" in window.status_text() or "warnings: 0" in window.status_text().lower()
    zones = window.feeding_zone_panel.warnings_text().splitlines()
    assert zones == ["Warnings:", f"• {PANEL_NOTE} Run the analysis again."]
    table = window.feeding_zone_panel.zone_table
    tips = [table.item(0, column) for column in range(table.columnCount())]
    assert not any(FINER in item.toolTip() for item in tips if item is not None)

    window.set_language("pl")
    for text in (
        "\n".join(_tool_tip(window, 0)),
        window.field_panel.info_text(),
        window.feeding_zone_panel.warnings_text(),
    ):
        assert "Obliczono dla modelu w innym rozmiarze: siatka wokselowa ma wymiary 0,06" in text
        assert text.lower().count("uruchom analizę ponownie") == 1


@pytest.mark.gui
def test_more_stored_analyses_do_not_measure_the_model_again(
    open_window: OpenWindow, make: Make, tmp_path: Path, measured: list[SurfaceMesh]
) -> None:
    """Issue #3306: the window stood still longer with every stored analysis."""
    one = make(_old)
    several = tmp_path / "several.mrcast"
    several.write_bytes(one.read_bytes())
    for _ in range(3):
        assert cli.main(["analyze", str(several), "--spacing-mm", "10"]) == cli.EXIT_OK

    reads_on_opening = []
    for project, analyses in ((one, 1), (several, 4)):
        measured.clear()
        window = open_window(project)
        assert window.project_panel.analyses_list.topLevelItemCount() == analyses
        surface = window.surface_mesh
        reads_on_opening.append(sum(mesh is surface for mesh in measured))

        measured.clear()
        window.set_language("pl")
        assert "w innym rozmiarze" in "\n".join(_tool_tip(window, 0))
        window.set_language("en")
        assert measured == []
    assert reads_on_opening[0] == reads_on_opening[1] > 0


@pytest.mark.gui
def test_the_uncertainty_of_r_is_not_known_in_another_size(
    qapp: "QApplication",
    open_window: OpenWindow,
    make: Make,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Issue #3078: only the size tells it, because the versions are the present ones."""
    project = make(_present)
    out, _err = _run(capsys, "hot-spots", str(project))
    assert "radii: uncertainty of r not known for this analysis: see the warnings" in out
    window = open_window(project)
    _show_hot_spots(qapp, window, 0)
    panel = window.feeding_zone_panel
    larger = panel.zone_table.item(0, 3)
    assert larger is not None
    assert larger.text() == "—"
    note = panel.radius_note_label.text()
    assert note.startswith("Uncertainty of r not known for this analysis: ")


@pytest.mark.gui
def test_the_panels_name_the_current_analysis(
    qapp: "QApplication", open_window: OpenWindow, repeated: Path
) -> None:
    window = open_window(repeated)
    _show_hot_spots(qapp, window, 0)
    pointer = window.field_panel.current_analysis_text()
    assert pointer.startswith("The analysis in row 2 of the Project panel (")
    info = window.field_panel.info_text().splitlines()
    tip = _tool_tip(window, 0)
    for lines in (info, tip):
        assert PANEL_NOTE in lines
        assert lines.count(pointer) == 1
    zones = window.feeding_zone_panel.warnings_text().splitlines()
    assert zones == ["Warnings:", f"• {PANEL_NOTE} {pointer}"]
    assert not any(AGAIN in line.lower() for line in (*info, *tip, *zones))

    _show_hot_spots(qapp, window, 1)  # the analysis in the right size
    assert window.field_panel.other_size is None
    assert "another size" not in window.field_panel.info_text()
    assert window.feeding_zone_panel.warnings_text() == "No warnings."
    assert len(_tool_tip(window, 1)) == 1


@pytest.mark.gui
def test_the_window_never_names_an_analysis_in_the_wrong_size(
    qapp: "QApplication", open_window: OpenWindow, two_wrong: Path
) -> None:
    window = open_window(two_wrong)
    _show_hot_spots(qapp, window, 0)
    for text in ("\n".join(_tool_tip(window, 0)), window.field_panel.info_text()):
        assert f"{PANEL_NOTE} Run the analysis again." in text
        assert "is current: show that one" not in text


@pytest.mark.gui
def test_the_panels_ask_for_no_older_result_next_to_a_newer_version(
    open_window: OpenWindow, make: Make
) -> None:
    window = open_window(make(_newer))
    assert window.show_stored_analysis(0)
    for lines in (_tool_tip(window, 0), window.field_panel.info_text().splitlines()):
        assert PANEL_NOTE in lines
        assert not any(AGAIN in line.lower() for line in lines)
    assert window.field_panel.info_text().count("Update mrFOUNDRY.") == 1


@pytest.mark.gui
@pytest.mark.parametrize(
    ("edit", "advice"), [(_newer_both, ""), (_newer_modulus, " Run the analysis again.")]
)
def test_the_size_keeps_its_advice_next_to_a_newer_modulus(
    open_window: OpenWindow, make: Make, edit: Edit, advice: str
) -> None:
    """Only a newer distance analysis takes the advice away, as in the Distance field panel."""
    window = open_window(make(edit))
    assert window.show_stored_analysis(0)
    size, newer = _tool_tip(window, 0)[1:]
    assert size == f"{PANEL_NOTE}{advice}"
    assert newer.startswith("Computed with a newer version of mrFOUNDRY (modulus method v")
    assert {size, newer} <= set(window.field_panel.info_text().splitlines())


@pytest.mark.gui
def test_a_newer_modulus_in_another_size_names_the_current_analysis(
    open_window: OpenWindow, make: Make
) -> None:
    project = make(_newer_both)
    assert cli.main(["analyze", str(project), "--spacing-mm", "5"]) == cli.EXIT_OK
    window = open_window(project)
    assert window.show_stored_analysis(0)
    size, newer, pointer = _tool_tip(window, 0)[1:]
    assert size == PANEL_NOTE
    assert "Update mrFOUNDRY." in newer
    assert pointer == window.field_panel.current_analysis_text() != ""


@pytest.mark.gui
def test_the_hot_spots_name_the_size_first_and_then_the_newer_version(
    qapp: "QApplication", open_window: OpenWindow, make: Make
) -> None:
    window = open_window(make(_newer))
    _show_hot_spots(qapp, window, 0)
    lines = window.feeding_zone_panel.warnings_text().splitlines()
    assert lines[1] == f"• {PANEL_NOTE}"
    assert lines[2].startswith("• The distance field was stored by a newer version of mrFOUNDRY")
    assert not any(AGAIN in line.lower() for line in lines)


@pytest.mark.gui
def test_the_window_gives_the_size_as_the_reason_when_no_hot_spots_are_found(
    qapp: "QApplication",
    open_window: OpenWindow,
    moved: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import main_window_zones

    shown: list[str] = []
    monkeypatch.setattr(
        main_window_zones, "show_error_dialog", lambda _w, _title, text, _error: shown.append(text)
    )
    window = open_window(moved)
    _show_hot_spots(qapp, window, 0)
    assert shown == [f"The hot spots could not be found:\n{PANEL_NOTE} Run the analysis again."]


@pytest.mark.gui
def test_the_window_does_not_run_the_convergence_check(
    qapp: "QApplication",
    open_window: OpenWindow,
    make: Make,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: shown.append(text))
    window = open_window(make(_old))
    _show_hot_spots(qapp, window, 0)
    assert not window.check_hot_spot_convergence()
    assert shown == [f"{PANEL_NOTE} Run the analysis again."]


def test_the_guide_quotes_the_notice() -> None:
    docs = Path(__file__).resolve().parents[3] / "docs"
    guide = " ".join((docs / "user/troubleshooting.md").read_text(encoding="utf-8").split())
    assert '"Calculated with the model in another size: the voxel grid measures ' in guide
    commands = " ".join((docs / "cli.md").read_text(encoding="utf-8").split())
    assert "analysis note: calculated with the model in another size: the voxel grid " in commands
