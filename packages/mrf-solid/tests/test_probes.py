"""A thermocouple on a cell face, a cell center or a side of the box (#2493).

The place of such a point must not depend on floating point rounding: the same point of the same
model gives the same cells, wherever the origin of the grid is. All materials are fictitious.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import Thermocouple
from mrfoundry.solid.probes import (
    THERMOCOUPLE_CONTACT_QUANTITY,
    THERMOCOUPLE_NEAR_CONTACT_QUANTITY,
    Probe,
    locate_probe,
    placement_warnings,
)

METAL, RISER, SAND, CHILL = 1, 2, 3, 4
TABLE = MaterialTable(
    (
        MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(RISER, "fictitious_alloy", MaterialCategory.RISER),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
        MaterialEntry(CHILL, "fictitious_chill", MaterialCategory.CHILL),
    )
)
H = 0.01


def domain(ids: object, origin_m: float = 0.0, spacing_m: float = H) -> MaterialDomain:
    return MaterialDomain(np.asarray(ids, dtype=np.uint8), (origin_m,) * 3, (spacing_m,) * 3, TABLE)


def row(*ids: int, origin_m: float = 0.0, spacing_m: float = H) -> MaterialDomain:
    """Cells along x, each the same over 3 x 3 cells."""
    return domain(np.tile(np.array(ids)[:, None, None], (1, 3, 3)), origin_m, spacing_m)


def at(grid: MaterialDomain, x: float, y: float = 1.5, z: float = 1.5) -> Probe:
    """The probe at a point given in cells from the origin of the grid."""
    # Rounded like a number that a person types in: to 1e-10 m.
    position = [
        round(o + n * h, 10)
        for o, n, h in zip(grid.origin_m, (x, y, z), grid.spacing_m, strict=True)
    ]
    return locate_probe(Thermocouple("a", (position[0], position[1], position[2])), grid)


def values(grid: MaterialDomain) -> NDArray[np.float64]:
    """A temperature field that tells every cell apart."""
    i, j, k = np.indices(grid.shape)
    return np.asarray(300.0 + 100.0 * i + 10.0 * j + 1.0 * k, dtype=np.float64)


@pytest.mark.parametrize("ends", [(SAND, SAND), (SAND, METAL), (METAL, SAND)])
def test_the_place_does_not_depend_on_the_origin_of_the_grid(ends: tuple[int, int]) -> None:
    rng = np.random.default_rng(2493)
    ids = (ends[0], SAND, METAL, METAL, METAL, SAND, ends[1])
    points = [0.0, 0.5, 1.5, 2.0, 2.5, 3.0, 3.5, 4.5, 5.0, 5.5, 7.0]
    reference = [at(row(*ids), x) for x in points]
    for _ in range(300):
        spacing_m = int(rng.integers(10, 100)) / 10_000
        grid = row(*ids, origin_m=int(rng.integers(-5000, 5000)) / 1000, spacing_m=spacing_m)
        for x, expected in zip(points, reference, strict=True):
            probe = at(grid, x)
            assert (probe.cell, probe.material) == (expected.cell, expected.material)
            assert probe.interpolated == expected.interpolated
            assert probe.other_materials == expected.other_materials
            value = expected.temperature_k(values(grid))
            assert probe.temperature_k(values(grid)) == pytest.approx(value, rel=1e-12)


def test_a_point_on_a_side_of_the_box_lies_in_the_last_cell() -> None:
    grid = row(METAL, METAL, METAL)
    for x, cell in ((0.0, 0), (3.0, 2)):
        for beyond in (0.0, 1e-7):
            probe = at(grid, x + math.copysign(beyond, x - 1.5))
            assert probe.cell == (cell, 1, 1)
            assert probe.interpolated
            assert probe.temperature_k(values(grid)) == pytest.approx(311.0 + 100.0 * cell)
    # The band of rounding is 32 float32 ulps of the largest coordinate, here about 1e-5 cells.
    for outside in (-1e-3, 3.001, 1e300, -1e308):
        with pytest.raises(ValueError, match="is outside the domain"):
            at(grid, outside)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_the_band_of_rounding_is_that_of_the_axis(axis: int) -> None:
    # The largest coordinate is 1 m, so the band is about 4e-6 m: 0.004 of a cell of 1 mm, but
    # only 0.0004 of one of 10 mm. A point 2e-5 m from the face lies on it along no axis.
    ids = np.full((2, 2, 2), SAND)
    np.moveaxis(ids, axis, 0)[0] = METAL
    spacing_m = [0.01, 0.01, 0.01]
    spacing_m[axis] = 0.001
    spacing = (spacing_m[0], spacing_m[1], spacing_m[2])
    grid = MaterialDomain(np.asarray(ids, dtype=np.uint8), (1.0, 1.0, 1.0), spacing, TABLE)
    for off_m, on_face in ((2e-6, True), (-2e-6, True), (2e-5, False), (-2e-5, False)):
        point = [1.0 + 0.4 * h for h in spacing_m]
        point[axis] = 1.001 + off_m
        probe = locate_probe(Thermocouple("a", (point[0], point[1], point[2])), grid)
        assert bool(probe.other_materials) == on_face
        point = [1.0 + 0.4 * h for h in spacing_m]
        wide = (axis + 1) % 3
        point[axis] = 1.0005
        point[wide] = 1.02 + 2e-5  # beyond the box by more than the band
        with pytest.raises(ValueError, match="is outside the domain"):
            locate_probe(Thermocouple("a", (point[0], point[1], point[2])), grid)


@pytest.mark.parametrize("ids", [(METAL, SAND), (SAND, METAL)])
def test_a_point_on_the_surface_of_the_metal_belongs_to_the_metal(ids: tuple[int, int]) -> None:
    grid = row(*ids)
    probe = at(grid, 1.0)
    assert probe.material == "fictitious_alloy"
    assert probe.other_materials == ("fictitious_sand",)
    assert not probe.interpolated
    assert probe.cell == (ids.index(METAL), 1, 1)
    assert probe.temperature_k(values(grid)) == values(grid)[probe.cell]
    # A little to either side there is no choice to make.
    for x, number in ((0.99, ids[0]), (1.01, ids[1])):
        beside = at(grid, x)
        assert beside.material == TABLE[number].material
        assert beside.other_materials == ()


def test_a_chill_comes_before_sand_and_after_metal() -> None:
    assert at(row(SAND, CHILL), 1.0).material == "fictitious_chill"
    assert at(row(CHILL, METAL), 1.0).material == "fictitious_alloy"


def test_casting_and_riser_are_no_contact() -> None:
    grid = row(METAL, RISER)
    probe = at(grid, 1.0)
    assert probe.interpolated
    assert probe.other_materials == ()
    assert probe.temperature_k(values(grid)) == pytest.approx(300.0 + 50.0 + 11.0)


def test_on_an_edge_the_cells_of_the_material_count_alike() -> None:
    # Metal in three of the four cells around the edge x = 1, y = 1: their mean, in every turn.
    for corner in itertools.product((0, 1), repeat=2):
        ids = np.full((2, 2, 1), METAL)
        ids[(*corner, 0)] = SAND
        grid = domain(ids)
        probe = at(grid, 1.0, 1.0, 0.5)
        assert probe.material == "fictitious_alloy"
        assert not probe.interpolated
        field = values(grid)
        assert probe.temperature_k(field) == pytest.approx(field[ids == METAL].mean())
        assert ids[probe.cell] == METAL


def test_a_point_on_an_open_surface_lies_in_the_metal() -> None:
    # ID 0 is outside the domain, as above an open riser.
    for ids in ((METAL, 0), (0, METAL)):
        probe = at(row(*ids), 1.0)
        assert probe.cell == (ids.index(METAL), 1, 1)
        assert probe.other_materials == ()
        with pytest.raises(ValueError, match="not in the domain"):
            at(row(*ids), 2.0 - 1.5 * ids.index(METAL))


def named(grid: MaterialDomain, *points: tuple[float, float, float]) -> dict[str, list[bool]]:
    """For each warning, which of the points it names."""
    probes = [
        locate_probe(
            Thermocouple(f"point {n}", (round(x * H, 10), round(y * H, 10), round(z * H, 10))),
            grid,
        )
        for n, (x, y, z) in enumerate(points)
    ]
    return {
        warning.quantity: [f"'point {n}'" in warning.message for n in range(len(points))]
        for warning in placement_warnings(probes)
    }


@pytest.mark.parametrize("ids", [(METAL, METAL, SAND, SAND), (SAND, SAND, METAL, METAL)])
def test_a_point_too_near_to_a_contact_to_interpolate_gives_a_warning(ids: tuple[int, ...]) -> None:
    # The contact is at x = 2, the next centers at 1.5 and 2.5.
    x = [1.4, 1.5, 1.6, 1.9, 2.0, 2.1, 2.4, 2.5, 2.6]
    found = named(row(*ids), *((a, 1.5, 1.5) for a in x))
    assert found == {
        THERMOCOUPLE_CONTACT_QUANTITY: [a == 2.0 for a in x],
        THERMOCOUPLE_NEAR_CONTACT_QUANTITY: [1.5 < a < 2.5 and a != 2.0 for a in x],
    }


def test_the_warnings_name_every_point_with_its_material() -> None:
    grid = row(METAL, METAL, SAND, SAND)
    places = {"p": 1.9, "q": 2.0, "r": 2.1, "s": 2.2}
    probes = [locate_probe(Thermocouple(n, (x * H, 0.015, 0.015)), grid) for n, x in places.items()]
    probes.append(locate_probe(Thermocouple("t", (0.02, 0.012, 0.012)), grid))
    on_contact, near = placement_warnings(probes)
    shows = "shows fictitious_alloy, not fictitious_sand"
    assert f": 'q' {shows}; 't' {shows}. " in on_contact.message
    listed = ": 'p' in fictitious_alloy; 'r' in fictitious_sand; 's' in fictitious_sand. "
    assert listed in near.message
    assert "In the sand beside the metal this can be hundreds of kelvin too low" in near.message
    # The test below checks that this advice is enough.
    assert "use voxels smaller than the distance to the other material or the open" in near.message
    assert "Do not compare these curves with measurements" in near.message
    assert "at least one voxel from the contact" in on_contact.message


def test_the_advice_of_the_warnings_is_enough_beside_an_edge_and_a_corner() -> None:
    # Metal beyond x = y (= z) = 2. Along the diagonal the centers around a point reach farther.
    rng = np.random.default_rng(2558)
    for axes in (2, 3):
        ids = np.full((4, 4, 4), SAND)
        ids[(slice(2, None),) * axes] = METAL
        grid = domain(ids)
        for _ in range(300):
            away = rng.uniform(0.0, 1.0, size=axes)
            away *= rng.uniform(1.001, 1.2) / np.linalg.norm(away)  # cells to the edge or corner
            if away.max() < 1.5:
                point = [2.0 - a for a in away] + [1.7] * (3 - axes)
                assert at(grid, *point).interpolated


def test_a_point_diagonal_to_another_material_or_near_an_open_surface_is_named() -> None:
    ids = np.full((3, 3, 3), SAND)
    ids[2, 2, :] = METAL
    near = THERMOCOUPLE_NEAR_CONTACT_QUANTITY
    assert named(domain(ids), (1.8, 1.8, 1.5), (1.8, 1.2, 1.5)) == {near: [True, False]}
    # ID 0 is outside the domain, as above an open riser. On its face there is no other material.
    assert named(row(METAL, METAL, 0), (1.8, 1.5, 1.5), (2.0, 1.5, 1.5), (1.2, 1.5, 1.5)) == {
        near: [True, True, False]
    }


def test_points_inside_one_material_or_at_a_side_of_the_box_give_no_warning() -> None:
    assert named(row(METAL, RISER, RISER), (0.0, 1.5, 1.5), (1.0, 1.5, 1.5), (2.9, 1.5, 1.5)) == {}
    assert placement_warnings([]) == []
