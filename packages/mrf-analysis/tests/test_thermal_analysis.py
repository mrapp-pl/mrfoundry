"""Tests for mrfoundry.analysis.thermal_analysis.

Every curve here is synthetic, built from analytic functions in the test. None of it is a real
measurement.
"""

import collections
import hashlib
import math
import re
import warnings
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from mrfoundry.analysis.thermal_analysis import (
    CoolingCurve,
    CsvFormatError,
    CurveMetadata,
    moving_average,
    parse_cooling_curve_csv,
    read_cooling_curve_csv,
)
from mrfoundry.core.units import degc_to_k


def quadratic_curve(time_s: np.ndarray) -> CoolingCurve:
    """T(t) = 1500 - 2 t + 0.01 t^2 (synthetic): central differences are exact for it inside."""
    return CoolingCurve(time_s, 1500.0 - 2.0 * time_s + 0.01 * time_s**2)


def exact_rate(time_s: np.ndarray) -> np.ndarray:
    rate: np.ndarray = -2.0 + 0.02 * time_s
    return rate


def test_rate_is_exact_inside_a_uniform_grid() -> None:
    time_s = np.linspace(0.0, 50.0, 101)
    rate = quadratic_curve(time_s).cooling_rate()
    np.testing.assert_allclose(rate.rate_k_per_s[1:-1], exact_rate(time_s)[1:-1], atol=1e-9)
    assert rate.smoothing_window is None


def test_rate_is_exact_inside_a_non_uniform_grid() -> None:
    rng = np.random.default_rng(7)
    time_s = np.cumsum(rng.uniform(0.05, 0.5, size=200))
    rate = quadratic_curve(time_s).cooling_rate()
    np.testing.assert_allclose(rate.rate_k_per_s[1:-1], exact_rate(time_s)[1:-1], atol=1e-9)


def test_rate_at_the_ends_is_one_sided() -> None:
    time_s = np.array([0.0, 1.0, 3.0])
    rate = quadratic_curve(time_s).cooling_rate()
    temperature = 1500.0 - 2.0 * time_s + 0.01 * time_s**2
    assert rate.rate_k_per_s[0] == pytest.approx(temperature[1] - temperature[0])
    assert rate.rate_k_per_s[-1] == pytest.approx((temperature[2] - temperature[1]) / 2.0)


def test_rate_of_a_smooth_curve_converges() -> None:
    errors = []
    for count in (51, 101, 201):
        time_s = np.linspace(0.0, 10.0, count)
        curve = CoolingCurve(time_s, 1000.0 + 50.0 * np.exp(-time_s / 3.0))
        exact = -50.0 / 3.0 * np.exp(-time_s / 3.0)
        errors.append(np.max(np.abs(curve.cooling_rate().rate_k_per_s[1:-1] - exact[1:-1])))
    assert errors[1] < errors[0] / 3.5
    assert errors[2] < errors[1] / 3.5


def test_moving_average_with_a_known_window() -> None:
    values = np.array([0.0, 3.0, 6.0, 0.0, 3.0, 6.0, 0.0])
    smoothed = moving_average(values, 3)
    np.testing.assert_allclose(smoothed, [0.0, 3.0, 3.0, 3.0, 3.0, 3.0, 0.0])
    np.testing.assert_allclose(moving_average(values, 5)[2], 12.0 / 5.0)
    np.testing.assert_allclose(moving_average(values, 7)[3], 18.0 / 7.0)


def test_moving_average_keeps_a_straight_line() -> None:
    values = np.linspace(10.0, 20.0, 11)
    np.testing.assert_allclose(moving_average(values, 5), values)


def test_a_huge_value_does_not_spoil_later_windows() -> None:
    # Issue #989: with a running sum, an average is the difference of two large partial sums,
    # so a huge value cancels the small ones in every later window without any error.
    values = np.array([1e300, 1.0, 1.0, 1.0, 1.0])
    smoothed = moving_average(values, 3)
    np.testing.assert_allclose(smoothed, [1e300, (1e300 + 2.0) / 3.0, 1.0, 1.0, 1.0])
    reversed_smoothed = moving_average(values[::-1], 3)
    np.testing.assert_allclose(reversed_smoothed, smoothed[::-1])


def test_each_average_depends_only_on_its_window() -> None:
    # Issue #989: values outside a window must not change its average, not even in the last
    # bits, wherever they are and however large they are.
    rng = np.random.default_rng(989)
    values = rng.uniform(1400.0, 1500.0, size=41)
    window = 7
    half = window // 2
    smoothed = moving_average(values, window)
    for point in range(values.size):
        reach = min(point, values.size - 1 - point, half)
        disturbed = values.copy()
        outside = np.ones(values.size, dtype=bool)
        outside[point - reach : point + reach + 1] = False
        disturbed[outside] = rng.uniform(-1e300, 1e300, size=int(outside.sum()))
        assert moving_average(disturbed, window)[point] == smoothed[point]


@pytest.mark.parametrize(
    ("count", "window"), [(3, 3), (4, 3), (5, 3), (5, 5), (8, 5), (51, 51), (52, 51), (200, 51)]
)
def test_moving_average_matches_a_direct_mean(count: int, window: int) -> None:
    # Issue #989: every average, at the ends and inside, is the mean of its shrunken window.
    values = np.random.default_rng(count * 100 + window).uniform(-10.0, 10.0, size=count)
    half = window // 2
    expected = []
    for point in range(count):
        reach = min(point, count - 1 - point, half)
        expected.append(np.mean(values[point - reach : point + reach + 1]))
    np.testing.assert_allclose(moving_average(values, window), expected, rtol=1e-12, atol=1e-12)


@pytest.mark.parametrize(("count", "window"), [(10_000, 9_999), (10_001, 5_001), (100, 99)])
def test_a_long_window_matches_a_direct_mean(count: int, window: int) -> None:
    # Issue #989: windows of about half the curve or longer (the case where summing every
    # window point by point would be slowest) still give the mean of each window.
    values = np.random.default_rng(count + window).uniform(1400.0, 1500.0, size=count)
    half = window // 2
    smoothed = moving_average(values, window)
    for point in (0, 1, half - 1, half, count // 2, count - 1 - half, count - 2, count - 1):
        reach = min(point, count - 1 - point, half)
        expected = np.mean(values[point - reach : point + reach + 1])
        np.testing.assert_allclose(smoothed[point], expected, rtol=1e-12)


@pytest.mark.parametrize("shape", [(6, 2), (2, 3, 2), ()])
def test_a_moving_average_needs_one_dimensional_values(shape: tuple[int, ...]) -> None:
    # A curve is one-dimensional, as in CoolingCurve. Rows of a table are not flattened into
    # one curve (the averages would run across rows), and a single number is not a curve.
    values = np.arange(float(np.prod(shape, dtype=int))).reshape(shape)
    with pytest.raises(ValueError, match=r"^values must be one-dimensional$"):
        moving_average(values, 3)


@pytest.mark.parametrize("window", [1, 2, 4, 0, -3, 9])
def test_invalid_windows_are_rejected(window: int) -> None:
    with pytest.raises(ValueError, match="smoothing window"):
        moving_average(np.arange(7.0), window)


def test_smoothing_is_recorded_and_damps_noise() -> None:
    time_s = np.linspace(0.0, 20.0, 401)
    # Period-4 square noise: central differences do not cancel it (period 2 would cancel).
    noise = 0.5 * np.where(np.arange(time_s.size) % 4 < 2, 1.0, -1.0)
    curve = CoolingCurve(time_s, 1500.0 - 2.0 * time_s + noise)
    raw = curve.cooling_rate()
    smoothed = curve.cooling_rate(smoothing_window=5)
    assert smoothed.smoothing_window == 5
    inside = slice(5, -5)
    raw_error = np.max(np.abs(raw.rate_k_per_s[inside] + 2.0))
    smoothed_error = np.max(np.abs(smoothed.rate_k_per_s[inside] + 2.0))
    assert smoothed_error < raw_error / 4.0


@pytest.mark.parametrize(
    ("time_s", "temperature_k", "message"),
    [
        ([0.0, 1.0], [1.0], "has 2 points but temperature_k has 1"),
        ([0.0], [1.0], "at least 2 points"),
        ([0.0, 0.0, 1.0], [1.0, 1.0, 1.0], "strictly increasing"),
        ([0.0, 2.0, 1.0], [1.0, 1.0, 1.0], "strictly increasing"),
        ([0.0, np.nan], [1.0, 1.0], r"time_s\[1\] is not a finite"),
        ([0.0, 1.0], [1.0, np.inf], r"temperature_k\[1\] is not a finite"),
        ([0.0, 1.0], [1.0, -1.0], "below absolute zero"),
        ([[0.0, 1.0]], [[1.0, 1.0]], "one-dimensional"),
    ],
)
def test_invalid_curves_are_rejected(
    time_s: list[float], temperature_k: list[float], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        CoolingCurve(np.array(time_s), np.array(temperature_k))


NOT_REAL_ARRAYS = [
    np.array([True, True, False]),
    np.array([1500.0 + 1.0j, 1499.0, 1498.0]),
    np.array(["1500", "1499", "1498"]),
    np.array([b"1500", b"1499", b"1498"]),
    np.array([1500.0, 1499.0, 1498.0], dtype=object),
    [1500.0, True, 1498.0],
    [1500.0, np.True_, 1498.0],
    # NumPy unpacks 0-d arrays and promotes nested bool arrays as it does bools.
    [1500.0, np.array(True), 1498.0],
    [[1500.0], np.array([True]), [1498.0]],
    ((1500.0,), (True,), (1498.0,)),
    collections.deque([1500.0, True, 1498.0]),
    # Raw ticks of a time unit are not seconds (rule 1).
    np.array([0, 1, 2], dtype="m8[ms]"),
    np.array(["2026-01-01", "2026-01-02", "2026-01-03"], dtype="M8[D]"),
]


@pytest.mark.parametrize("values", NOT_REAL_ARRAYS)
def test_curve_arrays_that_are_not_real_numbers_are_rejected(values: object) -> None:
    # Issue #1610: a bool, complex, string or object array was converted to float64
    # (bools as 1.0 and 0.0, strings parsed, imaginary parts dropped with a warning).
    time_s = np.array([0.0, 1.0, 2.0])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError, match="temperature_k must hold real numbers"):
            CoolingCurve(time_s, values)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="time_s must hold real numbers"):
            CoolingCurve(values, np.array([1500.0, 1499.0, 1498.0]))  # type: ignore[arg-type]


@pytest.mark.parametrize("values", NOT_REAL_ARRAYS)
def test_a_moving_average_of_values_that_are_not_real_numbers_is_rejected(
    values: object,
) -> None:
    # Issue #1610.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError, match="values must hold real numbers"):
            moving_average(values, 3)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "as_input",
    [
        lambda values: [int(v) for v in values],
        lambda values: np.array(values, dtype=np.int32),
        lambda values: np.array(values, dtype=np.uint16),
        lambda values: np.array(values, dtype=np.float32),
        lambda values: (float(values[0]), np.float64(values[1]), np.int64(values[2])),
    ],
)
def test_integer_and_float_arrays_are_still_accepted(
    as_input: Callable[[list[float]], object],
) -> None:
    time_s = [0.0, 1.0, 2.0]
    temperature_k = [1500.0, 1499.0, 1498.0]
    curve = CoolingCurve(as_input(time_s), as_input(temperature_k))  # type: ignore[arg-type]
    np.testing.assert_array_equal(curve.time_s, time_s)
    np.testing.assert_array_equal(curve.temperature_k, temperature_k)
    np.testing.assert_array_equal(
        moving_average(as_input(temperature_k), 3),  # type: ignore[arg-type]
        moving_average(np.array(temperature_k), 3),
    )


def test_curve_arrays_are_read_only_copies() -> None:
    time_s = np.array([0.0, 1.0, 2.0])
    curve = CoolingCurve(time_s, np.array([3.0, 2.0, 1.0]))
    time_s[0] = 5.0
    assert curve.time_s[0] == 0.0
    with pytest.raises(ValueError, match="read-only"):
        curve.temperature_k[0] = 0.0


SEMICOLON_DEGC = "Time [s];Temperature [°C]\n0,0;1450,5\n0,5;1449,0\n1,0;1447,5\n"
COMMA_K = "time,temperature (K)\n0.0,1723.65\n0.5,1722.15\n1.0,1720.65\n"


def test_semicolon_with_decimal_comma_in_degc() -> None:
    curve = parse_cooling_curve_csv(
        SEMICOLON_DEGC,
        separator=";",
        decimal_mark=",",
        temperature_unit="degC",
        time_column="Time [s]",
        temperature_column="Temperature [°C]",
    )
    np.testing.assert_allclose(curve.time_s, [0.0, 0.5, 1.0])
    np.testing.assert_allclose(
        curve.temperature_k, [degc_to_k(1450.5), degc_to_k(1449.0), degc_to_k(1447.5)]
    )
    np.testing.assert_allclose(curve.cooling_rate().rate_k_per_s, [-3.0, -3.0, -3.0])


def test_comma_with_decimal_point_in_kelvin_by_index() -> None:
    curve = parse_cooling_curve_csv(
        COMMA_K,
        separator=",",
        decimal_mark=".",
        temperature_unit="K",
        time_column=0,
        temperature_column=1,
    )
    np.testing.assert_allclose(curve.temperature_k, [1723.65, 1722.15, 1720.65])


@pytest.mark.parametrize("index", [np.int64, np.int32, np.uint8])
def test_numpy_integer_column_indices_are_accepted(index: type[np.integer]) -> None:
    # Issue #1610: a NumPy integer was looked up as a header name ("not in the header").
    curve = parse_cooling_curve_csv(
        COMMA_K,
        separator=",",
        decimal_mark=".",
        temperature_unit="K",
        time_column=index(0),  # type: ignore[arg-type]
        temperature_column=index(1),  # type: ignore[arg-type]
    )
    np.testing.assert_allclose(curve.temperature_k, [1723.65, 1722.15, 1720.65])
    with pytest.raises(
        CsvFormatError, match=r"temperature column 2 does not exist \(header has 2\)"
    ):
        parse_cooling_curve_csv(
            COMMA_K,
            separator=",",
            decimal_mark=".",
            temperature_unit="K",
            time_column=index(0),  # type: ignore[arg-type]
            temperature_column=index(2),  # type: ignore[arg-type]
        )


@pytest.mark.parametrize("flag", [True, np.True_])
def test_a_bool_column_index_is_looked_up_as_a_name(flag: object) -> None:
    # Issue #1610: a bool is not a column index, so True does not select column 1.
    not_a_name = r"temperature column (np\.)?True_? is not in the header"
    with pytest.raises(CsvFormatError, match=not_a_name):
        parse_cooling_curve_csv(
            COMMA_K,
            separator=",",
            decimal_mark=".",
            temperature_unit="K",
            time_column=0,
            temperature_column=flag,  # type: ignore[arg-type]
        )


def test_time_in_milliseconds_is_converted() -> None:
    text = "t;T\n0;1000\n250;999\n500;998\n"
    curve = parse_cooling_curve_csv(
        text,
        separator=";",
        decimal_mark=".",
        temperature_unit="K",
        time_column="t",
        temperature_column="T",
        time_unit="ms",
    )
    np.testing.assert_allclose(curve.time_s, [0.0, 0.25, 0.5])


def test_blank_lines_and_extra_columns_are_allowed() -> None:
    text = "time;temp;note\n\n0;1000;a\n1;999;b\n\n2;998;c\n"
    curve = parse_cooling_curve_csv(
        text,
        separator=";",
        decimal_mark=".",
        temperature_unit="K",
        time_column="time",
        temperature_column="temp",
    )
    assert curve.point_count == 3


@pytest.mark.parametrize(
    ("text", "kwargs", "message"),
    [
        ("", {}, "empty"),
        ("time;temp\n", {}, "0 data row"),
        ("time;temp\n0;1000\n", {}, "1 data row"),
        ("time;temp\n0;1000\n1;abc\n", {}, "line 3: temperature 'abc' is not a number"),
        ("time;temp\n0;1000\n1\n", {}, "line 3: 1 cell"),
        ("time;temp\n0;1000\n1;nan\n", {}, "line 3: temperature 'nan' is not a finite"),
        ("time;temp\n0;1000\n0;999\n", {}, "line 3: time 0.0 repeats"),
        ("time;temp\n0;1000\n2;999\n1;998\n", {}, "line 4: time 1.0 goes back"),
        ("time;temp\n0;1,5.0\n1;999\n", {"decimal_mark": ","}, "contains '.'"),
        ("time;temp\n0;1,5\n1;999\n", {}, "contains ',', but decimal_mark is '.'"),
        ("time;temp\n0;-1\n1;-2\n", {}, "below absolute zero"),
        ("time;temp\n0;-300\n1;-301\n", {"temperature_unit": "degC"}, "below absolute zero"),
        ("time;Temp [°C]\n0;1000\n1;999\n", {"temperature_column": "Temp [°C]"}, "says degC"),
        (
            "time;Temp (K)\n0;1000\n1;999\n",
            {"temperature_column": "Temp (K)", "temperature_unit": "degC"},
            "says K",
        ),
        ("time;temp\n0;1000\n1;999\n", {"time_column": "Time"}, "'Time' is not in the header"),
        ("time;temp\n0;1000\n1;999\n", {"temperature_column": 5}, "column 5 does not exist"),
        ("time;temp\n0;1000\n1;999\n", {"temperature_column": "time"}, "same column"),
        ("time;time\n0;1000\n1;999\n", {"temperature_column": 1}, "more than once"),
    ],
)
def test_malformed_csv_is_rejected(text: str, kwargs: dict[str, object], message: str) -> None:
    arguments: dict[str, object] = {
        "separator": ";",
        "decimal_mark": ".",
        "temperature_unit": "K",
        "time_column": "time",
        "temperature_column": "temp",
        **kwargs,
    }
    with pytest.raises(CsvFormatError, match=message):
        parse_cooling_curve_csv(text, **arguments)  # type: ignore[arg-type]


def test_decimal_comma_is_not_accepted_with_the_comma_separator() -> None:
    text = 'time,temp\n0,"1000,5"\n1,"999,5"\n'
    with pytest.raises(CsvFormatError, match="contains ','"):
        parse_cooling_curve_csv(
            text,
            separator=",",
            decimal_mark=".",
            temperature_unit="K",
            time_column="time",
            temperature_column="temp",
        )
    with pytest.raises(CsvFormatError, match="a decimal comma needs separator=';'"):
        parse_cooling_curve_csv(
            text,
            separator=",",
            decimal_mark=",",
            temperature_unit="K",
            time_column="time",
            temperature_column="temp",
        )


def test_file_metadata_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "synthetic_curve.csv"
    path.write_text(SEMICOLON_DEGC, encoding="utf-8")
    metadata = CurveMetadata(sample_id="synthetic-1", cup_type="fictitious cup", notes="test")
    curve = read_cooling_curve_csv(
        path,
        separator=";",
        decimal_mark=",",
        temperature_unit="degC",
        time_column=0,
        temperature_column=1,
        metadata=metadata,
    )
    assert curve.metadata.sample_id == "synthetic-1"
    assert curve.metadata.cup_type == "fictitious cup"
    assert curve.metadata.source_file == "synthetic_curve.csv"
    assert curve.metadata.source_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_file_errors_name_the_file(tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_bytes("time;Temp [°C]\n0;1000\n1;999\n".encode("cp1250"))
    with pytest.raises(CsvFormatError, match=r"bad\.csv: not valid utf-8-sig"):
        read_cooling_curve_csv(
            path,
            separator=";",
            decimal_mark=".",
            temperature_unit="degC",
            time_column=0,
            temperature_column=1,
        )
    curve = read_cooling_curve_csv(
        path,
        separator=";",
        decimal_mark=".",
        temperature_unit="degC",
        time_column=0,
        temperature_column=1,
        encoding="cp1250",
    )
    assert curve.point_count == 2
    with pytest.raises(CsvFormatError, match="cannot read file"):
        read_cooling_curve_csv(
            tmp_path / "missing.csv",
            separator=";",
            decimal_mark=".",
            temperature_unit="K",
            time_column=0,
            temperature_column=1,
        )


def parse_k(
    text: str, separator: str = ";", decimal_mark: str = ".", **kwargs: object
) -> CoolingCurve:
    arguments: dict[str, object] = {
        "separator": separator,
        "decimal_mark": decimal_mark,
        "temperature_unit": "K",
        "time_column": 0,
        "temperature_column": 1,
        **kwargs,
    }
    return parse_cooling_curve_csv(text, **arguments)  # type: ignore[arg-type]


def test_a_row_wider_than_the_header_is_rejected() -> None:
    # A decimal-comma file read with separator=",": each row splits into four cells, and
    # the time and temperature columns would read 0 and 0 (review of PR #106, finding 1).
    text = "time,temp\n0,0,1250,5\n1,0,1249,5\n"
    with pytest.raises(CsvFormatError, match=r"line 2: 4 cell\(s\), but the header.*has 2.*';'"):
        parse_k(text, separator=",")


def test_a_trailing_separator_only_on_data_rows_is_rejected() -> None:
    with pytest.raises(CsvFormatError, match=r"line 2: 3 cell\(s\)"):
        parse_k("time;temp\n0;1000;\n1;999;\n")


def test_a_trailing_separator_on_every_row_is_accepted() -> None:
    assert parse_k("time;temp;\n0;1000;\n1;999;\n").point_count == 2


@pytest.mark.parametrize(
    ("text", "separator"),
    [
        ("0,1250\n1,1249\n2,1248\n", ","),
        ("0;1250\n1;1249\n2;1248\n", ";"),
        ("0,5;1250,5\n1,0;1249,5\n1,5;1248,5\n", ";"),
        ("time;1250\n1;1249\n2;1248\n", ";"),
    ],
)
def test_a_file_without_a_header_row_is_rejected(text: str, separator: str) -> None:
    # Review of PR #106, finding 2: the first data row was taken as the header and lost.
    with pytest.raises(CsvFormatError, match=r"line 1: the header cell .* is a number"):
        parse_k(text, separator=separator)


@pytest.mark.parametrize(
    ("header", "time_unit", "message"),
    [
        ("t [ms]", "s", "says ms, but time_unit is 's'"),
        ("t (ms)", "s", "says ms"),
        ("t/ms", "s", "says ms"),
        ("Time (msec)", "s", "says ms"),
        ("time in milliseconds", "s", "says ms"),
        ("t [s]", "ms", "says s, but time_unit is 'ms'"),
        ("Time (sec)", "ms", "says s"),
        ("time in seconds", "ms", "says s"),
        ("t [min]", "s", "says min"),
        ("t [h]", "s", "says h"),
    ],
)
def test_a_time_header_unit_that_contradicts_time_unit_is_rejected(
    header: str, time_unit: str, message: str
) -> None:
    text = f"{header};T\n0;1000\n250;999\n"
    with pytest.raises(CsvFormatError, match=rf"line 1: the time header .*{message}"):
        parse_k(text, time_unit=time_unit)


@pytest.mark.parametrize(
    ("header", "time_unit"),
    [("t [ms]", "ms"), ("t/ms", "ms"), ("t [s]", "s"), ("Time (sec)", "s"), ("time", "ms")],
)
def test_a_time_header_unit_that_agrees_is_accepted(header: str, time_unit: str) -> None:
    assert parse_k(f"{header};T\n0;1000\n250;999\n", time_unit=time_unit).point_count == 2


@pytest.mark.parametrize(
    "header", ["Temp (TC type K) [°C]", "T TC type K", "K-type thermocouple", "T TC K °C"]
)
def test_the_thermocouple_type_k_is_not_read_as_kelvin(header: str) -> None:
    curve = parse_k(f"t;{header}\n0;1000\n1;999\n", temperature_unit="degC")
    assert curve.temperature_k[0] == pytest.approx(degc_to_k(1000.0))


@pytest.mark.parametrize("header", ["T [K]", "T (K)", "T/K", "T in kelvin", "T °K"])
def test_a_kelvin_header_read_as_degc_is_rejected(header: str) -> None:
    with pytest.raises(CsvFormatError, match="says K, but temperature_unit is 'degC'"):
        parse_k(f"t;{header}\n0;1000\n1;999\n", temperature_unit="degC")


@pytest.mark.parametrize(
    ("cell", "message"),
    [
        ("1_000", "is not a number"),
        ("0x10", "is not a number"),
        ("1 000", "is not a number"),
        ("Infinity", "is not a finite number"),
        ("-inf", "is not a finite number"),
        ("1e999", "is not a finite number"),
    ],
)
def test_cells_that_float_would_accept_are_rejected(cell: str, message: str) -> None:
    with pytest.raises(CsvFormatError, match=f"line 3: temperature '.*' {message}"):
        parse_k(f"time;temp\n0;1000\n1;{cell}\n")


@pytest.mark.parametrize(
    ("cell", "decimal_mark"),
    [("999", "."), ("+999", "."), ("999.", "."), (".5", "."), ("9.99e2", "."), ("9,99E+2", ",")],
)
def test_plain_decimal_numbers_are_accepted(cell: str, decimal_mark: str) -> None:
    assert parse_k(f"time;temp\n0;1000\n1;{cell}\n", decimal_mark=decimal_mark).point_count == 2


def test_a_temperature_outside_the_plausible_range_is_rejected() -> None:
    text = "time;temp\n0;1450\n1;1449\n2;14480\n"
    with pytest.raises(CsvFormatError, match=r"line 4: temperature 14480.0 degC .* plausible"):
        parse_k(text, temperature_unit="degC", plausible_temperature_k=(273.15, 2000.0))
    curve = parse_k(text, temperature_unit="degC")
    assert curve.point_count == 3


@pytest.mark.parametrize(
    ("temperature", "range_k", "text"),
    [
        ("2500", (900.0, 2000.0), "(2500.00 K) is outside the plausible range 900.0 K to 2000.0 K"),
        ("2000.004", (900.0, 2000.0), "(2000.004 K) is outside the plausible range"),
        ("899.9996", (900.0, 2000.0), "(899.9996 K) is outside the plausible range"),
        # A limit with decimals; the float is a bit below 273.15.
        ("273.151", (100.0, 273.15), "(273.151 K) is outside the plausible range"),
        ("273.149", (273.15, 2000.0), "(273.149 K) is outside the plausible range 273.15 K to"),
        ("1000.6", (100, 1000), "(1000.60 K) is outside the plausible range 100 K to 1000 K"),
        # In float32 these texts read as inside the range with any number of decimals.
        ("2000.00001", (np.float32(900), np.float32(2000)), "(2000.00001 K) is outside"),
        ("899.99999", (np.float32(900), np.float32(2000)), "(899.99999 K) is outside"),
    ],
)
def test_a_temperature_outside_the_plausible_range_reads_outside_it(
    temperature: str, range_k: tuple[float, float], text: str
) -> None:
    # Issue #1765: "2000.00 K is outside ... 2000.0 K" contradicts itself.
    with pytest.raises(CsvFormatError) as error:
        parse_k(f"time;temp\n0;{temperature}\n1;500\n", plausible_temperature_k=range_k)
    assert text in str(error.value)


def test_the_plausible_range_is_inclusive() -> None:
    curve = parse_k("time;temp\n0;1000\n1;900\n", plausible_temperature_k=(900.0, 1000.0))
    assert curve.point_count == 2


@pytest.mark.parametrize("bounds", [(1000.0, 900.0), (900.0, 900.0), (float("nan"), 1000.0)])
def test_an_invalid_plausible_range_is_rejected(bounds: tuple[float, float]) -> None:
    with pytest.raises(CsvFormatError, match="plausible_temperature_k must be"):
        parse_k("time;temp\n0;1000\n1;999\n", plausible_temperature_k=bounds)


def test_the_plausible_range_applies_to_files(tmp_path: Path) -> None:
    path = tmp_path / "synthetic_curve.csv"
    path.write_text("time;temp\n0;1000\n1;999\n", encoding="utf-8")
    with pytest.raises(CsvFormatError, match=r"synthetic_curve\.csv: line 2: .* plausible"):
        read_cooling_curve_csv(
            path,
            separator=";",
            decimal_mark=".",
            temperature_unit="K",
            time_column=0,
            temperature_column=1,
            plausible_temperature_k=(0.0, 500.0),
        )


@pytest.mark.parametrize(
    "recorded_at",
    ["2026-03-14", "2026-03-14T09:30", "2026-03-14T09:30:00Z", "2026-03-14T09:30:00.5+01:00"],
)
def test_recorded_at_accepts_iso_8601(recorded_at: str) -> None:
    assert CurveMetadata(recorded_at=recorded_at).recorded_at == recorded_at


@pytest.mark.parametrize(
    "recorded_at",
    ["14.03.2026", "2026-3-14", "20260314", "2026-02-30", "2026-03-14 09:30", "yesterday", ""],
)
def test_recorded_at_rejects_anything_else(recorded_at: str) -> None:
    with pytest.raises(ValueError, match="is not an ISO 8601 date"):
        CurveMetadata(recorded_at=recorded_at)


@pytest.mark.parametrize(
    ("header", "time_unit", "message"),
    [
        ("t_ms", "s", "says ms"),
        ("Time_ms", "s", "says ms"),
        ("time ms", "s", "says ms"),
        ("time_min", "s", "says min"),
        ("time_h", "s", "says h"),
        ("t_us", "s", "says µs"),
        ("time_s", "ms", "says s"),
        ("t_sec", "ms", "says s"),
    ],
)
def test_a_time_unit_as_the_last_header_word_is_recognized(
    header: str, time_unit: str, message: str
) -> None:
    # Verification of PR #106: the underscore and space suffix style (the repo's own time_s)
    # was not recognized, so 't_ms' read with time_unit='s' gave a time 1000 times too large.
    with pytest.raises(CsvFormatError, match=rf"line 1: the time header .*{message}"):
        parse_k(f"{header},T\n0,1250\n1000,1249\n", separator=",", time_unit=time_unit)


@pytest.mark.parametrize(
    ("header", "temperature_unit", "message"),
    [
        ("temperature_k", "degC", "says K"),
        ("T_K", "degC", "says K"),
        ("Temp K", "degC", "says K"),
        ("T [k]", "degC", "says K"),
        ("T/k", "degC", "says K"),
        ("T_C", "K", "says degC"),
        ("temp C", "K", "says degC"),
        ("T_degC", "K", "says degC"),
        ("T [°F]", "degC", "says degF"),
        ("T_F", "K", "says degF"),
        ("T in Fahrenheit", "degC", "says degF"),
    ],
)
def test_a_temperature_unit_as_the_last_header_word_is_recognized(
    header: str, temperature_unit: str, message: str
) -> None:
    with pytest.raises(CsvFormatError, match=rf"line 1: the temperature header .*{message}"):
        parse_k(f"t,{header}\n0,1250\n1,1249\n", separator=",", temperature_unit=temperature_unit)


@pytest.mark.parametrize(
    ("header", "time_unit", "temperature_unit"),
    [
        ("time_s,temperature_k", "s", "K"),
        ("t_ms,T_degC", "ms", "degC"),
        ("time,T_TC_K", "s", "degC"),
        ("time,TC type C", "s", "K"),
        ("time,temperature", "ms", "K"),
        ("C,K", "s", "degC"),
    ],
)
def test_last_header_words_that_agree_or_are_not_units_are_accepted(
    header: str, time_unit: str, temperature_unit: str
) -> None:
    curve = parse_k(
        f"{header}\n0,1250\n1,1249\n",
        separator=",",
        time_unit=time_unit,
        temperature_unit=temperature_unit,
    )
    assert curve.point_count == 2


@pytest.mark.parametrize("line_end", ["\n", "\r\n", "\r"])
def test_every_line_ending_is_read(tmp_path: Path, line_end: str) -> None:
    path = tmp_path / "line_ends.csv"
    path.write_bytes(line_end.join(["t,T", "0,1250", "1,1249", ""]).encode("utf-8"))
    curve = read_cooling_curve_csv(
        path,
        separator=",",
        decimal_mark=".",
        temperature_unit="K",
        time_column=0,
        temperature_column=1,
    )
    np.testing.assert_allclose(curve.temperature_k, [1250.0, 1249.0])


def test_a_csv_module_error_is_a_csv_format_error_with_the_file_name(tmp_path: Path) -> None:
    # Verification of PR #106: csv.Error escaped the documented CsvFormatError contract.
    path = tmp_path / "huge_cell.csv"
    path.write_text("t,T\n0,1250\n1," + "1" * 200_000 + "\n", encoding="utf-8")
    with pytest.raises(CsvFormatError, match=r"huge_cell\.csv: line 3: field larger than"):
        read_cooling_curve_csv(
            path,
            separator=",",
            decimal_mark=".",
            temperature_unit="K",
            time_column=0,
            temperature_column=1,
        )


def test_a_point_in_a_decimal_comma_file_is_not_read_as_a_decimal_point() -> None:
    # Verification of PR #106: '1.250' meant 1250 in a decimal-comma file with a digit-group
    # point, and was read as 1.25 degC. With decimal_mark=',' a point is an error.
    with pytest.raises(CsvFormatError, match=r"line 2: temperature '1\.250' contains '\.'"):
        parse_k("t;T\n0;1.250\n1;1.249\n", decimal_mark=",", temperature_unit="degC")
    with pytest.raises(CsvFormatError, match=r"decimal_mark must be"):
        parse_k("t;T\n0;1250\n1;1249\n", decimal_mark="")


def test_a_non_finite_cooling_rate_is_an_error() -> None:
    # Issue #715: a subnormal time step is strictly increasing, so the curve is valid, but
    # numpy.gradient overflows on it. The rate must not come back as -inf and NaN.
    curve = CoolingCurve(np.array([0.0, 5e-324, 1.0]), np.array([1500.0, 1400.0, 1300.0]))
    with pytest.raises(ValueError, match=r"cooling rate at point 0 \(0\.0 s\) is not finite"):
        curve.cooling_rate()


def test_a_non_finite_moving_average_is_an_error() -> None:
    # Issue #977: the sum of a window of values near the largest float overflows. A direct
    # call must not return inf and NaN, and no RuntimeWarning may leak. The message blames the
    # sum of the window, which is where the overflow happens (a running sum before #989).
    message = (
        r"^the moving average at point 1 is not finite: the sum of the values in its window "
        r"overflows floating point$"
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError, match=message):
            moving_average(np.array([1.7e308] * 4), 3)


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_a_non_finite_value_in_a_moving_average_is_an_error(value: float) -> None:
    # Issue #977: a non-finite value spoils every average whose window holds it, so the error
    # names the value itself, not the first average it spoils.
    values = np.array([1.0, 2.0, 3.0, value, 5.0, 6.0, 7.0])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError, match=r"^values\[3\] is not a finite number$"):
            moving_average(values, 3)


def test_a_smoothed_cooling_rate_that_overflows_keeps_its_own_error() -> None:
    # Issue #977: the check in moving_average does not replace the cooling-rate error.
    curve = CoolingCurve(np.arange(4.0), np.array([1.7e308] * 4))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError, match=r"^the cooling rate at point 0 \(0\.0 s\) is not"):
            curve.cooling_rate(smoothing_window=3)


def test_milliseconds_that_collapse_in_seconds_are_a_csv_format_error(tmp_path: Path) -> None:
    # Issue #715: two distinct times in ms underflow to the same time in s. The error names
    # the line (and the file), like any other time that is not strictly increasing.
    text = "t;T\n1e-322;1500\n2e-322;1499\n"
    with pytest.raises(CsvFormatError, match=r"^line 3: time 2e-322 ms is .* in s"):
        parse_k(text, time_unit="ms")
    path = tmp_path / "tiny_ms.csv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(CsvFormatError, match=r"^.*tiny_ms\.csv: line 3: time 2e-322 ms"):
        read_cooling_curve_csv(
            path,
            separator=";",
            decimal_mark=".",
            temperature_unit="K",
            time_column=0,
            temperature_column=1,
            time_unit="ms",
        )


@pytest.mark.parametrize("window", [np.int64(3), np.int32(5), np.uint8(3)])
def test_numpy_integer_windows_are_accepted(window: np.integer) -> None:
    # Issue #715: a window taken from a numpy array is an integer number of points.
    values = np.array([1.0, 4.0, 2.0, 8.0, 5.0, 7.0, 3.0])
    np.testing.assert_allclose(moving_average(values, window), moving_average(values, int(window)))
    curve = quadratic_curve(np.linspace(0.0, 10.0, 11))
    rate = curve.cooling_rate(smoothing_window=window)
    assert rate.smoothing_window == int(window)
    assert type(rate.smoothing_window) is int
    np.testing.assert_allclose(
        rate.rate_k_per_s, curve.cooling_rate(smoothing_window=int(window)).rate_k_per_s
    )


@pytest.mark.parametrize("window", [True, np.True_, 3.0, np.float64(3.0), "3"])
def test_windows_that_are_not_integers_are_rejected(window: object) -> None:
    with pytest.raises(ValueError, match="must be an integer number of points"):
        moving_average(np.arange(7.0), window)  # type: ignore[arg-type]
    curve = quadratic_curve(np.arange(7.0))
    with pytest.raises(ValueError, match="must be an integer number of points"):
        curve.cooling_rate(smoothing_window=window)  # type: ignore[arg-type]


def test_thermocouple_and_sampling_fields_default_to_none() -> None:
    # Issue #721: metadata built without the new fields keeps working unchanged.
    metadata = CurveMetadata(sample_id="synthetic-1", thermocouple_type="fictitious")
    assert metadata.thermocouple_count is None
    assert metadata.thermocouple_radial_positions_m is None
    assert metadata.sampling_interval_s is None


def test_thermocouple_and_sampling_fields_are_stored_in_si() -> None:
    metadata = CurveMetadata(
        thermocouple_count=2,
        thermocouple_radial_positions_m=[0.0, np.float64(0.012)],  # type: ignore[arg-type]
        sampling_interval_s=np.float64(0.25),
    )
    assert metadata.thermocouple_count == 2
    assert metadata.thermocouple_radial_positions_m == (0.0, 0.012)
    assert all(type(r) is float for r in metadata.thermocouple_radial_positions_m)
    assert metadata.sampling_interval_s == 0.25
    assert type(metadata.sampling_interval_s) is float
    hash(metadata)


@pytest.mark.parametrize("positions", [[0.0, 0.012], (0.0, 0.012), np.array([0.0, 0.012])])
def test_radial_positions_are_accepted_from_ordered_sequences(positions: object) -> None:
    metadata = CurveMetadata(
        thermocouple_count=2,
        thermocouple_radial_positions_m=positions,  # type: ignore[arg-type]
    )
    assert metadata.thermocouple_radial_positions_m == (0.0, 0.012)


def test_a_negative_zero_radial_position_is_stored_as_zero() -> None:
    metadata = CurveMetadata(thermocouple_count=1, thermocouple_radial_positions_m=(-0.0,))
    assert metadata.thermocouple_radial_positions_m is not None
    assert math.copysign(1.0, metadata.thermocouple_radial_positions_m[0]) == 1.0


@pytest.mark.parametrize("count", [np.int64(1), np.uint8(3)])
def test_numpy_integer_thermocouple_counts_are_accepted(count: np.integer) -> None:
    metadata = CurveMetadata(thermocouple_count=count)  # type: ignore[arg-type]
    assert metadata.thermocouple_count == int(count)
    assert type(metadata.thermocouple_count) is int


@pytest.mark.parametrize("count", [0, -1, True, np.True_, 2.0, "2"])
def test_invalid_thermocouple_counts_are_rejected(count: object) -> None:
    with pytest.raises(ValueError, match="thermocouple_count"):
        CurveMetadata(thermocouple_count=count)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("count", "positions", "message"),
    [
        (None, (0.0,), "requires thermocouple_count"),
        (2, (0.0,), "has 1 value but thermocouple_count is 2"),
        (1, (0.0, 0.01), "has 2 values but thermocouple_count is 1"),
        (1, (), "has 0 values but thermocouple_count is 1"),
        (1, (-0.001,), r"thermocouple_radial_positions_m\[0\] must be finite and >= 0"),
        (2, (0.0, float("nan")), r"thermocouple_radial_positions_m\[1\] must be finite"),
        (1, (float("inf"),), r"thermocouple_radial_positions_m\[0\] must be finite"),
        (1, (True,), r"thermocouple_radial_positions_m\[0\] must be a real number"),
        (1, ("0.01",), r"thermocouple_radial_positions_m\[0\] must be a real number"),
        (1, (10**400,), r"thermocouple_radial_positions_m\[0\] must be finite"),
        (1, "0", "must be a sequence of numbers"),
        (1, b"0", "must be a sequence of numbers"),
        # The bytes of a buffer are ints, but they are not positions.
        (1, bytearray(b"0"), "must be a sequence of numbers"),
        (1, memoryview(b"0"), "must be a sequence of numbers"),
        (1, 0.01, "must be a sequence of numbers"),
        # The order of the positions matters, so unordered and one-shot containers are refused.
        (2, {0.01, 0.0}, "must be a sequence of numbers"),
        (1, {0.01: "x"}, "must be a sequence of numbers"),
        (1, iter((0.01,)), "must be a sequence of numbers"),
        (1, np.array(0.01), "must be a sequence of numbers"),
        (1, np.array([[0.01]]), "must be a sequence of numbers"),
    ],
)
def test_invalid_radial_positions_are_rejected(
    count: int | None, positions: object, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        CurveMetadata(
            thermocouple_count=count,
            thermocouple_radial_positions_m=positions,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    "interval",
    [
        0.0,
        -0.1,
        float("nan"),
        float("inf"),
        pytest.param(10**400, id="int-too-large-for-float"),
        True,
        np.True_,
        "0.1",
        (0.1,),
    ],
)
def test_invalid_sampling_intervals_are_rejected(interval: object) -> None:
    with pytest.raises(ValueError, match="sampling_interval_s"):
        CurveMetadata(sampling_interval_s=interval)  # type: ignore[arg-type]


def test_thermocouple_and_sampling_fields_survive_a_file_read(tmp_path: Path) -> None:
    path = tmp_path / "synthetic_curve.csv"
    path.write_text(SEMICOLON_DEGC, encoding="utf-8")
    metadata = CurveMetadata(
        thermocouple_count=2,
        thermocouple_radial_positions_m=(0.0, 0.01),
        sampling_interval_s=0.5,
    )
    curve = read_cooling_curve_csv(
        path,
        separator=";",
        decimal_mark=",",
        temperature_unit="degC",
        time_column=0,
        temperature_column=1,
        metadata=metadata,
    )
    assert curve.metadata.thermocouple_count == 2
    assert curve.metadata.thermocouple_radial_positions_m == (0.0, 0.01)
    assert curve.metadata.sampling_interval_s == 0.5
    assert curve.metadata.source_file == "synthetic_curve.csv"


def test_a_stray_quote_does_not_drop_rows() -> None:
    # Issue #2198: the unclosed quote took in the rest of the file, and 4 of 100 rows were left.
    notes = {3: '"start'}
    rows = [f"{i};{700 - i};{notes.get(i, '')}" for i in range(100)]
    with pytest.raises(CsvFormatError, match=r"^line 5: .*multi-line cells are refused"):
        parse_k("\n".join(["t;T;note", *rows, ""]))


@pytest.mark.parametrize("line_end", ["\n", "\r\n", "\r"])
@pytest.mark.parametrize("closing", ['end"', '"', '"end"', 'a " b'])
def test_two_stray_quotes_do_not_drop_the_rows_between_them(line_end: str, closing: str) -> None:
    # Issue #2198: an opening quote and a cell that ends with a quote are valid CSV. The blank
    # lines count, so the message names the line of the opening quote.
    notes = {7: '"start', 20: closing}
    rows = [f"{i};{700 - i};{notes.get(i, '')}" for i in range(40)]
    text = line_end.join(["", "t;T;note", "", *rows, ""])
    with pytest.raises(CsvFormatError, match=r"^line 11: .*multi-line cells are refused"):
        parse_k(text)


def test_a_quoted_cell_of_blank_lines_is_refused() -> None:
    with pytest.raises(CsvFormatError, match=r"^line 3: the row runs on to line 5"):
        parse_k('t;T\n0;700\n"\n\n"\n1;699\n2;698\n')


@pytest.mark.parametrize("note", ['"note', '"note\n[-]"'])
def test_a_header_row_over_several_lines_is_refused(note: str) -> None:
    # Issue #2198: a stray quote in the header takes in data rows as well.
    with pytest.raises(CsvFormatError, match=r"^line 1: .*multi-line cells are refused"):
        parse_k(f't;T;{note}\n0;700;"\n1;699;\n2;698;\n')


@pytest.mark.parametrize("last_rows", ['1;699;"a"b\n2;698;\n', '1;699;"a\n', '1;699;"a'])
def test_a_bad_quote_that_stays_in_its_line_is_refused(last_rows: str) -> None:
    with pytest.raises(CsvFormatError, match=r"^line 3: "):
        parse_k(f"t;T;note\n0;700;\n{last_rows}")


@pytest.mark.parametrize("line_end", ["\n", "\r\n", "\r"])
def test_quotes_inside_one_line_are_read(line_end: str) -> None:
    rows = ['"t";"T [K]";"a;b"', '"0";"700";"x;y"', "", '1;699;5" cup', '2;698;"a ""b"" c"']
    curve = parse_k(line_end.join(rows), temperature_column="T [K]")
    np.testing.assert_array_equal(curve.time_s, [0.0, 1.0, 2.0])
    np.testing.assert_array_equal(curve.temperature_k, [700.0, 699.0, 698.0])


@pytest.mark.parametrize(
    ("header", "temperature_unit", "says"),
    [
        ("Temp [\u00baC]", "K", "degC"),
        ("Temp \u00baC", "K", "degC"),
        ("Temp [\u2103]", "K", "degC"),
        ("\u2103", "K", "degC"),
        ("Temp [\u00baF]", "degC", "degF"),
        ("Temp [\u2109]", "degC", "degF"),
        ("Temp [\u00baK]", "degC", "K"),
    ],
)
def test_look_alike_degree_signs_are_checked(header: str, temperature_unit: str, says: str) -> None:
    # Issue #2199: only U+00B0 was known, so these headers passed the unit check. The message
    # shows the header as it is in the file.
    message = f"line 1: the temperature header {header!r} says {says}"
    with pytest.raises(CsvFormatError, match=re.escape(message)):
        parse_k(f"t;{header}\n0;700\n1;699\n", temperature_unit=temperature_unit)


@pytest.mark.parametrize("header", ["1\u00ba canal", "N\u00ba Canal 2", "1\u00ba canal [K]"])
def test_an_ordinal_mark_before_a_word_is_not_a_degree_sign(header: str) -> None:
    assert parse_k(f"t;{header}\n0;700\n1;699\n").temperature_k[0] == 700.0


@pytest.mark.parametrize(
    "header",
    [
        "T\u00baC",
        "T_\u00b0C_1",
        "T\u00b0C1",
        "T [\u00b0 centigrade]",
        "T1 \u00b0Cavg",
        "T\u00b0Cmax",
        "T1\u00b0Cmax",
        "T_\u00b0Cavg",
        "T\u2103max",
        "T1\u2103mean",
        "T\u00baCmax",
        "T1\u00baCmax",
        "T\u00ba Cmax",
        "1\u00ba C",
        "1\u00b0 canal",
    ],
)
def test_a_degree_sign_next_to_other_text_is_still_degc(header: str) -> None:
    with pytest.raises(CsvFormatError, match="says degC, but temperature_unit is 'K'"):
        parse_k(f"t;{header}\n0;700\n1;699\n")


@pytest.mark.parametrize("header", ["Temp [\u00baC]", "Temp [\u2103]", "\u00baC", "\u2103"])
def test_a_column_name_matches_the_original_degree_sign(header: str) -> None:
    text = f"t;{header}\n0;700\n1;699\n"
    curve = parse_k(text, temperature_unit="degC", temperature_column=header)
    assert curve.temperature_k[0] == degc_to_k(700.0)
    normalized = header.replace("\u00ba", "\u00b0").replace("\u2103", "\u00b0C")
    with pytest.raises(CsvFormatError, match="is not in the header"):
        parse_k(text, temperature_unit="degC", temperature_column=normalized)


@pytest.mark.parametrize(("temperature_unit", "cell"), [("K", "-1"), ("degC", "-274")])
def test_a_temperature_below_absolute_zero_names_the_line(temperature_unit: str, cell: str) -> None:
    # Issue #2200. The blank line counts.
    with pytest.raises(CsvFormatError, match=r"^line 4: temperature .* below absolute zero"):
        parse_k(f"t;T\n0;700\n\n1;{cell}\n2;-300\n", temperature_unit=temperature_unit)
