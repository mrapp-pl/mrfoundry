"""Tests of the gradient, the cooling rate and the Niyama value of a solidification run.

Every material and value here is fictitious, chosen so that the results can be worked out by
hand. None of it is real material data and none of it may be copied into data/materials.

All materials have rho = 1000 kg/m3 and c_p = 100 J/(kg*K), so C = 1e5 J/(m3*K), and
k = 10 W/(m*K), so the diffusivity is 1e-4 m2/s.
"""

from __future__ import annotations

import json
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
    EvaluationTemperature,
    InstantFill,
    Niyama,
    NiyamaResult,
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

type Array = NDArray[np.float64]
type Point = EvaluationTemperature | EvaluationSolidFraction

DIFFUSIVITY = 1e-4  # m2/s
SOURCE = "Fixture2000"
METAL, RISER, SAND = 1, 2, 3
TABLE = MaterialTable(
    (
        MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(RISER, "fictitious_alloy", MaterialCategory.RISER),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
    )
)


def entry(prop: str, unit: str, given: float | dict[float, float], **extra: Any) -> dict[str, Any]:
    common = {
        "property": prop,
        "unit": unit,
        "description": "Fictitious.",
        "confidence": "low",
        "origin": "literature",
        "source": {"bibtex_key": SOURCE, "page": "1"},
        **extra,
    }
    if isinstance(given, dict):
        return {**common, "temperature_k": list(given), "values": list(given.values())}
    return {**common, "value": given, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}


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


DENSITY = entry("density_solid_kg_per_m3", "kg/m3", 1000.0, at_temperature_k=300.0)
CONDUCTIVITY = entry("thermal_conductivity_w_per_m_k", "W/(m*K)", {200.0: 10.0, 1300.0: 10.0})
SPECIFIC_HEAT = entry("specific_heat_j_per_kg_k", "J/(kg*K)", {200.0: 100.0, 1300.0: 100.0})


def alloy(
    freezing: dict[float, float] | float, family: str = "cast_steel", latent: float = 50000.0
) -> ResolvedMaterial:
    """Solid below the given points and liquid above them, or freezing at one temperature."""
    where = (
        entry("solid_fraction", "1", {200.0: 1.0, **freezing, 1300.0: 0.0}, basis="mass")
        if isinstance(freezing, dict)
        else entry("melting_temperature_k", "K", freezing)
    )
    return material(
        "fictitious_alloy",
        DENSITY,
        CONDUCTIVITY,
        SPECIFIC_HEAT,
        entry("latent_heat_j_per_kg", "J/kg", latent),
        where,
        kind="alloy",
        family=family,
        thermal_model="cp_latent",
    )


def enthalpy_alloy() -> ResolvedMaterial:
    """Described by h(T): 100 J/(kg*K), and 50 000 J/kg more between 700 and 800 K."""
    return material(
        "fictitious_alloy",
        DENSITY,
        CONDUCTIVITY,
        entry(
            "enthalpy_j_per_kg",
            "J/kg",
            {200.0: 0.0, 700.0: 50000.0, 800.0: 110000.0, 1300.0: 160000.0},
        ),
        entry("solidus_temperature_k", "K", 700.0),
        entry("liquidus_temperature_k", "K", 800.0),
        kind="alloy",
        family="cast_steel",
        thermal_model="enthalpy",
        reference_temperature_k=200.0,
    )


SAND_MOLD = material("fictitious_sand", DENSITY, CONDUCTIVITY, SPECIFIC_HEAT, kind="mold")
CONTACT = material(
    "fictitious_contact",
    entry("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", 1000.0),
    kind="interface",
    alloy_id="fictitious_alloy",
    mold_id="fictitious_sand",
)
MUSHY = {700.0: 1.0, 800.0: 0.0}
COLD_SIDE = {Side.X_MAX: 300.0}


def simulate(
    ids: Any,
    metal: ResolvedMaterial,
    *observers: Any,
    end_s: float,
    dx: float | tuple[float, float, float] = 0.01,
    pour_k: float = 1000.0,
    mold_k: float = 300.0,
    held_k: dict[Side, float] | None = None,
    **settings: Any,
) -> SolidificationResult:
    """A run in which every outer side is adiabatic but those held at a temperature."""
    sides: dict[Side, OuterCondition] = {side: Adiabatic() for side in Side}
    sides |= {side: PrescribedTemperature(value) for side, value in (held_k or {}).items()}
    spacing_m = dx if isinstance(dx, tuple) else (dx, dx, dx)
    return simulate_solidification(
        MaterialDomain(np.asarray(ids, dtype=np.uint8), (0.0, 0.0, 0.0), spacing_m, TABLE),
        {m.id: m for m in (metal, SAND_MOLD, CONTACT)},
        initial=InstantFill(pour_k, mold_k),
        settings=RunSettings(end_time_s=end_s, **settings),
        outer=OuterConditions(sides),
        observers=observers,
    )


# --- hand-made steps ------------------------------------------------------------------------


class Stage(Niyama):
    """The observer of a run whose steps the test writes itself.

    The run that sets it up takes one step in which nothing passes the evaluation point. One
    side is cold, only because a run without sand must be able to reach the point.
    """

    def __init__(
        self,
        ids: Any,
        metal: ResolvedMaterial,
        point: Point,
        dx: float | tuple[float, float, float] = 0.01,
        cold_side: dict[Side, float] | None = COLD_SIDE,
    ) -> None:
        super().__init__(point)
        self._live = False
        simulate(ids, metal, self, dx=dx, end_s=1e-9, held_k=cold_side)
        self._live = True

    def start(self, run: ObservedRun) -> None:
        super().start(run)
        self.run = run

    def finish(self) -> ObserverReport:
        return super().finish() if self._live else ObserverReport()

    def step(self, old_k: Any, new_k: Any, length_s: float) -> None:
        self.observe(
            ObservedStep(0.0, length_s, length_s, self._state(old_k), self._state(new_k)),
        )

    def _state(self, temperature_k: Any) -> ThermalState:
        problem = self.run.problem
        temperature = np.broadcast_to(np.asarray(temperature_k, dtype=np.float64), problem.shape)
        flat = temperature.reshape(-1)
        enthalpy = problem.per_cell(
            lambda number, cells: problem.enthalpy_tables[number].enthalpy_j_per_m3(flat[cells])
        )
        return ThermalState(enthalpy, np.array(temperature))

    def close(self) -> NiyamaResult:
        self.report = self.finish()
        return self.result


def along_x(values: Sequence[float]) -> Array:
    return np.array(values, dtype=np.float64)[:, None, None]


# The metal freezes between 950 and 980 K. Below that H is linear in T, so the numbers of a step
# can be worked out in temperatures.
HOT_FREEZING = {950.0: 1.0, 980.0: 0.0}
AT_800 = EvaluationTemperature(800.0, SOURCE)


def test_one_step_by_hand() -> None:
    # Three cells of 0.01 m in 2 s: 780 -> 760, 840 -> 790 and 900 -> 880 K. The middle one
    # reaches 800 K after 40 of its 50 K, at 0.8 of the step. Its neighbors are then at 764 and
    # 884 K: 120 K over 0.02 m is 6000 K/m. It cools at 50 K / 2 s = 25 K/s, so Ny = 6000 / 5.
    stage = Stage(np.full((3, 2, 2), METAL), alloy(HOT_FREEZING), AT_800)
    stage.step(along_x([780.0, 840.0, 900.0]), along_x([760.0, 790.0, 880.0]), 2.0)
    result = stage.close()
    np.testing.assert_allclose(result.gradient_k_per_m[1], 6000.0, rtol=1e-12)
    np.testing.assert_allclose(result.cooling_rate_k_per_s[1], 25.0, rtol=1e-12)
    np.testing.assert_allclose(result.niyama_sqrt_k_sqrt_s_per_m[1], 1200.0, rtol=1e-12)
    # The first cell was below 800 K from the start of the step, the last one is still above.
    for field in (result.gradient_k_per_m, result.cooling_rate_k_per_s):
        assert np.all(np.isnan(field[[0, 2]]))


def test_a_linear_field_gives_its_slope_in_every_direction() -> None:
    # T = 800 + 200 x - 300 y + 600 z (from the middle), so |grad T| = 700 K/m, and every cell
    # cools by 40 K in 4 s, so Ny = 700 / sqrt(10). One-sided differences are exact here too.
    # The 27 metal cells have sand all around.
    ids = np.full((5, 5, 5), SAND)
    ids[1:4, 1:4, 1:4] = METAL
    centers = (np.arange(5) - 2.0) * 0.01
    x, y, z = np.meshgrid(centers, centers, centers, indexing="ij")
    field = 800.0 + 200.0 * x - 300.0 * y + 600.0 * z
    stage = Stage(ids, alloy(HOT_FREEZING), AT_800)
    stage.step(field + 20.0, field - 20.0, 4.0)
    result = stage.close()
    metal = ids == METAL
    np.testing.assert_allclose(result.gradient_k_per_m[metal], 700.0, rtol=1e-9)
    np.testing.assert_allclose(result.cooling_rate_k_per_s[metal], 10.0, rtol=1e-9)
    np.testing.assert_allclose(
        result.niyama_sqrt_k_sqrt_s_per_m[metal], 700.0 / math.sqrt(10.0), rtol=1e-9
    )
    metal[2, 2, 2] = False
    np.testing.assert_array_equal(result.one_sided, metal)


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("flipped", [False, True])
def test_an_adiabatic_side_is_a_mirror(axis: int, flipped: bool) -> None:
    # T = 800 + a s^2 is symmetric about the adiabatic side at s = 0, and its slope at the first
    # cell center, s = dx / 2, is a dx = 1000 K/m with a = 1e5 K/m2. The difference to the next
    # cell over one cell width would be 2 a dx, the slope between the two. The other end is sand.
    s = (np.arange(6) + 0.5) * 0.01
    values = np.append(800.0 + 1e5 * s[:5] ** 2, 300.0)
    ids = np.array([METAL] * 5 + [SAND])
    if flipped:
        values, ids = values[::-1], ids[::-1]
    shape = [1, 1, 1]
    shape[axis] = 6
    # One cell thick along the other axes, between two adiabatic sides: no slope there.
    stage = Stage(ids.reshape(shape), alloy(HOT_FREEZING), AT_800, cold_side=None)
    field = values.reshape(shape)
    first = 800.0 + 1e5 * s[0] ** 2
    stage.step(field, field - (first - 800.0), 1.0)
    result = stage.close()
    at = [0, 0, 0]
    at[axis] = 5 if flipped else 0
    assert result.gradient_k_per_m[tuple(at)] == pytest.approx(1000.0, rel=1e-9)
    assert not result.one_sided[tuple(at)]


def test_a_hole_in_the_domain_is_a_mirror_too() -> None:
    # No heat passes to the cells outside the domain (ID 0): 10 K over two cell widths.
    stage = Stage(np.array([0, METAL, METAL, SAND]).reshape(4, 1, 1), alloy(HOT_FREEZING), AT_800)
    stage.step(along_x([300.0, 805.0, 815.0, 300.0]), along_x([300.0, 795.0, 805.0, 300.0]), 1.0)
    result = stage.close()
    assert result.gradient_k_per_m[1, 0, 0] == pytest.approx(500.0, rel=1e-9)
    np.testing.assert_array_equal(result.surface_layer[:, 0, 0], [0, 2, 1, 0])


def test_metal_between_a_mirror_and_the_mold_has_no_gradient() -> None:
    stage = Stage(np.array([METAL, SAND]).reshape(2, 1, 1), alloy(HOT_FREEZING), AT_800)
    stage.step(820.0, 780.0, 1.0)
    result = stage.close()
    assert np.isnan(result.gradient_k_per_m[0, 0, 0])
    assert "niyama_unresolved_volume_m3" in quantities(stage.report.warnings)


def test_the_mold_does_not_enter_the_gradient() -> None:
    # Sand at both ends, and a riser cell of the same alloy that does count. The cells at the
    # sand take the difference to their one metal neighbor: 10 K over 0.01 m. A central
    # difference across the sand at 300 K would give more than 20 000 K/m.
    ids = np.empty((5, 2, 2), dtype=np.uint8)
    ids[:] = np.array([SAND, METAL, METAL, RISER, SAND])[:, None, None]
    stage = Stage(ids, alloy(HOT_FREEZING), AT_800)
    middle = along_x([300.0, 790.0, 800.0, 810.0, 300.0])
    change = along_x([0.0, 20.0, 20.0, 20.0, 0.0])
    stage.step(middle + change, middle - change, 1.0)
    result = stage.close()
    # At the time a cell passes 800 K its neighbor still differs by 10 K, whatever that time is.
    np.testing.assert_allclose(result.gradient_k_per_m[1:4], 1000.0, rtol=1e-9)
    for sand in (0, 4):
        assert np.all(np.isnan(result.gradient_k_per_m[sand]))
        assert np.all(np.isnan(result.niyama_sqrt_k_sqrt_s_per_m[sand]))
        assert not np.any(result.one_sided[sand])


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_metal_one_cell_thick_has_no_gradient(axis: int) -> None:
    # Across such a wall no second metal cell exists, so that part of the gradient is not known,
    # and a gradient without it would be too small.
    ids = np.full((3, 3, 3), METAL)
    np.moveaxis(ids, axis, 0)[[0, 2]] = SAND
    stage = Stage(ids, alloy(HOT_FREEZING), AT_800)
    stage.step(820.0, 780.0, 1.0)
    result = stage.close()
    assert np.all(np.isnan(result.gradient_k_per_m))
    assert np.all(np.isnan(result.niyama_sqrt_k_sqrt_s_per_m))
    assert not np.any(result.one_sided)
    np.testing.assert_allclose(result.cooling_rate_k_per_s[ids == METAL], 40.0)
    (warning,) = [w for w in stage.report.warnings if w.quantity == "niyama_unresolved_volume_m3"]
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.value == pytest.approx(9e-6)
    # Where there is no value, nothing is said about its quality.
    stage = Stage(ids, alloy(MUSHY), EvaluationTemperature(710.0, SOURCE))
    stage.step(750.0, 650.0, 1.0)
    stage.close()
    assert set(quantities(stage.report.warnings)) == {"niyama_unresolved_volume_m3"}


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_metal_two_cells_thick_has_no_gradient(axis: int) -> None:
    # Both cells would take the difference between the two. In a wall that cools alike from both
    # sides that is 0, whatever the gradient in its halves is (#2506).
    ids = np.full((4, 4, 4), METAL)
    np.moveaxis(ids, axis, 0)[[0, 3]] = SAND
    stage = Stage(ids, alloy(HOT_FREEZING), AT_800)
    stage.step(820.0, 780.0, 1.0)
    result = stage.close()
    assert np.all(np.isnan(result.gradient_k_per_m))
    assert np.all(np.isnan(result.niyama_sqrt_k_sqrt_s_per_m))
    assert not np.any(result.one_sided)
    (warning,) = [w for w in stage.report.warnings if w.quantity == "niyama_unresolved_volume_m3"]
    assert warning.value == pytest.approx(2 * 4 * 4 * 1e-6)
    assert "one or two cells thick" in warning.message


@pytest.mark.parametrize("flipped", [False, True])
def test_an_open_side_of_the_box_is_a_surface_of_a_wall_of_two_cells(flipped: bool) -> None:
    ids = np.array([METAL, METAL, SAND]).reshape(3, 1, 1)
    cold = {Side.X_MAX if flipped else Side.X_MIN: 300.0}
    stage = Stage(ids[::-1] if flipped else ids, alloy(HOT_FREEZING), AT_800, cold_side=cold)
    stage.step(820.0, 780.0, 1.0)
    assert np.all(np.isnan(stage.close().gradient_k_per_m))


def test_a_wall_and_its_half_agree_that_the_gradient_is_not_known() -> None:
    def in_sand(*ids: int) -> NiyamaResult:
        niyama = Niyama(AT_800)
        simulate(np.array(ids).reshape(-1, 1, 1), alloy(MUSHY), niyama, end_s=2000.0)
        return niyama.result

    whole = in_sand(SAND, SAND, METAL, METAL, SAND, SAND).niyama_sqrt_k_sqrt_s_per_m[2:4, 0, 0]
    half = in_sand(METAL, SAND, SAND).niyama_sqrt_k_sqrt_s_per_m[0, 0, 0]
    assert np.all(np.isnan([*whole, half]))


@pytest.mark.parametrize("ids", [(SAND, METAL, METAL, METAL, SAND), (METAL, METAL, SAND, SAND)])
def test_metal_three_cells_thick_or_two_beside_a_mirror_has_a_gradient(
    ids: tuple[int, ...],
) -> None:
    stage = Stage(np.array(ids).reshape(-1, 1, 1), alloy(HOT_FREEZING), AT_800)
    stage.step(820.0, 780.0, 1.0)
    result = stage.close()
    metal = np.array(ids) == METAL
    np.testing.assert_allclose(result.gradient_k_per_m[metal, 0, 0], 0.0, atol=1e-9)


def test_metal_that_warms_again_gets_its_last_passage() -> None:
    stage = Stage(np.full((2, 2, 2), METAL), alloy(HOT_FREEZING), AT_800)
    stage.step(820.0, 780.0, 1.0)  # 40 K/s
    stage.step(780.0, 830.0, 1.0)
    warm = stage.close()
    assert np.all(np.isnan(warm.cooling_rate_k_per_s))
    assert np.all(np.isnan(warm.gradient_k_per_m))
    assert not np.any(warm.one_sided)
    stage.step(830.0, 830.0, 1.0)
    stage.step(830.0, 770.0, 2.0)  # 30 K/s
    np.testing.assert_allclose(stage.close().cooling_rate_k_per_s, 30.0)
    stage.step(770.0, 760.0, 1.0)  # stays below, so nothing changes
    np.testing.assert_allclose(stage.close().cooling_rate_k_per_s, 30.0)


def test_a_cell_that_only_reaches_the_point_has_passed_it() -> None:
    stage = Stage(np.full((2, 2, 2), METAL), alloy(HOT_FREEZING), AT_800)
    stage.step(820.0, 800.0, 1.0)
    stage.step(800.0, 700.0, 1.0)  # must not count a second time
    np.testing.assert_allclose(stage.close().cooling_rate_k_per_s, 20.0)


def test_a_cell_that_creeps_through_the_point_has_no_value() -> None:
    # The enthalpy falls by one unit in the last place, too little to change the temperature.
    stage = Stage(np.full((2, 2, 2), METAL), alloy(HOT_FREEZING), AT_800)
    # The next cell is 100 K hotter, so there is a gradient and the value would be infinite.
    new = stage._state(along_x([800.0, 900.0]))
    old = ThermalState(np.nextafter(new.enthalpy_j_per_m3, np.inf), new.temperature_k)
    stage.observe(ObservedStep(0.0, 1.0, 1.0, old, new))
    result = stage.close()
    np.testing.assert_array_equal(result.cooling_rate_k_per_s[0], 0.0)
    # 100 K over two cell widths, because x = 0 is a mirror. That is 50 K from cell to cell, more
    # than the freezing range of 30 K, but there is no value that could be unusable.
    np.testing.assert_allclose(result.gradient_k_per_m[0], 5000.0, rtol=1e-9)
    assert np.all(result.cell_step_over_freezing_width[0] > 1.0)
    assert np.all(np.isnan(result.niyama_sqrt_k_sqrt_s_per_m))
    assert not np.any(result.unusable)
    assert "niyama_unresolved_volume_m3" in quantities(stage.report.warnings)


@pytest.mark.parametrize(("slope_k_per_m", "warned"), [(1400.0, False), (1600.0, True)])
def test_cells_of_unequal_width(slope_k_per_m: float, warned: bool) -> None:
    # 5, 10 and 20 mm wide. The slope along x is taken over 10 mm. The freezing range is 30 K,
    # which the widest cell reaches at 1500 K/m, whatever the direction of the slope.
    stage = Stage(np.full((3, 2, 2), METAL), alloy(HOT_FREEZING), AT_800, dx=(0.005, 0.01, 0.02))
    field = 800.0 + slope_k_per_m * 0.005 * along_x([-1.0, 0.0, 1.0])
    stage.step(field + 20.0, field - 20.0, 1.0)
    result = stage.close()
    # The first cell lies at a mirror, where the slope of the field is not the one of the metal.
    np.testing.assert_allclose(result.gradient_k_per_m[1:], slope_k_per_m, rtol=1e-9)
    ratio = slope_k_per_m * 0.02 / 30.0
    np.testing.assert_allclose(result.cell_step_over_freezing_width[1:], ratio, rtol=1e-9)
    assert result.freezing_width_k == pytest.approx(30.0)
    assert np.all(result.unusable[1:] == warned)
    assert not np.any(result.unusable[0])
    assert ("niyama_coarse_grid_volume_m3" in quantities(stage.report.warnings)) == warned
    if warned:
        (warning,) = [
            w for w in stage.report.warnings if w.quantity == "niyama_coarse_grid_volume_m3"
        ]
        assert warning.value == pytest.approx(8 * 1e-6)
        for part in ("8 of 12 cells", "understates the risk", "1.07 times", "(30 K)"):
            assert part in warning.message


@pytest.mark.parametrize(
    ("freezing", "expected_k"),
    [
        # C = 1e5 J/(m3 K) and 5e7 J/m3 of latent heat. A straight line: the freezing range.
        ({700.0: 1.0, 800.0: 0.0}, 100.0),
        # 6e7 J/m3 are released in all, 40 % of the latent heat and 2e5 J/m3 in 2 K.
        ({700.0: 1.0, 702.0: 0.6, 800.0: 0.0}, 6e7 / (2.02e7 / 2.0)),
        # The same at the other end.
        ({700.0: 1.0, 798.0: 0.4, 800.0: 0.0}, 6e7 / (2.02e7 / 2.0)),
        # Freezing at one temperature.
        (700.0, 0.0),
    ],
)
def test_the_freezing_width(freezing: dict[float, float] | float, expected_k: float) -> None:
    point = EvaluationTemperature(690.0, SOURCE)
    result = Stage(np.full((2, 2, 2), METAL), alloy(freezing), point).close()
    assert result.freezing_width_k == pytest.approx(expected_k)


def test_the_freezing_width_of_an_alloy_with_an_enthalpy_table() -> None:
    # Straight between solidus and liquidus.
    point = EvaluationTemperature(710.0, SOURCE)
    result = Stage(np.full((2, 2, 2), METAL), enthalpy_alloy(), point).close()
    assert result.freezing_width_k == pytest.approx(100.0)


def test_an_alloy_that_freezes_at_one_temperature_is_never_resolved() -> None:
    point = EvaluationTemperature(790.0, SOURCE)
    stage = Stage(np.full((3, 2, 2), METAL), alloy(800.0), point)
    assert np.all(np.isnan(stage.close().cell_step_over_freezing_width))
    field = 790.0 + along_x([-5.0, 0.0, 5.0])
    stage.step(field + 6.0, field - 6.0, 1.0)
    result = stage.close()
    assert np.all(np.isposinf(result.cell_step_over_freezing_width))
    assert np.all(result.unusable)
    (warning,) = [w for w in stage.report.warnings if w.quantity == "niyama_coarse_grid_volume_m3"]
    assert "no grid resolves it" in warning.message
    assert "smaller cells" not in warning.message


def test_the_layers_at_the_surface() -> None:
    # Metal from x = 0, which is a mirror and no surface, to the sand at x = 11. Four layers
    # count from the sand. A single sand cell in the corner of the mirror side has the metal in
    # reach of 1 to 4 cells around it, corners included.
    ids = np.full((12, 7, 7), METAL)
    ids[11] = SAND
    ids[0, 0, 0] = SAND
    layer = Stage(ids, alloy(HOT_FREEZING), AT_800).close().surface_layer
    np.testing.assert_array_equal(layer[:, 6, 6], [0, 0, 0, 0, 0, 0, 0, 4, 3, 2, 1, 0])
    np.testing.assert_array_equal(layer[0, 0], [0, 1, 2, 3, 4, 0, 0])
    # Next to the corner cells that touch the sand cell with a face come those that do not.
    assert layer[1, 1, 0] == 2
    assert layer[1, 1, 1] == 2
    assert layer[0, 3, 3] == 4
    assert layer[0, 4, 4] == 0
    assert layer[5, 5, 5] == 0


def test_an_open_outer_face_is_a_surface() -> None:
    layer = Stage(np.full((6, 2, 2), METAL), alloy(HOT_FREEZING), AT_800).close().surface_layer
    np.testing.assert_array_equal(layer[:, 0, 0], [0, 0, 4, 3, 2, 1])


@pytest.mark.parametrize(
    ("old_k", "new_k", "mixed"),
    [
        (750.0, 705.0, False),
        (750.0, 700.0, False),  # solid just at the end of the step
        (750.0, 695.0, True),
        (800.0, 705.0, False),  # still liquid at its start
        (805.0, 705.0, True),
    ],
)
def test_a_step_that_also_holds_an_end_of_freezing(old_k: float, new_k: float, mixed: bool) -> None:
    point = EvaluationTemperature(710.0, SOURCE)
    stage = Stage(np.full((2, 2, 2), METAL), alloy(MUSHY), point)
    stage.step(old_k, new_k, 1.0)
    stage.close()
    found = [w for w in stage.report.warnings if w.quantity == "niyama_mixed_rate_volume_m3"]
    assert [w.value for w in found] == ([pytest.approx(8e-6)] if mixed else [])
    stage.step(new_k, 900.0, 1.0)  # forgotten when the cell warms up again
    stage.step(750.0, 705.0, 1.0)
    stage.close()
    assert "niyama_mixed_rate_volume_m3" not in quantities(stage.report.warnings)


@pytest.mark.parametrize(
    ("point_k", "old_k", "new_k", "mixed"),
    [
        (690.0, 695.0, 685.0, False),
        (690.0, 705.0, 685.0, True),  # the corner before the point
        (705.0, 710.0, 700.0, False),
        (705.0, 710.0, 695.0, True),  # and after it
        (700.0, 705.0, 695.0, True),
    ],
)
def test_a_step_that_also_holds_a_corner(
    point_k: float, old_k: float, new_k: float, mixed: bool
) -> None:
    corner = alloy({600.0: 1.0, 700.0: 0.95, 800.0: 0.0})
    stage = Stage(np.full((2, 2, 2), METAL), corner, EvaluationTemperature(point_k, SOURCE))
    stage.step(old_k, new_k, 1.0)
    assert np.all(stage.close().mixed_rate == mixed)


@pytest.mark.parametrize(
    ("point_k", "old_k", "new_k"),
    [(705.0, [710.0, 710.0], [701.0, 695.0]), (690.0, [695.0, 705.0], [685.0, 685.0])],
)
def test_only_the_cells_whose_own_step_holds_the_corner_count(
    point_k: float, old_k: list[float], new_k: list[float]
) -> None:
    corner = alloy({600.0: 1.0, 700.0: 0.95, 800.0: 0.0})
    stage = Stage(np.full((2, 2, 2), METAL), corner, EvaluationTemperature(point_k, SOURCE))
    stage.step(along_x(old_k), along_x(new_k), 1.0)
    assert stage.close().mixed_rate[:, 0, 0].tolist() == [False, True]


def test_looking_back_exactly_to_the_melting_temperature(monkeypatch: pytest.MonkeyPatch) -> None:
    # The table refuses the enthalpy at 800 K, which is not unique. The cell itself stays below.
    stage = Stage(np.full((2, 2, 2), METAL), alloy(800.0), EvaluationTemperature(790.0, SOURCE))
    for reach_k, mixed in ((9.0, False), (10.0, True), (1e6, True)):
        monkeypatch.setattr(stage, "_look_back_k", lambda cells, at=reach_k: np.full(8, at))
        stage.step(785.0, 795.0, 1.0)
        stage.step(795.0, 785.0, 1.0)
        assert np.all(stage.close().mixed_rate == mixed)


@pytest.mark.parametrize(
    ("fraction", "mixed"),
    # (1e5 + 5e5 * f) / (1e5 + 5e5 * (1 - f)) is 4e5 / 3e5 = 1.33 and 4.25e5 / 2.75e5 = 1.55.
    [(0.6, False), (0.65, True)],
)
def test_a_small_corner_gives_no_warning(fraction: float, mixed: bool) -> None:
    metal = alloy({600.0: 1.0, 700.0: fraction, 800.0: 0.0})
    stage = Stage(np.full((2, 2, 2), METAL), metal, EvaluationTemperature(700.0, SOURCE))
    stage.step(705.0, 695.0, 1.0)
    assert np.all(stage.close().mixed_rate == mixed)


# --- whole runs -----------------------------------------------------------------------------


def half_infinite(cells: int, dx: float, end_s: float, point: Point, metal: Any) -> NiyamaResult:
    """Liquid from 1200 K, cooled at x = 0 to 400 K, two cells wide so that it has gradients."""
    observer = Niyama(point)
    simulate(
        np.full((cells, 2, 2), METAL),
        metal,
        observer,
        dx=dx,
        end_s=end_s,
        pour_k=1200.0,
        held_k={Side.X_MIN: 400.0},
    )
    return observer.result


def test_conduction_without_freezing_matches_the_error_function_solution() -> None:
    # T = 400 + 800 erf(u) with u = x / (2 sqrt(a t)) solves dT/dt = a d2T/dx2 (insert it). The
    # derivatives are G = 800 exp(-u^2) / sqrt(pi a t) and -dT/dt = 800 exp(-u^2) u / (sqrt(pi) t),
    # so Ny = sqrt(800 exp(-u^2) / (sqrt(pi) a u)): the same at every depth, because the time
    # cancels. At 1000 K erf(u) = 0.75. The alloy would freeze at 390 K only, so it stays
    # liquid.
    low, high = 0.0, 3.0
    for _ in range(80):
        middle = (low + high) / 2.0
        low, high = (middle, high) if math.erf(middle) < 0.75 else (low, middle)
    u = low
    expected = math.sqrt(800.0 * math.exp(-(u**2)) / (math.sqrt(math.pi) * DIFFUSIVITY * u))

    point = EvaluationTemperature(1000.0, SOURCE)
    result = half_infinite(60, 0.005, 60.0, point, alloy(390.0))
    values = result.niyama_sqrt_k_sqrt_s_per_m[:, 0, 0]
    known = np.isfinite(values)
    assert np.count_nonzero(known) > 20
    error = np.abs(values[known] / expected - 1.0)
    # The cooled face is resolved better the more cells lie before the point.
    assert np.max(error[1:]) < 0.04
    assert np.max(error[5:]) < 0.002
    # At the face itself the one-sided difference misses most of the slope.
    assert np.all(result.one_sided[0])
    assert values[0] / expected == pytest.approx(0.34, abs=0.02)
    # The parts as well, at the time x = 2 u sqrt(a t).
    x_m = 0.005 * (np.arange(60) + 0.5)
    time_s = (x_m / (2.0 * u)) ** 2 / DIFFUSIVITY
    gradient = 800.0 * math.exp(-(u**2)) / np.sqrt(math.pi * DIFFUSIVITY * time_s)
    share = result.gradient_k_per_m[:, 0, 0][known] / gradient[known]
    np.testing.assert_allclose(share[1:], 1.0, atol=0.002)


def exact_value(freezing_range_k: float, at_k: float) -> float:
    """Ny at ``at_k`` in a half-infinite casting that freezes from 800 K downwards.

    Metal at 1000 K, its face held at 400 K. The temperature depends on z = x / sqrt(t) alone, so
    the heat equation C(T) dT/dt = k d2T/dx2 becomes T'' = -z C(T) / (2 k) T', where C holds the
    latent heat of 5e7 J/m3 spread over the freezing range. With G = T' / sqrt(t) and
    -dT/dt = T' z / (2 t) the time cancels in Ny = sqrt(2 T' / z). The slope at the face is found
    by bisection until the temperature far away is 1000 K.
    """
    solid_k = 800.0 - freezing_range_k

    def bend(z: float, temperature_k: float, slope: float) -> float:
        capacity = 1e5 + (5e7 / freezing_range_k if solid_k < temperature_k < 800.0 else 0.0)
        return -z * capacity / (2.0 * 10.0) * slope

    def shoot(slope: float) -> tuple[float, float]:
        """The temperature far away, and Ny where the temperature is ``at_k``."""
        z, dz, temperature, value = 0.0, 0.12 / 3000, 400.0, math.nan
        for _ in range(3000):  # Runge-Kutta steps of second order
            half_k = temperature + 0.5 * dz * slope
            half_slope = slope + 0.5 * dz * bend(z, temperature, slope)
            next_k = temperature + dz * half_slope
            next_slope = slope + dz * bend(z + 0.5 * dz, half_k, half_slope)
            if temperature < at_k <= next_k:
                share = (at_k - temperature) / (next_k - temperature)
                value = math.sqrt(2.0 * (slope + share * (next_slope - slope)) / (z + share * dz))
            z, temperature, slope = z + dz, next_k, next_slope
        return temperature, value

    low, high = 1e3, 1e6
    for _ in range(40):
        middle = math.sqrt(low * high)
        low, high = (middle, high) if shoot(middle)[0] < 1000.0 else (low, middle)
    return shoot(low)[1]


def cooled_from_one_face(
    freezing_range_k: float, solid_fraction: float = 0.9
) -> tuple[Array, Array, SolidificationResult]:
    """Error of Ny per cell, and G * dx over the freezing range."""
    dx = 0.005
    observer = Niyama(EvaluationSolidFraction(solid_fraction, SOURCE))
    run = simulate(
        np.full((40, 2, 2), METAL),
        alloy({800.0 - freezing_range_k: 1.0, 800.0: 0.0}),
        observer,
        dx=dx,
        end_s=60.0,
        held_k={Side.X_MIN: 400.0},
    )
    value = observer.result.niyama_sqrt_k_sqrt_s_per_m[:, 0, 0]
    known = np.isfinite(value)
    ratio = observer.result.gradient_k_per_m[known, 0, 0] * dx / freezing_range_k
    exact = exact_value(freezing_range_k, 800.0 - solid_fraction * freezing_range_k)
    return value[known] / exact - 1.0, ratio, run


def test_a_casting_that_freezes_matches_its_similarity_solution() -> None:
    # The exact value is the same at every depth. A freezing range of 200 K is resolved by the
    # cells, so nothing but the cell at the cooled face is far from it.
    error, ratio, run = cooled_from_one_face(200.0)
    assert error.size > 6
    assert np.all(ratio < 1.0)
    assert np.max(np.abs(error[1:])) < 0.03
    assert "niyama_coarse_grid_volume_m3" not in quantities(run.warnings)


def test_a_freezing_zone_thinner_than_a_cell_gives_a_warning() -> None:
    # With 20 K the same cells give values that are up to twice too high.
    error, ratio, run = cooled_from_one_face(20.0)
    assert error[1] == pytest.approx(1.0, abs=0.1)
    assert np.max(np.abs(error[1:][ratio[1:] <= 1.0]), initial=0.0) < 0.15
    (warning,) = [w for w in run.warnings if w.quantity == "niyama_coarse_grid_volume_m3"]
    assert warning.code is WarningCode.OUT_OF_RANGE
    # Four cells of 0.005 m in every layer.
    assert warning.value == pytest.approx(np.count_nonzero(ratio > 1.0) * 4 * 0.005**3)


def test_a_point_at_the_end_of_freezing_gives_values_that_are_too_low() -> None:
    error, _, run = cooled_from_one_face(200.0, solid_fraction=1.0)
    assert np.min(error[1:]) == pytest.approx(-0.46, abs=0.03)
    assert np.max(error[1:]) < 0.0
    (warning,) = [w for w in run.warnings if w.quantity == "niyama_mixed_rate_volume_m3"]
    assert "too low" in warning.message
    assert warning.value == pytest.approx(error.size * 4 * 0.005**3)


@pytest.mark.parametrize("solid_fraction", [0.95, 0.951])
def test_a_corner_inside_the_freezing_range_gives_a_warning(solid_fraction: float) -> None:
    # Below 700 K the metal gives off 1e5 + 0.05 * 5e7 / 100 = 1.25e5 J/(m3 K), above it
    # 1e5 + 0.95 * 5e7 / 100 = 5.75e5. The rate changes by 4.6, so Ny by up to
    # 1 - 1 / sqrt(4.6) = 53 %. The cells are up to 51 % too low, also where the grid is fine.
    corner = {600.0: 1.0, 700.0: 0.95, 800.0: 0.0}
    point = EvaluationSolidFraction(solid_fraction, SOURCE)
    result = half_infinite(40, 0.005, 60.0, point, alloy(corner))
    known = np.isfinite(result.niyama_sqrt_k_sqrt_s_per_m)
    assert np.count_nonzero(known[:, 0, 0]) > 6
    np.testing.assert_array_equal(result.mixed_rate, known)
    assert not np.all(result.unusable[known])
    (warning,) = [w for w in result.warnings if w.quantity == "niyama_mixed_rate_volume_m3"]
    assert "up to about 53% too low" in warning.message


@pytest.mark.parametrize("below_k", [0.5, 1.0, 3.0])
def test_an_alloy_that_freezes_at_one_temperature_in_sand(below_k: float) -> None:
    # A cell leaves its melting temperature, where H is not unique, and passes the point in the
    # same step.
    ids = np.full((8, 8, 8), SAND)
    ids[2:6, 2:6, 2:6] = METAL
    observer = Niyama(EvaluationTemperature(800.0 - below_k, SOURCE))
    run = simulate(ids, alloy(800.0), observer, dx=0.005, end_s=4000.0, stop_when_solid=True)
    known = np.isfinite(observer.result.niyama_sqrt_k_sqrt_s_per_m)
    assert np.any(known)
    np.testing.assert_array_equal(observer.result.mixed_rate, known)
    (warning,) = [w for w in run.warnings if w.quantity == "niyama_mixed_rate_volume_m3"]
    assert "freezes at one temperature" in warning.message


def test_much_heat_in_a_small_part_of_the_range_gives_a_warning() -> None:
    # 40 % of the latent heat in the last 2 of 100 K. Measured against the freezing range the
    # grid would look fine, and the values are more than twice too high.
    steep = {700.0: 1.0, 702.0: 0.6, 800.0: 0.0}
    result = half_infinite(40, 0.005, 40.0, EvaluationTemperature(701.5, SOURCE), alloy(steep))
    known = np.isfinite(result.niyama_sqrt_k_sqrt_s_per_m[:, 0, 0])
    assert np.count_nonzero(known) > 3
    assert np.any(result.gradient_k_per_m[known, 0, 0] * 0.005 < 100.0)
    assert np.all(result.unusable[known])


def test_the_value_does_not_depend_on_the_size() -> None:
    # Twice the size takes four times as long: half the gradient and a quarter of the cooling
    # rate, step by step, so Ny is the same.
    point = EvaluationTemperature(710.0, SOURCE)
    small = half_infinite(12, 0.005, 15.0, point, alloy(MUSHY))
    large = half_infinite(12, 0.01, 60.0, point, alloy(MUSHY))
    assert np.count_nonzero(np.isfinite(small.niyama_sqrt_k_sqrt_s_per_m)) > 12
    np.testing.assert_allclose(large.gradient_k_per_m, small.gradient_k_per_m / 2.0, rtol=1e-6)
    np.testing.assert_allclose(
        large.cooling_rate_k_per_s, small.cooling_rate_k_per_s / 4.0, rtol=1e-6
    )
    np.testing.assert_allclose(
        large.niyama_sqrt_k_sqrt_s_per_m, small.niyama_sqrt_k_sqrt_s_per_m, rtol=1e-6
    )


def block_in_sand(point: Point, metal: ResolvedMaterial, order: Sequence[int] = (0, 1, 2)) -> Any:
    ids = np.full((10, 9, 8), SAND, dtype=np.uint8)
    ids[2:8, 2:7, 2:6] = METAL
    observer = Niyama(point)
    run = simulate(np.transpose(ids, order), metal, observer, end_s=60.0, stop_when_solid=True)
    return run, observer.result


def test_a_symmetric_casting_gives_symmetric_values_along_every_axis() -> None:
    point = EvaluationTemperature(710.0, SOURCE)
    _, plain = block_in_sand(point, alloy(MUSHY))
    values = plain.niyama_sqrt_k_sqrt_s_per_m
    assert np.count_nonzero(np.isfinite(values)) == 6 * 5 * 4
    for axis in range(3):
        np.testing.assert_allclose(values, np.flip(values, axis), rtol=1e-6, atol=1e-6)
    _, turned = block_in_sand(point, alloy(MUSHY), (2, 0, 1))
    np.testing.assert_allclose(
        turned.niyama_sqrt_k_sqrt_s_per_m, np.transpose(values, (2, 0, 1)), rtol=1e-6, atol=1e-6
    )


def test_a_solid_fraction_is_the_temperature_at_which_the_table_has_it() -> None:
    # 1 at 700 K and 0 at 800 K, so 0.9 at 710 K.
    _, fraction = block_in_sand(EvaluationSolidFraction(0.9, SOURCE), alloy(MUSHY))
    _, temperature = block_in_sand(EvaluationTemperature(710.0, SOURCE), alloy(MUSHY))
    assert fraction.evaluation_temperature_k == pytest.approx(710.0, rel=1e-12)
    np.testing.assert_allclose(
        fraction.niyama_sqrt_k_sqrt_s_per_m, temperature.niyama_sqrt_k_sqrt_s_per_m, rtol=1e-9
    )


@pytest.mark.parametrize(
    ("fraction", "expected_k"),
    [
        (1.0, 700.0),  # fully solid: the end of the flat part, not its start
        (0.75, 725.0),
        (0.5, 850.0),  # flat from 750 to 850 K: the first temperature reached in cooling
        (0.25, 875.0),
    ],
)
def test_a_solid_fraction_on_a_flat_part_of_the_table(fraction: float, expected_k: float) -> None:
    table = {700.0: 1.0, 750.0: 0.5, 850.0: 0.5, 900.0: 0.0}
    point = EvaluationSolidFraction(fraction, SOURCE)
    stage = Stage(np.full((2, 2, 2), METAL), alloy(table), point)
    assert stage.close().evaluation_temperature_k == pytest.approx(expected_k, rel=1e-12)


def test_an_alloy_with_an_enthalpy_table_takes_a_temperature() -> None:
    # The same H(T) as the alloy with the solid fraction table, so the same result.
    point = EvaluationTemperature(710.0, SOURCE)
    _, by_enthalpy = block_in_sand(point, enthalpy_alloy())
    _, by_fraction = block_in_sand(point, alloy(MUSHY))
    np.testing.assert_allclose(
        by_enthalpy.niyama_sqrt_k_sqrt_s_per_m, by_fraction.niyama_sqrt_k_sqrt_s_per_m, rtol=1e-6
    )
    with pytest.raises(ValueError, match="has no solid fraction"):
        block_in_sand(EvaluationSolidFraction(0.9, SOURCE), enthalpy_alloy())


# --- what the point must be ------------------------------------------------------------------


@pytest.mark.parametrize("value", [0.0, -0.1, 1.1, math.nan])
def test_a_solid_fraction_outside_its_range_is_refused(value: float) -> None:
    with pytest.raises(ValueError, match="solid_fraction"):
        EvaluationSolidFraction(value, SOURCE)


@pytest.mark.parametrize("value", [0.0, -1.0, math.inf, math.nan])
def test_a_temperature_that_is_none_is_refused(value: float) -> None:
    with pytest.raises(ValueError, match="temperature_k"):
        EvaluationTemperature(value, SOURCE)


@pytest.mark.parametrize("kind", [EvaluationTemperature, EvaluationSolidFraction])
@pytest.mark.parametrize("source", ["", "  ", None])
def test_the_point_needs_a_source(kind: Any, source: Any) -> None:
    with pytest.raises(ValueError, match="needs a source"):
        kind(1.0, source)


def test_the_point_has_no_default() -> None:
    with pytest.raises(TypeError):
        Niyama()  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="is not an evaluation point"):
        Niyama(710.0)  # type: ignore[arg-type]


@pytest.mark.parametrize("temperature_k", [1000.0, 1100.0, 300.0, 250.0])
def test_a_temperature_no_cell_can_pass_is_refused(temperature_k: float) -> None:
    # Metal poured at 1000 K into sand at 300 K.
    with pytest.raises(ValueError, match="no metal cell can cool through"):
        block_in_sand(EvaluationTemperature(temperature_k, SOURCE), alloy(MUSHY))


@pytest.mark.parametrize(
    "point", [EvaluationTemperature(800.0, SOURCE), EvaluationSolidFraction(0.9, SOURCE)]
)
def test_a_point_on_the_plateau_is_refused(point: Point) -> None:
    # A metal that freezes at 800 K stays at 800 K while it does, so it has no cooling rate.
    with pytest.raises(ValueError, match="does not cool while it freezes"):
        block_in_sand(point, alloy(800.0))


# --- warnings and records --------------------------------------------------------------------


def quantities(warnings: Sequence[RuleWarning]) -> dict[str, WarningCode]:
    return {w.quantity: w.code for w in warnings if w.quantity.startswith("niyama")}


SURFACE = {"niyama_surface_volume_m3": WarningCode.OUT_OF_RANGE}


def test_a_steel_with_a_sourced_point_warns_about_its_surface_only() -> None:
    run, result = block_in_sand(EvaluationTemperature(710.0, SOURCE), alloy(MUSHY))
    assert quantities(run.warnings) == SURFACE
    (warning,) = result.warnings
    # Every cell of 6 x 5 x 4 lies in the four layers at the surface.
    assert warning.value == pytest.approx(120e-6)


@pytest.mark.parametrize(
    ("family", "text"),
    [
        ("gray_iron", "not a porosity verdict"),
        ("ductile_iron", "not a porosity verdict"),
        ("aluminum", "gas porosity"),
        ("other", "could not be checked whether it is cast iron"),
    ],
)
def test_the_alloy_family_gives_its_warning(family: str, text: str) -> None:
    point = EvaluationTemperature(710.0, SOURCE)
    run, result = block_in_sand(point, alloy(MUSHY, family=family))
    assert quantities(run.warnings) == {
        "niyama_alloy_family": WarningCode.LOW_CONFIDENCE,
        **SURFACE,
    }
    assert text in result.warnings[0].message


@pytest.mark.parametrize("source", ["TODO(source)", "TODO", "unknown"])
def test_a_point_without_a_source_gives_a_warning(source: str) -> None:
    run, _ = block_in_sand(EvaluationTemperature(710.0, source), alloy(MUSHY))
    assert quantities(run.warnings) == {
        "niyama_evaluation_point": WarningCode.MISSING_SOURCE,
        **SURFACE,
    }


@pytest.mark.parametrize("temperature_k", [690.0, 810.0])
def test_a_point_outside_the_freezing_range_gives_a_warning(temperature_k: float) -> None:
    run, _ = block_in_sand(EvaluationTemperature(temperature_k, SOURCE), alloy(MUSHY))
    (warning,) = [w for w in run.warnings if w.quantity == "niyama_evaluation_temperature_k"]
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.value == temperature_k
    assert warning.valid_range is not None
    assert (warning.valid_range.min, warning.valid_range.max) == pytest.approx((700.0, 800.0))


@pytest.mark.parametrize("temperature_k", [700.0, 800.0])
def test_the_ends_of_the_freezing_range_belong_to_it(temperature_k: float) -> None:
    stage = Stage(
        np.full((2, 2, 2), METAL), alloy(MUSHY), EvaluationTemperature(temperature_k, SOURCE)
    )
    stage.step(900.0, 600.0, 1.0)
    stage.close()
    assert "niyama_evaluation_temperature_k" not in quantities(stage.report.warnings)


def test_metal_that_never_passed_the_point_gives_a_warning() -> None:
    observer = Niyama(EvaluationTemperature(710.0, SOURCE))
    run = simulate(np.full((4, 2, 2), METAL), alloy(MUSHY), observer, end_s=0.01, held_k=COLD_SIDE)
    (warning,) = [w for w in run.warnings if w.quantity == "niyama_not_reached_volume_m3"]
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.value == pytest.approx(16e-6)
    assert np.all(np.isnan(observer.result.niyama_sqrt_k_sqrt_s_per_m))


def test_the_record_of_the_run_names_the_point_and_is_json() -> None:
    run, _ = block_in_sand(EvaluationSolidFraction(0.9, SOURCE), alloy(MUSHY))
    record = run.provenance["observers"]["niyama"]
    assert record["evaluation_point"] == {
        "kind": "solid_fraction",
        "solid_fraction": 0.9,
        "basis": "mass",
        "source": SOURCE,
    }
    assert record["evaluation_temperature_k"] == pytest.approx(710.0)
    json.dumps(run.provenance, allow_nan=False)


def test_the_result_exists_only_after_a_complete_run() -> None:
    observer = Niyama(EvaluationTemperature(710.0, SOURCE))
    with pytest.raises(RuntimeError, match="no complete run"):
        _ = observer.result
    simulate(np.full((2, 2, 2), METAL), alloy(MUSHY), observer, end_s=0.1, held_k=COLD_SIDE)
    assert observer.result.point == EvaluationTemperature(710.0, SOURCE)
    with pytest.raises(ValueError, match="no metal cell can cool through"):
        simulate(np.full((2, 2, 2), METAL), alloy(MUSHY), observer, end_s=0.1)
    with pytest.raises(RuntimeError, match="no complete run"):
        _ = observer.result


def test_the_fields_cannot_be_written() -> None:
    _, result = block_in_sand(EvaluationTemperature(710.0, SOURCE), alloy(MUSHY))
    for field in (
        result.gradient_k_per_m,
        result.cooling_rate_k_per_s,
        result.niyama_sqrt_k_sqrt_s_per_m,
        result.cell_step_over_freezing_width,
        result.unusable,
        result.one_sided,
        result.surface_layer,
    ):
        assert not field.flags.writeable
