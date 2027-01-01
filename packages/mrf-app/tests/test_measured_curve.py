"""A measured cooling curve beside the curve of a thermocouple of the simulation.

Every curve here is made up: no file holds a measurement of a real casting. The simulated curves
have three recorded steps with round values, so the expected differences are worked out by hand in
the comments. Only the 3D fields come from a run, which uses FICTITIOUS materials.
"""

from __future__ import annotations

import dataclasses
import importlib
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.analysis.thermal_analysis import CoolingCurve, CsvFormatError
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.measured_curve import (
    CsvChoices,
    Proposal,
    ReadProblem,
    ReadProblemKind,
    compare,
    first_lines,
    propose,
    propose_thermocouple,
    propose_units,
    read_curve,
    read_problem,
)
from mrfoundry.app.solidification_series import (
    SolidificationPlayback,
    ThermocoupleCurve,
    load_playback,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.measured_curve_dialog import MeasuredCurveDialog
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
window_tests = importlib.import_module("test_solidification_results_window")

_CURVES, _MEASURED = 1, 4
_STEPS_S = np.array([0.0, 10.0, 30.0])
_TIMEOUT_S = 60.0


def _simulated(name: str, kelvin: tuple[float, ...], *, interpolated: bool = True) -> Any:
    return ThermocoupleCurve(name, interpolated, _STEPS_S, np.array(kelvin))


_SIMULATED = (
    _simulated("edge", (1073.15, 973.15, 873.15)),  # 800, 700 and 600 °C
    _simulated("core", (1173.15, 1073.15, 1033.15)),  # 900, 800 and 760 °C
    _simulated("wall", (673.15, 573.15, 473.15), interpolated=False),
)

_POINTS_CSV = "time [s],core [°C]\n-5,910\n0,905\n5,840\n20,775.5\n30,765\n40,700\n"
"""Before, at the start, between, between, at the end and after the steps of the run."""
_COMMAS_CSV = "Czas [ms];Kanał 1;Temperatura [K]\n0;x;1178,15\n5000;x;1123,15\n20000;x;1048,65\n"


def _curve(times_s: tuple[float, ...], celsius: tuple[float, ...]) -> CoolingCurve:
    return CoolingCurve(np.array(times_s), np.array(celsius) + 273.15)


# -- the comparison ------------------------------------------------------------------------


def test_the_difference_is_measured_minus_simulated_between_the_steps() -> None:
    measured = _curve(
        (-5.0, 0.0, 5.0, 20.0, 30.0, 40.0), (910.0, 905.0, 840.0, 775.5, 765.0, 700.0)
    )
    result = compare(measured, _SIMULATED[1], 0.0)
    assert result.side.tolist() == [-1, 0, 0, 0, 0, 1]
    assert result.inside_count == 4
    # "core": 900 at 0 s, 850 halfway to 800 at 10 s, 780 halfway from there to 760 at 30 s.
    nan = float("nan")
    simulated_c = [nan, 900.0, 850.0, 780.0, 760.0, nan]
    np.testing.assert_allclose(result.simulated_k - 273.15, simulated_c, atol=1e-9)
    np.testing.assert_allclose(result.difference_k, [nan, 5.0, -10.0, -4.5, 5.0, nan], atol=1e-9)
    np.testing.assert_array_equal(result.measured_time_s, measured.time_s)
    np.testing.assert_array_equal(result.measured_k, measured.temperature_k)


@pytest.mark.parametrize(
    ("offset_s", "times_s", "side", "difference_k"),
    [
        # 840 °C at 15 s is 50 above 790; at 35 s the run has ended.
        (10.0, [15.0, 35.0], [0, 1], [50.0, float("nan")]),
        # Before the run; 765 °C at 17.5 s is 20 below 785.
        (-7.5, [-2.5, 17.5], [-1, 0], [float("nan"), -20.0]),
    ],
)
def test_the_offset_is_added_to_the_measured_time(
    offset_s: float, times_s: list[float], side: list[int], difference_k: list[float]
) -> None:
    result = compare(_curve((5.0, 25.0), (840.0, 765.0)), _SIMULATED[1], offset_s)
    assert result.measured_time_s.tolist() == [5.0, 25.0]
    assert result.time_s.tolist() == times_s
    assert result.side.tolist() == side
    np.testing.assert_allclose(result.difference_k, difference_k, atol=1e-9)


def test_rounding_does_not_push_a_time_out_of_the_simulation() -> None:
    steps = np.array([0.0, 0.3])
    simulated = ThermocoupleCurve("T", True, steps, np.array([1000.0, 900.0]))
    assert 0.1 + 0.2 > 0.3
    at_end = compare(CoolingCurve(np.array([0.0, 0.1]), np.array([990.0, 910.0])), simulated, 0.2)
    assert at_end.side.tolist() == [0, 0]
    assert at_end.difference_k[1] == pytest.approx(10.0)
    later = compare(CoolingCurve(np.array([0.0, 0.1001]), np.array([1.0, 2.0])), simulated, 0.2)
    assert later.side.tolist() == [0, 1]


# -- the proposals -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (_POINTS_CSV, Proposal(",", ".", 0, 1)),
        ("t,a [°C],b [°C]\n1,2,3\n", Proposal(",", ".", 0, None)),  # not unique
        (_COMMAS_CSV, Proposal(";", ",", 0, 2)),
        ("t;T\n1;2\n", Proposal(";", None, 0, 1)),  # no number says its decimal mark
        ("time;Temp 1;Temp 2\n1.5;2,5;3\n", Proposal(";", None, 0, None)),  # not unique
        ("time\n1\n", Proposal()),
        ("\n\n", Proposal()),
        ("", Proposal()),
    ],
)
def test_only_what_the_lines_say_is_proposed(text: str, expected: Proposal) -> None:
    assert propose(text.split("\n")) == expected


@pytest.mark.parametrize(
    ("time_name", "temperature_name", "expected"),
    [
        ("Time [s]", "T_K", ("s", "K")),
        ("t/ms", "Temp °C", ("ms", "degC")),
        ("t", "T", (None, None)),
        ("time min", "TC type K", (None, None)),
    ],
)
def test_units_are_proposed_from_the_names(
    time_name: str, temperature_name: str, expected: tuple[str | None, str | None]
) -> None:
    assert propose_units(time_name, temperature_name) == expected


def test_a_thermocouple_is_proposed_only_for_an_equal_name() -> None:
    names = ["edge", "Core", "twice", "twice"]
    assert propose_thermocouple(names, " core ", Path("edge.csv")) == 1
    assert propose_thermocouple(names, "core [°C]", Path("edge.csv")) == 1
    assert propose_thermocouple(names, "T", Path("edge.csv")) == 0
    assert propose_thermocouple(names, "twice", Path("cores.csv")) is None


def test_the_first_lines_are_shown_as_they_are(tmp_path: Path) -> None:
    path = tmp_path / "old.csv"
    path.write_bytes("\ufeffa;b\r\n 1,5 ;2\r".encode() + b"\xb0C\n" + b"x\n" * 100_000)
    lines = first_lines(path)
    assert lines[:3] == ("a;b", " 1,5 ;2", "\ufffdC")
    assert len(lines) == 12


# -- what the reader says ------------------------------------------------------------------

_K = ReadProblemKind


@pytest.mark.parametrize(
    ("text", "changes", "kind", "line"),
    [
        ("t,T\n1,2\n2,3\n", {"decimal_mark": ","}, _K.COMMA_TWICE, None),
        ("t,T\n1,2\n2,3\n", {"temperature_column": 0}, _K.SAME_COLUMN, None),
        ("", {}, _K.TOO_SHORT, None),
        ("t,T\n1,2\n", {}, _K.TOO_SHORT, None),
        ("1,2\n2,3\n3,4\n", {}, _K.NO_HEADER, 1),
        ("t [ms],T\n1,2\n2,3\n", {}, _K.TIME_UNIT, 1),
        ("t,T [K]\n1,2\n2,3\n", {}, _K.TEMPERATURE_UNIT, 1),
        ('t,T\n1,"2\n2,3\n', {}, _K.OPEN_QUOTE, 2),
        ("t,T\n1,2\n2,3,4\n", {}, _K.CELL_COUNT, 3),
        ("t;T\n1;2,5\n2;3\n", {"separator": ";"}, _K.DECIMAL_MARK, 2),
        ("t,T\n1,2\n\nx,3\n", {}, _K.TIME_NO_NUMBER, 4),
        ("t,T\n1,2\n2,line 9: time 1 repeats\n", {}, _K.TEMPERATURE_NO_NUMBER, 3),
        ("t,T\n1,2\n2,nan\n", {}, _K.TEMPERATURE_NO_NUMBER, 3),
        ("t,T\n1,2\n1,3\n", {}, _K.TIME_ORDER, 3),
        ("t,T\n2,2\n1,3\n", {}, _K.TIME_ORDER, 3),
        ("t,T\n0,2\n5e-324,3\n", {"time_unit": "ms"}, _K.TIME_ORDER, 3),
        ("t,T\n1,2\n2,-300\n", {}, _K.BELOW_ZERO, 3),
        ("t,T\n1,2\n2,-1\n", {"temperature_unit": "K"}, _K.BELOW_ZERO, 3),
        ('t,T\n1,2\n2,"3"4\n', {}, _K.OTHER, 3),
        ("t,T\n1,2\n2,3\n", {"time_column": 7}, _K.OTHER, None),
    ],
)
def test_every_message_of_the_reader_is_known(
    tmp_path: Path, text: str, changes: dict[str, Any], kind: ReadProblemKind, line: int | None
) -> None:
    path = tmp_path / "line 7: made up.csv"
    path.write_text(text, encoding="utf-8")
    choices = dataclasses.replace(CsvChoices(",", ".", 0, "s", 1, "degC"), **changes)
    with pytest.raises(CsvFormatError) as caught:
        read_curve(path, choices)
    assert read_problem(caught.value, path) == ReadProblem(kind, line)


def test_a_file_that_is_gone_or_not_utf8_is_known(tmp_path: Path) -> None:
    choices = CsvChoices(",", ".", 0, "s", 1, "degC")
    path = tmp_path / "old.csv"
    with pytest.raises(CsvFormatError) as gone:
        read_curve(path, choices)
    assert read_problem(gone.value, path) == ReadProblem(_K.NO_ACCESS)
    path.write_bytes(b"t,T [\xb0C]\n1,2\n2,3\n")
    with pytest.raises(CsvFormatError) as encoding:
        read_curve(path, choices)
    assert read_problem(encoding.value, path) == ReadProblem(_K.NOT_UTF8)


def test_the_comparison_module_does_not_import_qt() -> None:
    code = (
        "import sys, mrfoundry.app.measured_curve\n"
        "assert not [name for name in sys.modules if name.startswith('PySide6')]"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=120)


# -- the window ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def results(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from mrfoundry.workflow import save_solidification_run

    folder = tmp_path_factory.mktemp("measured")
    save_solidification_run(window_tests._run(folder), folder / "run.h5")
    return folder / "run.h5"


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


@pytest.fixture
def window(
    qapp: QApplication,
    results: Path,
    switcher: LanguageSwitcher,
    dispose_window: Callable[[QApplication, QWidget], None],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[SolidificationResultsWindow]:
    """A shown window; its file has :data:`_SIMULATED`, one named "none..." no thermocouple."""
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

    def read(path: Path) -> SolidificationPlayback:
        curves = () if path.name.startswith("none") else _SIMULATED
        return dataclasses.replace(load_playback(results), thermocouples=curves)

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.load_playback", read)
    window = SolidificationResultsWindow(
        view_3d=False, decimal_point=lambda: language_decimal_point(switcher.language)
    )
    window.show()
    assert window_tests._open(qapp, window, results)
    window.tabs.setCurrentIndex(_CURVES)
    yield window
    dispose_window(qapp, window)


def _dialog(window: SolidificationResultsWindow, path: Path) -> MeasuredCurveDialog:
    window.open_measured_dialog(path)
    assert window.measured_dialog is not None
    return window.measured_dialog


def _file(folder: Path, text: str, name: str = "made up.csv") -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def _choose(combo: Any, value: object) -> None:
    combo.setCurrentIndex(combo.findData(value))


def _read(qapp: QApplication, dialog: MeasuredCurveDialog) -> None:
    assert dialog.read_button.isEnabled()
    dialog.read_button.click()
    window_tests._wait(qapp, lambda: not dialog.is_busy)


def _load(qapp: QApplication, window: SolidificationResultsWindow, folder: Path) -> None:
    """Load :data:`_POINTS_CSV`, whose column has the name of the thermocouple "core"."""
    dialog = _dialog(window, _file(folder, _POINTS_CSV))
    _read(qapp, dialog)
    assert window.curves_page.measured is not None


def _rows(window: SolidificationResultsWindow) -> list[list[str]]:
    model = window.measured_page.table.model()
    return [
        [str(model.index(row, column).data()) for column in range(model.columnCount())]
        for row in range(model.rowCount())
    ]


def test_nothing_is_read_before_every_field_is_chosen(
    qapp: QApplication, window: SolidificationResultsWindow, tmp_path: Path
) -> None:
    text = "time [s],probe\n0,905\n5,840\n"
    dialog = _dialog(window, _file(tmp_path, text))
    assert dialog.preview.toPlainText() == text
    assert dialog.time_combo.currentText() == "1: time [s]"
    assert dialog.time_unit_combo.currentText() == "s"
    for combo in (
        dialog.temperature_combo,
        dialog.temperature_unit_combo,
        dialog.thermocouple_combo,
    ):
        assert combo.currentIndex() == -1
    assert not dialog.read_button.isEnabled()
    assert dialog.message_label.text() == "Fill in every field to read the file."
    dialog.read()
    assert not dialog.is_busy
    _choose(dialog.temperature_combo, 1)
    _choose(dialog.temperature_unit_combo, "degC")
    assert not dialog.read_button.isEnabled()
    assert [dialog.thermocouple_combo.itemText(item) for item in range(3)] == [
        *("1: edge", "2: core", "3 (voxel): wall")
    ]
    _choose(dialog.thermocouple_combo, 0)
    assert dialog.read_button.isEnabled()
    dialog.reject()
    assert window.measured_dialog is None
    assert window.curves_page.measured is None


def test_a_field_of_the_user_stays_and_another_separator_sets_the_columns_again(
    window: SolidificationResultsWindow, tmp_path: Path
) -> None:
    dialog = _dialog(window, _file(tmp_path, "time [s];core;T [K]\n1,5;2;3\n", "edge.csv"))
    assert dialog.thermocouple_combo.currentData() == 0  # the name of the file
    _choose(dialog.time_unit_combo, "ms")
    _choose(dialog.temperature_combo, 1)
    assert dialog.thermocouple_combo.currentData() == 1  # the name of the column
    assert dialog.time_unit_combo.currentData() == "ms"
    assert dialog.temperature_unit_combo.currentIndex() == -1
    _choose(dialog.separator_combo, ",")
    assert dialog.time_combo.count() == dialog.temperature_combo.count() == 1
    assert dialog.temperature_combo.currentIndex() == -1
    assert dialog.time_unit_combo.currentData() == "ms"
    assert not dialog.read_button.isEnabled()


def test_a_file_with_points_is_compared_in_the_table(
    qapp: QApplication, window: SolidificationResultsWindow, tmp_path: Path
) -> None:
    from PySide6.QtCore import Qt

    assert window.tabs.count() == _MEASURED
    _load(qapp, window, tmp_path)
    assert window.measured_dialog is None
    page = window.curves_page
    assert page.offset_s == 0.0
    assert page.measured_label.full_text() == (
        "made up.csv, measured, belongs to thermocouple 2: core. Offset in use: 0.000 s."
    )
    assert page.curve_list.item(3).text() == "M: measured, made up.csv"
    assert window.tabs.tabText(_MEASURED) == "Measured curve"
    window.tabs.setCurrentIndex(_MEASURED)
    assert window.measured_page.isVisible()
    assert page.isHidden()
    model = window.measured_page.table.model()
    titles = [model.headerData(column, Qt.Orientation.Horizontal) for column in range(5)]
    assert titles == [
        "Measured time [s]",
        "Time in the simulation [s]",
        "Measured [°C]",
        "Simulated [°C]",
        "Difference [K]",
    ]
    # The differences of the first test, which are worked out there.
    rows = _rows(window)
    assert [float(row[0]) for row in rows] == [-5, 0, 5, 20, 30, 40]
    assert [row[2:] for row in rows] == [
        ["910.0", "before the simulation", "none"],
        ["905.0", "900.0", "+5.0"],
        ["840.0", "850.0", "-10.0"],
        ["775.5", "780.0", "-4.5"],
        ["765.0", "760.0", "+5.0"],
        ["700.0", "after the simulation", "none"],
    ]
    text = window.measured_page.explanation_label.text()
    assert "interpolated linearly between the two recorded steps" in text
    assert text.endswith("within the simulation: 4 of 6.")


def test_a_file_with_decimal_commas_ms_and_kelvin(
    qapp: QApplication,
    window: SolidificationResultsWindow,
    tmp_path: Path,
    switcher: LanguageSwitcher,
) -> None:
    dialog = _dialog(window, _file(tmp_path, _COMMAS_CSV))
    assert dialog.choices() is None  # only the thermocouple is missing
    _choose(dialog.thermocouple_combo, 1)
    assert dialog.choices() == CsvChoices(";", ",", 0, "ms", 2, "K")
    _read(qapp, dialog)
    switcher.set_language("pl")
    qapp.processEvents()
    # 905, 850 and 775.5 °C at 0, 5 and 20 s, beside 900, 850 and 780 °C.
    assert [row[2:] for row in _rows(window)] == [
        ["905,0", "900,0", "+5,0"],
        ["850,0", "850,0", "+0,0"],
        ["775,5", "780,0", "-4,5"],
    ]
    assert [float(row[0].replace(",", ".")) for row in _rows(window)] == [0, 5, 20]
    assert window.tabs.tabText(_MEASURED) == "Krzywa zmierzona"
    assert window.curves_page.offset_spin.text() == "0,000 s"
    assert "Używane przesunięcie: 0,000 s." in window.curves_page.measured_label.full_text()


@pytest.mark.parametrize(
    ("times_s", "offset_s", "measured", "simulated"),
    [
        # Seconds since 1970.
        (
            (1767225600.1, 1767225605.1, 1767225620.1),
            -1767225600.1,
            ["1767225600.1", "1767225605.1", "1767225620.1"],
            ["0", "5", "20"],
        ),
        ((1234567.8, 1234597.8), 0.0, ["1234567.8", "1234597.8"], ["1234567.8", "1234597.8"]),
        ((1001 * 1e-3, 1.0012), -1.001, ["1.001", "1.0012"], ["0", "0.0002"]),
    ],
)
def test_no_time_in_the_table_loses_its_decimals(
    window: SolidificationResultsWindow,
    times_s: tuple[float, ...],
    offset_s: float,
    measured: list[str],
    simulated: list[str],
) -> None:
    from mrfoundry.app.measured_curve import MeasuredCurve

    curve = _curve(times_s, (800.0,) * len(times_s))
    window.curves_page.set_measured(MeasuredCurve("clock.csv", curve, 1), offset_s)
    rows = _rows(window)
    assert [row[0] for row in rows] == measured
    assert [row[1] for row in rows] == simulated


def test_the_offset_moves_the_curve_and_stays_visible(
    qapp: QApplication, window: SolidificationResultsWindow, tmp_path: Path
) -> None:
    _load(qapp, window, tmp_path)
    page = window.curves_page
    start = page.plot.grab().toImage()
    for offset_s, sides, expected in (
        # 910, 905 and 840 °C at 5, 10 and 15 s, beside 850, 800 and 790 °C.
        (10.0, [0, 0, 0, 0, 1, 1], ["+60.0", "+105.0", "+50.0"]),
        # 840 °C at -5 s; 775.5 at 10 s, 765 at 20 s and 700 at 30 s, beside 800, 780 and 760.
        (-10.0, [-1, -1, -1, 0, 0, 0], ["-24.5", "-15.0", "-60.0"]),
    ):
        page.offset_spin.setValue(offset_s)
        assert page.comparison is not None
        assert page.comparison.side.tolist() == sides
        shown = [row[4] for row in _rows(window) if row[4] != "none"]
        assert shown[:3] == expected
        assert f"Offset in use: {offset_s:.3f} s." in page.measured_label.full_text()
        assert page.offset_spin.isVisible()
        assert page.plot.grab().toImage() != start


def test_the_measured_curve_is_told_apart_without_color(
    qapp: QApplication, window: SolidificationResultsWindow, tmp_path: Path
) -> None:
    """Every recorded point of the short file has a square with an empty middle."""
    page = window.curves_page
    _load(qapp, window, tmp_path)
    window.resize(900, 760)
    qapp.processEvents()
    plot = page.plot
    image = plot.grab().toImage()
    comparison = page.comparison
    assert comparison is not None
    ratio = plot.devicePixelRatioF()
    dark = 0
    for time_s, kelvin in zip(comparison.time_s, comparison.measured_k, strict=True):
        center = plot.position(float(time_s), float(kelvin))
        assert plot.plot_area().adjusted(-1, -1, 1, 1).contains(center)
        edge = [
            image.pixelColor(round((center.x() + dx) * ratio), round((center.y() + dy) * ratio))
            for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 3))
        ]
        dark += sum(color.lightnessF() < 0.6 for color in edge) >= 3
    assert dark >= 4  # the marker, a number or an axis can hide one
    page.remove_button.click()
    assert page.measured is None
    assert window.tabs.count() == _MEASURED
    assert page.curve_list.count() == 3
    assert not page.offset_spin.isVisible()


@pytest.mark.parametrize(
    ("text", "column", "message"),
    [
        (
            "time [s],note,T [°C]\n1,a,2\n2,b,3\n",
            1,
            "Line 2: The cell in the temperature column is not a number.",
        ),
        (
            "time [s],note,T [°C]\n1,a,2\n2,b\n",
            2,
            "Line 3: The line does not have as many cells as the row with the names of the "
            "columns.",
        ),
    ],
)
def test_a_wrong_column_or_a_damaged_file_leaves_the_dialog_open(
    qapp: QApplication,
    window: SolidificationResultsWindow,
    tmp_path: Path,
    switcher: LanguageSwitcher,
    text: str,
    column: int,
    message: str,
) -> None:
    dialog = _dialog(window, _file(tmp_path, text))
    _choose(dialog.temperature_combo, column)
    _choose(dialog.temperature_unit_combo, "degC")
    _choose(dialog.thermocouple_combo, 0)
    _read(qapp, dialog)
    assert dialog.isVisible()
    assert dialog.message_label.text() == message
    assert window.curves_page.measured is None
    switcher.set_language("pl")
    qapp.processEvents()
    assert dialog.message_label.text().startswith("Wiersz ")
    switcher.set_language("en")
    qapp.processEvents()
    _choose(dialog.temperature_combo, 0)
    assert not dialog.message_label.text().startswith("Line ")  # it was about other choices


def test_a_file_that_is_gone_says_so(window: SolidificationResultsWindow, tmp_path: Path) -> None:
    dialog = _dialog(window, tmp_path / "gone.csv")
    assert dialog.message_label.text() == "The file cannot be read. Check that it exists."
    assert not dialog.read_button.isEnabled()


@pytest.mark.parametrize("name", ["other.h5", "none.h5"])
def test_another_results_file_drops_the_curve_and_says_so(
    qapp: QApplication, window: SolidificationResultsWindow, tmp_path: Path, name: str
) -> None:
    _load(qapp, window, tmp_path)
    window.curves_page.offset_spin.setValue(3.0)
    window.tabs.setCurrentIndex(_MEASURED)
    assert window_tests._open(qapp, window, tmp_path / name)
    assert window.curves_page.measured is None
    assert window.curves_page.offset_s == 0.0
    assert window.tabs.count() == _MEASURED
    assert _rows(window) == []
    assert window.message_label.full_text() == (
        "The measured curve made up.csv is no longer shown: it belonged to the results file that "
        "was open before."
    )
    if name == "other.h5":
        _load(qapp, window, tmp_path)
        assert window.message_label.isHidden()
    else:
        window.tabs.setCurrentIndex(_CURVES)
        assert not window.curves_page.isVisible()  # no thermocouple, so nothing to load for
        window.choose_measured_curve()  # asks for no file
        assert window.measured_dialog is None


def test_a_result_that_cannot_be_shown_leaves_the_measured_curve(
    qapp: QApplication,
    window: SolidificationResultsWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesView

    _load(qapp, window, tmp_path)
    window.curves_page.offset_spin.setValue(3.0)
    window.tabs.setCurrentIndex(_MEASURED)
    before = _rows(window)
    calls: list[object] = []

    def fail_once(*args: Any) -> TimeSeriesView:
        calls.append(args)
        if len(calls) == 1:
            raise MemoryError
        return TimeSeriesView(*args)

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.TimeSeriesView", fail_once)
    assert not window_tests._open(qapp, window, tmp_path / "other.h5")
    assert _rows(window) == before
    assert window.curves_page.offset_s == 3.0
    assert window.tabs.currentIndex() == _MEASURED
    assert window.message_label.full_text().startswith("other.h5 was not opened.")


def test_the_button_asks_for_a_file(
    qapp: QApplication,
    window: SolidificationResultsWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    answers = iter([("", ""), (str(_file(tmp_path, _POINTS_CSV)), "")])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *_args: next(answers)))
    window.curves_page.load_button.click()
    assert window.measured_dialog is None
    window.curves_page.load_button.click()
    assert window.measured_dialog is not None
    assert window.measured_dialog.isVisible()


def test_nothing_closes_while_the_curve_is_read(
    qapp: QApplication,
    window: SolidificationResultsWindow,
    results: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    go_on = threading.Event()
    threads: list[int] = []

    def slow(path: Path, choices: CsvChoices) -> CoolingCurve:
        threads.append(threading.get_ident())
        assert go_on.wait(_TIMEOUT_S)
        return read_curve(path, choices)

    monkeypatch.setattr("mrfoundry.app.measured_curve_dialog.read_curve", slow)
    busy: list[bool] = []
    window.measured_busy_changed.connect(lambda: busy.append(window.is_busy))
    dialog = _dialog(window, _file(tmp_path, _POINTS_CSV))
    try:
        dialog.read_button.click()
        assert window.is_busy
        assert dialog.message_label.text() == "Reading made up.csv..."
        dialog.reject()
        assert not dialog.close()
        assert dialog.isVisible()
        assert not window.close()
        assert window.message_label.full_text().startswith("made up.csv is still being read.")
        assert not window.open_file(results)
    finally:
        go_on.set()
    window_tests._wait(qapp, lambda: not window.is_busy)
    assert threads
    assert threads[0] != threading.get_ident()
    assert busy == [True, False]
    assert window.open_button.isEnabled()
    assert window.message_label.isHidden()
    assert window.curves_page.measured is not None


def test_closing_the_window_closes_the_dialog(
    window: SolidificationResultsWindow, tmp_path: Path
) -> None:
    _dialog(window, _file(tmp_path, _POINTS_CSV))
    assert window.close()
    assert window.measured_dialog is None


def test_the_letters_of_the_shortcuts_are_used_once(
    qapp: QApplication,
    window: SolidificationResultsWindow,
    tmp_path: Path,
    switcher: LanguageSwitcher,
) -> None:
    _load(qapp, window, tmp_path)
    dialog = _dialog(window, tmp_path / "made up.csv")
    page, player = window.curves_page, window.player
    assert player is not None
    for language in ("en", "pl"):
        switcher.set_language(language)
        qapp.processEvents()
        groups: tuple[list[Any], ...] = (
            [
                *(page.load_button, page.remove_button, page.offset_label, window.open_button),
                *(window.quantity_label, player.speed_label, player.play_button),
                *(player.section_label, player.outline_check),
            ],
            [dialog.preview_label, *dialog._labels.values(), dialog.read_button],
        )
        for widgets in groups:
            texts = [widget.text() for widget in widgets]
            letters = [text[text.index("&") + 1].lower() for text in texts]
            assert len(set(letters)) == len(letters), letters


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("scale", [1.0, 1.25])
def test_a_measured_curve_does_not_make_the_window_too_high_or_wide(
    qapp: QApplication,
    window: SolidificationResultsWindow,
    tmp_path: Path,
    switcher: LanguageSwitcher,
    language: str,
    scale: float,
) -> None:
    switcher.set_language(language)
    font = window.font()
    font.setPointSizeF(font.pointSizeF() * scale)
    window.setFont(font)
    window.tabs.setCurrentIndex(0)
    width_px, _height_px = window_tests._smallest(qapp, window)
    _load(qapp, window, tmp_path)
    for tab in (_CURVES, _MEASURED):
        window.tabs.setCurrentIndex(tab)
        smallest = window_tests._smallest(qapp, window)
        assert smallest[0] == width_px
        assert smallest[1] <= 720
        window_tests._assert_texts_are_whole(window)
        for label in (window.curves_page.measured_label, window.measured_page.explanation_label):
            assert not label.isVisible() or label.height() >= label.heightForWidth(label.width())


def test_a_file_with_a_million_rows_keeps_the_window_usable(
    qapp: QApplication, window: SolidificationResultsWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plot draws few points and the table makes only the cells it shows."""
    from mrfoundry.app import measured_curve_table, thermocouple_curves
    from mrfoundry.app.measured_curve import MeasuredCurve

    times_s = np.linspace(-10.0, 50.0, 1_000_000)
    curve = CoolingCurve(times_s, 1000.0 + 100.0 * np.cos(times_s))
    drawn: list[int] = []
    made: list[int] = []
    original_points = thermocouple_curves.drawn_points
    original_text = thermocouple_curves.celsius_text

    def count_points(*args: Any) -> Any:
        chosen = original_points(*args)
        drawn.append(len(chosen))
        return chosen

    def count_texts(kelvin: float, point: str) -> str:
        made.append(1)
        return original_text(kelvin, point)

    monkeypatch.setattr(thermocouple_curves, "drawn_points", count_points)
    monkeypatch.setattr(measured_curve_table, "celsius_text", count_texts)
    page = window.curves_page
    page.set_measured(MeasuredCurve("long.csv", curve, 1))
    page.plot.grab()
    assert max(drawn) <= 4 * page.plot.width() * page.plot.devicePixelRatioF()
    window.tabs.setCurrentIndex(_MEASURED)
    table = window.measured_page.table
    table.scrollToBottom()
    table.grab()
    page.offset_spin.setValue(1.0)
    table.grab()
    assert table.model().rowCount() == 1_000_000
    table.selectAll()  # Ctrl+A, which would take seconds if it selected every row
    assert len(table.selectionModel().selectedRows()) <= 1
    assert table.rowAt(table.viewport().height() // 2) > 999_000  # the place stays
    assert len(made) < 5000
    started = time.perf_counter()
    page.offset_spin.setValue(2.0)
    assert time.perf_counter() - started < 5.0


def test_the_main_window_knows_when_a_curve_is_read(
    qapp: QApplication,
    tmp_path: Path,
    results: Path,
    dispose_window: Callable[[QApplication, QWidget], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    monkeypatch.setattr(
        "mrfoundry.app.solidification_results_window.load_playback",
        lambda _path: dataclasses.replace(load_playback(results), thermocouples=_SIMULATED),
    )
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main = create_main_window(qapp, settings, language="en", view_3d=False)
    try:
        main.show()
        from mrfoundry.app.main_window_solidification import open_results

        player = open_results(main, results)
        assert player is not None
        window_tests._wait(qapp, lambda: not player.is_busy)
        action = main.open_solidification_results_action
        assert action.isEnabled()
        dialog = _dialog(player, _file(tmp_path, _POINTS_CSV))
        dialog.read_button.click()
        assert main.is_busy
        assert not action.isEnabled()
        assert not main.close()
        window_tests._wait(qapp, lambda: not player.is_busy)
        assert action.isEnabled()
    finally:
        dispose_window(qapp, main)
