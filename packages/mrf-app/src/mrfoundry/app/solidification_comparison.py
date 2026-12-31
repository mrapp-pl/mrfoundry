"""Two solidification runs side by side: the rows that a window shows.

:func:`load_run_record` reads a results file and keeps what a comparison needs, a
:class:`RunRecord` without the fields of the run. :func:`compare_runs` makes the rows from two of
them. The module has no Qt and no sentences: a :class:`Cell` holds finished numbers and names, and
a :class:`Word` for everything that needs a translation
(:mod:`mrfoundry.app.solidification_comparison_window`).

**Times.** Every time is one of the file: that of a body is in the record of the workflow, and that
of all metal is the largest solidification time of a metal voxel. Metal without such a time was not
solid at the end. The only calculation is the difference, second run minus first run, in seconds
and in percent of the first. It says nothing about which run is better.

**Inputs.** The values that the run calculated with are compared, not where they come from: the
sources, notes and layers of the material data and of the temperatures are left out. Two numbers
are the same within a relative :data:`_SAME_RTOL`, which only leaves out rounding.

**Unknown is not equal.** What a file does not hold is :attr:`Word.UNKNOWN`, and it is listed as an
input that differs, also when neither file holds it. A results file does not hold the shape of a
body other than the casting. It counts as the same only where both runs have the same voxels, and
the same volumes and surface areas, and no other body of the run is just like it. Otherwise it is
unknown, unless something of the body is known to differ. Two runs with the same record and the same
solidification times are one calculation, so nothing about their inputs is open then.

Units (rule 1): the records are in SI. The cells have degrees Celsius, millimeters and cubic
centimeters.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum, StrEnum
from pathlib import Path
from typing import Any, Final

import numpy as np

from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.solidification_rows import TimeCell
from mrfoundry.core.units import format_significant, k_to_degc, m3_to_cm3, m_to_mm, s_to_min
from mrfoundry.mesh import MaterialCategory
from mrfoundry.solid import SolidificationResult, load_solidification_result
from mrfoundry.workflow.solidification import CASTING_BODY_NAME

__all__ = [
    "BodyRecord",
    "Cell",
    "Comparison",
    "InputKind",
    "InputRow",
    "Note",
    "NoteKind",
    "ResultKind",
    "ResultRow",
    "RunRecord",
    "Word",
    "compare_runs",
    "load_run_record",
    "run_record_of",
]

_DIGITS: Final = 4
_MOST_DIGITS: Final = 17
"""This many digits tell any two floats apart."""
_PERCENT_DIGITS: Final = 3
_CELSIUS_DIGITS: Final = 6
"""Least digits of an input in °C: a whole number of kelvin has two decimals."""
_PERCENT: Final = 100.0
_MINUTES_FROM_S: Final = 60.0
"""A shorter time is shown in seconds alone, as in :mod:`mrfoundry.app.solidification_rows`."""
_SAME_RTOL: Final = 1e-9
"""Two numbers that differ by less are the same up to rounding, such as a voxel edge that was
calculated from another box. Not physics."""
_SHOWN_DIFFERENCE_RTOL: Final = 0.1
"""How far the difference of two times as they are shown may be from the exact one."""
_LISTED_TIMES: Final = 4
"""A longer list of output times is shown as its number and its range."""
_RAW_CHARACTERS_PER_DIGIT: Final = 12
"""How much of a value without a text of its own is shown, for each digit of a number."""
_SEPARATOR: Final = "; "
_AXES: Final = "xyz"
_SIDES: Final = ("x_min", "x_max", "y_min", "y_max", "z_min", "z_max", "outside")
_KNOWN_SETTINGS: Final = ("end_time_s", "output_times_s", "stop_when_solid", "long_mold_steps")
_QUALIFIERS: Final = ("element", "definition", "basis", "refers_to", "feeding_mode")
"""What tells two entries of one property of a material apart."""
_ENTRY_VALUES: Final = ("unit", "value", "at_temperature_k", "temperature_k", "values")
"""The names of an entry that the run calculates with."""


class _Missing(Enum):
    """What a file does not hold; a type of its own, so that no value of a file equals it."""

    UNKNOWN = "unknown"


_UNKNOWN: Final = _Missing.UNKNOWN


# --- what is kept of a file -----------------------------------------------------------------


@dataclass(frozen=True)
class BodyRecord:
    """The time of one metal body, as the record of the workflow has it."""

    name: str
    category: MaterialCategory
    volume_m3: float
    last_solidification_time_s: float | None
    unfinished_volume_m3: float


@dataclass(frozen=True, eq=False)
class RunRecord:
    """What a comparison needs of a results file, without its fields.

    Attributes:
        spacing_m: voxel edges along x, y and z.
        end_time_s: simulated time at the end of the run.
        stopped: whether the user stopped the run.
        metal_volume_m3: volume of the metal voxels.
        unfinished_volume_m3: volume of those that were not fully solid at the end.
        all_solid_s: when the last metal voxel became solid; ``None`` when not all of it was.
        bodies: the times of the metal bodies, the casting first; ``None`` when the file does not
            have them.
        thermocouples: name and position of each thermocouple.
        provenance: the record of the solver.
        workflow: the record of the workflow, or ``None``.
        warnings: the messages of all warnings in the file, each once, in English.
        times_sha256: hash of the times at which every voxel began to freeze and was solid.
    """

    spacing_m: tuple[float, float, float]
    end_time_s: float
    stopped: bool
    metal_volume_m3: float
    unfinished_volume_m3: float
    all_solid_s: float | None
    bodies: tuple[BodyRecord, ...] | None
    thermocouples: tuple[tuple[str, tuple[float, float, float]], ...]
    provenance: Mapping[str, Any] = field(repr=False)
    workflow: Mapping[str, Any] | None = field(repr=False)
    warnings: tuple[str, ...] = field(repr=False)
    times_sha256: str


def run_record_of(result: SolidificationResult) -> RunRecord:
    """What a comparison needs of ``result``; it holds no array of the result."""
    domain = result.domain
    metal = domain.mask_of(*(category for category in MaterialCategory if category.is_metal))
    times = result.solidification_time_s[metal]
    solid = np.isfinite(times)
    cell_m3 = math.prod(domain.spacing_m)
    workflow = result.workflow_provenance
    return RunRecord(
        spacing_m=domain.spacing_m,
        end_time_s=result.end_time_s,
        stopped=result.stopped_by_caller,
        metal_volume_m3=times.size * cell_m3,
        unfinished_volume_m3=int(np.count_nonzero(~solid)) * cell_m3,
        all_solid_s=float(times.max()) if times.size and solid.all() else None,
        bodies=_body_records(workflow),
        thermocouples=tuple(
            (record.name, (record.position_m[0], record.position_m[1], record.position_m[2]))
            for record in result.thermocouples
        ),
        provenance=result.provenance,
        workflow=workflow,
        warnings=tuple(dict.fromkeys(warning.message for warning in result.warnings)),
        times_sha256=_sha256(result.liquidus_time_s, result.solidification_time_s),
    )


def load_run_record(path: Path) -> RunRecord:
    """Read the results file ``path``; raise as ``load_solidification_result`` does.

    The whole result is in memory while this runs, and is freed when it returns.
    """
    return run_record_of(load_solidification_result(path))


def _body_records(workflow: Mapping[str, Any] | None) -> tuple[BodyRecord, ...] | None:
    bodies = None if workflow is None else workflow.get("bodies")
    if bodies is None:
        return None
    return tuple(
        BodyRecord(
            name=body["name"],
            category=MaterialCategory(body["category"]),
            volume_m3=body["volume_m3"],
            last_solidification_time_s=_float_or_none(body["last_solidification_time_s"]),
            unfinished_volume_m3=body["unfinished_volume_m3"],
        )
        for body in bodies
    )


def _float_or_none(value: float | None) -> float | None:
    """JSON can hold a whole number of seconds as an integer."""
    return None if value is None else float(value)


def _sha256(*fields: np.ndarray[Any, np.dtype[np.float64]]) -> str:
    digest = hashlib.sha256()
    for values in fields:
        for layer in values:  # one at a time: a copy in C order of the whole field is large
            digest.update(np.ascontiguousarray(layer).tobytes())
    return digest.hexdigest()


# --- rows -----------------------------------------------------------------------------------


class Word(StrEnum):
    """What a cell says, apart from its numbers and names."""

    TEXT = "text"
    """Only the text of the cell."""
    UNKNOWN = "unknown"
    """The file does not say it."""
    ABSENT = "absent"
    """The run does not have it."""
    NOT_GIVEN = "not_given"
    NOTHING = "nothing"
    """There is nothing to say, such as the difference of two names."""
    TIME = "time"
    NOT_SOLID = "not_solid"
    """``text`` cm³ of the metal, ``more`` percent of it, was not solid at the end."""
    ALL_SOLID = "all_solid"
    NO_VOXEL = "no_voxel"
    YES = "yes"
    NO = "no"
    BODY = "body"
    """A body of the kind ``category``, of the material ``text`` and with ``more`` cm³."""
    RANGE = "range"
    """``count`` points with values from ``text`` to ``more``."""
    POINT = "point"
    """Point number ``count`` is the first that differs; it is ``text``."""
    NO_HEAT = "no_heat"
    """No heat passes."""
    SYMMETRY = "symmetry"
    HELD_AT = "held_at"
    """The face is held at the temperature ``text``."""


@dataclass(frozen=True)
class Cell:
    """One cell of a row; :class:`Word` says what its parts are.

    Two cells are equal when they read the same, so ``time``, which holds the exact value, does not
    count.
    """

    word: Word
    text: str = ""
    more: str = ""
    count: int = 0
    category: MaterialCategory | None = None
    time: TimeCell | None = field(default=None, compare=False)


UNKNOWN_CELL: Final = Cell(Word.UNKNOWN)
_ABSENT: Final = Cell(Word.ABSENT)
_NOTHING: Final = Cell(Word.NOTHING)
_NOT_GIVEN: Final = Cell(Word.NOT_GIVEN)


class ResultKind(StrEnum):
    """What a row of the results is about."""

    ALL_METAL = "all_metal"
    BODY = "body"
    UNFINISHED = "unfinished"
    END = "end"
    VOXEL_SIZE = "voxel_size"
    SOLVER = "solver"


@dataclass(frozen=True)
class ResultRow:
    """One result of both runs.

    Attributes:
        kind: what it is.
        first: the first run.
        second: the second run.
        difference: second minus first in seconds, a :attr:`Word.TEXT` with its sign;
            :attr:`Word.UNKNOWN` when one of the times is not known and :attr:`Word.NOTHING` when
            there is no such difference.
        percent: the difference in percent of the first run, in the same way.
        name: name of the body.
        category: its kind.
    """

    kind: ResultKind
    first: Cell
    second: Cell
    difference: Cell = _NOTHING
    percent: Cell = _NOTHING
    name: str = ""
    category: MaterialCategory | None = None


class InputKind(StrEnum):
    """What a row of the inputs is about."""

    CASTING = "casting"
    VOXEL_SIZE = "voxel_size"
    BODIES = "bodies"
    """The bodies of a file that does not name them."""
    BODY = "body"
    BODY_SHAPE = "body_shape"
    OPEN_TOPS = "open_tops"
    CUT_FACES = "cut_faces"
    ALLOY = "alloy"
    SAND = "sand"
    MATERIALS = "materials"
    """The material data of a file that does not hold them."""
    THERMAL_MODEL = "thermal_model"
    PROPERTY = "property"
    CONTACT = "contact"
    POUR_TEMPERATURE = "pour_temperature"
    MOLD_TEMPERATURE = "mold_temperature"
    SAND_THICKNESS = "sand_thickness"
    SAND_USED = "sand_used"
    MOLD_ABOVE_TOP = "mold_above_top"
    OUTER_SIDE = "outer_side"
    OPEN_METAL = "open_metal"
    END_TIME = "end_time"
    OUTPUT_TIMES = "output_times"
    STOP_WHEN_SOLID = "stop_when_solid"
    LONG_STEPS = "long_steps"
    TIME_STEP = "time_step"
    SETTING = "setting"
    GRID_PLACEMENT = "grid_placement"
    MAX_VOXELS = "max_voxels"
    THERMOCOUPLE = "thermocouple"
    OBSERVERS = "observers"
    UPDATE_STEP = "update_step"
    GRID_VERSION = "grid_version"
    CONTACT_AREA = "contact_area"
    WORKFLOW_VERSION = "workflow_version"


@dataclass(frozen=True)
class InputRow:
    """One input that differs, or of which a file does not say what it was.

    ``subject`` is the body, the material, the pair of materials, the side, the thermocouple or the
    setting that it belongs to, and ``prop`` the key of a material property.
    """

    kind: InputKind
    first: Cell
    second: Cell
    subject: str = ""
    prop: str = ""


class NoteKind(StrEnum):
    """What has to be known before two runs are compared."""

    CASTING_DIFFERS = "casting_differs"
    CASTING_UNKNOWN = "casting_unknown"
    VOXEL_SIZE_DIFFERS = "voxel_size_differs"
    SOLVER_DIFFERS = "solver_differs"
    SOLVER_UNKNOWN = "solver_unknown"
    STOPPED = "stopped"
    UNFINISHED = "unfinished"
    UNEXPLAINED = "unexplained"
    """The runs calculated other times although no input that the files hold differs."""
    BODIES_UNKNOWN = "bodies_unknown"
    NO_WORKFLOW_RECORD = "no_workflow_record"


@dataclass(frozen=True)
class Note:
    """A note; ``runs`` are the runs that it is about, 0 for the first and 1 for the second.

    ``texts`` are the versions of the solver, or the time at which the run ended.
    """

    kind: NoteKind
    runs: tuple[int, ...] = (0, 1)
    texts: tuple[str, ...] = ()
    time: TimeCell | None = None


@dataclass(frozen=True)
class Comparison:
    """Two runs side by side."""

    results: tuple[ResultRow, ...]
    inputs: tuple[InputRow, ...]
    notes: tuple[Note, ...]


def compare_runs(
    first: RunRecord, second: RunRecord, decimal_point: str = C_DECIMAL_POINT
) -> Comparison:
    """The rows and notes for two runs."""
    one_calculation = _is_one_calculation(first, second)
    inputs = () if one_calculation else tuple(_inputs(first, second, decimal_point))
    notes = list(_notes(first, second, decimal_point))
    # A stop by the user is no input, and neither is the version of the solver.
    explained = any(note.kind in {NoteKind.SOLVER_DIFFERS, NoteKind.STOPPED} for note in notes)
    if not inputs and not explained and first.times_sha256 != second.times_sha256:
        notes.append(Note(NoteKind.UNEXPLAINED))
    return Comparison(tuple(_results(first, second, decimal_point)), inputs, tuple(notes))


def _is_one_calculation(first: RunRecord, second: RunRecord) -> bool:
    """Whether both files hold the same run, or two runs that calculated the same."""
    return (
        first.times_sha256 == second.times_sha256
        and first.provenance == second.provenance
        and first.workflow == second.workflow
        and first.thermocouples == second.thermocouples
    )


# --- numbers --------------------------------------------------------------------------------


def _same(first: Any, second: Any) -> bool:
    """Whether two values of the files are equal up to the rounding of their numbers."""
    if _is_number(first) and _is_number(second):
        return math.isclose(first, second, rel_tol=_SAME_RTOL)
    if isinstance(first, list | tuple) and isinstance(second, list | tuple):
        return len(first) == len(second) and all(map(_same, first, second))
    if isinstance(first, Mapping) and isinstance(second, Mapping):
        return first.keys() == second.keys() and all(_same(first[k], second[k]) for k in first)
    return type(first) is type(second) and first == second


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _number(value: float, decimal_point: str, digits: int = _DIGITS) -> str:
    return localize_number(format_significant(value, digits), decimal_point)


def _apart(first: object, second: object, cell_of: Callable[[Any, int], Cell]) -> tuple[Cell, Cell]:
    """The cells of two values, with as many digits as it takes to tell them apart."""
    if first is _UNKNOWN or second is _UNKNOWN:
        one, other = (
            UNKNOWN_CELL if value is _UNKNOWN else cell_of(value, _DIGITS)
            for value in (first, second)
        )
        return one, other
    for digits in range(_DIGITS, _MOST_DIGITS + 1):
        cells = cell_of(first, digits), cell_of(second, digits)
        if cells[0] != cells[1]:
            break
    return cells


def _quantity(
    unit: str, decimal_point: str, convert: Callable[[float], float] = float
) -> Callable[[Any, int], Cell]:
    """Cells with one number and its unit; ``None`` is a value that was not given."""

    def cell(value: float | None, digits: int) -> Cell:
        if value is None:
            return _NOT_GIVEN
        return Cell(Word.TEXT, f"{_number(convert(value), decimal_point, digits)} {unit}".strip())

    return cell


def _unit_text(unit: str) -> str:
    """A unit of the material files as the windows of the simulation write it."""
    return unit.replace("m2", "m²").replace("m3", "m³").replace("*", "·")


def _celsius(temperature_k: float, decimal_point: str, digits: int) -> str:
    if temperature_k < 0.0:  # a file can hold it, but it has no value in °C
        return f"{_number(temperature_k, decimal_point, digits)} K"
    text = _number(k_to_degc(temperature_k), decimal_point, max(digits, _CELSIUS_DIGITS))
    return f"{text} °C"


def _lengths(values_m: Iterable[float], decimal_point: str, digits: int) -> str:
    """Lengths in millimeters; one number when all of them are the same."""
    values = list(values_m)
    if all(math.isclose(value, values[0], rel_tol=_SAME_RTOL) for value in values):
        values = values[:1]
    texts = (_number(m_to_mm(value), decimal_point, digits) for value in values)
    return f"{_SEPARATOR.join(texts)} mm"


# --- results --------------------------------------------------------------------------------


def _results(first: RunRecord, second: RunRecord, decimal_point: str) -> Iterator[ResultRow]:
    runs = first, second
    ends = [run.all_solid_s if run.all_solid_s is not None else _unfinished(run) for run in runs]
    yield _time_row(ResultKind.ALL_METAL, ends[0], ends[1], decimal_point)
    names = dict.fromkeys(name for run in runs for name in _metal_bodies(run))
    for name in names:
        times = [_body_time(run, name) for run in runs]
        kinds = [_metal_bodies(run).get(name) for run in runs]
        yield _time_row(
            ResultKind.BODY,
            times[0],
            times[1],
            decimal_point,
            name=name,
            category=kinds[0] or kinds[1],
        )
    volumes = [_unfinished_cell(_unfinished(run), decimal_point) for run in runs]
    yield ResultRow(ResultKind.UNFINISHED, volumes[0], volumes[1])
    yield _time_row(ResultKind.END, first.end_time_s, second.end_time_s, decimal_point)
    yield ResultRow(ResultKind.VOXEL_SIZE, *_spacing_cells(first, second, decimal_point))
    solvers = [
        UNKNOWN_CELL if version is None else Cell(Word.TEXT, version)
        for version in map(_solver_version, runs)
    ]
    yield ResultRow(ResultKind.SOLVER, solvers[0], solvers[1])


@dataclass(frozen=True)
class _Unfinished:
    """Metal that was not solid at the end: its volume, and that of all the metal it is part of."""

    volume_m3: float
    of_m3: float


type _Time = float | _Unfinished | Cell
"""When metal was solid, or why there is no such time."""


def _unfinished(run: RunRecord) -> _Unfinished:
    return _Unfinished(run.unfinished_volume_m3, run.metal_volume_m3)


def _metal_bodies(run: RunRecord) -> dict[str, MaterialCategory | None]:
    """The names and kinds of the metal bodies that the file names, the casting first."""
    if run.bodies is not None:
        return {body.name: body.category for body in run.bodies}
    bodies = _bodies(run)
    if bodies is None:
        return {}
    return {
        name: body.category
        for name, body in bodies.items()
        if body.category is not None and body.category.is_metal
    }


def _body_time(run: RunRecord, name: str) -> _Time:
    if run.bodies is None:
        bodies = _bodies(run)
        return UNKNOWN_CELL if bodies is None or name in bodies else _ABSENT
    for body in run.bodies:
        if body.name == name:
            if body.last_solidification_time_s is not None:
                return body.last_solidification_time_s
            if body.volume_m3 <= 0.0:
                return Cell(Word.NO_VOXEL)
            return _Unfinished(body.unfinished_volume_m3, body.volume_m3)
    return _ABSENT


def _time_row(
    kind: ResultKind,
    first: _Time,
    second: _Time,
    decimal_point: str,
    *,
    name: str = "",
    category: MaterialCategory | None = None,
) -> ResultRow:
    if isinstance(first, float) and isinstance(second, float):
        digits = _time_digits(first, second)
        cells = (
            _time_of(first, decimal_point, digits),
            _time_of(second, decimal_point, digits),
        )
        difference, percent = _difference(first, second, decimal_point)
    else:
        cells = _time_or_reason(first, decimal_point), _time_or_reason(second, decimal_point)
        # A body that one run does not have, or without a voxel, has no difference at all.
        without = {Word.ABSENT, Word.NO_VOXEL}
        reason = _NOTHING if without & {cell.word for cell in cells} else UNKNOWN_CELL
        difference = percent = reason
    return ResultRow(kind, *cells, difference, percent, name, category)


def _time_digits(first_s: float, second_s: float) -> int:
    """The digits with which two times agree with the difference that is shown beside them."""
    if _same(first_s, second_s):
        return _DIGITS
    difference_s = second_s - first_s
    for digits in range(_DIGITS, _MOST_DIGITS):
        first, second = (float(_time_number(time_s, digits)) for time_s in (first_s, second_s))
        if math.isclose(second - first, difference_s, rel_tol=_SHOWN_DIFFERENCE_RTOL):
            return digits
    return _MOST_DIGITS


def _time_number(time_s: float, digits: int) -> str:
    """A time with ``digits`` significant digits, but never without its whole seconds."""
    return format_significant(time_s, max(digits, len(str(int(time_s)))))


def _time_or_reason(time: _Time, decimal_point: str) -> Cell:
    if isinstance(time, Cell):
        return time
    if isinstance(time, _Unfinished):
        return _unfinished_cell(time, decimal_point)
    return _time_of(time, decimal_point)


def _time_of(time_s: float, decimal_point: str, digits: int = _DIGITS) -> Cell:
    minutes = (
        _number(s_to_min(time_s), decimal_point, digits) if time_s >= _MINUTES_FROM_S else None
    )
    seconds = localize_number(_time_number(time_s, digits), decimal_point)
    return Cell(Word.TIME, seconds, time=TimeCell(time_s, seconds, minutes))


def _difference(first_s: float, second_s: float, decimal_point: str) -> tuple[Cell, Cell]:
    if _same(first_s, second_s):
        return Cell(Word.TEXT, "0"), Cell(Word.TEXT, "0")
    difference_s = second_s - first_s
    seconds = Cell(Word.TEXT, _signed(difference_s, _DIGITS, decimal_point))
    if first_s == 0.0:
        return seconds, _NOTHING
    percent = _PERCENT * difference_s / first_s
    return seconds, Cell(Word.TEXT, _signed(percent, _PERCENT_DIGITS, decimal_point))


def _signed(value: float, digits: int, decimal_point: str) -> str:
    return ("+" if value > 0.0 else "") + _number(value, decimal_point, digits)


def _unfinished_cell(unfinished: _Unfinished, decimal_point: str) -> Cell:
    if unfinished.volume_m3 <= 0.0:
        return Cell(Word.ALL_SOLID) if unfinished.of_m3 > 0.0 else Cell(Word.NO_VOXEL)
    share = _PERCENT * unfinished.volume_m3 / unfinished.of_m3
    return Cell(
        Word.NOT_SOLID,
        _number(m3_to_cm3(unfinished.volume_m3), decimal_point),
        _number(share, decimal_point, _PERCENT_DIGITS),
    )


def _spacing_cells(first: RunRecord, second: RunRecord, decimal_point: str) -> tuple[Cell, Cell]:
    def cell(spacing_m: tuple[float, ...], digits: int) -> Cell:
        return Cell(Word.TEXT, _lengths(spacing_m, decimal_point, digits))

    if _same(first.spacing_m, second.spacing_m):
        return cell(first.spacing_m, _DIGITS), cell(second.spacing_m, _DIGITS)
    return _apart(first.spacing_m, second.spacing_m, cell)


def _solver_version(run: RunRecord) -> str | None:
    version = _get(run.provenance, "solver", "version")
    return version if isinstance(version, str) else None


# --- notes ----------------------------------------------------------------------------------


def _notes(first: RunRecord, second: RunRecord, decimal_point: str) -> Iterator[Note]:
    runs = first, second
    hashes = [_casting_sha256(run) for run in runs]
    without = tuple(number for number, sha256 in enumerate(hashes) if sha256 is _UNKNOWN)
    if without:
        yield Note(NoteKind.CASTING_UNKNOWN, without)
    elif hashes[0] != hashes[1]:
        yield Note(NoteKind.CASTING_DIFFERS)
    if not _same(first.spacing_m, second.spacing_m):
        cells = _spacing_cells(first, second, decimal_point)
        yield Note(NoteKind.VOXEL_SIZE_DIFFERS, texts=(cells[0].text, cells[1].text))
    versions = [_solver_version(run) for run in runs]
    without = tuple(number for number, version in enumerate(versions) if version is None)
    if without:
        yield Note(NoteKind.SOLVER_UNKNOWN, without)
    elif versions[0] != versions[1]:
        yield Note(NoteKind.SOLVER_DIFFERS, texts=tuple(str(version) for version in versions))
    for number, run in enumerate(runs):
        end = _time_of(run.end_time_s, decimal_point).time
        if run.stopped:
            yield Note(NoteKind.STOPPED, (number,), time=end)
        if run.unfinished_volume_m3 > 0.0:
            yield Note(NoteKind.UNFINISHED, (number,), time=end)
    without = tuple(number for number, run in enumerate(runs) if run.bodies is None)
    if without:
        yield Note(NoteKind.BODIES_UNKNOWN, without)
    without = tuple(number for number, run in enumerate(runs) if run.workflow is None)
    if without:
        yield Note(NoteKind.NO_WORKFLOW_RECORD, without)


# --- inputs ---------------------------------------------------------------------------------


def _get(node: Any, *names: str) -> Any:
    """What ``node`` holds under ``names``, one inside the other; ``_UNKNOWN`` when it does not.

    The provenance of a file can be any JSON object, so nothing about it is taken for granted.
    """
    for name in names:
        if not isinstance(node, Mapping) or name not in node:
            return _UNKNOWN
        node = node[name]
    return node


def _get_number(node: Any, *names: str) -> Any:
    value = _get(node, *names)
    return value if _is_number(value) else _UNKNOWN


def _get_optional_number(node: Any, *names: str) -> Any:
    value = _get(node, *names)
    return value if value is None or _is_number(value) else _UNKNOWN


def _get_text(node: Any, *names: str) -> Any:
    value = _get(node, *names)
    return value if isinstance(value, str) else _UNKNOWN


def _get_objects(node: Any, *names: str) -> list[Mapping[str, Any]] | None:
    """A list of objects, or ``None`` when there is none."""
    value = _get(node, *names)
    if isinstance(value, list) and all(isinstance(item, Mapping) for item in value):
        return value
    return None


def _rows(
    kind: InputKind,
    first: Any,
    second: Any,
    cell_of: Callable[[Any, int], Cell],
    subject: str = "",
    prop: str = "",
) -> Iterator[InputRow]:
    """A row unless both values are known and the same."""
    unknown = first is _UNKNOWN or second is _UNKNOWN
    if unknown or not _same(first, second):
        yield InputRow(kind, *_apart(first, second, cell_of), subject, prop)


def _text_cell(value: str, _digits: int) -> Cell:
    return Cell(Word.TEXT, value) if value else _NOT_GIVEN


def _flag_cell(value: bool, _digits: int) -> Cell:
    return Cell(Word.YES if value else Word.NO)


def _raw_cell(decimal_point: str) -> Callable[[Any, int], Cell]:
    """Cells for a value that this module does not know: a number, or a piece of JSON."""

    def cell(value: Any, digits: int) -> Cell:
        if value is None:
            return _NOT_GIVEN
        if isinstance(value, bool):
            return _flag_cell(value, digits)
        if _is_number(value):
            return Cell(Word.TEXT, _number(value, decimal_point, digits))
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        most = digits * _RAW_CHARACTERS_PER_DIGIT
        return Cell(Word.TEXT, text if len(text) <= most else f"{text[:most]}...")

    return cell


def _inputs(first: RunRecord, second: RunRecord, decimal_point: str) -> Iterator[InputRow]:
    yield from _rows(
        InputKind.CASTING,
        _casting_sha256(first),
        _casting_sha256(second),
        lambda sha256, digits: Cell(Word.TEXT, f"SHA-256 {sha256[: 2 * digits]}..."),
    )
    if not _same(first.spacing_m, second.spacing_m):
        yield InputRow(InputKind.VOXEL_SIZE, *_spacing_cells(first, second, decimal_point))
    yield from _body_inputs(first, second, decimal_point)
    yield from _material_inputs(first, second, decimal_point)
    a, b = first.provenance, second.provenance

    def celsius(value: float, digits: int) -> Cell:
        return Cell(Word.TEXT, _celsius(value, decimal_point, digits))

    for kind, name in (
        (InputKind.POUR_TEMPERATURE, "pour_temperature_k"),
        (InputKind.MOLD_TEMPERATURE, "mold_temperature_k"),
    ):
        yield from _rows(
            kind, _get_number(a, "initial", name), _get_number(b, "initial", name), celsius
        )
    yield from _sand_inputs(first, second, decimal_point)
    yield from _outer_inputs(a, b, decimal_point)
    yield from _setting_inputs(a, b, decimal_point)
    yield from _thermocouple_inputs(first, second, decimal_point)
    yield from _program_inputs(a, b)
    if first.workflow is not None and second.workflow is not None:  # else a note says so
        versions = [_get_text(run.workflow, "workflow", "version") for run in (first, second)]
        yield from _rows(InputKind.WORKFLOW_VERSION, versions[0], versions[1], _text_cell)


def _casting_sha256(run: RunRecord) -> Any:
    return _get_text(run.workflow, "casting_surface_sha256")


@dataclass(frozen=True)
class _Body:
    """A body of the domain as the file describes it."""

    category: MaterialCategory | None
    material: str | None
    material_id: int | None
    volume_m3: float | None
    cells: Any


def _table(run: RunRecord) -> dict[Any, tuple[MaterialCategory | None, str | None]]:
    """Kind and material of every material ID."""
    table: dict[Any, tuple[MaterialCategory | None, str | None]] = {}
    for entry in _get_objects(run.provenance, "domain", "materials") or ():
        number, category, material = (
            entry.get(name) for name in ("material_id", "category", "material")
        )
        if isinstance(number, int):
            table[number] = (
                next((item for item in MaterialCategory if item.value == category), None),
                material if isinstance(material, str) else None,
            )
    return table


def _bodies(run: RunRecord) -> dict[str, _Body] | None:
    """All bodies of the run by name, those of the mold as well; ``None`` when not known."""
    given = _get_objects(run.provenance, "domain", "generation", "bodies")
    if given is None or not all(isinstance(body.get("name"), str) for body in given):
        return None
    table = _table(run)
    bodies = {}
    for body in given:
        given_id = body.get("material_id")
        number = given_id if isinstance(given_id, int) else None
        category, material = table.get(number, (None, None))
        volume = _get_number(body, "fill_check", "mesh_volume_m3")
        bodies[body["name"]] = _Body(
            category,
            material,
            number,
            None if volume is _UNKNOWN else volume,
            body.get("cell_count"),
        )
    return bodies


def _body_inputs(first: RunRecord, second: RunRecord, decimal_point: str) -> Iterator[InputRow]:
    ours, theirs = _bodies(first), _bodies(second)
    if ours is None or theirs is None:
        cells = [
            UNKNOWN_CELL
            if bodies is None
            else Cell(Word.TEXT, _SEPARATOR.join(bodies))
            if bodies
            else _NOT_GIVEN
            for bodies in (ours, theirs)
        ]
        yield InputRow(InputKind.BODIES, cells[0], cells[1])
    else:
        same_voxels = _have_same_voxels(first, second)

        def cell(body: _Body | None, digits: int) -> Cell:
            if body is None:
                return _ABSENT
            volume = (
                ""
                if body.volume_m3 is None
                else _number(m3_to_cm3(body.volume_m3), decimal_point, digits)
            )
            return Cell(Word.BODY, body.material or "", volume, category=body.category)

        for name in dict.fromkeys((*ours, *theirs)):
            if name == CASTING_BODY_NAME:
                continue  # its surface has a row of its own, and its material is the alloy
            one, other = ours.get(name), theirs.get(name)
            if one is None or other is None or not _is_same_body(one, other):
                yield InputRow(InputKind.BODY, *_apart(one, other, cell), name)
            elif not same_voxels or _has_twin(ours, name):
                yield InputRow(InputKind.BODY_SHAPE, UNKNOWN_CELL, UNKNOWN_CELL, name)
    for kind, group, detail in (
        (InputKind.OPEN_TOPS, "open_tops", "up"),
        (InputKind.CUT_FACES, "cut_faces", "side"),
    ):
        texts = [_named_faces(run, group, detail) for run in (first, second)]
        yield from _rows(kind, texts[0], texts[1], _text_cell)


def _has_twin(bodies: Mapping[str, _Body], name: str) -> bool:
    """Whether another body could be at the place of this one in a run with the same voxels.

    Bodies of one kind and material share a material ID, so the voxels do not tell them apart.
    """
    body = bodies[name]
    return any(
        other_name != name
        and other.material_id == body.material_id
        and _same(other.cells, body.cells)
        and _same(other.volume_m3, body.volume_m3)
        for other_name, other in bodies.items()
    )


def _is_same_body(first: _Body, second: _Body) -> bool:
    """Whether nothing that the files say of two bodies differs."""
    volumes = first.volume_m3, second.volume_m3
    return (first.category, first.material) == (second.category, second.material) and (
        None in volumes or _same(*volumes)
    )


def _have_same_voxels(first: RunRecord, second: RunRecord) -> bool:
    """Whether both runs have the same voxels, volumes and areas, so the same bodies."""
    names = ("shape", "origin_m", "spacing_m", "material_ids_sha256")
    records = [
        [
            *(_get(run.provenance, "domain", name) for name in names),
            _get(run.provenance, "domain", "generation", "bodies"),
            _get(run.provenance, "domain", "generation", "interfaces"),
        ]
        for run in (first, second)
    ]
    return _UNKNOWN not in records[0] and _same(records[0], records[1])


def _named_faces(run: RunRecord, group: str, detail: str) -> Any:
    faces = _get_objects(run.provenance, "domain", "generation", group)
    if faces is None:
        return _UNKNOWN
    return _SEPARATOR.join(sorted(f"{face.get('name')} ({face.get(detail)})" for face in faces))


# --- materials ------------------------------------------------------------------------------


def _material_inputs(first: RunRecord, second: RunRecord, decimal_point: str) -> Iterator[InputRow]:
    runs = first, second
    alloys = [_material_names(run, InputKind.ALLOY) for run in runs]
    yield from _rows(InputKind.ALLOY, alloys[0], alloys[1], _text_cell)
    sands = [_material_names(run, InputKind.SAND) for run in runs]
    yield from _rows(InputKind.SAND, sands[0], sands[1], _text_cell)
    ours, theirs = _material_data(first), _material_data(second)
    if ours is None or theirs is None:
        cells = [
            UNKNOWN_CELL
            if materials is None
            else Cell(Word.TEXT, _SEPARATOR.join(name for _, name in materials))
            for materials in (ours, theirs)
        ]
        yield InputRow(InputKind.MATERIALS, cells[0], cells[1])
        return
    for key in dict.fromkeys((*ours, *theirs)):
        is_contact, name = key
        one, other = ours.get(key), theirs.get(key)
        if not is_contact and (one is None or other is None):
            continue  # the alloy, the sand or a body has another material, which has its row
        if not is_contact:
            yield from _rows(
                InputKind.THERMAL_MODEL,
                _get(one, "thermal_model") if "thermal_model" in (one or {}) else None,
                _get(other, "thermal_model") if "thermal_model" in (other or {}) else None,
                _raw_cell(decimal_point),
                name,
            )
        kind = InputKind.CONTACT if is_contact else InputKind.PROPERTY
        yield from _entry_inputs(kind, name, one, other, decimal_point)


def _material_names(run: RunRecord, kind: InputKind) -> Any:
    """The material of the casting, or that of the mold without the cores that are bodies."""
    wanted = MaterialCategory.CASTING if kind is InputKind.ALLOY else MaterialCategory.SAND
    names = {
        number: material
        for number, (category, material) in _table(run).items()
        if category is wanted and material is not None
    }
    if not names:
        return _UNKNOWN
    if wanted is MaterialCategory.SAND:
        of_bodies = {body.material_id for body in (_bodies(run) or {}).values()}
        names = {number: name for number, name in names.items() if number not in of_bodies} or names
    return _SEPARATOR.join(sorted(set(names.values())))


def _material_data(run: RunRecord) -> dict[tuple[bool, str], Mapping[str, Any]] | None:
    """The materials by name and the contacts, marked with ``True``, by their pair of materials."""
    given = _get_objects(run.provenance, "materials")
    if given is None:
        return None
    data = {}
    for material in given:
        alloy, mold = material.get("alloy_id"), material.get("mold_id")
        is_contact = material.get("kind") == "interface"
        name = f"{alloy} / {mold}" if is_contact else str(material.get("id"))
        data[is_contact, name] = material
    return data


type _Entries = dict[tuple[str, ...], dict[str, Any]]


def _entries(material: Mapping[str, Any] | None) -> _Entries | None:
    """The values of the entries of a material by property; ``None`` when not known."""
    given = _get_objects(material, "entries")
    if given is None:
        return None
    return {
        (
            str(entry.get("property")),
            *(str(entry[name]) for name in _QUALIFIERS if entry.get(name) is not None),
        ): {name: entry[name] for name in _ENTRY_VALUES if name in entry}
        for entry in given
    }


def _entry_inputs(
    kind: InputKind,
    name: str,
    first: Mapping[str, Any] | None,
    second: Mapping[str, Any] | None,
    decimal_point: str,
) -> Iterator[InputRow]:
    """The entries that differ; ``None`` for a contact that one of the runs does not have."""
    ours, theirs = _entries(first), _entries(second)
    missing = [
        _ABSENT if material is None else UNKNOWN_CELL if entries is None else _NOT_GIVEN
        for material, entries in ((first, ours), (second, theirs))
    ]
    if ours is None and theirs is None:
        yield InputRow(kind, missing[0], missing[1], name)
        return
    for key in dict.fromkeys((*(ours or {}), *(theirs or {}))):
        one, other = (ours or {}).get(key), (theirs or {}).get(key)
        if one is not None and other is not None and _same(one, other):
            continue
        cells = _entry_cells(one, other, decimal_point)
        yield InputRow(
            kind,
            missing[0] if one is None else cells[0],
            missing[1] if other is None else cells[1],
            " ".join((name, *key[1:])),
            key[0],
        )


def _entry_cells(
    first: dict[str, Any] | None, second: dict[str, Any] | None, decimal_point: str
) -> tuple[Cell, Cell]:
    """The values of an entry in both runs; the caller replaces the cell of a missing one.

    Two tables with the same number of points and the same range show their first other point.
    """
    one, other = first or second or {}, second or first or {}
    shows_at = not _same(one.get("at_temperature_k"), other.get("at_temperature_k"))
    raw = _raw_cell(decimal_point)

    def value_text(value: Any, unit: Any, digits: int) -> str:
        if unit == "K" and _is_number(value):
            return _celsius(value, decimal_point, digits)
        text = raw(value, digits).text
        return text if unit in (None, "1") else f"{text} {_unit_text(str(unit))}"

    def summary(entry: dict[str, Any], digits: int) -> Cell:
        unit, points = entry.get("unit"), _points(entry)
        if points:
            values = [value for _, value in points]
            low, high = (value_text(value, unit, digits) for value in (min(values), max(values)))
            return Cell(Word.RANGE, low, high, count=len(points))
        text = value_text(entry.get("value"), unit, digits)
        if shows_at and entry.get("at_temperature_k") is not None:
            text = f"{text} ({value_text(entry['at_temperature_k'], 'K', digits)})"
        return Cell(Word.TEXT, text)

    ours, theirs = _points(one), _points(other)
    number = next(
        (n for n, pair in enumerate(zip(ours, theirs, strict=False)) if not _same(*pair)), None
    )
    if number is None or summary(one, _DIGITS) != summary(other, _DIGITS):
        return _apart(one, other, summary)

    def point(entry: dict[str, Any], digits: int) -> Cell:
        at, value = _points(entry)[number]
        texts = value_text(at, "K", digits), value_text(value, entry.get("unit"), digits)
        return Cell(Word.POINT, ": ".join(texts), count=number + 1)

    return _apart(one, other, point)


def _points(entry: Mapping[str, Any]) -> list[tuple[float, float]]:
    """The points of a table, temperature and value; none for a single value."""
    at, values = (_number_list(entry.get(name)) for name in ("temperature_k", "values"))
    if at is _UNKNOWN or values is _UNKNOWN:
        return []
    return list(zip(at, values, strict=False))


# --- mold, conditions and settings ----------------------------------------------------------


def _sand_inputs(first: RunRecord, second: RunRecord, decimal_point: str) -> Iterator[InputRow]:
    def cell(pairs: list[list[float]], digits: int) -> Cell:
        sides = [length_m for pair in pairs for length_m in pair]
        return Cell(Word.TEXT, _lengths(sides, decimal_point, digits))

    asked = [_side_pairs(run, "sand_thickness_m") for run in (first, second)]
    yield from _rows(InputKind.SAND_THICKNESS, asked[0], asked[1], cell)
    cells = [_side_pairs(run, "sand_cells") for run in (first, second)]
    used = [
        pairs
        if pairs is _UNKNOWN
        else [
            [count * edge_m for count in pair]
            for pair, edge_m in zip(pairs, run.spacing_m, strict=True)
        ]
        for run, pairs in zip((first, second), cells, strict=True)
    ]
    yield from _rows(InputKind.SAND_USED, used[0], used[1], cell)
    above = [
        _get_optional_number(run.provenance, "domain", "generation", "mold_above_open_top_m")
        for run in (first, second)
    ]
    yield from _rows(
        InputKind.MOLD_ABOVE_TOP, above[0], above[1], _quantity("mm", decimal_point, m_to_mm)
    )


def _side_pairs(run: RunRecord, name: str) -> Any:
    """A value for the minimum and the maximum side of each axis."""
    pairs = _get(run.provenance, "domain", "generation", name)
    if (
        isinstance(pairs, list)
        and len(pairs) == len(_AXES)
        and all(isinstance(pair, list) and pair and all(map(_is_number, pair)) for pair in pairs)
    ):
        return pairs
    return _UNKNOWN


def _outer_inputs(first: Any, second: Any, decimal_point: str) -> Iterator[InputRow]:
    """The conditions on the outer faces. Without one no heat passes a side."""

    def cell(condition: Mapping[str, Any] | None, digits: int) -> Cell:
        if condition is None:
            return _NOT_GIVEN
        kind = condition.get("kind")
        if kind == "adiabatic":
            return Cell(Word.NO_HEAT)
        if kind == "symmetry_plane":
            return Cell(Word.SYMMETRY)
        held = _get_number(condition, "temperature_k")
        if kind == "prescribed_temperature" and held is not _UNKNOWN:
            return Cell(Word.HELD_AT, _celsius(held, decimal_point, digits))
        coefficient = _get_number(condition, "heat_transfer_coefficient_w_per_m2_k")
        around = _get_number(condition, "environment_temperature_k")
        if kind == "convection" and _UNKNOWN not in (coefficient, around):
            texts = (
                _quantity("W/(m²·K)", decimal_point)(coefficient, digits).text,
                _celsius(around, decimal_point, digits),
            )
            return Cell(Word.TEXT, _SEPARATOR.join(texts))
        return _raw_cell(decimal_point)(dict(condition), digits)

    sides = [_get(run, "outer", "sides") for run in (first, second)]
    given = {side for record in sides if isinstance(record, Mapping) for side in record}
    known = [side for side in _SIDES if side in given]
    if any(not isinstance(record, Mapping) for record in sides):
        known = known or [""]  # one row that says that no side is known
    for side in (*known, *sorted(given - set(known))):
        conditions = [
            _condition(record.get(side, {"kind": "adiabatic"}))
            if isinstance(record, Mapping)
            else _UNKNOWN
            for record in sides
        ]
        yield from _rows(InputKind.OUTER_SIDE, conditions[0], conditions[1], cell, side)
    metal = [_condition(_get(run, "outer", "open_metal")) for run in (first, second)]
    yield from _rows(InputKind.OPEN_METAL, metal[0], metal[1], cell)


def _condition(value: Any) -> Any:
    """A condition without its source, or ``None`` when none was given."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        return _UNKNOWN
    return {name: part for name, part in value.items() if name != "source"}


def _setting_inputs(first: Any, second: Any, decimal_point: str) -> Iterator[InputRow]:
    def times(values: Sequence[float], digits: int) -> Cell:
        if not values:
            return _NOT_GIVEN
        texts = [_number(value, decimal_point, digits) for value in values[:_LISTED_TIMES]]
        if len(values) <= _LISTED_TIMES:
            return Cell(Word.TEXT, f"{_SEPARATOR.join(texts)} s")
        last = _number(values[-1], decimal_point, digits)
        return Cell(Word.RANGE, f"{texts[0]} s", f"{last} s", count=len(values))

    a, b = _get(first, "settings"), _get(second, "settings")
    yield from _rows(
        InputKind.END_TIME,
        _get_number(a, "end_time_s"),
        _get_number(b, "end_time_s"),
        _quantity("s", decimal_point),
    )
    lists = [_number_list(_get(settings, "output_times_s")) for settings in (a, b)]
    for row in _rows(InputKind.OUTPUT_TIMES, lists[0], lists[1], times):
        if row.first == row.second and isinstance(lists[0], list) and isinstance(lists[1], list):
            number = next(n for n, pair in enumerate(zip(*lists, strict=True)) if not _same(*pair))
            row = _point_row(row.kind, lists[0][number], lists[1][number], number, decimal_point)
        yield row
    for kind, name in (
        (InputKind.STOP_WHEN_SOLID, "stop_when_solid"),
        (InputKind.LONG_STEPS, "long_mold_steps"),
    ):
        flags = [_get(settings, name) for settings in (a, b)]
        flags = [flag if isinstance(flag, bool) else _UNKNOWN for flag in flags]
        yield from _rows(kind, flags[0], flags[1], _flag_cell)
    yield from _time_step_inputs(first, second, decimal_point)
    names = {name for settings in (a, b) if isinstance(settings, Mapping) for name in settings}
    for name in sorted(names - set(_KNOWN_SETTINGS)):
        yield from _rows(
            InputKind.SETTING, _get(a, name), _get(b, name), _raw_cell(decimal_point), name
        )


def _point_row(
    kind: InputKind, first: float, second: float, number: int, decimal_point: str
) -> InputRow:
    def cell(value: float, digits: int) -> Cell:
        text = f"{_number(value, decimal_point, digits)} s"
        return Cell(Word.POINT, text, count=number + 1)

    return InputRow(kind, *_apart(first, second, cell))


def _number_list(value: Any) -> Any:
    return value if isinstance(value, list) and all(map(_is_number, value)) else _UNKNOWN


def _time_step_inputs(first: Any, second: Any, decimal_point: str) -> Iterator[InputRow]:
    """The time step as a share of the largest one, which follows from the materials and voxels.

    A file does not say whether the share or the step itself was given. Two steps that are the same
    share of their limits follow from the other inputs, so they are no difference of their own.
    """
    steps = []
    for run in (first, second):
        step = _get_number(run, "time_step", "time_step_s")
        share = _get_number(run, "time_step", "safety_factor")
        known = step is not _UNKNOWN and share is not _UNKNOWN
        steps.append([step, share] if known else _UNKNOWN)

    def cell(value: tuple[float, float], digits: int) -> Cell:
        step_s, share = value
        percent = _number(_PERCENT * share, decimal_point, digits)
        return Cell(Word.TEXT, f"{_number(step_s, decimal_point, digits)} s ({percent} %)")

    a, b = steps
    if a is not _UNKNOWN and b is not _UNKNOWN:
        shares = a[1], b[1]
        # Without heat flow there is no largest step and the share is 0.
        if _same(*shares) and shares[0] > 0.0:
            return
    yield from _rows(InputKind.TIME_STEP, a, b, cell)


def _thermocouple_inputs(
    first: RunRecord, second: RunRecord, decimal_point: str
) -> Iterator[InputRow]:
    def cell(position_m: tuple[float, float, float] | None, digits: int) -> Cell:
        if position_m is None:
            return _ABSENT
        texts = (_number(m_to_mm(value), decimal_point, digits) for value in position_m)
        return Cell(Word.TEXT, f"{_SEPARATOR.join(texts)} mm")

    ours, theirs = dict(first.thermocouples), dict(second.thermocouples)
    for name in dict.fromkeys((*ours, *theirs)):
        yield from _rows(
            InputKind.THERMOCOUPLE, ours.get(name), theirs.get(name), cell, subject=name
        )


def _program_inputs(first: Any, second: Any) -> Iterator[InputRow]:
    """How the domain was built, and which parts of the program did what beside the solver."""

    def alignment(node: Any) -> Any:
        kind = _get_text(node, "domain", "alignment", "kind")
        planes = _get_objects(node, "domain", "alignment", "planes")
        if kind is _UNKNOWN or planes is None:
            return _UNKNOWN
        parts = [
            f"{plane.get('axis')} = {plane.get('coordinate_m')} m ({plane.get('placement')})"
            for plane in planes
        ]
        return _SEPARATOR.join((str(kind), *parts))

    def corrected(node: Any) -> Any:
        area = _get(node, "domain", "generation", "contact_area")
        return None if area is None else _get_text(area, "version")

    def version(value: str | None, digits: int) -> Cell:
        return Cell(Word.NO) if value is None else _text_cell(value, digits)

    def observers(node: Any) -> Any:
        given = _get(node, "observers")
        return _SEPARATOR.join(sorted(given)) if isinstance(given, Mapping) else _UNKNOWN

    yield from _rows(InputKind.GRID_PLACEMENT, alignment(first), alignment(second), _text_cell)
    limits = [_get_number(run, "domain", "generation", "max_cells") for run in (first, second)]
    yield from _rows(
        InputKind.MAX_VOXELS, limits[0], limits[1], lambda value, _: Cell(Word.TEXT, str(value))
    )
    yield from _rows(InputKind.CONTACT_AREA, corrected(first), corrected(second), version)
    yield from _rows(InputKind.OBSERVERS, observers(first), observers(second), _text_cell)
    for kind, names in (
        (InputKind.UPDATE_STEP, ("solver", "update_step")),
        (InputKind.GRID_VERSION, ("domain", "generator", "version")),
    ):
        yield from _rows(kind, _get_text(first, *names), _get_text(second, *names), _text_cell)
