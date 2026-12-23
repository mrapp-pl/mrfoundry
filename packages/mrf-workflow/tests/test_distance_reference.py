"""What a stored distance field is measured to (issue #1067). Fictitious solids only."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.edt_field import DistanceReference
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    analyze_casting_model,
    create_project_from_import,
    import_casting_model,
    load_distance_field,
    run_distance_analysis,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
REGISTRY = ReaderRegistry([StlReader()])


def test_the_analysis_of_a_casting_measures_to_its_surface() -> None:
    # A cube of 0.1 m with 10 voxels: the deepest centers are half a voxel off the middle.
    analysis = analyze_casting_model(t0.cube(0.1).mesh, spacing_m=0.01).analysis
    assert analysis.field.reference is DistanceReference.SURFACE
    assert analysis.max_distance_m == pytest.approx(0.045)


def test_a_stored_field_knows_what_it_is_measured_to(tmp_path: Path) -> None:
    stl = tmp_path / "plate.stl"
    t0.plate(0.02, 0.12, 0.1).mesh.to_trimesh().export(stl, file_type="stl")
    project = tmp_path / "plate.mrcast"
    create_project_from_import(
        import_casting_model(stl, "m", registry=REGISTRY, now=NOW), project, now=NOW
    )
    run = run_distance_analysis(project, spacing_m=0.004, registry=REGISTRY, now=NOW)
    loaded = load_project(project)
    record = loaded.project.analyses[0]
    assert record.version == ANALYSIS_VERSION
    assert "mrf-native" in loaded.provenance.tool_versions

    field = load_distance_field(loaded, record)
    assert field.reference is DistanceReference.SURFACE
    assert field.triangle is None  # not stored
    np.testing.assert_array_equal(field.values_m, run.analysis.field.values_m)
    # The hot spots of the stored field are those of the analysis.
    assert find_hot_spots(field).to_provenance() == (
        find_hot_spots(run.analysis.field).to_provenance()
    )
    # Analyses stored before the exact distance.
    for version in ("1", "2", "3", "4"):
        old = load_distance_field(loaded, record.model_copy(update={"version": version}))
        assert old.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
