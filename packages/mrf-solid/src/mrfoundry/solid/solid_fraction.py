"""Solid fraction by mass and by volume.

Take a unit volume in which the solid fills the fraction ``g`` and the liquid the rest. It
holds ``g * rho_s`` of solid and ``(1 - g) * rho_l`` of liquid, so the solid fraction by mass
is::

    f = g * rho_s / (g * rho_s + (1 - g) * rho_l)

and, from the volumes ``f / rho_s`` and ``(1 - f) / rho_l`` in a unit mass::

    g = f * rho_l / (f * rho_l + (1 - f) * rho_s)

Latent heat is given per unit mass, so the energy balance needs ``f``.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.validity import is_normal_positive
from mrfoundry.solid._arrays import float64_array

__all__ = ["mass_from_volume_solid_fraction", "volume_from_mass_solid_fraction"]


def mass_from_volume_solid_fraction(
    volume_solid_fraction: ArrayLike,
    density_solid_kg_per_m3: float,
    density_liquid_kg_per_m3: float,
) -> NDArray[np.float64]:
    """The solid fraction by mass for solid fractions by volume, in the same shape.

    Raises:
        TypeError: if the fractions are not real numbers.
        ValueError: if a fraction is not from 0 to 1, or a density is not positive and finite.
    """
    fraction = _fractions(volume_solid_fraction, "volume_solid_fraction")
    solid, liquid = _densities(density_solid_kg_per_m3, density_liquid_kg_per_m3)
    return _share(fraction, solid / max(solid, liquid), liquid / max(solid, liquid))


def volume_from_mass_solid_fraction(
    mass_solid_fraction: ArrayLike,
    density_solid_kg_per_m3: float,
    density_liquid_kg_per_m3: float,
) -> NDArray[np.float64]:
    """The solid fraction by volume for solid fractions by mass, in the same shape.

    Raises:
        TypeError: if the fractions are not real numbers.
        ValueError: if a fraction is not from 0 to 1, or a density is not positive and finite.
    """
    fraction = _fractions(mass_solid_fraction, "mass_solid_fraction")
    solid, liquid = _densities(density_solid_kg_per_m3, density_liquid_kg_per_m3)
    return _share(fraction, liquid / max(solid, liquid), solid / max(solid, liquid))


def _share(
    fraction: NDArray[np.float64], weight: float, other_weight: float
) -> NDArray[np.float64]:
    """``fraction`` re-weighted; the weights are at most 1, so nothing overflows."""
    part = fraction * weight
    return np.asarray(part / (part + (1.0 - fraction) * other_weight), dtype=np.float64)


def _fractions(values: ArrayLike, name: str) -> NDArray[np.float64]:
    fraction = float64_array(values, name)
    if not np.all((fraction >= 0.0) & (fraction <= 1.0)):  # also refuses NaN
        raise ValueError(f"{name}: a solid fraction must lie from 0 to 1")
    return fraction


def _densities(solid: float, liquid: float) -> tuple[float, float]:
    for name, value in (("density_solid_kg_per_m3", solid), ("density_liquid_kg_per_m3", liquid)):
        if not is_normal_positive(value):
            raise ValueError(f"{name} must be positive and finite, not {value}")
    return solid, liquid
