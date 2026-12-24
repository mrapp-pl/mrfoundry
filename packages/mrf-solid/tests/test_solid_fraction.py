"""Tests for mrfoundry.solid.solid_fraction. Every density here is fictitious."""

import numpy as np
import pytest

from mrfoundry.solid import mass_from_volume_solid_fraction, volume_from_mass_solid_fraction

DENSITY_SOLID_KG_PER_M3 = 1000.0  # fictitious
DENSITY_LIQUID_KG_PER_M3 = 800.0  # fictitious


def test_half_the_volume_solid_by_hand() -> None:
    # 1 m3 with half its volume solid: 500 kg of solid and 400 kg of liquid, so 500/900.
    fraction = mass_from_volume_solid_fraction(
        0.5, DENSITY_SOLID_KG_PER_M3, DENSITY_LIQUID_KG_PER_M3
    )
    assert float(fraction) == pytest.approx(5.0 / 9.0, rel=1e-15)


def test_half_the_mass_solid_by_hand() -> None:
    # 1 kg with half its mass solid: 0.5/1000 m3 of solid and 0.5/800 m3 of liquid, and
    # (1/1000) / (1/1000 + 1/800) = 4/9.
    fraction = volume_from_mass_solid_fraction(
        0.5, DENSITY_SOLID_KG_PER_M3, DENSITY_LIQUID_KG_PER_M3
    )
    assert float(fraction) == pytest.approx(4.0 / 9.0, rel=1e-15)


@pytest.mark.parametrize("densities", [(1000.0, 800.0), (800.0, 1000.0), (7.0, 7.0)])
def test_the_pure_phases_are_exact(densities: tuple[float, float]) -> None:
    ends = np.array([0.0, 1.0])
    np.testing.assert_array_equal(mass_from_volume_solid_fraction(ends, *densities), ends)
    np.testing.assert_array_equal(volume_from_mass_solid_fraction(ends, *densities), ends)


def test_equal_densities_change_nothing() -> None:
    fractions = np.linspace(0.0, 1.0, 11)
    np.testing.assert_allclose(
        mass_from_volume_solid_fraction(fractions, 7.0, 7.0), fractions, rtol=1e-15
    )


def test_the_two_conversions_are_inverse() -> None:
    fractions = np.linspace(0.0, 1.0, 101)
    there = mass_from_volume_solid_fraction(
        fractions, DENSITY_SOLID_KG_PER_M3, DENSITY_LIQUID_KG_PER_M3
    )
    back = volume_from_mass_solid_fraction(there, DENSITY_SOLID_KG_PER_M3, DENSITY_LIQUID_KG_PER_M3)
    np.testing.assert_allclose(back, fractions, rtol=0.0, atol=1e-15)


def test_the_shape_is_kept() -> None:
    assert mass_from_volume_solid_fraction(np.full((2, 3), 0.25), 1000.0, 800.0).shape == (2, 3)


@pytest.mark.parametrize("fraction", [-1e-12, 1.0 + 1e-12, float("nan")])
@pytest.mark.parametrize(
    "convert", [mass_from_volume_solid_fraction, volume_from_mass_solid_fraction]
)
def test_a_fraction_outside_zero_to_one_is_an_error(convert, fraction: float) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError, match="solid fraction must lie from 0 to 1"):
        convert([0.5, fraction], 1000.0, 800.0)


@pytest.mark.parametrize("density", [0.0, -1.0, float("inf"), float("nan"), 5e-324])
@pytest.mark.parametrize("position", [0, 1])
def test_a_density_that_is_not_positive_and_finite_is_an_error(
    density: float, position: int
) -> None:
    densities = [1000.0, 800.0]
    densities[position] = density
    name = ("density_solid_kg_per_m3", "density_liquid_kg_per_m3")[position]
    with pytest.raises(ValueError, match=name):
        mass_from_volume_solid_fraction(0.5, densities[0], densities[1])


@pytest.mark.parametrize("values", ["0.5", True, [None]])
def test_a_fraction_that_is_not_a_number_is_an_error(values: object) -> None:
    with pytest.raises(TypeError, match="volume_solid_fraction must be"):
        mass_from_volume_solid_fraction(values, 1000.0, 800.0)  # type: ignore[arg-type]
