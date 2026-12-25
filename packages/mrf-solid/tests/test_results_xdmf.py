"""Tests of the XDMF description: the reader of VTK finds every value at its cell and time.

ParaView has the same reader. Every material and value here is fictitious.
"""

import errno
import hashlib
import math
import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import h5py
import numpy as np
import pytest
from numpy.typing import NDArray
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonExecutionModel import vtkStreamingDemandDrivenPipeline
from vtkmodules.vtkIOXdmf2 import vtkXdmfReader

from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    CorruptedResultsFileError,
    OutputState,
    SolidificationResult,
    TimeStepRecord,
    load_solidification_result,
    results_file,
    save_solidification_result,
    save_xdmf_description,
)

SHAPE = (2, 3, 4)
ORIGIN_M = (-0.1, 0.2, 0.3)
SPACING_M = (0.01, 0.02, 0.04)
TIMES_S = (0.0, 0.1 + 0.2, 750.5)
METAL, SAND = 1, 200  # an unsigned byte
NOT_FOR_XDMF = [
    "odlew żółty.h5",
    "细胞.h5",
    " a.h5",
    "a\n.h5",
    "a&b.h5",
    "a.h5 ",
    "a.hdf5",
    "core",
    "File",
]
if os.name != "nt":  # Windows reads these two as a path
    NOT_FOR_XDMF += ["a:b.h5", "a\\b.h5"]


def frozen(values: Any) -> NDArray[np.float64]:
    array = np.array(values, dtype=np.float64)
    array.setflags(write=False)
    return array


def a_result(*, fraction: bool = True) -> SolidificationResult:
    """Fictitious values that name their cell: 100 i + 10 j + k; another count for each axis."""
    i, j, k = np.indices(SHAPE)
    cell = 100.0 * i + 10.0 * j + k
    ids = np.full(SHAPE, METAL, dtype=np.uint8)
    ids[1, 2, 0] = SAND
    metal = ids == METAL
    return SolidificationResult(
        domain=MaterialDomain(
            ids,
            ORIGIN_M,
            SPACING_M,
            MaterialTable(
                (
                    MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),
                    MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
                )
            ),
        ),
        outputs=tuple(
            OutputState(
                time_s=time_s,
                temperature_k=frozen(1000.0 * (n + 1) + cell),
                solid_fraction=frozen(np.where(metal, cell / 1000.0 + n, math.nan))
                if fraction
                else None,
                stored_heat_change_j=0.0,
                outer_heat_j=0.0,
            )
            for n, time_s in enumerate(TIMES_S)
        ),
        liquidus_time_s=frozen(np.where(metal, cell + 0.25, math.nan)),
        solidification_time_s=frozen(np.where(metal, cell + 0.5, math.nan)),
        remelted_cells=0,
        thermocouples=(),
        time_step=TimeStepRecord(0.5, 1.0, 0.5, "fictitious_alloy", 15),
        end_time_s=TIMES_S[-1],
        assumptions=(),
        warnings=(),
        source_keys=(),
        provenance={},
    )


@pytest.fixture
def results(tmp_path: Path) -> Path:
    path = tmp_path / "results.h5"
    save_solidification_result(a_result(), path)
    return path


def seen_by_vtk(path: Path) -> Iterator[tuple[float, dict[str, NDArray[Any]]]]:
    """For every time the fields by name, each value put where VTK draws its cell."""
    reader = vtkXdmfReader()
    reader.SetFileName(str(path))
    reader.UpdateInformation()
    steps = reader.GetOutputInformation(0).Get(vtkStreamingDemandDrivenPipeline.TIME_STEPS())
    for time_s in steps:
        reader.UpdateTimeStep(time_s)
        data = reader.GetOutputDataObject(0)
        while data.IsA("vtkMultiBlockDataSet"):
            data = data.GetBlock(0)
        assert data.GetNumberOfCells() == math.prod(SHAPE)
        cells = []
        for number in range(data.GetNumberOfCells()):
            bounds = np.reshape(data.GetCell(number).GetBounds(), (3, 2))
            np.testing.assert_allclose(np.diff(bounds)[:, 0], SPACING_M)
            position = (bounds.mean(axis=1) - ORIGIN_M) / SPACING_M - 0.5
            np.testing.assert_allclose(position, position.round(), atol=1e-9)
            cells.append(position.round().astype(int))
        found = {}
        arrays = data.GetCellData()
        for index in range(arrays.GetNumberOfArrays()):
            values = np.full(SHAPE, -1.0)
            values[tuple(np.transpose(cells))] = vtk_to_numpy(  # type: ignore[no-untyped-call]
                arrays.GetArray(index)
            )
            found[arrays.GetArrayName(index)] = values
        yield time_s, found


@pytest.mark.parametrize("fraction", [True, False])
def test_vtk_finds_every_value_at_its_cell_and_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fraction: bool
) -> None:
    folder = tmp_path / ("odlewy żółte 细胞" if os.name == "nt" else "odlewy żółte: 细胞")
    folder.mkdir()
    given = a_result(fraction=fraction)
    save_solidification_result(given, folder / "run 1.h5")
    path = save_xdmf_description(folder / "run 1.h5")
    assert path == folder / "run 1.h5.xdmf"
    monkeypatch.chdir(tmp_path)  # the reference does not depend on the current folder
    seen = list(seen_by_vtk(path))
    assert [time_s for time_s, _ in seen] == list(TIMES_S)
    for (_, fields), state in zip(seen, given.outputs, strict=True):
        expected = {
            "temperature_k": state.temperature_k,
            "material_ids": given.domain.material_ids,
            "liquidus_time_s": given.liquidus_time_s,
            "solidification_time_s": given.solidification_time_s,
        }
        if state.solid_fraction is not None:
            expected["solid_fraction"] = state.solid_fraction
        assert fields.keys() == expected.keys()
        for name, values in expected.items():
            np.testing.assert_array_equal(fields[name], values, err_msg=name)
    last = seen[2][1]
    assert last["temperature_k"][1, 2, 3] == 3123.0
    assert last["material_ids"][1, 2, 0] == SAND


def test_every_field_has_the_unit_of_its_dataset(results: Path) -> None:
    root = ElementTree.parse(save_xdmf_description(results)).getroot()
    grids = root.findall("Domain/Grid/Grid")
    assert len(grids) == len(TIMES_S)
    for grid in grids:
        units = {}
        for attribute in grid.findall("Attribute"):
            information = attribute.find("Information")
            assert information is not None
            assert information.get("Name") == "units"
            units[attribute.get("Name")] = information.get("Value")
        assert units == {
            "material_ids": "1",
            "temperature_k": "K",
            "solid_fraction": "1",
            "liquidus_time_s": "s",
            "solidification_time_s": "s",
        }


@pytest.mark.parametrize("name", ["(1) run.h5", "-a+b.h5", "core.h5", "a_b..h5"])
def test_vtk_follows_the_names_that_are_allowed(tmp_path: Path, name: str) -> None:
    save_solidification_result(a_result(), tmp_path / name)
    _, (_, fields), _ = seen_by_vtk(save_xdmf_description(tmp_path / name))
    assert fields["temperature_k"][1, 2, 3] == 2123.0


@pytest.mark.parametrize("name", NOT_FOR_XDMF)
def test_a_name_that_viewers_cannot_follow_is_refused(tmp_path: Path, name: str) -> None:
    """With such a name VTK shows wrong values and no error, so there must be no description."""
    with pytest.raises(ValueError, match="rename it"):
        save_xdmf_description(tmp_path / name)
    assert list(tmp_path.iterdir()) == []


def test_the_results_file_is_never_touched(results: Path) -> None:
    before = results.read_bytes()
    save_xdmf_description(results)
    assert results.read_bytes() == before
    # A results file that has the name of the description stays as well.
    other = results.with_name("results.h5.xdmf")
    other.unlink()
    save_solidification_result(a_result(fraction=False), other)
    content = other.read_bytes()
    with pytest.raises(FileExistsError, match="not a description"):
        save_xdmf_description(results)
    assert other.read_bytes() == content
    assert sorted(path.name for path in results.parent.iterdir()) == [
        "results.h5",
        "results.h5.xdmf",
    ]


def test_a_file_of_somebody_else_is_not_replaced(results: Path) -> None:
    for content in (b"my notes", b"", b"<?xml version='1.0' encoding='utf-8'?>\n<svg />"):
        target = results.with_name("results.h5.xdmf")
        target.write_bytes(content)
        with pytest.raises(FileExistsError, match="not a description"):
            save_xdmf_description(results)
        assert target.read_bytes() == content


@pytest.mark.skipif(os.name == "nt", reason="a backslash separates folders on Windows")
def test_a_folder_that_viewers_cannot_follow_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "a\\b"
    folder.mkdir()
    save_solidification_result(a_result(), folder / "results.h5")
    monkeypatch.chdir(folder)
    for path in (folder / "results.h5", Path("results.h5"), folder / ".." / "results.h5"):
        with pytest.raises(ValueError, match="backslash"):
            save_xdmf_description(path)
    assert [path.name for path in folder.iterdir()] == ["results.h5"]


def test_a_folder_or_link_is_not_replaced(results: Path) -> None:
    target = results.with_name("results.h5.xdmf")
    target.mkdir()
    with pytest.raises(FileExistsError, match="not an ordinary file"):
        save_xdmf_description(results)
    target.rmdir()
    if os.name != "nt":
        target.symlink_to(results)
        with pytest.raises(FileExistsError, match="not an ordinary file"):
            save_xdmf_description(results)
        assert target.is_symlink()


@pytest.mark.parametrize("content", [None, b"", b"<Xdmf>", b"\xff" * 100])
def test_results_load_whatever_the_description_is(results: Path, content: bytes | None) -> None:
    path = save_xdmf_description(results)
    if content is None:
        path.unlink()
    else:
        path.write_bytes(content)
    assert load_solidification_result(results).outputs[1].temperature_k[1, 2, 3] == 2123.0


def test_an_older_description_is_replaced(results: Path) -> None:
    first = save_xdmf_description(results).read_bytes()
    given = a_result()
    shorter = replace(given, outputs=given.outputs[::2])
    save_solidification_result(shorter, results)
    path = save_xdmf_description(results)
    assert path.read_bytes() != first
    assert [time_s for time_s, _ in seen_by_vtk(path)] == [0.0, 750.5]


def test_a_failed_write_keeps_the_older_description(
    results: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = save_xdmf_description(results)
    before = path.read_bytes()

    def fail(*_: object) -> None:
        raise PermissionError(errno.EACCES, "no", "temporary")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(PermissionError, match="cannot save the XDMF description: no") as raised:
        save_xdmf_description(results)
    assert raised.value.filename == str(path)
    assert path.read_bytes() == before
    assert len(list(results.parent.iterdir())) == 2


def test_a_run_above_the_limit_of_the_loader_gets_a_description(
    results: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No field is read, so the memory that one needs does not matter."""
    monkeypatch.setattr(results_file, "DEFAULT_MAX_RESULTS_BYTES", 1)
    assert save_xdmf_description(results).is_file()


def test_a_missing_or_damaged_results_file_gets_no_description(results: Path) -> None:
    with pytest.raises(FileNotFoundError):
        save_xdmf_description(results.with_name("other.h5"))
    for name, value in (
        ("spacing_m", math.inf),
        ("spacing_m", 0.0),
        ("origin_m", math.nan),
        ("output_time_s", 9.0),
    ):
        save_solidification_result(a_result(), results)
        with h5py.File(results, "r+") as file:
            file[name][0] = value
            digest = hashlib.sha256(file[name][()].tobytes()).hexdigest()
            file[name].attrs["sha256"] = np.bytes_(digest)
        with pytest.raises(CorruptedResultsFileError, match=f"{name} must be"):
            save_xdmf_description(results)
    results.write_bytes(results.read_bytes()[:3000])
    with pytest.raises(CorruptedResultsFileError):
        save_xdmf_description(results)
    assert [path.name for path in results.parent.iterdir()] == ["results.h5"]
