"""The input file of ``mrf solidify``: what is read and written, and the error for every wrong
value.

Every value is FICTITIOUS (:mod:`fictitious_solidification`).
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.solidification_input_file import (
    BodyFile,
    SolidificationInputFile,
    SolidificationInputFileError,
    read_solidification_input_file,
    write_solidification_input_file,
)
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.geometry import ImportWarning, ImportWarningCode, SurfaceMesh
from mrfoundry.geometry.model_readers import ReaderRegistry, SurfaceMeshReadResult
from mrfoundry.solid import (
    Adiabatic,
    Convection,
    OuterConditions,
    PrescribedTemperature,
    Side,
    SymmetryPlane,
    Thermocouple,
)
from mrfoundry.workflow import BodyRole, SourcedValue

FULL = """
end_time_s = 100.0
stop_when_solid = false
output_times_s = [10, 20.0]
safety_factor = 0.25
alloy_id = "fake_alloy"
sand_material = "fake_sand"
mold_type = "fake_mold"
pour_temperature_k = { value = 1000.0, source_keys = ["Fake2000"] }
mold_temperature_k = { value = 300 }
sand_thickness_m = [[0, 0.02], [0.03, 0.04], [0.05, 0.06]]
spacing_m = 0.005
thinnest_wall_m = 0.01
metal_contents = false
open_casting_top = true
up = [0, 0, 1]
mold_above_open_top_m = 0

[[bodies]]
name = "riser 1"
role = "riser"
file = "models/riser.stl"
unit = "mm"
open_top = true

[[bodies]]
name = "chill 1"
role = "chill"
file = "chill.step"
material = "fake_chill"

[outer.open_metal]
kind = "convection"
heat_transfer_coefficient_w_per_m2_k = 10
environment_temperature_k = 300
source = "FakeCooling2000"

[outer.sides.x_min]
kind = "symmetry_plane"

[outer.sides.z_max]
kind = "convection"
heat_transfer_coefficient_w_per_m2_k = 20
environment_temperature_k = 310

[outer.sides.outside]
kind = "adiabatic"

[[thermocouples]]
name = "center"
position_m = [0.01, 0.02, 0.03]
"""


def _write(folder: Path, text: str) -> Path:
    path = folder / "in.toml"
    path.write_text(text, "utf-8")
    return path


def _error(folder: Path, text: str) -> str:
    path = _write(folder, text)
    with pytest.raises(SolidificationInputFileError) as caught:
        read_solidification_input_file(path)
    assert str(caught.value) == f"{path}: {caught.value.message}"
    return caught.value.message


def test_every_key_reaches_the_inputs(tmp_path: Path) -> None:
    given = read_solidification_input_file(_write(tmp_path, FULL))
    riser, chill = given.bodies
    assert (riser.name, riser.role, riser.unit, riser.open_top) == (
        "riser 1",
        BodyRole.RISER,
        "mm",
        True,
    )
    assert riser.path == tmp_path / "models/riser.stl"
    assert (chill.role, chill.unit, chill.material, chill.open_top) == (
        BodyRole.CHILL,
        None,
        "fake_chill",
        False,
    )

    inputs = given.to_inputs([])
    assert inputs.settings.end_time_s == 100.0
    assert inputs.settings.stop_when_solid is False
    assert inputs.settings.output_times_s == (10.0, 20.0)
    assert inputs.settings.safety_factor == 0.25
    assert inputs.settings.time_step_s is None
    assert inputs.alloy_id == "fake_alloy"
    assert inputs.sand_material == "fake_sand"
    assert inputs.mold_type == "fake_mold"
    assert inputs.pour_temperature_k == SourcedValue(1000.0, ("Fake2000",))
    assert inputs.mold_temperature_k == SourcedValue(300.0, ())
    assert inputs.sand_thickness_m == ((0.0, 0.02), (0.03, 0.04), (0.05, 0.06))
    assert inputs.spacing_m == 0.005
    assert inputs.thinnest_wall_m == 0.01
    assert inputs.open_casting_top is True
    assert inputs.metal_contents is False
    assert inputs.up == (0.0, 0.0, 1.0)
    assert inputs.mold_above_open_top_m == 0.0
    assert inputs.outer is not None
    assert inputs.outer.open_metal == Convection(10.0, 300.0, "FakeCooling2000")
    assert dict(inputs.outer.sides) == {
        Side.X_MIN: SymmetryPlane(),
        Side.Z_MAX: Convection(20.0, 310.0, TODO_SOURCE),  # the run warns about it
        Side.OUTSIDE: Adiabatic(),
    }
    (point,) = inputs.thermocouples
    assert (point.name, point.position_m) == ("center", (0.01, 0.02, 0.03))


def test_an_empty_file_gives_no_value_but_the_stop_when_solid(tmp_path: Path) -> None:
    given = read_solidification_input_file(_write(tmp_path, ""))
    assert given.stop_when_solid is True
    assert given.end_time_s is None
    assert given.sand_thickness_m is None
    assert given.outer is None
    with pytest.raises(SolidificationInputFileError, match="end_time_s: missing"):
        given.to_inputs([])


BODY = '[[bodies]]\nname = "b"\nrole = "riser"\nfile = "b.stl"\n'
OPEN = '[outer.open_metal]\nkind = "convection"\n'


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("end_time = 1", "end_time: unknown key; the keys here are end_time_s, "),
        ('end_time_s = "1"', "end_time_s: must be a number, not a string"),
        ("end_time_s = nan", "end_time_s: must be a finite number, not nan"),
        ("end_time_s = -1", "end_time_s"),
        ("end_time_s = 1\noutput_times_s = [2]", "output_times_s must lie from 0"),
        ("end_time_s = 1\noutput_times_s = [0.5, 0.5]", "output_times_s must be strictly"),
        ("end_time_s = 1\nsafety_factor = 2", "safety_factor must be at most 1"),
        (
            "end_time_s = 1\nsafety_factor = 0.5\ntime_step_s = 0.1",
            "give either safety_factor or time_step_s, not both",
        ),
        ("stop_when_solid = 1", "stop_when_solid: must be true or false, not a whole number"),
        ('sand_material = " "', "sand_material: must not be empty"),
        ("sand_material = 1", "sand_material: must be a string, not a whole number"),
        (
            "pour_temperature_k = 1000",
            'pour_temperature_k: write { value = 1000, source_keys = ["..."] }',
        ),
        ("pour_temperature_k = {}", "pour_temperature_k.value: missing"),
        (
            'pour_temperature_k = { value = 1, source_keys = ["a b"] }',
            "pour_temperature_k.source_keys[1]: 'a b' is not a valid source key",
        ),
        (
            'pour_temperature_k = { value = 1, source_keys = ["TODO(source)"] }',
            "pour_temperature_k.source_keys[1]: leave source_keys empty instead of TODO(source)",
        ),
        ('sand_thickness_m = "a"', "sand_thickness_m: must be a number, not a string"),
        ("sand_thickness_m = [1, 2, 3]", "sand_thickness_m[1]: must be an array of 2 numbers"),
        ("sand_thickness_m = [[1], [1], [1]]", "sand_thickness_m[1]: must have 2 numbers, not 1"),
        ("sand_thickness_m = [[1, 2]]", "sand_thickness_m: must be one number, or three pairs"),
        (
            "sand_thickness_m = [[1, 2], [1, true], [1, 2]]",
            "sand_thickness_m[2][2]: must be a number, not a boolean",
        ),
        ("up = [0, 1]", "up: must have 3 numbers, not 2"),
        ("bodies = 1", "bodies: must be an array of tables, not a whole number"),
        ("[[bodies]]", "bodies[1].name: missing"),
        (BODY + "size = 1", "bodies[1].size: unknown key"),
        (
            BODY.replace("riser", "feeder"),
            "bodies[1].role: must be one of riser, gating, chill, sleeve, core, not 'feeder'",
        ),
        (BODY.replace("riser", "casting"), "bodies[1].role: must be one of riser,"),
        (BODY + 'unit = "ft"', "bodies[1].unit: must be one of mm, cm, m, in, not 'ft'"),
        (BODY + "open_top = 1", "bodies[1].open_top: must be true or false"),
        ("[outer]\ntop = 1", "outer.top: unknown key; the keys here are sides, open_metal"),
        ("[outer.sides.top]", "outer.sides.top: unknown key; the keys here are x_min, x_max,"),
        ("[outer.open_metal]", "outer.open_metal.kind: missing"),
        (
            '[outer.open_metal]\nkind = "symmetry_plane"',
            "outer.open_metal.kind: must be one of convection, adiabatic, not 'symmetry_plane'",
        ),
        (
            '[outer.sides.outside]\nkind = "symmetry_plane"',
            "outer.sides.outside.kind: must be one of convection, adiabatic,",
        ),
        (
            '[outer.sides.x_min]\nkind = "adiabatic"\nsource = "A"',
            "outer.sides.x_min.source: unknown key; the keys here are kind",
        ),
        (OPEN, "outer.open_metal.heat_transfer_coefficient_w_per_m2_k: missing"),
        (
            OPEN + "heat_transfer_coefficient_w_per_m2_k = 0\nenvironment_temperature_k = 1",
            "outer.open_metal.heat_transfer_coefficient_w_per_m2_k: must be above 0, not 0.0",
        ),
        (
            OPEN + "heat_transfer_coefficient_w_per_m2_k = 1\nenvironment_temperature_k = -1",
            "outer.open_metal.environment_temperature_k: must be above 0, not -1.0",
        ),
        (
            OPEN + "heat_transfer_coefficient_w_per_m2_k = 1\nenvironment_temperature_k = 1\n"
            'source = "TODO(source)"',
            "outer.open_metal.source: leave source out instead of TODO(source)",
        ),
        ('[[thermocouples]]\nname = "a"', "thermocouples[1].position_m: missing"),
        ("end_time_s = ", "not valid TOML"),
    ],
)
def test_a_wrong_value_names_the_key(tmp_path: Path, text: str, message: str) -> None:
    found = _error(tmp_path, text)
    if message == "not valid TOML":
        assert "TOML" in found or "line 1" in found
    else:
        assert found.startswith(message), found


@pytest.mark.parametrize(
    ("heading", "table"),
    [
        (BODY, "bodies[1]"),
        ('[[thermocouples]]\nname = "a"\nposition_m = [0, 0, 0]\n', "thermocouples[1]"),
        ("[pour_temperature_k]\nvalue = 1000\n", "pour_temperature_k"),
        ("[mold_temperature_k]\nvalue = 300\n", "mold_temperature_k"),
        ("[outer]\n", "outer"),
        ('[outer.open_metal]\nkind = "adiabatic"\n', "outer.open_metal"),
        ("[outer.sides]\n", "outer.sides"),
        *((f'[outer.sides.{side}]\nkind = "adiabatic"\n', f"outer.sides.{side}") for side in Side),
    ],
    ids=lambda text: text.splitlines()[0],
)
def test_only_a_key_of_the_root_below_a_table_heading_is_called_misplaced(
    tmp_path: Path, heading: str, table: str
) -> None:
    assert _error(tmp_path, heading + "spacing_m = 0.01") == (
        f"{table}.spacing_m: stands below a table heading, so it belongs to that table; "
        "move it above the first line in brackets"
    )
    unknown = _error(tmp_path, heading + "spacing = 0.01")
    assert unknown.startswith(f"{table}.spacing: unknown key; the keys here are "), unknown


def test_a_missing_file_and_a_folder_are_errors(tmp_path: Path) -> None:
    for path in (tmp_path / "none.toml", tmp_path):
        with pytest.raises(SolidificationInputFileError):
            read_solidification_input_file(path)


def _with_body(folder: Path, extra: str = "") -> Path:
    return _write(folder, BODY + extra)


def test_a_body_is_read_in_its_unit_next_to_the_input_file(tmp_path: Path) -> None:
    trimesh.creation.box(bounds=((1, 2, 3), (4, 6, 8))).export(tmp_path / "b.stl")
    given = read_solidification_input_file(_with_body(tmp_path, 'unit = "cm"'))
    loaded = given.load_bodies(build_reader_registry())
    (body,) = loaded.bodies
    assert (body.name, body.role, body.material) == ("b", BodyRole.RISER, None)
    np.testing.assert_allclose(
        body.surface_mesh.bounds_m, [[0.01, 0.02, 0.03], [0.04, 0.06, 0.08]], rtol=1e-6
    )
    assert loaded.warnings == ()


def test_the_warnings_of_a_body_name_it(tmp_path: Path) -> None:
    box = trimesh.creation.box(bounds=((0, 0, 0), (1, 1, 1)))
    trimesh.Trimesh(box.vertices, box.faces[:-1], process=False).export(tmp_path / "b.stl")
    given = read_solidification_input_file(_with_body(tmp_path, 'unit = "cm"'))
    warnings = given.load_bodies(build_reader_registry()).warnings
    assert warnings
    assert all(warning.message.startswith("b: ") for warning in warnings)


def test_a_file_name_with_a_digit_leaves_the_numbers_of_a_warning_alone(tmp_path: Path) -> None:
    trimesh.creation.box(extents=(50, 50, 50)).export(tmp_path / "5.stl")
    text = BODY.replace("b.stl", "5.stl") + 'unit = "m"'
    given = read_solidification_input_file(_write(tmp_path, text))
    (warning,) = given.load_bodies(build_reader_registry()).warnings
    assert warning.message.startswith(
        "b: the model's bounding-box diagonal is 86602.5 mm when read in 'm', outside the "
    )
    assert "5.stl" not in warning.message


class _WarningReader:
    """Reads any ``.5`` file as a box, with a warning that has the name of the file as a number."""

    name = "fake"
    suffixes = frozenset({".5"})
    declares_units = True

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        box = trimesh.creation.box(extents=(0.1, 0.1, 0.1))
        return SurfaceMeshReadResult(
            mesh=SurfaceMesh.from_arrays(box.vertices, box.faces, source_unit="m"),
            source_unit="m",
            scale_to_m=1.0,
            reader=self.name,
            warnings=(ImportWarning(ImportWarningCode.IMPLAUSIBLE_SIZE, f"{path.name} mm"),),
        )


def test_the_text_of_an_import_warning_is_not_changed(tmp_path: Path) -> None:
    (tmp_path / "1.5").write_bytes(b"any")
    given = read_solidification_input_file(_write(tmp_path, BODY.replace("b.stl", "1.5")))
    (warning,) = given.load_bodies(ReaderRegistry([_WarningReader()])).warnings
    assert warning.message == "b: 1.5 mm"


@pytest.mark.parametrize(
    ("content", "extra", "message"),
    [
        (None, 'unit = "mm"', "bodies[1].file: file not found: "),
        (b"not a model", "", "bodies[1].unit: missing; b.stl carries no length unit"),
        (b"not a model", 'unit = "mm"', "bodies[1].file: "),
    ],
    ids=["missing", "no unit", "damaged"],
)
def test_a_body_that_cannot_be_read_names_its_key(
    tmp_path: Path, content: bytes | None, extra: str, message: str
) -> None:
    if content is not None:
        (tmp_path / "b.stl").write_bytes(content)
    given = read_solidification_input_file(_with_body(tmp_path, extra))
    with pytest.raises(SolidificationInputFileError) as caught:
        given.load_bodies(build_reader_registry())
    assert caught.value.message.startswith(message)


def test_a_body_of_an_unknown_format_names_its_key(tmp_path: Path) -> None:
    (tmp_path / "b.obj").write_bytes(b"")
    given = read_solidification_input_file(_write(tmp_path, BODY.replace("b.stl", "b.obj")))
    with pytest.raises(SolidificationInputFileError, match=r"bodies\[1\]\.file: "):
        given.load_bodies(build_reader_registry())


# --- writing --------------------------------------------------------------------------------


def _content(folder: Path, text: str = FULL, **changes: Any) -> SolidificationInputFile:
    """The content of ``text`` with ``changes``, to be written to ``out.toml`` in ``folder``."""
    given = read_solidification_input_file(_write(folder, text))
    return dataclasses.replace(given, path=folder / "out.toml", **changes)


def _written(content: SolidificationInputFile) -> str:
    """Write ``content``, check that it reads back equal, and return the text of the file."""
    write_solidification_input_file(content)
    assert read_solidification_input_file(content.path) == content
    return content.path.read_text("utf-8")


def _body(path: Path, name: str = "b") -> BodyFile:
    return BodyFile(name, BodyRole.RISER, path, None, None, False)


REQUIRED = """
end_time_s = 100.0
sand_material = "fake_sand"
sand_thickness_m = 0.02
"""


@pytest.mark.parametrize(
    "text",
    [
        FULL,
        FULL.replace("safety_factor = 0.25", "time_step_s = 0.125"),
        REQUIRED,
        "",
        "[outer]",
        '[outer.open_metal]\nkind = "adiabatic"',
        "\n".join(f'[outer.sides.{side}]\nkind = "adiabatic"' for side in Side),
    ],
    ids=["full", "time step", "required", "empty", "empty outer", "open metal", "all sides"],
)
def test_a_written_file_reads_back_to_the_same_content(tmp_path: Path, text: str) -> None:
    _written(_content(tmp_path, text))


def test_the_full_example_sets_every_key(tmp_path: Path) -> None:
    """So that the test above covers a key that is added later."""
    full = _content(tmp_path)
    empty = _content(tmp_path, "")
    same = [
        field.name
        for field in dataclasses.fields(full)
        if getattr(full, field.name) == getattr(empty, field.name)
    ]
    assert same == ["path", "time_step_s"]  # the time step excludes the safety factor


def test_a_value_that_is_not_given_is_not_written(tmp_path: Path) -> None:
    text = _written(_content(tmp_path, REQUIRED))
    keys = [line.split(" = ")[0] for line in text.splitlines() if " = " in line]
    assert keys == ["end_time_s", "sand_material", "sand_thickness_m"]


def test_a_missing_source_stays_missing(tmp_path: Path) -> None:
    outer = OuterConditions({Side.X_MIN: Convection(20.0, 310.0, TODO_SOURCE)})
    content = _content(tmp_path, REQUIRED, outer=outer, mold_temperature_k=SourcedValue(300.0, ()))
    text = _written(content)
    assert TODO_SOURCE not in text
    assert "source =" not in text
    assert "source_keys = []" in text


@pytest.mark.parametrize(
    "number", [0.1 + 0.2, 1 / 3, 5e-324, 1e-7, 1e22, 1.7976931348623157e308, -1 / 3]
)
def test_a_number_is_written_with_all_its_digits(tmp_path: Path, number: float) -> None:
    content = _content(
        tmp_path,
        REQUIRED,
        spacing_m=number,
        sand_thickness_m=((number, 1.0), (2.0, number), (3.0, 4.0)),
        pour_temperature_k=SourcedValue(number, ()),
        thermocouples=(Thermocouple("a", (number, 0.0, 1.0)),),
    )
    _written(content)


@pytest.mark.parametrize(
    "name",
    [
        "a\"b'c",
        "a\\b\\u0041",
        "a\nb\r\nc\rd",
        "a\x00\x01\x1b\x7f\tb",
        "Żółć \u2028\x85 \U0001f600",
        "# [a] = 1",
    ],
)
def test_a_name_with_special_characters_survives(tmp_path: Path, name: str) -> None:
    content = _content(
        tmp_path,
        REQUIRED,
        alloy_id=name,
        sand_material=name,
        mold_type=name,
        bodies=(dataclasses.replace(_body(tmp_path / name, name), material=name),),
        thermocouples=(Thermocouple(name, (0.0, 0.0, 0.0)),),
    )
    _written(content)


@pytest.mark.parametrize("key", ['a"b', "a\\b", "a\x7fb", "Żółć2000", "\U0001f600"])
def test_every_valid_source_key_can_be_written(tmp_path: Path, key: str) -> None:
    outer = OuterConditions(open_metal=Convection(20.0, 310.0, key))
    _written(_content(tmp_path, pour_temperature_k=SourcedValue(1000.0, (key, "B")), outer=outer))


@pytest.mark.parametrize(
    ("body", "written"),
    [
        ("in/b.stl", "b.stl"),
        ("in/models/b.stl", "models/b.stl"),
        ("in/../models/b.stl", "../models/b.stl"),
        ("models/b.stl", None),
        ("in2/b.stl", None),
    ],
)
def test_a_body_file_is_relative_only_in_the_folder_of_the_input_file(
    tmp_path: Path, body: str, written: str | None
) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    path = tmp_path / body
    text = _written(_content(folder, REQUIRED, bodies=(_body(path),)))
    assert f'file = "{written or path.as_posix()}"' in text


def test_a_relative_path_counts_from_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "in").mkdir()
    bodies = (_body(Path("in/b.stl")), _body(Path("c.stl")))
    content = _content(tmp_path, REQUIRED, bodies=bodies)
    for path in (tmp_path / "in/out.toml", Path("in/out.toml")):
        write_solidification_input_file(dataclasses.replace(content, path=path))
        read = read_solidification_input_file(path)
        assert [body.path.absolute() for body in read.bodies] == [
            tmp_path / "in/b.stl",
            tmp_path / "c.stl",
        ]
        assert 'file = "b.stl"' in path.read_text("utf-8")


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"end_time_s": float("nan")}, "end_time_s: must be a finite number, not nan"),
        ({"spacing_m": float("inf")}, "spacing_m: must be a finite number, not inf"),
        ({"end_time_s": -1.0}, "end_time_s"),
        ({"time_step_s": 0.1}, "give either safety_factor or time_step_s, not both"),
        ({"sand_material": " "}, "sand_material: must not be empty"),
        ({"sand_material": "a\ud800"}, "cannot be written as UTF-8 text: 'sand_material = "),
        ({"sand_thickness_m": ((0.0, 1.0),)}, "sand_thickness_m: must be one number, or three"),
        ({"spacing_m": np.float32(0.5)}, "spacing_m: np.float32(0.5) has no place in the input"),
        ({"spacing_m": 10**400}, "spacing_m: is too large for a number"),
        ({"spacing_m": 10**5000}, "spacing_m: "),
        ({"up": [0.0, 0.0, 1.0]}, "up: would not be read back as it is"),
        (
            {"pour_temperature_k": SourcedValue(1000.0, ("two words",))},
            "pour_temperature_k.source_keys[1]: 'two words' is not a valid source key",
        ),
        (
            {"pour_temperature_k": SourcedValue(1000.0, (TODO_SOURCE,))},
            "pour_temperature_k.source_keys[1]: leave source_keys empty",
        ),
        (
            {"bodies": (BodyFile("a", BodyRole.CASTING, Path("a.stl"), None, None, False),)},
            "bodies[1].role: must be one of riser,",
        ),
        (
            {"bodies": (BodyFile("a", BodyRole.RISER, Path("a.stl"), "ft", None, False),)},
            "bodies[1].unit: must be one of mm,",
        ),
        (
            {"outer": OuterConditions({Side.X_MIN: PrescribedTemperature(300.0)})},
            "outer.sides.x_min: the file cannot hold PrescribedTemperature(",
        ),
    ],
)
def test_what_the_format_cannot_hold_is_not_written(
    tmp_path: Path, changes: dict[str, Any], problem: str
) -> None:
    content = _content(tmp_path, **changes)
    content.path.write_text("before", "utf-8")
    with pytest.raises(SolidificationInputFileError) as caught:
        write_solidification_input_file(content)
    assert caught.value.message.startswith(problem), caught.value.message
    assert content.path.read_text("utf-8") == "before"


def test_a_failed_write_leaves_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = _content(tmp_path)
    content.path.write_text("before", "utf-8")
    before = sorted(tmp_path.iterdir())

    def fail(*_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(SolidificationInputFileError) as caught:
        write_solidification_input_file(content)
    assert caught.value.message == "cannot write file: No space left on device"
    assert content.path.read_text("utf-8") == "before"
    assert sorted(tmp_path.iterdir()) == before


def test_a_body_that_cannot_be_checked_does_not_stop_the_write(tmp_path: Path) -> None:
    content = _content(tmp_path, bodies=(_body(tmp_path / ("a" * 5000)),))
    content.path.write_text("before", "utf-8")
    _written(content)


def test_a_file_in_a_missing_folder_is_named(tmp_path: Path) -> None:
    content = dataclasses.replace(_content(tmp_path), path=tmp_path / "missing" / "out.toml")
    with pytest.raises(SolidificationInputFileError, match="cannot write file") as caught:
        write_solidification_input_file(content)
    assert caught.value.path == content.path


@pytest.mark.parametrize("linked", [False, True])
def test_the_model_of_a_body_is_not_replaced(tmp_path: Path, linked: bool) -> None:
    model = tmp_path / "b.stl"
    model.write_bytes(b"model")
    path = model
    if linked:
        path = tmp_path / "out.toml"
        try:
            path.symlink_to(model)
        except OSError:
            pytest.skip("this account may not create symbolic links")
    bodies = (_body(tmp_path / "a.stl"), _body(model))
    content = dataclasses.replace(_content(tmp_path, bodies=bodies), path=path)
    with pytest.raises(SolidificationInputFileError) as caught:
        write_solidification_input_file(content)
    assert caught.value.message.startswith("bodies[2].file: is the input file itself")
    assert model.read_bytes() == b"model"
