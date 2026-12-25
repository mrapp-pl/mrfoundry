"""Tests of the warning that the freezing zone is too thin for the local solidification times.

Expected values are hand calculations. All materials are fictitious and in SI units.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Adiabatic,
    EvaluationSolidFraction,
    InstantFill,
    Niyama,
    ObservedRun,
    ObservedStep,
    ObserverReport,
    OuterCondition,
    OuterConditions,
    PrescribedTemperature,
    RunSettings,
    Side,
    SolidificationResult,
    ThermalState,
    simulate_solidification,
)
from mrfoundry.solid.local_time_check import FREEZING_ZONE_QUANTITY, LocalTimeCheck
from mrfoundry.solid.metal_gradient import MetalGradient

type Array = NDArray[np.float64]

METAL, SAND = 1, 2
TABLE = MaterialTable(
    (
        MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
    )
)
CUBIC = (0.01, 0.01, 0.01)
EVEN = {700.0: 1.0, 800.0: 0.0}
"""Freezes evenly from 800 down to 700 K, so half of its freezing heat is gone at 750 K."""


def entry(prop: str, unit: str, given: float | dict[float, float], **extra: Any) -> dict[str, Any]:
    values: dict[str, Any] = (
        {"temperature_k": list(given), "values": list(given.values())}
        if isinstance(given, dict)
        else {"value": given, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}
    )
    return {
        "property": prop,
        "unit": unit,
        "description": "Fictitious.",
        "confidence": "low",
        "origin": "literature",
        "source": {"bibtex_key": "Fixture2000", "page": "1"},
        **values,
        **extra,
    }


def material(name: str, *entries: dict[str, Any], **fields: Any) -> ResolvedMaterial:
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material for tests, not a real one.",
            "properties": [e for e in entries if "value" in e],
            "tables": [e for e in entries if "values" in e],
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


THERMAL = (
    entry("density_solid_kg_per_m3", "kg/m3", 1000.0, at_temperature_k=300.0),
    entry("thermal_conductivity_w_per_m_k", "W/(m*K)", {200.0: 10.0, 1300.0: 10.0}),
    entry("specific_heat_j_per_kg_k", "J/(kg*K)", {200.0: 100.0, 1300.0: 100.0}),
)


def alloy(freezing: dict[float, float] | float) -> ResolvedMaterial:
    where = (
        entry("solid_fraction", "1", {200.0: 1.0, **freezing, 1300.0: 0.0}, basis="mass")
        if isinstance(freezing, dict)
        else entry("melting_temperature_k", "K", freezing)
    )
    return material(
        "fictitious_alloy",
        *THERMAL,
        entry("latent_heat_j_per_kg", "J/kg", 50000.0),
        where,
        kind="alloy",
        family="cast_steel",
        thermal_model="cp_latent",
    )


OTHERS = (
    material("fictitious_sand", *THERMAL, kind="mold"),
    material(
        "fictitious_contact",
        entry("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", 1000.0),
        kind="interface",
        alloy_id="fictitious_alloy",
        mold_id="fictitious_sand",
    ),
)


def simulate(
    ids: Any,
    freezing: dict[float, float] | float,
    *observers: Any,
    end_s: float,
    spacing_m: tuple[float, float, float] = CUBIC,
) -> SolidificationResult:
    """A run from 1000 K whose low x side is held at 400 K; the other sides are adiabatic."""
    sides: dict[Side, OuterCondition] = {side: Adiabatic() for side in Side}
    sides[Side.X_MIN] = PrescribedTemperature(400.0)
    return simulate_solidification(
        MaterialDomain(np.asarray(ids, dtype=np.uint8), (0.0, 0.0, 0.0), spacing_m, TABLE),
        {m.id: m for m in (alloy(freezing), *OTHERS)},
        initial=InstantFill(1000.0, 300.0),
        settings=RunSettings(end_time_s=end_s),
        outer=OuterConditions(sides),
        observers=observers,
    )


class Keeper:
    """An observer that keeps the run it is given and a check that follows it."""

    name = "keeper"

    def start(self, run: ObservedRun) -> None:
        self.run = run
        self.check = LocalTimeCheck(run.problem, run.metal_table, run.metal_cells)

    def observe(self, step: ObservedStep) -> None:
        after = step.new.enthalpy_j_per_m3.reshape(-1)[self.run.metal_cells]
        self.check.record(step.old, step.new, after)

    def finish(self) -> ObserverReport:
        return ObserverReport()

    def state(self, temperature_k: Any) -> ThermalState:
        problem = self.run.problem
        temperature = np.array(np.broadcast_to(temperature_k, problem.shape), dtype=np.float64)
        flat = temperature.reshape(-1)
        enthalpy = problem.per_cell(
            lambda number, cells: problem.enthalpy_tables[number].enthalpy_j_per_m3(flat[cells])
        )
        return ThermalState(enthalpy, temperature)


def stage(
    ids: Any,
    fields_k: Sequence[Any],
    freezing: dict[float, float] | float = EVEN,
    spacing_m: tuple[float, float, float] = CUBIC,
) -> LocalTimeCheck:
    """A check that has seen steps from each of the given temperature fields to the next one."""
    keeper = Keeper()
    simulate(ids, freezing, keeper, end_s=1e-9, spacing_m=spacing_m)
    check = LocalTimeCheck(keeper.run.problem, keeper.run.metal_table, keeper.run.metal_cells)
    states = [keeper.state(field) for field in fields_k]
    for old, new in itertools.pairwise(states):
        check.record(old, new, new.enthalpy_j_per_m3.reshape(-1)[keeper.run.metal_cells])
    return check


def along_x(*values: float) -> Array:
    return np.array(values, dtype=np.float64)[:, None, None]


def zone_warnings(result: SolidificationResult) -> list[RuleWarning]:
    return [w for w in result.warnings if w.quantity == FREEZING_ZONE_QUANTITY]


# --- the width of the zone ------------------------------------------------------------------


@pytest.mark.parametrize(("spacing_m", "voxels"), [(CUBIC, 5.0), ((0.01, 0.02, 0.01), 2.5)])
def test_the_width_of_the_zone_by_hand(
    spacing_m: tuple[float, float, float], voxels: float
) -> None:
    # 20 K from cell to cell along x is 2000 K/m, so the range of 100 K is 0.05 m wide: five
    # voxels of 0.01 m. The longest edge counts, also where it is not the one along the gradient.
    field = along_x(710.0, 730.0, 750.0, 770.0, 790.0)
    check = stage(np.full((5, 2, 2), METAL), [field + 2.0, field - 2.0], spacing_m=spacing_m)
    # Only the middle layer passes 750 K.
    seen = check.voxels.reshape(5, 2, 2)
    np.testing.assert_allclose(seen[2], voxels, rtol=1e-6)
    assert np.all(np.isnan(seen[[0, 1, 3, 4]]))


def test_a_cell_that_warms_up_again_gets_its_last_value() -> None:
    ids = np.full((3, 2, 2), METAL)
    steep, flat = along_x(-20.0, 0.0, 20.0), along_x(-10.0, 0.0, 10.0)
    twice = [steep + 752.0, steep + 748.0, flat + 752.0]
    assert np.all(np.isnan(stage(ids, twice).voxels.reshape(3, 2, 2)[1]))
    again = stage(ids, [*twice, flat + 748.0]).voxels.reshape(3, 2, 2)[1]
    np.testing.assert_allclose(again, 10.0, rtol=1e-6)


def test_metal_without_a_gradient_has_a_zone_without_end() -> None:
    check = stage(np.full((3, 3, 3), METAL), [760.0, 740.0])
    assert np.all(np.isinf(check.voxels))
    assert check.warnings(np.ones(27, dtype=np.bool_)) == []


def test_metal_one_cell_thick_is_not_judged() -> None:
    ids = np.full((3, 3, 3), SAND)
    ids[1] = METAL
    check = stage(ids, [760.0, 740.0])
    assert np.all(np.isnan(check.voxels))
    assert check.warnings(np.ones(9, dtype=np.bool_)) == []


def test_the_width_is_that_of_the_niyama_value() -> None:
    keeper, niyama = Keeper(), Niyama(EvaluationSolidFraction(0.5, "Fixture2000"))
    simulate(np.full((20, 2, 2), METAL), EVEN, keeper, niyama, end_s=60.0)
    expected = 1.0 / niyama.result.cell_step_over_freezing_width.reshape(-1)
    assert np.count_nonzero(np.isfinite(expected)) > 20
    np.testing.assert_allclose(keeper.check.voxels, expected, rtol=1e-6)


# --- the warning ----------------------------------------------------------------------------


def judged(
    voxels: Sequence[float],
    frozen: Sequence[bool] | None = None,
    freezing: dict[float, float] = EVEN,
) -> list[RuleWarning]:
    """The warnings for metal cells with these widths."""
    check = stage(np.full((len(voxels), 1, 1), METAL), [], freezing)
    check.voxels[:] = voxels
    return check.warnings(np.array(frozen or [True] * len(voxels)))


def test_the_warning_counts_the_solid_cells_with_a_thin_zone() -> None:
    # Two of the four solid cells are below 4 voxels; the last cell is thin but not solid.
    (warning,) = judged([2.0, 3.5, 4.0, math.nan, 1.0], [True, True, True, True, False])
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == FREEZING_ZONE_QUANTITY
    assert warning.value == 2.0
    assert warning.valid_range is not None
    assert warning.valid_range.min == 4.0
    assert "2e-06 m3 of the solid metal (50.0%)" in warning.message
    assert "another voxel size" in warning.message


def test_a_zone_of_four_voxels_gives_no_warning() -> None:
    assert judged([4.0, 5.0, math.inf, math.nan]) == []
    assert judged([1.0, 1.0], [False, False]) == []


@pytest.mark.parametrize(
    ("voxels", "narrow"),
    [
        # The middle one of the thin cells decides, not the thinnest one nor the wide ones.
        ([0.2, 1.2, 1.2, 9.0, 9.0], True),
        ([0.2, 1.3, 1.3], False),
    ],
)
def test_a_range_that_is_too_narrow_gives_no_advice_about_voxels(
    voxels: list[float], narrow: bool
) -> None:
    (warning,) = judged(voxels)
    assert ("The freezing range is so narrow" in warning.message) == narrow
    assert ("another voxel size" in warning.message) != narrow


def test_a_narrow_step_in_a_wide_range_is_no_narrow_range() -> None:
    # The last 1 K releases 5000 + 100 of the 60 000 J/kg, so the freezing width is 11.8 K and the
    # range of 100 K is 8.5 times as wide: 4.2 voxels where the width is 0.5, 0.85 where it is 0.1.
    step = {700.0: 1.0, 701.0: 0.9, 800.0: 0.0}
    (narrow,) = judged([0.1, 0.1], freezing=step)
    assert "The freezing range is so narrow" in narrow.message
    (warning,) = judged([0.5, 0.5], freezing=step)
    assert "The freezing range is so narrow" not in warning.message
    assert "can be too long" in warning.message


def test_an_alloy_that_freezes_at_one_temperature_has_no_zone() -> None:
    # Metal one cell thick, whose gradient is not known, belongs to it as well.
    ids = np.full((3, 3, 3), SAND)
    ids[1] = METAL
    check = stage(ids, [810.0, 790.0], 800.0)
    (warning,) = check.warnings(np.ones(9, dtype=np.bool_))
    assert warning.value == 0.0
    assert warning.message == (
        "the alloy freezes at one temperature, so the time between liquidus and solidus of a cell "
        "is only the time that the front takes to cross a voxel, with any voxel size"
    )


def test_the_outer_faces_of_a_run_take_no_memory_for_the_whole_grid() -> None:
    keeper = Keeper()
    simulate(np.full((3, 4, 5), METAL), EVEN, keeper, end_s=1e-9)
    (faces,) = keeper.run.problem.outer_faces
    metal = MetalGradient(keeper.run.problem, keeper.run.metal_table, keeper.run.metal_cells)
    assert np.shares_memory(metal._open_cells[0][0], faces.cells)


@pytest.mark.parametrize(("solid_k", "warned"), [(500.0, False), (780.0, True)])
def test_a_run_warns_where_the_zone_is_thin(solid_k: float, warned: bool) -> None:
    # The hot end is a mirror. Once the heat has reached it, 300 K over 0.2 m is 1500 K/m at the
    # most, so 0.01 m is 15 K: a twentieth of a range of 300 K, and most of a range of 20 K.
    keeper = Keeper()
    result = simulate(np.full((20, 1, 1), METAL), {solid_k: 1.0, 800.0: 0.0}, keeper, end_s=4000.0)
    found = zone_warnings(result)
    solid = np.isfinite(result.solidification_time_s.reshape(-1))
    assert np.all(solid)
    thin = np.count_nonzero(keeper.check.voxels < 4.0)
    assert (thin > 10) == warned
    assert bool(found) == (thin > 0)
    if found:
        assert found[0].value == pytest.approx(float(np.nanmin(keeper.check.voxels)))
    assert result.provenance["settings"]["min_freezing_zone_voxels"] == 4.0
