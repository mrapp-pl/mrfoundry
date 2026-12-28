"""Read and write the inputs of a gating calculation as a TOML file.

:func:`read_gating_input_file` reads and checks one file. The :class:`GatingInputFile` it returns
gives the :class:`~mrfoundry.workflow.gating.GatingInputs` of
:func:`~mrfoundry.workflow.gating.calculate_gating`. :func:`write_gating_input_file` writes such a
content to a file that reads back to the same values. The casting mesh is not in the file, and
nothing is stored in the project. The file can name the mold top that its levels were entered for,
but the calculation always uses that of the project.

Format
------

The keys are the fields of :class:`~mrfoundry.workflow.gating.GatingInputs`, whose docstrings
define them. Every quantity is in the SI unit that its key ends with; ``loss_coefficient``, the
gating ratio, ``flow_split`` and ``filter_to_choke_ratio`` have no unit. ``...`` stands for a
number: this module holds no example value, so that none is copied into a calculation. ::

    # Keys without a table come first, as TOML requires.
    gate_level_m = ...                  # optional, see below
    metal_level_m = ...
    mold_top = [..., ..., ...]          # optional: the mold top of the two levels, see below
    gating_mass_kg = ...                # may be 0
    mold_class = "sand"                 # or "permanent"
    riser_volumes_m3 = [..., ...]       # optional: leave out without risers
    flow_split = [..., ...]             # optional: one fraction per ingate, adding up to 1

    [density_liquid_kg_per_m3]          # a sourced value, see below
    value = ...
    source_keys = ["AuthorYear"]

    [density_solid_kg_per_m3]           # a sourced value
    [gravity_m_per_s2]                  # a sourced value

    [loss_coefficient]                  # mu
    value = ...
    source_keys = ["AuthorYear"]
    valid_range = { min = ..., max = ... }  # optional; both bounds are needed
    effective_head_method = "fill_profile"  # optional; or "two_heights", "other"

    [pour_time.sqrt_mass]               # exactly one of the three pour time tables
    coefficient_s_per_sqrt_kg = { value = ..., source_keys = ["AuthorYear"] }
    mass_basis = "gross_poured"         # or "casting"

    [pour_time.chart]
    mass_kg = [..., ...]                # strictly increasing, at least two points
    pour_time_s = [..., ...]            # as many points as mass_kg
    mass_basis = "casting"              # or "gross_poured"
    source_keys = ["AuthorYear"]

    [pour_time.manual]
    pour_time_s = ...

    [gating_ratio]
    ratio = [..., ..., ...]             # sprue bottom : runner : ingates in total
    system_type = "unpressurized"       # or "pressurized", "naturally_pressurized"
    source_keys = ["AuthorYear"]

    [velocity_limit]
    velocity_limit_m_per_s = { value = ..., source_keys = ["AuthorYear"] }
    verified = false                    # true needs source keys

    [[ingates]]                         # one table per ingate, at least one
    point_m = [..., ..., ...]           # model coordinates
    area_m2 = ...                       # optional: for every ingate or for none

    [filters]                           # optional: leave out without a filter
    count = ...                         # a whole number
    capacity_kg_per_m2 = { value = ..., source_keys = ["AuthorYear"] }     # one of these two
    filter_to_choke_ratio = { value = ..., source_keys = ["AuthorYear"] }  # or both

A *sourced value* is a table with ``value`` and ``source_keys``, written as a table of its own or
inline. ``source_keys`` may be empty or left out: the value is then accepted and the calculation
gives its ``missing_source`` warning. Whether a key is in a bibliography is not checked here.

The gate level is the one missing value that is not an error:
:attr:`GatingInputFile.gate_level_m` is then ``None``, and the caller has to give a level to
:meth:`GatingInputFile.to_inputs`. No other value is filled in. ``riser_volumes_m3``,
``flow_split``, ``filters``, ``valid_range``, ``effective_head_method`` and ``area_m2`` may be
left out because ``GatingInputs`` itself does not require them. ``effective_head_method`` says how
the effective heads behind ``mu`` were obtained; without it, or with another method than
``fill_profile``, the calculation gives a warning.

The two levels are heights along the mold top. ``mold_top`` is the direction they were entered for:
a unit vector in model coordinates that points to the mold top, such as ``[0.0, 0.0, 1.0]`` for +Z.
It is no input of the calculation and changes no level. The caller compares it with the mold top of
the project (:func:`same_mold_top`) and does not use the levels for another one without a word.
Without the key nothing is known about the levels, and nothing can be compared.

What is checked where
---------------------

This module checks the form of the file: unknown and missing keys, types, words that are not one
of the choices, NaN and infinity, more than one pour time method, areas for only some ingates, the
points of the chart, the order of the validity range and that ``mold_top`` is a unit vector. It
stops at the first problem and raises :class:`GatingInputFileError`, which names the file and the
key; entries of a list are counted from 1, as in ``ingates[2].point_m``.

The calculation checks what the numbers mean, for example that a density is positive, that the
ratio agrees with its system type or that the flow split has one fraction per ingate. This module
has no formula and does not repeat those checks. An error of the calculation is a ``ValueError``
that does not name the file, so the caller adds it. When a pour time chart does not cover the mass,
the calculation stops before the choke and does not check the inputs of the steps that are left out
(:mod:`mrfoundry.workflow.gating` lists them). This module does not import Qt.

Writing
-------

The writer reads its own text back before it touches the file, so it writes nothing that the
reader refuses or reads as another value. Every number is written with all the digits it needs. A
file is written as a whole: comments and the order of the keys of a file it replaces are lost.
"""

from __future__ import annotations

import itertools
import json
import math
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast, get_args

from mrfoundry.app.toml_table import TomlFileError, TomlTable
from mrfoundry.core.profile import (
    POUR_TIME_UNIT,
    EffectiveHeadMethod,
    MassBasis,
    MoldClass,
    SystemType,
)
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.tomlfile import load_toml_file
from mrfoundry.core.units import format_significant
from mrfoundry.core.validity import ValidityRange
from mrfoundry.project import UNIT_LENGTH_TOLERANCE, MoldOrientation
from mrfoundry.workflow import (
    ChartPourTime,
    FilterInput,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    PourTimeInput,
    PourTimeMethod,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
)

__all__ = [
    "GatingInputFile",
    "GatingInputFileError",
    "read_gating_input_file",
    "same_mold_top",
    "write_gating_input_file",
]


class GatingInputFileError(TomlFileError):
    """A gating input file cannot be read or written, or a value in it is missing or not valid."""


@dataclass(frozen=True, kw_only=True)
class GatingInputFile:
    """The checked content of a gating input file.

    Attributes:
        path: The file it was read from, or is to be written to.
        gate_level_m: The reference gate level, or ``None`` when the file does not give it.
        mold_top: The mold top that the levels were entered for, or ``None`` when the file does not
            name it. :meth:`to_inputs` does not look at it: the caller compares it with the mold
            top it calculates for.

    The other attributes are the fields of the same name of
    :class:`~mrfoundry.workflow.gating.GatingInputs`.
    """

    path: Path
    gate_level_m: float | None
    metal_level_m: float
    density_liquid_kg_per_m3: SourcedValue
    density_solid_kg_per_m3: SourcedValue
    gating_mass_kg: float
    loss_coefficient: LossCoefficientInput
    gravity_m_per_s2: SourcedValue
    mold_class: str
    pour_time: PourTimeInput
    gating_ratio: GatingRatioInput
    velocity_limit: VelocityLimitInput
    ingates: tuple[IngateInput, ...]
    riser_volumes_m3: tuple[float, ...]
    flow_split: tuple[float, ...] | None
    filters: FilterInput | None
    mold_top: MoldOrientation | None = None

    def to_inputs(self, *, gate_level_if_absent_m: float | None = None) -> GatingInputs:
        """Return the inputs of the calculation.

        Args:
            gate_level_if_absent_m: The gate level for a file that gives none. It never replaces
                the level of the file. A caller that uses it should say where it comes from.

        Raises:
            GatingInputFileError: Neither the file nor the caller gives a gate level.
        """
        gate_level = self.gate_level_m if self.gate_level_m is not None else gate_level_if_absent_m
        if gate_level is None:
            raise GatingInputFileError(self.path, "gate_level_m: missing, and no other level given")
        return GatingInputs(
            gate_level_m=gate_level,
            metal_level_m=self.metal_level_m,
            density_liquid_kg_per_m3=self.density_liquid_kg_per_m3,
            density_solid_kg_per_m3=self.density_solid_kg_per_m3,
            gating_mass_kg=self.gating_mass_kg,
            loss_coefficient=self.loss_coefficient,
            gravity_m_per_s2=self.gravity_m_per_s2,
            mold_class=self.mold_class,
            pour_time=self.pour_time,
            gating_ratio=self.gating_ratio,
            velocity_limit=self.velocity_limit,
            ingates=self.ingates,
            riser_volumes_m3=self.riser_volumes_m3,
            flow_split=self.flow_split,
            filters=self.filters,
        )


def same_mold_top(first: MoldOrientation, second: MoldOrientation) -> bool:
    """Whether two mold tops are the same direction, or differ only by rounding.

    The tolerance is the one within which the project takes the length of a direction as 1.
    """
    return math.dist(first.up, second.up) <= UNIT_LENGTH_TOLERANCE


def read_gating_input_file(path: Path) -> GatingInputFile:
    """Read and check the gating input file at ``path``; the module docstring has the format.

    Raises:
        GatingInputFileError: The file cannot be read, is not valid TOML, or has a key or a value
            that is missing, unknown or not valid.
    """
    return _content(path, load_toml_file(path, GatingInputFileError))


def _content(path: Path, values: Mapping[str, object]) -> GatingInputFile:
    """Check the parsed content of the file at ``path``."""
    root = TomlTable(path, "", values, GatingInputFileError)
    root.only_keys(
        "gate_level_m",
        "metal_level_m",
        "mold_top",
        "density_liquid_kg_per_m3",
        "density_solid_kg_per_m3",
        "gating_mass_kg",
        "loss_coefficient",
        "gravity_m_per_s2",
        "mold_class",
        "pour_time",
        "gating_ratio",
        "velocity_limit",
        "ingates",
        "riser_volumes_m3",
        "flow_split",
        "filters",
    )
    return GatingInputFile(
        path=path,
        gate_level_m=root.number("gate_level_m") if root.has("gate_level_m") else None,
        metal_level_m=root.number("metal_level_m"),
        density_liquid_kg_per_m3=root.sourced_value("density_liquid_kg_per_m3"),
        density_solid_kg_per_m3=root.sourced_value("density_solid_kg_per_m3"),
        gating_mass_kg=root.number("gating_mass_kg"),
        loss_coefficient=_loss_coefficient(root.table("loss_coefficient")),
        gravity_m_per_s2=root.sourced_value("gravity_m_per_s2"),
        mold_class=root.choice("mold_class", get_args(MoldClass)),
        pour_time=_pour_time(root.table("pour_time")),
        gating_ratio=_gating_ratio(root.table("gating_ratio")),
        velocity_limit=_velocity_limit(root.table("velocity_limit")),
        ingates=_ingates(root),
        riser_volumes_m3=(root.numbers("riser_volumes_m3") if root.has("riser_volumes_m3") else ()),
        flow_split=root.numbers("flow_split") if root.has("flow_split") else None,
        filters=_filters(root.table("filters")) if root.has("filters") else None,
        mold_top=_mold_top(root) if root.has("mold_top") else None,
    )


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

_HEADER: Final = "# Inputs of a gating calculation (mrFOUNDRY). Every quantity is in SI units."


def write_gating_input_file(content: GatingInputFile) -> None:
    """Write ``content`` to ``content.path``, replacing the file.

    :func:`read_gating_input_file` then gives the same values back. The file is replaced only
    once the new one is complete; an error leaves it as it was.

    Raises:
        GatingInputFileError: The file cannot be written, or the format cannot hold a value of
            ``content`` (for example NaN, an area for only some ingates or a source key with a
            blank).
    """
    # Imported here: only the writer needs it, and it brings in the report.
    from mrfoundry.app.report_export import write_report_bytes

    path = content.path
    text = _text(content)
    if _content(path, tomllib.loads(text)) != content:
        raise GatingInputFileError(path, "a value would not be read back as it is")
    try:
        write_report_bytes(path, text.encode("utf-8"), error_prefix="")
    except UnicodeEncodeError as error:
        raise GatingInputFileError(path, "a source key is not valid text") from error
    except (OSError, ValueError) as error:  # ValueError: a NUL character in the path
        reason = (error.strerror if isinstance(error, OSError) else None) or str(error)
        raise GatingInputFileError(path, f"cannot write file: {reason}") from error


def _text(content: GatingInputFile) -> str:
    """The TOML text of ``content``."""
    lines = [_HEADER, ""]
    if content.gate_level_m is not None:
        lines.append(f"gate_level_m = {_number(content.gate_level_m)}")
    lines.append(f"metal_level_m = {_number(content.metal_level_m)}")
    if content.mold_top is not None:
        lines.append(f"mold_top = {_numbers(content.mold_top.up)}")
    lines += [
        f"gating_mass_kg = {_number(content.gating_mass_kg)}",
        f"mold_class = {_string(content.mold_class)}",
    ]
    if content.riser_volumes_m3:
        lines.append(f"riser_volumes_m3 = {_numbers(content.riser_volumes_m3)}")
    if content.flow_split is not None:
        lines.append(f"flow_split = {_numbers(content.flow_split)}")
    lines += [
        f"density_liquid_kg_per_m3 = {_sourced(content.density_liquid_kg_per_m3)}",
        f"density_solid_kg_per_m3 = {_sourced(content.density_solid_kg_per_m3)}",
        f"gravity_m_per_s2 = {_sourced(content.gravity_m_per_s2)}",
    ]

    mu = content.loss_coefficient
    lines += ["", "[loss_coefficient]", f"value = {_number(mu.value)}", _source_line(mu)]
    if mu.valid_range is not None:
        low, high = _number(mu.valid_range.min), _number(mu.valid_range.max)
        lines.append(f"valid_range = {{ min = {low}, max = {high} }}")
    if mu.effective_head_method is not None:
        lines.append(f"effective_head_method = {_string(mu.effective_head_method)}")

    lines += ["", *_pour_time_lines(content.pour_time)]
    ratio = content.gating_ratio
    lines += [
        "",
        "[gating_ratio]",
        f"ratio = {_numbers(ratio.ratio)}",
        f"system_type = {_string(ratio.system_type)}",
        _source_line(ratio),
        "",
        "[velocity_limit]",
        f"velocity_limit_m_per_s = {_sourced(content.velocity_limit.velocity_limit_m_per_s)}",
        f"verified = {'true' if content.velocity_limit.verified else 'false'}",
    ]
    for ingate in content.ingates:
        lines += ["", "[[ingates]]", f"point_m = {_numbers(ingate.point_m)}"]
        if ingate.area_m2 is not None:
            lines.append(f"area_m2 = {_number(ingate.area_m2)}")
    filters = content.filters
    if filters is not None:
        lines += ["", "[filters]", f"count = {filters.count}"]
        if filters.capacity_kg_per_m2 is not None:
            lines.append(f"capacity_kg_per_m2 = {_sourced(filters.capacity_kg_per_m2)}")
        if filters.filter_to_choke_ratio is not None:
            lines.append(f"filter_to_choke_ratio = {_sourced(filters.filter_to_choke_ratio)}")
    return "\n".join(lines) + "\n"


def _pour_time_lines(pour_time: PourTimeInput) -> list[str]:
    match pour_time:
        case SqrtMassPourTime():
            return [
                f"[pour_time.{PourTimeMethod.SQRT_MASS}]",
                f"coefficient_s_per_sqrt_kg = {_sourced(pour_time.coefficient_s_per_sqrt_kg)}",
                f"mass_basis = {_string(pour_time.mass_basis)}",
            ]
        case ChartPourTime():
            return [
                f"[pour_time.{PourTimeMethod.CHART}]",
                f"mass_kg = {_numbers(pour_time.chart.x)}",
                f"pour_time_s = {_numbers(pour_time.chart.y)}",
                f"mass_basis = {_string(pour_time.mass_basis)}",
                _source_line(pour_time),
            ]
        case ManualPourTime():
            return [
                f"[pour_time.{PourTimeMethod.MANUAL}]",
                f"pour_time_s = {_number(pour_time.pour_time_s)}",
            ]


def _number(value: float) -> str:
    """The shortest text that reads back to the same float (``nan`` and ``inf`` are TOML too)."""
    return repr(float(value))


def _numbers(values: Sequence[float]) -> str:
    return f"[{', '.join(_number(value) for value in values)}]"


def _string(text: str) -> str:
    """A TOML basic string: the escapes of JSON, and DEL, which only TOML does not allow as is."""
    return json.dumps(str(text), ensure_ascii=False).replace("\x7f", "\\u007f")


def _strings(texts: Sequence[str]) -> str:
    return f"[{', '.join(_string(text) for text in texts)}]"


def _source_line(value: LossCoefficientInput | ChartPourTime | GatingRatioInput) -> str:
    return f"source_keys = {_strings(value.source_keys)}"


def _sourced(value: SourcedValue) -> str:
    keys = _strings(value.source_keys)
    return f"{{ value = {_number(value.value)}, source_keys = {keys} }}"


# ---------------------------------------------------------------------------
# Parts of the file
# ---------------------------------------------------------------------------


def _mold_top(root: TomlTable) -> MoldOrientation:
    up = root.three_numbers("mold_top")
    length = math.hypot(*up)
    if abs(length - 1.0) > UNIT_LENGTH_TOLERANCE:  # as MoldOrientation checks it
        shown = format_significant(length, 12)
        raise root.error("mold_top", f"must be a unit vector, not one of length {shown}")
    return MoldOrientation(up=up)


def _loss_coefficient(table: TomlTable) -> LossCoefficientInput:
    table.only_keys("value", "source_keys", "valid_range", "effective_head_method")
    valid_range = None
    if table.has("valid_range"):
        bounds = table.table("valid_range")
        bounds.only_keys("min", "max")
        low, high = bounds.number("min"), bounds.number("max")
        if low > high:
            raise bounds.error("min", f"{low} is greater than max, {high}")
        valid_range = ValidityRange(min=low, max=high, unit="1")
    head_method = None
    if table.has("effective_head_method"):
        head_method = cast(
            EffectiveHeadMethod,
            table.choice("effective_head_method", get_args(EffectiveHeadMethod)),
        )
    return LossCoefficientInput(
        value=table.number("value"),
        source_keys=table.source_keys(),
        valid_range=valid_range,
        effective_head_method=head_method,
    )


def _pour_time(table: TomlTable) -> PourTimeInput:
    methods = tuple(PourTimeMethod)
    table.only_keys(*methods)
    given = [method for method in methods if table.has(method)]
    if len(given) != 1:
        found = f"found {' and '.join(given)}" if given else "found none"
        raise table.error(None, f"give exactly one method of {', '.join(methods)}; {found}")
    method = table.table(given[0])
    match given[0]:
        case PourTimeMethod.SQRT_MASS:
            method.only_keys("coefficient_s_per_sqrt_kg", "mass_basis")
            return SqrtMassPourTime(
                coefficient_s_per_sqrt_kg=method.sourced_value("coefficient_s_per_sqrt_kg"),
                mass_basis=method.choice("mass_basis", get_args(MassBasis)),
            )
        case PourTimeMethod.CHART:
            method.only_keys("mass_kg", "pour_time_s", "mass_basis", "source_keys")
            return ChartPourTime(
                chart=_chart(method),
                mass_basis=method.choice("mass_basis", get_args(MassBasis)),
                source_keys=method.source_keys(),
            )
        case PourTimeMethod.MANUAL:
            method.only_keys("pour_time_s")
            return ManualPourTime(pour_time_s=method.number("pour_time_s"))


def _chart(table: TomlTable) -> PiecewiseLinearTable:
    masses, times = table.numbers("mass_kg"), table.numbers("pour_time_s")
    if len(masses) < 2:
        raise table.error("mass_kg", f"needs at least 2 points, not {len(masses)}")
    if len(times) != len(masses):
        raise table.error("pour_time_s", f"has {len(times)} points, but mass_kg has {len(masses)}")
    for number, (before, after) in enumerate(itertools.pairwise(masses), start=2):
        if after <= before:
            raise table.error(
                f"mass_kg[{number}]", f"{after} is not above the point before it, {before}"
            )
    try:
        return PiecewiseLinearTable.from_points(masses, times, x_unit="kg", y_unit=POUR_TIME_UNIT)
    except ValueError as error:  # what is left: two points too far apart for a float
        raise table.error("mass_kg", "the points are too far apart to interpolate") from error


def _gating_ratio(table: TomlTable) -> GatingRatioInput:
    table.only_keys("ratio", "system_type", "source_keys")
    return GatingRatioInput(
        ratio=table.three_numbers("ratio"),
        system_type=table.choice("system_type", get_args(SystemType)),
        source_keys=table.source_keys(),
    )


def _velocity_limit(table: TomlTable) -> VelocityLimitInput:
    table.only_keys("velocity_limit_m_per_s", "verified")
    return VelocityLimitInput(
        velocity_limit_m_per_s=table.sourced_value("velocity_limit_m_per_s"),
        verified=table.boolean("verified"),
    )


def _ingates(root: TomlTable) -> tuple[IngateInput, ...]:
    tables = root.tables("ingates")
    if not tables:
        raise root.error("ingates", "needs at least one ingate")
    for table in tables:
        table.only_keys("point_m", "area_m2")
    if any(table.has("area_m2") for table in tables):
        for table in tables:
            if not table.has("area_m2"):
                raise table.error(
                    "area_m2",
                    "missing, but another ingate has it; give an area for every ingate or for none",
                )
    return tuple(
        IngateInput(
            point_m=table.three_numbers("point_m"),
            area_m2=table.number("area_m2") if table.has("area_m2") else None,
        )
        for table in tables
    )


def _filters(table: TomlTable) -> FilterInput:
    criteria = ("capacity_kg_per_m2", "filter_to_choke_ratio")
    table.only_keys("count", *criteria)
    if not any(table.has(key) for key in criteria):
        raise table.error(None, f"give at least one of {' and '.join(criteria)}")
    capacity, ratio = (table.sourced_value(key) if table.has(key) else None for key in criteria)
    return FilterInput(
        count=table.whole_number("count"), capacity_kg_per_m2=capacity, filter_to_choke_ratio=ratio
    )
