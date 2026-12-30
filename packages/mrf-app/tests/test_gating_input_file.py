"""Tests of reading and writing the inputs of a gating calculation as a TOML file.

Every value is fictitious: round numbers that make the arithmetic easy to follow, not values of a
real alloy, foundry or filter, and source keys that name no real source.
"""

import dataclasses
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, get_args

import pytest

from mrfoundry.app.gating_input_file import (
    GatingInputFile,
    GatingInputFileError,
    read_gating_input_file,
    same_mold_top,
    write_gating_input_file,
)
from mrfoundry.core import profile
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.validity import ValidityRange, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.project import UNIT_LENGTH_TOLERANCE, MoldOrientation
from mrfoundry.rules import gating as rules
from mrfoundry.workflow import (
    LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY,
    ChartPourTime,
    FilterInput,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
    calculate_gating,
)

SQRT_MASS = """
[pour_time.sqrt_mass]
coefficient_s_per_sqrt_kg = { value = 1.6, source_keys = ["FakeS2000"] }
mass_basis = "gross_poured"
"""

CHART = """
[pour_time.chart]
mass_kg = [10, 20.0, 40.0]
pour_time_s = [4.0, 6.0, 12.0]
mass_basis = "casting"
source_keys = ["FakeChart2000"]
"""

MANUAL = """
[pour_time.manual]
pour_time_s = 12.0
"""

EXAMPLE = f"""
# Fictitious example: no value here is one of a real alloy, foundry or filter.
gate_level_m = 0.0
metal_level_m = 0.2
gating_mass_kg = 5
mold_class = "sand"
riser_volumes_m3 = [0.0005]
flow_split = [0.25, 0.75]

[density_liquid_kg_per_m3]
value = 7000.0
source_keys = ["FakeLiquid2000"]

[density_solid_kg_per_m3]
value = 8000.0
source_keys = ["FakeSolid2000", "profile:fake_foundry@r1#density"]

[loss_coefficient]
value = 0.5
source_keys = ["FakeMu2000"]
valid_range = {{ min = 0.4, max = 0.6 }}
effective_head_method = "fill_profile"

[gravity_m_per_s2]
value = 10.0
source_keys = ["FakeGravity2000"]
{SQRT_MASS}
[gating_ratio]
ratio = [1, 2, 2]
system_type = "unpressurized"
source_keys = ["FakeRatio2000"]

[velocity_limit]
velocity_limit_m_per_s = {{ value = 0.9, source_keys = ["FakeLimit2000"] }}
verified = true

[[ingates]]
point_m = [0.0, 0.05, 0.0]
area_m2 = 0.0005

[[ingates]]
point_m = [0.2, 0.05, 0.0]
area_m2 = 0.0006

[filters]
count = 1
capacity_kg_per_m2 = {{ value = 10000.0, source_keys = ["FakeFilter2000"] }}
filter_to_choke_ratio = {{ value = 4.0, source_keys = ["FakeFilter2001"] }}
"""

EXAMPLE_INPUTS = GatingInputs(
    gate_level_m=0.0,
    metal_level_m=0.2,
    density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
    density_solid_kg_per_m3=SourcedValue(
        8000.0, ("FakeSolid2000", "profile:fake_foundry@r1#density")
    ),
    gating_mass_kg=5.0,
    loss_coefficient=LossCoefficientInput(
        value=0.5,
        source_keys=("FakeMu2000",),
        valid_range=ValidityRange(min=0.4, max=0.6, unit="1"),
        effective_head_method="fill_profile",
    ),
    gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
    mold_class="sand",
    pour_time=SqrtMassPourTime(
        coefficient_s_per_sqrt_kg=SourcedValue(1.6, ("FakeS2000",)), mass_basis="gross_poured"
    ),
    gating_ratio=GatingRatioInput(
        ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
    ),
    velocity_limit=VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.9, ("FakeLimit2000",)), verified=True
    ),
    ingates=(IngateInput((0.0, 0.05, 0.0), 0.0005), IngateInput((0.2, 0.05, 0.0), 0.0006)),
    riser_volumes_m3=(0.0005,),
    flow_split=(0.25, 0.75),
    filters=FilterInput(
        count=1,
        capacity_kg_per_m2=SourcedValue(10_000.0, ("FakeFilter2000",)),
        filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)),
    ),
)


def _box() -> SurfaceMesh:
    """Fictitious casting of 2 liters: a box 0.1 m high."""
    mesh = boxes_union_mesh([((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))])
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)


def _changed(*changes: tuple[str, str]) -> str:
    """:data:`EXAMPLE` with every first text, found exactly once, replaced by the second."""
    text = EXAMPLE
    for old, new in changes:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


def _read(tmp_path: Path, text: str) -> GatingInputFile:
    path = tmp_path / "gating.toml"
    path.write_text(text, encoding="utf-8")
    return read_gating_input_file(path)


def _problem(tmp_path: Path, text: str) -> str:
    """The message of the error for ``text``, after a check that the error names the file."""
    with pytest.raises(GatingInputFileError) as caught:
        _read(tmp_path, text)
    path = tmp_path / "gating.toml"
    assert caught.value.path == path
    assert str(caught.value) == f"{path}: {caught.value.message}"
    return caught.value.message


# ---------------------------------------------------------------------------
# Files that are read
# ---------------------------------------------------------------------------


def test_the_example_gives_its_inputs_and_is_calculated(tmp_path: Path) -> None:
    read = _read(tmp_path, EXAMPLE)
    assert read.path == tmp_path / "gating.toml"
    inputs = read.to_inputs()
    assert inputs == EXAMPLE_INPUTS
    assert all(
        type(number) is float for number in (inputs.gating_mass_kg, *inputs.riser_volumes_m3)
    )

    result = calculate_gating(_box(), (0.0, 0.0, 1.0), inputs)
    # 2 liters at 8000 kg/m3, half a liter of riser and 5 kg of gating: 25 kg in 1.6 sqrt(25) s.
    assert result.value.masses.gross_poured_mass_kg == pytest.approx(25.0)
    assert result.value.sizing is not None
    assert result.value.sizing.pour_time_s == pytest.approx(8.0)
    assert WarningCode.MISSING_SOURCE not in [warning.code for warning in result.warnings]


def test_every_field_of_the_inputs_is_read() -> None:
    names = {field.name for field in dataclasses.fields(GatingInputs)}
    assert {field.name for field in dataclasses.fields(GatingInputFile)} == names | {
        "path",
        "mold_top",
    }


@pytest.mark.parametrize(
    ("kind", "names"),
    [
        (SourcedValue, {"value", "source_keys"}),
        (
            LossCoefficientInput,
            {"value", "source_keys", "valid_range", "effective_head_method"},
        ),
        (SqrtMassPourTime, {"coefficient_s_per_sqrt_kg", "mass_basis"}),
        (ChartPourTime, {"chart", "mass_basis", "source_keys"}),
        (ManualPourTime, {"pour_time_s"}),
        (GatingRatioInput, {"ratio", "system_type", "source_keys"}),
        (VelocityLimitInput, {"velocity_limit_m_per_s", "verified"}),
        (IngateInput, {"point_m", "area_m2"}),
        (FilterInput, {"count", "capacity_kg_per_m2", "filter_to_choke_ratio"}),
    ],
)
def test_no_nested_input_has_a_field_the_reader_does_not_know(kind: type, names: set[str]) -> None:
    # A field added to the calculation needs a key in the file: add it to the reader, then here.
    assert {field.name for field in dataclasses.fields(kind)} == names


def test_a_validity_range_can_be_one_value(tmp_path: Path) -> None:
    text = _changed(("min = 0.4, max = 0.6", "min = 0.5, max = 0.5"))
    assert _read(tmp_path, text).loss_coefficient.valid_range == ValidityRange(
        min=0.5, max=0.5, unit="1"
    )


def test_the_head_method_of_mu_reaches_the_calculation(tmp_path: Path) -> None:
    line = 'effective_head_method = "fill_profile"\n'

    def head_method_warnings(text: str) -> int:
        result = calculate_gating(_box(), (0.0, 0.0, 1.0), _read(tmp_path, text).to_inputs())
        quantities = [warning.quantity for warning in result.warnings]
        return quantities.count(LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY)

    assert head_method_warnings(EXAMPLE) == 0
    assert head_method_warnings(_changed((line, ""))) == 1
    assert head_method_warnings(_changed(("fill_profile", "two_heights"))) == 1
    assert _problem(tmp_path, _changed(("fill_profile", "fill"))) == (
        "loss_coefficient.effective_head_method: must be one of two_heights, fill_profile, other, "
        "not 'fill'"
    )


def test_the_optional_parts_can_be_left_out(tmp_path: Path) -> None:
    text = _changed(
        ("riser_volumes_m3 = [0.0005]\n", ""),
        ("flow_split = [0.25, 0.75]\n", ""),
        ("valid_range = { min = 0.4, max = 0.6 }\n", ""),
        ('effective_head_method = "fill_profile"\n', ""),
        ("area_m2 = 0.0005\n", ""),
        ("area_m2 = 0.0006\n", ""),
    )
    inputs = _read(tmp_path, text[: text.index("[filters]")]).to_inputs()
    assert inputs == dataclasses.replace(
        EXAMPLE_INPUTS,
        riser_volumes_m3=(),
        flow_split=None,
        loss_coefficient=dataclasses.replace(
            EXAMPLE_INPUTS.loss_coefficient, valid_range=None, effective_head_method=None
        ),
        ingates=(IngateInput((0.0, 0.05, 0.0)), IngateInput((0.2, 0.05, 0.0))),
        filters=None,
    )


@pytest.mark.parametrize("left_out", ["capacity_kg_per_m2", "filter_to_choke_ratio"])
def test_one_filter_criterion_is_enough(tmp_path: Path, left_out: str) -> None:
    text = "".join(line for line in EXAMPLE.splitlines(True) if not line.startswith(left_out))
    expected, filters = EXAMPLE_INPUTS.filters, _read(tmp_path, text).filters
    assert expected is not None
    assert filters is not None
    for field in ("count", "capacity_kg_per_m2", "filter_to_choke_ratio"):
        assert getattr(filters, field) == (None if field == left_out else getattr(expected, field))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            CHART,
            ChartPourTime(
                chart=PiecewiseLinearTable.from_points(
                    [10.0, 20.0, 40.0], [4.0, 6.0, 12.0], x_unit="kg", y_unit="s"
                ),
                mass_basis="casting",
                source_keys=("FakeChart2000",),
            ),
        ),
        (MANUAL, ManualPourTime(pour_time_s=12.0)),
    ],
    ids=["chart", "manual"],
)
def test_the_other_pour_time_methods(
    tmp_path: Path, text: str, expected: ChartPourTime | ManualPourTime
) -> None:
    inputs = _read(tmp_path, _changed((SQRT_MASS, text))).to_inputs()
    assert inputs == dataclasses.replace(EXAMPLE_INPUTS, pour_time=expected)
    assert calculate_gating(_box(), (0.0, 0.0, 1.0), inputs).value.sizing is not None


def test_a_missing_gate_level_is_reported_and_left_to_the_caller(tmp_path: Path) -> None:
    read = _read(tmp_path, _changed(("gate_level_m = 0.0\n", "")))
    assert read.gate_level_m is None
    assert read.to_inputs(gate_level_if_absent_m=0.05) == dataclasses.replace(
        EXAMPLE_INPUTS, gate_level_m=0.05
    )
    with pytest.raises(GatingInputFileError, match="gate_level_m: missing") as caught:
        read.to_inputs()
    assert str(read.path) in str(caught.value)


def test_the_gate_level_of_the_file_is_never_replaced(tmp_path: Path) -> None:
    # The level is 0, which must not count as absent.
    assert _read(tmp_path, EXAMPLE).to_inputs(gate_level_if_absent_m=0.05).gate_level_m == 0.0


@pytest.mark.parametrize("pour_time", [SQRT_MASS, CHART], ids=["sqrt_mass", "chart"])
@pytest.mark.parametrize("how", ["empty", "left_out"])
def test_values_without_source_keys_give_missing_source_warnings(
    tmp_path: Path, how: str, pour_time: str
) -> None:
    lines = []
    for line in _changed((SQRT_MASS, pour_time), ("verified = true", "verified = false")).split(
        "\n"
    ):
        head, found, tail = line.partition("source_keys = [")
        if not found:
            lines.append(line)
        elif how == "empty":
            lines.append(f"{head}source_keys = []{tail.partition(']')[2]}")
        elif head:  # inline table
            lines.append(f"{head.rstrip(', ')} }}")
    text = "\n".join(lines)
    assert "Fake" not in text

    result = calculate_gating(_box(), (0.0, 0.0, 1.0), _read(tmp_path, text).to_inputs())
    assert result.source_keys == ()
    missing = {w.quantity for w in result.warnings if w.code is WarningCode.MISSING_SOURCE}
    time = (
        rules.POUR_TIME_CHART_QUANTITY
        if pour_time == CHART
        else rules.POUR_TIME_COEFFICIENT_QUANTITY
    )
    assert missing == {
        "density_liquid_kg_per_m3",
        "density_solid_kg_per_m3",
        rules.LOSS_COEFFICIENT_QUANTITY,
        rules.GRAVITY_QUANTITY,
        rules.GATING_RATIO_QUANTITY,
        rules.VELOCITY_LIMIT_QUANTITY,
        rules.FILTER_CAPACITY_QUANTITY,
        rules.FILTER_TO_CHOKE_RATIO_QUANTITY,
        time,
    }


def test_the_choices_are_those_of_the_rules() -> None:
    assert set(get_args(profile.MoldClass)) == set(rules.MoldClass)
    assert set(get_args(profile.SystemType)) == set(rules.SystemType)
    assert set(get_args(profile.MassBasis)) == set(rules.MassBasis)


# ---------------------------------------------------------------------------
# Files that are refused
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("metal_level_m = 0.2\n", "metal_level_m"),
        ("gating_mass_kg = 5\n", "gating_mass_kg"),
        ('mold_class = "sand"\n', "mold_class"),
        ("value = 7000.0\n", "density_liquid_kg_per_m3.value"),
        ("value = 8000.0\n", "density_solid_kg_per_m3.value"),
        ("value = 0.5\n", "loss_coefficient.value"),
        ("min = 0.4, ", "loss_coefficient.valid_range.min"),
        (", max = 0.6", "loss_coefficient.valid_range.max"),
        ("value = 10.0\n", "gravity_m_per_s2.value"),
        (SQRT_MASS, "pour_time"),
        ("value = 1.6, ", "pour_time.sqrt_mass.coefficient_s_per_sqrt_kg.value"),
        ('mass_basis = "gross_poured"\n', "pour_time.sqrt_mass.mass_basis"),
        ("ratio = [1, 2, 2]\n", "gating_ratio.ratio"),
        ('system_type = "unpressurized"\n', "gating_ratio.system_type"),
        ("value = 0.9, ", "velocity_limit.velocity_limit_m_per_s.value"),
        ("verified = true\n", "velocity_limit.verified"),
        ("point_m = [0.2, 0.05, 0.0]\n", "ingates[2].point_m"),
        ("count = 1\n", "filters.count"),
        ("value = 10000.0, ", "filters.capacity_kg_per_m2.value"),
    ],
)
def test_a_missing_required_value_is_named(tmp_path: Path, line: str, key: str) -> None:
    assert _problem(tmp_path, _changed((line, ""))) == f"{key}: missing"


@pytest.mark.parametrize(
    "table",
    [
        "density_liquid_kg_per_m3",
        "density_solid_kg_per_m3",
        "loss_coefficient",
        "gravity_m_per_s2",
        "pour_time.sqrt_mass",
        "gating_ratio",
        "velocity_limit",
    ],
)
def test_a_missing_required_table_is_named(tmp_path: Path, table: str) -> None:
    start = EXAMPLE.index(f"[{table}]")
    text = EXAMPLE[:start] + EXAMPLE[EXAMPLE.index("\n[", start) + 1 :]
    assert _problem(tmp_path, text) == f"{table.partition('.')[0]}: missing"


def test_a_file_without_ingates_is_refused(tmp_path: Path) -> None:
    text = EXAMPLE[: EXAMPLE.index("[[ingates]]")]
    assert _problem(tmp_path, text) == "ingates: missing"
    assert _problem(tmp_path, "ingates = []\n" + text) == "ingates: needs at least one ingate"


@pytest.mark.parametrize(
    ("table", "key"),
    [
        ("", "gate_level"),
        ("", '"a key"'),
        ("[gravity_m_per_s2]", "unit"),
        ("[loss_coefficient]", "effective_head"),
        ("[pour_time.sqrt_mass]", "s"),
        ("[gating_ratio]", "choke"),
        ("[velocity_limit]", "source_keys"),
        ("[filters]", "area_m2"),
    ],
)
def test_an_unknown_key_is_named(tmp_path: Path, table: str, key: str) -> None:
    text = _changed((f"{table}\n", f"{table}\n{key} = 1\n")) if table else f"{key} = 1\n{EXAMPLE}"
    name = ".".join(part for part in (table.strip("[]"), key.replace('"', "'")) if part)
    assert _problem(tmp_path, text).startswith(f"{name}: unknown key; the keys here are ")


@pytest.mark.parametrize(
    ("old", "new", "name"),
    [
        ("area_m2 = 0.0006", "area_m2 = 0.0006\nwidth_m = 1", "ingates[2].width_m"),
        ("min = 0.4", 'unit = "1", min = 0.4', "loss_coefficient.valid_range.unit"),
        ("value = 4.0", "count = 2, value = 4.0", "filters.filter_to_choke_ratio.count"),
        ("[pour_time.sqrt_mass]", "[pour_time.handbook]", "pour_time.handbook"),
        (SQRT_MASS, f"{CHART}mass_g = 1\n", "pour_time.chart.mass_g"),
        (SQRT_MASS, f"{MANUAL}source_keys = []\n", "pour_time.manual.source_keys"),
    ],
)
def test_an_unknown_key_of_a_nested_table_is_named(
    tmp_path: Path, old: str, new: str, name: str
) -> None:
    assert _problem(tmp_path, _changed((old, new))).startswith(f"{name}: unknown key; ")


@pytest.mark.parametrize(
    ("old", "new", "key", "problem"),
    [
        (
            "metal_level_m = 0.2",
            'metal_level_m = "0.2"',
            "metal_level_m",
            "must be a number, not a string",
        ),
        (
            "gating_mass_kg = 5",
            "gating_mass_kg = true",
            "gating_mass_kg",
            "must be a number, not a boolean",
        ),
        (
            "gating_mass_kg = 5",
            "gating_mass_kg = 2000-01-01",
            "gating_mass_kg",
            "must be a number, not a date or a time",
        ),
        (
            "gate_level_m = 0.0",
            "gate_level_m = []",
            "gate_level_m",
            "must be a number, not an array",
        ),
        (
            'mold_class = "sand"',
            "mold_class = 1",
            "mold_class",
            "must be a string, not a whole number",
        ),
        (
            "[0.0005]",
            "0.0005",
            "riser_volumes_m3",
            "must be an array of numbers, not a decimal number",
        ),
        ("[0.25, 0.75]", '[0.25, "0.75"]', "flow_split[2]", "must be a number, not a string"),
        (
            '["FakeMu2000"]',
            '"FakeMu2000"',
            "loss_coefficient.source_keys",
            "must be an array of strings, not a string",
        ),
        (
            '["FakeMu2000"]',
            '["FakeMu2000", 1]',
            "loss_coefficient.source_keys[2]",
            "must be a string, not a whole number",
        ),
        (
            "{ min = 0.4, max = 0.6 }",
            "[0.4, 0.6]",
            "loss_coefficient.valid_range",
            "must be a table, not an array",
        ),
        (
            "verified = true",
            'verified = "yes"',
            "velocity_limit.verified",
            "must be true or false, not a string",
        ),
        (
            "count = 1",
            "count = 1.0",
            "filters.count",
            "must be a whole number, not a decimal number",
        ),
        ("count = 1", "count = true", "filters.count", "must be a whole number, not a boolean"),
        ("[0.2, 0.05, 0.0]", "[0.2, 0.05]", "ingates[2].point_m", "must have 3 numbers, not 2"),
        ("[1, 2, 2]", "[1, 2, 2, 2]", "gating_ratio.ratio", "must have 3 numbers, not 4"),
        (
            SQRT_MASS,
            "[pour_time]\nmanual = 12.0\n",
            "pour_time.manual",
            "must be a table, not a decimal number",
        ),
    ],
)
def test_a_wrong_type_is_named(tmp_path: Path, old: str, new: str, key: str, problem: str) -> None:
    assert _problem(tmp_path, _changed((old, new))) == f"{key}: {problem}"


def test_a_table_replaced_by_its_value_is_named(tmp_path: Path) -> None:
    table = '[gravity_m_per_s2]\nvalue = 10.0\nsource_keys = ["FakeGravity2000"]\n'
    text = "gravity_m_per_s2 = 10.0\n" + _changed((table, ""))
    assert _problem(tmp_path, text) == "gravity_m_per_s2: must be a table, not a decimal number"
    text = "ingates = [1]\n" + EXAMPLE[: EXAMPLE.index("[[ingates]]")]
    assert _problem(tmp_path, text) == "ingates[1]: must be a table, not a whole number"


@pytest.mark.parametrize("number", ["nan", "inf", "-inf", "1e999"])
@pytest.mark.parametrize(
    ("old", "new", "key"),
    [
        ("gate_level_m = 0.0", "gate_level_m = {}", "gate_level_m"),
        ("[0.0005]", "[0.0005, {}]", "riser_volumes_m3[2]"),
        ("value = 7000.0", "value = {}", "density_liquid_kg_per_m3.value"),
        ("max = 0.6", "max = {}", "loss_coefficient.valid_range.max"),
        ("[1, 2, 2]", "[1, {}, 2]", "gating_ratio.ratio[2]"),
        ("[0.2, 0.05, 0.0]", "[{}, 0.05, 0.0]", "ingates[2].point_m[1]"),
        ("area_m2 = 0.0005", "area_m2 = {}", "ingates[1].area_m2"),
    ],
)
def test_nan_and_infinity_are_refused(
    tmp_path: Path, old: str, new: str, key: str, number: str
) -> None:
    message = _problem(tmp_path, _changed((old, new.format(number))))
    assert message == f"{key}: must be a finite number, not {float(number)}"


def test_an_integer_too_large_for_a_number_is_named(tmp_path: Path) -> None:
    # Hexadecimal: Python reads any number of digits, but does not show this many.
    text = _changed(("gating_mass_kg = 5", f"gating_mass_kg = 0x1{'0' * 5000}"))
    assert _problem(tmp_path, text) == "gating_mass_kg: is too large for a number"


@pytest.mark.parametrize(
    ("old", "new", "key", "problem"),
    [
        ('"sand"', '"Sand"', "mold_class", "must be one of sand, permanent, not 'Sand'"),
        (
            '"gross_poured"',
            '"net"',
            "pour_time.sqrt_mass.mass_basis",
            "must be one of casting, gross_poured, not 'net'",
        ),
        (
            '"unpressurized"',
            '""',
            "gating_ratio.system_type",
            "must be one of unpressurized, pressurized, naturally_pressurized, not ''",
        ),
    ],
)
def test_a_word_that_is_not_a_choice_is_named(
    tmp_path: Path, old: str, new: str, key: str, problem: str
) -> None:
    assert _problem(tmp_path, _changed((old, new))) == f"{key}: {problem}"


@pytest.mark.parametrize(
    ("texts", "found"),
    [
        ((SQRT_MASS, CHART), "sqrt_mass and chart"),
        ((MANUAL, SQRT_MASS), "sqrt_mass and manual"),
        ((SQRT_MASS, CHART, MANUAL), "sqrt_mass and chart and manual"),
        (("\n[pour_time]\n",), "none"),
    ],
)
def test_not_exactly_one_pour_time_method_is_refused(
    tmp_path: Path, texts: tuple[str, ...], found: str
) -> None:
    message = _problem(tmp_path, _changed((SQRT_MASS, "".join(texts))))
    assert (
        message == f"pour_time: give exactly one method of sqrt_mass, chart, manual; found {found}"
    )


@pytest.mark.parametrize(("line", "number"), [("area_m2 = 0.0005\n", 1), ("area_m2 = 0.0006\n", 2)])
def test_areas_for_only_some_ingates_are_refused(tmp_path: Path, line: str, number: int) -> None:
    message = _problem(tmp_path, _changed((line, "")))
    assert message.startswith(f"ingates[{number}].area_m2: missing, but another ingate has it")


def test_a_filter_without_a_criterion_is_refused(tmp_path: Path) -> None:
    text = EXAMPLE[: EXAMPLE.index("capacity_kg_per_m2")]
    assert _problem(tmp_path, text) == (
        "filters: give at least one of capacity_kg_per_m2 and filter_to_choke_ratio"
    )


@pytest.mark.parametrize(
    ("masses", "key", "problem"),
    [
        ("[10.0]", "pour_time.chart.mass_kg", "needs at least 2 points, not 1"),
        ("[10.0, 20.0]", "pour_time.chart.pour_time_s", "has 3 points, but mass_kg has 2"),
        (
            "[10.0, 20.0, 20.0]",
            "pour_time.chart.mass_kg[3]",
            "20.0 is not above the point before it, 20.0",
        ),
        (
            "[-1.7e308, 1.7e308, 1.75e308]",
            "pour_time.chart.mass_kg",
            "the points are too far apart to interpolate",
        ),
    ],
)
def test_a_chart_that_is_not_a_table_is_refused(
    tmp_path: Path, masses: str, key: str, problem: str
) -> None:
    text = _changed((SQRT_MASS, CHART.replace("[10, 20.0, 40.0]", masses)))
    assert _problem(tmp_path, text) == f"{key}: {problem}"


def test_a_validity_range_in_the_wrong_order_is_refused(tmp_path: Path) -> None:
    assert _problem(tmp_path, _changed(("min = 0.4", "min = 0.7"))) == (
        "loss_coefficient.valid_range.min: 0.7 is greater than max, 0.6"
    )


@pytest.mark.parametrize(
    ("key", "problem"),
    [
        ("TODO(source)", "leave source_keys empty instead of TODO(source)"),
        ("Fake 2000", "'Fake 2000' is not a valid source key"),
        ("", "'' is not a valid source key"),
        ("Fake2000\\n", "'Fake2000\\n' is not a valid source key"),
    ],
)
def test_a_text_that_is_not_a_source_key_is_refused(tmp_path: Path, key: str, problem: str) -> None:
    text = _changed(('["FakeGravity2000"]', f'["{key}"]'))
    assert _problem(tmp_path, text) == f"gravity_m_per_s2.source_keys[1]: {problem}"


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (b"metal_level_m = \n", "invalid TOML: "),
        (b"metal_level_m = 1\nmetal_level_m = 2\n", "invalid TOML: "),
        (b"# \xb0C\n", "not valid UTF-8 "),
    ],
)
def test_a_file_that_is_not_toml_is_named(tmp_path: Path, content: bytes, problem: str) -> None:
    path = tmp_path / "gating.toml"
    path.write_bytes(content)
    with pytest.raises(GatingInputFileError) as caught:
        read_gating_input_file(path)
    assert str(caught.value).startswith(f"{path}: {problem}")


def test_a_file_that_cannot_be_read_is_named(tmp_path: Path) -> None:
    for path in (tmp_path / "missing.toml", tmp_path):
        with pytest.raises(GatingInputFileError) as caught:
            read_gating_input_file(path)
        assert str(caught.value).startswith(f"{path}: cannot read file: ")
        assert isinstance(caught.value.__cause__, OSError)


# -- the mold top of the levels --------------------------------------------------------

_METAL_LEVEL = "metal_level_m = 0.2\n"


def test_the_mold_top_of_the_levels_is_read_and_changes_no_input(tmp_path: Path) -> None:
    assert _read(tmp_path, EXAMPLE).mold_top is None
    read = _read(tmp_path, _changed((_METAL_LEVEL, f"{_METAL_LEVEL}mold_top = [0, 0.6, -0.8]\n")))
    assert read.mold_top == MoldOrientation(up=(0.0, 0.6, -0.8))
    assert read.to_inputs() == EXAMPLE_INPUTS


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        ('"+z"', "mold_top: must be an array of numbers, not a string"),
        ("[0.0, 1.0]", "mold_top: must have 3 numbers, not 2"),
        ("[0.0, 0.0, true]", "mold_top[3]: must be a number, not a boolean"),
        ("[0.0, 0.0, nan]", "mold_top[3]: must be a finite number, not nan"),
        ("[0.0, 0.0, 0.0]", "mold_top: must be a unit vector, not one of length 0"),
        ("[0.0, 0.0, 2.0]", "mold_top: must be a unit vector, not one of length 2"),
        ("[0.0, 0.0, 1.00000001]", "mold_top: must be a unit vector, not one of length 1.00000001"),
        (
            "[1e308, 1e308, 1e308]",
            "mold_top: must be a unit vector, not one of length 1.73205080757e+308",
        ),
    ],
)
def test_an_unusable_mold_top_is_named(tmp_path: Path, value: str, problem: str) -> None:
    text = _changed((_METAL_LEVEL, f"{_METAL_LEVEL}mold_top = {value}\n"))
    assert _problem(tmp_path, text) == problem


def test_mold_tops_that_differ_by_rounding_are_the_same() -> None:
    up = MoldOrientation.from_axis("+z")
    residue = MoldOrientation(up=(6.1e-17, -0.0, 1.0))
    assert residue != up
    assert same_mold_top(residue, up)
    assert same_mold_top(up, residue)
    tilted = MoldOrientation(up=(2 * UNIT_LENGTH_TOLERANCE, 0.0, 1.0))
    assert not same_mold_top(tilted, up)
    assert not same_mold_top(MoldOrientation.from_axis("-z"), up)


# -- writing ---------------------------------------------------------------------------


def _content(tmp_path: Path, **changes: Any) -> GatingInputFile:
    """The content of :data:`EXAMPLE` with ``changes``, to be written to another file."""
    return dataclasses.replace(_read(tmp_path, EXAMPLE), path=tmp_path / "out.toml", **changes)


@pytest.mark.parametrize("pour_time", [SQRT_MASS, CHART, MANUAL], ids=["sqrt", "chart", "manual"])
def test_a_written_file_reads_back_to_the_same_content(tmp_path: Path, pour_time: str) -> None:
    content = dataclasses.replace(
        _read(tmp_path, _changed((SQRT_MASS, pour_time))), path=tmp_path / "out.toml"
    )
    write_gating_input_file(content)
    assert read_gating_input_file(content.path) == content


def test_a_mold_top_is_written_with_all_its_digits(tmp_path: Path) -> None:
    third = 1 / 3**0.5
    content = _content(tmp_path, mold_top=MoldOrientation(up=(third, -third, third)))
    write_gating_input_file(content)
    assert read_gating_input_file(content.path) == content


def test_the_optional_parts_are_left_out_of_a_written_file(tmp_path: Path) -> None:
    content = _content(
        tmp_path,
        gate_level_m=None,
        riser_volumes_m3=(),
        flow_split=None,
        filters=None,
        loss_coefficient=LossCoefficientInput(value=0.5, source_keys=()),
        ingates=(IngateInput((0.0, 0.05, 0.0)),),
    )
    write_gating_input_file(content)
    text = content.path.read_text(encoding="utf-8")
    for key in (
        "gate_level_m",
        "mold_top",
        "riser_volumes_m3",
        "flow_split",
        "filters",
        "valid_range",
        "effective_head_method",
        "area_m2",
    ):
        assert key not in text
    assert read_gating_input_file(content.path) == content


@pytest.mark.parametrize("number", [0.1 + 0.2, 1 / 3, 5e-324, 1e-7, 1e22, 1.7976931348623157e308])
def test_a_number_is_written_with_all_its_digits(tmp_path: Path, number: float) -> None:
    content = _content(tmp_path, metal_level_m=number, gate_level_m=-number)
    write_gating_input_file(content)
    back = read_gating_input_file(content.path)
    assert (back.metal_level_m, back.gate_level_m) == (number, -number)


def test_only_the_filter_count_is_written_as_a_whole_number(tmp_path: Path) -> None:
    ten = SourcedValue(10, ("K",))
    content = _content(
        tmp_path,
        metal_level_m=2,
        riser_volumes_m3=(0, 1),
        gravity_m_per_s2=ten,
        filters=FilterInput(count=3, capacity_kg_per_m2=ten),
    )
    write_gating_input_file(content)
    lines = content.path.read_text(encoding="utf-8").splitlines()
    for line in (
        "metal_level_m = 2.0",
        "riser_volumes_m3 = [0.0, 1.0]",
        'gravity_m_per_s2 = { value = 10.0, source_keys = ["K"] }',
        "count = 3",
        'capacity_kg_per_m2 = { value = 10.0, source_keys = ["K"] }',
    ):
        assert line in lines
    assert read_gating_input_file(content.path) == content


@pytest.mark.parametrize("key", ['a"b', "a\\b", "a\x00b", "a\x7fb", "Żółć2000", "\U0001f600"])
def test_every_valid_source_key_can_be_written(tmp_path: Path, key: str) -> None:
    content = _content(tmp_path, gravity_m_per_s2=SourcedValue(10.0, (key,)))
    write_gating_input_file(content)
    assert read_gating_input_file(content.path) == content


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"metal_level_m": float("nan")}, "metal_level_m: must be a finite number"),
        ({"mold_class": "clay"}, "mold_class: must be one of"),
        ({"ingates": ()}, "ingates: missing"),
        (
            {"ingates": (IngateInput((0.0, 0.0, 0.0), 1.0), IngateInput((0.0, 0.0, 0.0)))},
            "ingates[2].area_m2: missing",
        ),
        ({"filters": FilterInput(count=1)}, "filters: give at least one of"),
        (
            {"gravity_m_per_s2": SourcedValue(10.0, ("two words",))},
            "gravity_m_per_s2.source_keys[1]: 'two words' is not a valid source key",
        ),
        (
            {"gravity_m_per_s2": SourcedValue(10.0, ("a\ud800",))},
            "a source key is not valid text",
        ),
        (
            {
                "loss_coefficient": LossCoefficientInput(
                    value=0.5,
                    source_keys=(),
                    valid_range=ValidityRange(min=0.4, max=0.6, unit="m"),
                )
            },
            "a value would not be read back as it is",
        ),
        ({"metal_level_m": 10**400}, "a value cannot be written: int too large"),
        ({"filters": FilterInput(count=10**5000)}, "a value cannot be written: "),
        (
            {"filters": FilterInput(count=True, capacity_kg_per_m2=SourcedValue(1.0, ()))},
            "filters.count: must be a whole number, not a boolean",
        ),
    ],
)
def test_what_the_format_cannot_hold_is_not_written(
    tmp_path: Path, changes: dict[str, Any], problem: str
) -> None:
    content = _content(tmp_path, **changes)
    content.path.write_text("before", encoding="utf-8")
    with pytest.raises(GatingInputFileError) as caught:
        write_gating_input_file(content)
    assert caught.value.message.startswith(problem)
    assert content.path.read_text(encoding="utf-8") == "before"


def test_a_file_that_cannot_be_written_is_named(tmp_path: Path) -> None:
    content = dataclasses.replace(_content(tmp_path), path=tmp_path / "missing" / "out.toml")
    with pytest.raises(GatingInputFileError, match="cannot write file") as caught:
        write_gating_input_file(content)
    assert caught.value.path == content.path


def test_the_module_does_not_import_qt() -> None:
    code = (
        "import sys, mrfoundry.app.gating_input_file\n"
        "print([name for name in sys.modules if name.startswith(('PySide6', 'vtk', 'pyvista'))])"
    )
    run = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env=dict(os.environ),
    )
    assert run.stdout.strip() == "[]"
