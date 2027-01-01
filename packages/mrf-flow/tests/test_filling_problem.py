"""What a filling problem accepts. All material values are fictitious."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest

from mrfoundry.flow import FillingProblem


def _inputs(**changes: Any) -> dict[str, Any]:
    open_cells = np.ones((3, 2, 4), dtype=bool)
    open_cells[:, :, 0] = False
    inlets = np.zeros_like(open_cells)
    inlets[1, 1, 0] = True
    inputs = {
        "voxel_size_m": 0.003,
        "open_cells": open_cells,
        "density_kg_per_m3": 7000.0,
        "gravity_m_per_s2": (0.0, 0.0, -10.0),
        "inlet_cells": inlets,
        "inlet_velocity_m_per_s": (0.0, 0.0, 0.5),
    }
    return inputs | changes


def test_arrays_are_copies_that_cannot_change() -> None:
    inputs = _inputs()
    problem = FillingProblem(**inputs)
    inputs["open_cells"][:] = False
    assert problem.open_cells.sum() == 18
    assert problem.initial_fill is not None
    with pytest.raises(ValueError, match="read-only"):
        problem.initial_fill[0, 0, 1] = 1.0


FULL = np.ones((3, 2, 4))


@pytest.mark.parametrize(
    ("changes", "error", "message"),
    [
        ({"voxel_size_m": 0.0}, ValueError, "voxel_size_m must be positive"),
        ({"voxel_size_m": True}, TypeError, "voxel_size_m must be a real number"),
        ({"density_kg_per_m3": math.nan}, ValueError, "density_kg_per_m3 must be positive"),
        ({"gravity_m_per_s2": (0.0, -10.0)}, ValueError, "three components"),
        ({"gravity_m_per_s2": (0.0, 0.0, math.inf)}, ValueError, "gravity_m_per_s2 must be finite"),
        ({"inlet_stop_time_s": -1.0}, ValueError, "must not be negative"),
        ({"inlet_stop_time_s": math.nan}, ValueError, "must not be negative"),
        ({"open_cells": np.ones((3, 2, 4))}, TypeError, "array of bool"),
        ({"open_cells": np.ones((3, 2), dtype=bool)}, ValueError, "three axes"),
        ({"open_cells": np.zeros((3, 2, 4), dtype=bool)}, ValueError, "nothing to fill"),
        ({"inlet_cells": np.ones((3, 2, 4), dtype=bool)}, ValueError, "open and an inlet"),
        ({"inlet_cells": np.ones((3, 2, 5), dtype=bool)}, ValueError, "has the shape"),
        ({"initial_fill": FULL}, ValueError, "not open"),
        ({"initial_fill": 1.5 * FULL}, ValueError, "from 0 to 1"),
        ({"initial_fill": math.nan * FULL}, ValueError, "from 0 to 1"),
        ({"initial_fill": FULL > 0}, TypeError, "real numbers"),
        ({"initial_fill": np.ones(3)}, ValueError, "has the shape"),
        ({"inlet_velocity_m_per_s": (0.0, 0.0, -0.5)}, ValueError, "into an inlet"),
        ({"inlet_velocity_m_per_s": (0.5, 0.0, 0.0)}, ValueError, "no inlet cell delivers"),
    ],
)
def test_refused_inputs(changes: dict[str, Any], error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        FillingProblem(**_inputs(**changes))
