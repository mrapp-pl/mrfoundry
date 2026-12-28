"""The notice about an old distance field names the moduli of the zones (issue #2824), and one
notice stands for a field that is also from before the import turned triangles (issue #2862).

The stored projects are made as an older version made them. All models are invented.
"""

import importlib
import json
import sys
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.modulus import MODULUS_METHOD_VERSION
from mrfoundry.app import cli
from mrfoundry.app.analysis_version_text import (
    TURNED_SURFACE_REASON,
    UNTURNED_TRIANGLES_QUANTITY,
    old_distance_analysis_warnings,
    surface_turned_since_stored,
)
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.geometry import material_surface, model_readers
from mrfoundry.geometry.triangle_orientation import OrientedSurface
from mrfoundry.mesh import generate, surface_attribution
from mrfoundry.project import AnalysisRecord, load_project
from mrfoundry.workflow import import_casting_model_from_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
models = importlib.import_module("self_crossing_models")

OLD, OLD_MODULUS = "5", "9"
VERSIONS = f"(v{OLD}, current v{ANALYSIS_VERSION})"
MODULUS_VERSIONS = f"(v{OLD_MODULUS}, current v{MODULUS_METHOD_VERSION})"
OLD_FIELD = f"the distance field was stored by an older distance analysis {VERSIONS}"
CROSS_MM = ((0, 0), (150, 0), (150, 80), (60, 80), (60, -80))
"""The path of the bar of issue #2824: its last arm runs through the first."""
OTHER_MODEL = "surface mesh is not the one"
AGAIN = "un the analysis again"


def _run(*command: str) -> None:
    assert cli.main(list(command)) == cli.EXIT_OK


def _store_versions(project: Path, grid: str) -> None:
    """Gives the first analysis the versions of an older program."""
    with zipfile.ZipFile(project) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    data = json.loads(members["project.json"])
    record = data["analyses"][0]
    record["version"] = OLD
    record["modulus"]["version"] = OLD_MODULUS
    record["grid"]["generator"]["version"] = grid
    # No program with a grid before version 17 gave this warning.
    record["warnings"] = [w for w in record["warnings"] if w["quantity"] != "surface_orientation"]
    members["project.json"] = json.dumps(data).encode()
    with zipfile.ZipFile(project, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)


def _no_crossed_shells(_mesh: Any, structure: Any, **_options: Any) -> Any:
    """Before version 6 the program did not ask whether a body runs through itself."""
    return np.zeros(len(structure.shells), dtype=bool)


@pytest.fixture(scope="module")
def crossing(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A bar that runs through itself; its field takes the faces in the metal for the surface."""
    folder = tmp_path_factory.mktemp("crossing")
    stl, project = folder / "cross.stl", folder / "cross.mrcast"
    models.square_bar(CROSS_MM, 30.0).export(stl)
    with pytest.MonkeyPatch.context() as patch:
        for module in (material_surface, generate, surface_attribution):
            patch.setattr(module, "crossed_shells", _no_crossed_shells)
        _run("import", str(stl), "-o", str(project), "--unit", "mm")
        _run("analyze", str(project), "--spacing-mm", "4")
    _store_versions(project, "18")
    return project


def _box(size: tuple[float, float, float], x: float) -> trimesh.Trimesh:
    box: trimesh.Trimesh = trimesh.creation.box(size)
    box.apply_translation((x, 0.0, 0.0))
    return box


def _export_boxes(target: Path) -> None:
    """Two overlapping boxes; three triangles of the smaller one face the wrong way."""
    arm = _box((60, 20, 12), 50)
    faces = np.array(arm.faces)
    faces[[0, 5, 7]] = faces[[0, 5, 7]][:, ::-1]
    arm = trimesh.Trimesh(arm.vertices, faces, process=False)
    both = trimesh.util.concatenate([_box((60, 40, 30), 0), arm])
    assert isinstance(both, trimesh.Trimesh)
    both.export(target)


@pytest.fixture(scope="module")
def turned(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The boxes of issue #2862, analyzed without turning triangles on a grid of version 16."""
    folder = tmp_path_factory.mktemp("turned")
    stl, project = folder / "flip.stl", folder / "flip.mrcast"
    _export_boxes(stl)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(model_readers, "orient_triangles", OrientedSurface)
        _run("import", str(stl), "-o", str(project), "--unit", "mm")
        _run("analyze", str(project), "--spacing-mm", "2")
    _store_versions(project, "16")
    return project


def _of_another_model(project: Path, target: Path, **changes: Any) -> Path:
    """A copy whose analysis says that it ran on another file, or in another unit."""
    with zipfile.ZipFile(project) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    data = json.loads(members["project.json"])
    data["analyses"][0]["input_model"].update(changes)
    members["project.json"] = json.dumps(data).encode()
    with zipfile.ZipFile(target, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return target


def _record(project: Path) -> AnalysisRecord:
    return load_project(project).project.analyses[-1]


def _hot_spots(project: Path, capsys: pytest.CaptureFixture[str]) -> tuple[list[str], list[str]]:
    capsys.readouterr()
    _run("hot-spots", str(project))
    captured = capsys.readouterr()
    return captured.out.splitlines(), captured.err.splitlines()


def _zone_moduli_mm(out: list[str]) -> list[float]:
    zones = [line for line in out if line.startswith("zone ")]
    return [float(line.partition(" M = ")[2].partition(" mm")[0]) for line in zones]


def test_the_notice_names_the_moduli_of_wrong_zones(
    crossing: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, err = _hot_spots(crossing, capsys)
    old_moduli = _zone_moduli_mm(out)
    assert err[0] == (
        f"warning: {OLD_FIELD}: the hot spot radii, the shape factors, the feeding zones and their "
        "moduli, the necks, the feeding routes and the padding advice taken from it can be wrong; "
        "run the analysis again (mrf analyze)"
    )
    again = tmp_path / "again.mrcast"
    again.write_bytes(crossing.read_bytes())
    _run("analyze", str(again), "--spacing-mm", "4")
    out, err = _hot_spots(again, capsys)
    (modulus,) = _zone_moduli_mm(out)
    assert len(old_moduli) == 4
    assert max(old_moduli) > 1.7 * modulus
    assert not any("older distance analysis" in line for line in err)


def test_a_field_with_both_causes_gets_one_notice(
    turned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (warning,) = old_distance_analysis_warnings(_record(turned))
    assert warning.quantity == UNTURNED_TRIANGLES_QUANTITY
    assert (warning.value, warning.valid_min) == (float(OLD), float(ANALYSIS_VERSION))

    out, err = _hot_spots(turned, capsys)
    assert err[0] == (
        f"warning: {OLD_FIELD}, before mrFOUNDRY turned triangles that face the wrong way at "
        "import, and the model has such triangles: the modulus, the hot spot radii, the shape "
        "factors, the feeding zones and their moduli, the necks, the feeding routes and the "
        "padding advice can be wrong; run the analysis again (mrf analyze)"
    )
    assert sum(AGAIN in line for line in err) == 1
    (counted,) = (line for line in err if "whole voxels" in line)
    assert counted.endswith(f"too large or too small: {TURNED_SURFACE_REASON}")
    assert f"volumes: counted in whole voxels ({TURNED_SURFACE_REASON})" in out
    assert not any(OTHER_MODEL in line for line in (*out, *err))


@pytest.mark.parametrize("change", [{"sha256": "a" * 64}, {"scale_to_m": 0.0254}])
def test_another_model_keeps_its_notice(
    turned: Path, tmp_path: Path, change: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    out, err = _hot_spots(_of_another_model(turned, tmp_path / "other.mrcast", **change), capsys)
    (counted,) = (line for line in err if "whole voxels" in line)
    assert counted.endswith(
        f"{OTHER_MODEL} the voxel grid was made from; run the analysis again on this model"
    )
    assert (
        "volumes: counted in whole voxels (the surface mesh is not the one of the voxel grid)"
        in out
    )


def test_only_the_analyzed_file_with_turned_triangles_counts(turned: Path, crossing: Path) -> None:
    def imported(project: Path) -> Any:
        return import_casting_model_from_project(load_project(project), build_reader_registry())

    assert surface_turned_since_stored(_record(turned), imported(turned))
    assert not surface_turned_since_stored(_record(crossing), imported(crossing))
    assert not surface_turned_since_stored(_record(turned), imported(crossing))
    assert not surface_turned_since_stored(_record(turned), None)
    assert not surface_turned_since_stored(None, imported(turned))


OpenWindow = Callable[[Path], "MainWindow"]


@pytest.fixture
def open_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[OpenWindow]:
    """Opens a project, shows its analysis and finds the hot spots in it."""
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
        window.set_language("en")
        dispose_window(qapp, window)


@pytest.mark.gui
def test_the_window_names_the_moduli(open_window: OpenWindow, crossing: Path) -> None:
    window = open_window(crossing)
    notice = window.feeding_zone_panel.warnings_text().splitlines()[1]
    assert notice == (
        f"• T{OLD_FIELD[1:]}: the radii of the hot spots, the shape factors, the feeding zones and "
        "their moduli, the necks, the feeding routes and the padding advice taken from it can be "
        "wrong. Run the analysis again."
    )
    # The lines of the Distance field panel stay as they were for this analysis.
    info = window.field_panel.info_text().splitlines()
    assert f"Computed with an older distance analysis {VERSIONS}; run the analysis again." in info
    assert (
        f"Computed with an older modulus method {MODULUS_VERSIONS}; run the analysis again." in info
    )

    window.set_language("pl")
    assert "strefy zasilania i ich moduły" in window.feeding_zone_panel.warnings_text()


@pytest.mark.gui
def test_the_window_gives_one_notice_for_both_causes(open_window: OpenWindow, turned: Path) -> None:
    window = open_window(turned)
    zones, info = window.feeding_zone_panel.warnings_text(), window.field_panel.info_text()
    assert zones.splitlines()[1] == (
        f"• T{OLD_FIELD[1:]}, before mrFOUNDRY turned triangles that face the wrong way at import, "
        "and the model has such triangles: the modulus, the radii of the hot spots, the shape "
        "factors, the feeding zones and their moduli, the necks, the feeding routes and the "
        "padding advice can be wrong. Run the analysis again."
    )
    assert "The triangles of the model were turned after the analysis was stored." in zones
    assert OTHER_MODEL not in zones
    assert (
        f"Computed with an older distance analysis {VERSIONS}, before the program turned triangles "
        "that face the wrong way at import; the modulus, the hot spots and the necks can be wrong. "
        "Run the analysis again."
    ) in info.splitlines()
    assert f"Computed with an older modulus method {MODULUS_VERSIONS}." in info.splitlines()
    assert zones.count(AGAIN) == info.count(AGAIN) == 1

    window.set_language("pl")
    zones, info = window.feeding_zone_panel.warnings_text(), window.field_panel.info_text()
    assert "strefy zasilania i ich moduły" in zones
    assert "Trójkąty modelu odwrócono dopiero po zapisaniu analizy." in zones
    assert zones.count("ruchom analizę ponownie") == info.count("ruchom analizę ponownie") == 1


@pytest.mark.gui
def test_the_window_keeps_the_notice_of_another_model(
    open_window: OpenWindow, turned: Path, tmp_path: Path
) -> None:
    window = open_window(_of_another_model(turned, tmp_path / "o.mrcast", sha256="a" * 64))
    assert f"The {OTHER_MODEL} the voxel grid" in window.feeding_zone_panel.warnings_text()
