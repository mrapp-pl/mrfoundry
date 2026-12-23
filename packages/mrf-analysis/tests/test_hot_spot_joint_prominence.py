"""Spurious hot-spot prominence on rotated L, T and X joints (issue #984).

The default prominence threshold and the lower limit of the unresolved-maximum warning
(:data:`~mrfoundry.analysis.hot_spots.UNRESOLVED_PROMINENCE_FRACTION`, one half of the
threshold) were checked on 120 cylinders, spheres and plates
(``test_hot_spots.py::test_spurious_prominence_stays_below_the_default_threshold``). This
module repeats that measurement on plate joints, where the distance field has a ridge
along the junction line and plateaus on the mid-planes of the plates, both tilted against
the grid. The page ``docs/measurements/hot-spot-joint-prominence.md`` reports the output.

The solids are the L, T and X sections of :mod:`mrfoundry.geometry.t0` (same boxes, same
frame), with fictitious sizes in voxels. The voxel mask is built analytically: a voxel is
inside when its center is inside the solid, as in the grid generator and in the
120-solid measurement. A center on a face counts by the generator's half-open
``[min, max)`` rule, here on the axes of the joint; the generator applies it on the grid
axes, which are the same on an unrotated joint (on a rotated joint with a random offset, a
center lies on a face with probability zero).

Every case is one connected body whose exact distance field has a single regional maximum
(the flat ridge of the centers of the largest inscribed spheres along the junction line;
the mid-planes of the plates drain into it), so every maximum with a prominence is
spurious: its true prominence is 0.

The values hold for the current distance field (c0, the distance to the nearest outside
voxel center; hot-spot method version 3). Rerun the sweep when issue #1067 replaces it with
the exact distance to the surface.

Prominences are reported in voxel edges ``h`` and in units of the default threshold
(:data:`~mrfoundry.analysis.hot_spots.DEFAULT_MIN_PROMINENCE_DIAGONALS` voxel diagonals,
``sqrt(3) h`` on these cubic grids), as in the 120-solid measurement.

Run ``uv run pytest packages/mrf-analysis/tests/test_hot_spot_joint_prominence.py -m slow
-s`` to print the table of all cases.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pytest
from scipy import ndimage
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import DistanceField, distance_field_m
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
    UNRESOLVED_PROMINENCE_FRACTION,
    find_hot_spots,
)
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid

VOXEL_EDGE_M = 0.002
"""Voxel edge of the measurement. The results scale with it: every size below
is given in voxels."""

THICKNESSES_VOXELS = (4.0, 5.5, 7.0, 9.5, 12.0, 16.0)
"""Plate thickness ``t`` of the joints, in voxels (fictitious). The legs of the L are
``4 t`` long, the flange of the T is ``6 t`` wide and its web ``3 t`` high, the plates of
the X span ``6 t``; every joint is ``3 t`` deep. The largest case has about 2.6e6 cells."""

FIXED_ANGLES_DEG = (
    (1.0, 2.0, 0.0),
    (5.0, 3.0, 0.0),
    (0.0, 0.0, 45.0),
    (33.0, -12.0, 7.0),
    (10.0, 20.0, 30.0),
    (45.0, 35.26, 0.0),
)
"""Extrinsic x, y, z rotations in degrees: the four of the tilted-solid tests of
``test_hot_spots.py``, a rotation about the junction line only, and one that puts the
junction line near a body diagonal of the grid."""

RANDOM_ROTATIONS = 12
"""Number of uniformly random rotations added to :data:`FIXED_ANGLES_DEG`."""

OFFSETS_PER_ROTATION = 3
"""Number of random offsets of the grid against the solid (uniform in ``[-0.5, 0.5)``
voxels on each axis, one voxel period) per joint, thickness and rotation."""

SEED = 984


@dataclass(frozen=True)
class JointCase:
    """One measured case and its worst spurious maximum."""

    kind: str
    thickness_voxels: float
    angles_deg: tuple[float, float, float]
    offset_voxels: tuple[float, float, float]
    cells: int
    regional_maxima: int
    worst_edges: float
    worst_threshold_fraction: float
    worst_axis_distance_t: float | None
    worst_depth_fraction: float | None
    default_hot_spots: int
    bodies: int
    """Parts of the grid connected through voxel faces: 1, or more when single voxels at a tilted
    corner of the joint lose the faces that join them to the rest."""
    unresolved_warning: bool


def _joint_boxes(
    kind: str, thickness_m: float
) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
    """Boxes of the L, T or X joint of :mod:`mrfoundry.geometry.t0`, in its frame, in
    meters."""
    t_m = thickness_m
    depth_m = 3.0 * t_m
    if kind == "L":
        leg_m = 4.0 * t_m
        return [((0.0, 0.0, 0.0), (leg_m, t_m, depth_m)), ((0.0, 0.0, 0.0), (t_m, leg_m, depth_m))]
    if kind == "T":
        width_m, web_m = 6.0 * t_m, 3.0 * t_m
        return [
            ((-width_m / 2, 0.0, 0.0), (width_m / 2, t_m, depth_m)),
            ((-t_m / 2, t_m, 0.0), (t_m / 2, t_m + web_m, depth_m)),
        ]
    span_m = 6.0 * t_m
    return [
        ((-span_m / 2, -t_m / 2, 0.0), (span_m / 2, t_m / 2, depth_m)),
        ((-t_m / 2, -span_m / 2, 0.0), (t_m / 2, span_m / 2, depth_m)),
    ]


def _junction_line_xy(kind: str, thickness_m: float) -> tuple[float, float]:
    """Section-plane position of the centers of the largest inscribed spheres of the joint
    (the radii of :mod:`mrfoundry.geometry.t0`), in meters: the junction line, along z."""
    if kind == "L":
        r_m = (2.0 - math.sqrt(2.0)) * thickness_m
        return r_m, r_m
    if kind == "T":
        return 0.0, 5.0 * thickness_m / 8.0
    return 0.0, 0.0


def _rotated_joint(
    kind: str, thickness_m: float, rotation: Rotation, offset_m: np.ndarray
) -> tuple[DistanceField, np.ndarray]:
    """Distance field of the joint rotated about the center of its bounding box, which
    lies at the world origin, on a grid centered at ``offset_m``; also that center in the
    frame of the joint."""
    boxes = _joint_boxes(kind, thickness_m)
    lo = np.min([b[0] for b in boxes], axis=0)
    hi = np.max([b[1] for b in boxes], axis=0)
    center = (lo + hi) / 2
    corners = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)])
    corners_m = lo + corners * (hi - lo) - center
    reach = np.abs(rotation.apply(corners_m)).max(axis=0)
    shape = np.ceil(2 * reach / VOXEL_EDGE_M).astype(int) + 4
    origin = -shape * VOXEL_EDGE_M / 2 + offset_m
    axes = [origin[i] + (np.arange(shape[i]) + 0.5) * VOXEL_EDGE_M for i in range(3)]
    points = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    local = rotation.inv().apply(points) + center
    inside = np.zeros(len(local), dtype=bool)
    for box_lo, box_hi in boxes:
        # Half-open [min, max), as the grid generator counts a center on a face.
        inside |= np.all((local >= box_lo) & (local < box_hi), axis=1)
    grid = VoxelGrid(
        mask=inside.reshape(tuple(shape)),
        origin_m=(float(origin[0]), float(origin[1]), float(origin[2])),
        spacing_m=(VOXEL_EDGE_M, VOXEL_EDGE_M, VOXEL_EDGE_M),
    )
    return distance_field_m(grid), center


def _measure(
    kind: str, thickness_voxels: float, angles_deg: tuple[float, float, float], offset: np.ndarray
) -> JointCase:
    thickness_m = thickness_voxels * VOXEL_EDGE_M
    rotation = Rotation.from_euler("xyz", angles_deg, degrees=True)
    field, center = _rotated_joint(kind, thickness_m, rotation, offset * VOXEL_EDGE_M)
    every = find_hot_spots(field, min_prominence_m=0.0)
    default = find_hot_spots(field)
    spurious = [spot for spot in every.hot_spots if spot.prominence_m is not None]
    worst = max(spurious, key=lambda spot: spot.prominence_m or 0.0, default=None)
    axis_distance_t = depth_fraction = None
    worst_m = 0.0
    if worst is not None and worst.prominence_m is not None:
        worst_m = worst.prominence_m
        local = rotation.inv().apply(np.asarray(worst.position_m)) + center
        x, y = _junction_line_xy(kind, thickness_m)
        axis_distance_t = float(math.hypot(local[0] - x, local[1] - y) / thickness_m)
        depth_fraction = float(local[2] / (3.0 * thickness_m))
    unresolved = any(
        warning.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
        for spot in default.hot_spots
        for warning in spot.warnings
    )
    return JointCase(
        kind=kind,
        thickness_voxels=thickness_voxels,
        angles_deg=angles_deg,
        offset_voxels=(float(offset[0]), float(offset[1]), float(offset[2])),
        cells=int(field.grid.mask.size),
        regional_maxima=every.regional_maxima,
        worst_edges=worst_m / VOXEL_EDGE_M,
        worst_threshold_fraction=worst_m / default.min_prominence_m,
        worst_axis_distance_t=axis_distance_t,
        worst_depth_fraction=depth_fraction,
        default_hot_spots=len(default.hot_spots),
        bodies=int(ndimage.label(field.grid.mask)[1]),
        unresolved_warning=unresolved,
    )


def _sweep() -> list[JointCase]:
    rng = np.random.default_rng(SEED)
    random_angles = [
        (float(a), float(b), float(c))
        for a, b, c in np.round(
            Rotation.random(RANDOM_ROTATIONS, rng=rng).as_euler("xyz", degrees=True), 1
        )
    ]
    cases = []
    for kind in ("L", "T", "X"):
        for thickness in THICKNESSES_VOXELS:
            for angles in (*FIXED_ANGLES_DEG, *random_angles):
                for _ in range(OFFSETS_PER_ROTATION):
                    offset = rng.uniform(-0.5, 0.5, size=3)
                    cases.append(_measure(kind, thickness, angles, offset))
    return cases


def _row(case: JointCase) -> str:
    angles = ", ".join(f"{a:g}" for a in case.angles_deg)
    offset = ", ".join(f"{o:+.2f}" for o in case.offset_voxels)
    where = (
        "-"
        if case.worst_axis_distance_t is None or case.worst_depth_fraction is None
        else f"{case.worst_axis_distance_t:.2f} t, z {case.worst_depth_fraction:.2f}"
    )
    return (
        f"{case.kind} | {case.thickness_voxels:g} | ({angles}) | ({offset}) | {case.cells} | "
        f"{case.regional_maxima} | {case.worst_edges:.3f} | "
        f"{case.worst_threshold_fraction:.3f} | {where} | {case.default_hot_spots} | "
        f"{'yes' if case.unresolved_warning else 'no'}"
    )


def test_a_rotated_l_joint_has_spurious_maxima_below_half_the_threshold() -> None:
    # A fast case like those of the sweep (not one of them: 8 voxels is not in
    # THICKNESSES_VOXELS, and the offset is zero): the L joint rotated by (5, 3, 0) degrees.
    case = _measure("L", 8.0, (5.0, 3.0, 0.0), np.zeros(3))
    assert case.regional_maxima > 1
    assert case.worst_axis_distance_t is not None
    assert 0.0 < case.worst_threshold_fraction < UNRESOLVED_PROMINENCE_FRACTION
    assert case.default_hot_spots == 1
    assert not case.unresolved_warning


def test_the_joint_mask_follows_the_half_open_rule_of_the_grid_generator() -> None:
    # An unrotated T joint of 4 voxels with the grid shifted by half a voxel in y: voxel
    # centers lie on the faces y = 0, y = t (where the web meets the flange) and y = t + web.
    # The grid generator counts a center on a face by the half-open [min, max) rule, so
    # every voxel of the solid is inside, and the web stays joined to the flange.
    t_voxels = 4
    field, _ = _rotated_joint(
        "T", t_voxels * VOXEL_EDGE_M, Rotation.identity(), np.array([0.0, VOXEL_EDGE_M / 2, 0.0])
    )
    mask = field.grid.mask
    # Flange 6t x t x 3t plus web t x 3t x 3t, in voxels.
    assert int(mask.sum()) == 27 * t_voxels**3
    assert ndimage.label(mask, structure=np.ones((3, 3, 3), dtype=bool))[1] == 1


@pytest.mark.slow
def test_spurious_prominence_on_rotated_joints() -> None:
    # The measurement of docs/measurements/hot-spot-joint-prominence.md (issue #984).
    cases = _sweep()
    print()
    print(
        "joint | t [voxels] | angles [deg] | offset [voxels] | cells | regional maxima | "
        "worst [h] | worst [threshold] | where (axis distance, depth) | hot spots | "
        "unresolved warning"
    )
    for case in cases:
        print(_row(case))
    for kind in ("L", "T", "X"):
        worst_of_kind = max(
            (c for c in cases if c.kind == kind), key=lambda c: c.worst_threshold_fraction
        )
        print(f"worst {kind}: {_row(worst_of_kind)}")
    worst = max(cases, key=lambda c: c.worst_threshold_fraction)
    print(f"worst: {_row(worst)}")

    assert len(cases) == (
        3
        * len(THICKNESSES_VOXELS)
        * (len(FIXED_ANGLES_DEG) + RANDOM_ROTATIONS)
        * OFFSETS_PER_ROTATION
    )
    # One hot spot per body at the default threshold: no spurious maximum reaches the
    # threshold. On 15 grids a voxel at a corner of the joint is a second body (hot spot method
    # version 4, "Bodies").
    assert all(c.default_hot_spots == c.bodies for c in cases)
    assert [c.bodies for c in cases if c.bodies > 1] == [2] * 15
    assert all(c.worst_threshold_fraction < 1.0 for c in cases)
    # The worst spurious maximum lies on the junction line of an X joint, and it is above
    # half the threshold: the 0.5 lower limit of the unresolved-maximum warning does not
    # hold on these joints. Every case above it warns (a false warning); none below does.
    assert worst.kind == "X"
    assert worst.worst_axis_distance_t is not None
    assert worst.worst_axis_distance_t < 0.1
    assert worst.worst_threshold_fraction == pytest.approx(0.551, abs=0.001)
    assert worst.worst_edges == pytest.approx(0.955, abs=0.001)
    above_half = [c for c in cases if c.worst_threshold_fraction > UNRESOLVED_PROMINENCE_FRACTION]
    assert [(c.kind, c.thickness_voxels) for c in above_half] == [
        ("T", 12.0),
        ("X", 12.0),
        ("X", 12.0),
        ("X", 12.0),
        ("X", 16.0),
        ("X", 16.0),
    ]
    # All of them lie on the junction line.
    assert all(
        c.worst_axis_distance_t is not None and c.worst_axis_distance_t < 0.1 for c in above_half
    )
    assert [c.unresolved_warning for c in cases] == [
        c.worst_threshold_fraction > UNRESOLVED_PROMINENCE_FRACTION for c in cases
    ]


def _default_grid_worst(
    solid: t0.T0Solid, angles_deg: tuple[float, float, float], spacing_m: float
) -> tuple[float, float, bool]:
    """Worst spurious prominence of a T0 solid rotated about the center of its bounding box,
    on the grid of the default grid generator (bounding-box alignment): in edges of the
    largest spacing, in units of the default threshold, and whether the unresolved-maximum
    warning fires."""
    vertices = np.asarray(solid.mesh.vertices_m, dtype=np.float64)
    center = (vertices.min(axis=0) + vertices.max(axis=0)) / 2
    rotation = Rotation.from_euler("xyz", angles_deg, degrees=True)
    mesh = SurfaceMesh.from_arrays(
        rotation.apply(vertices - center) + center,
        np.asarray(solid.mesh.faces),
        merge_vertices=False,
    )
    field = distance_field_m(generate_voxel_grid(mesh, spacing_m).grid)
    every = find_hot_spots(field, min_prominence_m=0.0)
    default = find_hot_spots(field)
    worst_m = max(
        (spot.prominence_m for spot in every.hot_spots if spot.prominence_m is not None),
        default=0.0,
    )
    unresolved = any(
        warning.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
        for spot in default.hot_spots
        for warning in spot.warnings
    )
    return worst_m / field.grid.max_spacing_m, worst_m / default.min_prominence_m, unresolved


def test_spurious_prominence_with_the_default_grid_generator() -> None:
    # The two cases of docs/measurements/hot-spot-joint-prominence.md outside the sweep, on
    # the default grid generator (about 2 s, so not marked slow).
    # The T0 plate rotated by (1, 2, 0) degrees at 2.5 mm, the case that warns in
    # test_hot_spots.py::test_position_on_tilted_solids: the worst known value, above the
    # worst of the joint sweep, on the mid-plane of a plain plate.
    edges, fraction, warned = _default_grid_worst(t0.plate(0.02, 0.2, 0.2), (1.0, 2.0, 0.0), 0.0025)
    assert edges == pytest.approx(0.945, abs=0.001)
    assert fraction == pytest.approx(0.556, abs=0.001)
    assert warned
    # The T0 T junction at the worst T rotation of the sweep: below half the threshold at
    # 2.5 mm, above it (a false warning) at 1.67 mm.
    t_junction = t0.t_junction(0.02, 0.2, 0.1, 0.1)
    angles = (83.6, 45.6, 86.9)
    _, fraction, warned = _default_grid_worst(t_junction, angles, 0.0025)
    assert fraction == pytest.approx(0.215, abs=0.001)
    assert not warned
    _, fraction, warned = _default_grid_worst(t_junction, angles, 0.00167)
    assert fraction == pytest.approx(0.533, abs=0.001)
    assert warned
