"""Read and write the inputs of a solidification run as a TOML file.

:func:`read_solidification_input_file` reads and checks one file, and
:func:`write_solidification_input_file` writes such a content to a file that reads back to the
same values. :meth:`SolidificationInputFile.load_bodies` reads the models of the bodies that the
file names, and :meth:`SolidificationInputFile.to_inputs` gives the
:class:`~mrfoundry.workflow.SolidificationInputs` of
:func:`~mrfoundry.workflow.run_solidification`. :func:`missing_inputs` names everything that is
still missing, before any long work. ``mrf solidify`` uses them, and a window can.

Format
------

The keys are the fields of :class:`~mrfoundry.workflow.SolidificationInputs` and
:class:`~mrfoundry.solid.RunSettings`, whose docstrings define them. Every quantity is in the SI
unit that its key ends with. ``...`` stands for a number: this module holds no example value, so
that none is copied into a calculation. ::

    # Keys without a table come first, as TOML requires.
    end_time_s = ...                    # the run ends at this simulated time at the latest
    stop_when_solid = true              # optional: false goes on to end_time_s; true if left out
    output_times_s = [..., ...]         # optional: times at which the fields are stored as well
    safety_factor = ...                 # optional: share of the largest possible time step
    time_step_s = ...                   # optional: the time step itself, instead of the share

    alloy_id = "..."                    # optional: the alloy of the project
    sand_material = "..."               # id of a material of the profile
    mold_type = "..."                   # optional: for profile values that depend on it
    pour_temperature_k = { value = ..., source_keys = ["AuthorYear"] }  # optional: the profile
    mold_temperature_k = { value = ..., source_keys = ["AuthorYear"] }  # optional: the profile
    sand_thickness_m = ...              # or [[x_min, x_max], [y_min, y_max], [z_min, z_max]]
    spacing_m = ...                     # optional: voxel edge; without it: chosen automatically
    thinnest_wall_m = ...               # optional: a known wall, instead of the estimate

    open_casting_top = false            # optional: whether the top of the casting is open
    up = [..., ..., ...]                # optional: for open tops; the mold top of the project
    mold_above_open_top_m = ...         # optional: 0 for a mold that ends level with the top

    [[bodies]]                          # optional: one table for each body besides the casting
    name = "riser 1"
    role = "riser"                      # or "gating", "chill", "sleeve", "core"
    file = "riser.stl"                  # STL or STEP, in the coordinates of the casting
    unit = "mm"                         # required for an STL, which has no unit; or "cm", "m", "in"
    material = "..."                    # for a chill, a sleeve and a core; not for metal
    open_top = true                     # optional: for a riser or gating

    [outer.open_metal]                  # required with an open top
    kind = "convection"                 # or "adiabatic", which has no other key
    heat_transfer_coefficient_w_per_m2_k = ...
    environment_temperature_k = ...
    source = "AuthorYear"               # optional; without it the run warns

    [outer.sides.x_min]                 # optional: one table for each side, or "outside"
    kind = "symmetry_plane"             # or "convection", "adiabatic"

    [[thermocouples]]                   # optional
    name = "center"
    position_m = [..., ..., ...]

The path of a body is relative to the folder of the input file. The side ``outside`` is the wall
of the mold beside the shaft above an open top.

Whatever the file leaves out and the project or the profile does not give is named by
:func:`missing_inputs`; nothing is filled in. Only ``stop_when_solid`` differs from the function:
it is true when left out, which changes no freezing time.

What is checked where
---------------------

This module checks the form of the file: unknown keys, types, words that are not one of the
choices, NaN and infinity, and the settings of the run. It stops at the first problem and raises
:class:`SolidificationInputFileError`, which names the file and the key; entries of a list are
counted from 1. The workflow checks what the values mean. This module does not import Qt.

Writing
-------

The writer reads its own text back before it touches the file, so it writes nothing that the
reader refuses or reads as another value. Every number is written with all the digits it needs.

A file is written as a whole: **the comments, the order of the keys and the layout of a file it
replaces are lost.** A caller that replaces a file of the user has to say so first.

A value that is not given is left out, never filled in. ``stop_when_solid``, ``open_casting_top``
and the ``open_top`` of a body are left out as well when they have the value that the reader takes
without them. A convection whose source is ``TODO(source)`` is written without ``source``, and a
sourced value without keys with empty ``source_keys``, so both give the same warning as before.

A body file in the folder of the input file, or below it, is written relative to that folder, with
forward slashes, so the folder can be moved as a whole. Any other body file, also one on another
drive, is written with its absolute path. The comparison is by the names in the two paths: links
are not followed and ``..`` is not resolved, so a file that was read as ``../riser.stl`` is
written like that again as long as the input file stays in its folder. Written to the folder above,
it becomes ``old_folder/../riser.stl``, which needs the old folder to exist on Linux and macOS. A
relative path in the content counts from the working directory, as everywhere in Python.

``mrf-solid`` is imported with a clear message when it is missing from the installation.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Final

from mrfoundry.app.path_checks import path_exists
from mrfoundry.app.toml_table import TomlFileError, TomlTable
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.core.profile import ProfileResolver
from mrfoundry.core.tomlfile import load_toml_file
from mrfoundry.core.units import LENGTH_UNITS
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.project import AnalysisWarning, LoadedProject
from mrfoundry.workflow import (
    BodyRole,
    MissingInputsError,
    MoldAssemblyBody,
    SolidificationInputs,
    SourcedValue,
    import_casting_model,
    prepare_solidification,
)

try:
    from mrfoundry.solid import (
        Adiabatic,
        Convection,
        OuterConditions,
        RunSettings,
        Side,
        SymmetryPlane,
        Thermocouple,
    )
except ImportError as error:
    raise ImportError(
        f"the solidification simulation needs the package mrf-solid ({error})", name="mrf-solid"
    ) from error

__all__ = [
    "BodyFile",
    "LoadedBodies",
    "SolidificationInputFile",
    "SolidificationInputFileError",
    "missing_inputs",
    "read_solidification_input_file",
    "write_solidification_input_file",
]

type SandThickness = float | tuple[tuple[float, float], ...]
type FileCondition = Adiabatic | Convection | SymmetryPlane

_BODY_ROLES: Final = tuple(role.value for role in BodyRole if role is not BodyRole.CASTING)

_SETTING_KEYS: Final = ("output_times_s", "safety_factor", "time_step_s")

_LISTS: Final = ("bodies", "thermocouples")

_ROOT_KEYS: Final = (
    "end_time_s",
    "stop_when_solid",
    *_SETTING_KEYS,
    "alloy_id",
    "sand_material",
    "mold_type",
    "pour_temperature_k",
    "mold_temperature_k",
    "sand_thickness_m",
    "spacing_m",
    "thinnest_wall_m",
    "open_casting_top",
    "up",
    "mold_above_open_top_m",
    "outer",
    *_LISTS,
)

_ANY_END_TIME_S: Final = 1.0
"""Stands for a missing end time while the other inputs are checked; no run is made with it."""


class SolidificationInputFileError(TomlFileError):
    """A solidification input file cannot be read or written, or a value in it is missing or not
    valid."""


@dataclass(frozen=True)
class BodyFile:
    """One ``[[bodies]]`` table. ``unit`` is ``None`` when the file gives none."""

    name: str
    role: BodyRole
    path: Path
    unit: str | None
    material: str | None
    open_top: bool


@dataclass(frozen=True, eq=False)
class LoadedBodies:
    """The bodies with their surfaces, and the warnings of their import with the body's name."""

    bodies: tuple[MoldAssemblyBody, ...]
    warnings: tuple[AnalysisWarning, ...]


@dataclass(frozen=True, kw_only=True)
class SolidificationInputFile:
    """The checked content of a solidification input file; ``None`` means not given.

    ``path`` is the file it was read from, or is to be written to. The other attributes
    are the keys of the file.
    """

    path: Path
    end_time_s: float | None
    stop_when_solid: bool
    output_times_s: tuple[float, ...]
    safety_factor: float | None
    time_step_s: float | None
    alloy_id: str | None
    sand_material: str | None
    mold_type: str | None
    pour_temperature_k: SourcedValue | None
    mold_temperature_k: SourcedValue | None
    sand_thickness_m: SandThickness | None
    spacing_m: float | None
    thinnest_wall_m: float | None
    open_casting_top: bool
    up: tuple[float, float, float] | None
    mold_above_open_top_m: float | None
    bodies: tuple[BodyFile, ...]
    outer: OuterConditions | None
    thermocouples: tuple[Thermocouple, ...]

    def load_bodies(self, registry: ReaderRegistry) -> LoadedBodies:
        """Read the model of every body.

        Raises:
            SolidificationInputFileError: a model cannot be read, or an STL has no ``unit``.
        """
        bodies: list[MoldAssemblyBody] = []
        warnings: list[AnalysisWarning] = []
        for number, body in enumerate(self.bodies, start=1):
            key = f"bodies[{number}]"
            try:
                if body.unit is None and not registry.reader_for(body.path).declares_units:
                    raise SolidificationInputFileError(
                        self.path,
                        f"{key}.unit: missing; {body.path.name} carries no length unit, so give "
                        f"one of {', '.join(LENGTH_UNITS)}",
                    )
                imported = import_casting_model(body.path, body.unit, registry=registry)
            except FileNotFoundError as error:
                raise SolidificationInputFileError(
                    self.path, f"{key}.file: file not found: {body.path}"
                ) from error
            except (OSError, ModelImportError) as error:
                raise SolidificationInputFileError(self.path, f"{key}.file: {error}") from error
            # With the form that a results file can hold: a quantity, and no name of a model file.
            warnings += [
                AnalysisWarning(
                    code=warning.code.value,
                    message=f"{body.name}: "
                    + warning.message.replace(body.path.name, "the model file"),
                    quantity="import",
                )
                for warning in imported.warnings
            ]
            bodies.append(
                MoldAssemblyBody(
                    body.name, body.role, imported.mesh, body.material, open_top=body.open_top
                )
            )
        return LoadedBodies(tuple(bodies), tuple(warnings))

    def to_inputs(self, bodies: Sequence[MoldAssemblyBody]) -> SolidificationInputs:
        """Return the inputs of the run with the loaded ``bodies``.

        Raises:
            SolidificationInputFileError: the file has no end time.
        """
        if self.end_time_s is None:
            raise SolidificationInputFileError(self.path, "end_time_s: missing")
        return self._inputs(bodies, self._settings(self.end_time_s))

    def _settings(self, end_time_s: float) -> RunSettings:
        return RunSettings(
            end_time_s=end_time_s,
            output_times_s=self.output_times_s,
            safety_factor=self.safety_factor,
            time_step_s=self.time_step_s,
            stop_when_solid=self.stop_when_solid,
        )

    def _inputs(
        self, bodies: Sequence[MoldAssemblyBody], settings: RunSettings
    ) -> SolidificationInputs:
        return SolidificationInputs(
            settings=settings,
            alloy_id=self.alloy_id,
            sand_material=self.sand_material,
            pour_temperature_k=self.pour_temperature_k,
            mold_temperature_k=self.mold_temperature_k,
            sand_thickness_m=self.sand_thickness_m,
            bodies=bodies,
            mold_type=self.mold_type,
            spacing_m=self.spacing_m,
            thinnest_wall_m=self.thinnest_wall_m,
            outer=self.outer,
            thermocouples=self.thermocouples,
            open_casting_top=self.open_casting_top,
            up=self.up,
            mold_above_open_top_m=self.mold_above_open_top_m,
        )


class _InputsComplete(Exception):
    """Ends the check of the inputs before the work begins."""


def _end_the_check() -> None:
    raise _InputsComplete


def missing_inputs(
    project: LoadedProject,
    given: SolidificationInputFile,
    bodies: Sequence[MoldAssemblyBody],
    *,
    registry: ReaderRegistry,
    resolver: ProfileResolver | None,
) -> tuple[str, ...]:
    """One line for everything that the file, the project and the profile leave out.

    It takes the checks of :func:`~mrfoundry.workflow.prepare_solidification` and stops before
    the model is read, so it is quick. A heat transfer coefficient between two materials that is
    missing alone is found only when the domain is built: only materials that touch need one.

    Raises:
        ValueError: an input cannot be used.
    """
    missing: tuple[str, ...] = ()
    settings = RunSettings(end_time_s=_ANY_END_TIME_S)
    try:
        prepare_solidification(
            project,
            given._inputs(bodies, settings),
            registry=registry,
            resolver=resolver,
            check_cancelled=_end_the_check,
        )
    except _InputsComplete:
        pass
    except MissingInputsError as error:
        missing = error.missing
    if given.end_time_s is None:
        end = "end_time_s: the simulated time at which the run ends at the latest"
        missing = (end, *missing)
    return missing


def read_solidification_input_file(path: Path) -> SolidificationInputFile:
    """Read and check the solidification input file at ``path``; the module docstring has the
    format.

    Raises:
        SolidificationInputFileError: The file cannot be read, is not valid TOML, or has a key or
            a value that is unknown or not valid.
    """
    return _content(path, load_toml_file(path, SolidificationInputFileError))


def _content(path: Path, values: Mapping[str, object]) -> SolidificationInputFile:
    """Check the parsed content of the file at ``path``."""
    root = TomlTable(path, "", values, SolidificationInputFileError)
    root.only_keys(*_ROOT_KEYS)
    _refuse_usual_mistakes(root, values)
    given = SolidificationInputFile(
        path=path,
        end_time_s=_number(root, "end_time_s"),
        stop_when_solid=root.boolean("stop_when_solid") if root.has("stop_when_solid") else True,
        output_times_s=root.numbers("output_times_s") if root.has("output_times_s") else (),
        safety_factor=_number(root, "safety_factor"),
        time_step_s=_number(root, "time_step_s"),
        alloy_id=_text(root, "alloy_id"),
        sand_material=_text(root, "sand_material"),
        mold_type=_text(root, "mold_type"),
        pour_temperature_k=_sourced(root, "pour_temperature_k"),
        mold_temperature_k=_sourced(root, "mold_temperature_k"),
        sand_thickness_m=_sand_thickness(root) if root.has("sand_thickness_m") else None,
        spacing_m=_number(root, "spacing_m"),
        thinnest_wall_m=_number(root, "thinnest_wall_m"),
        open_casting_top=(
            root.boolean("open_casting_top") if root.has("open_casting_top") else False
        ),
        up=root.three_numbers("up") if root.has("up") else None,
        mold_above_open_top_m=_number(root, "mold_above_open_top_m"),
        bodies=_bodies(root, path.parent) if root.has("bodies") else (),
        outer=_outer(root.table("outer")) if root.has("outer") else None,
        thermocouples=_thermocouples(root) if root.has("thermocouples") else (),
    )
    if given.end_time_s is not None:
        try:
            given._settings(given.end_time_s)
        except ValueError as error:  # its text names the key
            raise SolidificationInputFileError(path, str(error)) from error
    return given


def _refuse_usual_mistakes(root: TomlTable, values: Mapping[str, object]) -> None:
    """Say what to write for the mistakes that TOML makes easy; the rest is checked later."""
    for key in ("pour_temperature_k", "mold_temperature_k"):
        value = values.get(key)
        if isinstance(value, int | float) and not isinstance(value, bool):
            raise root.error(key, f'write {{ value = {value}, source_keys = ["..."] }}')
    for key in _LISTS:
        value = values.get(key)
        if isinstance(value, dict):
            raise root.error(key, f"write [[{key}]] with double brackets, one for each")
        for number, entry in enumerate(value if isinstance(value, list) else (), start=1):
            _refuse_root_keys(root, f"{key}[{number}]", entry)
    for key in ("pour_temperature_k", "mold_temperature_k", "outer"):
        _refuse_root_keys(root, key, values.get(key))
    outer = values.get("outer")
    if isinstance(outer, dict):
        for key in ("open_metal", "sides"):
            _refuse_root_keys(root, f"outer.{key}", outer.get(key))
        sides = outer.get("sides")
        if isinstance(sides, dict):
            for side in Side:
                _refuse_root_keys(root, f"outer.sides.{side}", sides.get(side))


def _refuse_root_keys(root: TomlTable, name: str, table: object) -> None:
    """Raise for a key of the root in ``table``, which TOML puts there when it comes too late."""
    for key in table if isinstance(table, dict) else ():
        if key in _ROOT_KEYS:
            raise root.error(
                f"{name}.{key}",
                "stands below a table heading, so it belongs to that table; move it "
                "above the first line in brackets",
            )


# --- writing --------------------------------------------------------------------------------

_HEADER: Final = "# Inputs of a solidification run (mrFOUNDRY). Every quantity is in SI units."


def write_solidification_input_file(content: SolidificationInputFile) -> None:
    """Write ``content`` to ``content.path``, replacing the file.

    :func:`read_solidification_input_file` then gives an equal content back; only a body path can
    have another form (absolute or relative) when it and ``content.path`` differ in that, and it
    still names the same file. Comments and the layout of a replaced file are lost (module
    docstring). The file is replaced only once the new one is complete; an error leaves it as it
    was.

    Raises:
        SolidificationInputFileError: The file cannot be written, or the format cannot hold a
            value of ``content`` (for example NaN, a blank name, a source key with a blank or a
            prescribed temperature on a side). Or ``content.path`` is the model of a body.
    """
    # Imported here: only the writer needs it, and it brings in the report.
    from mrfoundry.app.report_export import write_report_bytes

    path = content.path
    text = _file_text(content)
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError as error:  # half of a surrogate pair, as in an undecodable file name
        line = text[: error.start].count("\n")
        raise SolidificationInputFileError(
            path, f"cannot be written as UTF-8 text: {text.split('\n')[line]!a}"
        ) from error
    _refuse_changes(content, _content(path, tomllib.loads(text)))
    for number, body in enumerate(content.bodies, start=1):
        if _is_same_file(path, body.path):
            raise SolidificationInputFileError(
                path,
                f"bodies[{number}].file: is the input file itself, which would replace the model",
            )
    try:
        write_report_bytes(path, encoded, error_prefix="")
    except (OSError, ValueError) as error:  # ValueError: a NUL character in the path
        reason = (error.strerror if isinstance(error, OSError) else None) or str(error)
        raise SolidificationInputFileError(path, f"cannot write file: {reason}") from error


def _is_same_file(first: Path, second: Path) -> bool:
    """Whether both exist and are one file; false when that cannot be checked."""
    try:
        return path_exists(first) and path_exists(second) and first.samefile(second)
    except OSError:  # a folder without access, or a name too long: the write reports its own path
        return False


def _refuse_changes(content: SolidificationInputFile, read: SolidificationInputFile) -> None:
    """Raise for the first key that ``read``, the text read back, has with another value."""
    before, after = (
        replace(
            given,
            bodies=tuple(replace(body, path=body.path.absolute()) for body in given.bodies),
        )
        for given in (content, read)
    )
    for field in fields(content):
        if getattr(before, field.name) != getattr(after, field.name):
            raise SolidificationInputFileError(
                content.path, f"{field.name}: would not be read back as it is"
            )


def _file_text(content: SolidificationInputFile) -> str:
    """The TOML text of ``content``."""
    lines = [_HEADER, ""]

    def add(key: str, value: object) -> None:
        if value is None:
            return
        try:
            lines.append(f"{key} = {_value_text(value)}")
        except (TypeError, ValueError) as error:  # ValueError: an int with too many digits
            raise SolidificationInputFileError(content.path, f"{key}: {error}") from error

    # ``or None`` leaves out what the reader takes without the key.
    add("end_time_s", content.end_time_s)
    add("stop_when_solid", None if content.stop_when_solid is True else content.stop_when_solid)
    add("output_times_s", content.output_times_s or None)
    add("safety_factor", content.safety_factor)
    add("time_step_s", content.time_step_s)
    add("alloy_id", content.alloy_id)
    add("sand_material", content.sand_material)
    add("mold_type", content.mold_type)
    add("pour_temperature_k", content.pour_temperature_k)
    add("mold_temperature_k", content.mold_temperature_k)
    add("sand_thickness_m", content.sand_thickness_m)
    add("spacing_m", content.spacing_m)
    add("thinnest_wall_m", content.thinnest_wall_m)
    add("open_casting_top", content.open_casting_top or None)
    add("up", content.up)
    add("mold_above_open_top_m", content.mold_above_open_top_m)

    for body in content.bodies:
        lines += ["", "[[bodies]]"]
        add("name", body.name)
        add("role", body.role)
        add("file", _body_file(body.path, content.path.parent))
        add("unit", body.unit)
        add("material", body.material)
        add("open_top", body.open_top or None)

    if content.outer is not None:
        outer = content.outer
        conditions = {"outer.open_metal": outer.open_metal}
        conditions |= {f"outer.sides.{side}": outer.sides.get(side) for side in Side}
        if not any(conditions.values()):
            lines += ["", "[outer]"]
        for name, condition in conditions.items():
            if condition is None:
                continue
            lines += ["", f"[{name}]"]
            match condition:
                case Adiabatic():
                    add("kind", "adiabatic")
                case SymmetryPlane():
                    add("kind", "symmetry_plane")
                case Convection():
                    coefficient = condition.heat_transfer_coefficient_w_per_m2_k
                    add("kind", "convection")
                    add("heat_transfer_coefficient_w_per_m2_k", coefficient)
                    add("environment_temperature_k", condition.environment_temperature_k)
                    add("source", None if condition.source == TODO_SOURCE else condition.source)
                case _:
                    raise SolidificationInputFileError(
                        content.path, f"{name}: the file cannot hold {condition!r}"
                    )

    for point in content.thermocouples:
        lines += ["", "[[thermocouples]]"]
        add("name", point.name)
        add("position_m", point.position_m)
    return "\n".join(lines) + "\n"


def _body_file(path: Path, folder: Path) -> str:
    """The ``file`` of a body: relative to ``folder`` for a file in or below it, else absolute."""
    path, folder = path.absolute(), folder.absolute()
    return (path.relative_to(folder) if path.is_relative_to(folder) else path).as_posix()


def _value_text(value: object) -> str:
    """``value`` in TOML. A number keeps all its digits (``nan`` and ``inf`` are TOML too)."""
    match value:
        case bool():  # before int, of which it is a subclass
            return "true" if value else "false"
        case str():
            # The escapes of JSON, and DEL, which only TOML does not allow as it is.
            return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
        case int():
            return str(int(value))
        case float():
            return repr(float(value))  # the shortest text that reads back to the same float
        case SourcedValue():
            keys = _value_text(value.source_keys)
            return f"{{ value = {_value_text(value.value)}, source_keys = {keys} }}"
        case tuple() | list():
            return f"[{', '.join(_value_text(item) for item in value)}]"
        case _:
            raise TypeError(f"{value!r} has no place in the input file")


# --- parts of the file ----------------------------------------------------------------------


def _number(table: TomlTable, key: str) -> float | None:
    return table.number(key) if table.has(key) else None


def _text(table: TomlTable, key: str) -> str | None:
    return table.text(key) if table.has(key) else None


def _sourced(table: TomlTable, key: str) -> SourcedValue | None:
    return table.sourced_value(key) if table.has(key) else None


def _sand_thickness(root: TomlTable) -> SandThickness:
    key = "sand_thickness_m"
    if not root.is_array(key):
        return root.number(key)
    pairs = root.number_pairs(key)
    if len(pairs) != 3:
        raise root.error(
            key,
            "must be one number, or three pairs: [[x_min, x_max], [y_min, y_max], [z_min, z_max]]",
        )
    return pairs


def _bodies(root: TomlTable, folder: Path) -> tuple[BodyFile, ...]:
    bodies = []
    for table in root.tables("bodies"):
        table.only_keys("name", "role", "file", "unit", "material", "open_top")
        bodies.append(
            BodyFile(
                name=table.text("name"),
                role=BodyRole(table.choice("role", _BODY_ROLES)),
                path=folder / table.text("file"),
                unit=table.choice("unit", LENGTH_UNITS) if table.has("unit") else None,
                material=_text(table, "material"),
                open_top=table.boolean("open_top") if table.has("open_top") else False,
            )
        )
    return tuple(bodies)


def _outer(table: TomlTable) -> OuterConditions:
    table.only_keys("sides", "open_metal")
    sides: dict[Side, FileCondition] = {}
    if table.has("sides"):
        given = table.table("sides")
        given.only_keys(*Side)
        for side in Side:
            if given.has(side):
                # The wall beside an open top is inside the box: it cannot cut the casting.
                sides[side] = _condition(given.table(side), may_cut=side is not Side.OUTSIDE)
    open_metal = None
    if table.has("open_metal"):
        open_metal = _condition(table.table("open_metal"), may_cut=False)
    return OuterConditions(sides, open_metal)


def _condition(table: TomlTable, *, may_cut: bool) -> FileCondition:
    kinds = ("convection", "adiabatic", *(("symmetry_plane",) if may_cut else ()))
    kind = table.choice("kind", kinds)
    if kind != "convection":
        table.only_keys("kind")
        return Adiabatic() if kind == "adiabatic" else SymmetryPlane()
    coefficient, environment = "heat_transfer_coefficient_w_per_m2_k", "environment_temperature_k"
    table.only_keys("kind", coefficient, environment, "source")
    values = []
    for key in (coefficient, environment):
        value = table.number(key)
        if value <= 0.0:
            raise table.error(key, f"must be above 0, not {value}")
        values.append(value)
    source = table.source_key("source") if table.has("source") else TODO_SOURCE
    return Convection(values[0], values[1], source)


def _thermocouples(root: TomlTable) -> tuple[Thermocouple, ...]:
    points = []
    for table in root.tables("thermocouples"):
        table.only_keys("name", "position_m")
        points.append(Thermocouple(table.text("name"), table.three_numbers("position_m")))
    return tuple(points)
