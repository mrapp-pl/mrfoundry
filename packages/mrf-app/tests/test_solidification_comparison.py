"""The rows that compare two results files of the solidification simulation.

The runs use FICTITIOUS materials. The expected times are read from the files with h5py, not
through the code under test.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import gc
import importlib
import inspect
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pytest

from mrfoundry.app import solidification_comparison
from mrfoundry.app.solidification_comparison import (
    Cell,
    Comparison,
    InputKind,
    InputRow,
    NoteKind,
    ResultKind,
    ResultRow,
    RunRecord,
    Word,
    compare_runs,
    load_run_record,
)
from mrfoundry.mesh import MaterialCategory
from mrfoundry.solid import SolidificationResult

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_comparison_helpers")

_UNKNOWN = Cell(Word.UNKNOWN)
_CONTACT = "fictitious_alloy / fictitious_sand"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    made: dict[str, Path] = helpers.make_files(tmp_path_factory.mktemp("comparison"))
    return made


@pytest.fixture(scope="module")
def records(files: dict[str, Path]) -> dict[str, RunRecord]:
    return {name: load_run_record(path) for name, path in files.items()}


def _document(path: Path, name: str) -> Any:
    with h5py.File(path, "r") as file:
        return json.loads(file[name][()])


def _row(comparison: Comparison, kind: ResultKind, name: str = "") -> ResultRow:
    [row] = [row for row in comparison.results if (row.kind, row.name) == (kind, name)]
    return row


def _notes(comparison: Comparison) -> dict[NoteKind, tuple[int, ...]]:
    return {note.kind: note.runs for note in comparison.notes}


def _seconds(cell: Cell) -> float:
    assert cell.word is Word.TIME
    assert cell.time is not None
    return cell.time.value_s


def _changed(record: RunRecord, change: Callable[[dict[str, Any]], object]) -> RunRecord:
    """``record`` with another provenance, and so of another calculation."""
    provenance = copy.deepcopy(dict(record.provenance))
    change(provenance)
    return dataclasses.replace(record, provenance=provenance, times_sha256="other")


# -- results -------------------------------------------------------------------------------


@pytest.mark.parametrize("second", ["no riser, hotter", "coarse", "other casting"])
def test_the_times_are_those_of_the_files(
    files: dict[str, Path], records: dict[str, RunRecord], second: str
) -> None:
    comparison = compare_runs(records["base"], records[second])
    ends, largest, bodies = [], [], []
    for name in ("base", second):
        with h5py.File(files[name], "r") as file:
            ends.append(float(file["output_time_s"][-1]))
            largest.append(float(np.nanmax(file["solidification_time_s"][()])))
        workflow = _document(files[name], "workflow_provenance_json")
        bodies.append(
            {body["name"]: body["last_solidification_time_s"] for body in workflow["bodies"]}
        )

    for kind, name, times in (
        (ResultKind.ALL_METAL, "", largest),
        (ResultKind.END, "", ends),
        (ResultKind.BODY, "casting", [found["casting"] for found in bodies]),
    ):
        row = _row(comparison, kind, name)
        assert [_seconds(row.first), _seconds(row.second)] == times
        difference_s = times[1] - times[0]
        assert float(row.difference.text) == pytest.approx(difference_s, rel=1e-3)
        assert float(row.percent.text) == pytest.approx(100.0 * difference_s / times[0], rel=1e-2)
        assert row.difference.text[0] == ("+" if difference_s > 0.0 else "-")


def test_a_body_of_one_file_only_is_listed_as_such(records: dict[str, RunRecord]) -> None:
    for names in (("base", "no riser, hotter"), ("no riser, hotter", "base")):
        row = _row(compare_runs(records[names[0]], records[names[1]]), ResultKind.BODY, "top")
        cells = dict(zip(names, (row.first, row.second), strict=True))
        assert cells["base"].word is Word.TIME
        assert cells["no riser, hotter"].word is Word.ABSENT
        assert row.category is MaterialCategory.RISER
        assert (row.difference.word, row.percent.word) == (Word.NOTHING, Word.NOTHING)


def test_metal_that_was_not_solid_has_no_difference(
    files: dict[str, Path], records: dict[str, RunRecord]
) -> None:
    comparison = compare_runs(records["base"], records["unfinished"])
    with h5py.File(files["unfinished"], "r") as file:
        metal = ~np.isnan(file["solid_fraction"][0])
        open_cells = np.count_nonzero(metal & np.isnan(file["solidification_time_s"][()]))
        volume_cm3 = open_cells * float(np.prod(file["spacing_m"][()])) * 1e6

    for kind in (ResultKind.ALL_METAL, ResultKind.UNFINISHED):
        row = _row(comparison, kind)
        assert row.second.word is Word.NOT_SOLID
        assert float(row.second.text) == pytest.approx(volume_cm3, rel=1e-3)
        share = 100.0 * open_cells / np.count_nonzero(metal)
        assert float(row.second.more) == pytest.approx(share, rel=1e-2)
    assert _row(comparison, ResultKind.ALL_METAL).difference == _UNKNOWN
    assert _row(comparison, ResultKind.BODY, "top").second.word is Word.NOT_SOLID
    assert _row(comparison, ResultKind.UNFINISHED).first.word is Word.ALL_SOLID
    [note] = comparison.notes
    assert (note.kind, note.runs) == (NoteKind.UNFINISHED, (1,))
    assert note.time is not None
    assert note.time.seconds == "2"


def test_two_times_that_differ_do_not_read_the_same(records: dict[str, RunRecord]) -> None:
    base = records["base"]
    first = dataclasses.replace(base, end_time_s=100.02)
    row = _row(
        compare_runs(first, dataclasses.replace(base, end_time_s=100.04), ","), ResultKind.END
    )
    assert (row.first.text, row.second.text) == ("100,02", "100,04")
    assert row.difference.text == "+0,02"
    # Rounding is no difference.
    row = _row(
        compare_runs(first, dataclasses.replace(base, end_time_s=100.02 * (1.0 + 1e-15))),
        ResultKind.END,
    )
    assert (row.first.text, row.second.text) == ("100", "100")
    assert (row.difference.text, row.percent.text) == ("0", "0")


def test_long_times_agree_with_their_difference(records: dict[str, RunRecord]) -> None:
    first, second = (
        dataclasses.replace(records["base"], end_time_s=time_s) for time_s in (12344.0, 12346.0)
    )
    row = _row(compare_runs(first, second), ResultKind.END)
    assert (row.first.text, row.second.text, row.difference.text) == ("12344", "12346", "+2")
    row = _row(compare_runs(first, first), ResultKind.END)
    assert row.first.text == "12344"


def test_a_time_of_zero_has_no_percentage(records: dict[str, RunRecord]) -> None:
    zero = dataclasses.replace(records["base"], end_time_s=0.0)
    row = _row(compare_runs(zero, records["base"]), ResultKind.END)
    assert row.difference.word is Word.TEXT
    assert row.percent.word is Word.NOTHING


# -- inputs --------------------------------------------------------------------------------


def test_one_riser_and_one_temperature_are_exactly_the_differences(
    records: dict[str, RunRecord],
) -> None:
    comparison = compare_runs(records["base"], records["no riser, hotter"])
    riser = Cell(
        Word.BODY, "fictitious_alloy", "3.375", category=MaterialCategory.RISER
    )  # 15 x 15 x 15 mm
    assert comparison.inputs == (
        InputRow(InputKind.BODY, riser, Cell(Word.ABSENT), "top"),
        InputRow(
            InputKind.POUR_TEMPERATURE, Cell(Word.TEXT, "726.85 °C"), Cell(Word.TEXT, "776.85 °C")
        ),
    )
    assert comparison.notes == ()


def test_a_file_compared_with_itself_has_no_difference(files: dict[str, Path]) -> None:
    for name, path in files.items():
        comparison = compare_runs(load_run_record(path), load_run_record(path))
        assert comparison.inputs == (), name
        assert NoteKind.CASTING_DIFFERS not in _notes(comparison)
        # A file without the hash of the casting says so, also beside itself.
        assert (NoteKind.CASTING_UNKNOWN in _notes(comparison)) is (
            name in {"version 2", "no record"}
        )
        assert NoteKind.UNEXPLAINED not in _notes(comparison)
        differences = {row.difference.text for row in comparison.results}
        assert differences <= {"", "0"}, name


def test_another_casting_is_named(records: dict[str, RunRecord]) -> None:
    comparison = compare_runs(records["base"], records["other casting"])
    assert _notes(comparison) == {NoteKind.CASTING_DIFFERS: (0, 1)}
    # Nothing says whether the riser, which has the same volume, is at the same place.
    assert [(row.kind, row.subject) for row in comparison.inputs] == [
        (InputKind.CASTING, ""),
        (InputKind.BODY_SHAPE, "top"),
    ]
    assert comparison.inputs[1].first == comparison.inputs[1].second == _UNKNOWN


def test_another_voxel_size_is_named(records: dict[str, RunRecord]) -> None:
    comparison = compare_runs(records["base"], records["coarse"])
    assert _notes(comparison) == {NoteKind.VOXEL_SIZE_DIFFERS: (0, 1)}
    assert comparison.notes[0].texts == ("5 mm", "6.667; 7.5; 6.667 mm")
    # With other voxels the files do not settle whether the riser is the same.
    assert [row.kind for row in comparison.inputs] == [
        InputKind.VOXEL_SIZE,
        InputKind.BODY_SHAPE,
        InputKind.SAND_USED,
    ]


def test_a_stopped_run_and_another_solver_are_named(records: dict[str, RunRecord]) -> None:
    other = _changed(records["stopped"], lambda run: run["solver"].update(version="5"))
    comparison = compare_runs(records["base"], other)
    assert _notes(comparison) == {
        NoteKind.SOLVER_DIFFERS: (0, 1),
        NoteKind.STOPPED: (1,),
        NoteKind.UNFINISHED: (1,),
    }
    assert comparison.notes[0].texts[1] == "5"
    row = _row(comparison, ResultKind.SOLVER)
    assert (row.first.text, row.second.text) == comparison.notes[0].texts


def _entry(run: dict[str, Any], material: str, prop: str) -> dict[str, Any]:
    [entries] = [found["entries"] for found in run["materials"] if found["id"] == material]
    [entry] = [found for found in entries if found["property"] == prop]
    result: dict[str, Any] = entry
    return result


_CONVECTION = {
    "kind": "convection",
    "heat_transfer_coefficient_w_per_m2_k": 12.0,
    "environment_temperature_k": 293.15,
    "source": "FICTITIOUS",
}


@pytest.mark.parametrize(
    ("change", "kind", "subject", "first", "second"),
    [
        (
            lambda run: run["initial"].update(mold_temperature_k=300.001),
            InputKind.MOLD_TEMPERATURE,
            "",
            "26.85 °C",
            "26.851 °C",
        ),
        (
            lambda run: run["domain"]["materials"][0].update(material="steel"),
            InputKind.ALLOY,
            "",
            "fictitious_alloy",
            "steel",
        ),
        (
            lambda run: run["domain"]["materials"][2].update(material="other_sand"),
            InputKind.SAND,
            "",
            "fictitious_sand",
            "other_sand",
        ),
        (
            lambda run: _entry(run, "fictitious_alloy", "latent_heat_j_per_kg").update(value=6e4),
            InputKind.PROPERTY,
            "fictitious_alloy",
            "50000 J/kg",
            "60000 J/kg",
        ),
        (
            lambda run: _entry(run, "fictitious_alloy", "melting_temperature_k").update(
                value=810.0
            ),
            InputKind.PROPERTY,
            "fictitious_alloy",
            "526.85 °C",
            "536.85 °C",
        ),
        (
            lambda run: _entry(
                run, "contact_fictitious_sand", "heat_transfer_coefficient_w_per_m2_k"
            ).update(value=900.0),
            InputKind.CONTACT,
            _CONTACT,
            "1000 W/(m²·K)",
            "900 W/(m²·K)",
        ),
        (
            lambda run: run["domain"]["generation"]["sand_thickness_m"][2].__setitem__(1, 0.03),
            InputKind.SAND_THICKNESS,
            "",
            "20 mm",
            "20; 20; 20; 20; 20; 30 mm",
        ),
        (
            lambda run: run["settings"].update(end_time_s=500.0),
            InputKind.END_TIME,
            "",
            "1000 s",
            "500 s",
        ),
        (
            lambda run: run["time_step"].update(safety_factor=0.25, time_step_s=0.01),
            InputKind.TIME_STEP,
            "",
            "0.02083 s (50 %)",
            "0.01 s (25 %)",
        ),
        (
            lambda run: run["settings"].update(side_heat_tolerance=0.04),
            InputKind.SETTING,
            "side_heat_tolerance",
            "0.03",
            "0.04",
        ),
        (
            lambda run: run["domain"]["generation"].update(max_cells=5000),
            InputKind.MAX_VOXELS,
            "",
            "100000000",
            "5000",
        ),
        (
            lambda run: run["domain"]["generator"].update(version="1"),
            InputKind.GRID_VERSION,
            "",
            "2",
            "1",
        ),
    ],
)
def test_every_input_that_differs_has_a_row(
    records: dict[str, RunRecord],
    change: Callable[[dict[str, Any]], object],
    kind: InputKind,
    subject: str,
    first: str,
    second: str,
) -> None:
    [row] = compare_runs(records["base"], _changed(records["base"], change)).inputs
    assert (row.kind, row.subject) == (kind, subject)
    assert (row.first, row.second) == (Cell(Word.TEXT, first), Cell(Word.TEXT, second))


@pytest.mark.parametrize(
    ("change", "kind", "first", "second"),
    [
        (
            lambda run: run["settings"].update(stop_when_solid=False),
            InputKind.STOP_WHEN_SOLID,
            Cell(Word.YES),
            Cell(Word.NO),
        ),
        (
            lambda run: run["outer"]["sides"].update(x_max={"kind": "symmetry_plane"}),
            InputKind.OUTER_SIDE,
            Cell(Word.NO_HEAT),
            Cell(Word.SYMMETRY),
        ),
        (
            lambda run: run["outer"].update(open_metal=_CONVECTION),
            InputKind.OPEN_METAL,
            Cell(Word.NOT_GIVEN),
            Cell(Word.TEXT, "12 W/(m²·K); 20 °C"),
        ),
        (
            lambda run: run["outer"]["sides"].update(
                z_max={"kind": "prescribed_temperature", "temperature_k": 293.15}
            ),
            InputKind.OUTER_SIDE,
            Cell(Word.NO_HEAT),
            Cell(Word.HELD_AT, "20 °C"),
        ),
        (
            lambda run: run["settings"].update(output_times_s=[1.0, 2.0]),
            InputKind.OUTPUT_TIMES,
            Cell(Word.NOT_GIVEN),
            Cell(Word.TEXT, "1; 2 s"),
        ),
        (
            lambda run: _entry(run, "fictitious_alloy", "specific_heat_j_per_kg_k").update(
                values=[100.0, 120.0]
            ),
            InputKind.PROPERTY,
            Cell(Word.RANGE, "100 J/(kg·K)", "100 J/(kg·K)", count=2),
            Cell(Word.RANGE, "100 J/(kg·K)", "120 J/(kg·K)", count=2),
        ),
        (
            lambda run: run["settings"].pop("long_mold_steps"),
            InputKind.LONG_STEPS,
            Cell(Word.YES),
            _UNKNOWN,
        ),
        (
            lambda run: run.pop("initial"),
            InputKind.POUR_TEMPERATURE,
            Cell(Word.TEXT, "726.85 °C"),
            _UNKNOWN,
        ),
        (
            lambda run: run["domain"]["generation"]["open_tops"].append(
                {"name": "top", "up": "+z"}
            ),
            InputKind.OPEN_TOPS,
            Cell(Word.NOT_GIVEN),
            Cell(Word.TEXT, "top (+z)"),
        ),
    ],
)
def test_an_input_that_is_no_number_has_a_row(
    records: dict[str, RunRecord],
    change: Callable[[dict[str, Any]], object],
    kind: InputKind,
    first: Cell,
    second: Cell,
) -> None:
    rows = compare_runs(records["base"], _changed(records["base"], change)).inputs
    [row] = [row for row in rows if row.kind is kind]
    assert (row.first, row.second) == (first, second)


def test_two_tables_with_one_range_show_the_first_other_point(
    records: dict[str, RunRecord],
) -> None:
    def table(middle: float) -> RunRecord:
        return _changed(
            records["base"],
            lambda run: _entry(run, "fictitious_sand", "specific_heat_j_per_kg_k").update(
                temperature_k=[273.15, 373.15, 473.15], values=[900.0, middle, 1000.0]
            ),
        )

    [row] = compare_runs(table(950.0), table(960.0)).inputs
    assert (row.subject, row.prop) == ("fictitious_sand", "specific_heat_j_per_kg_k")
    assert row.first == Cell(Word.POINT, "100 °C: 950 J/(kg·K)", count=2)
    assert row.second == Cell(Word.POINT, "100 °C: 960 J/(kg·K)", count=2)


def test_long_lists_of_output_times_show_the_first_other_time(
    records: dict[str, RunRecord],
) -> None:
    def times(third: float) -> RunRecord:
        return _changed(
            records["base"],
            lambda run: run["settings"].update(output_times_s=[1.0, 2.0, third, 4.0, 5.0]),
        )

    [row] = compare_runs(times(3.0), times(3.5)).inputs
    assert (row.first, row.second) == (
        Cell(Word.POINT, "3 s", count=3),
        Cell(Word.POINT, "3.5 s", count=3),
    )


def test_sources_and_notes_are_not_compared(records: dict[str, RunRecord]) -> None:
    def change(run: dict[str, Any]) -> None:
        for material in run["materials"]:
            material["description"] = "another text"
            for entry in material["entries"]:
                entry.update(source="TODO(source)", layer="public", notes="another note")

    comparison = compare_runs(records["base"], _changed(records["base"], change))
    assert comparison.inputs == ()
    # _changed() gives the run other times, which no input explains then.
    assert _notes(comparison) == {NoteKind.UNEXPLAINED: (0, 1)}


def test_thermocouples_are_compared_by_name(records: dict[str, RunRecord]) -> None:
    here, there = (0.01, 0.01, 0.01), (0.01, 0.01, 0.0125)
    first = dataclasses.replace(records["base"], thermocouples=(("T1", here), ("T2", here)))
    second = dataclasses.replace(records["base"], thermocouples=(("T1", there), ("T3", here)))
    assert compare_runs(first, second).inputs == (
        InputRow(
            InputKind.THERMOCOUPLE,
            Cell(Word.TEXT, "10; 10; 10 mm"),
            Cell(Word.TEXT, "10; 10; 12.5 mm"),
            "T1",
        ),
        InputRow(InputKind.THERMOCOUPLE, Cell(Word.TEXT, "10; 10; 10 mm"), Cell(Word.ABSENT), "T2"),
        InputRow(InputKind.THERMOCOUPLE, Cell(Word.ABSENT), Cell(Word.TEXT, "10; 10; 10 mm"), "T3"),
    )


def test_two_risers_that_are_alike_can_have_changed_places(
    records: dict[str, RunRecord],
) -> None:
    def twins(times_s: tuple[float, float]) -> RunRecord:
        def change(run: dict[str, Any]) -> None:
            bodies = run["domain"]["generation"]["bodies"]
            bodies[1]["name"] = "left"
            bodies.append({**bodies[1], "name": "right"})

        record = _changed(records["base"], change)
        assert record.bodies is not None
        bodies = tuple(
            dataclasses.replace(record.bodies[1], name=name, last_solidification_time_s=time_s)
            for name, time_s in zip(("left", "right"), times_s, strict=True)
        )
        workflow = {**(record.workflow or {}), "bodies": times_s}
        return dataclasses.replace(record, bodies=bodies, workflow=workflow)

    comparison = compare_runs(twins((2.0, 3.0)), twins((3.0, 2.0)))
    assert comparison.inputs == tuple(
        InputRow(InputKind.BODY_SHAPE, _UNKNOWN, _UNKNOWN, name) for name in ("left", "right")
    )
    assert compare_runs(twins((2.0, 3.0)), twins((2.0, 3.0))).inputs == ()


def test_a_stop_by_the_user_needs_no_other_explanation(records: dict[str, RunRecord]) -> None:
    comparison = compare_runs(records["base"], records["stopped"])
    assert comparison.inputs == ()
    assert set(_notes(comparison)) == {NoteKind.STOPPED, NoteKind.UNFINISHED}


def test_versions_of_the_preparation_are_compared(records: dict[str, RunRecord]) -> None:
    base = records["base"]
    other = _changed(
        base, lambda run: run["domain"]["generation"]["contact_area"].update(version="0")
    )
    assert base.workflow is not None
    version = base.workflow["workflow"]["version"]
    workflow = {**base.workflow, "workflow": {"version": "1"}}
    other = dataclasses.replace(other, workflow=workflow)
    assert compare_runs(base, other).inputs == (
        InputRow(InputKind.CONTACT_AREA, Cell(Word.TEXT, "1"), Cell(Word.TEXT, "0")),
        InputRow(InputKind.WORKFLOW_VERSION, Cell(Word.TEXT, version), Cell(Word.TEXT, "1")),
    )


# -- files that lack something -------------------------------------------------------------


@pytest.mark.parametrize("name", ["version 2", "version 3", "no record"])
def test_what_an_older_file_lacks_is_unknown(records: dict[str, RunRecord], name: str) -> None:
    comparison = compare_runs(records["base"], records[name])
    for body in ("casting", "top"):
        row = _row(comparison, ResultKind.BODY, body)
        assert row.first.word is Word.TIME
        assert row.second == row.difference == row.percent == _UNKNOWN
    # The time of all metal is in every file.
    row = _row(comparison, ResultKind.ALL_METAL)
    assert _seconds(row.first) == _seconds(row.second)
    notes = _notes(comparison)
    assert notes[NoteKind.BODIES_UNKNOWN] == (1,)
    has_record = name == "version 3"
    assert (NoteKind.CASTING_UNKNOWN in notes) is not has_record
    assert (NoteKind.NO_WORKFLOW_RECORD in notes) is not has_record
    kinds = [row.kind for row in comparison.inputs]
    assert kinds == ([] if has_record else [InputKind.CASTING])
    if not has_record:
        assert comparison.inputs[0].second == _UNKNOWN


def test_two_files_without_a_record_are_not_called_equal(records: dict[str, RunRecord]) -> None:
    other = _changed(records["version 2"], lambda run: None)
    comparison = compare_runs(records["version 2"], other)
    assert _notes(comparison)[NoteKind.CASTING_UNKNOWN] == (0, 1)
    assert comparison.inputs == (InputRow(InputKind.CASTING, _UNKNOWN, _UNKNOWN),)


@pytest.mark.parametrize(
    "broken",
    [
        {},
        {"solver": [], "domain": "no", "materials": 3, "settings": None, "outer": [], "initial": 1},
        {
            "solver": {"version": 6},
            "domain": {"materials": [{}], "generation": {"bodies": [{"name": 1}], "open_tops": 1}},
            "materials": [{"id": 1}, {"kind": "interface", "entries": [{"property": None}]}],
            "initial": {"pour_temperature_k": "hot"},
            "outer": {"sides": {"x_min": 1, "up": {"kind": "new"}}, "open_metal": {"kind": []}},
            "settings": {"end_time_s": True, "output_times_s": ["1"], "new": {"a": [1]}},
            "time_step": {"time_step_s": None, "safety_factor": 1},
            "observers": ["a"],
        },
    ],
    ids=["empty", "other types", "parts"],
)
def test_a_provenance_of_any_shape_gives_unknown(
    records: dict[str, RunRecord], broken: dict[str, Any]
) -> None:
    """The format takes any JSON object as the provenance."""
    other = dataclasses.replace(records["base"], provenance=broken, times_sha256="other")
    for pair in ((records["base"], other), (other, records["base"]), (other, other)):
        comparison = compare_runs(*pair)
        assert _notes(comparison)[NoteKind.SOLVER_UNKNOWN]
        if pair[0] is not pair[1]:
            unknown = {row.kind for row in comparison.inputs if _UNKNOWN in (row.first, row.second)}
            assert {
                InputKind.BODIES,
                InputKind.ALLOY,
                InputKind.SAND,
                InputKind.POUR_TEMPERATURE,
                InputKind.MOLD_TEMPERATURE,
                InputKind.SAND_THICKNESS,
                InputKind.END_TIME,
                InputKind.OUTPUT_TIMES,
                InputKind.TIME_STEP,
            } <= unknown


# -- the module ----------------------------------------------------------------------------


def test_odd_values_do_not_stop_the_comparison(records: dict[str, RunRecord]) -> None:
    def change(run: dict[str, Any]) -> None:
        run["domain"]["generation"]["bodies"][1]["material_id"] = [2]
        run["initial"]["pour_temperature_k"] = -5.0

    rows = compare_runs(records["base"], _changed(records["base"], change)).inputs
    texts = {row.kind: row.second.text for row in rows}
    assert texts[InputKind.POUR_TEMPERATURE] == "-5 K"
    assert InputKind.BODY in texts


def test_a_record_keeps_no_field(files: dict[str, Path]) -> None:
    record = load_run_record(files["base"])
    gc.collect()
    seen: set[int] = set()
    waiting: list[object] = [record]
    while waiting:
        item = waiting.pop()
        if id(item) in seen or isinstance(item, type):
            continue
        seen.add(id(item))
        assert not isinstance(item, np.ndarray | SolidificationResult)
        waiting += gc.get_referents(item)


def test_the_module_does_not_import_qt() -> None:
    tree = ast.parse(inspect.getsource(solidification_comparison))
    modules = [
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module != "__future__"
    ]
    assert modules
    assert not [name for name in modules if "PySide6" in name or name.endswith("_texts")]
