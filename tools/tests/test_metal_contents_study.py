"""Metal cells with their true content in the solver (prototype, #3131)."""

from __future__ import annotations

import importlib.util
import itertools
import sys
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import numpy as np
import pytest

from mrfoundry.core.units import cm3_text
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import (
    Alignment,
    DomainBody,
    MaterialCategory,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.solid import (
    Adiabatic,
    InstantFill,
    LiquidRegions,
    NumpyUpdateStep,
    ObservedRun,
    ObservedStep,
    ObserverReport,
    OuterConditions,
    RunSettings,
    simulate_solidification,
)
from mrfoundry.solid.liquid_regions import label_regions
from mrfoundry.solid.local_time_check import LocalTimeCheck
from mrfoundry.solid.niyama import (
    NIYAMA_COARSE_GRID_QUANTITY,
    NIYAMA_NOT_REACHED_QUANTITY,
    EvaluationSolidFraction,
    Niyama,
)
from mrfoundry.solid.run_setup import set_up_run
from mrfoundry.solid.solver import _heat_per_cooling_area_j_per_m2
from mrfoundry.workflow.solidification import _body_times, _region_times

TOOLS = Path(__file__).resolve().parents[1]


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "metal_contents_study", TOOLS / "metal_contents_study.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def test_a_wall_that_fits_keeps_every_bit() -> None:
    domain = tool.domain_of(tool.contact.mixed_mesh(), 0.005)
    assert len(domain.metal_contents.cells) == 0
    ours = tool.run(domain, 300.0)
    plain = tool.run(replace(domain, metal_contents=None), 300.0)
    np.testing.assert_array_equal(ours.solidification_time_s, plain.solidification_time_s)
    np.testing.assert_array_equal(ours.outputs[-1].temperature_k, plain.outputs[-1].temperature_k)
    assert ours.outputs[-1].stored_heat_change_j == plain.outputs[-1].stored_heat_change_j


@pytest.mark.parametrize("voxels", [6.6, 7.4, 7.5, 7.8])
def test_a_wall_that_does_not_fit_takes_as_long_as_the_one_dimensional_program(
    voxels: float,
) -> None:
    today, corrected = tool.wall_errors(voxels, 300.0)
    assert abs(corrected) < 0.02
    assert abs(today) > 2.0 * abs(corrected)


def test_a_half_empty_layer_costs_few_steps_and_no_accuracy() -> None:
    free, held = (tool.run(tool.wall_domain(5.501, share), 300.0) for share in (0.05, None))
    full = tool.run(replace(tool.wall_domain(5.501), metal_contents=None), 300.0)
    assert full.time_step.time_step_s / free.time_step.time_step_s > 1.6
    assert full.time_step.time_step_s / held.time_step.time_step_s < 1.3
    assert np.nanmax(held.solidification_time_s) == pytest.approx(
        np.nanmax(free.solidification_time_s), rel=1e-3
    )


@pytest.mark.parametrize("long_mold_steps", [False, True])
def test_the_heat_balance_closes(long_mold_steps: bool) -> None:
    domain = tool.domain_of(tool.contact.turned(tool.contact.mixed_mesh(), 20, 30, 10), 0.0025)
    result = tool.run(domain, 300.0, end_time_s=60.0, long_mold_steps=long_mold_steps)
    assert (result.provenance["time_step"]["long_mold_steps"] is not None) == long_mold_steps
    last = result.outputs[-1]
    metal_j = tool.metal_volume_m3(domain) * 7000.0 * 3e5
    # The mold warms by what the metal gives off; nothing else passes the sides.
    assert last.stored_heat_change_j == pytest.approx(last.outer_heat_j, abs=1e-10 * metal_j)


def test_long_mold_steps_keep_the_times() -> None:
    domain = tool.domain_of(tool.contact.turned(tool.contact.mixed_mesh(), 20, 30, 10), 0.0025)
    equal, apart = (tool.run(domain, 300.0, long_mold_steps=on) for on in (False, True))
    assert apart.provenance["time_step"]["long_mold_steps"]["step_count"] > 0
    assert np.nanmax(apart.solidification_time_s) == pytest.approx(
        np.nanmax(equal.solidification_time_s), rel=1e-3
    )


def test_the_native_run_has_the_bits_of_the_numpy_run() -> None:
    domain = tool.domain_of(tool.contact.turned(tool.contact.mixed_mesh(), 20, 30, 10), 0.005)
    ours = tool.run(domain, 300.0, end_time_s=60.0)
    theirs = tool.run(domain, 300.0, end_time_s=60.0, update_step=NumpyUpdateStep)
    np.testing.assert_array_equal(ours.outputs[-1].temperature_k, theirs.outputs[-1].temperature_k)


def test_every_volume_of_the_run_is_that_of_the_model() -> None:
    mesh = tool.contact.turned(tool.contact.mixed_mesh(), 20, 30, 10)
    domain = tool.domain_of(mesh, 0.005)
    regions = LiquidRegions()
    result = simulate_solidification(
        domain,
        tool.study.solver_materials(tool.study.METAL, tool.study.SAND, 300.0),
        initial=InstantFill(tool.study.POUR_K, tool.study.MOLD_K),
        settings=RunSettings(20.0),
        observers=[regions],
    )
    volumes_m3 = [
        regions.result.regions[0].start_volume_m3,
        *(region.volume_m3 for region in _region_times(result, domain.metal_contents)),
        *(body.volume_m3 for body in _body_times(result, domain)),
    ]
    assert volumes_m3 == pytest.approx([mesh.volume_m3] * 3, rel=1e-9)
    (warning,) = [w for w in result.warnings if w.quantity == "metal_not_solid_volume_m3"]
    (body,) = _body_times(result, domain)
    (region,) = _region_times(result, domain.metal_contents)
    assert body.unfinished_volume_m3 == pytest.approx(warning.value, rel=1e-12)
    assert region.unfinished_volume_m3 == pytest.approx(warning.value, rel=1e-12)


def test_the_heat_per_cooling_area_counts_the_metal_that_is_there() -> None:
    domain = tool.domain_of(tool.contact.turned(tool.contact.mixed_mesh(), 20, 30, 10), 0.005)
    materials = tool.study.solver_materials(tool.study.METAL, tool.study.SAND, 300.0)
    fill = InstantFill(tool.study.POUR_K, tool.study.MOLD_K)
    setup = set_up_run(domain.domain, materials, fill, OuterConditions(open_metal=Adiabatic()))
    ours, plain = (
        _heat_per_cooling_area_j_per_m2(domain.domain, setup, contents)
        for contents in (domain.metal_contents, None)
    )
    whole_m3 = tool.metal_volume_m3(replace(domain, metal_contents=None))
    assert abs(tool.metal_volume_m3(domain) / whole_m3 - 1.0) > 5e-4
    assert ours / plain == pytest.approx(tool.metal_volume_m3(domain) / whole_m3, rel=1e-12)


class _Liquid:
    """Keeps which cells are not solid at every time."""

    name = "liquid_cells"

    def start(self, run: ObservedRun) -> None:
        self.run = run
        self.at: dict[float, Any] = {}

    def observe(self, step: ObservedStep) -> None:
        if not self.at:
            self._keep(step.start_s, step.old)
        self._keep(step.end_s, step.new)

    def _keep(self, time_s: float, state: Any) -> None:
        kept = np.zeros(self.run.domain.cell_count, dtype=np.bool_)
        cells = self.run.metal_cells
        solid = self.run.metal_table.fully_solid_enthalpy_j_per_m3
        kept[cells] = state.enthalpy_j_per_m3.reshape(-1)[cells] > solid
        self.at[time_s] = kept.reshape(self.run.domain.shape)

    def finish(self) -> ObserverReport:
        return ObserverReport()


def _block(low: tuple[float, ...], high: tuple[float, ...]) -> SurfaceMesh:
    """A block between two corners in mm, turned with the others."""
    unit = np.array(list(itertools.product((0.0, 1.0), repeat=3)))
    points = 1e-3 * (np.array(low) + unit * (np.array(high) - np.array(low)))
    cube = tool.contact.t0.cube(1.0).mesh
    own = np.asarray(cube.vertices_m)
    corner = np.argmin(
        np.linalg.norm((own - own.min(axis=0))[:, None] - unit[None], axis=2), axis=1
    )
    return cast(
        SurfaceMesh,
        tool.contact.turned(SurfaceMesh.from_arrays(points[corner], cube.faces), 10, 20, 5),
    )


@pytest.mark.parametrize("end_time_s", [1e5, 60.0])
def test_the_volumes_of_all_parts_are_the_sums_over_their_cells(end_time_s: float) -> None:
    """Two blocks on a neck that freezes first, a riser, and a thin second casting."""
    bodies = [
        DomainBody(name, category, "fictitious_alloy", mesh)
        for name, category, mesh in (
            ("block", MaterialCategory.CASTING, _block((0, 0, 0), (23, 23, 22))),
            ("neck", MaterialCategory.GATING, _block((23, 6, 6), (36, 15, 15))),
            ("second", MaterialCategory.CASTING, _block((36, 0, 0), (57, 22, 21))),
            ("riser", MaterialCategory.RISER, _block((3, 3, 22), (19, 19, 43))),
            ("alone", MaterialCategory.CASTING, _block((8, 36, 1), (28, 52, 7))),
        )
    ]
    domain = generate_material_domain(
        bodies,
        generate_voxel_grid(bodies[0].surface_mesh, 0.0025, alignment=Alignment.none()).grid,
        sand_thickness_m=((0.02, 0.01), (0.0125, 0.02), (0.015, 0.01)),
        sand_material="fictitious_sand",
        with_metal_contents=True,
    )
    contents = domain.metal_contents
    assert contents is not None
    liquid, regions = _Liquid(), LiquidRegions()
    result = simulate_solidification(
        domain,
        tool.study.solver_materials(tool.study.METAL, tool.study.SAND, 400.0),
        initial=InstantFill(tool.study.POUR_K, tool.study.MOLD_K),
        settings=RunSettings(end_time_s, stop_when_solid=True),
        observers=[liquid, regions],
    )
    volume_m3 = np.full(domain.domain.shape, domain.domain.cell_volume_m3)
    volume_m3.reshape(-1)[contents.cells] *= contents.contents
    metal = np.isin(domain.domain.material_ids, domain.domain.table.metal_ids)
    left = metal & np.isnan(result.solidification_time_s)
    assert np.any(left) == (end_time_s < 1e5)

    for region in _region_times(result, contents):
        mask = domain.domain.mask_of(region.category)
        assert region.volume_m3 == pytest.approx(volume_m3[mask].sum(), rel=1e-9)
        assert region.unfinished_volume_m3 == pytest.approx(volume_m3[mask & left].sum(), rel=1e-9)

    assert domain.body_ids is not None
    numbers = np.zeros(domain.domain.shape, dtype=np.int64)
    numbers[
        tuple(
            slice(low, low + size)
            for low, size in zip(domain.body_ids_low, domain.body_ids.shape, strict=True)
        )
    ] = domain.body_ids
    times = _body_times(result, domain)
    assert len(times) == len(bodies)
    for number, body in enumerate(times, start=1):
        mask = numbers == number
        assert body.volume_m3 == pytest.approx(volume_m3[mask].sum(), rel=1e-9)
        assert body.unfinished_volume_m3 == pytest.approx(volume_m3[mask & left].sum(), rel=1e-9)

    later, partly_filled = 0, False
    for found in regions.result.regions:
        labels, count = label_regions(liquid.at[found.start_s], 6)
        volumes_m3 = [volume_m3[labels == label].sum() for label in range(1, count + 1)]
        nearest_m3 = min(volumes_m3, key=lambda one: abs(one - found.start_volume_m3))
        assert found.start_volume_m3 == pytest.approx(nearest_m3, rel=1e-9)
        later += found.start_s > 0.0
        last = found.last_to_freeze
        if last is not None:
            own_m3 = volume_m3.reshape(-1)[np.asarray(last.cells)].sum()
            assert last.volume_m3 == pytest.approx(own_m3, rel=1e-9)
            whole_m3 = len(last.cells) * domain.domain.cell_volume_m3
            partly_filled |= abs(own_m3 / whole_m3 - 1.0) > 0.01
    assert later >= 2
    assert partly_filled


def _oblique_run(*observers: Any) -> tuple[Any, Any, Any]:
    """A turned casting with contents, still partly liquid after 60 s, and its volume per cell."""
    domain = tool.domain_of(tool.contact.turned(tool.contact.mixed_mesh(), 20, 30, 10), 0.005)
    result = simulate_solidification(
        domain,
        tool.study.solver_materials(tool.study.METAL, tool.study.SAND, 300.0),
        initial=InstantFill(tool.study.POUR_K, tool.study.MOLD_K),
        settings=RunSettings(60.0),
        observers=list(observers),
    )
    volume_m3 = np.full(domain.domain.shape, domain.domain.cell_volume_m3)
    volume_m3.reshape(-1)[domain.metal_contents.cells] *= domain.metal_contents.contents
    return domain, result, volume_m3


def test_the_volumes_in_the_niyama_warnings_count_the_contents() -> None:
    niyama = Niyama(EvaluationSolidFraction(0.9, "TODO(source)"))
    domain, result, volume_m3 = _oblique_run(niyama)
    found = niyama.result
    metal = np.isin(domain.domain.material_ids, domain.domain.table.metal_ids)
    not_reached = metal & np.isnan(found.cooling_rate_k_per_s)
    values = {warning.quantity: warning.value for warning in result.warnings}
    for quantity, mask in (
        (NIYAMA_NOT_REACHED_QUANTITY, not_reached),
        (NIYAMA_COARSE_GRID_QUANTITY, found.unusable),
    ):
        whole_m3 = np.count_nonzero(mask) * domain.domain.cell_volume_m3
        assert abs(volume_m3[mask].sum() / whole_m3 - 1.0) > 1e-3
        assert values[quantity] == pytest.approx(volume_m3[mask].sum(), rel=1e-9)


def test_the_volume_in_the_freezing_zone_warning_counts_the_contents() -> None:
    domain = tool.domain_of(tool.contact.turned(tool.contact.mixed_mesh(), 20, 30, 10), 0.005)
    materials = tool.study.solver_materials(tool.study.METAL, tool.study.SAND, 300.0)
    fill = InstantFill(tool.study.POUR_K, tool.study.MOLD_K)
    outer = OuterConditions(open_metal=Adiabatic())
    setup = set_up_run(domain.domain, materials, fill, outer, metal_contents=domain.metal_contents)
    contents = domain.metal_contents
    cells = np.flatnonzero(np.isin(domain.domain.material_ids, domain.domain.table.metal_ids))
    check = LocalTimeCheck(setup.problem, setup.metal_table, cells)
    light = contents.cells[contents.contents < 0.9]
    check.voxels[:] = 100.0
    check.voxels[np.isin(cells, light)] = 0.5
    (warning,) = check.warnings(np.ones(cells.size, dtype=np.bool_))
    own_m3 = contents.contents[contents.contents < 0.9].sum() * domain.domain.cell_volume_m3
    assert warning.message.startswith(f"{cm3_text(own_m3)} cm3 of the solid metal")
