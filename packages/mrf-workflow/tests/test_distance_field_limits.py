"""Tests for the bounded read of the stored distance field and its checks against the record."""

import dataclasses
import io
import tracemalloc
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import AnalysisRecord, LoadedProject, load_project
from mrfoundry.workflow import (
    create_project_from_import,
    import_casting_model,
    load_distance_field,
    read_distance_field,
    run_distance_analysis,
)

STL_ONLY = ReaderRegistry([StlReader()])
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
MM_PER_M = 1000.0
# A forged member declares 64 MiB of float32, far above the small recorded grid.
FORGED_VALUES = 16 * 1024 * 1024
# The bounded read must stay far below the declared size; the real read allocates all of it.
PEAK_LIMIT_BYTES = 1024 * 1024


def _stored_analysis(tmp_path: Path) -> tuple[LoadedProject, AnalysisRecord]:
    stl = tmp_path / "plate.stl"
    mesh = t0.plate(0.01, 0.06, 0.04).mesh.to_trimesh()
    mesh.vertices = mesh.vertices * MM_PER_M
    mesh.export(stl, file_type="stl")
    project = tmp_path / "plate.mrcast"
    create_project_from_import(
        import_casting_model(stl, "mm", registry=STL_ONLY, now=NOW), project, now=NOW
    )
    run_distance_analysis(project, registry=STL_ONLY, now=NOW)
    loaded = load_project(project)
    return loaded, loaded.project.analyses[0]


def _npz(distance: np.ndarray, record: AnalysisRecord, *, compress: bool = True) -> bytes:
    buffer = io.BytesIO()
    saver = np.savez_compressed if compress else np.savez
    saver(
        buffer,
        distance_m=distance,
        origin_m=np.zeros(3),
        spacing_m=np.asarray(record.spacing_m, dtype=np.float64),
    )
    return buffer.getvalue()


def _with_file(loaded: LoadedProject, record: AnalysisRecord, data: bytes) -> LoadedProject:
    assert record.results_file is not None
    return dataclasses.replace(loaded, files={**loaded.files, record.results_file: data})


def _stored_distance(loaded: LoadedProject, record: AnalysisRecord) -> np.ndarray:
    distance = read_distance_field(loaded, record)["distance_m"]
    assert isinstance(distance, np.ndarray)
    return distance.copy()


def test_member_declaring_more_than_the_grid_is_refused_without_allocating(
    tmp_path: Path,
) -> None:
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    forged = io.BytesIO()
    with (
        zipfile.ZipFile(forged, "w", zipfile.ZIP_DEFLATED) as archive,
        archive.open("distance_m.npy", "w", force_zip64=True) as handle,
    ):
        np.lib.format.write_array(handle, np.zeros(FORGED_VALUES, dtype=np.float32))
    data = forged.getvalue()
    assert len(data) < 200_000  # a small file that declares 64 MiB
    forged_loaded = _with_file(loaded, record, data)

    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match=record.results_file):
            read_distance_field(forged_loaded, record)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    print(f"tracemalloc peak of the refused read: {peak} bytes")
    assert peak < PEAK_LIMIT_BYTES
    with pytest.raises(ValueError, match=record.results_file):
        load_distance_field(forged_loaded, record)


def test_extra_members_are_refused(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    buffer = io.BytesIO(loaded.files[record.results_file])
    with zipfile.ZipFile(buffer, "a") as archive:
        archive.writestr("extra.npy", b"x")
    with pytest.raises(ValueError, match="members"):
        read_distance_field(_with_file(loaded, record, buffer.getvalue()), record)


def test_record_without_a_valid_shape_is_refused(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    broken = record.model_copy(update={"grid": {**record.grid, "shape": None}})
    with pytest.raises(ValueError, match="grid shape"):
        read_distance_field(loaded, broken)


def test_spacing_different_from_the_record_is_refused(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    distance = _stored_distance(loaded, record)
    coarser = record.model_copy(update={"spacing_m": tuple(2 * s for s in record.spacing_m)})
    with pytest.raises(ValueError, match="spacing"):
        load_distance_field(loaded, coarser)
    assert load_distance_field(loaded, record).values_m.shape == distance.shape


def test_nan_distance_is_refused(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    distance = _stored_distance(loaded, record)
    distance[0, 0, 0] = np.nan
    bad = _with_file(loaded, record, _npz(distance, record))
    with pytest.raises(ValueError, match="finite"):
        load_distance_field(bad, record)


def test_negative_distance_is_refused(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    distance = _stored_distance(loaded, record)
    distance[0, 0, 0] = -1e-3
    bad = _with_file(loaded, record, _npz(distance, record))
    with pytest.raises(ValueError, match="non-negative"):
        load_distance_field(bad, record)


def test_truncated_npz_raises_value_error_naming_the_file(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    data = loaded.files[record.results_file]
    for cut in (len(data) // 2, len(data) - 10):
        truncated = _with_file(loaded, record, data[:cut])
        with pytest.raises(ValueError, match=record.results_file):
            load_distance_field(truncated, record)


def test_member_cut_inside_its_data_raises_value_error(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    data = bytearray(loaded.files[record.results_file])
    # Corrupt the compressed bytes of the first member, keeping the zip directory intact.
    data[60:120] = bytes(60)
    with pytest.raises(ValueError, match=record.results_file):
        read_distance_field(_with_file(loaded, record, bytes(data)), record)
