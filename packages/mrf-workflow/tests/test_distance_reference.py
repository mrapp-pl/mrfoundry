"""What a stored distance field is measured to (issue #1067). Fictitious solids only."""

from __future__ import annotations

import dataclasses
import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray
from scipy import ndimage
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.edt_field import DistanceReference
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY
from mrfoundry.project import LoadedProject, load_project
from mrfoundry.workflow import (
    analyze_casting_model,
    analyze_hot_spots,
    create_project_from_import,
    import_casting_model,
    load_distance_field,
    run_distance_analysis,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
REGISTRY = ReaderRegistry([StlReader()])


def test_the_analysis_of_a_casting_measures_to_its_surface() -> None:
    # A cube of 0.1 m with 10 voxels: the deepest centers are half a voxel off the middle, where
    # the largest sphere is.
    analysis = analyze_casting_model(t0.cube(0.1).mesh, spacing_m=0.01).analysis
    assert analysis.field.reference is DistanceReference.SURFACE
    assert analysis.sampled_max_distance_m == pytest.approx(0.045)
    assert analysis.max_distance_m == pytest.approx(0.05, abs=1e-5)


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
    # The hot spots of the stored field are those of the analysis, given the same mesh.
    assert field.surface_mesh is None
    field = dataclasses.replace(field, surface_mesh=run.analysis.field.surface_mesh)
    assert find_hot_spots(field).to_provenance() == (
        find_hot_spots(run.analysis.field).to_provenance()
    )
    assert loaded.provenance.steps[-1].parameters["distance_reference"] == "surface"
    # Analyses stored before the exact distance.
    for version in ("1", "2", "3", "4"):
        old = load_distance_field(loaded, record.model_copy(update={"version": version}))
        assert old.reference is DistanceReference.OUTSIDE_VOXEL_CENTER


def test_the_hot_spots_of_a_stored_field_keep_a_tilted_casting_in_one_piece(
    tmp_path: Path,
) -> None:
    """Issue #2190: a corner voxel without a face link to the rest belongs to the casting; the
    mesh given to the hot spot step says so for a stored field as for a fresh one."""
    solid = t0.cube(0.04).mesh.to_trimesh()
    rotation = Rotation.from_euler("xyz", (-18, -4, -146), degrees=True)
    solid.vertices = rotation.apply(np.asarray(solid.vertices))
    stl = tmp_path / "cube.stl"
    solid.export(stl, file_type="stl")
    project = tmp_path / "cube.mrcast"
    imported = import_casting_model(stl, "m", registry=REGISTRY, now=NOW)
    create_project_from_import(imported, project, now=NOW)
    run = run_distance_analysis(project, spacing_m=0.002, registry=REGISTRY, now=NOW)
    loaded = load_project(project)
    stored = load_distance_field(loaded, loaded.project.analyses[0])
    assert ndimage.label(stored.grid.mask)[1] > 1

    zones = analyze_hot_spots(stored, imported.mesh)
    assert len(zones.zones) == 1
    fresh = analyze_hot_spots(run.analysis.field, imported.mesh)
    assert zones.to_provenance()["body_rule"] == "surface_mesh"
    assert zones.hot_spots.to_provenance() == fresh.hot_spots.to_provenance()
    # The field alone cannot tell.
    assert len(find_hot_spots(stored).hot_spots) > 1


def test_a_field_of_bodies_that_nearly_touch_is_read_back_as_such(tmp_path: Path) -> None:
    """Two plates with a slit of 0.1 mm, far below a voxel (``mrfoundry.mesh.shell_gaps``)."""
    plates = [
        t0.boxes_union_mesh([((0.0, 0.0, low), (0.12, 0.1, low + 0.02))]) for low in (0.0, 0.0201)
    ]
    stl = tmp_path / "plates.stl"
    trimesh.util.concatenate(plates).export(stl, file_type="stl")  # type: ignore[no-untyped-call]
    project = tmp_path / "plates.mrcast"
    create_project_from_import(
        import_casting_model(stl, "m", registry=REGISTRY, now=NOW), project, now=NOW
    )
    run = run_distance_analysis(project, spacing_m=0.004, registry=REGISTRY, now=NOW)
    assert run.analysis.field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    loaded = load_project(project)
    record = loaded.project.analyses[0]
    assert loaded.provenance.steps[-1].parameters["distance_reference"] == "outside_voxel_center"
    (stored,) = [w for w in record.warnings if w.quantity == NEAR_BODIES_QUANTITY]
    assert "nearly touch, 1 pair (0 joined by the grid, 1 kept apart): 0.1 mm" in stored.message
    field = load_distance_field(loaded, record)
    assert field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    np.testing.assert_array_equal(field.values_m, run.analysis.field.values_m)


def test_a_file_that_does_not_name_its_reference_is_refused(tmp_path: Path) -> None:
    stl = tmp_path / "cube.stl"
    t0.cube(0.04).mesh.to_trimesh().export(stl, file_type="stl")
    project = tmp_path / "cube.mrcast"
    create_project_from_import(
        import_casting_model(stl, "m", registry=REGISTRY, now=NOW), project, now=NOW
    )
    run_distance_analysis(project, spacing_m=0.004, registry=REGISTRY, now=NOW)
    loaded = load_project(project)
    record = loaded.project.analyses[0]
    assert record.results_file is not None
    with np.load(io.BytesIO(loaded.files[record.results_file])) as data:
        arrays = {name: data[name] for name in data.files}

    def stored(changed: dict[str, NDArray[Any]]) -> LoadedProject:
        buffer = io.BytesIO()
        np.savez(buffer, **changed)  # type: ignore[arg-type]
        files = {**loaded.files, str(record.results_file): buffer.getvalue()}
        return dataclasses.replace(loaded, files=files)

    without = {name: a for name, a in arrays.items() if name != "distance_reference"}
    with pytest.raises(ValueError, match="lacks distance_reference"):
        load_distance_field(stored(without), record)
    # An analysis up to version 4 never had the array.
    old = record.model_copy(update={"version": "4"})
    assert load_distance_field(stored(without), old).reference is (
        DistanceReference.OUTSIDE_VOXEL_CENTER
    )
    with pytest.raises(ValueError, match="nowhere"):
        load_distance_field(stored({**arrays, "distance_reference": np.array(["nowhere"])}), record)
