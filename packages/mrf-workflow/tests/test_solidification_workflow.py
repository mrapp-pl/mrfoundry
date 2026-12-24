"""Tests of the solidification workflow: project or mesh in, times and warnings out (ADR 0014).

Every material and value here is fictitious, chosen so that the results can be worked out by
hand. None of it is real material data and none of it may be copied into data/materials.

Unless a test says otherwise the alloy has C = rho*c_p = 1e5 J/(m3*K), k = 10 W/(m*K) and
rho*L = 5e7 J/m3, is poured at 1000 K and freezes at 800 K; the sand starts at 300 K.
"""

import json
import math
import shutil
import tracemalloc
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.core.profile import ProfileResolver, load_profile
from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import (
    DomainBody,
    MaterialCategory,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.mesh.errors import CellLimitError
from mrfoundry.project import load_project, save_project
from mrfoundry.solid import InstantFill, NumpyUpdateStep, RunSettings, simulate_solidification
from mrfoundry.workflow import (
    STAGE_GRID_GENERATION,
    STAGE_MATERIAL_DOMAIN,
    STAGE_MODEL_IMPORT,
    STAGE_RUN_ESTIMATE,
    STAGE_SOLIDIFICATION,
    BodyRole,
    MissingInputsError,
    MoldAssemblyBody,
    RunLimits,
    RunRefusedError,
    SolidificationInputs,
    SolidificationRun,
    SourcedValue,
    create_project_from_import,
    import_casting_model,
    prepare_solidification,
    run_solidification,
)
from mrfoundry.workflow.solidification import (
    MOLD_TEMPERATURE_PARAMETER,
    POUR_TEMPERATURE_PARAMETER,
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
    family: str = "cast_steel",
) -> ResolvedMaterial:
    entries = [
        entry("density_solid_kg_per_m3", 1000.0, at_temperature_k=300.0),
        entry("specific_heat_j_per_kg_k", flat(100.0)),
        entry("thermal_conductivity_w_per_m_k", flat(10.0)),
        entry("latent_heat_j_per_kg", 5e4),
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
    # A riser twice as high as the casting cube, on a plate of half a cube.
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


def test_metal_that_is_not_solid_at_the_end_has_no_last_time() -> None:
    run = run_solidification(CUBE.mesh, inputs())
    (region,) = run.regions
    assert region.last_solidification_time_s is None
    assert 0.0 < region.unfinished_volume_m3 <= region.volume_m3
    assert "metal_not_solid_volume_m3" in quantities(run)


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


STEEL = "fictitious_steel_a"


def _profile(folder: Path, *, with_mold_temperature: bool) -> ProfileResolver:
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

    own = SourcedValue(1800.0, ("FakePour2000",))
    run = run_solidification(CUBE.mesh, inputs(**given, pour_temperature_k=own), resolver=resolver)
    pour = run.provenance["inputs"]["pour_temperature"]
    assert (pour["value_k"], pour["origin"]) == (1800.0, "caller")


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
        sand_thickness_m=0.2,
        spacing_m=0.01,
    )
    assert found == {f"contact_{SAND}.heat_transfer_coefficient_w_per_m2_k"}


def test_a_table_that_does_not_cover_the_run_is_an_error() -> None:
    hot = SourcedValue(2600.0, ("FakePour2000",))
    with pytest.raises(ValueError, match="nothing is extrapolated"):
        run_solidification(CUBE.mesh, inputs(pour_temperature_k=hot))


def test_a_coarse_grid_reaches_the_result() -> None:
    assert "voxels_across_thinnest_wall" in _warned(PLATE.mesh)


def test_a_small_mold_box_reaches_the_result() -> None:
    settings = RunSettings(end_time_s=60.0, stop_when_solid=True)
    assert "outer_mold_temperature_rise_k" in _warned(settings=settings, sand_thickness_m=0.01)


def test_the_staircase_area_reaches_the_result() -> None:
    found = _warned(t0.sphere(0.03).mesh, spacing_m=0.005)
    assert "voxel_interface_area_ratio" in found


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


def test_a_run_shorter_than_the_trial_is_estimated() -> None:
    prepared = prepare_solidification(CUBE.mesh, inputs(settings=RunSettings(end_time_s=0.01)))
    assert prepared.estimate.time_steps == 1
    assert prepared.estimate.duration_s is not None
    assert prepared.run().result.time_step.step_count == 1


@pytest.mark.parametrize("end_s", [0.1, 0.3, 0.7, 1.0, 2.1, 12.3, 100.0])
@pytest.mark.parametrize("step_s", [0.1, 0.07, 1.0 / 3.0, 0.3])
def test_the_step_count_is_that_of_the_solver(end_s: float, step_s: float) -> None:
    index = 0
    while index * step_s < end_s:
        index += 1
    assert _step_count(end_s, step_s) == index


@pytest.mark.parametrize("outputs", [(), (0.0, 0.1)])
@pytest.mark.parametrize("sand_m", [0.01, 0.15])
def test_the_memory_of_the_estimate_is_that_of_the_run(
    outputs: tuple[float, ...], sand_m: float
) -> None:
    prepared = prepare_solidification(
        t0.cube(0.6).mesh,
        inputs(
            sand_thickness_m=sand_m,
            settings=RunSettings(end_time_s=0.25, output_times_s=outputs),
        ),
    )
    tracemalloc.start()
    try:
        prepared.run()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert prepared.estimate.memory_bytes == pytest.approx(peak, rel=0.02)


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


def test_several_exceeded_limits_are_named_together() -> None:
    limits = RunLimits(max_time_steps=1, max_duration_s=1e-9)
    with pytest.raises(RunRefusedError) as caught:
        run_solidification(CUBE.mesh, inputs(), limits=limits)
    assert len(caught.value.exceeded) == 2


def test_the_cell_limit_holds_for_the_domain() -> None:
    with pytest.raises(CellLimitError, match="domain"):
        run_solidification(CUBE.mesh, inputs(), limits=RunLimits(max_cells=8**3 - 1))


@pytest.mark.parametrize("name", ["max_time_steps", "max_memory_bytes", "max_duration_s"])
@pytest.mark.parametrize("value", [0, -1, math.nan])
def test_a_limit_must_be_above_zero(name: str, value: float) -> None:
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
    # Five stages, three trial steps and the twelve steps of the run.
    assert calls == 5 + 3 + 12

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
    assert provenance["model"]["sha256"]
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
    assert provenance["limits"]["max_time_steps"] == 1000
    assert {m["id"] for m in provenance["simulation"]["materials"]} == set(MATERIALS)
    assert provenance["tool_versions"]["mrf-solid"]
    assert len(provenance["warnings"]) == len(run.warnings)
    assert set(run.source_keys) == {"FakePour2000", "FakeMold2000", "Fixture2000"}
