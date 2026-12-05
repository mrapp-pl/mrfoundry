"""Tests for mrfoundry.analysis.thermal_analysis.

Every curve here is synthetic, built from analytic functions in the test. None of it is a real
measurement.
"""

import hashlib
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
    return -2.0 + 0.02 * time_s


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
        COMMA_K, separator=",", temperature_unit="K", time_column=0, temperature_column=1
    )
    np.testing.assert_allclose(curve.temperature_k, [1723.65, 1722.15, 1720.65])


def test_time_in_milliseconds_is_converted() -> None:
    text = "t;T\n0;1000\n250;999\n500;998\n"
    curve = parse_cooling_curve_csv(
        text,
        separator=";",
        temperature_unit="K",
        time_column="t",
        temperature_column="T",
        time_unit="ms",
    )
    np.testing.assert_allclose(curve.time_s, [0.0, 0.25, 0.5])


def test_blank_lines_and_extra_columns_are_allowed() -> None:
    text = "time;temp;note\n\n0;1000;a\n1;999;b\n\n2;998;c\n"
    curve = parse_cooling_curve_csv(
        text, separator=";", temperature_unit="K", time_column="time", temperature_column="temp"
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
        ("time;temp\n0;1,5.0\n1;999\n", {}, "mixes"),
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
        "temperature_unit": "K",
        "time_column": "time",
        "temperature_column": "temp",
        **kwargs,
    }
    with pytest.raises(CsvFormatError, match=message):
        parse_cooling_curve_csv(text, **arguments)  # type: ignore[arg-type]


def test_decimal_comma_is_not_accepted_with_the_comma_separator() -> None:
    text = 'time,temp\n0,"1000,5"\n1,"999,5"\n'
    with pytest.raises(CsvFormatError, match="is not a number"):
        parse_cooling_curve_csv(
            text, separator=",", temperature_unit="K", time_column="time", temperature_column="temp"
        )


def test_file_metadata_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "synthetic_curve.csv"
    path.write_text(SEMICOLON_DEGC, encoding="utf-8")
    metadata = CurveMetadata(sample_id="synthetic-1", cup_type="fictitious cup", notes="test")
    curve = read_cooling_curve_csv(
        path,
        separator=";",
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
            path, separator=";", temperature_unit="degC", time_column=0, temperature_column=1
        )
    curve = read_cooling_curve_csv(
        path,
        separator=";",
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
            temperature_unit="K",
            time_column=0,
            temperature_column=1,
        )
