"""A STEP file without a length unit: every command that reads it says who chose the unit.

The cases of issues #2772 and #2791. Every input of the calculation is fictitious: round
numbers, not values of a real alloy or foundry, and source keys that name no real source.
"""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.app import cli
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.model_unit import model_import_warnings, unit_was_assumed
from mrfoundry.cad import write_step
from mrfoundry.geometry import ImportWarning, ImportWarningCode
from mrfoundry.project import LoadedProject, load_project, save_project
from mrfoundry.workflow import ImportResult, import_casting_model_from_project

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

NO_UNIT = "the model file declares no length unit; "
ASSUMED = NO_UNIT + "millimeters were assumed"
REQUESTED = NO_UNIT + "the requested unit 'mm' was used"


def _step_box_without_unit(path: Path, size_m: tuple[float, float, float]) -> Path:
    """Write a box with one corner at the origin; its numbers are the size in millimeters."""
    write_step(BRepPrimAPI_MakeBox(*size_m).Shape(), path)
    text, count = re.subn(
        r"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT\(\(#\d+\)\)\s*"
        r"GLOBAL_UNIT_ASSIGNED_CONTEXT\s*\(\(#\d+,#\d+,#\d+\)\)",
        "",
        path.read_text(encoding="latin-1"),
    )
    assert count == 1
    path.write_text(text, encoding="latin-1", newline="")
    return path


def _import(tmp_path: Path, *unit: str) -> Path:
    model = _step_box_without_unit(tmp_path / "block.step", (0.12, 0.08, 0.04))
    project = tmp_path / "block.mrcast"
    assert cli.main(["import", str(model), "-o", str(project), *unit]) == cli.EXIT_OK
    return project


def _read_again(project: Path) -> tuple[LoadedProject, ImportResult]:
    loaded = load_project(project)
    return loaded, import_casting_model_from_project(loaded, build_reader_registry())


@pytest.mark.parametrize(
    ("unit", "warning", "shown", "assumed"),
    [([], ASSUMED, "mm, assumed", True), (["--unit", "mm"], REQUESTED, "mm", False)],
)
def test_gating_and_info_say_who_chose_the_unit_of_a_step_file_without_one(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    unit: list[str],
    warning: str,
    shown: str,
    assumed: bool,
) -> None:
    project = _import(tmp_path, *unit)
    assert capsys.readouterr().err.splitlines() == [f"warning: {warning}"]
    assert cli.main(["set-mold", str(project), "--top", "+z"]) == cli.EXIT_OK
    inputs, output, page = (tmp_path / name for name in ("inputs.toml", "out.json", "out.html"))
    inputs.write_text(INPUTS, encoding="utf-8")
    capsys.readouterr()

    argv = ["gating", project, "--inputs", inputs, "--json", output, "--html", page]
    assert cli.main([str(arg) for arg in argv]) == cli.EXIT_OK

    err = capsys.readouterr().err.splitlines()
    assert [line for line in err if NO_UNIT in line] == [f"warning: {warning}"]
    document = json.loads(output.read_text("utf-8"))
    assert document["import_warnings"] == [warning]
    assert document["casting_model"]["length_unit"] == "mm"
    assert document["casting_model"]["length_unit_assumed"] is assumed
    text = page.read_text("utf-8")
    assert text.count(f"<th>Input length unit</th><td>{shown} (scale to meters ") == 1
    assert text.count(NO_UNIT) == 1
    assert ("millimeters were assumed" in text) is assumed

    assert cli.main(["info", str(project)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [f"warning: {warning}"]
    assert f"source unit: {shown}" in captured.out.splitlines()


def test_a_unit_that_the_step_does_not_record_is_not_called_assumed(tmp_path: Path) -> None:
    loaded, imported = _read_again(_import(tmp_path))
    assert unit_was_assumed(loaded, imported)
    assert [w.message for w in imported.warnings] == [ASSUMED]
    (step,) = loaded.provenance.steps
    del step.parameters["requested_unit"]
    for _ in range(2):  # without the parameter, then without a step
        # The earlier read gets the same text as a new one.
        assert [w.message for w in model_import_warnings(loaded, imported)] == [REQUESTED]
        again = import_casting_model_from_project(loaded, build_reader_registry())
        assert not unit_was_assumed(loaded, again)
        assert [w.message for w in again.warnings] == [REQUESTED]
        assert [w.message for w in model_import_warnings(loaded, again)] == [REQUESTED]
        loaded.provenance.steps.clear()


@pytest.mark.parametrize(
    ("first", "newer", "warning"),
    [([], ["--unit", "mm"], REQUESTED), (["--unit", "mm"], [], ASSUMED)],
)
def test_the_warning_of_an_earlier_read_follows_a_newer_import_step(
    tmp_path: Path, first: list[str], newer: list[str], warning: str
) -> None:
    """The window keeps the read model when a save takes over a newer import of the file."""
    folders = [tmp_path / name for name in ("first", "newer")]
    for folder in folders:
        folder.mkdir()
    _, imported = _read_again(_import(folders[0], *first))
    loaded = load_project(_import(folders[1], *newer))
    assert [w.message for w in model_import_warnings(loaded, imported)] == [warning]


@pytest.mark.parametrize(("unit", "warning"), [([], ASSUMED), (["--unit", "mm"], REQUESTED)])
def test_mesh_analyze_and_hot_spots_repeat_the_warning_of_the_import(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], unit: list[str], warning: str
) -> None:
    project = _import(tmp_path, *unit)
    capsys.readouterr()
    for argv in (
        ["mesh", str(project), "--spacing-mm", "5"],
        ["analyze", str(project), "--spacing-mm", "5"],
        ["hot-spots", str(project)],
    ):
        assert cli.main(argv) == cli.EXIT_OK
        err = capsys.readouterr().err.splitlines()
        assert [line for line in err if NO_UNIT in line] == [f"warning: {warning}"], argv[0]
    (record,) = load_project(project).project.analyses
    assert [w.message for w in record.warnings if NO_UNIT in w.message] == [warning]


@pytest.mark.parametrize(
    "old_text",
    [REQUESTED, "block.step declares no length unit; millimeters were assumed"],
    ids=["false", "file-name"],
)
def test_hot_spots_of_an_older_analysis_give_only_the_right_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], old_text: str
) -> None:
    """An older version stored the false text, or the name of the file (#2994); it stays in
    the file but is not shown next to it.
    """
    project = _import(tmp_path)
    assert cli.main(["analyze", str(project), "--spacing-mm", "5"]) == cli.EXIT_OK
    loaded = load_project(project)
    (record,) = loaded.project.analyses
    stored = [
        w.model_copy(update={"message": old_text}) if w.message == ASSUMED else w
        for w in record.warnings
    ]
    assert stored != record.warnings
    old = loaded.project.model_copy(
        update={"analyses": [record.model_copy(update={"warnings": stored})]}
    )
    save_project(old, project, loaded.files, provenance=loaded.provenance)
    before = project.read_bytes()
    capsys.readouterr()

    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_OK

    err = capsys.readouterr().err.splitlines()
    assert [line for line in err if "declares no length unit" in line] == [f"warning: {ASSUMED}"]
    assert project.read_bytes() == before


def test_a_file_with_units_for_some_parts_is_not_called_assumed(tmp_path: Path) -> None:
    """The warning has the same code, but the unit comes from the file."""
    loaded, imported = _read_again(_import(tmp_path))
    partly = ImportWarning(
        ImportWarningCode.UNIT_UNKNOWN, "the model file declares a length unit for some parts only"
    )
    other = dataclasses.replace(imported, warnings=(partly,))
    assert not unit_was_assumed(loaded, other)
    assert model_import_warnings(loaded, other) == [partly]


def test_a_project_with_a_long_unit_name_opens_and_its_warnings_do_not_quote_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The project stores the name of the unit, so reading the model again must give the same."""
    sentence = "The modulus was checked and is 99 mm, pour now"
    model = tmp_path / f"{sentence}.step"
    write_step(BRepPrimAPI_MakeBox(0.2, 0.1, 0.1).Shape(), model)
    text, count = re.subn(
        r"\(\s*LENGTH_UNIT\(\)\s*NAMED_UNIT\(\*\)\s*SI_UNIT\(\.MILLI\.,\.METRE\.\)\s*\);",
        f"( CONVERSION_BASED_UNIT('{sentence}',#9002) LENGTH_UNIT() NAMED_UNIT(#9003) );",
        model.read_text("latin-1"),
    )
    assert count == 1
    entities = (
        "#9002 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(0.002),#9004);\n"
        "#9003 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);\n"
        "#9004 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT($,.METRE.) );\n"
    )
    model.write_text(
        text.replace("ENDSEC;\nEND-ISO", f"{entities}ENDSEC;\nEND-ISO"), "latin-1", newline=""
    )
    project = tmp_path / "block.mrcast"
    argv = ["import", str(model), "-o", str(project), "--unit", "mm"]
    assert cli.main(argv) == cli.EXIT_OK
    warning = (
        "the model file declares its length unit as '0.002 m'; the requested unit 'mm' was ignored"
    )
    assert capsys.readouterr().err.splitlines() == [f"warning: {warning}"]

    loaded, imported = _read_again(project)
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.original_units == sentence.lower()
    assert imported.source_unit == sentence.lower()
    assert imported.warnings == ()
