"""Analyses of a model that is cut at a plane of symmetry (issue #2553; fictitious solids)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.mirrored_model import MIRRORED_SIDES_PARAMETER, ModelSide
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.workflow import analyze_casting_model, import_casting_model
from mrfoundry.workflow.hot_spots import FeedingZoneAnalysis, analyze_hot_spots

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]

SPACING_M = 0.004
PLATE_WITH_BLOCK: list[Box] = [
    ((-0.1, -0.06, 0.0), (0.1, 0.06, 0.03)),
    ((-0.03, -0.03, 0.03), (0.03, 0.03, 0.08)),
]
# A thin bar with a large block at each end and a smaller one in the middle. The half has no hot
# spot in the middle block.
THREE_BLOCKS: list[Box] = [
    ((-0.15, -0.015, -0.015), (0.15, 0.015, 0.015)),
    ((-0.025, -0.025, -0.025), (0.025, 0.025, 0.025)),
    ((-0.15, -0.04, -0.04), (-0.07, 0.04, 0.04)),
    ((0.07, -0.04, -0.04), (0.15, 0.04, 0.04)),
]


def _cut(boxes: list[Box], *axes: int) -> list[Box]:
    """The part of the boxes at positive coordinates of the axes."""
    part = []
    for low, high in boxes:
        start = tuple(max(c, 0.0) if a in axes else c for a, c in enumerate(low))
        if all(a < b for a, b in zip(start, high, strict=True)):
            part.append(((start[0], start[1], start[2]), high))
    return part


def _mesh(boxes: list[Box]) -> SurfaceMesh:
    solid = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(solid.vertices, solid.faces)


def _zones(result: FeedingZoneAnalysis) -> list[tuple[float, ...]]:
    return [
        (
            zone.inscribed_radius_m,
            zone.volume_m3,
            zone.cooling_area_m2,
            zone.contact_area_m2,
        )
        for zone in result.zones
    ]


@pytest.mark.parametrize(
    ("boxes", "sides", "zone_count"),
    [
        pytest.param(PLATE_WITH_BLOCK, [ModelSide.Y_MIN], 1, id="half"),
        pytest.param(PLATE_WITH_BLOCK, [ModelSide.X_MIN, ModelSide.Y_MIN], 1, id="quarter"),
        pytest.param(THREE_BLOCKS, [ModelSide.X_MIN], 3, id="hot spot at the plane"),
    ],
)
def test_the_part_gives_the_results_of_the_whole_model(
    boxes: list[Box], sides: list[ModelSide], zone_count: int
) -> None:
    whole_mesh = _mesh(boxes)
    part_mesh = _mesh(_cut(boxes, *(side.axis for side in sides)))
    whole = analyze_casting_model(whole_mesh, SPACING_M)
    part = analyze_casting_model(part_mesh, SPACING_M, cut_sides=sides)
    assert part.modulus.volume_m3 == pytest.approx(whole.modulus.volume_m3, rel=1e-12)
    assert part.modulus.cooling_area_m2 == pytest.approx(whole.modulus.cooling_area_m2, rel=1e-12)
    assert part.analysis.max_distance_m == pytest.approx(whole.analysis.max_distance_m, rel=1e-6)
    assert part.analysis.thinnest_wall_m == pytest.approx(whole.analysis.thinnest_wall_m, rel=1e-6)
    assert part.warnings == whole.warnings
    assert part.surface_mesh.volume_m3 == pytest.approx(whole_mesh.volume_m3, rel=1e-12)

    zones = analyze_hot_spots(part, part.surface_mesh)
    expected = analyze_hot_spots(whole, whole_mesh)
    assert len(zones.zones) == zone_count
    np.testing.assert_allclose(_zones(zones), _zones(expected), rtol=1e-6)
    assert len(zones.necks) == len(expected.necks)
    # Taken as it is, the part gives a modulus that is too small.
    alone = analyze_casting_model(part_mesh, SPACING_M).modulus.modulus_m
    assert alone is not None
    assert whole.modulus.modulus_m is not None
    assert alone < 0.97 * whole.modulus.modulus_m


def test_the_automatic_spacing_is_that_of_the_whole_model() -> None:
    # Cut along its middle, the plate looks half as thick.
    plate: list[Box] = [((-0.06, -0.06, -0.015), (0.06, 0.06, 0.015))]
    whole = analyze_casting_model(_mesh(plate))
    part = analyze_casting_model(_mesh(_cut(plate, 2)), cut_sides=[ModelSide.Z_MIN])
    assert part.analysis.thinnest_wall_m == pytest.approx(0.03, rel=1e-6)
    assert part.analysis.grid.spacing_m == pytest.approx(whole.analysis.grid.spacing_m, rel=1e-9)


def test_the_hot_spots_refuse_the_mesh_that_was_not_mirrored() -> None:
    half = _mesh(_cut(PLATE_WITH_BLOCK, 1))
    casting = analyze_casting_model(half, SPACING_M, cut_sides=[ModelSide.Y_MIN])
    with pytest.raises(ValueError, match="mesh"):
        analyze_hot_spots(casting, half)


def test_without_a_side_the_given_mesh_is_analyzed() -> None:
    mesh = _mesh(PLATE_WITH_BLOCK)
    assert analyze_casting_model(mesh, SPACING_M).surface_mesh is mesh


def test_the_import_step_names_the_mirrored_sides(tmp_path: Path) -> None:
    solid = t0.boxes_union_mesh(_cut(PLATE_WITH_BLOCK, 0, 1))
    path = tmp_path / "quarter.stl"
    trimesh.Trimesh(solid.vertices * 1000.0, solid.faces).export(path)
    imported = import_casting_model(path, source_unit="mm", registry=ReaderRegistry([StlReader()]))
    casting = analyze_casting_model(
        imported.mesh, SPACING_M, cut_sides=[ModelSide.Y_MIN, ModelSide.X_MIN]
    )
    before, after = imported.mesh.provenance, casting.surface_mesh.provenance
    assert before is not None
    assert after is not None
    assert after.parameters == {**before.parameters, MIRRORED_SIDES_PARAMETER: "x_min,y_min"}
    assert MIRRORED_SIDES_PARAMETER not in before.parameters
    assert casting.modulus.volume_m3 == pytest.approx(0.9e-3, rel=1e-6)
    # One side after the other would lose the first one from the record.
    with pytest.raises(ValueError, match="already mirrored at x_min,y_min"):
        analyze_casting_model(casting.surface_mesh, SPACING_M, cut_sides=[ModelSide.Z_MIN])
