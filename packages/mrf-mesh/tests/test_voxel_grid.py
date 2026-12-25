"""Tests of the VoxelGrid type: immutability, provenance and reproducibility."""

import dataclasses
import json
import math
from typing import Any

import numpy as np
import pytest

from mrfoundry.geometry import t0
from mrfoundry.mesh import (
    GENERATOR_NAME,
    GENERATOR_VERSION,
    Alignment,
    PlanePlacement,
    ReferencePlane,
    VoxelGrid,
    checked_total_volume_m3,
    generate_voxel_grid,
    layout_voxel_grid,
)


def _small_grid() -> VoxelGrid:
    mask = np.zeros((4, 3, 2), dtype=bool)
    mask[1:3, 1, :] = True
    return VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(0.1, 0.2, 0.3))


def test_grid_is_immutable() -> None:
    source = np.ones((2, 2, 2), dtype=bool)
    grid = VoxelGrid(mask=source, origin_m=0.0, spacing_m=0.5)  # type: ignore[arg-type]
    source[0, 0, 0] = False  # the grid keeps its own copy
    assert grid.mask.all()
    with pytest.raises(ValueError, match="read-only"):
        grid.mask[0, 0, 0] = False
    with pytest.raises(AttributeError):
        grid.spacing_m = (1.0, 1.0, 1.0)  # type: ignore[misc]
    assert grid.origin_m == (0.0, 0.0, 0.0)
    assert grid.spacing_m == (0.5, 0.5, 0.5)


def test_grid_properties() -> None:
    grid = _small_grid()
    assert grid.shape == (4, 3, 2)
    assert grid.cell_count == 24
    assert grid.inside_count == 4
    assert grid.voxel_volume_m3 == pytest.approx(0.006)
    assert grid.volume_m3 == pytest.approx(0.024)
    assert grid.max_spacing_m == pytest.approx(0.3)
    np.testing.assert_allclose(grid.centers_m(1), [0.1, 0.3, 0.5])
    assert grid.padding_voxels == 0


def test_the_centers_follow_the_origin_and_the_spacing_of_their_axis() -> None:
    grid = dataclasses.replace(_small_grid(), origin_m=(1.0, 2.0, 3.0))
    np.testing.assert_allclose(grid.centers_m(0), [1.05, 1.15, 1.25, 1.35])
    np.testing.assert_allclose(grid.centers_m(1), [2.1, 2.3, 2.5])
    np.testing.assert_allclose(grid.centers_m(2), [3.15, 3.45])


def test_an_integer_mask_is_stored_as_booleans() -> None:
    # The outside voxels are ~mask, which is -1 or -2, never 0, on an integer mask.
    numbers = _small_grid().mask.astype(np.int64)
    grid = dataclasses.replace(_small_grid(), mask=numbers)  # type: ignore[arg-type]
    assert grid.mask.dtype == np.bool_
    assert np.count_nonzero(~grid.mask) == 20


def test_grid_rejects_invalid_input() -> None:
    with pytest.raises(ValueError, match="3-D"):
        VoxelGrid(mask=np.ones((2, 2), dtype=bool), origin_m=(0, 0, 0), spacing_m=(1, 1, 1))
    with pytest.raises(ValueError, match="empty"):
        VoxelGrid(mask=np.ones((0, 2, 2), dtype=bool), origin_m=(0, 0, 0), spacing_m=(1, 1, 1))
    with pytest.raises(ValueError, match="positive"):
        VoxelGrid(mask=np.ones((1, 1, 1), dtype=bool), origin_m=(0, 0, 0), spacing_m=(1, 0, 1))
    with pytest.raises(ValueError, match="finite"):
        VoxelGrid(
            mask=np.ones((1, 1, 1), dtype=bool),
            origin_m=(0, float("inf"), 0),
            spacing_m=(1, 1, 1),
        )
    with pytest.raises(ValueError, match="padding_voxels must not be negative"):
        dataclasses.replace(_small_grid(), padding_voxels=-1)


def test_a_mask_of_another_shape_than_the_layout_is_refused() -> None:
    layout = layout_voxel_grid(((0.0,) * 3, (0.4, 0.3, 0.2)), 0.1, Alignment.none())
    VoxelGrid.from_layout(layout, np.ones(layout.shape, dtype=bool))
    with pytest.raises(ValueError, match="does not match layout"):
        VoxelGrid.from_layout(layout, np.ones(layout.shape[::-1], dtype=bool))


@pytest.mark.parametrize("spacing", [1e-120, 2e-108, 1e-106, 1e120])
def test_grid_rejects_a_spacing_whose_cell_volume_is_not_finite_and_positive(
    spacing: float,
) -> None:
    """A finite positive spacing whose product underflows or overflows raises (#1586).

    Without the check, a spacing of 1e-120 m gave a voxel volume of 0.0 and one of
    1e120 m an infinite one, a silent wrong result. A spacing of 2e-108 m or 1e-106 m
    gives a subnormal volume (below ``sys.float_info.min``), which gradual underflow
    has already made wrong (by about 24 % for 2e-108 m), so it is rejected as well.
    """
    with pytest.raises(ValueError, match="finite positive cell volume"):
        VoxelGrid(mask=np.ones((2, 2, 2), dtype=bool), origin_m=(0, 0, 0), spacing_m=spacing)  # type: ignore[arg-type]


def test_grid_accepts_an_extreme_spacing_whose_cell_volume_is_finite_and_positive() -> None:
    """The cell volume check rejects only a volume that is 0 or not finite."""
    small = VoxelGrid(
        mask=np.ones((1, 1, 1), dtype=bool), origin_m=(0, 0, 0), spacing_m=(1e-100,) * 3
    )
    large = VoxelGrid(
        mask=np.ones((1, 1, 1), dtype=bool), origin_m=(0, 0, 0), spacing_m=(1e100,) * 3
    )
    assert small.voxel_volume_m3 > 0.0
    assert math.isfinite(large.voxel_volume_m3)


def test_grid_volume_that_overflows_raises() -> None:
    """A total volume that overflows to inf raises, though the cell volume is finite (#1595).

    A spacing of 1e102 m gives a finite cell volume of 1e306 m^3, but 512 of them overflow:
    without the check, ``volume_m3`` was inf, a silent wrong result.
    """
    grid = VoxelGrid(
        mask=np.ones((8, 8, 8), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(1e102,) * 3
    )
    assert math.isfinite(grid.voxel_volume_m3)
    with pytest.raises(ValueError, match="volume_m3 must be finite"):
        _ = grid.volume_m3


def test_grid_volume_just_below_the_overflow_is_kept() -> None:
    """The total volume check rejects only a volume that is not finite."""
    mask = np.zeros((8, 8, 8), dtype=bool)
    mask.ravel()[:179] = True  # 179 * 1e306 m^3 = 1.79e308 m^3, below the largest float
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(1e102,) * 3)
    assert grid.volume_m3 == 179 * grid.voxel_volume_m3


@pytest.mark.parametrize(
    "spacing_m", [(0.1, 0.2, 0.3), (1e-3, 1e-3, 1e-3), (1e-100,) * 3, (1e100,) * 3]
)
def test_grid_volume_of_a_valid_layout_is_unchanged(spacing_m: tuple[float, float, float]) -> None:
    """A valid layout gives the same total volume, bit for bit, as before the check."""
    mask = np.zeros((4, 3, 2), dtype=bool)
    mask[1:3, 1, :] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=spacing_m)
    assert grid.volume_m3 == grid.inside_count * math.prod(spacing_m)


def test_checked_total_volume_matches_the_grid_volume() -> None:
    """The public total volume check raises the message of the grid volume (#1600).

    The analyses that count the voxels of a region themselves use it, so that their volumes
    fail in the same way as :attr:`VoxelGrid.volume_m3`.
    """
    grid = VoxelGrid(
        mask=np.ones((8, 8, 8), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(1e102,) * 3
    )
    with pytest.raises(ValueError, match="volume_m3 must be finite") as from_grid:
        _ = grid.volume_m3
    with pytest.raises(ValueError, match=r"^volume_m3 must be finite") as checked:
        checked_total_volume_m3(grid.inside_count, grid.voxel_volume_m3)
    assert str(checked.value) == str(from_grid.value)
    with pytest.raises(ValueError, match=r"^zone_volume_m3 must be finite"):
        checked_total_volume_m3(512.0, grid.voxel_volume_m3, "zone_volume_m3")


@pytest.mark.parametrize(
    ("cells", "cell_volume_m3"), [(0, 1e306), (179, 1e306), (24, 6e-3), (3.0, 1e-300), (3, 0.0)]
)
def test_checked_total_volume_of_a_finite_total_is_unchanged(
    cells: float, cell_volume_m3: float
) -> None:
    """A finite total is the product of the cells and the cell volume, bit for bit."""
    assert checked_total_volume_m3(cells, cell_volume_m3) == cells * cell_volume_m3


@pytest.mark.parametrize(
    ("cells", "cell_volume_m3"), [(-3, 2.0), (-0.5, 2.0), (math.nan, 2.0), (3, -2.0)]
)
def test_checked_total_volume_rejects_a_negative_input(cells: float, cell_volume_m3: float) -> None:
    """A negative or NaN cell count or cell volume is an error, not a volume (#1600)."""
    with pytest.raises(ValueError, match=r"^zone_volume_m3 needs a non-negative"):
        checked_total_volume_m3(cells, cell_volume_m3, "zone_volume_m3")


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(
    ("cells", "cell_volume_m3"),
    [
        pytest.param(np.int64(512), 1e306, id="numpy-int"),
        pytest.param(512, np.float64(1e306), id="numpy-float"),
        pytest.param(10**400, 1.0, id="huge-int"),
        pytest.param(math.inf, 1.0, id="inf"),
    ],
)
def test_checked_total_volume_of_any_number_type_raises_the_same_error(
    cells: float, cell_volume_m3: float
) -> None:
    """A NumPy number or a Python int too large for float64 gives the same ValueError (#1600).

    The count and the cell volume are converted to float first, so the overflow raises no
    NumPy warning, and the message shows plain floats.
    """
    with pytest.raises(ValueError, match=r"^volume_m3 must be finite, got inf m\^3 for") as raised:
        checked_total_volume_m3(cells, cell_volume_m3)
    assert "np." not in str(raised.value)


@pytest.mark.parametrize("cells", [np.int64(179), 2**53 + 1, 3**40])
def test_checked_total_volume_of_an_int_count_is_unchanged(cells: int) -> None:
    """An int count, of Python or NumPy, gives the product it gave before, bit for bit."""
    assert checked_total_volume_m3(cells, 6e-3) == float(cells * 6e-3)


def test_equality_and_hash() -> None:
    a, b = _small_grid(), _small_grid()
    assert a == b
    assert hash(a) == hash(b)
    assert a.mask_sha256 == b.mask_sha256
    changed = np.array(a.mask)
    changed[0, 0, 0] = True
    c = VoxelGrid(mask=changed, origin_m=a.origin_m, spacing_m=a.spacing_m)
    assert a != c
    assert a.same_layout(c)
    assert a.mask_sha256 != c.mask_sha256
    shifted = VoxelGrid(mask=a.mask, origin_m=(0.1, 0.0, 0.0), spacing_m=a.spacing_m)
    assert a != shifted
    assert not a.same_layout(shifted)
    assert a != "not a grid"


@pytest.mark.parametrize(
    ("change", "same_layout"),
    [
        ({"origin_m": (0.1, 0.0, 0.0)}, False),
        ({"spacing_m": (0.1, 0.2, 0.4)}, False),
        ({"mask": np.ones((4, 3, 3), dtype=bool)}, False),
        ({"alignment": Alignment.with_bounding_box()}, False),
        ({"padding_voxels": 1}, False),
        ({"mask": np.ones((4, 3, 2), dtype=bool)}, True),
        ({"generator": "another"}, True),
        ({"generator_version": "0"}, True),
    ],
    ids=lambda v: next(iter(v)) if isinstance(v, dict) else "",
)
def test_every_field_counts_in_the_comparison(change: dict[str, Any], same_layout: bool) -> None:
    grid = _small_grid()
    other = dataclasses.replace(grid, **change)
    assert grid.same_layout(other) is same_layout
    assert grid != other


PARTING = ReferencePlane("parting_plane", "z", 0.0013, PlanePlacement.VOXEL_FACES)


@pytest.mark.parametrize(
    ("spacing_m", "alignment"),
    [
        (None, Alignment.with_bounding_box()),
        (0.004, Alignment.none()),
        ((0.004, 0.005, 0.003), Alignment.with_bounding_box()),
        (0.004, Alignment.reference_planes(PARTING)),
    ],
    ids=["auto-bbox", "explicit-none", "anisotropic-bbox", "explicit-plane"],
)
def test_same_input_gives_identical_grid_and_provenance(
    spacing_m: float | tuple[float, float, float] | None, alignment: Alignment
) -> None:
    """Reproducibility (ADR 0007): same input and parameters, same grid and provenance."""
    first = generate_voxel_grid(
        t0.t_junction(0.02, 0.12, 0.08, 0.1).mesh, spacing_m, alignment=alignment
    )
    second = generate_voxel_grid(
        t0.t_junction(0.02, 0.12, 0.08, 0.1).mesh, spacing_m, alignment=alignment
    )
    assert first.grid == second.grid
    assert first.to_provenance() == second.to_provenance()
    text = json.dumps(first.to_provenance(), sort_keys=True, allow_nan=False)
    assert json.loads(text) == first.to_provenance()


def test_provenance_records_the_grid_parameters() -> None:
    generated = generate_voxel_grid(
        t0.cube(0.1).mesh,
        0.01,
        alignment=Alignment.with_bounding_box(ReferencePlane("mid_plane", "z", 0.0)),
    )
    provenance = generated.to_provenance()
    grid = generated.grid
    assert provenance["kind"] == "voxel_grid"
    assert provenance["generator"]["name"] == GENERATOR_NAME
    assert provenance["generator"]["version"] == GENERATOR_VERSION
    assert provenance["generator"]["package"] == "mrf-mesh"
    assert provenance["origin_m"] == list(grid.origin_m)
    assert provenance["spacing_m"] == list(grid.spacing_m)
    assert provenance["shape"] == list(grid.shape)
    assert provenance["padding_voxels"] == 1
    assert provenance["alignment"]["kind"] == "bounding_box+reference_planes"
    assert provenance["inside_cells"] == grid.inside_count
    assert provenance["mask_sha256"] == grid.mask_sha256
    assert provenance["generation"]["spacing_mode"] == "explicit"
    assert provenance["generation"]["requested_spacing_m"] == [0.01, 0.01, 0.01]
    assert provenance["generation"]["warnings"] == []


def test_different_parameters_give_different_provenance() -> None:
    mesh = t0.cube(0.1).mesh
    base = generate_voxel_grid(mesh, 0.01).to_provenance()
    assert generate_voxel_grid(mesh, 0.011).to_provenance() != base
    assert (
        generate_voxel_grid(
            mesh, 0.01, alignment=Alignment.reference_planes(PARTING)
        ).to_provenance()["alignment"]
        != base["alignment"]
    )
