"""One gap between two bodies gives one warning, and no gap goes without one (issue #2681).

Three castings, each with two risers drawn as bodies of their own: a plate, a stepped block and a
flange turned in space. Fictitious solids only.
"""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.distance_analysis import BODY_GAP_QUANTITY, analyze_distance_field
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.fill_check import UNRESOLVED_GAP_QUANTITY
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY, read_near_bodies_message

_GAP_QUANTITIES = (NEAR_BODIES_QUANTITY, UNRESOLVED_GAP_QUANTITY, BODY_GAP_QUANTITY)


def _cylinder(
    radius_m: float, height_m: float, x_m: float, y_m: float, bottom_m: float
) -> trimesh.Trimesh:
    solid = trimesh.creation.cylinder(radius_m, height_m, sections=48)
    assert isinstance(solid, trimesh.Trimesh)
    solid.apply_translation((x_m, y_m, bottom_m + 0.5 * height_m))
    return solid


def _casting(name: str, gap_m: float) -> SurfaceMesh:
    if name == "plate":
        solids = [
            t0.boxes_union_mesh([((0.0, 0.0, 0.0), (0.24, 0.12, 0.03))]),
            _cylinder(0.03, 0.08, 0.06, 0.06, 0.03 + gap_m),
            _cylinder(0.03, 0.08, 0.18, 0.06, 0.03 + gap_m),
        ]
    elif name == "step":
        solids = [
            t0.boxes_union_mesh(
                [((0.0, 0.0, 0.0), (0.1, 0.1, 0.06)), ((0.1, 0.0, 0.0), (0.26, 0.1, 0.025))]
            ),
            _cylinder(0.035, 0.09, 0.05, 0.05, 0.06 + gap_m),
            _cylinder(0.025, 0.07, 0.19, 0.05, 0.025 + gap_m),
        ]
    else:
        solids = [
            _cylinder(0.1, 0.04, 0.0, 0.0, 0.0),
            _cylinder(0.028, 0.075, -0.06, 0.0, 0.04 + gap_m),
            _cylinder(0.028, 0.075, 0.06, 0.0, 0.04 + gap_m),
        ]
    starts = np.cumsum([0, *(len(solid.vertices) for solid in solids[:-1])])
    vertices_m = np.concatenate([solid.vertices for solid in solids])
    if name == "flange":
        vertices_m = Rotation.from_euler("xyz", (25, 25, 25), degrees=True).apply(vertices_m)
    faces = np.concatenate([s.faces + start for s, start in zip(solids, starts, strict=True)])
    return SurfaceMesh.from_arrays(vertices_m, faces, merge_vertices=False)


@pytest.mark.parametrize("gap_m", [0.0002, 0.002])
@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("name", ["plate", "step", "flange"])
def test_two_gaps_give_one_warning_that_lists_both(
    name: str, automatic: bool, gap_m: float
) -> None:
    mesh = _casting(name, gap_m)
    # The cell limit keeps the automatic grid, down to 0.3 mm for a gap of 0.2 mm, small.
    grid = (
        generate_voxel_grid(mesh, max_cells=400_000)
        if automatic
        else generate_voxel_grid(mesh, 0.004)
    )
    warnings = analyze_distance_field(grid).warnings
    [warning] = [w for w in warnings if w.quantity in _GAP_QUANTITIES]
    text = read_near_bodies_message(warning.message)
    assert text is not None
    assert [pair.gap_mm for pair in text.listed] == [f"{1e3 * gap_m:g}"] * 2
    assert text.joined + text.kept_apart == 2
    places = {pair.place_mm for pair in text.listed}
    assert len(places) == 2


@pytest.mark.parametrize("name", ["plate", "step"])
def test_risers_that_touch_the_casting_give_none(name: str) -> None:
    warnings = analyze_distance_field(generate_voxel_grid(_casting(name, 0.0), 0.004)).warnings
    assert not [w for w in warnings if w.quantity in _GAP_QUANTITIES]


def test_the_grid_can_join_one_riser_and_keep_the_other_apart() -> None:
    warnings = analyze_distance_field(generate_voxel_grid(_casting("step", 0.002), 0.004)).warnings
    [message] = [w.message for w in warnings if w.quantity == NEAR_BODIES_QUANTITY]
    text = read_near_bodies_message(message)
    assert text is not None
    states = {round(float(pair.place_mm[0]), -1): pair.joined for pair in text.listed}
    assert states == {50.0: True, 190.0: False}
