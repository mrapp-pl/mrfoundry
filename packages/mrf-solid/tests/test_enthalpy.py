"""Tests for mrfoundry.solid.enthalpy.

Every material, value and BibTeX key here is fictitious, made up so that the integrals can be
done by hand. None of it is real material data and none of it may be copied into data/materials.

The alloy of the hand calculations has rho = 1000 kg/m3, L = 40 000 J/kg and c_p rising
linearly from 100 J/(kg*K) at 300 K to 300 J/(kg*K) at 500 K, constant up to 600 K. Heating
1 kg takes, without latent heat::

    300 -> 400 K: mean c_p 150, 15 000 J     400 -> 500 K: mean c_p 250, 25 000 J
    500 -> 600 K: mean c_p 300, 30 000 J

and it melts between 400 and 500 K, with f_s falling linearly from 1 to 0.
"""

import math
import tracemalloc
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.core.validity import WarningCode
from mrfoundry.solid import EnthalpyTable, build_enthalpy_table

EPS = float(np.finfo(np.float64).eps)

UNITS = {
    "density_solid_kg_per_m3": "kg/m3",
    "density_liquid_kg_per_m3": "kg/m3",
    "latent_heat_j_per_kg": "J/kg",
    "melting_temperature_k": "K",
    "liquidus_temperature_k": "K",
    "solidus_temperature_k": "K",
    "specific_heat_j_per_kg_k": "J/(kg*K)",
    "enthalpy_j_per_kg": "J/kg",
    "solid_fraction": "1",
    "heat_transfer_coefficient_w_per_m2_k": "W/(m2*K)",
}

type Points = dict[float, float]

SPECIFIC_HEAT: Points = {300.0: 100.0, 500.0: 300.0, 600.0: 300.0}
SOLID_FRACTION: Points = {300.0: 1.0, 400.0: 1.0, 500.0: 0.0, 600.0: 0.0}
# The same alloy as h(T) with h(400 K) = 0: the sensible heat plus 40 000 J/kg from 400 to 500 K.
ENTHALPY: Points = {300.0: -15000.0, 400.0: 0.0, 500.0: 65000.0, 600.0: 95000.0}


def scalar(prop: str, value: float, **extra: Any) -> dict[str, Any]:
    unit = UNITS[prop]
    return {
        "property": prop,
        "value": value,
        "unit": unit,
        "description": "Fictitious.",
        "confidence": "medium",
        "origin": "literature",
        "source": {"bibtex_key": "Fixture2000", "page": "1"},
        "valid_range": {"min": 0.0, "max": math.inf, "unit": unit},
        **extra,
    }


def table(prop: str, points: Points, **extra: Any) -> dict[str, Any]:
    entry = scalar(prop, 0.0, **extra)
    del entry["value"], entry["valid_range"]
    return {**entry, "temperature_k": list(points), "values": list(points.values())}


def density(
    value: float = 1000.0, at_k: float = 300.0, phase: str = "solid", **extra: Any
) -> dict[str, Any]:
    return scalar(f"density_{phase}_kg_per_m3", value, at_temperature_k=at_k, **extra)


def resolved(
    properties: list[dict[str, Any]], tables: list[dict[str, Any]], **fields: Any
) -> ResolvedMaterial:
    material = Material.model_validate(
        {
            "id": "fictitious_material",
            "description": "Fictitious material for tests, not a real one.",
            "properties": properties,
            "tables": tables,
            **fields,
        }
    )
    entries = {
        entry.key: ResolvedEntry(entry, Layer.PUBLIC, Path("fictitious_material.toml"))
        for entry in material.entries
    }
    return ResolvedMaterial(material, entries)


def alloy(
    properties: list[dict[str, Any]],
    tables: list[dict[str, Any]],
    thermal_model: str | None = "cp_latent",
    **fields: Any,
) -> ResolvedMaterial:
    if thermal_model is not None:
        fields["thermal_model"] = thermal_model
    return resolved(properties, tables, kind="alloy", family="other", **fields)


def mushy(
    solid_fraction: Points = SOLID_FRACTION,
    specific_heat: Points = SPECIFIC_HEAT,
    basis: str = "mass",
    *extra: dict[str, Any],
) -> EnthalpyTable:
    return build_enthalpy_table(
        alloy(
            [density(), scalar("latent_heat_j_per_kg", 40000.0), *extra],
            [
                table("specific_heat_j_per_kg_k", specific_heat),
                table("solid_fraction", solid_fraction, basis=basis),
            ],
        )
    )


def isothermal(melting_k: float = 450.0) -> EnthalpyTable:
    return build_enthalpy_table(
        alloy(
            [
                density(),
                scalar("latent_heat_j_per_kg", 40000.0),
                scalar("melting_temperature_k", melting_k),
            ],
            [table("specific_heat_j_per_kg_k", SPECIFIC_HEAT)],
        )
    )


def enthalpy_model(solidus_k: float = 400.0, liquidus_k: float = 500.0) -> EnthalpyTable:
    return build_enthalpy_table(
        alloy(
            [
                density(),
                scalar("solidus_temperature_k", solidus_k),
                scalar("liquidus_temperature_k", liquidus_k),
            ],
            [table("enthalpy_j_per_kg", ENTHALPY)],
            "enthalpy",
            reference_temperature_k=400.0,
        )
    )


def sand(points: Points | None = None, rho: float = 1500.0) -> EnthalpyTable:
    points = {300.0: 800.0, 900.0: 1200.0} if points is None else points
    return build_enthalpy_table(
        resolved([density(rho)], [table("specific_heat_j_per_kg_k", points)], kind="mold")
    )


# --- Hand calculations -------------------------------------------------------------------------

# Temperature, enthalpy above 300 K in J/m3 (= 1000 kg/m3 times J/kg), solid fraction.
MUSHY_BY_HAND = [
    (300.0, 0.0, 1.0),
    (350.0, 125.0 * 50.0 * 1000.0, 1.0),  # mean c_p of 100 and 150
    (400.0, 15000.0e3, 1.0),
    (450.0, (15000.0 + 225.0 * 50.0 + 20000.0) * 1000.0, 0.5),  # half of the latent heat
    (500.0, (15000.0 + 25000.0 + 40000.0) * 1000.0, 0.0),
    (600.0, (15000.0 + 25000.0 + 40000.0 + 30000.0) * 1000.0, 0.0),
]


@pytest.mark.parametrize(("temperature_k", "enthalpy", "fraction"), MUSHY_BY_HAND)
def test_mushy_alloy_by_hand(temperature_k: float, enthalpy: float, fraction: float) -> None:
    curve = mushy()
    assert float(curve.enthalpy_j_per_m3(temperature_k)) == pytest.approx(enthalpy, rel=1e-14)
    assert float(curve.temperature_k(enthalpy)) == pytest.approx(temperature_k, rel=1e-14)
    assert float(curve.solid_fraction(enthalpy)) == pytest.approx(fraction, abs=1e-14)


def test_mushy_alloy_solid_and_liquid_limits() -> None:
    curve = mushy()
    assert curve.fully_solid_enthalpy_j_per_m3 == pytest.approx(15.0e6, rel=1e-14)
    assert curve.fully_liquid_enthalpy_j_per_m3 == pytest.approx(80.0e6, rel=1e-14)
    assert curve.plateau_temperature_k is None


def test_two_halves_at_different_temperatures_come_to_equilibrium() -> None:
    """Half a block at 600 K and half at 300 K, isolated: the mean enthalpy is kept.

    The solid half has 0 and the liquid half 110e6 J/m3, so both end at 55e6 J/m3. In the
    freezing range, t kelvin above 400 K, c_p = 200 + t, so 1 kg holds
    15 000 + 200 t + t**2 / 2 + 400 t J. With 55 000 J: t**2 + 1200 t = 80 000.
    """
    curve = mushy()
    mean = float(np.mean(curve.enthalpy_j_per_m3([600.0, 300.0])))
    t = -600.0 + math.sqrt(440000.0)
    assert float(curve.temperature_k(mean)) == pytest.approx(400.0 + t, rel=1e-14)
    assert float(curve.solid_fraction(mean)) == pytest.approx(1.0 - t / 100.0, rel=1e-14)


def test_isothermal_alloy_by_hand() -> None:
    curve = isothermal()
    solid = (15000.0 + 225.0 * 50.0) * 1000.0  # 300 -> 400 -> 450 K
    liquid = solid + 40000.0 * 1000.0
    assert curve.plateau_temperature_k == 450.0
    assert curve.fully_solid_enthalpy_j_per_m3 == pytest.approx(solid, rel=1e-14)
    assert curve.fully_liquid_enthalpy_j_per_m3 == pytest.approx(liquid, rel=1e-14)
    # 500 K: another 50 K at a mean c_p of 275.
    assert float(curve.enthalpy_j_per_m3(500.0)) == pytest.approx(liquid + 13750.0e3, rel=1e-14)
    assert float(curve.temperature_k(liquid + 13750.0e3)) == pytest.approx(500.0, rel=1e-14)


def test_the_plateau_holds_the_temperature_while_the_solid_melts() -> None:
    curve = isothermal()
    solid, liquid = curve.fully_solid_enthalpy_j_per_m3, curve.fully_liquid_enthalpy_j_per_m3
    assert solid is not None
    assert liquid is not None
    melted = np.linspace(0.0, 1.0, 11)
    enthalpy = np.minimum(solid + melted * 40.0e6, liquid)
    np.testing.assert_array_equal(curve.temperature_k(enthalpy), np.full(11, 450.0))
    np.testing.assert_allclose(curve.solid_fraction(enthalpy), 1.0 - melted, atol=1e-14)
    # One rounding step to either side the alloy is fully solid or fully liquid.
    beside = [np.nextafter(solid, 0.0), np.nextafter(liquid, np.inf)]
    np.testing.assert_array_equal(curve.solid_fraction(beside), [1.0, 0.0])


def test_the_enthalpy_at_the_melting_temperature_is_not_unique() -> None:
    curve = isothermal()
    with pytest.raises(ValueError, match=r"melting temperature 450\.0 K is not unique"):
        curve.enthalpy_j_per_m3([400.0, 450.0])
    below, above = curve.enthalpy_j_per_m3([np.nextafter(450.0, 0.0), np.nextafter(450.0, 500.0)])
    assert above - below == pytest.approx(40.0e6, rel=1e-13)


def test_how_the_latent_heat_is_released_does_not_change_the_total() -> None:
    """Heating from solid to liquid takes the same heat, whatever path the melting follows."""
    totals = [curve.enthalpy_j_per_m3(600.0) for curve in (mushy(), isothermal(), isothermal(320))]
    np.testing.assert_allclose(totals, 110.0e6, rtol=1e-14)


def test_enthalpy_model_by_hand() -> None:
    curve = enthalpy_model()
    np.testing.assert_allclose(
        curve.enthalpy_j_per_m3([300.0, 350.0, 400.0, 450.0, 600.0]),
        [-15.0e6, -7.5e6, 0.0, 32.5e6, 95.0e6],
        rtol=1e-14,
        atol=1e-8,
    )
    np.testing.assert_allclose(
        curve.temperature_k([-7.5e6, 0.0, 32.5e6]), [350.0, 400.0, 450.0], rtol=1e-14
    )
    assert curve.fully_solid_enthalpy_j_per_m3 == pytest.approx(0.0, abs=1e-8)
    assert curve.fully_liquid_enthalpy_j_per_m3 == pytest.approx(65.0e6, rel=1e-14)


def test_enthalpy_model_has_no_solid_fraction() -> None:
    curve = enthalpy_model()
    assert curve.node_solid_fraction is None
    with pytest.raises(ValueError, match="has no solid fraction"):
        curve.solid_fraction(0.0)


def test_mold_material_by_hand() -> None:
    curve = sand()
    # Mean c_p over 600 K is 1000 J/(kg*K); over the first 300 K it is 900 J/(kg*K).
    assert float(curve.enthalpy_j_per_m3(900.0)) == pytest.approx(1500.0 * 1000.0 * 600.0)
    assert float(curve.enthalpy_j_per_m3(600.0)) == pytest.approx(1500.0 * 900.0 * 300.0)
    assert float(curve.temperature_k(1500.0 * 900.0 * 300.0)) == pytest.approx(600.0, rel=1e-14)
    assert curve.fully_solid_enthalpy_j_per_m3 is None
    assert curve.fully_liquid_enthalpy_j_per_m3 is None
    with pytest.raises(ValueError, match="has no solid fraction"):
        curve.solid_fraction(0.0)


def test_falling_specific_heat_by_hand() -> None:
    # c_p from 1200 to 800: the quadratic term is negative. Over the first 300 K the mean is 1100.
    curve = sand({300.0: 1200.0, 900.0: 800.0})
    assert float(curve.enthalpy_j_per_m3(600.0)) == pytest.approx(1500.0 * 1100.0 * 300.0)
    assert float(curve.temperature_k(1500.0 * 1100.0 * 300.0)) == pytest.approx(600.0, rel=1e-14)


# --- Solid fraction by volume ------------------------------------------------------------------


def test_volume_basis_is_converted_to_mass_by_hand() -> None:
    # Half the volume solid: 500 kg of 1000 kg/m3 solid, 400 kg of 800 kg/m3 liquid, so f_l = 4/9.
    points = {300.0: 1.0, 400.0: 1.0, 450.0: 0.5, 500.0: 0.0, 600.0: 0.0}
    curve = mushy(points, SPECIFIC_HEAT, "volume", density(800.0, phase="liquid"))
    enthalpy = (15000.0 + 11250.0 + 40000.0 * 4.0 / 9.0) * 1000.0
    assert float(curve.enthalpy_j_per_m3(450.0)) == pytest.approx(enthalpy, rel=1e-14)
    assert float(curve.solid_fraction(enthalpy)) == pytest.approx(5.0 / 9.0, rel=1e-14)
    # The latent heat is per unit mass, so the total does not depend on the basis.
    assert float(curve.enthalpy_j_per_m3(600.0)) == pytest.approx(110.0e6, rel=1e-14)


def test_volume_basis_differs_between_points_by_at_most_the_documented_bound() -> None:
    curve = mushy(SOLID_FRACTION, SPECIFIC_HEAT, "volume", density(800.0, phase="liquid"))
    temperature = np.linspace(400.0, 500.0, 10001)
    by_volume = (500.0 - temperature) / 100.0
    by_mass = by_volume * 1000.0 / (by_volume * 1000.0 + (1.0 - by_volume) * 800.0)
    used = curve.solid_fraction(curve.enthalpy_j_per_m3(temperature))
    k = math.sqrt(0.8)
    assert float(np.max(np.abs(by_mass - used))) == pytest.approx((1 - k) / (1 + k), rel=1e-6)


def test_volume_basis_needs_the_liquid_density() -> None:
    with pytest.raises(ValueError, match="has no density_liquid_kg_per_m3"):
        mushy(SOLID_FRACTION, SPECIFIC_HEAT, "volume")


# --- Range -------------------------------------------------------------------------------------


def test_the_table_covers_only_the_common_range() -> None:
    curve = mushy({350.0: 1.0, 400.0: 1.0, 500.0: 0.0, 550.0: 0.0})
    assert curve.temperature_range_k == (350.0, 550.0)
    # From 350 K (c_p 150) to 400 K (c_p 200): mean 175.
    assert float(curve.enthalpy_j_per_m3(400.0)) == pytest.approx(175.0 * 50.0 * 1000.0)


def test_the_error_names_the_property_that_ends_the_range() -> None:
    """The specific heat covers 350 K, so the message must say what does not."""
    heat, fraction = "specific_heat_j_per_kg_k", "solid_fraction"
    cases = [
        (mushy({400.0: 1.0, 500.0: 0.0}), (fraction, fraction)),
        (mushy({400.0: 1.0, 700.0: 0.0}), (fraction, heat)),
        (mushy(), (f"{heat} and {fraction}", f"{heat} and {fraction}")),
        (isothermal(), (heat, heat)),
        (sand(), (heat, heat)),
        (enthalpy_model(), ("enthalpy_j_per_kg", "enthalpy_j_per_kg")),
    ]
    for curve, (low, high) in cases:
        assert curve.range_set_by == (low, high)
        with pytest.raises(ValueError, match=f"ends at .* K by {low} and at .* K by {high}$"):
            curve.enthalpy_j_per_m3(200.0)
        with pytest.raises(ValueError, match=f"ends at .* K by {low} and at .* K by {high}$"):
            curve.temperature_k(1e12)


@pytest.mark.parametrize("build", [mushy, isothermal, enthalpy_model])
def test_outside_the_table_is_an_error(build: Any) -> None:
    curve: EnthalpyTable = build()
    low_k, high_k = curve.temperature_range_k
    low, high = curve.enthalpy_range_j_per_m3
    for bad in (np.nextafter(low_k, 0.0), np.nextafter(high_k, np.inf), math.nan, math.inf):
        with pytest.raises(ValueError, match=r"temperature .* is outside the table .*1 of 2"):
            curve.enthalpy_j_per_m3([low_k, bad])
    tolerance = curve.enthalpy_rounding_j_per_m3
    for bad in (low - 1.1 * tolerance, high + 1.1 * tolerance, math.nan, -math.inf):
        with pytest.raises(ValueError, match=r"enthalpy .* is outside the table .*1 of 2"):
            curve.temperature_k([low, bad])


def awkward_sand() -> EnthalpyTable:
    """Fictitious numbers whose products round: without care the table ends 1e-13 K too high."""
    return sand({300.0: 2047.1, 982.6: 285.7}, 5360.8)


def narrow_hot_sand() -> EnthalpyTable:
    """A tenth of a kelvin at 1500 K: the rounding of T counts far more than that of H."""
    return sand({1500.0: 900.0, 1500.1: 1000.0})


def uneven_sand() -> EnthalpyTable:
    """Fictitious ends with ``low + (high - low) != high`` in floating point."""
    return sand({302.9: 1000.0, 1524.3: 1200.0})


ALL_KINDS = [
    mushy,
    isothermal,
    enthalpy_model,
    sand,
    awkward_sand,
    narrow_hot_sand,
    uneven_sand,
]


@pytest.mark.parametrize("build", ALL_KINDS)
def test_the_ends_of_the_table_are_exact(build: Any) -> None:
    curve: EnthalpyTable = build()
    ends_k, ends = curve.temperature_range_k, curve.enthalpy_range_j_per_m3
    np.testing.assert_array_equal(curve.enthalpy_j_per_m3(ends_k), ends)
    np.testing.assert_array_equal(curve.temperature_k(ends), ends_k)


def test_just_below_the_end_the_temperature_does_not_pass_the_end() -> None:
    """One rounding step below the last enthalpy of a fictitious table whose numbers round up."""
    curve = sand({300.0: 2670.6, 1089.5: 452.3}, 3220.5)
    high = curve.enthalpy_range_j_per_m3[1]
    assert float(curve.temperature_k(np.nextafter(high, 0.0))) <= 1089.5


def test_a_specific_heat_that_almost_vanishes_leaves_no_root_of_a_negative_number() -> None:
    """At the end of such a segment dH/dT is almost zero, and rounding can make it negative."""
    curve = sand({300.0: 1779.6, 1180.2: 860.4, 1295.4: 1e-7}, 3182.8)
    with np.errstate(invalid="raise"):
        assert float(curve.temperature_k(curve.enthalpy_range_j_per_m3[1])) == 1295.4


@pytest.mark.parametrize("build", ALL_KINDS)
def test_an_enthalpy_outside_by_rounding_only_is_at_the_end(build: Any) -> None:
    curve: EnthalpyTable = build()
    low, high = curve.enthalpy_range_j_per_m3
    tolerance = curve.enthalpy_rounding_j_per_m3
    beyond = [low - 0.9 * tolerance, high + 0.9 * tolerance]
    np.testing.assert_array_equal(curve.temperature_k(beyond), curve.temperature_range_k)
    if curve.node_solid_fraction is not None:
        np.testing.assert_array_equal(curve.solid_fraction(beyond), [1.0, 0.0])
    # The tolerance is far below any enthalpy that matters: less than 1e-10 K of sensible heat.
    assert tolerance < 1e-10 * float(np.min(curve.segment_heat_capacity_j_per_m3_k))


@pytest.mark.parametrize("build", ALL_KINDS)
@pytest.mark.parametrize("cooling", [True, False])
@pytest.mark.parametrize("share", [1.0, 0.9])
def test_a_body_may_relax_to_a_wall_at_the_end_of_the_table(
    build: Any, cooling: bool, share: float
) -> None:
    """Seven cells from one end of the table to a wall held at the other (ADR 0014, step limit).

    The step is ``share`` of the limit. In exact arithmetic no cell can pass the wall's
    temperature; the stored enthalpies may pass it by rounding, and only by that. The heat that
    left the body is the heat that crossed its two walls.
    """
    curve: EnthalpyTable = build()
    low_k, high_k = curve.temperature_range_k
    start_k, wall_k = (high_k, low_k) if cooling else (low_k, high_k)
    # Conductance 1 between cells and 2 from a wall to the center of its cell, so 3 at most.
    step = share * curve.minimum_heat_capacity_j_per_m3_k(low_k, high_k) / 3.0
    enthalpy = np.full(7, float(curve.enthalpy_j_per_m3(start_k)))
    total = float(np.sum(enthalpy))
    crossed = 0.0
    for _ in range(6000):
        temperature = curve.temperature_k(enthalpy)
        flux = np.diff(np.concatenate([[wall_k], temperature, [wall_k]]))
        flux[[0, -1]] *= 2.0
        enthalpy = enthalpy + step * np.diff(flux)
        crossed += step * float(flux[-1] - flux[0])
    np.testing.assert_allclose(curve.temperature_k(enthalpy), wall_k, rtol=1e-14)
    largest = float(np.max(np.abs(curve.enthalpy_range_j_per_m3)))
    assert float(np.sum(enthalpy)) - total == pytest.approx(crossed, rel=0.0, abs=1e-10 * largest)


def test_shapes_are_kept() -> None:
    curve = mushy()
    temperature = np.array([[310.0, 420.0, 530.0], [340.0, 450.0, 560.0]])
    enthalpy = curve.enthalpy_j_per_m3(temperature)
    assert enthalpy.shape == curve.temperature_k(enthalpy).shape == (2, 3)
    assert curve.temperature_k(np.empty((0, 4))).shape == (0, 4)


@pytest.mark.parametrize("values", ["400", True, [None], 400j])
def test_values_that_are_not_real_numbers_are_an_error(values: Any) -> None:
    with pytest.raises(TypeError, match="temperature_k must be real numbers"):
        mushy().enthalpy_j_per_m3(values)
    with pytest.raises(TypeError, match="enthalpy_j_per_m3 must be real numbers"):
        mushy().temperature_k(values)


def test_large_arrays_give_the_same_values_as_small_ones() -> None:
    """The work is done in blocks; neither their borders nor the memory order may show."""
    curve = mushy()
    temperature = np.linspace(300.0, 600.0, 150_000).reshape(300, 500)
    enthalpy = curve.enthalpy_j_per_m3(temperature)
    for method, values in (
        (curve.enthalpy_j_per_m3, temperature),
        (curve.temperature_k, enthalpy),
        (curve.solid_fraction, enthalpy),
    ):
        whole = method(values)
        np.testing.assert_array_equal(whole, np.stack([method(row) for row in values]))
        np.testing.assert_array_equal(method(values.T), whole.T)


def test_the_memory_per_cell_is_little_more_than_the_result() -> None:
    """The solver looks up every cell in every step, so full-size work arrays would add up."""
    curve = mushy()
    temperature = np.linspace(300.0, 600.0, 2_000_000)
    enthalpy = curve.enthalpy_j_per_m3(temperature)
    for method, values in (
        (curve.enthalpy_j_per_m3, temperature),
        (curve.temperature_k, enthalpy),
        (curve.solid_fraction, enthalpy),
    ):
        tracemalloc.start()
        method(values)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        # The result is 8 bytes per cell; the rest is the work arrays of one block.
        assert peak / values.size < 12.0


def test_the_arrays_are_read_only() -> None:
    with pytest.raises(ValueError, match="read-only"):
        mushy().node_enthalpy_j_per_m3[0] = 1.0


# --- Lower bound of the heat capacity ----------------------------------------------------------


@pytest.mark.parametrize(
    ("curve", "low_k", "high_k", "expected"),
    [
        # Without latent heat, also across the freezing range or the plateau.
        (mushy(), 300.0, 600.0, 100.0e3),
        (mushy(), 350.0, 600.0, 150.0e3),
        (isothermal(), 440.0, 460.0, 240.0e3),
        # Slopes 150, 650 and 300 J/(kg*K); a segment that only touches the range is left out.
        (enthalpy_model(), 300.0, 600.0, 150.0e3),
        (enthalpy_model(), 400.0, 500.0, 650.0e3),
        (enthalpy_model(), 450.0, 600.0, 300.0e3),
        # The smallest value is at a point inside the range.
        (sand({300.0: 900.0, 500.0: 700.0, 900.0: 1100.0}, 1000.0), 350.0, 900.0, 700.0e3),
        (sand({300.0: 1200.0, 900.0: 800.0}, 1000.0), 300.0, 600.0, 1000.0e3),
        # One temperature, as in a run where nothing changes. At a corner of the enthalpy table
        # the smaller of the two slopes counts, and at the plateau the sensible heat alone.
        (mushy(), 350.0, 350.0, 150.0e3),
        (mushy(), 300.0, 300.0, 100.0e3),
        (mushy(), 600.0, 600.0, 300.0e3),
        (isothermal(), 450.0, 450.0, 250.0e3),
        (enthalpy_model(), 400.0, 400.0, 150.0e3),
        (enthalpy_model(), 500.0, 500.0, 300.0e3),
        (enthalpy_model(), 450.0, 450.0, 650.0e3),
    ],
)
def test_minimum_heat_capacity_by_hand(
    curve: EnthalpyTable, low_k: float, high_k: float, expected: float
) -> None:
    assert curve.minimum_heat_capacity_j_per_m3_k(low_k, high_k) == pytest.approx(
        expected, rel=1e-13
    )


def test_minimum_heat_capacity_needs_a_range_inside_the_table() -> None:
    for low_k, high_k in ((400.0, 399.0), (math.nan, 400.0), (400.0, math.nan)):
        with pytest.raises(ValueError, match="must not be above"):
            mushy().minimum_heat_capacity_j_per_m3_k(low_k, high_k)
    with pytest.raises(ValueError, match="outside the table"):
        mushy().minimum_heat_capacity_j_per_m3_k(299.0, 400.0)


# --- Any tables --------------------------------------------------------------------------------


@st.composite
def random_alloys(draw: st.DrawFn) -> tuple[Points, Points | float]:
    """Specific heat points and either solid fraction points or a melting temperature."""

    def temperatures(count: int) -> list[float]:
        steps = draw(st.lists(st.integers(1, 4000), min_size=count, max_size=count))
        return [300.0 + sum(steps[: index + 1]) / 10.0 for index in range(count)]

    count = draw(st.integers(2, 6))
    heats = draw(st.lists(st.floats(50.0, 5000.0), min_size=count, max_size=count))
    specific_heat = dict(zip(temperatures(count), heats, strict=True))
    low, high = min(specific_heat), max(specific_heat)
    if draw(st.booleans()):
        melting = low + (high - low) * draw(st.floats(0.01, 0.99))
        return specific_heat, melting
    count = draw(st.integers(2, 6))
    fractions = draw(st.lists(st.floats(0.0, 1.0), min_size=count, max_size=count))
    # Points that share the first temperature range, so the common range is never empty.
    first = low - draw(st.integers(0, 50))
    steps = draw(st.lists(st.integers(1, 2000), min_size=count - 1, max_size=count - 1))
    at = [first] + [low + sum(steps[: index + 1]) / 10.0 for index in range(count - 1)]
    return specific_heat, dict(zip(at, sorted(fractions, reverse=True), strict=True))


def _value(points: Points, at: Fraction) -> Fraction:
    for (x0, y0), (x1, y1) in pairwise(points.items()):
        if x0 <= at <= x1:
            left, right = Fraction(y0), Fraction(y1)
            return left + (right - left) * (at - Fraction(x0)) / (Fraction(x1) - Fraction(x0))
    raise AssertionError


def heat_taken_up(
    specific_heat: Points, freezing: Points | float, low_k: float, high_k: float
) -> float:
    """Heat to warm 1 m3 from ``low_k`` to ``high_k`` in rational arithmetic, without rounding.

    Independent of the code under test: the area of each trapezoid under the c_p points, plus
    the latent heat of the solid that melted in between.
    """
    low, high = Fraction(low_k), Fraction(high_k)
    corners = [low, *(Fraction(at) for at in specific_heat if low < at < high), high]
    joules = sum(
        (
            (_value(specific_heat, start) + _value(specific_heat, end)) / 2 * (end - start)
            for start, end in pairwise(corners)
        ),
        Fraction(0),
    )
    if isinstance(freezing, float):
        melted = Fraction(int(low < freezing < high))
    else:
        melted = _value(freezing, low) - _value(freezing, high)
    return float(1000 * (joules + 40000 * melted))


@settings(max_examples=200, deadline=None)
@given(random_alloys(), st.lists(st.floats(0.0, 1.0), min_size=2, max_size=20))
def test_any_alloy_keeps_the_heat_and_inverts_exactly(
    case: tuple[Points, Points | float], positions: list[float]
) -> None:
    specific_heat, freezing = case
    if isinstance(freezing, float):
        curve = build_enthalpy_table(
            alloy(
                [
                    density(),
                    scalar("latent_heat_j_per_kg", 40000.0),
                    scalar("melting_temperature_k", freezing),
                ],
                [table("specific_heat_j_per_kg_k", specific_heat)],
            )
        )
    else:
        curve = mushy(freezing, specific_heat)
    low_k, high_k = curve.temperature_range_k
    np.testing.assert_array_equal(
        curve.temperature_k(curve.enthalpy_range_j_per_m3), curve.temperature_range_k
    )
    temperature = np.unique(np.clip(low_k + (high_k - low_k) * np.array(positions), low_k, high_k))
    temperature = temperature[temperature != curve.plateau_temperature_k]
    if temperature.size == 0:
        return
    enthalpy = curve.enthalpy_j_per_m3(temperature)

    # Rounding of H: a few steps of the largest |H| and, as f_s is rounded relative to 1, of the
    # whole latent heat. Over dH/dT it is the error of T. 5000 random alloys needed a factor
    # between 1 and 2; 8 leaves a margin.
    largest = float(np.max(np.abs(curve.enthalpy_range_j_per_m3))) + 1000.0 * 40000.0
    enthalpy_error = 8.0 * EPS * largest
    slope = float(np.min(curve.segment_heat_capacity_j_per_m3_k))
    temperature_error = enthalpy_error / slope + 4.0 * EPS * high_k

    assert np.all(np.diff(enthalpy) >= 0.0)
    for at, value in zip(temperature, enthalpy, strict=True):
        expected = heat_taken_up(specific_heat, freezing, float(temperature[0]), float(at))
        assert value - enthalpy[0] == pytest.approx(expected, rel=0.0, abs=enthalpy_error)
    np.testing.assert_allclose(
        curve.temperature_k(enthalpy), temperature, rtol=0.0, atol=temperature_error
    )

    # The way back and forth, from enthalpies spread over the table (also on the plateau).
    low, high = curve.enthalpy_range_j_per_m3
    spread = np.clip(low + (high - low) * np.sort(positions), low, high)
    back_k = curve.temperature_k(spread)
    fraction = curve.solid_fraction(spread)
    assert np.all(np.diff(back_k) >= -temperature_error)
    assert np.all((back_k >= low_k) & (back_k <= high_k))
    assert np.all((fraction >= 0.0) & (fraction <= 1.0))
    off = back_k != curve.plateau_temperature_k
    np.testing.assert_allclose(
        curve.enthalpy_j_per_m3(back_k[off]),
        spread[off],
        rtol=0.0,
        atol=enthalpy_error + 4.0 * EPS * high_k * _steepest(curve),
    )


def _steepest(curve: EnthalpyTable) -> float:
    """Largest dH/dT, bounded by the heat capacity and the latent heat over the segment width."""
    width = np.diff(curve.node_temperature_k)
    rise = np.diff(curve.node_enthalpy_j_per_m3)
    capacity = np.max(curve.segment_heat_capacity_j_per_m3_k, axis=1)
    return float(np.max(capacity + rise / np.where(width > 0.0, width, np.inf)))


# --- Material data that cannot give a curve ----------------------------------------------------


def test_missing_and_repeated_properties_are_errors() -> None:
    heat = table("specific_heat_j_per_kg_k", SPECIFIC_HEAT)
    latent = scalar("latent_heat_j_per_kg", 40000.0)
    melting = scalar("melting_temperature_k", 450.0)
    by_mass = table("solid_fraction", SOLID_FRACTION, basis="mass")
    by_volume = table("solid_fraction", SOLID_FRACTION, basis="volume")
    cases = [
        (alloy([latent, melting], [heat]), "has no density_solid_kg_per_m3"),
        (alloy([density(), latent, melting], []), "has no specific_heat_j_per_kg_k"),
        (alloy([density(), melting], [heat]), "has no latent_heat_j_per_kg"),
        (alloy([density(), latent], [heat]), "has neither a solid_fraction table nor"),
        (
            alloy([density(), density(at_k=500.0), latent, melting], [heat]),
            r"density_solid_kg_per_m3 2 times \(at_temperature_k=300.0; at_temperature_k=500.0\)",
        ),
        (alloy([density(), latent], [heat, by_mass, by_volume]), "solid_fraction 2 times"),
        (alloy([density()], [], None), "has no thermal_model"),
        (resolved([density()], [], kind="mold"), "has no specific_heat_j_per_kg_k"),
        (
            resolved(
                [scalar("heat_transfer_coefficient_w_per_m2_k", 500.0, confidence="low")],
                [],
                kind="interface",
                alloy_id="fictitious_alloy",
                mold_id="fictitious_mold",
            ),
            "is an interface",
        ),
    ]
    for material, message in cases:
        with pytest.raises(ValueError, match=message):
            build_enthalpy_table(material)


@pytest.mark.parametrize("missing", ["solidus_temperature_k", "liquidus_temperature_k"])
def test_enthalpy_model_needs_the_solidus_and_the_liquidus(missing: str) -> None:
    limits = {"solidus_temperature_k": 400.0, "liquidus_temperature_k": 500.0}
    del limits[missing]
    material = alloy(
        [density(), *(scalar(prop, value) for prop, value in limits.items())],
        [table("enthalpy_j_per_kg", ENTHALPY)],
        "enthalpy",
        reference_temperature_k=400.0,
    )
    with pytest.raises(ValueError, match=f"has no {missing}"):
        build_enthalpy_table(material)


def test_solidus_and_liquidus_must_lie_in_the_enthalpy_table() -> None:
    with pytest.raises(ValueError, match=r"solidus_temperature_k 299\.0 K is outside"):
        enthalpy_model(solidus_k=299.0)
    with pytest.raises(ValueError, match=r"liquidus_temperature_k 601\.0 K is outside"):
        enthalpy_model(liquidus_k=601.0)


def test_solid_fraction_must_not_rise_with_temperature() -> None:
    with pytest.raises(ValueError, match=r"solid_fraction rises from 0\.4 to 0\.5 between 450\.0"):
        mushy({400.0: 1.0, 450.0: 0.4, 460.0: 0.5, 500.0: 0.0})


@pytest.mark.parametrize("points", [{600.0: 1.0, 700.0: 0.0}, {650.0: 1.0, 700.0: 0.0}])
def test_tables_without_a_common_range_are_an_error(points: Points) -> None:
    with pytest.raises(ValueError, match="no common range"):
        mushy(points)


@pytest.mark.parametrize("melting_k", [299.0, 300.0, 600.0, 601.0])
def test_the_melting_temperature_must_lie_inside_the_specific_heat_table(melting_k: float) -> None:
    with pytest.raises(ValueError, match="must lie inside the specific heat table"):
        isothermal(melting_k)


def test_a_solid_fraction_that_never_reaches_one_has_no_fully_solid_enthalpy() -> None:
    curve = mushy({400.0: 0.9, 500.0: 0.0})
    assert curve.fully_solid_enthalpy_j_per_m3 is None
    assert curve.fully_liquid_enthalpy_j_per_m3 is not None
    # A tenth is liquid already at the lowest temperature: 4000 J/kg.
    assert float(curve.enthalpy_j_per_m3(400.0)) == pytest.approx(4.0e6, rel=1e-14)


@pytest.mark.parametrize(("rho", "heat"), [(1e200, 1e200), (1e-200, 1e-200)])
def test_values_too_large_or_too_small_to_compute_are_an_error(rho: float, heat: float) -> None:
    with pytest.raises(ValueError, match="too large or too small"):
        sand({300.0: heat, 900.0: heat}, rho)


# --- Provenance --------------------------------------------------------------------------------


def test_warnings_and_sources_of_the_used_properties_only() -> None:
    material = alloy(
        [
            density(origin="default", confidence="low", reason="fictitious"),
            scalar("latent_heat_j_per_kg", 40000.0, source="TODO(source)"),
            scalar(
                "melting_temperature_k", 450.0, source={"bibtex_key": "Fixture2001", "page": "2"}
            ),
            # Not used by this curve, so its warning must not appear.
            density(800.0, phase="liquid", confidence="low"),
        ],
        [table("specific_heat_j_per_kg_k", SPECIFIC_HEAT)],
    )
    curve = build_enthalpy_table(material)
    assert [(w.code, w.quantity) for w in curve.warnings] == [
        (WarningCode.LOW_CONFIDENCE, "fictitious_material.density_solid_kg_per_m3"),
        (WarningCode.MISSING_SOURCE, "fictitious_material.latent_heat_j_per_kg"),
    ]
    assert curve.source_keys == ("Fixture2000", "Fixture2001")
    assert curve.material_id == "fictitious_material"


def test_the_enthalpy_model_reports_the_solidus_and_the_liquidus_too() -> None:
    material = alloy(
        [
            density(),
            scalar("solidus_temperature_k", 400.0, confidence="low"),
            scalar("liquidus_temperature_k", 500.0, confidence="low"),
        ],
        [table("enthalpy_j_per_kg", ENTHALPY)],
        "enthalpy",
        reference_temperature_k=400.0,
    )
    quantities = [warning.quantity for warning in build_enthalpy_table(material).warnings]
    assert quantities == [
        "fictitious_material.solidus_temperature_k",
        "fictitious_material.liquidus_temperature_k",
    ]
