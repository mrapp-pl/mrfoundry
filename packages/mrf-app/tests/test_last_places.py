"""Where each body froze last: the finder, the page with the table, and the markers in the 3D view.

The runs use FICTITIOUS materials (``fictitious_solidification.py``). The expected places are read
from the bodies of the generated grid (``run.domain.body_ids``), which a results file does not have.
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import numpy as np
import pytest
import pyvista as pv
import trimesh
from numpy.typing import NDArray

from mrfoundry.app import last_places
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.last_places import BodyLastPlace, NoPlace, find_last_places
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.solidification_series import load_playback, playback_of
from mrfoundry.core.profile import ProfileResolver, load_profile
from mrfoundry.mesh import MaterialCategory, VoxelGrid
from mrfoundry.solid import RunSettings, load_solidification_result, save_solidification_result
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
    from PySide6.QtWidgets import QApplication, QWidget
    from pyvistaqt import QtInteractor

    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
fake = importlib.import_module("fictitious_solidification")

_READ_TIMEOUT_S = 60.0
_VOXEL_M = 0.005
_CASTING, _RISER = MaterialCategory.CASTING, MaterialCategory.RISER

type _Boxes = dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]]

_TWO_RISERS: _Boxes = {
    "casting": ((0, 0, 0), (60, 30, 20)),
    "small": ((0, 0, 20), (15, 15, 35)),
    "large": ((35, 0, 20), (60, 25, 45)),
}
_EQUAL_RISERS: _Boxes = {
    "casting": ((0, 0, 0), (80, 30, 20)),
    "left": ((0, 0, 20), (20, 30, 50)),
    "right": ((60, 0, 20), (80, 30, 50)),
}
"""Symmetric about x = 40 mm and y = 15 mm."""


def _run(folder: Path, boxes: _Boxes, end_time_s: float = 1000.0) -> SolidificationRun:
    """A run of boxes in mm: the casting, then the risers."""
    registry = build_reader_registry()
    meshes = {}
    for name, bounds in boxes.items():
        trimesh.creation.box(bounds=bounds).export(folder / f"{name}.stl")
        meshes[name] = registry.read(folder / f"{name}.stl", "mm").mesh
    layer = public_layer()
    assert layer is not None
    profile = load_profile(
        fake.write_profile(folder / "profile"), public_materials_dir=layer.materials_dir
    )
    casting, *risers = meshes
    return run_solidification(
        meshes[casting],
        SolidificationInputs(
            settings=RunSettings(
                end_time_s=end_time_s, output_times_s=(0.5,), stop_when_solid=True
            ),
            alloy_id=fake.ALLOY,
            sand_material=fake.SAND,
            pour_temperature_k=SourcedValue(1000.0, ()),
            mold_temperature_k=SourcedValue(300.0, ()),
            sand_thickness_m=0.02,
            spacing_m=_VOXEL_M,
            bodies=tuple(MoldAssemblyBody(name, BodyRole.RISER, meshes[name]) for name in risers),
        ),
        resolver=ProfileResolver(profile),
    )


@dataclasses.dataclass(frozen=True)
class _Case:
    run: SolidificationRun
    path: Path


def _case(folder: Path, boxes: _Boxes, end_time_s: float = 1000.0) -> _Case:
    run = _run(folder, boxes, end_time_s)
    path = folder / "run.h5"
    save_solidification_run(run, path)
    return _Case(run, path)


@pytest.fixture(scope="module")
def two_risers(tmp_path_factory: pytest.TempPathFactory) -> _Case:
    return _case(tmp_path_factory.mktemp("two"), _TWO_RISERS)


@pytest.fixture(scope="module")
def equal_risers(tmp_path_factory: pytest.TempPathFactory) -> _Case:
    return _case(tmp_path_factory.mktemp("equal"), _EQUAL_RISERS)


@pytest.fixture(scope="module")
def ended_early(two_risers: _Case, tmp_path_factory: pytest.TempPathFactory) -> _Case:
    """The small riser is solid at the end, the casting and the large riser are not."""
    small_s = two_risers.run.bodies[1].last_solidification_time_s
    large_s = two_risers.run.bodies[2].last_solidification_time_s
    assert small_s is not None
    assert large_s is not None
    return _case(tmp_path_factory.mktemp("early"), _TWO_RISERS, (small_s + large_s) / 2)


@pytest.fixture(scope="module")
def without_bodies(two_risers: _Case) -> Path:
    """What a file of version 3 gives: a record in which the bodies are not known."""
    result = load_solidification_result(two_risers.path)
    assert result.workflow_provenance is not None
    path = two_risers.path.with_name("version 3.h5")
    record = {**result.workflow_provenance, "bodies": None}
    save_solidification_result(dataclasses.replace(result, workflow_provenance=record), path)
    return path


def _last_voxels_m(run: SolidificationRun, number: int) -> NDArray[np.float64]:
    """Centers of the voxels of body ``number`` (from 1) that froze last, from the body IDs."""
    ids = run.domain.body_ids
    assert ids is not None
    low = np.asarray(run.domain.body_ids_low)
    box = tuple(slice(start, start + count) for start, count in zip(low, ids.shape, strict=True))
    times_s = np.where(ids == number, run.result.solidification_time_s[box], -np.inf)
    cells = np.argwhere(times_s == times_s.max()) + low
    domain = run.result.domain
    centers_m: NDArray[np.float64] = np.asarray(domain.origin_m) + (cells + 0.5) * np.asarray(
        domain.spacing_m
    )
    return centers_m


def _place_m(grid: VoxelGrid, place: BodyLastPlace) -> list[float]:
    assert place.cell is not None
    return [float(grid.centers_m(axis)[index]) for axis, index in enumerate(place.cell)]


def _is_among(place_m: list[float], voxels_m: NDArray[np.float64]) -> bool:
    return bool(np.isclose(voxels_m, place_m, rtol=0.0, atol=1e-9).all(axis=1).any())


_needs_opengl = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)


# -- the places ------------------------------------------------------------------------------


def test_the_places_are_those_of_the_bodies_of_the_grid(two_risers: _Case) -> None:
    playback = load_playback(two_risers.path)
    grid = playback.solidification_time.grid
    names = [place.name for place in playback.last_places]
    assert names == list(two_risers.run.domain.metal_bodies)
    assert names[1:] == ["small", "large"]
    for number, place in enumerate(playback.last_places, start=1):
        voxels_m = _last_voxels_m(two_risers.run, number)
        assert len(voxels_m) == 1  # the model has no symmetry
        assert _place_m(grid, place) == pytest.approx(voxels_m[0], abs=1e-9)
        assert (place.place_count, place.body_certain, place.no_place) == (1, True, None)
        assert place.cell is not None
        assert playback.solidification_time.frame_values(0)[place.cell] == place.time_s


def test_equal_risers_get_a_place_each_and_the_doubt_is_kept(equal_risers: _Case) -> None:
    playback = load_playback(equal_risers.path)
    casting, left, right = playback.last_places
    grid = playback.solidification_time.grid
    # Two places in the casting, below the risers, and the casting is the only body of its kind.
    assert (casting.place_count, casting.body_certain) == (2, True)
    assert _is_among(_place_m(grid, casting), _last_voxels_m(equal_risers.run, 1))
    assert left.time_s == right.time_s
    for riser in (left, right):
        assert (riser.place_count, riser.body_certain) == (2, False)
    of_both = [_last_voxels_m(equal_risers.run, number) for number in (2, 3)]
    # One in each riser, whichever row it is in.
    for voxels_m in of_both:
        assert sum(_is_among(_place_m(grid, riser), voxels_m) for riser in (left, right)) == 1


def test_a_body_that_was_not_solid_has_no_place(ended_early: _Case) -> None:
    playback = load_playback(ended_early.path)
    casting, small, large = playback.last_places
    for place in (casting, large):
        assert (place.no_place, place.cell, place.time_s) == (NoPlace.NOT_SOLID, None, None)
    assert small.no_place is None
    [voxel_m] = _last_voxels_m(ended_early.run, 2)
    assert _place_m(playback.solidification_time.grid, small) == pytest.approx(voxel_m, abs=1e-9)


@pytest.mark.parametrize("record", ["version 3", "none"])
def test_a_file_without_the_bodies_has_one_place_for_all_metal(
    two_risers: _Case, without_bodies: Path, record: str
) -> None:
    result = load_solidification_result(without_bodies)
    if record == "none":
        result = dataclasses.replace(result, workflow_provenance=None)
    playback = playback_of(result)
    [place] = playback.last_places
    last = max(two_risers.run.bodies, key=lambda body: body.last_solidification_time_s or 0.0)
    number = two_risers.run.bodies.index(last) + 1
    assert (place.name, place.category) == (None, None)
    assert place.time_s == last.last_solidification_time_s
    [voxel_m] = _last_voxels_m(two_risers.run, number)
    assert _place_m(playback.solidification_time.grid, place) == pytest.approx(voxel_m, abs=1e-9)


def _body(name: str, time_s: float | None, volume_m3: float = 1.0) -> dict[str, Any]:
    return {
        "name": name,
        "category": "riser",
        "volume_m3": volume_m3,
        "last_solidification_time_s": time_s,
        "unfinished_volume_m3": 0.0 if time_s is not None else volume_m3,
    }


def _find(times_s: list[float], *bodies: dict[str, Any]) -> tuple[BodyLastPlace, ...]:
    """Places in a row of riser voxels along x; index 0 of x is a casting voxel."""
    values = np.asarray(times_s).reshape(-1, 1, 1)
    riser = np.ones(values.shape, dtype=np.bool_)
    riser[0] = False
    return find_last_places(values, {_CASTING: ~riser, _RISER: riser}, bodies)


@pytest.mark.parametrize(
    ("other", "certain"),
    [
        (_body("b", 3.0), True),  # was solid before, so it has no voxel of this time
        (_body("b", 9.0), False),
        (_body("b", None), False),
        (_body("b", None, 0.0), True),  # has no voxel at all
        ({**_body("b", 9.0), "category": "casting"}, True),
    ],
)
def test_only_a_body_that_froze_no_earlier_makes_two_places_uncertain(
    other: dict[str, Any], certain: bool
) -> None:
    place = _find([5.0, 5.0, 3.0, 5.0, 9.0, np.nan], _body("a", 5.0), other)[0]
    # The voxel of the casting has the time as well and does not count.
    assert (place.cell, place.place_count, place.body_certain) == ((1, 0, 0), 2, certain)


def test_touching_voxels_are_one_place_and_its_middle_is_marked() -> None:
    [place, _other] = _find([1.0, 2.0, 5.0, 5.0, 5.0, 9.0], _body("a", 5.0), _body("b", 9.0))
    assert (place.cell, place.place_count, place.body_certain) == ((3, 0, 0), 1, True)


def test_equal_risers_that_touch_share_a_place_and_it_is_not_certain(tmp_path: Path) -> None:
    boxes: _Boxes = {
        "casting": ((0, 0, 0), (40, 40, 20)),
        "left": ((0, 0, 20), (20, 40, 60)),
        "right": ((20, 0, 20), (40, 40, 60)),
    }
    _casting, left, right = load_playback(_case(tmp_path, boxes).path).last_places
    assert left.time_s == right.time_s
    assert left.cell == right.cell
    for riser in (left, right):
        assert (riser.place_count, riser.body_certain) == (1, False)


def test_a_single_place_is_certain_when_another_body_froze_later() -> None:
    place = _find([0.0, 5.0, 3.0, 9.0], _body("a", 5.0), _body("b", 9.0))[0]
    assert (place.cell, place.place_count, place.body_certain) == ((1, 0, 0), 1, True)


def test_places_that_differ_only_by_rounding_are_counted() -> None:
    low_s, high_s = 7.69345221028642, 7.693452210286421
    assert low_s < high_s
    [place] = _find([0.0, low_s, 3.0, high_s], _body("a", high_s))
    assert (place.cell, place.place_count) == ((3, 0, 0), 2)  # the true maximum is marked
    first, second = _find([0.0, low_s, 3.0, high_s], _body("a", low_s), _body("b", high_s))
    assert (first.cell, second.cell) == ((1, 0, 0), (3, 0, 0))
    assert not first.body_certain
    assert not second.body_certain
    # A real difference, however small, is not rounding.
    [place] = _find([0.0, high_s * (1 - 1e-6), 3.0, high_s], _body("a", high_s))
    assert place.place_count == 1


def test_a_body_without_a_voxel_and_a_time_that_is_not_there() -> None:
    empty, unknown = _find([1.0, 2.0, 5.0], _body("a", None, 0.0), _body("b", 4.0))
    assert (empty.no_place, empty.cell) == (NoPlace.NO_VOXEL, None)
    assert (unknown.no_place, unknown.cell, unknown.time_s) == (NoPlace.NOT_FOUND, None, 4.0)


def test_metal_that_was_not_solid_has_no_place_when_the_bodies_are_not_known() -> None:
    masks = {_CASTING: np.ones((3, 1, 1), dtype=np.bool_)}
    times_s = np.asarray([1.0, np.nan, 2.0]).reshape(3, 1, 1)
    [place] = find_last_places(times_s, masks, None)
    assert (place.no_place, place.cell) == (NoPlace.NOT_SOLID, None)


def test_the_module_does_not_import_qt() -> None:
    code = "import sys, mrfoundry.app.last_places; assert 'PySide6.QtCore' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)
    assert "PySide6" not in inspect.getsource(last_places)


# -- the window ------------------------------------------------------------------------------


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


@pytest.fixture
def make_window(
    qapp: QApplication,
    switcher: LanguageSwitcher,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> Iterator[Callable[..., SolidificationResultsWindow]]:
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

    windows: list[SolidificationResultsWindow] = []

    def make(path: Path, *, view_3d: bool = True) -> SolidificationResultsWindow:
        window = SolidificationResultsWindow(
            view_3d=view_3d, decimal_point=lambda: language_decimal_point(switcher.language)
        )
        windows.append(window)
        _open(qapp, window, path)
        return window

    yield make
    for window in windows:
        dispose_window(qapp, window)


def _open(qapp: QApplication, window: SolidificationResultsWindow, path: Path) -> None:
    ended: list[bool] = []
    window.reading_finished.connect(ended.append)
    assert window.open_file(path)
    deadline = time.monotonic() + _READ_TIMEOUT_S
    while not ended:
        assert time.monotonic() < deadline
        qapp.processEvents()
        time.sleep(0.001)
    window.reading_finished.disconnect(ended.append)
    assert ended == [True]


def _rows(window: SolidificationResultsWindow) -> list[list[str]]:
    table = window.places_page.table
    rows = []
    for row in range(table.rowCount()):
        items = [table.item(row, column) for column in range(table.columnCount())]
        rows.append([item.text() for item in items if item is not None])
    return rows


def _click(window: SolidificationResultsWindow, row: int) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    table = window.places_page.table
    item = table.item(row, 1)
    assert item is not None
    center = table.visualItemRect(item).center()
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=center)


_PLACES_TAB = 3


@_needs_opengl
@pytest.mark.gui
def test_a_row_for_each_body_and_a_click_goes_there(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    two_risers: _Case,
) -> None:
    from mrfoundry.app.time_series_view import Section

    window = make_window(two_risers.path)
    window.show()
    assert window.tabs.tabText(_PLACES_TAB) == "Last to freeze"
    window.tabs.setCurrentIndex(_PLACES_TAB)
    qapp.processEvents()
    page, player = window.places_page, window.player
    assert page.isVisible()
    assert player is not None
    assert "not a prediction of porosity" in page.meaning_label.text()
    rows = _rows(window)
    assert [row[1] for row in rows] == ["Casting", "Riser (small)", "Riser (large)"]
    for number, (row, body) in enumerate(zip(rows, two_risers.run.bodies, strict=True), start=1):
        [voxel_m] = _last_voxels_m(two_risers.run, number)
        assert row[0] == str(number)
        assert row[2] == f"{body.last_solidification_time_s:.4g} s"
        assert row[3] == "; ".join(f"{value * 1000:.4g}" for value in voxel_m)
        assert row[4] == ""

    places = load_playback(two_risers.path).last_places
    assert player.section == Section()
    cell = places[2].cell
    assert cell is not None
    _click(window, 2)
    assert (player.section.axis, player.section.layer) == (0, cell[0])
    assert window.tabs.currentIndex() == 0
    # Along the axis that is chosen, and the outline stays.
    player.set_section(Section(axis=2, layer=0, outline=True))
    window.tabs.setCurrentIndex(_PLACES_TAB)
    qapp.processEvents()
    _click(window, 1)
    cell = places[1].cell
    assert cell is not None
    section = player.section
    assert (section.axis, section.layer, section.outline) == (2, cell[2], True)


@_needs_opengl
@pytest.mark.gui
def test_enter_goes_there_as_well(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], two_risers: _Case
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window = make_window(two_risers.path)
    window.show()
    window.tabs.setCurrentIndex(_PLACES_TAB)
    qapp.processEvents()
    table = window.places_page.table
    table.setFocus()
    table.setCurrentCell(1, 0)
    assert window.tabs.currentIndex() == _PLACES_TAB  # the arrow keys only move in the table
    QTest.keyClick(table, Qt.Key.Key_Return)
    assert window.tabs.currentIndex() == 0
    assert window.player is not None
    assert window.player.section.axis == 0


@pytest.mark.gui
def test_the_markers_stay_for_every_quantity_and_can_be_turned_off(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    two_risers: _Case,
    ended_early: _Case,
) -> None:
    window = make_window(two_risers.path)
    markers, plotter = window.last_place_markers, window.plotter
    assert markers is not None
    assert plotter is not None

    def shown() -> list[str]:
        drawn = plotter.renderer.GetViewProps()
        return [
            label.GetInput()
            for label in markers.labels
            if drawn.IsItemPresent(label) and label.GetVisibility()
        ]

    for quantity in range(window.quantity_combo.count()):
        window.quantity_combo.setCurrentIndex(quantity)
        assert shown() == ["1", "2", "3"]
    window.places_page.markers_check.setChecked(False)
    assert shown() == []
    window.quantity_combo.setCurrentIndex(0)
    _open(qapp, window, ended_early.path)
    assert shown() == []  # another file keeps the choice
    window.places_page.markers_check.setChecked(True)
    assert shown() == ["2"]  # the number of its row
    count = plotter.renderer.GetViewProps().GetNumberOfItems()
    _open(qapp, window, ended_early.path)
    assert plotter.renderer.GetViewProps().GetNumberOfItems() == count


@_needs_opengl
@pytest.mark.gui
def test_a_body_without_a_place_says_why_and_a_click_does_nothing(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], ended_early: _Case
) -> None:
    window = make_window(ended_early.path)
    window.show()
    window.tabs.setCurrentIndex(_PLACES_TAB)
    qapp.processEvents()
    rows = _rows(window)
    note = "Not solid at the end of the run, so there is no last place."
    assert [row[4] for row in rows] == [note, "", note]
    assert rows[0][2:4] == ["—", "—"]
    _click(window, 0)
    assert window.tabs.currentIndex() == _PLACES_TAB
    assert window.player is not None
    assert window.player.section.axis is None


@pytest.mark.gui
def test_the_page_tells_what_is_not_certain_in_both_languages(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    equal_risers: _Case,
    without_bodies: Path,
) -> None:
    window = make_window(equal_risers.path)
    casting, left, right = (row[4] for row in _rows(window))
    assert casting.startswith("2 places froze last at the same time")
    assert left == right
    assert left.startswith("Not certain: 2 places have this time")
    assert "does not say when each body froze" not in window.places_page.meaning_label.text()
    _open(qapp, window, without_bodies)
    assert [row[1] for row in _rows(window)] == ["All metal"]
    assert "does not say when each body froze" in window.places_page.meaning_label.text()

    switcher.set_language("pl")
    qapp.processEvents()
    assert [row[1] for row in _rows(window)] == ["Cały metal"]
    assert "nie mówi, kiedy zakrzepła każda bryła" in window.places_page.meaning_label.text()
    assert "nie jest prognoza porowatości" in window.places_page.meaning_label.text()
    _open(qapp, window, equal_risers.path)
    assert [row[1] for row in _rows(window)] == ["Odlew", "Nadlew (left)", "Nadlew (right)"]
    assert "," in _rows(window)[1][3]
    assert _rows(window)[1][4].startswith("Niepewne: miejsc z tym czasem jest 2")


@pytest.mark.gui
def test_without_a_3d_view_there_is_only_the_table(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], two_risers: _Case
) -> None:
    window = make_window(two_risers.path, view_3d=False)
    window.show()
    window.tabs.setCurrentIndex(_PLACES_TAB)
    qapp.processEvents()
    assert len(_rows(window)) == 3
    assert window.places_page.markers_check.isHidden()
    assert "Click a row" not in window.places_page.meaning_label.text()
    _click(window, 0)
    assert window.tabs.currentIndex() == _PLACES_TAB


@_needs_opengl
@pytest.mark.gui
@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_page_fits_a_small_screen_and_its_shortcut_is_its_own(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    without_bodies: Path,
    language: str,
) -> None:
    switcher.set_language(language)
    window = make_window(without_bodies)
    window.show()
    window.tabs.setCurrentIndex(_PLACES_TAB)
    window.resize(1, 1)
    for _ in range(5):
        qapp.processEvents()
    assert window.width() <= 1280
    assert window.height() <= 720
    page, player = window.places_page, window.player
    assert player is not None
    label = page.meaning_label
    assert label.height() >= label.heightForWidth(label.width())
    texts = [
        window.open_button.text(),
        window.quantity_label.text(),
        player.speed_label.text(),
        player.play_button.text(),
        player.section_label.text(),
        player.outline_check.text(),
        page.markers_check.text(),
    ]
    player.play()
    texts.append(player.play_button.text())
    player.pause()
    letters = [text[text.index("&") + 1].lower() for text in texts]
    assert letters[6] not in letters[:6] + letters[7:], letters


# -- the markers -----------------------------------------------------------------------------


@_needs_opengl
@pytest.mark.gui
def test_a_marker_is_seen_through_the_metal_and_follows_the_camera(qapp: QApplication) -> None:
    from mrfoundry.app.last_places_page import LastPlaceMarkers, marker_labels

    grid = VoxelGrid(np.ones((9, 9, 9), dtype=np.bool_), (0.0, 0.0, 0.0), (0.01, 0.01, 0.01))
    places = [
        BodyLastPlace("a", _RISER, 1.0, cell=(2, 4, 6), place_count=1),
        BodyLastPlace("b", _RISER, None, no_place=NoPlace.NOT_SOLID),
        BodyLastPlace("c", _RISER, 1.0, cell=(2, 4, 6), place_count=1),
    ]
    assert marker_labels(places) == {(2, 4, 6): "1, 3"}
    plotter = pv.Plotter(off_screen=True, window_size=[400, 300])
    try:
        plotter.add_mesh(pv.Box((0.0, 0.09) * 3), color="red", lighting=False)
        markers = LastPlaceMarkers(cast("QtInteractor", plotter))
        markers.show(places, grid)
        bounds = plotter.renderer.ComputeVisiblePropBounds()
        assert bounds == pytest.approx((0.0, 0.09) * 3)
        for direction in ((1.0, 1.0, 1.0), (0.0, -1.0, 0.0)):
            cast("Any", plotter).view_vector(direction)
            plotter.render()
            renderer = plotter.renderer
            renderer.SetWorldPoint(0.025, 0.045, 0.065, 1.0)
            renderer.WorldToDisplay()
            x, y, _depth = renderer.GetDisplayPoint()
            image = np.asarray(plotter.screenshot(None, return_img=True))[:, :, :3].astype(int)
            row, column = image.shape[0] - 1 - round(y), round(x)
            assert image[row, column].tolist() == [0, 0, 0]
            assert image[row - 6, column].min() > 150  # the light rim, with a soft edge
            assert image[row - 12, column].tolist() == [255, 0, 0]
        markers.set_visible(False)
        plotter.render()
        image = np.asarray(plotter.screenshot(None, return_img=True))[:, :, :3].astype(int)
        assert image[row, column].tolist() == [255, 0, 0]
        # Each number is level with its own dot, and those of two near places are on two sides.
        near = [dataclasses.replace(places[0], cell=(2, 4, z)) for z in (6, 7, 8)]
        markers.show(near, grid)
        positions = [
            label.GetPositionCoordinate().GetComputedDoubleDisplayValue(plotter.renderer)
            for label in markers.labels
        ]
        assert [round(x_px - x) for x_px, _y in positions] == [10, -10, -10]
        for place, (_x, y_px) in zip(near, positions, strict=True):
            plotter.renderer.SetWorldPoint(*_place_m(grid, place), 1.0)
            plotter.renderer.WorldToDisplay()
            assert y_px == pytest.approx(plotter.renderer.GetDisplayPoint()[1], abs=1.0)
    finally:
        plotter.close()
