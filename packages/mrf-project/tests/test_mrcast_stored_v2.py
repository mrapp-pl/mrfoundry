"""A real project file written by the schema-2 code loads with the current code.

``data/v2_with_analysis.mrcast`` was written by the code of commit ``2f54dd8`` (schema
version 2, the last one before schema 3) with these commands, in a throwaway worktree of
that commit, on a 20 mm cube written as an ASCII STL (``data/README.md`` has the details)::

    uv run mrf import cube_20mm.stl --unit mm --name "Cube 20 mm" -o v2_with_analysis.mrcast
    uv run mrf analyze v2_with_analysis.mrcast --spacing-mm 8 --thinnest-wall-mm 20

Every expected value below is copied from that file, not computed. When the schema is raised
again, the file must still load: the migration chain v2 -> v3 -> ... runs on it.
"""

import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from mrfoundry.project import CURRENT_SCHEMA_VERSION, LoadedProject, load_project

STORED = Path(__file__).parent / "data" / "v2_with_analysis.mrcast"
MODEL_FILE = "input/cube_20mm.stl"
RESULTS_FILE = "results/distance_field_001.npz"
MODEL_SHA256 = "89e9e458784d3683fa47f1d022f441ec2b1be9366d1ade42f38dd60747b8000c"
VOXEL_M = 0.006666666666666667
STORED_AT = datetime(2026, 12, 8, 3, 58, 2, 540805, tzinfo=UTC)
CREATED_AT = datetime(2026, 12, 8, 3, 57, 55, 572393, tzinfo=UTC)
WARNING_MESSAGE = (
    "only 3.00 voxels across a 0.02 m wall (voxel 0.00666667 m); "
    "at least 4 are needed for a reliable distance field"
)


@pytest.fixture(scope="module")
def loaded() -> LoadedProject:
    return load_project(STORED)


def test_the_stored_file_was_written_with_schema_2() -> None:
    with zipfile.ZipFile(STORED) as archive:
        stored: dict[str, Any] = json.loads(archive.read("project.json"))
        names = sorted(archive.namelist())

    assert stored["schema_version"] == 2
    assert "mold_orientation" not in stored["casting_model"]
    assert names == ["input/cube_20mm.stl", "project.json", "provenance.json", RESULTS_FILE]


def test_load_migrates_the_file_to_the_current_schema(loaded: LoadedProject) -> None:
    assert loaded.project.schema_version == CURRENT_SCHEMA_VERSION


def test_the_project_fields_survive_the_migration(loaded: LoadedProject) -> None:
    project = loaded.project

    assert project.name == "Cube 20 mm"
    assert project.units == "SI"
    assert project.alloy_id is None
    assert project.created_at == CREATED_AT
    assert project.modified_at == STORED_AT
    model = project.casting_model
    assert model is not None
    assert (model.path, model.original_units, model.scale_to_m) == (MODEL_FILE, "mm", 0.001)


def test_the_fields_added_after_schema_2_are_unset(loaded: LoadedProject) -> None:
    model = loaded.project.casting_model
    assert model is not None
    assert model.mold_orientation is None
    assert model.parting_plane is None


def test_the_stored_analysis_is_read_back(loaded: LoadedProject) -> None:
    assert len(loaded.project.analyses) == 1
    record = loaded.project.analyses[0]

    assert record.name == "mrfoundry.analysis.distance_field"
    assert record.version == "4"
    assert record.created_at == STORED_AT
    assert record.input_model.path == MODEL_FILE
    assert record.input_model.sha256 == MODEL_SHA256
    assert record.input_model.source_unit == "mm"
    assert record.input_model.scale_to_m == 0.001
    assert record.spacing_m == (VOXEL_M, VOXEL_M, VOXEL_M)
    assert record.max_distance_m == 0.013333333656191826
    assert record.thinnest_wall_m == 0.02
    assert record.thinnest_wall_source == "given"
    assert record.thinnest_wall_uncertainty_m is None
    assert record.voxels_across_thinnest_wall == 3.0
    assert record.min_voxels_across_wall == 4.0
    assert record.results_file == RESULTS_FILE
    assert set(record.timings_s) == {
        "model_import",
        "grid_generation",
        "distance_field",
        "modulus",
        "results_file",
    }
    assert record.timings_s["distance_field"] == 0.014344499999424443


def test_the_stored_voxel_grid_provenance_is_read_back(loaded: LoadedProject) -> None:
    grid = loaded.project.analyses[0].grid

    assert grid["kind"] == "voxel_grid"
    assert grid["shape"] == [5, 5, 5]
    assert grid["origin_m"] == [-VOXEL_M, -VOXEL_M, -VOXEL_M]
    assert grid["spacing_m"] == [VOXEL_M, VOXEL_M, VOXEL_M]
    assert grid["inside_cells"] == 27
    generation = grid["generation"]
    assert isinstance(generation, dict)
    assert generation["spacing_mode"] == "explicit"
    assert generation["requested_spacing_m"] == [0.008, 0.008, 0.008]
    assert generation["thinnest_wall_source"] == "given"


def test_the_stored_warning_is_read_back(loaded: LoadedProject) -> None:
    (warning,) = loaded.project.analyses[0].warnings

    assert warning.code == "out_of_range"
    assert warning.message == WARNING_MESSAGE
    assert warning.quantity == "voxels_across_thinnest_wall"
    assert warning.value == 3.0
    assert warning.valid_min == 4.0
    assert warning.valid_max is None
    assert warning.unit == "1"


def test_the_stored_modulus_is_read_back(loaded: LoadedProject) -> None:
    modulus = loaded.project.analyses[0].modulus

    assert modulus is not None
    assert modulus.method == "mrfoundry.analysis.modulus.region_volume_over_cooling_area"
    assert modulus.version == "1"
    assert modulus.region == "whole_casting"
    assert modulus.modulus_m == 0.0033333333333333257
    assert modulus.volume_m3 == 8.000000000000003e-06
    assert modulus.cooling_area_m2 == 0.0024000000000000063
    assert modulus.contact_area_m2 == 0.0
    assert modulus.unattributed_area_m2 == 0.0
    assert modulus.reference_volume_m3 == 8e-06


def test_the_stored_provenance_is_read_back(loaded: LoadedProject) -> None:
    provenance = loaded.provenance

    assert provenance.constants_hash is None
    assert provenance.tool_versions["numpy"] == "2.5.5"
    assert provenance.tool_versions["edt"] == "3.1.2"
    assert [step.name for step in provenance.steps] == ["import", "analysis"]
    import_step, analysis_step = provenance.steps
    assert import_step.outputs == [MODEL_FILE]
    assert import_step.parameters["triangle_count"] == 12
    assert import_step.parameters["source_sha256"] == MODEL_SHA256
    assert analysis_step.timestamp == STORED_AT
    assert analysis_step.outputs == [RESULTS_FILE]
    assert analysis_step.parameters["requested_spacing_m"] == 0.008
    assert analysis_step.parameters["given_thinnest_wall_m"] == 0.02
    assert analysis_step.parameters["store_field"] is True


def test_the_model_and_results_files_are_read_back(loaded: LoadedProject) -> None:
    assert sorted(loaded.files) == [MODEL_FILE, RESULTS_FILE]
    model_bytes = loaded.files[MODEL_FILE]
    assert hashlib.sha256(model_bytes).hexdigest() == MODEL_SHA256
    assert model_bytes.startswith(b"solid cube\n")

    with np.load(io.BytesIO(loaded.files[RESULTS_FILE]), allow_pickle=False) as data:
        assert sorted(data.files) == ["distance_m", "origin_m", "spacing_m"]
        assert data["distance_m"].dtype == np.float32
        assert data["distance_m"].shape == (5, 5, 5)
        assert data["origin_m"].tolist() == [-VOXEL_M, -VOXEL_M, -VOXEL_M]
        assert data["spacing_m"].tolist() == [VOXEL_M, VOXEL_M, VOXEL_M]
        # The distance field of the centered cube: 0 in the padding, then 1, 2, 1 voxels.
        assert data["distance_m"][2, 2].tolist() == [
            0.0,
            0.006666666828095913,
            0.013333333656191826,
            0.006666666828095913,
            0.0,
        ]
        assert float(data["distance_m"].max()) == 0.013333333656191826


def test_the_results_file_matches_the_record(loaded: LoadedProject) -> None:
    record = loaded.project.analyses[0]
    with np.load(io.BytesIO(loaded.files[RESULTS_FILE]), allow_pickle=False) as data:
        assert float(data["distance_m"].max()) == record.max_distance_m
        assert tuple(data["spacing_m"].tolist()) == record.spacing_m


def test_loading_does_not_change_the_stored_file() -> None:
    before = STORED.read_bytes()

    load_project(STORED)

    assert STORED.read_bytes() == before
