"""Tests of the solidification solver against hand calculations and conservation laws.

Every test runs twice: with the NumPy step, and with the native step, whose result of every single
step is compared with that of the NumPy step (:class:`NativeCheckedByNumpy`).

Every material and value here is fictitious, chosen so that the results can be worked out by
hand. None of it is real material data and none of it may be copied into data/materials.

Unless a test says otherwise every material has rho = 1000 kg/m3 and c_p = 100 J/(kg*K), so
C = 1e5 J/(m3*K), and k = 10 W/(m*K), so the diffusivity k/C is 1e-4 m2/s. The alloy has
L = 50 000 J/kg, so rho*L = 5e7 J/m3, and freezes at 800 K.
"""

import copy
import csv
import importlib.metadata
import json
import math
import pickle
import re
from collections.abc import Iterable, Sequence
from dataclasses import replace
from itertools import pairwise, product
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry import t0
from mrfoundry.mesh import (
    DomainBody,
    GeneratedMaterialDomain,
    MaterialCategory,
    MaterialDomain,
    MaterialEntry,
    MaterialTable,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.mesh.contact_area import ContactAreaFactors
from mrfoundry.solid import (
    DEFAULT_SAFETY_FACTOR,
    MIN_HEATED_LAYER_VOXELS,
    MIN_HEATED_METAL_LAYER_VOXELS,
    Adiabatic,
    ConductionProblem,
    Convection,
    InstantFill,
    NativeUpdateStep,
    NumpyUpdateStep,
    OuterCondition,
    OuterConditions,
    PrescribedTemperature,
    RunSettings,
    Side,
    SolidificationResult,
    SymmetryPlane,
    ThermalState,
    Thermocouple,
    build_enthalpy_table,
    simulate_solidification,
)
from mrfoundry.solid.conduction import ConductivityTable, step_limit
from mrfoundry.solid.grid_check import (
    LARGEST_MEASURED_ERRORS,
    MAX_CONDUCTIVITY_OVER_LEAST,
    heated_layer_warnings,
)
from mrfoundry.solid.run_setup import COLDEST_TEMPERATURE_QUANTITY, set_up_run
from mrfoundry.solid.solver import (
    CONTACT_AREA_ASSUMPTIONS,
    _heat_per_cooling_area_j_per_m2,
    _SideHeat,
)

type Points = dict[float, float]
type Array = NDArray[np.float64]

CAPACITY = 1e5  # J/(m3*K), of the default materials
CONDUCTIVITY = 10.0  # W/(m*K)
DIFFUSIVITY = CONDUCTIVITY / CAPACITY  # m2/s
LATENT = 5e7  # J/m3
MELTING_K = 800.0
POUR_K = 1000.0
MOLD_K = 300.0

METAL, RISER, SAND, CHILL, SLEEVE = 1, 2, 3, 4, 5
TABLE = MaterialTable(
    (
        MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(RISER, "fictitious_alloy", MaterialCategory.RISER),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
        MaterialEntry(CHILL, "fictitious_chill", MaterialCategory.CHILL),
        MaterialEntry(SLEEVE, "fictitious_sleeve", MaterialCategory.SLEEVE),
    )
)

UNITS = {
    "density_solid_kg_per_m3": "kg/m3",
    "density_kg_per_m3": "kg/m3",
    "latent_heat_j_per_kg": "J/kg",
    "melting_temperature_k": "K",
    "liquidus_temperature_k": "K",
    "solidus_temperature_k": "K",
    "specific_heat_j_per_kg_k": "J/(kg*K)",
    "enthalpy_j_per_kg": "J/kg",
    "solid_fraction": "1",
    "thermal_conductivity_w_per_m_k": "W/(m*K)",
    "heat_transfer_coefficient_w_per_m2_k": "W/(m2*K)",
    "moisture_mass_fraction": "1",
}


def flat(value: float) -> Points:
    return {200.0: value, 1300.0: value}


def entry(prop: str, value: float | Points, **extra: Any) -> dict[str, Any]:
    unit = UNITS[prop]
    common = {
        "property": prop,
        "unit": unit,
        "description": "Fictitious.",
        "confidence": "medium",
        "origin": "literature",
        "source": {"bibtex_key": "Fixture2000", "page": "1"},
        **extra,
    }
    if prop == "heat_transfer_coefficient_w_per_m2_k":
        common["confidence"] = "low"  # the format caps it
    if isinstance(value, dict):
        return {**common, "temperature_k": list(value), "values": list(value.values())}
    return {**common, "value": value, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}


def material(name: str, entries: Iterable[dict[str, Any]], **fields: Any) -> ResolvedMaterial:
    given = list(entries)
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material for tests, not a real one.",
            "properties": [e for e in given if "value" in e],
            "tables": [e for e in given if "values" in e],
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def density(value: float = 1000.0) -> dict[str, Any]:
    return entry("density_solid_kg_per_m3", value, at_temperature_k=300.0)


def alloy(
    *extra: dict[str, Any],
    k: float | Points = CONDUCTIVITY,
    c_p: float | Points = 100.0,
    latent: float = LATENT / 1000.0,
    freezing: float | Points = MELTING_K,
    family: str = "cast_steel",
) -> ResolvedMaterial:
    if isinstance(freezing, dict):
        # The points of the freezing range; solid below it and liquid above it.
        where = entry("solid_fraction", {200.0: 1.0, **freezing, 1300.0: 0.0}, basis="mass")
    else:
        where = entry("melting_temperature_k", freezing)
    return material(
        "fictitious_alloy",
        [
            density(),
            entry("latent_heat_j_per_kg", latent),
            where,
            entry("specific_heat_j_per_kg_k", c_p if isinstance(c_p, dict) else flat(c_p)),
            entry("thermal_conductivity_w_per_m_k", k if isinstance(k, dict) else flat(k)),
            *extra,
        ],
        kind="alloy",
        family=family,
        thermal_model="cp_latent",
    )


def mold(
    name: str = "fictitious_sand",
    *extra: dict[str, Any],
    k: float | Points = CONDUCTIVITY,
    c_p: float | Points = 100.0,
) -> ResolvedMaterial:
    return material(
        name,
        [
            density(),
            entry("specific_heat_j_per_kg_k", c_p if isinstance(c_p, dict) else flat(c_p)),
            entry("thermal_conductivity_w_per_m_k", k if isinstance(k, dict) else flat(k)),
            *extra,
        ],
        kind="mold",
    )


def interface(
    h: float | Points, mold_id: str = "fictitious_sand", name: str = "fictitious_contact"
) -> ResolvedMaterial:
    return material(
        name,
        [entry("heat_transfer_coefficient_w_per_m2_k", h)],
        kind="interface",
        alloy_id="fictitious_alloy",
        mold_id=mold_id,
    )


def by_id(*materials: ResolvedMaterial) -> dict[str, ResolvedMaterial]:
    return {m.id: m for m in materials}


def grid(ids: Any, spacing_m: tuple[float, float, float] = (0.01, 0.01, 0.01)) -> MaterialDomain:
    return MaterialDomain(np.asarray(ids, dtype=np.uint8), (0.0, 0.0, 0.0), spacing_m, TABLE)


def bar(ids: Sequence[int], dx: float = 0.01) -> MaterialDomain:
    """A row of cells along x."""
    return grid(np.array(ids)[:, None, None], (dx, 0.01, 0.01))


def box(core: tuple[int, int, int], sand: int) -> MaterialDomain:
    """A block of metal with ``sand`` cells of sand on every side."""
    ids = np.full([n + 2 * sand for n in core], SAND)
    ids[tuple(slice(sand, sand + n) for n in core)] = METAL
    return grid(ids)


def held(**sides: float) -> OuterConditions:
    """Sides held at a temperature; every other side adiabatic, for the metal as well."""
    given: dict[Side, OuterCondition] = {side: Adiabatic() for side in Side}
    given.update({Side(name): PrescribedTemperature(value) for name, value in sides.items()})
    return OuterConditions(given)


FILL = InstantFill(pour_temperature_k=POUR_K, mold_temperature_k=MOLD_K)


class NativeCheckedByNumpy:
    """The native step; each of its steps is compared with a NumPy step from the same state."""

    name = NativeUpdateStep.name

    def __init__(self, problem: ConductionProblem) -> None:
        self.problem = problem
        self.native = NativeUpdateStep(problem, threads=2)
        self.numpy = NumpyUpdateStep(problem)

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        p = self.problem
        heat_j = self.native.advance(old, new, time_step_s)
        reference = ThermalState.empty(p.shape)
        reference_heat_j = self.numpy.advance(old, reference, time_step_s)
        inside = p.material_ids != 0
        for ours, theirs in (
            (new.enthalpy_j_per_m3, reference.enthalpy_j_per_m3),
            (new.temperature_k, reference.temperature_k),
        ):
            np.testing.assert_array_equal(ours[inside], theirs[inside])
        # The tolerance of the heat is derived in mrfoundry.solid.native_step.
        outer = p.outer_conductances_w_per_k(p.conductivity_w_per_m_k(old.temperature_k))
        absolute_w = sum(
            float(np.sum(k * np.abs(faces.temperature_k - old.temperature_k.flat[faces.cells])))
            for faces, k in zip(p.outer_faces, outer, strict=True)
        )
        faces = max((faces.cells.size for faces in p.outer_faces), default=0)
        tolerance_j = (faces + 4) * np.finfo(np.float64).eps * time_step_s * absolute_w
        assert abs(heat_j - reference_heat_j) <= tolerance_j
        return heat_j


@pytest.fixture(autouse=True, params=[NumpyUpdateStep, NativeCheckedByNumpy])
def default_update_step(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The step of every run that does not name one."""
    defaults = simulate_solidification.__kwdefaults__
    assert defaults is not None
    monkeypatch.setitem(defaults, "update_step", request.param)


# --- the step and its limit ---------------------------------------------------------------


def limit_s(domain: MaterialDomain, *materials: ResolvedMaterial, **options: Any) -> float:
    result = simulate_solidification(
        domain,
        by_id(*materials),
        initial=options.pop("initial", FILL),
        settings=RunSettings(end_time_s=1e-9),
        **options,
    )
    return result.time_step.limit_s


def test_the_limit_of_an_inner_cell_is_the_classic_one() -> None:
    # dx^2 / (6 alpha) = 1e-4 / 6e-4 s.
    limit = limit_s(grid(np.full((3, 3, 3), METAL)), alloy(), outer=held())
    assert limit == pytest.approx(1.0 / 6.0, rel=1e-12)


def test_a_face_at_a_prescribed_temperature_counts_twice() -> None:
    # The middle cell of a side has five inner faces of k*dx and one half cell of 2*k*dx.
    limit = limit_s(grid(np.full((3, 3, 3), METAL)), alloy(), outer=held(x_min=MOLD_K))
    assert limit == pytest.approx(1.0 / 7.0, rel=1e-12)


def test_the_limit_with_convection_and_a_contact() -> None:
    # Two cells of 0.01 m: half a cell is 0.005/10 = 5e-4 m2*K/W. Contact h = 1000: 1e-3, so
    # the inner face has 1/(2e-3) = 500 W/(m2*K). Convection h = 500: 2e-3 + 5e-4 -> 400.
    # Per area the cell holds C*dx = 1000 J/(m2*K), so the limit is 1000/900 s.
    limit = limit_s(
        bar([METAL, SAND]),
        alloy(),
        mold(),
        interface(1000.0),
        outer=OuterConditions(
            {side: Adiabatic() for side in Side}
            | {Side.X_MIN: Convection(500.0, 400.0, "fictitious")}
        ),
    )
    assert limit == pytest.approx(1000.0 / 900.0, rel=1e-12)


def test_the_limit_takes_the_worst_values_in_the_temperature_range() -> None:
    # Within 300 to 1000 K the largest k is 40 (at 500 K) and the smallest c_p is 50 (at 600 K).
    # The values beyond the range, k = 900 and c_p = 1, must not count.
    metal = alloy(
        k={200.0: 900.0, 300.0: 10.0, 500.0: 40.0, 700.0: 10.0, 1000.0: 10.0, 1300.0: 900.0},
        c_p={200.0: 1.0, 300.0: 100.0, 600.0: 50.0, 700.0: 100.0, 1000.0: 100.0, 1300.0: 1.0},
    )
    limit = limit_s(grid(np.full((3, 3, 3), METAL)), metal, outer=held(z_max=MOLD_K))
    assert limit == pytest.approx(5e4 * 1e-4 / (7.0 * 40.0), rel=1e-12)


def test_the_most_diffusive_material_sets_the_limit() -> None:
    result = simulate_solidification(
        grid(np.concatenate([np.full((3, 3, 3), i) for i in (METAL, SAND, CHILL)])),
        by_id(
            alloy(),
            mold(),
            mold("fictitious_chill", k=100.0),
            interface(1e3),
        ),
        initial=FILL,
        settings=RunSettings(end_time_s=1.0),
        outer=held(),
    )
    assert result.time_step.limiting_material == "fictitious_chill"
    assert result.time_step.limit_s == pytest.approx(1.0 / 60.0, rel=1e-12)
    assert result.time_step.safety_factor == DEFAULT_SAFETY_FACTOR
    assert result.time_step.time_step_s == pytest.approx(0.5 / 60.0, rel=1e-12)
    assert result.time_step.step_count == 120


def test_one_step_by_hand() -> None:
    # Metal 1000 K, sand 300 K, contact h = 1000: 700 K over 2e-3 m2*K/W is 3.5e5 W/m2.
    # In 0.1 s that is 3.5e4 J/m2 over 1000 J/(m2*K): 35 K down and 35 K up.
    result = simulate_solidification(
        bar([METAL, SAND, SAND]),
        by_id(alloy(), mold(), interface(1000.0)),
        initial=FILL,
        settings=RunSettings(end_time_s=0.1, time_step_s=0.1),
        outer=held(),
    )
    assert result.outputs[-1].temperature_k[:, 0, 0] == pytest.approx([965.0, 335.0, 300.0])


class CellByCell:
    """The update of one cell after the other, written out from the heat balance.

    It shares only the inputs with the vectorized step, not the conductances or the lookups of
    the conductivity, so it checks them. It is also an example of another implementation.
    """

    name = "test loop"

    def __init__(self, problem: ConductionProblem) -> None:
        self.problem = problem

    def _k(self, cell: tuple[int, ...], t: float) -> float:
        table = self.problem.conductivity_tables[int(self.problem.material_ids[cell])]
        points = list(zip(table.temperature_k, table.conductivity_w_per_m_k, strict=True))
        for (left, k_left), (right, k_right) in pairwise(points):
            if left <= t <= right:
                return float(k_left + (k_right - k_left) * (t - left) / (right - left))
        raise AssertionError(t)

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        p = self.problem
        ids, temperature = p.material_ids, old.temperature_k
        entered = 0.0
        for cell in product(*(range(n) for n in p.shape)):
            if ids[cell] == 0:
                continue
            t = float(temperature[cell])
            power = 0.0
            for axis, direction in product(range(3), (-1, 1)):
                other = list(cell)
                other[axis] += direction
                if not 0 <= other[axis] < p.shape[axis] or ids[tuple(other)] == 0:
                    continue
                there = (other[0], other[1], other[2])
                t_other = float(temperature[there])
                width = p.spacing_m[axis]
                area = math.prod(p.spacing_m) / width
                resistance = (
                    width / 2.0 / self._k(cell, t)
                    + float(p.contact_resistance_m2_k_per_w[ids[cell], ids[there]])
                    + width / 2.0 / self._k(there, t_other)
                )
                power += area * (t_other - t) / resistance
            for faces in p.outer_faces:
                if np.ravel_multi_index(cell, p.shape) in faces.cells:
                    width = p.spacing_m[faces.axis]
                    area = math.prod(p.spacing_m) / width
                    resistance = width / 2.0 / self._k(cell, t) + faces.resistance_m2_k_per_w
                    power += area * (faces.temperature_k - t) / resistance
                    entered += time_step_s * area * (faces.temperature_k - t) / resistance
            enthalpy = old.enthalpy_j_per_m3[cell] + time_step_s * power / math.prod(p.spacing_m)
            new.enthalpy_j_per_m3[cell] = enthalpy
            new.temperature_k[cell] = p.enthalpy_tables[int(ids[cell])].temperature_k(enthalpy)
        return entered


def mixed_case(update_step: Any) -> SolidificationResult:
    """All kinds of cells and faces, varying properties and three cell widths."""
    ids = np.full((5, 4, 4), SAND)
    ids[1:3, 1:3, 1:] = METAL
    ids[2, 1:3, 2:] = RISER
    ids[3, 1:3, 1:3] = CHILL
    ids[0, 0, :] = 0
    return simulate_solidification(
        grid(ids, (0.01, 0.012, 0.008)),
        by_id(
            alloy(k={200.0: 30.0, 700.0: 8.0, 1300.0: 20.0}, freezing={750.0: 1.0, 850.0: 0.0}),
            mold(k={200.0: 1.0, 1300.0: 3.0}, c_p={200.0: 80.0, 600.0: 130.0, 1300.0: 90.0}),
            mold("fictitious_chill", k=60.0),
            interface(800.0),
            interface(5000.0, "fictitious_chill", "fictitious_chill_contact"),
        ),
        initial=FILL,
        settings=RunSettings(end_time_s=4.0, output_times_s=(0.0, 0.77, 2.0)),
        outer=OuterConditions(
            {Side.OUTSIDE: PrescribedTemperature(350.0), Side.Y_MIN: Convection(50.0, 290.0, "x")},
            open_metal=Convection(200.0, 280.0, "fictitious"),
        ),
        thermocouples=(Thermocouple("metal", (0.02, 0.024, 0.02)),),
        update_step=update_step,
    )


def test_a_run_with_the_native_step_gives_the_same_result() -> None:
    reference, native = mixed_case(NumpyUpdateStep), mixed_case(NativeCheckedByNumpy)
    for ours, theirs in zip(native.outputs, reference.outputs, strict=True):
        np.testing.assert_array_equal(ours.temperature_k, theirs.temperature_k)
        assert ours.outer_heat_j == pytest.approx(theirs.outer_heat_j, rel=1e-12)
    np.testing.assert_array_equal(native.solidification_time_s, reference.solidification_time_s)
    assert native.provenance["solver"]["update_step"] == NativeUpdateStep.name


def test_another_implementation_of_the_step_gives_the_same_result() -> None:
    reference, other = mixed_case(NumpyUpdateStep), mixed_case(CellByCell)
    assert np.nanmin(reference.outputs[-1].temperature_k) < 330.0
    assert np.count_nonzero(np.isfinite(reference.liquidus_time_s)) > 0
    for ours, theirs in zip(reference.outputs, other.outputs, strict=True):
        assert ours.time_s == theirs.time_s
        np.testing.assert_allclose(ours.temperature_k, theirs.temperature_k, rtol=1e-11)
        assert ours.outer_heat_j == pytest.approx(theirs.outer_heat_j, rel=1e-10)
        assert ours.stored_heat_change_j == pytest.approx(theirs.stored_heat_change_j, rel=1e-10)
    np.testing.assert_allclose(reference.liquidus_time_s, other.liquidus_time_s, rtol=1e-9)
    assert reference.provenance["solver"]["update_step"] != "test loop"
    assert other.provenance["solver"]["update_step"] == "test loop"


@pytest.mark.parametrize("garbage", [1e9, math.nan])
def test_what_a_step_leaves_outside_the_domain_does_not_count(garbage: float) -> None:
    class LeavesGarbage(NumpyUpdateStep):
        def __init__(self, problem: ConductionProblem) -> None:
            super().__init__(problem)
            self.outside = problem.material_ids == 0

        def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
            entered_j = super().advance(old, new, time_step_s)
            new.enthalpy_j_per_m3[self.outside] = garbage
            new.temperature_k[self.outside] = garbage
            return entered_j

    reference, other = mixed_case(NumpyUpdateStep), mixed_case(LeavesGarbage)
    assert np.any(reference.domain.material_ids == 0)
    for ours, theirs in zip(reference.outputs, other.outputs, strict=True):
        np.testing.assert_array_equal(ours.temperature_k, theirs.temperature_k)
        assert theirs.stored_heat_change_j == ours.stored_heat_change_j
        assert theirs.stored_heat_change_j == pytest.approx(theirs.outer_heat_j, rel=1e-11)


# --- liquidus and solidus against the solid fraction table (issue #2495) ----------------------


@pytest.mark.parametrize(
    ("liquidus_k", "solidus_k", "warned"),
    [
        (None, None, set()),
        (850.0, 750.0, set()),
        (950.0, 900.0, {"liquidus", "solidus"}),
        (700.0, 500.0, {"liquidus", "solidus"}),
        (851.0, 750.0, {"liquidus"}),
        (850.0, 749.0, {"solidus"}),
        (850.001, 750.0, {"liquidus"}),
        (850.0 + 1e-10, 750.0, set()),
    ],
)
def test_a_freezing_range_that_contradicts_the_table_warns(
    liquidus_k: float | None, solidus_k: float | None, warned: set[str]
) -> None:
    given = {"liquidus": liquidus_k, "solidus": solidus_k}
    metal = alloy(
        *(entry(f"{name}_temperature_k", at) for name, at in given.items() if at is not None),
        freezing={750.0: 1.0, 850.0: 0.0},
    )
    result = simulate_solidification(
        box((1, 1, 1), 1),
        by_id(metal, mold(), interface(1000.0)),
        initial=FILL,
        settings=RunSettings(end_time_s=0.1),
    )
    found = {w.quantity: w for w in result.warnings if w.quantity.endswith("us_temperature_k")}
    assert set(found) == {f"{metal.id}.{name}_temperature_k" for name in warned}
    for name in warned:
        warning = found[f"{metal.id}.{name}_temperature_k"]
        assert warning.value == given[name]
        assert f"{given[name]:g} K" in warning.message
        assert {"liquidus": "begins at 850 K", "solidus": "ends at 750 K"}[name] in warning.message


# --- metal that nothing can freeze (issue #2842) ----------------------------------------------


@pytest.mark.parametrize(
    ("mold_k", "outer", "cannot"),
    [
        (749.0, None, None),
        (750.0, None, "become fully solid"),
        (849.0, None, "become fully solid"),
        (850.0, None, "freeze"),
        (900.0, None, "freeze"),
        (1200.0, None, "freeze"),
        # One side that takes heat away is enough, at a temperature below the solidus.
        (900.0, held(x_min=300.0), None),
        (900.0, held(x_min=749.0), None),
        (900.0, held(x_min=800.0), "become fully solid"),
        (900.0, held(x_min=870.0), "freeze"),
        # A warmer side does not make a cold mold warmer.
        (300.0, held(x_min=900.0), None),
        (900.0, OuterConditions({Side.Z_MAX: Convection(5.0, 300.0, "Fixture2000")}), None),
        (900.0, OuterConditions({Side.Z_MAX: Convection(5.0, 860.0, "Fixture2000")}), "freeze"),
        # No face of this grid is toward a hole, so the condition does nothing.
        (900.0, held(outside=300.0), "freeze"),
        # It holds for metal only, of which there is none on a side.
        (900.0, OuterConditions(open_metal=PrescribedTemperature(300.0)), "freeze"),
    ],
)
def test_a_run_in_which_the_metal_cannot_become_solid_warns(
    mold_k: float, outer: OuterConditions | None, cannot: str | None
) -> None:
    result = simulate_solidification(
        box((1, 1, 1), 1),
        by_id(alloy(freezing={750.0: 1.0, 850.0: 0.0}), mold(), interface(1000.0)),
        initial=InstantFill(pour_temperature_k=POUR_K, mold_temperature_k=mold_k),
        settings=RunSettings(end_time_s=0.1),
        outer=outer,
    )
    found = [w for w in result.warnings if w.quantity == COLDEST_TEMPERATURE_QUANTITY]
    if cannot is None:
        assert found == []
        return
    [warning] = found
    # Smaller voxels would not make the metal solid.
    assert "heated_mold_layer_voxels" not in quantities(result)
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.message.startswith(f"the metal cannot {cannot}, ")
    assert f"the mold starts at {mold_k:g} K" in warning.message
    assert f"colder than {warning.value:g} K" in warning.message
    assert "850 K" in warning.message
    assert ("750 K" in warning.message) == (cannot != "freeze")


@pytest.mark.parametrize("mold_k", [MELTING_K, MELTING_K * (1.0 - 1e-12)])
def test_a_mold_at_the_melting_temperature_cannot_freeze_the_metal(mold_k: float) -> None:
    result = simulate_solidification(
        box((1, 1, 1), 1),
        by_id(alloy(), mold(), interface(1000.0)),
        initial=InstantFill(pour_temperature_k=POUR_K, mold_temperature_k=mold_k),
        settings=RunSettings(end_time_s=0.1),
    )
    [warning] = [w for w in result.warnings if w.quantity == COLDEST_TEMPERATURE_QUANTITY]
    assert warning.message.startswith("the metal cannot freeze, ")


def test_a_warm_mold_with_one_cold_side_freezes_the_metal_without_the_warning() -> None:
    result = simulate_solidification(
        box((1, 1, 1), 1),
        by_id(alloy(), mold(), interface(1000.0)),
        initial=InstantFill(pour_temperature_k=POUR_K, mold_temperature_k=MELTING_K + 50.0),
        settings=RunSettings(end_time_s=1000.0, stop_when_solid=True),
        outer=held(x_min=300.0),
    )
    assert np.isfinite(result.solidification_time_s[1, 1, 1])
    assert COLDEST_TEMPERATURE_QUANTITY not in {w.quantity for w in result.warnings}


def test_metal_without_a_mold_does_not_name_a_mold_temperature() -> None:
    result = simulate_solidification(
        bar([METAL, METAL]),
        by_id(alloy()),
        initial=FILL,
        settings=RunSettings(end_time_s=0.1),
        outer=held(),
    )
    [warning] = [w for w in result.warnings if w.quantity == COLDEST_TEMPERATURE_QUANTITY]
    assert "mold" not in warning.message
    assert warning.value == POUR_K


# --- conservation, bounds, symmetry -------------------------------------------------------


def test_the_heat_balance_closes_at_every_output() -> None:
    result = mixed_case(NumpyUpdateStep)
    assert [state.time_s for state in result.outputs] == [0.0, 0.77, 2.0, 4.0]
    for state in result.outputs[1:]:
        assert state.outer_heat_j < 0.0
        assert state.stored_heat_change_j == pytest.approx(state.outer_heat_j, rel=1e-11)


def test_a_closed_box_keeps_its_heat() -> None:
    # Constant c_p in both materials: metal and sand end at one temperature. The metal gives
    # up C*(1000 - T) + rho*L per volume, the sand takes C*(T - 300); with 1 metal cell and
    # 7 of sand: 1000 + 500 + 7*300 = 8*T, T = 450 K.
    ids = np.full((2, 2, 2), SAND)
    ids[0, 0, 0] = METAL
    result = simulate_solidification(
        grid(ids),
        by_id(alloy(), mold(), interface(1000.0)),
        initial=FILL,
        settings=RunSettings(end_time_s=200.0),
        outer=held(),
    )
    np.testing.assert_allclose(result.outputs[-1].temperature_k, 450.0, rtol=1e-9)
    assert result.outputs[-1].outer_heat_j == 0.0
    # Rounding only: the metal alone gave up 1.05e8 J/m3 in 1e-6 m3, that is 105 J.
    assert abs(result.outputs[-1].stored_heat_change_j) < 1e-9


@pytest.mark.parametrize("seed", range(12))
@pytest.mark.parametrize("freezing", [MELTING_K, {780.0: 1.0, 790.0: 0.4, 820.0: 0.0}])
def test_no_temperature_leaves_the_range_at_the_step_limit(
    seed: int, freezing: float | Points
) -> None:
    rng = np.random.default_rng(seed)
    ids = rng.choice([0, METAL, RISER, SAND, SAND, CHILL], size=(5, 5, 5))
    ids[0, 0, 0] = METAL
    points = [200.0, 500.0, 800.0, 1300.0]

    def curve(low: float, high: float) -> Points:
        return dict(zip(points, rng.uniform(low, high, 4).tolist(), strict=True))

    low_k, high_k = 280.0, 1010.0
    result = simulate_solidification(
        grid(ids, (0.01, 0.007, 0.013)),
        by_id(
            alloy(k=curve(5.0, 50.0), c_p=curve(50.0, 200.0), freezing=freezing),
            mold(k=curve(0.5, 5.0), c_p=curve(50.0, 200.0)),
            mold("fictitious_chill", k=curve(20.0, 200.0), c_p=curve(50.0, 200.0)),
            interface(2000.0),
            interface(1e5, "fictitious_chill", "fictitious_chill_contact"),
        ),
        initial=FILL,
        settings=RunSettings(
            end_time_s=2.0, output_times_s=np.linspace(0.0, 2.0, 41).tolist(), safety_factor=1.0
        ),
        outer=OuterConditions(
            {Side.X_MIN: PrescribedTemperature(high_k), Side.Z_MAX: Convection(300.0, low_k, "x")},
            open_metal=Convection(1e4, low_k, "fictitious"),
        ),
    )
    lowest = min(np.nanmin(state.temperature_k) for state in result.outputs)
    highest = max(np.nanmax(state.temperature_k) for state in result.outputs)
    rounding_k = 1e-9
    assert low_k - rounding_k <= lowest < MOLD_K + 1.0
    assert POUR_K - 1.0 <= highest <= high_k + rounding_k


def test_a_step_above_the_limit_leaves_the_range() -> None:
    # The limit is sharp: one hot cell among cold ones, all of one material. With 1.1 times
    # the limit it gives away 1.1 times its excess heat and ends 70 K below its neighbors.
    ids = np.full((3, 3, 3), SAND)
    problem = ConductionProblem(
        material_ids=ids.astype(np.uint8),
        spacing_m=(0.01, 0.01, 0.01),
        **conduction_tables(),
        contact_resistance_m2_k_per_w=np.array([[np.inf] * 4] + [[np.inf, 0, 0, 0]] * 3),
        outer_faces=(),
        temperature_range_k=(MOLD_K, POUR_K),
    )
    limit = step_limit(problem).time_step_s
    old, new = ThermalState.empty((3, 3, 3)), ThermalState.empty((3, 3, 3))
    old.temperature_k[...] = MOLD_K
    old.temperature_k[1, 1, 1] = POUR_K
    old.enthalpy_j_per_m3[...] = problem.enthalpy_tables[SAND].enthalpy_j_per_m3(old.temperature_k)
    NumpyUpdateStep(problem).advance(old, new, limit)
    assert new.temperature_k[1, 1, 1] == pytest.approx(MOLD_K)
    NumpyUpdateStep(problem).advance(old, new, 1.1 * limit)
    assert new.temperature_k[1, 1, 1] == pytest.approx(MOLD_K - 70.0)


def conduction_tables() -> dict[str, Any]:
    k = ConductivityTable(np.array([200.0, 1300.0]), np.array([CONDUCTIVITY, CONDUCTIVITY]))
    return {
        "enthalpy_tables": {SAND: build_enthalpy_table(mold())},
        "conductivity_tables": {SAND: k},
    }


def cube_materials() -> dict[str, ResolvedMaterial]:
    return by_id(alloy(k=30.0, freezing={760.0: 1.0, 840.0: 0.0}), mold(k=2.0), interface(1500.0))


def test_a_symmetric_casting_freezes_symmetrically() -> None:
    result = simulate_solidification(
        box((4, 4, 4), 3),
        cube_materials(),
        initial=FILL,
        settings=RunSettings(end_time_s=60.0),
    )
    fields = [result.outputs[-1].temperature_k, result.solidification_time_s]
    assert np.count_nonzero(np.isfinite(fields[1])) > 0
    for values in fields:
        for axis in range(3):
            np.testing.assert_allclose(np.flip(values, axis), values, rtol=1e-11)
        for order in ((1, 0, 2), (2, 1, 0), (1, 2, 0)):
            np.testing.assert_allclose(values.transpose(order), values, rtol=1e-11)


@pytest.mark.parametrize("order", [(1, 2, 0), (2, 0, 1), (1, 0, 2)])
def test_the_three_axes_give_the_same_result(order: tuple[int, int, int]) -> None:
    ids = np.full((7, 6, 5), SAND)
    ids[2:5, 2:4, 1:4] = METAL
    ids[5:, 2:4, 1:4] = CHILL
    spacing = (0.01, 0.013, 0.008)
    materials = cube_materials() | by_id(
        mold("fictitious_chill", k=60.0), interface(4000.0, "fictitious_chill", "chill_contact")
    )
    sides = list(Side)[:6]

    def run(axes: tuple[int, int, int]) -> SolidificationResult:
        # Side 0 (x_min) of the first run lies on the axis that now holds the old x.
        cooled = sides[2 * axes.index(0)]
        return simulate_solidification(
            grid(np.transpose(ids, axes), (spacing[axes[0]], spacing[axes[1]], spacing[axes[2]])),
            materials,
            initial=FILL,
            settings=RunSettings(end_time_s=20.0),
            outer=OuterConditions({cooled: PrescribedTemperature(280.0)}),
        )

    first, turned = run((0, 1, 2)), run(order)
    assert np.count_nonzero(np.isfinite(first.solidification_time_s)) > 0
    np.testing.assert_allclose(
        turned.outputs[-1].temperature_k,
        first.outputs[-1].temperature_k.transpose(order),
        rtol=1e-11,
    )
    np.testing.assert_allclose(
        turned.solidification_time_s, first.solidification_time_s.transpose(order), rtol=1e-10
    )


# --- steady conduction and transient conduction without freezing ---------------------------


@pytest.mark.parametrize("convective", [False, True])
def test_steady_conduction_through_layers_with_a_contact(convective: bool) -> None:
    # Per area, in m2*K/W: metal 0.03/30 = 1e-3, contact 1/500 = 2e-3, sand 0.02/4 = 5e-3,
    # chill 0.02/20 = 1e-3; together 9e-3, or 10e-3 with convection of h = 1000 at the end.
    # From 1200 K to 300 K that is 1e5 W/m2 (9e4 with convection).
    outer_end: OuterCondition = PrescribedTemperature(MOLD_K)
    if convective:
        outer_end = Convection(1000.0, MOLD_K, "fictitious")
    flux = 9e4 if convective else 1e5
    result = simulate_solidification(
        bar([METAL] * 3 + [SAND] * 2 + [CHILL] * 2),
        by_id(
            alloy(k=30.0),
            mold(k=4.0),
            mold("fictitious_chill", k=20.0),
            interface(500.0),
        ),
        initial=InstantFill(1200.0, MOLD_K),
        settings=RunSettings(end_time_s=500.0),
        outer=OuterConditions(
            {Side.X_MAX: outer_end, **{side: Adiabatic() for side in list(Side)[2:]}}
            | {Side.X_MIN: PrescribedTemperature(1200.0)}
        ),
    )
    # Resistance from the hot face to each cell center: half a cell of metal is 1/6000.
    metal = np.array([1.0, 3.0, 5.0]) / 6000.0
    sand = 3e-3 + np.array([1.25e-3, 3.75e-3])
    chill = 8e-3 + np.array([0.25e-3, 0.75e-3])
    expected = 1200.0 - flux * np.concatenate([metal, sand, chill])
    np.testing.assert_allclose(result.outputs[-1].temperature_k[:, 0, 0], expected, rtol=1e-9)


def slab_series(x_m: NDArray[Any], length_m: float, time_s: float) -> Array:
    """A slab from 1200 K, one face at 900 K and the other one insulated.

    Separation of variables: sin(b*x) is zero at the cooled face and has no slope at ``length_m``
    for b = (n + 1/2)*pi/length; the excess 1 at time zero has the coefficients 2/(b*length).
    """
    excess = np.zeros_like(x_m)
    for n in range(200):
        b = (n + 0.5) * math.pi / length_m
        excess += 2.0 / (b * length_m) * np.sin(b * x_m) * math.exp(-(b**2) * DIFFUSIVITY * time_s)
    return np.asarray(900.0 + 300.0 * excess)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_transient_conduction_converges_to_the_series_at_second_order(axis: int) -> None:
    # 0.08 m of liquid metal; at 16 s the diffusion length is 0.04 m. Liquid all the time.
    length_m, time_s = 0.08, 16.0
    errors = []
    for cells in (8, 16, 32):
        dx = length_m / cells
        shape, spacing = [1, 1, 1], [0.01, 0.01, 0.01]
        shape[axis], spacing[axis] = cells, dx
        result = simulate_solidification(
            grid(np.full(shape, METAL), (spacing[0], spacing[1], spacing[2])),
            by_id(alloy()),
            initial=InstantFill(1200.0, MOLD_K),
            settings=RunSettings(end_time_s=time_s),
            outer=held(**{list(Side)[2 * axis].value: 900.0}),
        )
        exact = slab_series((np.arange(cells) + 0.5) * dx, length_m, time_s)
        errors.append(float(np.max(np.abs(result.outputs[-1].temperature_k.ravel() - exact))))
    assert errors[-1] < 0.1  # of 300 K
    orders = [math.log2(coarse / fine) for coarse, fine in pairwise(errors)]
    assert orders == pytest.approx([2.0, 2.0], abs=0.15)


# --- freezing -----------------------------------------------------------------------------


def test_the_freezing_of_one_cell_by_hand() -> None:
    # One cell has one temperature, so this is an ordinary differential equation. Half a cell
    # 5e-4 and h = 500: 2.5e-3 m2*K/W, so 400 W/(m2*K) over 0.01 m: 4e4 W/(m3*K) to 300 K.
    # Cooling 1000 -> 800 K: C/4e4 = 2.5 s, times ln(700/500).
    # Freezing at 800 K: 5e7 J/m3 at 4e4*500 = 2e7 W/m3 takes 2.5 s.
    result = simulate_solidification(
        grid([[[METAL]]]),
        by_id(alloy()),
        initial=FILL,
        settings=RunSettings(end_time_s=6.0, output_times_s=(2.0915, 5.0), safety_factor=1e-3),
        outer=OuterConditions(
            {side: Adiabatic() for side in Side}
            | {Side.X_MIN: Convection(500.0, MOLD_K, "fictitious")}
        ),
    )
    begins_s = 2.5 * math.log(700.0 / 500.0)
    assert result.liquidus_time_s[0, 0, 0] == pytest.approx(begins_s, rel=1e-3)
    assert result.local_freezing_time_s[0, 0, 0] == pytest.approx(2.5, rel=1e-3)
    # Halfway through, half of it is solid and it is still at the melting temperature.
    halfway = result.outputs[0]
    assert halfway.solid_fraction is not None
    assert halfway.solid_fraction[0, 0, 0] == pytest.approx((2.0915 - begins_s) / 2.5, abs=2e-3)
    assert halfway.temperature_k[0, 0, 0] == MELTING_K
    # Then it cools again: 500 K * exp(-t/2.5 s) above the environment.
    after = result.outputs[1]
    expected = 300.0 + 500.0 * math.exp(-(5.0 - begins_s - 2.5) / 2.5)
    assert after.temperature_k[0, 0, 0] == pytest.approx(expected, rel=1e-3)
    assert after.solid_fraction is not None
    assert after.solid_fraction[0, 0, 0] == 1.0


def test_the_times_inside_a_long_step_by_hand() -> None:
    # The cell of the test above in steps of 2 s; the heat flow is constant during each.
    # Step 1: 4e4 * 700 = 2.8e7 W/m3. The 200 K down to 800 K are 2e7 J/m3, reached after
    # 5/7 s; freezing counts from a millionth of the latent heat, 50 J/m3, later. By the end
    # 5.6e7 are gone, so 3.6e7 of the 5e7 J/m3 of latent heat.
    # Step 2: 4e4 * 500 = 2e7 W/m3 takes the other 1.4e7 J/m3 in 0.7 s, that is at 2.7 s.
    result = simulate_solidification(
        grid([[[METAL]]]),
        by_id(alloy()),
        initial=FILL,
        settings=RunSettings(end_time_s=4.0, time_step_s=2.0),
        outer=OuterConditions(
            {side: Adiabatic() for side in Side}
            | {Side.X_MIN: Convection(500.0, MOLD_K, "fictitious")}
        ),
    )
    assert result.time_step.step_count == 2
    assert result.liquidus_time_s[0, 0, 0] == pytest.approx((2e7 + 50.0) / 2.8e7, rel=1e-12)
    assert result.solidification_time_s[0, 0, 0] == pytest.approx(2.7, rel=1e-12)


def chilled_slab(
    cells: int, dx: float, end_s: float, metal: ResolvedMaterial, **options: Any
) -> Any:
    """Liquid metal, cooled at x = 0 to 400 K, and long enough to be half infinite."""
    return simulate_solidification(
        bar([METAL] * cells, dx),
        by_id(metal),
        initial=InstantFill(900.0, 900.0),
        settings=RunSettings(end_time_s=end_s, **options),
        outer=held(x_min=400.0),
    )


def test_the_front_advances_with_the_square_root_of_time() -> None:
    # A half-infinite slab has no length of its own, so depth**2 / time is the same number at
    # every depth, whatever its value. A cell is fully solid when the front reaches its far
    # face. The cooled face is resolved better the more cells lie before the front, so the
    # number must settle with depth.
    result = chilled_slab(80, 0.005, 130.0, alloy())
    times = result.solidification_time_s[:, 0, 0]
    solid = np.isfinite(times)
    assert np.count_nonzero(solid) > 20
    assert np.all(np.diff(times[solid]) > 0.0)
    constant = ((np.arange(times.size) + 1) * 0.005)[solid] ** 2 / times[solid]
    share = np.abs(constant / constant[-1] - 1.0)
    assert np.max(share[5:]) < 0.03
    assert np.max(share[10:]) < 0.01


def test_twice_the_size_takes_four_times_as_long() -> None:
    # Conduction and a prescribed temperature have no length or time of their own but the
    # diffusivity, so all times scale with the square of the size.
    small, large = (chilled_slab(12, dx, 4e5 * dx**2, alloy()) for dx in (0.005, 0.01))
    assert np.count_nonzero(np.isfinite(small.solidification_time_s)) > 5
    np.testing.assert_allclose(
        large.solidification_time_s, 4.0 * small.solidification_time_s, rtol=1e-9
    )


def test_a_narrow_freezing_range_approaches_freezing_at_one_temperature() -> None:
    reference = chilled_slab(30, 0.01, 60.0, alloy())
    errors = []
    for half_width_k in (20.0, 5.0):
        table = {MELTING_K - half_width_k: 1.0, MELTING_K + half_width_k: 0.0}
        result = chilled_slab(30, 0.01, 60.0, alloy(freezing=table))
        difference = result.outputs[-1].temperature_k - reference.outputs[-1].temperature_k
        errors.append(float(np.max(np.abs(difference))))
    assert errors[1] < errors[0] < 20.0
    assert errors[1] < 5.0


def test_both_thermal_models_give_the_same_run() -> None:
    # c_p = 100 and L = 50 000 J/kg released evenly from 850 down to 750 K, as h(T):
    # 100 J/(kg*K) outside and 600 J/(kg*K) inside that range; h(200 K) = 0.
    points = {200.0: 0.0, 750.0: 55000.0, 850.0: 115000.0, 1300.0: 160000.0}
    tabulated = material(
        "fictitious_alloy",
        [
            density(),
            entry("enthalpy_j_per_kg", points),
            entry("liquidus_temperature_k", 850.0),
            entry("solidus_temperature_k", 750.0),
            entry("thermal_conductivity_w_per_m_k", flat(CONDUCTIVITY)),
        ],
        kind="alloy",
        family="cast_steel",
        thermal_model="enthalpy",
        reference_temperature_k=200.0,
    )
    mushy = chilled_slab(20, 0.01, 40.0, alloy(freezing={750.0: 1.0, 850.0: 0.0}))
    table = chilled_slab(20, 0.01, 40.0, tabulated)
    assert np.count_nonzero(np.isfinite(mushy.solidification_time_s)) >= 3
    np.testing.assert_allclose(
        table.outputs[-1].temperature_k, mushy.outputs[-1].temperature_k, rtol=1e-10
    )
    np.testing.assert_allclose(table.liquidus_time_s, mushy.liquidus_time_s, rtol=1e-9)
    np.testing.assert_allclose(table.solidification_time_s, mushy.solidification_time_s, rtol=1e-9)
    # This model has no solid fraction, and the run says so.
    assert table.outputs[-1].solid_fraction is None
    assert "solid_fraction" in {w.quantity for w in table.warnings}
    assert "solid_fraction" not in {w.quantity for w in mushy.warnings}


def chilled_gate(end_s: float, *, pour_k: float = POUR_K, **options: Any) -> SolidificationResult:
    """A thin gate on a chill: it freezes at once, and the hot riser behind it melts it again."""
    return simulate_solidification(
        bar([CHILL, METAL, *[RISER] * 12], 0.002),
        by_id(
            alloy(latent=2000.0),
            mold("fictitious_chill", c_p=150.0),
            interface(1e6, "fictitious_chill"),
        ),
        initial=InstantFill(pour_k, MOLD_K),
        settings=RunSettings(
            end_time_s=end_s, output_times_s=options.pop("output_times_s", (0.05,))
        ),
        **{"outer": held(), **options},
    )


def test_metal_that_melted_again_and_is_liquid_has_no_times() -> None:
    result = chilled_gate(20.0)
    early, late = result.outputs
    assert early.solid_fraction is not None
    assert early.solid_fraction[1, 0, 0] == 1.0
    assert late.temperature_k[1, 0, 0] > MELTING_K
    assert result.remelted_cells == 1
    assert np.isnan(result.solidification_time_s[1, 0, 0])
    assert np.isnan(result.liquidus_time_s[1, 0, 0])


def test_metal_that_melted_again_gets_its_last_solidification_time() -> None:
    # The chill loses heat, so in the end everything freezes, the gate for the second time.
    times = (0.05, *(0.5 * n for n in range(1, 81)))
    result = chilled_gate(
        40.0,
        output_times_s=times,
        outer=OuterConditions(
            {side: Adiabatic() for side in Side}
            | {Side.X_MIN: Convection(20.0, MOLD_K, "fictitious")}
        ),
    )
    fractions = [
        float(state.solid_fraction[1, 0, 0])
        for state in result.outputs
        if state.solid_fraction is not None
    ]
    assert len(fractions) == len(times)
    assert fractions[0] == 1.0
    assert min(fractions) == 0.0
    last_not_solid = max(n for n, fraction in enumerate(fractions) if fraction < 1.0)
    last_liquid = max(n for n, fraction in enumerate(fractions) if fraction == 0.0)
    assert last_not_solid < len(times) - 1
    solid_s = result.solidification_time_s[1, 0, 0]
    assert times[last_not_solid] < solid_s <= times[last_not_solid + 1]
    liquidus_s = result.liquidus_time_s[1, 0, 0]
    assert times[last_liquid] <= liquidus_s <= times[last_liquid + 1]
    assert result.remelted_cells == 1


def test_metal_that_melts_again_only_in_part_counts_as_remelted() -> None:
    # Poured at 852 K, the metal and the chill end at 800 K. Per volume the chill takes
    # 1.5e5 * 500 = 7.5e7 J/m3 and the 13 metal cells give 13 * 1e5 * 52 = 6.76e7 J/m3 before they
    # freeze. The other 7.4e6 J/m3 are the latent heat (2e6 J/m3) of 3.7 cells.
    result = chilled_gate(20.0, pour_k=852.0, output_times_s=np.linspace(0.1, 20.0, 200).tolist())
    fractions = np.array(
        [
            state.solid_fraction[1:, 0, 0]
            for state in result.outputs
            if state.solid_fraction is not None
        ]
    )
    assert fractions[-1] == pytest.approx([1.0, 1.0, 1.0, 0.7, *[0.0] * 9], abs=1e-3)
    # Five cells were solid before that. One of the two that are not any more is liquid; the
    # other one never got back to the liquidus, so its liquidus time stays.
    assert np.count_nonzero(np.any(fractions == 1.0, axis=0)) == 5
    assert result.remelted_cells == 2
    assert np.count_nonzero(np.isfinite(result.liquidus_time_s)) == 4
    assert np.count_nonzero(np.isfinite(result.solidification_time_s)) == 3


def test_metal_poured_just_above_the_liquidus_begins_to_freeze_at_time_zero() -> None:
    # So little above it that the enthalpy is that at the liquidus after rounding. The middle cell
    # has no heat flow in the first step, so its enthalpy did not fall when it reached the limit.
    metal = alloy(freezing={750.0: 1.0, 800.0: 0.0}, latent=1e6)
    pour_k = math.nextafter(800.0, math.inf)
    table = build_enthalpy_table(metal)
    assert table.enthalpy_j_per_m3(pour_k) == table.fully_liquid_enthalpy_j_per_m3
    result = simulate_solidification(
        bar([SAND] * 4 + [METAL] * 5 + [SAND] * 4),
        by_id(metal, mold(), interface(1000.0)),
        initial=InstantFill(pour_temperature_k=pour_k, mold_temperature_k=MOLD_K),
        settings=RunSettings(end_time_s=1e6, stop_when_solid=True),
        outer=held(x_min=MOLD_K, x_max=MOLD_K),
    )
    assert result.liquidus_time_s[4:9, 0, 0].tolist() == [0.0] * 5
    assert np.all(result.solidification_time_s[4:9] > 0.0)


def test_the_times_of_any_history_are_the_last_crossings_of_every_cell() -> None:
    """A step that writes random enthalpies, against the definition for one cell at a time.

    The enthalpies lie below, at and above both thresholds. The metal is mixed with sand and
    empty cells, so its values are not next to each other in the grid.
    """
    rng = np.random.default_rng(7)
    ids = rng.choice(np.array([0, METAL, RISER, SAND], np.uint8), (6, 7, 8))
    table = build_enthalpy_table(alloy())
    solid, liquid = table.fully_solid_enthalpy_j_per_m3, table.fully_liquid_enthalpy_j_per_m3
    assert solid is not None
    assert liquid is not None
    begun = liquid - 1e-6 * (liquid - solid)  # the alloy freezes at one temperature
    values = np.array([solid - 5e6, solid, solid + 1e6, begun, liquid, liquid + 5e6])
    histories: list[Array] = []

    class Scripted(NumpyUpdateStep):
        def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
            histories.append(old.enthalpy_j_per_m3.copy())
            new.enthalpy_j_per_m3[...] = rng.choice(values, ids.shape)
            new.temperature_k[...] = MELTING_K
            histories.append(new.enthalpy_j_per_m3.copy())
            return 0.0

    step_s, steps = 0.125, 9
    result = simulate_solidification(
        grid(ids),
        by_id(alloy(), mold(), interface(1000.0)),
        initial=FILL,
        outer=OuterConditions(open_metal=Adiabatic()),
        settings=RunSettings(end_time_s=steps * step_s, time_step_s=step_s),
        update_step=Scripted,
    )
    assert result.time_step.step_count == steps
    is_metal = np.isin(ids, [METAL, RISER])
    remelted = 0
    for cell in zip(*np.nonzero(is_metal), strict=True):
        for threshold, times in (
            (solid, result.solidification_time_s),
            (begun, result.liquidus_time_s),
        ):
            expected, reached, undone = math.nan, False, False
            for n in range(steps):
                before, after = float(histories[2 * n][cell]), float(histories[2 * n + 1][cell])
                if after <= threshold and not reached:
                    share = (before - threshold) / (before - after)
                    expected, reached = n * step_s + step_s * share, True
                elif after > threshold and reached:
                    expected, reached, undone = math.nan, False, True
            np.testing.assert_array_equal(times[cell], expected)
            remelted += undone and threshold == solid
    assert remelted > 0
    assert result.remelted_cells == remelted
    assert np.all(np.isnan(result.solidification_time_s[~is_metal]))


# --- time step, output times, end of the run ------------------------------------------------


def test_the_output_times_do_not_change_the_run() -> None:
    plain = chilled_slab(12, 0.01, 30.0, alloy())
    times = tuple(np.linspace(0.0, 30.0, 23).tolist())
    stored = chilled_slab(12, 0.01, 30.0, alloy(), output_times_s=times)
    assert tuple(state.time_s for state in stored.outputs) == times
    assert np.array_equal(plain.outputs[-1].temperature_k, stored.outputs[-1].temperature_k)
    assert np.array_equal(plain.solidification_time_s, stored.solidification_time_s, equal_nan=True)


def test_an_output_inside_a_step_is_the_state_of_a_shorter_step() -> None:
    # One step of 0.1 s warms the sand by 35 K (test_one_step_by_hand), so 0.04 s give 14 K.
    result = simulate_solidification(
        bar([METAL, SAND]),
        by_id(alloy(), mold(), interface(1000.0)),
        initial=FILL,
        settings=RunSettings(end_time_s=0.1, time_step_s=0.1, output_times_s=(0.04,)),
        outer=held(),
    )
    assert result.outputs[0].temperature_k[:, 0, 0] == pytest.approx([986.0, 314.0])


def test_the_run_stops_when_all_metal_is_solid() -> None:
    full = chilled_slab(4, 0.01, 60.0, alloy())
    short = chilled_slab(4, 0.01, 60.0, alloy(), stop_when_solid=True, output_times_s=(1.0, 59.0))
    last_s = float(np.max(full.solidification_time_s))
    assert last_s <= short.end_time_s <= last_s + short.time_step.time_step_s
    assert [state.time_s for state in short.outputs] == [1.0, short.end_time_s]
    assert np.array_equal(short.solidification_time_s, full.solidification_time_s)


def test_the_last_step_ends_at_the_end_time() -> None:
    result = chilled_slab(4, 0.01, 1.05, alloy(), time_step_s=0.1)
    assert result.end_time_s == 1.05
    assert result.time_step.step_count == 11
    assert result.outputs[-1].time_s == 1.05


def test_a_time_step_above_the_limit_is_refused() -> None:
    limit = chilled_slab(4, 0.01, 1.0, alloy()).time_step.limit_s
    at_limit = chilled_slab(4, 0.01, 1.0, alloy(), time_step_s=limit)
    assert at_limit.time_step.safety_factor == 1.0
    with pytest.raises(ValueError, match="above the step limit"):
        chilled_slab(4, 0.01, 1.0, alloy(), time_step_s=limit * 1.001)


def hot_spot_history(safety_factor: float) -> Array:
    """One hot cell in the middle of cold ones of the same properties."""
    ids = np.full((5, 5, 5), SAND)
    ids[2, 2, 2] = METAL
    result = simulate_solidification(
        grid(ids),
        by_id(alloy(freezing=990.0, latent=1.0), mold(), interface(1e9)),
        initial=FILL,
        settings=RunSettings(end_time_s=2.0, safety_factor=safety_factor),
        thermocouples=(Thermocouple("spot", (0.025, 0.025, 0.025)),),
    )
    return result.thermocouples[0].temperature_k


def test_the_default_safety_factor_keeps_the_temperatures_from_swinging() -> None:
    # A hot cell among cold ones can only cool. At the limit it gives away all its excess in
    # one step and is heated again by its neighbors in the next.
    assert np.max(np.diff(hot_spot_history(1.0))) > 50.0
    assert np.max(np.diff(hot_spot_history(DEFAULT_SAFETY_FACTOR))) <= 0.0


def test_the_default_safety_factor_costs_less_accuracy_than_the_grid() -> None:
    def times(cells_per_cm: int, factor: float) -> float:
        n = cells_per_cm
        ids = np.full((10 * n, 6 * n, 6 * n), SAND)
        ids[3 * n : 7 * n, 2 * n : 4 * n, 2 * n : 4 * n] = METAL
        result = simulate_solidification(
            grid(ids, (0.01 / n,) * 3),
            cube_materials(),
            initial=FILL,
            settings=RunSettings(end_time_s=300.0, safety_factor=factor, stop_when_solid=True),
        )
        return float(np.nanmax(result.solidification_time_s))

    default = times(1, DEFAULT_SAFETY_FACTOR)
    of_the_step = abs(times(1, DEFAULT_SAFETY_FACTOR / 2.0) - default)
    of_the_grid = abs(times(2, DEFAULT_SAFETY_FACTOR) - default)
    assert of_the_step < 0.2 * of_the_grid


def test_the_run_warns_when_the_mold_box_is_too_small_for_the_result() -> None:
    def run(sand: int) -> SolidificationResult:
        return simulate_solidification(
            box((4, 4, 4), sand),
            cube_materials(),
            initial=FILL,
            settings=RunSettings(end_time_s=300.0, stop_when_solid=True),
        )

    def metal_and_near_sand(values: Array, sand: int) -> Array:
        inner = slice(sand - 2, sand + 6)  # two cells of sand around the metal
        return values[inner, inner, inner]

    tight, accepted, large = run(2), run(5), run(10)
    quantity = "outer_mold_temperature_rise_k"
    [warning] = [w for w in tight.warnings if w.quantity == quantity]
    assert warning.valid_range is not None
    assert warning.valid_range.max == pytest.approx(0.01 * (POUR_K - MOLD_K))
    assert "SymmetryPlane" in warning.message
    outer = np.nanmax(tight.outputs[-1].temperature_k[0]) - MOLD_K
    assert warning.value == pytest.approx(outer)
    assert quantity not in quantities(accepted) | quantities(large)
    # The accepted box gives the times of a much larger one, the tight one does not.
    reference = float(np.nanmax(large.solidification_time_s))
    assert np.nanmax(accepted.solidification_time_s) == pytest.approx(reference, rel=1e-4)
    assert np.nanmax(tight.solidification_time_s) > (1.0 + 1e-3) * reference
    # Its temperatures differ by less than the accepted warming.
    difference = metal_and_near_sand(accepted.outputs[-1].temperature_k, 5) - metal_and_near_sand(
        large.outputs[-1].temperature_k, 10
    )
    assert np.max(np.abs(difference)) < 0.01 * (POUR_K - MOLD_K)


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("upwards", [True, False])
def test_the_mold_beside_an_open_top_is_not_a_side_of_the_box(axis: int, upwards: bool) -> None:
    # The accepted box of the test above without the sand over the metal. The sand around this
    # shaft warms next to the metal, which says nothing about the size of the box.
    closed = box((4, 4, 4), 5)
    ids = closed.material_ids.copy()
    ids[5:9, 5:9, 9:] = 0
    turned = np.moveaxis(ids if upwards else ids[:, :, ::-1], 2, axis)
    result = simulate_solidification(
        replace(closed, material_ids=turned),
        cube_materials(),
        initial=FILL,
        settings=RunSettings(end_time_s=300.0, stop_when_solid=True),
        outer=OuterConditions(open_metal=Adiabatic()),
    )
    beside_k = np.moveaxis(result.outputs[-1].temperature_k, axis, 2)[4, 6, 9 if upwards else 4]
    assert beside_k > MOLD_K + 0.1 * (POUR_K - MOLD_K)
    assert "outer_mold_temperature_rise_k" not in quantities(result)
    [warning] = [w for w in result.warnings if w.quantity == "open_metal_surface_area_m2"]
    assert "Radiation is not modeled" in warning.message
    # Empty cells on the other side of the sand do not make a small box large: the same shaft in
    # sand of two cells, with a layer of empty cells around the box, still gets the warning.
    small = box((4, 4, 4), 2)
    ids = small.material_ids.copy()
    ids[2:6, 2:6, 6:] = 0
    for padded in (ids, np.pad(ids, 1)):
        result = simulate_solidification(
            replace(small, material_ids=padded),
            cube_materials(),
            initial=FILL,
            settings=RunSettings(end_time_s=300.0, stop_when_solid=True),
            outer=OuterConditions(open_metal=Adiabatic()),
        )
        assert "outer_mold_temperature_rise_k" in quantities(result)


def test_an_open_top_may_be_cut_by_a_symmetry_plane() -> None:
    whole = box((4, 4, 4), 5)
    ids = whole.material_ids.copy()
    ids[5:9, 5:9, 9:] = 0
    open_metal = Convection(50.0, MOLD_K, "fictitious")

    def run(ids: NDArray[np.uint8], sides: dict[Side, SymmetryPlane]) -> SolidificationResult:
        return simulate_solidification(
            grid(ids),
            cube_materials(),
            initial=FILL,
            settings=RunSettings(end_time_s=300.0, time_step_s=0.01, stop_when_solid=True),
            outer=OuterConditions(sides, open_metal=open_metal),
        )

    result, half = run(ids, {}), run(ids[7:], {Side.X_MIN: SymmetryPlane()})
    np.testing.assert_allclose(
        half.solidification_time_s, result.solidification_time_s[7:], rtol=1e-9
    )
    assert half.outputs[-1].outer_heat_j == pytest.approx(0.5 * result.outputs[-1].outer_heat_j)
    [area] = [w.value for w in half.warnings if w.quantity == "open_metal_surface_area_m2"]
    [both] = [w.value for w in result.warnings if w.quantity == "open_metal_surface_area_m2"]
    assert area is not None
    assert both is not None
    assert area == pytest.approx(0.5 * both)
    assert quantities(half) == quantities(result)
    assert "outer_mold_temperature_rise_k" not in quantities(half)


@pytest.mark.parametrize("side", [side for side in Side if side is not Side.OUTSIDE])
def test_the_box_may_end_at_a_symmetry_plane(side: Side) -> None:
    whole = box((4, 4, 4), 5)
    axis = "xyz".index(side.value[0])
    kept = slice(7, None) if side.value.endswith("min") else slice(None, 7)
    cut = tuple(kept if a == axis else slice(None) for a in range(3))

    def run(domain: MaterialDomain, outer: OuterConditions) -> SolidificationResult:
        return simulate_solidification(
            domain,
            cube_materials(),
            initial=FILL,
            # The same step for all, because the limit of the half box is not that of the whole.
            settings=RunSettings(end_time_s=300.0, time_step_s=0.01, stop_when_solid=True),
            outer=outer,
        )

    # The open metal elsewhere would have this condition; the cut through the metal has not.
    outer = OuterConditions({side: SymmetryPlane()}, open_metal=PrescribedTemperature(MOLD_K))
    half = run(grid(whole.material_ids[cut]), outer)
    result = run(whole, OuterConditions())
    np.testing.assert_allclose(
        half.solidification_time_s, result.solidification_time_s[cut], rtol=1e-9
    )
    assert half.outputs[-1].outer_heat_j == 0.0
    assert outer.to_provenance()["sides"] == {side.value: {"kind": "symmetry_plane"}}
    assert quantities(half) == quantities(result)
    # The same cut as an end of the mold: the sand there is hot, and the metal is open.
    ended = run(grid(whole.material_ids[cut]), OuterConditions({side: Adiabatic()}))
    np.testing.assert_array_equal(ended.solidification_time_s, half.solidification_time_s)
    assert quantities(ended) - quantities(half) == {
        "outer_mold_temperature_rise_k",
        "open_metal_surface_area_m2",
    }


def test_a_symmetry_plane_hides_no_other_side_that_is_too_close() -> None:
    whole = box((4, 4, 4), 2)
    result = simulate_solidification(
        grid(whole.material_ids[4:]),
        cube_materials(),
        initial=FILL,
        settings=RunSettings(end_time_s=300.0, stop_when_solid=True),
        outer=OuterConditions({Side.X_MIN: SymmetryPlane()}),
    )
    assert "outer_mold_temperature_rise_k" in quantities(result)


@pytest.mark.parametrize(
    "arguments", [{"sides": {Side.OUTSIDE: SymmetryPlane()}}, {"open_metal": SymmetryPlane()}]
)
def test_only_a_side_of_the_box_can_be_a_symmetry_plane(arguments: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="only a side of the box"):
        OuterConditions(**arguments)


# --- sides of the mold box with a temperature of their own (issue #2498) ----------------------


def _box_warnings_with_sides(sand: int, mold_k: float = MOLD_K, **sides: float) -> list[Any]:
    result = simulate_solidification(
        box((4, 4, 4), sand),
        cube_materials(),
        initial=InstantFill(POUR_K, mold_k),
        settings=RunSettings(end_time_s=300.0, stop_when_solid=True),
        outer=held(**sides),
    )
    quantity = "outer_mold_temperature_rise_k"
    return [w for w in result.warnings if w.quantity == quantity]


BOX_SIDES = [side for side in Side if side is not Side.OUTSIDE]
SIX_SIDES = ("x_min", "x_max", "y_min", "y_max", "z_min", "z_max")


def test_a_mold_that_cools_from_its_sides_warns() -> None:
    # A mold at 700 K with its sides at 300 K: the outer cells cool by almost 400 K.
    [warning] = _box_warnings_with_sides(2, mold_k=700.0, **dict.fromkeys(SIX_SIDES, 300.0))
    assert warning.value is not None
    assert warning.valid_range is not None
    assert -400.0 < warning.value < -200.0
    assert warning.valid_range.min == pytest.approx(-0.01 * (POUR_K - 700.0))
    assert "cooled by up to" in warning.message
    assert "(300 K; the mold starts at 700 K)" in warning.message
    assert "too small" not in warning.message


def test_one_cold_side_warns_although_the_other_sides_stay_as_they_were() -> None:
    [warning] = _box_warnings_with_sides(6, z_max=250.0)
    assert -50.0 < warning.value < -3.0 * warning.valid_range.max
    assert "too small" not in warning.message


def other_changes_k(warning: Any) -> list[tuple[str, float]]:
    """What the message says about the cells without a side at another temperature."""
    _, found, text = warning.message.partition("off the mold temperature ")
    assert "part of the input" in warning.message
    assert found or "because of the metal" not in warning.message
    return [
        (verb, float(k)) for verb, k in re.findall(r"(warmed|cooled) by up to ([\d.e+-]+) K", text)
    ]


def test_the_text_says_how_much_the_other_sides_changed() -> None:
    # Two cells of sand: the metal warms the sides that no temperature is given for.
    [warning] = _box_warnings_with_sides(2, z_max=900.0)
    [alone] = _box_warnings_with_sides(2)
    [(verb, other_k)] = other_changes_k(warning)
    assert verb == "warmed"
    # At least what the metal does without the warm side, and far less than beside that side.
    assert alone.value <= other_k * (1.0 + 1e-5)
    assert other_k < 0.6 * warning.value


def test_the_text_gives_the_warming_and_the_cooling_of_the_other_sides() -> None:
    # Warm above and cold below: the metal still warms the sides between them.
    [*_, warning] = _box_warnings_with_sides(3, mold_k=500.0, z_max=700.0, z_min=210.0)
    assert warning.value < 0.0
    changes = other_changes_k(warning)
    assert [verb for verb, _ in changes] == ["warmed", "cooled"]
    assert all(other_k < -0.9 * warning.value for _, other_k in changes)


def test_the_text_is_silent_when_no_other_side_changed() -> None:
    # Far from the metal, for half a second: the warm side has reached only the cells beside it.
    result = simulate_solidification(
        box((1, 1, 1), 6),
        cube_materials(),
        initial=FILL,
        settings=RunSettings(end_time_s=0.5),
        outer=held(z_max=400.0),
    )
    [warning] = [w for w in result.warnings if w.quantity == "outer_mold_temperature_rise_k"]
    assert other_changes_k(warning) == []


def test_no_other_side_is_left_when_all_have_another_temperature() -> None:
    [warning] = _box_warnings_with_sides(6, **dict.fromkeys(SIX_SIDES, 400.0))
    assert other_changes_k(warning) == []


@pytest.mark.parametrize("near_k", [MOLD_K, MOLD_K + 1.0, MOLD_K - 5.0])
def test_a_side_near_the_temperature_of_the_mold_is_one_of_the_others(near_k: float) -> None:
    # The accepted change is 7 K, so such a side cannot explain a larger one.
    sides = {**dict.fromkeys(SIX_SIDES, near_k), "z_max": 900.0}
    [warning] = _box_warnings_with_sides(2, **sides)
    [(verb, _)] = other_changes_k(warning)
    assert verb == "warmed"


def test_a_side_held_warm_on_purpose_does_not_call_the_box_too_small() -> None:
    [warning] = _box_warnings_with_sides(6, z_max=400.0)
    assert 0.0 < warning.value < 100.0
    assert "warmed by up to" in warning.message
    assert "(400 K; the mold starts at 300 K)" in warning.message
    assert "part of the input" in warning.message
    assert "too small" not in warning.message


@pytest.mark.parametrize("side_k", [MOLD_K - 1.0, MOLD_K, MOLD_K + 1.0])
def test_a_side_near_the_mold_temperature_does_not_hide_a_small_box(side_k: float) -> None:
    # Two cells of sand, insulated on the other sides: only the metal can warm them that much.
    [warning] = _box_warnings_with_sides(2, z_max=side_k)
    assert warning.value > 10.0 * warning.valid_range.max
    assert "the mold box is too small" in warning.message
    assert "in a box of any size" not in warning.message


def test_convection_to_cooler_air_does_not_hide_a_small_box() -> None:
    result = simulate_solidification(
        box((4, 4, 4), 2),
        cube_materials(),
        initial=FILL,
        settings=RunSettings(end_time_s=300.0, stop_when_solid=True),
        outer=OuterConditions(
            dict.fromkeys(BOX_SIDES, Convection(10.0, MOLD_K - 5.0, "fictitious"))
        ),
    )
    [warning] = [w for w in result.warnings if w.quantity == "outer_mold_temperature_rise_k"]
    assert "too small" in warning.message


def test_a_cold_side_and_a_small_box_give_a_warning_each() -> None:
    small, cold = _box_warnings_with_sides(2, mold_k=450.0, z_max=205.0)
    assert small.value > 0.0
    assert "too small" in small.message
    assert cold.value < 0.0
    assert "part of the input" in cold.message


@pytest.mark.parametrize(
    "open_metal", [PrescribedTemperature(MOLD_K), PrescribedTemperature(700.0)]
)
def test_sand_next_to_open_metal_warms_in_a_box_of_any_size(
    open_metal: PrescribedTemperature,
) -> None:
    # Neither can warm the sand: both are colder than the metal.
    whole = box((4, 4, 4), 5)
    result = simulate_solidification(
        grid(whole.material_ids[7:]),
        cube_materials(),
        initial=FILL,
        settings=RunSettings(end_time_s=300.0, stop_when_solid=True),
        outer=OuterConditions(open_metal=open_metal),
    )
    [warning] = [w for w in result.warnings if w.quantity == "outer_mold_temperature_rise_k"]
    assert "the mold box may be too small" in warning.message
    assert "in a box of any size" in warning.message


def test_open_metal_colder_than_a_hot_mold_can_cool_the_sand() -> None:
    whole = box((4, 4, 4), 5)
    result = simulate_solidification(
        grid(whole.material_ids[7:]),
        cube_materials(),
        initial=InstantFill(POUR_K, 700.0),
        settings=RunSettings(end_time_s=300.0, stop_when_solid=True),
        outer=OuterConditions(open_metal=PrescribedTemperature(300.0)),
    )
    cooled = [
        w
        for w in result.warnings
        if w.quantity == "outer_mold_temperature_rise_k" and w.value is not None and w.value < 0.0
    ]
    assert len(cooled) == 1
    assert "(300 K; the mold starts at 700 K)" in cooled[0].message
    assert "too small" not in cooled[0].message


@pytest.mark.parametrize(
    ("mold_k", "open_k", "sides_k"), [(MOLD_K, 700.0, {}), (700.0, 300.0, {"x_min": 650.0})]
)
def test_an_open_riser_leaves_only_the_real_sides_of_the_box(
    mold_k: float, open_k: float, sides_k: dict[str, float]
) -> None:
    # A shaft through the sand above the metal, with a temperature given for the open metal. The
    # sand beside the shaft changes more than the outer sides do, and it must not count.
    whole = box((4, 4, 4), 6)
    ids = whole.material_ids.copy()
    ids[6:10, 6:10, 10:] = 0
    result = simulate_solidification(
        replace(whole, material_ids=ids),
        cube_materials(),
        initial=InstantFill(POUR_K, mold_k),
        settings=RunSettings(end_time_s=300.0, stop_when_solid=True),
        outer=replace(held(**sides_k), open_metal=PrescribedTemperature(open_k)),
    )
    limit_k = 0.01 * (POUR_K - mold_k)
    beside_k = abs(result.outputs[-1].temperature_k[5, 8, 10] - mold_k)
    found = [w for w in result.warnings if w.quantity == "outer_mold_temperature_rise_k"]
    assert beside_k > 5.0 * limit_k
    if not sides_k:
        assert found == []
        return
    [warning] = found
    assert warning.value is not None
    assert -50.0 < warning.value < -limit_k  # from the side at 650 K, not from the shaft
    assert "cooled by up to" in warning.message
    assert "part of the input" in warning.message


# --- heat through held and convective sides of the mold box (issue #2532) ---------------------

HEAT_SHARE = "outer_mold_heat_share"


def wall_between_sides(
    sand: int,
    side: OuterCondition,
    other: OuterCondition | None = None,
    *,
    other_sand: int = 0,
    metal: int = 10,
    contact_w_per_m2_k: float = 1500.0,
    end_time_s: float = 2000.0,
) -> SolidificationResult:
    """Cells of 2 mm of metal between sand, with conditions on both ends of the box."""
    planes = (Side.Y_MIN, Side.Y_MAX, Side.Z_MIN, Side.Z_MAX)
    ends = {Side.X_MIN: side, Side.X_MAX: other or side}
    return simulate_solidification(
        bar([SAND] * sand + [METAL] * metal + [SAND] * (other_sand or sand), 0.002),
        {**cube_materials(), **by_id(interface(contact_w_per_m2_k))},
        initial=FILL,
        settings=RunSettings(end_time_s=end_time_s, stop_when_solid=True),
        outer=OuterConditions({**dict.fromkeys(planes, SymmetryPlane()), **ends}),
    )


def heat_warning(result: SolidificationResult) -> RuleWarning:
    [warning] = [w for w in result.warnings if w.quantity == HEAT_SHARE]
    return warning


def test_a_near_side_at_the_mold_temperature_warns_although_its_cells_stay_cool() -> None:
    held_side = PrescribedTemperature(MOLD_K)
    near, far = wall_between_sides(20, held_side), wall_between_sides(50, held_side)
    warning = heat_warning(near)
    assert warning.value is not None
    assert warning.value > 0.03
    assert warning.valid_range is not None
    assert (warning.valid_range.min, warning.valid_range.max) == (-0.03, 0.03)
    assert " left through an outer side" in warning.message
    assert "is too small" in warning.message
    assert "outer_mold_temperature_rise_k" not in quantities(near)
    assert HEAT_SHARE not in quantities(far)
    settings = near.provenance["settings"]
    assert isinstance(settings, dict)
    assert settings["side_heat_tolerance"] == 0.03
    # The near sides draw heat off, so the metal freezes sooner.
    assert np.nanmax(near.solidification_time_s) < np.nanmax(far.solidification_time_s)


@pytest.mark.parametrize("resistance_m2_k_per_w", [0.0, 2e-4])
def test_the_heat_share_is_the_heat_of_the_run_per_area(resistance_m2_k_per_w: float) -> None:
    # One row of cells: the metal has two faces toward the sand, and each end of the box has one.
    # So the share is the heat through both ends over the heat the metal gives off. Half an outer
    # cell, 1 mm of 2 W/(m*K), has a resistance of 5e-4 m2*K/W.
    side: OuterCondition = PrescribedTemperature(MOLD_K)
    if resistance_m2_k_per_w:
        side = Convection(1.0 / resistance_m2_k_per_w, MOLD_K, "fictitious")
    result = wall_between_sides(22, side)
    metal_m3 = 10 * 0.002 * 0.01 * 0.01
    # From 1000 K to the solidus at 760 K, with the latent heat (``alloy``).
    heat_j = metal_m3 * (CAPACITY * (POUR_K - 760.0) + LATENT)
    expected = -result.outputs[-1].outer_heat_j / heat_j
    assert heat_warning(result).value == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("near_first", [True, False])
def test_the_side_with_the_most_heat_counts(near_first: bool) -> None:
    held_side = PrescribedTemperature(MOLD_K)
    both = heat_warning(wall_between_sides(20, held_side)).value
    sand, other = (20, 50) if near_first else (50, 20)
    one = heat_warning(wall_between_sides(sand, held_side, other_sand=other)).value
    assert one == pytest.approx(both, rel=0.01)


def test_rounding_of_the_side_temperature_does_not_change_the_text() -> None:
    warning = heat_warning(wall_between_sides(20, PrescribedTemperature(np.nextafter(MOLD_K, 400))))
    assert "is too small" in warning.message


def test_a_side_only_just_off_the_mold_temperature_can_be_the_cause() -> None:
    # Heat passes in a box of any size then, so the box is not surely too small.
    warning = heat_warning(wall_between_sides(20, PrescribedTemperature(MOLD_K - 0.9)))
    assert "(299.1 K; the mold starts at 300 K)" in warning.message
    assert "too small" not in warning.message


def test_a_run_that_ends_early_speaks_only_of_the_time_it_covers() -> None:
    # All metal is solid after about 11 s.
    result = wall_between_sides(20, PrescribedTemperature(MOLD_K), end_time_s=10.5)
    warning = heat_warning(result)
    assert "metal_not_solid_volume_m3" in quantities(result)
    assert "up to the end of the run at 10.5 s" in warning.message
    assert "before all metal was solid" not in warning.message


def test_the_heat_does_not_repeat_what_the_temperature_said() -> None:
    found = wall_between_sides(30, PrescribedTemperature(MOLD_K + 60.0)).warnings
    [warning] = [w for w in found if w.quantity.startswith("outer_mold")]
    assert warning.quantity == "outer_mold_temperature_rise_k"
    assert "(360 K; the mold starts at 300 K)" in warning.message


@pytest.mark.parametrize(("given_k", "words"), [(310.0, "came in"), (290.0, "left")])
def test_heat_of_a_side_at_another_temperature_is_part_of_the_input(
    given_k: float, words: str
) -> None:
    # Weak enough that the outer cell changes by less than the accepted 7 K. The metal is
    # thin, cools slowly through a poor contact, and is far away.
    result = wall_between_sides(
        40,
        Convection(200.0, given_k, "fictitious"),
        PrescribedTemperature(MOLD_K),
        metal=2,
        contact_w_per_m2_k=40.0,
    )
    warning = heat_warning(result)
    assert "outer_mold_temperature_rise_k" not in quantities(result)
    assert warning.value is not None
    assert (warning.value > 0.0) == (words == "left")
    assert f" {words} through an outer side" in warning.message
    assert f"({given_k:g} K; the mold starts at 300 K)" in warning.message
    assert "too small" not in warning.message


def test_a_hot_side_does_not_make_the_box_too_small_at_the_others() -> None:
    # The side at 400 K warms the sand along the edges, and the sides at 300 K draw that off.
    result = simulate_solidification(
        box((4, 4, 4), 8),
        cube_materials(),
        initial=FILL,
        settings=RunSettings(end_time_s=2000.0, stop_when_solid=True),
        outer=held(z_max=400.0, x_min=MOLD_K, x_max=MOLD_K),
    )
    texts = [w.message for w in result.warnings if (w.quantity or "").startswith("outer_mold")]
    assert texts
    assert not any("too small" in text for text in texts)


def test_heat_after_the_metal_is_solid_does_not_count() -> None:
    planes = dict.fromkeys((Side.Y_MIN, Side.Y_MAX, Side.Z_MIN, Side.Z_MAX), SymmetryPlane())
    ends = dict.fromkeys((Side.X_MIN, Side.X_MAX), PrescribedTemperature(MOLD_K))
    result = simulate_solidification(
        bar([SAND] * 20 + [METAL] * 5 + [SAND] * 20, 0.004),
        cube_materials(),
        initial=FILL,
        settings=RunSettings(end_time_s=200.0),  # solid after about 11 s
        outer=OuterConditions({**planes, **ends}),
    )
    assert result.outputs[-1].outer_heat_j < 0.0
    assert HEAT_SHARE not in quantities(result)


def test_the_heat_through_the_sides_is_what_the_cells_lose_in_a_step() -> None:
    # Two mold materials with their own conductivity on the same side, and three kinds of sides.
    ids = np.full((6, 5, 4), SAND, dtype=np.uint8)
    ids[2:4, 2, 1:3] = METAL
    ids[:, 3:, :] = CHILL
    domain = grid(ids, (0.01, 0.008, 0.012))
    given = by_id(
        alloy(),
        interface(800.0),
        mold(k={200.0: 3.0, 1300.0: 20.0}),
        mold("fictitious_chill", k={200.0: 40.0, 1300.0: 60.0}),
        interface(900.0, "fictitious_chill", "fictitious_chill_contact"),
    )
    sides = OuterConditions(
        {
            **held(y_max=290.0, z_min=MOLD_K).sides,
            Side.X_MIN: Convection(300.0, 310.0, "fictitious"),
        }
    )
    setup = set_up_run(domain, given, FILL, sides)
    problem = setup.problem
    temperature_k = np.random.default_rng(1).uniform(300.0, 700.0, problem.shape)
    enthalpy = problem.per_cell(
        lambda number, cells: problem.enthalpy_tables[number].enthalpy_j_per_m3(
            temperature_k.reshape(-1)[cells]
        )
    )
    old = ThermalState(enthalpy_j_per_m3=enthalpy, temperature_k=problem.temperature_k(enthalpy))
    new = ThermalState.empty(problem.shape)
    NumpyUpdateStep(problem).advance(old, new, 1e-3)
    lost_j = -float((new.enthalpy_j_per_m3 - enthalpy).sum()) * domain.cell_volume_m3
    heats = [_SideHeat(problem, faces) for faces in setup.outer_mold_faces]
    assert len(heats) == 3
    through_j = 0.0
    for heat, faces in zip(heats, setup.outer_mold_faces, strict=True):
        heat.add(old.temperature_k, 1e-3)
        through_j += float(heat.heat_j_per_m2.sum()) * problem.face_area_m2(faces.axis)
    assert through_j == pytest.approx(lost_j, rel=1e-6)


def test_the_face_with_the_largest_heat_counts_in_either_direction() -> None:
    ids = np.full((3, 3, 2), SAND)
    ids[0, 0, 1] = METAL
    setup = set_up_run(grid(ids), cube_materials(), FILL, held(z_min=MOLD_K))
    [faces] = setup.outer_mold_faces
    heat = _SideHeat(setup.problem, faces)
    temperature_k = np.full((3, 3, 2), 310.0)
    temperature_k[1, 1, 0] = 280.0
    heat.add(temperature_k, 1.0)
    # 20 K over half a cell of 1 cm with 2 W/(m*K), for one second, into the mold.
    assert heat.largest_j_per_m2 == pytest.approx(-20.0 / (0.005 / 2.0), rel=1e-12)


def test_the_faces_toward_a_shaft_are_no_sides_of_the_box() -> None:
    # A shaft one cell deep above the metal; the four cells beside it also touch the top side.
    ids = np.full((5, 5, 3), SAND, dtype=np.uint8)
    ids[2, 2, 1] = METAL
    ids[2, 2, 2] = 0
    ends = dict.fromkeys(Side, PrescribedTemperature(MOLD_K))
    open_top = OuterConditions(ends, open_metal=PrescribedTemperature(MOLD_K))
    setup = set_up_run(grid(ids), cube_materials(), FILL, open_top)
    # Two sides of 25 cells (24 on top, without the shaft) and four of 15.
    assert sum(faces.cells.size for faces in setup.outer_mold_faces) == 25 + 24 + 4 * 15


def test_the_side_where_the_mold_ends_is_no_side_of_the_box() -> None:
    sides = OuterConditions(dict.fromkeys(Side, Convection(10.0, MOLD_K, "fictitious")))
    setup = set_up_run(box((2, 2, 2), 1), cube_materials(), FILL, sides, Side.Z_MAX)
    assert sum(faces.cells.size for faces in setup.problem.outer_faces) == 6 * 16
    assert sum(faces.cells.size for faces in setup.outer_mold_faces) == 5 * 16


def test_the_heat_per_cooling_area_counts_every_metal_and_mold() -> None:
    # One cell of metal and two of the riser in a row, between sand and a chill, cells of 1 cm.
    given = {
        **cube_materials(),
        **by_id(mold("fictitious_chill"), interface(900.0, "fictitious_chill", "chill_contact")),
    }
    domain = bar([SAND, METAL, RISER, RISER, CHILL], 0.01)
    setup = set_up_run(domain, given, FILL, held())
    # 3 cm of metal over two faces: 1.5 cm of heat each.
    expected = 0.015 * (CAPACITY * (POUR_K - 760.0) + LATENT)
    assert _heat_per_cooling_area_j_per_m2(domain, setup) == pytest.approx(expected, rel=1e-12)


def test_the_sides_of_the_mold_may_warm_once_all_metal_is_solid() -> None:
    result = simulate_solidification(
        box((4, 4, 4), 5),  # the accepted box of the test above
        cube_materials(),
        initial=FILL,
        settings=RunSettings(end_time_s=60.0),
    )
    assert np.nanmax(result.solidification_time_s) < 10.0
    outer = np.nanmax(result.outputs[-1].temperature_k[0]) - MOLD_K
    assert outer > 2.0 * 0.01 * (POUR_K - MOLD_K)
    assert "outer_mold_temperature_rise_k" not in quantities(result)


def test_a_run_without_any_heat_flow_takes_one_step() -> None:
    result = simulate_solidification(
        grid([[[METAL]]]),
        by_id(alloy()),
        initial=FILL,
        settings=RunSettings(end_time_s=7.0),
        outer=held(),
    )
    assert result.outputs[-1].temperature_k[0, 0, 0] == pytest.approx(POUR_K)
    assert (result.time_step.limit_s, result.time_step.step_count) == (math.inf, 1)
    json.dumps(result.provenance, allow_nan=False)


# --- thermocouples ------------------------------------------------------------------------


def linear_state(points: Sequence[Thermocouple]) -> SolidificationResult:
    # Steady state between 1200 K at x = 0 and 900 K at x = 0.06 m: 1200 - 5000 * x.
    return simulate_solidification(
        grid(np.full((6, 2, 2), METAL)),
        by_id(alloy()),
        initial=InstantFill(1200.0, MOLD_K),
        settings=RunSettings(end_time_s=400.0),
        outer=held(x_min=1200.0, x_max=900.0),
        thermocouples=points,
    )


def test_a_thermocouple_is_interpolated_between_the_cell_centers() -> None:
    result = linear_state(
        [Thermocouple("a", (0.0231, 0.01, 0.0137)), Thermocouple("b", (0.045, 0.0, 0.02))]
    )
    a, b = result.thermocouples
    assert (a.cell, b.cell) == ((2, 1, 1), (4, 0, 1))
    assert a.interpolated
    assert a.temperature_k[-1] == pytest.approx(1200.0 - 5000.0 * 0.0231, rel=1e-9)
    assert b.temperature_k[-1] == pytest.approx(1200.0 - 5000.0 * 0.045, rel=1e-9)
    assert a.temperature_k[0] == 1200.0
    assert a.time_s.shape == a.temperature_k.shape == (result.time_step.step_count + 1,)
    assert a.time_s[0] == 0.0
    assert a.time_s[-1] == 400.0
    assert np.all(np.diff(a.time_s) > 0.0)


def test_a_thermocouple_never_mixes_metal_and_sand() -> None:
    # The contact lies at x = 0.02 m; every point within half a cell of it has a center of the
    # other material next to it. Casting and riser are one alloy, so x = 0.01 m is no contact.
    points = {"casting": 0.009, "metal": 0.0199, "sand": 0.0201, "inside": 0.026}
    result = simulate_solidification(
        bar([METAL, RISER, SAND, SAND]),
        by_id(alloy(), mold(), interface(100.0)),
        initial=FILL,
        settings=RunSettings(end_time_s=2.0),
        outer=held(),
        thermocouples=[Thermocouple(name, (x, 0.005, 0.005)) for name, x in points.items()],
    )
    records = {record.name: record for record in result.thermocouples}
    centers = result.outputs[-1].temperature_k[:, 0, 0]
    assert records["metal"].temperature_k[-1] == centers[1]
    assert records["sand"].temperature_k[-1] == centers[2]
    assert not records["metal"].interpolated
    assert (records["metal"].material, records["sand"].material) == (
        "fictitious_alloy",
        "fictitious_sand",
    )
    assert records["casting"].interpolated
    # 0.009 m is 0.4 of the way from the center at 0.005 m to the one at 0.015 m.
    expected = 0.6 * centers[0] + 0.4 * centers[1]
    assert records["casting"].temperature_k[-1] == pytest.approx(expected, rel=1e-12)
    expected = 0.9 * centers[2] + 0.1 * centers[3]
    assert records["inside"].temperature_k[-1] == pytest.approx(expected, rel=1e-12)


def test_a_thermocouple_on_a_contact_shows_the_metal_and_warns() -> None:
    # Where exactly such a point lies must not depend on rounding: tests/test_probes.py (#2493).
    def run(*x_m: float) -> SolidificationResult:
        return simulate_solidification(
            bar([METAL, METAL, SAND, SAND]),
            by_id(alloy(), mold(), interface(100.0)),
            initial=FILL,
            settings=RunSettings(end_time_s=2.0),
            outer=held(),
            thermocouples=[Thermocouple(f"at {x}", (x, 0.005, 0.005)) for x in x_m],
        )

    result = run(0.01, 0.02)
    [warning] = [w for w in result.warnings if w.quantity == "thermocouple_on_contact"]
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert "'at 0.02' shows fictitious_alloy, not fictitious_sand" in warning.message
    assert "'at 0.01'" not in warning.message
    centers = result.outputs[-1].temperature_k[:, 0, 0]
    assert result.thermocouples[1].temperature_k[-1] == centers[1]
    assert "thermocouple_on_contact" not in quantities(run(0.019, 0.021))


def test_a_thermocouple_must_lie_in_the_domain_and_have_its_own_name() -> None:
    ids = [METAL, 0]

    def run(*points: Thermocouple) -> None:
        simulate_solidification(
            bar(ids),
            by_id(alloy()),
            initial=FILL,
            settings=RunSettings(end_time_s=1.0),
            outer=held(),
            thermocouples=points,
        )

    with pytest.raises(ValueError, match="outside the domain"):
        run(Thermocouple("a", (0.021, 0.0, 0.0)))
    with pytest.raises(ValueError, match="not in the domain"):
        run(Thermocouple("a", (0.015, 0.0, 0.0)))
    with pytest.raises(ValueError, match="its own name"):
        run(Thermocouple("a", (0.005, 0.0, 0.0)), Thermocouple("a", (0.006, 0.0, 0.0)))


# --- what the inputs must hold --------------------------------------------------------------


def small_run(
    *materials: ResolvedMaterial, ids: Sequence[int] = (METAL, SAND), **options: Any
) -> SolidificationResult:
    given = materials or (alloy(), mold(), interface(1000.0))
    arguments: dict[str, Any] = {
        "initial": FILL,
        "settings": RunSettings(end_time_s=1.0),
        "outer": held(),
        **options,
    }
    return simulate_solidification(bar(ids), by_id(*given), **arguments)


def quantities(result: SolidificationResult) -> set[str]:
    return {warning.quantity for warning in result.warnings}


# --- the grid check (issue #2409) ---------------------------------------------------------


def layer_warnings(
    ids: Sequence[int],
    time_s: float,
    *materials: ResolvedMaterial,
    dx: float = 0.01,
    metal: ResolvedMaterial | None = None,
    all_solid: bool = True,
) -> list[RuleWarning]:
    """The warnings for a bar whose last metal was solid, or whose run ended, at a given time."""
    given = by_id(metal or alloy(), interface(1000.0), *(materials or (mold(),)))
    setup = set_up_run(bar(ids, dx), given, FILL, held())
    return heated_layer_warnings(bar(ids, dx), setup.problem, POUR_K, time_s, all_solid=all_solid)


def test_an_unfinished_run_names_the_time_from_which_its_grid_is_fine_enough() -> None:
    # sqrt(1e-4 m2/s * t) over 0.01 m is sqrt(t) voxels, so there are 4 of them from 16 s on.
    [warning] = layer_warnings([METAL, SAND], 6.25, all_solid=False)
    assert warning.quantity == "heated_mold_layer_voxels"
    assert warning.value == pytest.approx(2.5)
    assert warning.valid_range is not None
    assert warning.valid_range.min == MIN_HEATED_LAYER_VOXELS
    assert warning.message.startswith("the grid may be too coarse for the heat that")
    assert "so that the metal freezes too late" in warning.message
    assert "about 2.5 voxels thick when the run ended, and at least 4 are needed" in warning.message
    assert "only if it takes about 16 s or longer" in warning.message
    assert "mostly too long" in warning.message
    assert "a later end time alone does not help: take smaller voxels" in warning.message
    # What was measured for the last solidification time does not hold here.
    assert "test cases" not in warning.message
    # The time does not depend on when the run ended, and grows with the square of the voxel size.
    [warning] = layer_warnings([METAL, SAND], 0.04, dx=0.1, all_solid=False)
    assert "about 1600 s or longer" in warning.message
    assert layer_warnings([METAL, SAND], 16.01, all_solid=False) == []
    # 4 voxels of 0.0131 m from 27.46 s on: the text never names an earlier time.
    [warning] = layer_warnings([METAL, SAND], 27.3, dx=0.0131, all_solid=False)
    assert "about 28 s or longer" in warning.message
    [warning] = layer_warnings([METAL, SAND], 1e-6, all_solid=False)
    assert "was less than 0.1 voxels thick" in warning.message


def test_an_unfinished_run_next_to_a_chill_names_its_times_too() -> None:
    chill = mold("fictitious_chill", k=1000.0)
    contact = interface(1000.0, "fictitious_chill", "fictitious_chill_contact")
    # The chill has a = 1e-2 m2/s, 5 sqrt(t) voxels: 4 from 0.64 s on. The metal has a = 1e-4 m2/s,
    # sqrt(t) / 2 voxels: 2.5 from 25 s on.
    warnings = layer_warnings([METAL, CHILL], 0.49, chill, contact, dx=0.02, all_solid=False)
    assert [w.quantity for w in warnings] == [
        "heated_mold_layer_voxels",
        "heated_metal_layer_voxels",
    ]
    assert "about 0.64 s or longer" in warnings[0].message
    assert "about 25 s or longer" in warnings[1].message
    assert "about 0.3 voxels thick when the run ended, and at least 2.5" in warnings[1].message
    for warning in warnings:
        assert "too short or too long" in warning.message
    [warning] = layer_warnings([METAL, CHILL], 1.0, chill, contact, dx=0.02, all_solid=False)
    assert warning.quantity == "heated_metal_layer_voxels"


def test_the_heated_layer_is_compared_with_the_voxel_size() -> None:
    # sqrt(1e-4 m2/s * t) over 0.01 m is sqrt(t) voxels.
    [warning] = layer_warnings([METAL, SAND], 6.25)
    assert warning.value == pytest.approx(2.5)
    assert warning.valid_range is not None
    assert warning.valid_range.min == MIN_HEATED_LAYER_VOXELS == 4.0
    assert "about 2.5 voxels" in warning.message
    assert "In 112 test cases" in warning.message
    assert "a layer of 2 to 3 voxels" in warning.message
    assert "up to 31 % too long, and it can be more" in warning.message
    assert "about 0.0063 m or smaller" in warning.message  # the layer of 0.025 m over 4
    # Just below the limit the text does not say that the layer has the 4 voxels it needs.
    [warning] = layer_warnings([METAL, SAND], 15.99)
    assert "about 3.9 voxels" in warning.message
    assert "up to 27 % too long" in warning.message
    assert "can also be too short" in warning.message
    assert layer_warnings([METAL, SAND], 16.01) == []
    # The largest edge of a cell counts.
    [warning] = layer_warnings([METAL, SAND], 6.25, dx=0.02)
    assert warning.value == pytest.approx(1.25)


def test_the_heated_layer_takes_the_diffusivity_at_the_pouring_temperature() -> None:
    # k = 40 and c_p = 250 at 1000 K: 40 / 2.5e5 = 1.6e-4 m2/s, so 4 voxels after 10 s.
    sand = mold(k={200.0: 30.0, 1000.0: 40.0, 1300.0: 5.0}, c_p={200.0: 90.0, 1300.0: 310.0})
    assert layer_warnings([METAL, SAND], 9.9, sand) != []
    [warning] = layer_warnings([METAL, SAND], 2.5, sand)
    assert warning.value == pytest.approx(2.0)


def test_the_heated_layer_counts_a_steep_conductivity_by_its_least_value() -> None:
    # k is 40 at the pouring temperature and 5 below it, so it counts as 7.5: with a heat capacity
    # of 1e5 J/(m3 K) the layer is sqrt(0.75 * t) voxels thick, 4 of them after 21.3 s.
    steep = mold(k={300.0: 5.0, 900.0: 5.0, 1000.0: 40.0, 1300.0: 1.0})
    [warning] = layer_warnings([METAL, SAND], 6.25, steep)
    assert warning.value == pytest.approx(math.sqrt(0.75 * 6.25))
    assert layer_warnings([METAL, SAND], 21.3, steep) != []
    assert layer_warnings([METAL, SAND], 21.4, steep) == []
    # A chill counts in the same way.
    chill = mold("fictitious_chill", k={300.0: 5.0, 900.0: 5.0, 1000.0: 40.0, 1300.0: 1.0})
    contact = interface(1000.0, "fictitious_chill", "fictitious_chill_contact")
    [warning] = layer_warnings([METAL, CHILL], 6.25, chill, contact)
    assert warning.value == pytest.approx(math.sqrt(0.75 * 6.25))
    # The same where the sand conducts worst in the middle of the range.
    dip = mold(k={300.0: 40.0, 600.0: 5.0, 1000.0: 40.0, 1300.0: 40.0})
    [warning] = layer_warnings([METAL, SAND], 6.25, dip)
    assert warning.value == pytest.approx(math.sqrt(0.75 * 6.25))


def test_the_mold_material_with_the_thinnest_layer_next_to_the_metal_counts() -> None:
    chill = mold("fictitious_chill", k=1000.0)
    contact = interface(1000.0, "fictitious_chill", "fictitious_chill_contact")
    # Only the chill touches the metal: 10 * sqrt(t) voxels.
    assert layer_warnings([METAL, CHILL, SAND], 6.76, mold(), chill, contact) == []
    # Now the sand touches it as well.
    [warning] = layer_warnings([SAND, METAL, CHILL], 6.76, mold(), chill, contact)
    assert warning.value == pytest.approx(2.6)
    assert "fictitious_sand" in warning.message
    # A thin layer in the chill itself: there the times can be too short as well as too long.
    [warning, _] = layer_warnings([METAL, CHILL], 0.09, chill, contact)
    assert warning.value == pytest.approx(3.0)
    assert "wrong by up to 60 %, too short or too long" in warning.message
    # Metal without a mold has no such layer.
    assert layer_warnings([METAL, METAL], 1.0) == []


def test_the_layer_of_the_metal_counts_next_to_a_chill() -> None:
    chill = mold("fictitious_chill", k=1000.0)  # its own layer has 10 * sqrt(t) voxels
    contact = interface(1000.0, "fictitious_chill", "fictitious_chill_contact")
    # The metal has a = 1e-4 m2/s: sqrt(t) voxels, so 2.5 of them after 6.25 s.
    [warning] = layer_warnings([METAL, CHILL], 2.25, chill, contact)
    assert warning.quantity == "heated_metal_layer_voxels"
    assert warning.value == pytest.approx(1.5)
    assert warning.valid_range is not None
    assert warning.valid_range.min == MIN_HEATED_METAL_LAYER_VOXELS == 2.5
    assert "about 1.5 voxels thick" in warning.message
    assert "can be clearly too short or too long" in warning.message
    assert "about 0.006 m or smaller" in warning.message  # the layer of 0.015 m over 2.5
    assert "can still be inexact" in warning.message
    [warning] = layer_warnings([METAL, CHILL], 6.24, chill, contact)
    assert "about 2.4 voxels" in warning.message
    assert layer_warnings([METAL, CHILL], 6.26, chill, contact) == []
    # Sand on the other side has a thin layer of its own: two warnings with two reasons.
    both = layer_warnings([SAND, METAL, CHILL], 2.25, mold(), chill, contact)
    assert [w.quantity for w in both] == ["heated_mold_layer_voxels", "heated_metal_layer_voxels"]
    # The chill does not count where it does not touch the metal.
    [warning] = layer_warnings([METAL, SAND, CHILL], 2.25, mold(), chill, contact)
    assert warning.quantity == "heated_mold_layer_voxels"
    # A thin layer in the chill does not hide the metal, which may need the smaller voxels.
    both = layer_warnings([METAL, CHILL], 0.09, chill, contact)
    assert [w.quantity for w in both] == ["heated_mold_layer_voxels", "heated_metal_layer_voxels"]
    # The largest edge of a cell counts, and so does metal that is not the casting.
    [warning] = layer_warnings([METAL, CHILL], 2.25, chill, contact, dx=0.005)
    assert warning.value == pytest.approx(1.5)
    [warning] = layer_warnings([RISER, CHILL], 2.25, chill, contact)
    assert warning.value == pytest.approx(1.5)


@pytest.mark.parametrize("thermal_model", ["cp_latent", "enthalpy"])
def test_the_layer_of_the_metal_leaves_out_the_latent_heat(thermal_model: str) -> None:
    chill = mold("fictitious_chill", k=1000.0)
    contact = interface(1000.0, "fictitious_chill", "fictitious_chill_contact")
    # Only the values from the mold at 300 K to the pouring temperature of 1000 K count: the
    # smallest k is 10, at 600 K.
    k = {200.0: 1.0, 300.0: 40.0, 600.0: 10.0, 1000.0: 40.0, 1300.0: 1.0}
    if thermal_model == "cp_latent":
        # The mean c_p is 150, so a = 10 / 1.5e5 m2/s, and the layer has 1 voxel after 1.5 s.
        c_p = {200.0: 900.0, 300.0: 100.0, 600.0: 200.0, 1000.0: 100.0, 1300.0: 900.0}
        metal = alloy(k=k, c_p=c_p, freezing={700.0: 1.0, 800.0: 0.0}, latent=1e6)
        last_solid_s = 1.5
    else:
        # Slopes of 100 J/(kg*K), but 300 from 500 to 600 K; 700 to 800 K is the freezing range.
        # The mean without it is 80000 / 600, so the layer has 1 voxel after 4/3 s.
        enthalpy = {200.0: 0.0, 300.0: 9e4, 500.0: 1.1e5, 600.0: 1.4e5, 700.0: 1.5e5}
        enthalpy |= {800.0: 1.16e6, 1000.0: 1.18e6, 1300.0: 1.45e6}
        metal = material(
            "fictitious_alloy",
            [
                density(),
                entry("solidus_temperature_k", 700.0),
                entry("liquidus_temperature_k", 800.0),
                entry("enthalpy_j_per_kg", enthalpy),
                entry("thermal_conductivity_w_per_m_k", k),
            ],
            kind="alloy",
            family="cast_steel",
            thermal_model="enthalpy",
            reference_temperature_k=200.0,
        )
        last_solid_s = 4.0 / 3.0
    [warning] = layer_warnings([METAL, CHILL], last_solid_s, chill, contact, metal=metal)
    assert warning.value == pytest.approx(1.0)


@pytest.mark.parametrize("k", [{300.0: 10.0, 1300.0: 60.0}, {300.0: 24.0, 1300.0: 4.0}])
def test_the_layer_of_the_metal_takes_the_conductivity_at_both_ends_too(k: Points) -> None:
    chill = mold("fictitious_chill", k=1000.0)
    contact = interface(1000.0, "fictitious_chill", "fictitious_chill_contact")
    metal = alloy(k=k)  # the smallest is 10, at 300 K or at 1000 K: a = 1e-4 m2/s
    [warning] = layer_warnings([METAL, CHILL], 1.0, chill, contact, metal=metal)
    assert warning.value == pytest.approx(1.0)


def test_every_thin_layer_has_a_measured_error() -> None:
    limits = [least for least, _, _ in LARGEST_MEASURED_ERRORS]
    errors = [error for _, _, error in LARGEST_MEASURED_ERRORS]
    assert limits == sorted(limits, reverse=True)
    assert errors == sorted(errors)
    assert limits[0] < MIN_HEATED_LAYER_VOXELS
    # The published list of cases gives the same counts and errors.
    docs = Path(__file__).parents[3] / "docs" / "measurements" / "data"
    with (docs / "solid-heated-layer-2026-12-24" / "cases.csv").open(encoding="utf-8") as file:
        cases = [
            (float(row["layer_limited_voxels"]), float(row["error_percent"]))
            for row in csv.DictReader(file)
        ]
    for least, count, error in LARGEST_MEASURED_ERRORS:
        found = [percent for voxels, percent in cases if least <= voxels < least + 1.0]
        assert len(found) == count
        assert math.ceil(max(found)) == round(100.0 * error)
    silent = [percent for voxels, percent in cases if voxels >= MIN_HEATED_LAYER_VOXELS]
    assert (len(cases), len(silent), max(silent)) == (616, 203, 8.7)
    assert limits[-1] == 0.0


def test_the_run_warns_about_the_heated_layer_at_its_last_solidification_time() -> None:
    # At the pouring temperature k = 2.5, so a = 2.5e-5 m2/s: the layer has sqrt(t) / 2 voxels.
    sand = mold(k={MOLD_K: 10.0, POUR_K: 2.5})

    def run(end_time_s: float) -> tuple[SolidificationResult, list[RuleWarning]]:
        result = small_run(
            alloy(),
            sand,
            interface(1000.0),
            ids=[METAL, METAL, *[SAND] * 20],
            settings=RunSettings(end_time_s=end_time_s, stop_when_solid=True),
        )
        return result, [w for w in result.warnings if w.quantity == "heated_mold_layer_voxels"]

    result, [warning] = run(1e3)
    last_s = float(np.nanmax(result.solidification_time_s))
    assert last_s < 64.0
    assert warning.value == pytest.approx(math.sqrt(last_s) / 2.0)
    settings = result.provenance["settings"]
    assert settings["min_heated_layer_voxels"] == MIN_HEATED_LAYER_VOXELS
    assert settings["max_conductivity_over_least"] == MAX_CONDUCTIVITY_OVER_LEAST == 1.5
    assert settings["min_heated_metal_layer_voxels"] == MIN_HEATED_METAL_LAYER_VOXELS
    # One cell is still liquid: the last solidification time is not known, and the end of the run
    # counts. The layer has 4 voxels from 64 s on.
    result, [warning] = run(0.9 * last_s)
    assert np.count_nonzero(~np.isnan(result.solidification_time_s)) == 1
    assert warning.value == pytest.approx(math.sqrt(0.9 * last_s) / 2.0)
    assert "about 64 s or longer" in warning.message


def test_a_run_stopped_before_any_metal_is_solid_says_nothing_about_its_grid() -> None:
    def stopped_after(steps: int) -> SolidificationResult:
        calls = iter(range(10**6))
        return small_run(
            alloy(),
            mold(),
            interface(1000.0),
            ids=[METAL, METAL, *[SAND] * 20],
            settings=RunSettings(end_time_s=1e3, stop_when_solid=True),
            stop_requested=lambda: next(calls) >= steps,
        )

    def warned(result: SolidificationResult) -> bool:
        assert result.stopped_by_caller
        return any(w.quantity == "heated_mold_layer_voxels" for w in result.warnings)

    early = stopped_after(3)
    assert np.all(np.isnan(early.solidification_time_s))
    assert not warned(early)
    # As soon as one cell is solid, the result holds a time that the grid makes inexact.
    steps = 3
    while np.all(np.isnan((later := stopped_after(steps)).solidification_time_s)):
        steps *= 2
    assert warned(later)


def test_the_run_warns_about_the_layer_of_the_metal_next_to_a_chill() -> None:
    result = small_run(
        alloy(),
        mold("fictitious_chill", k=1000.0),
        interface(1000.0, "fictitious_chill", "fictitious_chill_contact"),
        ids=[METAL, *[CHILL] * 40],
        settings=RunSettings(end_time_s=1e3, stop_when_solid=True),
    )
    last_s = float(np.nanmax(result.solidification_time_s))
    [warning] = [w for w in result.warnings if w.quantity == "heated_metal_layer_voxels"]
    # The metal has a = 1e-4 m2/s, so the layer has sqrt(t) voxels.
    assert warning.value == pytest.approx(math.sqrt(last_s))


def test_a_missing_interface_is_refused_only_where_metal_and_mold_touch() -> None:
    with pytest.raises(ValueError, match="no interface is given"):
        small_run(alloy(), mold())
    # The sleeve touches only the sand, so its contact with the alloy is not needed.
    sleeve = mold("fictitious_sleeve")
    small_run(alloy(), mold(), interface(1000.0), sleeve, ids=(METAL, SAND, SLEEVE))
    with pytest.raises(ValueError, match="2 interfaces are given"):
        small_run(alloy(), mold(), interface(1000.0), interface(900.0, name="fictitious_other"))


def test_a_heat_transfer_coefficient_over_temperature_is_refused() -> None:
    with pytest.raises(ValueError, match=r"TODO\(source\)"):
        small_run(alloy(), mold(), interface(flat(1000.0)))


def test_the_metal_must_be_poured_above_its_liquidus() -> None:
    for pour_k in (700.0, MELTING_K):
        with pytest.raises(ValueError, match="above the liquidus"):
            small_run(initial=InstantFill(pour_k, MOLD_K))
    # Both the solid fraction table and a higher liquidus_temperature_k count.
    mushy = alloy(freezing={750.0: 1.0, 850.0: 0.0})
    with pytest.raises(ValueError, match="above the liquidus of fictitious_alloy, 850"):
        small_run(mushy, mold(), interface(1000.0), initial=InstantFill(840.0, MOLD_K))
    stated = alloy(entry("liquidus_temperature_k", 870.0), freezing={750.0: 1.0, 850.0: 0.0})
    with pytest.raises(ValueError, match="above the liquidus of fictitious_alloy, 870"):
        small_run(stated, mold(), interface(1000.0), initial=InstantFill(860.0, MOLD_K))


def test_the_solid_fraction_must_reach_zero_and_one() -> None:
    metal = alloy(freezing={750.0: 0.9, 850.0: 0.0})
    entries = dict(metal.entries)
    key = next(key for key in entries if key[0] == "solid_fraction")
    never_solid = entry("solid_fraction", {200.0: 0.9, 850.0: 0.0, 1300.0: 0.0}, basis="mass")
    model = Material.model_validate(
        {
            **metal.material.model_dump(by_alias=True, exclude={"tables"}),
            "tables": [
                never_solid,
                entry("specific_heat_j_per_kg_k", flat(100.0)),
                entry("thermal_conductivity_w_per_m_k", flat(10.0)),
            ],
        }
    )
    entries[key] = ResolvedEntry(model.tables[0], Layer.PUBLIC, Path("fictitious.toml"))
    with pytest.raises(ValueError, match="must reach both 1 and 0"):
        small_run(ResolvedMaterial(model, entries), mold(), interface(1000.0))


@pytest.mark.parametrize("prop", ["c_p", "k"])
@pytest.mark.parametrize("points", [{400.0: 1.0, 1300.0: 1.0}, {200.0: 1.0, 999.0: 1.0}])
def test_every_table_must_cover_the_temperatures_of_the_run(prop: str, points: Points) -> None:
    changed: dict[str, Any] = {prop: points}
    # The sand starts at 300 K and could reach the 1000 K of the metal, and the other way round.
    with pytest.raises(ValueError, match=r"fictitious_sand give .* nothing is extrapolated"):
        small_run(alloy(), mold(**changed), interface(1000.0))
    with pytest.raises(ValueError, match=r"fictitious_alloy give .* nothing is extrapolated"):
        small_run(alloy(**changed), mold(), interface(1000.0))


def test_an_outer_temperature_extends_the_range_the_tables_must_cover() -> None:
    with pytest.raises(ValueError, match=r"goes from 150\.0 to 1000\.0 K"):
        small_run(outer=held(x_max=150.0))
    # A condition on a side with only other cells is no part of the run.
    small_run(outer=OuterConditions({Side.OUTSIDE: PrescribedTemperature(150.0)}, Adiabatic()))


def test_the_materials_must_be_given_and_of_the_right_kind() -> None:
    with pytest.raises(ValueError, match="'fictitious_sand', which is not given"):
        small_run(alloy(), interface(1000.0))
    with pytest.raises(ValueError, match="must be of the kind 'mold'"):
        small_run(alloy(), material("fictitious_sand", [density()], kind="alloy", family="other"))
    with pytest.raises(ValueError, match="has the id 'fictitious_chill'"):
        simulate_solidification(
            bar([METAL, SAND]),
            by_id(alloy()) | {"fictitious_sand": mold("fictitious_chill")},
            initial=FILL,
            settings=RunSettings(end_time_s=1.0),
            outer=held(),
        )
    no_conductivity = material(
        "fictitious_sand", [density(), entry("specific_heat_j_per_kg_k", flat(100.0))], kind="mold"
    )
    with pytest.raises(ValueError, match="has no thermal_conductivity_w_per_m_k"):
        small_run(alloy(), no_conductivity, interface(1000.0))
    with pytest.raises(ValueError, match="no metal cell"):
        small_run(mold(), ids=(SAND, SAND))


def test_an_open_metal_surface_needs_a_condition() -> None:
    with pytest.raises(ValueError, match="open surface on the side 'x_min'"):
        small_run(outer=OuterConditions())


@pytest.mark.parametrize("hole", [(0, 1, 1), (2, 1, 1), (1, 0, 1), (1, 2, 1), (1, 1, 0), (1, 1, 2)])
def test_metal_next_to_a_cell_outside_the_domain_is_open(hole: tuple[int, int, int]) -> None:
    ids = np.full((3, 3, 3), SAND)
    ids[1, 1, 1], ids[hole] = METAL, 0
    arguments: dict[str, Any] = {
        "initial": FILL,
        "settings": RunSettings(end_time_s=0.1, time_step_s=0.1),
    }
    materials = by_id(alloy(), mold(), interface(1000.0))
    with pytest.raises(ValueError, match="open surface on the side 'outside'"):
        simulate_solidification(grid(ids), materials, **arguments)
    cooled = simulate_solidification(
        grid(ids),
        materials,
        outer=OuterConditions(open_metal=Convection(1000.0, MOLD_K, "fictitious")),
        **arguments,
    )
    closed = simulate_solidification(
        grid(ids), materials, outer=OuterConditions(open_metal=Adiabatic()), **arguments
    )
    # One face of 1e-4 m2 is open. Half a cell 5e-4 and h = 1000: 1.5e-3 m2*K/W, so 700 K drive
    # 1e-4 * 700 / 1.5e-3 = 140/3 W, for 0.1 s.
    [warning] = [w for w in cooled.warnings if w.quantity == "open_metal_surface_area_m2"]
    assert warning.value == pytest.approx(1e-4)
    assert cooled.outputs[-1].outer_heat_j == pytest.approx(-14.0 / 3.0, rel=1e-12)
    assert closed.outputs[-1].outer_heat_j == 0.0
    assert math.isnan(cooled.outputs[-1].temperature_k[hole])


def test_the_condition_for_open_metal_wins_over_the_side() -> None:
    # The side is held at 280 K for the sand there; the metal on it is insulated.
    ids = np.array([[[METAL], [SAND]]])
    warm = PrescribedTemperature(280.0)
    result = simulate_solidification(
        grid(ids),
        by_id(alloy(), mold(), interface(1000.0)),
        initial=InstantFill(POUR_K, 280.0),
        settings=RunSettings(end_time_s=0.001, time_step_s=0.001),
        outer=OuterConditions({Side.X_MIN: warm}, open_metal=Adiabatic()),
    )
    # In the first step the sand has the temperature of its side, so no heat leaves.
    assert result.outputs[-1].outer_heat_j == 0.0


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"end_time_s": 0.0}, "end_time_s"),
        ({"end_time_s": math.inf}, "end_time_s"),
        ({"end_time_s": 1.0, "output_times_s": (0.5, 0.5)}, "strictly increasing"),
        ({"end_time_s": 1.0, "output_times_s": (0.5, 1.5)}, "from 0 to end_time_s"),
        ({"end_time_s": 1.0, "output_times_s": (-0.5,)}, "from 0 to end_time_s"),
        ({"end_time_s": 1.0, "output_times_s": (math.nan,)}, "finite"),
        ({"end_time_s": 1.0, "safety_factor": 1.01}, "at most 1"),
        ({"end_time_s": 1.0, "safety_factor": 0.0}, "positive"),
        ({"end_time_s": 1.0, "time_step_s": -1.0}, "positive"),
        ({"end_time_s": 1.0, "time_step_s": 0.1, "safety_factor": 0.5}, "not both"),
    ],
)
def test_settings_that_cannot_be_used_are_refused(arguments: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        RunSettings(**arguments)


@pytest.mark.parametrize("value", ["no", 1, None])
def test_stop_when_solid_must_be_a_bool(value: Any) -> None:
    with pytest.raises(TypeError, match="stop_when_solid"):
        RunSettings(end_time_s=1.0, stop_when_solid=value)


@pytest.mark.parametrize(
    "value",
    [
        OuterConditions(),
        OuterConditions(
            {
                Side.X_MIN: Convection(5.0, 300.0, "fictitious"),
                Side.Y_MIN: SymmetryPlane(),
                Side.Z_MAX: Adiabatic(),
            },
            open_metal=PrescribedTemperature(400.0),
        ),
        FILL,
        RunSettings(end_time_s=2.0, output_times_s=(0.0, 1.0), stop_when_solid=True),
        Thermocouple("a", (0.0, 0.0, 0.0)),
    ],
)
def test_the_inputs_can_be_sent_to_another_process(value: Any) -> None:
    for twin in (pickle.loads(pickle.dumps(value)), copy.deepcopy(value)):
        assert twin == value
        assert hash(twin) == hash(value)
        assert twin.__dict__.keys() == value.__dict__.keys()


def test_the_conditions_of_the_sides_cannot_be_changed_after_a_copy() -> None:
    twin = pickle.loads(pickle.dumps(OuterConditions({Side.X_MIN: Adiabatic()})))
    with pytest.raises(TypeError):
        twin.sides[Side.X_MIN] = PrescribedTemperature(400.0)


def test_the_result_can_be_sent_to_another_process() -> None:
    result = mixed_case(NumpyUpdateStep)
    twin = pickle.loads(pickle.dumps(result))
    assert twin.provenance == result.provenance
    assert twin.warnings == result.warnings
    np.testing.assert_array_equal(twin.solidification_time_s, result.solidification_time_s)


def test_conditions_that_cannot_be_used_are_refused() -> None:
    with pytest.raises(ValueError, match="needs a source"):
        Convection(100.0, 300.0, " ")
    with pytest.raises(ValueError, match="positive"):
        Convection(0.0, 300.0, "fictitious")
    with pytest.raises(ValueError, match="positive"):
        PrescribedTemperature(-5.0)
    with pytest.raises(ValueError, match="pour_temperature_k"):
        InstantFill(math.nan, 300.0)
    with pytest.raises(TypeError, match="real number"):
        InstantFill("1000", 300.0)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="not a condition"):
        OuterConditions({Side.X_MIN: 300.0})  # type: ignore[dict-item]
    with pytest.raises(ValueError, match="three coordinates"):
        Thermocouple("a", (0.0, 0.0))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="needs a name"):
        Thermocouple(" ", (0.0, 0.0, 0.0))


# --- warnings and provenance ----------------------------------------------------------------


def test_a_dry_cast_steel_run_that_finishes_has_only_the_warnings_of_its_inputs() -> None:
    result = small_run(
        alloy(latent=100.0),
        mold("fictitious_sand", entry("moisture_mass_fraction", 0.0)),
        interface(1000.0),
        ids=(METAL, SAND, SAND, SAND),
        settings=RunSettings(end_time_s=60.0),
        outer=OuterConditions(open_metal=Adiabatic()),
    )
    assert quantities(result) == {
        "domain_checks",
        "open_metal_surface_area_m2",
        "outer_mold_temperature_rise_k",  # the sand of a bar reaches the sides at once
        "heated_mold_layer_voxels",  # and its cells are large for so short a time
        "freezing_zone_voxels",  # the alloy freezes at one temperature
        "fictitious_contact.heat_transfer_coefficient_w_per_m2_k",  # low confidence
    }
    assert result.source_keys == ("Fixture2000",)
    assert result.has_warnings


def test_a_property_that_only_decides_about_the_run_brings_its_warnings_and_source() -> None:
    # Moisture of zero switches a warning off, and the liquidus decides whether the pouring
    # temperature is accepted. Neither may do so without a trace when it has no source.
    mushy = {750.0: 1.0, 850.0: 0.0}
    no_source: dict[str, Any] = {"source": "TODO(source)", "confidence": "low"}
    unsourced = small_run(
        alloy(entry("liquidus_temperature_k", 850.0, **no_source), freezing=mushy),
        mold("fictitious_sand", entry("moisture_mass_fraction", 0.0, **no_source)),
        interface(1000.0),
    )
    missing = {w.quantity for w in unsourced.warnings if w.code is WarningCode.MISSING_SOURCE}
    assert missing == {
        "fictitious_alloy.liquidus_temperature_k",
        "fictitious_sand.moisture_mass_fraction",
    }
    assert "sand_moisture_evaporation_heat" not in quantities(unsourced)

    def cited(key: str) -> dict[str, Any]:
        return {"source": {"bibtex_key": key, "page": "1"}}

    sourced = small_run(
        alloy(entry("liquidus_temperature_k", 850.0, **cited("Liquidus2000")), freezing=mushy),
        mold("fictitious_sand", entry("moisture_mass_fraction", 0.0, **cited("Moisture2000"))),
        interface(1000.0),
    )
    assert {"Liquidus2000", "Moisture2000"} <= set(sourced.source_keys)


@pytest.mark.parametrize("source", ["TODO(source)", "unknown"])
def test_the_run_warns_about_what_it_leaves_out(source: str) -> None:
    result = small_run(
        alloy(family="ductile_iron"),
        mold("fictitious_sand", entry("density_kg_per_m3", flat(900.0))),
        mold("fictitious_sleeve"),
        interface(1000.0),
        interface(500.0, "fictitious_sleeve", "fictitious_sleeve_contact"),
        ids=(SAND, METAL, SLEEVE),
        outer=OuterConditions(open_metal=Convection(20.0, MOLD_K, source)),
    )
    assert {
        "solidification_alloy_family",
        "fictitious_sand.density_kg_per_m3",
        "sand_moisture_evaporation_heat",
        "sleeve_reaction_heat",
        "open_metal_surface_area_m2",
        "metal_not_solid_volume_m3",
        "heat_transfer_coefficient_w_per_m2_k",
    } <= quantities(result)
    [unfinished] = [w for w in result.warnings if w.quantity == "metal_not_solid_volume_m3"]
    assert unfinished.value == pytest.approx(1e-6)  # one cell of 1 cm3
    assert np.isnan(result.solidification_time_s).all()


def test_the_warnings_of_the_domain_go_into_the_result() -> None:
    surface = t0.sphere(radius_m=0.009).mesh  # too small for this grid
    lattice = generate_voxel_grid(surface, spacing_m=0.005).grid
    generated = generate_material_domain(
        [DomainBody("ball", MaterialCategory.CASTING, "fictitious_alloy", surface)],
        lattice=lattice,
        sand_material="fictitious_sand",
        sand_thickness_m=0.02,
    )
    assert generated.warnings
    result = simulate_solidification(
        generated,
        by_id(alloy(), mold(), interface(1000.0)),
        initial=FILL,
        settings=RunSettings(end_time_s=1.0),
    )
    assert set(generated.warnings) <= set(result.warnings)
    assert "domain_checks" not in quantities(result)
    assert result.provenance["domain"] == generated.to_provenance()


def ball_in_sand() -> GeneratedMaterialDomain:
    surface = t0.sphere(radius_m=0.02).mesh
    return generate_material_domain(
        [DomainBody("ball", MaterialCategory.CASTING, "fictitious_alloy", surface)],
        lattice=generate_voxel_grid(surface, spacing_m=0.005).grid,
        sand_material="fictitious_sand",
        sand_thickness_m=0.01,
    )


def with_factor(domain: GeneratedMaterialDomain, factor: float) -> GeneratedMaterialDomain:
    """The same factor on every face between metal and mold."""
    ids = domain.domain.material_ids
    metal = ids == METAL
    cells = []
    for axis in range(3):
        differs = np.zeros(ids.shape, dtype=bool)
        differs[tuple(slice(None, -1) if a == axis else slice(None) for a in range(3))] = np.diff(
            metal, axis=axis
        )
        cells.append(np.flatnonzero(differs))
    x, y, z = cells
    fx, fy, fz = (np.full(len(c), factor) for c in cells)
    return replace(
        domain, contact_area=ContactAreaFactors(domain.domain.shape, (x, y, z), (fx, fy, fz))
    )


def freeze(domain: GeneratedMaterialDomain | MaterialDomain, h: float) -> SolidificationResult:
    return simulate_solidification(
        domain,
        by_id(alloy(), mold(), interface(h)),
        initial=FILL,
        settings=RunSettings(end_time_s=1e5, stop_when_solid=True),
        outer=OuterConditions(open_metal=Adiabatic()),
    )


def test_a_contact_area_factor_multiplies_the_heat_transfer_coefficient() -> None:
    domain = ball_in_sand()
    half = freeze(with_factor(domain, 0.5), 400.0)
    np.testing.assert_array_equal(
        half.solidification_time_s, freeze(with_factor(domain, 1.0), 200.0).solidification_time_s
    )
    assert half.time_step.limit_s == freeze(with_factor(domain, 1.0), 200.0).time_step.limit_s
    assert half.provenance["domain"]["generation"]["contact_area"]["smallest_factor"] == 0.5


def test_the_factors_of_the_domain_make_a_ball_freeze_later() -> None:
    domain = ball_in_sand()
    corrected = float(np.nanmax(freeze(domain, 100.0).solidification_time_s))
    plain = float(
        np.nanmax(freeze(replace(domain, contact_area=None), 100.0).solidification_time_s)
    )
    # The faces have 1.55 times the area of the ball, and the poor contact sets the time.
    assert 1.3 < corrected / plain < 1.55


def test_the_heat_through_a_face_with_a_factor_by_hand() -> None:
    # Two cells of 10 mm, metal and sand: the contact 1 / (f h) between two half cells d / k.
    domain = bar([METAL, SAND])
    setup = set_up_run(
        domain,
        by_id(alloy(), mold(), interface(100.0)),
        FILL,
        OuterConditions(open_metal=Adiabatic()),
        contact_area=ContactAreaFactors(
            (2, 1, 1),
            (np.array([0]), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)),
            (np.array([0.8]), np.zeros(0), np.zeros(0)),
        ),
    )
    resistance = 2 * 0.005 / CONDUCTIVITY + 1.0 / (0.8 * 100.0)
    assert step_limit(setup.problem).time_step_s == pytest.approx(0.01 * CAPACITY * resistance)
    old = ThermalState.empty((2, 1, 1))
    for number, enthalpy in setup.initial_enthalpy_j_per_m3.items():
        old.enthalpy_j_per_m3[domain.material_ids == number] = enthalpy
        old.temperature_k[domain.material_ids == number] = setup.initial_temperature_k[number]
    for step in (NumpyUpdateStep(setup.problem), NativeUpdateStep(setup.problem)):
        new = ThermalState.empty((2, 1, 1))
        step.advance(old, new, 0.1)
        gained = (new.enthalpy_j_per_m3 - old.enthalpy_j_per_m3).reshape(-1)
        expected = 0.1 * (POUR_K - MOLD_K) / resistance / 0.01
        assert gained == pytest.approx([-expected, expected])


def test_the_result_says_whether_the_contact_area_was_corrected() -> None:
    domain = ball_in_sand()
    for given, corrected in (
        (domain, True),
        (replace(domain, contact_area=None), False),
        (domain.domain, False),
    ):
        result = freeze(given, 100.0)
        about_faces = [text for text in result.assumptions if "staircases" in text]
        assert about_faces == [CONTACT_AREA_ASSUMPTIONS[corrected]]


def test_factors_of_another_grid_are_refused() -> None:
    domain = ball_in_sand()
    other = replace(domain, domain=box((3, 3, 3), 2))
    with pytest.raises(ValueError, match="contact area factors are for a grid of"):
        freeze(other, 400.0)


def test_the_provenance_is_json_and_holds_the_inputs() -> None:
    result = mixed_case(NumpyUpdateStep)
    record = json.loads(json.dumps(result.provenance, allow_nan=False))
    assert record["initial"]["pour_temperature_k"] == POUR_K
    assert record["outer"]["sides"]["y_min"]["environment_temperature_k"] == 290.0
    assert record["settings"]["output_times_s"] == [0.0, 0.77, 2.0]
    assert record["time_step"]["safety_factor"] == DEFAULT_SAFETY_FACTOR
    assert record["time_step"]["step_count"] == result.time_step.step_count
    assert [m["id"] for m in record["materials"]] == [
        "fictitious_alloy",
        "fictitious_chill",
        "fictitious_chill_contact",
        "fictitious_contact",
        "fictitious_sand",
    ]
    [contact] = record["materials"][3]["entries"]
    assert (contact["value"], contact["layer"]) == (800.0, "public")
    assert len(record["warnings"]) == len(result.warnings)
    assert record["assumptions"] == list(result.assumptions)


def test_a_missing_package_version_does_not_cost_the_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A bundled application may come without the metadata of the packages in it.
    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    assert small_run().provenance["solver"]["package_version"] == "unknown"


def test_the_result_arrays_are_read_only() -> None:
    result = small_run()
    for array in (result.solidification_time_s, result.outputs[-1].temperature_k):
        with pytest.raises(ValueError, match="read-only"):
            array[0, 0, 0] = 0.0


# The liquidus time of an alloy that freezes at one temperature (issue #2494)


def _isothermal_block(c_p: float, cells: int = 7) -> SolidificationResult:
    """A cube of metal cells of 5 mm in sand. Fictitious materials."""
    ids = box((cells, cells, cells), 3).material_ids
    return simulate_solidification(
        grid(ids, (0.005, 0.005, 0.005)),
        by_id(
            alloy(latent=250e3, c_p=c_p),
            mold(k=1.0, c_p=1000.0),
            interface(500.0),
        ),
        initial=FILL,
        settings=RunSettings(end_time_s=800.0, stop_when_solid=True),
    )


def test_a_small_change_of_the_specific_heat_changes_the_time_little() -> None:
    # c_p grows in steps of 1 %, and with it the superheat, which is a small part of the heat of
    # the metal. Rounding made some of the times jump by 13 %.
    runs = [_isothermal_block(100.0 + step) for step in range(9)]
    for one, other in pairwise(runs):
        change = np.abs(other.liquidus_time_s / one.liquidus_time_s - 1.0)
        assert np.nanmax(change) < 0.03


def test_an_inner_cell_begins_to_freeze_when_a_neighbor_is_solid() -> None:
    # Between neighbors at the melting temperature a cell can give off no heat. The first one
    # that lets it is a neighbor that is fully solid and cools below that temperature.
    result = _isothermal_block(107.0)
    middle = 3 + 3
    solid = result.solidification_time_s
    first_neighbor_s = min(
        solid[middle + 1, middle, middle],
        solid[middle, middle + 1, middle],
        solid[middle, middle, middle + 1],
    )
    began_s = result.liquidus_time_s[middle, middle, middle]
    assert first_neighbor_s <= began_s <= solid[middle, middle, middle]
    assert began_s == pytest.approx(first_neighbor_s, rel=0.01)


def test_a_cell_next_to_the_sand_begins_when_its_superheat_is_gone() -> None:
    # One metal cell in sand: no inner cell, so the time is that of the superheat alone, and the
    # share of the latent heat that must be gone first does not show.
    result = _isothermal_block(100.0, cells=1)
    assert 0.0 < result.liquidus_time_s[3, 3, 3] < 0.1 * result.solidification_time_s[3, 3, 3]
