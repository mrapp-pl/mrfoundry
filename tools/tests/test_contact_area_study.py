"""The solver with the factors of the contact area against references that know no voxels.

All materials are fictitious. The larger study is in ``docs/measurements/contact-area.md``.
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import replace
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    DomainBody,
    MaterialCategory,
    generate_material_domain,
    generate_voxel_grid,
)

TOOLS = Path(__file__).resolve().parents[1]


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "contact_area_study", TOOLS / "contact_area_study.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


@pytest.mark.parametrize("name", ["endless cylinder", "ball"])
def test_a_round_casting_agrees_with_the_one_dimensional_program(name: str) -> None:
    ((_, _, _, plain, corrected),) = tool.errors([name], [300.0], [0.0025])
    # A cube along the grid with as many voxels is 3 % too long.
    assert plain < -0.03
    assert 0.0 < corrected < 0.05


@pytest.mark.parametrize(("body", "contact"), [("cube", 300.0), ("cube", 1000.0)])
def test_a_turned_casting_freezes_like_the_one_along_the_grid(body: str, contact: float) -> None:
    straight, turned = (
        tool.domain_of(tool.CASES[f"{body}, {how}"].mesh(0.0025), 0.0025, tool.ALL_SIDES)
        for how in ("along the grid", "turned 20/30/10")
    )
    expected = float(np.nanmax(tool.times_s(straight, contact)))
    plain = float(np.nanmax(tool.times_s(replace(turned, contact_area=None), contact)))
    corrected = float(np.nanmax(tool.times_s(turned, contact)))
    assert corrected == pytest.approx(expected, rel=0.015)
    assert plain < 0.95 * expected


def test_a_casting_along_the_grid_keeps_every_bit_of_its_times() -> None:
    domain = tool.domain_of(tool.mixed_mesh(), 0.005, tool.ALL_SIDES)
    np.testing.assert_array_equal(
        tool.times_s(domain, 300.0), tool.times_s(replace(domain, contact_area=None), 300.0)
    )


def test_a_chill_of_sand_changes_nothing() -> None:
    ball = t0.sphere(0.02, 4).mesh
    casting = DomainBody("ball", MaterialCategory.CASTING, "fictitious_alloy", ball)
    block = t0.cube(0.04).mesh
    middle = 0.5 * np.sum(block.bounds_m, axis=0)
    beside = SurfaceMesh.from_arrays(block.vertices_m - middle + [0.02, 0.0, 0.0], block.faces)
    chill = DomainBody("chill", MaterialCategory.CHILL, "fictitious_sand", beside)
    times = [
        tool.times_s(
            generate_material_domain(
                bodies,
                generate_voxel_grid(ball, 0.005).grid,
                sand_thickness_m=0.03,
                sand_material="fictitious_sand",
            ),
            300.0,
        )
        for bodies in ([casting], [casting, chill])
    ]
    np.testing.assert_array_equal(times[0], times[1])


def test_the_table_has_one_line_for_each_casting_and_voxel_size() -> None:
    rows = [("a", 0.005, 300.0, -0.1, 0.02), ("a", 0.005, 1000.0, -0.05, 0.03)]
    lines = tool.errors_table(rows).splitlines()
    assert len(lines) == 3
    assert "-10.0 -> +2.0" in lines[2]
    assert "-5.0 -> +3.0" in lines[2]


def test_the_error_of_an_oblique_slab_shrinks_with_the_voxels() -> None:
    """The exact factor leaves no error that stays, only one that falls with the voxel size."""
    reference = tool.slab_reference_s(300.0)
    coarse, fine = (
        tool.slab_time_s((2, 3, 6), voxel, 300.0) / reference - 1.0 for voxel in (0.0025, 0.00125)
    )
    assert 0.0 < fine < 0.7 * coarse < 0.01


def test_a_slab_along_the_grid_takes_as_long_as_in_the_solver() -> None:
    """Cut on all four sides, the plate of the solver is an endless slab too."""
    plate = t0.plate(tool.SLAB_M, 0.02, 0.02).mesh
    sand = (tool.SLAB_SAND_M, tool.SLAB_SAND_M)
    sides = tuple(sand if axis == 0 else (0.0, 0.0) for axis in range(3))
    solved = tool.last_time_s(tool.domain_of(plate, 0.0025, sides), 300.0)
    assert tool.slab_time_s((1,), 0.0025, 300.0) == pytest.approx(solved, rel=2e-3)
