"""``mrf gating``: the printed and written numbers are those of ``calculate_gating``.

Every input is fictitious: round numbers, not values of a real alloy, foundry or filter, and
source keys that name no real source.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import trimesh

from mrfoundry.app import cli, cli_gating
from mrfoundry.app.feeding_zone_rows import MISSING_ASCII
from mrfoundry.app.gating_input_file import read_gating_input_file
from mrfoundry.app.gating_rows import GatingQuantity, GatingRows, MissingSizing, gating_rows
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.core.validity import Result, WarningCode
from mrfoundry.project import MoldOrientation, Project, load_project, save_project
from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY, build_versions
from mrfoundry.report.gating_page import render_gating_page
from mrfoundry.report.gating_section import render_gating_section
from mrfoundry.rules.gating import MOLD_CLASS_QUANTITY
from mrfoundry.workflow import (
    ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY,
    ENTERED_INGATE_AREA_QUANTITY,
    OPEN_INGATE_AREA_QUANTITY,
    GatingCalculation,
    GatingInputs,
    PourTimeMethod,
    calculate_gating,
    import_casting_model_from_project,
)

CLI_DOC = Path(__file__).resolve().parents[3] / "docs" / "cli.md"

INPUTS = """
gate_level_m = 0.0
metal_level_m = 0.17
gating_mass_kg = 1.0
mold_class = "sand"

[density_liquid_kg_per_m3]
value = 7000.0
source_keys = ["FakeLiquid2000"]

[density_solid_kg_per_m3]
value = 8000.0
source_keys = ["FakeSolid2000"]

[loss_coefficient]
value = 0.5
source_keys = ["FakeMu2000"]
effective_head_method = "fill_profile"

[gravity_m_per_s2]
value = 10.0
source_keys = ["FakeGravity2000"]

[pour_time.manual]
pour_time_s = 4.0

[gating_ratio]
ratio = [1, 2, 2]
system_type = "unpressurized"
source_keys = ["FakeRatio2000"]

[velocity_limit]
velocity_limit_m_per_s = { value = 0.5, source_keys = ["FakeLimit2000"] }
verified = true

[[ingates]]
point_m = [0.0, 0.04, 0.0]
"""
"""The 120 x 80 x 40 mm block has 3.072 kg of this fictitious metal."""

FILTERS = """
[filters]
count = 1
filter_to_choke_ratio = { value = 4.0, source_keys = ["FakeFilter2000"] }
"""

CAPACITY = 'capacity_kg_per_m2 = { value = 10000.0, source_keys = ["FakeCapacity2000"] }\n'
"""Goes after :data:`FILTERS`."""

SQRT_MASS = """[pour_time.sqrt_mass]
coefficient_s_per_sqrt_kg = { value = 2.0, source_keys = ["FakeS2000"] }
mass_basis = "gross_poured"
"""

CHART = """[pour_time.chart]
mass_kg = [10.0, 20.0]
pour_time_s = [4.0, 6.0]
mass_basis = "gross_poured"
source_keys = ["FakeChart2000"]
"""
"""Fictitious chart that starts above the poured mass."""

MANUAL = "[pour_time.manual]\npour_time_s = 4.0\n"
GATE_LEVEL = "gate_level_m = 0.0\n"
POINT = "point_m = [0.0, 0.04, 0.0]\n"


def _main(capsys: pytest.CaptureFixture[str], *args: str | Path) -> tuple[int, str, str]:
    capsys.readouterr()
    code = cli.main([str(arg) for arg in args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _set_mold(capsys: pytest.CaptureFixture[str], project: Path, *options: str) -> None:
    code, _, err = _main(capsys, "set-mold", project, *options)
    assert code == cli.EXIT_OK, err


@pytest.fixture
def bare_project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    """The block of docs/cli.md, without a mold top."""
    mesh = trimesh.creation.box((120.0, 80.0, 40.0))
    mesh.apply_translation((60.0, 40.0, 20.0))
    model, project = tmp_path / "block.stl", tmp_path / "block.mrcast"
    mesh.export(model)
    code, _, err = _main(capsys, "import", model, "-o", project, "--unit", "mm")
    assert code == cli.EXIT_OK, err
    return project


@pytest.fixture
def project(bare_project: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    _set_mold(capsys, bare_project, "--top", "+z")
    return bare_project


_GATING_RATIO_WITHOUT_SOURCE = (
    "this value was given without a source, so the result has low confidence: gating ratio "
    "(gating_ratio); enter the BibTeX key of the source in the source_keys of the field in "
    "parentheses"
)


def _changed(*changes: tuple[str, str]) -> str:
    """:data:`INPUTS` with every first text, found exactly once, replaced by the second."""
    text = INPUTS
    for old, new in changes:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


def _write(project: Path, text: str = INPUTS) -> Path:
    path = project.with_name("inputs.toml")
    path.write_text(text, encoding="utf-8")
    return path


def _expected(
    project: Path, inputs: Path, gate_level_m: float | None = None
) -> Result[GatingCalculation]:
    """A direct call of the calculation, so the command cannot have a formula of its own."""
    loaded = load_project(project)
    reference = loaded.project.casting_model
    assert reference is not None
    assert reference.mold_orientation is not None
    return calculate_gating(
        import_casting_model_from_project(loaded, build_reader_registry()).mesh,
        reference.mold_orientation.up,
        read_gating_input_file(inputs).to_inputs(gate_level_if_absent_m=gate_level_m),
    )


def _lines(stdout: str) -> dict[str, str]:
    """The printed values by label, without the last line ``wrote <JSON file>``."""
    lines = [line for line in stdout.splitlines() if not line.startswith("wrote ")]
    pairs = [line.split(": ", 1) for line in lines]
    assert len({key for key, _ in pairs}) == len(pairs), "two lines have the same label"
    return {key: value for key, value in pairs}


def _assert_every_row_is_printed(rows: GatingRows, printed: dict[str, str]) -> None:
    assert rows.rows
    for row in rows.rows:
        label = cli_gating._LABELS[row.quantity]
        label += "" if row.number is None else f" {row.number}"
        label += " (for comparison only)" if row.comparison else ""
        assert printed[label] == f"{row.cell.text} {row.cell.unit}".strip()


def test_every_row_warning_and_source_key_is_printed(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = _changed(
        ('mold_class = "sand"\n', 'mold_class = "sand"\nriser_volumes_m3 = [1e-4, 5e-5]\n'),
        ('["FakeRatio2000"]', "[]"),
        (POINT, "point_m = [0.0, 0.04, 0.01]\n\n[[ingates]]\npoint_m = [0.12, 0.04, 0.0]\n"),
    )
    inputs = _write(project, text + FILTERS)
    before = project.read_bytes()
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert code == cli.EXIT_OK
    assert project.read_bytes() == before

    result = _expected(project, inputs)
    rows = gating_rows(result.value, missing=MISSING_ASCII)
    printed = _lines(out)
    _assert_every_row_is_printed(rows, printed)
    assert {row.quantity for row in rows.rows} == set(GatingQuantity) - {
        GatingQuantity.FILTER_AREA_FROM_CAPACITY  # the file gives no capacity
    }
    first, second = rows.ingates
    assert first.level_above_gate.text == "10"
    for ingate in (first, second):
        assert printed[f"ingate {ingate.number}"] == (
            "moved 0 mm to the casting surface, "
            f"level above the reference gate level {ingate.level_above_gate.text} mm, "
            f"area {ingate.area.text} cm2, mean flow {ingate.flow.text} cm3/s, "
            f"mean velocity {ingate.velocity.text} m/s, velocity limit 0.5 m/s, within the limit"
        )
    assert printed["source keys"] == ", ".join(result.source_keys)
    assert "FakeFilter2000" in result.source_keys
    # The riser volumes, the ingate level and the missing source each give a warning.
    assert len(result.warnings) >= 3
    (missing,) = [w for w in result.warnings if w.code is WarningCode.MISSING_SOURCE]
    texts = [
        _GATING_RATIO_WITHOUT_SOURCE if warning is missing else warning.message
        for warning in result.warnings
    ]
    assert err.splitlines() == [f"warning: {text}" for text in texts]
    assert printed["warnings"] == str(len(result.warnings))
    assert "not validated against measured pours" in printed["model"]
    assert printed["stored"] == "nothing is stored in the project"
    assert printed["choke by the gating ratio"] == "sprue bottom"
    assert printed["required filter area from"] == "the ratio of the filter area to the choke area"
    assert "not calculated" not in printed


def test_an_ingate_above_the_metal_is_left_out_of_every_output(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = _changed(
        ("metal_level_m = 0.17", "metal_level_m = 0.03"),
        (POINT, "point_m = [0.0, 0.04, 0.035]\n\n[[ingates]]\npoint_m = [0.12, 0.04, 0.0]\n"),
    )
    output, page = project.with_name("out.json"), project.with_name("out.html")
    options = ("--inputs", _write(project, text), "--json", output, "--html", page)
    code, out, err = _main(capsys, "gating", project, *options)
    assert code == cli.EXIT_OK, err
    printed = _lines(out)
    assert printed["ingate 1"] == (
        "moved 0 mm to the casting surface, level above the reference gate level 35 mm, "
        "left out: not below the metal level"
    )
    assert f"mean flow {printed['mean volume flow']}" in printed["ingate 2"]
    (warning,) = [line for line in err.splitlines() if "left out" in line]
    assert warning.startswith("warning: ingate 1 of 2 lies ")

    left_out, kept = json.loads(output.read_text("utf-8"))["ingates"]
    for key, unit in (("area", "m2"), ("flow", "m3/s"), ("velocity", "m/s")):
        assert left_out[key] == {"value": None, "unit": unit}
        assert kept[key]["value"] > 0.0
    assert left_out["exceeds_limit"] is None
    assert (left_out["left_out"], kept["left_out"]) == (True, False)
    assert "<strong>left out</strong>" in page.read_text("utf-8")


def test_with_every_ingate_left_out_the_inputs_of_the_velocities_are_not_used(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = _changed(
        ("metal_level_m = 0.17", "metal_level_m = 0.03\nflow_split = [1.0]"),
        (POINT, "point_m = [0.0, 0.04, 0.035]\narea_m2 = 1e-4\n"),
    )
    output, page = project.with_name("out.json"), project.with_name("out.html")
    options = ("--inputs", _write(project, text + FILTERS), "--json", output, "--html", page)
    code, out, err = _main(capsys, "gating", project, *options)
    assert code == cli.EXIT_OK, err
    printed = _lines(out)
    assert printed["ingate 1"].endswith("left out: not below the metal level")
    assert "choke area" in printed
    assert printed["input ingate velocity limit (not used)"] == "0.5 m/s, verified"
    assert printed["input flow split (not used)"] == "1"
    assert printed["input ingate 1"] == "point (0, 40, 35) mm, area 1 cm2 (not used)"
    assert "input gravity g" in printed
    assert "input number of filters" in printed

    inputs = json.loads(output.read_text("utf-8"))["inputs"]
    unused = (inputs["velocity_limit"], inputs["flow_split"], inputs["ingates"][0]["area"])
    assert [item["used"] for item in unused] == [False] * 3
    assert inputs["gravity"]["used"] is True
    assert "Ingate velocity limit (not used)" in page.read_text("utf-8")


def _input_labels(printed: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in printed.items() if key.startswith("input ")}


def test_the_inputs_that_are_not_in_the_result_are_printed_with_their_units(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = _changed(
        ('mold_class = "sand"\n', 'mold_class = "sand"\nriser_volumes_m3 = [1e-4, 5e-5]\n'),
        ("value = 7000.0", "value = 7000.125"),
        ('"fill_profile"', '"fill_profile"\nvalid_range = { min = 0.25, max = 0.75 }'),
        (MANUAL, SQRT_MASS),
    )
    code, out, err = _main(
        capsys, "gating", project, "--inputs", _write(project, text + FILTERS + CAPACITY)
    )
    assert code == cli.EXIT_OK, err
    assert _input_labels(_lines(out)) == {
        "input liquid density": "7000.125 kg/m3",
        "input loss coefficient mu": (
            "0.5, valid range [0.25, 0.75], determined with the effective head from the real shape"
        ),
        "input gravity g": "10 m/s2",
        "input mold class": "sand mold",
        "input gating ratio": "1 : 2 : 2 (sprue bottom : runner : ingates), unpressurized",
        "input ingate velocity limit": "0.5 m/s, verified",
        "input flow split": "not given, in proportion to the ingate areas",
        "input number of filters": "1",
        "input filter capacity": "10000 kg/m2",
        "input filter area over the choke area": "4",
        "input solid density": "8000 kg/m3",
        "input riser volume 1": "100 cm3",
        "input riser volume 2": "50 cm3",
        "input pour time coefficient s": "2 s/kg^0.5, for the gross poured mass",
        "input ingate 1": "point (0, 40, 0) mm, area from the gating ratio",
    }


@pytest.mark.parametrize(
    ("head_method", "head_words"),
    [("two_heights", "from two heights"), ("other", "by another method")],
)
def test_the_chosen_inputs_are_words_in_the_text_and_identifiers_in_the_json(
    project: Path, capsys: pytest.CaptureFixture[str], head_method: str, head_words: str
) -> None:
    text = _changed(
        ('"fill_profile"', f'"{head_method}"'),
        ('mold_class = "sand"', 'mold_class = "permanent"'),
        ("[1, 2, 2]", "[1, 1, 1]"),
        ('"unpressurized"', '"naturally_pressurized"'),
    )
    output = project.with_name("out.json")
    code, out, err = _main(
        capsys, "gating", project, "--inputs", _write(project, text), "--json", output
    )
    assert code == cli.EXIT_OK, err
    printed = _lines(out)
    assert (
        printed["input loss coefficient mu"]
        == f"0.5, determined with the effective head {head_words}"
    )
    assert printed["input mold class"] == "permanent mold"
    assert printed["input gating ratio"] == (
        "1 : 1 : 1 (sprue bottom : runner : ingates), naturally pressurized"
    )

    inputs = json.loads(output.read_text("utf-8"))["inputs"]
    assert inputs["loss_coefficient"]["effective_head_method"] == head_method
    assert inputs["mold_class"]["value"] == "permanent"
    assert inputs["gating_ratio"]["system_type"] == "naturally_pressurized"


def test_the_other_forms_of_the_inputs_are_printed_and_written(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    second = "area_m2 = 2e-4\n\n[[ingates]]\npoint_m = [0.12, 0.04, 0.0]\narea_m2 = 3e-4\n"
    text = _changed(
        ('mold_class = "sand"\n', 'mold_class = "sand"\nflow_split = [0.25, 0.75]\n'),
        ('effective_head_method = "fill_profile"\n', ""),
        ("verified = true", "verified = false"),
        (POINT, POINT + second),
    )
    output = project.with_name("out.json")
    code, out, err = _main(
        capsys, "gating", project, "--inputs", _write(project, text), "--json", output
    )
    assert code == cli.EXIT_OK, err
    printed = _input_labels(_lines(out))
    assert printed["input loss coefficient mu"] == "0.5, effective-head method not stated"
    assert printed["input ingate velocity limit"] == "0.5 m/s, not verified"
    assert printed["input flow split"] == "0.25, 0.75"
    assert printed["input ingate 1"] == "point (0, 40, 0) mm, area 2 cm2"
    assert printed["input ingate 2"] == "point (120, 40, 0) mm, area 3 cm2"
    # No filters, no risers, and the entered pour time is a row of the result.
    assert not [label for label in printed if "filter" in label or "riser" in label]
    assert not [label for label in printed if "pour time" in label]
    assert _lines(out)["pour time"] == "4 s"

    inputs = json.loads(output.read_text("utf-8"))["inputs"]
    assert inputs["loss_coefficient"]["effective_head_method"] is None
    assert inputs["velocity_limit"]["verified"] is False
    assert inputs["flow_split"] == {"value": [0.25, 0.75], "unit": "1", "used": True}
    assert inputs["filters"] is None
    assert inputs["riser_volumes"] == {"value": [], "unit": "m3", "used": True}
    assert inputs["pour_time"] == {"entered": {"value": 4.0, "unit": "s", "used": True}}
    assert [ingate["area"]["value"] for ingate in inputs["ingates"]] == [2e-4, 3e-4]


@pytest.mark.parametrize(
    ("change", "label", "shown", "key", "value"),
    [
        (("value = 7000.0", "value = 7.0"), "liquid density", "7 kg/m3", "density_liquid", 7.0),
        (
            ("value = 0.5\nsource_keys", "value = 0.05\nsource_keys"),
            "loss coefficient mu",
            "0.05, determined with the effective head from the real shape",
            "loss_coefficient",
            0.05,
        ),
        (("value = 10.0", "value = 1000.0"), "gravity g", "1000 m/s2", "gravity", 1000.0),
    ],
)
def test_a_value_in_the_wrong_unit_shows_in_the_output(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    change: tuple[str, str],
    label: str,
    shown: str,
    key: str,
    value: float,
) -> None:
    output = project.with_name("out.json")
    code, out, err = _main(
        capsys, "gating", project, "--inputs", _write(project, _changed(change)), "--json", output
    )
    assert code == cli.EXIT_OK, err
    assert _lines(out)[f"input {label}"] == shown
    assert json.loads(output.read_text("utf-8"))["inputs"][key]["value"] == value


def test_the_printed_inputs_are_those_passed_to_the_calculation(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import mrfoundry.workflow as workflow

    passed: list[GatingInputs] = []
    shown: list[GatingInputs] = []
    real, real_lines, real_json = calculate_gating, cli_gating.gating_lines, cli_gating.gating_json

    def calculate(mesh: Any, up: Any, inputs: GatingInputs) -> Result[GatingCalculation]:
        passed.append(inputs)
        return real(mesh, up, inputs)

    def lines(rows: GatingRows, **kwargs: Any) -> list[str]:
        shown.append(kwargs["inputs"])
        return real_lines(rows, **kwargs)

    def text(rows: GatingRows, **kwargs: Any) -> str:
        shown.append(kwargs["inputs"])
        return real_json(rows, **kwargs)

    monkeypatch.setattr(workflow, "calculate_gating", calculate)
    monkeypatch.setattr(cli_gating, "gating_lines", lines)
    monkeypatch.setattr(cli_gating, "gating_json", text)
    output = project.with_name("out.json")
    code, _, err = _main(capsys, "gating", project, "--inputs", _write(project), "--json", output)
    assert code == cli.EXIT_OK, err
    (used,) = passed
    assert len(shown) == 2
    assert all(inputs is used for inputs in shown)


def test_the_warnings_of_the_model_import_are_printed_and_written(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import mrfoundry.workflow as workflow
    from mrfoundry.workflow import ImportResult

    real = workflow.import_casting_model_from_project

    class _Warning:
        code = "fictitious"
        message = "fictitious import warning"

    class _Imported:
        def __init__(self, imported: ImportResult) -> None:
            self.mesh, self.warnings = imported.mesh, (_Warning(),)
            self.sha256 = imported.sha256
            self.source_unit, self.scale_to_m = imported.source_unit, imported.scale_to_m

    monkeypatch.setattr(
        workflow,
        "import_casting_model_from_project",
        lambda *args, **kwargs: _Imported(real(*args, **kwargs)),
    )
    output = project.with_name("out.json")
    page = project.with_name("out.html")
    argv: list[str | Path] = [
        "gating",
        project,
        "--inputs",
        _write(project),
        "--json",
        output,
        "--html",
        page,
    ]
    code, out, err = _main(capsys, *argv)
    assert code == cli.EXIT_OK
    assert "<li>fictitious import warning</li>" in page.read_text("utf-8")
    assert err.splitlines()[0] == "warning: fictitious import warning"
    assert _lines(out)["warnings"] == str(len(err.splitlines()))
    document = json.loads(output.read_text("utf-8"))
    assert document["import_warnings"] == ["fictitious import warning"]


def test_the_distance_an_ingate_point_was_moved_is_printed_and_written(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 0.25 m beside the block: the calculation moves it to the side face without a warning.
    inputs = _write(project, _changed((POINT, "point_m = [-0.25, 0.04, 0.0]\n")))
    output = project.with_name("out.json")
    code, out, _ = _main(capsys, "gating", project, "--inputs", inputs, "--json", output)
    assert code == cli.EXIT_OK
    assert _lines(out)["ingate 1"].startswith("moved 250 mm to the casting surface, ")
    (ingate,) = json.loads(output.read_text("utf-8"))["ingates"]
    assert ingate["snap_distance"] == {"value": pytest.approx(0.25), "unit": "m"}


@pytest.mark.parametrize(
    ("ratio", "system_type", "text"),
    [
        ("[1, 1, 1]", "naturally_pressurized", "sprue bottom"),
        ("[2, 2, 1]", "pressurized", "ingates (their total area)"),
    ],
)
def test_the_choke_element_is_named(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    ratio: str,
    system_type: str,
    text: str,
) -> None:
    inputs = _write(
        project, _changed(("[1, 2, 2]", ratio), ('"unpressurized"', f'"{system_type}"'))
    )
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert code == cli.EXIT_OK, err
    assert _lines(out)["choke by the gating ratio"] == text


def test_a_project_without_a_casting_model_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "empty.mrcast"
    now = datetime.now(UTC)
    save_project(Project(name="empty", created_at=now, modified_at=now), project, {})
    code, out, err = _main(capsys, "gating", project, "--inputs", _write(project))
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == "error: project 'empty' has no casting model\n"


def test_a_velocity_above_the_limit_is_marked(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(project, _changed(("{ value = 0.5, ", "{ value = 0.1, ")))
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert code == cli.EXIT_OK
    assert _lines(out)["ingate 1"].endswith("velocity limit 0.1 m/s, above the limit")
    assert err.startswith("warning: ")


def test_the_warning_about_the_smallest_element_is_shown_with_entered_areas(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 0.1 cm2 is far below the calculated choke, so the ingate is the smallest element.
    inputs = _write(project, _changed((POINT, POINT + "area_m2 = 1e-5\n")))
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert code == cli.EXIT_OK
    (warning,) = [
        warning
        for warning in _expected(project, inputs).warnings
        if warning.quantity == ENTERED_INGATE_AREA_QUANTITY
    ]
    assert f"warning: {warning.message}" in err.splitlines()
    assert "area 0.1 cm2" in _lines(out)["ingate 1"]


def test_with_a_filter_a_warning_explains_that_the_open_ingates_are_the_smallest_element(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The metal level and two of three ingates are at the top of the block, 40 mm. 4.072 kg in 4 s
    # are 4.072 / (7000 * 4) = 1.4542857e-4 m3/s. The effective head is 0.04 / 4 = 0.01 m, so the
    # choke is that flow over 0.5 sqrt(0.2) m/s, 6.50376e-4 m2. With 1 : 2 : 2 each ingate has 2/3.
    top = (
        "\n[[ingates]]\npoint_m = [0.12, 0.04, 0.04]\n\n[[ingates]]\npoint_m = [0.12, 0.06, 0.04]\n"
    )
    changes = (("metal_level_m = 0.17", "metal_level_m = 0.04"), (POINT, POINT + top))
    inputs = _write(project, _changed(*changes) + FILTERS)
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert code == cli.EXIT_OK, err
    assert _lines(out)["choke by the gating ratio"] == "sprue bottom"
    (warning,) = [
        warning
        for warning in _expected(project, inputs).warnings
        if warning.quantity == OPEN_INGATE_AREA_QUANTITY
    ]
    printed = err.splitlines()
    index = printed.index(f"warning: {warning.message}")
    assert (
        "0.000433584 m2 (4.33584 cm2) in total, are narrower than the calculated choke, "
        in (printed[index])
    )
    assert "0.000650376 m2 (6.50376 cm2): they are the smallest element" in printed[index]
    assert "chokes at the ingate;" in printed[index + 1]


def test_warnings_with_the_same_text_are_printed_with_their_code(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(
        project,
        _changed(
            ('mold_class = "sand"', 'mold_class = "permanent"'),
            ('["FakeRatio2000"]', "[]"),  # a warning with a text of its own
        ),
    )
    output = project.with_name("out.json")
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs, "--json", output)
    assert code == cli.EXIT_OK
    warnings = _expected(project, inputs).warnings
    mold = [warning for warning in warnings if warning.quantity == MOLD_CLASS_QUANTITY]
    assert [warning.code.value for warning in mold] == ["out_of_range", "low_confidence"]
    assert len({warning.message for warning in mold}) == 1
    others = [warning for warning in warnings if warning.quantity != MOLD_CLASS_QUANTITY]
    assert others
    lines = err.splitlines()
    assert lines == [
        f"warning: {warning.code.value}: {warning.message}"
        if warning in mold
        else f"warning: {_GATING_RATIO_WITHOUT_SOURCE}"
        if warning.code is WarningCode.MISSING_SOURCE
        else f"warning: {warning.message}"
        for warning in warnings
    ]
    assert len(set(lines)) == len(lines)
    # The count and the JSON file have every warning, with its own text.
    assert _lines(out)["warnings"] == str(len(warnings))
    document = json.loads(output.read_text("utf-8"))
    assert [(w["code"], w["message"]) for w in document["warnings"]] == [
        (warning.code.value, warning.message) for warning in warnings
    ]


def test_an_incomplete_result_prints_what_exists_and_the_reason(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(project, _changed((MANUAL, CHART)))
    output = project.with_name("out.json")
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs, "--json", output)
    assert code == cli.EXIT_OK
    result = _expected(project, inputs)
    assert result.value.sizing is None
    printed = _lines(out)
    _assert_every_row_is_printed(gating_rows(result.value, missing=MISSING_ASCII), printed)
    assert printed["not calculated"] == (
        "pour time, flow, choke, areas, ingate velocities and filters (the pour time chart does "
        "not cover the mass, and a chart is never extrapolated; see the warnings)"
    )
    assert printed["ingate 1"] == (
        "moved 0 mm to the casting surface, level above the reference gate level 0 mm"
    )
    assert printed["pour time method"] == "from the pour time chart"
    assert "choke area" not in printed
    assert "choke by the gating ratio" not in printed
    assert err.splitlines() == [f"warning: {warning.message}" for warning in result.warnings]
    assert result.warnings
    document = json.loads(output.read_text("utf-8"))
    assert document["missing_sizing"] == "mass_outside_pour_time_chart"
    assert document["choke_element_by_gating_ratio"] is None
    assert document["ingates"][0]["area"] == {"value": None, "unit": "m2"}
    assert document["ingates"][0]["exceeds_limit"] is None


def test_the_inputs_of_the_steps_left_out_are_marked_as_not_used(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = _changed(
        (MANUAL, CHART),
        ('mold_class = "sand"\n', 'mold_class = "sand"\nflow_split = [1.0]\n'),
        (POINT, POINT + "area_m2 = 1e-5\n"),
    )
    output = project.with_name("out.json")
    code, out, err = _main(
        capsys, "gating", project, "--inputs", _write(project, text + FILTERS), "--json", output
    )
    assert code == cli.EXIT_OK, err
    assert _input_labels(_lines(out)) == {
        "input liquid density (not used)": "7000 kg/m3",
        "input loss coefficient mu (not used)": (
            "0.5, determined with the effective head from the real shape"
        ),
        "input gravity g (not used)": "10 m/s2",
        "input mold class (not used)": "sand mold",
        "input gating ratio (not used)": (
            "1 : 2 : 2 (sprue bottom : runner : ingates), unpressurized"
        ),
        "input ingate velocity limit (not used)": "0.5 m/s, verified",
        "input flow split (not used)": "1",
        "input number of filters (not used)": "1",
        "input filter area over the choke area (not used)": "4",
        "input solid density": "8000 kg/m3",
        "input pour time chart": "4 s at 10 kg, 6 s at 20 kg, for the gross poured mass",
        "input ingate 1": "point (0, 40, 0) mm, area 0.1 cm2 (not used)",
    }

    inputs = json.loads(output.read_text("utf-8"))["inputs"]
    unused = {
        "density_liquid",
        "loss_coefficient",
        "gravity",
        "mold_class",
        "gating_ratio",
        "velocity_limit",
        "flow_split",
        "filters",
    }
    assert {key for key in unused if inputs[key]["used"] is False} == unused
    assert inputs["filters"]["filter_to_choke_ratio"]["used"] is False
    assert inputs["density_solid"]["used"] is True
    assert inputs["riser_volumes"]["used"] is True
    assert inputs["pour_time"] == {
        "chart": {
            "mass": {"value": [10.0, 20.0], "unit": "kg"},
            "pour_time": {"value": [4.0, 6.0], "unit": "s"},
            "source_keys": ["FakeChart2000"],
            "used": True,
        },
        "mass_basis": "gross_poured",
    }
    assert inputs["ingates"] == [
        {
            "number": 1,
            "point": {"value": [0.0, 0.04, 0.0], "unit": "m", "used": True},
            "area": {"value": 1e-5, "unit": "m2", "used": False},
        }
    ]


def test_the_filter_capacity_is_marked_as_not_used(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(project, _changed((MANUAL, CHART)) + FILTERS + CAPACITY)
    output = project.with_name("out.json")
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs, "--json", output)
    assert code == cli.EXIT_OK, err
    assert _lines(out)["input filter capacity (not used)"] == "10000 kg/m2"
    filters = json.loads(output.read_text("utf-8"))["inputs"]["filters"]
    assert filters["capacity"]["used"] is False


def test_the_casting_mass_basis_is_printed_and_written(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = _changed((MANUAL, SQRT_MASS.replace("gross_poured", "casting")))
    output = project.with_name("out.json")
    code, out, err = _main(
        capsys, "gating", project, "--inputs", _write(project, text), "--json", output
    )
    assert code == cli.EXIT_OK, err
    shown = _lines(out)["input pour time coefficient s"]
    assert shown == "2 s/kg^0.5, for the casting mass"
    pour_time = json.loads(output.read_text("utf-8"))["inputs"]["pour_time"]
    assert pour_time["mass_basis"] == "casting"


def test_a_rounding_residue_of_an_ingate_point_reads_zero(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(project, _changed((POINT, "point_m = [-0.0, 0.04, 1e-17]\n")))
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert code == cli.EXIT_OK, err
    assert _lines(out)["input ingate 1"].startswith("point (0, 40, 0) mm")


def test_a_flow_split_that_was_not_given_is_not_shown_when_no_flow_is_calculated(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = _main(
        capsys, "gating", project, "--inputs", _write(project, _changed((MANUAL, CHART)))
    )
    assert code == cli.EXIT_OK
    assert "flow split" not in out
    assert _lines(out)["input ingate 1"] == "point (0, 40, 0) mm"


# ---------------------------------------------------------------------------
# Mold top and gate level
# ---------------------------------------------------------------------------


def test_without_a_mold_top_the_command_says_how_to_set_it(
    bare_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _main(capsys, "gating", bare_project, "--inputs", _write(bare_project))
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == (
        "error: the project has no mold top, which the levels are measured along: set it with "
        f"mrf set-mold {bare_project} --top AXIS\n"
    )


def test_the_mold_top_of_the_project_is_used(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _set_mold(capsys, project, "--top", "+x")
    code, out, _ = _main(capsys, "gating", project, "--inputs", _write(project))
    assert code == cli.EXIT_OK
    assert _lines(out)["casting height"] == "120 mm"
    assert _lines(out)["mold top"] == "+x"


def _with_mold_top(value: str) -> str:
    return _changed((GATE_LEVEL, f"{GATE_LEVEL}mold_top = {value}\n"))


def test_levels_for_another_mold_top_are_an_error_that_names_both(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(project, _with_mold_top("[0.0, 0.0, 1.0]"))
    _set_mold(capsys, project, "--top=-z")
    output = project.with_name("out.json")
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs, "--json", output)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == (
        f"error: {inputs}: mold_top: the levels were entered for the mold top +z, but the mold top "
        "of the project is -z, where the same numbers mean other heights in the casting: correct "
        "the levels and set mold_top = [0.0, 0.0, -1.0]\n"
    )
    assert not output.exists()


@pytest.mark.parametrize("value", ["[0.0, 0.0, 1.0]", "[6.1e-17, -0.0, 1.0]"])
def test_levels_for_the_mold_top_of_the_project_give_the_result_of_a_file_without_the_key(
    project: Path, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    without = _main(capsys, "gating", project, "--inputs", _write(project))
    assert without[0] == cli.EXIT_OK
    inputs = _write(project, _with_mold_top(value))
    assert _main(capsys, "gating", project, "--inputs", inputs) == without


@pytest.mark.parametrize(
    ("value", "named"),
    [
        ("[0.0, 0.0, 1.0]", "+z, but the mold top of the project is (0, 0.6, 0.8),"),
        (  # the same with the digits that are shown otherwise
            "[0.0, 0.60000008, 0.79999994]",
            "(0.0, 0.60000008, 0.79999994), but the mold top of the project is (0.0, 0.6, 0.8),",
        ),
    ],
)
def test_an_oblique_mold_top_of_the_project_is_compared(
    project: Path, capsys: pytest.CaptureFixture[str], value: str, named: str
) -> None:
    loaded = load_project(project)
    reference = loaded.project.casting_model
    assert reference is not None
    oblique = MoldOrientation(up=(0.0, 0.6, 0.8))
    model = reference.model_copy(update={"mold_orientation": oblique})
    save_project(loaded.project.model_copy(update={"casting_model": model}), project, loaded.files)
    inputs = _write(project, _with_mold_top(value))
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert f"for the mold top {named}" in err
    assert err.endswith("set mold_top = [0.0, 0.6, 0.8]\n")


def test_the_gate_level_of_the_file_wins_over_the_parting_plane(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _set_mold(capsys, project, "--parting-height", "20")
    code, out, _ = _main(capsys, "gating", project, "--inputs", _write(project))
    assert code == cli.EXIT_OK
    printed = _lines(out)
    assert printed["reference gate level"] == "0 mm"
    assert printed["reference gate level from"] == "the input file"


def test_the_parting_plane_gives_the_gate_level_the_file_leaves_out(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _set_mold(capsys, project, "--parting-height", "15")
    inputs = _write(project, _changed((GATE_LEVEL, "")))
    output = project.with_name("out.json")
    code, out, _ = _main(capsys, "gating", project, "--inputs", inputs, "--json", output)
    assert code == cli.EXIT_OK
    printed = _lines(out)
    assert printed["reference gate level"] == "15 mm"
    assert printed["reference gate level from"] == (
        "the parting plane of the project (the input file gives no gate_level_m)"
    )
    rows = gating_rows(_expected(project, inputs, 0.015).value, missing=MISSING_ASCII)
    _assert_every_row_is_printed(rows, printed)
    assert json.loads(output.read_text("utf-8"))["gate_level_source"] == "parting_plane"


def test_without_any_gate_level_the_error_names_both_ways(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(project, _changed((GATE_LEVEL, "")))
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == (
        f"error: no gate level: give gate_level_m in {inputs}, or set the parting plane of the "
        f"project with mrf set-mold {project} --parting-height MM\n"
    )


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------


def test_the_json_file_has_every_value_in_si_the_warnings_and_the_sources(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(project, _changed((POINT, POINT + "area_m2 = 1e-5\n")) + FILTERS)
    output = project.with_name("out.json")
    before = project.read_bytes()
    code, out, _ = _main(capsys, "gating", project, "--inputs", inputs, "--json", output)
    assert code == cli.EXIT_OK
    assert project.read_bytes() == before
    assert out.splitlines()[-1] == f"wrote {output}"

    result = _expected(project, inputs)
    rows = gating_rows(result.value, missing=MISSING_ASCII)
    document = json.loads(output.read_text("utf-8"))
    assert document["values"] == [
        {
            "group": row.group,
            "quantity": row.quantity,
            "number": row.number,
            "comparison_only": row.comparison,
            "value": row.cell.value_si,
            "unit": row.cell.si_unit,
        }
        for row in rows.rows
    ]
    values = {value["quantity"]: (value["value"], value["unit"]) for value in document["values"]}
    sizing = result.value.sizing
    assert sizing is not None
    assert values["choke_area_m2"] == (sizing.choke_area_m2, "m2")
    assert values["metal_level_m"] == (0.17, "m")
    assert sizing.velocities is not None
    (velocity,) = sizing.velocities.ingates
    (ingate,) = document["ingates"]
    assert ingate["velocity"] == {"value": velocity.velocity_m_per_s, "unit": "m/s"}
    assert ingate["flow"] == {"value": velocity.flow_m3_per_s, "unit": "m3/s"}
    assert ingate["area"] == {"value": 1e-5, "unit": "m2"}
    assert ingate["velocity_limit"] == {"value": 0.5, "unit": "m/s"}
    assert ingate["level_above_gate"] == {"value": 0.0, "unit": "m"}
    assert ingate["exceeds_limit"] is velocity.exceeds_limit
    assert document["source_keys"] == list(result.source_keys)
    assert [w["message"] for w in document["warnings"]] == [w.message for w in result.warnings]
    (entered,) = [w for w in document["warnings"] if w["quantity"] == ENTERED_INGATE_AREA_QUANTITY]
    assert entered["code"] == "out_of_range"
    assert entered["value"] == 1e-5
    # The range is open upward, which JSON has no number for.
    choke = sizing.choke_area_m2
    assert entered["valid_range"] == {"min": choke, "max": None, "unit": "m2"}
    assert document["validated_against_measured_pours"] is False
    assert document["stored_in_project"] is False
    assert document["mold_top"] == [0.0, 0.0, 1.0]
    assert document["gate_level_source"] == "input_file"


def test_two_versions_of_a_model_with_one_name_give_files_that_name_their_model(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pages: list[str]
) -> None:
    """The case of issue #2511: a ring of 40 mm and one of 36 mm, both named ``ring.stl``."""
    inputs = tmp_path / "inputs.toml"
    inputs.write_text(_changed((POINT, "point_m = [0.06, 0.0, 0.01]\n")), encoding="utf-8")
    hashes, versions = [], build_versions()
    for height_mm in (40.0, 36.0):
        folder = tmp_path / f"{height_mm:.0f}"
        folder.mkdir()
        model, project = folder / "ring.stl", folder / "ring.mrcast"
        ring = trimesh.creation.annulus(r_min=40.0, r_max=60.0, height=height_mm)
        ring.apply_translation((0.0, 0.0, height_mm / 2.0))
        ring.export(model)
        assert _main(capsys, "import", model, "-o", project, "--unit", "mm")[0] == cli.EXIT_OK
        _set_mold(capsys, project, "--top", "+z")
        output, page = folder / "out.json", folder / "out.html"
        argv: list[str | Path] = ["gating", project, "--inputs", inputs, "--json", output]
        argv += ["--html", page, "--pdf", folder / "out.pdf"]
        code, _, err = _main(capsys, *argv)
        assert code == cli.EXIT_OK, err

        digest = _sha256(model)
        hashes.append(digest)
        document = json.loads(output.read_text("utf-8"))
        assert document["project_name"] == "ring"
        assert document["casting_model"] == {
            "path": "input/ring.stl",
            "sha256": digest,
            "length_unit": "mm",
            "length_unit_assumed": False,
            "scale_to_meters": {"value": 0.001, "unit": "m"},
        }
        assert document["program"] == {
            "build_commit": versions[BUILD_COMMIT_KEY],
            "app_version": versions[APP_VERSION_KEY],
        }
        for text in (page.read_text("utf-8"), pages[-1]):
            assert "<code>input/ring.stl</code>" in text
            assert text.count(f"<code>{digest}</code>") == 1
            assert f"<code>{versions[BUILD_COMMIT_KEY]}</code>" in text
        # No date: the same input gives the same files.
        before = output.read_bytes(), page.read_bytes()
        assert _main(capsys, *argv, "--force")[0] == cli.EXIT_OK
        assert (output.read_bytes(), page.read_bytes()) == before
    assert hashes[0] != hashes[1]


def test_one_stl_file_imported_in_two_units_gives_files_that_name_the_unit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pages: list[str]
) -> None:
    """The case of issue #2615: the hash of the file is the same, the casting is not."""
    model, inputs = tmp_path / "block.stl", tmp_path / "inputs.toml"
    block = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [12.0, 8.0, 4.0]])
    block.export(model)
    text = _changed((POINT, "point_m = [0.0, 0.004, 0.0]\n"))
    inputs.write_text(text, encoding="utf-8")
    models: list[dict[str, object]] = []
    rows: list[str] = []
    printed: list[str] = []
    for unit in ("mm", "cm"):
        project = tmp_path / f"{unit}.mrcast"
        assert _main(capsys, "import", model, "-o", project, "--unit", unit)[0] == cli.EXIT_OK
        _set_mold(capsys, project, "--top", "+z")
        output, page = tmp_path / f"{unit}.json", tmp_path / f"{unit}.html"
        argv: list[str | Path] = ["gating", project, "--inputs", inputs, "--json", output]
        argv += ["--html", page, "--pdf", tmp_path / f"{unit}.pdf"]
        code, _, err = _main(capsys, *argv)
        assert code == cli.EXIT_OK, err
        models.append(json.loads(output.read_text("utf-8"))["casting_model"])
        for found, content in ((rows, page.read_text("utf-8")), (printed, pages[-1])):
            found += re.findall("<th[^>]*>Input length unit</th><td>(.*?)</td>", content)
    same = {"path": "input/block.stl", "sha256": _sha256(model)}
    assert models == [
        same
        | {
            "length_unit": unit,
            "length_unit_assumed": False,
            "scale_to_meters": {"value": scale, "unit": "m"},
        }
        for unit, scale in (("mm", 0.001), ("cm", 0.01))
    ]
    assert printed == [
        "mm (scale to meters 0.001 m per original unit)",
        "cm (scale to meters 0.01 m per original unit)",
    ]
    assert [re.sub("<.*?>", "", row) for row in rows] == printed


def test_a_unit_that_the_import_assumed_is_marked_in_every_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pages: list[str]
) -> None:
    """The case of issue #2753: an STL file has no unit, and ``mrf import`` ran without --unit."""
    model, inputs = tmp_path / "block.stl", tmp_path / "inputs.toml"
    trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [120.0, 80.0, 40.0]]).export(model)
    inputs.write_text(_changed((POINT, "point_m = [0.0, 0.04, 0.0]\n")), encoding="utf-8")
    project, output, page = (tmp_path / f"block.{end}" for end in ("mrcast", "json", "html"))
    argv: list[str | Path] = ["gating", project, "--inputs", inputs, "--json", output]
    argv += ["--html", page, "--pdf", tmp_path / "block.pdf"]
    models: list[dict[str, object]] = []
    texts: list[str] = []
    for unit in ([], ["--unit", "mm"]):
        assert _main(capsys, "import", model, "-o", project, *unit, "--force")[0] == cli.EXIT_OK
        _set_mold(capsys, project, "--top", "+z")
        code, _, err = _main(capsys, *argv, "--force")
        assert code == cli.EXIT_OK, err
        models.append(json.loads(output.read_text("utf-8"))["casting_model"])
        texts += [page.read_text("utf-8"), pages[-1]]
    assert [found.pop("length_unit_assumed") for found in models] == [True, False]
    assert models[0] == models[1]
    assert models[0]["length_unit"] == "mm"
    assert [text.count("<td>mm, assumed (scale to meters ") for text in texts] == [1, 1, 0, 0]
    assert [text.count("<td>mm (scale to meters ") for text in texts] == [0, 0, 1, 1]


def test_the_json_file_has_the_inputs_in_si_with_their_source_keys(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = _changed(
        ('mold_class = "sand"\n', 'mold_class = "sand"\nriser_volumes_m3 = [1e-4]\n'),
        ('"fill_profile"', '"fill_profile"\nvalid_range = { min = 0.25, max = 0.75 }'),
        ('["FakeRatio2000"]', "[]"),
        (MANUAL, SQRT_MASS),
    )
    output = project.with_name("out.json")
    inputs = _write(project, text + FILTERS + CAPACITY)
    code, _, err = _main(capsys, "gating", project, "--inputs", inputs, "--json", output)
    assert code == cli.EXIT_OK, err

    def sourced(value: float, unit: str, key: str) -> dict[str, object]:
        return {"value": value, "unit": unit, "source_keys": [key], "used": True}

    assert json.loads(output.read_text("utf-8"))["inputs"] == {
        "density_liquid": sourced(7000.0, "kg/m3", "FakeLiquid2000"),
        "loss_coefficient": {
            **sourced(0.5, "1", "FakeMu2000"),
            "valid_range": {"min": 0.25, "max": 0.75, "unit": "1"},
            "effective_head_method": "fill_profile",
        },
        "gravity": sourced(10.0, "m/s2", "FakeGravity2000"),
        "mold_class": {"value": "sand", "used": True},
        "gating_ratio": {
            "value": [1.0, 2.0, 2.0],
            "unit": "1",
            "system_type": "unpressurized",
            "source_keys": [],
            "used": True,
        },
        "velocity_limit": {**sourced(0.5, "m/s", "FakeLimit2000"), "verified": True},
        "flow_split": None,
        "filters": {
            "count": 1,
            "capacity": sourced(10000.0, "kg/m2", "FakeCapacity2000"),
            "filter_to_choke_ratio": sourced(4.0, "1", "FakeFilter2000"),
            "used": True,
        },
        "density_solid": sourced(8000.0, "kg/m3", "FakeSolid2000"),
        "riser_volumes": {"value": [1e-4], "unit": "m3", "used": True},
        "pour_time": {
            "coefficient": sourced(2.0, "s/kg^0.5", "FakeS2000"),
            "mass_basis": "gross_poured",
        },
        "ingates": [
            {
                "number": 1,
                "point": {"value": [0.0, 0.04, 0.0], "unit": "m", "used": True},
                "area": None,
            }
        ],
    }


def test_an_existing_json_file_is_replaced_only_with_force(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = project.with_name("out.json")
    output.write_text("old", encoding="utf-8")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project), "--json", output]
    code, out, err = _main(capsys, *argv)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == f"error: JSON file already exists: {output} (use --force)\n"
    assert output.read_text("utf-8") == "old"
    code, _, _ = _main(capsys, *argv, "--force")
    assert code == cli.EXIT_OK
    assert json.loads(output.read_text("utf-8"))["values"]


@pytest.mark.parametrize("name", ["project", "input"])
def test_the_json_file_never_replaces_a_file_the_command_reads(
    project: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    inputs = _write(project)
    target = project if name == "project" else inputs
    alias = project.with_name("alias.json")
    os.link(target, alias)  # another name of the same file
    before = target.read_bytes()
    for output in (target, alias):
        code, out, err = _main(
            capsys, "gating", project, "--inputs", inputs, "--json", output, "--force"
        )
        assert (code, out) == (cli.EXIT_ERROR, "")
        assert err == f"error: the JSON file must differ from the {name} file: {output}\n"
        assert target.read_bytes() == before


def test_a_json_file_in_a_missing_folder_is_an_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = project.with_name("missing")
    code, out, err = _main(
        capsys, "gating", project, "--inputs", _write(project), "--json", folder / "out.json"
    )
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == f"error: output folder not found: {folder}\n"


def test_a_failed_write_prints_no_result_and_keeps_the_old_file(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def full_disk(_fd: int) -> None:
        raise OSError(28, "No space left on device")

    output = project.with_name("out.json")
    output.write_text("old", encoding="utf-8")
    monkeypatch.setattr(os, "fsync", full_disk)
    code, out, err = _main(
        capsys, "gating", project, "--inputs", _write(project), "--json", output, "--force"
    )
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert "cannot write the JSON file: No space left on device" in err
    assert output.read_text("utf-8") == "old"


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------


def test_the_html_page_has_the_section_of_the_printed_result(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import mrfoundry.workflow as workflow

    results: list[tuple[GatingInputs, Result[GatingCalculation]]] = []

    def calculate(mesh: Any, up: Any, inputs: GatingInputs) -> Result[GatingCalculation]:
        results.append((inputs, calculate_gating(mesh, up, inputs)))
        return results[-1][1]

    monkeypatch.setattr(workflow, "calculate_gating", calculate)
    inputs = _write(project, _changed(('["FakeRatio2000"]', "[]")) + FILTERS)
    plain = _main(capsys, "gating", project, "--inputs", inputs)
    results.clear()
    output = project.with_name("out.html")
    before = project.read_bytes()
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs, "--html", output)
    assert code == cli.EXIT_OK, err
    assert (out, err) == (plain[1] + f"wrote {output}\n", plain[2])
    assert project.read_bytes() == before

    ((used, result),) = results  # calculated once
    page = output.read_text("utf-8")
    assert render_gating_section(used, result, mold_top_shown=True) in page
    assert result.warnings
    assert all(html.escape(warning.message) in page for warning in result.warnings)
    name = load_project(project).project.name
    assert f"<title>{name} - mrFOUNDRY gating calculation</title>" in page
    assert "<td>+z (the direction the levels were measured along" in page
    assert "<td>the input file</td>" in page
    assert "not validated against measured pours" in page
    assert "not stored in the project" in page


def test_a_placeholder_source_key_is_no_source_in_every_output(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #246: the page compares the keys of the inputs with those of the result.
    given = ("FakeSolid2000", "FakeRatio2000")
    texts = []
    for name, keys in (("none", "[]"), ("todo", '["TODO"]')):
        changes = _changed(*((f'["{key}"]', keys) for key in given))
        inputs = _write(project, changes + FILTERS)
        page, data = project.with_name(f"{name}.html"), project.with_name(f"{name}.json")
        code, out, err = _main(
            capsys, "gating", project, "--inputs", inputs, "--html", page, "--json", data
        )
        assert code == cli.EXIT_OK, err
        written = json.loads(data.read_text("utf-8"))
        assert written["inputs"]["density_solid"]["source_keys"] == []
        assert "TODO</code>" not in page.read_text("utf-8")
        texts.append((out.replace(name, ""), err))
    assert texts[0] == texts[1]


def test_the_html_page_says_that_the_gate_level_is_that_of_the_parting_plane(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _set_mold(capsys, project, "--parting-height", "20")
    output = project.with_name("out.html")
    inputs = _write(project, _changed((GATE_LEVEL, "")))
    code, _, err = _main(capsys, "gating", project, "--inputs", inputs, "--html", output)
    assert code == cli.EXIT_OK, err
    assert "<td>the parting plane of the project (the input" in output.read_text("utf-8")


def test_a_result_without_a_sizing_gives_a_page(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(project, _changed((MANUAL, CHART)))
    output = project.with_name("out.html")
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs, "--html", output)
    assert code == cli.EXIT_OK, err
    assert "not calculated" in _lines(out)
    result = _expected(project, inputs)
    assert result.value.sizing is None
    page = output.read_text("utf-8")
    used = read_gating_input_file(inputs).to_inputs()
    assert render_gating_section(used, result, mold_top_shown=True) in page
    assert page.endswith("</body></html>\n")


def test_a_hostile_project_name_is_escaped_in_the_html_page(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    name = "</title><script>alert('x')</script>&\u202e"
    loaded = load_project(project)
    save_project(loaded.project.model_copy(update={"name": name}), project, loaded.files)
    output = project.with_name("out.html")
    code, _, err = _main(capsys, "gating", project, "--inputs", _write(project), "--html", output)
    assert code == cli.EXIT_OK, err
    page = output.read_text("utf-8")
    assert "<script" not in page
    assert page.count(html.escape(name) + "\u202c") == 3  # title, heading and project table


def test_an_existing_html_file_is_replaced_only_with_force(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output, json_output = project.with_name("out.html"), project.with_name("out.json")
    output.write_text("old", encoding="utf-8")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project)]
    argv += ["--json", json_output, "--html", output]
    code, out, err = _main(capsys, *argv)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == f"error: HTML file already exists: {output} (use --force)\n"
    assert output.read_text("utf-8") == "old"
    assert not json_output.exists()
    code, out, _ = _main(capsys, *argv, "--force")
    assert code == cli.EXIT_OK
    assert out.splitlines()[-2:] == [f"wrote {json_output}", f"wrote {output}"]
    assert output.read_text("utf-8").startswith("<!DOCTYPE html>")
    assert json.loads(json_output.read_text("utf-8"))["values"]


@pytest.mark.parametrize("name", ["project", "input"])
def test_the_html_file_never_replaces_a_file_the_command_reads(
    project: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    inputs = _write(project)
    target = project if name == "project" else inputs
    alias = project.with_name("alias.html")
    os.link(target, alias)  # another name of the same file
    before = target.read_bytes()
    for output in (target, alias):
        code, out, err = _main(
            capsys, "gating", project, "--inputs", inputs, "--html", output, "--force"
        )
        assert (code, out) == (cli.EXIT_ERROR, "")
        assert err == f"error: the HTML file must differ from the {name} file: {output}\n"
        assert target.read_bytes() == before


@pytest.mark.parametrize("exists", [False, True])
def test_the_html_file_must_differ_from_the_json_file(
    project: Path, capsys: pytest.CaptureFixture[str], exists: bool
) -> None:
    output = project.with_name("out")
    if exists:
        output.write_text("old", encoding="utf-8")
    same = project.parent / ".." / project.parent.name / "out"
    argv: list[str | Path] = [
        "gating",
        project,
        "--inputs",
        _write(project),
        "--json",
        output,
        "--html",
        same,
    ]
    code, out, err = _main(capsys, *argv, "--force")
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == f"error: the HTML file must differ from the JSON file: {same}\n"
    assert output.exists() is exists
    assert not exists or output.read_text("utf-8") == "old"


def test_when_the_html_file_fails_the_json_file_stays_and_the_error_says_so(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, calls = os.fsync, []

    def full_disk(fd: int) -> None:
        calls.append(fd)
        if len(calls) == 2:
            raise OSError(28, "No space left on device")
        real(fd)

    output, json_output = project.with_name("out.html"), project.with_name("out.json")
    output.write_text("old", encoding="utf-8")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project), "--force"]
    files = sorted([*project.parent.iterdir(), json_output])
    monkeypatch.setattr(os, "fsync", full_disk)
    code, out, err = _main(capsys, *argv, "--html", output, "--json", json_output)
    assert (code, out) == (cli.EXIT_ERROR, "")
    (line,) = err.splitlines()
    assert "cannot write the HTML file: No space left on device" in line
    assert f"(the JSON file was written: {json_output})" in line
    assert output.read_text("utf-8") == "old"
    assert json.loads(json_output.read_text("utf-8"))["values"]
    assert sorted(project.parent.iterdir()) == files  # no temporary file


@pytest.fixture
def pages(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the PDF renderer, which needs Qt and fonts, by one that keeps the page it gets."""
    given: list[str] = []

    def render(page: str) -> bytes:
        given.append(page)
        return b"%PDF fake"

    renderer = SimpleNamespace(html_to_pdf_bytes=render)
    monkeypatch.setitem(sys.modules, "mrfoundry.app.report_pdf", renderer)
    return given


def test_the_pdf_file_is_made_from_the_print_variant_of_the_page(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    pages: list[str],
) -> None:
    inputs = _write(project, _changed() + FILTERS)
    plain = _main(capsys, "gating", project, "--inputs", inputs)
    output, html_output = project.with_name("out.pdf"), project.with_name("out.html")
    before = project.read_bytes()
    argv: list[str | Path] = ["gating", project, "--inputs", inputs]
    code, out, err = _main(capsys, *argv, "--pdf", output, "--html", html_output)
    assert code == cli.EXIT_OK, err
    assert (out, err) == (plain[1] + f"wrote {html_output}\nwrote {output}\n", plain[2])
    assert project.read_bytes() == before
    assert output.read_bytes() == b"%PDF fake"

    (page,) = pages
    result = _expected(project, inputs)
    render = partial(
        render_gating_page,
        read_gating_input_file(inputs).to_inputs(),
        result,
        project_name=load_project(project).project.name,
        model_path="input/block.stl",
        model_sha256=_sha256(project.with_name("block.stl")),
        model_length_unit="mm",
        model_scale_to_m=0.001,
        model_unit_assumed=False,
        mold_top="+z",
        gate_level_source="the input file",
        build_commit=build_versions()[BUILD_COMMIT_KEY],
        app_version=build_versions()[APP_VERSION_KEY],
    )
    assert page == render(for_print=True)
    assert html_output.read_text("utf-8") == render()
    assert "170 mm (0.17 m)" in page


@pytest.mark.usefixtures("pdf_fonts")
@pytest.mark.parametrize(
    "changes",
    [
        (),
        ((MANUAL, CHART),),
        (
            ("metal_level_m = 0.17", "metal_level_m = 0.03"),
            (POINT, "point_m = [0.0, 0.04, 0.035]\n"),
        ),
    ],
    ids=["sized", "no pour time", "every ingate left out"],
)
def test_the_pdf_file_has_pages_and_the_title_of_the_calculation(
    project: Path, capsys: pytest.CaptureFixture[str], changes: tuple[tuple[str, str], ...]
) -> None:
    from PySide6.QtPdf import QPdfDocument

    inputs = _write(project, _changed(*changes) + FILTERS)
    output = project.with_name("out")  # a PDF whatever the suffix is
    code, _, err = _main(capsys, "gating", project, "--inputs", inputs, "--pdf", output)
    assert code == cli.EXIT_OK, err
    assert output.read_bytes().startswith(b"%PDF")
    document = QPdfDocument()
    assert document.load(str(output)) == QPdfDocument.Error.None_
    assert document.pageCount() >= 2
    title = document.metaData(QPdfDocument.MetaDataField.Title)
    name = load_project(project).project.name
    assert title == f"{name} - mrFOUNDRY gating calculation"
    document.close()


def test_an_existing_pdf_file_is_replaced_only_with_force(
    project: Path, capsys: pytest.CaptureFixture[str], pages: list[str]
) -> None:
    output, json_output = project.with_name("out.pdf"), project.with_name("out.json")
    output.write_text("old", encoding="utf-8")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project)]
    argv += ["--json", json_output, "--pdf", output]
    code, out, err = _main(capsys, *argv)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == f"error: PDF file already exists: {output} (use --force)\n"
    assert output.read_text("utf-8") == "old"
    assert not json_output.exists()
    assert pages == []
    code, _, err = _main(capsys, *argv, "--force")
    assert code == cli.EXIT_OK, err
    assert output.read_bytes() == b"%PDF fake"


@pytest.mark.usefixtures("pages")
@pytest.mark.parametrize("name", ["project", "input"])
def test_the_pdf_file_never_replaces_a_file_the_command_reads(
    project: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    inputs = _write(project)
    target = project if name == "project" else inputs
    before = target.read_bytes()
    code, out, err = _main(
        capsys, "gating", project, "--inputs", inputs, "--pdf", target, "--force"
    )
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == f"error: the PDF file must differ from the {name} file: {target}\n"
    assert target.read_bytes() == before


@pytest.mark.usefixtures("pages")
@pytest.mark.parametrize("other", ["json", "html"])
def test_the_pdf_file_must_differ_from_the_other_outputs(
    project: Path, capsys: pytest.CaptureFixture[str], other: str
) -> None:
    output = project.with_name("out")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project), "--force"]
    code, out, err = _main(capsys, *argv, f"--{other}", output, "--pdf", output)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == f"error: the PDF file must differ from the {other.upper()} file: {output}\n"
    assert not output.exists()


@pytest.mark.usefixtures("pages")
@pytest.mark.parametrize("failing", [2, 3])
def test_when_a_later_file_fails_the_files_before_it_stay_and_the_error_names_them(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    failing: int,
) -> None:
    real, calls = os.fsync, []

    def full_disk(fd: int) -> None:
        calls.append(fd)
        if len(calls) == failing:
            raise OSError(28, "No space left on device")
        real(fd)

    outputs = [project.with_name(f"out.{kind}") for kind in ("json", "html", "pdf")]
    for output in outputs:
        output.write_text("old", encoding="utf-8")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project), "--force"]
    for output in reversed(outputs):  # the order of the options does not matter
        argv += [f"--{output.suffix[1:]}", output]
    files = sorted(project.parent.iterdir())
    monkeypatch.setattr(os, "fsync", full_disk)
    code, out, err = _main(capsys, *argv)
    assert (code, out) == (cli.EXIT_ERROR, "")
    (line,) = err.splitlines()
    kinds = ("JSON", "HTML", "PDF")
    assert f"cannot write the {kinds[failing - 1]} file: No space left on device" in line
    written = [f"the {kinds[i]} file was written: {outputs[i]}" for i in range(failing - 1)]
    assert f"({'; '.join(written)})" in line
    assert [output.read_bytes() == b"old" for output in outputs] == [
        index >= failing - 1 for index in range(3)
    ]
    assert sorted(project.parent.iterdir()) == files  # no temporary file


def test_without_fonts_no_file_is_written(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    qapp: object,
) -> None:
    from PySide6.QtGui import QFontDatabase

    monkeypatch.setattr(QFontDatabase, "families", staticmethod(lambda *_a, **_k: []))
    output, json_output = project.with_name("out.pdf"), project.with_name("out.json")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project)]
    code, out, err = _main(capsys, *argv, "--json", json_output, "--pdf", output)
    assert (code, out) == (cli.EXIT_ERROR, "")
    (line,) = err.splitlines()
    assert line.startswith("error: ")
    assert "needs fonts" in line
    assert not output.exists()
    assert not json_output.exists()


def test_the_error_without_fonts_is_one_line_and_not_an_unexpected_error(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, qapp: object
) -> None:
    from PySide6.QtGui import QFontDatabase

    monkeypatch.setattr(QFontDatabase, "families", staticmethod(lambda *_a, **_k: []))
    output = project.with_name("out.pdf")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project), "--pdf", output]
    message = "the PDF report needs fonts, and this Qt platform has none installed"
    assert _main(capsys, *argv) == (cli.EXIT_ERROR, "", f"error: {message}\n")


@pytest.mark.parametrize("module", ["QtGui", "mrfoundry.app.report_export"])
def test_a_pdf_without_the_qt_libraries_is_an_error_and_our_own_broken_import_is_not_hidden(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    module: str,
) -> None:
    real = __import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "mrfoundry.app.report_pdf":
            raise ImportError("libEGL.so.1: cannot open\nshared object file", name=module)
        return real(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", fake_import)
    output, json_output = project.with_name("out.pdf"), project.with_name("out.json")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project)]
    code, out, err = _main(capsys, *argv, "--json", json_output, "--pdf", output)
    assert (code, out) == (cli.EXIT_ERROR, "")
    ours = module.startswith("mrfoundry")
    assert ("unexpected" in err) is ours
    needed = "the PDF file needs the Qt libraries, and one could not be loaded: libEGL.so.1: "
    assert (f"error: {needed}cannot open shared object file\n" == err) is not ours
    assert not output.exists()
    assert not json_output.exists()


def test_the_usage_line_of_the_cli_module_has_every_option_of_the_help(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        cli.main(["gating", "--help"])
    option = re.compile(r"--[a-z]+")
    usage = capsys.readouterr().out.split("\n\n")[0]
    assert cli.__doc__ is not None
    (line,) = re.findall(r"^    mrf gating .*(?:\n {5,}.*)*", cli.__doc__, re.MULTILINE)
    assert option.findall(line) == option.findall(usage)
    assert "--pdf" in line


def test_when_the_json_file_fails_the_html_file_is_not_written(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def full_disk(_fd: int) -> None:
        raise OSError(28, "No space left on device")

    output, json_output = project.with_name("out.html"), project.with_name("out.json")
    argv: list[str | Path] = ["gating", project, "--inputs", _write(project)]
    monkeypatch.setattr(os, "fsync", full_disk)
    code, out, err = _main(capsys, *argv, "--json", json_output, "--html", output)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert "cannot write the JSON file: No space left on device" in err
    assert "was written" not in err
    assert not output.exists()
    assert not json_output.exists()


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("metal_level_m = 0.17", "metal_level_m = -1.0"), "the metal level, -1 m, must be"),
        (("value = 7000.0", "value = -7000.0"), "density_liquid_kg_per_m3.value = -7000.0"),
    ],
)
def test_an_error_of_the_calculation_names_the_input_file(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    change: tuple[str, str],
    message: str,
) -> None:
    inputs = _write(project, _changed(change))
    output = project.with_name("out.json")
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs, "--json", output)
    assert (code, out) == (cli.EXIT_ERROR, "")
    (line,) = err.splitlines()
    assert line.startswith(f"error: gating calculation with {inputs}: {message}")
    assert not output.exists()


TWO_INGATES = POINT + "\n[[ingates]]\npoint_m = [0.12, 0.04, 0.0]\n"
SUBNORMAL = (
    "must be a normal float, not subnormal (below the smallest normal float, so it has lost "
)


@pytest.mark.parametrize(
    ("change", "added", "message"),
    [
        pytest.param(
            (GATE_LEVEL, GATE_LEVEL + "riser_volumes_m3 = [1e-4, 0.0]\n"),
            "",
            "riser_volumes_m3[2] = 0.0 must be positive",
            id="riser_volume",
        ),
        pytest.param(
            (GATE_LEVEL, GATE_LEVEL + "flow_split = [1.0, 0.0]\n"),
            "\n[[ingates]]\npoint_m = [0.12, 0.04, 0.0]\n",
            "flow_split[2] = 0.0 must be positive",
            id="flow_split",
        ),
        pytest.param(
            (POINT, POINT + "area_m2 = 0.0\n"),
            "",
            "ingates[1].area_m2 = 0.0 must be positive",
            id="ingate_area",
        ),
        pytest.param(
            (POINT, POINT + "area_m2 = 1e-4\n\n[[ingates]]\n" + POINT + "area_m2 = -1.0\n"),
            "",
            "ingates[2].area_m2 = -1.0 must be positive",
            id="second_ingate_area",
        ),
        pytest.param(
            (POINT, TWO_INGATES.replace("0.12", "1e200")),
            "",
            "ingates[2].point_m = [1e+200, 0.04, 0.0] is too far from the surface mesh: its "
            "squared distance to the mesh is beyond the float range",
            id="ingate_point",
        ),
        pytest.param(
            ("value = 7000.0", "value = 0.0"),
            "",
            "density_liquid_kg_per_m3.value = 0.0 must be positive",
            id="liquid_density",
        ),
        pytest.param(
            ("value = 8000.0", "value = 0.0"),
            "",
            "density_solid_kg_per_m3.value = 0.0 must be positive",
            id="solid_density",
        ),
        pytest.param(
            ("value = 0.5\nsource", "value = 1.5\nsource"),
            "",
            "loss_coefficient.value = 1.5 is outside (0, 1]: the flow cannot be faster than the "
            "free fall from the effective head",
            id="loss_coefficient",
        ),
        pytest.param(
            ("value = 10.0", "value = 0.0"),
            "",
            "gravity_m_per_s2.value = 0.0 must be positive",
            id="gravity",
        ),
        pytest.param(
            ("pour_time_s = 4.0", "pour_time_s = 0.0"),
            "",
            "pour_time.manual.pour_time_s = 0.0 must be positive",
            id="manual_pour_time",
        ),
        pytest.param(
            (MANUAL, SQRT_MASS.replace("2.0,", "0.0,")),
            "",
            "pour_time.sqrt_mass.coefficient_s_per_sqrt_kg.value = 0.0 must be positive",
            id="pour_time_coefficient",
        ),
        pytest.param(
            (MANUAL, CHART.replace("[4.0,", "[0.0,")),
            "",
            "pour_time.chart.pour_time_s must have positive times, got 0.0 s",
            id="chart",
        ),
        pytest.param(
            (MANUAL, CHART.replace("[4.0,", "[1e-310,")),
            "",
            f"the smallest entry of pour_time.chart.pour_time_s = 1e-310 {SUBNORMAL}precision)",
            id="subnormal_chart",
        ),
        pytest.param(
            ("[1, 2, 2]", "[0, 2, 2]"),
            "",
            "gating_ratio.ratio[1] = 0.0 must be positive",
            id="ratio_sprue_bottom",
        ),
        pytest.param(
            ("[1, 2, 2]", "[1, 0, 2]"),
            "",
            "gating_ratio.ratio[2] = 0.0 must be positive",
            id="ratio_runner",
        ),
        pytest.param(
            ("[1, 2, 2]", "[1, 2, 0]"),
            "",
            "gating_ratio.ratio[3] = 0.0 must be positive",
            id="ratio_ingate",
        ),
        pytest.param(
            ("value = 0.5, source", "value = 0.0, source"),
            "",
            "velocity_limit.velocity_limit_m_per_s.value = 0.0 must be positive",
            id="velocity_limit",
        ),
        pytest.param(
            ('["FakeLimit2000"]', "[]"),
            "",
            "a verified velocity limit needs source keys: pass the keys of its source, or "
            "velocity_limit.verified = false",
            id="verified_without_source",
        ),
        pytest.param(
            (GATE_LEVEL, GATE_LEVEL),
            FILTERS.replace("count = 1", "count = 0"),
            "filters.count = 0 must be at least 1",
            id="filter_count",
        ),
        pytest.param(
            (GATE_LEVEL, GATE_LEVEL),
            FILTERS.replace("4.0", "0.0"),
            "filters.filter_to_choke_ratio.value = 0.0 must be positive",
            id="filter_ratio",
        ),
        pytest.param(
            (GATE_LEVEL, GATE_LEVEL),
            FILTERS + CAPACITY.replace("10000.0", "0.0"),
            "filters.capacity_kg_per_m2.value = 0.0 must be positive",
            id="filter_capacity",
        ),
        # The same name in the calculation and in the file, or no single key: nothing changes.
        pytest.param(
            ("gating_mass_kg = 1.0", "gating_mass_kg = -1.0"),
            "",
            "gating_mass_kg = -1.0 must not be negative",
            id="gating_mass",
        ),
        pytest.param(
            (GATE_LEVEL, GATE_LEVEL + "flow_split = [0.5, 0.5]\n"),
            "",
            "flow_split has 2 fractions for 1 ingates",
            id="flow_split_length",
        ),
        pytest.param(
            ("[1, 2, 2]", "[1, 2, 0.5]"),
            "",
            "the gating ratio 1:2:0.5 chokes at the ingates, but an unpressurized system "
            "chokes at the sprue bottom",
            id="ratio_and_system_type",
        ),
    ],
)
def test_an_error_of_the_calculation_names_the_key_of_the_file(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    change: tuple[str, str],
    added: str,
    message: str,
) -> None:
    inputs = _write(project, _changed(change) + added)
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == f"error: gating calculation with {inputs}: {message}\n"


@pytest.mark.parametrize(
    ("change", "start"),
    [
        pytest.param(
            (MANUAL, SQRT_MASS.replace("2.0,", "1e308,")),
            "the calculated pour time = inf",
            id="pour_time",
        ),
        pytest.param(
            (GATE_LEVEL, GATE_LEVEL + "riser_volumes_m3 = [1e-4, 1e305]\n"),
            "the calculated mass of riser_volumes_m3[2] = inf",
            id="riser_mass",
        ),
    ],
)
def test_an_error_about_a_calculated_value_does_not_name_it_as_an_input(
    project: Path, capsys: pytest.CaptureFixture[str], change: tuple[str, str], start: str
) -> None:
    inputs = _write(project, _changed(change))
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == (
        f"error: gating calculation with {inputs}: {start} is outside the normal floating-point "
        "range: the inputs are too large or too small to compute it\n"
    )


def test_a_calculated_ingate_area_is_not_named_as_an_entered_one() -> None:
    message = "ingate_areas_m2[0] = 0.0 is outside the normal floating-point range: too small"
    assert cli_gating._with_file_keys(message) == message.replace(
        "ingate_areas_m2[0]", "the calculated area of ingate 1"
    )


def test_an_error_of_the_input_file_names_the_file_and_the_key(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = _write(project, _changed(("metal_level_m = 0.17\n", "")))
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err == f"error: {inputs}: metal_level_m: missing\n"


def test_missing_files_are_errors(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gone, inputs = project.with_name("gone"), _write(project)
    code, out, err = _main(capsys, "gating", gone, "--inputs", inputs)
    assert (code, out, err) == (cli.EXIT_ERROR, "", f"error: project file not found: {gone}\n")
    code, out, err = _main(capsys, "gating", project, "--inputs", gone)
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert err.startswith(f"error: {gone}: cannot read file")
    with pytest.raises(SystemExit) as caught:
        cli.main(["gating", str(project)])
    assert caught.value.code == cli.EXIT_USAGE


# ---------------------------------------------------------------------------
# Texts, help and documentation
# ---------------------------------------------------------------------------


def test_every_word_of_a_result_has_a_text() -> None:
    assert set(cli_gating._LABELS) == set(GatingQuantity)
    assert len(set(cli_gating._LABELS.values())) == len(cli_gating._LABELS)
    assert set(cli_gating._POUR_TIME_METHODS) == set(PourTimeMethod)
    assert set(cli_gating._MISSING_SIZING) == set(MissingSizing)


def test_the_help_loads_no_model_libraries() -> None:
    code = (
        "import contextlib, io, sys\n"
        "from mrfoundry.app import cli\n"
        "with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(SystemExit):\n"
        "    cli.main(['gating', '--help'])\n"
        "print([name for name in ('trimesh', 'scipy', 'PySide6') if name in sys.modules])\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == "[]"


def _section() -> str:
    text = CLI_DOC.read_text(encoding="utf-8").split("### `mrf gating`")[1]
    return text.split("\n### ")[0]


def test_docs_show_the_help_of_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "80")
    out: Any = io.StringIO()
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", out)
        with pytest.raises(SystemExit):
            cli._parser().parse_args(["gating", "--help"])
    assert f"$ mrf gating --help\n{out.getvalue()}```" in _section()


def test_docs_say_that_the_pdf_is_a_draft_and_what_a_failed_file_leaves() -> None:
    section = " ".join(_section().split())
    assert "writes the content of that page as a **draft PDF**" in section
    assert "The files are written in the order JSON, HTML, PDF." in section
    assert "the files written before it are complete and stay" in section


def test_docs_name_the_mold_top_of_the_levels(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    section = " ".join(_section().split())
    assert "`mold_top = [0.0, 0.0, 1.0]` is +Z" in section
    assert "stops with an `error:` line that names both directions (exit code 1)" in section
    inputs = _write(project, _with_mold_top("[0.0, 0.0, 1.0]"))
    assert _main(capsys, "gating", project, "--inputs", inputs)[0] == cli.EXIT_OK


@pytest.mark.usefixtures("pdf_fonts")
def test_the_docs_example_prints_what_the_command_prints(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _section()
    assert "**Every value in this example is fictitious**" in section
    assert "mrf set-mold block.mrcast --top +z --parting-height 20" in section
    _set_mold(capsys, project, "--parting-height", "20")
    (toml,) = [block.split("```")[0] for block in section.split("```toml\n")[1:]]
    monkeypatch.chdir(project.parent)
    Path("gating.toml").write_text(toml, encoding="utf-8")
    (example,) = [
        block.split("```")[0]
        for block in section.split("```text\n$ ")[1:]
        if not block.startswith("mrf gating --help")
    ]
    command, shown = example.split("\n", 1)
    code, out, err = _main(capsys, *shlex.split(command)[1:])
    assert code == cli.EXIT_OK
    assert shown == out + err


def test_entered_areas_larger_than_the_casting_are_in_every_output(
    project: Path, capsys: pytest.CaptureFixture[str], pages: list[str]
) -> None:
    # 5 cm2 entered as 5 m2; the block has 2 (12 * 8 + 12 * 4 + 8 * 4) = 352 cm2.
    inputs = _write(project, _changed((POINT, POINT + "area_m2 = 5.0\n")))
    output, page = project.with_name("out.json"), project.with_name("out.html")
    argv: list[str | Path] = ["gating", project, "--inputs", inputs, "--json", output]
    code, out, err = _main(capsys, *argv, "--html", page, "--pdf", project.with_name("out.pdf"))
    assert code == cli.EXIT_OK, err
    assert _lines(out)["warnings"] == "1"
    assert "area 50000 cm2" in _lines(out)["ingate 1"]
    (line,) = [line for line in err.splitlines() if line.startswith("warning: ")]
    message = line.removeprefix("warning: ")
    assert "5 m2 (50000 cm2)" in message
    assert "0.0352 m2 (352 cm2)" in message
    (warning,) = json.loads(output.read_text("utf-8"))["warnings"]
    assert warning["message"] == message
    assert warning["quantity"] == ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY
    assert (warning["code"], warning["value"]) == ("out_of_range", 5.0)
    assert warning["valid_range"] == {"min": 0.0, "max": pytest.approx(0.0352), "unit": "m2"}
    (printed,) = pages  # the PDF is made from it
    for text in (page.read_text("utf-8"), printed):
        assert html.escape(message) in text


@pytest.mark.parametrize("pour_time", [SQRT_MASS, CHART.replace("[10.0, 20.0]", "[1.0, 20.0]")])
def test_the_values_without_a_source_share_one_line_with_their_fields(
    project: Path, capsys: pytest.CaptureFixture[str], pour_time: str
) -> None:
    # Issue #3044: seven of ten lines said this before, in the names of the code.
    given = _changed((MANUAL, pour_time)) + FILTERS + CAPACITY
    text = re.sub(r"source_keys = \[.*?\]", "source_keys = []", given)
    text = text.replace("verified = true", "verified = false")
    inputs, data = _write(project, text), project.with_name("out.json")
    code, out, err = _main(capsys, "gating", project, "--inputs", inputs, "--json", data)
    assert code == cli.EXIT_OK, err
    (line,) = [line for line in err.splitlines() if "without a source" in line]
    listed = dict(re.findall(r"(?:: |, )([^,:()]+) \(([\w.]+)\)", line))
    assert f"these {len(listed)} values were given without a source" in line
    assert len(listed) == 9
    printed = _lines(out)
    assert printed["warnings"] == str(len(err.splitlines()))
    for name, field in listed.items():
        assert f"input {name}" in printed
        # The field is where the file has the source keys.
        value: object = tomllib.loads(text)
        for key in field.split("."):
            assert isinstance(value, dict)
            value = value[key]
        assert isinstance(value, dict)
        assert value["source_keys"] == []
    # The JSON file keeps one warning for each value.
    written = json.loads(data.read_text("utf-8"))["warnings"]
    assert len([w for w in written if w["code"] == "missing_source"]) == 9
