"""What a solidification run returns (ADR 0014, section 7)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.validity import RuleWarning
from mrfoundry.mesh import MaterialDomain

__all__ = [
    "STOPPED_QUANTITY",
    "OutputState",
    "SolidificationResult",
    "ThermocoupleRecord",
    "TimeStepRecord",
]

type FloatArray = NDArray[np.float64]

STOPPED_QUANTITY: Final = "stopped_at_s"
"""Quantity of the warning that the caller stopped the run before its end time."""


@dataclass(frozen=True, eq=False)
class OutputState:
    """The fields at one output time.

    Attributes:
        time_s: the time.
        temperature_k: temperature of each cell; NaN outside the domain.
        solid_fraction: solid fraction by mass of each metal cell, NaN elsewhere; ``None`` for
            an alloy with ``thermal_model = "enthalpy"``, which has none.
        stored_heat_change_j: change since time zero of the heat stored in the domain.
        outer_heat_j: heat that entered through the outer faces since time zero. It equals
            ``stored_heat_change_j`` up to rounding.
    """

    time_s: float
    temperature_k: FloatArray
    solid_fraction: FloatArray | None
    stored_heat_change_j: float
    outer_heat_j: float


@dataclass(frozen=True, eq=False)
class ThermocoupleRecord:
    """The curve of one virtual thermocouple: time zero and the end of every step.

    ``time_s`` and ``temperature_k`` are what
    ``mrfoundry.analysis.thermal_analysis.CoolingCurve`` takes.

    Attributes:
        name: name of the thermocouple.
        position_m: its position.
        cell: the cell it lies in; on a face, the last of the cells whose material it shows.
        material: the material of that cell.
        interpolated: ``False`` where the value is that of the cell, or on a face the mean of the
            cells of that material there, because another material is near
            (:mod:`mrfoundry.solid.probes`).
        time_s: times, strictly increasing.
        temperature_k: temperatures at those times.
    """

    name: str
    position_m: tuple[float, float, float]
    cell: tuple[int, int, int]
    material: str
    interpolated: bool
    time_s: FloatArray
    temperature_k: FloatArray


@dataclass(frozen=True)
class TimeStepRecord:
    """The time step of the run.

    Attributes:
        time_step_s: length of every step but the last, which may be shorter.
        limit_s: the step limit; infinite when no heat can flow.
        safety_factor: ``time_step_s / limit_s``.
        limiting_material: the material of the cell that sets the limit.
        step_count: number of steps taken.
    """

    time_step_s: float
    limit_s: float
    safety_factor: float
    limiting_material: str | None
    step_count: int


@dataclass(frozen=True, eq=False)
class SolidificationResult:
    """The result of :func:`mrfoundry.solid.simulate_solidification`.

    Attributes:
        domain: the grid of the run.
        outputs: the fields at the output times and at the end of the run.
        liquidus_time_s: when each metal cell began to freeze: the last time its enthalpy fell
            to that of the fully liquid alloy at the liquidus. An alloy that freezes at one
            temperature begins when it has given off a first small share of its latent heat
            (``FREEZING_BEGUN_SHARE`` in the solver). NaN outside the metal and where the cell is
            fully liquid at the end of the run.
        solidification_time_s: when each metal cell became fully solid for the last time. NaN
            outside the metal and where the cell is not fully solid at the end of the run.
        remelted_cells: metal cells that were fully solid and partly melted again. Their
            solidification time is the last one.
        thermocouples: the curves of the virtual thermocouples, in the order given.
        time_step: the time step and its limit.
        end_time_s: time at the end of the run; earlier than asked for when the run stopped
            because all metal was solid or because the caller asked for it.
        assumptions: what the model leaves out, one sentence each. A report states them.
        warnings: warnings (rule 11), those of the domain and the materials included.
        source_keys: BibTeX keys of the material properties used.
        provenance: JSON-serializable record of the inputs, the materials and the solver.
        workflow_provenance: what a workflow knew about the run and the solver does not: the
            sources of the two temperatures, the hashes of the model, the estimate and the times of
            each metal body (``docs/solidification-results-format.md``, section 3). The solver
            leaves it out; ``mrfoundry.workflow.save_solidification_run`` puts it in the file.
    """

    domain: MaterialDomain
    outputs: tuple[OutputState, ...]
    liquidus_time_s: FloatArray
    solidification_time_s: FloatArray
    remelted_cells: int
    thermocouples: tuple[ThermocoupleRecord, ...]
    time_step: TimeStepRecord
    end_time_s: float
    assumptions: tuple[str, ...]
    warnings: tuple[RuleWarning, ...]
    source_keys: tuple[str, ...]
    provenance: dict[str, Any]
    workflow_provenance: dict[str, Any] | None = None

    @property
    def local_freezing_time_s(self) -> FloatArray:
        """Time each metal cell took from the liquidus to fully solid; NaN where not known.

        For an alloy that freezes at one temperature this depends on the voxel size and is not how
        long the cell stays at that temperature
        (:data:`~mrfoundry.solid.solver.FREEZING_BEGUN_SHARE`).
        """
        return self.solidification_time_s - self.liquidus_time_s

    @property
    def has_warnings(self) -> bool:
        """Whether the run carries at least one warning."""
        return bool(self.warnings)

    @property
    def stopped_by_caller(self) -> bool:
        """Whether the caller stopped the run before its end time."""
        return any(warning.quantity == STOPPED_QUANTITY for warning in self.warnings)
