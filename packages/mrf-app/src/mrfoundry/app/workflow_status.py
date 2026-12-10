"""Where a project stands in the casting engineer's ten-step workflow.

PLAN.md section 8 ("Casting engineer's workflow", the table of ten steps) lists the
steps from import to report. :func:`workflow_status` answers one question for a loaded
project: for each of the ten steps, what does the project file itself say?

This module has no Qt, no ``tr()`` and no UI text: steps, states and reasons are
identifiers, and :mod:`mrfoundry.app.workflow_steps_panel` maps them to words.

The answer is read only from what the ``.mrcast`` file stores (see
:class:`~mrfoundry.project.LoadedProject`). Nothing is guessed from the session, so a
step is never reported as done when the project has no trace of it.
"""

from dataclasses import dataclass
from enum import IntEnum, StrEnum

from mrfoundry.project import LoadedProject


class WorkflowStep(IntEnum):
    """The ten steps of PLAN.md section 8; the value is the step number in the table."""

    IMPORT = 1
    ORIENTATION = 2
    PARTING = 3
    ALLOY_AND_MOLD = 4
    MODULUS_ANALYSIS = 5
    RISERS = 6
    GATING = 7
    YIELD = 8
    STEP_EXPORT = 9
    REPORT = 10


class StepState(StrEnum):
    """State of a step, from a fixed set."""

    DONE = "done"
    """The project stores the result of this step."""
    NOT_SET = "not_set"
    """The program can do this step, but the project does not hold its result yet."""
    NOT_AVAILABLE_YET = "not_available_yet"
    """The program cannot do this step yet; ``StepStatus.reason`` says what is missing."""
    NOT_TRACKED = "not_tracked"
    """The project file does not store this step, so its state is unknown, not "not set"."""


class StepReason(StrEnum):
    """Why a step is not done: not set (step 4 only), not available yet or not tracked."""

    ALLOY_NOT_SET = "alloy_not_set"
    """PLAN section 8, step 4: the project stores no alloy (``Project.alloy_id``)."""
    NEEDS_RISER_RULES = "needs_riser_rules"
    """PLAN section 8, step 6: the riser rules (modulus method, feeding distance, neck)."""
    NEEDS_GATING_RULES = "needs_gating_rules"
    """PLAN section 8, step 7: the gating rules (pour time, choke, gating ratios)."""
    NEEDS_RISERS_AND_GATING = "needs_risers_and_gating"
    """PLAN section 8, step 8: the yield is the balance of casting, risers and gating."""
    REPORT_NOT_STORED = "report_not_stored"
    """PLAN section 8, step 10: a report is generated on demand and not written into the
    ``.mrcast`` file, so the project cannot tell whether one was made."""


@dataclass(frozen=True)
class StepStatus:
    """State of one workflow step."""

    step: WorkflowStep
    state: StepState
    reason: StepReason | None = None
    """Set for ``NOT_AVAILABLE_YET`` and ``NOT_TRACKED``, and for step 4 when it is
    ``NOT_SET``; ``None`` for the other states."""


def _stored(done: bool) -> StepState:
    return StepState.DONE if done else StepState.NOT_SET


def workflow_status(loaded: LoadedProject | None) -> list[StepStatus]:
    """The status of the ten workflow steps of PLAN.md section 8, in table order.

    ``loaded`` is the open project, or ``None`` when there is none (then every step the
    program can do is ``NOT_SET``). A step is ``DONE`` only when the project stores its
    result:

    1. Import: a casting model is stored (``Project.casting_model``).
    2. Orientation: the mold top is stored (``CastingModelRef.mold_orientation``).
    3. Parting: the parting plane is stored (``CastingModelRef.parting_plane``).
    4. Alloy and mold: an alloy is stored (``Project.alloy_id``, not blank). Otherwise the
       step is ``NOT_SET`` with the reason ``ALLOY_NOT_SET``. The mold is not stored in
       the project yet, so only the alloy counts.
    5. Modulus analysis: at least one analysis is stored (``Project.analyses``).
    9. STEP: at least one exported solid is stored under ``cad/``
       (``LoadedProject.cad_files``).

    Steps 6, 7 and 8 are ``NOT_AVAILABLE_YET`` with a reason, whatever the project
    holds: the program lacks the rules for them. Step 10 is ``NOT_TRACKED``: the report
    is not stored in the project file, so no state is claimed for it.
    """
    model = loaded.project.casting_model if loaded is not None else None
    analyses = loaded.project.analyses if loaded is not None else []
    cad_files = loaded.cad_files if loaded is not None else {}
    alloy_id = loaded.project.alloy_id if loaded is not None else None
    alloy_set = alloy_id is not None and alloy_id.strip() != ""
    return [
        StepStatus(WorkflowStep.IMPORT, _stored(model is not None)),
        StepStatus(
            WorkflowStep.ORIENTATION,
            _stored(model is not None and model.mold_orientation is not None),
        ),
        StepStatus(
            WorkflowStep.PARTING,
            _stored(model is not None and model.parting_plane is not None),
        ),
        StepStatus(
            WorkflowStep.ALLOY_AND_MOLD,
            _stored(alloy_set),
            None if alloy_set else StepReason.ALLOY_NOT_SET,
        ),
        StepStatus(WorkflowStep.MODULUS_ANALYSIS, _stored(bool(analyses))),
        StepStatus(WorkflowStep.RISERS, StepState.NOT_AVAILABLE_YET, StepReason.NEEDS_RISER_RULES),
        StepStatus(WorkflowStep.GATING, StepState.NOT_AVAILABLE_YET, StepReason.NEEDS_GATING_RULES),
        StepStatus(
            WorkflowStep.YIELD,
            StepState.NOT_AVAILABLE_YET,
            StepReason.NEEDS_RISERS_AND_GATING,
        ),
        StepStatus(WorkflowStep.STEP_EXPORT, _stored(bool(cad_files))),
        StepStatus(WorkflowStep.REPORT, StepState.NOT_TRACKED, StepReason.REPORT_NOT_STORED),
    ]
