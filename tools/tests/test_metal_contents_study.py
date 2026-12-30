"""Metal cells with their true content in the solver (prototype, #3131)."""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import replace
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from mrfoundry.solid import (
    InstantFill,
    LiquidRegions,
    NumpyUpdateStep,
    RunSettings,
    simulate_solidification,
)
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
