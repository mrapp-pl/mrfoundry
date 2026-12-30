"""The feeding routes at h and h/2 in the Feeding zones panel, next to ``mrf hot-spots`` (#2586)."""

from __future__ import annotations

import dataclasses
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from mrfoundry.app import cli
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.geometry import t0

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QTableWidget

    from mrfoundry.analysis.feeding_convergence import FeedingRouteComparison
    from mrfoundry.app.feeding_zone_panel import FeedingZonePanel
    from mrfoundry.app.main_window import MainWindow

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_WAIT_TIMEOUT_S = 120.0
_Boxes = tuple[tuple[tuple[float, float, float], tuple[float, float, float]], ...]

# Cubes of 60 and 40 mm joined by a 20 mm bar.
_DUMBBELL: _Boxes = (
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.12, 0.04, 0.04)),
    ((0.12, 0.0, 0.0), (0.16, 0.04, 0.04)),
)
# A separate 2 mm sheet over the bar: at 5 mm it holds the centers of one layer of voxels, at
# 2.5 mm it lies between two layers, so its hot spot (zone 3) exists at h only.
_WITH_SHEET: _Boxes = (*_DUMBBELL, ((0.07, 0.01, 0.0515), (0.11, 0.05, 0.0535)))
# The plate of issue #2491: at h the route of zone 4 takes the way past the largest block.
_PLATE: _Boxes = (
    ((0.0, 0.0, 0.0), (0.13, 0.13, 0.0084)),
    ((0.0, 0.0, 0.0), (0.053, 0.053, 0.053)),
    ((0.0, 0.098, 0.0), (0.032, 0.13, 0.032)),
    ((0.096, 0.0, 0.0), (0.13, 0.034, 0.034)),
    ((0.101, 0.101, 0.0), (0.13, 0.13, 0.029)),
)
# Three cubes joined by 5 mm webs, which a grid of 6 mm does not see.
_WEBS: _Boxes = (
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.0275, 0.02), (0.082, 0.0325, 0.026)),
    ((0.082, 0.0, 0.0), (0.132, 0.05, 0.05)),
    ((-0.022, 0.0275, 0.02), (0.0, 0.0325, 0.026)),
    ((-0.072, 0.0, 0.0), (-0.022, 0.05, 0.05)),
)


def _wait_idle(window: MainWindow) -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


def _run(window: MainWindow, started: bool) -> None:
    assert started
    _wait_idle(window)


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en")
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    _wait_idle(main_window)
    main_window.set_language("en")
    dispose_window(qapp, main_window)


def _zones(
    window: MainWindow, folder: Path, boxes: _Boxes, spacing_mm: float, seed: int | None = None
) -> FeedingZonePanel:
    """The panel with the zones of ``boxes``, analyzed in the project ``model.mrcast``."""
    mesh = t0.boxes_union_mesh(boxes)
    if seed is not None:
        turn = Rotation.random(random_state=np.random.default_rng(seed))
        mesh.vertices = turn.apply(mesh.vertices)
    model = folder / "model.stl"
    mesh.export(model, file_type="stl")
    _run(window, window.create_project(model, "m", folder / "model.mrcast"))
    _run(window, window.start_analysis(AnalysisResolution(spacing_mm=spacing_mm)))
    _run(window, window.find_hot_spots())
    return window.feeding_zone_panel


def _compared(window: MainWindow, riser: int, *, check_first: bool = True) -> FeedingZonePanel:
    """The panel after both checks for the riser zone ``riser``."""
    panel = window.feeding_zone_panel
    if check_first:
        _run(window, window.check_hot_spot_convergence())
        assert panel.route_comparison is None
    panel.select_zone(riser)
    _run(window, window.find_feeding_routes())
    if not check_first:
        assert panel.route_comparison is None
        _run(window, window.check_hot_spot_convergence())
    assert panel.convergence is not None
    assert panel.routes is not None
    assert panel.route_comparison is not None
    return panel


def _comparison(panel: FeedingZonePanel) -> FeedingRouteComparison:
    assert panel.route_comparison is not None
    return panel.route_comparison


def _cells(table: QTableWidget) -> list[list[str]]:
    rows = []
    for row in range(table.rowCount()):
        items = [table.item(row, column) for column in range(table.columnCount())]
        rows.append([item.text() for item in items if item is not None])
    return rows


def _result_line(panel: FeedingZonePanel, word: str = "Result: ") -> str:
    (line,) = (
        line for line in panel.route_comparison_label.text().splitlines() if line.startswith(word)
    )
    return line


def _command_lines(row: list[str]) -> list[str]:
    """What ``mrf hot-spots`` prints for the numbers in a row of the table."""
    zone, fine_zone, way, fine_way, deficit, fine_deficit, limit, _result = row
    line = f"route match: zone {zone} at h = zone {fine_zone} at h/2: "
    if "unfed" in (way, fine_way):
        fed = ["unfed" if text == "unfed" else "fed" for text in (way, fine_way)]
        assert limit == "—"
        return [line + f"{fed[0]} at h, {fed[1]} at h/2"]
    way, fine_way = way.replace("→", "->"), fine_way.replace("→", "->")
    line += (
        f"same route {way}, "
        if way == fine_way
        else f"route {way} at h, {fine_way} at h/2 (zone numbers at h), "
    )
    return [
        line + f"max deficit {deficit} -> {fine_deficit} mm",
        f"route limit: zone {zone}: change of the max deficit up to {limit} mm",
    ]


@pytest.mark.parametrize(
    ("boxes", "spacing_mm", "seed", "riser", "check_first", "rows", "command", "english", "polish"),
    [
        pytest.param(
            _DUMBBELL,
            5.0,
            None,
            1,
            True,
            [["2", "2", "2 → 1", "2 → 1", "agrees"]],
            "converged: every zone is fed on both grids or on none",
            "Result: every zone is fed on both grids or on none, and no largest deficit",
            "Wynik: każda strefa jest zasilana na obu siatkach albo na żadnej",
            id="the routes agree",
        ),
        pytest.param(
            _PLATE,
            4.5,
            13,
            3,
            False,
            [
                ["1", "1", "1 → 3", None, "agrees"],
                ["2", "2", None, None, "agrees"],
                ["4", "4", "4 → 1 → 3", "4 → 3", "differs"],
            ],
            "not converged: the feeding depends on the grid (zones: 4)",
            "Result: the feeding depends on the grid (zones: 4).",
            "Wynik: zasilanie zależy od siatki (strefy: 4).",
            id="the route changes",
            marks=pytest.mark.real_child_process,
        ),
        pytest.param(
            _WEBS,
            6.0,
            None,
            1,
            False,
            [["2", "2", "unfed", "2 → 1", "differs"], ["3", "3", "unfed", "3 → 1", "differs"]],
            "not converged: the feeding depends on the grid (zones: 2, 3)",
            "Result: the feeding depends on the grid (zones: 2, 3).",
            "Wynik: zasilanie zależy od siatki (strefy: 2, 3).",
            id="fed on one grid only",
        ),
        pytest.param(
            _WITH_SHEET,
            5.0,
            None,
            3,
            True,
            [],
            "not compared: the hot spot of riser zone 3 has no counterpart at h/2",
            "Result: the routes were not compared, because the hot spots of these riser zones have "
            "no counterpart at h/2: 3.",
            "Wynik: dróg nie porównano, bo gorące węzły tych stref z nadlewem nie mają "
            "odpowiednika przy h/2: 3.",
            id="a riser zone without a match",
        ),
    ],
)
def test_the_app_compares_the_routes_as_the_command_does(
    window: MainWindow,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    boxes: _Boxes,
    spacing_mm: float,
    seed: int | None,
    riser: int,
    check_first: bool,
    rows: list[list[str | None]],
    command: str,
    english: str,
    polish: str,
) -> None:
    _zones(window, tmp_path, boxes, spacing_mm, seed)
    panel = _compared(window, riser, check_first=check_first)
    result = _comparison(panel)
    capsys.readouterr()
    args = ["hot-spots", str(tmp_path / "model.mrcast"), "--convergence", "--riser-zone"]
    assert cli.main([*args, str(riser)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    out = captured.out.splitlines()

    # The case this test is about; None stands for a route that the case does not need.
    shown = _cells(panel.route_comparison_table)
    assert len(shown) == len(rows)
    for cells, expected in zip(shown, rows, strict=True):
        for text, wanted in zip([*cells[:4], cells[-1]], expected, strict=True):
            assert wanted is None or text == wanted

    # The same zones, routes, deficits and limits.
    printed = [line for line in out if line.startswith(("route match:", "route limit:"))]
    from_table = [line for cells in shown for line in _command_lines(cells)]
    assert len(printed) == len(from_table)
    for line, own in zip(printed, from_table, strict=True):
        assert line == own or line.startswith(f"{own}, true deficit ")
    # The same verdict and warnings.
    assert out[-1].startswith(f"route result: {command}")
    assert _result_line(panel).startswith(english)
    messages = [f"warning: {warning.message}" for warning in result.warnings]
    errors = [line for line in captured.err.splitlines() if line.startswith("warning: ")]
    assert errors[len(errors) - len(messages) :] == messages
    listed = panel.route_comparison_warnings_label.text().splitlines()
    assert len(listed) == (1 + len(messages) if messages else 1)

    window.set_language("pl")
    assert _result_line(panel, "Wynik: ").startswith(polish)
    in_polish = _cells(panel.route_comparison_table)
    for cells, own_cells in zip(in_polish, shown, strict=True):
        assert cells[4:7] == [text.replace(".", ",") for text in own_cells[4:7]]
    assert all("h/2" not in text or "przy h/2" in text for cells in in_polish for text in cells)
    window.set_language("en")
    assert _cells(panel.route_comparison_table) == shown


@pytest.mark.real_child_process
def test_equal_routes_are_not_confirmed_when_a_grid_has_a_warning(
    window: MainWindow, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #2208: 40 mm cubes and a 8 mm bar, too thin for 2.5 mm voxels.
    boxes: _Boxes = (
        ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
        ((0.04, 0.016, 0.016), (0.08, 0.024, 0.024)),
        ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04)),
    )
    _zones(window, tmp_path, boxes, 5.0)
    panel = _compared(window, 1)
    assert _comparison(panel).agrees
    assert panel.convergence is not None
    assert panel.convergence.doubtful_warnings
    assert _result_line(panel).startswith("Result: no difference found, but not confirmed, ")
    capsys.readouterr()
    model = str(tmp_path / "model.mrcast")
    assert cli.main(["hot-spots", model, "--convergence", "--riser-zone", "1"]) == cli.EXIT_OK
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith("route result: no difference found, but not confirmed: ")
    window.set_language("pl")
    assert _result_line(panel, "Wynik: ").startswith(
        "Wynik: nie znaleziono różnicy, ale nie jest to potwierdzone, "
    )


def test_the_warning_of_a_changed_route_names_the_zone_and_the_hot_spot_on_the_way(
    window: MainWindow, tmp_path: Path
) -> None:
    _zones(window, tmp_path, _PLATE, 4.5, 13)
    panel = _compared(window, 3)
    (warning,) = _comparison(panel).warnings
    assert "past hot spot 1" in warning.message
    line = panel.route_comparison_warnings_label.text().splitlines()[-1]
    assert line.startswith("• Zone 4: When the voxel spacing is halved, the largest deficit on ")
    assert line.endswith(
        "The larger deficit comes from hot spot 1 on the way, so a riser there can be an "
        "alternative."
    )
    window.set_language("pl")
    line = panel.route_comparison_warnings_label.text().splitlines()[-1]
    assert line.startswith("• Strefa 4: Po zmniejszeniu rozmiaru woksela o połowę ")
    assert "Większy niedobór pochodzi od gorącego węzła 1 po drodze" in line


def test_the_warning_of_a_changed_route_names_its_cause(
    window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.analysis.feeding_convergence import (
        OneGridContact,
        OneGridZone,
        RouteChange,
        RouteChangeCause,
        RouteComparison,
    )

    _zones(window, tmp_path, _PLATE, 4.5, 13)
    panel = _compared(window, 3)
    result = _comparison(panel)
    (changed,) = (route for route in result.routes if route.warning is not None)
    assert changed.change == RouteChange(RouteChangeCause.EQUAL_WAYS)

    # The panel writes its own sentence and does not read the English one of the analysis.
    def unread(_self: object) -> str:
        raise AssertionError("the panel reads the English text of the cause")

    monkeypatch.setattr(RouteChange, "text", property(unread))
    monkeypatch.setattr(RouteComparison, "cause", property(unread))

    def line(change: RouteChange | None) -> str:
        routes = tuple(
            dataclasses.replace(route, change=change) if route is changed else route
            for route in result.routes
        )
        panel.set_routes(panel.routes, dataclasses.replace(result, routes=routes))
        return panel.route_comparison_warnings_label.text().splitlines()[-1]

    cases = (
        (
            RouteChange(RouteChangeCause.EQUAL_WAYS),
            "The route changed because two ways to a riser are nearly equally wide.",
            "Droga zmieniła się, bo dwie drogi do nadlewu są prawie równie szerokie.",
        ),
        (
            RouteChange(
                RouteChangeCause.ONE_GRID_ZONES, zones=(OneGridZone(1, "h"), OneGridZone(5, "h/2"))
            ),
            "The route changed because not every zone of the two routes exists on both grids: "
            "1 only at h, [5 at h/2].",
            "Droga zmieniła się, bo nie każda strefa tych dwóch dróg istnieje na obu siatkach: "
            "1 tylko przy h, [5 przy h/2].",
        ),
        (
            RouteChange(
                RouteChangeCause.ONE_GRID_CONTACTS,
                contacts=(OneGridContact((1, 4), "h"), OneGridContact((3, 4), "h/2")),
            ),
            "The route changed because not all neighboring zones of the two routes touch on both "
            "grids: 1 and 4 only at h, 3 and 4 only at h/2.",
            "Droga zmieniła się, bo nie wszystkie sąsiednie strefy tych dwóch dróg stykają się na "
            "obu siatkach: 1 i 4 tylko przy h, 3 i 4 tylko przy h/2.",
        ),
    )
    for language, start, guess, past in (
        (
            "en",
            "The route changed",
            " This can happen when two ways to a riser are nearly equally wide.",
            " The larger deficit comes from hot spot 1 on the way,",
        ),
        (
            "pl",
            "Droga zmieniła się",
            " Może tak być, gdy dwie drogi do nadlewu są prawie równie szerokie.",
            " Większy niedobór pochodzi od gorącego węzła 1 po drodze,",
        ),
    ):
        window.set_language(language)
        plain = line(None)
        assert start not in plain
        # The guess at a cause stands only where the panel does not name the cause.
        assert plain.count(guess) == 1
        before, after = plain.replace(guess, "").split(past)
        for change, english, polish in cases:
            sentence = english if language == "en" else polish
            assert line(change) == f"{before} {sentence}{past}{after}"


def test_another_choice_of_risers_removes_the_routes_and_the_comparison(
    window: MainWindow, tmp_path: Path
) -> None:
    from mrfoundry.app.feeding_zone_panel import NO_ZONE

    _zones(window, tmp_path, _DUMBBELL, 5.0)
    panel = _compared(window, 1)
    convergence = panel.convergence
    for zone in (2, NO_ZONE):
        panel.select_zone(zone)
        assert panel.routes is None
        assert panel.route_comparison is None
        for widget in (
            panel.routes_label,
            panel.route_table,
            panel.routes_warnings_label,
            panel.route_comparison_label,
            panel.route_comparison_table,
            panel.route_comparison_warnings_label,
        ):
            assert widget.isHidden()
        assert panel.route_comparison_label.text() == ""
        assert panel.route_comparison_table.rowCount() == 0
        # The check does not depend on the risers.
        assert panel.convergence is convergence
        assert not panel.convergence_label.isHidden()
        panel.select_zone(1)
        assert panel.route_comparison is None
        _run(window, window.find_feeding_routes())
        assert _comparison(panel).riser_zones == (1,)


def test_new_zones_and_a_new_analysis_remove_the_comparison(
    window: MainWindow, tmp_path: Path
) -> None:
    _zones(window, tmp_path, _DUMBBELL, 5.0)
    panel = _compared(window, 1)
    _run(window, window.find_hot_spots())
    assert (panel.convergence, panel.routes, panel.route_comparison) == (None, None, None)
    assert panel.route_comparison_label.isHidden()
    _compared(window, 1)
    _run(window, window.start_analysis(AnalysisResolution(spacing_mm=6.0)))
    assert (panel.convergence, panel.routes, panel.route_comparison) == (None, None, None)
    assert panel.route_comparison_label.isHidden()


def test_risers_chosen_during_a_check_do_not_get_the_results_of_others(
    window: MainWindow, tmp_path: Path
) -> None:
    panel = _zones(window, tmp_path, _DUMBBELL, 5.0)
    panel.select_zone(1)
    assert window.find_feeding_routes()
    panel.select_zone(2)
    _wait_idle(window)
    assert panel.routes is None

    _run(window, window.find_feeding_routes())
    assert panel.routes is not None
    assert window.check_hot_spot_convergence()
    panel.select_zone(1)
    _wait_idle(window)
    assert panel.convergence is not None  # it does not depend on the risers
    assert panel.routes is None
    assert panel.route_comparison is None


@pytest.mark.parametrize("check_first", [True, False])
def test_the_comparison_does_not_run_in_the_thread_of_the_window(
    window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check_first: bool
) -> None:
    from mrfoundry.app import child_jobs, feeding_zone_extras_job

    module: Any = feeding_zone_extras_job if check_first else child_jobs
    compare = module.compare_feeding_routes
    threads: list[threading.Thread] = []

    def recorded(*args: Any) -> Any:
        threads.append(threading.current_thread())
        return compare(*args)

    monkeypatch.setattr(module, "compare_feeding_routes", recorded)
    _zones(window, tmp_path, _DUMBBELL, 5.0)
    _compared(window, 1, check_first=check_first)
    assert len(threads) == 1
    assert threads[0] is not threading.main_thread()


def test_a_reason_or_a_missing_limit_has_its_own_verdict(
    window: MainWindow, tmp_path: Path
) -> None:
    _zones(window, tmp_path, _DUMBBELL, 5.0)
    panel = _compared(window, 1)
    result = _comparison(panel)
    convergence, routes = panel.convergence, panel.routes
    assert convergence is not None

    other = dataclasses.replace(
        result, fine=None, routes=(), unmatched_zones=(1, 2), not_compared="other hot spots"
    )
    unmatched = dataclasses.replace(result, unmatched_zones=(2,), unmatched_fine_zones=(3, 4))
    bare = dataclasses.replace(result.routes[0], limit_m=None)
    for changed, verdict in (
        (other, "Result: the routes were not compared, because the check finds other hot spots at"),
        (unmatched, "Result: not fully checked. A zone has no counterpart on the other grid, or"),
        (dataclasses.replace(result, routes=(bare,)), "Result: not fully checked."),
        (
            dataclasses.replace(result, routes=()),
            "Result: every zone carries a riser, so there is no route to compare.",
        ),
    ):
        panel.set_routes(routes, changed)
        assert _result_line(panel).startswith(verdict)
        assert panel.route_comparison_table.isHidden() == (not changed.routes)
    panel.set_routes(routes, unmatched)
    lines = panel.route_comparison_label.text().splitlines()
    assert "Zones at h without a counterpart at h/2: 2." in lines
    assert "Zones at h/2 without a counterpart at h: 3, 4." in lines
    panel.set_routes(routes, dataclasses.replace(result, routes=(bare,)))
    assert _cells(panel.route_comparison_table)[0][-2:] == ["—", "not checked"]
    # A zone that exists at h/2 only has its number there.
    lost = dataclasses.replace(result.routes[0], fine_zones=(None, 1))
    panel.set_routes(routes, dataclasses.replace(result, routes=(lost,)))
    assert _cells(panel.route_comparison_table)[0][3] == "[2 at h/2] → 1"
    window.set_language("pl")
    assert _cells(panel.route_comparison_table)[0][3] == "[2 przy h/2] → 1"


def test_tab_reaches_the_comparison(window: MainWindow, tmp_path: Path) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    _zones(window, tmp_path, _DUMBBELL, 5.0)
    panel = _compared(window, 1)
    table = panel.route_comparison_table
    assert table.accessibleName() == "Feeding routes at h and h/2"
    assert not table.tabKeyNavigation()
    last = table.columnCount() - 1
    assert table.columnWidth(last) >= table.sizeHintForColumn(last)
    if sys.platform == "win32":
        return  # the window is not shown there (see the fixture), so it has no focus
    window.activateWindow()
    panel.routes_warnings_label.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.processEvents()
    for widget in (
        panel.route_comparison_label,
        table,
        panel.route_comparison_warnings_label,
    ):
        focused = QApplication.focusWidget()
        assert focused is not None
        QTest.keyClick(focused, Qt.Key.Key_Tab)
        QApplication.processEvents()
        assert QApplication.focusWidget() is widget
    window.set_language("pl")
    assert table.accessibleName() == "Drogi zasilania przy h i h/2"
