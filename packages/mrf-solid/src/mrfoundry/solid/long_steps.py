"""Longer time steps in the mold than in the metal (ADR 0014).

The step limit of an explicit step (:mod:`mrfoundry.solid.conduction`) belongs to the cell that
conducts best for its heat capacity: metal, or a chill. Sand far from them allows steps many times
as long, and most cells are such sand. So the run takes its short steps only in a box of cells
around all metal, and one long step for the cells around that box in place of several short ones.

One long step
-------------

It spans an odd number of short steps. During them the box sees the cells beyond its sides at their
temperatures from the start of the long step, and the heat through these sides is added up. Then the
cells around take one step over the whole time: with the conductances and temperatures from its
start among themselves, and with the heat that was added up from the box. What leaves the box
is what enters the cells around it, so the heat balance closes as with equal steps.

The state at any time within a long step is that of a long step which ends there. So an output time,
the end time, the last metal that becomes solid or a caller who stops the run need no other steps:
the cells around take their step up to that time.

(The number is odd so that the two states of the run, which take turns, both end up whole without
copying the grid. Only a long step that ends early can have an even number.)

Range of the temperatures
-------------------------

No temperature leaves the range of the initial and outer temperatures, as with equal steps
(:mod:`mrfoundry.solid.conduction`, "Step limit"), when every cell keeps a step within its own
limit. Suppose all temperatures are at most ``M``. For a cell of the box every short step is a
usual one, with neighbors at most at ``M``. A cell around it receives in the long step of length
``dt`` at most ``dt * S * (M - T_P)``, with ``S`` the sum of its largest conductances: its
neighbors stay at most at ``M`` all the time, also those in the box. The rest is as for equal
steps. The ratio of the two steps does not matter.

Accuracy
--------

The mold next to the box answers up to one long step late, so the metal freezes slightly too early.
In 14 cases with fictitious materials (blocks, thin plates, chills, a core, an open and a separate
riser, other conductivities of alloy and sand) the last solidification time was too short by up to
0.11 long steps, and by 0.8 for a thin plate of a well-conducting alloy in little sand. That matters
early in a run, when the temperatures at the wall change fast, and for thin walls. So a long step
also stays below :data:`LONG_STEP_TIME_SHARE` of the time since pouring. With that, the last and the
mean solidification time of the 14 cases differed by less than 0.06 % from those with equal steps,
and by up to 0.34 % for thin plates in sand that warms through
(docs/measurements/long-mold-steps.md). This is measured; no bound for every casting is known.

Choice of the box
-----------------

The box holds all metal, one more layer of cells, and every cell whose own limit is below the long
step, such as a chill. A longer step can need a larger box. :func:`plan_long_steps` takes
the ratio with the least work, and none at all when it saves less than :data:`MIN_WORK_SAVED`.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.solid.cell_box import BoxHeat, CellBox, SplitStep
from mrfoundry.solid.conduction import AXES, ConductionProblem, step_limits_by_planes
from mrfoundry.solid.update_step import ThermalState

__all__ = [
    "LONG_STEP_TIME_SHARE",
    "MIN_WORK_SAVED",
    "LongStepPlan",
    "LongSteps",
    "StepCounts",
    "plan_long_steps",
]

LONG_STEP_TIME_SHARE: Final = 0.01
"""Length of a long step over the time since pouring, at most. A numerical parameter (module
docstring, "Accuracy")."""

MIN_WORK_SAVED: Final = 0.1
"""Share of the work of the steps that long steps must save to be used. A numerical parameter; the
work is counted in cells times steps."""

MAX_RATIO: Final = 999
"""Largest number of short steps in a long one. A numerical parameter that only keeps the search for
the box short: at this ratio the long steps are no longer a noticeable part of the work."""

BOX_MARGIN_CELLS: Final = 1
"""Layers of cells around the metal that belong to the box. A numerical parameter: more layers make
the error smaller and the box larger."""

type IndexArray = NDArray[np.intp]


@dataclass(frozen=True)
class StepCounts:
    """How many steps of each kind a run takes.

    Attributes:
        whole: steps of all cells together.
        box: short steps of the box alone.
        around: long steps of the cells around it.
    """

    whole: int
    box: int
    around: int


@dataclass(frozen=True)
class LongStepPlan:
    """The box and the length of the long steps.

    Attributes:
        box: the cells that take the short steps.
        ratio: number of short steps in a long one, odd and at least 3. Early in the run it is
            smaller (:data:`LONG_STEP_TIME_SHARE`).
    """

    box: CellBox
    ratio: int

    def steps_from(self, start_index: int) -> int:
        """Number of short steps in the long step that starts after ``start_index`` of them."""
        return _odd(min(self.ratio, int(LONG_STEP_TIME_SHARE * start_index)))

    def count(self, steps: int) -> StepCounts:
        """The steps of a run that takes ``steps`` short ones."""
        done = whole = around = 0
        while done < steps:
            now = self.steps_from(done)
            if now == self.ratio:  # and so are all that follow
                around += -(-(steps - done) // now)
                break
            whole += now == 1
            around += now > 1
            done += now
        return StepCounts(whole, steps - whole, around)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "ratio": self.ratio,
            "box_lower": list(self.box.lower),
            "box_upper": list(self.box.upper),
            "time_share": LONG_STEP_TIME_SHARE,
        }


def _odd(number: int) -> int:
    """The largest odd number up to ``number``, at least 1."""
    return max(number - 1 + number % 2, 1)


def plan_long_steps(problem: ConductionProblem, metal_ids: Collection[int]) -> LongStepPlan | None:
    """The long steps with the least work, or ``None`` when equal steps are as good.

    Args:
        problem: the conduction problem.
        metal_ids: the material IDs of the metal.
    """
    shape = problem.shape
    # Per axis and index: whether there is metal, and the smallest limit in that layer of cells.
    # Taken from a few planes at a time, because the limits of all cells need too much memory.
    has_metal_at = [np.zeros(count, dtype=np.bool_) for count in shape]
    limits_at_s = [np.full(count, np.inf) for count in shape]
    for begin, limits_s in step_limits_by_planes(problem):
        planes = slice(begin, begin + len(limits_s))
        metal = np.isin(problem.material_ids[planes], list(metal_ids))
        for axis in AXES:
            others = tuple(other for other in AXES if other != axis)
            here = planes if axis == 0 else slice(None)
            has_metal_at[axis][here] |= np.any(metal, axis=others)
            lowest_s = limits_at_s[axis][here]
            np.minimum(lowest_s, np.min(limits_s, axis=others), out=lowest_s)
    shortest_s = float(np.min(limits_at_s[0]))
    if not np.isfinite(shortest_s) or not has_metal_at[0].any():
        return None
    layers = [
        (has_metal, lowest_s / shortest_s)
        for has_metal, lowest_s in zip(has_metal_at, limits_at_s, strict=True)
    ]
    # Above the largest limit of every layer the box is the whole grid.
    largest = max(float(np.max(ratios)) for _, ratios in layers)
    cells = problem.material_ids.size
    best: LongStepPlan | None = None
    least = 1.0 - MIN_WORK_SAVED
    for ratio in range(3, _odd(int(min(largest * (1.0 + _ROUNDING), MAX_RATIO))) + 1, 2):
        lower, upper = [], []
        for (has_metal, ratios), count in zip(layers, shape, strict=True):
            inside = np.flatnonzero(has_metal)
            first, last = inside[0] - BOX_MARGIN_CELLS, inside[-1] + BOX_MARGIN_CELLS
            fast = np.flatnonzero(ratios < ratio * (1.0 - _ROUNDING))
            if fast.size:
                first, last = min(first, fast[0]), max(last, fast[-1])
            lower.append(max(int(first), 0))
            upper.append(min(int(last) + 1, count))
        (a, b, c), (d, e, f) = lower, upper
        box = CellBox((a, b, c), (d, e, f))
        # A long step reads all cells of the grid once, a short one the box and the layer around it.
        work = box.with_neighbors(shape).cell_count / cells + 1.0 / ratio
        if work < least:
            best, least = LongStepPlan(box, ratio), work
    return best


_ROUNDING: Final = 1e-9
"""Relative rounding allowed in the ratio of two step limits, far above that of its few operations
and far below what matters for the step."""


class LongSteps:
    """The long steps of a run: which one is under way, and the heat that left the box in it."""

    def __init__(self, plan: LongStepPlan, step: SplitStep, shape: tuple[int, int, int]) -> None:
        self.plan = plan
        self._step = step
        self._sides = plan.box.sides(shape)
        self._around = plan.box.around(shape)
        self._heat = plan.box.no_heat(shape)
        self._before: BoxHeat = self._heat
        self._start: ThermalState | None = None
        self._left = 0
        self.start_s = 0.0
        self.count = 0
        """Number of long steps taken."""

    @property
    def is_open(self) -> bool:
        """Whether a long step has begun and not ended."""
        return self._start is not None

    @property
    def is_due(self) -> bool:
        """Whether all short steps of the long one are taken."""
        return self._left == 0

    @property
    def start(self) -> ThermalState:
        """The state at the start of the long step; valid only around the box."""
        assert self._start is not None
        return self._start

    def begin(self, state: ThermalState, other: ThermalState, index: int, start_s: float) -> bool:
        """Begin a long step from ``state``, after ``index`` short steps.

        ``other`` is the second state that the short steps use in turn. Returns ``False`` without
        a change when it is too early in the run for a step longer than a short one.
        """
        count = self.plan.steps_from(index)
        if count == 1:
            return False
        self._start, self._left, self.start_s = state, count, start_s
        for side in self._sides:
            other.temperature_k[side.beyond] = state.temperature_k[side.beyond]
        for through_side in self._heat:
            if through_side is not None:
                through_side.fill(0.0)
        return True

    def advance_box(
        self, old: ThermalState, new: ThermalState, length_s: float, *, keep_heat: bool
    ) -> float:
        """Take one short step. Returns the heat in J that entered through outer faces of the box.

        ``keep_heat`` makes :meth:`around_at` possible for times within this step.
        """
        if keep_heat:
            self._before = tuple(None if h is None else h.copy() for h in self._heat)
        self._left -= 1
        return self._step.advance_box(old, new, length_s, self._heat)

    def around_at(self, target: ThermalState, at_s: float, share: float) -> float:
        """Write the cells around the box at ``at_s`` into ``target``, without ending the long step.

        ``share`` is the part of the last short step up to that time. Returns the heat in J that
        entered through outer faces around the box since the start of the long step.
        """
        heat = tuple(
            None if now is None or before is None else before + share * (now - before)
            for before, now in zip(self._before, self._heat, strict=True)
        )
        return self._step.advance_around(self.start, target, at_s - self.start_s, heat)

    def end(self, old: ThermalState, new: ThermalState, end_s: float) -> float:
        """End the long step at ``end_s``, that of the last short step from ``old`` to ``new``.

        ``new`` is then valid in all cells. Returns the heat in J that entered through outer faces
        around the box in the long step.
        """
        start = self.start
        target = new if start is old else old
        heat_j = self._step.advance_around(start, target, end_s - self.start_s, self._heat)
        if target is old:  # an even number of short steps
            for cells in self._around:
                new.enthalpy_j_per_m3[cells] = old.enthalpy_j_per_m3[cells]
                new.temperature_k[cells] = old.temperature_k[cells]
        self._start = None
        self.count += 1
        return heat_j
