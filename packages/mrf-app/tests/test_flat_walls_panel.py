"""The Distance field panel shows the figures of ``mrf analyze`` about the flat walls (issue #3060).

The figures are known only right after an analysis: a project does not store them.
"""

import importlib
import re
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
import trimesh

from mrfoundry.app import child_jobs, cli
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.app.analysis_worker import analyze_model, model_analysis_job
from mrfoundry.app.cli_analysis import _flat_walls_lines
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.flat_walls_text import flat_walls_text, percent_text
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import better_spacing, flat_walls
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

# The child inherits ``sys.path`` and imports the helpers from this directory.
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.append(_TESTS_DIR)
helpers = importlib.import_module("child_job_helpers")

Box = tuple[tuple[float, float, float], tuple[float, float, float]]
Translate = Callable[[str], str]

_TITLE = "Flat walls along the grid axes: "
_ERROR = (
    _TITLE + "largest thickness error {{error}} %: the wall from {{axis}} = {{start}} to {{end}} "
    "mm is too {side} on the grid ({{thickness}} mm thick, {{grid}} mm on the grid, voxels across "
    "it: {{voxels}}, area {{area}} cm²); these walls make up about {{share}} % of the surface"
)
_THIN = _ERROR.format(side="thin")
_THICK = _ERROR.format(side="thick")
_EXACT = (
    _TITLE + "no thickness error on the grid; these walls make up about {share} % of the surface"
)
_NONE = _TITLE + "none found, so no thickness error is stated"
_NOT_KNOWN = _TITLE + "thickness error not known (calculated only during an analysis, not stored)"
_FAILED = _TITLE + "the thickness error could not be calculated"
_NO_ERROR_LEFT = (
    "An explicit voxel spacing of {spacing} mm would leave no error on these walls, with {factor} "
    "times as many voxels"
)
_ERROR_LEFT = (
    "An explicit voxel spacing of {spacing} mm would leave at most {error} % error on these walls, "
    "with {factor} times as many voxels"
)
_MISSING = (
    "Flat walls missing on the grid: {count}, the one with the largest area from {axis} = {start} "
    "to {end} mm ({thickness} mm thick, area {area} cm²)"
)

_U_PROFILE: tuple[Box, ...] = (
    ((0.0, 0.0, 0.0), (0.08, 0.06, 0.012)),
    ((0.0, 0.0, 0.0), (0.009, 0.06, 0.05)),
    ((0.071, 0.0, 0.0), (0.08, 0.06, 0.05)),
)
_BASE: Box = ((0.0, 0.0, 0.0), (0.08, 0.06, 0.02))
_SLIVER: Box = ((0.0402, 0.0, 0.0), (0.0409, 0.06, 0.06))
_UPRIGHT: Box = ((0.0, 0.0, 0.0), (0.0113, 0.06, 0.06))


def _boxes(*boxes: Box) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _sphere_with_a_bar() -> SurfaceMesh:
    """A sphere and, apart from it, a small bar across the y axis."""
    sphere = t0.sphere(0.03).mesh
    bar = _boxes(((0.05, 0.0, 0.0), (0.06, 0.0093, 0.01)))
    return SurfaceMesh.from_arrays(
        np.vstack([sphere.vertices_m, bar.vertices_m]),
        np.vstack([sphere.faces, bar.faces + len(sphere.vertices_m)]),
        merge_vertices=False,
    )


_SPHERE_WITH_A_BAR = _sphere_with_a_bar()


def _numbers(text: str, decimal_point: str = ".") -> list[str]:
    """The numbers of ``text`` in their order, with a decimal point; not the 2 of ``cm2``."""
    found = re.findall(rf"(?<![\w{decimal_point}])\d+(?:{re.escape(decimal_point)}\d+)?", text)
    return [number.replace(decimal_point, ".") for number in found]


def _pattern(template: str) -> re.Pattern[str]:
    return re.compile(re.sub(r"\\\{\w+\\\}", r"\\S+", re.escape(template)))


@pytest.fixture(params=["en", "pl"])
def language(request: pytest.FixtureRequest, qapp: "QApplication") -> Iterator[tuple[str, str]]:
    """The language of the application and its decimal separator."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    if request.param == "en":
        yield "en", "."
        return
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    qapp.installTranslator(translator)
    yield "pl", ","
    qapp.removeTranslator(translator)


def _tr(source: str) -> str:
    from PySide6.QtCore import QCoreApplication

    return QCoreApplication.translate("FieldPanel", source)


def _panel_lines(info_text: str) -> list[str]:
    """The lines of the panel about flat walls: those of one of the templates."""
    templates = (
        _THIN,
        _THICK,
        _EXACT,
        _NONE,
        _NOT_KNOWN,
        _FAILED,
        _NO_ERROR_LEFT,
        _ERROR_LEFT,
        _MISSING,
    )
    patterns = [_pattern(_tr(template)) for template in templates]
    return [
        line
        for line in info_text.splitlines()
        if any(pattern.fullmatch(line) for pattern in patterns)
    ]


def _assert_lines(lines: list[str], *templates: str) -> None:
    assert len(lines) == len(templates), lines
    for line, template in zip(lines, templates, strict=True):
        assert _pattern(_tr(template)).fullmatch(line), line


@pytest.mark.parametrize(
    ("mesh", "spacing_mm", "templates"),
    [
        pytest.param(_boxes(*_U_PROFILE), 1.6, (_THICK, _NO_ERROR_LEFT), id="too thick"),
        pytest.param(_boxes(_BASE, _UPRIGHT), 4.0, (_THICK, _ERROR_LEFT), id="error left"),
        pytest.param(
            _boxes(_BASE, ((0.0, 0.0, 0.0), (0.020001, 0.06, 0.06))),
            4.0,
            (_THIN,),
            id="too thin",
        ),
        pytest.param(_boxes(_BASE, _SLIVER), 4.0, (_EXACT, _MISSING), id="missing wall"),
        # The other walls of the bar lie on voxel faces, and the sphere has most of the surface.
        pytest.param(_SPHERE_WITH_A_BAR, 4.0, (_THICK, _ERROR_LEFT), id="small share"),
        pytest.param(t0.sphere(0.03).mesh, 4.0, (_NONE,), id="no flat wall"),
    ],
)
def test_the_panel_has_the_figures_of_the_command(
    language: tuple[str, str], mesh: SurfaceMesh, spacing_mm: float, templates: tuple[str, ...]
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    ran = analyze_model(mesh, AnalysisResolution(spacing_mm=spacing_mm), lambda _stage: None)
    panel = FieldPanel()
    panel.decimal_point = lambda: language[1]
    shown = ShownAnalysis.from_model_analysis(ran.result)
    panel.set_result(shown)
    without = panel.warnings_text()
    _assert_lines(_panel_lines(panel.info_text()), _NOT_KNOWN)

    panel.set_result(replace(shown, flat_walls=ran.flat_walls))
    lines = _panel_lines(panel.info_text())

    _assert_lines(lines, *templates)
    command = _flat_walls_lines(ran.result.analysis.grid, mesh, ran.result.analysis.warnings)
    assert _numbers("\n".join(lines), language[1]) == _numbers("\n".join(command))
    axes = [re.findall(r"\b([xyzXYZ]) = ", text) for text in ("\n".join(lines), "\n".join(command))]
    assert [axis.lower() for axis in axes[0]] == axes[1]
    assert panel.warnings_text() == without  # information, not a warning


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    yield window
    window.language_actions["en"].trigger()  # the translator belongs to the application
    dispose_window(qapp, window)


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


@pytest.fixture
def u_profile_stl(tmp_path: Path) -> Path:
    path = tmp_path / "u_profile.stl"
    # _U_PROFILE in millimeters.
    t0.boxes_union_mesh(
        (
            ((0.0, 0.0, 0.0), (80.0, 60.0, 12.0)),
            ((0.0, 0.0, 0.0), (9.0, 60.0, 50.0)),
            ((71.0, 0.0, 0.0), (80.0, 60.0, 50.0)),
        )
    ).export(path)
    return path


def test_the_window_shows_the_lines_of_the_command_until_a_stored_analysis_is_shown(
    window: "MainWindow", u_profile_stl: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "u.mrcast"
    assert cli.main(["import", str(u_profile_stl), "--unit", "mm", "-o", str(project)]) == 0
    other = tmp_path / "command.mrcast"
    shutil.copyfile(project, other)
    capsys.readouterr()
    assert cli.main(["analyze", str(other), "--spacing-mm", "1.6"]) == 0
    printed = capsys.readouterr().out.splitlines()
    (command,) = [line for line in printed if line.startswith("flat walls")]
    assert "largest thickness error 6.7 %" in command

    assert window.open_project(project)
    _finish_job(window)
    assert window.start_analysis(AnalysisResolution(spacing_mm=1.6))
    _finish_job(window)

    shown = window.shown_analysis
    assert shown is not None
    assert shown.warnings == ()  # information, not a warning
    for code, decimal_point in (("pl", ","), ("en", ".")):
        window.language_actions[code].trigger()
        lines = _panel_lines(window.field_panel.info_label.text())
        _assert_lines(lines, _THICK, _NO_ERROR_LEFT)
        assert _numbers("\n".join(lines), decimal_point) == _numbers(command)

    assert window.show_stored_analysis(0)
    _assert_lines(_panel_lines(window.field_panel.info_label.text()), _NOT_KNOWN)


def _write_two_bodies_mm(path: Path, gap_mm: float) -> None:
    """The model of issue #3197: a casting and a riser above it, with a gap between them."""
    casting = trimesh.creation.box(bounds=[(0.0, 0.0, 0.0), (60.0, 60.0, 33.0)])
    riser = trimesh.creation.box(bounds=[(10.0, 10.0, 33.0 + gap_mm), (50.0, 50.0, 71.0 + gap_mm)])
    joined = trimesh.util.concatenate([casting, riser])
    assert isinstance(joined, trimesh.Trimesh)
    joined.export(path)


@pytest.mark.parametrize(
    ("gap_mm", "given_mm", "spacing_mm"),
    [
        # A grid of 5 mm fits the walls better, but joins the bodies. The given spacings are those
        # that the wall of 33 mm asks for.
        pytest.param(2.0, 6.408, None, id="could join them"),
        # Bodies that nearly touch on the grid, and a proposal of less than half the gap.
        pytest.param(6.0, 5.714, "2.962", id="keeps them apart"),
    ],
)
@pytest.mark.parametrize("with_project", [False, True], ids=["model", "project"])
def test_no_spacing_is_proposed_that_could_join_bodies(
    window: "MainWindow",
    tmp_path: Path,
    gap_mm: float,
    given_mm: float,
    spacing_mm: str | None,
    with_project: bool,
) -> None:
    """The error of the walls is there in both cases. The same for the command: ``test_cli.py``."""
    stl, project = tmp_path / "two.stl", tmp_path / "two.mrcast"
    _write_two_bodies_mm(stl, gap_mm)
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(project)]) == 0
    assert window.open_project(project) if with_project else window.load_model(stl, "mm")
    _finish_job(window)
    assert window.start_analysis(AnalysisResolution(spacing_mm=given_mm))
    _finish_job(window)

    shown = window.shown_analysis
    assert shown is not None
    assert [w.quantity for w in shown.warnings].count(NEAR_BODIES_QUANTITY) == 1
    lines = _panel_lines(window.field_panel.info_label.text())
    proposal = () if spacing_mm is None else (_ERROR_LEFT,)
    assert len(lines) == 1 + len(proposal), lines
    assert lines[0].startswith(_TITLE + "largest thickness error ")
    _assert_lines(lines[1:], *proposal)
    if spacing_mm is not None:
        assert f"An explicit voxel spacing of {spacing_mm} mm would leave" in lines[1]


def test_the_window_shows_them_without_a_project(window: "MainWindow", u_profile_stl: Path) -> None:
    assert window.load_model(u_profile_stl, "mm")
    _finish_job(window)
    assert window.start_analysis(AnalysisResolution(spacing_mm=1.6))
    _finish_job(window)

    lines = _panel_lines(window.field_panel.info_label.text())
    _assert_lines(lines, _THICK, _NO_ERROR_LEFT)
    assert _numbers(lines[0])[:5] == ["6.7", "0", "9", "9", "9.6"]


@pytest.mark.parametrize("in_child", [False, True], ids=["thread", "child"])
def test_an_error_of_the_comparison_leaves_the_analysis(
    qapp: "QApplication",
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    in_child: bool,
) -> None:
    def fail(*_args: object) -> None:
        raise MemoryError("no room for the walls")

    mesh, resolution = _boxes(*_U_PROFILE), AnalysisResolution(spacing_mm=4.0)
    if in_child:
        monkeypatch.setattr(
            child_jobs, "_analyze_model_job", helpers.analyze_and_fail_at_the_flat_walls
        )
        ran = model_analysis_job(mesh, resolution)(lambda _stage: None)
    else:
        monkeypatch.setattr(child_jobs, "flat_walls_text", fail)
        ran = analyze_model(mesh, resolution, lambda _stage: None)

    assert ran.flat_walls is None
    shown = ShownAnalysis.from_model_analysis(ran.result)
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.set_result(replace(shown, flat_walls_failed=True))
    _assert_lines(_panel_lines(panel.info_text()), _FAILED)
    assert ran.result.analysis.max_distance_m > 0.0
    assert "MemoryError: no room for the walls" in caplog.text


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("with_project", [False, True], ids=["model", "project"])
def test_the_window_says_that_the_comparison_failed(
    window: "MainWindow",
    u_profile_stl: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    with_project: bool,
) -> None:
    """Not "calculated only during an analysis": the analysis has just run."""

    def fail(*_args: object) -> None:
        raise ValueError("no comparison")

    monkeypatch.setattr(child_jobs, "flat_walls_text", fail)
    if with_project:
        project = tmp_path / "u.mrcast"
        assert cli.main(["import", str(u_profile_stl), "--unit", "mm", "-o", str(project)]) == 0
        assert window.open_project(project)
    else:
        assert window.load_model(u_profile_stl, "mm")
    _finish_job(window)
    assert window.start_analysis(AnalysisResolution(spacing_mm=4.0))
    _finish_job(window)

    assert window.shown_analysis is not None
    _assert_lines(_panel_lines(window.field_panel.info_label.text()), _FAILED)


def test_the_proposed_spacing_uses_the_text_that_is_rounded_up() -> None:
    mesh = _boxes(_BASE, _UPRIGHT)
    grid = analyze_model(
        mesh, AnalysisResolution(spacing_mm=4.0), lambda _stage: None
    ).result.analysis.grid
    proposed = better_spacing(flat_walls(grid, mesh), grid, mesh)
    better = flat_walls_text(grid, mesh, ()).better
    assert proposed is not None
    assert better is not None
    assert better.error_percent is not None
    assert better.error_percent != percent_text(proposed.error)  # else this shows nothing
    assert float(better.error_percent) >= 100.0 * proposed.error
