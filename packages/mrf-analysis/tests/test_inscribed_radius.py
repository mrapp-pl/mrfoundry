"""Radius of the largest sphere with a proven bound (issue #1068, ADR 0015)."""

from __future__ import annotations

import itertools
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray
from scipy.optimize import linprog

from mrfoundry.analysis import inscribed_radius as inscribed_radius_module
from mrfoundry.analysis.edt_field import DistanceReference, distance_field_m
from mrfoundry.analysis.inscribed_radius import (
    INSCRIBED_RADIUS_ERROR_QUANTITY,
    INSCRIBED_RADIUS_TOLERANCE_VOXELS,
    INSCRIBED_RADIUS_WARNING_VOXELS,
    InscribedRadius,
    _Solid,
    closest_points,
    inscribed_radius,
)
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import Alignment, ReferencePlane, VoxelGrid, generate_voxel_grid


def _mesh(*parts: Any) -> SurfaceMesh:
    joined: Any = trimesh.util.concatenate(list(parts))
    return SurfaceMesh.from_arrays(joined.vertices, joined.faces, merge_vertices=False)


def _box(low: tuple[float, ...], high: tuple[float, ...]) -> Any:
    return trimesh.creation.box(bounds=[low, high])


def _run(mesh: SurfaceMesh, spacing_m: float, **options: Any) -> InscribedRadius:
    return inscribed_radius(distance_field_m(generate_voxel_grid(mesh, spacing_m)), mesh, **options)


def _rotation(rng: np.random.Generator) -> NDArray[np.float64]:
    q, _ = np.linalg.qr(rng.normal(size=(3, 3)))
    result: NDArray[np.float64] = q * np.linalg.det(q)
    return result


def _hollow_sphere() -> SurfaceMesh:
    outer = trimesh.creation.icosphere(3, 0.05)
    inner = trimesh.creation.icosphere(3, 0.04)
    inner.invert()
    return _mesh(outer, inner)


def test_closest_points_are_on_the_triangle_and_closest() -> None:
    rng = np.random.default_rng(1)
    triangles = rng.uniform(-1.0, 1.0, (400, 3, 3))
    points = rng.uniform(-2.0, 2.0, (400, 3))
    found = closest_points(points, triangles)
    distance = np.linalg.norm(points - found, axis=1)
    # No point of a dense set on the triangle is closer, and the closest of them is near.
    n = 60
    grid = np.array([(i, j, n - i - j) for i in range(n + 1) for j in range(n + 1 - i)]) / n
    samples = np.einsum("pk,tkx->tpx", grid, triangles)
    sampled = np.linalg.norm(samples - points[:, None], axis=2).min(axis=1)
    longest = np.linalg.norm(triangles - np.roll(triangles, 1, axis=1), axis=2).max(axis=1)
    assert np.all(distance <= sampled + 1e-14)
    assert np.all(distance >= sampled - longest / n)


@pytest.mark.parametrize("height", [1e-9, 1e-17, 0.0])
def test_closest_points_of_a_thin_triangle_are_never_too_close(height: float) -> None:
    rng = np.random.default_rng(2)
    along = rng.uniform(0.0, 1.0, 500)
    triangles = np.zeros((500, 3, 3))
    triangles[:, 1, 0] = 1.0
    triangles[:, 2] = np.column_stack([along, np.full(500, height), np.zeros(500)])
    turn = _rotation(rng)
    points = rng.uniform(-1.0, 2.0, (500, 3))
    clipped = np.clip(points, [0.0, 0.0, 0.0], [1.0, 0.0, 0.0])
    exact = np.linalg.norm(points - clipped, axis=1)
    distance = np.linalg.norm(
        points @ turn - closest_points(points @ turn, triangles @ turn), axis=1
    )
    assert distance == pytest.approx(exact, abs=height + 1e-14)
    assert np.all(distance >= exact - height - 1e-14)


@pytest.mark.parametrize("seed", range(6))
def test_the_weighted_bound_holds_everywhere_in_the_cube(seed: int) -> None:
    """Against the distance at the points of a lattice in each cube, corners included."""
    rng = np.random.default_rng(seed)
    scale = 10.0 ** rng.uniform(-3.0, 0.0)
    corners = rng.uniform(-1.0, 1.0, (60, 1, 3)) + rng.normal(scale=0.4, size=(60, 3, 3))
    solid = _Solid(scale * corners)
    count = 80
    center = scale * rng.uniform(-1.0, 1.0, (count, 3))
    half = scale * 10.0 ** rng.uniform(-2.0, -0.5, (count, 1)) * rng.uniform(0.5, 1.0, (count, 3))
    # The target 0 is never met, so every cube gets the weights of a linear program as well.
    bound, programs = solid.weighted_bound(center, half, 0.0)
    simple, none = solid.weighted_bound(center, half, math.inf)
    assert (programs, none) == (count, 0)
    offsets = np.array(list(itertools.product(np.linspace(-1.0, 1.0, 9), repeat=3)))
    inside = (center[:, None] + offsets * half[:, None]).reshape(-1, 3)
    distance = np.asarray(solid.tree.nearest(inside)[0]).reshape(count, -1).max(axis=1)
    assert np.all(bound >= distance - 1e-14 * scale)
    assert np.all(simple >= bound - 1e-14 * scale)
    # The programs help, and the bound is not far off for a small cube.
    assert np.any(simple > bound + 1e-6 * scale)
    assert np.all(bound <= distance + 2.0 * np.linalg.norm(half, axis=1))


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("name", ["cube", "plate", "l_junction", "x_junction"])
def test_turned_and_shifted_solids(name: str, seed: int) -> None:
    solid = {
        "cube": lambda: t0.cube(0.05),
        "plate": lambda: t0.plate(0.02, 0.09, 0.07),
        "l_junction": lambda: t0.l_junction(0.02, 0.08, 0.06),
        "x_junction": lambda: t0.x_junction(0.02, 0.08, 0.06),
    }[name]()
    assert solid.inscribed_radius_m is not None
    rng = np.random.default_rng([1068, seed])
    vertices = solid.mesh.vertices_m @ _rotation(rng) + rng.uniform(-1.0, 1.0, 3)
    mesh = SurfaceMesh.from_arrays(vertices, solid.mesh.faces, merge_vertices=False)
    spacing_m = 0.02 / rng.uniform(4.0, 7.0)
    result = _run(mesh, spacing_m)
    assert result.upper_bound_m is not None
    assert result.max_error_m is not None
    assert result.warnings == ()
    tolerance_m = INSCRIBED_RADIUS_TOLERANCE_VOXELS * spacing_m
    assert result.max_error_m <= tolerance_m * (1.0 + 1e-9)
    assert solid.inscribed_radius_m - tolerance_m <= result.radius_m
    assert result.radius_m <= solid.inscribed_radius_m + 1e-14
    assert result.upper_bound_m >= solid.inscribed_radius_m


def test_overlapping_bodies_count_as_one() -> None:
    # Two plates that cross: the sphere in the crossing, sqrt(2) times half the thickness.
    mesh = _mesh(
        _box((0.0, 0.04, 0.0), (0.1, 0.06, 0.05)), _box((0.04, 0.0, 0.0), (0.06, 0.1, 0.05))
    )
    result = _run(mesh, 0.0033)
    assert result.radius_m == pytest.approx(0.01 * math.sqrt(2.0), abs=3.3e-6)
    assert result.center_m == pytest.approx((0.05, 0.05, result.center_m[2]), abs=1e-4)  # type: ignore[index]
    assert result.warnings == ()


def test_a_wall_thinner_than_the_voxels_gets_an_honest_bound() -> None:
    # The sphere center can lie in a voxel whose center is outside.
    warned = []
    for wall_m in (0.0052, 0.007, 0.0085):
        mesh = _mesh(_box((0.0, 0.0, 0.0), (0.05, 0.04, wall_m)))
        field = distance_field_m(generate_voxel_grid(mesh, 0.005, thinnest_wall_m=wall_m))
        half_diagonal_m = 0.5 * math.hypot(*field.grid.spacing_m)
        result = inscribed_radius(field, mesh)
        assert result.upper_bound_m is not None
        assert result.radius_m <= 0.5 * wall_m + 1e-15
        assert result.upper_bound_m >= max(0.5 * wall_m, half_diagonal_m)
        warned.append(bool(result.warnings))
        assert warned[-1] == (half_diagonal_m > 0.5 * wall_m)
    assert warned == [True, True, False]


def test_bodies_that_nearly_touch_have_no_proven_bound() -> None:
    # A gap of 0.1 mm is closed by the grid, and the field is that of the voxel centers.
    mesh = _mesh(
        _box((0.0, 0.0, 0.0), (0.03, 0.03, 0.02)), _box((0.0, 0.0, 0.0201), (0.03, 0.03, 0.04))
    )
    field = distance_field_m(generate_voxel_grid(mesh, 0.0025))
    assert field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    result = inscribed_radius(field, mesh)
    assert result.radius_m == field.max_m
    assert (result.upper_bound_m, result.max_error_m, result.examined_cubes) == (None, None, 0)


def test_the_work_limit_ends_the_search_with_a_warning() -> None:
    mesh = _hollow_sphere()
    field = distance_field_m(generate_voxel_grid(mesh, 0.0035))
    results = [inscribed_radius(field, mesh, max_program_cubes=n) for n in (0, 300, 3000)]
    lower = max(result.radius_m for result in results)
    errors = []
    for result in results:
        assert result.upper_bound_m is not None
        assert result.max_error_m is not None
        assert result.radius_m >= field.max_m * (1.0 - 1e-7)
        # Every bound holds for the largest sphere found by any of them.
        assert result.upper_bound_m >= lower
        (warning,) = result.warnings
        assert warning.quantity == INSCRIBED_RADIUS_ERROR_QUANTITY
        assert warning.value == pytest.approx(result.max_error_m / field.grid.max_spacing_m)
        assert f"{result.max_error_m * 1e3:.3g} mm" in warning.message
        errors.append(result.max_error_m)
    assert errors[0] > errors[1] > errors[2]
    # The same input gives the same result.
    again = inscribed_radius(field, mesh, max_program_cubes=300)
    assert again == results[1]


def test_a_small_possible_error_is_told_without_a_warning() -> None:
    sleeve: Any = trimesh.creation.annulus(r_min=0.04, r_max=0.05, height=0.04, sections=64)
    mesh = SurfaceMesh.from_arrays(sleeve.vertices, sleeve.faces)
    field = distance_field_m(generate_voxel_grid(mesh, 0.004))
    voxel_m = field.grid.max_spacing_m
    warned = {}
    for limit in (300, 2000):
        result = inscribed_radius(field, mesh, max_program_cubes=limit)
        assert result.max_error_m is not None
        # Both searches ended early; only the bound says so when the error is small.
        assert result.max_error_m > INSCRIBED_RADIUS_TOLERANCE_VOXELS * voxel_m
        assert not result.within_tolerance
        warned[limit] = bool(result.warnings)
        assert warned[limit] == (result.max_error_m > INSCRIBED_RADIUS_WARNING_VOXELS * voxel_m)
        for warning in result.warnings:
            assert warning.valid_range is not None
            assert warning.valid_range.max == INSCRIBED_RADIUS_WARNING_VOXELS
    assert warned == {300: True, 2000: False}
    # A caller that asks for less gets a warning only above what was asked for.
    rough = inscribed_radius(field, mesh, tolerance_voxels=0.2)
    assert rough.within_tolerance
    assert rough.warnings == ()


def test_an_empty_grid_and_wrong_arguments() -> None:
    solid = t0.cube(0.02)
    generated = generate_voxel_grid(solid.mesh, 0.004)
    grid = generated.grid
    empty = VoxelGrid(np.zeros(grid.shape, dtype=bool), grid.origin_m, grid.spacing_m)
    result = inscribed_radius(distance_field_m(empty), solid.mesh)
    assert (result.radius_m, result.center_m, result.upper_bound_m) == (0.0, None, None)
    field = distance_field_m(generated)
    for tolerance in (0.0, -1.0, math.nan, math.inf):
        with pytest.raises(ValueError, match="tolerance_voxels"):
            inscribed_radius(field, solid.mesh, tolerance_voxels=tolerance)
    with pytest.raises(ValueError, match="max_program_cubes"):
        inscribed_radius(field, solid.mesh, max_program_cubes=-1)


def test_a_solid_that_no_voxel_center_hits_gets_a_bound() -> None:
    corner = 0.01 * np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    faces = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    mesh = SurfaceMesh.from_arrays(corner, faces)
    generated = generate_voxel_grid(mesh, 0.01, thinnest_wall_m=0.01)
    assert not generated.grid.mask.any()
    result = inscribed_radius(distance_field_m(generated), mesh)
    # Inradius of the corner of a cube: a / (3 + sqrt(3)).
    assert result.upper_bound_m is not None
    assert result.radius_m == 0.0
    assert result.upper_bound_m >= 0.01 / (3.0 + math.sqrt(3.0))
    assert [w.quantity for w in result.warnings] == [INSCRIBED_RADIUS_ERROR_QUANTITY]


@pytest.mark.parametrize("side", [-1.0, 1.0])
def test_centers_next_to_a_face_do_not_let_the_search_leave_the_solid(side: float) -> None:
    """Voxel centers within rounding of a face, far from the origin: the fill can count them as
    inside although they are just outside."""
    spacing_m = 0.01
    thickness_m = 0.4 * spacing_m
    for step in np.linspace(-4e-6, 4e-6, 9):
        low = 1.0 + 0.5 * spacing_m + float(step) - (thickness_m if side < 0.0 else 0.0)
        mesh = _mesh(_box((1.0, 1.0, low), (1.06, 1.05, low + thickness_m)))
        planes = Alignment.reference_planes(ReferencePlane("base", "z", 1.0))
        field = distance_field_m(
            generate_voxel_grid(mesh, spacing_m, alignment=planes, thinnest_wall_m=thickness_m)
        )
        result = inscribed_radius(field, mesh)
        assert result.upper_bound_m is not None
        assert result.radius_m <= 0.5 * thickness_m + 1e-12
        assert result.upper_bound_m >= 0.5 * thickness_m
        assert result.warnings


@pytest.mark.parametrize("seed", range(5))
def test_random_convex_solids_against_a_linear_program(seed: int) -> None:
    rng = np.random.default_rng([1068, 7, seed])
    points = rng.normal(size=(12, 3)) * [0.03, 0.02, 0.012]
    hull: Any = trimesh.convex.convex_hull(points)
    vertices = hull.vertices + rng.uniform(-2.0, 2.0, 3)
    mesh = SurfaceMesh.from_arrays(vertices, hull.faces, merge_vertices=False)
    normals = hull.face_normals
    offsets = np.einsum("ij,ij->i", normals, vertices[hull.faces[:, 0]])
    program = linprog(
        [0.0, 0.0, 0.0, -1.0],
        A_ub=np.column_stack([normals, np.ones(len(normals))]),
        b_ub=offsets,
        bounds=[(None, None)] * 3 + [(0.0, None)],
    )
    exact_m = float(program.x[3])
    field = distance_field_m(generate_voxel_grid(mesh, exact_m / rng.uniform(1.0, 5.0)))
    tree = _Solid(mesh.triangles_m)
    for limit in (0, 50, 40_000):
        result = inscribed_radius(field, mesh, max_program_cubes=limit)
        assert result.upper_bound_m is not None
        assert result.radius_m <= exact_m + 1e-12 <= result.upper_bound_m + 2e-12
        assert result.radius_m == tree.nearest(np.asarray(result.center_m))[0]


def test_a_linear_program_without_a_solution_leaves_a_valid_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    solid = t0.x_junction(0.02, 0.08, 0.06)
    assert solid.inscribed_radius_m is not None
    field = distance_field_m(generate_voxel_grid(solid.mesh, 0.0043))
    monkeypatch.setattr(inscribed_radius_module, "_weights", lambda *_: None)
    result = inscribed_radius(field, solid.mesh, max_program_cubes=2000)
    assert result.upper_bound_m is not None
    assert result.radius_m <= solid.inscribed_radius_m + 1e-14 <= result.upper_bound_m + 2e-14


@pytest.mark.parametrize("turned", [False, True])
def test_blocks_of_voxels_settle_a_large_flat_wall(turned: bool) -> None:
    solid = t0.plate(0.008, 0.6, 0.5)
    mesh = solid.mesh
    if turned:
        turn, _ = np.linalg.qr(np.array([[1.0, 0.2, 0.1], [-0.3, 1.0, 0.2], [0.1, -0.2, 1.0]]))
        turn *= np.sign(np.linalg.det(turn))
        mesh = SurfaceMesh.from_arrays(mesh.vertices_m @ turn.T, mesh.faces)
    field = distance_field_m(generate_voxel_grid(mesh, 0.002 if not turned else 0.003))
    result = inscribed_radius(field, mesh)
    assert result.radius_m == pytest.approx(0.004, rel=1e-9)
    assert result.warnings == ()
    if not turned:
        # 150,000 voxels are close enough to the middle of the wall to matter.
        assert result.examined_cubes < 50_000


_THREADS = """
import sys
from pathlib import Path
from threading import Thread

from scipy.optimize import linprog
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.inscribed_radius import inscribed_radius
from mrfoundry.geometry import t0
from mrfoundry.mesh import generate_voxel_grid

mesh = t0.l_junction(0.02, 0.08, 0.06).mesh
field = distance_field_m(generate_voxel_grid(mesh, 0.0043))

def threads():
    return len(list(Path("/proc/self/task").iterdir()))

def analyze():
    before = threads()
    if sys.argv[1] == "default first":
        linprog([1.0], bounds=[(0.0, 1.0)], method="highs")
    found = inscribed_radius(field, mesh)
    assert found.program_cubes > 0
    # Counted before this thread ends, because the threads of the solver end with it.
    print(threads() - before, found.radius_m.hex(), found.upper_bound_m.hex())

for _ in range(2):
    analysis = Thread(target=analyze)
    analysis.start()
    analysis.join()
"""


@pytest.mark.skipif(not Path("/proc/self/task").is_dir(), reason="counts the threads in /proc")
def test_the_solver_of_the_linear_programs_starts_no_thread() -> None:
    # The app runs each analysis in a thread of its own.
    def run(first: str) -> list[list[str]]:
        command = [sys.executable, "-W", "error", "-c", _THREADS, first]
        done = subprocess.run(command, check=True, capture_output=True, text=True)
        return [line.split() for line in done.stdout.splitlines()]

    alone = run("nothing first")
    assert [row[0] for row in alone] == ["0", "0"]
    # The solver refuses the option after a program with its default threads: same result.
    assert [row[1:] for row in run("default first")] == [row[1:] for row in alone]


def test_a_refused_option_does_not_lose_the_program(monkeypatch: pytest.MonkeyPatch) -> None:
    options: list[Any] = []

    def refusing(*args: Any, **program: Any) -> Any:
        options.append(program.get("options"))
        if options[-1]:
            return SimpleNamespace(x=None, status=4)
        return linprog(*args, **program)

    monkeypatch.setattr("scipy.optimize.linprog", refusing)
    solution = inscribed_radius_module._solve_program([1.0], bounds=[(2.0, 3.0)], method="highs")
    assert options == [{"threads": 1}, None]
    assert solution.x[0] == pytest.approx(2.0)
