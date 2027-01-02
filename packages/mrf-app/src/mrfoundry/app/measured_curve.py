"""A measured cooling curve beside the curve of a thermocouple of the simulation.

:func:`compare` gives the temperature of the simulation at every measured time and the difference,
measured minus simulated. :func:`first_lines` and :func:`propose` prepare the choices that
:func:`~mrfoundry.analysis.thermal_analysis.read_cooling_curve_csv` needs, and
:func:`read_problem` tells what it says is wrong with a file, so that a window can say it in its
language. The dialog is :mod:`mrfoundry.app.measured_curve_dialog`.

**Time.** The clock of a measurement and the time of a simulation rarely start together. The
offset is added to the measured time and comes from the user: nothing is aligned or fitted.

**Interpolation.** The simulated temperature at a measured time is interpolated linearly between
the two recorded steps around it. Before the first and after the last step there is none, and no
difference either.

**Proposals** come from the first lines of the file and are only what a field of the dialog starts
with. Where the lines do not say it, there is no proposal. The module has no Qt.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.thermal_analysis import (
    CoolingCurve,
    CsvFormatError,
    DecimalMark,
    Separator,
    TemperatureUnit,
    TimeUnit,
    read_cooling_curve_csv,
)
from mrfoundry.app.solidification_series import ThermocoupleCurve

__all__ = [
    "CsvChoices",
    "CurveComparison",
    "MeasuredCurve",
    "Proposal",
    "ReadProblem",
    "ReadProblemKind",
    "compare",
    "first_lines",
    "header_cells",
    "propose",
    "propose_thermocouple",
    "propose_units",
    "read_curve",
    "read_problem",
]

_PREVIEW_BYTES: Final = 65_536
"""How much of a file is read for its first lines."""
_PREVIEW_LINES: Final = 12
_ROUNDING_STEPS: Final = 8
"""Two times that differ by no more than this many steps of a float are the same time."""


# -- the comparison ------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class MeasuredCurve:
    """A measured curve that the user has assigned to a thermocouple of the simulation.

    Attributes:
        file_name: name of the CSV file.
        curve: its times in s, on the clock of the measurement, and temperatures in K.
        thermocouple: index of the thermocouple in the results file.
    """

    file_name: str
    curve: CoolingCurve = field(repr=False)
    thermocouple: int


@dataclass(frozen=True, eq=False)
class CurveComparison:
    """Both temperatures at each measured time. All arrays have one value for each of them.

    Attributes:
        measured_time_s: the time on the clock of the measurement.
        time_s: the same time in the simulation: with the offset added.
        measured_k: the measured temperature.
        simulated_k: the simulated temperature, interpolated; NaN outside the simulation.
        difference_k: measured minus simulated; NaN outside the simulation.
        side: -1 before the first recorded step, 1 after the last one, else 0.
    """

    measured_time_s: NDArray[np.float64] = field(repr=False)
    time_s: NDArray[np.float64] = field(repr=False)
    measured_k: NDArray[np.float64] = field(repr=False)
    simulated_k: NDArray[np.float64] = field(repr=False)
    difference_k: NDArray[np.float64] = field(repr=False)
    side: NDArray[np.int8] = field(repr=False)

    @property
    def inside_count(self) -> int:
        """How many measured times are within the simulation."""
        return int(np.count_nonzero(self.side == 0))


def compare(
    measured: CoolingCurve, simulated: ThermocoupleCurve, offset_s: float
) -> CurveComparison:
    """Compare ``measured``, with ``offset_s`` added to its times, with ``simulated``.

    A time that lies outside the simulation only by the rounding of the addition is at its end.
    """
    time_s = measured.time_s + offset_s
    start_s, end_s = float(simulated.times_s[0]), float(simulated.times_s[-1])
    largest_s = max(
        abs(offset_s), abs(start_s), abs(end_s), float(np.abs(measured.time_s[[0, -1]]).max())
    )
    rounding_s = _ROUNDING_STEPS * float(np.spacing(largest_s))
    side = np.zeros(len(time_s), dtype=np.int8)
    side[time_s < start_s - rounding_s] = -1
    side[time_s > end_s + rounding_s] = 1
    simulated_k = np.interp(time_s, simulated.times_s, simulated.temperature_k)
    simulated_k[side != 0] = np.nan
    return CurveComparison(
        measured_time_s=measured.time_s,
        time_s=time_s,
        measured_k=measured.temperature_k,
        simulated_k=simulated_k,
        difference_k=measured.temperature_k - simulated_k,
        side=side,
    )


# -- the first lines and the proposals -----------------------------------------------------


@dataclass(frozen=True)
class CsvChoices:
    """How a file is read; the columns are zero-based indices."""

    separator: Separator
    decimal_mark: DecimalMark
    time_column: int
    time_unit: TimeUnit
    temperature_column: int
    temperature_unit: TemperatureUnit


@dataclass(frozen=True)
class Proposal:
    """What the first lines say about a file; ``None`` where they do not say it."""

    separator: Separator | None = None
    decimal_mark: DecimalMark | None = None
    time_column: int | None = None
    temperature_column: int | None = None


_NUMBER_WITH_MARK: Final = re.compile(r"[+-]?\d*([.,])\d+(?:[eE][+-]?\d+)?", re.ASCII)
_WORD: Final = re.compile(r"°?[^\W\d_]+")
_UNIT_IN_BRACKETS: Final = re.compile(r"\s*(?:\[[^\]]*\]|\([^)]*\))\s*$")
_TIME_WORDS: Final = frozenset({"time", "zeit", "czas"})
_TEMPERATURE_WORDS: Final = frozenset({"temp", "temperature", "temperatur", "temperatura"})
_TIME_UNITS: Final[dict[str, TimeUnit]] = {
    **dict.fromkeys(("s", "sec", "seconds"), "s"),
    **dict.fromkeys(("ms", "msec", "milliseconds"), "ms"),
}
_TEMPERATURE_UNITS: Final[dict[str, TemperatureUnit]] = {
    **dict.fromkeys(("c", "°c", "degc", "celsius"), "degC"),
    **dict.fromkeys(("k", "kelvin"), "K"),
}
_TYPE_WORDS: Final = frozenset({"type", "typ", "tc", "thermocouple"})
"""A letter after one of these is the type of the thermocouple, such as type K, and no unit."""


def first_lines(path: Path) -> tuple[str, ...]:
    """The first lines of ``path`` as they are; bytes that are not UTF-8 show as U+FFFD.

    Raises:
        OSError: if the file cannot be read.
    """
    with path.open("rb") as file:
        raw = file.read(_PREVIEW_BYTES)
    text = raw.decode("utf-8-sig", errors="replace")
    return tuple(re.split(r"\r\n|\r|\n", text)[:_PREVIEW_LINES])


def _cells(line: str, separator: str) -> list[str]:
    try:
        return next(csv.reader([line], delimiter=separator), [])
    except csv.Error:
        return []


def header_cells(lines: Sequence[str], separator: Separator) -> tuple[str, ...]:
    """The names of the columns: the cells of the first line that is not empty, as in the reader."""
    for line in lines:
        cells = _cells(line, separator)
        if any(cell.strip() for cell in cells):
            return tuple(cell.strip() for cell in cells)
    return ()


def _only(matches: Sequence[int]) -> int | None:
    return matches[0] if len(matches) == 1 else None


def _first_word(name: str) -> str:
    words = _WORD.findall(name)
    return words[0] if words else ""


def propose(lines: Sequence[str], separator: Separator | None = None) -> Proposal:
    """What ``lines`` say about the file, with ``separator`` if the user has chosen one."""
    filled = [line for line in lines if line.strip()]
    if not filled:
        return Proposal(separator)
    if separator is None:
        separator = ";" if ";" in filled[0] else "," if "," in filled[0] else None
    if separator is None:
        return Proposal()
    decimal_mark: DecimalMark | None = "."
    if separator == ";":
        numbers = (
            _NUMBER_WITH_MARK.fullmatch(cell.strip())
            for line in filled[1:]
            for cell in _cells(line, separator)
        )
        marks = {number[1] for number in numbers if number is not None}
        decimal_mark = None
        if len(marks) == 1:
            decimal_mark = "," if "," in marks else "."
    names = header_cells(lines, separator)
    first = [_first_word(name) for name in names]
    # "t" is the usual sign of the time and "T" that of the temperature.
    times = [i for i, word in enumerate(first) if word == "t" or word.casefold() in _TIME_WORDS]
    temperatures = [
        i for i, word in enumerate(first) if word == "T" or word.casefold() in _TEMPERATURE_WORDS
    ]
    if not temperatures:  # a column with the name of its thermocouple
        temperatures = [
            i
            for i, name in enumerate(names)
            if i not in times and _last_word(name) in _TEMPERATURE_UNITS
        ]
    return Proposal(separator, decimal_mark, _only(times), _only(temperatures))


def _last_word(name: str) -> str:
    """The last of two or more words, where a unit is; empty if it is the type of a couple."""
    words = [word.casefold() for word in _WORD.findall(name)]
    return words[-1] if len(words) > 1 and words[-2] not in _TYPE_WORDS else ""


def propose_units(
    time_name: str, temperature_name: str
) -> tuple[TimeUnit | None, TemperatureUnit | None]:
    """The units that the names of the two columns end with."""
    return (
        _TIME_UNITS.get(_last_word(time_name)),
        _TEMPERATURE_UNITS.get(_last_word(temperature_name)),
    )


def propose_thermocouple(names: Sequence[str], column_name: str, path: Path) -> int | None:
    """The thermocouple with the name of the temperature column, else with that of the file.

    A unit in brackets at the end of the name of the column does not count.
    """
    for wanted in (column_name, _UNIT_IN_BRACKETS.sub("", column_name), path.stem):
        key = " ".join(wanted.split()).casefold()
        same = [i for i, name in enumerate(names) if " ".join(name.split()).casefold() == key]
        if key and len(same) == 1:
            return same[0]
    return None


# -- reading -------------------------------------------------------------------------------


def read_curve(path: Path, choices: CsvChoices) -> CoolingCurve:
    """Read ``path`` with the reader of :mod:`mrfoundry.analysis.thermal_analysis`.

    Raises:
        CsvFormatError: if the file cannot be read in this way.
    """
    return read_cooling_curve_csv(
        path,
        separator=choices.separator,
        decimal_mark=choices.decimal_mark,
        time_column=choices.time_column,
        time_unit=choices.time_unit,
        temperature_column=choices.temperature_column,
        temperature_unit=choices.temperature_unit,
    )


class ReadProblemKind(StrEnum):
    """What the reader says is wrong with a file."""

    NO_ACCESS = "no_access"
    NOT_UTF8 = "not_utf8"
    COMMA_TWICE = "comma_twice"
    SAME_COLUMN = "same_column"
    TOO_SHORT = "too_short"
    NO_HEADER = "no_header"
    TIME_UNIT = "time_unit"
    TEMPERATURE_UNIT = "temperature_unit"
    OPEN_QUOTE = "open_quote"
    CELL_COUNT = "cell_count"
    DECIMAL_MARK = "decimal_mark"
    TIME_NO_NUMBER = "time_no_number"
    TEMPERATURE_NO_NUMBER = "temperature_no_number"
    TIME_ORDER = "time_order"
    BELOW_ZERO = "below_zero"
    OTHER = "other"


@dataclass(frozen=True)
class ReadProblem:
    """A problem, and the line of the file that has it if the reader names one."""

    kind: ReadProblemKind
    line: int | None = None


_LINE: Final = re.compile(r"line (\d+): ")
_MESSAGES: Final[tuple[tuple[ReadProblemKind, re.Pattern[str]], ...]] = tuple(
    (kind, re.compile(pattern, re.DOTALL))
    for kind, pattern in (
        (ReadProblemKind.NO_ACCESS, r"cannot read file: "),
        (ReadProblemKind.NOT_UTF8, r"not valid utf-8"),
        (ReadProblemKind.COMMA_TWICE, r"a decimal comma needs separator=';'$"),
        (ReadProblemKind.SAME_COLUMN, r"the time and temperature columns are the same column"),
        (ReadProblemKind.TOO_SHORT, r"the CSV (?:is empty|has \d+ data row)"),
        (ReadProblemKind.NO_HEADER, r"the header cell .* is a number; "),
        (ReadProblemKind.TIME_UNIT, r"the time header .* says "),
        (ReadProblemKind.TEMPERATURE_UNIT, r"the temperature header .* says "),
        (ReadProblemKind.OPEN_QUOTE, r"the row runs on to line "),
        (ReadProblemKind.CELL_COUNT, r"\d+ cell\(s\), but the header "),
        (ReadProblemKind.DECIMAL_MARK, r"(?:time|temperature) .* contains '[.,]', but decimal_"),
        (ReadProblemKind.TIME_NO_NUMBER, r"time .* is not a (?:finite )?number$"),
        (ReadProblemKind.TEMPERATURE_NO_NUMBER, r"temperature .* is not a (?:finite )?number$"),
        (ReadProblemKind.TIME_ORDER, r"time \S+ (?:repeats$|goes back from |m?s is )"),
        (ReadProblemKind.BELOW_ZERO, r"temperature \S+ (?:K|degC) is below absolute zero$"),
    )
)
"""The start of each message of the reader, which has one class of error for all of them. A test
makes the reader raise every one, so a changed message is noticed."""


def read_problem(error: CsvFormatError, path: Path) -> ReadProblem:
    """What ``error``, raised for ``path``, says; its own text is English."""
    message = str(error).removeprefix(f"{path}: ")
    line = None
    found = _LINE.match(message)
    if found is not None:
        line, message = int(found[1]), message[found.end() :]
    for kind, pattern in _MESSAGES:
        if pattern.match(message):
            return ReadProblem(kind, line)
    return ReadProblem(ReadProblemKind.OTHER, line)
