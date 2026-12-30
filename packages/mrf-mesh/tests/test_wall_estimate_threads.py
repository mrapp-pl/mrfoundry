"""The distance transform of the thinnest-wall estimate runs on one thread (issue #1993)."""

from typing import Any

import edt
import numpy as np
import pytest

from mrfoundry.geometry import t0
from mrfoundry.mesh import VoxelGrid, estimate_thinnest_wall, generate_voxel_grid
from mrfoundry.mesh.resolution import EDT_THREADS

THREADS = [1, 2, 4]


@pytest.fixture
def edt_threads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The ``parallel`` argument of every call of ``edt.edt``, which still runs."""
    seen: list[int] = []
    transform = edt.edt

    def recorded(*args: Any, parallel: int, **kwargs: Any) -> Any:
        seen.append(parallel)
        return transform(*args, parallel=parallel, **kwargs)

    monkeypatch.setattr(edt, "edt", recorded)
    return seen


def test_the_rule_is_one_thread() -> None:
    assert EDT_THREADS == 1


@pytest.mark.parametrize("parallel", THREADS)
@pytest.mark.parametrize("shape", [(40, 40, 3), (3, 40, 40), (16, 16, 16)], ids=str)
def test_the_wall_estimate_hands_edt_one_thread(
    shape: tuple[int, int, int], parallel: int, edt_threads: list[int]
) -> None:
    mask = np.zeros(shape, dtype=bool)
    mask[1:-1, 1:-1, 1:-1] = True
    grid = VoxelGrid(mask, (0.0, 0.0, 0.0), (1e-3, 1e-3, 1e-3))
    estimate = estimate_thinnest_wall(grid, parallel=parallel)
    assert edt_threads == [1]
    assert estimate is not None
    assert estimate == estimate_thinnest_wall(grid)


@pytest.mark.parametrize("parallel", THREADS)
def test_grid_generation_hands_edt_one_thread(parallel: int, edt_threads: list[int]) -> None:
    mesh = t0.cube(0.02).mesh
    generated = generate_voxel_grid(mesh, parallel=parallel)
    assert edt_threads
    assert set(edt_threads) == {1}
    expected = generate_voxel_grid(mesh)
    np.testing.assert_array_equal(generated.grid.mask, expected.grid.mask)
    assert generated.to_provenance() == expected.to_provenance()
