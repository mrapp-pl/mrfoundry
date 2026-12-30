"""A look at every step of a run (ADR 0014).

Some results need every step and not only the output times: the gradient at the moment a cell
freezes, or the time at which the liquid falls apart into separate regions. A :class:`StepObserver`
computes one of them. It is passed in ``observers`` to ``mrfoundry.workflow.run_solidification`` or
:func:`mrfoundry.solid.simulate_solidification` and sees each step after it is taken. It must not
change the run: the states are read-only, and nothing else it is given may be written to either.

The calls
---------

1. ``start`` once, after the inputs of the run are checked and before the first step. An
   observer that cannot work with these inputs raises a ``ValueError`` here.
2. ``observe`` after every step, in order, the last step included.
3. ``finish`` once, when the run has ended and is about to return its result. A run also ends
   when it reaches ``end_time_s``, or when its caller stops it, with metal that is not solid yet.
   What the observer then does not know must be NaN or absent, and ``finish`` must return a
   warning that says so (rule 11).

An error raised by an observer ends the run and reaches the caller as it is. ``finish`` is not
called when the steps end with an error, whoever raised it, so an observer without a call of
``finish`` holds nothing that may be used. When ``finish`` itself raises, the observers before it
have already finished. An observer hears nothing of a run that is refused before ``start``, and
then still holds what it had. So use an observer only after its run has returned a result.

``mrfoundry.workflow.run_solidification`` differs in two points. An observer needs one more method,
``memory_bytes(domain)``, for the estimate of the run (``mrfoundry.workflow.EstimatedObserver``).
And when ``finish`` raises or its report cannot be used, the other observers still finish, and the
``ObserverFailedError`` that reaches the caller carries the finished run.

One observer object can serve one run after the other: ``start`` begins anew.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.materials import ResolvedMaterial
from mrfoundry.core.validity import RuleWarning
from mrfoundry.mesh import MaterialDomain
from mrfoundry.solid.conduction import ConductionProblem
from mrfoundry.solid.enthalpy import EnthalpyTable
from mrfoundry.solid.update_step import ThermalState

__all__ = ["ObservedRun", "ObservedStep", "ObserverReport", "StepObserver"]


@dataclass(frozen=True, eq=False)
class ObservedRun:
    """What stays the same during a run.

    Attributes:
        domain: the grid with its categories, so an observer can tell a riser from the casting.
        alloy: the material of all metal cells.
        problem: the conduction problem.
        metal_table: the enthalpy curve of the alloy. Both its fully solid and its fully liquid
            enthalpy are known.
        metal_cells: flat indices of the metal cells, increasing; read-only.
        input_warnings: the warnings of the inputs and the places of the thermocouples, known
            before the first step. The result has them too, so an observer does not report them
            again.
    """

    domain: MaterialDomain
    alloy: ResolvedMaterial
    problem: ConductionProblem
    metal_table: EnthalpyTable
    metal_cells: NDArray[np.intp]
    input_warnings: tuple[RuleWarning, ...] = ()


@dataclass(frozen=True, eq=False)
class ObservedStep:
    """One step that was just taken.

    The arrays of both states are read-only and hold these values only until ``observe``
    returns: the run uses their memory again. An observer copies what it keeps. Only the state
    ``new`` of the last step holds its values until the ``finish`` of the observer returns.
    Values outside the domain have no meaning.

    A run can take longer steps in the mold away from the metal (:mod:`mrfoundry.solid.long_steps`).
    The metal and the mold next to it always hold the values of ``old`` and ``new``. The other mold
    cells do so only where ``is_complete`` is true, and only in ``new``. In a run that the caller
    stops it can be false in the last step; the outputs of the run then have all values.

    Attributes:
        start_s: time at the start of the step.
        length_s: length of the step.
        end_s: time at its end, ``start_s + length_s`` up to rounding.
        old: the state at ``start_s``.
        new: the state at ``end_s``.
        is_complete: whether ``new`` holds the values at ``end_s`` in every cell of the domain.
    """

    start_s: float
    length_s: float
    end_s: float
    old: ThermalState
    new: ThermalState
    is_complete: bool = True


@dataclass(frozen=True)
class ObserverReport:
    """What an observer adds to the result of the run.

    Attributes:
        warnings: go into ``SolidificationResult.warnings``.
        provenance: JSON-serializable record of the settings of the observer; goes into
            ``SolidificationResult.provenance["observers"]`` under the name of the observer.
    """

    warnings: tuple[RuleWarning, ...] = ()
    provenance: Mapping[str, Any] = field(default_factory=dict)


class StepObserver(Protocol):
    """Sees every step of a run (module docstring)."""

    @property
    def name(self) -> str:
        """Name in the provenance; no two observers of a run share one."""
        ...

    def start(self, run: ObservedRun) -> None:
        """Get ready for a run; ``ValueError`` if its inputs cannot be used."""
        ...

    def observe(self, step: ObservedStep) -> None:
        """Take in one step."""
        ...

    def finish(self) -> ObserverReport:
        """Close the run and report."""
        ...
