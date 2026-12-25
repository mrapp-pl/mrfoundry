"""The solver against an exact solution of freezing (docs/theory/freezing-reference.md).

The slope dH/dT is chosen over eta = x / sqrt(t), and the alloy follows from it: its enthalpy is
made of straight lines, which the tables of the solver hold without an error. Every alloy and mold
here is fictitious. The tolerances are about 1.5
times the measured errors, which stand next to them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Adiabatic,
    EvaluationTemperature,
    InstantFill,
    NativeUpdateStep,
    Niyama,
    OuterCondition,
    OuterConditions,
    PrescribedTemperature,
    RunSettings,
    Side,
    SolidificationResult,
    simulate_solidification,
)

type Array = NDArray[np.float64]

ALLOY, SAND = "fictitious_alloy", "fictitious_sand"
DENSITY_KG_PER_M3 = 1000.0
LOW_K, HIGH_K = 200.0, 1300.0  # ends of the tables
SPACING_M = 1e-3


@dataclass(frozen=True)
class Freezing:
    """Metal in x > 0 that freezes from x = 0: section 1 of the theory page, three straight lines.

    Attributes:
        face_k: temperature at x = 0.
        start_k: temperature of the metal at the start.
        solidus_eta, liquidus_eta: where the solidus and the liquidus are, in m/s^0.5.
        freezing_j_per_m3_k: dH/dT between them, latent heat included.
        capacity_j_per_m3_k: dH/dT elsewhere.
        conductivity_w_per_m_k: the same everywhere.
    """

    face_k: float
    start_k: float
    solidus_eta: float
    liquidus_eta: float
    freezing_j_per_m3_k: float
    capacity_j_per_m3_k: float = 1e5
    conductivity_w_per_m_k: float = 30.0

    def _exponent(self, eta: float) -> float:
        """P of equation (3)."""
        c, b = self.capacity_j_per_m3_k, self.freezing_j_per_m3_k - self.capacity_j_per_m3_k
        inside = min(max(eta, self.solidus_eta), self.liquidus_eta)
        latent = b * (inside**2 - self.solidus_eta**2)
        return (c * eta**2 + latent) / (4.0 * self.conductivity_w_per_m_k)

    def _j(self, eta: float) -> float:
        """J of equation (4), the sum over the three zones; ``inf`` is allowed."""
        total = 0.0
        ends = (0.0, self.solidus_eta, self.liquidus_eta, math.inf)
        slopes = (self.capacity_j_per_m3_k, self.freezing_j_per_m3_k, self.capacity_j_per_m3_k)
        for (low, high), slope in zip(pairwise(ends), slopes, strict=True):
            if eta > low:
                root = math.sqrt(slope / (4.0 * self.conductivity_w_per_m_k))
                share = math.erf(root * min(eta, high)) - math.erf(root * low)
                offset = math.exp((root * low) ** 2 - self._exponent(low))
                total += offset * share * math.sqrt(math.pi) / (2.0 * root)
        return total / self.conductivity_w_per_m_k

    @property
    def flux(self) -> float:
        """F at the face; the heat flux there is this over sqrt(t)."""
        return (self.start_k - self.face_k) / self._j(math.inf)

    def temperature_k(self, eta: float) -> float:
        return self.face_k + self.flux * self._j(eta)

    def niyama(self, eta: float) -> float:
        """G / sqrt(R), the same at every depth."""
        slope = self.flux * math.exp(-self._exponent(eta)) / self.conductivity_w_per_m_k
        return math.sqrt(2.0 * slope / eta)

    @property
    def solidus_k(self) -> float:
        return self.temperature_k(self.solidus_eta)

    @property
    def liquidus_k(self) -> float:
        return self.temperature_k(self.liquidus_eta)

    def alloy(self) -> ResolvedMaterial:
        latent = self.freezing_j_per_m3_k - self.capacity_j_per_m3_k
        latent *= (self.liquidus_k - self.solidus_k) / DENSITY_KG_PER_M3
        solid = {LOW_K: 1.0, self.solidus_k: 1.0, self.liquidus_k: 0.0, HIGH_K: 0.0}
        return material(
            ALLOY,
            entry("density_solid_kg_per_m3", "kg/m3", DENSITY_KG_PER_M3, at_temperature_k=300.0),
            entry("latent_heat_j_per_kg", "J/kg", latent),
            entry("solid_fraction", "1", solid, basis="mass"),
            *constant(self.capacity_j_per_m3_k, self.conductivity_w_per_m_k),
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        )


def entry(prop: str, unit: str, given: float | dict[float, float], **extra: Any) -> dict[str, Any]:
    common = {
        "property": prop,
        "unit": unit,
        "description": "Fictitious.",
        "confidence": "low",
        "origin": "literature",
        "source": {"bibtex_key": "Fixture2000", "page": "1"},
        **extra,
    }
    if isinstance(given, dict):
        return {**common, "temperature_k": list(given), "values": list(given.values())}
    return {**common, "value": given, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}


def constant(capacity_j_per_m3_k: float, conductivity_w_per_m_k: float) -> list[dict[str, Any]]:
    c_p = capacity_j_per_m3_k / DENSITY_KG_PER_M3
    k = conductivity_w_per_m_k
    return [
        entry("specific_heat_j_per_kg_k", "J/(kg*K)", {LOW_K: c_p, HIGH_K: c_p}),
        entry("thermal_conductivity_w_per_m_k", "W/(m*K)", {LOW_K: k, HIGH_K: k}),
    ]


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


def row(sand: int, metal: int) -> MaterialDomain:
    """Cells of sand and then of metal along x."""
    table = MaterialTable(
        (
            MaterialEntry(1, ALLOY, MaterialCategory.CASTING),
            MaterialEntry(2, SAND, MaterialCategory.SAND),
        )
    )
    ids = np.array([2] * sand + [1] * metal, dtype=np.uint8)[:, None, None]
    return MaterialDomain(ids, (0.0, 0.0, 0.0), (SPACING_M,) * 3, table)


def end_time_s(case: Freezing, front: int) -> float:
    """When the solidus is ``front`` cells deep."""
    return (front * SPACING_M / case.solidus_eta) ** 2


def cells_reached(diffusivity_m2_per_s: float, time_s: float) -> int:
    """Cells beyond which a half space of one material has changed by less than 1e-9 of the jump."""
    return math.ceil(4.4 * math.sqrt(4.0 * diffusivity_m2_per_s * time_s) / SPACING_M)


def freeze_at_a_cold_face(
    case: Freezing, front: int, observers: tuple[Niyama, ...] = ()
) -> SolidificationResult:
    sides: dict[Side, OuterCondition] = {side: Adiabatic() for side in Side}
    sides[Side.X_MIN] = PrescribedTemperature(case.face_k)
    time_s = end_time_s(case, front)
    diffusivity = case.conductivity_w_per_m_k / case.capacity_j_per_m3_k
    return simulate_solidification(
        row(0, cells_reached(diffusivity, time_s)),
        {ALLOY: case.alloy()},
        initial=InstantFill(case.start_k, 300.0),
        settings=RunSettings(end_time_s=time_s),
        outer=OuterConditions(sides),
        observers=observers,
        update_step=NativeUpdateStep,
    )


def errors(times_s: Array, eta: float, low: int, high: int) -> Array:
    """Relative errors of the times at which cells ``low`` to ``high`` deep pass ``eta``."""
    depth_m = (np.arange(times_s.size) + 0.5) * SPACING_M
    exact_s = (depth_m / eta) ** 2
    return np.asarray(times_s / exact_s - 1.0, dtype=np.float64)[low:high]


def rms(values: Array) -> float:
    return float(np.sqrt(np.mean(values**2)))


WIDE = Freezing(300.0, 1050.0, 0.022, 0.032, 4e5)
"""A freezing range of about 100 K: at 20 cells depth the freezing zone is 9 cells wide."""


def test_the_reference_keeps_the_heat() -> None:
    # The heat that left through the face, 2 F_0 sqrt(t), is what the metal lost. Summed here over
    # the enthalpy at the temperatures of the profile, without the equation it was made from.
    case = WIDE
    edges = np.linspace(0.0, 0.25, 20001)
    middle = 0.5 * (edges[1:] + edges[:-1])
    at_k = np.array([case.temperature_k(float(eta)) for eta in middle])
    points_k = [case.face_k, case.solidus_k, case.liquidus_k, case.start_k]
    slopes = [case.capacity_j_per_m3_k, case.freezing_j_per_m3_k, case.capacity_j_per_m3_k]
    enthalpy = np.cumsum(
        [0.0, *(s * (b - a) for s, (a, b) in zip(slopes, pairwise(points_k), strict=True))]
    )
    lost = enthalpy[-1] - np.interp(at_k, points_k, enthalpy)
    assert np.sum(lost * np.diff(edges)) == pytest.approx(2.0 * case.flux, rel=1e-6)
    assert at_k[-1] == pytest.approx(case.start_k, abs=1e-6)


def test_local_times_converge_to_the_exact_ones() -> None:
    result = freeze_at_a_cold_face(WIDE, 40)
    for times_s, eta, measured in (
        (result.solidification_time_s[:, 0, 0], WIDE.solidus_eta, 0.0033),
        (result.liquidus_time_s[:, 0, 0], WIDE.liquidus_eta, 0.0051),
    ):
        coarse, fine = errors(times_s, eta, 10, 20), errors(times_s, eta, 20, 40)
        assert rms(fine) < 1.5 * measured
        # Twice the depth is the same as half the cell width. Measured: 1.56 and 1.57; the corners
        # of the enthalpy curve make it less than 2.
        assert 1.4 < math.log2(rms(coarse) / rms(fine)) < 1.8


def test_metal_against_sand_with_perfect_contact() -> None:
    sand_k, sand_capacity, mold_k = 8.0, 1e5, 300.0
    # J does not depend on the temperatures, so any two do for it: equation (7).
    shape = Freezing(0.0, 1.0, 0.008, 0.015, 9e5)
    metal_j = 1.0 / shape.flux
    sand_j = math.sqrt(math.pi / (sand_k * sand_capacity))
    pour_k = 1000.0
    contact_k = (pour_k * sand_j + mold_k * metal_j) / (sand_j + metal_j)
    case = Freezing(contact_k, pour_k, 0.008, 0.015, 9e5)
    assert contact_k < case.solidus_k < case.liquidus_k < pour_k
    time_s = end_time_s(case, 20)
    diffusivity = sand_k / sand_capacity
    sand = cells_reached(diffusivity, time_s)
    contact = material(
        "fictitious_contact",
        entry("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", 1e12),
        kind="interface",
        alloy_id=ALLOY,
        mold_id=SAND,
    )
    mold = material(
        SAND,
        entry("density_solid_kg_per_m3", "kg/m3", DENSITY_KG_PER_M3, at_temperature_k=300.0),
        *constant(sand_capacity, sand_k),
        kind="mold",
    )
    result = simulate_solidification(
        row(sand, cells_reached(3e-4, time_s)),
        {ALLOY: case.alloy(), SAND: mold, "fictitious_contact": contact},
        initial=InstantFill(pour_k, mold_k),
        settings=RunSettings(
            end_time_s=time_s,
            # While the front crosses the last cell, the contact temperature swings once.
            output_times_s=[end_time_s(case, 1) * (19.0 + part / 10.0) ** 2 for part in range(10)],
        ),
        outer=OuterConditions(dict.fromkeys(Side, Adiabatic())),
        update_step=NativeUpdateStep,
    )
    assert len(result.outputs) == 11
    at_k = np.zeros(0)
    for output in result.outputs:
        at_k = output.temperature_k[:, 0, 0]
        # The same heat flows through the two half cells at the contact.
        metal_k = case.conductivity_w_per_m_k
        seen_k = (sand_k * at_k[sand - 1] + metal_k * at_k[sand]) / (sand_k + metal_k)
        assert seen_k == pytest.approx(contact_k, abs=0.011)  # measured: 0.0074
    depth_m = (np.arange(sand)[::-1] + 0.5) * SPACING_M
    scale_m = math.sqrt(4.0 * diffusivity * time_s)
    exact_k = [mold_k + (contact_k - mold_k) * math.erfc(d / scale_m) for d in depth_m]
    assert np.max(np.abs(at_k[:sand] - exact_k)) < 0.04  # measured: 0.026
    times_s = result.solidification_time_s[sand:, 0, 0]
    assert np.max(np.abs(errors(times_s, case.solidus_eta, 10, 20))) < 0.015  # measured: 0.010


def test_the_niyama_value_is_the_same_at_every_depth() -> None:
    # In the middle of the freezing zone, which is 9 to 18 cells wide there.
    eta = 0.026
    niyama = Niyama(EvaluationTemperature(WIDE.temperature_k(eta), source="Fixture2000"))
    freeze_at_a_cold_face(WIDE, 40, (niyama,))
    values = niyama.result.niyama_sqrt_k_sqrt_s_per_m[20:40, 0, 0]
    np.testing.assert_allclose(values, WIDE.niyama(eta), rtol=0.014)  # measured: 0.0088
