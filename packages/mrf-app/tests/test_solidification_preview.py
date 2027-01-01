"""The inputs and material values that a window shows before a solidification run.

Every value is FICTITIOUS. The expected ones are those that ``mrf solidify`` prints.
"""

import importlib
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from mrfoundry.app import solidification_job, solidification_preview
from mrfoundry.app.solidification_job import (
    SolidificationRequest,
    solidification_estimate_job,
)
from mrfoundry.app.solidification_preview import (
    SolidificationPreview,
    StartTemperature,
    solidification_preview_job,
)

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
    assert preview.body_sizes_m[0] == pytest.approx((0.02, 0.02, 0.02))
    assert preview.body_sizes_m[1] == pytest.approx((0.01, 0.02, 0.02))


def test_the_time_of_the_preparation_covers_reading_and_preparing(
    bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    now_s = [100.0]
    read, prepare = solidification_job._read, solidification_job._prepare

    def slow_read(*args: Any) -> Any:
        now_s[0] += 3.0
        return read(*args)

    def slow_prepare(*args: Any) -> Any:
        now_s[0] += 40.0
        return prepare(*args)

    monkeypatch.setattr(
        solidification_preview, "time", SimpleNamespace(perf_counter=lambda: now_s[0])
    )
    monkeypatch.setattr(solidification_preview, "_read", slow_read)
    monkeypatch.setattr(solidification_preview, "_prepare", slow_prepare)
    monkeypatch.setattr(solidification_preview, "_name_temporary_paths", lambda *_args: None)

    def report(_stage: Any) -> None:
        pass

    def preparation_s() -> float | None:
        job: Any = solidification_preview._preview_job
        preview: SolidificationPreview = job(report, _request(bench), None)
        return preview.preparation_s

    assert preparation_s() == 43.0
    bench.write(fake.INPUTS.replace("end_time_s", "# "))
    assert preparation_s() is None  # nothing was prepared


def test_the_values_of_every_material_and_contact(bench: Any) -> None:
    preview = _preview(bench)

    assert preview.prepared is not None
    assert preview.prepared.pour == StartTemperature(1000.0, ("FakePour2000",), False)
    assert preview.prepared.casting_size_m == pytest.approx((0.04,) * 3)
    assert preview.prepared.spacing_m == pytest.approx((0.005,) * 3)
    materials = preview.prepared.materials
    assert [(row.name, row.uses) for row in materials] == [
        (fake.ALLOY, ("alloy",)),
        (fake.SAND, ("sand",)),
        (fake.CHILL, ("chill",)),
        (fake.SAND, ()),
        (fake.CHILL, ()),
    ]
    values = [{value.prop: (value.first, value.last) for value in row.values} for row in materials]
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
    table = materials[0].values[-1]
    assert (table.from_k, table.to_k, table.unit) == (200.0, 2500.0, "W/(m*K)")


def test_a_table_gives_its_range_and_a_solid_fraction_where_the_metal_freezes() -> None:
    from mrfoundry.core.materials import TableProperty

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
                "source": {"bibtex_key": "Fake2000", "page": "1"},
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
    assert preview.prepared is None
    assert preview.given.end_time_s is None
    assert preview.given.sand_material == fake.SAND


def test_a_missing_contact_that_only_the_grid_shows_is_named(bench: Any) -> None:
    (bench.profile / "materials" / f"contact_{fake.CHILL}.toml").unlink()

    preview = _preview(bench)

    assert preview.estimate.missing == (
        f"interface of {fake.ALLOY} and {fake.CHILL}: heat_transfer_coefficient_w_per_m2_k",
    )
    assert preview.estimate.estimate is None
    assert preview.prepared is None
    # Those of the grid are not known; the one of the riser model is.
    assert [warning.message[:9] for warning in preview.estimate.warnings] == ["riser 1: "]


def test_a_contact_that_the_metal_does_not_have_is_left_out(bench: Any) -> None:
    import trimesh

    away = trimesh.creation.box(bounds=((50, 10, 10), (55, 30, 30)))  # 10 mm beside the cube
    away.export(bench.folder / "chill.stl")

    prepared = _preview(bench).prepared

    assert prepared is not None
    assert [row.name for row in prepared.materials if not row.uses] == [fake.SAND]
    assert fake.CHILL in [row.name for row in prepared.materials]


def test_only_a_solid_fraction_makes_liquidus_and_solidus_mere_checks() -> None:
    from types import SimpleNamespace

    from mrfoundry.core.materials import ScalarProperty

    liquidus = ScalarProperty.model_construct(prop="liquidus_temperature_k", value=900.0, unit="K")
    alloy: Any = SimpleNamespace(entries={"a": SimpleNamespace(entry=liquidus)})
    assert [row.only_checked for row in solidification_preview._values(alloy)] == [False]

    fraction = SimpleNamespace(
        prop="solid_fraction",
        basis="mass",
        unit="1",
        temperature_k=(700.0, 900.0),
        values=(1.0, 0.0),
    )
    alloy.entries["b"] = SimpleNamespace(entry=fraction)
    assert [row.only_checked for row in solidification_preview._values(alloy)] == [True, False]
