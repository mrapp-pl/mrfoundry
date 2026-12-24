"""Tests for ``tools/solid_convergence_study.py``. All materials are fictitious."""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from functools import partial
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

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
    # Eighth of a sphere of 2 cells radius: 4 of 8 cells, 3 of 4 columns along each axis.
    sphere = tool.run_solver(tool.sphere(0.04), 0.010, 3000.0, 0.02)
    assert sphere.area_ratio == pytest.approx(9.0 / (2.0 * math.pi), rel=1e-9)
    assert sphere.volume_ratio == pytest.approx(4.0 / (4.0 / 3.0 * math.pi), rel=1e-9)


def test_staircase_area_is_the_mean_over_the_wall() -> None:
    """The mean of ``|nx| + |ny| + |nz|``, summed over many directions."""
    angle = (np.arange(1000) + 0.5) * math.pi / 1000.0
    around = np.mean(np.abs(np.cos(angle)) + np.abs(np.sin(angle)))
    assert tool.STAIRCASE_AREA_RATIO["cylinder"] == pytest.approx(around, rel=1e-5)
    # Equal steps of the height on a sphere are equal areas.
    height = (np.arange(1000) + 0.5) / 1000.0
    over = np.mean(np.sqrt(1.0 - height**2)) * around + np.mean(height)
    assert tool.STAIRCASE_AREA_RATIO["sphere"] == pytest.approx(over, rel=1e-4)


@pytest.mark.parametrize(
    ("shape", "wall_m", "sand_m", "contact", "with_200_s", "with_400_s"),
    [
        ("plate", 0.02, 0.1, math.inf, 145.44934, 145.43261),
        ("cylinder", 0.04, 0.06, 300.0, 228.35682, 228.33772),
        ("sphere", 0.04, 0.03, math.inf, 65.69233, 65.66536),
    ],
)
def test_the_reference_is_that_of_the_report(
    shape: str, wall_m: float, sand_m: float, contact: float, with_200_s: float, with_400_s: float
) -> None:
    """Stored results of part ``reference``, own values of this tool."""
    solution = tool.reference(shape, wall_m, contact, sand_m)
    assert solution.solidification_time_s == pytest.approx(with_200_s, rel=2e-5)
    assert solution.solidification_time_s == pytest.approx(with_400_s, rel=5e-4)


@pytest.mark.parametrize("contact", [300.0, math.inf])
def test_both_programs_agree_on_the_same_cells(contact: float) -> None:
    voxel_m = 0.02 / 4
    even = tool.reference(
        "plate", 0.02, contact, 0.05, metal_voxel_m=voxel_m, sand_voxel_m=voxel_m
    ).solidification_time_s
    run = tool.run_solver(tool.plate(0.02), voxel_m, contact, 0.05, safety_factor=0.02)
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


def test_curve_errors_by_hand() -> None:
    run = SimpleNamespace(
        history_s=np.array([0.0, 1.0, 2.0]),
        history_k=np.array([[10.0, 0.0], [20.0, 0.0], [30.0, 0.0]]),
    )
    times_s = np.array([0.5, 1.0, 1.5, 9.0])  # the last one lies after the run
    curves_k = np.array([[15.0, 0.0], [20.0, 3.0], [29.0, 0.0], [99.0, 99.0]])
    first, second = tool.curve_errors(run, times_s, curves_k)
    assert first == pytest.approx({"rms_k": 4.0 / math.sqrt(3.0), "max_k": 4.0, "at_s": 1.5})
    assert second == pytest.approx({"rms_k": math.sqrt(3.0), "max_k": 3.0, "at_s": 1.0})


def test_equal_volume_wall() -> None:
    assert tool.equal_volume_wall_m(tool.cylinder(0.04), 4.0) == pytest.approx(0.08)
    assert tool.equal_volume_wall_m(tool.sphere(0.04), 8.0) == pytest.approx(0.08)


def test_material_variants_change_one_property_by_the_factor_in_their_name() -> None:
    changed = {}
    for name, media in tool.material_variants().items():
        for medium, original in zip(media, (tool.METAL, tool.SAND), strict=True):
            for field, value in vars(medium).items():
                same = value is getattr(original, field) or value == getattr(original, field)
                if not same and not name.startswith("heat peak"):
                    assert name not in changed
                    changed[name] = (medium.latent_heat_j_per_kg > 0.0, field, value)
    k_metal, k_sand = (np.array(m.conductivity_w_per_m_k) for m in (tool.METAL, tool.SAND))
    latent = tool.METAL.latent_heat_j_per_kg
    conductivity = "conductivity_w_per_m_k"
    assert changed == {
        "latent heat x 0.5": (True, "latent_heat_j_per_kg", 0.5 * latent),
        "latent heat x 2": (True, "latent_heat_j_per_kg", 2.0 * latent),
        "solidus 1500 K instead of 1700 K": (True, "solidus_k", 1500.0),
        "metal conductivity x 0.5": (True, conductivity, tuple(0.5 * k_metal)),
        "metal conductivity x 4": (True, conductivity, tuple(4.0 * k_metal)),
        "sand conductivity x 0.5": (False, conductivity, tuple(0.5 * k_sand)),
        "sand conductivity x 2": (False, conductivity, tuple(2.0 * k_sand)),
        "sand conductivity 1 everywhere": (False, conductivity, (1.0, 1.0, 1.0)),
    }


def rows_of(text: str) -> list[list[str]]:
    """The cells of all tables in ``text``, without the lines under the headers."""
    lines = [line for line in text.splitlines() if line.startswith("|") and "---" not in line]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]


def share(cell: str) -> float:
    """The number of a cell such as ``+4.6 %``."""
    return float(cell.removesuffix(" %"))


def test_the_sand_needs_the_fine_grid_and_not_the_metal() -> None:
    text, records = tool.sand_or_metal_study(tool.Options(contacts=(300.0,)))
    header, row = rows_of(text)
    assert header[1:] == ["both coarse", "only metal coarse", "only sand coarse"]
    both, metal, sand = (share(cell) for cell in row[1:])
    assert -1.0 < metal < 0.0
    assert sand > both > 4.0
    by_shells = {
        (r["metal_shell_m"] is None, r["sand_shell_m"] is None): r["error"] for r in records
    }
    assert 100.0 * by_shells[False, True] == pytest.approx(metal, abs=0.051)
    assert 100.0 * by_shells[True, False] == pytest.approx(sand, abs=0.051)


def test_staircase_divides_the_contact_by_the_area_ratio() -> None:
    text, records = tool.staircase_study((300.0,), (4,), limit_voxels=(2, 4, 8))
    by_case = {(r["body"], r["contact_divided_by"] != 1.0): r for r in records}
    assert set(by_case) == {
        ("cube", False),
        *((name, d) for name in ("cube, 45 deg", "cylinder", "sphere") for d in (False, True)),
    }
    for name in ("cube, 45 deg", "cylinder", "sphere"):
        plain, divided = by_case[name, False], by_case[name, True]
        assert divided["contact_divided_by"] == plain["area_ratio"] > 1.0
        assert divided["solid_s"] > 1.03 * plain["solid_s"]
    turned, along = by_case["cube, 45 deg", False], by_case["cube", False]
    assert turned["reference_s"] == along["reference_s"]
    assert len(rows_of(text)) == 1 + len(records)


@pytest.fixture
def coarse_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    """A quarter of the shells, for tests that do not depend on the last digits."""
    monkeypatch.setattr(tool, "reference", partial(tool.reference, shells=50))


@pytest.mark.usefixtures("coarse_reference")
def test_sand_box_flags_the_boxes_that_got_hot() -> None:
    text, records = tool.sand_box_study((0.01, 0.04), (0.75, 3.0))
    assert len(records) == 12
    for record in records:
        assert record["warned"] == (record["outer_warming_k"] > 15.0)
    whole = [r for r in records if not r["independent"]]
    # 40 mm are not enough for the plate at h = 300: it stays hot for longest.
    assert [r["warned"] for r in whole] == [True, False, True, False, True, True, True, False]
    assert all(r["change_from_thickest"] > 0.02 for r in whole if r["sand_m"] == 0.01)
    assert [r["warned"] for r in records if r["independent"]] == [True, False] * 2
    answers = [row[-1] for row in rows_of(text) if row[-1] in ("yes", "no")]
    assert answers == ["yes" if r["warned"] else "no" for r in records]


@pytest.mark.parametrize(("ratio", "layers"), [(3.5, 3), (3.5, 4), (4.1, 5)])
@pytest.mark.parametrize("name", ["plate", "cube"])
def test_a_wall_between_two_numbers_of_layers(name: str, ratio: float, layers: int) -> None:
    body = getattr(tool, name)(0.04)
    alignment = tool.offset_alignment(body, even=layers % 2 == 0)
    run = tool.run_solver(body, 0.04 / ratio, 300.0, 0.03, alignment=alignment)
    assert run.voxels == pytest.approx(ratio)
    dimensions = 1 if name == "plate" else 3
    assert run.volume_ratio == pytest.approx((layers / ratio) ** dimensions)
    # The same cells as a wall of that many whole voxels.
    whole = getattr(tool, name)(0.04 * layers / ratio)
    same = tool.run_solver(whole, 0.04 / ratio, 300.0, 0.03)
    assert run.solid_s == pytest.approx(same.solid_s, rel=1e-9)


def test_offset_study_compares_with_the_true_wall(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool, "cube_limit_s", lambda *_: 150.0)
    text, records = tool.offset_study(tool.Options(contacts=(300.0,)), (3.5,))
    exact = tool.reference("plate", 0.02, 300.0, 0.1).solidification_time_s
    assert [r["reference_s"] for r in records] == [exact, exact, 150.0, 150.0]
    thin, thick = (share(row[-1]) for row in rows_of(text)[1:3])
    assert thin < -10.0
    assert thick > 25.0


def test_the_reference_of_the_cube_is_the_extrapolated_value() -> None:
    options = tool.Options(contacts=(300.0,), voxels=(2, 4, 8))
    _, records = tool.grid_study(tool.cube(0.04), 0.03, options)
    limit = tool.extrapolated(*(r["solid_s"] for r in records))
    assert limit < records[-1]["solid_s"]
    for record in records:
        assert record["reference_s"] == record["extrapolated_s"] == limit
        assert record["error"] == pytest.approx(record["solid_s"] / limit - 1.0)
    assert tool.cube_limit_s(0.04, 300.0, 0.03, (2, 4, 8)) == pytest.approx(limit)


@pytest.mark.usefixtures("coarse_reference")
def test_grid_study_of_a_sphere_gives_the_time_for_the_staircase_area() -> None:
    options = tool.Options(contacts=(300.0,), voxels=(4,))
    _, (record,) = tool.grid_study(tool.sphere(0.04), 0.03, options)
    wide = tool.reference("sphere", 0.04, 450.0, 0.03).solidification_time_s
    assert record["reference_with_staircase_area_s"] == wide
    assert wide < 0.9 * record["reference_s"]


def test_curved_errors_are_plus_when_the_solver_is_too_slow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool, "CURVED_VOXELS", (4,))
    _, records = tool.curved_voxels_study(tool.Options(contacts=(math.inf,)))
    for record in records:
        assert record["error"] == pytest.approx(record["solid_s"] / record["reference_s"] - 1.0)
        assert record["error"] > 0.25
        # The voxels hold less metal than the solid, so against their own volume it is worse.
        assert record["volume_ratio"] < 1.0
        assert record["error_from_equal_volume"] > record["error"]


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
    # Two points in the metal and two in the sand, each compared with the reference there.
    largest: list[list[Any]] = [[c["max_k"] for c in run["curve_errors"]] for run in runs]
    assert all(at_8 < 0.7 * at_2 for at_2, at_8 in zip(largest[0], largest[2], strict=True))
    assert max(largest[2]) < 80.0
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
