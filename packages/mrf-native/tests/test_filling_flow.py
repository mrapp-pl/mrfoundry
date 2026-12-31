"""Arguments of FillingFlow. Its results are tested in mrf-flow, against the reference solver."""

import re
from typing import Any

import numpy as np
import pytest

from mrfoundry.native import FillingFlow

NUMBERS: dict[str, float | int] = {
    "courant_number": 0.4,
    "max_transport_courant_number": 0.5,
    "wave_step_factor": 0.25,
    "solved_fill": 0.5,
    "capped_fill": 0.95,
    "almost_full": 0.99999,
    "almost_empty": 1e-6,
    "min_surface_distance": 1e-7,
    "max_surface_distance": 1.5,
    "drop_end_fill": 0.01,
    "rounding_fill": 1e-12,
    "smallest_way": 1e-30,
    "full_region_room": 1e-9,
    "extrapolated_layers": 3,
    "settle_passes": 8,
    "pressure_tolerance": 1e-10,
}


def _arguments(**changed: Any) -> dict[str, Any]:
    shape = (3, 2, 4)
    fill = np.zeros(shape)
    fill[0] = 1.0
    arguments: dict[str, Any] = {
        "open_cells": np.ones(shape, dtype=np.uint8),
        "inlet_cells": np.zeros(shape, dtype=np.uint8),
        "initial_fill": fill,
        "voxel_size_m": 0.01,
        "gravity_m_per_s2": (0.0, 0.0, -10.0),
        "inlet_velocity_m_per_s": (0.0, 0.0, 0.0),
        "inlet_stop_time_s": float("inf"),
        "numbers": NUMBERS,
    }
    return arguments | changed


def test_metal_spreads_and_keeps_its_volume() -> None:
    flow = FillingFlow(**_arguments())
    assert flow.progress()["steps"] == 0
    assert not flow.advance(0.2, max_steps=1)
    assert flow.progress()["steps"] == 1
    assert flow.advance(0.2, max_steps=10_000, threads=2)
    progress = flow.progress()
    assert progress["time_s"] == 0.2
    assert progress["full_time_s"] is None
    fill = flow.fill()
    assert fill.shape == (3, 2, 4)
    assert fill.sum() == pytest.approx(8.0, abs=1e-9)
    assert fill[2].sum() > 1.0
    assert flow.velocity_m_per_s().shape == (3, 2, 4, 3)
    assert flow.pressure_over_density_m2_per_s2().max() > 0.0


def test_arguments_are_copied() -> None:
    arguments = _arguments()
    flow = FillingFlow(**arguments)
    arguments["initial_fill"][:] = 0.0
    arguments["open_cells"][:] = 0
    assert flow.fill().sum() == 8.0
    flow.fill()[:] = 5.0
    assert flow.fill().max() == 1.0


@pytest.mark.parametrize(
    ("changed", "error", "message"),
    [
        ({"open_cells": np.ones((3, 2, 4))}, TypeError, "open_cells must have the dtype uint8"),
        ({"open_cells": np.ones((3, 2), np.uint8)}, ValueError, "three dimensions"),
        ({"open_cells": np.ones((3, 2, 8), np.uint8)[:, :, ::2]}, ValueError, "C-contiguous"),
        ({"open_cells": np.ones((3, 2, 5), np.uint8)}, ValueError, "same shape"),
        ({"inlet_cells": np.ones((3, 2, 4), np.uint8)}, ValueError, "open and an inlet"),
        ({"initial_fill": np.full((3, 2, 4), 1.5)}, ValueError, "from 0 to 1"),
        ({"initial_fill": np.full((3, 2, 4), np.nan)}, ValueError, "from 0 to 1"),
        ({"voxel_size_m": 0.0}, ValueError, "voxel_size_m"),
        ({"gravity_m_per_s2": (0.0, 1.0)}, ValueError, "three values"),
        ({"gravity_m_per_s2": (0.0, 1.0, float("inf"))}, ValueError, "finite"),
        ({"inlet_stop_time_s": float("nan")}, ValueError, "inlet_stop_time_s"),
        ({"numbers": {}}, ValueError, "no courant_number"),
        ({"numbers": NUMBERS | {"other": 1.0}}, ValueError, "does not know"),
        ({"numbers": NUMBERS | {"solved_fill": 0.0}}, ValueError, "solved_fill"),
        ({"numbers": NUMBERS | {"settle_passes": 0}}, ValueError, "settle_passes"),
    ],
)
def test_wrong_arguments(changed: dict[str, Any], error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=re.escape(message)):
        FillingFlow(**_arguments(**changed))


@pytest.mark.parametrize(
    ("time_s", "options", "message"),
    [
        (-1.0, {"max_steps": 1}, "time_s"),
        (float("nan"), {"max_steps": 1}, "time_s"),
        (1.0, {"max_steps": 0}, "max_steps"),
        (1.0, {"max_steps": 1, "threads": 0}, "threads"),
    ],
)
def test_wrong_advance(time_s: float, options: dict[str, int], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        FillingFlow(**_arguments()).advance(time_s, **options)


def test_failed_calculation_is_an_error_from_then_on() -> None:
    flow = FillingFlow(**_arguments(gravity_m_per_s2=(0.0, 0.0, -1e308)))
    for _ in range(2):
        with pytest.raises(RuntimeError):
            flow.advance(1.0, max_steps=50)
    for field in (flow.fill, flow.velocity_m_per_s, flow.pressure_over_density_m2_per_s2):
        with pytest.raises(RuntimeError, match="failed before"):
            field()


def test_grid_without_open_cells() -> None:
    closed = np.zeros((2, 2, 2), dtype=np.uint8)
    flow = FillingFlow(
        **_arguments(open_cells=closed, inlet_cells=closed, initial_fill=np.zeros((2, 2, 2)))
    )
    assert flow.advance(0.1, max_steps=10_000)
    assert flow.fill().sum() == 0.0
