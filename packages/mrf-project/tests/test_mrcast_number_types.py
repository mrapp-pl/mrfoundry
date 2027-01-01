"""The float fields of the stored models refuse booleans and strings.

Lax pydantic reads a JSON ``true`` as ``1.0`` and a numeric string as its number, so a
damaged ``project.json`` holding ``"offset_m": true`` would load as 1 m. Each float field
must be given as an int or a float.
"""

import json
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, get_args, get_origin

import numpy as np
import pytest
from pydantic import BaseModel, ValidationError

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    CorruptedProjectError,
    FeedingZonesRecord,
    HotSpotRecord,
    ModulusRecord,
    MoldOrientation,
    PartingPlane,
    Project,
    ZoneConnectionRecord,
    load_project,
    save_project,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
STL_BYTES = b"solid cube\nendsolid cube\n"
SHA256 = "0" * 63 + "a"


def _parting_plane() -> dict[str, Any]:
    return {"offset_m": 0.01}


def _casting_model() -> dict[str, Any]:
    return {"path": "input/cube.stl", "original_units": "mm", "scale_to_m": 1.0e-3}


def _input_model() -> dict[str, Any]:
    return {"path": "input/cube.stl", "sha256": SHA256, "source_unit": "mm", "scale_to_m": 1.0e-3}


def _warning() -> dict[str, Any]:
    return {
        "code": "out_of_range",
        "message": "the thinnest wall gets 3 voxels; at least 4 are needed",
        "quantity": "voxels_across_wall",
        "value": 3.0,
        "valid_min": 1.0,
        "valid_max": 4.0,
        "unit": "1",
    }


def _modulus() -> dict[str, Any]:
    return {
        "method": "mrfoundry.analysis.modulus.region_volume_over_cooling_area",
        "version": "1",
        "modulus_m": 0.001 / 0.06,
        "volume_m3": 0.001,
        "cooling_area_m2": 0.06,
        "contact_area_m2": 0.0,
        "unattributed_area_m2": 0.0,
        "reference_volume_m3": 0.001,
    }


def _hot_spot() -> dict[str, Any]:
    return {
        "zone": 1,
        "position_m": [0.01, 0.01, 0.01],
        "index": [1, 1, 1],
        "peak_index": [1, 1, 1],
        "core_centroid_m": [0.01, 0.01, 0.01],
        "inscribed_radius_m": 0.01,
        "prominence_m": 0.002,
        "volume_m3": 8.0e-6,
        "modulus_m": 0.003,
        "cooling_area_m2": 0.0024,
        "contact_area_m2": 0.0001,
        "shape_factor": 3.0,
    }


def _zone_connection() -> dict[str, Any]:
    return {
        "zone_a": 1,
        "zone_b": 2,
        "neck_radius_m": 0.005,
        "neck_radius_uncertainty_m": 0.001,
        "neck_radius_uncertainty_above_m": 0.002,
    }


def _feeding_zones() -> dict[str, Any]:
    return {
        "method": "mrfoundry.analysis.hot_spots.steepest_ascent_persistence",
        "version": "5",
        "modulus_method": "mrfoundry.analysis.modulus.region_volume_over_cooling_area",
        "modulus_version": "21",
        "min_prominence_m": 0.0017,
        "max_radius_shortfall_m": 0.0009,
    }


def _analysis() -> dict[str, Any]:
    return {
        "name": "mrfoundry.analysis.distance_field",
        "version": "1",
        "created_at": "2027-01-15T10:00:00Z",
        "input_model": _input_model(),
        "grid": {"kind": "voxel_grid"},
        "spacing_m": [0.001, 0.001, 0.001],
        "max_distance_m": 0.005,
        "thinnest_wall_m": 0.0101,
        "thinnest_wall_source": "estimated",
        "thinnest_wall_uncertainty_m": 0.002,
        "voxels_across_thinnest_wall": 10.1,
        "min_voxels_across_wall": 4.0,
        "timings_s": {"grid_generation": 0.25},
    }


FieldPath = tuple[str | int, ...]
Case = tuple[type[BaseModel], Callable[[], dict[str, Any]], FieldPath]

CASES: list[Case] = [
    (PartingPlane, _parting_plane, ("offset_m",)),
    (CastingModelRef, _casting_model, ("scale_to_m",)),
    (AnalysisInputRef, _input_model, ("scale_to_m",)),
    (AnalysisWarning, _warning, ("value",)),
    (AnalysisWarning, _warning, ("valid_min",)),
    (AnalysisWarning, _warning, ("valid_max",)),
    (ModulusRecord, _modulus, ("modulus_m",)),
    (ModulusRecord, _modulus, ("volume_m3",)),
    (ModulusRecord, _modulus, ("cooling_area_m2",)),
    (ModulusRecord, _modulus, ("contact_area_m2",)),
    (ModulusRecord, _modulus, ("unattributed_area_m2",)),
    (ModulusRecord, _modulus, ("reference_volume_m3",)),
    (HotSpotRecord, _hot_spot, ("position_m", 0)),
    (HotSpotRecord, _hot_spot, ("core_centroid_m", 2)),
    (HotSpotRecord, _hot_spot, ("inscribed_radius_m",)),
    (HotSpotRecord, _hot_spot, ("prominence_m",)),
    (HotSpotRecord, _hot_spot, ("volume_m3",)),
    (HotSpotRecord, _hot_spot, ("modulus_m",)),
    (HotSpotRecord, _hot_spot, ("cooling_area_m2",)),
    (HotSpotRecord, _hot_spot, ("contact_area_m2",)),
    (HotSpotRecord, _hot_spot, ("shape_factor",)),
    (ZoneConnectionRecord, _zone_connection, ("neck_radius_m",)),
    (ZoneConnectionRecord, _zone_connection, ("neck_radius_uncertainty_m",)),
    (ZoneConnectionRecord, _zone_connection, ("neck_radius_uncertainty_above_m",)),
    (FeedingZonesRecord, _feeding_zones, ("min_prominence_m",)),
    (FeedingZonesRecord, _feeding_zones, ("max_radius_shortfall_m",)),
    (AnalysisRecord, _analysis, ("max_distance_m",)),
    (AnalysisRecord, _analysis, ("thinnest_wall_m",)),
    (AnalysisRecord, _analysis, ("thinnest_wall_uncertainty_m",)),
    (AnalysisRecord, _analysis, ("voxels_across_thinnest_wall",)),
    (AnalysisRecord, _analysis, ("min_voxels_across_wall",)),
    (AnalysisRecord, _analysis, ("spacing_m", 0)),
    (AnalysisRecord, _analysis, ("spacing_m", 2)),
    (AnalysisRecord, _analysis, ("timings_s", "grid_generation")),
]

BAD_VALUES = [True, False, np.bool_(True), "0.5", "1"]


def _case_id(case: Case) -> str:
    return f"{case[0].__name__}." + ".".join(str(part) for part in case[2])


def _with(document: dict[str, Any], path: FieldPath, value: Any) -> dict[str, Any]:
    target: Any = document
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    return document


def _holds_float(annotation: Any) -> bool:
    """Whether ``annotation`` is ``float`` or holds one (in a union, tuple, list or dict)."""
    if annotation is float:
        return True
    if get_origin(annotation) is Annotated:
        return _holds_float(get_args(annotation)[0])
    return any(_holds_float(arg) for arg in get_args(annotation))


@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_the_valid_documents_load(case: Case) -> None:
    model, document, _ = case
    model.model_validate(document())


@pytest.mark.parametrize("value", BAD_VALUES, ids=repr)
@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_a_bool_or_string_float_field_is_rejected(case: Case, value: Any) -> None:
    model, document, path = case
    with pytest.raises(ValidationError, match="must be an int or a float"):
        model.model_validate(_with(document(), path, value))


@pytest.mark.parametrize("value", ["true", '"0.5"'])
@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_a_bool_or_string_float_field_in_json_is_rejected(case: Case, value: str) -> None:
    model, document, path = case
    marker = "__number__"
    text = json.dumps(_with(document(), path, marker)).replace(f'"{marker}"', value)
    with pytest.raises(ValidationError, match="must be an int or a float"):
        model.model_validate_json(text)


@pytest.mark.parametrize("value", [1, 2, 0.5, np.float64(0.5)], ids=repr)
@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_an_int_or_a_float_is_accepted(case: Case, value: Any) -> None:
    model, document, path = case
    doc = document()
    if model is AnalysisWarning:
        # Keep the warning range ordered whatever end the value goes to.
        doc.update(valid_min=None, valid_max=None)
    loaded = model.model_validate(_with(doc, path, value))

    stored_value: Any = loaded.model_dump()
    for part in path:
        stored_value = stored_value[part]
    assert stored_value == value
    assert type(stored_value) is float


def test_every_float_field_of_the_stored_models_is_covered() -> None:
    covered = {(model, case_path[0]) for model, _, case_path in CASES}
    models: list[type[BaseModel]] = [
        PartingPlane,
        CastingModelRef,
        AnalysisInputRef,
        AnalysisWarning,
        ModulusRecord,
        HotSpotRecord,
        ZoneConnectionRecord,
        FeedingZonesRecord,
        AnalysisRecord,
        Project,
    ]
    for model in models:
        for name, field in model.model_fields.items():
            if _holds_float(field.annotation):
                assert (model, name) in covered, f"{model.__name__}.{name} is not tested"
    # The guard sees floats inside containers, not only plain float fields.
    assert _holds_float(AnalysisRecord.model_fields["spacing_m"].annotation)
    assert _holds_float(AnalysisRecord.model_fields["timings_s"].annotation)


def test_a_project_file_with_a_bool_parting_plane_offset_does_not_load(tmp_path: Path) -> None:
    project = Project(
        name="Cube",
        casting_model=CastingModelRef(
            path="input/cube.stl",
            original_units="mm",
            scale_to_m=1e-3,
            mold_orientation=MoldOrientation.from_axis("+z"),
            parting_plane=PartingPlane(offset_m=0.01),
        ),
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )
    path = tmp_path / "cube.mrcast"
    save_project(project, path, {"input/cube.stl": STL_BYTES})
    damaged = tmp_path / "damaged.mrcast"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(damaged, "w") as out:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "project.json":
                document = json.loads(data)
                document["casting_model"]["parting_plane"]["offset_m"] = True
                data = json.dumps(document).encode("utf-8")
            out.writestr(info, data)

    assert load_project(path).project == project
    with pytest.raises(CorruptedProjectError, match="must be an int or a float"):
        load_project(damaged)
