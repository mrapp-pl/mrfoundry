"""Tests of the results file: nothing is lost, and no file can do harm.

Every material and value here is fictitious. None of it is real material data and none of it may
be copied into data/materials.
"""

import errno
import hashlib
import io
import json
import math
import os
import random
import re
import struct
import subprocess
import sys
import textwrap
import traceback
import tracemalloc
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import fields, replace
from functools import partial
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh import (
    Alignment,
    MaterialCategory,
    MaterialDomain,
    MaterialEntry,
    MaterialTable,
    PlanePlacement,
    ReferencePlane,
)
from mrfoundry.solid import (
    CorruptedResultsFileError,
    InstantFill,
    NewerResultsVersionError,
    OutputState,
    ResultsFileError,
    ResultsFileTooLargeError,
    RunSettings,
    SolidificationResult,
    Thermocouple,
    ThermocoupleRecord,
    TimeStepRecord,
    UnsupportedResultsVersionError,
    load_solidification_result,
    results_file,
    save_solidification_result,
    simulate_solidification,
)

type Array = NDArray[Any]
type Change = Callable[[h5py.File], None]

NAN = math.nan
DOCUMENT = "workflow_provenance_json"
METAL, SAND = 1, 7
TABLE = MaterialTable(
    (
        MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
    )
)


def frozen(values: Any) -> Array:
    array = np.array(values, dtype=np.float64)
    array.setflags(write=False)
    return array


def grid(ids: Any = ((0, METAL, METAL, SAND),), **changes: Any) -> MaterialDomain:
    values = np.array(ids, dtype=np.uint8)[..., None]
    given: dict[str, Any] = {
        "origin_m": (-0.1, 1.0 / 3.0, 5e-324),
        "spacing_m": (0.01, 0.02, 0.03),
        "table": TABLE,
        "alignment": Alignment.with_bounding_box(
            ReferencePlane("plan de joint n° 1", "z", 0.1 + 0.2, PlanePlacement.VOXEL_CENTERS)
        ),
        **changes,
    }
    return MaterialDomain(values, **given)


def state(time_s: float, *, fraction: bool = True) -> OutputState:
    """A state on the four cells of :func:`grid`: outside, metal, metal, sand."""
    return OutputState(
        time_s=time_s,
        temperature_k=frozen([[[NAN], [1000.0 - time_s], [0.1 + 0.2], [300.0]]]),
        solid_fraction=frozen([[[NAN], [-0.0], [1.0 / 3.0], [NAN]]]) if fraction else None,
        stored_heat_change_j=-1.0 / 3.0 * time_s,
        outer_heat_j=-0.0,
    )


def curve(name: str, first_k: float) -> ThermocoupleRecord:
    return ThermocoupleRecord(
        name=name,
        position_m=(0.1, 0.2, 1.0 / 3.0),
        cell=(0, 1, 0),
        material="fictitious_alloy",
        interpolated=False,
        time_s=frozen([0.0, 0.7, 1.4, 2.0]),
        temperature_k=frozen([first_k, 900.0, 800.0, 700.0]),
    )


WARNINGS = (
    RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity="cells",
        value=0.0,
        valid_range=ValidityRange(min=1.0, max=math.inf, unit="1"),
        message="too few cells: 细胞 < 1",
    ),
    RuleWarning(code=WarningCode.NON_FINITE, quantity="t", value=-math.inf, message="infinite"),
    RuleWarning(code=WarningCode.LOW_CONFIDENCE, quantity="t", message="no value"),
)


WORKFLOW: dict[str, Any] = {
    "workflow": {"name": "fictitious_workflow", "version": "1"},
    "model_sha256": "0123456789abcdef" * 4,
    "casting_surface_sha256": "f" * 64,
    "pour_temperature": {"value_k": 0.1 + 0.2, "source_keys": ["Fake2000"], "origin": "caller"},
    "mold_temperature": {"value_k": 300.0, "source_keys": [], "origin": "profil 温度"},
    "estimate": {
        "cells": 4,
        "metal_cells": 2,
        "memory_bytes": 10**12,
        "time_step_s": 0.7,
        "time_steps": 3,
        "limiting_material": "fictitious_alloy",
    },
    "bodies": [
        {
            "name": "casting",
            "category": "casting",
            "volume_m3": 0.1 + 0.2,
            "last_solidification_time_s": 1.0 / 3.0,
            "unfinished_volume_m3": 0.0,
        },
        {
            "name": "nadlew 温度",
            "category": "riser",
            "volume_m3": 2.0,
            "last_solidification_time_s": None,
            "unfinished_volume_m3": 1.0,
        },
    ],
}


def result(**changes: Any) -> SolidificationResult:
    """A small result with an awkward value in every place."""
    given: dict[str, Any] = {
        "domain": grid(),
        "outputs": (state(0.0), state(2.0)),
        "liquidus_time_s": frozen([[[NAN], [0.1], [NAN], [NAN]]]),
        "solidification_time_s": frozen([[[NAN], [1.0 / 3.0], [NAN], [NAN]]]),
        "remelted_cells": 1,
        "thermocouples": (curve("Ω 温度 🔥", 1000.0), curve("sand", 300.0)),
        "time_step": TimeStepRecord(0.7, 1.4, 0.5, "fictitious_alloy", 3),
        "end_time_s": 2.0,
        "assumptions": ("The mold is full.", "Nothing moves."),
        "warnings": WARNINGS,
        "source_keys": ("Fixture2000",),
        "provenance": {
            "int": 10**20,
            "float": 1e-320,
            "nested": [{"clé": None}, [], True, "\u2028\x00\\ud800"],
        },
        "workflow_provenance": WORKFLOW,
        **changes,
    }
    return SolidificationResult(**given)


COMPARED_BY_FIELD = (
    SolidificationResult,
    OutputState,
    ThermocoupleRecord,
    MaterialDomain,
    TimeStepRecord,
)


def assert_same(actual: object, expected: object, where: str = "result") -> None:
    """Equal type by type and bit by bit; arrays read-only."""
    assert type(actual) is type(expected), where
    if isinstance(expected, np.ndarray) and isinstance(actual, np.ndarray):
        assert (actual.dtype, actual.shape) == (expected.dtype, expected.shape), where
        assert actual.tobytes() == expected.tobytes(), where
        assert not actual.flags.writeable, where
    elif isinstance(expected, float) and isinstance(actual, float):
        assert struct.pack("<d", actual) == struct.pack("<d", expected), where
    elif isinstance(expected, dict) and isinstance(actual, dict):
        assert list(actual) == list(expected), where
        for key, value in expected.items():
            assert_same(actual[key], value, f"{where}[{key!r}]")
    elif isinstance(expected, list | tuple) and isinstance(actual, list | tuple):
        assert len(actual) == len(expected), where
        for index, (one, other) in enumerate(zip(actual, expected, strict=True)):
            assert_same(one, other, f"{where}[{index}]")
    elif isinstance(expected, COMPARED_BY_FIELD):
        for field in fields(expected):
            one, other = getattr(actual, field.name), getattr(expected, field.name)
            assert_same(one, other, f"{where}.{field.name}")
    else:
        assert actual == expected, where


@pytest.fixture
def saved(tmp_path: Path) -> Path:
    path = tmp_path / "results.h5"
    save_solidification_result(result(), path)
    return path


def in_a_new_process(script: str, *arguments: object) -> subprocess.CompletedProcess[str]:
    """Run ``script`` with the folder of this file and ``arguments`` in ``sys.argv``."""
    command = [sys.executable, "-c", textwrap.dedent(script), Path(__file__).parent, *arguments]
    return subprocess.run(
        [str(part) for part in command], capture_output=True, text=True, timeout=60
    )


# --- round trip ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({}, id="everything"),
        pytest.param(
            {"outputs": (state(0.0, fraction=False), state(2.0, fraction=False))},
            id="no solid fraction",
        ),
        pytest.param({"outputs": (state(2.0),)}, id="one output"),
        pytest.param({"thermocouples": ()}, id="no thermocouples"),
        pytest.param(
            {"warnings": (), "source_keys": (), "assumptions": (), "provenance": {}}, id="empty"
        ),
        pytest.param(
            {"time_step": TimeStepRecord(2.0 / 3.0, math.inf, 0.0, None, 3)}, id="infinite limit"
        ),
        pytest.param({"domain": grid(alignment=Alignment.none())}, id="no alignment"),
        pytest.param({"workflow_provenance": None}, id="no workflow"),
        pytest.param(
            {
                "workflow_provenance": {
                    **WORKFLOW,
                    "model_sha256": None,
                    "estimate": {
                        **WORKFLOW["estimate"],
                        "time_step_s": None,
                        "time_steps": None,
                        "limiting_material": None,
                    },
                }
            },
            id="workflow without a model file",
        ),
        pytest.param({"workflow_provenance": {**WORKFLOW, "bodies": None}}, id="bodies not known"),
    ],
)
def test_a_result_comes_back_bit_for_bit(tmp_path: Path, changes: dict[str, Any]) -> None:
    path = tmp_path / "résultats 温度.h5"
    expected = result(**changes)
    save_solidification_result(expected, path)
    assert_same(load_solidification_result(path), expected)
    assert os.listdir(tmp_path) == [path.name]


def test_random_floats_and_nan_payloads_survive(tmp_path: Path) -> None:
    rng = np.random.default_rng(1)
    shape = (5, 6, 7)
    ids = np.full(shape, METAL, dtype=np.uint8)
    ids[0], ids[1] = 0, SAND
    raw = rng.integers(0, 2**63, shape, dtype=np.int64).view(np.float64)
    finite = np.where(np.isfinite(raw), raw, 1.5)
    # A NaN with a payload of its own must not turn into another NaN.
    odd_nan = np.array([0x7FF8_0000_0000_1234], dtype=np.int64).view(np.float64)[0]
    field = frozen(np.where(ids == 0, odd_nan, finite))
    metal_only = frozen(np.where(ids == METAL, finite, odd_nan))
    end_s = float(np.nextafter(2.0, 3.0))
    begun_s, solid_s = np.sort(end_s * rng.random((2, *shape)), axis=0)
    expected = result(
        domain=MaterialDomain(ids, (0.0, 0.0, 0.0), (0.1, 0.1, 0.1), TABLE),
        outputs=(OutputState(end_s, field, metal_only, *rng.random(2).tolist()),),
        liquidus_time_s=frozen(np.where(ids == METAL, begun_s, odd_nan)),
        solidification_time_s=frozen(np.where(ids == METAL, solid_s, odd_nan)),
        thermocouples=(),
        end_time_s=end_s,
        provenance={"floats": rng.random(500).tolist()},
    )
    path = tmp_path / "results.h5"
    save_solidification_result(expected, path)
    assert_same(load_solidification_result(path), expected)


def test_arrays_that_are_not_contiguous_are_saved(tmp_path: Path) -> None:
    ids = np.full((2, 3), METAL)
    wide = np.arange(24.0).reshape(3, 2, 1, 4) + 300.0
    field = wide[:, :, :, 1].transpose(1, 0, 2)  # strides in another order, and gaps
    assert not field.flags.c_contiguous
    given = result(
        domain=grid(ids),
        outputs=(OutputState(400.0, field, None, 0.0, 0.0),),
        end_time_s=400.0,
        liquidus_time_s=field,
        solidification_time_s=field,
        thermocouples=(),
    )
    save_solidification_result(given, tmp_path / "results.h5")
    loaded = load_solidification_result(tmp_path / "results.h5")
    np.testing.assert_array_equal(loaded.outputs[0].temperature_k, field)
    np.testing.assert_array_equal(loaded.liquidus_time_s, field)


def entry(prop: str, unit: str, value: Any, **extra: Any) -> dict[str, Any]:
    common = {
        "property": prop,
        "unit": unit,
        "description": "Fictitious.",
        "confidence": "low",
        "origin": "literature",
        "source": {"bibtex_key": "Fixture2000", "page": "1"},
        **extra,
    }
    if isinstance(value, dict):
        return {**common, "temperature_k": list(value), "values": list(value.values())}
    return {**common, "value": value, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}


def material(name: str, *entries: dict[str, Any], **extra: Any) -> ResolvedMaterial:
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material for tests, not a real one.",
            "properties": [e for e in entries if "value" in e],
            "tables": [e for e in entries if "values" in e],
            **extra,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def test_a_real_run_comes_back_bit_for_bit(tmp_path: Path) -> None:
    bulk = (
        entry("density_solid_kg_per_m3", "kg/m3", 1000.0, at_temperature_k=300.0),
        entry("specific_heat_j_per_kg_k", "J/(kg*K)", {200.0: 100.0, 1300.0: 100.0}),
        entry("thermal_conductivity_w_per_m_k", "W/(m*K)", {200.0: 10.0, 1300.0: 10.0}),
    )
    materials = [
        material(
            "fictitious_alloy",
            *bulk,
            entry("latent_heat_j_per_kg", "J/kg", 50_000.0),
            entry("melting_temperature_k", "K", 800.0),
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        ),
        material("fictitious_sand", *bulk, kind="mold"),
        material(
            "fictitious_contact",
            entry("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", 1000.0),
            kind="interface",
            alloy_id="fictitious_alloy",
            mold_id="fictitious_sand",
        ),
    ]
    ids = np.full((6, 6, 6), SAND, dtype=np.uint8)
    ids[2:4, 2:4, 2:4] = METAL
    ids[0, 0, 0] = 0
    expected = simulate_solidification(
        MaterialDomain(ids, (0.0, 0.0, 0.0), (0.01, 0.01, 0.01), TABLE),
        {m.id: m for m in materials},
        initial=InstantFill(pour_temperature_k=1000.0, mold_temperature_k=300.0),
        settings=RunSettings(end_time_s=100.0, output_times_s=(0.0, 1.0), stop_when_solid=True),
        thermocouples=[Thermocouple("centre é", (0.03, 0.03, 0.03))],
    )
    assert expected.has_warnings
    assert np.isfinite(expected.solidification_time_s).sum() == 8
    path = tmp_path / "results.h5"
    save_solidification_result(expected, path)
    loaded = load_solidification_result(path)
    assert_same(loaded, expected)
    np.testing.assert_array_equal(loaded.local_freezing_time_s, expected.local_freezing_time_s)


# --- the file -----------------------------------------------------------------------------


def test_the_layout_is_the_documented_one(saved: Path) -> None:
    with h5py.File(saved, "r") as file:
        assert file.attrs["format"] == b"mrfoundry-solidification-results"
        assert file.attrs["format_version"] == 4
        units = {
            name: file[name].attrs["units"].decode() for name in file if "units" in file[name].attrs
        }
        shapes = {name: file[name].shape for name in units}
        axes = {
            name: file[name].attrs["axes"].decode() for name in file if "axes" in file[name].attrs
        }
        for dataset in file.values():
            assert dataset.compression is None
            assert dataset.chunks is None
    assert units == {
        "material_ids": "1",
        "origin_m": "m",
        "spacing_m": "m",
        "output_time_s": "s",
        "temperature_k": "K",
        "solid_fraction": "1",
        "stored_heat_change_j": "J",
        "outer_heat_j": "J",
        "liquidus_time_s": "s",
        "solidification_time_s": "s",
        "thermocouple_time_s": "s",
        "thermocouple_temperature_k": "K",
    }
    assert shapes["temperature_k"] == (2, 1, 4, 1)
    assert axes == {
        "material_ids": "z y x",
        "temperature_k": "output z y x",
        "solid_fraction": "output z y x",
        "liquidus_time_s": "z y x",
        "solidification_time_s": "z y x",
    }
    assert shapes["thermocouple_temperature_k"] == (2, 4)
    page = Path(__file__).parents[3] / "docs" / "solidification-results-format.md"
    text = page.read_text(encoding="utf-8")
    names = (*units, *axes.values(), "run_json", "warnings_json", "provenance_json", DOCUMENT)
    names = (*names, *WORKFLOW, *WORKFLOW["pour_temperature"], *WORKFLOW["estimate"])
    names = (*names, *WORKFLOW["bodies"][0])
    for name in (*names, "format_version", "axes"):
        assert f"`{name}`" in text


SHAPE = (2, 3, 4)
"""Another number of cells along every axis: with any two axes swapped, a test fails."""


def in_three_directions(
    output_count: int = 2, shape: tuple[int, ...] = SHAPE
) -> SolidificationResult:
    """A result whose values name their cell: 100 i + 10 j + k, with other edges along each axis."""
    i, j, k = np.indices(shape)
    cell = 100.0 * i + 10.0 * j + k
    ids = np.full(shape, METAL, dtype=np.uint8)
    ids[1, 2, 0] = SAND
    metal = ids == METAL
    return result(
        domain=replace(grid(), material_ids=ids),
        outputs=tuple(
            OutputState(
                time_s=1000.0 * (n + 1),  # the last one after every freezing time
                temperature_k=frozen(1000.0 * (n + 1) + cell),
                solid_fraction=frozen(np.where(metal, cell / 1000.0 + n, NAN)),
                stored_heat_change_j=0.0,
                outer_heat_j=0.0,
            )
            for n in range(output_count)
        ),
        end_time_s=1000.0 * output_count,
        liquidus_time_s=frozen(np.where(metal, cell + 0.25, NAN)),
        solidification_time_s=frozen(np.where(metal, cell + 0.5, NAN)),
        thermocouples=(),
    )


def test_the_fields_are_stored_with_x_varying_fastest(tmp_path: Path) -> None:
    """Single cells, read without the module and written here by hand."""
    path = tmp_path / "results.h5"
    given = in_three_directions()
    save_solidification_result(given, path)
    with h5py.File(path, "r") as file:
        assert file["material_ids"].shape == (4, 3, 2)
        assert file["temperature_k"].shape == (2, 4, 3, 2)
        # Cell (1, 2, 3) and its neighbor along each axis, at the second output.
        temperature = file["temperature_k"]
        assert temperature[1, 3, 2, 1] == 2123.0
        assert temperature[1, 3, 2, 0] == 2023.0
        assert temperature[1, 3, 1, 1] == 2113.0
        assert temperature[1, 2, 2, 1] == 2122.0
        assert temperature[0, 3, 0, 1] == 1103.0
        assert file["solid_fraction"][1, 3, 0, 1] == 1.103
        assert file["liquidus_time_s"][3, 0, 1] == 103.25
        assert file["solidification_time_s"][3, 0, 1] == 103.5
        assert np.argwhere(file["material_ids"][()] == SAND).tolist() == [[0, 2, 1]]
        # Points stay x, y, z.
        assert file["origin_m"][()].tolist() == [-0.1, 1.0 / 3.0, 5e-324]
        assert file["spacing_m"][()].tolist() == [0.01, 0.02, 0.03]
        # The bytes themselves: the first two values are neighbors along x.
        offset = temperature.id.get_offset()
        for dataset in file.values():
            assert (
                dataset.attrs["sha256"]
                == hashlib.sha256(dataset[()].tobytes()).hexdigest().encode()
            )
    assert np.frombuffer(path.read_bytes(), "<f8", 3, offset).tolist() == [1000.0, 1100.0, 1010.0]
    loaded = load_solidification_result(path)
    assert_same(loaded, given)
    for field in (loaded.domain.material_ids, loaded.outputs[1].temperature_k):
        assert field.shape == SHAPE
        assert field.flags.c_contiguous
    assert loaded.outputs[1].temperature_k[1, 2, 3] == 2123.0


def test_a_field_in_the_order_of_the_memory_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "results.h5"
    given = in_three_directions()
    save_solidification_result(given, path)
    with changed(path) as file:
        put(file, "liquidus_time_s", given.liquidus_time_s)
    with pytest.raises(CorruptedResultsFileError, match="liquidus_time_s has the shape"):
        load_solidification_result(path)


def test_the_axis_order_needs_no_second_copy_of_the_run(tmp_path: Path) -> None:
    """One field at a time is turned: that much more memory than the run, not twice as much."""
    path = tmp_path / "results.h5"
    given = in_three_directions(output_count=20, shape=(40, 50, 60))
    field_bytes = given.outputs[0].temperature_k.nbytes
    run_bytes = 42 * field_bytes  # two fields for each output, and two times
    tracemalloc.start()
    try:
        save_solidification_result(given, path)
        _, saving = tracemalloc.get_traced_memory()
        tracemalloc.reset_peak()
        before, _ = tracemalloc.get_traced_memory()
        loaded = load_solidification_result(path)
        _, loading = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert_same(loaded, given)
    # One field, and less than half of one for the masks of the checks and for h5py.
    assert saving < 1.5 * field_bytes
    # At its peak, loading also has the buffer of the open file. It does not grow with the run:
    # 128 KiB from Python 3.14 on, before that a block of the disk, mostly 4 KiB.
    assert loading - before < run_bytes + 1.5 * field_bytes + io.DEFAULT_BUFFER_SIZE


def test_every_name_in_the_file_holds_what_it_says(saved: Path) -> None:
    """Read without the module: a round trip cannot see two names swapped on both sides."""
    given = result(
        outputs=(state(0.0), replace(state(2.0), stored_heat_change_j=3.25, outer_heat_j=-4.5)),
        thermocouples=(
            replace(curve("first", 1000.0), interpolated=True),
            replace(curve("second", 300.0), cell=(0, 3, 0), material="fictitious_sand"),
        ),
        source_keys=("Fixture2000", "Fixture2001"),
    )
    save_solidification_result(given, saved)
    first, second = given.outputs
    domain, curves = given.domain, given.thermocouples
    expected: dict[str, tuple[str, Any]] = {
        "material_ids": ("1", domain.material_ids),
        "origin_m": ("m", domain.origin_m),
        "spacing_m": ("m", domain.spacing_m),
        "output_time_s": ("s", [0.0, 2.0]),
        "temperature_k": ("K", [first.temperature_k, second.temperature_k]),
        "solid_fraction": ("1", [first.solid_fraction, second.solid_fraction]),
        "stored_heat_change_j": ("J", [first.stored_heat_change_j, 3.25]),
        "outer_heat_j": ("J", [first.outer_heat_j, -4.5]),
        "liquidus_time_s": ("s", given.liquidus_time_s),
        "solidification_time_s": ("s", given.solidification_time_s),
        "thermocouple_time_s": ("s", curves[0].time_s),
        "thermocouple_temperature_k": ("K", [record.temperature_k for record in curves]),
    }
    values = [np.asarray(value).tobytes() for _, value in expected.values()]
    assert len(set(values)) == len(values), "two datasets with the same values prove nothing"
    with h5py.File(saved, "r") as file:
        assert set(file) == {*expected, "run_json", "warnings_json", "provenance_json", DOCUMENT}
        assert json.loads(file[DOCUMENT][()]) == WORKFLOW
        for name, (unit, value) in expected.items():
            assert file[name].attrs["units"] == unit.encode(), name
            values = file[name][()]
            if "axes" in file[name].attrs:
                values = np.moveaxis(values, (-1, -3), (-3, -1))
            np.testing.assert_array_equal(values, np.asarray(value), err_msg=name)
        run = json.loads(file["run_json"][()])
        warnings = json.loads(file["warnings_json"][()])
        assert json.loads(file["provenance_json"][()]) == given.provenance
    assert run == {
        "materials": [
            {"material_id": 1, "material": "fictitious_alloy", "category": "casting"},
            {"material_id": 7, "material": "fictitious_sand", "category": "sand"},
        ],
        "alignment": {
            "bounding_box": True,
            "planes": [
                {
                    "name": "plan de joint n° 1",
                    "axis": "z",
                    "coordinate_m": 0.1 + 0.2,
                    "placement": "voxel_centers",
                }
            ],
        },
        "thermocouples": [
            {
                "name": "first",
                "position_m": [0.1, 0.2, 1.0 / 3.0],
                "cell": [0, 1, 0],
                "material": "fictitious_alloy",
                "interpolated": True,
            },
            {
                "name": "second",
                "position_m": [0.1, 0.2, 1.0 / 3.0],
                "cell": [0, 3, 0],
                "material": "fictitious_sand",
                "interpolated": False,
            },
        ],
        "time_step": {
            "time_step_s": 0.7,
            "limit_s": 1.4,
            "safety_factor": 0.5,
            "limiting_material": "fictitious_alloy",
            "step_count": 3,
        },
        "end_time_s": 2.0,
        "remelted_cells": 1,
        "assumptions": ["The mold is full.", "Nothing moves."],
        "source_keys": ["Fixture2000", "Fixture2001"],
    }
    assert warnings == [
        {
            "code": "out_of_range",
            "message": "too few cells: 细胞 < 1",
            "quantity": "cells",
            "value": 0.0,
            "valid_range": {"min": 1.0, "max": "Infinity", "unit": "1"},
        },
        {
            "code": "non_finite",
            "message": "infinite",
            "quantity": "t",
            "value": "-Infinity",
            "valid_range": None,
        },
        {
            "code": "low_confidence",
            "message": "no value",
            "quantity": "t",
            "value": None,
            "valid_range": None,
        },
    ]


def test_the_file_has_checksums_of_its_structures_and_no_times(saved: Path) -> None:
    # The version of the superblock is the byte after the signature; 2 came with HDF5 1.8 and is
    # the first with a checksum. The headers of the objects have a signature from then on.
    content = saved.read_bytes()
    assert content[8] == 2
    headers = [match.start() for match in re.finditer(b"OHDR", content)]
    with h5py.File(saved, "r") as file:
        assert len(headers) == 1 + len(file)  # the root group and every dataset
    # The flags are two bytes after the signature; bit 5 says that times are stored.
    assert [content[start + 5] & 0x20 for start in headers] == [0] * len(headers)


def test_the_json_in_the_file_is_strict(saved: Path) -> None:
    def refuse(literal: str) -> None:
        raise AssertionError(literal)

    with h5py.File(saved, "r") as file:
        for name in ("run_json", "warnings_json", "provenance_json"):
            json.loads(file[name][()], parse_constant=refuse)


def test_the_same_result_gives_the_same_bytes(tmp_path: Path) -> None:
    # In a second process at another time: HDF5 would store the time in seconds.
    script = """
        import sys, time
        sys.path.insert(0, sys.argv[1])
        from test_results_file import result, save_solidification_result
        time.sleep(1.1)
        save_solidification_result(result(), sys.argv[2])
    """
    save_solidification_result(result(), tmp_path / "a.h5")
    done = in_a_new_process(script, tmp_path / "b.h5")
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "a.h5").read_bytes() == (tmp_path / "b.h5").read_bytes()


# --- what is refused before it is written ---------------------------------------------------


def times(first_s: float, second_s: float) -> NDArray[np.float64]:
    """Freezing times of the two metal cells of :func:`grid`."""
    return frozen([[[NAN], [first_s], [second_s], [NAN]]])


@pytest.mark.parametrize(
    ("liquidus_s", "solid_s"),
    [
        (0.0, 0.0),
        (2.0, 2.0),
        (np.nextafter(2.0, 3.0), np.nextafter(2.0, 3.0)),  # the rounding of the last step
        (np.nextafter(1.0, 2.0), 1.0),
        (1.0, NAN),
        (NAN, NAN),
    ],
)
def test_freezing_times_at_the_limits_are_those_of_a_run(
    tmp_path: Path, liquidus_s: float, solid_s: float
) -> None:
    given = result(
        liquidus_time_s=times(0.5, liquidus_s), solidification_time_s=times(1.5, solid_s)
    )
    save_solidification_result(given, tmp_path / "results.h5")
    assert_same(load_solidification_result(tmp_path / "results.h5"), given)


LATE = 1.0 + 8.0 * float(np.finfo(np.float64).eps)
"""Later by more than the rounding of the solver, as a factor."""
BAD_FIELD = frozen(np.zeros((1, 4, 1)))
TWO_D: Any = (0.0, 0.0)
BAD_RESULTS: dict[str, tuple[dict[str, Any], str]] = {
    "no output": ({"outputs": ()}, "at least one output"),
    "field of another grid": ({"liquidus_time_s": frozen([[[1.0]]])}, "shape"),
    "field of another type": (
        {"liquidus_time_s": np.full((1, 4, 1), NAN, dtype=np.float32)},
        "float64",
    ),
    "field that is a list": ({"liquidus_time_s": [[[NAN]] * 4]}, "float64 array, not list"),
    "time outside the metal": ({"liquidus_time_s": BAD_FIELD}, "must be NaN in the cells"),
    "infinite time": (
        {"solidification_time_s": frozen([[[NAN], [math.inf], [NAN], [NAN]]])},
        "infinite",
    ),
    "time before the start": ({"liquidus_time_s": times(-1e-9, NAN)}, "must not be negative"),
    "solid before the start": (
        {"solidification_time_s": times(-1.0, NAN)},
        "solidification_time_s must not be negative",
    ),
    "time after the end": (
        {"liquidus_time_s": times(NAN, LATE * 2.0)},
        "liquidus_time_s must not be after the end",
    ),
    "solid after the end": (
        {"solidification_time_s": times(LATE * 2.0, NAN)},
        "solidification_time_s must not be after the end",
    ),
    "solid before it began to freeze": (
        {"liquidus_time_s": times(LATE / 3.0, NAN)},
        "liquidus_time_s must not be after solidification_time_s",
    ),
    "solid without having begun": (
        {"liquidus_time_s": times(NAN, NAN)},
        "needs a liquidus_time_s",
    ),
    "temperature outside the domain": (
        {"outputs": (replace(state(2.0), temperature_k=BAD_FIELD),)},
        "temperature_k must be NaN in the cells",
    ),
    "no temperature in a cell": (
        {"outputs": (replace(state(2.0), temperature_k=frozen(np.full((1, 4, 1), NAN))),)},
        "temperature_k must not be NaN",
    ),
    "solid fraction in the sand": (
        {"outputs": (replace(state(2.0), solid_fraction=state(2.0).temperature_k),)},
        "solid_fraction must be NaN",
    ),
    "no solid fraction in the metal": (
        {"outputs": (replace(state(2.0), solid_fraction=frozen(np.full((1, 4, 1), NAN))),)},
        "solid_fraction must not be NaN",
    ),
    "solid fraction in some outputs": (
        {"outputs": (state(0.0, fraction=False), state(2.0))},
        "or none has",
    ),
    "output times in disorder": ({"outputs": (state(2.0), state(2.0))}, "strictly increasing"),
    "output before zero": ({"outputs": (state(-1.0), state(2.0))}, "must not be negative"),
    "output time not finite": (
        {"outputs": (replace(state(0.0), time_s=NAN), state(2.0))},
        "output_time_s must be finite",
    ),
    "last output not at the end": ({"outputs": (state(0.0),)}, "at end_time_s"),
    "heat not finite": (
        {"outputs": (replace(state(2.0), outer_heat_j=NAN),)},
        "outer_heat_j must be finite",
    ),
    "too many remelted cells": ({"remelted_cells": 3}, "number of metal cells"),
    "remelted cells not a number": ({"remelted_cells": 1.0}, "remelted_cells"),
    "no step": ({"time_step": TimeStepRecord(0.7, 1.4, 0.5, None, 0)}, "at least one step"),
    "step not finite": (
        {"time_step": TimeStepRecord(math.inf, 1.4, 0.5, None, 3)},
        "time_step_s must be positive",
    ),
    "step of zero": (
        {"time_step": TimeStepRecord(0.0, 1.4, 0.5, None, 3)},
        "time_step_s must be positive",
    ),
    "limit not a number": (
        {"time_step": TimeStepRecord(0.7, NAN, 0.5, None, 3)},
        "limit_s must be positive",
    ),
    "safety factor not finite": (
        {"time_step": TimeStepRecord(0.7, 1.4, math.inf, None, 3)},
        "safety_factor must be finite",
    ),
    "safety factor negative": (
        {"time_step": TimeStepRecord(0.7, 1.4, -0.5, None, 3)},
        "safety_factor must be finite",
    ),
    "temperature of another grid": (
        {"outputs": (replace(state(2.0), temperature_k=frozen([[[1.0]]])),)},
        "temperature_k must have the shape",
    ),
    "temperature in another precision": (
        {"outputs": (replace(state(2.0), temperature_k=np.zeros((1, 4, 1), np.float32)),)},
        "temperature_k must be a float64 array",
    ),
    "solid fraction of another grid": (
        {"outputs": (replace(state(2.0), solid_fraction=frozen([[[1.0]]])),)},
        "solid_fraction must have the shape",
    ),
    "thermocouple starts late": (
        {"thermocouples": (replace(curve("a", 1.0), time_s=frozen([0.1, 0.7, 1.4, 2.0])),)},
        "from 0 to end_time_s",
    ),
    "thermocouple cell in 2-D": (
        {"thermocouples": (replace(curve("a", 1.0), cell=TWO_D),)},
        "not in the grid",
    ),
    "limiting material unknown": (
        {"time_step": TimeStepRecord(0.7, 1.4, 0.5, "fictitious_chill", 3)},
        "not in the material table",
    ),
    "thermocouple name used twice": (
        {"thermocouples": (curve("a", 1.0), curve("a", 2.0))},
        "its own name",
    ),
    "thermocouple without a name": ({"thermocouples": (curve(" ", 1.0),)}, "needs a name"),
    "thermocouples with other times": (
        {
            "thermocouples": (
                curve("a", 1.0),
                replace(curve("b", 1.0), time_s=frozen([0.0, 0.7, 1.5, 2.0])),
            )
        },
        "times of the other",
    ),
    "thermocouple not once per step": (
        {"time_step": TimeStepRecord(0.7, 1.4, 0.5, None, 2)},
        "thermocouple_time_s must have the shape",
    ),
    "thermocouple times in disorder": (
        {"thermocouples": (replace(curve("a", 1.0), time_s=frozen([0.0, 1.4, 0.7, 2.0])),)},
        "strictly increasing",
    ),
    "thermocouple stops early": (
        {"thermocouples": (replace(curve("a", 1.0), time_s=frozen([0.0, 0.7, 1.4, 1.9])),)},
        "from 0 to end_time_s",
    ),
    "thermocouple shorter than its times": (
        {"thermocouples": (replace(curve("a", 1.0), temperature_k=frozen([1.0])),)},
        "shape",
    ),
    "thermocouple not finite": ({"thermocouples": (curve("a", NAN),)}, "must be finite"),
    "thermocouple outside the grid": (
        {"thermocouples": (replace(curve("a", 1.0), cell=(0, -1, 0)),)},
        "not in the grid",
    ),
    "thermocouple in another material": (
        {"thermocouples": (replace(curve("a", 1.0), cell=(0, 3, 0)),)},
        "not that of its cell",
    ),
    "thermocouple outside the domain": (
        {"thermocouples": (replace(curve("a", 1.0), cell=(0, 0, 0)),)},
        "not that of its cell",
    ),
    "thermocouple position in 2-D": (
        {"thermocouples": (replace(curve("a", 1.0), position_m=TWO_D),)},
        "3 values",
    ),
    "NaN in the provenance": ({"provenance": {"a": NAN}}, "strict JSON"),
    "tuple in the provenance": ({"provenance": {"a": (1, 2)}}, "changed"),
    "number as a key": ({"provenance": {1: "a"}}, "changed"),
    "provenance not a dict": ({"provenance": ["a"]}, "changed"),
    "object in the provenance": ({"provenance": {"a": np.int64(1)}}, "strict JSON"),
    "half a character": ({"provenance": {"a": "\ud800"}}, "strict JSON"),
    "half a character in a thermocouple": (
        {"thermocouples": (replace(curve("a", 1.0), name="a\ud800"),)},
        r"the name of a thermocouple is not valid text: 'a\\ud800'",
    ),
    "half a character in a plane": (
        {
            "domain": grid(
                alignment=Alignment.with_bounding_box(
                    ReferencePlane("\udc00", "z", 0.0, PlanePlacement.VOXEL_CENTERS)
                )
            )
        },
        "the name of a reference plane is not valid text",
    ),
    "half a character in an assumption": (
        {"assumptions": ("\ud800",)},
        "an assumption is not valid text",
    ),
    "half a character in a source key": (
        {"source_keys": ("\ud800",)},
        "a source key is not valid text",
    ),
    "a workflow with a name the format does not have": (
        {"workflow_provenance": {**WORKFLOW, "project": "x"}},
        "workflow_provenance: .*unknown name 'project'",
    ),
    "a workflow with NaN": (
        {
            "workflow_provenance": {
                **WORKFLOW,
                "pour_temperature": {"value_k": NAN, "source_keys": [], "origin": "caller"},
            }
        },
        r"workflow_provenance: pour_temperature\.value_k",
    ),
    "half a character in the workflow": (
        {
            "workflow_provenance": {
                **WORKFLOW,
                "workflow": {"name": "\ud800", "version": "1"},
            }
        },
        "workflow_provenance holds a text that is no UTF-8",
    ),
}


@pytest.mark.parametrize("case", BAD_RESULTS)
def test_a_result_no_run_gives_is_not_written(tmp_path: Path, case: str) -> None:
    changes, message = BAD_RESULTS[case]
    path = tmp_path / "results.h5"
    path.write_bytes(b"old")
    with pytest.raises(ValueError, match=message):
        save_solidification_result(result(**changes), path)
    assert path.read_bytes() == b"old"
    assert os.listdir(tmp_path) == ["results.h5"]


# --- hostile and damaged files --------------------------------------------------------------


@contextmanager
def changed(path: Path) -> Iterator[h5py.File]:
    with h5py.File(path, "r+") as file:
        yield file


def put(file: h5py.File, name: str, data: Any, **options: Any) -> None:
    """Replace a dataset by one with other data, and a digest that matches it."""
    kept = {"units": np.bytes_("1"), **file[name].attrs}
    del file[name]
    array = np.asarray(data)
    dataset = file.create_dataset(name, data=array, **options)
    dataset.attrs.update(kept)
    dataset.attrs["sha256"] = np.bytes_(hashlib.sha256(array.tobytes()).hexdigest())


def put_text(file: h5py.File, name: str, text: bytes) -> None:
    del file[name]
    dataset = file.create_dataset(name, data=np.array(text, dtype=f"S{len(text)}"))
    dataset.attrs["sha256"] = np.bytes_(hashlib.sha256(text).hexdigest())


def edit_run(**changes: Any) -> Change:
    """Change ``run_json``; a key with ``__`` leads into the document."""

    def change(file: h5py.File) -> None:
        document = json.loads(file["run_json"][()])
        for path, value in changes.items():
            *way, last = path.split("__")
            at: Any = document
            for key in way:
                at = at[int(key) if key.isdigit() else key]
            at[last] = value
        put_text(file, "run_json", json.dumps(document).encode())

    return change


def text_of(name: str, text: bytes) -> Change:
    return lambda file: put_text(file, name, text)


def array_of(name: str, data: Any, **options: Any) -> Change:
    return lambda file: put(file, name, data, **options)


def attribute(owner: str, name: str, value: Any) -> Change:
    def change(file: h5py.File) -> None:
        file[owner].attrs[name] = value

    return change


def without(name: str) -> Change:
    return lambda file: file.__delitem__(name)


def linked(name: str, link: Any) -> Change:
    def change(file: h5py.File) -> None:
        del file[name]
        file[name] = link

    return change


def virtual(file: h5py.File) -> None:
    layout = h5py.VirtualLayout(shape=(3,), dtype="<f8")
    layout[:] = h5py.VirtualSource("other.h5", "origin_m", shape=(3,))
    del file["origin_m"]
    file.create_virtual_dataset("origin_m", layout)
    file["origin_m"].attrs["units"] = np.bytes_("m")


def group(file: h5py.File) -> None:
    del file["origin_m"]
    file.create_group("origin_m")


def external_storage(file: h5py.File) -> None:
    other = Path(file.filename).with_name("other.bin")
    other.write_bytes(np.zeros(3).tobytes())
    put(file, "origin_m", np.zeros(3), external=[(str(other), 0, 24)])


def pickled(file: h5py.File) -> None:
    del file["origin_m"]
    dataset = file.create_dataset("origin_m", (3,), dtype=h5py.vlen_dtype(np.float64))
    dataset.attrs["units"] = np.bytes_("m")


def variable_text(file: h5py.File) -> None:
    del file["provenance_json"]
    file.create_dataset("provenance_json", data="{}", dtype=h5py.string_dtype())


def unexpected(file: h5py.File) -> None:
    file["pressure_pa"] = file["origin_m"]
    del file["solid_fraction"]


def many_names(file: h5py.File) -> None:
    for number in range(20):
        file[f"more_{number}"] = file["origin_m"]


def with_raw(name: str, value: bytes) -> Change:
    """``run_json`` with ``value`` written as it is for a name like ``time_step__limit_s``."""

    def change(file: h5py.File) -> None:
        edit_run(**{name: "@@"})(file)
        put_text(file, "run_json", file["run_json"][()].replace(b'"@@"', value))

    return change


PLANE = b'{"name":"p","axis":"x","coordinate_m":0.0,"placement":"voxel_faces"}'


def warning_with(**changes: bytes) -> Change:
    """One warning, valid but for ``changes``, which are written as they are."""
    given = {
        "code": b'"non_finite"',
        "message": b'"m"',
        "quantity": b'"q"',
        "value": b"1.0",
        "valid_range": b"null",
        **changes,
    }
    text = b",".join(b'"%s":%s' % (name.encode(), value) for name, value in given.items())
    return text_of("warnings_json", b"[{%s}]" % text)


def workflow_with(way: str, value: bytes) -> Change:
    """The document of the workflow with ``value`` written as it is at ``way``."""

    def change(file: h5py.File) -> None:
        document = json.loads(json.dumps(WORKFLOW))
        *names, last = way.split("__")
        at = document
        for name in names:
            at = at[int(name)] if isinstance(at, list) else at[name]
        at[last] = "@@"
        put_text(file, DOCUMENT, json.dumps(document).encode().replace(b'"@@"', value))

    return change


def another_attribute(file: h5py.File) -> None:
    del file["run_json"].attrs["sha256"]
    file["run_json"].attrs["md5"] = np.bytes_("0" * 32)


def second_version(file: h5py.File) -> None:
    file.attrs["format_version"] = 2


def third_version(file: h5py.File) -> None:
    file.attrs["format_version"] = 3


def fourth_version_without_bodies(file: h5py.File) -> None:
    document = {name: value for name, value in WORKFLOW.items() if name != "bodies"}
    put_text(file, DOCUMENT, json.dumps(document).encode())


def second_version_with_a_workflow(file: h5py.File) -> None:
    second_version(file)
    del file["solid_fraction"]  # so that the number of datasets is allowed


def silently_other_data(file: h5py.File) -> None:
    file["temperature_k"][0, 0, 1, 0] = 999.0


FIELD = np.zeros((1, 4, 1))
DAMAGE: dict[str, tuple[Change, str]] = {
    # what the file holds
    "missing array": (without("temperature_k"), "has no temperature_k"),
    "missing document": (without("warnings_json"), "has no warnings_json"),
    "missing version": (lambda file: file.attrs.__delitem__("format_version"), "damaged"),
    "unexpected dataset": (unexpected, r"unexpected entries: \['pressure_pa'\]"),
    "many names": (many_names, "more datasets than the format has"),
    "group": (group, "origin_m is not a dataset"),
    "root as its own member": (linked("origin_m", h5py.SoftLink("/")), "origin_m is a link"),
    "soft link": (linked("origin_m", h5py.SoftLink("/spacing_m")), "origin_m is a link"),
    "external link": (
        linked("origin_m", h5py.ExternalLink("other.h5", "/origin_m")),
        "origin_m is a link",
    ),
    # how it is stored
    "external storage": (external_storage, "origin_m is not stored as one block"),
    "virtual dataset": (virtual, "origin_m is not stored as one block"),
    "chunks": (array_of("origin_m", np.zeros(3), chunks=(1,)), "origin_m is not stored"),
    "compression": (
        array_of("origin_m", np.zeros(3), compression="gzip"),
        "origin_m is not stored",
    ),
    "variable length": (pickled, "origin_m has the wrong data type"),
    "float32": (array_of("origin_m", np.zeros(3, dtype=np.float32)), "wrong data type"),
    "big-endian": (array_of("origin_m", np.zeros(3, dtype=">f8")), "wrong data type"),
    "text for numbers": (array_of("origin_m", np.zeros(3, dtype="S8")), "wrong data type"),
    "signed material IDs": (
        array_of("material_ids", FIELD.astype(np.int8)),
        "material_ids has the wrong data type",
    ),
    "variable text": (variable_text, "one text of fixed length"),
    "numbers for text": (array_of("provenance_json", np.zeros(3)), "one text of fixed length"),
    "list of texts": (
        array_of("provenance_json", np.array([b"{}", b"{}"])),
        "one text of fixed length",
    ),
    "wrong unit": (attribute("temperature_k", "units", np.bytes_("s")), "wrong unit 's'"),
    "unit of variable length": (attribute("temperature_k", "units", "K"), "short text"),
    "long unit": (attribute("temperature_k", "units", np.bytes_("K" * 300)), "short text"),
    "unit list": (attribute("temperature_k", "units", np.array([b"K"])), "short text"),
    "unit a number": (attribute("temperature_k", "units", 1), "short text"),
    "axes of the memory": (
        attribute("temperature_k", "axes", np.bytes_("output x y z")),
        "wrong axes 'output x y z'",
    ),
    "axes of another field": (attribute("material_ids", "axes", np.bytes_("output z y x")), "axes"),
    "no axes": (lambda file: file["temperature_k"].attrs.__delitem__("axes"), "damaged"),
    "axes of a point": (attribute("origin_m", "axes", np.bytes_("x")), "these attributes and no"),
    "no unit": (lambda file: file["temperature_k"].attrs.__delitem__("units"), "damaged"),
    "version a float": (attribute("/", "format_version", 1.0), "one integer"),
    "version a list": (attribute("/", "format_version", [1]), "one integer"),
    "unknown attribute": (
        attribute("temperature_k", "scale", 2.0),
        "temperature_k must have these attributes and no other: sha256, units",
    ),
    "unknown attribute of a document": (
        attribute("run_json", "units", np.bytes_("1")),
        "run_json must have these attributes and no other: sha256$",
    ),
    "unknown attribute of the file": (
        attribute("/", "offset_k", 273.15),
        "the root group must have these attributes and no other: format, format_version",
    ),
    "another attribute instead of the checksum": (
        another_attribute,
        "run_json must have these attributes",
    ),
    "no checksum": (
        lambda file: file["run_json"].attrs.__delitem__("sha256"),
        "run_json must have these attributes",
    ),
    "other data": (silently_other_data, "temperature_k does not match its SHA-256"),
    "other text": (
        attribute("run_json", "sha256", np.bytes_("0" * 64)),
        "run_json does not match its SHA-256",
    ),
    # shapes
    "2-D grid": (array_of("material_ids", np.zeros((2, 2), np.uint8)), "the grid has the shape"),
    "empty grid": (
        array_of("material_ids", np.zeros((0, 4, 1), np.uint8)),
        "the grid has the shape",
    ),
    "no output": (array_of("output_time_s", np.zeros(0)), "output_time_s has the shape"),
    "times in 2-D": (array_of("output_time_s", np.zeros((1, 2))), "output_time_s has the shape"),
    "no shape": (
        lambda file: put_empty(file, "origin_m"),
        "origin_m has no shape",
    ),
    "origin in 2-D": (array_of("origin_m", np.zeros(2)), "origin_m has the shape"),
    "field of another grid": (
        array_of("liquidus_time_s", np.zeros((4, 1, 1))),
        "liquidus_time_s has the shape",
    ),
    "one output missing": (
        array_of("temperature_k", np.zeros((1, 1, 4, 1))),
        "temperature_k has the shape",
    ),
    "one heat missing": (array_of("outer_heat_j", np.zeros(1)), "outer_heat_j has the shape"),
    "solid fraction shorter": (
        array_of("solid_fraction", np.zeros((1, 1, 4, 1))),
        "solid_fraction has the shape",
    ),
    "one curve missing": (
        array_of("thermocouple_temperature_k", np.zeros((1, 4))),
        "thermocouple_temperature_k has the shape",
    ),
    "curves without times": (without("thermocouple_time_s"), "thermocouple_time_s has the shape"),
    "curves without names": (edit_run(thermocouples=[]), "thermocouple_te.* instead of None"),
    # values
    "unknown material ID": (
        array_of("material_ids", np.array([0, 1, 1, 9], np.uint8).reshape(1, 4, 1)),
        "material IDs that the table does not",
    ),
    "spacing of zero": (array_of("spacing_m", np.zeros(3)), "spacing_m must be positive"),
    "origin not finite": (array_of("origin_m", np.full(3, NAN)), "origin_m must be finite"),
    "times in disorder": (array_of("output_time_s", np.array([2.0, 2.0])), "increasing"),
    "sand without temperature": (
        array_of("temperature_k", np.full((2, 1, 4, 1), NAN)),
        "temperature_k must not be NaN",
    ),
    # documents
    "text that is no JSON": (text_of("run_json", b"{"), "damaged"),
    "text that is no UTF-8": (text_of("run_json", b'"\xff"'), "damaged"),
    "NaN literal": (text_of("provenance_json", b'{"a":NaN}'), "NaN is not a JSON number"),
    "number beyond float": (text_of("provenance_json", b'{"a":1e999}'), "out of range"),
    "half a character": (text_of("provenance_json", rb'{"a":"\ud800"}'), "surrogates"),
    "very deep JSON": (text_of("provenance_json", b"[" * 200_000), "damaged"),
    "very long integer": (text_of("provenance_json", b"9" * 5_000), "damaged"),
    "provenance a list": (text_of("provenance_json", b"[]"), "must hold a JSON object"),
    "warnings an object": (text_of("warnings_json", b"{}"), "damaged"),
    "unknown warning code": (
        text_of("warnings_json", b'[{"code":"x","message":"m","quantity":"q"}]'),
        "damaged",
    ),
    "warning value beyond float": (warning_with(value=b"1e999"), "out of range"),
    "NaN literal in a warning": (warning_with(value=b"NaN"), "NaN is not a JSON number"),
    "infinite literal in a warning": (warning_with(value=b"-Infinity"), "not a JSON number"),
    "bool for the value of a warning": (warning_with(value=b"true"), r"warnings_json: 0\.value"),
    "text for the value of a warning": (warning_with(value=b'"5"'), r"warnings_json: 0\.value"),
    "text for a bound": (
        warning_with(valid_range=b'{"min":"1","max":2.0,"unit":"1"}'),
        r"warnings_json: 0\.valid_range\.min",
    ),
    "NaN for a bound": (
        warning_with(valid_range=b'{"min":"NaN","max":2.0,"unit":"1"}'),
        r"warnings_json: 0\.valid_range\.min",
    ),
    "bounds the wrong way round": (
        warning_with(valid_range=b'{"min":3.0,"max":2.0,"unit":"1"}'),
        "warnings_json: .*greater than max",
    ),
    "unit that is not SI": (
        warning_with(valid_range=b'{"min":1.0,"max":2.0,"unit":"inch"}'),
        "warnings_json: .*not an SI unit",
    ),
    "warning without a message": (warning_with(message=b'""'), "warnings_json: .*message"),
    "warning without a value": (
        text_of("warnings_json", b'[{"code":"non_finite","message":"m","quantity":"q"}]'),
        r"warnings_json: 0\.value: Field required",
    ),
    "unknown name in a warning": (warning_with(more=b"1"), "warnings_json: .*name 'more'"),
    "a name twice in the run": (
        text_of("run_json", b'{"end_time_s":1.0,"end_time_s":2.0}'),
        "a name twice",
    ),
    "a name twice in the provenance": (
        text_of("provenance_json", b'{"a":[{"b":1,"b":1}]}'),
        "a name twice",
    ),
    "a name twice in a warning": (
        text_of("warnings_json", b'[{"code":"non_finite","code":"non_finite"}]'),
        "a name twice",
    ),
    # the part of the workflow
    "workflow a list": (text_of(DOCUMENT, b"[]"), DOCUMENT),
    "workflow null": (text_of(DOCUMENT, b"null"), DOCUMENT),
    "workflow no JSON": (text_of(DOCUMENT, b"{"), "damaged"),
    "workflow empty": (text_of(DOCUMENT, b"{}"), f"{DOCUMENT}: workflow: Field required"),
    "workflow numbers for text": (array_of(DOCUMENT, np.zeros(3)), "one text of fixed length"),
    "workflow a link": (linked(DOCUMENT, h5py.SoftLink("/run_json")), f"{DOCUMENT} is a link"),
    "workflow other text": (
        attribute(DOCUMENT, "sha256", np.bytes_("0" * 64)),
        f"{DOCUMENT} does not match its SHA-256",
    ),
    "workflow unknown name": (
        workflow_with("estimate__more", b"1"),
        f"{DOCUMENT}: estimate: .*unknown name 'more'",
    ),
    "workflow a name twice": (
        workflow_with("workflow", b'{"name":"a","name":"b","version":"1"}'),
        "a name twice",
    ),
    "workflow NaN literal": (
        workflow_with("pour_temperature__value_k", b"NaN"),
        "NaN is not a JSON number",
    ),
    "workflow NaN text": (
        workflow_with("pour_temperature__value_k", b'"NaN"'),
        rf"{DOCUMENT}: pour_temperature\.value_k",
    ),
    "workflow number beyond float": (
        workflow_with("estimate__time_step_s", b"1e999"),
        "out of range",
    ),
    "workflow bool for a count": (workflow_with("estimate__cells", b"true"), r"estimate\.cells"),
    "workflow negative count": (workflow_with("estimate__cells", b"-1"), r"estimate\.cells"),
    "workflow text for the keys": (
        workflow_with("mold_temperature__source_keys", b'"Fake2000"'),
        r"mold_temperature\.source_keys",
    ),
    "workflow bad hash": (workflow_with("model_sha256", b'"' + b"F" * 64 + b'"'), "model_sha256"),
    "bodies in version 3": (third_version, f"{DOCUMENT}: .*unknown name 'bodies'"),
    "no bodies in version 4": (
        fourth_version_without_bodies,
        f"{DOCUMENT}: bodies: Field required",
    ),
    "body no metal": (workflow_with("bodies__0__category", b'"sand"'), r"bodies\.0\.category"),
    "body negative volume": (
        workflow_with("bodies__1__volume_m3", b"-1.0"),
        r"bodies\.1\.volume_m3",
    ),
    "body more unfinished than it has": (
        workflow_with("bodies__1__unfinished_volume_m3", b"3.0"),
        r"bodies\.1: .*larger than volume_m3",
    ),
    "body unfinished with a time": (
        workflow_with("bodies__1__last_solidification_time_s", b"1.0"),
        r"bodies\.1: .*last_solidification_time_s must be given for",
    ),
    "body solid without a time": (
        workflow_with("bodies__0__last_solidification_time_s", b"null"),
        r"bodies\.0: .*last_solidification_time_s must be given for",
    ),
    "body without volume with a time": (
        workflow_with("bodies__0__volume_m3", b"0.0"),
        r"bodies\.0: .*last_solidification_time_s must be given for",
    ),
    "body unknown name": (workflow_with("bodies__1__more", b"1"), "unknown name 'more'"),
    "workflow in version 2": (second_version_with_a_workflow, f"unexpected entries: .*{DOCUMENT}"),
    "unknown name in the run": (edit_run(more=1), "run_json: .*unknown name 'more'"),
    "unknown name inside the run": (
        edit_run(time_step__more=1),
        "run_json: time_step: .*unknown name 'more'",
    ),
    "integer beyond float": (edit_run(end_time_s=10**400), "damaged"),
    "text for a number": (edit_run(end_time_s="2.0"), "end_time_s"),
    "bool for a count": (edit_run(remelted_cells=True), "remelted_cells"),
    "bad limit": (edit_run(time_step__limit_s="-Infinity"), "limit_s"),
    "unknown category": (edit_run(materials__0__category="x"), "MaterialCategory"),
    "material ID used twice": (edit_run(materials__0__material_id=7), "used once"),
    "unknown placement": (edit_run(alignment__planes__0__placement="x"), "PlanePlacement"),
    "more planes than axes": (
        with_raw("alignment__planes", b"[" + b",".join([PLANE] * 4) + b"]"),
        r"run_json: alignment\.planes: .*at most 3 items",
    ),
    "cell in 2-D": (edit_run(thermocouples__0__cell=[0, 1]), "damaged"),
    "steps do not fit the curves": (edit_run(time_step__step_count=4), "has the shape"),
}


def put_empty(file: h5py.File, name: str) -> None:
    del file[name]
    dataset = file.create_dataset(name, data=h5py.Empty("<f8"))
    dataset.attrs["units"] = np.bytes_("m")
    dataset.attrs["sha256"] = np.bytes_("0" * 64)


@pytest.mark.parametrize("case", DAMAGE)
def test_a_changed_file_is_refused(saved: Path, case: str) -> None:
    change, message = DAMAGE[case]
    with changed(saved) as file:
        change(file)
    with pytest.raises(CorruptedResultsFileError, match=message) as caught:
        load_solidification_result(saved)
    assert str(saved) in str(caught.value)


MANY = 30_000
EMPTY_ITEMS = b"[" + b",".join([b"{}"] * MANY) + b"]"
MANY_NAMES = b"{" + b",".join(b'"x%d":1' % number for number in range(MANY)) + b"}"
LONG = b'"' + b"x" * 300_000 + b'"'
FLOOD: dict[str, Change] = {
    "materials": with_raw("materials", EMPTY_ITEMS),
    "planes": with_raw("alignment__planes", EMPTY_ITEMS),
    "valid planes": with_raw("alignment__planes", b"[" + b",".join([PLANE] * MANY) + b"]"),
    "thermocouples": with_raw("thermocouples", EMPTY_ITEMS),
    "position": with_raw("thermocouples__0__position_m", EMPTY_ITEMS),
    "cell": with_raw("thermocouples__0__cell", EMPTY_ITEMS),
    "assumptions": with_raw("assumptions", EMPTY_ITEMS),
    "source keys": with_raw("source_keys", EMPTY_ITEMS),
    "warnings": text_of("warnings_json", EMPTY_ITEMS),
    "names in the run": text_of("run_json", MANY_NAMES),
    "names in the time step": with_raw("time_step", MANY_NAMES),
    "names in a material": with_raw("materials", b"[" + MANY_NAMES + b"]"),
    "names in a warning": text_of("warnings_json", b"[" + MANY_NAMES + b"]"),
    "names in a range": warning_with(valid_range=MANY_NAMES),
    "names in the workflow": text_of(DOCUMENT, MANY_NAMES),
    "source keys of the workflow": workflow_with("pour_temperature__source_keys", EMPTY_ITEMS),
    "long hash": workflow_with("model_sha256", LONG),
    "long name": with_raw("time_step", b"{" + LONG + b":1}"),
    "long number": with_raw("end_time_s", b"1" * 300_000 + b".0"),
    "long integer": with_raw("end_time_s", b"1" * 300_000),
    "long code": warning_with(code=LONG),
    "long unit": warning_with(valid_range=b'{"min":1.0,"max":2.0,"unit":%s}' % LONG),
    "long category": with_raw("materials__0__category", LONG),
    "long material": with_raw("materials__0__material", LONG),
    "long axis": with_raw("alignment__planes__0__axis", LONG),
    "long placement": with_raw("alignment__planes__0__placement", LONG),
    "long limiting material": with_raw("time_step__limiting_material", LONG),
    "long material of a curve": with_raw("thermocouples__0__material", LONG),
}


@pytest.mark.parametrize("case", FLOOD)
def test_no_file_can_make_a_long_message(saved: Path, case: str) -> None:
    with changed(saved) as file:
        FLOOD[case](file)
    with pytest.raises(CorruptedResultsFileError) as caught:
        load_solidification_result(saved)
    assert len(str(caught.value)) < len(str(saved)) + 500
    # What a log would show, with the errors behind it.
    printed = "".join(traceback.format_exception(caught.value))
    assert len(printed) < 20_000


@pytest.mark.skipif(sys.platform != "linux", reason="reads the memory of the process from /proc")
def test_many_faults_do_not_take_much_memory(saved: Path) -> None:
    """One error per fault took 2 kB each: 10 GB for a file of 17 MB."""
    script = """
        import sys
        sys.path.insert(0, sys.argv[1])
        from test_results_file import (
            ResultsFileError, changed, load_solidification_result, text_of, with_raw
        )

        def peak_bytes():
            with open("/proc/self/status") as status:
                line = next(line for line in status if line.startswith("VmHWM"))
            return int(line.split()[1]) * 1024

        items = b"[" + b",".join([b"{}"] * 300_000) + b"]"
        # The run is read before the warnings, so its faults come second.
        for change in (text_of("warnings_json", items), with_raw("materials", items)):
            with changed(sys.argv[2]) as file:
                change(file)
            before = peak_bytes()
            try:
                load_solidification_result(sys.argv[2])
            except ResultsFileError as error:
                print(str(error).split()[-3], peak_bytes() - before)
    """
    done = in_a_new_process(script, saved)
    assert done.returncode == 0, done.stderr
    warnings, warnings_bytes, materials, materials_bytes = done.stdout.split()
    assert (warnings, materials) == ("0.code:", "materials.0.material_id:")
    assert max(int(warnings_bytes), int(materials_bytes)) < 150e6


@pytest.mark.parametrize("case", ["external link", "external storage", "virtual dataset"])
def test_no_other_file_is_read(saved: Path, case: str) -> None:
    """Refused although the other file is there and holds what the format asks for."""
    save_solidification_result(result(), saved.with_name("other.h5"))
    with changed(saved) as file:
        DAMAGE[case][0](file)
        if case == "virtual dataset":
            digest = hashlib.sha256(np.array(result().domain.origin_m).tobytes()).hexdigest()
            file["origin_m"].attrs["sha256"] = np.bytes_(digest)
    with pytest.raises(CorruptedResultsFileError, match="origin_m is"):
        load_solidification_result(saved)


def huge(file: h5py.File, **options: Any) -> None:
    del file["temperature_k"]
    dataset = file.create_dataset("temperature_k", (2, 1 << 18, 1 << 18, 1 << 18), "<f8", **options)
    dataset.attrs["units"] = np.bytes_("K")
    dataset.attrs["axes"] = np.bytes_("output z y x")
    dataset.attrs["sha256"] = np.bytes_("0" * 64)


@pytest.mark.parametrize(
    ("options", "error"),
    [
        ({}, ResultsFileTooLargeError),
        ({"chunks": (1, 64, 64, 64)}, CorruptedResultsFileError),
        ({"chunks": (1, 64, 64, 64), "compression": "gzip"}, CorruptedResultsFileError),
    ],
)
def test_a_small_file_cannot_ask_for_much_memory(
    saved: Path, options: dict[str, Any], error: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    with changed(saved) as file:
        huge(file, **options)
    assert saved.stat().st_size < 100_000
    monkeypatch.setattr(results_file._Reader, "_parts", None)  # nothing may be read
    monkeypatch.setattr(results_file._Reader, "_document", None)
    with pytest.raises(error):
        load_solidification_result(saved)


def test_more_data_than_the_file_holds_is_refused_whatever_the_limit(saved: Path) -> None:
    with changed(saved) as file:
        huge(file)
    with pytest.raises(CorruptedResultsFileError, match="but has only"):
        load_solidification_result(saved, max_uncompressed_bytes=1 << 70)


def test_datasets_that_share_their_bytes_count_each_time(tmp_path: Path) -> None:
    # Hard links to one dataset: four fields for the size of one.
    shape = (1, 100, 100)
    ids = np.full((100, 100), METAL)[None]
    field = frozen(np.ones((*shape,)))
    path = tmp_path / "results.h5"
    one = result(
        domain=MaterialDomain(ids.astype(np.uint8), (0.0,) * 3, (0.1,) * 3, TABLE),
        outputs=(OutputState(2.0, field, None, 0.0, 0.0),),
        liquidus_time_s=field,
        solidification_time_s=field,
        thermocouples=(),
    )
    save_solidification_result(one, path)
    with changed(path) as file:
        del file["solidification_time_s"]
        file["solidification_time_s"] = file["liquidus_time_s"]
    with h5py.File(path, "r") as old, h5py.File(tmp_path / "small.h5", "w") as new:
        new.attrs.update(old.attrs)
        for name in old:
            if name != "solidification_time_s":
                old.copy(name, new)
        new["solidification_time_s"] = new["liquidus_time_s"]
    with pytest.raises(CorruptedResultsFileError, match="but has only"):
        load_solidification_result(tmp_path / "small.h5")


def data_bytes(path: Path) -> int:
    with h5py.File(path, "r") as file:
        return sum(dataset.nbytes for dataset in file.values())


def test_the_byte_limit_is_exact_for_reading_and_writing(saved: Path) -> None:
    size = data_bytes(saved)
    load_solidification_result(saved, max_uncompressed_bytes=size)
    save_solidification_result(result(), saved, max_uncompressed_bytes=size)
    before = saved.read_bytes()
    actions: list[Callable[[], object]] = [
        lambda: load_solidification_result(saved, max_uncompressed_bytes=size - 1),
        lambda: save_solidification_result(result(), saved, max_uncompressed_bytes=size - 1),
    ]
    for action in actions:
        with pytest.raises(ResultsFileTooLargeError) as caught:
            action()
        assert (caught.value.size_bytes, caught.value.limit_bytes) == (size, size - 1)
    assert saved.read_bytes() == before


def test_the_limit_of_a_document_holds_for_reading_and_writing(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = saved.read_bytes()
    monkeypatch.setattr(results_file, "MAX_JSON_BYTES", 100)
    with pytest.raises(ResultsFileTooLargeError, match="run_json"):
        load_solidification_result(saved)
    with pytest.raises(ResultsFileTooLargeError, match="run_json"):
        save_solidification_result(result(), saved)
    assert saved.read_bytes() == before


def test_the_limit_of_a_document_holds_for_the_workflow(tmp_path: Path) -> None:
    path = tmp_path / "results.h5"
    keys = ["x" * results_file.MAX_JSON_BYTES]
    big = {**WORKFLOW, "mold_temperature": {**WORKFLOW["mold_temperature"], "source_keys": keys}}
    with pytest.raises(ResultsFileTooLargeError, match=DOCUMENT):
        save_solidification_result(result(workflow_provenance=big), path)
    save_solidification_result(result(), path)
    with changed(path) as file:
        put_text(file, DOCUMENT, b" " * (results_file.MAX_JSON_BYTES + 1))
    with pytest.raises(ResultsFileTooLargeError, match=DOCUMENT):
        load_solidification_result(path)


@pytest.mark.parametrize("limit", [0, -1])
def test_a_limit_that_is_not_positive_is_an_error(saved: Path, limit: int) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        load_solidification_result(saved, max_uncompressed_bytes=limit)
    with pytest.raises(ValueError, match="must be positive"):
        save_solidification_result(result(), saved, max_uncompressed_bytes=limit)


# --- versions and other files -----------------------------------------------------------------


def test_a_newer_version_is_named_before_anything_else(saved: Path) -> None:
    with changed(saved) as file:
        file.attrs["format_version"] = 5
        del file["temperature_k"]
        file.create_group("something_new")
    with pytest.raises(NewerResultsVersionError, match=r"version 5.*update mrFOUNDRY"):
        load_solidification_result(saved)


def test_a_file_of_the_second_version_still_opens(tmp_path: Path) -> None:
    """It differs from a file without a part of the workflow only in its number."""
    path = tmp_path / "results.h5"
    expected = result(workflow_provenance=None)
    save_solidification_result(expected, path)
    with changed(path) as file:
        assert file.attrs["format_version"] == 4
        assert DOCUMENT not in file
        second_version(file)
    assert_same(load_solidification_result(path), expected)


def test_a_file_of_the_third_version_says_that_the_bodies_are_not_known(tmp_path: Path) -> None:
    path = tmp_path / "results.h5"
    save_solidification_result(result(), path)
    with changed(path) as file:
        fourth_version_without_bodies(file)
        third_version(file)
    loaded = load_solidification_result(path)
    assert_same(loaded, result(workflow_provenance={**WORKFLOW, "bodies": None}))
    # Saved again, it is a file of the fourth version that still says so.
    save_solidification_result(loaded, path)
    with h5py.File(path) as file:
        assert file.attrs["format_version"] == 4
    assert_same(load_solidification_result(path), loaded)


@pytest.mark.parametrize("version", [0, -1])
def test_an_unknown_version_is_refused(saved: Path, version: int) -> None:
    with changed(saved) as file:
        file.attrs["format_version"] = version
    with pytest.raises(UnsupportedResultsVersionError, match="unknown results format") as caught:
        load_solidification_result(saved)
    assert not isinstance(caught.value, NewerResultsVersionError)


def test_the_first_version_is_refused_and_says_what_to_do(saved: Path) -> None:
    """Its fields have the opposite order of axes and would load as a mirrored casting."""
    with changed(saved) as file:
        file.attrs["format_version"] = 1
    with pytest.raises(UnsupportedResultsVersionError, match=r"version 1.*run .* again") as caught:
        load_solidification_result(saved)
    assert not isinstance(caught.value, NewerResultsVersionError)


def test_a_version_beyond_64_bits_is_newer(saved: Path) -> None:
    with changed(saved) as file:
        file.attrs["format_version"] = np.uint64(2**64 - 1)
    with pytest.raises(NewerResultsVersionError):
        load_solidification_result(saved)


@pytest.mark.parametrize("name", [None, np.bytes_("another-format")])
def test_an_hdf5_file_of_another_program_is_refused(tmp_path: Path, name: Any) -> None:
    path = tmp_path / "other.h5"
    with h5py.File(path, "w") as file:
        file["temperature_k"] = np.zeros(3)
        if name is not None:
            file.attrs["format"] = name
    with pytest.raises(CorruptedResultsFileError, match="not a mrFOUNDRY solidification results"):
        load_solidification_result(path)


@pytest.mark.parametrize("content", [b"", b"\x89HDF", b"PK\x03\x04" + bytes(100)])
def test_a_file_that_is_not_hdf5_is_refused(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "results.h5"
    path.write_bytes(content)
    with pytest.raises(CorruptedResultsFileError, match="it is not HDF5"):
        load_solidification_result(path)


def test_a_named_pipe_is_refused_without_waiting(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX named pipes only")
    path = tmp_path / "results.h5"
    os.mkfifo(path)
    # In a process of its own, because the failure would be to wait forever.
    script = """
        import sys
        sys.path.insert(0, sys.argv[1])
        from test_results_file import load_solidification_result
        load_solidification_result(sys.argv[2])
    """
    done = in_a_new_process(script, path)
    assert "is not a results file: it is not a regular file" in done.stderr.splitlines()[-1]


@pytest.mark.skipif(not os.path.exists("/dev/zero"), reason="POSIX devices only")
def test_a_device_is_refused() -> None:
    with pytest.raises(CorruptedResultsFileError, match="it is not a regular file"):
        load_solidification_result("/dev/zero")


# --- damage -----------------------------------------------------------------------------------


def test_a_truncated_file_is_refused(saved: Path) -> None:
    content = saved.read_bytes()
    for size in [*range(0, len(content), 97), len(content) - 1]:
        saved.write_bytes(content[:size])
        with pytest.raises(CorruptedResultsFileError):
            load_solidification_result(saved)


def test_random_damage_is_found_or_harmless(saved: Path) -> None:
    """Whatever byte is wrong: the module's own error, or the very same result."""
    content = saved.read_bytes()
    rng = random.Random(1)
    found = 0
    for _ in range(600):
        damaged = bytearray(content)
        for _ in range(rng.choice([1, 1, 4])):
            damaged[rng.randrange(len(content))] ^= rng.randrange(1, 256)
        saved.write_bytes(damaged)
        try:
            loaded = load_solidification_result(saved)
        except ResultsFileError:
            found += 1
        else:  # a byte that belongs to no structure
            assert_same(loaded, result())
    assert found > 300


# --- the file system --------------------------------------------------------------------------


def test_a_missing_file_and_a_folder_give_the_usual_errors(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_solidification_result(tmp_path / "none.h5")
    for action in (load_solidification_result, partial(save_solidification_result, result())):
        with pytest.raises(IsADirectoryError) as folder:
            action(tmp_path)
        assert folder.value.filename == str(tmp_path)
    with pytest.raises(FileNotFoundError, match="does not exist") as caught:
        save_solidification_result(result(), tmp_path / "none" / "results.h5")
    assert caught.value.filename == str(tmp_path / "none" / "results.h5")
    (tmp_path / "file").write_bytes(b"")
    with pytest.raises(NotADirectoryError, match="is not a folder"):
        save_solidification_result(result(), tmp_path / "file" / "results.h5")
    assert os.listdir(tmp_path) == ["file"]


class FailingFile:
    """An open file whose device fails: reading after the first bytes, or any writing."""

    def __init__(self, handle: Any) -> None:
        self.handle = handle

    def __enter__(self) -> "FailingFile":
        return self

    def __exit__(self, *_: object) -> None:
        self.handle.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.handle, name)

    def readinto(self, _: Any) -> int:
        raise OSError(errno.EIO, "device error")

    def write(self, _: Any) -> int:
        raise OSError(errno.ENOSPC, "no space")


def failing_open(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(path: str, mode: str, **options: Any) -> FailingFile:
        return FailingFile(open(path, mode, **options))

    monkeypatch.setattr(results_file, "open", fail, raising=False)


def test_an_error_of_the_disk_is_not_called_damage(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failing_open(monkeypatch)
    with pytest.raises(OSError, match="device error") as caught:
        load_solidification_result(saved)
    assert (caught.value.errno, caught.value.filename) == (errno.EIO, str(saved))


@pytest.mark.parametrize("damage", ["signature only", "bad address", "bad data", "disk"])
def test_a_kept_error_does_not_crash_the_process_at_its_end(saved: Path, damage: str) -> None:
    """An HDF5 object in a traceback that lives until the interpreter ends crashed it."""
    content = bytearray(saved.read_bytes())
    if damage == "signature only":
        del content[8:]
    elif damage == "bad address":
        content[8:200] = bytes(192)
    elif damage == "bad data":
        content[content.index(b'{"int"') + 3] ^= 1
    saved.write_bytes(content)
    script = """
        import sys
        sys.path.insert(0, sys.argv[1])
        from test_results_file import FailingFile, load_solidification_result, results_file
        if sys.argv[3] == "disk":
            results_file.open = lambda *a, **k: FailingFile(open(*a, **k))
        try:
            load_solidification_result(sys.argv[2])
        except Exception as error:
            error.kept = error  # a cycle, as an error in a log or a window can be part of one
            print(type(error).__name__)
    """
    done = in_a_new_process(script, saved, damage)
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout.strip() == ("OSError" if damage == "disk" else "CorruptedResultsFileError")


def test_the_file_is_closed_after_loading(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handles: list[Any] = []

    def recorded(path: str, mode: str, **options: Any) -> Any:
        handles.append(open(path, mode, **options))  # noqa: SIM115 - closed by the code under test
        return handles[-1]

    monkeypatch.setattr(results_file, "open", recorded, raising=False)
    loaded = load_solidification_result(saved)
    with changed(saved) as file:
        file.attrs["format_version"] = results_file.RESULTS_FORMAT_VERSION + 1
    with pytest.raises(NewerResultsVersionError):
        load_solidification_result(saved)
    assert [handle.closed for handle in handles] == [True, True]
    assert h5py.h5f.get_obj_count(h5py.h5f.OBJ_ALL, h5py.h5f.OBJ_FILE) == 0
    saved.unlink()
    assert loaded.outputs[0].temperature_k[0, 1, 0] == 1000.0


@pytest.mark.parametrize("stage", ["write", "fsync", "replace"])
def test_a_failed_save_leaves_the_old_file(
    saved: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    before = saved.read_bytes()

    def fail(*_: Any, **__: Any) -> None:
        raise OSError(errno.ENOSPC, "no space")

    if stage == "write":
        failing_open(monkeypatch)
    else:
        monkeypatch.setattr(os, stage, fail)
    with pytest.raises(OSError, match="cannot save the results") as caught:
        save_solidification_result(result(warnings=()), saved)
    assert ".tmp" not in str(caught.value)
    assert (caught.value.errno, caught.value.filename) == (errno.ENOSPC, str(saved))
    assert saved.read_bytes() == before
    assert os.listdir(saved.parent) == [saved.name]


@pytest.mark.filterwarnings("error")  # an error that h5py cannot pass on is only a warning
@pytest.mark.parametrize("lasting", [False, True], ids=["once", "from then on"])
@pytest.mark.parametrize(
    ("action", "method"),
    [
        ("save", "seek"),
        ("save", "tell"),
        ("save", "write"),
        ("save", "truncate"),
        ("save", "flush"),
        ("load", "seek"),
        ("load", "tell"),
        ("load", "read"),
        ("load", "readinto"),
    ],
)
def test_any_failed_call_of_the_file_is_an_error_of_the_disk(
    saved: Path, monkeypatch: pytest.MonkeyPatch, action: str, method: str, lasting: bool
) -> None:
    """A buffered file writes when it is moved, so ``seek`` can be the call that fails."""
    before = saved.read_bytes()
    calls, failing_call = 0, sys.maxsize

    class FailingCall:
        def __init__(self, handle: Any) -> None:
            self.handle = handle

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *_: object) -> None:
            self.handle.close()

        def __getattr__(self, name: str) -> Any:
            return self.failing if name == method else getattr(self.handle, name)

        def failing(self, *arguments: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls == failing_call or (lasting and calls > failing_call):
                raise OSError(errno.EIO, "device error")
            return getattr(self.handle, method)(*arguments)

    def run() -> None:
        if action == "save":
            save_solidification_result(result(), saved)
        else:
            load_solidification_result(saved)

    def opened(path: str, mode: str, **options: Any) -> FailingCall:
        return FailingCall(open(path, mode, **options))

    monkeypatch.setattr(results_file, "open", opened, raising=False)
    run()
    good_calls = calls
    assert good_calls > 0
    for number in range(1, good_calls + 1):
        calls, failing_call = 0, number
        with pytest.raises(OSError, match="device error") as caught:
            run()
        assert (caught.value.errno, caught.value.filename) == (errno.EIO, str(saved))
        assert saved.read_bytes() == before
        assert os.listdir(saved.parent) == [saved.name]
    assert h5py.h5f.get_obj_count(h5py.h5f.OBJ_ALL, h5py.h5f.OBJ_FILE) == 0


@pytest.mark.parametrize(
    ("raised", "expected"), [(SystemError, OSError), (KeyboardInterrupt, KeyboardInterrupt)]
)
def test_the_error_of_the_disk_explains_a_later_error_of_the_library(
    saved: Path,
    monkeypatch: pytest.MonkeyPatch,
    raised: type[BaseException],
    expected: type[BaseException],
) -> None:
    before = saved.read_bytes()

    def write(_file: Any, _arrays: Any, _documents: Any, stream: Any) -> None:
        stream.error = OSError(errno.ENOSPC, "no space")
        raise raised("from the library, or from Ctrl+C")

    monkeypatch.setattr(results_file, "_write", write)
    with pytest.raises(expected) as caught:
        save_solidification_result(result(), saved)
    if isinstance(caught.value, OSError):
        assert (caught.value.errno, caught.value.filename) == (errno.ENOSPC, str(saved))
    assert saved.read_bytes() == before
    assert os.listdir(saved.parent) == [saved.name]


def result_to_fill_a_disk(cells: int) -> SolidificationResult:
    """The small result, or one with ``cells`` metal cells along each edge."""
    if cells == 0:
        return result()
    field = frozen(np.linspace(300.0, 900.0, cells**3).reshape((cells,) * 3))
    ids = np.full(field.shape, METAL, dtype=np.uint8)
    return result(
        domain=replace(grid(), material_ids=ids),
        outputs=(OutputState(900.0, field, field, 0.0, 0.0),),
        end_time_s=900.0,
        liquidus_time_s=field,
        solidification_time_s=field,
        thermocouples=(),
    )


@pytest.mark.skipif(os.name == "nt", reason="POSIX resource limits only")
@pytest.mark.parametrize("cells", [0, 9])
def test_a_disk_that_fills_up_leaves_the_old_file(saved: Path, cells: int) -> None:
    """The real thing, at any point of the file; HDF5 on its own crashed the process here.

    With 9 cells along each edge a field is larger than the buffer of the file.
    """
    save_solidification_result(result_to_fill_a_disk(cells), saved)
    before = saved.read_bytes()
    script = """
        import resource, sys
        sys.path.insert(0, sys.argv[1])
        from test_results_file import result_to_fill_a_disk, save_solidification_result
        given = result_to_fill_a_disk(int(sys.argv[4]))
        failed = 0
        for limit in range(0, int(sys.argv[3]), 499):
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, resource.RLIM_INFINITY))
            try:
                save_solidification_result(given, sys.argv[2])
            except OSError as error:
                assert sys.argv[2] in str(error) and ".tmp" not in str(error), error
                failed += 1
            else:
                raise AssertionError(f"saved within {limit} bytes")
        resource.setrlimit(resource.RLIMIT_FSIZE, (resource.RLIM_INFINITY,) * 2)
        save_solidification_result(given, sys.argv[2] + ".new")
        print(failed)
    """
    done = in_a_new_process(script, saved, len(before), cells)
    # No "Exception ignored" either: h5py prints that for an error it cannot pass on.
    assert (done.returncode, done.stderr) == (0, "")
    assert int(done.stdout) > 10
    assert saved.read_bytes() == before
    assert sorted(os.listdir(saved.parent)) == [saved.name, saved.name + ".new"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX symbolic links and file modes only")
def test_links_and_modes_are_kept(tmp_path: Path) -> None:
    folder = tmp_path / "real"
    folder.mkdir()
    target, link = folder / "results.h5", tmp_path / "link.h5"
    link.symlink_to(target)
    old_umask = os.umask(0o022)
    try:
        save_solidification_result(result(), link)  # a dangling link: its target is created
        assert target.stat().st_mode & 0o777 == 0o644
        for mode in (0o600, 0o440):
            target.chmod(mode)
            save_solidification_result(result(warnings=()), link)
            assert target.stat().st_mode & 0o777 == mode
    finally:
        os.umask(old_umask)
    assert link.is_symlink()
    assert not load_solidification_result(link).has_warnings
    assert os.listdir(folder) == ["results.h5"]
    loop = tmp_path / "loop.h5"
    loop.symlink_to(loop)
    with pytest.raises(OSError, match="loop") as caught:
        save_solidification_result(result(), loop)
    assert caught.value.errno == errno.ELOOP


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_the_new_file_is_private_while_it_replaces_a_private_one(
    saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modes: list[int] = []
    write = results_file._write

    def spy(file: h5py.File, *args: Any) -> None:
        (name,) = set(os.listdir(saved.parent)) - {saved.name}
        modes.append((saved.parent / name).stat().st_mode & 0o777)
        write(file, *args)

    monkeypatch.setattr(results_file, "_write", spy)
    saved.chmod(0o600)
    save_solidification_result(result(), saved)
    assert modes == [0o600]


def test_a_name_as_long_as_the_file_system_allows(tmp_path: Path) -> None:
    path = tmp_path / ("é" * 126 + ".h5")  # 255 bytes in UTF-8
    save_solidification_result(result(), path)
    assert load_solidification_result(path).remelted_cells == 1


# --- without h5py ---------------------------------------------------------------------------


def test_only_saving_and_loading_need_h5py(tmp_path: Path) -> None:
    path = tmp_path / "results.h5"
    script = """
        import sys
        sys.modules["h5py"] = None  # makes every import of it fail
        import mrfoundry.solid
        import mrfoundry.workflow
        path = sys.argv[2]
        for call in (
            lambda: mrfoundry.solid.save_solidification_result(None, path),
            lambda: mrfoundry.solid.load_solidification_result(path),
        ):
            try:
                call()
            except ImportError as error:
                print(error.name, error)
    """
    done = in_a_new_process(script, path)
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert len(lines) == 2
    assert all(line.startswith("h5py ") and "extra 'results'" in line for line in lines)
    assert not path.exists()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
def test_a_file_that_is_not_regular_is_not_replaced(tmp_path: Path) -> None:
    # Issue #2574. The pipe stands for a device, which a save must never replace.
    pipe = tmp_path / "run.h5"
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(pipe)
    with pytest.raises(OSError, match=r"cannot save the results: .*not a regular file") as caught:
        save_solidification_result(result(), pipe)
    assert caught.value.errno == errno.EINVAL
    assert caught.value.filename == str(pipe)
    assert pipe.is_fifo()
    assert list(tmp_path.iterdir()) == [pipe]
