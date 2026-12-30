"""One-dimensional reference for the solidification solver: plate, cylinder and sphere.

``tools/solid_convergence_study.py`` compares ``mrfoundry.solid`` with this solution. It is
written independently of that package and imports nothing of mrFOUNDRY, so an error in one of
the two shows as a difference between them. It is our own derivation, not taken from a handbook.

The problem
-----------

A metal body of half thickness or radius ``a`` lies in a mold layer of a given thickness. All
quantities depend on the distance ``r`` from the middle plane, the axis or the center only, and
the heat balance is::

    dH/dt = 1 / r**m * d/dr (r**m * k(T) * dT/dr),    m = 0 plate, 1 cylinder, 2 sphere

``H`` is the enthalpy per unit volume: the integral of ``rho * c_p`` over the temperature and,
in the metal, ``rho * L`` times the liquid share, which falls linearly from 1 at the liquidus to
0 at the solidus. Through the contact at ``r = a`` passes ``h * (T_metal - T_mold)`` per unit
area; an infinite ``h`` is a perfect contact. No heat passes at ``r = 0`` and at the outer end.

The solution
------------

* **Space:** shells that become finer towards the contact, on both sides of it. Each stores the
  enthalpy of its volume. The heat between two centers goes through the exact resistances of
  the two half shells for steady conduction (``dr / k``, ``ln(r2 / r1) / k`` or
  ``(1 / r1 - 1 / r2) / k`` over the matching area) and the contact between them.
* **Time:** the ordinary differential equations of the shells go to the implicit integrator
  LSODA of SciPy, which chooses its step from an error tolerance. There is no step limit and no
  safety factor.
* **T(H)** is read from a table of the integral with a fine temperature step.

What it shares with the solver of ``mrfoundry.solid`` is the physical model, the idea of storing
the enthalpy, and the formula of the heat flow between two cells: the two half cells and the
contact in series, each half cell with the conductivity at the temperature of its center. On a
plate this formula is the same; an error in it would not show as a difference on equal cells. The
grid, the time integration, the curve H(T) and the code are others.

All values are in SI units. This module holds no material data.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

__all__ = ["Medium", "RadialCase", "RadialSolution", "graded_edges_m", "solve", "uniform_edges_m"]

type FloatArray = NDArray[np.float64]

GEOMETRIES = {"plate": 0, "cylinder": 1, "sphere": 2}
"""The exponent ``m`` of the module docstring by the name of the shape."""

TABLE_STEP_K = 0.02
"""Temperature step of the H(T) table. A numerical parameter."""

RELATIVE_TOLERANCE = 1e-7
"""Error tolerance of the time integration, relative to the enthalpy at
the end of the table of each material. A numerical parameter."""


@dataclass(frozen=True)
class Medium:
    """One material; its curves are linear between the points.

    Attributes:
        density_kg_per_m3: constant density.
        temperature_k: points of the curves, strictly increasing.
        specific_heat_j_per_kg_k: specific heat without latent heat, at the points.
        conductivity_w_per_m_k: conductivity at the points.
        latent_heat_j_per_kg: latent heat; zero for a mold.
        solidus_k: fully solid at and below it. Used only with latent heat.
        liquidus_k: fully liquid at and above it.
    """

    density_kg_per_m3: float
    temperature_k: tuple[float, ...]
    specific_heat_j_per_kg_k: tuple[float, ...]
    conductivity_w_per_m_k: tuple[float, ...]
    latent_heat_j_per_kg: float = 0.0
    solidus_k: float = math.nan
    liquidus_k: float = math.nan

    def enthalpy_table(self) -> tuple[FloatArray, FloatArray]:
        """Temperatures and the enthalpy in J/m3 there, from zero at the lowest temperature."""
        low, high = self.temperature_k[0], self.temperature_k[-1]
        at = np.linspace(low, high, 1 + math.ceil((high - low) / TABLE_STEP_K))
        if self.latent_heat_j_per_kg:
            at = np.union1d(at, [self.solidus_k, self.liquidus_k])
        heat = np.interp(at, self.temperature_k, self.specific_heat_j_per_kg_k)
        enthalpy = np.zeros_like(at)
        np.cumsum((heat[1:] + heat[:-1]) / 2.0 * np.diff(at), out=enthalpy[1:])
        if self.latent_heat_j_per_kg:
            liquid = np.interp(at, [self.solidus_k, self.liquidus_k], [0.0, 1.0])
            enthalpy += self.latent_heat_j_per_kg * liquid
        return at, self.density_kg_per_m3 * enthalpy


@dataclass(frozen=True)
class RadialCase:
    """What is solved (module docstring).

    Attributes:
        shape: ``"plate"``, ``"cylinder"`` or ``"sphere"``.
        metal_half_width_m: half the plate thickness, or the radius.
        mold_thickness_m: thickness of the mold layer.
        contact_w_per_m2_k: heat transfer coefficient of the contact; infinite for a perfect one.
        pour_temperature_k: the metal at time zero.
        mold_temperature_k: the mold at time zero.
    """

    shape: str
    metal_half_width_m: float
    mold_thickness_m: float
    contact_w_per_m2_k: float
    pour_temperature_k: float
    mold_temperature_k: float


@dataclass(frozen=True, eq=False)
class RadialSolution:
    """The result of :func:`solve`.

    Attributes:
        solidification_time_s: when the last metal shell became fully solid.
        time_s: the times asked for, up to the solidification time.
        temperature_k: one row per time, one column per probe.
        outer_warming_k: warming of the outermost mold shell at the solidification time.
        heat_error: change of the heat stored in all shells over the heat that left the metal.
    """

    solidification_time_s: float
    time_s: FloatArray
    temperature_k: FloatArray
    outer_warming_k: float
    heat_error: float


def uniform_edges_m(start_m: float, end_m: float, cells: int) -> FloatArray:
    """Edges of ``cells`` shells of one width."""
    return np.linspace(start_m, end_m, cells + 1)


def graded_edges_m(start_m: float, end_m: float, cells: int, ratio: float) -> FloatArray:
    """Edges of shells whose widths grow geometrically, the last ``ratio`` times the first."""
    widths = np.geomspace(1.0, ratio, cells)
    edges = np.concatenate([[0.0], np.cumsum(widths)]) / np.sum(widths)
    result: FloatArray = start_m + (end_m - start_m) * edges
    result[-1] = end_m  # exact, not up to rounding: the middle of the metal is an end
    return result


def _half_shell_path_m(shape: str, inner_m: FloatArray, outer_m: FloatArray) -> FloatArray:
    """Resistance times conductivity of a shell, over the area factor ``r**m`` of its radii."""
    if shape == "plate":
        return outer_m - inner_m
    # The heat through the center is zero, so its infinite resistance is never used.
    with np.errstate(divide="ignore"):
        if shape == "cylinder":
            return np.asarray(np.log(outer_m / inner_m), dtype=np.float64)
        return 1.0 / inner_m - 1.0 / outer_m


class _Shells:
    """The shells of a case and the heat flows between them."""

    def __init__(
        self,
        case: RadialCase,
        metal: Medium,
        mold: Medium,
        metal_edges_m: FloatArray,
        mold_edges_m: FloatArray,
    ) -> None:
        exponent = GEOMETRIES[case.shape]
        edges_m = np.concatenate([metal_edges_m, mold_edges_m[1:]])
        self.metal_count = metal_edges_m.size - 1
        self.centers_m = (edges_m[1:] + edges_m[:-1]) / 2.0
        # Volume and area without the angle and the endless lengths, which cancel in the balance:
        # in m**(exponent + 1) and m**exponent, so no one unit fits in the names.
        self.volume_factors = np.diff(edges_m ** (exponent + 1)) / (exponent + 1)
        self._inner_path = _half_shell_path_m(case.shape, edges_m[:-1], self.centers_m)
        self._outer_path = _half_shell_path_m(case.shape, self.centers_m, edges_m[1:])
        self._contact = np.zeros(self.centers_m.size - 1)
        area_factor = case.metal_half_width_m**exponent
        self._contact[self.metal_count - 1] = 1.0 / (case.contact_w_per_m2_k * area_factor)
        self._media = (metal, mold)
        self._tables = (metal.enthalpy_table(), mold.enthalpy_table())
        self._parts = (slice(None, self.metal_count), slice(self.metal_count, None))

    def enthalpy(self, metal_k: float, mold_k: float) -> FloatArray:
        """All metal at one temperature and all mold at another."""
        enthalpy = np.empty(self.centers_m.size)
        for part, table, at in zip(self._parts, self._tables, (metal_k, mold_k), strict=True):
            enthalpy[part] = np.interp(at, *table)
        return enthalpy

    def enthalpy_scale(self) -> FloatArray:
        """The enthalpy of each shell at the end of its table, the scale of the tolerance."""
        scale = np.empty(self.centers_m.size)
        for part, (_, values) in zip(self._parts, self._tables, strict=True):
            scale[part] = values[-1]
        return scale

    def solid_enthalpy(self) -> float:
        """The enthalpy of the metal at its solidus."""
        return float(np.interp(self._media[0].solidus_k, *self._tables[0]))

    def temperature_k(self, enthalpy: FloatArray) -> FloatArray:
        """Temperature of the shells."""
        temperature = np.empty(enthalpy.shape)
        for part, (at, values) in zip(self._parts, self._tables, strict=True):
            temperature[part] = np.interp(enthalpy[part], values, at)
        return temperature

    def rate(self, _time_s: float, enthalpy: FloatArray) -> FloatArray:
        """dH/dt of the shells."""
        temperature = self.temperature_k(enthalpy)
        conductivity = np.empty(enthalpy.shape)
        for part, medium in zip(self._parts, self._media, strict=True):
            conductivity[part] = np.interp(
                temperature[part], medium.temperature_k, medium.conductivity_w_per_m_k
            )
        resistance = (
            self._outer_path[:-1] / conductivity[:-1]
            + self._contact
            + self._inner_path[1:] / conductivity[1:]
        )
        flow = np.diff(temperature) / resistance
        gain = np.zeros(enthalpy.shape)
        gain[:-1] += flow
        gain[1:] -= flow
        return gain / self.volume_factors


def solve(
    case: RadialCase,
    metal: Medium,
    mold: Medium,
    metal_edges_m: FloatArray,
    mold_edges_m: FloatArray,
    *,
    end_time_s: float,
    probes_m: Sequence[float] = (),
    output_times_s: Sequence[float] = (),
    relative_tolerance: float = RELATIVE_TOLERANCE,
) -> RadialSolution:
    """Solve ``case`` until all metal is solid.

    Args:
        case: the case.
        metal: the alloy.
        mold: the mold material.
        metal_edges_m: edges of the metal shells, from 0 to the metal half width.
        mold_edges_m: edges of the mold shells, from there to the outer end.
        end_time_s: give up at this time.
        probes_m: distances from the middle at which the temperature is wanted. It is linear
            between the centers of the shells of one material.
        output_times_s: times of the probe values, increasing. Those after the solidification
            time are left out.
        relative_tolerance: error tolerance of the time integration.

    Raises:
        ValueError: if the edges do not fit the case, or the metal is not solid at the end time.
    """
    from scipy.integrate import solve_ivp

    ends = (metal_edges_m[0], metal_edges_m[-1], mold_edges_m[0], mold_edges_m[-1])
    half_m = case.metal_half_width_m
    if not np.allclose(ends, (0.0, half_m, half_m, half_m + case.mold_thickness_m), rtol=1e-12):
        raise ValueError(f"the edges {ends} do not fit the metal and mold widths of the case")
    shells = _Shells(case, metal, mold, metal_edges_m, mold_edges_m)
    start = shells.enthalpy(case.pour_temperature_k, case.mold_temperature_k)
    solid = shells.solid_enthalpy()
    count = shells.metal_count

    def last_liquid(_time_s: float, enthalpy: FloatArray) -> float:
        return float(np.max(enthalpy[:count])) - solid

    last_liquid.terminal = True  # type: ignore[attr-defined]
    run: Any = solve_ivp(
        shells.rate,
        (0.0, end_time_s),
        start,
        method="LSODA",
        events=last_liquid,
        dense_output=bool(len(output_times_s)),
        rtol=relative_tolerance,
        atol=relative_tolerance * shells.enthalpy_scale(),
        lband=1,
        uband=1,
    )
    if not run.success or not run.t_events[0].size:
        raise ValueError(f"the metal is not solid at {end_time_s} s: {run.message}")
    solid_s = float(run.t_events[0][0])
    final = run.y_events[0][0]

    times = np.array([at for at in output_times_s if at <= solid_s], dtype=np.float64)
    values = np.empty((times.size, len(probes_m)))
    for row, at in enumerate(times):
        temperature = shells.temperature_k(run.sol(at))
        for column, probe in enumerate(probes_m):
            part = slice(None, count) if probe < half_m else slice(count, None)
            values[row, column] = np.interp(probe, shells.centers_m[part], temperature[part])

    change = (final - start) * shells.volume_factors
    return RadialSolution(
        solidification_time_s=solid_s,
        time_s=times,
        temperature_k=values,
        outer_warming_k=float(shells.temperature_k(final)[-1]) - case.mold_temperature_k,
        heat_error=float(np.sum(change)) / float(-np.sum(change[:count])),
    )
