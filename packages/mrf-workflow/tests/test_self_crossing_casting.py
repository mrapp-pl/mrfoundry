"""The analysis of a body that runs through itself (issue #2519, second part).

The place where two arms of a bar cross is metal once, and the faces of one arm inside the other do
not cool. The reference is the same shape as one solid, a union of boxes.
"""

import itertools
import math
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime

import numpy as np
import pytest

from mrfoundry.analysis.modulus import (
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    attribute_surface,
)
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.geometry.self_crossing import crossed_shells
from mrfoundry.geometry.shells import MaterialBoundary, ShellRole, find_shells
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.fill_check import (
    UNRESOLVED_SURFACE_QUANTITY,
    UNRESOLVED_SURFACE_TOLERANCE,
)
from mrfoundry.mesh.material_domain import (
    DomainBody,
    MaterialCategory,
    generate_material_domain,
)
from mrfoundry.mesh.surface_attribution import coarse_samples_warning
from mrfoundry.project import ProvenanceStep
from mrfoundry.workflow import CastingModelAnalysis, analyze_casting_model
from mrfoundry.workflow.distance_analysis import ANALYSIS_GRID_CELLS
from mrfoundry.workflow.hot_spots import analyze_hot_spots

BAR_M = 0.02
SPACING_M = 0.002

AREA_RTOL = 1e-3
"""Error of an area whose border inside the metal is found to a voxel. A numerical tolerance, not
a physical constant."""

SAME_RTOL = 1e-12
"""Rounding of a sum in another order. A numerical tolerance, not a physical constant."""

# The last arm of each passes through an earlier one. Middle lines in the xy plane.
CROSSED = ((0.0, 0.0), (0.2, 0.0), (0.2, 0.1), (0.1, 0.1), (0.1, -0.08))
# The last arm runs along the first one, and the fourth crosses both.
ALONG = (
    (0.0, 0.0),
    (0.2, 0.0),
    (0.2, 0.1),
    (0.1, 0.1),
    (0.1, -0.1),
    (-0.05, -0.1),
    (-0.05, 0.0),
    (0.05, 0.0),
)

type Path = tuple[tuple[float, float], ...]


def _bar(path: Path) -> SurfaceMesh:
    """A square bar along a path of right angles, as one closed shell with mitered corners."""
    points = np.array(path)
    steps = np.diff(points, axis=0)
    steps /= np.linalg.norm(steps, axis=1)[:, None]
    sides = np.column_stack([-steps[:, 1], steps[:, 0]])
    half = BAR_M / 2
    rings = []
    for k, point in enumerate(points):
        before, after = sides[max(k - 1, 0)], sides[min(k, len(sides) - 1)]
        side = half * (before + after) / (1.0 + before @ after)
        corners = ((-1, -half), (1, -half), (1, half), (-1, half))
        rings.append([(*(point + x * side), z) for x, z in corners])
    faces = [(0, 2, 1), (0, 3, 2)]
    for k in range(4 * (len(points) - 1)):
        near, far = k, k + 1 if k % 4 < 3 else k - 3
        faces += [(near, far, far + 4), (near, far + 4, near + 4)]
    last = 4 * (len(points) - 1)
    faces += [(last, last + 1, last + 2), (last, last + 2, last + 3)]
    mesh = SurfaceMesh.from_arrays(np.array(rings).reshape(-1, 3), np.array(faces))
    return mesh if mesh.volume_m3 > 0.0 else _inverted(mesh)


def _inverted(mesh: SurfaceMesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:, ::-1])


def _union(path: Path) -> SurfaceMesh:
    """The same bar as one solid."""
    half = BAR_M / 2
    boxes: list[t0.Box] = []
    last = len(path) - 2
    for k, (start, end) in enumerate(itertools.pairwise(path)):
        a, b = np.array(start), np.array(end)
        along = (b - a) / np.linalg.norm(b - a)
        # An arm reaches to the outer side of its corners, not beyond the ends of the bar.
        a, b = a - (k > 0) * half * along, b + (k < last) * half * along
        across = half * np.abs(along[::-1])
        low, high = np.minimum(a, b) - across, np.maximum(a, b) + across
        boxes.append(
            (
                (float(low[0]), float(low[1]), -half),
                (float(high[0]), float(high[1]), half),
            )
        )
    solid = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(solid.vertices, solid.faces)


def _joined(*meshes: SurfaceMesh) -> SurfaceMesh:
    offsets = np.cumsum([0] + [len(mesh.vertices_m) for mesh in meshes[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([mesh.vertices_m for mesh in meshes]),
        np.concatenate([mesh.faces + n for mesh, n in zip(meshes, offsets, strict=True)]),
    )


def _with_deflection(mesh: SurfaceMesh, deflection_m: float) -> SurfaceMesh:
    step = ProvenanceStep(
        name="import",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        parameters={"reader_linear_deflection_m": deflection_m},
    )
    return mesh.with_import("mm", step)


BLOCK = t0.boxes_union_mesh([((0.4, 0.0, 0.0), (0.45, 0.05, 0.05))])


@pytest.mark.parametrize(
    ("mesh", "reference"),
    [
        (_bar(CROSSED), _union(CROSSED)),
        (_inverted(_bar(CROSSED)), _union(CROSSED)),
        (_bar(ALONG), _union(ALONG)),
        (
            _joined(_bar(CROSSED), SurfaceMesh.from_arrays(BLOCK.vertices, BLOCK.faces)),
            _joined(_union(CROSSED), SurfaceMesh.from_arrays(BLOCK.vertices, BLOCK.faces)),
        ),
    ],
    ids=["crossed", "inverted", "along itself", "beside another body"],
)
def test_the_analysis_is_that_of_the_same_part_as_one_solid(
    mesh: SurfaceMesh, reference: SurfaceMesh
) -> None:
    assert reference.is_watertight
    result, expected = (analyze_casting_model(m, SPACING_M) for m in (mesh, reference))
    np.testing.assert_array_equal(result.analysis.grid.mask, expected.analysis.grid.mask)
    assert result.modulus.cooling_area_m2 == pytest.approx(reference.area_m2, rel=AREA_RTOL)
    assert result.modulus.modulus_m == pytest.approx(expected.modulus.modulus_m, rel=AREA_RTOL)
    assert result.analysis.thinnest_wall_m == pytest.approx(expected.analysis.thinnest_wall_m)
    # The faces inside the metal gave three hot spots too many and six necks.
    np.testing.assert_allclose(
        result.analysis.field.values_m, expected.analysis.field.values_m, atol=1e-9
    )
    found, wanted = (analyze_hot_spots(a, m) for a, m in ((result, mesh), (expected, reference)))
    assert len(found.zones) == len(wanted.zones)
    assert len(found.necks) == len(wanted.necks)
    for zone, other in zip(found.zones, wanted.zones, strict=True):
        assert zone.modulus_m == pytest.approx(other.modulus_m, rel=AREA_RTOL)


def test_the_faces_inside_the_metal_are_cut_out_of_the_surface() -> None:
    mesh = _bar(CROSSED)
    surface = material_surface(mesh)
    a, b, c = (surface.triangles_m[:, k] for k in range(3))
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1).sum()
    # Above and below the crossing the faces of both arms lie in one plane: both copies stay.
    assert area == pytest.approx(_union(CROSSED).area_m2 + 2 * BAR_M**2, rel=SAME_RTOL)
    assert surface.cut_faces + surface.internal_faces > 0


@pytest.mark.parametrize("path", [CROSSED, ALONG], ids=["crossed", "along itself"])
def test_a_channel_that_runs_through_itself_cools_like_one_channel(path: Path) -> None:
    # The faces of one arm inside the other have no metal on either side. They counted as cooling
    # surface, which made the modulus too low.
    solid = t0.boxes_union_mesh([((-0.1, -0.15, -0.05), (0.25, 0.15, 0.05))])
    block = SurfaceMesh.from_arrays(solid.vertices, solid.faces)
    mesh, reference = (_joined(block, _inverted(channel)) for channel in (_bar(path), _union(path)))
    result, expected = (analyze_casting_model(m, BAR_M / 4) for m in (mesh, reference))
    assert expected.modulus.cooling_area_m2 == pytest.approx(reference.area_m2, rel=SAME_RTOL)
    assert result.modulus.cooling_area_m2 == pytest.approx(reference.area_m2, rel=AREA_RTOL)
    assert result.modulus.modulus_m == pytest.approx(expected.modulus.modulus_m, rel=AREA_RTOL)


def test_a_channel_that_crosses_itself_and_ends_on_itself() -> None:
    # The last arm crosses the first one and then ends on a side of the second. Both faces that
    # meet there are within the channel.
    path = (*ALONG[:-2], (-0.05, 0.05), (0.1 - BAR_M / 2, 0.05))
    solid = t0.boxes_union_mesh([((-0.1, -0.15, -0.05), (0.25, 0.15, 0.05))])
    block = SurfaceMesh.from_arrays(solid.vertices, solid.faces)
    channel = _bar(path)
    assert crossed_shells(channel, find_shells(channel)).all()
    mesh, reference = (_joined(block, _inverted(c)) for c in (channel, _union(path)))
    grid = generate_voxel_grid(mesh, BAR_M / 4).grid
    area_m2 = attribute_surface(grid, grid.mask, mesh).casting_area_m2
    assert area_m2 == pytest.approx(reference.area_m2, rel=AREA_RTOL)


def test_the_automatic_spacing_is_that_of_the_same_part_as_one_solid() -> None:
    # The faces inside the metal were taken for a thin wall, which made the grid too fine.
    spacing, expected = (
        generate_voxel_grid(mesh).grid.spacing_m for mesh in (_bar(CROSSED), _union(CROSSED))
    )
    assert spacing == pytest.approx(expected)


def test_too_few_surface_samples_give_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    mesh = _bar(CROSSED)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    assert coarse_samples_warning(attribute_surface(grid, grid.mask, mesh)) is None
    monkeypatch.setattr(sys.modules[attribute_surface.__module__], "MAX_SURFACE_SAMPLES", 300)
    assert coarse_samples_warning(attribute_surface(grid, grid.mask, mesh)) is not None


def test_a_bar_that_only_touches_itself_keeps_all_its_surface() -> None:
    mesh = _bar((*CROSSED[:-1], (0.1, BAR_M / 2)))
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    assert not crossed_shells(mesh, find_shells(mesh)).any()
    assert attribute_surface(grid, grid.mask, mesh).internal_area_m2 == 0.0


def test_the_deflection_of_the_import_reaches_a_surface_that_is_rebuilt() -> None:
    # Triangles that do not share vertices are joined to a new mesh, which has no import. Above
    # the thickness of the crossing, the deflection says that it is only the tessellation.
    whole = _bar(CROSSED)
    loose = SurfaceMesh.from_arrays(
        whole.triangles_m.reshape(-1, 3),
        np.arange(3 * len(whole.faces)).reshape(-1, 3),
        merge_vertices=False,
    )
    grid = generate_voxel_grid(whole, SPACING_M).grid
    for mesh in (whole, loose):
        internal = [
            attribute_surface(grid, grid.mask, _with_deflection(mesh, d)).internal_area_m2
            for d in (BAR_M / 100, BAR_M)
        ]
        # Two sides of each arm inside the other one, and the second copy above and below.
        assert internal[0] == pytest.approx(whole.area_m2 - _union(CROSSED).area_m2, rel=1e-2)
        assert internal[1] == 0.0


def test_the_deflection_of_the_import_reaches_the_solidification_domain() -> None:
    # The domain joins its metal bodies to one surface, which has no import of its own.
    bar = _bar(CROSSED)
    areas = []
    for deflection_m in (BAR_M / 100, BAR_M):
        body = DomainBody(
            "bar", MaterialCategory.CASTING, "alloy", _with_deflection(bar, deflection_m)
        )
        lattice = generate_voxel_grid(bar, SPACING_M).grid
        result = generate_material_domain(
            [body], lattice, sand_thickness_m=2 * SPACING_M, sand_material="sand"
        )
        (interface,) = result.interfaces
        areas.append(interface.surface_area_m2)
    assert areas[0] == pytest.approx(_union(CROSSED).area_m2, rel=AREA_RTOL)
    assert areas[1] == pytest.approx(bar.area_m2, rel=SAME_RTOL)


def test_the_largest_deflection_of_the_metal_bodies_holds_for_the_solidification_domain() -> None:
    # A riser from a finer import stands apart from the bar. The crossing of the bar is still within
    # the deflection of its own import.
    bar = _bar(CROSSED)
    low = bar.bounds_m[1] + 4 * SPACING_M
    side_m = 4 * SPACING_M
    box = t0.boxes_union_mesh([(tuple(low.tolist()), tuple((low + side_m).tolist()))])
    cube = SurfaceMesh.from_arrays(box.vertices, box.faces)
    bodies = [
        DomainBody("bar", MaterialCategory.CASTING, "alloy", _with_deflection(bar, BAR_M)),
        DomainBody("riser", MaterialCategory.RISER, "alloy", _with_deflection(cube, BAR_M / 100)),
    ]
    lattice = generate_voxel_grid(bar, SPACING_M).grid
    result = generate_material_domain(
        bodies, lattice, sand_thickness_m=2 * SPACING_M, sand_material="sand"
    )
    area_m2 = sum(interface.surface_area_m2 or 0.0 for interface in result.interfaces)
    assert area_m2 == pytest.approx(bar.area_m2 + 6 * side_m**2, rel=SAME_RTOL)


def _twisted_bar() -> SurfaceMesh:
    """A straight bar whose far end is mirrored: its last arm runs through itself in the middle, and
    behind that it is inside out. The arm is short, so that the metal before the crossing ends in
    an edge of 53 degrees: below 45 degrees it is a thin section, also in a sound casting."""
    bar = _bar(((0.0, 0.0), (0.06, 0.0), (0.12, 0.0), (0.16, 0.0)))
    corners = bar.vertices_m.copy()
    corners[corners[:, 0] == corners[:, 0].max(), 1] *= -1.0
    return SurfaceMesh.from_arrays(corners, bar.faces)


def _block_with_crossing_voids() -> SurfaceMesh:
    """A block with two channels that cross, each a void of its own."""
    boxes: list[t0.Box] = [
        ((-0.05, -0.05, -0.03), (0.05, 0.05, 0.03)),
        ((-0.03, -0.01, -0.01), (0.03, 0.01, 0.01)),
        ((-0.01, -0.03, -0.012), (0.01, 0.03, 0.012)),
    ]
    solids = [t0.boxes_union_mesh([box]) for box in boxes]
    block, *voids = (SurfaceMesh.from_arrays(solid.vertices, solid.faces) for solid in solids)
    return _joined(block, *(_inverted(void) for void in voids))


def _block_with_a_void_that_reaches_out() -> SurfaceMesh:
    boxes: list[t0.Box] = [
        ((-0.05, -0.05, -0.03), (0.05, 0.05, 0.03)),
        ((-0.03, -0.01, -0.01), (0.08, 0.01, 0.01)),
    ]
    solids = [t0.boxes_union_mesh([box]) for box in boxes]
    block, void = (SurfaceMesh.from_arrays(solid.vertices, solid.faces) for solid in solids)
    return _joined(block, _inverted(void))


def _boxes(*boxes: t0.Box) -> list[SurfaceMesh]:
    solids = [t0.boxes_union_mesh([box]) for box in boxes]
    return [SurfaceMesh.from_arrays(solid.vertices, solid.faces) for solid in solids]


def _block_and_riser_in_two_voids() -> SurfaceMesh:
    """A block and a riser base that reaches into it, with two voids that overlap across the end of
    the riser. That end has metal on neither side where both voids are."""
    block, riser, *voids = _boxes(
        ((-0.05, -0.05, -0.03), (0.05, 0.05, 0.03)),
        ((-0.03, -0.03, 0.0), (0.03, 0.03, 0.08)),
        ((-0.02, -0.02, -0.012), (0.02, 0.02, 0.012)),
        ((-0.018, -0.022, -0.010), (0.022, 0.018, 0.014)),
    )
    return _joined(block, riser, *(_inverted(void) for void in voids))


def _quantities(result: CastingModelAnalysis) -> set[str | None]:
    return {warning.quantity for warning in (*result.analysis.warnings, *result.modulus.warnings)}


@pytest.mark.parametrize(
    ("make", "warned"),
    [
        (_twisted_bar, True),
        (_block_with_a_void_that_reaches_out, True),
        (_block_and_riser_in_two_voids, True),
        # The surface of one void inside another is internal surface, which no warning is about.
        (_block_with_crossing_voids, False),
    ],
)
def test_surface_without_metal_on_either_side_asks_for_no_finer_spacing(
    make: Callable[[], SurfaceMesh], warned: bool
) -> None:
    # The automatic spacing went to the limit of 100 million cells (issue #2751).
    mesh = make()
    automatic = analyze_casting_model(mesh)
    assert automatic.analysis.grid.mask.size <= ANALYSIS_GRID_CELLS
    assert automatic.analysis.generated is not None
    assert all(math.prod(p.shape) < 1_000_000 for p in automatic.analysis.generated.estimate_passes)
    assert automatic.analysis.thinnest_wall_m is not None
    for result in (automatic, analyze_casting_model(mesh, SPACING_M)):
        quantities = _quantities(result)
        assert UNRESOLVED_SURFACE_QUANTITY not in quantities
        assert MODULUS_UNATTRIBUTED_SURFACE_QUANTITY not in quantities
        assert (MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY in quantities) is warned
        warnings = (*result.analysis.warnings, *result.modulus.warnings)
        assert not any("finer voxel spacing" in warning.message for warning in warnings)


def test_a_lost_wall_beside_an_inside_out_part_still_asks_for_a_finer_spacing() -> None:
    # A fin of 0.5 mm between two layers of voxel centers, on the sound end of the bar.
    solid = t0.boxes_union_mesh([((0.02, -0.05, 0.0002), (0.05, 0.0, 0.0007))])
    fin = SurfaceMesh.from_arrays(solid.vertices, solid.faces)
    result = analyze_casting_model(_joined(_twisted_bar(), fin), 0.004)
    quantities = _quantities(result)
    assert UNRESOLVED_SURFACE_QUANTITY in quantities
    assert MODULUS_UNATTRIBUTED_SURFACE_QUANTITY in quantities


def test_a_large_inside_out_part_does_not_hide_a_wall_missing_from_a_small_zone() -> None:
    # The bar runs through itself on the short middle part, and the long last part is inside out.
    bar = _bar(((0.0, 0.0), (0.5, 0.0), (0.54, 0.0), (0.98, 0.0)))
    corners = bar.vertices_m.copy()
    corners[corners[:, 0] > 0.52, 1] *= -1.0
    long_bar = SurfaceMesh.from_arrays(corners, bar.faces)
    block, fin = (
        SurfaceMesh.from_arrays(solid.vertices, solid.faces)
        for solid in (
            t0.boxes_union_mesh([((-0.06, -0.012, -0.012), (-0.036, 0.012, 0.012))]),
            t0.boxes_union_mesh([((-0.055, 0.011, 0.0002), (-0.041, 0.022, 0.0007))]),
        )
    )
    mesh = _joined(long_bar, block, fin)
    casting = analyze_casting_model(mesh, 0.004)
    zones = analyze_hot_spots(casting, mesh).zones
    smallest = min(zones, key=lambda zone: zone.volume_m3)
    quantities = {warning.quantity for warning in smallest.warnings}
    assert MODULUS_UNATTRIBUTED_SURFACE_QUANTITY in quantities


def test_a_large_inside_out_part_does_not_hide_a_lost_wall_from_the_fill_check() -> None:
    # The lost fin is 1.2 % of the surface with metal, and half of that of the whole surface.
    bar = _bar(((0.0, 0.0), (0.5, 0.0), (0.54, 0.0), (0.98, 0.0)))
    corners = bar.vertices_m.copy()
    corners[corners[:, 0] > 0.52, 1] *= -1.0
    long_bar = SurfaceMesh.from_arrays(corners, bar.faces)
    solid = t0.boxes_union_mesh([((0.1, -0.022, 0.0002), (0.13, 0.0, 0.0007))])
    fin = SurfaceMesh.from_arrays(solid.vertices, solid.faces)
    result = analyze_casting_model(_joined(long_bar, fin), 0.004)
    assert UNRESOLVED_SURFACE_QUANTITY in _quantities(result)


def test_lost_surface_and_surface_without_metal_each_have_a_warning_with_their_share() -> None:
    solid = t0.boxes_union_mesh(
        [((-0.05, -0.05, -0.03), (0.05, 0.05, 0.03)), ((-0.03, 0.05, 0.0002), (0.0, 0.066, 0.0007))]
    )
    (void,) = _boxes(((-0.03, -0.01, -0.01), (0.09, 0.01, 0.01)))
    mesh = _joined(SurfaceMesh.from_arrays(solid.vertices, solid.faces), _inverted(void))
    modulus = analyze_casting_model(mesh, 0.004).modulus
    warnings = {warning.quantity: warning for warning in modulus.warnings}
    assert MODULUS_UNATTRIBUTED_SURFACE_QUANTITY not in warnings
    walls = warnings[MODULUS_UNRESOLVED_WALLS_QUANTITY]
    bare = warnings[MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY]
    assert bare.value is not None
    assert modulus.modulus_m is not None
    # The fin, 30 mm wide and 16 mm long, without the 4 mm that lie within a voxel of the block, is
    # in the cooling area; the 40 mm of the void in the air are not.
    fin_m2 = 2 * 0.03 * 0.012 + 0.0005 * (0.03 + 2 * 0.012)
    void_m2 = 4 * 0.04 * 0.02 + 0.02**2
    percent = re.search(r"([0-9.]+)% of its cooling surface is on walls", walls.message)
    assert percent is not None
    share = float(percent[1]) / 100.0
    assert share == pytest.approx(fin_m2 / modulus.cooling_area_m2, rel=0.1)
    assert modulus.unattributed_area_m2 == pytest.approx(void_m2, rel=0.2)
    total_m2 = modulus.cooling_area_m2 + modulus.unattributed_area_m2
    assert bare.value == pytest.approx(void_m2 / total_m2, rel=0.2)


def test_a_sound_body_in_an_inside_out_part_does_not_refine_the_grid() -> None:
    # The metal of the small block and the part turned inside out cancel: no grid has metal there.
    bar = _twisted_bar()
    end = bar.triangles_m[np.all(bar.triangles_m[:, :, 0] == bar.vertices_m[:, 0].max(), axis=1)]
    x, y, z = (float(c) for c in end.reshape(-1, 3).mean(axis=0))
    half = 0.2 * BAR_M
    low, high = (x - 0.015, y - half, z - half), (x - 0.005, y + half, z + half)
    block = t0.boxes_union_mesh([(low, high)])
    mesh = _joined(bar, SurfaceMesh.from_arrays(block.vertices, block.faces))
    structure = find_shells(mesh)
    boundary = MaterialBoundary(mesh, structure, self_crossing=crossed_shells(mesh, structure))
    faces = np.arange(len(bar.faces), len(mesh.faces))
    assert not boundary.has_material(mesh.triangles_m[faces].mean(axis=1), faces).any()
    generated = generate_voxel_grid(mesh, max_cells=100_000)
    assert generated.fill_check is not None
    assert generated.fill_check.unresolved_surface_fraction <= UNRESOLVED_SURFACE_TOLERANCE


def test_a_point_on_an_edge_of_a_sound_body_has_metal() -> None:
    # Its test points lie in the plane of the face beyond the edge, where a ray can miss the metal.
    mesh = _block_with_crossing_voids()
    structure = find_shells(mesh)
    boundary = MaterialBoundary(mesh, structure, self_crossing=crossed_shells(mesh, structure))
    corners = mesh.triangles_m
    middles = (corners + np.roll(corners, 1, axis=1)) / 2
    faces = np.repeat(np.arange(len(corners)), 3)
    block = faces < 12
    assert structure.shells[structure.face_shell[0]].role is ShellRole.BODY
    assert boundary.has_material(middles.reshape(-1, 3)[block], faces[block]).all()


def test_only_the_inside_out_part_has_no_metal_on_either_side() -> None:
    mesh = _twisted_bar()
    structure = find_shells(mesh)
    boundary = MaterialBoundary(mesh, structure, self_crossing=crossed_shells(mesh, structure))
    faces = np.arange(len(mesh.faces))
    end = mesh.vertices_m[:, 0].max()
    corners = mesh.triangles_m
    start_side = np.all(corners[:, :, 0] < 0.13, axis=1)
    far_end = np.all(corners[:, :, 0] == end, axis=1)
    found = boundary.has_material(corners.mean(axis=1), faces)
    assert found[start_side].all()
    assert far_end.any()
    assert not found[far_end].any()


def test_the_area_without_metal_is_part_of_the_area_left_out() -> None:
    mesh = _twisted_bar()
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    areas = attribute_surface(grid, grid.mask, mesh)
    # The sides of the last arm, 40 mm long, behind its middle, and the far end.
    assert areas.unattributed_without_metal_m2 == areas.unattributed_area_m2
    assert areas.unattributed_without_metal_m2 > UNRESOLVED_SURFACE_TOLERANCE * mesh.area_m2
    sound = _bar(CROSSED)
    grid = generate_voxel_grid(sound, SPACING_M).grid
    assert attribute_surface(grid, grid.mask, sound).unattributed_without_metal_m2 == 0.0
