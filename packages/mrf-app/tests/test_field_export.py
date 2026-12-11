"""Tests for the ``.vti`` export of a stored distance field."""

import io
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import pyvista as pv

from mrfoundry.app.field_export import (
    DISTANCE_ARRAY,
    GEOMETRY_UNIT_FIELD_DATA,
    UNIT_FIELD_DATA,
    VALUES_UNIT_FIELD_DATA,
    export_distance_field_vti,
)
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    LoadedProject,
    Project,
    Provenance,
)
from mrfoundry.workflow import load_distance_field

RESULTS = "results/distance_field_001.npz"
SHAPE = (3, 4, 5)
ORIGIN_M = (0.01, -0.02, 0.003)
SPACING_M = (0.002, 0.0025, 0.004)
NOW = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


def _values() -> np.ndarray:
    values = np.arange(60, dtype=np.float32).reshape(SHAPE) * np.float32(1.5e-4)
    values[0, 0, 0] = 0.0  # outside the solid
    return values


def _stored(values: np.ndarray) -> tuple[LoadedProject, AnalysisRecord]:
    buffer = io.BytesIO()
    np.savez(
        buffer,
        distance_m=values,
        origin_m=np.asarray(ORIGIN_M),
        spacing_m=np.asarray(SPACING_M),
    )
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": list(SHAPE)},
        spacing_m=SPACING_M,
        max_distance_m=float(values.max()),
        thinnest_wall_m=0.01,
        thinnest_wall_source="estimated",
        voxels_across_thinnest_wall=4.0,
        min_voxels_across_wall=4.0,
        results_file=RESULTS,
    )
    project = Project(name="part", created_at=NOW, modified_at=NOW, analyses=[record])
    return LoadedProject(project, Provenance(), {RESULTS: buffer.getvalue()}), record


def test_round_trip_keeps_geometry_values_and_unit(tmp_path: Path) -> None:
    values = _values()
    loaded, record = _stored(values)
    target = tmp_path / "out" / "field.vti"

    assert export_distance_field_vti(loaded, record, target) == target

    image = pv.read(target)
    assert isinstance(image, pv.ImageData)
    assert image.dimensions == tuple(n + 1 for n in SHAPE)
    assert image.n_cells == values.size
    assert image.spacing == pytest.approx(SPACING_M, rel=0, abs=1e-15)
    assert image.origin == pytest.approx(ORIGIN_M, rel=0, abs=1e-15)
    cells = np.asarray(image.cell_data[DISTANCE_ARRAY])
    assert cells.dtype == np.float32
    np.testing.assert_array_equal(cells.reshape(SHAPE, order="F"), values)
    # The unit is in the file, not only in this code.
    for name in (UNIT_FIELD_DATA, VALUES_UNIT_FIELD_DATA, GEOMETRY_UNIT_FIELD_DATA):
        assert str(image.field_data[name][0]) == "m"


def test_cell_centers_match_the_stored_voxel_centers(tmp_path: Path) -> None:
    loaded, record = _stored(_values())
    target = export_distance_field_vti(loaded, record, tmp_path / "field.vti")
    image = pv.read(target)
    field = load_distance_field(loaded, record)
    centers = np.asarray(image.cell_centers().points)
    # Cell order is x fastest, so the first three centers run along x.
    np.testing.assert_allclose(centers[:3, 0], field.grid.centers_m(0), rtol=0, atol=1e-15)
    np.testing.assert_allclose(centers[0, 1], field.grid.centers_m(1)[0], rtol=0, atol=1e-15)
    np.testing.assert_allclose(centers[0, 2], field.grid.centers_m(2)[0], rtol=0, atol=1e-15)


def test_rejects_a_target_that_is_not_vti(tmp_path: Path) -> None:
    loaded, record = _stored(_values())
    with pytest.raises(ValueError, match=r"\.vti"):
        export_distance_field_vti(loaded, record, tmp_path / "field.vtk")


def test_analysis_without_results_file_is_refused(tmp_path: Path) -> None:
    loaded, record = _stored(_values())
    bare = record.model_copy(update={"results_file": None})
    with pytest.raises(ValueError, match="no results file"):
        export_distance_field_vti(loaded, bare, tmp_path / "field.vti")
    assert not (tmp_path / "field.vti").exists()
