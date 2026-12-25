"""Tests of hot spots and feeding zones (ADR 0011, proposed)."""

from __future__ import annotations

import itertools
import json
import math
import tracemalloc
from collections.abc import Callable, Sequence
from dataclasses import replace
from fractions import Fraction
from typing import Any

import numpy as np
import pytest
import trimesh
from scipy import ndimage
from scipy.spatial.transform import Rotation

from mrfoundry.analysis import hot_spots as hot_spots_module
from mrfoundry.analysis import modulus as modulus_module
from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.analysis.edt_field import DistanceField, DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence
from mrfoundry.analysis.hot_spots import (
    DEFAULT_MIN_PROMINENCE_DIAGONALS,
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
    HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
    UNRESOLVED_PROMINENCE_FRACTION,
    HotSpotAnalysis,
    find_hot_spots,
    zone_moduli,
)
from mrfoundry.analysis.modulus import (
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_DEVIATION_RTOL,
    casting_modulus,
    region_modulus,
)
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import (
    VolumeAttribution,
    VolumeFallback,
    VoxelGrid,
    generate_voxel_grid,
    surface_attribution,
)
from mrfoundry.mesh.resolution import MIN_VOXELS_ACROSS_WALL, VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.mesh.volume_attribution import count_volume

H = 0.0025
"""Grid spacing of most tests, in meters."""

_STRUCTURE_26 = np.ones((3, 3, 3), dtype=bool)


def _boxes(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _analyze(
    mesh: SurfaceMesh, spacing_m: float | None = H, min_prominence_m: float | None = None
) -> HotSpotAnalysis:
    grid = generate_voxel_grid(mesh, spacing_m).grid
    return find_hot_spots(distance_field_m(grid), min_prominence_m=min_prominence_m)


# Two cubes (100 mm and 60 mm) joined by a 20 mm x 20 mm bar: two hot spots, one neck.
DUMBBELL = _boxes(
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)
# Two separate cubes: two bodies.
TWO_BODIES = _boxes(((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)), ((0.1, 0.0, 0.0), (0.14, 0.04, 0.04)))
# A 60 mm block with a 20 mm plate attached: the plate's mid-plane is a plateau that drains
# into the block, so there is one hot spot.
BLOCK_AND_PLATE = _boxes(
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.0, 0.02), (0.2, 0.06, 0.04)),
)

T0_SOLIDS = {
    "cube": t0.cube(0.1),
    "sphere": t0.sphere(0.05),
    "cylinder": t0.cylinder(0.05, 0.2),
    "plate": t0.plate(0.02, 0.2, 0.2),
    "l_junction": t0.l_junction(0.02, 0.1, 0.1),
    "t_junction": t0.t_junction(0.02, 0.2, 0.1, 0.1),
    "x_junction": t0.x_junction(0.02, 0.2, 0.1),
}


def _assert_partition(analysis: HotSpotAnalysis) -> None:
    """Every inside voxel has one zone, every zone is connected and holds its hot spot."""
    grid = analysis.field.grid
    zones = analysis.zones
    assert zones.dtype == np.int32
    assert not zones.flags.writeable
    np.testing.assert_array_equal(zones > 0, grid.mask)
    labels = [spot.zone for spot in analysis.hot_spots]
    assert labels == list(range(1, len(labels) + 1))
    assert sum(spot.zone_voxel_count for spot in analysis.hot_spots) == grid.inside_count
    for spot in analysis.hot_spots:
        region = zones == spot.zone
        assert int(region.sum()) == spot.zone_voxel_count
        _, components = ndimage.label(region, structure=_STRUCTURE_26)
        assert components == 1
        assert zones[spot.index] == spot.zone
        assert zones[spot.peak_index] == spot.zone
        assert analysis.field.values_m[spot.peak_index] == spot.inscribed_radius_m
        assert spot.zone_volume_m3 == pytest.approx(spot.zone_voxel_count * grid.voxel_volume_m3)
    radii = [spot.inscribed_radius_m for spot in analysis.hot_spots]
    assert radii == sorted(radii, reverse=True)


@pytest.mark.parametrize("name", sorted(T0_SOLIDS))
@pytest.mark.parametrize("spacing_m", [None, 0.005, H])
def test_t0_solids_have_one_hot_spot(name: str, spacing_m: float | None) -> None:
    solid = T0_SOLIDS[name]
    analysis = _analyze(solid.mesh, spacing_m)

    assert len(analysis.hot_spots) == 1
    spot = analysis.hot_spots[0]
    assert spot.prominence_m is None
    assert analysis.connections == ()
    _assert_partition(analysis)
    assert spot.inscribed_radius_m == analysis.field.max_m


@pytest.mark.parametrize("name", ["cube", "sphere", "cylinder"])
def test_compact_solids_have_the_hot_spot_at_the_center(name: str) -> None:
    solid = T0_SOLIDS[name]
    analysis = _analyze(solid.mesh)
    spot = analysis.hot_spots[0]
    center = (
        np.asarray(solid.mesh.vertices_m).min(axis=0) / 2
        + np.asarray(solid.mesh.vertices_m).max(axis=0) / 2
    )
    h = analysis.field.grid.max_spacing_m
    # The reported voxel is the highest voxel nearest to the middle of the highest voxels:
    # within half a voxel diagonal of the center when they are symmetric about it.
    assert np.linalg.norm(np.asarray(spot.position_m) - center) <= math.sqrt(3) / 2 * h + 1e-12
    assert np.linalg.norm(np.asarray(spot.core_centroid_m) - center) <= h
    assert solid.inscribed_radius_m is not None
    # The grid is not aligned with the center, so the nearest voxel center can miss it by
    # half a voxel diagonal.
    assert abs(spot.inscribed_radius_m - solid.inscribed_radius_m) <= math.sqrt(3) / 2 * h


def test_plate_core_is_the_mid_plane() -> None:
    analysis = _analyze(T0_SOLIDS["plate"].mesh)
    spot = analysis.hot_spots[0]
    # The mid-plane of a plate is flat: the core spans most of it, its centroid is the
    # center of the plate.
    assert spot.core_voxel_count > 0.5 * (0.2 / H) ** 2
    np.testing.assert_allclose(spot.core_centroid_m, (0.0, 0.0, 0.0), atol=H)
    # The grid samples the mid-plane evenly: all of it holds the peak value with equal
    # neighbors, so the position is its middle, within half a voxel diagonal of the center.
    assert np.linalg.norm(spot.position_m) <= math.sqrt(3) / 2 * H + 1e-12


def test_x_junction_hot_spot_is_in_the_crossing() -> None:
    analysis = _analyze(T0_SOLIDS["x_junction"].mesh)
    spot = analysis.hot_spots[0]
    x, y, _ = spot.position_m
    # The crossing of the two 20 mm plates is the square |x|, |y| <= 10 mm.
    assert abs(x) <= 0.01 + H
    assert abs(y) <= 0.01 + H
    # The inscribed radius at the crossing is larger than in a plate (10 mm).
    assert spot.inscribed_radius_m > 0.01 + H / 2


def _distance_to_segment(
    point: tuple[float, float, float], start: np.ndarray, end: np.ndarray
) -> float:
    p = np.asarray(point)
    along = float(np.clip(np.dot(p - start, end - start) / np.dot(end - start, end - start), 0, 1))
    return float(np.linalg.norm(p - (start + along * (end - start))))


def _junction_axis(solid: t0.T0Solid) -> tuple[np.ndarray, np.ndarray]:
    """Segment of the centers of the largest inscribed spheres of an L or T junction: the
    center of the largest circle of the section (``mrfoundry.geometry.t0``), from one end
    face to the other less the radius."""
    t = solid.parameters["thickness_m"]
    depth = solid.parameters["depth_m"]
    radius = solid.inscribed_radius_m
    assert radius is not None
    if solid.name == "l_junction":
        x, y = radius, radius  # touches both outer faces x = 0 and y = 0
    else:
        x, y = 0.0, 5.0 * t / 8.0
    return np.array([x, y, radius]), np.array([x, y, depth - radius])


# The T0 junctions of the issue #241 review, at its spacings: the core follows the
# mid-planes of the plates, so its centroid lay 15 to 21 mm from the junction (94 mm for an
# L with 400 mm legs).
JUNCTIONS = {
    "l_junction": T0_SOLIDS["l_junction"],
    "t_junction": T0_SOLIDS["t_junction"],
    "l_junction_long_legs": t0.l_junction(0.02, 0.4, 0.04),
    "t_junction_long_web": t0.t_junction(0.02, 0.2, 0.3, 0.04),
}


@pytest.mark.parametrize(
    ("name", "spacing_m"),
    [
        ("l_junction", None),
        ("l_junction", H),
        ("t_junction", None),
        ("t_junction", H),
        ("l_junction_long_legs", 0.004),
        ("t_junction_long_web", 0.004),
    ],
)
def test_junction_hot_spot_is_at_the_junction(name: str, spacing_m: float | None) -> None:
    solid = JUNCTIONS[name]
    analysis = _analyze(solid.mesh, spacing_m)
    (spot,) = analysis.hot_spots
    start, end = _junction_axis(solid)
    diagonal = math.sqrt(sum(step * step for step in analysis.field.grid.spacing_m))
    # The voxel holding a point of the axis has its center within half a diagonal of it;
    # the overestimate of the field (up to one diagonal, module docstring "Threshold") can
    # give the same or a higher value to a neighbor of that voxel, hence one diagonal. It
    # is below the 10 mm of the M1 acceptance (ADR 0011, "To verify") at these spacings.
    assert _distance_to_segment(spot.position_m, start, end) <= diagonal
    # The core centroid, reported unchanged, is pulled along the plates.
    assert _distance_to_segment(spot.core_centroid_m, start, end) > diagonal
    _assert_partition(analysis)


def test_position_breaks_ties_by_the_neighbors() -> None:
    # An L junction 20 mm thick at 4 mm: five voxels across each leg, so the corner and the
    # mid-planes of the legs have the same distance (12 mm) and the same regional maximum.
    # The corner voxel has more of the thick section around it.
    solid = JUNCTIONS["l_junction_long_legs"]
    analysis = _analyze(solid.mesh, 0.004)
    (spot,) = analysis.hot_spots
    field = analysis.field
    grid = field.grid
    start, end = _junction_axis(solid)
    highest = np.argwhere(grid.mask & (field.values_m == spot.inscribed_radius_m))
    centers = np.asarray(grid.origin_m) + (highest + 0.5) * np.asarray(grid.spacing_m)
    reach = max(_distance_to_segment(tuple(c), start, end) for c in centers)
    # The highest value reaches more than half way down the 400 mm legs ...
    assert reach > solid.parameters["leg_m"] / 2
    # ... but the position is the corner, within one voxel diagonal of the axis.
    diagonal = math.sqrt(sum(step * step for step in grid.spacing_m))
    assert _distance_to_segment(spot.position_m, start, end) <= diagonal
    assert field.values_m[spot.index] == spot.inscribed_radius_m


def _hot_set_distances_m(solid: t0.T0Solid, point_m: np.ndarray) -> tuple[float, float]:
    """Distance from a point, in the frame of a T0 cylinder, plate or junction, to the set
    of the centers of its largest inscribed spheres (its flat maximum) and to the middle of
    that set."""
    p = np.asarray(point_m, dtype=np.float64)
    if solid.name == "plate":
        t = solid.parameters["thickness_m"]
        half = np.array(
            [(solid.parameters["length_m"] - t) / 2, (solid.parameters["width_m"] - t) / 2, 0.0]
        )
        return float(np.linalg.norm(p - np.clip(p, -half, half))), float(np.linalg.norm(p))
    if solid.name == "cylinder":
        reach = solid.parameters["height_m"] / 2 - solid.parameters["radius_m"]
        start, end = np.array([0.0, 0.0, -reach]), np.array([0.0, 0.0, reach])
    elif solid.name == "x_junction":
        radius = solid.inscribed_radius_m
        assert radius is not None
        depth = solid.parameters["depth_m"]
        start, end = np.array([0.0, 0.0, radius]), np.array([0.0, 0.0, depth - radius])
    else:
        start, end = _junction_axis(solid)
    middle = (start + end) / 2
    return _distance_to_segment(tuple(p), start, end), float(np.linalg.norm(p - middle))


def _tilted(
    solid: t0.T0Solid, angles_deg: tuple[float, float, float]
) -> tuple[SurfaceMesh, Callable[[Any], np.ndarray]]:
    """The solid rotated about the center of its bounding box by the extrinsic x, y, z
    angles, and the map of a point of the rotated solid back to the frame of the solid."""
    vertices = np.asarray(solid.mesh.vertices_m, dtype=np.float64)
    center = (vertices.min(axis=0) + vertices.max(axis=0)) / 2
    rotation = Rotation.from_euler("xyz", angles_deg, degrees=True)
    mesh = SurfaceMesh.from_arrays(
        rotation.apply(vertices - center) + center,
        np.asarray(solid.mesh.faces),
        merge_vertices=False,
    )

    def back(point_m: Any) -> np.ndarray:
        return np.asarray(rotation.inv().apply(np.asarray(point_m) - center) + center)

    return mesh, back


@pytest.mark.parametrize(("name", "angles_deg"), [("plate", (5, 3, 0)), ("cylinder", (1, 2, 0))])
def test_position_on_a_tilted_flat_maximum_lies_on_it(
    name: str, angles_deg: tuple[float, float, float]
) -> None:
    # Module docstring, "Core and position", limitation: on a flat maximum tilted against
    # the grid the position lies on the flat maximum (the mid-plane, the axis), not
    # necessarily in its middle; the core centroid lies in the middle.
    solid = T0_SOLIDS[name]
    mesh, back = _tilted(solid, angles_deg)
    analysis = _analyze(mesh)
    (spot,) = analysis.hot_spots
    assert not spot.warnings
    diagonal = math.sqrt(sum(step * step for step in analysis.field.grid.spacing_m))
    # The voxel holding a point of the flat maximum has its center within half a diagonal;
    # the overestimate of the field can give a neighbor the highest value (see
    # test_junction_hot_spot_is_at_the_junction), hence one diagonal.
    to_set, to_middle = _hot_set_distances_m(solid, back(spot.position_m))
    assert to_set <= diagonal
    # Measured, module docstring: here the position is farther from the middle than the
    # 10 mm of the M1 acceptance (ADR 0011, "To verify").
    assert to_middle > 0.01
    # The core is the whole flat maximum, symmetric about its middle.
    assert _hot_set_distances_m(solid, back(spot.core_centroid_m))[1] <= diagonal
    _assert_partition(analysis)


TILT_ANGLES_DEG = ((1, 2, 0), (5, 3, 0), (33, -12, 7), (10, 20, 30))
"""Rotations of the tilted-solid measurement of the module docstring, extrinsic x, y, z."""

TILTED_SOLIDS = ("cylinder", "plate", "l_junction", "t_junction", "x_junction")

# Measured (module docstring, "Core and position"), in meters, the largest over the
# rotations and the two grids: the distance from the position to the flat maximum, ...
TILTED_TO_FLAT_MAXIMUM_M = {
    "cylinder": 0.0047,
    "plate": 0.0018,
    "l_junction": 0.0016,
    "t_junction": 0.0020,
    "x_junction": 0.0017,
}
# ... to its middle ...
TILTED_TO_MIDDLE_M = {
    "cylinder": 0.0528,
    "plate": 0.0549,
    "l_junction": 0.0381,
    "t_junction": 0.0339,
    "x_junction": 0.0308,
}
# ... and the shift of the position between h = 4 mm and h/2.
TILTED_SHIFT_M = {
    "cylinder": 0.0590,
    "plate": 0.1284,
    "l_junction": 0.0451,
    "t_junction": 0.0338,
    "x_junction": 0.0288,
}


@pytest.mark.slow
def test_position_on_junctions_over_a_sweep_of_spacings() -> None:
    # The junction measurement of the module docstring ("Core and position"): the default
    # grid and every requested spacing from 1.5 to 5 mm in steps of 0.05 mm.
    spacings: list[float | None] = [None, *(round(0.0015 + 0.00005 * k, 5) for k in range(71))]
    worst: dict[str, tuple[float, float]] = {}
    for name in ("l_junction", "t_junction"):
        solid = T0_SOLIDS[name]
        for spacing_m in spacings:
            analysis = _analyze(solid.mesh, spacing_m)
            (spot,) = analysis.hot_spots
            diagonal = math.sqrt(sum(step * step for step in analysis.field.grid.spacing_m))
            to_axis = _hot_set_distances_m(solid, np.asarray(spot.position_m))[0]
            if to_axis > worst.get(name, (0.0, 0.0))[0]:
                worst[name] = (to_axis, to_axis / diagonal)
    assert worst["l_junction"][0] == pytest.approx(0.0036, abs=1e-4)
    assert worst["t_junction"][0] == pytest.approx(0.0043, abs=1e-4)
    assert max(ratio for _, ratio in worst.values()) == pytest.approx(0.52, abs=0.01)


@pytest.mark.slow
def test_position_on_tilted_solids() -> None:
    # The tilted-solid measurement of the module docstring ("Core and position").
    to_set: dict[str, float] = {}
    to_middle: dict[str, float] = {}
    warned = []
    for name in TILTED_SOLIDS:
        solid = T0_SOLIDS[name]
        for angles_deg in TILT_ANGLES_DEG:
            mesh, back = _tilted(solid, angles_deg)
            for spacing_m in (None, H):
                analysis = _analyze(mesh, spacing_m)
                (spot,) = analysis.hot_spots
                if spot.warnings:
                    warned.append((name, angles_deg, spacing_m))
                    continue
                diagonal = math.sqrt(sum(s * s for s in analysis.field.grid.spacing_m))
                on_set, off_middle = _hot_set_distances_m(solid, back(spot.position_m))
                assert on_set <= diagonal
                to_set[name] = max(to_set.get(name, 0.0), on_set)
                to_middle[name] = max(to_middle.get(name, 0.0), off_middle)
    # The plate rotated by (1, 2, 0) degrees holds an unresolved maximum on both grids (6 or
    # 7 and 8 or 9 voxels across): its core is cut at the saddle and the hot spot warns
    # (module docstring, "Warnings").
    assert warned == [("plate", (1, 2, 0), None), ("plate", (1, 2, 0), H)]
    assert to_set == pytest.approx(TILTED_TO_FLAT_MAXIMUM_M, abs=1e-4)
    assert to_middle == pytest.approx(TILTED_TO_MIDDLE_M, abs=1e-4)


@pytest.mark.parametrize(
    ("spacing_m", "voxels_across"),
    [(0.0024, 8), (0.0028, 7), (None, 6), (0.0032, 6), (0.0035, 5)],
)
def test_the_plate_tilted_by_1_and_2_degrees_warns_at_an_even_number_of_voxels_across(
    spacing_m: float | None, voxels_across: int
) -> None:
    # The false alarm of the module docstring ("Warnings"), on the field of a bare grid:
    # the mid-plane holds n or n + 1 voxels across, so this field steps by one voxel edge for an
    # even n and not for an odd n.
    solid = T0_SOLIDS["plate"]
    angles_deg = (1, 2, 0)
    mesh, _ = _tilted(solid, angles_deg)
    analysis = _analyze(mesh, spacing_m)
    edge_m = analysis.field.grid.spacing_m[2]
    normal_z = Rotation.from_euler("xyz", angles_deg, degrees=True).apply([0.0, 0.0, 1.0])[2]
    assert math.floor(0.02 / normal_z / edge_m) == voxels_across  # the 20 mm plate, along z

    (spot,) = analysis.hot_spots
    if voxels_across % 2 == 0:
        (warning,) = spot.warnings
        assert warning.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
        assert warning.value == pytest.approx(edge_m, rel=1e-6)
    else:
        assert not spot.warnings


@pytest.mark.slow
def test_convergence_on_tilted_solids() -> None:
    # The convergence check h vs h/2 at 4 mm on the tilted solids (module docstring, "Core
    # and position"): the position moves along the flat maximum, but the coarse position
    # still lies in the fine core, so the check does not warn.
    shifts: dict[str, float] = {}
    for name in TILTED_SOLIDS:
        for angles_deg in TILT_ANGLES_DEG:
            mesh, _ = _tilted(T0_SOLIDS[name], angles_deg)
            convergence = hot_spot_convergence(mesh, 0.004)
            (match,) = convergence.comparison.matches
            assert not convergence.warnings
            assert match.position_converged
            shifts[name] = max(shifts.get(name, 0.0), match.shift_m)
    assert shifts == pytest.approx(TILTED_SHIFT_M, abs=1e-4)


def test_dumbbell_has_two_hot_spots_and_one_neck() -> None:
    analysis = _analyze(DUMBBELL)
    big, small = analysis.hot_spots
    h = analysis.field.grid.max_spacing_m

    assert big.prominence_m is None
    assert abs(big.inscribed_radius_m - 0.05) <= h / 2
    assert abs(small.inscribed_radius_m - 0.03) <= h / 2
    assert 0.0 <= big.position_m[0] <= 0.1
    assert 0.2 <= small.position_m[0] <= 0.26
    (neck,) = analysis.connections
    assert (neck.zone_a, neck.zone_b) == (1, 2)
    assert abs(neck.neck_radius_m - 0.01) <= h / 2
    assert small.prominence_m == pytest.approx(small.inscribed_radius_m - neck.neck_radius_m)
    _assert_partition(analysis)


def test_dumbbell_zone_moduli_exclude_the_neck() -> None:
    analysis = _analyze(DUMBBELL)
    big, small = zone_moduli(analysis, DUMBBELL.triangles_m)

    assert big.region == 1
    assert small.region == 2
    assert big.modulus_m is not None
    assert small.modulus_m is not None
    assert big.modulus_m > small.modulus_m
    # The neck is the 20 mm x 20 mm section of the bar, counted from voxel faces.
    assert big.contact_area_m2 == pytest.approx(0.02 * 0.02)
    assert small.contact_area_m2 == pytest.approx(0.02 * 0.02)
    # The zones share the whole casting surface.
    total = big.cooling_area_m2 + small.cooling_area_m2
    assert total == pytest.approx(DUMBBELL.area_m2)


def test_zone_moduli_scan_the_labels_once(monkeypatch: pytest.MonkeyPatch) -> None:
    # Review finding: every zone validated and rescanned the whole label array (its voxel
    # count and its contact area), so the time grew with zones x cells. The zones are now
    # checked once and counted in one pass, with the same results.
    analysis = _analyze(DUMBBELL)
    grid = analysis.field.grid
    expected = tuple(
        region_modulus(grid, analysis.zones, spot.zone, DUMBBELL.triangles_m)
        for spot in analysis.hot_spots
    )
    calls = 0
    original = surface_attribution.checked_labels

    def counting_labels(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        return original(*args)

    def no_contact_per_zone(*args: Any) -> float:
        raise AssertionError("the contact area is counted for all zones at once")

    monkeypatch.setattr(modulus_module, "checked_labels", counting_labels)
    monkeypatch.setattr(modulus_module, "_contact_area_m2", no_contact_per_zone)
    moduli = zone_moduli(analysis, DUMBBELL.triangles_m)

    assert calls == 1
    assert moduli == expected
    assert len(moduli) == 2


def test_prominence_threshold_selects_the_hot_spots() -> None:
    grid = generate_voxel_grid(DUMBBELL, H).grid
    field = distance_field_m(grid)
    prominence = find_hot_spots(field).hot_spots[1].prominence_m
    assert prominence is not None

    below = find_hot_spots(field, min_prominence_m=prominence * 0.99)
    at = find_hot_spots(field, min_prominence_m=prominence)
    assert len(below.hot_spots) == 2
    # A maximum needs a prominence strictly larger than the threshold.
    assert len(at.hot_spots) == 1
    assert at.connections == ()
    _assert_partition(at)


def test_separate_bodies_each_have_a_hot_spot() -> None:
    analysis = _analyze(TWO_BODIES)

    assert len(analysis.hot_spots) == 2
    assert all(spot.prominence_m is None for spot in analysis.hot_spots)
    assert analysis.connections == ()
    first, second = analysis.hot_spots
    assert first.position_m[0] < 0.05 < 0.1 < second.position_m[0]
    _assert_partition(analysis)


def test_a_plateau_that_drains_is_not_a_hot_spot() -> None:
    analysis = _analyze(BLOCK_AND_PLATE)

    assert len(analysis.hot_spots) == 1
    assert analysis.regional_maxima == 1
    assert analysis.hot_spots[0].position_m[0] <= 0.06
    _assert_partition(analysis)


def _bar_between_cubes(first: int, second: int, bar: int = 40, width: int = 8) -> VoxelGrid:
    """Two cubes of ``first`` and ``second`` voxels joined along x by a square bar."""
    size = max(first, second)
    mask = np.zeros((first + bar + second, size, size), dtype=bool)
    middle = size // 2
    for start, length, side in (
        (0, first, first),
        (first, bar, width),
        (first + bar, second, second),
    ):
        low = middle - side // 2
        mask[start : start + length, low : low + side, low : low + side] = True
    return VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))


def _mirrored(grid: VoxelGrid) -> VoxelGrid:
    return VoxelGrid(
        mask=np.ascontiguousarray(grid.mask[::-1]), origin_m=grid.origin_m, spacing_m=grid.spacing_m
    )


def test_plateau_between_two_sections_splits_by_proximity() -> None:
    # The ridge of the bar is a plateau with an exit at each cube: it drains to the nearer
    # one, not as a whole through one exit.
    grid = _bar_between_cubes(24, 24)
    analysis = find_hot_spots(distance_field_m(grid))
    first, second = analysis.hot_spots
    assert first.zone_voxel_count == second.zone_voxel_count
    zones = analysis.zones
    np.testing.assert_array_equal(zones[:44][grid.mask[:44]], 1)
    np.testing.assert_array_equal(zones[44:][grid.mask[44:]], 2)
    _assert_partition(analysis)


@pytest.mark.parametrize(("first", "second"), [(24, 24), (40, 24), (24, 40)])
def test_zones_do_not_depend_on_mirroring(first: int, second: int) -> None:
    grid = _bar_between_cubes(first, second)
    analysis = find_hot_spots(distance_field_m(grid))
    mirror = find_hot_spots(distance_field_m(_mirrored(grid)))

    assert [s.zone_voxel_count for s in analysis.hot_spots] == [
        s.zone_voxel_count for s in mirror.hot_spots
    ]
    # The same partition, mirrored; with equal cubes the labels swap (ties go to the lower
    # voxel index).
    relabel = {1: 2, 2: 1} if first == second else {1: 1, 2: 2}
    mirrored_zones = mirror.zones[::-1]
    for label, other in relabel.items():
        np.testing.assert_array_equal(analysis.zones == label, mirrored_zones == other)


def test_dumbbell_zone_moduli_do_not_depend_on_mirroring() -> None:
    mirror_mesh = _boxes(
        ((0.16, 0.0, 0.0), (0.26, 0.1, 0.1)),
        ((0.06, 0.04, 0.04), (0.16, 0.06, 0.06)),
        ((0.0, 0.02, 0.02), (0.06, 0.08, 0.08)),
    )
    analysis = _analyze(DUMBBELL)
    mirror = _analyze(mirror_mesh)
    moduli = zone_moduli(analysis, DUMBBELL.triangles_m)
    mirror_moduli = zone_moduli(mirror, mirror_mesh.triangles_m)

    for spot, other in zip(analysis.hot_spots, mirror.hot_spots, strict=True):
        assert spot.zone_voxel_count == other.zone_voxel_count
    for modulus, other_modulus in zip(moduli, mirror_moduli, strict=True):
        assert modulus.modulus_m is not None
        assert other_modulus.modulus_m == pytest.approx(modulus.modulus_m, rel=1e-9)


# Two 30 mm cubes joined by a 25 mm x 25 mm bar, 60 mm long. The second cube is a real hot
# spot with a prominence of 2.5 mm: one voxel edge at H, below the default threshold of one
# diagonal (4.33 mm), but resolved at H / 2.
TWIN_CUBES = _boxes(
    ((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)),
    ((0.03, 0.0025, 0.0025), (0.09, 0.0275, 0.0275)),
    ((0.09, 0.0, 0.0), (0.12, 0.03, 0.03)),
)


def test_unresolved_maximum_warns() -> None:
    coarse = _analyze(TWIN_CUBES)
    fine = _analyze(TWIN_CUBES, H / 2)

    (spot,) = coarse.hot_spots
    assert coarse.regional_maxima == 2
    (warning,) = coarse.warnings
    assert spot.warnings == (warning,)
    assert warning.code == WarningCode.OUT_OF_RANGE
    assert warning.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
    assert warning.value == pytest.approx(0.0025, abs=1e-8)
    assert warning.valid_range is not None
    assert warning.valid_range.max == pytest.approx(
        UNRESOLVED_PROMINENCE_FRACTION * coarse.min_prominence_m
    )
    assert "(40, 6, 6)" in warning.message
    _assert_partition(coarse)

    # The finer grid resolves both cubes, without the warning.
    assert len(fine.hot_spots) == 2
    assert not fine.has_warnings


def test_unresolved_maximum_does_not_pull_the_position_into_the_neck() -> None:
    (spot,) = _analyze(TWIN_CUBES).hot_spots
    # The core stops at the saddle of the second cube, so the position stays in the first
    # cube (center at 15 mm) instead of the middle of the bar (60 mm).
    center = np.array([0.015, 0.015, 0.015])
    assert np.linalg.norm(np.asarray(spot.position_m) - center) <= 0.01
    assert np.linalg.norm(np.asarray(spot.core_centroid_m) - center) <= 0.01
    assert spot.position_m[0] < 0.03


def test_unresolved_saddle_is_reported() -> None:
    coarse = _analyze(TWIN_CUBES)
    (spot,) = coarse.hot_spots
    (warning,) = spot.warnings
    assert warning.value is not None
    # The highest saddle of the unresolved maximum (the second cube, peak 15 mm like the
    # first): its peak minus its prominence, within the threshold of the hot spot's peak, so
    # the core stops at it.
    assert spot.unresolved_saddle_m is not None
    assert spot.unresolved_saddle_m == pytest.approx(spot.inscribed_radius_m - warning.value)
    assert spot.inscribed_radius_m - coarse.min_prominence_m < spot.unresolved_saddle_m
    assert spot.to_provenance()["unresolved_saddle_m"] == spot.unresolved_saddle_m

    # Without an unresolved maximum there is no saddle.
    fine = _analyze(TWIN_CUBES, H / 2)
    assert all(s.unresolved_saddle_m is None for s in fine.hot_spots)
    assert all(s.to_provenance()["unresolved_saddle_m"] is None for s in fine.hot_spots)


def test_no_warning_below_half_the_threshold() -> None:
    field = distance_field_m(generate_voxel_grid(TWIN_CUBES, H).grid)
    # Prominence 2.5 mm: at or below half of a 5 mm threshold, so no warning.
    assert not find_hot_spots(field, min_prominence_m=0.005).has_warnings
    assert find_hot_spots(field, min_prominence_m=0.0049).has_warnings


@pytest.mark.parametrize("exact", [True, False], ids=["surface", "voxel_centers"])
@pytest.mark.parametrize("spacing_m", [0.005, 0.0025, 0.00125])
def test_a_prominence_equal_to_a_limit_does_not_exceed_it(spacing_m: float, exact: bool) -> None:
    # Issue #2193: cubes of 60 and 50 mm and a bar of 40 mm, all faces on voxel faces, so the
    # prominence of the second cube is 25 - 20 = 5 mm on every grid, give or take its rounding.
    mesh = _boxes(
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.01, 0.01), (0.12, 0.05, 0.05)),
        ((0.12, 0.005, 0.005), (0.17, 0.055, 0.055)),
    )
    generated = generate_voxel_grid(mesh, spacing_m)
    field = distance_field_m(generated if exact else generated.grid)
    at_the_threshold = find_hot_spots(field, min_prominence_m=0.005)
    assert len(at_the_threshold.hot_spots) == 1
    quantities = [w.quantity for w in at_the_threshold.hot_spots[0].warnings]
    assert quantities == [HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY]
    at_its_half = find_hot_spots(field, min_prominence_m=0.01)
    assert len(at_its_half.hot_spots) == 1
    assert at_its_half.hot_spots[0].warnings == ()
    assert len(find_hot_spots(field, min_prominence_m=0.0049).hot_spots) == 2


@pytest.mark.parametrize("shape", ["frame", "block"])
def test_the_position_does_not_change_when_the_grid_moves(shape: str) -> None:
    # Issue #2195: several voxels are equally near to the centroid; the lowest index counts.
    if shape == "frame":
        mask = np.ones((26, 26, 7), dtype=bool)
        mask[7:19, 7:19] = False
    else:
        mask = np.ones((8, 10, 12), dtype=bool)
    rng = np.random.default_rng(2195)
    positions = set()
    for origin in [np.zeros(3), *rng.uniform(-0.5, 0.5, (30, 3))]:
        grid = VoxelGrid(mask=mask, origin_m=tuple(origin.tolist()), spacing_m=(H, H, H))
        spot = find_hot_spots(distance_field_m(grid)).hot_spots[0]
        positions.add(spot.index)
    assert positions == {(4, 4, 3) if shape == "frame" else (3, 4, 5)}


def test_peak_memory_per_inside_voxel() -> None:
    # Regression test for the memory of the method (module docstring "Memory and time"):
    # well below the 180 bytes per inside voxel of the first version.
    cells = 80
    centers = np.arange(cells) - cells / 2 + 0.5
    x, y, z = np.meshgrid(centers, centers, centers, indexing="ij", sparse=True)
    mask = x**2 + y**2 + z**2 < (0.45 * cells) ** 2
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))
    field = distance_field_m(grid)

    tracemalloc.start()
    try:
        find_hot_spots(field)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak <= 64 * grid.inside_count + 16 * mask.size


def _tilted_cylinder(spacing_m: float = 0.002, cells: int = 80) -> DistanceField:
    """Distance field of a cylinder whose axis is not aligned with the grid."""
    centers = (np.arange(cells) + 0.5) * spacing_m - cells * spacing_m / 2
    points = np.stack(np.meshgrid(centers, centers, centers, indexing="ij"), axis=-1)
    axis = np.array([1.0, 0.37, 0.21])
    axis /= np.linalg.norm(axis)
    along = points @ axis
    radial = np.linalg.norm(points - along[..., None] * axis, axis=-1)
    mask = (radial < 0.012) & (np.abs(along) < 0.07)
    origin = -cells * spacing_m / 2
    grid = VoxelGrid(mask=mask, origin_m=(origin,) * 3, spacing_m=(spacing_m,) * 3)
    return distance_field_m(grid)


def test_spurious_maxima_of_a_tilted_cylinder_merge() -> None:
    field = _tilted_cylinder()
    every = find_hot_spots(field, min_prominence_m=0.0)
    default = find_hot_spots(field)

    # The voxel staircase gives the axis many small maxima, all less than a voxel high.
    assert every.regional_maxima > 1
    assert len(every.hot_spots) == every.regional_maxima
    h = field.grid.max_spacing_m
    for spot in every.hot_spots[1:]:
        # Below half the default threshold, where the unresolved-maximum warning starts
        # (measured, module docstring "Threshold").
        assert spot.prominence_m is not None
        assert 0.0 < spot.prominence_m <= math.sqrt(3) / 2 * h
    _assert_partition(every)
    assert not every.has_warnings

    assert default.min_prominence_m == pytest.approx(
        DEFAULT_MIN_PROMINENCE_DIAGONALS * math.sqrt(3) * h
    )
    assert len(default.hot_spots) == 1
    assert default.regional_maxima == every.regional_maxima
    _assert_partition(default)
    assert not default.has_warnings


def test_necks_are_the_highest_passes_between_zones() -> None:
    analysis = find_hot_spots(_tilted_cylinder(), min_prominence_m=0.0)
    values = analysis.field.values_m
    zones = analysis.zones
    for connection in analysis.connections:
        assert connection.zone_a < connection.zone_b
        a = zones == connection.zone_a
        b = zones == connection.zone_b
        # Largest min(d_u, d_v) over 26-neighbors u in a, v in b, by brute force.
        best = -1.0
        for shift in np.ndindex(3, 3, 3):
            offset = tuple(s - 1 for s in shift)
            if offset == (0, 0, 0):
                continue
            moved_b = np.roll(b, offset, axis=(0, 1, 2))
            moved_v = np.roll(values, offset, axis=(0, 1, 2))
            pair = a & moved_b
            if pair.any():
                best = max(best, float(np.minimum(values, moved_v)[pair].max()))
        assert connection.neck_radius_m == best


def test_result_is_deterministic() -> None:
    # Two equal cubes joined by a bar: equal peaks, the tie goes to the lower voxel index.
    mesh = _boxes(
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.02, 0.02), (0.1, 0.04, 0.04)),
        ((0.1, 0.0, 0.0), (0.16, 0.06, 0.06)),
    )
    first = _analyze(mesh)
    second = _analyze(mesh)

    assert len(first.hot_spots) == 2
    assert first.hot_spots == second.hot_spots
    np.testing.assert_array_equal(first.zones, second.zones)
    assert first.hot_spots[0].position_m[0] < first.hot_spots[1].position_m[0]
    assert first.hot_spots[1].prominence_m is not None


def test_anisotropic_spacing() -> None:
    plate = T0_SOLIDS["plate"]
    grid = generate_voxel_grid(plate.mesh, (0.005, 0.005, H)).grid
    analysis = find_hot_spots(distance_field_m(grid))

    assert len(analysis.hot_spots) == 1
    assert analysis.min_prominence_m == pytest.approx(math.sqrt(0.005**2 + 0.005**2 + H**2))
    _assert_partition(analysis)


def test_unresolved_hot_spot_warns() -> None:
    plate = T0_SOLIDS["plate"]
    coarse = _analyze(plate.mesh, 0.008)
    fine = _analyze(plate.mesh, H)

    # The plate is also the thinnest wall, which warns once more on the analysis (#983).
    warning, wall_warning = coarse.warnings
    assert warning.code == WarningCode.OUT_OF_RANGE
    assert warning.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY
    assert warning.value is not None
    assert warning.value < 4.0
    assert coarse.hot_spots[0].warnings == (warning,)
    assert wall_warning.quantity == VOXELS_ACROSS_WALL_QUANTITY
    assert coarse.has_warnings
    assert not fine.has_warnings


def test_exactly_resolved_hot_spot_does_not_warn() -> None:
    # 20 mm plate, 5 mm voxels: the inscribed diameter is exactly 4 voxels.
    analysis = _analyze(T0_SOLIDS["plate"].mesh, 0.005)
    assert not analysis.has_warnings


WALL_VOXEL_H = 0.005
"""Voxel edge of the wall tests, in meters: the faces of the plates lie on voxel faces."""


@pytest.mark.parametrize("voxels", [3, 4, 5])
def test_voxels_across_a_wall_count_like_the_thinnest_wall_estimate(voxels: int) -> None:
    # Review #241 finding 6: the field is the distance to the nearest outside voxel center,
    # so a wall of 3 voxels has 2 d_peak = 4 h and gave no warning, while the thinnest-wall
    # check of the grid warned for the same wall.
    plate = t0.plate(voxels * WALL_VOXEL_H, 0.1, 0.1)
    generated = generate_voxel_grid(plate.mesh, WALL_VOXEL_H)
    analysis = find_hot_spots(distance_field_m(generated.grid))

    (spot,) = analysis.hot_spots
    # The stored radius is the field value, not corrected: ceil(n / 2) voxels.
    assert spot.inscribed_radius_m == pytest.approx(math.ceil(voxels / 2) * WALL_VOXEL_H)
    grid_warns = VOXELS_ACROSS_WALL_QUANTITY in {w.quantity for w in generated.warnings}
    if voxels < 4:
        (warning,) = spot.warnings
        assert warning.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY
        assert warning.value == pytest.approx(voxels)
    else:
        assert not spot.warnings
    assert grid_warns == bool(spot.warnings)


def _block_with_fin(fin_voxels: int) -> SurfaceMesh:
    # A 60 mm block with a fin of `fin_voxels` voxels of WALL_VOXEL_H attached: the fin's
    # mid-plane drains into the block, so the only hot spot is in the block.
    fin_m = fin_voxels * WALL_VOXEL_H
    return _boxes(
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.0, 0.02), (0.2, 0.06, 0.02 + fin_m)),
    )


@pytest.mark.parametrize("voxels", [2, 3, 4, 5])
def test_a_wall_too_thin_for_the_grid_warns_without_a_hot_spot_in_it(voxels: int) -> None:
    # Issue #983: a wall of 3 voxels that holds no hot spot gave no rule-11 warning, while
    # the thinnest-wall check of the grid warned for the same wall.
    generated = generate_voxel_grid(_block_with_fin(voxels), WALL_VOXEL_H)
    analysis = find_hot_spots(distance_field_m(generated.grid))

    (spot,) = analysis.hot_spots
    assert not spot.warnings
    wall = [w for w in analysis.warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY]
    grid_warns = VOXELS_ACROSS_WALL_QUANTITY in {w.quantity for w in generated.warnings}
    assert grid_warns == bool(wall)
    if voxels < MIN_VOXELS_ACROSS_WALL:
        (warning,) = wall
        assert analysis.warnings == (warning,)
        assert warning.code == WarningCode.OUT_OF_RANGE
        assert warning.value == pytest.approx(voxels)
        assert warning.valid_range is not None
        assert warning.valid_range.min == MIN_VOXELS_ACROSS_WALL
        assert "hot spots" in warning.message
        record = json.loads(json.dumps(analysis.to_provenance(), allow_nan=False))
        assert record["warnings"] == [warning_provenance(warning)]
        assert record["hot_spots"][0]["warnings"] == []
    else:
        assert not analysis.has_warnings


def test_a_wall_too_thin_for_the_grid_warns_beside_its_hot_spot() -> None:
    # A plate of 3 voxels holds its hot spot: both the hot spot and the wall warn.
    plate = t0.plate(3 * WALL_VOXEL_H, 0.1, 0.1)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(plate.mesh, WALL_VOXEL_H).grid))
    (spot,) = analysis.hot_spots
    (spot_warning,) = spot.warnings
    assert spot_warning.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY
    (wall_warning,) = (w for w in analysis.warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY)
    assert analysis.warnings == (spot_warning, wall_warning)
    assert wall_warning.value == pytest.approx(spot_warning.value)


def _block_with_short_rib(rib_voxels: int) -> DistanceField:
    # A cube of 40 voxels of H with a rib of 3 voxels across, 40 wide and `rib_voxels` long
    # on one face.
    mask = np.zeros((44 + rib_voxels, 44, 44), dtype=bool)
    mask[2:42, 2:42, 2:42] = True
    mask[42 : 42 + rib_voxels, 2:42, 20:23] = True
    return distance_field_m(VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H)))


def test_a_long_rib_too_thin_for_the_grid_warns() -> None:
    # From 7 voxels length on, the thinnest-wall estimate sees the 3-voxel rib.
    analysis = find_hot_spots(_block_with_short_rib(7))
    (warning,) = analysis.warnings
    assert warning.quantity == VOXELS_ACROSS_WALL_QUANTITY
    assert warning.value == pytest.approx(3.0)


@pytest.mark.xfail(
    strict=True,
    raises=ValueError,
    reason=(
        "follow-up of issue #983: the thinnest-wall estimate takes ridges only, so a 3-voxel "
        "rib up to 5 or 6 voxels long on a thicker section is not counted as a wall (module "
        "docstring, 'Warnings'); how to measure it needs a decision"
    ),
)
@pytest.mark.parametrize("rib_voxels", [3, 5])
def test_a_short_rib_too_thin_for_the_grid_warns(rib_voxels: int) -> None:
    analysis = find_hot_spots(_block_with_short_rib(rib_voxels))
    (warning,) = (w for w in analysis.warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY)
    assert warning.value == pytest.approx(3.0)


def test_voxels_across_use_the_largest_edge() -> None:
    # 3 voxels of 5 mm across the plate, along the finest axis of an anisotropic grid
    # whose largest edge is 7.5 mm: 2 voxels of the largest edge.
    plate = t0.plate(3 * WALL_VOXEL_H, 0.15, 0.15)
    spacing = (1.5 * WALL_VOXEL_H, 1.5 * WALL_VOXEL_H, WALL_VOXEL_H)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(plate.mesh, spacing).grid))
    warning, wall_warning = analysis.warnings
    assert warning.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY
    assert warning.value == pytest.approx(2.0)
    assert wall_warning.quantity == VOXELS_ACROSS_WALL_QUANTITY
    assert wall_warning.value == pytest.approx(2.0)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -1e-3])
def test_invalid_field_values_are_rejected(bad: float) -> None:
    # Review #241 finding 10: NaN crashed deep inside, inf gave an infinite radius and a
    # provenance that is not JSON, a negative value a negative radius.
    grid = VoxelGrid(
        mask=np.ones((4, 4, 4), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H)
    )
    values = np.full(grid.shape, H)
    values[1, 1, 1] = bad
    with pytest.raises(ValueError, match="finite and >= 0"):
        find_hot_spots(DistanceField(grid=grid, values_m=values))
    # A value outside the solid is not read.
    mask = np.ones(grid.shape, dtype=bool)
    mask[1, 1, 1] = False
    outside = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))
    assert find_hot_spots(DistanceField(grid=outside, values_m=values)).hot_spots


def test_a_field_larger_than_its_grid_is_rejected() -> None:
    # No voxel center inside the grid is farther than the grid diagonal from the nearest
    # outside voxel center. A larger value is not a distance field of this grid; the
    # thinnest-wall estimate ran out of memory on such a field (1e12 m on a 1 mm grid).
    grid = VoxelGrid(
        mask=np.ones((4, 4, 4), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H)
    )
    diagonal_m = math.sqrt(3.0) * 4 * H
    values = np.full(grid.shape, H)
    assert find_hot_spots(DistanceField(grid=grid, values_m=values)).hot_spots
    values[1, 1, 1] = 1.01 * diagonal_m
    with pytest.raises(ValueError, match="grid diagonal"):
        find_hot_spots(DistanceField(grid=grid, values_m=values))


SPHERE_COARSE_H = 0.1 / 6
"""Voxel edge of the coarse sphere: 6 voxels across the 100 mm sphere, the review case of
``modulus.py`` (voxel volume +20.5 %)."""


COUNTED_QUANTITY = MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.UNDETERMINED_CELLS]


def _counted(analysis: HotSpotAnalysis) -> VolumeAttribution:
    """The volume of the zones counted in voxels."""
    return count_volume(analysis.field.grid, analysis.zones, VolumeFallback.UNDETERMINED_CELLS)


def test_zone_moduli_warn_about_the_voxel_volume() -> None:
    # Review #241 finding 4: the zone modulus of the sphere at 6 voxels across was 20.5 %
    # too large without a warning, while casting_modulus warned for the same grid. That is a
    # volume counted in voxels; the volume fractions are exact and need no warning.
    sphere = T0_SOLIDS["sphere"]
    grid = generate_voxel_grid(sphere.mesh, SPHERE_COARSE_H).grid
    analysis = find_hot_spots(distance_field_m(grid))
    (exact,) = zone_moduli(
        analysis, sphere.mesh.triangles_m, reference_volume_m3=sphere.mesh.volume_m3
    )
    assert exact.volume_m3 == pytest.approx(sphere.mesh.volume_m3, rel=1e-9)
    assert not exact.warnings

    volumes = _counted(analysis)
    casting = casting_modulus(
        grid,
        sphere.mesh.triangles_m,
        reference_volume_m3=sphere.mesh.volume_m3,
        volumes=volumes,
    )
    expected = casting.volume_deviation
    assert expected is not None
    assert expected > MODULUS_VOLUME_DEVIATION_RTOL

    (zone,) = zone_moduli(
        analysis,
        sphere.mesh.triangles_m,
        reference_volume_m3=sphere.mesh.volume_m3,
        volumes=volumes,
    )
    assert zone.modulus_m == pytest.approx(casting.modulus_m)
    counted, warning = zone.warnings
    assert counted.quantity == COUNTED_QUANTITY
    assert warning.quantity == MODULUS_VOLUME_DEVIATION_QUANTITY
    assert warning.value == pytest.approx(expected, rel=1e-12)
    assert warning.valid_range is not None
    assert (warning.valid_range.min, warning.valid_range.max) == (
        -MODULUS_VOLUME_DEVIATION_RTOL,
        MODULUS_VOLUME_DEVIATION_RTOL,
    )
    assert "zone moduli are unreliable" in warning.message
    # The reference is the whole casting, not the zone.
    assert zone.reference_volume_m3 is None
    record = json.loads(json.dumps(zone.to_provenance(), allow_nan=False))
    assert [w["quantity"] for w in record["warnings"]] == [
        COUNTED_QUANTITY,
        MODULUS_VOLUME_DEVIATION_QUANTITY,
    ]
    # Without a reference volume nothing is checked.
    (unchecked,) = zone_moduli(analysis, sphere.mesh.triangles_m, volumes=volumes)
    assert unchecked.warnings == (counted,)
    for bad in (0.0, -1.0, math.nan, math.inf):
        with pytest.raises(ValueError, match="reference volume"):
            zone_moduli(analysis, sphere.mesh.triangles_m, reference_volume_m3=bad)


def test_every_zone_gets_the_voxel_volume_warning() -> None:
    # The dumbbell at 12 mm voxels, counted: the voxel volume of the zones together is 9.2 %
    # too small; on a fine grid no zone warns.
    coarse = _analyze(DUMBBELL, 0.012)
    moduli = zone_moduli(
        coarse,
        DUMBBELL.triangles_m,
        reference_volume_m3=DUMBBELL.volume_m3,
        volumes=_counted(coarse),
    )
    assert len(moduli) == 2
    total = sum(m.volume_m3 for m in moduli)
    deviation = total / DUMBBELL.volume_m3 - 1.0
    assert abs(deviation) > MODULUS_VOLUME_DEVIATION_RTOL
    warnings = {w for m in moduli for w in m.warnings}
    (warning,) = (w for w in warnings if w.quantity == MODULUS_VOLUME_DEVIATION_QUANTITY)
    assert warning.value == pytest.approx(deviation)
    # The other one says that the volume is counted; it is the same for both zones.
    assert {w.quantity for w in warnings - {warning}} == {COUNTED_QUANTITY}
    assert len(warnings) == 2

    fine = _analyze(DUMBBELL)
    for volumes, quantities in ((None, []), (_counted(fine), [COUNTED_QUANTITY])):
        moduli = zone_moduli(
            fine, DUMBBELL.triangles_m, reference_volume_m3=DUMBBELL.volume_m3, volumes=volumes
        )
        assert all([w.quantity for w in m.warnings] == quantities for m in moduli)


def _block_field(spacing_m: float) -> DistanceField:
    """The float64 distance field of an 8 x 8 x 8 block of cells, padded by one empty layer.

    At 1e102 m the cell volume of 1e306 m^3 is finite, but the 512 cells of the block
    overflow float64. The edt package computes in float32, which cannot hold distances of
    that size, so the field is the exact float64 transform of SciPy.
    """
    mask = np.zeros((10, 10, 10), dtype=bool)
    mask[1:9, 1:9, 1:9] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(spacing_m,) * 3)
    values = np.asarray(ndimage.distance_transform_edt(mask, sampling=grid.spacing_m))
    return DistanceField(grid=grid, values_m=values)


@pytest.mark.filterwarnings("error")
def test_a_zone_volume_that_overflows_raises() -> None:
    """A zone volume that overflows to inf raises, though the cell volume is finite (#1600).

    Without the check, ``zone_volume_m3`` was inf, with no warning. The message is the one
    of :attr:`VoxelGrid.volume_m3` for the same voxels, with the name of the checked value.
    """
    field = _block_field(1e102)
    with pytest.raises(ValueError, match=r"^zone_volume_m3 must be finite") as raised:
        find_hot_spots(field)
    with pytest.raises(ValueError, match=r"^volume_m3 must be finite") as from_grid:
        _ = field.grid.volume_m3
    assert str(raised.value) == "zone_" + str(from_grid.value)


@pytest.mark.filterwarnings("error")
def test_zone_moduli_of_a_volume_that_overflows_raise() -> None:
    """The zone moduli raise for a voxel volume that overflows to inf (#1600).

    The zones of a 1 m block are put on the field of the same block of 1e102 m cells.
    Without the check, the voxel volume of all zones together was inf and gave only a
    volume deviation warning, and every zone volume and modulus was inf. The surface is a
    1 m cube near the first voxels, so that its area is finite.
    """
    analysis = replace(find_hot_spots(_block_field(1.0)), field=_block_field(1e102))
    triangles_m = t0.cube(1.0).mesh.triangles_m
    with pytest.raises(ValueError, match=r"^voxel_volume_m3 must be finite"):
        zone_moduli(analysis, triangles_m, reference_volume_m3=1.0)
    with pytest.raises(ValueError, match=r"^volume_m3 must be finite"):
        zone_moduli(analysis, triangles_m)


@pytest.mark.filterwarnings("error")
def test_zone_moduli_of_zones_whose_sum_overflows_raise() -> None:
    """The voxel volume of all zones together raises where only the sum overflows (#1600).

    Two separate blocks of 5 x 5 x 5 cells of 1e102 m give two zones of 125 cells, each of a
    finite 1.25e308 m^3; their sum overflows float64. The zones of the same blocks of 1 m
    cells are put on the field, as above. Without a reference volume, the sum is not
    formed, and the moduli of the two zones are finite.
    """

    def blocks_field(spacing_m: float) -> DistanceField:
        mask = np.zeros((13, 7, 7), dtype=bool)
        mask[1:6, 1:6, 1:6] = True
        mask[7:12, 1:6, 1:6] = True
        grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(spacing_m,) * 3)
        values = np.asarray(ndimage.distance_transform_edt(mask, sampling=grid.spacing_m))
        return DistanceField(grid=grid, values_m=values)

    analysis = replace(find_hot_spots(blocks_field(1.0)), field=blocks_field(1e102))
    assert len(analysis.hot_spots) == 2
    triangles_m = t0.cube(1.0).mesh.triangles_m
    with pytest.raises(ValueError, match=r"^voxel_volume_m3 must be finite"):
        zone_moduli(analysis, triangles_m, reference_volume_m3=1.0)
    moduli = zone_moduli(analysis, triangles_m)
    assert [m.volume_m3 for m in moduli] == [125 * analysis.field.grid.voxel_volume_m3] * 2


@pytest.mark.parametrize("spacing_m", [1.0, 1e100])
def test_zone_volumes_of_a_valid_grid_are_unchanged(spacing_m: float) -> None:
    """A valid grid gives the same zone volumes, bit for bit, as before the check."""
    analysis = find_hot_spots(_block_field(spacing_m))
    voxel_volume_m3 = analysis.field.grid.voxel_volume_m3
    assert analysis.hot_spots
    for spot in analysis.hot_spots:
        assert spot.zone_volume_m3 == float(spot.zone_voxel_count) * voxel_volume_m3


def test_provenance_records_the_warnings() -> None:
    # Review #241 finding 9: the provenance dropped the rule-11 warnings.
    analysis = _analyze(T0_SOLIDS["plate"].mesh, 0.008)
    expected = [
        {
            "code": warning.code.value,
            "quantity": warning.quantity,
            "value": warning.value,
            "message": warning.message,
        }
        for warning in analysis.warnings
    ]
    # The warning of the hot spot, then that of the thinnest wall (#983).
    assert [w["quantity"] for w in expected] == [
        HOT_SPOT_VOXELS_ACROSS_QUANTITY,
        VOXELS_ACROSS_WALL_QUANTITY,
    ]
    record = json.loads(json.dumps(analysis.to_provenance(), allow_nan=False))
    assert record["warnings"] == expected
    assert record["hot_spots"][0]["warnings"] == expected[:1]
    clean = _analyze(T0_SOLIDS["plate"].mesh, H).to_provenance()
    assert clean["warnings"] == []
    assert clean["hot_spots"][0]["warnings"] == []


def test_provenance_is_json() -> None:
    analysis = _analyze(DUMBBELL)
    record = json.loads(json.dumps(analysis.to_provenance()))

    assert record["method"] == HOT_SPOT_METHOD
    assert record["version"] == HOT_SPOT_METHOD_VERSION
    assert record["min_prominence_m"] == analysis.min_prominence_m
    assert len(record["hot_spots"]) == 2
    assert record["hot_spots"][0]["prominence_m"] is None
    (neck,) = analysis.connections
    assert record["connections"] == [
        {
            "zones": [1, 2],
            "neck_radius_m": analysis.connections[0].neck_radius_m,
            "voxels": [list(v) for v in (neck.voxel_a, neck.voxel_b) if v is not None],
            "neck_radius_uncertainty_m": None,  # the field of a bare grid
            "neck_radius_uncertainty_above_m": None,
            "connection_shown": None,
        }
    ]
    assert len(record["connections"][0]["voxels"]) == 2


def test_invalid_input() -> None:
    field = distance_field_m(generate_voxel_grid(T0_SOLIDS["cube"].mesh, 0.01).grid)
    with pytest.raises(TypeError, match="DistanceField"):
        find_hot_spots(field.values_m)  # type: ignore[arg-type]
    for bad in (-1e-3, math.nan, math.inf):
        with pytest.raises(ValueError, match="min_prominence_m"):
            find_hot_spots(field, min_prominence_m=bad)
    empty = VoxelGrid(
        mask=np.zeros((3, 3, 3), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H)
    )
    with pytest.raises(ValueError, match="no voxel inside"):
        find_hot_spots(distance_field_m(empty))


# Real numbers beyond the float range (issue #1662).
HUGE_IDS = ["10**400", "-10**400", "Fraction(10**400)"]


@pytest.mark.parametrize("flag", [True, False, np.True_])
def test_a_bool_prominence_threshold_is_rejected(flag: object) -> None:
    # Issue #1662: True was used as a threshold of 1 m.
    field = distance_field_m(generate_voxel_grid(T0_SOLIDS["cube"].mesh, 0.01).grid)
    with pytest.raises(TypeError, match="min_prominence_m must be a real number"):
        find_hot_spots(field, min_prominence_m=flag)  # type: ignore[arg-type]


@pytest.mark.parametrize("huge", [10**400, -(10**400), Fraction(10**400)], ids=HUGE_IDS)
def test_a_prominence_threshold_beyond_the_float_range_is_rejected(huge: object) -> None:
    # Issue #1662: an integer too large for a float raised OverflowError.
    field = distance_field_m(generate_voxel_grid(T0_SOLIDS["cube"].mesh, 0.01).grid)
    with pytest.raises(ValueError, match="min_prominence_m must be finite and >= 0"):
        find_hot_spots(field, min_prominence_m=huge)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "threshold", [0, 1, np.float64(0.004), np.float32(0.004), Fraction(1, 250)], ids=repr
)
def test_a_prominence_threshold_of_another_real_type_acts_as_its_float(threshold: object) -> None:
    # Issue #1662: the threshold is used and recorded as the float it converts to.
    field = distance_field_m(generate_voxel_grid(DUMBBELL, 0.005).grid)
    analysis = find_hot_spots(field, min_prominence_m=threshold)  # type: ignore[arg-type]
    expected = find_hot_spots(field, min_prominence_m=float(threshold))  # type: ignore[arg-type]
    assert type(analysis.min_prominence_m) is float
    assert json.dumps(analysis.to_provenance()) == json.dumps(expected.to_provenance())


def _random_solid(rng: np.random.Generator, kind: str, cells: int = 90) -> DistanceField:
    """A cylinder, sphere or plate with random orientation, size and offset to the grid."""
    h = 0.002
    shift = rng.uniform(-h / 2, h / 2)
    centers = (np.arange(cells) + 0.5) * h - cells * h / 2 + shift
    points = np.stack(np.meshgrid(centers, centers, centers, indexing="ij"), axis=-1)
    axis = rng.normal(size=3)
    axis /= np.linalg.norm(axis)
    radius = rng.uniform(2.0, 20.0) * h
    along = points @ axis
    if kind == "cylinder":
        radial = np.linalg.norm(points - along[..., None] * axis, axis=-1)
        mask = (radial < radius) & (np.abs(along) < 0.35 * cells * h)
    elif kind == "sphere":
        mask = np.linalg.norm(points, axis=-1) < radius
    else:
        mask = (np.abs(along) < radius) & (np.abs(points).max(axis=-1) < 0.4 * cells * h)
    origin = -cells * h / 2 + shift
    grid = VoxelGrid(mask=mask, origin_m=(origin,) * 3, spacing_m=(h, h, h))
    return distance_field_m(grid)


@pytest.mark.slow
def test_spurious_prominence_stays_below_the_default_threshold() -> None:
    # The measurement quoted in the module docstring ("Threshold"): 120 solids.
    rng = np.random.default_rng(1)
    worst = 0.0
    thin_walls = []
    for kind in ("cylinder", "sphere", "plate"):
        for i in range(40):
            field = _random_solid(rng, kind)
            every = find_hot_spots(field, min_prominence_m=0.0)
            h = field.grid.max_spacing_m
            for spot in every.hot_spots:
                if spot.prominence_m is not None:
                    worst = max(worst, spot.prominence_m / h)
            default = find_hot_spots(field)
            assert len(default.hot_spots) == 1
            assert not default.hot_spots[0].warnings
            if default.has_warnings:
                (warning,) = default.warnings
                assert warning.quantity == VOXELS_ACROSS_WALL_QUANTITY
                thin_walls.append((kind, i))
    # Two tilted cylinders of 5.0 and 4.6 voxels diameter: the thinnest-wall estimate gives
    # 3.97 and 3.65 voxels, within its error on curved walls (module docstring, "Warnings").
    assert thin_walls == [("cylinder", 1), ("cylinder", 36)]
    assert worst < UNRESOLVED_PROMINENCE_FRACTION * DEFAULT_MIN_PROMINENCE_DIAGONALS * math.sqrt(3)
    assert worst == pytest.approx(0.78, abs=0.01)


def _blocks_on_arms(directions: Sequence[tuple[int, int, int]]) -> SurfaceMesh:
    """A 40 mm cube at the end of a 70 mm long, 20 mm square bar in every direction."""
    boxes = []
    for direction in directions:
        d = np.array(direction, dtype=float)
        for center, size in (
            (d * 0.035, np.abs(d) * 0.07 + (1 - np.abs(d)) * 0.02),
            (d * 0.07, np.full(3, 0.04)),
        ):
            low, high = np.round(center - size / 2, 6), np.round(center + size / 2, 6)
            boxes.append(
                (
                    (float(low[0]), float(low[1]), float(low[2])),
                    (float(high[0]), float(high[1]), float(high[2])),
                )
            )
    return _boxes(*boxes)


def _turned(mesh: SurfaceMesh, rng: np.random.Generator) -> SurfaceMesh:
    turn = Rotation.random(random_state=rng).as_matrix()
    return SurfaceMesh.from_arrays(
        np.asarray(mesh.vertices_m) @ turn.T, np.asarray(mesh.faces), merge_vertices=False
    )


@pytest.mark.parametrize("arms", [2, 3, 4])
def test_equal_arms_get_equal_zones(arms: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Equal blocks on a straight bar, a T and a cross, freely turned: every zone is connected,
    holds its own hot spot and has nearly the same volume (issue #2209)."""
    directions = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0)][:arms]
    mesh = _blocks_on_arms(directions)
    rng = np.random.default_rng(2209)
    spread_of_steepest_ascent = 0.0
    for _ in range(5):
        field = distance_field_m(generate_voxel_grid(_turned(mesh, rng), 4e-3))
        assert field.reference is DistanceReference.SURFACE
        analysis = find_hot_spots(field)
        assert len(analysis.hot_spots) == arms
        assert np.array_equal(analysis.zones > 0, field.grid.mask)
        for spot in analysis.hot_spots:
            assert analysis.zones[spot.peak_index] == spot.zone
            assert ndimage.label(analysis.zones == spot.zone, np.ones((3, 3, 3)))[1] == 1
        volumes = [spot.zone_volume_m3 for spot in analysis.hot_spots]
        # One layer of voxels across a 20 mm bar is 1.6 cm3, about 2 % of a zone, and each
        # border can be off by about one layer on either side.
        assert max(volumes) / min(volumes) < 1.12
        with monkeypatch.context() as patch:
            patch.setattr(hot_spots_module, "_split_at_narrowest_stretch", lambda zone, *_: zone)
            old = [spot.zone_volume_m3 for spot in find_hot_spots(field).hot_spots]
        spread_of_steepest_ascent = max(spread_of_steepest_ascent, max(old) / min(old))
    # The same fields without the second borders: this is what they are for.
    assert spread_of_steepest_ascent > 1.2


def test_an_unresolved_maximum_is_named_for_the_zone_that_holds_it() -> None:
    """A swelling of the bar without a hot spot of its own can change its zone with the border."""
    mesh = _boxes(
        ((-0.02, -0.02, -0.02), (0.02, 0.02, 0.02)),
        ((0.22, -0.02, -0.02), (0.26, 0.02, 0.02)),
        ((0.01, -0.01, -0.01), (0.23, 0.01, 0.01)),
        ((0.065, -0.013, -0.013), (0.095, 0.013, 0.013)),
    )
    rng = np.random.default_rng(4)
    named = 0
    for _ in range(12):
        analysis = find_hot_spots(distance_field_m(generate_voxel_grid(_turned(mesh, rng), 3e-3)))
        for spot in analysis.hot_spots:
            quantities = [warning.quantity for warning in spot.warnings]
            has_one = HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY in quantities
            assert (spot.unresolved_saddle_m is not None) == has_one
            for warning in spot.warnings:
                if warning.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY:
                    text = warning.message.split("at voxel (")[1].split(")")[0]
                    i, j, k = (int(part) for part in text.split(","))
                    assert analysis.zones[i, j, k] == spot.zone
                    named += 1
    assert named >= 12


def _border_mm(ends_mm: tuple[float, float], first_mm: float, second_mm: float) -> list[float]:
    """Where the border of the zones cuts the axis of a 200 mm round bar between two cylinders as
    long as wide, from the first one, for freely turned poses. ``ends_mm``: diameters of the bar."""
    profile = [(0.0, -first_mm), (first_mm / 2, -first_mm), (first_mm / 2, 0.0)]
    profile += [(ends_mm[0] / 2, 0.0), (ends_mm[1] / 2, 200.0), (second_mm / 2, 200.0)]
    profile += [(second_mm / 2, 200.0 + second_mm), (0.0, 200.0 + second_mm)]
    solid = trimesh.creation.revolve(np.array(profile), sections=48)
    solid.merge_vertices()
    if solid.volume < 0:
        solid.invert()
    rng = np.random.default_rng(7)
    borders = []
    for _ in range(4):
        turn = Rotation.random(random_state=rng).as_matrix()
        mesh = SurfaceMesh.from_arrays(
            np.asarray(solid.vertices) @ turn.T / 1e3, np.asarray(solid.faces), merge_vertices=False
        )
        field = distance_field_m(generate_voxel_grid(mesh, 2.5e-3))
        analysis = find_hot_spots(field)
        assert len(analysis.hot_spots) == 2
        grid = field.grid
        index = np.argwhere(analysis.zones > 0)
        points = (np.asarray(grid.origin_m) + (index + 0.5) * grid.spacing_m) @ turn * 1e3
        near_axis = np.hypot(points[:, 0], points[:, 1]) < 4.0
        zone, x = analysis.zones[tuple(index[near_axis].T)], points[near_axis, 2]
        left = zone == zone[np.argmin(x)]
        borders.append(float(x[left].max() + x[~left].min()) / 2)
    return borders


def test_the_border_lies_in_the_middle_of_a_bar_between_unequal_blocks() -> None:
    assert _border_mm((20.0, 20.0), 60.0, 40.0) == pytest.approx([100.0] * 4, abs=4.0)


def test_the_border_of_a_tapered_bar_lies_at_its_thin_end() -> None:
    # The radius grows by 4 mm in 200 mm. Passes within 0.05 voxel diagonals (0.22 mm) count as
    # equal: the first 11 mm of the bar. The border is a layer of voxels, 4.3 mm across at most.
    borders = _border_mm((20.0, 28.0), 40.0, 40.0)
    assert all(-5.0 < border < 16.0 for border in borders), borders


def test_the_nearest_zone_counts_lengths_not_voxels() -> None:
    """One step of 3 mm along x against two steps of 1 mm along y."""
    mask = np.zeros((4, 5, 3), dtype=bool)
    mask[1:3, 1, 1] = True
    mask[1, 1:4, 1] = True
    inside = np.flatnonzero(mask)
    lookup = np.full(mask.size, -1)
    lookup[inside] = np.arange(inside.size)
    zone = np.full(inside.size, -1, dtype=np.int32)
    zone[lookup[np.ravel_multi_index((2, 1, 1), mask.shape)]] = 0
    zone[lookup[np.ravel_multi_index((1, 3, 1), mask.shape)]] = 1
    free = np.flatnonzero(zone < 0)
    nearest = hot_spots_module._nearest_zone(
        free, zone, inside, lookup, (15, 3, 1), np.array([3e-3, 1e-3, 1e-3])
    )
    assert nearest.tolist() == [1, 1]


def _tray(*, walls: bool) -> SurfaceMesh:
    """A floor of 160 x 160 x 6 mm with four equal bosses, with or without walls around it."""
    x_mm, z_mm = (-80, -74, -60, -40, 40, 60, 74, 80), (0, 6, 36, 50)

    def solid(i: int, j: int, k: int) -> bool:
        if not (0 <= i < 7 and 0 <= j < 7 and 0 <= k < 3):
            return False
        boss = i in (2, 4) and j in (2, 4) and k < 2
        return k == 0 or boss or (walls and (i in (0, 6) or j in (0, 6)))

    triangles = []
    for cell in itertools.product(range(7), range(7), range(3)):
        if not solid(*cell):
            continue
        edges = [(c[n], c[n + 1]) for c, n in zip((x_mm, x_mm, z_mm), cell, strict=True)]
        for axis, side in itertools.product(range(3), range(2)):
            other = list(cell)
            other[axis] += 2 * side - 1
            if solid(*other):
                continue
            u, v = (axis + 1) % 3, (axis + 2) % 3
            corners = []
            for e, f in ((0, 0), (1, 0), (1, 1), (0, 1)):
                corner = [0.0, 0.0, 0.0]
                corner[axis], corner[u], corner[v] = edges[axis][side], edges[u][e], edges[v][f]
                corners.append(corner)
            a, b, c, d = corners if side else corners[::-1]
            triangles += [(a, b, c), (a, c, d)]
    points = np.array(triangles, dtype=np.float64).reshape(-1, 3) / 1e3
    faces = np.arange(len(points)).reshape(-1, 3)
    return SurfaceMesh.from_arrays(points, faces, merge_vertices=True)


def _undecided(analysis: HotSpotAnalysis) -> list[RuleWarning]:
    return [w for w in analysis.warnings if w.quantity == HOT_SPOT_UNDECIDED_VOLUME_QUANTITY]


def test_the_walls_that_join_equal_bosses_warn_in_every_zone() -> None:
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(_tray(walls=True), 1.5e-3)))
    assert len(analysis.hot_spots) == 4
    volumes = sorted(spot.zone_volume_m3 for spot in analysis.hot_spots)
    # The bosses are equal; with the first borders the largest zone was over 3 times the smallest.
    assert volumes[-1] / volumes[0] < 1.1
    warnings = _undecided(analysis)
    assert len(warnings) == 4
    for spot, warning in zip(analysis.hot_spots, warnings, strict=True):
        assert spot.warnings[-1] == warning
        assert warning.value is not None
        assert 0.5 < warning.value < 0.8
        others = [str(other.zone) for other in analysis.hot_spots if other.zone != spot.zone]
        assert f"of the volume of zone {spot.zone} (" in warning.message
        assert f"belong to zones {', '.join(others)}:" in warning.message


def test_zones_that_share_a_floor_evenly_do_not_warn() -> None:
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(_tray(walls=False), 2e-3)))
    volumes = [spot.zone_volume_m3 for spot in analysis.hot_spots]
    assert len(volumes) == 4
    assert max(volumes) == pytest.approx(min(volumes), rel=1e-6)
    assert not _undecided(analysis)


def _undecided_basins(
    passes: list[tuple[int, int, float]], hot: dict[int, int], basin_zone: list[int]
) -> dict[int, set[int]]:
    a, b, width = zip(*passes, strict=True)
    edges = (np.array(a, dtype=np.int64), np.array(b, dtype=np.int64), np.array(width))
    zones = np.array(basin_zone, dtype=np.int64)
    found = hot_spots_module._undecided_zones(edges, hot, zones, 1.0)
    return {basin: set(hot_spots_module._zone_numbers(bits)) for basin, bits in found.items()}


def test_undecided_basins_follow_the_widest_ways() -> None:
    # Hot 0 and 1, plain 2 to 4 in a row between them: 0 -9- 2 -5- 3 -6- 4 -8- 1.
    passes = [(0, 2, 9.0), (2, 3, 5.0), (3, 4, 6.0), (4, 1, 8.0)]
    hot = {0: 0, 1: 1}
    # Basin 3 reaches zone 0 over 5 and zone 1 over 6: within the tolerance of 1. Basin 2 reaches
    # them over 9 and 5, basin 4 over 5 and 8.
    assert _undecided_basins(passes, hot, [0, 1, 0, 1, 1]) == {3: {0}}
    # A way does not lead through another hot spot: basin 3 behind hot spot 1 reaches only that.
    assert _undecided_basins([(0, 1, 9.0), (1, 2, 9.0)], hot, [0, 1, 1]) == {}
    # Just outside the tolerance.
    assert _undecided_basins([(0, 2, 5.0), (1, 2, 6.001)], hot, [0, 1, 1]) == {}
    assert _undecided_basins([(0, 2, 5.0), (1, 2, 6.0)], hot, [0, 1, 1]) == {2: {0}}
    # A narrow pass on the way counts, however wide the one after it: basin 3 reaches zone 1 over 5
    # only, although its own neighbor 2 is joined to hot spot 1 over 9.
    assert _undecided_basins([(0, 3, 8.0), (3, 2, 5.0), (2, 1, 9.0)], hot, [0, 1, 1, 0]) == {}
    assert _undecided_basins([(0, 2, 5.0), (2, 3, 9.0), (3, 1, 4.5)], hot, [0, 1, 0, 0]) == {
        2: {1},
        3: {1},
    }
    # A taper: every step is within the tolerance, but only its thin end is undecided.
    widths = [(0, 2, 10.0), (2, 3, 9.2), (3, 4, 8.4), (4, 5, 7.6), (5, 6, 6.8), (6, 7, 6.0)]
    taper = [0, 1, 0, 0, 0, 0, 0, 0]
    assert _undecided_basins([*widths, (7, 1, 5.2)], hot, taper) == {7: {1}}
    # Basin 3 hangs by a narrow root on basin 2, which clearly belongs to zone 0.
    assert _undecided_basins([(0, 2, 9.0), (1, 2, 5.0), (2, 3, 3.0)], hot, [0, 1, 0, 0]) == {}


def _undecided_by_definition(
    passes: list[tuple[int, int, float]], hot: dict[int, int], basin_zone: list[int]
) -> dict[int, set[int]]:
    """:func:`_undecided_basins` from the two conditions as written, one zone at a time."""
    both = [*passes, *((b, a, width) for a, b, width in passes)]
    plain = [b for b in range(len(basin_zone)) if b not in hot]

    def widest(starts: set[int]) -> dict[int, float]:
        way = {b: math.inf if b in starts else -math.inf for b in range(len(basin_zone))}
        for _ in basin_zone:
            for a, b, width in both:
                if b not in hot and (a not in hot or a in starts):
                    way[b] = max(way[b], min(way[a], width))
        return way

    any_hot = widest(set(hot))
    found: dict[int, set[int]] = {}
    for start, zone in hot.items():
        own = widest({start})
        reaches = {start}
        for _ in basin_zone:
            reaches |= {
                a for a, b, width in both if b in reaches and a in plain and width >= any_hot[a] - 1
            }
        for b in plain:
            if b in reaches and zone != basin_zone[b] and own[b] >= any_hot[b] - 1:
                found.setdefault(b, set()).add(zone)
    return found


def test_undecided_basins_match_the_definition_on_random_passes() -> None:
    rng = np.random.default_rng(2518)
    seen = 0
    for _ in range(300):
        n, zones = int(rng.integers(4, 11)), int(rng.integers(2, 5))
        pairs = {(int(rng.integers(i)), i) for i in range(1, n)}
        pairs |= {tuple(sorted(rng.choice(n, 2, replace=False).tolist())) for _ in range(5)}
        # Whole numbers give ties and passes exactly at the tolerance.
        passes = [(a, b, float(rng.integers(1, 7))) for a, b in sorted(pairs)]
        hot = {int(b): z for z, b in enumerate(rng.choice(n, min(zones, n - 1), replace=False))}
        basin_zone = rng.integers(0, len(hot), n).tolist()
        found = _undecided_basins(passes, hot, basin_zone)
        assert found == _undecided_by_definition(passes, hot, basin_zone)
        seen += len(found)
    assert seen > 200


def test_many_tied_basins_and_zones_keep_every_zone() -> None:
    """40,000 basins in a square lattice with equal passes and 400 zones: one search per zone took
    more than a minute and 2.6 GB."""
    side, zones = 200, 400
    basin = np.arange(side * side).reshape(side, side)
    a = np.concatenate([basin[:-1].ravel(), basin[:, :-1].ravel()])
    b = np.concatenate([basin[1:].ravel(), basin[:, 1:].ravel()])
    # Every tenth basin of every tenth row: no basin is cut off by hot spots around it.
    hot = {int(b): z for z, b in enumerate(basin[::10, ::10].ravel())}
    found = hot_spots_module._undecided_zones(
        (a, b, np.full(a.size, 5.0)), hot, np.zeros(basin.size, dtype=np.int64), 1.0
    )
    assert len(found) == basin.size - zones
    assert set(found.values()) == {(1 << zones) - 2}  # every zone but zone 0, its own


def test_many_undecided_zones_are_counted() -> None:
    hot = {b: b for b in range(12)}
    found = _undecided_basins([(b, 12, 5.0) for b in range(12)], hot, [*range(12), 0])
    assert found == {12: set(range(1, 12))}
    warning = hot_spots_module._undecided_warning(1, 0.5, sorted(found[12]))
    assert "belong to zones 2, 3, 4, 5, 6, 7, 8, 9 and 3 more:" in warning.message


def _lump_between_blocks(second_bar_mm: int, block_mm: int = 60) -> HotSpotAnalysis:
    """Block, bar 20, lump 24, a second bar and block 60 (mm), in a row."""
    parts = [(60 - block_mm, 60, block_mm), (60, 100, 20), (100, 124, 24)]
    parts += [(124, 164, second_bar_mm), (164, 224, 60)]
    boxes = [((x0 / 1e3, -w / 2e3, -w / 2e3), (x1 / 1e3, w / 2e3, w / 2e3)) for x0, x1, w in parts]
    mesh = t0.boxes_union_mesh(boxes)
    surface = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    return find_hot_spots(distance_field_m(generate_voxel_grid(surface, 2e-3)))


def test_the_tolerance_is_half_a_voxel_diagonal(monkeypatch: pytest.MonkeyPatch) -> None:
    # Radii of 10 and 9 mm differ by less than half a diagonal (1.73 mm), 10 and 8 mm by more.
    monkeypatch.setattr(hot_spots_module, "UNDECIDED_VOLUME_FRACTION", 0.0)
    warnings = _undecided(_lump_between_blocks(18))
    # The lump joins the zone behind the thicker bar whole, so only that zone holds undecided metal.
    (warning,) = warnings
    assert warning.value is not None
    assert 0.0 < warning.value < 0.13
    assert not _undecided(_lump_between_blocks(16))


def test_a_small_undecided_share_does_not_warn() -> None:
    # The lump is 11 % of the zone of a block of 60 mm and 7 % of that of one of 72 mm.
    assert hot_spots_module.UNDECIDED_VOLUME_FRACTION == 0.1
    assert len(_undecided(_lump_between_blocks(18))) == 1
    assert not _undecided(_lump_between_blocks(18, block_mm=72))


def _cube(x_mm: float, y_mm: float, size_mm: float = 50.0) -> t0.Box:
    return _bar(x_mm, y_mm, size_mm, size_mm, size_mm)


def _bar(x_mm: float, y_mm: float, along_x: float, along_y: float, thick: float) -> t0.Box:
    """A box centered at ``(x, y, 0)``."""
    return (
        ((x_mm - along_x / 2) / 1e3, (y_mm - along_y / 2) / 1e3, -thick / 2e3),
        ((x_mm + along_x / 2) / 1e3, (y_mm + along_y / 2) / 1e3, thick / 2e3),
    )


def _zones_in(
    boxes: Sequence[t0.Box],
    angles_deg: tuple[float, float, float],
    low: Sequence[float],
    high: Sequence[float],
) -> tuple[HotSpotAnalysis, dict[int, float]]:
    """The analysis, and the share of each zone in the part between the corners ``low`` and
    ``high`` (x and y in mm) at 2 mm."""
    solid = t0.boxes_union_mesh(boxes)
    turn = Rotation.from_euler("xyz", angles_deg, degrees=True)
    mesh = SurfaceMesh.from_arrays(turn.apply(solid.vertices), solid.faces, merge_vertices=False)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, 2e-3)))
    grid = analysis.field.grid
    index = np.argwhere(grid.mask)
    points = turn.inv().apply(np.asarray(grid.origin_m) + (index + 0.5) * grid.spacing_m) * 1e3
    part = np.all((points[:, :2] > low) & (points[:, :2] < high), axis=1)
    zone, count = np.unique(analysis.zones[grid.mask][part], return_counts=True)
    return analysis, dict(zip(zone.tolist(), (count / part.sum()).tolist(), strict=True))


@pytest.mark.parametrize("angles_deg", [(0.0, 0.0, 1.0), (0.0, 0.0, 3.0), (25.0, -40.0, 33.0)])
def test_a_neck_elsewhere_does_not_move_the_border_of_an_even_bar(
    angles_deg: tuple[float, float, float],
) -> None:
    # A bar of 24 mm between two equal cubes, and a neck of 21 mm behind the second one. A trial
    # that took the neck into account gave 6 % of the bar to the first cube in the first pose.
    boxes = [_cube(0, 0), _cube(110, 0), _bar(55, 0, 62, 24, 24), _bar(110, 41, 21, 34, 21)]
    _, shares = _zones_in([*boxes, _cube(110, 82)], angles_deg, (25, -12), (85, 12))
    assert sorted(shares.values()) == pytest.approx([0.5, 0.5], abs=0.05)


@pytest.mark.parametrize("angles_deg", [(0.0, 0.0, 1.0), (0.0, 2.0, 1.0)])
def test_a_neck_elsewhere_does_not_move_the_borders_of_a_junction(
    angles_deg: tuple[float, float, float],
) -> None:
    boxes = [_cube(-85, 0), _cube(85, 0), _cube(0, 85), _bar(0, 0, 122, 24, 24)]
    boxes += [_bar(0, 30, 24, 62, 24), _bar(-125, 0, 32, 21, 21), _cube(-165, 0)]
    _, shares = _zones_in(boxes, angles_deg, (-60, -12), (60, 60))
    assert sorted(shares.values()) == pytest.approx([1 / 3] * 3, abs=0.05)


@pytest.mark.parametrize("angles_deg", [(0.0, 0.0, 2.0), (25.0, -40.0, 33.0)])
def test_metal_that_touches_two_zones_does_not_cross_a_neck(
    angles_deg: tuple[float, float, float],
) -> None:
    # A branch of 25 mm from the middle of a bar of 30 mm between two cubes. A neck of 21 mm leads
    # from it to a third cube. A bar of 23.5 mm to a fourth cube has a pass close to the neck's.
    boxes = [_cube(-60, 0), _cube(60, 0), _bar(0, 0, 72, 30, 30), _bar(0, 60, 25, 100, 25)]
    boxes += [_bar(0, 124, 21, 34, 21), _cube(0, 165), _cube(-160, 0)]
    analysis, shares = _zones_in(
        [*boxes, _bar(-110, 0, 52, 23.5, 23.5)], angles_deg, (-12, 20), (12, 104)
    )
    turn = Rotation.from_euler("xyz", angles_deg, degrees=True)
    behind = max(analysis.hot_spots, key=lambda s: turn.inv().apply(s.position_m)[1])
    assert len(analysis.hot_spots) == 4
    assert behind.zone not in shares
