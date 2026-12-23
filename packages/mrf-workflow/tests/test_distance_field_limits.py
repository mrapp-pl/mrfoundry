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


def _npz(distance: np.ndarray, record: AnalysisRecord, *, shift_m: float = 0.0) -> bytes:
    buffer = io.BytesIO()
    np.savez_compressed(
        buffer,
        distance_m=distance,
        origin_m=np.asarray(record.grid["origin_m"], dtype=np.float64) + shift_m,
        spacing_m=np.asarray(record.spacing_m, dtype=np.float64),
    )
    return buffer.getvalue()


def _header(descr: str, shape: str) -> bytes:
    """A version 1.0 ``.npy`` header with the given source text for the type and the shape."""
    text = f"{{'descr': {descr}, 'fortran_order': False, 'shape': {shape}, }}\n".encode()
    return b"\x93NUMPY\x01\x00" + len(text).to_bytes(2, "little") + text


def _with_member(data: bytes, content: bytes, member: str = "distance_m.npy") -> bytes:
    """The archive ``data`` with the content of one member replaced."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as source,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for name in source.namelist():
            target.writestr(name, content if name == member else source.read(name))
    return buffer.getvalue()


def _peak_of_the_refused_load(loaded: LoadedProject, record: AnalysisRecord) -> int:
    """Peak traced memory of a load that must fail with a ``ValueError`` naming the file."""
    assert record.results_file is not None
    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match=record.results_file):
            load_distance_field(loaded, record)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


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

    assert _peak_of_the_refused_load(forged_loaded, record) < PEAK_LIMIT_BYTES
    with pytest.raises(ValueError, match=record.results_file):
        read_distance_field(forged_loaded, record)


def test_other_members_are_not_read(tmp_path: Path) -> None:
    """The format lets another version add arrays; a loader reads only the three it knows."""
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    buffer = io.BytesIO(loaded.files[record.results_file])
    with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("extra.npy", b"not an array")
        # np.load would return this one for the key "distance_m".
        archive.writestr("distance_m", b"not an array")
    extended = _with_file(loaded, record, buffer.getvalue())
    assert set(read_distance_field(extended, record)) == {"distance_m", "origin_m", "spacing_m"}
    np.testing.assert_array_equal(
        load_distance_field(extended, record).values_m, load_distance_field(loaded, record).values_m
    )


def test_missing_array_is_refused(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    buffer = io.BytesIO()
    np.savez_compressed(buffer, distance_m=_stored_distance(loaded, record))
    bad = _with_file(loaded, record, buffer.getvalue())
    with pytest.raises(ValueError, match=rf"{record.results_file} lacks origin_m, spacing_m"):
        load_distance_field(bad, record)


def test_column_order_is_refused(tmp_path: Path) -> None:
    """Row-order values under a column-order flag keep the maximum and the count."""
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    data = loaded.files[record.results_file]
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        content = archive.read("distance_m.npy")
    flipped = content.replace(b"'fortran_order': False", b"'fortran_order': True ")
    assert flipped != content
    bad = _with_file(loaded, record, _with_member(data, flipped))
    with pytest.raises(ValueError, match=rf"{record.results_file}.*column order"):
        load_distance_field(bad, record)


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


@pytest.mark.parametrize("member", ["distance_m.npy", "origin_m.npy", "spacing_m.npy"])
@pytest.mark.parametrize("shape", [f"({FORGED_VALUES},)", "(1099511627776,)"])
def test_header_declaring_more_than_the_member_holds_is_refused_without_allocating(
    tmp_path: Path, member: str, shape: str
) -> None:
    """``np.load`` allocates the shape of the header, whatever the size of the member."""
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    data = _with_member(
        loaded.files[record.results_file], _header("'<f4'", shape) + bytes(16), member
    )
    forged = _with_file(loaded, record, data)
    assert _peak_of_the_refused_load(forged, record) < PEAK_LIMIT_BYTES


def test_npy_file_in_front_of_the_archive_is_refused_without_allocating(tmp_path: Path) -> None:
    """``np.load`` would read the leading ``.npy``, not the members of the archive."""
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    data = _header("'<f4'", f"({FORGED_VALUES},)") + loaded.files[record.results_file]
    forged = _with_file(loaded, record, data)
    assert _peak_of_the_refused_load(forged, record) < PEAK_LIMIT_BYTES


@pytest.mark.parametrize("dtype", [np.float64, np.int32, ">f4"])
def test_distance_of_another_type_is_refused(tmp_path: Path, dtype: object) -> None:
    loaded, record = _stored_analysis(tmp_path)
    distance = _stored_distance(loaded, record).astype(np.dtype(dtype))  # type: ignore[call-overload]
    bad = _with_file(loaded, record, _npz(distance, record))
    with pytest.raises(ValueError, match=rf"{record.results_file}.*type"):
        load_distance_field(bad, record)


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"not an array", id="no-magic"),
        pytest.param(b"\x93NUMPY\x09\x00" + bytes(64), id="unknown-version"),
        pytest.param(_header("'<f4'", "(5, 5, 5"), id="open-bracket"),  # TokenError
        pytest.param(_header("'<f4", "(5, 5, 5)"), id="open-string"),
        pytest.param(_header("()", "(5, 5, 5)"), id="empty-type"),  # IndexError
        pytest.param(_header("'<f4'", "-" * 900 + "1"), id="deep"),
        pytest.param(_header("'<f4'", "(5, 5, 5)")[:20], id="cut"),
    ],
)
def test_damaged_npy_header_raises_value_error_naming_the_file(
    tmp_path: Path, content: bytes
) -> None:
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    data = _with_member(loaded.files[record.results_file], content)
    with pytest.raises(ValueError, match=rf"{record.results_file}.*header"):
        load_distance_field(_with_file(loaded, record, data), record)


def test_member_with_fewer_values_than_its_header_is_refused(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    data = loaded.files[record.results_file]
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        content = archive.read("distance_m.npy")
    bad = _with_file(loaded, record, _with_member(data, content[:-4]))
    with pytest.raises(ValueError, match=rf"{record.results_file}.*bytes"):
        load_distance_field(bad, record)


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA, 99])
def test_unsupported_compression_method_is_refused(tmp_path: Path, method: int) -> None:
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    data = bytearray(loaded.files[record.results_file])
    # The method is at byte 8 of the local header and byte 10 of the directory entry.
    data[8:10] = method.to_bytes(2, "little")
    entry = data.index(b"PK\x01\x02")
    data[entry + 10 : entry + 12] = method.to_bytes(2, "little")
    with pytest.raises(ValueError, match=rf"{record.results_file}.*compression method"):
        load_distance_field(_with_file(loaded, record, bytes(data)), record)


def test_encrypted_member_raises_value_error(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    assert record.results_file is not None
    data = bytearray(loaded.files[record.results_file])
    data[6] |= 1  # the flag bits: zipfile raises RuntimeError
    data[data.index(b"PK\x01\x02") + 8] |= 1
    with pytest.raises(ValueError, match=record.results_file):
        load_distance_field(_with_file(loaded, record, bytes(data)), record)


@pytest.mark.parametrize("factor", [3.0, 1000.0, 1.0 / 3.0, 1.000001])
def test_scaled_distances_are_refused(tmp_path: Path, factor: float) -> None:
    loaded, record = _stored_analysis(tmp_path)
    distance = _stored_distance(loaded, record) * np.float32(factor)
    bad = _with_file(loaded, record, _npz(distance, record))
    with pytest.raises(ValueError, match=rf"{record.results_file}.*largest distance"):
        load_distance_field(bad, record)


@pytest.mark.parametrize("shift_m", [1.0, 1e-6])
def test_shifted_origin_is_refused(tmp_path: Path, shift_m: float) -> None:
    loaded, record = _stored_analysis(tmp_path)
    distance = _stored_distance(loaded, record)
    bad = _with_file(loaded, record, _npz(distance, record, shift_m=shift_m))
    with pytest.raises(ValueError, match=rf"{record.results_file}.*origin"):
        load_distance_field(bad, record)


def test_other_number_of_voxels_inside_is_refused(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    distance = _stored_distance(loaded, record)
    inside = np.argwhere((distance > 0.0) & (distance < distance.max()))
    distance[tuple(inside[0])] = 0.0
    bad = _with_file(loaded, record, _npz(distance, record))
    with pytest.raises(ValueError, match=rf"{record.results_file}.*voxels inside"):
        load_distance_field(bad, record)


def test_not_finite_origin_is_refused_when_the_record_has_none(tmp_path: Path) -> None:
    loaded, record = _stored_analysis(tmp_path)
    distance = _stored_distance(loaded, record)
    bad = _with_file(loaded, record, _npz(distance, record, shift_m=np.nan))
    bare = record.model_copy(update={"grid": {"shape": record.grid["shape"]}})
    with pytest.raises(ValueError, match=rf"{record.results_file}.*finite"):
        load_distance_field(bad, bare)
    # A record without the origin and the number of voxels inside is still readable.
    assert load_distance_field(loaded, bare).values_m.shape == distance.shape


def test_project_of_schema_2_still_loads() -> None:
    """A real file of an older version: the exact comparisons hold for it."""
    stored = Path(__file__).parents[2] / "mrf-project/tests/data/v2_with_analysis.mrcast"
    loaded = load_project(stored)
    record = loaded.project.analyses[0]
    field = load_distance_field(loaded, record)
    assert field.max_m == record.max_distance_m
    assert field.grid.inside_count == record.grid["inside_cells"]
