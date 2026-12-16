"""Every string in the stored models must be encodable as UTF-8.

A lone surrogate is what Python gives for a file name that is not valid UTF-8 on Linux or
macOS. Pydantic refuses it in some plain ``str`` fields, but not in dict keys or the
strings inside dicts and lists. Saving such a model either raised
``PydanticSerializationError`` (a string value) or wrote the key as U+FFFD, so the loaded
project differed from the saved one. The models now refuse it when they are constructed.
"""

import json
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CorruptedProjectError,
    ModulusRecord,
    Project,
    Provenance,
    ProvenanceStep,
    load_project,
    save_project,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
SHA256 = "0" * 63 + "a"
SURROGATE = "\udc80"
STL_BYTES = b"solid cube\nendsolid cube\n"


def _input_model() -> AnalysisInputRef:
    return AnalysisInputRef(
        path="input/cube.stl", sha256=SHA256, source_unit="mm", scale_to_m=1.0e-3
    )


def _record(**overrides: Any) -> AnalysisRecord:
    values: dict[str, Any] = {
        "name": "mrfoundry.analysis.distance_field",
        "version": "1",
        "created_at": CREATED_AT,
        "input_model": _input_model(),
        "grid": {"shape": [2, 2, 2], "generation": {"spacing_mode": "auto"}},
        "spacing_m": (0.001, 0.001, 0.001),
        "max_distance_m": 0.005,
        "min_voxels_across_wall": 4.0,
        "timings_s": {"grid_generation": 0.25},
    }
    values.update(overrides)
    return AnalysisRecord(**values)


def _step(**overrides: Any) -> ProvenanceStep:
    values: dict[str, Any] = {"name": "import", "timestamp": CREATED_AT}
    values.update(overrides)
    return ProvenanceStep(**values)


def _project(**overrides: Any) -> Project:
    values: dict[str, Any] = {"name": "p", "created_at": CREATED_AT, "modified_at": CREATED_AT}
    values.update(overrides)
    return Project(**values)


# Each case builds a model with a lone surrogate in one place; the label names the place.
CASES: dict[str, Callable[[], BaseModel]] = {
    "tool_versions key": lambda: Provenance(tool_versions={SURROGATE: "1"}),
    "tool_versions value": lambda: Provenance(tool_versions={"a": SURROGATE}),
    "constants_hash": lambda: Provenance(constants_hash=SURROGATE),
    "parameters key": lambda: _step(parameters={SURROGATE + "x": 1}),
    "parameters value": lambda: _step(parameters={"source_file": SURROGATE + "part.stl"}),
    "step name": lambda: _step(name="import" + SURROGATE),
    "grid key": lambda: _record(grid={SURROGATE: 1}),
    "grid value": lambda: _record(grid={"mode": SURROGATE}),
    "nested grid key": lambda: _record(grid={"generation": {SURROGATE: "auto"}}),
    "nested grid value": lambda: _record(grid={"generation": {"mode": SURROGATE}}),
    "grid value in a list": lambda: _record(grid={"warnings": ["ok", SURROGATE]}),
    "timings_s key": lambda: _record(timings_s={SURROGATE: 1.0}),
    "analysis version": lambda: _record(version="1" + SURROGATE),
    "input model source unit": lambda: _record(
        input_model=AnalysisInputRef(
            path="input/cube.stl", sha256=SHA256, source_unit=SURROGATE, scale_to_m=1.0e-3
        )
    ),
    "warning message": lambda: AnalysisWarning(code="c", message="m" + SURROGATE),
    "warning unit": lambda: AnalysisWarning(code="c", message="m", unit=SURROGATE),
    "modulus method": lambda: ModulusRecord(
        method="m" + SURROGATE, version="1", volume_m3=1.0, cooling_area_m2=1.0
    ),
    "project alloy_id": lambda: _project(alloy_id=SURROGATE),
}


@pytest.mark.parametrize("build", CASES.values(), ids=CASES.keys())
def test_a_lone_surrogate_is_rejected_on_construction(build: Callable[[], BaseModel]) -> None:
    with pytest.raises(ValidationError, match=r"lone surrogate|unicode"):
        build()


@pytest.mark.parametrize("build", CASES.values(), ids=CASES.keys())
def test_nothing_is_written_for_a_lone_surrogate(
    build: Callable[[], BaseModel], tmp_path: Path
) -> None:
    path = tmp_path / "x.mrcast"

    def save() -> None:
        model = build()
        if isinstance(model, Provenance):
            save_project(_project(), path, {}, provenance=model)
        elif isinstance(model, ProvenanceStep):
            save_project(_project(), path, {}, provenance=Provenance(steps=[model]))
        else:
            save_project(_project(), path, {})

    with pytest.raises(ValidationError):
        save()
    assert list(tmp_path.iterdir()) == []


def test_the_error_names_the_field_and_shows_the_surrogate() -> None:
    with pytest.raises(ValidationError) as caught:
        Provenance(tool_versions={"a": SURROGATE})
    (error,) = caught.value.errors()
    assert error["loc"] == ("tool_versions",)
    assert "\\udc80" in error["msg"]


def test_non_ascii_keys_and_values_round_trip(tmp_path: Path) -> None:
    # The check must not reject valid text outside ASCII, such as a Polish file name or
    # a character outside the Basic Multilingual Plane.
    path = tmp_path / "x.mrcast"
    project = _project(name="odlew żeliwny", analyses=[_record(grid={"siatka ł": "😀"})])
    provenance = Provenance(
        tool_versions={"mrfoundry ą": "1 ę"},
        steps=[_step(parameters={"plik źródłowy": "korpus łożyska.stl"})],
    )
    save_project(project, path, {"input/cube.stl": STL_BYTES}, provenance=provenance)

    loaded = load_project(path)

    assert loaded.project == project
    assert loaded.provenance == provenance


def test_a_stored_lone_surrogate_makes_the_file_damaged(tmp_path: Path) -> None:
    # JSON can hold a lone surrogate as the escape "\udc80", and json.loads returns it.
    path = tmp_path / "x.mrcast"
    save_project(_project(), path, {})
    with zipfile.ZipFile(path) as archive:
        project_json = archive.read("project.json")
    provenance = {"tool_versions": {"a": SURROGATE}, "steps": []}
    damaged = tmp_path / "damaged.mrcast"
    with zipfile.ZipFile(damaged, "w") as archive:
        archive.writestr("project.json", project_json)
        archive.writestr("provenance.json", json.dumps(provenance))

    with pytest.raises(CorruptedProjectError, match="lone surrogate"):
        load_project(damaged)
