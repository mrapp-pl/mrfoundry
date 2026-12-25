"""The geometric analysis of a casting that is scaled, moved, turned or written another way.

No check here needs a reference value: how the result must change follows from the definitions.
The castings are fictitious. Their corners are whole numbers of a voxel edge that is a power of 2,
so a scale by a power of 2 and a shift by a multiple of the edge are exact in floating point.
"""

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.analysis.distance_analysis import analyze_distance_field
from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import AXES, Alignment, ReferencePlane
from mrfoundry.mesh.generate import generate_voxel_grid
from mrfoundry.workflow import analyze_casting_model, analyze_hot_spots, import_casting_model

VOXEL_M = 2.0**-8  # about 3.9 mm

# Relative tolerances. The largest deviations measured here were 1.2e-13 for sums and 4.5e-8 for
# radii. The distance field is single precision, and two of its roundings make 1.2e-7.
SUM_RTOL = 1e-12
FIELD_RTOL = 2e-7
# STL holds single precision. The coordinates are exact in it in m, cm and mm, but not in inches:
# there the largest deviation measured was 8e-8.
STL_RTOL = 1e-6

CASTINGS = {
    # No symmetry at all, one hot spot.
    "bracket": [((0, 0, 0), (20, 8, 6)), ((0, 0, 0), (6, 8, 20)), ((0, 0, 0), (6, 14, 6))],
    # Two hot spots of different size with a neck between them.
    "dumbbell": [((-16, -6, 0), (-4, 6, 12)), ((4, -5, 1), (14, 5, 11)), ((-4, -2, 4), (4, 2, 8))],
}

# New axis i is old axis axes[i] times signs[i]: the three mirrors and a turn about each axis.
TURNS = {
    "mirror x": ((0, 1, 2), (-1, 1, 1)),
    "mirror y": ((0, 1, 2), (1, -1, 1)),
    "mirror z": ((0, 1, 2), (1, 1, -1)),
    "turn about x": ((0, 2, 1), (1, -1, 1)),
    "turn about y": ((2, 1, 0), (1, 1, -1)),
    "turn about z": ((1, 0, 2), (-1, 1, 1)),
}


def casting(name: str) -> SurfaceMesh:
    boxes: Any = [
        tuple(tuple(VOXEL_M * v for v in corner) for corner in box) for box in CASTINGS[name]
    ]
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)


def moved(mesh: SurfaceMesh, scale: float = 1.0, shift_m: Any = (0.0, 0.0, 0.0)) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m * scale + np.array(shift_m), mesh.faces)


def analyzed(mesh: SurfaceMesh, spacing_m: float = VOXEL_M) -> dict[str, Any]:
    whole = analyze_casting_model(mesh, spacing_m)
    found = analyze_hot_spots(whole, mesh)
    zones = sorted(found.zones, key=lambda zone: zone.volume_m3)  # the zones differ in volume

    def of_zones(name: str) -> NDArray[np.float64]:
        values = [getattr(zone, name) for zone in zones]
        return np.array([math.nan if v is None else v for v in values])

    return {
        "mask": whole.analysis.field.grid.mask,
        "modulus_m": whole.modulus.modulus_m,
        "voxel_volume_m3": found.voxel_volume_m3,
        "cooling_area_m2": math.fsum(of_zones("cooling_area_m2")),
        "zone_modulus_m": of_zones("modulus_m"),
        "zone_volume_m3": of_zones("volume_m3"),
        "inscribed_radius_m": of_zones("inscribed_radius_m"),
        "prominence_m": of_zones("prominence_m"),
        "neck_radius_m": np.sort([neck.neck_radius_m for neck in found.necks]),
        "warnings": sorted((w.code, w.quantity) for w in (*whole.warnings, *found.warnings)),
    }


POWERS = {
    "modulus_m": 1,
    "voxel_volume_m3": 3,
    "cooling_area_m2": 2,
    "zone_modulus_m": 1,
    "zone_volume_m3": 3,
}
FIELD_LENGTHS = ("inscribed_radius_m", "prominence_m", "neck_radius_m")


def assert_same(
    got: dict[str, Any],
    base: dict[str, Any],
    *,
    scale: float = 1.0,
    sum_rtol: float = SUM_RTOL,
    field_rtol: float = FIELD_RTOL,
) -> None:
    np.testing.assert_array_equal(got["mask"], base["mask"])
    for name, power in POWERS.items():
        expected = scale**power * base[name]
        np.testing.assert_allclose(got[name], expected, rtol=sum_rtol, err_msg=name)
    for name in FIELD_LENGTHS:
        np.testing.assert_allclose(got[name], scale * base[name], rtol=field_rtol, err_msg=name)
    assert got["warnings"] == base["warnings"]


@pytest.fixture(scope="module", params=list(CASTINGS))
def model(request: pytest.FixtureRequest) -> tuple[SurfaceMesh, dict[str, Any]]:
    mesh = casting(request.param)
    return mesh, analyzed(mesh)


def test_the_castings_have_the_hot_spots_the_checks_need() -> None:
    found = {name: analyzed(casting(name)) for name in CASTINGS}
    assert {name: len(result["zone_modulus_m"]) for name, result in found.items()} == {
        "bracket": 1,
        "dumbbell": 2,
    }
    assert len(found["dumbbell"]["neck_radius_m"]) == 1


@pytest.mark.parametrize("scale", [2.0, 2.0**-10])
def test_a_power_of_two_scales_every_result_exactly(
    model: tuple[SurfaceMesh, dict[str, Any]], scale: float
) -> None:
    # Only the exponents of the numbers change, so a deviation in the last bit would show a
    # length that is written into the code.
    mesh, base = model
    got = analyzed(moved(mesh, scale), scale * VOXEL_M)
    assert_same(got, base, scale=scale, sum_rtol=0.0, field_rtol=0.0)


@pytest.mark.parametrize("scale", [1.7, 0.3])
def test_lengths_areas_and_volumes_follow_the_scale(
    model: tuple[SurfaceMesh, dict[str, Any]], scale: float
) -> None:
    mesh, base = model
    assert_same(analyzed(moved(mesh, scale), scale * VOXEL_M), base, scale=scale)


def test_a_shift_changes_nothing(model: tuple[SurfaceMesh, dict[str, Any]]) -> None:
    mesh, base = model
    # Whole voxels, and parts of a voxel: the grid starts at the bounding box.
    for shift in ((17.0, -5.0, 3.0), (0.3125, 7.625, -0.0625)):
        got = analyzed(moved(mesh, shift_m=VOXEL_M * np.array(shift)))
        assert_same(got, base, sum_rtol=0.0, field_rtol=0.0)
    assert_same(analyzed(moved(mesh, shift_m=(0.1, 0.7, -0.3))), base)


@pytest.mark.parametrize("turn", list(TURNS))
def test_the_result_turns_with_the_casting(
    model: tuple[SurfaceMesh, dict[str, Any]], turn: str
) -> None:
    mesh, base = model
    axes, signs = TURNS[turn]
    matrix = np.zeros((3, 3))
    matrix[range(3), axes] = signs
    faces = mesh.faces if np.linalg.det(matrix) > 0 else mesh.faces[:, ::-1]
    turned = SurfaceMesh.from_arrays(mesh.vertices_m[:, axes] * signs, faces)
    flipped = tuple(axis for axis, sign in enumerate(signs) if sign < 0)
    mask = np.flip(np.transpose(base["mask"], axes), flipped)
    assert_same(analyzed(turned), {**base, "mask": mask})


def test_the_order_and_number_of_triangles_change_nothing(
    model: tuple[SurfaceMesh, dict[str, Any]],
) -> None:
    mesh, base = model
    rng = np.random.default_rng(7)
    shuffled = mesh.faces[rng.permutation(len(mesh.faces))]
    rolled = np.array([np.roll(face, rng.integers(3)) for face in shuffled])
    assert_same(analyzed(SurfaceMesh.from_arrays(mesh.vertices_m, rolled)), base)

    count = len(mesh.vertices_m)
    backwards = SurfaceMesh.from_arrays(mesh.vertices_m[::-1], count - 1 - mesh.faces)
    assert_same(analyzed(backwards), base)

    # The border of two zones is shared out by samples that follow the triangles, so the sums of
    # the zones may change by part of a voxel there. These walls lie on voxel faces: they do not.
    vertices, faces = trimesh.remesh.subdivide(mesh.vertices_m, mesh.faces)  # type: ignore[no-untyped-call]
    assert_same(analyzed(SurfaceMesh.from_arrays(vertices, faces)), base)


@pytest.mark.parametrize(
    ("unit", "unit_m"), [("m", 1.0), ("cm", 0.01), ("mm", 1e-3), ("in", 0.0254)]
)
def test_the_unit_of_the_file_changes_nothing(
    model: tuple[SurfaceMesh, dict[str, Any]], unit: str, unit_m: float, tmp_path: Path
) -> None:
    mesh, base = model
    path = tmp_path / "casting.stl"
    trimesh.Trimesh(mesh.vertices_m / unit_m, mesh.faces, process=False).export(path)
    imported = import_casting_model(path, unit, registry=ReaderRegistry([StlReader()]))
    assert_same(analyzed(imported.mesh), base, sum_rtol=STL_RTOL, field_rtol=STL_RTOL)


@pytest.mark.parametrize("part", [(0.25, 0.5, 0.75), (0.5, 0.5, 0.5), (0.1, 0.2, 0.3)])
def test_a_grid_moved_by_part_of_a_voxel_stays_within_its_uncertainty(
    model: tuple[SurfaceMesh, dict[str, Any]], part: tuple[float, float, float]
) -> None:
    mesh, base = model
    planes = [
        ReferencePlane(axis, axis, float(low + share * VOXEL_M))
        for axis, low, share in zip(AXES, mesh.bounds_m[0], part, strict=True)
    ]
    grid = generate_voxel_grid(mesh, VOXEL_M, alignment=Alignment.reference_planes(*planes))
    found = analyze_hot_spots(analyze_distance_field(grid, grid_generation_s=0.0).field, mesh)

    # Volume and area come from the surface, wherever the grid lies. Measured: below 1e-9.
    assert found.voxel_volume_m3 == pytest.approx(base["voxel_volume_m3"], rel=1e-6)
    area_m2 = math.fsum(zone.cooling_area_m2 for zone in found.zones)
    assert area_m2 == pytest.approx(base["cooling_area_m2"], rel=1e-6)

    # A voxel center lies at most half a voxel diagonal from the center of the largest ball, so
    # the radius is too small by that at most. The reference is itself too small by at most half
    # a diagonal of its voxels, a quarter as long.
    half_diagonal_m = 0.5 * math.sqrt(3.0) * VOXEL_M
    fine_m = analyzed(mesh, VOXEL_M / 4)["inscribed_radius_m"].max()
    radius_m = max(zone.inscribed_radius_m for zone in found.zones)
    assert fine_m - half_diagonal_m <= radius_m <= fine_m + half_diagonal_m / 4
