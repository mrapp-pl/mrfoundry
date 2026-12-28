"""The inputs and material values that a window shows before a solidification run.

Every value is FICTITIOUS. The expected ones are those that ``mrf solidify`` prints.
"""

import importlib
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app import solidification_preview
from mrfoundry.app.solidification_job import (
    InputsChangedError,
    SolidificationRequest,
    solidification_estimate_job,
)
from mrfoundry.app.solidification_preview import SolidificationPreview, solidification_preview_job

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
fake = helpers.fake


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    return helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))


def _request(bench: Any) -> SolidificationRequest:
    return SolidificationRequest(bench.project, bench.inputs, bench.profile)


def _preview(bench: Any) -> SolidificationPreview:
    return solidification_preview_job(_request(bench))(lambda _stage: None)


def test_the_estimate_is_that_of_the_estimate_job(bench: Any) -> None:
    stages: list[str] = []
    expected = solidification_estimate_job(_request(bench))(stages.append)
    found: list[str] = []

    preview = solidification_preview_job(_request(bench))(found.append)

    assert found == stages
    assert preview.estimate.hashes == expected.hashes  # the run compares them
    assert preview.estimate.warnings == expected.warnings
    assert preview.estimate.estimate is not None
    assert expected.estimate is not None
    assert preview.estimate.estimate.cells == expected.estimate.cells
    assert preview.given.sand_material == fake.SAND
    assert [body.name for body in preview.given.bodies] == ["riser 1", "plate"]


def test_the_values_of_every_material_and_contact(bench: Any) -> None:
    preview = _preview(bench)

    assert preview.alloy_id == fake.ALLOY
    assert [(row.name, row.uses) for row in preview.materials] == [
        (fake.ALLOY, ("alloy",)),
        (fake.SAND, ("sand",)),
        (fake.CHILL, ("chill",)),
        (fake.SAND, ()),
        (fake.CHILL, ()),
    ]
    values = [
        {value.prop: (value.first, value.last) for value in row.values} for row in preview.materials
    ]
    assert values[0] == {
        "density_solid_kg_per_m3": (1000.0, 1000.0),
        "melting_temperature_k": (800.0, 800.0),
        "latent_heat_j_per_kg": (5.0e4, 5.0e4),
        "specific_heat_j_per_kg_k": (100.0, 100.0),
        "thermal_conductivity_w_per_m_k": (10.0, 10.0),
    }
    assert values[1]["thermal_conductivity_w_per_m_k"] == (1.0, 1.0)
    assert values[2]["thermal_conductivity_w_per_m_k"] == (50.0, 50.0)
    assert values[3] == values[4] == {"heat_transfer_coefficient_w_per_m2_k": (1000.0, 1000.0)}
    table = preview.materials[0].values[-1]
    assert (table.from_k, table.to_k, table.unit) == (200.0, 2500.0, "W/(m*K)")


def test_a_table_gives_its_range_and_a_solid_fraction_where_the_metal_freezes() -> None:
    from mrfoundry.core.materials import SourceRef, TableProperty

    def table(prop: str, unit: str, values: tuple[float, ...], **more: Any) -> TableProperty:
        return TableProperty.model_validate(
            {
                "property": prop,
                "unit": unit,
                "temperature_k": (300.0, 700.0, 900.0, 1200.0),
                "values": values,
                "description": "FICTITIOUS.",
                "confidence": "medium",
                "origin": "literature",
                "source": SourceRef(bibtex_key="Fake2000", page="1"),
                **more,
            }
        )

    heat = table("specific_heat_j_per_kg_k", "J/(kg*K)", (500.0, 900.0, 700.0, 600.0))
    found = solidification_preview._value(heat, only_checked=False)
    assert (found.first, found.last, found.from_k, found.to_k) == (500.0, 900.0, 300.0, 1200.0)

    fraction = table("solid_fraction", "1", (1.0, 1.0, 0.0, 0.0), basis="mass")
    found = solidification_preview._value(fraction, only_checked=False)
    assert (found.first, found.last, found.from_k, found.to_k) == (1.0, 0.0, 700.0, 900.0)
    assert found.basis == "mass"


def test_missing_inputs_leave_the_rest_of_the_file(bench: Any) -> None:
    bench.write(helpers.INPUTS.replace("end_time_s = 1000.0\n", ""))

    preview = _preview(bench)

    assert [line.split(":")[0] for line in preview.estimate.missing] == ["end_time_s"]
    assert preview.estimate.estimate is None
    assert preview.materials == ()
    assert preview.given.end_time_s is None
    assert preview.given.sand_material == fake.SAND


@pytest.mark.parametrize("changed", ["inputs", "profile"])
def test_a_file_changed_after_the_estimate_is_refused(
    bench: Any, changed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In this process, where the estimate can be followed by a change."""
    monkeypatch.setattr("mrfoundry.app.solidification_job._name_temporary_paths", lambda *_: None)
    monkeypatch.setattr("tempfile.tempdir", str(bench.folder))
    estimate_job = solidification_preview._estimate_job

    def estimate_then_change(*args: Any) -> Any:
        estimate = estimate_job(*args)
        path = bench.inputs
        if changed == "profile":
            path = bench.profile / "materials" / f"{fake.SAND}.toml"
        path.write_text(path.read_text("utf-8").replace("1000.0", "1001.0"), "utf-8")
        return estimate

    monkeypatch.setattr(solidification_preview, "_estimate_job", estimate_then_change)

    with pytest.raises(InputsChangedError) as caught:
        solidification_preview._preview_job(
            lambda _stage: None,  # type: ignore[arg-type]
            _request(bench),
            str(bench.folder),
        )
    assert caught.value.path == getattr(bench, changed)
