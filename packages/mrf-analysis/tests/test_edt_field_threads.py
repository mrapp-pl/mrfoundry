"""The distance transform of ``distance_field_m`` runs on one thread (issue #1993)."""

from typing import Any

import edt
import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.mesh import VoxelGrid


@pytest.mark.parametrize("parallel", [1, 2, 4])
@pytest.mark.parametrize("shape", [(40, 40, 3), (3, 40, 40), (17, 18, 19)], ids=str)
def test_edt_gets_one_thread_and_the_values_do_not_depend_on_parallel(
    shape: tuple[int, int, int], parallel: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[int] = []
    transform = edt.edt

    def recorded(*args: Any, parallel: int, **kwargs: Any) -> Any:
        seen.append(parallel)
        return transform(*args, parallel=parallel, **kwargs)

    # An irregular solid: about one voxel in ten is empty.
    mask = np.random.default_rng(1993).random(shape) > 0.1
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(1e-3, 1.5e-3, 2e-3))
    # What the transform gave on this number of threads before the rule.
    expected = transform(
        mask.copy(), anisotropy=grid.spacing_m, black_border=True, parallel=parallel
    )
    monkeypatch.setattr(edt, "edt", recorded)
    field = distance_field_m(grid, parallel=parallel)
    assert seen == [1]
    np.testing.assert_array_equal(field.values_m, expected.astype(np.float64))
