"""A run in which the cells that the riser has emptied leave the calculation.

The solver keeps the heat of the metal that has sunk away. This prototype takes the cells without
metal out of the conduction problem, so the riser really becomes shorter while it freezes. It
measures the size of the effect for the study and is not a solver: a cell leaves only when it is
empty, and the metal that flows brings no heat with it.

Why the heat of an emptied cell may simply go: the solver gives every cell the mass of a full
*solid* cell from the start, which is more than was poured. The excess is the metal that is fed
later, so its heat is already where it will freeze. The cells that become empty hold that same mass
a second time.
"""

from __future__ import annotations

import importlib
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mrfoundry.solid import (
    InstantFill,
    NativeUpdateStep,
    ThermalState,
)
from mrfoundry.solid.conduction import ConductionProblem, OuterFaces, step_limit
from mrfoundry.solid.run_setup import set_up_run

_CASES: Any = importlib.import_module("feeding_cases")
_PROTOTYPE: Any = importlib.import_module("feeding_prototype")


@dataclass(frozen=True, eq=False)
class CoupledRun:
    """The end of a run: the ledger, the time at which each metal cell was solid, and the cells
    that left (their time is NaN)."""

    ledger: Any
    solid_s: NDArray[np.float64]
    emptied_cells: int
    steps: int


def without_cells(
    problem: ConductionProblem,
    ids: NDArray[np.uint8],
    metal: NDArray[np.bool_],
    void: NDArray[np.bool_],
    pipe_w_per_m2_k: float,
    given: tuple[OuterFaces, ...],
) -> ConductionProblem:
    """``problem`` without the cells of ``void``; its walls lose heat with that coefficient."""
    ids = np.where(void, 0, ids).astype(np.uint8)
    flat = ids.reshape(-1)
    faces = [replace(part, cells=part.cells[flat[part.cells] != 0]) for part in given]
    if pipe_w_per_m2_k > 0.0:
        left = metal & ~void
        for axis in range(3):
            for shift in (1, -1):
                # The neighbor on that side; nothing lies behind the end of the grid.
                beside = np.zeros_like(void)
                to = [slice(None)] * 3
                come = [slice(None)] * 3
                to[axis], come[axis] = (
                    (slice(None, -1), slice(1, None))
                    if shift > 0
                    else (slice(1, None), slice(None, -1))
                )
                beside[tuple(to)] = void[tuple(come)]
                cells = np.flatnonzero(beside & left)
                faces.append(OuterFaces(cells, axis, _CASES.MOLD_K, 1.0 / pipe_w_per_m2_k))
    return replace(
        problem, material_ids=ids, outer_faces=tuple(part for part in faces if part.cells.size)
    )


def coupled_run(
    case: Any,
    model: Any,
    *,
    freezing_range_k: float = 50.0,
    top: Any = None,
    pipe_w_per_m2_k: float = 0.0,
    remove: bool = True,
    end_time_s: float = 2e5,
) -> CoupledRun:
    """Freeze ``case`` with the ledger of ``model``; ``remove=False`` keeps the emptied cells.

    Raises:
        ValueError: when the answer would mislead: with ``Moving.LIQUID`` the solid that stays
            behind keeps every cell in the problem, and with a loss at the top but none in the pipe
            the loss would leave with the first layer.
        RuntimeError: when metal is still liquid at ``end_time_s``.
    """
    if remove and model.moving is _PROTOTYPE.Moving.LIQUID:
        raise ValueError("with Moving.LIQUID no cell runs empty, so none can be removed")
    if remove and top is not None and pipe_w_per_m2_k <= 0.0:
        raise ValueError("a top that loses heat needs a pipe that loses heat")
    setup = set_up_run(
        case.domain,
        _CASES.materials(freezing_range_k),
        InstantFill(_CASES.POUR_K, _CASES.MOLD_K),
        _CASES.outer_conditions(case, top),
    )
    original = problem = setup.problem
    ids = np.array(problem.material_ids)
    metal = np.isin(ids, case.domain.table.metal_ids)
    cells = np.flatnonzero(metal)
    old = ThermalState(
        problem.per_cell(lambda n, _: setup.initial_enthalpy_j_per_m3[n]),
        problem.per_cell(lambda n, _: setup.initial_temperature_k[n]),
    )
    new = ThermalState.empty(problem.shape)
    ledger = _PROTOTYPE.FeedingLedger(
        case.domain, setup.metal_table, cells, old.enthalpy_j_per_m3.reshape(-1)[cells], model
    )
    solid_j = setup.metal_table.fully_solid_enthalpy_j_per_m3
    assert solid_j is not None
    solid_s = np.full(cells.size, np.nan)
    void = np.zeros(problem.shape, dtype=np.bool_)
    step, length = NativeUpdateStep(problem), 0.5 * step_limit(problem).time_step_s
    time_s, steps = 0.0, 0
    while time_s < end_time_s:
        step.advance(old, new, length)
        time_s += length
        steps += 1
        # A cell that left keeps the enthalpy it had, so it never looks solid.
        gone = void.reshape(-1)[cells]
        after = np.where(
            gone, old.enthalpy_j_per_m3.reshape(-1)[cells], new.enthalpy_j_per_m3.reshape(-1)[cells]
        )
        new.enthalpy_j_per_m3.reshape(-1)[cells] = after
        ledger.advance(after)
        now = (after <= solid_j) & ~gone
        solid_s = np.where(now & np.isnan(solid_s), time_s, np.where(now, solid_s, np.nan))
        old, new = new, old
        if np.all(now | gone):
            break
        if remove:
            empty = (ledger.solid + ledger.liquid <= 0.0) & ~now & ~gone
            if np.any(empty):
                void.reshape(-1)[cells[empty]] = True
                problem = without_cells(
                    original, ids, metal, void, pipe_w_per_m2_k, original.outer_faces
                )
                step = NativeUpdateStep(problem)
                length = min(length, 0.5 * step_limit(problem).time_step_s)
    else:
        raise RuntimeError(f"metal is still liquid after {end_time_s:g} s")
    return CoupledRun(ledger, solid_s, int(np.count_nonzero(void)), steps)
