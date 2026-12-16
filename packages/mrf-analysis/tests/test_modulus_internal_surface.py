"""The cooling area of a model with several bodies leaves out their internal surface.

Review of issue #242, finding 1: once separate bodies that touch are imported as watertight,
the surface mesh holds the faces where they touch twice, once per body. Those faces, and the
faces of a body that reach into another body, are not casting surface, so they must not
enter the cooling area A of the modulus V/A. The reference is the same shape as one fused
body.

The boxes are aligned with the voxel faces of a 5 mm grid, so the voxel volume is exact and
the modulus depends on the cooling area alone.
"""

import importlib
import json
from types import ModuleType

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.modulus import (
    RegionModulus,
    attribute_surface,
    casting_modulus,
    region_modulus,
)
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.mesh import generate_voxel_grid

modulus_module: ModuleType = importlib.import_module("mrfoundry.analysis.modulus")

MM = 1e-3
SPACING_M = 5 * MM
CM2 = 1e-4

AREA_RTOL = 1e-9
"""Relative tolerance of a cooling area that must equal an exact area: floating-point
summation only (the contact faces lie wholly inside or outside another body). A numerical
tolerance, not a physical constant."""

STRIP_BOUND_M2 = 1 * CM2
"""Bound on the error of the cooling area of the flush riser: well below the 10 cm2 of the
strip counted twice, above the summation and the voxel border of the footprint on the
casting top (0.6 cm2 for the inset riser of the same size). A test tolerance, not a
physical constant."""


def _joined(parts: list[trimesh.Trimesh]) -> SurfaceMesh:
    """The parts as separate bodies of one surface mesh, equal vertices merged."""
    offsets = np.cumsum([0] + [len(part.vertices) for part in parts[:-1]])
    vertices = np.concatenate([part.vertices for part in parts])
    faces = np.concatenate(
        [part.faces + offset for part, offset in zip(parts, offsets, strict=True)]
    )
    return SurfaceMesh.from_arrays(vertices, faces)


def _mesh(*boxes_mm: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    """Boxes as separate bodies, imported like an STL file: vertices merged, touching bodies
    separated."""
    parts = [trimesh.creation.box(bounds=np.array(box) * MM) for box in boxes_mm]
    mesh, _ = separate_touching_bodies(_joined(parts))
    assert mesh.is_watertight
    return mesh


def _modulus(mesh: SurfaceMesh) -> RegionModulus:
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    return casting_modulus(grid, mesh.triangles_m, reference_volume_m3=mesh.volume_m3)


CASTING = ((0.0, 0.0, 0.0), (100.0, 100.0, 100.0))


def test_a_riser_with_the_footprint_of_the_casting_gives_the_modulus_of_the_fused_block() -> None:
    # A 100 mm cube and a 100 x 100 x 50 mm riser on top, as two bodies: the branch gave
    # A = 1000 cm2 (M = 15 mm), the fused 100 x 100 x 150 mm block has A = 800 cm2.
    stack = _modulus(_mesh(CASTING, ((0.0, 0.0, 100.0), (100.0, 100.0, 150.0))))
    fused = _modulus(_mesh(((0.0, 0.0, 0.0), (100.0, 100.0, 150.0))))

    assert stack.cooling_area_m2 == pytest.approx(800 * CM2, rel=AREA_RTOL)
    assert stack.internal_area_m2 == pytest.approx(200 * CM2, rel=AREA_RTOL)
    assert stack.surface_area_m2 == pytest.approx(1000 * CM2, rel=AREA_RTOL)
    assert stack.unattributed_area_m2 == 0.0
    assert stack.volume_m3 == pytest.approx(fused.volume_m3)
    assert stack.modulus_m == pytest.approx(fused.modulus_m)
    assert stack.modulus_m == pytest.approx(18.75 * MM)
    assert stack.warnings == ()
    assert fused.internal_area_m2 == 0.0


def test_a_plate_split_into_two_bodies_gives_the_modulus_of_the_whole_plate() -> None:
    split = _modulus(
        _mesh(((0.0, 0.0, 0.0), (100.0, 100.0, 20.0)), ((100.0, 0.0, 0.0), (200.0, 100.0, 20.0)))
    )
    whole = _modulus(_mesh(((0.0, 0.0, 0.0), (200.0, 100.0, 20.0))))

    assert split.cooling_area_m2 == pytest.approx(whole.cooling_area_m2, rel=AREA_RTOL)
    assert split.internal_area_m2 == pytest.approx(2 * 20 * CM2, rel=AREA_RTOL)
    assert split.modulus_m == pytest.approx(whole.modulus_m)


def test_a_riser_inside_the_top_face_leaves_out_its_footprint() -> None:
    # Pre-existing case of the review: a 50 mm cube riser on the middle of the top face of a
    # 100 mm cube. The union has 600 + 4 * 25 = 700 cm2; both copies of the 25 cm2 footprint
    # are internal. A sample of the casting's top face is tested once per voxel, so the
    # border of the footprint is resolved to a voxel: at most a band one voxel wide along
    # its perimeter, on both surfaces, can go either way.
    result = _modulus(_mesh(CASTING, ((25.0, 25.0, 100.0), (75.0, 75.0, 150.0))))

    border_m2 = 2 * (4 * 50 * MM) * SPACING_M
    assert abs(result.cooling_area_m2 - 700 * CM2) <= border_m2
    assert abs(result.internal_area_m2 - 50 * CM2) <= border_m2
    assert result.cooling_area_m2 + result.internal_area_m2 == pytest.approx(result.surface_area_m2)


def test_the_part_of_an_overlapping_riser_inside_the_casting_is_internal() -> None:
    # The riser reaches 20 mm into the casting, its footprint on a voxel border: the union
    # has 500 (sides and bottom of the casting) + 75 (rest of the top face) + 100 (riser
    # sides above the casting) + 25 (riser top) = 700 cm2. Internal: the riser sides inside
    # the casting (40 cm2), its bottom (25 cm2) and the casting top under it (25 cm2).
    result = _modulus(_mesh(CASTING, ((25.0, 25.0, 80.0), (75.0, 75.0, 150.0))))

    border_m2 = 2 * (4 * 50 * MM) * SPACING_M
    assert abs(result.cooling_area_m2 - 700 * CM2) <= border_m2
    assert abs(result.internal_area_m2 - 90 * CM2) <= border_m2


def test_the_surface_of_a_void_stays_cooling_surface() -> None:
    # A 100 mm cube with a 40 mm cubic void: both shells bound the material.
    outer = trimesh.creation.box(bounds=np.array(CASTING) * MM)
    inner = trimesh.creation.box(bounds=np.array(((30.0, 30.0, 30.0), (70.0, 70.0, 70.0))) * MM)
    inner = trimesh.Trimesh(inner.vertices, inner.faces[:, ::-1], process=False)
    result = _modulus(_joined([outer, inner]))

    assert result.internal_area_m2 == 0.0
    assert result.cooling_area_m2 == pytest.approx((600 + 96) * CM2, rel=AREA_RTOL)


def test_zones_of_touching_bodies_share_only_the_outer_surface() -> None:
    # The casting and the riser of the stack as two regions: the contact face is neither
    # the cooling surface of the one nor of the other.
    mesh = _mesh(CASTING, ((0.0, 0.0, 100.0), (100.0, 100.0, 150.0)))
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    labels = grid.mask.astype(np.int64)
    centers_z = grid.origin_m[2] + (np.arange(grid.shape[2]) + 0.5) * grid.spacing_m[2]
    labels[:, :, centers_z > 100 * MM] *= 2

    attribution = attribute_surface(grid, labels, mesh.triangles_m)
    casting = region_modulus(grid, labels, 1, mesh.triangles_m, attribution=attribution)
    riser = region_modulus(grid, labels, 2, mesh.triangles_m, attribution=attribution)

    assert attribution.internal_area_m2 == pytest.approx(200 * CM2, rel=AREA_RTOL)
    assert attribution.casting_area_m2 == pytest.approx(800 * CM2, rel=AREA_RTOL)
    assert casting.cooling_area_m2 == pytest.approx(500 * CM2, rel=AREA_RTOL)
    assert riser.cooling_area_m2 == pytest.approx(300 * CM2, rel=AREA_RTOL)
    assert casting.contact_area_m2 == pytest.approx(100 * CM2, rel=AREA_RTOL)


def test_the_internal_area_is_recorded() -> None:
    result = _modulus(_mesh(CASTING, ((0.0, 0.0, 100.0), (100.0, 100.0, 150.0))))

    record = json.loads(json.dumps(result.to_provenance()))

    assert record["internal_area_m2"] == pytest.approx(200 * CM2, rel=AREA_RTOL)
    assert record["version"] == "3"


# A 50 x 50 mm riser flush with the x = 0 side of the casting, reaching 20 mm into it.
FLUSH_RISER = ((0.0, 25.0, 80.0), (50.0, 75.0, 150.0))


@pytest.mark.parametrize("riser_first", [False, True])
def test_a_riser_flush_with_a_side_of_the_casting_counts_the_shared_strip_once(
    riser_first: bool,
) -> None:
    # Found in review: where the flush side of the riser overlaps the side of the casting
    # (a 50 x 20 mm strip at x = 0), both copies of the face lie on the boundary of the
    # material, and both were counted: A = 710 cm2, without a warning. The union has
    # 600 - 25 (casting top under the riser) + 100 (riser sides above the casting) + 25
    # (riser top) = 700 cm2. The strip and the footprint lie on voxel borders, so only the
    # summation and the border of the footprint on the casting top remain.
    boxes = [CASTING, FLUSH_RISER]
    if riser_first:
        boxes.reverse()
    mesh = _mesh(*boxes)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, mesh.triangles_m)
    fused_volume_m3 = (100 * 100 * 100 + 50 * 50 * 50) * MM**3

    assert abs(result.cooling_area_m2 - 700 * CM2) <= STRIP_BOUND_M2
    assert result.cooling_area_m2 + result.internal_area_m2 == pytest.approx(
        result.surface_area_m2, rel=AREA_RTOL
    )
    assert result.volume_m3 == pytest.approx(fused_volume_m3)
    assert result.warnings == ()


def test_a_riser_overlapping_the_casting_with_all_sides_flush_gives_the_fused_area() -> None:
    # The riser has the footprint of the casting and reaches 50 mm into it: the four sides
    # of the casting and of the riser coincide from z = 50 to 100 mm. Both copies were
    # counted: A = 1000 cm2 (M = 15 mm) against 800 cm2 (M = 18.75 mm) of the fused block.
    mesh = _mesh(CASTING, ((0.0, 0.0, 50.0), (100.0, 100.0, 150.0)))
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, mesh.triangles_m)

    # Internal: the casting top and the riser bottom (100 cm2 each) and one copy of the
    # shared sides (4 x 50 cm2).
    assert result.cooling_area_m2 == pytest.approx(800 * CM2, rel=AREA_RTOL)
    assert result.internal_area_m2 == pytest.approx(400 * CM2, rel=AREA_RTOL)
    assert result.modulus_m == pytest.approx(18.75 * MM)


def test_flush_faces_side_by_side_are_not_shared() -> None:
    # Two plates side by side have coplanar top, bottom and side faces that meet only at an
    # edge: nothing of them is a second copy, so the cooling area is that of the whole plate.
    split = _modulus(
        _mesh(((0.0, 0.0, 0.0), (100.0, 100.0, 20.0)), ((100.0, 0.0, 0.0), (200.0, 100.0, 20.0)))
    )

    assert split.cooling_area_m2 == pytest.approx(
        2 * (200 * 100 + 200 * 20 + 100 * 20) * MM**2, rel=AREA_RTOL
    )


@pytest.mark.parametrize("chunk", [7, 97])
def test_the_shared_strip_is_the_same_in_any_blocks(
    monkeypatch: pytest.MonkeyPatch, chunk: int
) -> None:
    mesh = _mesh(CASTING, FLUSH_RISER)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    expected = attribute_surface(grid, grid.mask, mesh.triangles_m)
    monkeypatch.setattr(modulus_module, "_CHUNK", chunk)

    assert attribute_surface(grid, grid.mask, mesh.triangles_m) == expected
