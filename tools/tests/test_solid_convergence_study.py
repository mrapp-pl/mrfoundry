"""Tests for ``tools/solid_convergence_study.py``. All materials are fictitious."""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable

TOOLS = Path(__file__).resolve().parents[1]


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "solid_convergence_study", TOOLS / "solid_convergence_study.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def test_materials_say_that_they_are_fictitious() -> None:
    materials = tool.solver_materials(tool.METAL, tool.SAND, math.inf)
    for material in materials.values():
        assert material.id.startswith("fictitious_")
        for resolved in material.entries.values():
            assert "Fictitious" in resolved.entry.description
            assert resolved.entry.source == "TODO(source)"


@pytest.mark.parametrize("name", ["cube", "sphere", "turned_cube"])
def test_the_computed_part_gives_the_time_of_the_whole(name: str) -> None:
    body = getattr(tool, name)(0.04)
    part = tool.run_solver(body, 0.005, 300.0, 0.02)
    whole = tool.run_solver(body, 0.005, 300.0, 0.02, whole=True)
    assert part.cells <= whole.cells / 4
    assert part.solid_s == pytest.approx(whole.solid_s, rel=1e-9)
    assert part.area_ratio == pytest.approx(whole.area_ratio, rel=1e-9)
    # The rule of the solver sees the warming that the study calculates on its own.
    assert part.warming_k == pytest.approx(whole.warming_k, rel=1e-6)
    assert whole.box_warning_k == pytest.approx(whole.warming_k, rel=1e-6)
    assert part.box_warning_k is None


def test_a_part_that_is_no_mirror_image_is_refused() -> None:
    table = MaterialTable(
        (
            MaterialEntry(1, "fictitious_alloy", MaterialCategory.CASTING),
            MaterialEntry(2, "fictitious_sand", MaterialCategory.SAND),
        )
    )
    ids = np.full((4, 3, 3), 2, dtype=np.uint8)
    ids[1, 1, 1] = 1
    domain = MaterialDomain(ids, (0.0, 0.0, 0.0), (0.01,) * 3, table)
    with pytest.raises(ValueError, match="not mirror images"):
        tool.keep_part(domain, ("half", "all", "all"))
    # Three cells are mirror images, but there is no face in their middle to cut at.
    part, kept = tool.keep_part(domain, ("all", "half", "one"))
    assert kept == ["all", "all", "one"]
    assert part.shape == (4, 3, 1)
    assert part.origin_m == pytest.approx((0.0, 0.0, 0.01))


def test_area_and_volume_of_the_voxels() -> None:
    plate = tool.run_solver(tool.plate(0.02), 0.005, 3000.0, 0.02)
    assert (plate.area_ratio, plate.volume_ratio) == pytest.approx((1.0, 1.0), rel=1e-9)
    # Quarter of a circle of 4 cells radius: 13 cells, 8 faces.
    cylinder = tool.run_solver(tool.cylinder(0.04), 0.005, 3000.0, 0.02)
    assert cylinder.area_ratio == pytest.approx(8.0 / (2.0 * math.pi), rel=1e-9)
    assert cylinder.volume_ratio == pytest.approx(13.0 / (4.0 * math.pi), rel=1e-9)


@pytest.mark.parametrize("contact", [300.0, math.inf])
def test_both_programs_agree_on_the_same_cells(contact: float) -> None:
    voxel = 0.02 / 4
    even = tool.reference(
        "plate", 0.02, contact, 0.05, metal_voxel_m=voxel, sand_voxel_m=voxel
    ).solidification_time_s
    run = tool.run_solver(tool.plate(0.02), voxel, contact, 0.05, safety_factor=0.02)
    assert run.solid_s == pytest.approx(even, rel=1e-4)


def test_the_error_depends_on_contact_times_wall_only() -> None:
    """Five times the wall with a fifth of h takes 25 times as long, on every grid."""
    thin = tool.run_solver(tool.plate(0.008), 0.002, 2000.0, 0.04)
    thick = tool.run_solver(tool.plate(0.04), 0.010, 400.0, 0.2)
    assert thick.solid_s == pytest.approx(25.0 * thin.solid_s, rel=1e-6)


def test_too_little_sand_never_freezes_the_metal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool, "END_TIME_S", 500.0)
    run = tool.run_solver(tool.plate(0.02), 0.005, math.inf, 0.005)
    assert math.isnan(run.solid_s)
    assert tool.number(run.solid_s) == "-"


def test_order_and_limit() -> None:
    values = [10.0 + 3.0 * h**1.5 for h in (4.0, 2.0, 1.0)]
    assert tool.observed_order(*values) == pytest.approx(1.5)
    assert tool.extrapolated(*values) == pytest.approx(10.0)
    for values in ([1.0, 2.0, 1.5], [1.0, 2.0, 4.0], [1.0, 2.0, 2.0]):
        assert tool.observed_order(*values) is None
        assert tool.extrapolated(*values) is None


def test_main_prints_tables_and_writes_json(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    out = tmp_path / "study.json"
    arguments = ["grid-plate", "--contacts", "perfect", "--voxels", "2", "4", "8"]
    assert tool.main([*arguments, "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert text.startswith("All materials are fictitious.")
    record = json.loads(out.read_text(encoding="utf-8"))
    assert record["materials"] == "fictitious"
    runs = record["parts"]["grid-plate"]
    assert [run["voxels"] for run in runs] == pytest.approx([2, 4, 8])
    errors = [run["error"] for run in runs]
    assert errors[0] > errors[1] > errors[2] > 0.0
    assert f"{100.0 * errors[2]:+.2f} %" in text


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["no-such-part"],
        ["grid-plate", "--voxels", "3"],
        ["grid-plate", "--voxels", "4", "6"],
        ["grid-plate", "--contacts", "0"],
        ["grid-plate", "--out", "no-such-folder/study.json"],
    ],
)
def test_bad_arguments_end_before_any_run(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        tool.main(arguments)
    assert error.value.code == 2
