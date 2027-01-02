"""Tests of the solidification workflow: project or mesh in, times and warnings out (ADR 0014).

Every material and value here is fictitious, chosen so that the results can be worked out by
hand. None of it is real material data and none of it may be copied into data/materials.

Unless a test says otherwise the alloy has C = rho*c_p = 1e5 J/(m3*K), k = 10 W/(m*K) and
rho*L = 5e7 J/m3, is poured at 1000 K and freezes at 800 K; the sand starts at 300 K.
"""

import hashlib
import json
import math
import pickle
import re
import shutil
import time
import tracemalloc
from collections.abc import Iterable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, ClassVar, cast
from unittest.mock import patch

import h5py
import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.core.constants import Confidence
from mrfoundry.core.materials import (
    AlloyFamily,
    Layer,
    Material,
    MaterialRegistry,
    ResolvedEntry,
    ResolvedMaterial,
)
from mrfoundry.core.profile import (
    Profile,
    ProfileQuery,
    ProfileResolver,
    ProjectOverride,
    load_profile,
)
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry import ImportWarning, ImportWarningCode, t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader, SurfaceMeshReadResult
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import (
    DomainBody,
    MaterialCategory,
    MaterialDomain,
    generate,
    generate_material_domain,
    generate_voxel_grid,
    material_domain,
    voxelization,
)
from mrfoundry.mesh.errors import CellLimitError
from mrfoundry.mesh.narrow_places import NARROW_PLACE_QUANTITY, PLACE_RESOLVED
from mrfoundry.mesh.resolution import (
    EXPLICIT_INPUT_ADVICE,
    EXPLICIT_WALL_ADVICE,
    MIN_VOXELS_ACROSS_WALL,
    SECTION_RESOLVED,
)
from mrfoundry.project import (
    AnalysisWarning,
    MoldOrientation,
    ProvenanceStep,
    load_project,
    save_project,
)
from mrfoundry.solid import (
    Adiabatic,
    ConductionProblem,
    Convection,
    EvaluationTemperature,
    InstantFill,
    LiquidRegions,
    NativeUpdateStep,
    Niyama,
    NumpyUpdateStep,
    ObservedRun,
    ObservedStep,
    ObserverReport,
    OuterConditions,
    PrescribedTemperature,
    RunSettings,
    Side,
    SolidificationResult,
    SymmetryPlane,
    ThermalState,
    Thermocouple,
    UpdateStep,
    UpdateStepFactory,
    load_solidification_result,
    save_solidification_result,
    save_xdmf_description,
    simulate_solidification,
)
from mrfoundry.solid.cell_box import BoxHeat, CellBox, SplitStep
from mrfoundry.solid.liquid_regions import OPEN_REGIONS_QUANTITY
from mrfoundry.solid.long_steps import LongStepPlan, plan_long_steps
from mrfoundry.solid.niyama import NIYAMA_TEMPERATURE_QUANTITY
from mrfoundry.solid.solver import METAL_CONTENTS_ASSUMPTION
from mrfoundry.workflow import (
    RISER_COMPARISON_LIMITS,
    STAGE_GRID_GENERATION,
    STAGE_MATERIAL_DOMAIN,
    STAGE_MODEL_IMPORT,
    STAGE_RUN_ESTIMATE,
    STAGE_SOLIDIFICATION,
    BodyRole,
    BodyTimes,
    EstimatedObserver,
    MissingInputsError,
    MoldAssemblyBody,
    ObserverFailedError,
    PreparedSolidification,
    RunEstimate,
    RunLimits,
    RunProgress,
    RunRefusedError,
    SolidificationInputs,
    SolidificationOrder,
    SolidificationRun,
    SourcedValue,
    check_hot_spots,
    compare_risers_with_casting,
    create_project_from_import,
    import_casting_model,
    prepare_solidification,
    run_solidification,
    save_solidification_run,
    solidification,
)
from mrfoundry.workflow import solidification as module
from mrfoundry.workflow.distance_analysis import (
    ANALYSIS_GRID_CELLS,
    _rule_warning,
    analyze_casting_model,
)
from mrfoundry.workflow.solidification import (
    MOLD_HEIGHT_QUANTITY,
    MOLD_TEMPERATURE_PARAMETER,
    OBSERVER_FAILED_QUANTITY,
    POUR_TEMPERATURE_PARAMETER,
    PROFILE_MATERIALS_QUANTITY,
    SEPARATE_CASTINGS_QUANTITY,
    SEPARATE_RISERS_QUANTITY,
    SYMMETRY_PLANE_QUANTITY,
    UNCUT_CASTING_QUANTITY,
    _separate_bodies_warnings,
    _shown_height_m,
    _step_count,
)

REPO = Path(__file__).parents[3]
STL_ONLY = ReaderRegistry([StlReader()])
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
MM_PER_M = 1000.0

ALLOY, SAND = "fictitious_alloy", "fictitious_sand"
POUR = SourcedValue(1000.0, ("FakePour2000",))
MOLD = SourcedValue(300.0, ("FakeMold2000",))
CUBE = t0.cube(0.04)
PLATE = t0.plate(0.02, 0.1, 0.1)
SPACING_M = 0.01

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


def entry(prop: str, value: float | dict[float, float], **extra: Any) -> dict[str, Any]:
    unit = UNITS[prop]
    common = {
        "property": prop,
        "unit": unit,
        "description": "Fictitious.",
        # The format caps the confidence of a contact coefficient.
        "confidence": "low" if prop.startswith("heat_transfer") else "medium",
        "origin": "literature",
        "source": {"bibtex_key": "Fixture2000", "page": "1"},
        **extra,
    }
    if isinstance(value, dict):
        return {**common, "temperature_k": list(value), "values": list(value.values())}
    return {**common, "value": value, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}


def flat(value: float) -> dict[float, float]:
    return {200.0: value, 2500.0: value}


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


def alloy(
    name: str = ALLOY,
    *extra: dict[str, Any],
    without: str | None = None,
    melting_k: float = 800.0,
    latent_heat_j_per_kg: float = 5e4,
    family: str = "cast_steel",
) -> ResolvedMaterial:
    entries = [
        entry("density_solid_kg_per_m3", 1000.0, at_temperature_k=300.0),
        entry("specific_heat_j_per_kg_k", flat(100.0)),
        entry("thermal_conductivity_w_per_m_k", flat(10.0)),
        entry("latent_heat_j_per_kg", latent_heat_j_per_kg),
        entry("melting_temperature_k", melting_k),
        *extra,
    ]
    return material(
        name,
        [e for e in entries if e["property"] != without],
        kind="alloy",
        family=family,
        thermal_model="cp_latent",
    )


def mold(
    name: str = SAND,
    *extra: dict[str, Any],
    c_p: float = 100.0,
    without: str | None = None,
) -> ResolvedMaterial:
    entries = [
        entry("density_solid_kg_per_m3", 1000.0, at_temperature_k=300.0),
        entry("specific_heat_j_per_kg_k", flat(c_p)),
        entry("thermal_conductivity_w_per_m_k", flat(10.0)),
        *extra,
    ]
    return material(name, [e for e in entries if e["property"] != without], kind="mold")


def contact(h: float, mold_id: str = SAND, alloy_id: str = ALLOY) -> ResolvedMaterial:
    return material(
        f"contact_{mold_id}",
        [entry("heat_transfer_coefficient_w_per_m2_k", h)],
        kind="interface",
        alloy_id=alloy_id,
        mold_id=mold_id,
    )


def by_id(*materials: ResolvedMaterial) -> dict[str, ResolvedMaterial]:
    return {m.id: m for m in materials}


def tabulated(without: str | None = None) -> ResolvedMaterial:
    """The alloy with its heat as h(T): the latent heat is released from 850 down to 750 K."""
    entries = [
        entry("density_solid_kg_per_m3", 1000.0, at_temperature_k=300.0),
        entry("thermal_conductivity_w_per_m_k", flat(10.0)),
        entry("enthalpy_j_per_kg", {200.0: 0.0, 750.0: 55e3, 850.0: 115e3, 2500.0: 280e3}),
        entry("liquidus_temperature_k", 850.0),
        entry("solidus_temperature_k", 750.0),
    ]
    return material(
        ALLOY,
        [e for e in entries if e["property"] != without],
        kind="alloy",
        family="cast_steel",
        thermal_model="enthalpy",
        reference_temperature_k=200.0,
    )


MATERIALS = by_id(alloy(), mold(), contact(1000.0))


def inputs(**changes: Any) -> SolidificationInputs:
    given: dict[str, Any] = {
        "settings": RunSettings(end_time_s=1.0),
        "alloy_id": ALLOY,
        "sand_material": SAND,
        "pour_temperature_k": POUR,
        "mold_temperature_k": MOLD,
        "sand_thickness_m": 0.02,
        "materials": MATERIALS,
        "spacing_m": SPACING_M,
    }
    return SolidificationInputs(**{**given, **changes})


def box(low: tuple[float, float, float], high: tuple[float, float, float]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh([(low, high)])
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def on_cube(
    name: str, role: BodyRole, material_id: str | None = None, height_m: float = 0.02
) -> MoldAssemblyBody:
    """A block on the whole top face of the cube."""
    low, high = CUBE.mesh.bounds_m
    mesh = box((low[0], low[1], high[2]), (high[0], high[1], high[2] + height_m))
    return MoldAssemblyBody(name, role, mesh, material_id)


def project_of(solid: t0.T0Solid, folder: Path, alloy_id: str | None = None) -> Path:
    stl, path = folder / "casting.stl", folder / "casting.mrcast"
    mesh = solid.mesh.to_trimesh()
    mesh.vertices = mesh.vertices * MM_PER_M
    mesh.export(stl, file_type="stl")
    create_project_from_import(
        import_casting_model(stl, "mm", registry=STL_ONLY, now=NOW), path, now=NOW
    )
    if alloy_id is not None:
        loaded = load_project(path)
        project = loaded.project.model_copy(update={"alloy_id": alloy_id})
        save_project(project, path, loaded.files, provenance=loaded.provenance)
    return path


def quantities(run: SolidificationRun) -> set[str | None]:
    return {warning.quantity for warning in run.warnings}


# --- end to end ---------------------------------------------------------------------------


@pytest.mark.parametrize("solid", [CUBE, PLATE], ids=["cube", "plate"])
def test_a_project_freezes_in_the_time_calculated_by_hand(
    solid: t0.T0Solid, tmp_path: Path
) -> None:
    # The contact h = 1 W/(m2*K) resists far more than the metal: over the 0.05 m from the middle
    # of the plate to its edge h*x/k is 0.005. The sand holds so much heat (C = 1e8 J/(m3*K)) that
    # it stays at 300 K within 1 K. So the metal cools as one lump. Per area of its surface it
    # holds M = V/A times the heat of 1 m3: cooling from 1000 to 800 K takes C*M/h * ln(700/500),
    # freezing at 800 K takes rho*L*M / (h * 500 K).
    # The small resistances left out can only make the run longer. Measured: 0.5 % for the cube
    # and 1.9 % for the plate, and 0.3 % and 1.1 % with half the h, so they vanish with h.
    modulus_m = solid.volume_m3 / solid.area_m2
    by_hand_s = modulus_m / 1.0 * (1e5 * math.log(700.0 / 500.0) + 5e7 / 500.0)
    path = project_of(solid, tmp_path)
    before = path.read_bytes()

    run = run_solidification(
        path,
        inputs(
            settings=RunSettings(end_time_s=2.0 * by_hand_s, stop_when_solid=True),
            sand_thickness_m=0.01,
            materials=by_id(alloy(), mold(c_p=1e5), contact(1.0)),
        ),
        registry=STL_ONLY,
        now=NOW,
    )

    (region,) = run.regions
    assert region.category is MaterialCategory.CASTING
    assert region.volume_m3 == pytest.approx(solid.volume_m3, rel=1e-9)
    assert region.unfinished_volume_m3 == 0.0
    assert region.last_solidification_time_s is not None
    assert by_hand_s < region.last_solidification_time_s < 1.025 * by_hand_s
    assert path.read_bytes() == before


def test_the_run_is_that_of_the_solver_called_directly() -> None:
    settings = RunSettings(end_time_s=3.0, output_times_s=(1.0,))
    riser = on_cube("riser 1", BodyRole.RISER)
    core = on_cube("core 1", BodyRole.CORE, "fictitious_core", height_m=0.01)
    low, high = core.surface_mesh.bounds_m
    core = MoldAssemblyBody(
        "core 1",
        BodyRole.CORE,
        box((high[0], low[1], 0.0), (high[0] + 0.01, high[1], 0.02)),
        "fictitious_core",
    )
    materials = by_id(
        *MATERIALS.values(), mold("fictitious_core", c_p=200.0), contact(500.0, "fictitious_core")
    )

    run = run_solidification(
        CUBE.mesh, inputs(settings=settings, bodies=(riser, core), materials=materials)
    )

    domain = generate_material_domain(
        [
            DomainBody("casting", MaterialCategory.CASTING, ALLOY, CUBE.mesh),
            DomainBody("riser 1", MaterialCategory.RISER, ALLOY, riser.surface_mesh),
            DomainBody("core 1", MaterialCategory.SAND, "fictitious_core", core.surface_mesh),
        ],
        generate_voxel_grid(CUBE.mesh, SPACING_M).grid,
        sand_thickness_m=0.02,
        sand_material=SAND,
    )
    direct = simulate_solidification(
        domain, materials, initial=InstantFill(1000.0, 300.0), settings=settings
    )
    np.testing.assert_array_equal(run.result.domain.material_ids, direct.domain.material_ids)
    np.testing.assert_array_equal(run.result.solidification_time_s, direct.solidification_time_s)
    np.testing.assert_array_equal(
        run.result.outputs[-1].temperature_k, direct.outputs[-1].temperature_k
    )
    assert run.result.time_step == direct.time_step
    assert [r.category for r in run.regions] == [MaterialCategory.CASTING, MaterialCategory.RISER]


def test_the_regions_tell_a_riser_that_freezes_after_the_casting() -> None:
    # A riser three times as high as the casting under it, of the same section.
    casting = box((0.0, 0.0, 0.0), (0.04, 0.04, 0.02))
    riser = MoldAssemblyBody("riser", BodyRole.RISER, box((0.0, 0.0, 0.02), (0.04, 0.04, 0.08)))
    run = run_solidification(
        casting,
        inputs(settings=RunSettings(end_time_s=200.0, stop_when_solid=True), bodies=(riser,)),
    )
    first, second = run.regions
    times = run.result.solidification_time_s
    assert second.category is MaterialCategory.RISER
    assert second.volume_m3 == pytest.approx(3.0 * first.volume_m3)
    assert first.last_solidification_time_s is not None
    assert second.last_solidification_time_s == np.nanmax(times)
    assert first.last_solidification_time_s < np.nanmax(times)


# --- the time of each body ------------------------------------------------------------------


def riser(name: str, x_m: float, edge_m: float, z_m: float = 0.02) -> MoldAssemblyBody:
    """A cube on the plate below, 2.5 mm from its long side."""
    low = (x_m, 0.0025, z_m)
    high = (x_m + edge_m, 0.0025 + edge_m, z_m + edge_m)
    return MoldAssemblyBody(name, BodyRole.RISER, box(low, high))


def plate_run(*bodies: MoldAssemblyBody, **changes: Any) -> SolidificationRun:
    """A plate of 120 x 40 x 20 mm with these bodies, in voxels of 2.5 mm."""
    given = {
        "settings": RunSettings(end_time_s=60.0, stop_when_solid=True),
        "spacing_m": 0.0025,
        "bodies": bodies,
    }
    return run_solidification(box((0.0, 0.0, 0.0), (0.12, 0.04, 0.02)), inputs(**given | changes))


def assert_adds_up(run: SolidificationRun) -> None:
    """The bodies of each category have its volume and its last time, as ``regions`` gives them."""
    for region in run.regions:
        bodies = [body for body in run.bodies if body.category is region.category]
        assert sum(b.volume_m3 for b in bodies) == pytest.approx(region.volume_m3)
        assert sum(b.unfinished_volume_m3 for b in bodies) == pytest.approx(
            region.unfinished_volume_m3
        )
        times = [b.last_solidification_time_s for b in bodies if b.volume_m3 > 0.0]
        if region.last_solidification_time_s is None:
            assert None in times
        else:
            assert max(t for t in times if t is not None) == region.last_solidification_time_s
    assert {body.category for body in run.bodies if body.volume_m3 > 0.0} == {
        region.category for region in run.regions
    }


def last_time_in_box_s(
    run: SolidificationRun, low: tuple[float, float, float], high: tuple[float, float, float]
) -> float:
    """The latest time of the cells with their center in a box, found by coordinates alone."""
    domain = run.result.domain
    inside = np.ones(domain.shape, dtype=bool)
    for axis in range(3):
        centers = domain.origin_m[axis] + (np.arange(domain.shape[axis]) + 0.5) * 0.0025
        shape = [1, 1, 1]
        shape[axis] = -1
        inside &= ((centers > low[axis]) & (centers < high[axis])).reshape(shape)
    return float(np.max(run.result.solidification_time_s[inside]))


def test_each_riser_has_its_own_time_in_any_order_of_the_bodies() -> None:
    # The large riser hides that the small one freezes much earlier.
    large, small = riser("large", 0.005, 0.035), riser("small", 0.09, 0.02)
    found = []
    for bodies in ((large, small), (small, large)):
        run = plate_run(*bodies)
        assert [body.name for body in run.bodies] == ["casting", *(body.name for body in bodies)]
        assert_adds_up(run)
        by_name = {body.name: body for body in run.bodies}
        for name, x, edge in (("large", 0.005, 0.035), ("small", 0.09, 0.02)):
            body = by_name[name]
            assert body.category is MaterialCategory.RISER
            assert body.volume_m3 == pytest.approx(edge**3)
            assert body.unfinished_volume_m3 == 0.0
            low, high = (x, 0.0025, 0.02), (x + edge, 0.0025 + edge, 0.02 + edge)
            assert body.last_solidification_time_s == last_time_in_box_s(run, low, high)
        casting = by_name["casting"]
        assert casting.category is MaterialCategory.CASTING
        assert casting.volume_m3 == pytest.approx(0.12 * 0.04 * 0.02)
        times = [by_name[n].last_solidification_time_s for n in ("small", "casting", "large")]
        assert times[0] is not None
        assert times[1] is not None
        assert times[2] is not None
        assert 1.5 * times[0] < times[1] < times[2]
        found.append(times)
    assert found[0] == found[1]


def test_a_run_and_its_file_tell_which_riser_is_solid_first(tmp_path: Path) -> None:
    run = plate_run(riser("large", 0.005, 0.035), riser("small", 0.09, 0.02))
    large, small = compared = compare_risers_with_casting(run.bodies, run.result.end_time_s)
    assert (large.name, large.order) == ("large", SolidificationOrder.AFTER)
    assert (small.name, small.order) == ("small", SolidificationOrder.BEFORE)
    assert large.solid_after_casting_s is not None
    assert small.solid_after_casting_s is not None
    assert small.solid_after_casting_s < 0.0 < large.solid_after_casting_s
    loaded = saved(run, tmp_path)
    assert loaded.workflow_provenance is not None
    bodies = [BodyTimes(**body) for body in loaded.workflow_provenance["bodies"]]
    assert compare_risers_with_casting(bodies, loaded.end_time_s) == compared


CASTING_BODY, RISER_BODY = MaterialCategory.CASTING, MaterialCategory.RISER


def solid_at(category: MaterialCategory, name: str, time_s: float | None) -> BodyTimes:
    return BodyTimes(name, category, 1e-3, time_s, 1e-4 if time_s is None else 0.0)


def orders(bodies: Iterable[BodyTimes]) -> dict[str, tuple[str, float | None]]:
    return {
        c.name: (c.order.value, c.solid_after_casting_s)
        for c in compare_risers_with_casting(bodies, 1000.0)
    }


def test_risers_are_compared_with_the_last_cell_of_the_whole_casting() -> None:
    bodies = [
        solid_at(RISER_BODY, "a", 130.0),
        solid_at(CASTING_BODY, "casting", 80.0),
        solid_at(CASTING_BODY, "boss", 100.0),
        BodyTimes("hidden", CASTING_BODY, 0.0, None, 0.0),  # no cell, so no part of the casting
        solid_at(MaterialCategory.GATING, "gating", 900.0),
        solid_at(RISER_BODY, "b", 90.0),
        solid_at(RISER_BODY, "c", 100.0),
        solid_at(RISER_BODY, "d", None),
        BodyTimes("e", RISER_BODY, 0.0, None, 0.0),
    ]
    assert orders(bodies) == {
        "a": ("after", 30.0),
        "b": ("before", -10.0),
        "c": ("same", 0.0),
        "d": ("after", None),  # not solid at the end, but the casting was
        "e": ("unknown", None),
    }
    # One part of the casting was not solid at the end, so every riser that was is first.
    bodies[1] = solid_at(CASTING_BODY, "casting", None)
    assert orders(bodies) == {
        "a": ("before", None),
        "b": ("before", None),
        "c": ("before", None),
        "d": ("unknown", None),
        "e": ("unknown", None),
    }
    assert orders(bodies[:1]) == {"a": ("unknown", None)}
    assert orders([]) == {}


@pytest.mark.parametrize(
    ("riser_s", "casting_s", "text"),
    [
        (1334.5, 100.0, "solid 1230 s after the last voxel of the casting (riser 1330 s, casting"),
        (2.521, 5.2571, "solid 2.74 s before the last voxel of the casting (riser 2.52 s, casting"),
        (597.3, 600.0, "solid 2.7 s before the last voxel of the casting (riser 597 s, casting 60"),
        (9.0, 9.0, "solid at the same time as the last voxel of the casting (riser 9 s, casting 9"),
        (None, 400.0, "solid after the casting, by more than 1600 s. The last voxel of the cas"),
        (500.0, None, "solid before the casting, by more than 1500 s. The riser was solid at 500"),
        # 99.96 s and 1239 s: rounded to the nearest, "more than" would be false.
        (None, 1900.04, "solid after the casting, by more than 99.9 s. The last voxel"),
        (761.0, None, "solid before the casting, by more than 1230 s. The riser was"),
        (2000.0, None, "solid before the casting. The riser was solid at 2000 s, and part"),
        (None, None, "not known whether it or the casting was solid first"),
    ],
)
def test_the_comparison_reads_as_plain_times(
    riser_s: float | None, casting_s: float | None, text: str
) -> None:
    bodies = [solid_at(CASTING_BODY, "casting", casting_s), solid_at(RISER_BODY, "x", riser_s)]
    (comparison,) = compare_risers_with_casting(bodies, 2000.0)
    assert comparison.describe().startswith(f"Riser 'x': {text}")


def test_the_comparison_names_the_end_of_a_run_that_ended_early() -> None:
    bodies = [solid_at(RISER_BODY, "x", None), solid_at(CASTING_BODY, "casting", 400.0)]
    assert compare_risers_with_casting(bodies, 2000.0)[0].describe() == (
        "Riser 'x': solid after the casting, by more than 1600 s. The last voxel of the casting "
        "was solid at 400 s, and part of the riser was not solid at the end of the run (2000 s)."
    )
    bodies = [solid_at(RISER_BODY, "x", 500.0), solid_at(CASTING_BODY, "casting", None)]
    assert compare_risers_with_casting(bodies, 2000.0)[0].describe() == (
        "Riser 'x': solid before the casting, by more than 1500 s. The riser was solid at 500 s, "
        "and part of the casting was not solid at the end of the run (2000 s)."
    )


@pytest.mark.parametrize(
    ("riser_s", "casting_s", "text"),
    [
        (1.2718, 6.2622, "was solid after 1.272 s, before the casting (6.262 s): from then on it "),
        # Four digits would give the same time twice.
        (
            597.312,
            597.334,
            "was solid after 597.31 s, before the casting (597.33 s): from then on it",
        ),
        (1234.0, 5678.0, "was solid after 1234 s, before the casting (5678 s): from then on it"),
        (
            500.0,
            None,
            "was solid after 500 s, before the casting (part of it not solid at the end of the "
            "run, 2000 s): from then on it feeds nothing",
        ),
        # Close to the end of the run, the two times are told apart too.
        (
            1999.96,
            None,
            "was solid after 1999.96 s, before the casting (part of it not solid at the end of the "
            "run, 2000 s): from then on it feeds nothing",
        ),
        (9.0, 9.0, None),
        # Equal bodies in a symmetric mold: the calculation rounds them differently.
        (7.432411323148103, 7.432411323148104, None),
        (7.0, 6.0, None),
        (None, 6.0, None),
        (None, None, None),
    ],
)
def test_a_riser_that_is_solid_before_the_casting_has_a_line(
    riser_s: float | None, casting_s: float | None, text: str | None
) -> None:
    bodies = [solid_at(CASTING_BODY, "casting", casting_s), solid_at(RISER_BODY, "x", riser_s)]
    (comparison,) = compare_risers_with_casting(bodies, 2000.0)
    line = comparison.describe_early()
    more = comparison.describe_early(separate_castings=True)
    if text is None:
        assert line is None
        assert more is None
    else:
        assert line is not None
        assert line.startswith(f"riser 'x' {text}")
        assert line.endswith("from then on it feeds nothing")
        assert more == (
            f"{line}. The casting model holds separate bodies, and the riser is compared with all "
            "of them together: the casting that this riser feeds may have been solid first"
        )


def test_the_limits_of_the_comparison_say_what_it_does_not_cover() -> None:
    for said in (
        "whole casting, not with the part",
        "can come from the voxel grid alone",
        "repeat the run with a smaller voxel",
        "can still have melted again later",
        "does not check the riser necks, the feeding distance or centerline porosity",
        "does not show that a riser feeds",
    ):
        assert said in RISER_COMPARISON_LIMITS


def test_the_example_of_the_issue_gives_its_times() -> None:
    # Issue #2569, everything fictitious. Its times were found by coordinates in the result of a
    # run without `bodies`. The grid is coarse for this sand: they check the bookkeeping only.
    sand = material(
        SAND,
        [
            entry("density_solid_kg_per_m3", 1000.0, at_temperature_k=300.0),
            entry("specific_heat_j_per_kg_k", flat(1000.0)),
            entry("thermal_conductivity_w_per_m_k", flat(1.0)),
        ],
        kind="mold",
    )
    small = MoldAssemblyBody(
        "small riser", BodyRole.RISER, box((0.01, 0.01, 0.02), (0.03, 0.03, 0.04))
    )
    large = MoldAssemblyBody(
        "large riser", BodyRole.RISER, box((0.075, 0.0025, 0.02), (0.11, 0.0375, 0.055))
    )
    for bodies in ((small, large), (large, small)):
        run = plate_run(*bodies, materials=by_id(alloy(), sand, contact(1000.0)))
        assert run.result.domain.shape == (64, 32, 38)
        times = {body.name: body.last_solidification_time_s for body in run.bodies}
        assert times == {
            "casting": pytest.approx(5.990, abs=5e-4),
            "small riser": pytest.approx(2.931, abs=5e-4),
            "large riser": pytest.approx(6.062, abs=5e-4),
        }
        assert_adds_up(run)


def test_one_body_has_the_time_of_its_region() -> None:
    run = run_solidification(
        CUBE.mesh, inputs(settings=RunSettings(end_time_s=200.0, stop_when_solid=True))
    )
    (region,), (body,) = run.regions, run.bodies
    assert run.domain.body_ids is None
    assert (body.name, body.category) == ("casting", MaterialCategory.CASTING)
    assert body.volume_m3 == region.volume_m3 == pytest.approx(0.04**3)
    assert body.last_solidification_time_s == region.last_solidification_time_s
    assert body.last_solidification_time_s == np.nanmax(run.result.solidification_time_s)


def test_a_shared_cell_counts_for_the_body_that_got_it() -> None:
    # Risers of 8 x 8 x 8 voxels that share 4 x 8 x 8 of them: the one given first has them all.
    a, b = riser("a", 0.02, 0.02), riser("b", 0.03, 0.02)
    whole = 0.02**3
    for bodies in ((a, b), (b, a)):
        run = plate_run(*bodies)
        assert_adds_up(run)
        assert [body.volume_m3 for body in run.bodies[1:]] == pytest.approx([whole, whole / 2])


def test_a_body_without_a_cell_has_no_time_and_a_warning() -> None:
    # It lies inside the plate, which gets all of its cells.
    run = plate_run(riser("hidden", 0.02, 0.01, z_m=0.005), riser("riser", 0.06, 0.02))
    _, hidden, seen = run.bodies
    assert (hidden.name, hidden.volume_m3, hidden.unfinished_volume_m3) == ("hidden", 0.0, 0.0)
    assert hidden.last_solidification_time_s is None
    assert seen.last_solidification_time_s is not None
    assert_adds_up(run)
    assert any("'hidden'" in w.message and "no cell" in w.message for w in run.warnings)


def test_a_body_that_is_not_solid_at_the_end_has_no_time_and_the_other_has() -> None:
    large, small = riser("large", 0.005, 0.035), riser("small", 0.09, 0.02)
    full = {body.name: body for body in plate_run(large, small).bodies}
    small_s, casting_s = (full[n].last_solidification_time_s for n in ("small", "casting"))
    assert small_s is not None
    assert casting_s is not None
    end_s = (small_s + casting_s) / 2
    run = plate_run(large, small, settings=RunSettings(end_time_s=end_s))
    assert_adds_up(run)
    by_name = {body.name: body for body in run.bodies}
    assert by_name["small"].last_solidification_time_s == pytest.approx(small_s, rel=0.01)
    assert by_name["small"].unfinished_volume_m3 == 0.0
    for name in ("casting", "large"):
        assert by_name[name].last_solidification_time_s is None
        assert 0.0 < by_name[name].unfinished_volume_m3 < by_name[name].volume_m3


def test_half_a_riser_on_half_a_casting_has_the_time_of_the_whole() -> None:
    settings = RunSettings(end_time_s=60.0, stop_when_solid=True, time_step_s=0.005)

    def run_from(low_m: float, **changes: Any) -> SolidificationRun:
        def part(name: str, half_m: float, height_m: float) -> MoldAssemblyBody:
            low = (max(low_m, -half_m), -half_m, 0.02)
            return MoldAssemblyBody(
                name, BodyRole.RISER, box(low, (half_m, half_m, 0.02 + height_m))
            )

        casting = box((low_m, -0.02, 0.0), (0.04, 0.02, 0.02))
        bodies = (part("riser", 0.01, 0.03),)
        given = {"settings": settings, "spacing_m": 0.005, "bodies": bodies}
        return run_solidification(casting, inputs(**given | changes))

    whole, half = run_from(-0.04), run_from(0.0, **_cut(Side.X_MIN))
    assert_adds_up(half)
    for one, two in zip(half.bodies, whole.bodies, strict=True):
        assert one.volume_m3 == pytest.approx(two.volume_m3 / 2)
        assert two.last_solidification_time_s is not None
        assert one.last_solidification_time_s == pytest.approx(two.last_solidification_time_s)


def test_metal_that_is_not_solid_at_the_end_has_no_last_time() -> None:
    run = run_solidification(CUBE.mesh, inputs())
    (region,) = run.regions
    assert region.last_solidification_time_s is None
    assert 0.0 < region.unfinished_volume_m3 <= region.volume_m3
    assert "metal_not_solid_volume_m3" in quantities(run)


def joined(name: str, role: BodyRole, *meshes: SurfaceMesh) -> MoldAssemblyBody:
    """One body with the surfaces of all ``meshes``, as from one file."""
    offsets = np.cumsum([0, *(len(mesh.vertices_m) for mesh in meshes)])
    faces = [mesh.faces + offset for mesh, offset in zip(meshes, offsets, strict=False)]
    vertices = np.concatenate([mesh.vertices_m for mesh in meshes])
    mesh = SurfaceMesh.from_arrays(vertices, np.concatenate(faces), merge_vertices=False)
    return MoldAssemblyBody(name, role, mesh)


def separate_risers(*bodies: MoldAssemblyBody) -> list[AnalysisWarning]:
    prepared = prepare_solidification(CUBE.mesh, inputs(bodies=bodies))
    return [w for w in prepared._warnings if w.quantity == SEPARATE_RISERS_QUANTITY]


LEFT = box((0.0, 0.0, 0.04), (0.01, 0.04, 0.06))
RIGHT = box((0.03, 0.0, 0.04), (0.04, 0.04, 0.06))


def test_separate_risers_in_one_model_give_one_warning_per_model() -> None:
    [warning] = separate_risers(joined("both", BodyRole.RISER, LEFT, RIGHT))
    assert warning.value == 2.0
    assert "riser 'both' holds 2 separate bodies" in warning.message
    assert "one common solidification time, that of the last one" in warning.message


def test_two_castings_in_one_model_give_a_warning() -> None:
    def warnings(*meshes: SurfaceMesh, bodies: tuple[MoldAssemblyBody, ...] = ()) -> list[str]:
        casting = joined("casting", BodyRole.CASTING, *meshes).surface_mesh
        prepared = prepare_solidification(casting, inputs(bodies=bodies))
        found = [w for w in prepared._warnings if w.quantity == SEPARATE_CASTINGS_QUANTITY]
        assert all(w.value == 2.0 for w in found)
        return [w.message for w in found]

    low = box((0.0, 0.0, 0.0), (0.02, 0.04, 0.04))
    apart = box((0.04, 0.0, 0.0), (0.06, 0.04, 0.04))
    [message] = warnings(low, apart)
    assert message.startswith("the model of the casting holds 2 separate bodies. ")
    # A runner between them does not make them one casting.
    runner = MoldAssemblyBody(
        "runner", BodyRole.GATING, box((0.02, 0.01, 0.01), (0.04, 0.03, 0.03))
    )
    assert len(warnings(low, apart, bodies=(runner,))) == 1
    # A gap of 0.01 mm that a CAD export can leave.
    assert len(warnings(low, box((0.02001, 0.0, 0.0), (0.04, 0.04, 0.04)))) == 1
    # In a model from a STEP file, a gap that its tessellation can leave does not count (#2673).
    for deflection_m, count in ((0.00002, 0), (0.000005, 1)):
        step = ProvenanceStep(
            name="import",
            timestamp=datetime(2026, 1, 1, tzinfo=UTC),
            parameters={"reader_linear_deflection_m": deflection_m},
        )
        two = joined("two", BodyRole.CASTING, low, box((0.02001, 0.0, 0.0), (0.04, 0.04, 0.04)))
        prepared = prepare_solidification(two.surface_mesh.with_import("mm", step), inputs())
        assert [w.quantity for w in prepared._warnings].count(SEPARATE_CASTINGS_QUANTITY) == count
    # A casting with a cavity is one body.
    hole = box((0.005, 0.01, 0.01), (0.015, 0.03, 0.03))
    cavity = SurfaceMesh.from_arrays(hole.vertices_m, hole.faces[:, ::-1], merge_vertices=False)
    assert not warnings(low, cavity)
    # One casting, and one drawn as two solids that touch.
    assert not warnings(low)
    assert not warnings(low, box((0.02, 0.0, 0.0), (0.06, 0.04, 0.02)))


def test_no_warning_for_risers_that_are_one_body_or_cannot_be_told_apart() -> None:
    assert not separate_risers(
        MoldAssemblyBody("left", BodyRole.RISER, LEFT),
        MoldAssemblyBody("right", BodyRole.RISER, RIGHT),
    )
    assert not separate_risers(joined("runner", BodyRole.GATING, LEFT, RIGHT))
    # Two shells that touch, and the wall of a cavity, are one body.
    middle = box((0.01, 0.0, 0.04), (0.03, 0.04, 0.06))
    assert not separate_risers(joined("touching", BodyRole.RISER, LEFT, middle))
    hole = box((0.015, 0.01, 0.045), (0.025, 0.03, 0.055))
    hollow = SurfaceMesh.from_arrays(hole.vertices_m, hole.faces[:, ::-1], merge_vertices=False)
    assert not separate_risers(joined("hollow", BodyRole.RISER, middle, hollow))
    # One triangle turned round: the orientation no longer tells metal from a cavity.
    faces = RIGHT.faces.copy()
    faces[0] = faces[0, ::-1]
    turned = SurfaceMesh.from_arrays(RIGHT.vertices_m, faces, merge_vertices=False)
    assert not separate_risers(joined("turned", BodyRole.RISER, LEFT, turned))


def test_a_stray_sheet_is_not_a_separate_riser() -> None:
    # A rectangle that its own back closes holds no metal.
    corners = [(0.03, 0.0, 0.05), (0.04, 0.0, 0.05), (0.04, 0.04, 0.05), (0.03, 0.04, 0.05)]
    faces = [(0, 1, 2), (0, 2, 3), (0, 3, 1), (1, 3, 2)]
    sheet = SurfaceMesh.from_arrays(np.array(corners), np.array(faces), merge_vertices=False)
    assert not separate_risers(joined("sheet", BodyRole.RISER, LEFT, sheet))
    far = box((0.06, 0.0, 0.04), (0.07, 0.04, 0.06))
    [warning] = separate_risers(joined("sheet and two", BodyRole.RISER, LEFT, sheet, far))
    assert warning.value == 2.0
    # A sheet through both of two risers does not make them one body.
    across = SurfaceMesh.from_arrays(
        np.array([(0.0, 0.0, 0.05), (0.04, 0.0, 0.05), (0.04, 0.04, 0.05), (0.0, 0.04, 0.05)]),
        np.array(faces),
        merge_vertices=False,
    )
    [warning] = separate_risers(joined("across", BodyRole.RISER, LEFT, across, RIGHT))
    assert warning.value == 2.0
    # A thin plate is metal.
    plate = box((0.03, 0.0, 0.04), (0.0301, 0.04, 0.06))
    [warning] = separate_risers(joined("plate", BodyRole.RISER, LEFT, plate))
    assert warning.value == 2.0


def test_the_search_for_separate_risers_can_be_cancelled_at_every_check() -> None:
    class Cancelled(Exception):
        pass

    # Their boxes touch, so the triangles are compared too.
    tilted = t0.cube(0.02).mesh
    both = joined("both", BodyRole.RISER, tilted, box((0.0202, 0.0, 0.0), (0.04, 0.02, 0.02)))
    checks = 0

    def count() -> None:
        nonlocal checks
        checks += 1

    assert len(_separate_bodies_warnings([both], count)) == 1
    assert checks > 1  # not only before the search
    for passed in range(checks):
        left = iter(range(passed))

        def stop(left: Iterator[int] = left) -> None:
            if next(left, None) is None:
                raise Cancelled

        with pytest.raises(Cancelled):
            _separate_bodies_warnings([both], stop)


def test_every_input_reaches_the_grid_the_domain_and_the_solver() -> None:
    # Automatic spacing from a given wall, gating, conditions on a side and a thermocouple.
    gate = on_cube("gate", BodyRole.GATING, ALLOY)
    outer = OuterConditions(sides={Side.X_MIN: PrescribedTemperature(500.0)})
    points = (Thermocouple("middle", (0.02, 0.02, 0.02)),)
    settings = RunSettings(end_time_s=2.0)
    given = inputs(
        bodies=(gate,),
        outer=outer,
        thermocouples=points,
        settings=settings,
        spacing_m=None,
        thinnest_wall_m=0.032,
        materials=MATERIALS,
    )
    with patch.object(solidification, "AUTO_SPACING_CELL_BUDGET", 1):  # the wall alone counts
        run = run_solidification(CUBE.mesh, given)

    grid = generate_voxel_grid(CUBE.mesh, None, thinnest_wall_m=0.032)
    assert grid.grid.spacing_m != generate_voxel_grid(CUBE.mesh, None).grid.spacing_m
    domain = generate_material_domain(
        [
            DomainBody("casting", MaterialCategory.CASTING, ALLOY, CUBE.mesh),
            DomainBody("gate", MaterialCategory.GATING, ALLOY, gate.surface_mesh),
        ],
        grid.grid,
        sand_thickness_m=0.02,
        sand_material=SAND,
        with_metal_contents=True,
    )
    direct = simulate_solidification(
        domain,
        MATERIALS,
        initial=InstantFill(1000.0, 300.0),
        settings=settings,
        outer=outer,
        thermocouples=points,
    )
    np.testing.assert_array_equal(
        run.result.outputs[-1].temperature_k, direct.outputs[-1].temperature_k
    )
    np.testing.assert_array_equal(
        run.result.thermocouples[0].temperature_k, direct.thermocouples[0].temperature_k
    )
    assert [r.category for r in run.regions] == [MaterialCategory.CASTING, MaterialCategory.GATING]
    provenance = json.loads(json.dumps(run.provenance))
    assert provenance["grid"] == json.loads(json.dumps(grid.to_provenance()))
    record = provenance["inputs"]
    assert record["spacing_m"] is None
    assert record["thinnest_wall_m"] == 0.032
    assert record["thermocouples"] == [{"name": "middle", "position_m": [0.02, 0.02, 0.02]}]
    assert record["bodies"][1]["role"] == "gating"
    assert record["bodies"][1]["material"] == ALLOY


def test_an_alloy_with_an_enthalpy_table_runs() -> None:
    materials = {**MATERIALS, ALLOY: tabulated()}
    settings = RunSettings(end_time_s=200.0, stop_when_solid=True)
    run = run_solidification(CUBE.mesh, inputs(materials=materials, settings=settings))
    assert run.regions[0].last_solidification_time_s is not None
    assert "solid_fraction" in quantities(run)


class CountedStep(NumpyUpdateStep):
    """A step of its own name that counts how often it is made and taken."""

    name = "counted"
    made = 0
    taken = 0

    def __init__(self, problem: ConductionProblem) -> None:
        super().__init__(problem)
        type(self).made += 1

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        type(self).taken += 1
        return super().advance(old, new, time_step_s)


def test_the_step_of_the_caller_is_used_for_the_trial_and_the_run() -> None:
    CountedStep.made = CountedStep.taken = 0
    prepared = prepare_solidification(CUBE.mesh, inputs(), update_step=CountedStep)
    assert (CountedStep.made, CountedStep.taken) == (1, 3)
    run = prepared.run()
    assert (CountedStep.made, CountedStep.taken) == (2, 3 + 12)
    assert "counted" in json.dumps(run.provenance["simulation"])


# --- open tops ----------------------------------------------------------------------------

UP = (0.0, 0.0, 1.0)


def test_a_plate_cools_through_its_open_top_as_calculated_by_hand() -> None:
    # The contact with the mold lets almost nothing through, so the heat of the plate leaves
    # through its top of h = 10 W/(m2*K) into air of 300 K. Per area of the top that is L times
    # the heat of 1 m3: t = L/h * (C*ln(700/500) + rho*L_f/500 K) = 267.3 s for L = 20 mm.
    # The resistance of the plate itself is left out: h*L/k = 0.02, which adds h*L/(3k) = 0.7 %
    # while it cools and h*L/(2k) = 1 % while it freezes.
    by_hand_s = 0.02 / 10.0 * (1e5 * math.log(700.0 / 500.0) + 5e7 / 500.0)
    run = run_solidification(
        PLATE.mesh,
        inputs(
            settings=RunSettings(end_time_s=2.0 * by_hand_s, stop_when_solid=True),
            materials=by_id(alloy(), mold(), contact(1e-6)),
            open_casting_top=True,
            up=UP,
            outer=OuterConditions(open_metal=Convection(10.0, 300.0, "fictitious")),
        ),
    )
    time_s = run.regions[0].last_solidification_time_s
    assert time_s is not None
    assert by_hand_s < time_s < 1.02 * by_hand_s
    [warning] = [w for w in run.warnings if w.quantity == "open_metal_surface_area_m2"]
    assert warning.value == pytest.approx(0.1 * 0.1)
    assert "Radiation is not modeled" in warning.message
    record = run.provenance["inputs"]
    assert (record["open_tops"], record["up"]) == (["casting"], [0.0, 0.0, 1.0])


def test_an_insulated_open_top_is_the_middle_of_a_plate_twice_as_thick() -> None:
    # Nothing crosses the middle plane of a plate between two halves of a mold. The plates are so
    # wide that the edges do not reach the middle before it is solid.
    settings = RunSettings(end_time_s=200.0, stop_when_solid=True)
    half = run_solidification(
        t0.plate(0.02, 0.6, 0.6).mesh,
        inputs(
            settings=settings,
            sand_thickness_m=0.06,
            open_casting_top=True,
            up=UP,
            outer=OuterConditions(open_metal=Adiabatic()),
        ),
    )
    whole = run_solidification(
        t0.plate(0.04, 0.6, 0.6).mesh, inputs(settings=settings, sand_thickness_m=0.06)
    )
    # Two layers of metal over six of sand, against the lower two of four.
    lower = half.result.solidification_time_s[36, 36, 6:8]
    np.testing.assert_allclose(lower, whole.result.solidification_time_s[36, 36, 6:8], rtol=1e-3)
    assert np.isnan(half.result.solidification_time_s[36, 36, 8])
    assert np.isfinite(lower).all()


def test_a_round_riser_freezes_later_with_an_insulated_open_top() -> None:
    # Every surface that cools has h = 3 W/(m2*K) towards 300 K, so the riser cools as one lump
    # in t = V/(h*A) * (C*ln(700/500) + rho*L_f/500 K), with the top of its cells and the volume and
    # the round side of the real riser, not those of its cells.
    # The insulated top takes its share out of A, and an open one that cools like the mold does
    # not change the time. The resistance of the metal is left out; it adds 2.5 to 3.4 % here, and
    # 1.0 to 1.5 % at a third of the h.
    solid = t0.cylinder(0.02, 0.04)
    spacing_m = 0.005
    mask = generate_voxel_grid(solid.mesh, spacing_m).grid.mask
    side_faces = 2 * math.pi * 0.02 * 0.04 / spacing_m**2
    top_faces = int(np.count_nonzero(mask.any(axis=2)))
    volume_m3 = solid.mesh.volume_m3
    heat = 1e5 * math.log(700.0 / 500.0) + 5e7 / 500.0

    def by_hand_s(faces: float) -> float:
        return float(volume_m3 / (3.0 * faces * spacing_m**2) * heat)

    def simulated_s(**changes: Any) -> tuple[float, SolidificationRun]:
        run = run_solidification(
            solid.mesh,
            inputs(
                settings=RunSettings(end_time_s=600.0, stop_when_solid=True),
                materials=by_id(alloy(), mold(c_p=1e5), contact(3.0)),
                spacing_m=spacing_m,
                sand_thickness_m=0.01,
                **changes,
            ),
        )
        time_s = run.regions[0].last_solidification_time_s
        assert time_s is not None
        return time_s, run

    closed_s, _ = simulated_s()
    open_top = {"open_casting_top": True, "up": UP}
    insulated_s, run = simulated_s(**open_top, outer=OuterConditions(open_metal=Adiabatic()))
    cooled_s, _ = simulated_s(
        **open_top, outer=OuterConditions(open_metal=Convection(3.0, 300.0, "fictitious"))
    )
    assert 1.0 < closed_s / by_hand_s(side_faces + 2 * top_faces) < 1.04
    assert 1.0 < insulated_s / by_hand_s(side_faces + top_faces) < 1.04
    assert cooled_s == pytest.approx(closed_s, rel=0.01)
    assert insulated_s > 1.1 * closed_s
    assert "voxel_open_top_area_ratio" in quantities(run)


def test_an_open_riser_on_a_casting_gets_up_from_the_project(tmp_path: Path) -> None:
    path = project_of(CUBE, tmp_path)
    loaded = load_project(path)
    assert loaded.project.casting_model is not None
    model = loaded.project.casting_model.model_copy(
        update={"mold_orientation": MoldOrientation(up=(0.0, -1.0, 0.0))}
    )
    project = loaded.project.model_copy(update={"casting_model": model})
    save_project(project, path, loaded.files, provenance=loaded.provenance)
    low, high = CUBE.mesh.bounds_m
    block = box((low[0], low[1] - 0.02, low[2]), (high[0], low[1], high[2]))
    riser = MoldAssemblyBody("riser", BodyRole.RISER, block, open_top=True)
    given = inputs(bodies=(riser,), outer=OuterConditions(open_metal=Adiabatic()))
    run = run_solidification(path, given, registry=STL_ONLY)
    assert run.provenance["inputs"]["up"] == [0.0, -1.0, 0.0]
    [top] = run.domain.open_tops
    assert top.name == "riser"
    assert top.voxel_area_m2 == pytest.approx(0.04 * 0.04)

    run_solidification(path, replace(given, up=(0.0, -2.0, 0.0)), registry=STL_ONLY)
    with pytest.raises(ValueError, match="mold orientation of the project"):
        run_solidification(path, replace(given, up=(0.0, 1.0, 0.0)), registry=STL_ONLY)


def test_a_second_top_and_metal_above_an_open_top_give_warnings() -> None:
    # The cube carries an open riser and is joined at its side to a block that stands higher.
    low, high = CUBE.mesh.bounds_m
    top_m = high[2]
    prongs = t0.boxes_union_mesh(
        [
            ((low[0], low[1], top_m), (low[0] + 0.01, high[1], top_m + 0.03)),
            ((high[0] - 0.01, low[1], top_m), (high[0], high[1], top_m + 0.01)),
        ]
    )
    mesh = SurfaceMesh.from_arrays(prongs.vertices, prongs.faces, merge_vertices=False)
    riser = MoldAssemblyBody("riser", BodyRole.RISER, mesh, open_top=True)
    beside = box((high[0], low[1], low[2]), (high[0] + 0.02, high[1], top_m + 0.05))
    runner = MoldAssemblyBody("runner", BodyRole.GATING, beside)
    given = inputs(bodies=(riser, runner), up=UP, outer=OuterConditions(open_metal=Adiabatic()))
    found = {w.quantity: w for w in run_solidification(CUBE.mesh, given).warnings}
    second, above = found["domain_second_top_cells"], found["domain_metal_layers_above_open_top"]
    assert second.value == 4.0
    assert "'riser' (4 cm2 about 20 mm lower)" in second.message
    assert above.value == 2.0
    assert "'riser' (up to about 20 mm higher)" in above.message


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_a_riser_is_open_in_every_direction(axis: int, sign: float) -> None:
    low, high = CUBE.mesh.bounds_m.copy()
    if sign > 0.0:
        low[axis], high[axis] = high[axis], high[axis] + 0.02
    else:
        low[axis], high[axis] = low[axis] - 0.02, low[axis]
    riser = MoldAssemblyBody("riser", BodyRole.RISER, box(tuple(low), tuple(high)), open_top=True)
    up = np.zeros(3)
    up[axis] = 3.0 * sign
    outer = OuterConditions(open_metal=Convection(60.0, 300.0, "fictitious"))
    run = run_solidification(CUBE.mesh, inputs(bodies=(riser,), up=up, outer=outer))
    [top] = run.domain.open_tops
    assert (top.axis, top.upwards) == (axis, sign > 0.0)
    assert run.provenance["inputs"]["up"] == (up / 3.0).tolist()
    # Heat leaves through 4 x 4 faces of 10 mm at h (T - T_air) <= 60 * 700 W/m2.
    heat_j = run.result.outputs[-1].outer_heat_j
    assert -60.0 * 700.0 * 0.0016 * run.result.end_time_s < heat_j < 0.0


def test_the_casting_and_other_metal_can_be_open_together() -> None:
    low, high = CUBE.mesh.bounds_m
    beside = box((high[0] + 0.02, low[1], low[2]), (high[0] + 0.05, high[1], high[2]))
    gating = MoldAssemblyBody("sprue", BodyRole.GATING, beside, open_top=True)
    behind = box((low[0], high[1] + 0.02, low[2]), (high[0], high[1] + 0.05, high[2]))
    riser = MoldAssemblyBody("riser", BodyRole.RISER, behind, open_top=True)
    outer = OuterConditions(open_metal=Adiabatic())
    given = inputs(bodies=(gating, riser), open_casting_top=True, up=UP, outer=outer)
    run = run_solidification(CUBE.mesh, given)
    assert [top.name for top in run.domain.open_tops] == ["casting", "sprue", "riser"]


def test_a_condition_on_another_side_is_not_that_of_the_open_top() -> None:
    for side in (Side.Z_MAX, Side.OUTSIDE):
        outer = OuterConditions({side: Convection(60.0, 300.0, "fictitious")})
        with pytest.raises(MissingInputsError) as caught:
            run_solidification(CUBE.mesh, inputs(open_casting_top=True, up=UP, outer=outer))
        assert [line.split(":")[0] for line in caught.value.missing] == ["outer.open_metal"]


def test_an_open_top_has_no_defaults() -> None:
    riser = replace(on_cube("riser", BodyRole.RISER), open_top=True)
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(CUBE.mesh, inputs(bodies=(riser,), pour_temperature_k=None))
    assert [line.split(":")[0] for line in caught.value.missing] == [
        "pour_temperature_k",
        "up",
        "outer.open_metal",
    ]


def test_open_tops_that_make_no_sense_are_refused() -> None:
    chill = replace(on_cube("chill", BodyRole.CHILL, SAND), open_top=True)
    with pytest.raises(ValueError, match="only metal has an open top"):
        run_solidification(CUBE.mesh, inputs(bodies=(chill,)))
    condition = OuterConditions(open_metal=Adiabatic())
    with pytest.raises(ValueError, match="no body has an open top"):
        run_solidification(CUBE.mesh, inputs(outer=condition))
    beside = OuterConditions({Side.OUTSIDE: Adiabatic()})
    with pytest.raises(ValueError, match=r"side 'outside'.*no body has an open top"):
        run_solidification(CUBE.mesh, inputs(outer=beside))
    with pytest.raises(TypeError, match="open_top must be a bool"):
        replace(chill, open_top="no")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="open_casting_top must be a bool"):
        inputs(open_casting_top="no")
    bad: list[Any] = [(0.0, 0.0, 0.0), (0.0, 1.0), (math.nan, 0.0, 1.0)]
    bad += [("0", "0", "1"), (False, False, True), (0, 0, 1 + 0j), {0: 1}]
    for up in bad:
        with pytest.raises(ValueError, match="up must be"):
            run_solidification(CUBE.mesh, inputs(outer=condition, open_casting_top=True, up=up))


# --- missing inputs -----------------------------------------------------------------------


def test_everything_that_is_missing_is_named_in_one_error() -> None:
    chill = on_cube("chill 1", BodyRole.CHILL)
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(
            CUBE.mesh, SolidificationInputs(settings=RunSettings(end_time_s=1.0), bodies=(chill,))
        )
    text = "\n".join(caught.value.missing)
    for name in (
        "alloy_id",
        "sand_material",
        "pour_temperature_k",
        "mold_temperature_k",
        "sand_thickness_m",
        "chill 'chill 1'",
        "materials",
    ):
        assert name in text
        assert name in str(caught.value)
    assert len(caught.value.missing) == 7


def test_missing_properties_of_every_material_are_named_together() -> None:
    materials = by_id(
        alloy(without="melting_temperature_k"),
        mold(without="thermal_conductivity_w_per_m_k"),
    )
    chill = on_cube("chill 1", BodyRole.CHILL, "fictitious_chill")
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(CUBE.mesh, inputs(materials=materials, bodies=(chill,)))
    coefficient = "heat_transfer_coefficient_w_per_m2_k, if they touch"
    assert set(caught.value.missing) == {
        f"{ALLOY}: solid_fraction or melting_temperature_k",
        f"{SAND}: thermal_conductivity_w_per_m_k",
        "material fictitious_chill",
        f"interface of {ALLOY} and {SAND}: {coefficient}",
        f"interface of {ALLOY} and fictitious_chill: {coefficient}",
    }


@pytest.mark.parametrize(
    ("which", "prop"),
    [
        *(
            (ALLOY, prop)
            for prop in (
                "density_solid_kg_per_m3",
                "specific_heat_j_per_kg_k",
                "thermal_conductivity_w_per_m_k",
                "latent_heat_j_per_kg",
                "melting_temperature_k",
            )
        ),
        *(
            (SAND, prop)
            for prop in (
                "density_solid_kg_per_m3",
                "specific_heat_j_per_kg_k",
                "thermal_conductivity_w_per_m_k",
            )
        ),
    ],
)
def test_the_solver_refuses_the_same_missing_property(which: str, prop: str) -> None:
    broken = alloy(without=prop) if which == ALLOY else mold(without=prop)
    materials = {**MATERIALS, which: broken}
    with pytest.raises(MissingInputsError, match=f"{which}: .*{prop}") as caught:
        run_solidification(CUBE.mesh, inputs(materials=materials))
    assert len([line for line in caught.value.missing if "interface" not in line]) == 1
    domain = generate_material_domain(
        [DomainBody("casting", MaterialCategory.CASTING, ALLOY, CUBE.mesh)],
        generate_voxel_grid(CUBE.mesh, SPACING_M).grid,
        sand_thickness_m=0.01,
        sand_material=SAND,
    )
    with pytest.raises(ValueError, match=prop):
        simulate_solidification(
            domain,
            materials,
            initial=InstantFill(1000.0, 300.0),
            settings=RunSettings(end_time_s=1.0),
        )


@pytest.mark.parametrize(
    "prop",
    [
        "density_solid_kg_per_m3",
        "thermal_conductivity_w_per_m_k",
        "enthalpy_j_per_kg",
        "liquidus_temperature_k",
        "solidus_temperature_k",
    ],
)
def test_an_alloy_with_an_enthalpy_table_needs_its_own_properties(prop: str) -> None:
    materials = {**MATERIALS, ALLOY: tabulated(without=prop)}
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(CUBE.mesh, inputs(materials=materials))
    assert caught.value.missing == (f"{ALLOY}: {prop}",)


def test_an_alloy_needs_a_thermal_model() -> None:
    # The materials format refuses heat data without a thermal model, so they are missing too.
    bare = material(
        ALLOY,
        [entry("density_solid_kg_per_m3", 1000.0, at_temperature_k=300.0)],
        kind="alloy",
        family="cast_steel",
    )
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(CUBE.mesh, inputs(materials={**MATERIALS, ALLOY: bare}))
    assert f"{ALLOY}: thermal_model" in caught.value.missing


def test_a_solid_fraction_replaces_the_melting_temperature() -> None:
    curve = {200.0: 1.0, 750.0: 1.0, 850.0: 0.0, 2500.0: 0.0}
    by_mass = alloy(
        ALLOY, entry("solid_fraction", curve, basis="mass"), without="melting_temperature_k"
    )
    run_solidification(CUBE.mesh, inputs(materials={**MATERIALS, ALLOY: by_mass}))
    by_volume = alloy(
        ALLOY, entry("solid_fraction", curve, basis="volume"), without="melting_temperature_k"
    )
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(CUBE.mesh, inputs(materials={**MATERIALS, ALLOY: by_volume}))
    assert caught.value.missing == (f"{ALLOY}: density_liquid_kg_per_m3",)


@pytest.mark.parametrize(
    ("offset_m", "quantity"),
    [
        (-0.01, "domain_body_lost_cells_share"),
        (0.0, None),
        (0.002, "domain_body_gap_closed"),
        (0.007, "domain_body_gap_opened"),
        (0.01, "domain_body_without_metal_contact"),
    ],
)
def test_bodies_that_do_not_meet_as_drawn_give_warnings(
    offset_m: float, quantity: str | None
) -> None:
    low, high = CUBE.mesh.bounds_m
    bottom_m = high[2] + offset_m
    mesh = box((low[0], low[1], bottom_m), (high[0], high[1], bottom_m + 0.02))
    chill = MoldAssemblyBody("chill 1", BodyRole.CHILL, mesh, SAND)
    run = run_solidification(CUBE.mesh, inputs(bodies=(chill,), sand_thickness_m=0.04))
    kinds = ("lost", "gap", "without")
    found = [w for w in run.warnings if any(f"_{kind}_" in str(w.quantity) for kind in kinds)]
    assert [w.quantity for w in found] == ([] if quantity is None else [quantity])
    assert all("'chill 1'" in w.message for w in found)


def test_a_gap_in_the_casting_model_and_gaps_to_other_bodies_give_one_warning_each() -> None:
    # The casting model holds two bodies 2 mm apart, a chill lies 2 mm below the first one and a
    # riser 2 mm above the second one: three gaps, all narrower than a voxel (10 mm).
    gap_m = 0.002
    low, high = CUBE.mesh.bounds_m
    size_m = 0.045
    second_m = high[0] + gap_m
    second = box((second_m, low[1], low[2]), (second_m + size_m, high[1], high[2]))
    casting = SurfaceMesh.from_arrays(
        np.concatenate([CUBE.mesh.vertices_m, second.vertices_m]),
        np.concatenate([CUBE.mesh.faces, second.faces + len(CUBE.mesh.vertices_m)]),
    )
    chill = MoldAssemblyBody(
        "chill 1",
        BodyRole.CHILL,
        box((low[0], low[1], low[2] - gap_m - 0.02), (high[0], high[1], low[2] - gap_m)),
        SAND,
    )
    riser = MoldAssemblyBody(
        "riser 1",
        BodyRole.RISER,
        box(
            (second_m, low[1], high[2] + gap_m),
            (second_m + size_m, high[1], high[2] + gap_m + 0.02),
        ),
    )
    run = run_solidification(casting, inputs(bodies=(chill, riser), sand_thickness_m=0.04))

    joined = [w for w in run.warnings if w.quantity == "near_body_pairs"]
    assert [w.value for w in joined] == [1.0]
    assert "nearly touch, 1 pair (1 joined by the grid, 0 kept apart)" in joined[0].message
    gaps = [w for w in run.warnings if "domain_body_gap" in str(w.quantity)]
    assert sum(w.value or 0.0 for w in gaps) == 2.0
    text = " ".join(w.message for w in gaps)
    assert text.count("'casting' and 'chill 1'") == text.count("'casting' and 'riser 1'") == 1


@pytest.mark.parametrize("role", [BodyRole.CHILL, BodyRole.SLEEVE, BodyRole.CORE])
def test_every_body_that_is_not_metal_needs_a_material(role: BodyRole) -> None:
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(CUBE.mesh, inputs(bodies=(on_cube("body", role),)))
    assert caught.value.missing == (f"material of the {role.value} 'body'",)


def test_a_material_of_the_wrong_kind_is_refused() -> None:
    with pytest.raises(ValueError, match="is of the kind 'alloy'") as caught:
        run_solidification(CUBE.mesh, inputs(bodies=(on_cube("chill", BodyRole.CHILL, ALLOY),)))
    assert not isinstance(caught.value, MissingInputsError)


def test_bodies_that_cannot_be_used_are_refused_before_the_grid() -> None:
    stages: list[str] = []
    riser = on_cube("riser", BodyRole.RISER)
    for bodies, message in (
        ((on_cube("casting", BodyRole.RISER),), "'casting' is taken"),
        ((riser, riser), "'riser' is taken"),
        ((on_cube("riser", BodyRole.RISER, "another_alloy"),), "all metal of a run is one alloy"),
    ):
        with pytest.raises(ValueError, match=message):
            run_solidification(CUBE.mesh, inputs(bodies=bodies), report_stage=stages.append)
    assert stages == []


def test_a_mold_material_that_only_the_riser_touches_needs_its_coefficient() -> None:
    riser = on_cube("riser", BodyRole.RISER)
    low, high = riser.surface_mesh.bounds_m
    sleeve = MoldAssemblyBody(
        "sleeve",
        BodyRole.SLEEVE,
        box((high[0], low[1], low[2]), (high[0] + 0.01, high[1], high[2])),
        "fictitious_sleeve",
    )
    # A contact of another alloy does not help.
    other = contact(100.0, "fictitious_sleeve", "another_alloy")
    materials = by_id(*MATERIALS.values(), mold("fictitious_sleeve"), other)
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(CUBE.mesh, inputs(materials=materials, bodies=(riser, sleeve)))
    assert caught.value.missing == (
        f"interface of {ALLOY} and fictitious_sleeve: heat_transfer_coefficient_w_per_m2_k",
    )


def test_only_pairs_that_touch_need_a_contact_coefficient() -> None:
    materials = by_id(*MATERIALS.values(), mold("fictitious_chill"))
    top = float(CUBE.mesh.bounds_m[1][2])
    apart = MoldAssemblyBody(
        "chill",
        BodyRole.CHILL,
        box((0.0, 0.0, top + 0.01), (0.02, 0.02, top + 0.02)),
        "fictitious_chill",
    )
    run_solidification(CUBE.mesh, inputs(materials=materials, bodies=(apart,)))

    touching = on_cube("chill", BodyRole.CHILL, "fictitious_chill")
    del materials[f"contact_{SAND}"]
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(CUBE.mesh, inputs(materials=materials, bodies=(touching,)))
    assert caught.value.missing == tuple(
        f"interface of {ALLOY} and {name}: heat_transfer_coefficient_w_per_m2_k"
        for name in (SAND, "fictitious_chill")
    )


def test_a_temperature_without_a_source_gives_a_warning() -> None:
    run = run_solidification(
        CUBE.mesh,
        inputs(pour_temperature_k=SourcedValue(1000.0, ()), mold_temperature_k=MOLD),
    )
    missing = [w.quantity for w in run.warnings if w.code == "missing_source"]
    assert missing == ["pour_temperature_k"]
    run = run_solidification(
        CUBE.mesh, inputs(mold_temperature_k=SourcedValue(cast(float, np.float32(300.0)), ()))
    )
    missing = [w.quantity for w in run.warnings if w.code == "missing_source"]
    assert missing == ["mold_temperature_k"]
    json.dumps(run.provenance)


@pytest.mark.parametrize("keys", [("TODO(source)",), ("",), "FakePour2000"])
def test_source_keys_are_checked(keys: Any) -> None:
    with pytest.raises((ValueError, TypeError), match="pour_temperature_k"):
        run_solidification(CUBE.mesh, inputs(pour_temperature_k=SourcedValue(1000.0, keys)))


# --- project and profile ------------------------------------------------------------------


def test_the_alloy_comes_from_the_project(tmp_path: Path) -> None:
    path = project_of(CUBE, tmp_path, ALLOY)
    run = run_solidification(path, inputs(alloy_id=None), registry=STL_ONLY)
    assert run.provenance["inputs"]["alloy_id"] == ALLOY
    with pytest.raises(ValueError, match="the project is for 'fictitious_alloy'"):
        run_solidification(path, inputs(alloy_id="another_alloy"), registry=STL_ONLY)


def test_a_project_needs_a_registry(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="registry"):
        run_solidification(project_of(CUBE, tmp_path), inputs())


def test_a_project_without_a_model_is_refused(tmp_path: Path) -> None:
    loaded = load_project(project_of(CUBE, tmp_path))
    empty = replace(loaded, project=loaded.project.model_copy(update={"casting_model": None}))
    with pytest.raises(ValueError, match="has no casting model"):
        run_solidification(empty, inputs(), registry=STL_ONLY)


STEEL = "fictitious_steel_a"


class _StepReaderOfStl:
    """Stands in for the STEP reader of ``mrf-cad``: the workflow tests never import OCP."""

    name = "step"
    suffixes = frozenset({".step"})
    declares_units = True

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        return replace(StlReader().read(path, "mm"), reader=self.name)


def test_a_step_project_records_the_versions_that_read_it(tmp_path: Path) -> None:
    cad = {"mrf-cad", "cadquery-ocp-novtk"}
    stl = project_of(CUBE, tmp_path)
    run = run_solidification(stl, inputs(), registry=STL_ONLY)
    assert not cad & set(run.provenance["tool_versions"])

    registry = ReaderRegistry([_StepReaderOfStl()])
    source, path = tmp_path / "casting.step", tmp_path / "step.mrcast"
    shutil.copy(tmp_path / "casting.stl", source)
    create_project_from_import(
        import_casting_model(source, None, registry=registry, now=NOW), path, now=NOW
    )
    run = run_solidification(path, inputs(), registry=registry)
    assert run.provenance["model"]["reader"] == "step"
    assert cad | {"edt"} <= set(run.provenance["tool_versions"])


def test_the_family_and_the_mold_type_reach_the_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    resolver = ProfileResolver(None)
    queries: list[ProfileQuery] = []

    def parameter(name: str, query: ProfileQuery, **_: Any) -> None:
        queries.append(query)

    monkeypatch.setattr(resolver, "parameter", parameter)
    given = inputs(mold_temperature_k=None, mold_type="fictitious_mold")
    with pytest.raises(MissingInputsError):
        run_solidification(CUBE.mesh, given, resolver=resolver)
    known = ProfileResolver(None, public_materials=cast(MaterialRegistry, MATERIALS))
    monkeypatch.setattr(known, "parameter", parameter)
    with pytest.raises(MissingInputsError):
        run_solidification(CUBE.mesh, given, resolver=known)
    assert queries == [
        ProfileQuery(alloy_family=AlloyFamily.CAST_STEEL, mold_type="fictitious_mold"),
        ProfileQuery(alloy_id=ALLOY, mold_type="fictitious_mold"),
    ]


def _profile(
    folder: Path, *, with_mold_temperature: bool, general: bool = False
) -> ProfileResolver:
    directory = folder / "profile"
    shutil.copytree(REPO / "tests/fixtures/profiles/fictitious_foundry_a", directory)
    # A changed copy is a draft: a released profile must match its content hash.
    manifest = (directory / "profile.toml").read_text("utf-8")
    lines = [line for line in manifest.splitlines() if not line.startswith("content_hash")]
    text = "\n".join(lines).replace('status = "released"', 'status = "draft"')
    (directory / "profile.toml").write_text(text + "\n", "utf-8")
    if with_mold_temperature:
        source = (directory / "process/pouring_temperature.toml").read_text("utf-8")
        text = (
            source.replace(POUR_TEMPERATURE_PARAMETER, MOLD_TEMPERATURE_PARAMETER)
            .replace("a_pouring_temperature_steel_a", "a_mold_temperature")
            .replace("1888.0", "311.0")
            .replace("min = 1800.0, max = 1900.0", "min = 300.0, max = 320.0")
        )
        if general:
            text = "\n".join(line for line in text.splitlines() if "applies_to" not in line)
        (directory / "process/mold_temperature.toml").write_text(text, "utf-8")
    return ProfileResolver(
        load_profile(directory, public_materials_dir=REPO / "data" / "materials")
    )


def test_the_temperatures_come_from_the_profile_unless_the_caller_gives_them(
    tmp_path: Path,
) -> None:
    resolver = _profile(tmp_path, with_mold_temperature=True)
    materials = by_id(alloy(STEEL, melting_k=1700.0), mold(), contact(1000.0, alloy_id=STEEL))
    given = {"alloy_id": STEEL, "materials": materials, "mold_temperature_k": None}

    run = run_solidification(CUBE.mesh, inputs(**given, pour_temperature_k=None), resolver=resolver)
    pour = run.provenance["inputs"]["pour_temperature"]
    cold = run.provenance["inputs"]["mold_temperature"]
    assert (pour["value_k"], pour["origin"]) == (1888.0, "profile")
    assert (cold["value_k"], cold["origin"]) == (311.0, "profile")
    assert pour["source_keys"] == ["profile:fictitious_foundry_a@r2#a_pouring_temperature_steel_a"]
    assert set(pour["source_keys"]) <= set(run.source_keys)
    assert run.provenance["simulation"]["initial"]["pour_temperature_k"] == 1888.0
    assert run.provenance["profile"]["id"] == "fictitious_foundry_a"

    assert "draft" in " ".join(w.message for w in run.warnings if w.code == "low_confidence")

    own = SourcedValue(1800.0, ("FakePour2000",))
    run = run_solidification(CUBE.mesh, inputs(**given, pour_temperature_k=own), resolver=resolver)
    pour = run.provenance["inputs"]["pour_temperature"]
    assert (pour["value_k"], pour["origin"]) == (1800.0, "caller")


def test_a_general_temperature_of_the_profile_serves_an_alloy_it_does_not_know(
    tmp_path: Path,
) -> None:
    resolver = _profile(tmp_path, with_mold_temperature=True, general=True)
    run = run_solidification(CUBE.mesh, inputs(mold_temperature_k=None), resolver=resolver)
    assert run.provenance["inputs"]["mold_temperature"]["value_k"] == 311.0
    # The pouring temperature of the profile is for its own alloy only.
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(CUBE.mesh, inputs(pour_temperature_k=None), resolver=resolver)
    assert [line.split(":")[0] for line in caught.value.missing] == ["pour_temperature_k"]
    # Without an alloy the mold temperature is there all the same.
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(
            CUBE.mesh, inputs(alloy_id=None, mold_temperature_k=None), resolver=resolver
        )
    assert [line.split(":")[0] for line in caught.value.missing] == ["alloy_id"]


def test_a_value_the_engineer_sets_for_the_project_is_used() -> None:
    override = ProjectOverride(
        parameter_id=POUR_TEMPERATURE_PARAMETER,
        value=1000.0,
        unit="K",
        reason="Fictitious.",
        author="Fixture Author",
        date="2026-12-24",
        confidence=Confidence.MEDIUM,
    )
    resolver = ProfileResolver(None, overrides=[override])
    run = run_solidification(CUBE.mesh, inputs(pour_temperature_k=None), resolver=resolver)
    pour = run.provenance["inputs"]["pour_temperature"]
    assert pour["value_k"] == 1000.0
    assert pour["origin"] not in ("caller", "profile")
    assert "missing_source" in {w.code for w in run.warnings}


def test_materials_of_a_draft_profile_give_a_warning(tmp_path: Path) -> None:
    profile = _profile(tmp_path, with_mold_temperature=False).profile
    assert profile is not None
    own = {
        name: replace(
            m, entries={key: replace(e, layer=Layer.USER) for key, e in m.entries.items()}
        )
        for name, m in MATERIALS.items()
    }

    def warned(
        held: dict[str, ResolvedMaterial], profile: Profile = profile, **changes: Any
    ) -> bool:
        of_profile = replace(profile, materials=cast(MaterialRegistry, held))
        run = run_solidification(
            CUBE.mesh,
            inputs(**{"materials": None, **changes}),
            resolver=ProfileResolver(of_profile),
        )
        origin = "caller" if changes else "profile"
        assert run.provenance["inputs"]["materials_from"] == origin
        return PROFILE_MATERIALS_QUANTITY in quantities(run)

    assert warned(own)
    # One value of one material of the run is enough.
    for name in MATERIALS:
        entries = dict(MATERIALS[name].entries)
        first = next(iter(entries))
        entries[first] = own[name].entries[first]
        assert warned({**MATERIALS, name: replace(MATERIALS[name], entries=entries)}), name
    # What the run does not use: another sand, its contact, and the contact of another alloy.
    others = by_id(mold("other_sand"), contact(50.0, "other_sand"))
    others["contact_other_alloy"] = contact(50.0, SAND, "other_alloy")
    unused = {
        name: replace(
            m, entries={key: replace(e, layer=Layer.USER) for key, e in m.entries.items()}
        )
        for name, m in others.items()
    }
    assert not warned({**MATERIALS, **unused})
    # Public materials that the draft only passes on, and materials of the caller.
    assert not warned(MATERIALS)
    assert not warned(own, materials=MATERIALS)
    released = profile.manifest.model_copy(update={"status": "released"})
    assert not warned(own, replace(profile, manifest=released))

    run = run_solidification(
        CUBE.mesh,
        inputs(materials=None),
        resolver=ProfileResolver(None, public_materials=cast(MaterialRegistry, MATERIALS)),
    )
    assert run.provenance["inputs"]["materials_from"] == "public"
    assert PROFILE_MATERIALS_QUANTITY not in quantities(run)


def test_what_the_profile_does_not_hold_is_missing(tmp_path: Path) -> None:
    resolver = _profile(tmp_path, with_mold_temperature=False)
    with pytest.raises(MissingInputsError) as caught:
        run_solidification(
            CUBE.mesh,
            inputs(
                alloy_id=STEEL,
                sand_material="fictitious_green_sand_a",
                pour_temperature_k=None,
                mold_temperature_k=None,
                materials=None,
            ),
            resolver=resolver,
        )
    text = "\n".join(caught.value.missing)
    assert MOLD_TEMPERATURE_PARAMETER in text
    assert POUR_TEMPERATURE_PARAMETER not in text
    assert f"{STEEL}: thermal_conductivity_w_per_m_k" in caught.value.missing
    assert "fictitious_green_sand_a: thermal_conductivity_w_per_m_k" in caught.value.missing


# --- warnings (rule 11) -------------------------------------------------------------------


def _warned(mesh: SurfaceMesh = CUBE.mesh, **changes: Any) -> set[str | None]:
    return quantities(run_solidification(mesh, inputs(**changes)))


def test_a_run_without_an_occasion_for_it_does_not_warn() -> None:
    # The confidence of a contact coefficient is always low, and the run ends before all is solid.
    dry = mold(SAND, entry("moisture_mass_fraction", 0.0))
    found = _warned(
        settings=RunSettings(end_time_s=200.0, stop_when_solid=True),
        materials=by_id(alloy(), dry, contact(1000.0)),
        sand_thickness_m=0.1,
        spacing_m=0.005,
    )
    # The alloy freezes at one temperature, so no grid resolves its freezing zone.
    assert found == {
        f"contact_{SAND}.heat_transfer_coefficient_w_per_m2_k",
        "freezing_zone_voxels",
    }


def test_a_thin_freezing_zone_reaches_the_result() -> None:
    settings = RunSettings(end_time_s=1000.0, stop_when_solid=True)
    assert "freezing_zone_voxels" in _warned(settings=settings)
    gentle = {**by_id(tabulated(), mold(), contact(20.0))}
    assert "freezing_zone_voxels" not in _warned(settings=settings, materials=gentle)


def test_a_table_that_does_not_cover_the_run_is_an_error() -> None:
    hot = SourcedValue(2600.0, ("FakePour2000",))
    with pytest.raises(ValueError, match="nothing is extrapolated"):
        run_solidification(CUBE.mesh, inputs(pour_temperature_k=hot))


def test_a_coarse_grid_reaches_the_result() -> None:
    assert "voxels_across_thinnest_wall" in _warned(PLATE.mesh)


def test_a_thin_heated_layer_reaches_the_result() -> None:
    settings = RunSettings(end_time_s=1000.0, stop_when_solid=True)
    assert "heated_mold_layer_voxels" in _warned(settings=settings, spacing_m=0.01)
    # An unfinished run says so as well: the coarse grid can be what makes the metal freeze late.
    unfinished = RunSettings(end_time_s=1.0, stop_when_solid=True)
    found = _warned(settings=unfinished, spacing_m=0.01)
    assert {"heated_mold_layer_voxels", "metal_not_solid_volume_m3"} <= found


_CUBE_40 = ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04))


@pytest.mark.parametrize(
    ("boxes", "quantity"),
    [
        # A fin of 0.5 mm.
        ([_CUBE_40, ((0.04, 0.0, 0.0213), (0.08, 0.04, 0.0218))], "unresolved_surface_fraction"),
        # A slot of 0.2 mm in one body.
        (
            [
                _CUBE_40,
                ((0.04, 0.0, 0.0), (0.0402, 0.04, 0.01)),
                ((0.0402, 0.0, 0.0), (0.08, 0.04, 0.04)),
            ],
            "unresolved_gap_fraction",
        ),
        # Two bodies 0.2 mm apart: only the domain gives this one.
        ([_CUBE_40, ((0.0402, 0.0, 0.0), (0.08, 0.04, 0.04))], "unresolved_gap_fraction"),
        # A flange of 14 mm: the grid goes on with a denser grid to use, the domain does not.
        (
            [((0.0, 0.0, 0.0), (0.1, 0.1, 0.03)), ((0.1, 0.0, 0.005), (0.108, 0.1, 0.019))],
            "thin_section_fraction",
        ),
    ],
    ids=["missing fin", "closed slot", "closed gap", "thin flange"],
)
def test_a_casting_that_the_grid_does_not_resolve_is_reported_once(
    boxes: list[Any], quantity: str
) -> None:
    union = t0.boxes_union_mesh(boxes)
    mesh = SurfaceMesh.from_arrays(union.vertices, union.faces, merge_vertices=False)
    prepared = prepare_solidification(mesh, inputs(spacing_m=0.005))
    [warning] = [w for w in prepared.warnings if w.quantity == quantity]
    assert warning.message.startswith("body 'casting': ")
    if quantity == "thin_section_fraction":
        assert "; a denser grid with voxel edges of at most" in warning.message
    [again] = [w for w in prepared.run().warnings if w.quantity == quantity]
    assert again == warning


def test_a_small_mold_box_reaches_the_result() -> None:
    settings = RunSettings(end_time_s=60.0, stop_when_solid=True)
    assert "outer_mold_temperature_rise_k" in _warned(settings=settings, sand_thickness_m=0.01)


def test_thermocouples_at_the_surface_of_the_casting_reach_the_result() -> None:
    def found(x_m: float) -> set[str | None]:
        return _warned(thermocouples=[Thermocouple("a", (x_m, 0.001, 0.001))])

    # The cube reaches from -0.02 to 0.02 m; the voxels are 0.01 m wide.
    names = {"thermocouple_on_contact", "thermocouple_near_contact"}
    assert names & found(0.02) == {"thermocouple_on_contact"}
    assert names & found(0.021) == {"thermocouple_near_contact"}
    assert names & found(0.026) == set()


def test_a_near_side_at_the_mold_temperature_reaches_the_result() -> None:
    held = dict.fromkeys(
        (Side.X_MIN, Side.X_MAX, Side.Y_MIN, Side.Y_MAX, Side.Z_MIN, Side.Z_MAX),
        PrescribedTemperature(300.0),
    )
    found = _warned(
        settings=RunSettings(end_time_s=3000.0, stop_when_solid=True),
        sand_thickness_m=0.05,
        outer=OuterConditions(held),
    )
    assert "outer_mold_heat_share" in found
    assert "outer_mold_temperature_rise_k" not in found


def test_a_ball_shown_too_coarsely_reaches_the_result() -> None:
    assert "contact_area_ratio" not in _warned(t0.sphere(0.03).mesh, spacing_m=0.005)
    assert "contact_area_ratio" in _warned(t0.sphere(0.015).mesh, spacing_m=0.005)


def test_a_run_counts_the_metal_of_the_model_unless_it_asks_for_full_voxels() -> None:
    ball = t0.sphere(0.021)
    settings = RunSettings(end_time_s=2000.0, stop_when_solid=True)
    given = inputs(settings=settings, spacing_m=0.005)
    prepared = prepare_solidification(ball.mesh, given)
    true = prepared.run()
    full_prepared = prepare_solidification(ball.mesh, replace(given, metal_contents=False))
    full = full_prepared.run()

    true_m3 = ball.mesh.volume_m3
    assert prepared.casting_volume_m3 == pytest.approx(true_m3, rel=1e-12)
    assert true.bodies[0].volume_m3 == true.regions[0].volume_m3 == prepared.casting_volume_m3
    assert prepared.casting_voxel_volume_m3 == full_prepared.casting_voxel_volume_m3
    assert full_prepared.casting_volume_m3 == full_prepared.casting_voxel_volume_m3
    assert full.bodies[0].volume_m3 == full_prepared.casting_volume_m3
    assert full.bodies[0].volume_m3 != pytest.approx(true_m3, rel=0.02)
    assert true.provenance["inputs"]["metal_contents"] is True
    assert full.provenance["inputs"]["metal_contents"] is False
    assert "metal_contents" in true.result.provenance["domain"]["generation"]
    assert "metal_contents" not in full.result.provenance["domain"]["generation"]
    assert METAL_CONTENTS_ASSUMPTION in true.result.assumptions
    assert METAL_CONTENTS_ASSUMPTION not in full.result.assumptions

    # More metal than on the grid freezes later.
    true_s, full_s = (run.regions[0].last_solidification_time_s for run in (true, full))
    assert true_s is not None
    assert full_s is not None
    assert (true_s > full_s) == (true_m3 > full_prepared.casting_volume_m3)
    with pytest.raises(TypeError, match="metal_contents"):
        inputs(metal_contents="no")


def test_the_volume_of_a_body_before_the_run_is_that_of_the_result() -> None:
    # A riser that joins the casting inside a voxel: such a voxel holds metal of both.
    low, high = CUBE.mesh.bounds_m
    riser = MoldAssemblyBody(
        "riser", BodyRole.RISER, box((low[0], low[1], high[2]), (high[0], high[1], high[2] + 0.018))
    )
    given = inputs(bodies=(riser,), spacing_m=0.0064)
    prepared = prepare_solidification(CUBE.mesh, given)
    run = prepared.run()
    assert [body.name for body in run.bodies] == ["casting", "riser"]
    assert run.bodies[0].volume_m3 == pytest.approx(prepared.casting_volume_m3, rel=1e-12)
    total_m3 = CUBE.mesh.volume_m3 + riser.surface_mesh.volume_m3
    assert sum(body.volume_m3 for body in run.bodies) == pytest.approx(total_m3, rel=1e-9)


def test_the_warning_about_the_volume_on_the_grid_says_what_the_run_counts() -> None:
    ball = t0.sphere(0.006).mesh  # its voxels hold a third more
    note = "the run counts the metal that the model has"

    def on_volume(**changes: Any) -> list[str]:
        run = run_solidification(ball, inputs(spacing_m=0.005, **changes))
        found = [w.message for w in run.warnings if w.quantity == "voxel_volume_deviation"]
        assert found
        return found

    assert all(note in message for message in on_volume())
    assert not any(note in message for message in on_volume(metal_contents=False))


def test_metal_that_the_contents_leave_open_reaches_the_result() -> None:
    # Two balls that overlap: their surfaces cross in the same voxels.
    ball = t0.sphere(0.03).mesh
    moved = SurfaceMesh.from_arrays(ball.vertices_m + np.array((0.02, 0.0, 0.0)), ball.faces)
    riser = MoldAssemblyBody("riser", BodyRole.RISER, moved)
    given: dict[str, Any] = {"bodies": (riser,), "spacing_m": 0.005}
    assert "metal_undecided_volume_m3" in _warned(ball, **given)
    assert "metal_undecided_volume_m3" not in _warned(ball, **given, metal_contents=False)


def test_unknown_metal_contents_reach_the_result() -> None:
    faces = np.array(CUBE.mesh.faces)
    faces[0] = faces[0][::-1]  # one triangle turned around
    turned = SurfaceMesh.from_arrays(CUBE.mesh.vertices_m + np.array((0.0, 0.0, 0.05)), faces)
    riser = MoldAssemblyBody("riser", BodyRole.RISER, turned)
    assert "metal_contents" in _warned(bodies=(riser,), spacing_m=0.005)
    assert "metal_contents" not in _warned(bodies=(riser,), spacing_m=0.005, metal_contents=False)


def test_moisture_and_sleeves_reach_the_result() -> None:
    sleeve = on_cube("sleeve", BodyRole.SLEEVE, "fictitious_sleeve")
    materials = by_id(
        *MATERIALS.values(), mold("fictitious_sleeve"), contact(100.0, "fictitious_sleeve")
    )
    found = _warned(bodies=(sleeve,), materials=materials)
    assert {"sand_moisture_evaporation_heat", "sleeve_reaction_heat"} <= found


def test_another_alloy_family_reaches_the_result() -> None:
    materials = {**MATERIALS, ALLOY: alloy(family="gray_iron")}
    assert "solidification_alloy_family" in _warned(materials=materials)


def test_a_cut_chill_reaches_the_result() -> None:
    chill = on_cube("chill", BodyRole.CHILL, "fictitious_chill", height_m=0.05)
    materials = by_id(
        *MATERIALS.values(), mold("fictitious_chill"), contact(100.0, "fictitious_chill")
    )
    assert "domain_body_cells_outside" in _warned(bodies=(chill,), materials=materials)


def test_a_warning_of_the_import_reaches_the_result(tmp_path: Path) -> None:
    # A cube turned inside out: the import says so, and the grid fills it all the same.
    stl = tmp_path / "casting.stl"
    mesh = CUBE.mesh.to_trimesh()
    mesh.vertices = mesh.vertices * MM_PER_M
    mesh.invert()
    mesh.export(stl, file_type="stl")
    imported = import_casting_model(stl, "mm", registry=STL_ONLY, now=NOW)
    assert imported.warnings
    path = tmp_path / "casting.mrcast"
    create_project_from_import(imported, path, now=NOW)
    run = run_solidification(path, inputs(), registry=STL_ONLY)
    assert {w.code.value for w in imported.warnings} <= {w.code for w in run.warnings}


# --- estimate and limits ------------------------------------------------------------------


def test_the_estimate_gives_the_steps_the_run_takes() -> None:
    prepared = prepare_solidification(CUBE.mesh, inputs())
    # dx^2 / (6 alpha) with alpha = 1e-4 m2/s is 1/6 s; the steps are half of it.
    estimate = prepared.estimate
    assert estimate.cells == 8**3
    assert estimate.metal_cells == 4**3
    assert estimate.time_step_s == pytest.approx(1.0 / 12.0)
    assert estimate.time_steps == 12
    assert estimate.duration_s is not None
    assert estimate.duration_s > 0.0
    run = prepared.run()
    assert run.result.time_step.step_count == 12
    assert run.result.time_step.time_step_s == estimate.time_step_s
    assert estimate.limiting_material == run.result.time_step.limiting_material


def in_much_sand(**settings: Any) -> SolidificationInputs:
    """Enough slow sand around the cube for longer steps in it, which begin after 300 steps."""
    return inputs(
        materials=by_id(alloy(), mold(c_p=1000.0), contact(1000.0)),
        sand_thickness_m=8.0 * SPACING_M,
        settings=RunSettings(end_time_s=700.0 / 12.0, **settings),
    )


def test_the_run_takes_the_longer_steps_in_the_mold_that_the_estimate_counts() -> None:
    prepared = prepare_solidification(CUBE.mesh, in_much_sand())
    steps = prepared.estimate.time_steps
    result = prepared.run().result
    assert result.time_step.step_count == steps
    record = result.provenance["time_step"]["long_mold_steps"]
    assert record is not None
    plan = LongStepPlan(
        CellBox(tuple(record["box_lower"]), tuple(record["box_upper"])), record["ratio"]
    )
    assert steps is not None
    assert record["step_count"] == plan.count(steps).around > 0
    equal = prepare_solidification(CUBE.mesh, in_much_sand(long_mold_steps=False)).run().result
    assert equal.provenance["time_step"]["long_mold_steps"] is None


def test_the_duration_counts_the_time_of_both_kinds_of_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Clock:
        now_s = 0.0

        def perf_counter(self) -> float:
            return self.now_s

    clock = Clock()
    plans: list[CellBox] = []

    class Slow(NumpyUpdateStep):
        def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
            clock.now_s += 5.0
            return super().advance(old, new, time_step_s)

        def split(self, box: CellBox) -> SplitStep:
            plans.append(box)
            return SlowSplit()

    class SlowSplit:
        def advance_box(
            self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
        ) -> float:
            clock.now_s += 2.0
            return 0.0

        def advance_around(
            self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
        ) -> float:
            clock.now_s += 3.0
            return 0.0

    monkeypatch.setattr(time, "perf_counter", clock.perf_counter)
    kept: list[ConductionProblem] = []

    def factory(problem: ConductionProblem) -> UpdateStep:
        kept.append(problem)
        return Slow(problem)

    estimate = prepare_solidification(CUBE.mesh, in_much_sand(), update_step=factory).estimate
    plan = plan_long_steps(kept[0], (1,))
    assert plan is not None
    assert plans == [plan.box]
    assert estimate.time_steps is not None
    count = plan.count(estimate.time_steps)
    assert count.around > 0
    assert estimate.duration_s == pytest.approx(
        5.0 * count.whole + 2.0 * count.box + 3.0 * count.around
    )


def test_a_run_can_be_cancelled_within_a_long_step() -> None:
    class Cancelled(Exception):
        pass

    calls = iter(range(10_000))

    def check() -> None:
        if next(calls) == 600:
            raise Cancelled

    prepared = prepare_solidification(CUBE.mesh, in_much_sand(), check_cancelled=check)
    with pytest.raises(Cancelled):
        prepared.run(check_cancelled=check)
    assert next(calls) == 601


def test_the_duration_is_the_median_step_times_the_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock:
        now_s = 0.0

        def perf_counter(self) -> float:
            return self.now_s

    clock = Clock()

    class Slow(NumpyUpdateStep):
        taken = 0

        def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
            self.taken += 1
            clock.now_s += 100.0 if self.taken == 1 else 2.0
            return super().advance(old, new, time_step_s)

    monkeypatch.setattr(module, "time", clock)
    estimate = prepare_solidification(CUBE.mesh, inputs(), update_step=Slow).estimate
    # The first step takes 100 s and the others 2 s; there are 12 steps.
    assert estimate.duration_s == 24.0


def test_the_warnings_known_before_the_run_are_the_first_ones_of_the_result() -> None:
    given = inputs(pour_temperature_k=SourcedValue(1000.0, ()))
    prepared = prepare_solidification(CUBE.mesh, given)
    assert any("given without a source" in warning.message for warning in prepared.warnings)
    assert prepared.run().warnings[: len(prepared.warnings)] == prepared.warnings


@pytest.mark.parametrize(
    ("body", "quantities"),
    [
        (box((0.3, 0.0, 0.0), (0.32, 0.02, 0.02)), {"domain_body_cells"}),
        (box((-0.02, -0.02, 0.05), (0.02, 0.02, 0.07)), {"domain_body_without_metal_contact"}),
        (box((-0.02, -0.02, 0.02), (0.02, 0.02, 0.07)), {"domain_body_cells_outside"}),
        (box((-0.02, -0.02, 0.02), (0.02, 0.02, 0.04)), set()),
    ],
)
def test_a_body_in_a_wrong_place_is_known_before_the_run(
    body: SurfaceMesh, quantities: set[str]
) -> None:
    """Outside the mold, without contact, thicker than the sand, and right (#2841)."""
    chill = MoldAssemblyBody("chill 1", BodyRole.CHILL, body, "fictitious_chill")
    materials = by_id(
        *MATERIALS.values(), mold("fictitious_chill"), contact(100.0, "fictitious_chill")
    )
    # The sand is measured from the metal, so it is thick enough only for the free chill.
    sand_m = 0.06 if quantities == {"domain_body_without_metal_contact"} else 0.03
    prepared = prepare_solidification(
        CUBE.mesh, inputs(bodies=(chill,), materials=materials, sand_thickness_m=sand_m)
    )
    known = [w for w in prepared.warnings if str(w.quantity).startswith("domain_body")]
    assert {w.quantity for w in known} == quantities
    assert all("'chill 1'" in w.message for w in known)

    run = prepared.run()
    assert run.warnings[: len(prepared.warnings)] == prepared.warnings
    assert len(set(map(repr, run.warnings))) == len(run.warnings)


def test_the_warnings_about_the_inputs_are_known_before_the_run() -> None:
    sleeve = on_cube("sleeve", BodyRole.SLEEVE, "fictitious_sleeve")
    materials = by_id(
        alloy(family="gray_iron"),
        mold(),
        contact(1000.0),
        mold("fictitious_sleeve"),
        contact(100.0, "fictitious_sleeve"),
    )
    prepared = prepare_solidification(CUBE.mesh, inputs(bodies=(sleeve,), materials=materials))
    assert {
        "sand_moisture_evaporation_heat",
        "sleeve_reaction_heat",
        "solidification_alloy_family",
        f"contact_{SAND}.heat_transfer_coefficient_w_per_m2_k",
    } <= {w.quantity for w in prepared.warnings}


def test_a_thermocouple_in_a_doubtful_place_is_known_before_the_run() -> None:
    given = inputs(thermocouples=[Thermocouple("a", (0.02, 0.001, 0.001))])
    prepared = prepare_solidification(CUBE.mesh, given)
    [warning] = [w for w in prepared.warnings if w.quantity == "thermocouple_on_contact"]
    run = prepared.run()
    assert run.warnings.count(warning) == 1
    assert run.warnings[: len(prepared.warnings)] == prepared.warnings


def test_a_mold_too_hot_to_freeze_the_metal_is_known_before_the_run() -> None:
    hot = SourcedValue(900.0, ("FakeMold2000",))
    prepared = prepare_solidification(CUBE.mesh, inputs(mold_temperature_k=hot))
    [warning] = [w for w in prepared.warnings if w.quantity == "coldest_temperature_k"]
    assert "the mold starts at 900 K" in warning.message
    assert f"the liquidus of {ALLOY} (800 K)" in warning.message
    assert prepared.run().warnings.count(warning) == 1

    air = Convection(1000.0, 300.0, "FakeAir2000")
    cooled = inputs(mold_temperature_k=hot, outer=OuterConditions({Side.Z_MAX: air}))
    prepared = prepare_solidification(CUBE.mesh, cooled)
    assert "coldest_temperature_k" not in {w.quantity for w in prepared.warnings}


def test_the_curves_count_in_the_memory() -> None:
    points = tuple(Thermocouple(f"point {i}", (0.02, 0.02, 0.02)) for i in range(400))
    given = inputs(settings=RunSettings(end_time_s=200.0), thermocouples=points)
    prepared = prepare_solidification(CUBE.mesh, given)
    tracemalloc.start()
    try:
        prepared.run()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert prepared.estimate.memory_bytes == pytest.approx(peak, rel=0.1)
    # The fields alone are far below the limit, the curves are above it.
    with pytest.raises(RunRefusedError, match="bytes of memory") as caught:
        prepare_solidification(CUBE.mesh, given, limits=RunLimits(max_memory_bytes=10**7))
    assert caught.value.estimate.time_steps == 2400


def test_a_run_shorter_than_the_trial_is_estimated() -> None:
    prepared = prepare_solidification(CUBE.mesh, inputs(settings=RunSettings(end_time_s=0.01)))
    assert prepared.estimate.time_steps == 1
    assert prepared.estimate.duration_s is not None
    assert prepared.run().result.time_step.step_count == 1


@pytest.mark.parametrize("end_s", [0.1, 0.3, 0.7, 1.0, 2.1, 12.3, 30.6, 31.8, 100.0])
@pytest.mark.parametrize("step_s", [0.1, 0.07, 0.15, 0.18, 1.0 / 3.0, 0.3])
def test_the_step_count_is_that_of_the_solver(end_s: float, step_s: float) -> None:
    index = 0
    while index * step_s < end_s:
        index += 1
    assert _step_count(end_s, step_s) == index


@pytest.mark.parametrize(
    ("end_s", "step_s"), [(1.0, 1e-320), (1e300, 1.0), (1.0, 1e-300), (1e16, 1.0), (2.0**53, 1.0)]
)
def test_more_steps_than_a_float_can_count_are_refused(end_s: float, step_s: float) -> None:
    # Issue #2575: neighboring whole numbers are the same float there, so the count was not exact,
    # and for far more steps the search for it did not end.
    with pytest.raises(ValueError, match="too short to reach"):
        _step_count(end_s, step_s)
    assert _step_count(2.0**53 - 1.0, 1.0) == 2**53 - 1


@pytest.mark.parametrize("model", ["cp_latent", "enthalpy"])
@pytest.mark.parametrize(
    ("step", "outputs"),
    [
        (NumpyUpdateStep, ()),
        (NumpyUpdateStep, (0.0, 0.05, 0.1)),
        (NativeUpdateStep, ()),
        (NativeUpdateStep, (0.0, 0.05, 0.1)),
        # All inside the last time step. The peak of the NumPy step comes before they are stored.
        (NativeUpdateStep, (0.21, 0.22, 0.23)),
    ],
)
@pytest.mark.parametrize("sand_m", [0.01, 0.15])
def test_the_memory_of_the_estimate_is_that_of_the_run(
    outputs: tuple[float, ...], sand_m: float, model: str, step: UpdateStepFactory
) -> None:
    prepared = prepare_solidification(
        t0.cube(0.6).mesh,
        inputs(
            materials=MATERIALS if model == "cp_latent" else {**MATERIALS, ALLOY: tabulated()},
            sand_thickness_m=sand_m,
            settings=RunSettings(end_time_s=0.25, output_times_s=outputs),
        ),
        update_step=step,
    )
    tracemalloc.start()
    try:
        prepared.run()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    # Measured: 1.8 % low to 0.8 % high on these domains, which are smaller than those the constant
    # comes from. The rest is room for another version of NumPy. With the native step the solid
    # fraction, which an enthalpy table does not need, is counted all the same.
    unused = 8 * prepared.estimate.cells if step is NativeUpdateStep and model == "enthalpy" else 0
    assert 0.96 * peak <= prepared.estimate.memory_bytes <= 1.04 * peak + unused


@pytest.mark.parametrize("step", [NumpyUpdateStep, NativeUpdateStep])
def test_the_memory_with_longer_steps_in_the_mold_is_that_of_the_estimate(
    step: UpdateStepFactory,
) -> None:
    """In the estimate itself too: it must not need more than the run that it speaks about."""
    given = inputs(
        materials=by_id(alloy(), mold(c_p=1000.0), contact(1000.0)),
        sand_thickness_m=0.15,
        settings=RunSettings(end_time_s=310.0 / 12.0, output_times_s=(25.7,)),
    )
    tracemalloc.start()
    try:
        prepared = prepare_solidification(t0.cube(0.3).mesh, given, update_step=step)
        prepare_peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.reset_peak()
        result = prepared.run().result
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    record = result.provenance["time_step"]["long_mold_steps"]
    assert record is not None
    assert record["step_count"] > 0
    cells = prepared.estimate.cells
    assert peak / prepared.estimate.memory_bytes == pytest.approx(1.0, abs=0.08), peak / cells
    assert prepare_peak <= 1.02 * prepared.estimate.memory_bytes, prepare_peak / cells


def test_the_memory_of_the_estimate_counts_the_metal_contents() -> None:
    ball = t0.sphere(0.02).mesh
    counted, full = (
        prepare_solidification(ball, inputs(spacing_m=0.004, metal_contents=on))
        for on in (True, False)
    )
    contents = counted.domain.metal_contents
    assert contents is not None
    # Those of the domain and those of the solver; other steps can need a little more too.
    assert counted.estimate.memory_bytes - full.estimate.memory_bytes >= 2 * (
        contents.cells.nbytes + contents.contents.nbytes
    )


@pytest.mark.parametrize("step", [NumpyUpdateStep, NativeUpdateStep])
def test_the_memory_with_metal_contents_is_that_of_the_estimate(step: UpdateStepFactory) -> None:
    """The run ends before the metal is solid: the volume that is left is its peak."""
    prepared = prepare_solidification(
        t0.cylinder(0.3, 0.6).mesh,
        inputs(sand_thickness_m=0.01, settings=RunSettings(end_time_s=0.25)),
        update_step=step,
    )
    contents = prepared.domain.metal_contents
    assert contents is not None
    assert len(contents.cells) > 0
    tracemalloc.start()
    try:
        prepared.run()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    # Measured: 0.1 % low to 1.6 % high.
    assert 0.96 * peak <= prepared.estimate.memory_bytes <= 1.04 * peak


def test_the_memory_of_the_estimate_counts_the_bodies_of_the_cells() -> None:
    # A plate with two risers; the box of the metal has 60 x 60 x 40 cells.
    plate = ((0.0, 0.0, 0.0), (0.6, 0.6, 0.2))
    risers = [((a, 0.0, 0.2), (b, 0.2, 0.4)) for a, b in ((0.0, 0.2), (0.4, 0.6))]
    settings = RunSettings(end_time_s=0.25)
    bodies = tuple(
        MoldAssemblyBody(f"riser {n}", BodyRole.RISER, box(*ends)) for n, ends in enumerate(risers)
    )
    prepared = prepare_solidification(box(*plate), inputs(bodies=bodies, settings=settings))
    body_ids = prepared.domain.body_ids
    assert body_ids is not None
    assert body_ids.nbytes == 60 * 60 * 40
    tracemalloc.start()
    try:
        prepared.run()
        # They are there before the run starts and stay while it runs.
        peak = tracemalloc.get_traced_memory()[1] + body_ids.nbytes
    finally:
        tracemalloc.stop()
    assert 0.96 * peak <= prepared.estimate.memory_bytes <= 1.04 * peak
    # The same metal as one body takes the same memory without them.
    union = t0.boxes_union_mesh([plate, *risers])
    mesh = SurfaceMesh.from_arrays(union.vertices, union.faces, merge_vertices=False)
    one = prepare_solidification(mesh, inputs(settings=settings))
    assert one.domain.body_ids is None
    assert one.estimate.metal_cells == prepared.estimate.metal_cells
    assert prepared.estimate.memory_bytes - one.estimate.memory_bytes == body_ids.nbytes


def niyama_observer() -> Niyama:
    return Niyama(EvaluationTemperature(temperature_k=790.0, source="fictitious"))


# 75 and 12 % of the cells are metal. With so much sand the larger cube takes ten times longer.
@pytest.mark.parametrize(("size_m", "sand_m"), [(0.2, 0.01), (0.1, 0.05)])
@pytest.mark.parametrize("name", ["niyama", "liquid_regions", "both"])
def test_the_memory_of_the_estimate_counts_the_observers(
    size_m: float, sand_m: float, name: str
) -> None:
    niyama, regions = niyama_observer(), LiquidRegions()
    by_name: dict[str, list[EstimatedObserver]] = {
        "niyama": [niyama],
        "liquid_regions": [regions],
        "both": [niyama, regions],
    }
    observers = by_name[name]
    # Little latent heat: the metal is solid after a third of the steps, in the same memory.
    quick = alloy(latent_heat_j_per_kg=2e3)
    given = inputs(
        materials=by_id(quick, mold(c_p=10000.0), contact(1000.0)),
        spacing_m=0.005,
        sand_thickness_m=sand_m,
        settings=RunSettings(end_time_s=200.0, stop_when_solid=True),
    )
    plain = prepare_solidification(t0.cube(size_m).mesh, given)
    prepared = prepare_solidification(t0.cube(size_m).mesh, given, observers=observers)
    tracemalloc.start()
    try:
        run = prepared.run()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert all(body.last_solidification_time_s is not None for body in run.bodies)
    # The curves are counted up to the end time, which the run does not reach.
    steps = prepared.estimate.time_steps
    assert steps is not None
    unused = (steps - run.result.time_step.step_count) * module._CURVE_BYTES_PER_STEP
    estimated = prepared.estimate.memory_bytes - unused
    assert 0.96 * peak <= estimated <= 1.35 * peak
    assert prepared.estimate.memory_bytes - plain.estimate.memory_bytes == sum(
        observer.memory_bytes(prepared.domain.domain) for observer in observers
    )


def test_the_estimate_and_the_observers_work_with_an_open_top() -> None:
    niyama, regions = niyama_observer(), LiquidRegions()
    prepared = prepare_solidification(
        t0.cube(0.1).mesh,
        inputs(
            materials=by_id(alloy(), mold(c_p=10000.0), contact(1000.0)),
            open_casting_top=True,
            up=(0.0, 0.0, 1.0),
            mold_above_open_top_m=0.0,
            outer=OuterConditions(open_metal=Convection(1000.0, 300.0, "fictitious")),
            spacing_m=0.005,
            sand_thickness_m=0.01,
            settings=RunSettings(end_time_s=200.0, stop_when_solid=True),
        ),
        observers=[niyama, regions],
    )
    shape = prepared.domain.domain.shape
    assert shape == (24, 24, 22)  # no sand above the metal
    tracemalloc.start()
    try:
        run = prepared.run()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    steps = prepared.estimate.time_steps
    assert steps is not None
    unused = (steps - run.result.time_step.step_count) * module._CURVE_BYTES_PER_STEP
    assert 0.96 * peak <= prepared.estimate.memory_bytes - unused <= 1.35 * peak
    assert run.bodies[0].last_solidification_time_s is not None
    # The open top counts as a surface of the metal, and the metal is liquid from the start.
    assert np.all(niyama.result.surface_layer[2:22, 2:22, -1] == 1)
    assert regions.result.regions[0].start_s == 0.0


def test_a_memory_limit_can_refuse_a_run_because_of_its_observers() -> None:
    niyama = niyama_observer()
    given = inputs()  # few steps, so that the curves need less memory than the observer
    run_solidification(CUBE.mesh, given, observers=[niyama])
    before = niyama.result
    without = prepare_solidification(CUBE.mesh, given).estimate.memory_bytes
    limits = RunLimits(max_memory_bytes=without)
    prepare_solidification(CUBE.mesh, given, limits=limits)
    with pytest.raises(RunRefusedError, match="bytes of memory") as caught:
        run_solidification(CUBE.mesh, given, limits=limits, observers=[niyama])
    assert caught.value.estimate.time_steps is None  # refused before the trial takes memory
    assert niyama.result is before  # a refused run leaves an observer as it was


def test_an_observer_that_does_not_tell_its_memory_is_an_error_before_the_grid() -> None:
    class Silent:
        name = "silent"

    stages: list[str] = []
    with pytest.raises(TypeError, match=r"'silent' needs a method memory_bytes\(domain\)"):
        run_solidification(
            CUBE.mesh, inputs(), observers=cast(Any, [Silent()]), report_stage=stages.append
        )
    assert stages == []


def test_a_prepared_run_can_run_twice_with_its_observers() -> None:
    regions = LiquidRegions()
    prepared = prepare_solidification(CUBE.mesh, inputs(settings=UNTIL_SOLID), observers=[regions])
    prepared.run()
    first = regions.result
    prepared.run()
    assert regions.result is not first
    assert len(regions.result.regions) == len(first.regions) == 1


def test_a_run_above_a_limit_is_refused_with_its_estimate() -> None:
    with pytest.raises(RunRefusedError, match="12 time steps") as caught:
        run_solidification(CUBE.mesh, inputs(), limits=RunLimits(max_time_steps=11))
    assert caught.value.estimate.time_steps == 12
    assert run_solidification(CUBE.mesh, inputs(), limits=RunLimits(max_time_steps=12))

    with pytest.raises(RunRefusedError, match="on this machine"):
        run_solidification(CUBE.mesh, inputs(), limits=RunLimits(max_duration_s=1e-9))


def test_a_run_above_the_memory_limit_is_refused_before_a_step() -> None:
    def no_step(_: Any) -> NumpyUpdateStep:
        raise AssertionError("the run took its memory")

    with pytest.raises(RunRefusedError, match="bytes of memory") as caught:
        run_solidification(
            CUBE.mesh, inputs(), limits=RunLimits(max_memory_bytes=1000), update_step=no_step
        )
    assert caught.value.estimate.time_steps is None


def ring() -> SurfaceMesh:
    """The search for its thinnest wall takes a grid of 1.6 million cells."""
    ring = trimesh.creation.annulus(0.051, 0.06, 0.036, sections=64)
    return SurfaceMesh.from_arrays(ring.vertices, ring.faces, merge_vertices=False)


def test_a_memory_limit_refuses_a_large_grid_before_it_is_made(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[int] = []
    fill = voxelization.fill_material

    def counted(triangles_m: Any, layout: Any, *args: Any, **kwargs: Any) -> Any:
        made.append(layout.cell_count)
        return fill(triangles_m, layout, *args, **kwargs)

    monkeypatch.setattr(generate, "fill_material", counted)
    limit = 35 * 10**5
    # 0.6 m / 0.01 m and an empty layer on each side.
    cube = t0.cube(0.6).mesh
    with pytest.raises(RunRefusedError, match="grid of the casting has 238328 cells") as caught:
        prepare_solidification(cube, inputs(), limits=RunLimits(max_memory_bytes=limit))
    assert made == []
    assert "A coarser spacing_m takes less memory" in str(caught.value)
    assert caught.value.estimate.cells == 62**3
    assert caught.value.estimate.memory_bytes == 16 * 62**3
    assert caught.value.estimate.metal_cells is None
    # The automatic spacing starts coarse and is refused at the first pass that is too large.
    wall, limit = ring(), 25 * 10**6
    with pytest.raises(RunRefusedError, match=r"search for the thinnest wall.*coarse enough"):
        prepare_solidification(
            wall, inputs(spacing_m=None), limits=RunLimits(max_memory_bytes=limit)
        )
    assert made
    assert all(16 * cells <= limit for cells in made)


def test_a_grid_for_a_known_wall_is_not_refused_as_a_search() -> None:
    given = inputs(spacing_m=None, thinnest_wall_m=0.008)
    with pytest.raises(RunRefusedError, match="the voxel grid of the casting has") as caught:
        prepare_solidification(
            t0.cube(0.3).mesh, given, limits=RunLimits(max_memory_bytes=20 * 10**6)
        )
    assert "search" not in str(caught.value)


def test_a_memory_limit_refuses_a_domain_before_it_is_filled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def never(*_: Any) -> None:
        raise AssertionError("the domain was filled")

    monkeypatch.setattr(material_domain, "_paint", never)
    # The grid of the casting has 6 cells on a side, the domain 64.
    with pytest.raises(
        RunRefusedError, match="at least about 19660800 bytes of memory for 262144 cells"
    ) as caught:
        prepare_solidification(
            CUBE.mesh, inputs(sand_thickness_m=0.3), limits=RunLimits(max_memory_bytes=10**7)
        )
    assert caught.value.estimate.memory_bytes == 262_144 * module.NATIVE_RUN_BYTES_PER_CELL
    assert "less sand" in str(caught.value)


def test_a_memory_limit_that_the_run_keeps_does_not_change_the_grid() -> None:
    # The search for the thinnest wall takes a grid of 1.6 million cells, and the run has 500,000.
    wall = ring()
    given = inputs(spacing_m=None, sand_thickness_m=0.02)
    free = prepare_solidification(wall, given)
    held = prepare_solidification(
        wall, given, limits=RunLimits(max_memory_bytes=free.estimate.memory_bytes)
    )
    assert held.estimate.cells == free.estimate.cells
    assert held.domain.domain.spacing_m == free.domain.domain.spacing_m


@pytest.mark.parametrize("role", [BodyRole.RISER, BodyRole.CORE])
def test_a_memory_limit_refuses_a_large_body_before_it_is_filled(role: BodyRole) -> None:
    metal = role.category.is_metal
    size_m = (0.1, 0.1, 2.0) if metal else (2.0, 2.0, 3.0)
    body = MoldAssemblyBody(
        "long", role, box((0.0, 0.0, 0.05), size_m), None if metal else "fictitious_core"
    )
    materials = by_id(
        *MATERIALS.values(), mold("fictitious_core"), contact(500.0, "fictitious_core")
    )
    # The core is cut off at the end of the mold, so its box is far larger than the domain.
    limit = 300_000 if metal else 5 * 10**7
    tracemalloc.start()
    try:
        with pytest.raises(RunRefusedError, match="the box of body 'long' has"):
            prepare_solidification(
                CUBE.mesh,
                inputs(bodies=(body,), materials=materials),
                limits=RunLimits(max_memory_bytes=limit),
            )
        assert tracemalloc.get_traced_memory()[1] < 10**7
    finally:
        tracemalloc.stop()


def test_the_preparation_takes_less_memory_than_the_run() -> None:
    """The trial holds the states of the run, and the step limit works on a part of the grid."""
    tracemalloc.start()
    try:
        prepared = prepare_solidification(
            t0.cube(0.6).mesh,
            inputs(sand_thickness_m=0.3, settings=RunSettings(end_time_s=10.0)),
        )
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 0.7 * prepared.estimate.memory_bytes


def test_the_memory_of_the_trial_is_reported_before_it_is_taken() -> None:
    # Issue #3081: the estimate took 7.7 GB and nothing said so before.
    events: list[object] = []

    def step(problem: Any) -> NumpyUpdateStep:
        events.append("step")
        return NumpyUpdateStep(problem)

    prepared = prepare_solidification(
        CUBE.mesh, inputs(), update_step=step, report_trial=events.append
    )
    told = events[0]
    assert isinstance(told, RunEstimate)
    assert events[1:] == ["step"]
    assert told.time_steps is None
    assert (told.cells, told.metal_cells) == (
        prepared.estimate.cells,
        prepared.estimate.metal_cells,
    )
    events.clear()
    run_solidification(CUBE.mesh, inputs(), update_step=step, report_trial=events.append)
    assert events == [told, "step", "step"]  # the trial and the run
    # The rest is the cooling curves, whose length the trial finds.
    assert 0.9 * prepared.estimate.memory_bytes < told.memory_bytes
    assert told.memory_bytes <= prepared.estimate.memory_bytes


def test_the_report_of_the_trial_can_stop_it_and_a_refused_run_has_none() -> None:
    def no_step(_: Any) -> NumpyUpdateStep:
        raise AssertionError("the trial took its memory")

    def stop(_: RunEstimate) -> None:
        raise InterruptedError("not enough memory")

    with pytest.raises(InterruptedError, match="not enough memory"):
        prepare_solidification(CUBE.mesh, inputs(), update_step=no_step, report_trial=stop)
    with pytest.raises(RunRefusedError, match="bytes of memory"):
        prepare_solidification(
            CUBE.mesh, inputs(), limits=RunLimits(max_memory_bytes=1000), report_trial=stop
        )
    with pytest.raises(TypeError, match="report_trial"):
        prepare_solidification(CUBE.mesh, inputs(), report_trial=cast(Any, 1))


def test_a_time_step_of_the_caller_is_named_as_the_reason() -> None:
    settings = RunSettings(end_time_s=0.25, time_step_s=0.1)
    estimate = prepare_solidification(CUBE.mesh, inputs(settings=settings)).estimate
    # 0.1, 0.1 and a last step of 0.05 s.
    assert (estimate.time_step_s, estimate.time_steps) == (0.1, 3)
    with pytest.raises(RunRefusedError, match=r"the inputs give the time step.*a longer one"):
        run_solidification(CUBE.mesh, inputs(settings=settings), limits=RunLimits(max_time_steps=2))
    with pytest.raises(RunRefusedError, match=r"on this machine.*time step of 0\.1 s: a longer"):
        run_solidification(
            CUBE.mesh, inputs(settings=settings), limits=RunLimits(max_duration_s=1e-9)
        )
    settings = RunSettings(end_time_s=0.25, safety_factor=0.01)
    with pytest.raises(RunRefusedError, match=r"times the safety factor 0\.01.*a larger safety"):
        run_solidification(CUBE.mesh, inputs(settings=settings), limits=RunLimits(max_time_steps=2))


def test_several_exceeded_limits_are_named_together() -> None:
    limits = RunLimits(max_time_steps=1, max_duration_s=1e-9)
    with pytest.raises(RunRefusedError) as caught:
        run_solidification(CUBE.mesh, inputs(), limits=limits)
    assert len(caught.value.exceeded) == 2


def test_the_cell_limit_holds_for_the_grid_and_the_domain() -> None:
    with pytest.raises(CellLimitError) as caught:
        run_solidification(PLATE.mesh, inputs(), limits=RunLimits(max_cells=150))
    assert "the grid would have" in str(caught.value)
    with pytest.raises(CellLimitError, match="domain"):
        run_solidification(CUBE.mesh, inputs(), limits=RunLimits(max_cells=8**3 - 1))


def _boxes(
    *corners_m: tuple[tuple[float, float, float], tuple[float, float, float]],
) -> SurfaceMesh:
    union = t0.boxes_union_mesh(list(corners_m))
    return SurfaceMesh.from_arrays(union.vertices, union.faces, merge_vertices=False)


def _automatic(mesh: SurfaceMesh, max_cells: int, **changes: Any) -> PreparedSolidification:
    """Without the cell budget, so that only the thinnest wall and the limit count."""
    limits = RunLimits(max_cells=max_cells)
    with patch.object(solidification, "AUTO_SPACING_CELL_BUDGET", 1):
        return prepare_solidification(mesh, inputs(spacing_m=None, **changes), limits=limits)


def test_an_automatic_spacing_uses_the_cell_budget() -> None:
    wall = _automatic(CUBE.mesh, 100_000_000)
    prepared = prepare_solidification(CUBE.mesh, inputs(spacing_m=None))
    assert (wall.spacing_source, prepared.spacing_source) == ("thinnest_wall", "cell_budget")
    cells = prepared.domain.domain.cell_count
    assert 400_000 < cells <= solidification.AUTO_SPACING_CELL_BUDGET == 500_000
    assert wall.domain.domain.cell_count < 0.01 * cells
    provenance = prepared._provenance
    assert provenance["spacing"] == {"source": "cell_budget", "cell_budget": 500_000}
    assert provenance["grid"]["generation"]["spacing_mode"] == "auto"


def test_the_cell_budget_makes_no_grid_coarser() -> None:
    """Four voxels across a wall of 2 mm need more cells than the budget."""
    thin = box((0.0, 0.0, 0.0), (0.03, 0.03, 0.002))
    prepared = prepare_solidification(thin, inputs(spacing_m=None))
    assert prepared.spacing_source == "thinnest_wall"
    assert prepared.domain.domain.cell_count > solidification.AUTO_SPACING_CELL_BUDGET
    wall = _automatic(thin, 100_000_000)
    assert prepared.domain.domain.spacing_m == wall.domain.domain.spacing_m


def test_the_cell_budget_stays_within_the_cell_limit() -> None:
    limits = RunLimits(max_cells=50_000)
    prepared = prepare_solidification(CUBE.mesh, inputs(spacing_m=None), limits=limits)
    assert prepared.spacing_source == "cell_limit"
    assert not any("finer voxel spacing" in w.message for w in prepared.warnings)
    assert 30_000 < prepared.domain.domain.cell_count <= 50_000


def test_a_long_core_does_not_use_up_the_cell_budget() -> None:
    """The mold cuts the core off, so its length adds no cells."""
    core = MoldAssemblyBody(
        name="core",
        role=BodyRole.CORE,
        surface_mesh=box((0.04, 0.01, 0.01), (1.04, 0.03, 0.03)),
        material=SAND,
    )
    plain = prepare_solidification(CUBE.mesh, inputs(spacing_m=None))
    cored = prepare_solidification(CUBE.mesh, inputs(spacing_m=None, bodies=(core,)))
    assert cored.spacing_source == "cell_budget"
    assert cored.domain.domain.spacing_m == plain.domain.domain.spacing_m


def test_a_small_difference_in_thickness_is_no_warning_on_the_grid_of_the_budget() -> None:
    """A cube of 60 mm with a step of 5 mm: the smaller section has dozens of voxels."""
    vertices = [
        (x, y, z)
        for y in (0.0, 0.06)
        for x, z in ((0, 0), (0.06, 0), (0.06, 0.055), (0.03, 0.055), (0.03, 0.06), (0, 0.06))
    ]
    side = [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 5)]
    faces = [*side, *((a + 6, c + 6, b + 6) for a, b, c in side)]
    for a in range(6):
        b = (a + 1) % 6
        faces += [(a, b + 6, b), (a, a + 6, b + 6)]
    stepped = SurfaceMesh.from_arrays(np.array(vertices), np.array(faces), merge_vertices=False)
    prepared = prepare_solidification(stepped, inputs(spacing_m=None))
    assert prepared.spacing_source == "cell_budget"
    raw = generate_voxel_grid(stepped, prepared.domain.domain.spacing_m)
    quantity = "hidden_section_thickness_m"
    assert quantity in {w.quantity for w in raw.warnings}
    assert quantity not in {w.quantity for w in prepared.warnings}


def test_a_narrow_place_is_named_only_when_the_grid_of_the_budget_is_too_coarse_for_it() -> None:
    # A block of 120 x 100 x 100 mm with two round voids, 12 or 5 mm apart.
    for gap_m, resolved in ((0.012, True), (0.005, False)):
        parts = [trimesh.creation.box((0.12, 0.1, 0.1))]
        for side in (-1.0, 1.0):
            void = trimesh.creation.icosphere(subdivisions=3, radius=0.008)
            void.apply_translation((side * (0.5 * gap_m + 0.008), 0.0, 0.0))
            void.invert()
            parts.append(void)
        joined = trimesh.Trimesh(
            *trimesh.util.append_faces(
                [part.vertices for part in parts], [part.faces for part in parts]
            ),
            process=False,
        )
        mesh = SurfaceMesh.from_arrays(joined.vertices, joined.faces, merge_vertices=False)
        prepared = prepare_solidification(mesh, inputs(spacing_m=None))
        assert prepared.spacing_source == "cell_budget"
        spacing_m = prepared.domain.domain.spacing_m
        raw = generate_voxel_grid(mesh, spacing_m)
        (place,) = [w for w in raw.warnings if w.quantity == NARROW_PLACE_QUANTITY]
        assert place.value is not None
        assert (place.value >= MIN_VOXELS_ACROSS_WALL * max(spacing_m)) == resolved
        named = NARROW_PLACE_QUANTITY in {w.quantity for w in prepared.warnings}
        assert named != resolved


def test_a_wall_that_only_the_grid_of_the_budget_shows_is_named() -> None:
    """A ledge of 3 mm on a cube of 80 mm, which the grid of the thinnest wall misses."""
    ledge = t0.boxes_union_mesh(
        [((0.0, 0.0, 0.0), (0.08, 0.08, 0.08)), ((0.08, 0.03, 0.03), (0.095, 0.036, 0.033))]
    )
    mesh = SurfaceMesh.from_arrays(ledge.vertices, ledge.faces, merge_vertices=False)
    prepared = prepare_solidification(mesh, inputs(spacing_m=None))
    assert prepared.spacing_source == "cell_budget"
    assert "voxels_across_thinnest_wall" in {w.quantity for w in prepared.warnings}


def test_a_given_spacing_ignores_the_cell_budget() -> None:
    prepared = prepare_solidification(CUBE.mesh, inputs(spacing_m=0.01))
    assert prepared.spacing_source == "given"
    assert prepared.domain.domain.spacing_m == pytest.approx((0.01, 0.01, 0.01))


def test_the_warnings_about_a_given_spacing_do_not_ask_for_the_thinnest_wall() -> None:
    """Issue #3247: next to a given spacing the thinnest wall does not change the grid."""
    plate = _boxes(((0.0, 0.0, 0.0), (0.12, 0.08, 0.015)))
    # The step has fewer than 4 voxels, and its thickness is left out of the estimate.
    step = _boxes(((0.0, 0.0, 0.0), (0.06, 0.04, 0.04)), ((0.06, 0.0, 0.0), (0.075, 0.04, 0.02)))
    quantities = set()
    for mesh, spacing_m in ((plate, 0.005), (step, 0.006)):
        given = inputs(spacing_m=spacing_m)
        prepared = prepare_solidification(mesh, given)
        walled = prepare_solidification(mesh, replace(given, thinnest_wall_m=0.01))
        assert walled.domain.domain.spacing_m == prepared.domain.domain.spacing_m
        for run in (prepared, walled):
            # The solver gives those of the domain again, and the record keeps those of the grid.
            texts = [(w.quantity, w.message) for w in run.warnings]
            texts += [(w.quantity, w.message) for w in run.domain.warnings]
            recorded = run._provenance["grid"]["generation"]["warnings"]
            assert recorded
            texts += [(w["quantity"], w["message"]) for w in recorded]
            for quantity, text in texts:
                assert not re.search("(give|as|or) the thinnest wall", text)
                if "give a finer voxel spacing" in text:
                    quantities.add(quantity)
    assert quantities >= {
        "voxels_across_thinnest_wall",
        "thin_section_fraction",
        NARROW_PLACE_QUANTITY,
    }


def test_the_warnings_about_an_automatic_spacing_still_ask_for_the_thinnest_wall() -> None:
    ledge = _boxes(((0.0, 0.0, 0.0), (0.08, 0.08, 0.08)), ((0.08, 0.0, 0.0), (0.097, 0.002, 0.002)))
    prepared = prepare_solidification(ledge, inputs(spacing_m=None))
    assert any(EXPLICIT_INPUT_ADVICE in w.message for w in prepared.warnings)


def test_an_automatic_spacing_that_fits_with_the_sand_is_kept() -> None:
    """Issue #3041: only a domain above the limit gets another grid."""
    free = _automatic(PLATE.mesh, 100_000_000)
    exact = _automatic(PLATE.mesh, free.domain.domain.cell_count)
    assert exact.spacing_source == "thinnest_wall"
    assert exact.domain.domain.spacing_m == free.domain.domain.spacing_m
    assert "spacing_m" not in {w.quantity for w in exact.warnings}


@pytest.mark.parametrize("max_cells", [42_000, 30_000, 20_000, 8_000])
def test_an_automatic_spacing_makes_room_for_the_sand(max_cells: int) -> None:
    """The plate alone fits the limit, but not with its sand (issue #3041)."""
    free = _automatic(PLATE.mesh, 100_000_000)
    prepared = _automatic(PLATE.mesh, max_cells)
    domain = prepared.domain.domain
    assert prepared.spacing_source == "cell_limit"
    assert domain.cell_count <= max_cells < free.domain.domain.cell_count
    (limited,) = [w for w in prepared.warnings if w.quantity == "spacing_m"]
    assert limited.value == pytest.approx(max(domain.spacing_m))
    assert limited.value is not None
    assert limited.value > max(free.domain.domain.spacing_m)
    assert "with its mold forces a voxel spacing" in limited.message
    assert f"spacing of {1000.0 * limited.value:.6g} mm instead of" in limited.message
    left = 0.02 / max(domain.spacing_m)
    few = [w for w in prepared.warnings if w.quantity == "voxels_across_thinnest_wall"]
    assert [w.value for w in few] == ([] if left > 3.999 else [pytest.approx(left)])
    assert not any("give a finer voxel spacing" in w.message for w in prepared.warnings)
    # Nearly the finest that fits: a voxel less across the plate's 0.1 m would not.
    finer = 0.1 / (round(0.1 / max(domain.spacing_m[1:])) + 2)
    with pytest.raises(CellLimitError):
        prepare_solidification(
            PLATE.mesh, inputs(spacing_m=finer), limits=RunLimits(max_cells=max_cells)
        )


def test_the_voxel_size_leaves_room_for_a_riser_and_a_thicker_side() -> None:
    riser = MoldAssemblyBody("riser", BodyRole.RISER, box((0.0, 0.0, 0.02), (0.04, 0.04, 0.09)))
    sand = [[0.02, 0.05], [0.02, 0.02], [0.03, 0.02]]
    changes: dict[str, Any] = {"bodies": [riser], "sand_thickness_m": sand}
    free = _automatic(PLATE.mesh, 100_000_000, **changes)
    for share in (0.9, 0.5, 0.25):
        limit = int(share * free.domain.domain.cell_count)
        assert _automatic(PLATE.mesh, limit, **changes).domain.domain.cell_count <= limit


@pytest.mark.parametrize("above_m", [0.0, 0.1, 0.3])
def test_only_the_side_of_the_open_top_has_the_height_of_the_mold(above_m: float) -> None:
    changes: dict[str, Any] = {
        "open_casting_top": True,
        "up": UP,
        "mold_above_open_top_m": above_m,
        "outer": OuterConditions(open_metal=Convection(10.0, 300.0, "fictitious")),
    }
    free = _automatic(PLATE.mesh, 100_000_000, **changes)
    limit = free.domain.domain.cell_count - 1
    prepared = _automatic(PLATE.mesh, limit, **changes)
    assert prepared.domain.domain.cell_count <= limit
    # One voxel less across the plate, not a multiple of the voxel size.
    assert max(prepared.domain.domain.spacing_m) < 1.05 * max(free.domain.domain.spacing_m)


def test_no_warning_advises_a_finer_grid_when_the_limit_set_it() -> None:
    top = t0.cylinder(0.02, 0.07)
    vertices = top.mesh.vertices_m + np.array([0.05, 0.05, 0.02 - top.mesh.bounds_m[0, 2]])
    riser = SurfaceMesh.from_arrays(vertices, top.mesh.faces)
    changes: dict[str, Any] = {
        "bodies": [MoldAssemblyBody("riser", BodyRole.RISER, riser, open_top=True)],
        "up": UP,
        "outer": OuterConditions(open_metal=Convection(10.0, 300.0, "fictitious")),
    }
    free = _automatic(PLATE.mesh, 100_000_000, **changes)
    assert any("a finer grid makes" in w.message for w in free.warnings)
    limited = _automatic(PLATE.mesh, free.domain.domain.cell_count // 4, **changes)
    assert "spacing_m" in {w.quantity for w in limited.warnings}
    assert not any("finer grid makes" in w.message for w in limited.warnings)


def test_a_fin_lost_at_the_cell_limit_brings_no_advice_for_a_finer_grid() -> None:
    union = t0.boxes_union_mesh(
        [((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.04, 0.0, 0.0213), (0.08, 0.04, 0.0218))]
    )
    finned = SurfaceMesh.from_arrays(union.vertices, union.faces, merge_vertices=False)
    prepared = _automatic(finned, 3_500, thinnest_wall_m=0.02)
    messages = [w.message for w in prepared.warnings]
    assert any("is not resolved by the voxel grid" in message for message in messages)
    assert not any("give a finer voxel spacing" in message for message in messages)


def test_the_automatic_grid_is_not_refined_to_the_cells_of_the_analysis() -> None:
    # The analysis refines a small grid for its hot spots; a simulation has its own budget.
    analysis = analyze_casting_model(PLATE.mesh).analysis.grid
    grid = _automatic(PLATE.mesh, 100_000_000).domain.domain
    assert 0.9 * ANALYSIS_GRID_CELLS < analysis.cell_count <= ANALYSIS_GRID_CELLS
    assert max(grid.spacing_m) > 4.0 * analysis.max_spacing_m


def test_a_fin_lost_on_the_finest_grid_of_the_limit_brings_no_advice_for_a_finer_one() -> None:
    """The limit is below the cell budget, so it sets the spacing though the wall needs less."""
    union = t0.boxes_union_mesh(
        [((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.04, 0.0, 0.0213), (0.08, 0.04, 0.0218))]
    )
    finned = SurfaceMesh.from_arrays(union.vertices, union.faces, merge_vertices=False)
    prepared = prepare_solidification(
        finned,
        inputs(spacing_m=None, thinnest_wall_m=0.02),
        limits=RunLimits(max_cells=100_000),
    )
    assert prepared.spacing_source == "cell_limit"
    lost = [w.message for w in prepared.warnings if w.quantity == "unresolved_surface_fraction"]
    assert lost
    assert all("the cell limit does not allow a finer voxel spacing" in text for text in lost)


def test_the_warning_about_a_hidden_section_stays_on_the_coarser_grid() -> None:
    block = _boxes(((0.0, 0.0, 0.0), (0.06, 0.04, 0.04)), ((0.02, 0.01, 0.04), (0.04, 0.03, 0.055)))
    # The sides of the boss lean, or the search on the surface would name it with its width.
    vertices = block.vertices_m.copy()
    top = vertices[:, 2] > 0.054
    vertices[top] = (0.03, 0.02, 0.055) + 0.6 * (vertices[top] - (0.03, 0.02, 0.055))
    boss = SurfaceMesh.from_arrays(vertices, block.faces)
    free = _automatic(boss, 100_000_000)
    # The section of 14 mm in the boss has 7.8 voxels, then 5.3, then 2.1.
    resolved = _automatic(boss, 1_000_000, sand_thickness_m=0.1)
    coarse = _automatic(boss, 80_000, sand_thickness_m=0.1)
    for prepared, end in (
        (free, SECTION_RESOLVED),
        (resolved, SECTION_RESOLVED),
        (coarse, f"if that section is relevant, {EXPLICIT_WALL_ADVICE}"),
    ):
        (hidden,) = [w for w in prepared.warnings if w.quantity == "hidden_section_thickness_m"]
        assert hidden.message.endswith(end)
        assert hidden.value is not None
        # The voxels are counted on the grid that is used, not on the first one.
        voxels = hidden.value / max(prepared.domain.domain.spacing_m)
        assert (voxels >= MIN_VOXELS_ACROSS_WALL) == (end == SECTION_RESOLVED)
        if end == SECTION_RESOLVED:
            assert f"about {voxels:.2g} voxels across that section" in hidden.message


def test_the_warning_about_a_narrow_place_stays_on_the_coarser_grid() -> None:
    step = _boxes(((0.0, 0.0, 0.0), (0.06, 0.04, 0.04)), ((0.06, 0.0, 0.0), (0.07, 0.04, 0.02)))
    free = _automatic(step, 100_000_000)
    # The 20 mm of the step have 12 voxels, then 4.5, then 3.1.
    resolved = _automatic(step, 200_000, sand_thickness_m=0.1)
    coarse = _automatic(step, 80_000, sand_thickness_m=0.1)
    findings = set()
    for prepared, end in (
        (free, PLACE_RESOLVED),
        (resolved, PLACE_RESOLVED),
        (coarse, "if that place is relevant, give its thickness as the thinnest wall"),
    ):
        (place,) = [w for w in prepared.warnings if w.quantity == NARROW_PLACE_QUANTITY]
        assert place.value == pytest.approx(0.02, rel=0.02)
        finding, _, advice = place.message.rpartition("; ")
        findings.add(finding)
        assert advice.endswith(end)
        # The voxels are counted on the grid that is used, not on the first one.
        voxels = 0.02 / max(prepared.domain.domain.spacing_m)
        assert (voxels >= MIN_VOXELS_ACROSS_WALL) == (end == PLACE_RESOLVED)
        if end == PLACE_RESOLVED:
            assert f"about {voxels:.2g} across that place" in advice
    # It names a place of the model, whatever the grid.
    assert len(findings) == 1
    for prepared in (resolved, coarse):
        assert prepared.spacing_source == "cell_limit"
        assert not any("give a finer voxel spacing" in w.message for w in prepared.warnings)


def test_the_grid_of_the_cell_limit_keeps_what_is_known_from_the_first_one() -> None:
    """The record says which spacing the wall asked for, and the wall is the one of that grid."""
    free = _automatic(PLATE.mesh, 100_000_000)
    limited = _automatic(PLATE.mesh, 20_000)
    first, second = (p._provenance["grid"]["generation"] for p in (free, limited))
    assert second["spacing_mode"] == "auto"
    for key in (
        "requested_spacing_m",
        "thinnest_wall_m",
        "thinnest_wall_source",
        "thinnest_wall_uncertainty_m",
    ):
        assert second[key] == first[key]
    (warning,) = [w for w in limited.warnings if w.quantity == "spacing_m"]
    wanted_m, used_m = max(first["requested_spacing_m"]), max(limited.domain.domain.spacing_m)
    assert (
        f"spacing of {1000.0 * used_m:.6g} mm instead of {1000.0 * wanted_m:.6g} mm"
        in warning.message
    )


def _beside_the_plate(name: str, length_m: float) -> MoldAssemblyBody:
    """A core against the side of the plate, ``length_m`` long and away from it."""
    mesh = box((0.05, -0.01, -0.01), (0.05 + length_m, 0.01, 0.01))
    return MoldAssemblyBody(name, BodyRole.CORE, mesh, SAND)


def test_only_a_core_that_makes_the_grid_coarser_is_named() -> None:
    """The short core ends inside the sand around the plate, the long one reaches far out of it."""
    short, long = _beside_the_plate("short", 0.005), _beside_the_plate("long", 10.0)
    limited = _automatic(PLATE.mesh, 60_000, bodies=[short, long])
    (warning,) = [w for w in limited.warnings if w.quantity == "spacing_m"]
    assert "because of the size of 'long': cut to the region around the casting" in warning.message
    # Without the long one the limit is the only reason.
    limited = _automatic(PLATE.mesh, 20_000, bodies=[short])
    (warning,) = [w for w in limited.warnings if w.quantity == "spacing_m"]
    assert "because of the size" not in warning.message


def test_a_model_that_fits_at_no_spacing_is_refused_with_the_reason() -> None:
    """A core of 1000 km: even with one voxel across the plate its box is too large."""
    with pytest.raises(CellLimitError, match=r"box of 'long' is too large for max_cells=1000") as e:
        _automatic(PLATE.mesh, 1_000, bodies=[_beside_the_plate("long", 1e6)])
    assert "cut 'long' to the region around the casting" in str(e.value)


def test_the_grid_of_the_budget_keeps_a_given_wall() -> None:
    """The wall is given as 30 mm, and the plate has 20 mm: the given one counts on both grids."""
    prepared = prepare_solidification(PLATE.mesh, inputs(spacing_m=None, thinnest_wall_m=0.03))
    assert prepared.spacing_source == "cell_budget"
    record = prepared._provenance["grid"]["generation"]
    assert (record["thinnest_wall_m"], record["thinnest_wall_source"]) == (0.03, "given")


def test_a_body_in_the_wrong_unit_is_named_with_an_automatic_spacing() -> None:
    riser = MoldAssemblyBody("riser", BodyRole.RISER, box((0.0, 0.0, 0.02), (0.04, 0.04, 5.0)))
    with pytest.raises(CellLimitError, match=r"box of body 'riser'.*; check the length unit"):
        _automatic(PLATE.mesh, 60_000, bodies=[riser])


def test_an_automatic_spacing_is_refused_below_two_voxels_across_the_wall() -> None:
    with pytest.raises(
        CellLimitError, match=r"only 1\.\d+ voxels across the thinnest wall of 0\.02 m"
    ):
        _automatic(PLATE.mesh, 1_000)
    # Exactly two are enough.
    prepared = _automatic(PLATE.mesh, 1_500)
    assert max(prepared.domain.domain.spacing_m) == pytest.approx(0.01)


@pytest.mark.parametrize(("spacing_m", "what"), [(0.004, "domain"), (0.002, "grid")])
def test_the_refusal_of_a_given_spacing_names_one_that_fits(spacing_m: float, what: str) -> None:
    limits = RunLimits(max_cells=8_000)
    with pytest.raises(CellLimitError) as caught:
        prepare_solidification(PLATE.mesh, inputs(spacing_m=spacing_m), limits=limits)
    # The command line and the window keep only what stands before the semicolon.
    reason = str(caught.value).split(";")[0]
    assert reason.startswith(f"the {what} would have")
    named = re.search(r"a spacing of (\S+) m would fit", reason)
    assert named is not None
    fitting = inputs(spacing_m=float(named[1]))
    prepared = prepare_solidification(PLATE.mesh, fitting, limits=limits)
    assert prepared.domain.domain.cell_count <= 8_000


@pytest.mark.parametrize("max_cells", [16_663, 14_997, 9_998])
def test_the_named_spacing_fits_a_slice_and_its_empty_layers(max_cells: int) -> None:
    """Without sand on two sides the grid of the casting has more cells than the domain."""
    slab = box((0.0, 0.0, 0.0), (0.2, 0.02, 0.2))
    sand = [[0.01, 0.01], [0.0, 0.0], [0.01, 0.01]]
    planes = OuterConditions({side: SymmetryPlane() for side in (Side.Y_MIN, Side.Y_MAX)})
    limits = RunLimits(max_cells=max_cells)
    with pytest.raises(CellLimitError) as caught:
        prepare_solidification(
            slab, inputs(spacing_m=0.003, sand_thickness_m=sand, outer=planes), limits=limits
        )
    named = re.search(r"a spacing of (\S+) m would fit", str(caught.value))
    assert named is not None
    fitting = inputs(spacing_m=float(named[1]), sand_thickness_m=sand, outer=planes)
    prepare_solidification(slab, fitting, limits=limits)


@pytest.mark.parametrize("max_cells", [5_000, 7_000, 9_000])
def test_a_long_core_can_set_the_spacing(max_cells: int) -> None:
    """The box of the core can have more cells than the domain, which cuts the core off."""
    long = box((0.04, 0.04, -0.5), (0.06, 0.06, 0.5))
    core = MoldAssemblyBody("core", BodyRole.CORE, long, "fictitious_core")
    materials = by_id(
        *MATERIALS.values(), mold("fictitious_core"), contact(500.0, "fictitious_core")
    )
    changes: dict[str, Any] = {"bodies": [core], "materials": materials}
    limits = RunLimits(max_cells=max_cells)
    with pytest.raises(CellLimitError) as caught:
        prepare_solidification(PLATE.mesh, inputs(spacing_m=0.0033, **changes), limits=limits)
    named = re.search(r"a spacing of (\S+) m would fit", str(caught.value))
    assert named is not None
    fitting = inputs(spacing_m=float(named[1]), **changes)
    given = prepare_solidification(PLATE.mesh, fitting, limits=limits)
    automatic = _automatic(PLATE.mesh, max_cells, **changes)
    assert automatic.domain.domain.spacing_m == given.domain.domain.spacing_m


def test_a_core_that_makes_the_grid_coarser_is_named() -> None:
    long = box((0.02, 0.02, -1.5), (0.08, 0.08, 1.5))
    core = MoldAssemblyBody("long core", BodyRole.CORE, long, "fictitious_core")
    materials = by_id(
        *MATERIALS.values(), mold("fictitious_core"), contact(500.0, "fictitious_core")
    )
    changes: dict[str, Any] = {"bodies": [core], "materials": materials}
    prepared = _automatic(PLATE.mesh, 60_000, **changes)
    (limited,) = [w for w in prepared.warnings if w.quantity == "spacing_m"]
    assert "because of the size of 'long core': cut to the region around" in limited.message
    with pytest.raises(CellLimitError, match=r"'long core' is too large.*; cut 'long core' to"):
        _automatic(PLATE.mesh, 20_000, **changes)


def test_the_refusal_says_that_the_wall_is_an_estimate() -> None:
    with pytest.raises(CellLimitError, match=r"an estimate.*; .* give thinnest_wall_m if"):
        _automatic(PLATE.mesh, 1_000)
    with pytest.raises(CellLimitError) as caught:
        _automatic(PLATE.mesh, 1_000, thinnest_wall_m=0.02)
    assert "estimate" not in str(caught.value)


def test_a_spacing_with_exactly_two_voxels_is_named() -> None:
    with pytest.raises(CellLimitError, match=r"a spacing of 0\.0101 m would fit"):
        prepare_solidification(
            PLATE.mesh, inputs(spacing_m=0.004), limits=RunLimits(max_cells=1_500)
        )


def test_the_line_of_two_voxels_holds_where_the_casting_alone_reaches_the_limit() -> None:
    """Four cut sides: the domain is no larger than the grid of the casting."""
    sides = (Side.X_MIN, Side.X_MAX, Side.Y_MIN, Side.Y_MAX)
    planes = OuterConditions({side: SymmetryPlane() for side in sides})
    sand = [[0.0, 0.0], [0.0, 0.0], [0.02, 0.02]]
    with pytest.raises(CellLimitError, match=r"casting alone reaches max_cells=3000.*wall"):
        _automatic(
            box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
            3_000,
            thinnest_wall_m=0.004,
            sand_thickness_m=sand,
            outer=planes,
        )


def test_the_run_at_the_cell_limit_advises_no_finer_grid() -> None:
    limits = RunLimits(max_cells=2_000)
    settings = RunSettings(end_time_s=200.0, stop_when_solid=True)
    run = run_solidification(PLATE.mesh, inputs(spacing_m=None, settings=settings), limits=limits)
    messages = [w.message for w in run.warnings]
    assert "heated_mold_layer_voxels" in {w.quantity for w in run.warnings}
    assert any("a finer one is not possible" in message for message in messages)
    assert not any("Try voxels" in message for message in messages)


def test_no_spacing_is_named_where_the_casting_would_be_a_single_voxel_thick() -> None:
    limits = RunLimits(max_cells=200)
    with pytest.raises(CellLimitError) as caught:
        prepare_solidification(PLATE.mesh, inputs(spacing_m=0.004), limits=limits)
    assert "would fit" not in str(caught.value)


def test_a_wrong_sand_thickness_is_reported_before_the_cell_limit() -> None:
    with pytest.raises(ValueError, match="sand_thickness_m must be finite and not negative"):
        prepare_solidification(
            PLATE.mesh,
            inputs(spacing_m=0.001, sand_thickness_m=math.inf),
            limits=RunLimits(max_cells=1_000),
        )


@pytest.mark.parametrize("name", ["max_time_steps", "max_memory_bytes", "max_duration_s"])
@pytest.mark.parametrize("value", [0, -1, math.nan, math.inf])
def test_a_limit_must_be_a_finite_number_above_zero(name: str, value: float) -> None:
    with pytest.raises(ValueError, match=name):
        RunLimits(**{name: value})  # type: ignore[arg-type]


# --- cancelling ---------------------------------------------------------------------------


class Cancelled(Exception):
    pass


def test_the_run_stops_at_every_checkpoint(tmp_path: Path) -> None:
    path = project_of(CUBE, tmp_path)
    before = path.read_bytes()
    stages: list[str] = []
    calls = 0

    def count() -> None:
        nonlocal calls
        calls += 1

    run = run_solidification(
        path, inputs(), registry=STL_ONLY, check_cancelled=count, report_stage=stages.append
    )
    assert stages == [
        STAGE_MODEL_IMPORT,
        STAGE_GRID_GENERATION,
        STAGE_MATERIAL_DOMAIN,
        STAGE_RUN_ESTIMATE,
        STAGE_SOLIDIFICATION,
    ]
    assert list(run.timings_s) == stages
    # Five stages, the search for separate castings, three trial steps and the twelve steps of the
    # run.
    assert calls == 5 + 1 + 3 + 12

    for last in range(1, calls + 1):
        left = last

        def stop() -> None:
            nonlocal left
            left -= 1
            if left == 0:
                raise Cancelled

        with pytest.raises(Cancelled):
            run_solidification(path, inputs(), registry=STL_ONLY, check_cancelled=stop)
    assert path.read_bytes() == before


# --- provenance ---------------------------------------------------------------------------


def test_numpy_scalars_and_the_role_of_a_core_reach_the_provenance() -> None:
    core = on_cube("core", BodyRole.CORE, "fictitious_core")
    materials = by_id(
        *MATERIALS.values(), mold("fictitious_core"), contact(100.0, "fictitious_core")
    )
    run = run_solidification(
        CUBE.mesh,
        inputs(
            bodies=(core,),
            materials=materials,
            spacing_m=np.float32(SPACING_M),
            thinnest_wall_m=np.float32(0.04),
        ),
        limits=RunLimits(max_time_steps=cast(int, np.int64(1000))),
    )
    record = json.loads(json.dumps(run.provenance))["inputs"]
    assert record["spacing_m"] == pytest.approx(SPACING_M)
    assert record["bodies"][1]["role"] == "core"
    assert record["bodies"][1]["material"] == "fictitious_core"


def test_the_provenance_holds_every_input_as_json(tmp_path: Path) -> None:
    riser = on_cube("riser 1", BodyRole.RISER)
    path = project_of(CUBE, tmp_path)
    run = run_solidification(
        path,
        inputs(bodies=(riser,)),
        registry=STL_ONLY,
        limits=RunLimits(max_time_steps=1000),
        now=NOW,
    )
    provenance = json.loads(json.dumps(run.provenance, allow_nan=False))
    assert provenance["created_at"] == NOW.isoformat()
    assert provenance["model"]["path"] == "input/casting.stl"
    stl = (tmp_path / "casting.stl").read_bytes()
    assert provenance["model"]["sha256"] == hashlib.sha256(stl).hexdigest()
    given = provenance["inputs"]
    assert given["pour_temperature"] == {
        "value_k": 1000.0,
        "source_keys": ["FakePour2000"],
        "origin": "caller",
    }
    assert given["sand_thickness_m"] == 0.02
    assert [body["role"] for body in given["bodies"]] == ["casting", "riser"]
    assert len({body["surface_sha256"] for body in given["bodies"]}) == 2
    assert provenance["estimate"]["time_steps"] == run.result.time_step.step_count
    assert provenance["limits"] == {
        "max_time_steps": 1000,
        "max_memory_bytes": None,
        "max_duration_s": None,
        "max_cells": 100_000_000,
    }
    assert given["spacing_m"] == SPACING_M
    assert given["materials_from"] == "caller"
    assert provenance["model"]["import"]["parameters"]["reader"] == provenance["model"]["reader"]
    assert {m["id"] for m in provenance["simulation"]["materials"]} == set(MATERIALS)
    assert provenance["tool_versions"]["mrf-solid"]
    assert len(provenance["warnings"]) == len(run.warnings)
    assert set(run.source_keys) == {"FakePour2000", "FakeMold2000", "Fixture2000"}


def test_a_symmetry_plane_in_the_mold_gives_a_warning() -> None:
    settings = RunSettings(end_time_s=1000.0, stop_when_solid=True)
    outer = OuterConditions({Side.X_MIN: SymmetryPlane(), Side.Y_MAX: Adiabatic()})
    both = OuterConditions({Side.X_MIN: SymmetryPlane(), Side.Z_MAX: SymmetryPlane()})
    whole = run_solidification(
        box((-0.04, 0.0, 0.0), (0.04, 0.04, 0.04)), inputs(settings=settings)
    )
    half = run_solidification(
        box((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), inputs(settings=settings, outer=outer)
    )
    # The sand beside the cut takes heat from it, so the half freezes far too soon.
    [whole_s] = [region.last_solidification_time_s for region in whole.regions]
    [half_s] = [region.last_solidification_time_s for region in half.regions]
    assert whole_s is not None
    assert half_s is not None
    assert half_s < 0.8 * whole_s
    [warning] = [w for w in half.warnings if w.quantity == SYMMETRY_PLANE_QUANTITY]
    assert "x_min" in warning.message
    assert "y_max" not in warning.message
    assert "sand thickness of 0" in warning.message
    recorded = [w["quantity"] for w in half.provenance["warnings"]]
    assert recorded.count(SYMMETRY_PLANE_QUANTITY) == 1
    run = run_solidification(CUBE.mesh, inputs(outer=both))
    [warning] = [w for w in run.warnings if w.quantity == SYMMETRY_PLANE_QUANTITY]
    assert "x_min, z_max" in warning.message
    # Only a symmetry plane gives it.
    assert SYMMETRY_PLANE_QUANTITY not in quantities(whole)
    adiabatic = OuterConditions({Side.X_MIN: Adiabatic()})
    run = run_solidification(CUBE.mesh, inputs(outer=adiabatic))
    assert SYMMETRY_PLANE_QUANTITY not in quantities(run)


# --- progress and stopping -----------------------------------------------------------------


def test_the_progress_goes_from_the_first_step_to_the_last(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "PROGRESS_INTERVAL_S", 0.0)
    given = inputs(settings=RunSettings(end_time_s=1000.0, stop_when_solid=True))
    seen: list[RunProgress] = []
    run = run_solidification(CUBE.mesh, given, report_progress=seen.append)
    steps = run.result.time_step.step_count
    assert [progress.step_count for progress in seen] == list(range(1, steps + 1))
    assert {progress.max_step_count for progress in seen} == {run.estimate.time_steps}
    assert {progress.end_time_s for progress in seen} == {1000.0}
    assert seen[0].time_s == run.result.time_step.time_step_s
    assert seen[-1].time_s == run.result.end_time_s
    assert (seen[0].solid_share, seen[-1].solid_share) == (0.0, 1.0)
    # The share agrees with the solidification times at every step.
    metal_s = run.result.solidification_time_s
    metal_s = metal_s[~np.isnan(metal_s)]
    for progress in seen:
        assert progress.solid_share == np.count_nonzero(metal_s <= progress.time_s) / metal_s.size
        assert progress.max_remaining_s > 0.0


def test_the_progress_is_not_reported_after_every_step(monkeypatch: pytest.MonkeyPatch) -> None:
    # A clock on which every step takes 1/16 s. 1/4 s between two reports are four steps.
    clock_s = [0.0]
    monkeypatch.setattr(time, "perf_counter", lambda: clock_s[0])
    monkeypatch.setattr(module, "PROGRESS_INTERVAL_S", 0.25)

    def step() -> None:
        clock_s[0] += 0.0625

    prepared = prepare_solidification(
        CUBE.mesh, inputs(settings=RunSettings(end_time_s=1.0, time_step_s=0.1))
    )
    seen: list[RunProgress] = []
    prepared.run(check_cancelled=step, report_progress=seen.append)
    # The run checks once more before its first step, and before the clock of the progress starts.
    assert [progress.step_count for progress in seen] == [1, 5, 9, 10]
    # 9, 5, 1 and 0 steps to go.
    assert [p.max_remaining_s for p in seen] == [0.5625, 0.3125, 0.0625, 0.0]

    # The time of a slow report does not count towards the next one.
    def slow(progress: RunProgress) -> None:
        seen.append(progress)
        clock_s[0] += 1.0

    seen.clear()
    prepared.run(check_cancelled=step, report_progress=slow)
    assert [progress.step_count for progress in seen] == [1, 5, 9, 10]


def test_watching_a_run_does_not_change_its_result() -> None:
    watched = run_solidification(CUBE.mesh, inputs(), report_progress=lambda _: None, now=NOW)
    plain = run_solidification(CUBE.mesh, inputs(), now=NOW)
    np.testing.assert_array_equal(
        watched.result.solidification_time_s, plain.result.solidification_time_s
    )
    assert watched.result.provenance == plain.result.provenance
    assert watched.warnings == plain.warnings


def test_a_stopped_run_returns_what_it_has() -> None:
    seen: list[RunProgress] = []
    run = run_solidification(
        CUBE.mesh,
        inputs(settings=RunSettings(end_time_s=1000.0, stop_when_solid=True)),
        report_progress=seen.append,
        stop_requested=lambda: True,
    )
    assert run.result.stopped_by_caller
    assert run.result.time_step.step_count == 1
    assert seen[-1].step_count == 1
    assert [region.last_solidification_time_s for region in run.regions] == [None]
    assert "stopped_at_s" in quantities(run)
    assert run.provenance["simulation"]["stopped_by_caller"] is True


def test_an_error_of_the_progress_report_reaches_the_caller() -> None:
    def fail(_: RunProgress) -> None:
        raise Cancelled

    with pytest.raises(Cancelled):
        run_solidification(CUBE.mesh, inputs(), report_progress=fail)


def test_the_callbacks_of_a_step_come_in_the_stated_order(monkeypatch: pytest.MonkeyPatch) -> None:
    given = inputs(settings=RunSettings(end_time_s=1.0, time_step_s=0.1))
    prepared = prepare_solidification(CUBE.mesh, given)

    def calls(interval_s: float) -> list[str]:
        monkeypatch.setattr(module, "PROGRESS_INTERVAL_S", interval_s)
        log: list[str] = []

        def stop() -> bool:
            log.append("stop?")
            return log.count("stop?") == 3

        prepared.run(
            check_cancelled=lambda: log.append("check"),
            report_progress=lambda progress: log.append(f"step {progress.step_count}"),
            stop_requested=stop,
        )
        return log

    # The first check comes before the run.
    steps = ["check", "step 1", "stop?", "check", "step 2", "stop?", "check", "step 3", "stop?"]
    assert calls(0.0) == ["check", *steps]
    seldom = ["check", "step 1", "stop?", "check", "stop?", "check", "stop?", "step 3"]
    assert calls(3600.0) == ["check", *seldom]


@pytest.mark.parametrize("name", ["report_progress", "stop_requested"])
def test_a_wrong_callback_is_an_error_before_the_preparation(name: str) -> None:
    stages: list[str] = []
    wrong: dict[str, Any] = {name: 3}
    with pytest.raises(TypeError, match=f"{name} must be a function"):
        run_solidification(CUBE.mesh, inputs(), report_stage=stages.append, **wrong)
    assert stages == []
    prepared = prepare_solidification(CUBE.mesh, inputs())
    with pytest.raises(TypeError, match=f"{name} must be a function"):
        prepared.run(report_stage=stages.append, **wrong)
    assert stages == []


def test_the_last_report_of_a_run_has_the_solid_share_of_its_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(module, "PROGRESS_INTERVAL_S", 3600.0)
    seen: list[RunProgress] = []
    whole = run_solidification(
        CUBE.mesh, inputs(settings=RunSettings(end_time_s=1000.0, stop_when_solid=True))
    )
    times_s = whole.result.solidification_time_s[~np.isnan(whole.result.solidification_time_s)]
    # The first cells freeze in the last step, so the state before it has another share.
    short = RunSettings(end_time_s=1.001 * float(times_s.min()))
    run = run_solidification(CUBE.mesh, inputs(settings=short), report_progress=seen.append)
    solid = np.count_nonzero(~np.isnan(run.result.solidification_time_s))
    assert 0 < solid < times_s.size
    time_step = run.result.time_step
    before_s = (time_step.step_count - 1) * time_step.time_step_s
    assert np.nanmax(run.result.solidification_time_s) > before_s
    assert [progress.solid_share for progress in seen] == [0.0, solid / times_s.size]


def test_the_native_step_is_the_default_and_gives_the_same_result() -> None:
    settings = RunSettings(end_time_s=1000.0, output_times_s=(1.0,), stop_when_solid=True)
    riser = MoldAssemblyBody(
        "riser", BodyRole.RISER, box((0.0, 0.0, 0.04), (0.04, 0.04, 0.08)), open_top=True
    )
    given = inputs(
        settings=settings,
        bodies=(riser,),
        up=(0.0, 0.0, 1.0),
        outer=OuterConditions(open_metal=Convection(50.0, 300.0, "fictitious")),
        spacing_m=0.005,
    )
    default = run_solidification(CUBE.mesh, given)
    assert default.estimate.cells >= 2 * 4096  # the core gives each thread at least 4096 cells
    reference = run_solidification(CUBE.mesh, given, update_step=NumpyUpdateStep)
    threads = run_solidification(CUBE.mesh, given, update_step=partial(NativeUpdateStep, threads=2))
    assert default.provenance["simulation"]["solver"]["update_step"] == NativeUpdateStep.name
    assert reference.provenance["simulation"]["solver"]["update_step"] == NumpyUpdateStep.name
    for run in (reference, threads):
        assert run.regions == default.regions
        np.testing.assert_array_equal(
            run.result.solidification_time_s, default.result.solidification_time_s
        )
        np.testing.assert_array_equal(
            run.result.outputs[0].temperature_k, default.result.outputs[0].temperature_k
        )
    assert threads.estimate.memory_bytes == default.estimate.memory_bytes
    # 75 bytes per cell in place of 122.
    saved = reference.estimate.memory_bytes - default.estimate.memory_bytes
    assert saved == 47 * default.estimate.cells
    assert prepare_solidification(CUBE.mesh, given).estimate.memory_bytes == (
        default.estimate.memory_bytes
    )

    class OwnStep(NativeUpdateStep):
        """A step of the caller: nothing is known about its memory."""

    own = prepare_solidification(CUBE.mesh, given, update_step=OwnStep)
    assert own.estimate.memory_bytes == reference.estimate.memory_bytes


def test_a_run_that_may_stop_early_is_refused_as_an_upper_bound() -> None:
    limits = RunLimits(max_time_steps=11, max_duration_s=1e-9)
    open_end = RunSettings(end_time_s=1000.0, stop_when_solid=True)
    with pytest.raises(RunRefusedError) as caught:
        run_solidification(CUBE.mesh, inputs(settings=open_end), limits=limits)
    message = str(caught.value)
    assert "needs at most 12000 time steps" in message
    assert "take at most about" in message
    assert "up to the end time of 1000 s" in message
    # The memory does not depend on the end time.
    with pytest.raises(RunRefusedError) as caught:
        run_solidification(
            CUBE.mesh, inputs(settings=open_end), limits=RunLimits(max_memory_bytes=1000)
        )
    assert "end time" not in str(caught.value)
    with pytest.raises(RunRefusedError) as caught:
        run_solidification(CUBE.mesh, inputs(), limits=limits)
    message = str(caught.value)
    assert "needs 12 time steps" in message
    assert "take about" in message
    assert "at most" not in message


def _scaled_materials(
    *, conductivity: float = 1.0, heat: float = 1.0, contact_h: float = 1.0
) -> dict[str, ResolvedMaterial]:
    """Alloy, sand and contact with these factors, and with tables that bend."""

    def body(name: str, k: float, c_p: float, *extra: dict[str, Any], **fields: Any) -> Any:
        entries = [
            entry("density_solid_kg_per_m3", 1000.0, at_temperature_k=300.0),
            entry(
                "specific_heat_j_per_kg_k",
                {200.0: c_p * heat, 900.0: 1.5 * c_p * heat, 2500.0: 1.5 * c_p * heat},
            ),
            entry(
                "thermal_conductivity_w_per_m_k",
                {200.0: k * conductivity, 900.0: 0.75 * k * conductivity, 2500.0: k * conductivity},
            ),
            *extra,
        ]
        return material(name, entries, **fields)

    latent = entry("latent_heat_j_per_kg", 5e4 * heat)
    melting = entry("melting_temperature_k", 800.0)
    metal = {"kind": "alloy", "family": "cast_steel", "thermal_model": "cp_latent"}
    return by_id(
        body(ALLOY, 10.0, 100.0, latent, melting, **metal),
        body(SAND, 2.0, 100.0, kind="mold"),
        contact(1000.0 * contact_h),
    )


def _frozen_t(size: float, materials: dict[str, ResolvedMaterial]) -> SolidificationRun:
    """A T of two blocks, so that the cells differ, with every length times ``size``."""

    def corner(x: float, y: float, z: float) -> tuple[float, float, float]:
        return size * x, size * y, size * z

    mesh = t0.boxes_union_mesh(
        [
            (corner(0.0, 0.0, 0.0), corner(0.08, 0.04, 0.03)),
            (corner(0.02, 0.0, 0.0), corner(0.05, 0.04, 0.07)),
        ]
    )
    return run_solidification(
        SurfaceMesh.from_arrays(mesh.vertices, mesh.faces),
        inputs(
            settings=RunSettings(end_time_s=1e4, stop_when_solid=True),
            sand_thickness_m=0.03 * size,
            spacing_m=SPACING_M * size,
            materials=materials,
        ),
    )


@pytest.mark.parametrize(
    ("scale", "factors", "time_factor"),
    [
        # Lengths times s: the resistance of the contact, 1/h, has to grow like the metal's, x/k.
        (2.0, {"contact_h": 0.5}, 4.0),
        (1.7, {"contact_h": 1.0 / 1.7}, 1.7**2),
        (1.0, {"conductivity": 2.0, "contact_h": 2.0}, 0.5),
        (1.0, {"heat": 2.0}, 2.0),
    ],
    ids=["lengths x 2", "lengths x 1.7", "conductivity x 2", "heat x 2"],
)
def test_every_time_follows_the_laws_of_heat_conduction(
    scale: float, factors: dict[str, float], time_factor: float
) -> None:
    # The equation has one time, x**2 * rho * c / k.
    base = _frozen_t(1.0, _scaled_materials())
    other = _frozen_t(scale, _scaled_materials(**factors))
    times_s = base.result.solidification_time_s
    assert np.nanmax(times_s) > 2.0 * np.nanmin(times_s)
    # Measured: 0 for the factors of 2 and 1e-15 for 1.7.
    np.testing.assert_allclose(
        other.result.solidification_time_s, time_factor * times_s, rtol=1e-12
    )
    assert quantities(other) == quantities(base)


def test_the_contact_takes_part_in_the_law_of_the_lengths() -> None:
    # With the same contact a larger casting is held back less by it, so its times grow by less
    # than the square of the lengths. Without this the law above would also hold for a run that
    # ignores the contact. Measured: 3.51 to 3.79 times.
    materials = _scaled_materials()
    base, other = _frozen_t(1.0, materials), _frozen_t(2.0, materials)
    ratio = other.result.solidification_time_s / base.result.solidification_time_s
    assert np.nanmax(ratio) < 3.9


def _cut(*sides: Side, sand_m: float = 0.02) -> dict[str, Any]:
    """Inputs for a casting that is cut on these sides."""
    order = [Side.X_MIN, Side.X_MAX, Side.Y_MIN, Side.Y_MAX, Side.Z_MIN, Side.Z_MAX]
    thickness = [0.0 if side in sides else sand_m for side in order]
    return {
        "sand_thickness_m": np.reshape(thickness, (3, 2)).tolist(),
        "outer": OuterConditions({side: SymmetryPlane() for side in sides}),
    }


@pytest.mark.parametrize(
    ("low", "sides"),
    [
        ((0.0, -0.03, -0.02), [Side.X_MIN]),
        ((0.0, 0.0, -0.02), [Side.X_MIN, Side.Y_MIN]),
        ((0.0, 0.0, 0.0), [Side.X_MIN, Side.Y_MIN, Side.Z_MIN]),
    ],
    ids=["half", "quarter", "eighth"],
)
def test_a_cut_casting_freezes_like_the_whole(
    low: tuple[float, float, float], sides: list[Side]
) -> None:
    settings = RunSettings(end_time_s=1000.0, stop_when_solid=True)
    high = (0.04, 0.03, 0.02)
    whole = run_solidification(box((-0.04, -0.03, -0.02), high), inputs(settings=settings))
    part = run_solidification(box(low, high), inputs(settings=settings, **_cut(*sides)))
    [whole_s] = [region.last_solidification_time_s for region in whole.regions]
    [part_s] = [region.last_solidification_time_s for region in part.regions]
    assert whole_s is not None
    assert part_s == pytest.approx(whole_s, rel=1e-9)
    # Every cell of the part has the time of the same cell of the whole.
    shapes = zip(whole.domain.domain.shape, part.domain.domain.shape, strict=True)
    corner = tuple(slice(n - m, None) for n, m in shapes)
    np.testing.assert_allclose(
        part.result.solidification_time_s,
        whole.result.solidification_time_s[corner],
        rtol=1e-9,
    )
    # The checks of the grid see only half of a wall that is cut along its middle.
    extra = {
        "thin_section_fraction",
        "voxels_across_smallest_extent",
        "voxels_across_thinnest_wall",
    }
    assert quantities(part) - extra == quantities(whole) - extra
    assert [face.name for face in part.domain.cut_faces] == ["casting"] * len(sides)


def test_a_loaded_run_of_half_a_casting_still_knows_its_cut_face(tmp_path: Path) -> None:
    half = box((0.0, -0.03, -0.03), (0.03, 0.03, 0.03))
    given = _cut(Side.X_MIN)
    domain = generate_material_domain(
        [DomainBody("casting", MaterialCategory.CASTING, ALLOY, half)],
        generate_voxel_grid(half, 0.005).grid,
        sand_material=SAND,
        sand_thickness_m=given["sand_thickness_m"],
    )
    regions = LiquidRegions()
    run = simulate_solidification(
        domain,
        MATERIALS,
        initial=InstantFill(1000.0, 300.0),
        settings=RunSettings(end_time_s=5000.0, stop_when_solid=True),
        outer=given["outer"],
        observers=[regions],
        update_step=NativeUpdateStep,
    )
    save_solidification_result(run, tmp_path / "half.h5")
    loaded = load_solidification_result(tmp_path / "half.h5")
    spots = find_hot_spots(distance_field_m(run.domain.voxel_grid(MaterialCategory.CASTING)))
    checks = [check_hot_spots(spots, result, [regions.result]) for result in (run, loaded)]
    for check in checks:
        assert "plane of symmetry (x_min)" in check.warnings[-1].message
    assert checks[0].to_provenance() == checks[1].to_provenance()


def test_a_cut_side_must_be_a_plane_of_symmetry() -> None:
    given = _cut(Side.X_MIN, Side.Z_MAX)
    for outer in (None, OuterConditions({Side.X_MIN: SymmetryPlane(), Side.Z_MAX: Adiabatic()})):
        with pytest.raises(ValueError, match=r"(z_max|x_min) is 0") as error:
            run_solidification(CUBE.mesh, inputs(**{**given, "outer": outer}))
        assert "SymmetryPlane" in str(error.value)
    # A plane on another side still lies in the mold.
    outer = OuterConditions({Side.X_MIN: SymmetryPlane(), Side.Y_MIN: SymmetryPlane()})
    run = run_solidification(CUBE.mesh, inputs(**{**_cut(Side.X_MIN), "outer": outer}))
    [warning] = [w for w in run.warnings if w.quantity == SYMMETRY_PLANE_QUANTITY]
    assert "y_min" in warning.message
    assert "x_min" not in warning.message


def test_an_uncut_runner_through_the_plane_gives_a_warning() -> None:
    settings = RunSettings(end_time_s=1000.0, stop_when_solid=True)
    half = box((0.0, -0.02, -0.02), (0.04, 0.02, 0.02))

    def run_with(low_x_m: float) -> tuple[float, SolidificationRun]:
        runner = box((low_x_m, -0.01, 0.02), (0.1, 0.01, 0.04))
        run = run_solidification(
            half,
            inputs(
                settings=settings,
                bodies=(MoldAssemblyBody("runner", BodyRole.GATING, runner),),
                **_cut(Side.X_MIN),
            ),
        )
        [time_s] = [
            region.last_solidification_time_s
            for region in run.regions
            if region.category is MaterialCategory.CASTING
        ]
        assert time_s is not None
        return time_s, run

    cut_s, cut = run_with(0.0)
    uncut_s, uncut = run_with(-0.1)
    assert uncut_s < 0.9 * cut_s
    assert UNCUT_CASTING_QUANTITY not in quantities(cut)
    [warning] = [w for w in uncut.warnings if w.quantity == UNCUT_CASTING_QUANTITY]
    assert "x_min: runner" in warning.message


@pytest.mark.parametrize("zero", [0, 0.0, -0.0, np.int64(0), np.float32(0.0)])
def test_any_number_zero_cuts_the_casting(zero: float) -> None:
    given = _cut(Side.X_MIN)
    given["sand_thickness_m"][0][0] = zero
    run = run_solidification(CUBE.mesh, inputs(**given))
    assert [face.name for face in run.domain.cut_faces] == ["casting"]
    assert SYMMETRY_PLANE_QUANTITY not in quantities(run)
    with pytest.raises(ValueError, match="x_min is 0"):
        run_solidification(CUBE.mesh, inputs(**{**given, "outer": None}))


def test_the_warning_names_the_uncut_side_and_the_body_there() -> None:
    # A quarter: the riser crosses the plane at y = 0.02 only, the runner is cut at x = 0.02.
    quarter = box((-0.02, -0.02, -0.02), (0.02, 0.02, 0.02))
    riser = MoldAssemblyBody("tall", BodyRole.RISER, box((-0.02, 0.0, 0.02), (0.0, 0.04, 0.04)))
    runner = MoldAssemblyBody("bar", BodyRole.GATING, box((0.0, -0.02, 0.02), (0.02, -0.01, 0.03)))
    run = run_solidification(
        quarter, inputs(bodies=(riser, runner), **_cut(Side.X_MAX, Side.Y_MAX))
    )
    [warning] = [w for w in run.warnings if w.quantity == UNCUT_CASTING_QUANTITY]
    assert "(y_max: tall)" in warning.message


def test_a_riser_that_just_misses_the_plane_gives_a_warning() -> None:
    half = box((0.0, -0.02, -0.02), (0.04, 0.02, 0.02))
    riser = MoldAssemblyBody("riser", BodyRole.RISER, box((0.006, -0.02, 0.02), (0.04, 0.02, 0.06)))
    run = run_solidification(half, inputs(bodies=(riser,), spacing_m=0.01, **_cut(Side.X_MIN)))
    assert [face.name for face in run.domain.cut_faces] == ["casting"]
    assert "cut_face_gap" in quantities(run)
    assert UNCUT_CASTING_QUANTITY not in quantities(run)


def test_the_mold_can_end_level_with_an_open_top() -> None:
    given: dict[str, Any] = {
        "open_casting_top": True,
        "up": (0.0, 0.0, 1.0),
        "outer": OuterConditions(open_metal=Adiabatic()),
        "settings": RunSettings(end_time_s=1000.0, stop_when_solid=True),
        "spacing_m": 0.01,
        "sand_thickness_m": 0.03,
    }
    high = run_solidification(CUBE.mesh, inputs(**given))
    [warning] = [w for w in high.warnings if w.quantity == MOLD_HEIGHT_QUANTITY]
    assert warning.value == pytest.approx(0.03)

    level = run_solidification(CUBE.mesh, inputs(**given, mold_above_open_top_m=0.0))
    assert MOLD_HEIGHT_QUANTITY not in quantities(level)
    assert UNCUT_CASTING_QUANTITY not in quantities(level)
    assert level.provenance["inputs"]["mold_above_open_top_m"] == 0.0
    # The same domain without the three layers above the metal, given to the solver directly.
    ids = high.domain.domain.material_ids
    np.testing.assert_array_equal(level.domain.domain.material_ids, ids[:, :, :-3])
    [slow], [fast] = level.regions, high.regions
    assert slow.last_solidification_time_s is not None
    assert fast.last_solidification_time_s is not None
    assert slow.last_solidification_time_s > fast.last_solidification_time_s

    # A top without heat flow is a plane of symmetry: the block and its mirror image freeze alike.
    double = box((0.0, 0.0, 0.0), (0.04, 0.04, 0.08))
    del given["open_casting_top"], given["outer"]
    whole = run_solidification(double, inputs(**given))
    np.testing.assert_allclose(
        level.result.solidification_time_s,
        whole.result.solidification_time_s[:, :, : level.domain.domain.shape[2]],
        rtol=1e-9,
    )

    with pytest.raises(ValueError, match="no body has an open top"):
        run_solidification(CUBE.mesh, inputs(mold_above_open_top_m=0.0))


def test_a_whole_casting_beside_a_cut_riser_gives_a_warning() -> None:
    whole = box((-0.04, -0.02, -0.02), (0.04, 0.02, 0.02))
    riser = MoldAssemblyBody("riser", BodyRole.RISER, box((0.0, -0.02, 0.02), (0.02, 0.02, 0.06)))
    run = run_solidification(whole, inputs(bodies=(riser,), spacing_m=0.01, **_cut(Side.X_MIN)))
    assert "whole_body_at_cut_side" in quantities(run)
    half = box((0.0, -0.02, -0.02), (0.04, 0.02, 0.02))
    run = run_solidification(half, inputs(bodies=(riser,), spacing_m=0.01, **_cut(Side.X_MIN)))
    assert "whole_body_at_cut_side" not in quantities(run)


def test_the_upper_side_of_a_level_mold_can_have_a_condition() -> None:
    warming = "outer_mold_temperature_rise_k"

    def run(sand_m: float, sides: dict[Side, Any]) -> SolidificationRun:
        return run_solidification(
            CUBE.mesh,
            inputs(
                open_casting_top=True,
                up=(0.0, 0.0, 1.0),
                outer=OuterConditions(sides, open_metal=Adiabatic()),
                settings=RunSettings(end_time_s=1000.0, stop_when_solid=True),
                spacing_m=0.01,
                sand_thickness_m=sand_m,
                mold_above_open_top_m=0.0,
            ),
        )

    air = {Side.Z_MAX: Convection(20.0, 300.0, "fictitious")}
    # The sand beside the top gets hot. That is an error of the box only without a condition.
    assert warming in quantities(run(0.1, {}))
    assert warming not in quantities(run(0.1, air))
    assert "outer_mold_heat_share" not in quantities(run(0.1, air))
    # The same physics as without a condition, so the same warning.
    adiabatic = run(0.1, {Side.Z_MAX: Adiabatic()})
    assert warming in quantities(adiabatic)
    # The other sides still count.
    assert warming in quantities(run(0.01, air))

    plane = {Side.Z_MAX: SymmetryPlane()}
    with pytest.raises(ValueError, match="would close the open top"):
        run(0.1, plane)
    # A run without the workflow is refused as well.
    with pytest.raises(ValueError, match="would close an open top"):
        simulate_solidification(
            adiabatic.domain,
            MATERIALS,
            initial=InstantFill(1000.0, 300.0),
            settings=RunSettings(end_time_s=1.0),
            outer=OuterConditions(plane, open_metal=Adiabatic()),
        )


def test_warm_air_above_the_mold_does_not_hide_how_hot_the_sides_get() -> None:
    run = run_solidification(
        CUBE.mesh,
        inputs(
            open_casting_top=True,
            up=(0.0, 0.0, 1.0),
            outer=OuterConditions(
                {Side.Z_MAX: Convection(20.0, 500.0, "fictitious")}, open_metal=Adiabatic()
            ),
            settings=RunSettings(end_time_s=1000.0, stop_when_solid=True),
            spacing_m=0.01,
            sand_thickness_m=0.03,
            mold_above_open_top_m=0.0,
        ),
    )
    [warning] = [w for w in run.warnings if w.quantity == "outer_mold_temperature_rise_k"]
    # The metal alone warms them by about 120 K, seen with air at the temperature of the mold.
    [text] = re.findall(r"off the mold temperature warmed by up to (\S+) K", warning.message)
    # The cells at the upper edge are under the warm air, also those of the other sides.
    assert warning.value is not None
    assert 100.0 < float(text) < 0.97 * warning.value


def test_a_held_side_and_the_end_of_the_mold_are_judged_apart() -> None:
    def box_warnings(sand_m: float, upper: Any, held_k: float) -> list[tuple[float, str]]:
        run = run_solidification(
            CUBE.mesh,
            inputs(
                open_casting_top=True,
                up=(0.0, 0.0, 1.0),
                outer=OuterConditions(
                    {Side.Z_MAX: upper, Side.X_MIN: PrescribedTemperature(held_k)},
                    open_metal=Adiabatic(),
                ),
                settings=RunSettings(end_time_s=1000.0, stop_when_solid=True),
                spacing_m=0.01,
                sand_thickness_m=sand_m,
                mold_above_open_top_m=0.0,
            ),
        )
        return [
            (float(w.value or 0.0), w.message)
            for w in run.warnings
            if w.quantity == "outer_mold_temperature_rise_k"
        ]

    air = Convection(20.0, 300.0, "fictitious")
    # The mold starts at 300 K. Held at that temperature the side changes nothing.
    assert box_warnings(0.1, air, 300.0) == []
    # Held at 500 K it warms its cells by up to 200 K. The hotter sand beside the top is the end
    # of the mold and does not count.
    [(rise_k, message)] = box_warnings(0.1, air, 500.0)
    assert 0.0 < rise_k <= 200.0
    assert "the conditions of the outer faces (500 K;" in message
    # Without a Convection the sand beside the top counts, as in a box that is too small.
    [(rise_k, message)] = box_warnings(0.1, Adiabatic(), 500.0)
    assert rise_k > 200.0
    assert "too small" in message
    # The metal heats the other sides of a thin box beyond the temperature that is held.
    [(rise_k, message)] = box_warnings(0.01, air, 350.0)
    assert rise_k > 50.0
    assert "too small" in message


def test_a_level_mold_is_no_side_without_sand() -> None:
    given = inputs(
        open_casting_top=True,
        up=(0.0, 0.0, 1.0),
        outer=OuterConditions(open_metal=Adiabatic()),
        sand_thickness_m=[(0.03, 0.03), (0.03, 0.03), (0.03, 0.0)],
    )
    with pytest.raises(ValueError, match="set mold_above_open_top_m to 0"):
        run_solidification(CUBE.mesh, given)


def test_the_warning_gives_the_height_that_repeats_the_run() -> None:
    # An open riser that ends 0.02 m below the covered casting, with the top towards the minimum.
    riser = MoldAssemblyBody(
        "riser", BodyRole.RISER, box((0.0, 0.04, -0.02), (0.02, 0.08, 0.02)), open_top=True
    )
    given: dict[str, Any] = {
        "bodies": (riser,),
        "up": (-1.0, 0.0, 0.0),
        "outer": OuterConditions(open_metal=Adiabatic()),
        "spacing_m": 0.01,
    }
    # 0.025 m of sand become 3 voxels; the riser lies 2 voxels deeper.
    sand = [(0.025, 0.06), (0.04, 0.04), (0.04, 0.04)]
    default = run_solidification(CUBE.mesh, inputs(**given, sand_thickness_m=sand))
    [warning] = [w for w in default.warnings if w.quantity == MOLD_HEIGHT_QUANTITY]
    assert warning.value == pytest.approx(0.05)
    assert "mold_above_open_top_m" in warning.message
    assert default.provenance["inputs"]["mold_above_open_top_m"] is None

    height_m = np.float32(0.045)  # 5 voxels when rounded up
    again = run_solidification(
        CUBE.mesh, inputs(**given, sand_thickness_m=sand, mold_above_open_top_m=height_m)
    )
    np.testing.assert_array_equal(
        again.domain.domain.material_ids, default.domain.domain.material_ids
    )
    assert json.loads(json.dumps(again.provenance))["inputs"]["mold_above_open_top_m"] == (
        pytest.approx(0.045)
    )


@pytest.mark.parametrize("voxels_across", [3, 6, 7, 9, 11])
def test_the_height_in_the_warning_can_be_copied(voxels_across: int) -> None:
    spacing_m = 0.04 / voxels_across
    given: dict[str, Any] = {
        "open_casting_top": True,
        "up": (0.0, 0.0, 1.0),
        "outer": OuterConditions(open_metal=Adiabatic()),
        "spacing_m": spacing_m,
    }
    for layers in range(1, 8):
        sand = {"sand_thickness_m": layers * spacing_m}
        prepared = prepare_solidification(CUBE.mesh, inputs(**given, **sand))
        # The solver is not needed for this warning.
        [warning] = [w for w in prepared._warnings if w.quantity == MOLD_HEIGHT_QUANTITY]
        printed = re.search(r"the mold ends (\S+) m above", warning.message)
        assert printed is not None
        shown = float(printed[1])
        assert shown == warning.value == pytest.approx(layers * spacing_m, abs=1e-5)
        again = prepare_solidification(
            CUBE.mesh, inputs(**given, **sand, mold_above_open_top_m=shown)
        )
        assert again.domain.domain.shape == prepared.domain.domain.shape


def test_the_height_in_the_warning_is_never_above_the_real_one() -> None:
    # Four digits, the last one at least 0.01 mm: 113.087 mm would be shown as 113.1 mm.
    assert _shown_height_m(22 * 0.005140310228) == 0.113
    assert _shown_height_m(0.0266666667) == 0.02666
    assert _shown_height_m(0.05) == 0.05
    assert _shown_height_m(3 * 0.1) == 0.3
    assert _shown_height_m(1.23456) == 1.234
    assert _shown_height_m(0.0005) == 0.0005


# --- observers ----------------------------------------------------------------------------

UNTIL_SOLID = RunSettings(end_time_s=1000.0, stop_when_solid=True)


def niyama_without_source() -> Niyama:
    """Just below the melting temperature of the alloy; it warns that its source is missing."""
    return Niyama(EvaluationTemperature(790.0, "TODO(source)"))


class Recorder:
    """An observer that writes down the calls it gets, with a warning of its own."""

    def __init__(self, name: str, log: list[str]) -> None:
        self.name = name
        self._log = log

    def memory_bytes(self, domain: MaterialDomain) -> int:
        return 0

    def start(self, run: ObservedRun) -> None:
        self._log.append(f"{self.name} start")

    def observe(self, step: ObservedStep) -> None:
        self._log.append(f"{self.name} step")

    def finish(self) -> ObserverReport:
        self._log.append(f"{self.name} finish")
        warning = RuleWarning(
            code=WarningCode.LOW_CONFIDENCE, message="fictitious", quantity=self.name
        )
        return ObserverReport((warning,), {"of": self.name})


def test_observers_see_the_run_and_do_not_change_it() -> None:
    given = inputs(settings=UNTIL_SOLID)
    niyama, regions = niyama_without_source(), LiquidRegions()
    plain = run_solidification(CUBE.mesh, given)
    run = run_solidification(CUBE.mesh, given, observers=[niyama, regions])
    for name in ("liquidus_time_s", "solidification_time_s"):
        np.testing.assert_array_equal(getattr(run.result, name), getattr(plain.result, name))
    np.testing.assert_array_equal(
        run.result.outputs[-1].temperature_k, plain.result.outputs[-1].temperature_k
    )

    direct_niyama, direct_regions = niyama_without_source(), LiquidRegions()
    direct = simulate_solidification(
        run.domain,
        MATERIALS,
        initial=InstantFill(1000.0, 300.0),
        settings=UNTIL_SOLID,
        observers=[direct_niyama, direct_regions],
        update_step=NativeUpdateStep,
    )
    assert np.any(np.isfinite(niyama.result.niyama_sqrt_k_sqrt_s_per_m))
    np.testing.assert_array_equal(
        niyama.result.niyama_sqrt_k_sqrt_s_per_m, direct_niyama.result.niyama_sqrt_k_sqrt_s_per_m
    )
    (region,), (expected,) = regions.result.regions, direct_regions.result.regions
    assert region.last_to_freeze is not None
    assert expected.last_to_freeze is not None
    np.testing.assert_array_equal(region.last_to_freeze.cells, expected.last_to_freeze.cells)
    assert region.end_s == expected.end_s
    assert run.result.warnings == direct.warnings
    assert run.provenance["simulation"]["observers"] == direct.provenance["observers"]


def test_warnings_of_workflow_solver_and_observer_come_once_and_are_saved(tmp_path: Path) -> None:
    run = half_in_sand(niyama_without_source())
    found = [warning.quantity for warning in run.warnings]
    for quantity in (
        SYMMETRY_PLANE_QUANTITY,
        "outer_mold_temperature_rise_k",
        NIYAMA_TEMPERATURE_QUANTITY,
    ):
        assert found.count(quantity) == 1
    loaded = saved(run, tmp_path)
    assert_all_warnings(run, loaded)
    assert loaded.provenance["observers"] == run.result.provenance["observers"]


def test_the_progress_is_invisible_beside_the_observers() -> None:
    given = inputs(settings=RunSettings(end_time_s=0.2, time_step_s=0.1))
    calls: list[str] = []
    seen: list[RunProgress] = []
    run = run_solidification(
        CUBE.mesh,
        given,
        # An iterator can be read only once, and "progress" is a name like any other.
        observers=cast(Any, iter([Recorder("progress", calls), Recorder("a", calls)])),
        report_progress=seen.append,
    )
    # Only the two steps of the run and not those of the trial.
    each = ("start", "step", "step", "finish")
    assert calls == [f"{name} {call}" for call in each for name in ("progress", "a")]
    assert seen
    assert list(run.result.provenance["observers"].items()) == [
        ("progress", {"of": "progress"}),
        ("a", {"of": "a"}),
    ]
    assert [w.quantity for w in run.warnings if w.message == "fictitious"] == ["progress", "a"]


@pytest.mark.parametrize(
    ("names", "message"),
    [
        (("a", "a"), "every observer needs its own name"),
        ((module._Progress.name,), "is taken by report_progress"),
    ],
)
def test_a_name_that_is_taken_is_an_error_before_the_preparation(
    names: tuple[str, ...], message: str
) -> None:
    stages: list[str] = []
    calls: list[str] = []
    observers = [Recorder(name, calls) for name in names]
    with pytest.raises(ValueError, match=message):
        run_solidification(CUBE.mesh, inputs(), observers=observers, report_stage=stages.append)
    with pytest.raises(ValueError, match=message):
        prepare_solidification(CUBE.mesh, inputs(), observers=observers, report_stage=stages.append)
    assert (stages, calls) == ([], [])


@pytest.mark.parametrize(
    ("name", "error"), [(5, TypeError), (None, TypeError), ([], TypeError), ("\ud800", ValueError)]
)
def test_a_name_that_cannot_be_saved_is_an_error_before_the_grid(
    name: Any, error: type[Exception]
) -> None:
    stages: list[str] = []
    with pytest.raises(error, match="the name of an observer"):
        run_solidification(
            CUBE.mesh, inputs(), observers=[Recorder(name, [])], report_stage=stages.append
        )
    assert stages == []


def test_a_class_instead_of_an_observer_is_an_error_before_the_grid() -> None:
    stages: list[str] = []
    observers = cast(Any, [LiquidRegions])
    with pytest.raises(TypeError, match=r"use LiquidRegions\(...\) instead of LiquidRegions"):
        run_solidification(CUBE.mesh, inputs(), observers=observers, report_stage=stages.append)
    assert stages == []


def test_the_last_progress_comes_when_the_observers_have_finished() -> None:
    calls: list[str] = []
    run_solidification(
        CUBE.mesh,
        inputs(),
        observers=[Recorder("a", calls)],
        report_progress=lambda _: calls.append("progress"),
    )
    assert calls[-2:] == ["a finish", "progress"]


def test_a_refused_run_does_not_touch_the_observers() -> None:
    calls: list[str] = []
    with pytest.raises(RunRefusedError):
        run_solidification(
            CUBE.mesh,
            inputs(),
            limits=RunLimits(max_time_steps=1),
            observers=[Recorder("a", calls)],
        )
    assert calls == []


def test_a_cancelled_run_does_not_finish_its_observers() -> None:
    calls: list[str] = []
    regions = LiquidRegions()
    prepare_solidification(CUBE.mesh, inputs(), observers=[regions]).run()
    prepared = prepare_solidification(
        CUBE.mesh, inputs(), observers=[regions, Recorder("a", calls)]
    )

    def cancel() -> None:
        if calls.count("a step") == 2:
            raise Cancelled

    with pytest.raises(Cancelled):
        prepared.run(check_cancelled=cancel)
    assert calls == ["a start", "a step", "a step"]
    # Not the regions of the run before.
    with pytest.raises(RuntimeError, match="no complete run"):
        _ = regions.result


class Telling(Recorder):
    """Says that it needs ``memory``, or raises it."""

    def __init__(self, memory: Any) -> None:
        super().__init__("telling", [])
        self._memory = memory

    def memory_bytes(self, domain: MaterialDomain) -> int:
        if isinstance(self._memory, Exception):
            raise self._memory
        return cast(int, self._memory)


def test_a_memory_that_numpy_counted_can_be_saved(tmp_path: Path) -> None:
    plain = prepare_solidification(CUBE.mesh, inputs()).estimate.memory_bytes
    for memory in (np.int64(200), np.uint8(200)):
        run = run_solidification(CUBE.mesh, inputs(), observers=[Telling(memory)])
        assert type(run.estimate.memory_bytes) is int
        assert run.estimate.memory_bytes == plain + 200
        provenance = saved(run, tmp_path).workflow_provenance
        assert provenance is not None
        assert provenance["estimate"]["memory_bytes"] == plain + 200


@pytest.mark.parametrize("memory", [None, "5", 5.0, math.nan, math.inf, -1, True, np.array(5)])
def test_a_memory_that_is_no_whole_number_is_an_error_before_the_run(memory: Any) -> None:
    with pytest.raises(ValueError, match="'telling' must return a whole number of bytes"):
        prepare_solidification(CUBE.mesh, inputs(), observers=[Telling(memory)])


def test_an_error_of_memory_bytes_names_the_observer() -> None:
    with pytest.raises(LookupError) as caught:
        prepare_solidification(CUBE.mesh, inputs(), observers=[Telling(LookupError("x"))])
    assert caught.value.__notes__ == ["raised by memory_bytes of the observer 'telling'"]


class Failing(Recorder):
    """Raises in one of its calls."""

    def __init__(
        self,
        name: str,
        log: list[str],
        *,
        at_step: int | None = None,
        error: BaseException | None = None,
    ) -> None:
        super().__init__(name, log)
        self._at_step = at_step
        self._error = ArithmeticError("fictitious") if error is None else error

    def observe(self, step: ObservedStep) -> None:
        super().observe(step)
        if self._log.count(f"{self.name} step") == self._at_step:
            raise self._error

    def finish(self) -> ObserverReport:
        super().finish()
        raise self._error


def test_an_observer_that_fails_after_the_last_step_does_not_lose_the_run(tmp_path: Path) -> None:
    calls: list[str] = []
    regions = LiquidRegions()
    plain = run_solidification(CUBE.mesh, inputs(settings=UNTIL_SOLID))
    observers: list[EstimatedObserver] = [
        Failing("a", calls),
        Failing("b", calls, error=LookupError("fictitious")),
        regions,
    ]
    with pytest.raises(ObserverFailedError, match=r"no result: 'a', 'b'") as caught:
        run_solidification(CUBE.mesh, inputs(settings=UNTIL_SOLID), observers=observers)
    assert caught.value.observers == ("a", "b")
    assert isinstance(caught.value.__cause__, ArithmeticError)
    run = caught.value.run
    np.testing.assert_array_equal(
        run.result.solidification_time_s, plain.result.solidification_time_s
    )
    assert run.bodies == plain.bodies
    # The run says what is missing, also after saving, and the other observer has its result.
    messages = [w.message for w in run.warnings if w.quantity == OBSERVER_FAILED_QUANTITY]
    assert [name in m for name, m in zip(("'a'", "'b'"), messages, strict=True)] == [True, True]
    assert regions.result.regions
    loaded = saved(run, tmp_path)
    assert_all_warnings(run, loaded)
    assert loaded.provenance["observers"]["a"] == {"failed": "ArithmeticError"}


A_WARNING = RuleWarning(code=WarningCode.LOW_CONFIDENCE, message="fictitious", quantity="x")


@pytest.mark.parametrize(
    ("report", "error"),
    [
        (None, TypeError),
        (ObserverReport(cast(Any, None)), TypeError),
        (ObserverReport(cast(Any, A_WARNING)), TypeError),  # the tuple around it is forgotten
        (ObserverReport(cast(Any, ("text",))), TypeError),
        (ObserverReport((), cast(Any, None)), TypeError),
        (ObserverReport((), cast(Any, [1])), TypeError),
        (ObserverReport((), {"a": np.arange(3)}), TypeError),
        (ObserverReport((), {"a": math.nan}), ValueError),
        (ObserverReport((), cast(Any, {1: "a"})), ValueError),
        (ObserverReport((), {"a": "\ud800"}), UnicodeEncodeError),
    ],
)
def test_a_report_that_cannot_be_used_does_not_lose_the_run(
    tmp_path: Path, report: Any, error: type[Exception]
) -> None:
    class Reporting(Recorder):
        def finish(self) -> ObserverReport:
            return cast(ObserverReport, report)

    with pytest.raises(ObserverFailedError, match="'a'") as caught:
        run_solidification(CUBE.mesh, inputs(), observers=[Reporting("a", [])])
    assert type(caught.value.__cause__) is error
    assert saved(caught.value.run, tmp_path).end_time_s == 1.0


def test_a_run_keeps_its_provenance_when_the_observer_runs_again() -> None:
    class Counting(Recorder):
        settings: ClassVar[dict[str, int]] = {"runs": 0}

        def finish(self) -> ObserverReport:
            self.settings["runs"] += 1
            return ObserverReport((), {"settings": self.settings})

    prepared = prepare_solidification(CUBE.mesh, inputs(), observers=[Counting("a", [])])
    runs = [prepared.run(), prepared.run()]
    counted = [run.result.provenance["observers"]["a"]["settings"]["runs"] for run in runs]
    assert counted == [1, 2]


def test_a_run_after_a_failure_of_an_observer_is_complete() -> None:
    class FailingOnce(Recorder):
        def finish(self) -> ObserverReport:
            report = super().finish()
            if self._log.count("a finish") == 1:
                raise ArithmeticError("fictitious")
            return report

    prepared = prepare_solidification(CUBE.mesh, inputs(), observers=[FailingOnce("a", [])])
    with pytest.raises(ObserverFailedError):
        prepared.run()
    run = prepared.run()
    assert OBSERVER_FAILED_QUANTITY not in {warning.quantity for warning in run.warnings}
    assert run.result.provenance["observers"]["a"] == {"of": "a"}


def test_an_observer_that_fails_at_the_start_is_named() -> None:
    class NotStarting(Recorder):
        def start(self, run: ObservedRun) -> None:
            raise ArithmeticError("fictitious")

    calls: list[str] = []
    observers = [Recorder("a", calls), NotStarting("b", calls)]
    with pytest.raises(ArithmeticError, match="fictitious") as caught:
        run_solidification(CUBE.mesh, inputs(), observers=observers)
    [note] = caught.value.__notes__
    assert "observer 'b' before the first step" in note
    assert calls == ["a start"]


def test_the_error_with_the_run_can_be_pickled() -> None:
    with pytest.raises(ObserverFailedError) as caught:
        run_solidification(CUBE.mesh, inputs(), observers=[Failing("a", [])])
    again = pickle.loads(pickle.dumps(caught.value))
    assert (str(again), again.observers) == (str(caught.value), ("a",))
    assert again.run.bodies == caught.value.run.bodies


@pytest.mark.parametrize("at_step", [1, None])
def test_an_interrupt_in_an_observer_goes_through(at_step: int | None) -> None:
    observer = Failing("a", [], at_step=at_step, error=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt) as caught:
        run_solidification(CUBE.mesh, inputs(), observers=[observer])
    assert not hasattr(caught.value, "__notes__")


def test_an_error_that_takes_no_note_reaches_the_caller_as_it_is() -> None:
    class Closed(Exception):
        def add_note(self, note: str, /) -> None:
            raise AttributeError("fictitious")

    with pytest.raises(Closed):
        run_solidification(
            CUBE.mesh, inputs(), observers=[Failing("a", [], at_step=1, error=Closed())]
        )


def test_an_error_of_the_last_progress_does_not_hide_that_of_an_observer() -> None:
    calls: list[str] = []

    def report(_: RunProgress) -> None:
        if "a finish" in calls:
            raise OSError("fictitious")

    with pytest.raises(OSError, match="fictitious") as caught:
        run_solidification(
            CUBE.mesh, inputs(), observers=[Failing("a", calls)], report_progress=report
        )
    [note] = caught.value.__notes__
    assert "observer 'a' failed after the last step (ArithmeticError)" in note


def test_an_observer_that_fails_during_the_steps_is_named_with_the_time() -> None:
    calls: list[str] = []
    settings = RunSettings(end_time_s=1.0, time_step_s=0.01)
    with pytest.raises(ArithmeticError, match="fictitious") as caught:
        run_solidification(
            CUBE.mesh, inputs(settings=settings), observers=[Failing("a", calls, at_step=3)]
        )
    [note] = caught.value.__notes__
    assert "observer 'a' at 0.03 s" in note
    assert "without a result" in note
    assert calls == ["a start", "a step", "a step", "a step"]


def test_a_stopped_run_with_observers_still_says_so_when_loaded(tmp_path: Path) -> None:
    # Stopped when some cells are solid and others are not.
    shares: list[float] = []
    niyama, regions = niyama_without_source(), LiquidRegions()
    whole = run_solidification(CUBE.mesh, inputs(settings=UNTIL_SOLID))
    first_s = float(np.nanmin(whole.result.solidification_time_s))
    steps = 0

    def stop() -> bool:
        nonlocal steps
        steps += 1
        return steps * whole.result.time_step.time_step_s > first_s

    run = run_solidification(
        CUBE.mesh,
        inputs(settings=UNTIL_SOLID),
        observers=[niyama, regions],
        report_progress=lambda progress: shares.append(progress.solid_share),
        stop_requested=stop,
    )
    assert 0.0 < shares[-1] < 1.0
    loaded = saved(run, tmp_path)
    assert loaded.stopped_by_caller
    assert_all_warnings(run, loaded)
    found = [warning.quantity for warning in loaded.warnings]
    for quantity in ("stopped_at_s", NIYAMA_TEMPERATURE_QUANTITY, OPEN_REGIONS_QUANTITY):
        assert found.count(quantity) == 1
    assert list(loaded.provenance["observers"]) == [niyama.name, regions.name]
    assert regions.result.end_time_s == loaded.end_time_s < whole.result.end_time_s


def test_the_hot_spots_can_be_checked_with_a_run_and_with_its_file(tmp_path: Path) -> None:
    regions = LiquidRegions()
    run = run_solidification(CUBE.mesh, inputs(settings=UNTIL_SOLID), observers=[regions])
    hot_spots = find_hot_spots(distance_field_m(generate_voxel_grid(CUBE.mesh, SPACING_M).grid))
    check = check_hot_spots(hot_spots, run.result, [regions.result])
    assert len(check.checks[0].pairs) == 1
    again = check_hot_spots(hot_spots, saved(run, tmp_path), [regions.result])
    assert again.to_provenance() == check.to_provenance()
    assert again.warnings == check.warnings


# --- saving a run -------------------------------------------------------------------------


def saved(run: SolidificationRun, folder: Path) -> SolidificationResult:
    save_solidification_run(run, folder / "results.h5")
    return load_solidification_result(folder / "results.h5")


def assert_all_warnings(run: SolidificationRun, loaded: SolidificationResult) -> None:
    """The file holds the warnings of the run in their order; none of them is of the import."""
    assert tuple(_rule_warning(warning) for warning in loaded.warnings) == run.warnings
    assert set(run.result.warnings) <= set(loaded.warnings)


def half_in_sand(*observers: EstimatedObserver) -> SolidificationRun:
    """Half a cube, by mistake with sand at the cut face: it freezes much too soon (#2551)."""
    return run_solidification(
        box((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
        inputs(
            settings=RunSettings(end_time_s=1000.0, stop_when_solid=True),
            outer=OuterConditions({Side.X_MIN: SymmetryPlane()}),
        ),
        observers=observers,
    )


def test_half_a_cube_with_sand_at_the_cut_keeps_its_warning(tmp_path: Path) -> None:
    run = half_in_sand()
    loaded = saved(run, tmp_path)
    assert SYMMETRY_PLANE_QUANTITY in [warning.quantity for warning in loaded.warnings]
    assert SYMMETRY_PLANE_QUANTITY not in [warning.quantity for warning in run.result.warnings]
    assert_all_warnings(run, loaded)
    np.testing.assert_array_equal(loaded.solidification_time_s, run.result.solidification_time_s)
    assert loaded.provenance == run.result.provenance


def of_uncut_casting(folder: Path) -> SolidificationRun:
    runner = MoldAssemblyBody(
        "runner", BodyRole.GATING, box((-0.1, -0.01, 0.02), (0.1, 0.01, 0.04))
    )
    half = box((0.0, -0.02, -0.02), (0.04, 0.02, 0.02))
    return run_solidification(half, inputs(bodies=(runner,), **_cut(Side.X_MIN)))


def of_open_riser(folder: Path) -> SolidificationRun:
    riser = replace(on_cube("riser", BodyRole.RISER), open_top=True)
    outer = OuterConditions(open_metal=Adiabatic())
    return run_solidification(CUBE.mesh, inputs(bodies=(riser,), up=(0.0, 0.0, 1.0), outer=outer))


def of_coarse_grid(folder: Path) -> SolidificationRun:
    return run_solidification(PLATE.mesh, inputs())


def without_sources(folder: Path) -> SolidificationRun:
    return run_solidification(
        CUBE.mesh,
        inputs(
            pour_temperature_k=SourcedValue(1000.0, ()),
            mold_temperature_k=SourcedValue(300.0, ()),
        ),
    )


def of_draft_materials(folder: Path) -> SolidificationRun:
    profile = _profile(folder, with_mold_temperature=False).profile
    assert profile is not None
    own = {
        name: replace(
            m, entries={key: replace(e, layer=Layer.USER) for key, e in m.entries.items()}
        )
        for name, m in MATERIALS.items()
    }
    resolver = ProfileResolver(replace(profile, materials=cast(MaterialRegistry, own)))
    return run_solidification(CUBE.mesh, inputs(materials=None), resolver=resolver)


def of_draft_temperatures(folder: Path) -> SolidificationRun:
    materials = by_id(alloy(STEEL, melting_k=1700.0), mold(), contact(1000.0, alloy_id=STEEL))
    return run_solidification(
        CUBE.mesh,
        inputs(
            alloy_id=STEEL, materials=materials, pour_temperature_k=None, mold_temperature_k=None
        ),
        resolver=_profile(folder, with_mold_temperature=True),
    )


@pytest.mark.parametrize(
    ("run_of", "expected"),
    [
        (of_uncut_casting, {UNCUT_CASTING_QUANTITY}),
        (of_open_riser, {MOLD_HEIGHT_QUANTITY}),
        (of_coarse_grid, {"voxels_across_thinnest_wall"}),
        (without_sources, {"pour_temperature_k", "mold_temperature_k"}),
        (of_draft_materials, {PROFILE_MATERIALS_QUANTITY}),
        (of_draft_temperatures, set()),
    ],
)
def test_every_warning_of_the_workflow_survives(
    run_of: Any, expected: set[str], tmp_path: Path
) -> None:
    run = run_of(tmp_path)
    of_solver = {_rule_warning(warning) for warning in run.result.warnings}
    of_workflow = {warning.quantity for warning in run.warnings if warning not in of_solver}
    assert of_workflow
    assert expected <= of_workflow
    assert_all_warnings(run, saved(run, tmp_path))


class _WarningReader:
    """Stands in for the STEP reader of ``mrf-cad``, whose messages name the file."""

    name = "step"
    suffixes = frozenset({".step"})
    declares_units = True

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        read = StlReader().read(path, "mm")
        warnings = tuple(
            ImportWarning(code, f"{path.name} has a problem: {code.value}")
            for code in ImportWarningCode
        )
        return replace(read, reader=self.name, warnings=warnings)


def test_every_warning_of_the_import_survives_without_the_file_name(tmp_path: Path) -> None:
    registry = ReaderRegistry([_WarningReader()])
    project_of(CUBE, tmp_path)
    source, path = tmp_path / "secret customer.step", tmp_path / "secret customer.mrcast"
    shutil.copy(tmp_path / "casting.stl", source)
    imported = import_casting_model(source, None, registry=registry, now=NOW)
    create_project_from_import(imported, path, now=NOW)
    run = run_solidification(path, inputs(), registry=registry)
    loaded = saved(run, tmp_path)

    count = len(ImportWarningCode)
    assert [w.quantity for w in run.warnings[:count]] == ["import"] * count
    assert loaded.warnings[:count] == tuple(
        RuleWarning(
            code=WarningCode.LOW_CONFIDENCE,
            quantity=f"import.{code.value}",
            message=f"the model file has a problem: {code.value}",
        )
        for code in ImportWarningCode
    )
    assert tuple(_rule_warning(w) for w in loaded.warnings[count:]) == run.warnings[count:]
    assert b"secret" not in (tmp_path / "results.h5").read_bytes()


def test_infinite_and_open_values_of_warnings_survive(tmp_path: Path) -> None:
    """The form of a project has no infinity, so the originals of the solver are used."""
    run = without_sources(tmp_path)
    of_solver = RuleWarning(
        code=WarningCode.NON_FINITE,
        quantity="q",
        value=math.inf,
        valid_range=ValidityRange(min=1.0, max=math.inf, unit="K"),
        message="fictitious",
    )
    of_workflow = AnalysisWarning(
        code="out_of_range", message="low", quantity="w", value=0.5, valid_min=1.0, unit="m"
    )
    open_below = AnalysisWarning(
        code="out_of_range", message="high", quantity="v", value=2.5, valid_max=2.0, unit="m"
    )
    changed = replace(
        run,
        result=replace(run.result, warnings=(of_solver,)),
        warnings=(of_workflow, _rule_warning(of_solver), open_below),
    )
    first, second, third = saved(changed, tmp_path).warnings
    assert third.value == 2.5
    assert third.valid_range == ValidityRange(min=-math.inf, max=2.0, unit="m")
    assert second == of_solver
    assert first.value == 0.5
    assert first.valid_range == ValidityRange(min=1.0, max=math.inf, unit="m")


def test_the_provenance_of_a_project_run_comes_back(tmp_path: Path) -> None:
    riser = on_cube("riser", BodyRole.RISER)
    run = run_solidification(
        project_of(CUBE, tmp_path), inputs(bodies=(riser,)), registry=STL_ONLY, now=NOW
    )
    given = run.provenance
    [casting] = [body for body in given["inputs"]["bodies"] if body["role"] == "casting"]
    estimate = dict(given["estimate"])
    del estimate["duration_s"]
    loaded = saved(run, tmp_path)
    assert loaded.workflow_provenance == {
        "workflow": given["workflow"],
        "model_sha256": hashlib.sha256((tmp_path / "casting.stl").read_bytes()).hexdigest(),
        "casting_surface_sha256": casting["surface_sha256"],
        "pour_temperature": {
            "value_k": 1000.0,
            "source_keys": ["FakePour2000"],
            "origin": "caller",
        },
        "mold_temperature": {
            "value_k": 300.0,
            "source_keys": ["FakeMold2000"],
            "origin": "caller",
        },
        "estimate": estimate,
        "bodies": [
            {
                "name": name,
                "category": category,
                "volume_m3": pytest.approx(volume_m3),
                "last_solidification_time_s": None,
                "unfinished_volume_m3": body.unfinished_volume_m3,
            }
            for name, category, volume_m3, body in (
                ("casting", "casting", 0.04**3, run.bodies[0]),
                ("riser", "riser", 0.04 * 0.04 * 0.02, run.bodies[1]),
            )
        ],
    }
    # Loading and saving again loses nothing.
    save_solidification_result(loaded, tmp_path / "again.h5")
    assert (tmp_path / "again.h5").read_bytes() == (tmp_path / "results.h5").read_bytes()


def test_the_times_of_the_bodies_come_back_from_the_file(tmp_path: Path) -> None:
    run = plate_run(riser("large", 0.005, 0.035), riser("small", 0.09, 0.02))
    provenance = saved(run, tmp_path).workflow_provenance
    assert provenance is not None
    assert provenance["bodies"] == [
        {
            "name": body.name,
            "category": body.category.value,
            "volume_m3": body.volume_m3,
            "last_solidification_time_s": body.last_solidification_time_s,
            "unfinished_volume_m3": body.unfinished_volume_m3,
        }
        for body in run.bodies
    ]
    assert [body["name"] for body in provenance["bodies"]] == ["casting", "large", "small"]


def test_a_run_from_a_mesh_has_only_the_hash_of_its_surface(tmp_path: Path) -> None:
    run = run_solidification(CUBE.mesh, inputs())
    provenance = saved(run, tmp_path).workflow_provenance
    assert provenance is not None
    assert provenance["model_sha256"] is None
    other = SurfaceMesh.from_arrays(CUBE.mesh.vertices_m * 1.5, CUBE.mesh.faces)
    another = saved(run_solidification(other, inputs()), tmp_path).workflow_provenance
    assert another is not None
    assert another["casting_surface_sha256"] != provenance["casting_surface_sha256"]


def test_two_equal_runs_give_the_same_bytes_and_stay_as_they_were(tmp_path: Path) -> None:
    run, again = half_in_sand(), half_in_sand()
    # The duration is measured, so it can differ between them; here it surely does.
    slower = {**again.provenance["estimate"], "duration_s": 1e6}
    again = replace(again, provenance={**again.provenance, "estimate": slower})
    before = run.result.warnings
    save_solidification_run(run, tmp_path / "a.h5")
    save_solidification_run(again, tmp_path / "b.h5")
    assert (tmp_path / "a.h5").read_bytes() == (tmp_path / "b.h5").read_bytes()
    assert run.result.warnings is before
    assert run.result.workflow_provenance is None


def test_the_fields_and_the_xdmf_description_are_those_of_the_plain_result(
    tmp_path: Path,
) -> None:
    run = half_in_sand()
    texts, digests = [], []
    for folder in (tmp_path / "plain", tmp_path / "run"):
        folder.mkdir()
        path = folder / "results.h5"
        if folder.name == "run":
            save_solidification_run(run, path)
        else:
            save_solidification_result(run.result, path)
        texts.append(save_xdmf_description(path).read_bytes())
        with h5py.File(path) as file:
            digests.append(
                {
                    name: dataset.attrs["sha256"]
                    for name, dataset in file.items()
                    if name not in ("warnings_json", "workflow_provenance_json")
                }
            )
    assert texts[0] == texts[1]
    assert digests[0] == digests[1]


def test_the_limit_reaches_the_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        save_solidification_run(half_in_sand(), tmp_path / "a.h5", max_uncompressed_bytes=0)
