"""Hot spots on the exact distance to the surface (issue #1067), the field of a generated grid.

``test_hot_spots.py`` tests the method itself, mostly on bare voxel grids. These tests cover what
depends on the kind of field: the voxels counted across a wall, the warnings, spurious maxima, and
ties between equal distances. Fictitious solids only.
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import DistanceField, DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
    HotSpotAnalysis,
    find_hot_spots,
)
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import Alignment, ReferencePlane, generate_voxel_grid
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY

H = 0.005


def _field(
    mesh: SurfaceMesh, spacing_m: float, alignment: Alignment | None = None
) -> DistanceField:
    if alignment is None:
        generated = generate_voxel_grid(mesh, spacing_m)
    else:
        generated = generate_voxel_grid(mesh, spacing_m, alignment=alignment)
    field = distance_field_m(generated)
    assert field.reference is DistanceReference.SURFACE
    return field


def _surface(mesh: trimesh.Trimesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _wall_count(analysis: HotSpotAnalysis) -> float | None:
    """Voxels across the hot spot in its warning, or ``None`` without one."""
    (spot,) = analysis.hot_spots
    counts = [w.value for w in spot.warnings if w.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY]
    return counts[0] if counts else None


@pytest.mark.parametrize("voxels", [2, 3, 4, 5])
def test_voxels_across_a_wall_on_voxel_faces(voxels: int) -> None:
    analysis = find_hot_spots(_field(t0.plate(voxels * H, 0.1, 0.1).mesh, H))
    (spot,) = analysis.hot_spots
    # The nearest center to the mid-plane: on it for an odd count, half a voxel off otherwise.
    radius = 0.5 * voxels * H - (0.0 if voxels % 2 else 0.5 * H)
    assert spot.inscribed_radius_m == pytest.approx(radius)
    count = _wall_count(analysis)
    if voxels < 4:
        assert count == pytest.approx(voxels)
        assert VOXELS_ACROSS_WALL_QUANTITY in {w.quantity for w in analysis.warnings}
    else:
        assert count is None
        assert not analysis.has_warnings


@pytest.mark.parametrize("offset", [0.05, 0.3, 0.45, 0.6, 0.95])
@pytest.mark.parametrize("voxels", [3.4, 3.9, 4.1, 5.5])
def test_voxels_across_a_wall_do_not_depend_on_where_the_grid_lies(
    voxels: float, offset: float
) -> None:
    """``d_peak + d_1 + h`` is the thickness of a flat wall wherever its faces lie."""
    plate = t0.plate(voxels * H, 0.1, 0.1).mesh
    plane = ReferencePlane("anchor", "z", float(plate.bounds_m[0, 2]) + offset * H)
    analysis = find_hot_spots(_field(plate, H, Alignment.reference_planes(plane)))
    count = _wall_count(analysis)
    if voxels < 4.0:
        assert count == pytest.approx(voxels, rel=1e-6)
    else:
        assert count is None


@pytest.mark.parametrize(
    ("normal", "excess"), [((1, 1, 0), 1.0 - 0.5**0.5), ((1, 1, 1), 1.0 - 3.0**-0.5)]
)
def test_voxels_across_a_tilted_wall_are_too_many_by_a_known_part(
    normal: tuple[int, int, int], excess: float
) -> None:
    """Module docstring, "Warnings": up to ``1 - cos(t)`` voxels too many. The smallest count of
    the core is reported, and at the rim of the plate it can be a little lower."""
    voxels = 3.1
    solid = trimesh.creation.box((0.12, 0.12, voxels * H))
    align = trimesh.geometry.align_vectors([0, 0, 1], normal)  # type: ignore[no-untyped-call]
    solid.apply_transform(align)
    count = _wall_count(find_hot_spots(_field(_surface(solid), H, Alignment.none())))
    assert count is not None
    assert voxels + 0.8 * excess < count <= voxels + excess + 1e-3


def test_a_thin_fin_without_a_hot_spot_warns_like_the_grid_generator() -> None:
    boxes: list[t0.Box] = [
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.0, 0.02), (0.2, 0.06, 0.02 + 3 * H)),
    ]
    mesh = _surface(t0.boxes_union_mesh(boxes))
    generated = generate_voxel_grid(mesh, H)
    analysis = find_hot_spots(distance_field_m(generated))
    (mine,) = analysis.warnings
    (other,) = (w for w in generated.warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY)
    assert mine.quantity == VOXELS_ACROSS_WALL_QUANTITY
    assert mine.value == pytest.approx(3.0)
    assert mine.value == other.value


@pytest.mark.parametrize("voxels", [5, 6])
def test_equal_distances_stay_equal_after_the_rounding(voxels: int) -> None:
    """A symmetric junction on a symmetric grid: the field is its own mirror image, bit for bit,
    and the hot spot lies on the plane of symmetry.

    The two halves are triangulated differently, so the float64 distances can differ in the last
    place; the float32 rounding makes them equal.
    """
    thickness = 0.02
    step = thickness / voxels
    # The width and the wall have the same parity, so every face lies on a voxel face.
    solid = t0.t_junction(thickness, (30 + voxels % 2) * step, 0.08, 0.06)
    field = _field(solid.mesh, step)
    np.testing.assert_array_equal(field.values_m, field.values_m[::-1])
    (spot,) = find_hot_spots(field).hot_spots
    assert abs(spot.position_m[0]) <= 0.5 * field.grid.spacing_m[0] + 1e-12
    # The mirrored field gives the mirrored hot spot value and zones.
    mirrored = dataclasses.replace(field, values_m=field.values_m[::-1].copy(), triangle=None)
    (other,) = find_hot_spots(mirrored).hot_spots
    assert other.inscribed_radius_m == spot.inscribed_radius_m
    assert other.core_voxel_count == spot.core_voxel_count


def _tilted(kind: str, rng: np.random.Generator) -> tuple[SurfaceMesh, float]:
    """A cylinder or plate of random thickness and direction, 90 to 130 mm long."""
    radius = rng.uniform(2.5, 8.0) * H / 2.0
    length = rng.uniform(0.09, 0.13)
    if kind == "cylinder":
        solid = trimesh.creation.cylinder(radius, length, sections=96)
    else:
        solid = trimesh.creation.box((length, length, 2.0 * radius))
    q, _ = np.linalg.qr(rng.normal(size=(3, 3)))
    if np.linalg.det(q) < 0.0:
        q[:, 0] = -q[:, 0]
    vertices = np.asarray(solid.vertices) @ q.T + rng.uniform(-H, H, 3)
    mesh = SurfaceMesh.from_arrays(vertices, solid.faces, merge_vertices=False)
    return mesh, 2.0 * radius


@pytest.mark.parametrize("kind", ["cylinder", "plate"])
def test_spurious_prominence_is_at_most_half_a_voxel_diagonal(kind: str) -> None:
    """The bound of the module docstring ("Threshold"), on tilted solids with one true ridge."""
    rng = np.random.default_rng([1067, len(kind)])
    half_diagonal = 0.5 * math.sqrt(3.0) * H / 2.0
    seen = 0.0
    for _ in range(6):
        mesh, wall_m = _tilted(kind, rng)
        generated = generate_voxel_grid(
            mesh, H / 2.0, alignment=Alignment.none(), thinnest_wall_m=wall_m
        )
        every = find_hot_spots(distance_field_m(generated), min_prominence_m=0.0)
        found = [s.prominence_m for s in every.hot_spots if s.prominence_m is not None]
        seen = max([seen, *found])
        assert seen <= half_diagonal
        assert len(find_hot_spots(every.field).hot_spots) == 1
    assert seen > 0.0  # the tilted ridges do give spurious maxima


@pytest.mark.parametrize("spacing_m", [0.0024, None, 0.0032])
def test_a_slightly_tilted_plate_gives_no_false_alarm(spacing_m: float | None) -> None:
    # With 8, 6 and 6 whole voxels across, the field of a bare grid steps by one voxel edge
    # and warns (issue #2381, test_hot_spots.py). The exact field has no
    # such step: its spurious prominence is at most half a voxel diagonal.
    plate = t0.plate(0.02, 0.2, 0.2).mesh
    vertices_m = Rotation.from_euler("xyz", (1, 2, 0), degrees=True).apply(plate.vertices_m)
    mesh = SurfaceMesh.from_arrays(vertices_m, plate.faces, merge_vertices=False)
    generated = generate_voxel_grid(mesh, spacing_m)
    assert find_hot_spots(distance_field_m(generated.grid)).hot_spots[0].warnings

    field = distance_field_m(generated)
    assert field.reference is DistanceReference.SURFACE
    (spot,) = find_hot_spots(field).hot_spots
    assert not spot.warnings
