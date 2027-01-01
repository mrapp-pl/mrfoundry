"""Tests for the ``.vti`` export of a stored distance field."""

import errno
import io
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PurePath

import numpy as np
import pytest
import pyvista as pv
from vtkmodules.vtkIOXML import vtkXMLImageDataWriter

from mrfoundry.app import field_export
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
        grid={"shape": list(values.shape)},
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


def _suffix_on_3_14(path: PurePath) -> str:
    """The suffix as Python 3.14 documents it: leading dots are ignored."""
    _, dot, last = path.name.lstrip(".").rpartition(".")
    return dot + last if dot else ""


@pytest.mark.parametrize("pathlib_rules", ["as installed", "as on 3.14"])
def test_the_suffix_is_read_the_same_way_on_every_python_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pathlib_rules: str
) -> None:
    if pathlib_rules == "as on 3.14":
        monkeypatch.setattr(PurePath, "suffix", property(_suffix_on_3_14))
    loaded, record = _stored(_values())
    reference = export_distance_field_vti(loaded, record, tmp_path / "field.vti").read_bytes()
    for name in ("..vti", "..VTI", "...vti"):
        target = tmp_path / name
        assert export_distance_field_vti(loaded, record, target) == target
        assert target.read_bytes() == reference
    # Just the suffix, or a dot at the end: refused on every version.
    for name in (".vti", "field.vti."):
        with pytest.raises(ValueError, match=r"must end in \.vti"):
            export_distance_field_vti(loaded, record, tmp_path / name)


def test_analysis_without_results_file_is_refused(tmp_path: Path) -> None:
    loaded, record = _stored(_values())
    bare = record.model_copy(update={"results_file": None})
    with pytest.raises(ValueError, match="no results file"):
        export_distance_field_vti(loaded, bare, tmp_path / "field.vti")
    assert not (tmp_path / "field.vti").exists()


def test_content_is_what_pyvista_saves(tmp_path: Path) -> None:
    loaded, record = _stored(_values())
    target = export_distance_field_vti(loaded, record, tmp_path / "field.vti")
    saved = tmp_path / "saved.vti"
    pv.read(target).save(saved)
    assert target.read_bytes() == saved.read_bytes()


def test_a_target_that_is_a_folder_is_an_error_naming_it(tmp_path: Path) -> None:
    loaded, record = _stored(_values())
    target = tmp_path / "field.vti"
    target.mkdir()
    with pytest.raises(IsADirectoryError, match="it is a folder") as caught:
        export_distance_field_vti(loaded, record, target)
    assert caught.value.filename == str(target)
    assert list(tmp_path.iterdir()) == [target]
    assert list(target.iterdir()) == []


@pytest.mark.parametrize("below", [(), ("deeper",)])
def test_a_folder_path_that_is_a_file_is_an_error_naming_the_output(
    tmp_path: Path, below: tuple[str, ...]
) -> None:
    loaded, record = _stored(_values())
    blocker = tmp_path / "out"
    blocker.write_bytes(b"old")
    target = blocker.joinpath(*below, "field.vti")
    with pytest.raises(OSError, match="folder") as caught:
        export_distance_field_vti(loaded, record, target)
    assert not isinstance(caught.value, FileExistsError)
    assert caught.value.filename == str(target)
    assert blocker.read_bytes() == b"old"


@contextmanager
def _file_size_limit(size_bytes: int) -> Iterator[None]:
    """Let the operating system stop every write of this process past ``size_bytes``."""
    if sys.platform == "win32":
        pytest.skip("Windows has no file size limit for a process")
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size_bytes, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


def test_a_write_the_system_stops_keeps_the_old_file(tmp_path: Path) -> None:
    # Random values do not compress, so the file is far larger than the limit.
    values = np.random.default_rng(0).random((40, 40, 40), dtype=np.float32)
    loaded, record = _stored(values)
    target = tmp_path / "field.vti"
    target.write_bytes(b"old")
    with pytest.raises(OSError, match=os.strerror(errno.EFBIG)) as caught, _file_size_limit(8192):
        export_distance_field_vti(loaded, record, target)
    assert caught.value.errno == errno.EFBIG
    assert caught.value.filename == str(target)
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


def test_a_full_disk_after_the_write_started_keeps_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loaded, record = _stored(_values())
    target = tmp_path / "field.vti"
    target.write_bytes(b"old")

    def full(_fd: int) -> None:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError, match=os.strerror(errno.ENOSPC)) as caught:
        export_distance_field_vti(loaded, record, target)
    assert caught.value.errno == errno.ENOSPC
    assert caught.value.filename == str(target)
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


class _CutOffWriter(vtkXMLImageDataWriter):
    def GetOutputString(self) -> str:
        return str(super().GetOutputString())[:-20]


class _FailedWriter(vtkXMLImageDataWriter):
    def Write(self) -> int:
        super().Write()
        return 0


class _ErrorCodeWriter(vtkXMLImageDataWriter):
    def GetErrorCode(self) -> int:
        return errno.ENOSPC


@pytest.mark.parametrize("writer", [_CutOffWriter, _FailedWriter, _ErrorCodeWriter])
def test_incomplete_vtk_output_is_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writer: type[vtkXMLImageDataWriter]
) -> None:
    loaded, record = _stored(_values())
    target = tmp_path / "field.vti"
    target.write_bytes(b"old")
    monkeypatch.setattr(field_export, "vtkXMLImageDataWriter", writer)
    with pytest.raises(OSError, match="complete image") as caught:
        export_distance_field_vti(loaded, record, target)
    assert caught.value.filename == str(target)
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]
