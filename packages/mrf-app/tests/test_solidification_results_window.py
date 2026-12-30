"""The series of a results file and the window that plays them.

The runs use FICTITIOUS materials (``fictitious_solidification.py``). The expected values are read
from the file with h5py, not through the code under test. The model has no symmetry, so a swapped
or mirrored axis gives other values.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import importlib
import inspect
import logging
import math
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import h5py
import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.app import cli_solidify, solidification_series
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.main_window_camera import (
    CameraPose,
    Direction,
    StandardView,
    _camera_pose,
    panned_pose,
    rotated_pose,
    standard_view,
    zoomed_pose,
)
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS
from mrfoundry.app.side_panel import BREAK_OPPORTUNITY
from mrfoundry.app.solidification_job import FileMark
from mrfoundry.app.solidification_rows import solidification_rows
from mrfoundry.app.solidification_series import (
    DECIDED_SOLVER_VERSION,
    SolidificationPlayback,
    load_playback,
    older_solver_can_differ,
    playback_of,
    solid_fraction_series,
    solidification_time_series,
    temperature_series,
)
from mrfoundry.core.profile import ProfileResolver, load_profile
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.solid import (
    RESULTS_FORMAT_VERSION,
    ResultsFileError,
    ResultsFileTooLargeError,
    RunSettings,
    SolidificationResult,
    load_solidification_result,
    save_solidification_result,
)
from mrfoundry.solid.solver import SOLVER_VERSION
from mrfoundry.workflow import (
    BodyRole,
    MoldAssemblyBody,
    SolidificationInputs,
    SolidificationRun,
    SourcedValue,
    run_solidification,
    save_solidification_run,
)

if TYPE_CHECKING:
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow
    from mrfoundry.app.time_series_view import TimeSeriesView

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
fake = importlib.import_module("fictitious_solidification")

_READ_TIMEOUT_S = 60.0
_ZERO_CELSIUS_K = 273.15
_VOXEL_M = 0.005
_SAND_M = 0.02
_SAND_CELLS = 4
"""Layers of sand on each side: ``_SAND_M`` in voxels of ``_VOXEL_M``."""
_METAL_SHAPE = (8, 6, 7)
"""The metal of :func:`_run` in voxels: 40 x 30 x (20 + 15) mm."""


def _run(folder: Path, *, stop: bool = False, end_time_s: float = 1000.0) -> SolidificationRun:
    """A block of 40 x 30 x 20 mm with a riser of 15 mm on one corner."""
    registry = build_reader_registry()
    meshes = []
    for name, bounds in {
        "block": ((0, 0, 0), (40, 30, 20)),
        "riser": ((0, 0, 20), (15, 15, 35)),
    }.items():
        trimesh.creation.box(bounds=bounds).export(folder / f"{name}.stl")
        meshes.append(registry.read(folder / f"{name}.stl", "mm").mesh)
    layer = public_layer()
    assert layer is not None
    profile = load_profile(
        fake.write_profile(folder / "profile"), public_materials_dir=layer.materials_dir
    )
    return run_solidification(
        meshes[0],
        SolidificationInputs(
            settings=RunSettings(
                end_time_s=end_time_s, output_times_s=(0.5, 1.5), stop_when_solid=True
            ),
            alloy_id=fake.ALLOY,
            sand_material=fake.SAND,
            pour_temperature_k=SourcedValue(1000.0, ()),
            mold_temperature_k=SourcedValue(300.0, ()),
            sand_thickness_m=_SAND_M,
            spacing_m=_VOXEL_M,
            bodies=(MoldAssemblyBody("top", BodyRole.RISER, meshes[1]),),
        ),
        resolver=ProfileResolver(profile),
        stop_requested=(lambda: True) if stop else None,
    )


@pytest.fixture(scope="module")
def folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The files of the tests; no test changes one."""
    return tmp_path_factory.mktemp("results")


@pytest.fixture(scope="module")
def results(folder: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The file of a finished run."""
    path = folder / "run.h5"
    save_solidification_run(_run(tmp_path_factory.mktemp("run")), path)
    return path


@pytest.fixture(scope="module")
def stopped(folder: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The file of a run that the user stopped."""
    path = folder / "stopped.h5"
    save_solidification_run(_run(tmp_path_factory.mktemp("stopped"), stop=True), path)
    return path


@pytest.fixture(scope="module")
def unfinished_run(tmp_path_factory: pytest.TempPathFactory) -> SolidificationRun:
    """A run that reached its end time before all metal was solid."""
    return _run(tmp_path_factory.mktemp("unfinished"), end_time_s=2.0)


@pytest.fixture(scope="module")
def unfinished(folder: Path, unfinished_run: SolidificationRun) -> Path:
    """The file of :func:`unfinished_run`."""
    path = folder / "unfinished.h5"
    save_solidification_run(unfinished_run, path)
    return path


def _changed(results: Path, name: str, **changes: Any) -> Path:
    """A results file like ``results`` with other fields of the result."""
    path = results.with_name(name)
    if not path.exists():
        result = dataclasses.replace(load_solidification_result(results), **changes)
        save_solidification_result(result, path)
    return path


@pytest.fixture(scope="module")
def no_fraction(results: Path) -> Path:
    """The file of an alloy without a solid fraction."""
    outputs = load_solidification_result(results).outputs
    return _changed(
        results,
        "no fraction.h5",
        outputs=tuple(dataclasses.replace(state, solid_fraction=None) for state in outputs),
    )


@pytest.fixture(scope="module")
def one_frame(results: Path) -> Path:
    return _changed(
        results, "one frame.h5", outputs=load_solidification_result(results).outputs[-1:]
    )


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


@pytest.fixture
def make_parent(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[Callable[[QRect], QWidget]]:
    """Makes a window on a screen with a given available area; request it before make_window."""
    from PySide6.QtWidgets import QWidget

    class Parent(QWidget):
        def __init__(self, available: QRect) -> None:
            super().__init__()
            self.available = available

        def screen(self) -> Any:
            return SimpleNamespace(availableGeometry=lambda: self.available)

    parents: list[QWidget] = []

    def make(available: QRect) -> QWidget:
        parents.append(Parent(available))
        return parents[-1]

    yield make
    for parent in parents:
        dispose_window(qapp, parent)


@pytest.fixture
def make_window(
    qapp: QApplication,
    switcher: LanguageSwitcher,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> Iterator[Callable[..., SolidificationResultsWindow]]:
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

    windows: list[SolidificationResultsWindow] = []

    def make(
        *, view_3d: bool = False, parent: QWidget | None = None
    ) -> SolidificationResultsWindow:
        windows.append(
            SolidificationResultsWindow(
                parent,
                view_3d=view_3d,
                decimal_point=lambda: language_decimal_point(switcher.language),
            )
        )
        return windows[-1]

    yield make
    for window in windows:
        dispose_window(qapp, window)


def _file_text(path: Path, text: str = "File: {file}, written {time}") -> str:
    """The text about the file ``path``, with its time in local time."""
    written = datetime.fromtimestamp(path.stat().st_mtime)
    return text.format(file=path.name, time=written.strftime("%Y-%m-%d %H:%M:%S"))


def _open(qapp: QApplication, window: SolidificationResultsWindow, path: Path) -> bool:
    """Open ``path`` and wait until it has been read; return whether it is shown."""
    ended: list[bool] = []
    window.reading_finished.connect(ended.append)
    assert window.open_file(path)
    _wait(qapp, lambda: bool(ended))
    window.reading_finished.disconnect(ended.append)
    assert not window.is_busy
    return ended[0]


def _wait(qapp: QApplication, done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + _READ_TIMEOUT_S
    while not done():
        assert time.monotonic() < deadline
        qapp.processEvents()
        time.sleep(0.001)


def _in_file(path: Path, name: str) -> NDArray[np.float64]:
    """A field of the file with the axes output, x, y, z."""
    with h5py.File(path, "r") as file:
        return np.asarray(file[name][()], dtype=np.float64).transpose(0, 3, 2, 1)


def _metal_in_file(path: Path) -> NDArray[np.bool_]:
    """The metal cells: those with a solid fraction."""
    metal: NDArray[np.bool_] = ~np.isnan(_in_file(path, "solid_fraction")[0])
    return metal


# -- the series ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("make", "name", "unit"),
    [(temperature_series, "temperature_k", "K"), (solid_fraction_series, "solid_fraction", "1")],
)
def test_the_frames_are_the_values_and_times_of_the_file(
    results: Path,
    make: Callable[[SolidificationResult], solidification_series.FieldSeries | None],
    name: str,
    unit: str,
) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesSource

    series = make(load_solidification_result(results))
    assert isinstance(series, TimeSeriesSource)
    assert series.unit == unit
    with h5py.File(results, "r") as file:
        times = file["output_time_s"][()].tolist()
    assert times[:2] == [0.5, 1.5]
    assert len(times) == series.frame_count == 3
    assert [series.frame_time_s(index) for index in range(series.frame_count)] == times

    metal, field = _metal_in_file(results), _in_file(results, name)
    inside = tuple(slice(_SAND_CELLS, _SAND_CELLS + n) for n in _METAL_SHAPE)
    assert metal[inside].sum() == metal.sum() == 8 * 6 * 4 + 3 * 3 * 3
    np.testing.assert_array_equal(series.grid.mask, metal[inside])
    for index in range(series.frame_count):
        expected = np.where(metal, field[index], np.nan)[inside]
        np.testing.assert_array_equal(series.frame_values(index), expected)
        assert np.isnan(series.frame_values(index)).any()  # the box has cells of sand
        assert not series.frame_values(index).flags.writeable
    # The values differ within a frame and between frames, else the comparison shows little.
    assert np.unique(field[1][metal]).size > 10
    assert not np.array_equal(field[1][metal], field[2][metal])


def _times_in_file(path: Path) -> NDArray[np.float64]:
    """The solidification times of the file with the axes x, y, z."""
    with h5py.File(path, "r") as file:
        times = np.asarray(file["solidification_time_s"][()], dtype=np.float64)
    return times.transpose(2, 1, 0)


@pytest.mark.parametrize("name", ["results", "stopped", "unfinished", "no_fraction"])
def test_the_solidification_time_is_the_field_of_the_file(
    name: str, results: Path, request: pytest.FixtureRequest
) -> None:
    path: Path = request.getfixturevalue(name)
    series = solidification_time_series(load_solidification_result(path))
    metal = _metal_in_file(results)  # the same model in every file
    inside = tuple(slice(_SAND_CELLS, _SAND_CELLS + n) for n in _METAL_SHAPE)
    np.testing.assert_array_equal(series.grid.mask, metal[inside])
    np.testing.assert_array_equal(series.frame_values(0), _times_in_file(path)[inside])
    assert not series.frame_values(0).flags.writeable
    with h5py.File(path, "r") as file:
        assert series.times_s == (file["output_time_s"][-1],)
    assert (series.quantity, series.unit, series.frame_count) == ("solidification_time", "s", 1)


def test_the_grid_lies_where_the_metal_is(results: Path) -> None:
    grid = temperature_series(load_solidification_result(results)).grid
    assert grid.mask.shape == _METAL_SHAPE
    assert grid.origin_m == pytest.approx((0.0, 0.0, 0.0), abs=1e-12)
    assert grid.spacing_m == pytest.approx((_VOXEL_M,) * 3)


def test_the_playback_keeps_no_array_of_the_result(results: Path) -> None:
    result = load_solidification_result(results)
    playback = playback_of(result)
    assert playback.solid_fraction is not None
    assert not np.shares_memory(
        playback.solidification_time.frames[0], result.solidification_time_s
    )
    for series in (playback.temperature, playback.solid_fraction, playback.solidification_time):
        for frame in series.frames:
            assert frame.base is None
            assert not any(np.shares_memory(frame, state.temperature_k) for state in result.outputs)
    assert playback.end_time_s == result.end_time_s
    assert playback.has_workflow_record
    assert not playback.stopped


def test_an_alloy_without_a_solid_fraction_has_no_such_series(no_fraction: Path) -> None:
    result = load_solidification_result(no_fraction)
    assert solid_fraction_series(result) is None
    assert load_playback(no_fraction).solid_fraction is None


def test_the_note_about_older_solvers_was_decided_for_the_solver_of_today() -> None:
    """If this fails, ``SOLVER_VERSION`` went up. Do what the comment in ``older_solver_can_differ``
    says before you change ``DECIDED_SOLVER_VERSION``."""
    assert DECIDED_SOLVER_VERSION == SOLVER_VERSION


@pytest.mark.parametrize(
    ("version", "ratios", "differs"),
    [
        # Rounding of the areas, as in the file of the worked example that version 4 wrote.
        (4, (0.9999999999999949, 0.9999999999999547), False),
        (4, (1.0 + 3e-6,), False),
        (4, (1.0 + 1e-5,), True),
        (4, (1.0 - 1e-5,), True),
        (4, (1.197,), True),  # a cylinder
        (4, (1.0, 1.199), True),  # a round riser on a plate
        (4, (1.199, 1.0), True),
        (4, (0.8, 1.2), True),  # each region counts, not their mean
        (4, (0.84,), True),  # a closed slot
        (4, (1.0, None), True),
        (4, (float("nan"),), True),
        (4, (), True),
        (3, (1.0,), True),
        (1, (1.0,), True),
        (None, (1.0,), True),
        (5, (1.197,), False),
        (5, (), False),
        (6, (1.197,), False),
    ],
)
def test_when_an_older_solver_can_give_other_times(
    version: int | None, ratios: tuple[float | None, ...], differs: bool
) -> None:
    assert older_solver_can_differ(version, ratios) is differs


def _with_record(results: Path, name: str, change: Callable[[dict[str, Any]], object]) -> Path:
    """A results file like ``results`` with a changed record of the solver."""
    record = copy.deepcopy(load_solidification_result(results).provenance)
    change(record)
    return _changed(results, name, provenance=record)


def _version(version: object, *ratios: object) -> Callable[[dict[str, Any]], None]:
    """Change the version of the solver, and the ratios of the metal regions if they are given."""

    def change(record: dict[str, Any]) -> None:
        record["solver"]["version"] = version
        regions = record["domain"]["generation"]["interfaces"]
        assert len(regions) == 2  # the block and the riser
        for region, ratio in zip(regions, ratios, strict=False):
            region["area_ratio"] = ratio

    return change


def _drop(record: dict[str, Any], *names: str) -> None:
    for name in names[:-1]:
        record = record[name]
    del record[names[-1]]


def _version_4_without(*names: str) -> Callable[[dict[str, Any]], None]:
    def change(record: dict[str, Any]) -> None:
        _version("4")(record)
        _drop(record, *names)

    return change


@pytest.mark.parametrize(
    ("name", "change", "older"),
    [
        ("along the grid", _version("4"), False),  # the block and riser of _run, as they are
        ("round", _version("4", 1.0, 1.199), True),
        ("no ratio", _version("4", 1.0, None), True),
        ("ratio is a text", _version("4", 1.0, "1.0"), True),
        ("no generation", _version_4_without("domain", "generation"), True),
        ("no interfaces", _version_4_without("domain", "generation", "interfaces"), True),
        ("version 3", _version("3"), True),
        ("version 5", _version("5", 1.0, 1.199), False),
        ("no version", lambda record: _drop(record, "solver", "version"), True),
        ("no solver", lambda record: _drop(record, "solver"), True),
        ("solver is a text", lambda record: record.update(solver="4"), True),
        ("no number", _version("5a"), True),
        ("version is a number", _version(5), True),
        ("too many digits", _version("5" * 5000), True),
    ],
)
def test_the_record_of_the_file_decides_about_an_older_solver(
    results: Path, name: str, change: Callable[[dict[str, Any]], None], older: bool
) -> None:
    assert load_playback(_with_record(results, f"{name}.h5", change)).older_solver is older


def test_the_series_module_does_not_import_qt() -> None:
    tree = ast.parse(inspect.getsource(solidification_series))
    modules = [
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module != "__future__"
    ]
    assert not [name for name in modules if "PySide6" in name or name.endswith("_view")]


# -- the window ----------------------------------------------------------------------------


def _drawn(window: SolidificationResultsWindow) -> NDArray[np.float64]:
    assert window.player is not None
    values = window.player.shown_values()
    assert values is not None
    return values


def test_temperature_and_solid_fraction_are_drawn_in_their_units(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window(view_3d=True)
    assert _open(qapp, window, results)
    assert window.player is not None
    assert [
        window.quantity_combo.itemText(item) for item in range(window.quantity_combo.count())
    ] == ["Temperature", "Solid fraction", "Solidification time"]

    metal = _metal_in_file(results)
    # The cells of the 3D view are in the order of VTK, x fastest.
    order = np.flatnonzero(metal.ravel(order="F"))
    kelvin, fraction = _in_file(results, "temperature_k"), _in_file(results, "solid_fraction")
    assert window.player.legend_title() == "Temperature [°C]"
    for index in range(len(kelvin)):
        window.player.set_frame(index)
        expected = kelvin[index].ravel(order="F")[order] - _ZERO_CELSIUS_K
        np.testing.assert_allclose(_drawn(window), expected, rtol=0, atol=1e-9)
    assert window.player.value_range == pytest.approx(
        (kelvin[:, metal].min() - _ZERO_CELSIUS_K, kelvin[:, metal].max() - _ZERO_CELSIUS_K)
    )

    window.player.set_frame(2)
    window.quantity_combo.setCurrentIndex(1)
    assert window.player.frame_index == 2
    assert window.player.legend_title() == "Solid fraction [%]"
    np.testing.assert_allclose(
        _drawn(window), 100.0 * fraction[2].ravel(order="F")[order], rtol=0, atol=1e-9
    )
    assert window.player.value_range == (0.0, 100.0)
    # Opaque, or the far side of the casting shines through the near one.
    actor = window.player._actor
    assert actor.GetMapper().GetLookupTable().IsOpaque()
    # The camera shows the whole casting: its center is the focal point.
    assert window.plotter is not None
    camera = window.plotter.renderer.GetActiveCamera()
    assert camera.GetFocalPoint() == pytest.approx((0.020, 0.015, 0.0175))
    # One player, one color bar: the one before is gone from the view.
    assert len(window.plotter.scalar_bars) == 1


def test_another_quantity_keeps_the_speed_and_goes_on_playing(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window()
    assert _open(qapp, window, results)
    before = window.player
    assert before is not None
    before.speed_combo.setCurrentIndex(0)
    before.set_frame(1)
    before.play()
    window.quantity_combo.setCurrentIndex(1)
    after = window.player
    assert after is not None
    assert after is not before
    assert not before.is_playing
    assert after.is_playing
    assert (after.frame_index, after.frames_per_second) == (1, before.frames_per_second)


def test_the_section_stays_for_a_quantity_and_is_off_for_another_file(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    stopped: Path,
) -> None:
    from mrfoundry.app.time_series_view import Section

    window = make_window(view_3d=True)
    assert _open(qapp, window, results)
    assert window.player is not None
    assert window.player.section.axis is None
    window.player.set_frame(1)
    window.player.play()
    section = Section(axis=1, layer=2, outline=True)
    window.player.set_section(section)
    assert window.player.is_playing

    inside = tuple(slice(_SAND_CELLS, _SAND_CELLS + n) for n in _METAL_SHAPE)
    metal = _metal_in_file(results)[inside][:, 2, :]
    for index, name in enumerate(("temperature_k", "solid_fraction")):
        window.quantity_combo.setCurrentIndex(index)
        assert window.player.section == section
        assert window.player.frame_index == 1
        assert window.player.is_playing
        stored = _in_file(results, name)[1][inside][:, 2, :][metal]
        shown = stored - _ZERO_CELSIUS_K if index == 0 else stored * 100.0
        np.testing.assert_array_equal(_drawn(window), shown)

    # A file that cannot be shown leaves the section; another file starts without one.
    assert not _open(qapp, window, results.with_name("missing.h5"))
    assert window.player.section == section
    assert _open(qapp, window, stopped)
    assert window.player.section.axis is None
    assert not window.player.section.outline


def test_without_opengl_only_the_controls_work(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window()
    assert window.plotter is None
    assert window.view_unavailable_label is not None
    assert "3D view is not available" in window.view_unavailable_label.text()
    assert _open(qapp, window, results)
    assert window.player is not None
    window.player.play()
    window.player.timer.timeout.emit()
    assert window.player.frame_index == 1
    assert "Frame 2 of" in window.player.time_label.text()
    assert "t = 1.5 s" in window.player.time_label.text()


def test_the_window_shows_the_file_and_what_to_know_about_it(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    messages = ("first <b>made-up</b> warning", "second made-up warning")
    path = _changed(
        results,
        "a <b>&name.h5" if sys.platform != "win32" else "a &name.h5",
        workflow_provenance=None,
        warnings=tuple(
            RuleWarning(code=WarningCode.LOW_CONFIDENCE, message=text, quantity="made_up")
            for text in (*messages, messages[0])
        ),
    )
    window = make_window()
    assert window.file_label.text() == "No results file is open."
    assert not window.quantity_combo.isEnabled()
    assert _open(qapp, window, path)
    assert window.path == path
    assert window.file_label.text() == _file_text(path)
    assert window.windowTitle() == f"{path.name} - Solidification results"
    assert window.message_label.isHidden()
    assert window.warnings_text.toPlainText() == "• " + "\n• ".join(messages)
    assert window.warnings_label.text() == "Warnings in the file, in English (2):"
    assert cli_solidify.NOT_VALIDATED in window.notes_label.text().lower()
    assert "stopped" not in window.notes_label.text()
    # Without the record of a workflow, whose warnings can then be missing.
    assert "warnings of the run can be missing" in window.notes_label.text()


def test_windows_of_files_with_one_name_show_when_each_was_written(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    stopped: Path,
    tmp_path: Path,
) -> None:
    path = tmp_path / "out.h5"
    texts = []
    windows = []
    for source, time_s in ((results, 1_700_000_000), (stopped, 1_700_000_001)):
        shutil.copyfile(source, path)  # the second run replaces the first one
        os.utime(path, (time_s, time_s))
        window = make_window()
        assert _open(qapp, window, path)
        assert window.file_label.text() == _file_text(path)
        texts.append(window.file_label.text())
        windows.append(window)
    assert texts[0] != texts[1]
    # The first window keeps the run that it has read, and its time.
    windows[0].retranslate_ui()
    assert windows[0].file_label.text() == texts[0]


@pytest.mark.parametrize("change", ["replaced", "no time", "no date"])
def test_a_file_without_a_known_time_is_shown_without_one(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    from mrfoundry.app import solidification_results_window

    path = Path(shutil.copyfile(results, tmp_path / "run.h5"))

    def read(asked: Path) -> SolidificationPlayback:
        playback = load_playback(asked)
        if change == "replaced":
            os.utime(asked, (1, 1))
        return playback

    monkeypatch.setattr(solidification_results_window, "load_playback", read)
    if change != "replaced":
        mark = None if change == "no time" else FileMark(1, 10**30)
        monkeypatch.setattr(solidification_results_window, "file_mark", lambda _path: mark)
    window = make_window()
    assert _open(qapp, window, path)
    assert window.file_label.text() == "File: run.h5"


def test_all_warnings_of_a_run_are_shown(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window()
    assert _open(qapp, window, results)
    warnings = load_solidification_result(results).warnings
    assert warnings
    for warning in warnings:
        assert f"• {warning.message}" in window.warnings_text.toPlainText()
    assert "warnings of the run can be missing" not in window.notes_label.text()


def test_an_alloy_without_a_solid_fraction_does_not_offer_it(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    no_fraction: Path,
) -> None:
    window = make_window()
    assert _open(qapp, window, results)
    window.quantity_combo.setCurrentIndex(1)
    # The chosen quantity does not exist in the next file.
    assert _open(qapp, window, no_fraction)
    names = [window.quantity_combo.itemText(item) for item in range(window.quantity_combo.count())]
    assert names == ["Temperature", "Solidification time"]
    assert window.quantity_combo.currentText() == "Temperature"
    assert window.player is not None
    assert window.player.legend_title() == "Temperature [°C]"


def test_another_file_keeps_the_chosen_quantity(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    stopped: Path,
) -> None:
    window = make_window()
    assert _open(qapp, window, results)
    window.quantity_combo.setCurrentIndex(1)
    assert _open(qapp, window, stopped)
    assert window.path == stopped
    assert window.quantity_combo.currentText() == "Solid fraction"
    assert window.player is not None
    assert window.player.legend_title() == "Solid fraction [%]"


def test_a_stopped_run_says_so(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], stopped: Path
) -> None:
    window = make_window()
    assert _open(qapp, window, stopped)
    end = load_solidification_result(stopped).end_time_s
    assert f"The run was stopped early, at {end:.4g} s." in window.notes_label.text()


def test_unfinished_is_what_mrf_solidify_calls_incomplete(
    tmp_path: Path, unfinished_run: SolidificationRun
) -> None:
    runs = {"unfinished": unfinished_run}
    for name, stop in {"finished": False, "stopped": True}.items():
        (tmp_path / name).mkdir()
        runs[name] = _run(tmp_path / name, stop=stop)
    said = {
        name: cli_solidify._outcome(solidification_rows(run)).startswith("INCOMPLETE")
        for name, run in runs.items()
    }
    assert said == {"unfinished": True, "finished": False, "stopped": True}
    assert {name: playback_of(run.result).unfinished for name, run in runs.items()} == said


def test_a_run_that_ended_before_all_metal_was_solid_says_so(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    results: Path,
    stopped: Path,
    unfinished: Path,
) -> None:
    window = make_window()
    assert _open(qapp, window, unfinished)
    assert "The run ended at 2 s, before all metal was solid." in window.notes_label.text()
    assert "stopped" not in window.notes_label.text()
    switcher.set_language("pl")
    qapp.processEvents()
    assert "w chwili 2 s, zanim cały metal zakrzepł." in window.notes_label.text()
    switcher.set_language("en")
    qapp.processEvents()
    # A finished run has no such note, and a stopped one has its own.
    for path in (results, stopped):
        assert _open(qapp, window, path)
        assert "before all metal was solid" not in window.notes_label.text()


def test_a_file_of_an_older_solver_says_so(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    results: Path,
) -> None:
    window = make_window()
    note = (
        "An older version of the solver calculated this run. Its times and temperatures can differ "
        "from those of today. Run the simulation again."
    )
    assert _open(qapp, window, _with_record(results, "old round.h5", _version("4", 1.0, 1.199)))
    assert note in window.notes_label.text().split("\n")
    switcher.set_language("pl")
    qapp.processEvents()
    assert (
        "Tę symulację obliczyła starsza wersja solvera. Jej czasy i temperatury mogą się różnić od "
        "tych, które daje obecna wersja. Uruchom symulację ponownie."
    ) in window.notes_label.text().split("\n")
    switcher.set_language("en")
    qapp.processEvents()
    for path in (results, _with_record(results, "old grid.h5", _version("4"))):
        assert _open(qapp, window, path)
        assert "older version" not in window.notes_label.text()


def test_one_frame_is_shown_and_does_not_play(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], one_frame: Path
) -> None:
    window = make_window(view_3d=True)
    assert _open(qapp, window, one_frame)
    assert window.player is not None
    assert window.player.time_label.text().startswith("Frame 1 of 1, t = ")
    window.player.play_button.click()
    assert not window.player.is_playing
    metal = _metal_in_file(one_frame)
    drawn = np.sort(_drawn(window)) + _ZERO_CELSIUS_K
    np.testing.assert_allclose(drawn, np.sort(_in_file(one_frame, "temperature_k")[0][metal]))


def test_the_texts_follow_the_language(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    stopped: Path,
) -> None:
    window = make_window()
    assert _open(qapp, window, stopped)
    assert not _open(qapp, window, stopped.with_name("missing.h5"))
    assert window.player is not None
    window.player.set_frame(window.player.source.frame_count - 1)
    switcher.set_language("pl")
    qapp.processEvents()
    assert window.windowTitle() == "stopped.h5 - Wyniki krzepnięcia"
    assert window.file_label.text() == _file_text(stopped, "Plik: {file}, zapisany {time}")
    assert window.quantity_combo.itemText(1) == "Udział fazy stałej"
    assert window.player.legend_title() == "Temperatura [°C]"
    end = load_solidification_result(stopped).end_time_s
    assert "." in f"{end:.4g}"
    shown = f"{end:.4g}".replace(".", ",")
    assert f"w chwili {shown} s." in window.notes_label.text()
    assert "nieporównana z pomiarami" in window.notes_label.text()
    assert window.player.time_label.text().endswith(" s")
    assert "," in window.player.time_label.text().split("t = ")[1]
    assert window.message_label.text() == "Nie otwarto pliku missing.h5. Nie znaleziono pliku."
    # A player made in Polish starts with the comma.
    window.quantity_combo.setCurrentIndex(1)
    assert window.player.legend_title() == "Udział fazy stałej [%]"
    assert "," in window.player.time_label.text().split("t = ")[1]


# -- the solidification time -----------------------------------------------------------------


_TIME = "Solidification time"


@pytest.fixture(scope="module")
def partly_solid(results: Path) -> Path:
    """The file of a run in which part of the metal, and not all of it, was not solid at the end."""
    times = load_solidification_result(results).solidification_time_s
    return _changed(
        results,
        "partly solid.h5",
        solidification_time_s=np.where(times > np.nanmedian(times), np.nan, times),
    )


def _choose(window: SolidificationResultsWindow, name: str) -> TimeSeriesView:
    """Choose a quantity by its name and return the player that shows it."""
    window.quantity_combo.setCurrentText(name)
    assert window.quantity_combo.currentText() == name
    assert window.player is not None
    return window.player


def _drawn_as_in_file(window: SolidificationResultsWindow, results: Path, path: Path) -> None:
    order = np.flatnonzero(_metal_in_file(results).ravel(order="F"))
    np.testing.assert_array_equal(_drawn(window), _times_in_file(path).ravel(order="F")[order])


def _color_of(player: TimeSeriesView, value: float) -> tuple[int, ...]:
    table = player._actor.GetMapper().GetLookupTable()
    color = [0.0] * 3
    table.GetColor(value, color)
    return tuple(round(255 * part) for part in color)


def test_the_solidification_time_of_a_finished_run_is_a_still_picture(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window(view_3d=True)
    assert _open(qapp, window, results)
    player = _choose(window, _TIME)
    times = _times_in_file(results)
    assert np.unique(times[~np.isnan(times)]).size > 10
    _drawn_as_in_file(window, results, results)
    assert player.legend_title() == "Solidification time [s]"
    assert player.value_range == (np.nanmin(times), np.nanmax(times))
    low, high = (f"{value:.4g}" for value in (np.nanmin(times), np.nanmax(times)))
    assert player.frame_values_label.text() == f"Metal voxels: lowest {low} s, highest {high} s."
    assert player.range_label.text() == f"Color range: {low}\N{EN DASH}{high} s"
    # Everything was solid, so there is no line about other metal.
    assert player.gap_label.isHidden()
    assert player.gap_sample.isHidden()

    reason = "One picture for the whole run: there is nothing to play."
    assert player.time_label.text() == reason
    for control in (player.slider, player.play_button, player.speed_combo):
        assert not control.isEnabled()
        assert control.toolTip() == reason
    player.play()
    assert not player.is_playing


@pytest.mark.parametrize("view_3d", [True, False])
def test_metal_that_was_not_solid_has_a_color_and_a_line_of_its_own(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    results: Path,
    partly_solid: Path,
    view_3d: bool,
) -> None:
    window = make_window(view_3d=view_3d)
    assert _open(qapp, window, partly_solid)
    player = _choose(window, _TIME)
    times = _times_in_file(partly_solid)
    metal = _metal_in_file(results)
    total, count = int(metal.sum()), int(np.isnan(times[metal]).sum())
    assert 0 < count < total
    low, high = (f"{value:.4g}" for value in (np.nanmin(times), np.nanmax(times)))
    assert player.frame_values_label.text() == (
        f"Metal voxels: lowest {low} s, highest {high} s. "
        f"Not solid at the end of the run: {count} of {total}."
    )
    assert not player.gap_label.isHidden()
    assert not player.gap_sample.isHidden()
    assert player.gap_label.text() == "Not solid at the end of the run"
    if view_3d:
        _drawn_as_in_file(window, results, partly_solid)
        red = _color_of(player, float("nan"))
        assert red == (0xD6, 0x27, 0x28)
        sample = player.gap_sample.pixmap().toImage().pixelColor(0, 0)
        assert (sample.red(), sample.green(), sample.blue()) == red
        # Far from every color of the bar, and opaque.
        assert player.value_range is not None
        lowest, highest = player.value_range
        bar = [_color_of(player, value) for value in np.linspace(lowest, highest, 256)]
        assert min(math.dist(red, color) for color in bar) > 100
        assert player._actor.GetMapper().GetLookupTable().IsOpaque()

    switcher.set_language("pl")
    qapp.processEvents()
    assert player.legend_title() == "Czas krzepnięcia [s]"
    assert player.gap_label.text() == "Metal niezakrzepły na końcu symulacji"
    assert player.time_label.text().startswith("Jeden obraz dla całej symulacji")
    assert f"{count} z {total}." in player.frame_values_label.text()


def test_a_run_in_which_nothing_froze_is_drawn_in_one_color(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    stopped: Path,
) -> None:
    """The run was stopped after its first step."""
    assert np.isnan(_times_in_file(stopped)).all()
    total = int(_metal_in_file(results).sum())
    window = make_window(view_3d=True)
    assert _open(qapp, window, stopped)
    player = _choose(window, _TIME)
    assert np.isnan(_drawn(window)).all()
    assert _drawn(window).size == total
    assert _color_of(player, float("nan")) == (0xD6, 0x27, 0x28)
    assert window.plotter is not None
    assert len(window.plotter.scalar_bars) == 0
    assert player.frame_values_label.text() == (
        f"Metal voxels: no values. Not solid at the end of the run: {total} of {total}."
    )
    assert player.range_label.text() == "No values to show."
    assert not player.gap_label.isHidden()
    _choose(window, "Temperature")
    assert len(window.plotter.scalar_bars) == 1


def test_the_frame_before_the_still_picture_comes_back(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window()
    assert _open(qapp, window, results)
    player = _choose(window, "Temperature")
    player.speed_combo.setCurrentIndex(0)
    player.set_frame(1)
    player.play()
    still = _choose(window, _TIME)
    assert not player.is_playing
    assert not still.is_playing
    after = _choose(window, "Solid fraction")
    assert (after.frame_index, after.speed_combo.currentIndex()) == (1, 0)
    assert not after.is_playing
    assert after.play_button.isEnabled()


def test_another_file_keeps_the_still_picture_and_starts_at_its_first_frame(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    partly_solid: Path,
    folder: Path,
) -> None:
    window = make_window()
    assert _open(qapp, window, results)
    _choose(window, "Temperature").set_frame(2)
    _choose(window, _TIME)
    # A file that cannot be read changes nothing.
    assert not _open(qapp, window, folder / "missing.h5")
    assert _choose(window, "Temperature").frame_index == 2
    _choose(window, _TIME)
    assert _open(qapp, window, partly_solid)
    assert window.quantity_combo.currentText() == _TIME
    assert _choose(window, "Temperature").frame_index == 0


def test_a_result_that_cannot_be_drawn_leaves_the_still_picture(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    stopped: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesView

    window = make_window()
    assert _open(qapp, window, results)
    _choose(window, "Solid fraction").set_frame(2)
    _choose(window, _TIME)
    calls: list[tuple[Any, ...]] = []

    def fail_once(*args: Any) -> Any:
        calls.append(args)
        if len(calls) == 1:
            raise MemoryError
        return TimeSeriesView(*args)

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.TimeSeriesView", fail_once)
    assert not _open(qapp, window, stopped)
    assert window.path == results
    assert window.quantity_combo.currentText() == _TIME
    assert _choose(window, "Solid fraction").frame_index == 2


# -- the size of the window ----------------------------------------------------------------


def _resize(qapp: QApplication, window: QWidget, width_px: int, height_px: int) -> None:
    """Resize ``window`` and let the event loop deliver the layout and the refit."""
    for _ in range(3):
        window.resize(width_px, height_px)
        for _ in range(5):
            qapp.processEvents()


def _smallest(qapp: QApplication, window: QWidget) -> tuple[int, int]:
    _resize(qapp, window, 1, 1)
    return window.width(), window.height()


def _assert_texts_are_whole(window: SolidificationResultsWindow) -> None:
    for label in (window.file_label, window.message_label, window.notes_label):
        assert label.isHidden() or label.height() >= label.heightForWidth(label.width())


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_long_name_does_not_make_the_window_wider(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    results: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
) -> None:
    switcher.set_language(language)
    window = make_window()
    window.show()
    assert _open(qapp, window, results)
    _resize(qapp, window, 900, 760)
    assert window.file_label.y() < window.open_button.geometry().bottom()  # beside the button
    short_px, _ = _smallest(qapp, window)

    # The reading goes on until the test has seen both messages, however busy the machine is.
    go_on = threading.Event()

    def read(path: Path) -> SolidificationPlayback:
        # The name is made up and not on the disk, where the path could be too long for Windows.
        if not path.name.startswith("a"):
            return load_playback(path)
        assert go_on.wait(_READ_TIMEOUT_S)
        return load_playback(results)

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.load_playback", read)
    # These names are not on the disk, so their time is made up.
    mark = FileMark(1, 1_700_000_000_000_000_000)
    monkeypatch.setattr("mrfoundry.app.solidification_results_window.file_mark", lambda _path: mark)
    long = tmp_path / ("a" * 192 + "<b>_1.h5")
    try:
        assert window.open_file(long)
        for close in (False, True):  # "Reading ...", then "... is still being read"
            if close:
                assert not window.close()
            assert long.name in window.message_label.full_text()
            assert _smallest(qapp, window)[0] <= short_px
    finally:
        go_on.set()
    _wait(qapp, lambda: not window.is_busy)
    assert window.path == long
    assert _smallest(qapp, window)[0] <= short_px
    _assert_texts_are_whole(window)
    # The whole name is there, wrapped and in the tool tip, and is not read as markup.
    shown = window.file_label.text().replace(BREAK_OPPORTUNITY, "")
    assert f": {long.name}, " in shown
    assert "&lt;b&gt;" in window.file_label.toolTip()
    assert window.file_label.y() > window.open_button.geometry().bottom()  # a row of its own

    assert not _open(qapp, window, tmp_path / ("b" * 200 + ".h5"))
    width_px, height_px = _smallest(qapp, window)
    assert width_px <= short_px
    assert height_px <= 720
    _assert_texts_are_whole(window)

    assert _open(qapp, window, results)
    assert _smallest(qapp, window)[0] == short_px
    assert ": run.h5, " in window.file_label.text()
    _resize(qapp, window, 900, 760)
    assert window.file_label.y() < window.open_button.geometry().bottom()


@pytest.mark.parametrize("scale", [1.0, 1.25])
def test_a_long_name_with_spaces_does_not_make_the_window_too_high(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    monkeypatch: pytest.MonkeyPatch,
    scale: float,
) -> None:
    monkeypatch.setattr(
        "mrfoundry.app.solidification_results_window.load_playback",
        lambda _path: load_playback(results),
    )
    # These names are not on the disk, so their time is made up.
    mark = FileMark(1, 1_700_000_000_000_000_000)
    monkeypatch.setattr("mrfoundry.app.solidification_results_window.file_mark", lambda _path: mark)
    window = make_window()
    font = window.font()
    font.setPointSizeF(font.pointSizeF() * scale)
    window.setFont(font)
    window.show()
    assert _open(qapp, window, results.with_name("copy of the cover " * 8 + ".h5"))
    width_px, height_px = _smallest(qapp, window)
    assert width_px >= 440  # narrower, the notes would take too many lines
    assert height_px <= 720
    assert ".h5, written " in window.file_label.full_text()
    assert window.file_label.y() > window.open_button.geometry().bottom()
    _assert_texts_are_whole(window)


def test_the_name_is_beside_the_button_whenever_it_fits_there(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "mrfoundry.app.solidification_results_window.load_playback",
        lambda _path: load_playback(results),
    )
    window = make_window()
    window.show()
    assert _open(qapp, window, results.with_name("casting_4711_solidification.h5"))

    def beside() -> bool:
        return window.file_label.y() < window.open_button.geometry().bottom()

    _resize(qapp, window, 1000, 760)
    assert beside()
    _smallest(qapp, window)
    assert not beside()
    _resize(qapp, window, 1000, 760)
    assert beside()
    # A larger font takes the place away without a change of the text or of the width.
    font = window.font()
    font.setPointSizeF(font.pointSizeF() * 6)
    window.file_label.setFont(font)
    for _ in range(5):
        qapp.processEvents()
    assert not beside()


@pytest.mark.parametrize(
    ("available_px", "opens_at_px"),
    [
        ((1920, 1040), (900, 760)),
        ((1280, 680), (900, 640)),  # 1920 x 1080 at 150 %, less a task bar of 40
        ((853, 440), (837, 400)),  # 1280 x 720 at 150 %, less a task bar of 40
    ],
)
def test_the_window_opens_no_larger_than_its_screen(
    make_parent: Callable[[QRect], QWidget],
    make_window: Callable[..., SolidificationResultsWindow],
    available_px: tuple[int, int],
    opens_at_px: tuple[int, int],
) -> None:
    from PySide6.QtCore import QRect, QSize

    available = QRect(0, 0, *available_px)
    window = make_window(parent=make_parent(available))
    # Before it is shown: a small real screen (a Windows CI runner) can limit the size then.
    assert window.size().toTuple() == opens_at_px
    assert available.contains(QRect(window.pos(), window.size() + QSize(16, 40)))


def test_the_window_keeps_its_least_height_on_a_lower_screen(
    qapp: QApplication,
    make_parent: Callable[[QRect], QWidget],
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
) -> None:
    from PySide6.QtCore import QRect

    window = make_window(parent=make_parent(QRect(0, 0, 600, 240)))
    assert window.size().toTuple() == (584, 200)
    window.show()
    assert _open(qapp, window, results)
    for _ in range(5):
        qapp.processEvents()
    assert window.height() == window.minimumHeight() > 200
    _assert_texts_are_whole(window)


@pytest.mark.skipif(sys.platform == "win32", reason="the 3D view has no size to measure")
@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("case", ["finished", "stopped", "message"])
def test_a_low_window_cuts_off_no_number_of_the_color_bar(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    results: Path,
    stopped: Path,
    language: str,
    case: str,
) -> None:
    from mrfoundry.app.time_series_view import Section

    switcher.set_language(language)
    window = make_window(view_3d=True)
    window.show()
    assert _open(qapp, window, results if case == "finished" else stopped)
    if case == "message":
        assert not _open(qapp, window, results.with_name("missing.h5"))
    plotter, player = window.plotter, window.player
    assert plotter is not None
    assert player is not None
    player.set_section(Section(axis=0, layer=1, outline=True))  # its texts are the longest
    for size in ((640, 480), (1, 1)):
        _resize(qapp, window, *size)
        assert plotter.height() >= 140
        assert window.width() <= 1280
        assert window.height() <= 720
        assert window.warnings_text.height() >= 40
        _assert_texts_are_whole(window)
        labels = player._legend_label_actors
        assert labels
        for label in labels:
            box = [0.0] * 4
            label.GetBoundingBox(plotter.renderer, box)
            _x, y = label.GetPositionCoordinate().GetComputedDisplayValue(plotter.renderer)
            assert y + box[2] >= 0


@pytest.mark.skipif(sys.platform == "win32", reason="the 3D view has no size to measure")
@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_color_bar_has_a_background_and_leaves_the_camera_alone(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    results: Path,
    language: str,
) -> None:
    """The casting can lie behind the texts; test_time_series_view.py measures their contrast."""
    switcher.set_language(language)
    window = make_window(view_3d=True)
    window.show()
    assert _open(qapp, window, results)
    plotter = window.plotter
    assert plotter is not None

    def assert_background() -> None:
        assert window.player is not None
        (bar,) = plotter.scalar_bars.values()
        labels = window.player._legend_label_actors
        assert labels
        for text in (bar.GetTitleTextProperty(), *(label.GetTextProperty() for label in labels)):
            assert text.GetBackgroundOpacity() >= 0.8
            assert text.GetBackgroundColor() == pytest.approx((1.0, 1.0, 1.0))

    default_size = window.width(), window.height()
    plotter.renderer.GetActiveCamera().Azimuth(30.0)
    plotter.renderer.GetActiveCamera().Dolly(1.5)
    moved = _camera(window)
    for quantity in (0, 1):
        window.quantity_combo.setCurrentIndex(quantity)
        assert window.player is not None
        for size in (default_size, (1, 1)):
            _resize(qapp, window, *size)
            for frame in range(window.player.source.frame_count):
                window.player.set_frame(frame)
                assert_background()
                assert _same_pose(_camera(window), moved)


# -- files that cannot be shown ------------------------------------------------------------


def _damaged(results: Path, folder: Path) -> Path:
    path = folder / "damaged.h5"
    data = bytearray(results.read_bytes())
    kelvin = load_solidification_result(results).outputs[1].temperature_k.T.tobytes()
    place = data.index(kelvin[:4096])
    data[place + 100] ^= 0xFF
    path.write_bytes(data)
    return path


def _newer(results: Path, folder: Path) -> Path:
    path = folder / "newer.h5"
    shutil.copyfile(results, path)
    with h5py.File(path, "r+") as file:
        file.attrs.modify("format_version", np.int64(RESULTS_FORMAT_VERSION + 1))
    return path


def _older(results: Path, folder: Path) -> Path:
    path = folder / "older.h5"
    shutil.copyfile(results, path)
    with h5py.File(path, "r+") as file:
        file.attrs.modify("format_version", np.int64(1))
    return path


def _text_file(_results: Path, folder: Path) -> Path:
    path = folder / "notes.h5"
    path.write_text("not a results file", "utf-8")
    return path


def _other_hdf5(_results: Path, folder: Path) -> Path:
    path = folder / "other.h5"
    with h5py.File(path, "w") as file:
        file["temperature_k"] = np.zeros(3)
    return path


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (lambda _results, folder: folder / "missing.h5", "The file was not found."),
        (lambda _results, folder: folder, "The path is a folder, not a file."),
        (_damaged, "It is damaged or is not a results file of a solidification run."),
        (_text_file, "It is damaged or is not a results file of a solidification run."),
        (_other_hdf5, "It is damaged or is not a results file of a solidification run."),
        (_newer, "It was made by a newer version of mrFOUNDRY. Update mrFOUNDRY to open it."),
        (_older, "This version of mrFOUNDRY does not read its format. Run the simulation again."),
    ],
    ids=["missing", "folder", "damaged", "text", "other HDF5", "newer", "older"],
)
def test_a_file_that_cannot_be_shown_leaves_the_open_result(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    tmp_path: Path,
    make: Callable[[Path, Path], Path],
    reason: str,
) -> None:
    window = make_window()
    assert _open(qapp, window, results)
    player = window.player
    assert player is not None
    window.quantity_combo.setCurrentIndex(1)
    player = window.player
    assert player is not None
    player.set_frame(2)
    notes, warnings = window.notes_label.text(), window.warnings_text.toPlainText()

    path = make(results, tmp_path)
    assert not _open(qapp, window, path)
    # The name of the folder of the test is so long that the shown text can have breaks in it.
    assert window.message_label.full_text() == f"{path.name} was not opened. {reason}"
    assert not window.message_label.isHidden()
    assert window.player is player
    assert (player.frame_index, window.quantity_combo.currentIndex()) == (2, 1)
    assert window.path == results
    assert window.file_label.text() == _file_text(results)
    assert window.notes_label.text() == notes
    assert window.warnings_text.toPlainText() == warnings
    assert window.open_button.isEnabled()

    # The next file that opens takes the message away.
    assert _open(qapp, window, results)
    assert window.message_label.text() == ""
    assert window.message_label.isHidden()


def test_a_result_that_cannot_be_drawn_leaves_the_open_one(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    stopped: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app.time_series_view import Section, TimeSeriesView

    window = make_window(view_3d=True)
    assert _open(qapp, window, results)
    window.quantity_combo.setCurrentIndex(1)
    assert window.player is not None
    window.player.set_frame(1)
    section = Section(axis=2, layer=1, outline=True)
    window.player.set_section(section)
    drawn = _drawn(window)

    calls: list[tuple[Any, ...]] = []

    def fail_once(*args: Any) -> Any:
        calls.append(args)
        if len(calls) == 1:
            raise MemoryError
        return TimeSeriesView(*args)

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.TimeSeriesView", fail_once)
    assert not _open(qapp, window, stopped)
    assert window.message_label.text() == (
        "stopped.h5 was not opened. There is not enough memory to read it. Close other programs."
    )
    assert window.path == results
    assert window.file_label.text() == _file_text(results)
    assert "stopped early" not in window.notes_label.text()
    assert window.quantity_combo.currentIndex() == 1
    assert window.player.frame_index == 1
    assert window.player.section == section
    np.testing.assert_array_equal(_drawn(window), drawn)
    assert window.open_button.isEnabled()


def test_the_first_file_can_fail_as_well(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], tmp_path: Path
) -> None:
    window = make_window(view_3d=True)
    assert not _open(qapp, window, tmp_path / "missing.h5")
    assert window.message_label.text() == "missing.h5 was not opened. The file was not found."
    assert window.file_label.text() == "No results file is open."
    assert window.player is None
    assert window.path is None


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            ResultsFileTooLargeError(
                "made up", size_bytes=9_500_000_000, limit_bytes=8_000_000_000
            ),
            "It holds 9500.0 MB of data, more than the 8000.0 MB that can be read.",
        ),
        (MemoryError(), "There is not enough memory to read it. Close other programs."),
    ],
    ids=["too large", "memory"],
)
def test_a_file_that_is_too_large_says_so(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    reason: str,
) -> None:
    def fail(_path: Path) -> SolidificationPlayback:
        raise error

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.load_playback", fail)
    window = make_window()
    assert not _open(qapp, window, results)
    assert window.message_label.text() == f"run.h5 was not opened. {reason}"


def test_without_h5py_the_window_says_what_is_missing(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("mrfoundry.solid.results_file.h5py", None)  # as after a failed import
    window = make_window()
    assert not _open(qapp, window, results)
    assert window.message_label.text() == (
        "run.h5 was not opened. This installation cannot read results files, because it has no "
        "h5py component."
    )


@pytest.mark.parametrize("error", [ResultsFileError("made up"), ImportError("made up")])
def test_the_worker_does_not_log_what_the_window_logs(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
) -> None:
    def fail(_path: Path) -> SolidificationPlayback:
        raise error

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.load_playback", fail)
    window = make_window()
    with caplog.at_level(logging.WARNING, logger="mrfoundry"):
        assert not _open(qapp, window, results)
    (record,) = caplog.records
    assert record.name == "mrfoundry.app.solidification_results_window"


# -- reading and closing -------------------------------------------------------------------


def test_the_file_is_read_in_another_thread_and_the_window_stays_open(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    go_on = threading.Event()
    threads: list[int] = []

    def slow(path: Path) -> SolidificationPlayback:
        threads.append(threading.get_ident())
        assert go_on.wait(_READ_TIMEOUT_S)
        return load_playback(path)

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.load_playback", slow)
    window = make_window()
    window.show()
    try:
        assert window.open_file(results)  # returns while the file is still read
        assert window.is_busy
        assert window.message_label.text() == "Reading run.h5..."
        assert not window.open_button.isEnabled()
        assert not window.open_file(results)
        assert not window.close()
        assert window.isVisible()
        assert window.message_label.text().startswith("run.h5 is still being read.")
    finally:
        go_on.set()
    _wait(qapp, lambda: not window.is_busy)
    assert threads
    assert threads[0] != threading.get_ident()
    assert window.player is not None
    assert window.message_label.text() == ""
    assert window.close()


def test_closing_stops_the_player_and_frees_the_view(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window(view_3d=True)
    assert _open(qapp, window, results)
    player, plotter = window.player, window.plotter
    assert player is not None
    assert plotter is not None
    player.play()
    assert player.is_playing
    assert window.close()
    assert not player.is_playing
    assert window.player is None
    assert window.plotter is None
    assert plotter._closed
    assert not window.open_file(results)
    assert not window.is_busy


def test_the_button_opens_the_chosen_file(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    answers = iter([("", ""), (str(results), "")])
    folders: list[str] = []

    def answer(_parent: object, _title: str, folder: str, _filter: str) -> tuple[str, str]:
        folders.append(folder)
        return next(answers)

    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(answer))
    window = make_window()
    window.open_button.click()  # canceled
    assert not window.is_busy
    window.open_button.click()
    _wait(qapp, lambda: not window.is_busy)
    assert window.path == results
    assert folders == ["", ""]


def test_no_shortcut_letter_is_used_twice(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    results: Path,
) -> None:
    window = make_window()
    assert _open(qapp, window, results)
    for language in ("en", "pl"):
        switcher.set_language(language)
        qapp.processEvents()
        player = window.player
        assert player is not None
        letters = [window.open_button.text(), window.quantity_label.text()]
        letters += [player.speed_label.text(), player.play_button.text()]
        letters += [player.section_label.text(), player.outline_check.text()]
        player.play()
        letters.append(player.play_button.text())
        player.pause()
        # Play and Pause are one button, which has one of its two texts at a time.
        used = [text[text.index("&") + 1].lower() for text in letters]
        assert len(set(used[:6])) == 6, used
        assert used[6] not in used[:3] + used[4:6], used


# -- the keyboard --------------------------------------------------------------------------

_needs_opengl = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)


def _tab_stops(window: SolidificationResultsWindow) -> list[QWidget]:
    """The widgets that Tab stops at, from the button at the top until it comes round again."""
    from PySide6.QtCore import Qt

    stops: list[QWidget] = []
    widget: QWidget = window.open_button
    while not stops or widget is not window.open_button:
        if (
            widget.focusPolicy() & Qt.FocusPolicy.TabFocus
            and widget.isEnabled()
            and widget.isVisibleTo(window)
        ):
            stops.append(widget)
        following = widget.nextInFocusChain()
        assert following is not None
        widget = following
    return stops


@pytest.mark.parametrize("view_3d", [True, False])
def test_tab_goes_down_the_window(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    stopped: Path,
    unfinished: Path,
    view_3d: bool,
) -> None:
    long_name = stopped.with_name("a" * 150 + ".h5")
    if not long_name.exists():
        shutil.copy(stopped, long_name)
    window = make_window(view_3d=view_3d)

    def expected() -> list[QWidget]:
        player = window.player
        assert player is not None
        view: list[QWidget] = [window.tabs]
        if window.plotter is not None:
            view.append(window.plotter)
        controls: list[QWidget] = [
            player.slider,
            player.frame_values_label,
            player.play_button,
            player.speed_combo,
        ]
        if player.is_still:
            controls = [player.frame_values_label]
        if window.plotter is not None:
            controls.append(player.section_combo)
            if player.section.axis is not None:
                controls += [player.section_slider, player.outline_check]
        assert player.range_label.text()  # with a text it is a Tab stop
        controls.append(player.range_label)
        if player.is_still:  # both files have metal that was not solid at the end
            controls.append(player.gap_label)
        top: list[QWidget] = [window.file_label, window.quantity_combo]
        if window.path == long_name:  # its row is below that of the quantity
            top.reverse()
        return [window.open_button, *top, *view, *controls, window.warnings_text]

    assert _open(qapp, window, stopped)
    assert window.warnings_text.toPlainText()
    assert _tab_stops(window) == expected()
    for name in ("Solid fraction", _TIME, "Solid fraction"):
        _choose(window, name)
        assert _tab_stops(window) == expected()
    assert window.player is not None
    window.player.section_combo.setCurrentIndex(1)
    assert _tab_stops(window) == expected()
    for path in (unfinished, long_name, unfinished):
        assert _open(qapp, window, path)
        window._keep_texts_whole()  # places the name, as a shown window does
        assert window.warnings_text.toPlainText()
        assert _tab_stops(window) == expected()


def test_the_3d_view_has_a_name_in_both_languages(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
) -> None:
    window = make_window(view_3d=True)
    assert window.plotter is not None
    assert window.plotter.accessibleName() == "3D view"
    switcher.set_language("pl")
    qapp.processEvents()
    assert window.plotter.accessibleName() == "Widok 3D"
    polish = make_window(view_3d=True)
    assert polish.plotter is not None
    assert polish.plotter.accessibleName() == "Widok 3D"


def _camera(window: SolidificationResultsWindow) -> CameraPose:
    assert window.plotter is not None
    return _camera_pose(window.plotter.renderer)


def _same_pose(one: CameraPose, other: CameraPose) -> bool:
    return all(
        np.allclose(a, b, rtol=0, atol=1e-9)
        for a, b in (
            (one.position_m, other.position_m),
            (one.focal_point_m, other.focal_point_m),
            (one.up, other.up),
        )
    )


def _shown(qapp: QApplication, window: SolidificationResultsWindow) -> None:
    from PySide6.QtTest import QTest

    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window), "the window must be active for its shortcuts"
    qapp.processEvents()


@_needs_opengl
def test_a_shown_picture_without_any_time_has_no_color_bar(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], stopped: Path
) -> None:
    """A shown view fits its color bar again when its size changes; here it has none."""
    window = make_window(view_3d=True)
    assert _open(qapp, window, stopped)
    player = _choose(window, _TIME)
    _shown(qapp, window)
    _resize(qapp, window, 700, 700)
    assert window.plotter is not None
    assert len(window.plotter.scalar_bars) == 0
    assert player.shown_legend_labels() == []
    _choose(window, "Temperature")
    assert len(window.plotter.scalar_bars) == 1


def _press(qapp: QApplication, widget: QWidget, keys: str) -> None:
    """Focus ``widget`` and press ``keys``, for example ``Ctrl+Left``, in it."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QTest

    widget.setFocus()
    assert qapp.focusWidget() is widget
    combination = QKeySequence(keys)[0]  # type: ignore[index]  # missing in the PySide6 stubs
    QTest.keyClick(widget, combination.key(), combination.keyboardModifiers())
    QTest.keyRelease(widget, Qt.Key.Key_Shift)  # no modifier stays held
    qapp.processEvents()


@_needs_opengl
def test_the_camera_keys_of_the_main_window_move_the_camera(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window(view_3d=True)
    _shown(qapp, window)
    assert _open(qapp, window, results)
    assert window.plotter is not None
    diagonal_m = float(np.linalg.norm((0.040, 0.030, 0.035)))
    angle_deg = window.plotter.renderer.GetActiveCamera().GetViewAngle()
    moves: dict[str, Callable[[CameraPose], CameraPose]] = {
        "+": lambda pose: zoomed_pose(pose, zoom_in=True, diagonal_m=diagonal_m),
        "-": lambda pose: zoomed_pose(pose, zoom_in=False, diagonal_m=diagonal_m),
    }
    for direction in Direction:
        arrow = direction.value.capitalize()
        moves[arrow] = partial(rotated_pose, direction=direction, angle_deg=15)
        moves[f"Shift+{arrow}"] = partial(rotated_pose, direction=direction, angle_deg=90)
        moves[f"Ctrl+{arrow}"] = partial(panned_pose, direction=direction, view_angle_deg=angle_deg)
    in_view_only = {
        shortcut.fallback for shortcut in WINDOW_SHORTCUTS.values() if shortcut.view_3d_only
    }
    assert {*moves, "F"} == in_view_only
    for keys, move in moves.items():
        before = _camera(window)
        _press(qapp, window.plotter, keys)
        assert not _same_pose(_camera(window), before), keys
        assert _same_pose(_camera(window), move(before)), keys


@_needs_opengl
def test_a_held_zoom_key_stops_at_the_limits_for_the_casting(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window(view_3d=True)
    _shown(qapp, window)
    assert _open(qapp, window, results)
    assert window.plotter is not None
    diagonal_m = float(np.linalg.norm((0.040, 0.030, 0.035)))
    for keys, limit in (("+", 5e-3), ("-", 1e2)):
        for _ in range(100):
            _press(qapp, window.plotter, keys)
        pose = _camera(window)
        distance_m = np.linalg.norm(pose.position_m - pose.focal_point_m)
        assert distance_m == pytest.approx(limit * diagonal_m), keys


@_needs_opengl
def test_the_standard_views_work_anywhere_in_the_window(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], stopped: Path
) -> None:
    window = make_window(view_3d=True)
    _shown(qapp, window)
    assert _open(qapp, window, stopped)
    assert window.plotter is not None
    assert window.player is not None
    up = np.array([0.0, 0.0, 1.0])
    for widget in (window.plotter, window.player.slider, window.warnings_text):
        for number, view in enumerate(StandardView, start=1):
            _press(qapp, widget, f"Ctrl+{number}")
            pose = _camera(window)
            direction, view_up = standard_view(view, up)
            offset_m = pose.position_m - pose.focal_point_m
            np.testing.assert_allclose(
                offset_m / np.linalg.norm(offset_m),
                direction / np.linalg.norm(direction),
                atol=1e-9,
            )
            np.testing.assert_allclose(pose.up, view_up, atol=1e-9)
            _press(qapp, window.plotter, "+")
            _press(qapp, window.plotter, "Ctrl+Left")
            assert not _same_pose(_camera(window), pose)
            _press(qapp, widget, "Ctrl+0")  # the whole model again, from the same side
            assert _same_pose(_camera(window), pose)


@_needs_opengl
def test_f_zooms_to_the_point_under_the_cursor(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    results: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QCursor

    window = make_window(view_3d=True)
    _shown(qapp, window)
    assert _open(qapp, window, results)
    plotter = window.plotter
    assert plotter is not None
    _press(qapp, plotter, "Ctrl+5")  # from above
    before = _camera(window)
    cursor = [plotter.mapToGlobal(QPoint(1, 1))]
    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: cursor[0]))
    _press(qapp, plotter, "F")
    assert _same_pose(_camera(window), before)  # the cursor is beside the casting

    cursor[0] = plotter.mapToGlobal(plotter.rect().center() + QPoint(plotter.height() // 8, 0))
    _press(qapp, plotter, "F")
    after = _camera(window)
    # Right of the center, on the top of the block beside the riser.
    assert after.focal_point_m[0] > before.focal_point_m[0] + 0.002
    assert after.focal_point_m[2] == pytest.approx(0.020, abs=1e-6)
    distance_m = np.linalg.norm(before.position_m - before.focal_point_m)
    distance_m += 0.0175 - 0.020  # from the center of the casting to its top
    assert np.linalg.norm(after.position_m - after.focal_point_m) < distance_m

    # Held, F zooms only once; the other keys repeat.
    repeating = {
        action.shortcut().toString(): action.autoRepeat()
        for action in plotter.actions()
        if not action.shortcut().isEmpty()
    }
    assert not repeating.pop("F")
    assert repeating
    assert all(repeating.values())


def test_another_file_does_not_move_the_focus_to_the_warnings(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    stopped: Path,
    unfinished: Path,
) -> None:
    window = make_window(view_3d=False)
    _shown(qapp, window)
    assert _open(qapp, window, stopped)
    for path in (unfinished, stopped):
        assert window.player is not None
        window.player.slider.setFocus()
        assert _open(qapp, window, path)
        assert window.focusWidget() is window.open_button
    # A focus outside the player stays where it is.
    window.quantity_combo.setFocus()
    assert _open(qapp, window, unfinished)
    assert window.focusWidget() is window.quantity_combo


@_needs_opengl
def test_the_view_keys_do_nothing_elsewhere_or_without_a_result(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window(view_3d=True)
    _shown(qapp, window)
    assert window.plotter is not None
    empty = _camera(window)
    for keys in ("Left", "Ctrl+Left", "+", "F", "Ctrl+0", "Ctrl+1"):
        _press(qapp, window.plotter, keys)
        assert _same_pose(_camera(window), empty), keys

    assert _open(qapp, window, results)
    assert window.player is not None
    before = _camera(window)
    for keys in ("Left", "+", "-", "F"):
        _press(qapp, window.player.speed_combo, keys)
    _press(qapp, window.player.slider, "Right")
    assert window.player.frame_index == 1  # the slider keeps its arrow keys
    assert _same_pose(_camera(window), before)
    # Another quantity is another player in the same view, with the same camera and keys.
    window.quantity_combo.setCurrentIndex(1)
    assert _same_pose(_camera(window), before)
    _press(qapp, window.plotter, "Left")
    assert not _same_pose(_camera(window), before)


@_needs_opengl
def test_the_keys_act_in_the_active_window_only(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    first, second = make_window(view_3d=True), make_window(view_3d=True)
    for window in (first, second):
        _shown(qapp, window)
        assert _open(qapp, window, results)
    before = _camera(first)
    assert second.plotter is not None
    for keys in ("Ctrl+1", "Left"):
        _press(qapp, second.plotter, keys)
    assert _same_pose(_camera(first), before)
    assert not _same_pose(_camera(second), before)
