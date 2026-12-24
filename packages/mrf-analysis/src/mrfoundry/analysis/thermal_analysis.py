"""Thermal analysis (ATD) cooling curves: data model, CSV import and the first derivative.

This is the skeleton from ADR 0010, section 6. It reads a cooling curve recorded in
a thermal analysis cup, converts it to SI (time in s, temperature in K; rule 1 in AGENTS.md) and
computes the cooling rate dT/dt.

Implemented:

- :class:`CoolingCurve`: equal-length arrays ``time_s`` and ``temperature_k``, finite, time
  strictly increasing, with :class:`CurveMetadata` about the sample, cup and instrument.
- :func:`read_cooling_curve_csv` / :func:`parse_cooling_curve_csv`: a CSV with a header row. The
  separator, the decimal mark and the time and temperature units are explicit arguments and are
  never guessed; a decimal comma is accepted only with the ``;`` separator. A unit written in
  the time or temperature header (``[ms]``, ``t/ms``, ``time_ms``, ``T_K``, ``temp C``, ...)
  that contradicts the argument is an error, as are a missing header row, a data row whose
  cell count differs from the header's and a row that spans more than one line. An optional
  plausible temperature range is the caller's choice; there is no default bound until one has a
  source.
- :meth:`CoolingCurve.cooling_rate`: dT/dt by central differences on the (possibly non-uniform)
  time grid, one-sided at the ends, optionally after a centered moving average with an explicit
  odd window. The default is no smoothing, and the window used is recorded in the result,
  because smoothing distorts narrow peaks and shifts extrema.

Not implemented, TODO(source) (ADR 0010, section 6): detection of characteristic points
(liquidus arrest, eutectic undercooling and recalescence, solidus, dendrite coherency) from the
derivatives; validity checks of a measurement; Newtonian and Fourier zero curves; the solid
fraction and latent heat with an uncertainty interval; carbon equivalent, C and Si regressions.
Each needs a sourced method and, for the regressions, cup-specific coefficients.
"""

import csv
import hashlib
import io
import math
import numbers
import operator
import re
from collections.abc import Buffer, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final, Literal, SupportsIndex, cast

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.units import degc_to_k

__all__ = [
    "CoolingCurve",
    "CoolingRate",
    "CsvFormatError",
    "CurveMetadata",
    "moving_average",
    "parse_cooling_curve_csv",
    "read_cooling_curve_csv",
]

TemperatureUnit = Literal["degC", "K"]
TimeUnit = Literal["s", "ms"]
Separator = Literal[";", ","]
DecimalMark = Literal[".", ","]

_TIME_FACTORS_S: Final[dict[str, float]] = {"s": 1.0, "ms": 1e-3}
"""Unit conversion factors to seconds (definitions of the units, not physical constants)."""

_MIN_POINTS: Final = 2
"""Fewest points a curve may have: a derivative needs two. Not a physical constant."""

_TEMPERATURE_HEADER_HINTS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("degC", re.compile(r"°\s*C|deg\s*C|\[\s*C\s*\]|\(\s*C\s*\)|\bcelsius\b", re.IGNORECASE)),
    # Only a bracketed, slashed or spelled-out K counts here: a bare K is too often the
    # thermocouple type ("TC type K", "K-type") in a header that is in degC. A K written as
    # the last word of the header ("T_K", "temp K") is handled by the suffix table below.
    (
        "K",
        re.compile(r"\[\s*K\s*\]|\(\s*K\s*\)|/\s*K\b|°\s*K\b|\bkelvins?\b", re.IGNORECASE),
    ),
    (
        "degF",
        re.compile(
            r"°\s*F\b|deg\s*F\b|\[\s*°?\s*F\s*\]|\(\s*°?\s*F\s*\)|/\s*°?\s*F\b|\bfahrenheit\b",
            re.IGNORECASE,
        ),
    ),
)
"""Unit hints recognized anywhere in the temperature header (``°C``, ``[K]``, ``T/K``,
``kelvin``, ...). ``degF`` is recognized so that a header in degF is an error rather than being
read as degC or K; it is not an accepted unit."""

_DEGREE_SIGNS: Final = str.maketrans({"\u00ba": "°", "\u2103": "°C", "\u2109": "°F"})
"""Characters that look like or contain a degree sign: the ordinal indicator and the single
characters for degree Celsius and degree Fahrenheit. Replaced only for the unit check of a
header; a column name must match the header as it is in the file."""

_ORDINAL_MARK: Final = re.compile(r"(?<=[\dN])\u00ba(?=\s+C[^\W\d_])", re.IGNORECASE)
"""An ordinal indicator used as one, not as a degree sign: right after a digit or an N and
separated by a space from a word that starts with C (``1º canal``, ``Nº canal``)."""

_TIME_HEADER_HINTS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "ms",
        re.compile(
            r"\[\s*ms\s*\]|\(\s*ms\s*\)|/\s*ms\b|\bmsecs?\b|\bmilliseconds?\b", re.IGNORECASE
        ),
    ),
    (
        "s",
        re.compile(r"\[\s*s\s*\]|\(\s*s\s*\)|/\s*s\b|\bsecs?\b|\bseconds?\b", re.IGNORECASE),
    ),
    (
        "min",
        re.compile(r"\[\s*min\s*\]|\(\s*min\s*\)|/\s*min\b|\bminutes?\b", re.IGNORECASE),
    ),
    ("h", re.compile(r"\[\s*h\s*\]|\(\s*h\s*\)|/\s*h\b|\bhours?\b", re.IGNORECASE)),
)
"""Unit hints recognized anywhere in the time header. ``min`` and ``h`` are recognized so that a
header in those units is an error rather than being read as seconds; they are not accepted
units."""

_HEADER_WORD: Final = re.compile(r"°?[^\W_]+")
"""A word of a header: letters and digits, split at spaces, underscores and punctuation."""

_TEMPERATURE_HEADER_SUFFIXES: Final[dict[str, str]] = {
    **dict.fromkeys(("c", "degc", "°c", "celsius"), "degC"),
    **dict.fromkeys(("k", "degk", "°k", "kelvin", "kelvins"), "K"),
    **dict.fromkeys(("f", "degf", "°f", "fahrenheit"), "degF"),
}
"""Units recognized as the last word of a temperature header of two or more words, in any
letter case: ``T_K``, ``temperature_k``, ``temp C``, ``T_degC``."""

_TIME_HEADER_SUFFIXES: Final[dict[str, str]] = {
    **dict.fromkeys(("s", "sec", "secs", "second", "seconds"), "s"),
    **dict.fromkeys(("ms", "msec", "msecs", "millisecond", "milliseconds"), "ms"),
    **dict.fromkeys(("us", "µs", "μs", "usec", "microsecond", "microseconds"), "µs"),
    **dict.fromkeys(("min", "mins", "minute", "minutes"), "min"),
    **dict.fromkeys(("h", "hr", "hrs", "hour", "hours"), "h"),
}
"""Units recognized as the last word of a time header of two or more words, in any letter
case: ``time_s``, ``t_ms``, ``Time ms``, ``time_min``."""

_THERMOCOUPLE_WORDS: Final = frozenset({"type", "tc", "thermocouple"})
"""A last header word after one of these is the thermocouple type ("TC type K", "T_TC_K"),
not a unit."""

_NUMBER: Final = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)
"""A decimal number in ASCII digits with an optional exponent. Stricter than ``float()``,
which also accepts digit-group underscores (``1_0``), non-ASCII digits and nan and inf."""

_NON_FINITE: Final = re.compile(r"[+-]?(?:nan|inf(?:inity)?)", re.IGNORECASE)

_ISO_8601: Final = re.compile(
    r"\d{4}-\d{2}-\d{2}"
    r"(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?",
    re.ASCII,
)
"""ISO 8601 calendar date in the extended format, optionally with a time and a UTC offset."""


class CsvFormatError(ValueError):
    """A cooling-curve CSV cannot be read; the message names the line where possible."""


@dataclass(frozen=True)
class CurveMetadata:
    """What is known about a recorded cooling curve. Every field is optional.

    The text fields are free text except ``recorded_at``, which is an ISO 8601 calendar date in
    the extended format (``2026-03-14``), optionally with a time and a UTC offset
    (``2026-03-14T09:30:00+01:00``). ``source_file`` and ``source_sha256`` are filled by
    :func:`read_cooling_curve_csv`.

    The numeric fields (ADR 0010, section 6) are stored as given; nothing is computed from them
    yet:

    - ``thermocouple_count``: the number of thermocouples in the cup, an integer of at least 1.
    - ``thermocouple_radial_positions_m``: the radial position of each thermocouple, in m, one
      finite value >= 0 per thermocouple, in thermocouple order; it requires
      ``thermocouple_count``. An ordered sequence of real numbers (such as a list, a tuple or a
      1-D NumPy array) is accepted and stored as a tuple of ``float``; sets, mappings and
      iterators are refused.
    - ``sampling_interval_s``: the instrument's sampling interval, in s, finite and > 0.

    Raises:
        ValueError: on construction, if ``recorded_at`` is not such a date or date and time, or
            if a numeric field breaks the rules above.
    """

    sample_id: str | None = None
    alloy: str | None = None
    cup_type: str | None = None
    cup_manufacturer: str | None = None
    thermocouple_type: str | None = None
    instrument: str | None = None
    software_version: str | None = None
    recorded_at: str | None = None
    composition_reference: str | None = None
    source_file: str | None = None
    source_sha256: str | None = None
    notes: str | None = None
    thermocouple_count: int | None = None
    thermocouple_radial_positions_m: tuple[float, ...] | None = None
    sampling_interval_s: float | None = None

    def __post_init__(self) -> None:
        if self.recorded_at is not None:
            _check_iso_8601(self.recorded_at)
        count = self.thermocouple_count
        if count is not None:
            count = _thermocouple_count(count)
            object.__setattr__(self, "thermocouple_count", count)
        if self.thermocouple_radial_positions_m is not None:
            positions = _radial_positions_m(self.thermocouple_radial_positions_m, count)
            object.__setattr__(self, "thermocouple_radial_positions_m", positions)
        if self.sampling_interval_s is not None:
            interval = _real_number(self.sampling_interval_s, "sampling_interval_s")
            if not (math.isfinite(interval) and interval > 0.0):
                raise ValueError(f"sampling_interval_s must be finite and > 0, got {interval}")
            object.__setattr__(self, "sampling_interval_s", interval)


def _is_bool(value: object) -> bool:
    return isinstance(value, (bool, np.bool_))


def _thermocouple_count(count: object) -> int:
    """The thermocouple count as an ``int``; any integer type except ``bool`` is accepted."""
    message = f"thermocouple_count must be an integer of at least 1, got {count!r}"
    if _is_bool(count):
        raise ValueError(message)
    try:
        value = operator.index(count)  # type: ignore[arg-type]
    except TypeError:
        raise ValueError(message) from None
    if value < 1:
        raise ValueError(message)
    return value


def _real_number(value: object, name: str) -> float:
    """``value`` as a ``float``; any real number type except ``bool`` is accepted."""
    if _is_bool(value) or not isinstance(value, numbers.Real):
        raise ValueError(f"{name} must be a real number, got {value!r}")
    try:
        return float(value)
    except OverflowError:
        raise ValueError(f"{name} must be finite, got a value too large for a float") from None


def _radial_positions_m(positions: object, count: int | None) -> tuple[float, ...]:
    """The positions as a tuple of ``float``, in the given order (one per thermocouple).

    Only ordered containers are accepted: a ``Sequence`` other than ``str`` or a byte buffer
    (``bytes``, ``bytearray``, ``memoryview``, whose items are its bytes), or a 1-D NumPy
    array. Sets, mappings and iterators are refused, so the order cannot change silently.
    """
    name = "thermocouple_radial_positions_m"
    is_1d_array = isinstance(positions, np.ndarray) and positions.ndim == 1
    is_sequence = isinstance(positions, Sequence) and not isinstance(
        positions, (str, bytes, bytearray, memoryview)
    )
    if not (is_1d_array or is_sequence):
        raise ValueError(f"{name} must be a sequence of numbers, got {positions!r}")
    items = cast("np.ndarray | Sequence[object]", positions)
    values = tuple(_real_number(value, f"{name}[{i}]") for i, value in enumerate(items))
    if count is None:
        raise ValueError(f"{name} requires thermocouple_count")
    if len(values) != count:
        plural = "value" if len(values) == 1 else "values"
        raise ValueError(f"{name} has {len(values)} {plural} but thermocouple_count is {count}")
    for i, value in enumerate(values):
        if not (math.isfinite(value) and value >= 0.0):
            raise ValueError(f"{name}[{i}] must be finite and >= 0, got {value}")
    # Adding 0.0 turns -0.0 into 0.0, so the stored tuple never shows a negative zero.
    return tuple(value + 0.0 for value in values)


def _check_iso_8601(text: str) -> None:
    message = f"recorded_at {text!r} is not an ISO 8601 date such as '2026-03-14'"
    if _ISO_8601.fullmatch(text) is None:
        raise ValueError(message)
    try:
        datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(message) from None


_REAL_KINDS = frozenset("iuf")
"""NumPy dtype kinds of real numbers: signed and unsigned integers and floats."""


def _real_array(values: object, name: str) -> NDArray[np.float64]:
    """``values`` as a float64 array; only integer and floating-point values are accepted.

    A bool, complex, string, bytes, object, timedelta or datetime array is refused before the
    conversion, which would read bools as 1.0 and 0.0, parse strings, drop imaginary parts and
    take raw time ticks for seconds (#1610). A sequence that mixes bools with numbers converts
    to a number array, so its items are checked too (:func:`_bool_position`).
    """
    array = np.asarray(values)
    if array.dtype.kind not in _REAL_KINDS:
        raise ValueError(f"{name} must hold real numbers, got an array of dtype {array.dtype}")
    position = _bool_position(values)
    if position is not None:
        where = ", ".join(str(i) for i in position)
        raise ValueError(f"{name} must hold real numbers, got a boolean value at [{where}]")
    return np.asarray(array, dtype=np.float64)


def _bool_position(values: object) -> tuple[int, ...] | None:
    """The position of a boolean item in a nested sequence, or ``None`` if there is none.

    NumPy converts a sequence item by item, so a bool, a 0-d bool array or a bool array
    inside a list of numbers becomes 1 or 0 of a number array. Arrays and other buffers carry
    their own dtype, which :func:`_real_array` checks, so only sequences are walked. A level
    that holds number scalars only is passed over by their types, without a loop in Python.
    """
    if isinstance(values, str | Buffer) or not isinstance(values, Sequence):
        return None
    if all(_is_number_type(kind) for kind in set(map(type, values))):
        return None
    for index, item in enumerate(values):
        dtype = getattr(item, "dtype", None)
        if _is_bool(item) or (isinstance(dtype, np.dtype) and dtype.kind == "b"):
            return (index,)
        inner = _bool_position(item)
        if inner is not None:
            return (index, *inner)
    return None


def _is_number_type(kind: type) -> bool:
    """Whether ``kind`` is a scalar number type other than a boolean one."""
    return issubclass(kind, numbers.Number) and not issubclass(kind, bool | np.bool_)


def _read_only(values: NDArray[np.float64]) -> NDArray[np.float64]:
    copy = np.array(values, dtype=np.float64, copy=True)
    copy.flags.writeable = False
    return copy


@dataclass(frozen=True)
class CoolingRate:
    """dT/dt of a cooling curve on the curve's own time points.

    Attributes:
        time_s: the time points, in s.
        rate_k_per_s: dT/dt at each point, in K/s (negative while the sample cools).
        smoothing_window: the moving-average window in points applied to the temperature before
            differentiation, or ``None`` when the raw curve was differentiated.
    """

    time_s: NDArray[np.float64]
    rate_k_per_s: NDArray[np.float64]
    smoothing_window: int | None


@dataclass(frozen=True)
class CoolingCurve:
    """A cooling curve in SI units: time in s, temperature in K.

    Raises:
        ValueError: on construction, if the arrays hold anything but integers and floats
            (bools, complex numbers, strings, objects), are not one-dimensional, differ in
            length, have fewer than two points, contain non-finite values or temperatures
            below 0 K, or if the time is not strictly increasing.
    """

    time_s: NDArray[np.float64]
    temperature_k: NDArray[np.float64]
    metadata: CurveMetadata = field(default_factory=CurveMetadata)

    def __post_init__(self) -> None:
        time_s = _real_array(self.time_s, "time_s")
        temperature_k = _real_array(self.temperature_k, "temperature_k")
        if time_s.ndim != 1 or temperature_k.ndim != 1:
            raise ValueError("time_s and temperature_k must be one-dimensional")
        if time_s.shape != temperature_k.shape:
            raise ValueError(
                f"time_s has {time_s.size} points but temperature_k has {temperature_k.size}"
            )
        if time_s.size < _MIN_POINTS:
            raise ValueError(f"a cooling curve needs at least {_MIN_POINTS} points")
        for name, values in (("time_s", time_s), ("temperature_k", temperature_k)):
            bad = np.flatnonzero(~np.isfinite(values))
            if bad.size:
                raise ValueError(f"{name}[{bad[0]}] is not a finite number")
        below_zero = np.flatnonzero(temperature_k < 0.0)
        if below_zero.size:
            raise ValueError(f"temperature_k[{below_zero[0]}] is below absolute zero")
        steps = np.diff(time_s)
        not_increasing = np.flatnonzero(steps <= 0.0)
        if not_increasing.size:
            index = int(not_increasing[0]) + 1
            raise ValueError(
                f"time_s must be strictly increasing: point {index} ({time_s[index]} s) does not "
                f"follow point {index - 1} ({time_s[index - 1]} s)"
            )
        object.__setattr__(self, "time_s", _read_only(time_s))
        object.__setattr__(self, "temperature_k", _read_only(temperature_k))

    @property
    def point_count(self) -> int:
        """Number of recorded points."""
        return int(self.time_s.size)

    def cooling_rate(self, *, smoothing_window: SupportsIndex | None = None) -> CoolingRate:
        """Return dT/dt, optionally after a centered moving average of the temperature.

        The derivative is the second-order central difference for non-uniform spacing inside
        the curve and a first-order one-sided difference at both ends (``numpy.gradient``
        with ``edge_order=1``). Time steps below about ``1e-154`` s can make its coefficient
        products underflow into subnormals. The rate then stays finite but loses precision with
        no warning, and the error depends on the grid: for ``t = [0, h, 2h, 3.5h]`` s it is
        about ``1e-5`` relative at ``h = 1e-160``, and at ``h = 1e-161`` an interior rate has
        the wrong sign; only below about ``1.5e-162`` s does the rate overflow and raise. This
        is accepted because such steps do not occur in thermal analysis data.

        Args:
            smoothing_window: odd number of points of the centered moving average applied to
                the temperature first (a numerical parameter, not a physical constant), or
                ``None`` for no smoothing. The window counts points, so on a non-uniform grid
                it spans different time intervals. Any integer type is accepted (e.g. a NumPy
                integer) except ``bool``; the result records it as an ``int``.

        Raises:
            ValueError: if the window is not an odd integer of at least 3 and at most the
                number of points, or if a rate is not finite (a time step so small, or
                temperatures so large, that the difference quotient overflows).
        """
        window = None if smoothing_window is None else _window_points(smoothing_window)
        temperature = self.temperature_k
        # An overflow gives inf or NaN; it is reported below as an error, not as a warning.
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            if window is not None:
                temperature = _moving_average(temperature, window)
            rate = np.gradient(temperature, self.time_s, edge_order=1)
        not_finite = np.flatnonzero(~np.isfinite(rate))
        if not_finite.size:
            index = int(not_finite[0])
            raise ValueError(
                f"the cooling rate at point {index} ({self.time_s[index]} s) is not finite: the "
                "time steps are too small or the temperatures too large for floating point"
            )
        return CoolingRate(
            time_s=self.time_s,
            rate_k_per_s=_read_only(rate),
            smoothing_window=window,
        )


def _window_points(window: SupportsIndex) -> int:
    """The smoothing window as an ``int``; any integer type except ``bool`` is accepted."""
    message = "the smoothing window must be an integer number of points"
    if isinstance(window, bool):
        raise ValueError(message)
    try:
        return operator.index(window)
    except TypeError:
        raise ValueError(message) from None


def moving_average(values: NDArray[np.float64], window: SupportsIndex) -> NDArray[np.float64]:
    """Centered moving average over ``window`` points (odd).

    Near the ends the window shrinks symmetrically, so every average stays centered on its
    point and the first and last values are kept as they are. Each average is computed from
    the values inside its window only, so a value outside it cannot change the result.

    ``window`` may be any integer type (e.g. a NumPy integer) except ``bool``.

    Raises:
        ValueError: if ``values`` holds anything but integers and floats (bools, complex
            numbers, strings, objects) or is not one-dimensional, if ``window`` is not an odd
            integer of at least 3 and at most ``len(values)``, if a value is not finite, or if
            an average is not finite (values so large that the sum of a window overflows).
    """
    data = _real_array(values, "values")
    # An overflow gives inf or NaN; it is reported below as an error, not as a warning.
    with np.errstate(over="ignore", invalid="ignore"):
        result = _moving_average(data, window)
    bad = np.flatnonzero(~np.isfinite(data))
    if bad.size:
        raise ValueError(f"values[{int(bad[0])}] is not a finite number")
    not_finite = np.flatnonzero(~np.isfinite(result))
    if not_finite.size:
        raise ValueError(
            f"the moving average at point {int(not_finite[0])} is not finite: the sum of the "
            "values in its window overflows floating point"
        )
    return result


def _moving_average(values: NDArray[np.float64], window: SupportsIndex) -> NDArray[np.float64]:
    """``moving_average`` without the check for non-finite values and averages."""
    data = np.asarray(values, dtype=np.float64)
    if data.ndim != 1:
        raise ValueError("values must be one-dimensional")
    window = _window_points(window)
    if window < 3 or window % 2 == 0:
        raise ValueError(f"the smoothing window must be an odd number of at least 3, not {window}")
    if window > data.size:
        raise ValueError(f"the smoothing window ({window}) is longer than the curve ({data.size})")
    half = window // 2
    count = data.size
    # Each window is summed on its own, never as the difference of two running sums: such a
    # difference lets a huge value outside the window cancel the small ones inside it (#989).
    sums = np.empty(count, dtype=np.float64)
    # Points with a full window. The curve is cut into blocks of ``window`` points, and each
    # block gets its partial sums from the left and from the right. A full window either is
    # one block or reaches from inside one block into the next, so its sum is the sum from its
    # start to the end of the first block plus the sum from the start of the next block to its
    # end. Both hold only values inside the window, and the cost does not grow with the window.
    blocks = -(-count // window)
    padded = np.zeros(blocks * window, dtype=np.float64)
    padded[:count] = data
    grid = padded.reshape(blocks, window)
    from_left = np.cumsum(grid, axis=1).ravel()
    from_right = np.cumsum(grid[:, ::-1], axis=1)[:, ::-1].ravel()
    start = np.arange(count - 2 * half)
    interior = from_right[start]
    split = start % window != 0
    interior[split] += from_left[start[split] + window - 1]
    sums[half : count - half] = interior
    # Near the ends the window shrinks symmetrically, so it always starts at the first point
    # (or ends at the last one): its sum is a partial sum of that end, of an odd length.
    edge = 2 * half - 1
    sums[:half] = np.cumsum(data[:edge])[::2]
    sums[count - half :] = np.cumsum(data[::-1][:edge])[::2][::-1]
    index = np.arange(count)
    reach = np.minimum(np.minimum(index, count - 1 - index), half)
    result: NDArray[np.float64] = sums / (2 * reach + 1)
    return result


def _column_index(header: Sequence[str], column: str | int, role: str) -> int:
    """The zero-based index of a column given by its index or its header name.

    Any integer type except ``bool`` is an index (e.g. a NumPy integer, #1610); anything else
    is looked up as a name.
    """
    index = _integer_or_none(column)
    if index is not None:
        if not 0 <= index < len(header):
            raise CsvFormatError(f"{role} column {index} does not exist (header has {len(header)})")
        return index
    names = [name.strip() for name in header]
    if column not in names:
        raise CsvFormatError(f"{role} column {column!r} is not in the header {names}")
    if names.count(column) > 1:
        raise CsvFormatError(f"{role} column {column!r} appears more than once in the header")
    return names.index(column)


def _integer_or_none(value: object) -> int | None:
    if _is_bool(value):
        return None
    try:
        return operator.index(value)  # type: ignore[arg-type]
    except TypeError:
        return None


def _header_unit(
    name: str, hints: tuple[tuple[str, re.Pattern[str]], ...], suffixes: dict[str, str]
) -> str | None:
    name = _ORDINAL_MARK.sub("", name).translate(_DEGREE_SIGNS)
    found = {unit for unit, pattern in hints if pattern.search(name)}
    words = [word.casefold() for word in _HEADER_WORD.findall(name)]
    if len(words) >= 2 and words[-1] in suffixes and words[-2] not in _THERMOCOUPLE_WORDS:
        found.add(suffixes[words[-1]])
    return found.pop() if len(found) == 1 else None


def _parse_number(text: str, *, decimal_mark: DecimalMark, line: int, column: str) -> float:
    cell = text.strip()
    other = "." if decimal_mark == "," else ","
    if other in cell:
        raise CsvFormatError(
            f"line {line}: {column} {cell!r} contains {other!r}, but decimal_mark is "
            f"{decimal_mark!r} (digit-group separators are not accepted)"
        )
    cell = cell.replace(",", ".")
    if _NON_FINITE.fullmatch(cell):
        raise CsvFormatError(f"line {line}: {column} {text.strip()!r} is not a finite number")
    if _NUMBER.fullmatch(cell) is None:
        raise CsvFormatError(f"line {line}: {column} {text.strip()!r} is not a number")
    value = float(cell)
    if not math.isfinite(value):
        raise CsvFormatError(f"line {line}: {column} {text.strip()!r} is not a finite number")
    return value


def _check_header(
    header: Sequence[str],
    *,
    line: int,
    time_index: int,
    temperature_index: int,
    time_unit: TimeUnit,
    temperature_unit: TemperatureUnit,
) -> None:
    for index in (time_index, temperature_index):
        cell = header[index].strip().replace(",", ".")
        if _NUMBER.fullmatch(cell):
            raise CsvFormatError(
                f"line {line}: the header cell {header[index].strip()!r} is a number; the CSV "
                "must start with a header row (a first data row would otherwise be lost)"
            )
    checks = (
        ("time", header[time_index], _TIME_HEADER_HINTS, _TIME_HEADER_SUFFIXES, time_unit),
        (
            "temperature",
            header[temperature_index],
            _TEMPERATURE_HEADER_HINTS,
            _TEMPERATURE_HEADER_SUFFIXES,
            temperature_unit,
        ),
    )
    for role, name, hints, suffixes, unit in checks:
        hinted = _header_unit(name, hints, suffixes)
        if hinted is not None and hinted != unit:
            raise CsvFormatError(
                f"line {line}: the {role} header {name.strip()!r} says {hinted}, "
                f"but {role}_unit is {unit!r}"
            )


def _check_plausible_range(plausible_temperature_k: tuple[float, float] | None) -> None:
    if plausible_temperature_k is None:
        return
    low_k, high_k = plausible_temperature_k
    if math.isnan(low_k) or math.isnan(high_k) or not low_k < high_k:
        raise CsvFormatError(
            f"plausible_temperature_k must be (low, high) with low < high, "
            f"not {plausible_temperature_k!r}"
        )


def parse_cooling_curve_csv(
    text: str,
    *,
    separator: Separator,
    decimal_mark: DecimalMark,
    temperature_unit: TemperatureUnit,
    time_column: str | int,
    temperature_column: str | int,
    time_unit: TimeUnit = "s",
    metadata: CurveMetadata | None = None,
    plausible_temperature_k: tuple[float, float] | None = None,
) -> CoolingCurve:
    """Parse cooling-curve CSV text with a header row into a :class:`CoolingCurve` in SI.

    Args:
        text: the CSV content. The first non-blank row is the header; every data row must
            have exactly as many cells as the header. Line endings may be LF, CRLF or CR. A
            cell may be quoted, but multi-line cells are refused, in the header as well: a
            stray quote would otherwise take in the rows below it.
        separator: ``";"`` or ``","``.
        decimal_mark: ``"."`` or ``","``, the decimal mark of every number in the file. A
            decimal comma needs ``separator=";"``. A cell that contains the other mark is an
            error, so a digit-group separator (``1.250`` meaning 1250 in a decimal-comma file)
            is never read as a decimal point.
        temperature_unit: unit of the temperature column, ``"degC"`` or ``"K"``. Converted to K.
        time_column: header name or zero-based index of the time column.
        temperature_column: header name or zero-based index of the temperature column.
        time_unit: unit of the time column, ``"s"`` or ``"ms"``. Converted to s.
        metadata: what is known about the sample and instrument.
        plausible_temperature_k: optional closed interval ``(low, high)`` in K that every
            temperature must lie in, e.g. the range of the thermocouple and the alloy. It is
            chosen by the caller: there is no default bound, because none has a source yet.

    Raises:
        CsvFormatError: if the text has no header or data, a selected header cell is a number
            (a file without a header row), a column is missing, a data row has a different
            number of cells than the header, a cell is not a finite number, the time or
            temperature header states a unit that contradicts ``time_unit`` or
            ``temperature_unit``, a temperature is below absolute zero or outside
            ``plausible_temperature_k``, the time is not strictly increasing (a repeated
            time is an error, not dropped), a row spans more than one line (the message names
            the line where the row starts), or the CSV itself is malformed (e.g. text after a
            closing quote, or a field longer than the ``csv`` module's field size limit).

    Not detected: a file that is well formed but means something else. For example, a
    decimal-comma file with two columns read with ``separator=","`` under a header of four
    cells splits into four valid columns. Only ``plausible_temperature_k`` guards against
    such a misread; there is no default bound until one has a source.
    """
    if separator not in (";", ","):
        raise CsvFormatError(f"separator must be ';' or ',', not {separator!r}")
    if decimal_mark not in (".", ","):
        raise CsvFormatError(f"decimal_mark must be '.' or ',', not {decimal_mark!r}")
    if decimal_mark == separator:
        raise CsvFormatError("a decimal comma needs separator=';'")
    if temperature_unit not in ("degC", "K"):
        raise CsvFormatError(f"temperature_unit must be 'degC' or 'K', not {temperature_unit!r}")
    if time_unit not in _TIME_FACTORS_S:
        raise CsvFormatError(f"time_unit must be one of {sorted(_TIME_FACTORS_S)}")
    _check_plausible_range(plausible_temperature_k)
    # newline="" lets the csv module split LF, CRLF and bare CR line endings itself.
    rows = csv.reader(io.StringIO(text, newline=""), delimiter=separator, strict=True)
    header: list[str] | None = None
    header_line = 0
    times: list[float] = []
    temperatures: list[float] = []
    line_of_point: list[int] = []
    time_index = temperature_index = 0
    while True:
        line = rows.line_num + 1
        problem = ""
        try:
            row = next(rows)
        except StopIteration:
            break
        except csv.Error as error:
            row, problem = [], str(error)
        # A stray quote takes in the following lines, whether or not a later quote closes it.
        if rows.line_num > line:
            raise CsvFormatError(
                f"line {line}: the row runs on to line {rows.line_num} because of an opening "
                "quote; multi-line cells are refused"
            )
        if problem:
            raise CsvFormatError(f"line {line}: {problem}")
        if not any(cell.strip() for cell in row):
            continue
        if header is None:
            header = row
            header_line = line
            time_index = _column_index(header, time_column, "time")
            temperature_index = _column_index(header, temperature_column, "temperature")
            if time_index == temperature_index:
                raise CsvFormatError("the time and temperature columns are the same column")
            _check_header(
                header,
                line=header_line,
                time_index=time_index,
                temperature_index=temperature_index,
                time_unit=time_unit,
                temperature_unit=temperature_unit,
            )
            continue
        if len(row) != len(header):
            hint = (
                "; a decimal comma needs separator=';' and decimal_mark=','"
                if separator == "," and len(row) > len(header)
                else ""
            )
            raise CsvFormatError(
                f"line {line}: {len(row)} cell(s), but the header on line {header_line} "
                f"has {len(header)}{hint}"
            )
        times.append(
            _parse_number(row[time_index], decimal_mark=decimal_mark, line=line, column="time")
        )
        temperatures.append(
            _parse_number(
                row[temperature_index],
                decimal_mark=decimal_mark,
                line=line,
                column="temperature",
            )
        )
        line_of_point.append(line)
    if header is None:
        raise CsvFormatError("the CSV is empty")
    if len(times) < _MIN_POINTS:
        raise CsvFormatError(f"the CSV has {len(times)} data row(s), at least {_MIN_POINTS} needed")

    factor = _TIME_FACTORS_S[time_unit]
    time_s = np.array(times, dtype=np.float64) * factor
    for index in range(1, len(times)):
        if times[index] == times[index - 1]:
            raise CsvFormatError(f"line {line_of_point[index]}: time {times[index]} repeats")
        if times[index] < times[index - 1]:
            raise CsvFormatError(
                f"line {line_of_point[index]}: time {times[index]} goes back from "
                f"{times[index - 1]}; the time must be strictly increasing"
            )
    # Distinct times can still meet after the conversion to s (e.g. subnormal ms values).
    collapsed = np.flatnonzero(np.diff(time_s) <= 0.0)
    if collapsed.size:
        index = int(collapsed[0]) + 1
        raise CsvFormatError(
            f"line {line_of_point[index]}: time {times[index]} {time_unit} is {time_s[index]} s, "
            f"not later than the {time_s[index - 1]} s of line {line_of_point[index - 1]}; the "
            "times are too close to stay strictly increasing in s"
        )
    kelvins: list[float] = []
    for line, temperature in zip(line_of_point, temperatures, strict=True):
        if temperature_unit == "K" and temperature < 0.0:
            raise CsvFormatError(f"line {line}: temperature {temperature} K is below absolute zero")
        try:
            kelvins.append(degc_to_k(temperature) if temperature_unit == "degC" else temperature)
        except ValueError as error:
            raise CsvFormatError(f"line {line}: {error}") from None
    temperature_k = np.array(kelvins, dtype=np.float64)
    if plausible_temperature_k is not None:
        low_k, high_k = plausible_temperature_k
        outside = np.flatnonzero((temperature_k < low_k) | (temperature_k > high_k))
        if outside.size:
            first = int(outside[0])
            # The limits are written as given, so the usual two decimals are compared with
            # them as they are: more decimals where two would put the value in the range. A
            # NumPy float32 limit is compared in float32, where even the value itself can read
            # as inside, so the text that reads back as the value is always the last one.
            outside_k, decimals = float(temperature_k[first]), 2
            outside_text = f"{outside_k:.{decimals}f}"
            while float(outside_text) != outside_k and low_k <= float(outside_text) <= high_k:
                decimals += 1
                outside_text = f"{outside_k:.{decimals}f}"
            raise CsvFormatError(
                f"line {line_of_point[first]}: temperature {temperatures[first]} "
                f"{temperature_unit} ({outside_text} K) is outside the plausible "
                f"range {low_k} K to {high_k} K"
            )
    return CoolingCurve(time_s, temperature_k, metadata or CurveMetadata())


def read_cooling_curve_csv(
    path: Path,
    *,
    separator: Separator,
    decimal_mark: DecimalMark,
    temperature_unit: TemperatureUnit,
    time_column: str | int,
    temperature_column: str | int,
    time_unit: TimeUnit = "s",
    metadata: CurveMetadata | None = None,
    plausible_temperature_k: tuple[float, float] | None = None,
    encoding: str = "utf-8-sig",
) -> CoolingCurve:
    """Read a cooling-curve CSV file; see :func:`parse_cooling_curve_csv` for the arguments.

    The file name and the SHA-256 of its bytes are recorded in the metadata.

    Raises:
        CsvFormatError: if the file cannot be read or decoded, or its content is invalid.
    """
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise CsvFormatError(f"{path}: cannot read file: {error}") from error
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError as error:
        raise CsvFormatError(
            f"{path}: not valid {encoding} ({error.reason} at byte {error.start}); "
            "pass the file's encoding, e.g. encoding='cp1250'"
        ) from None
    base = metadata or CurveMetadata()
    recorded = CurveMetadata(
        **{
            **base.__dict__,
            "source_file": path.name,
            "source_sha256": hashlib.sha256(raw).hexdigest(),
        }
    )
    try:
        return parse_cooling_curve_csv(
            text,
            separator=separator,
            decimal_mark=decimal_mark,
            temperature_unit=temperature_unit,
            time_column=time_column,
            temperature_column=temperature_column,
            time_unit=time_unit,
            metadata=recorded,
            plausible_temperature_k=plausible_temperature_k,
        )
    except CsvFormatError as error:
        raise CsvFormatError(f"{path}: {error}") from None
