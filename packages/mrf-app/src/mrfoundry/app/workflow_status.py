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

import hashlib
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from pathlib import PurePosixPath

from mrfoundry.app.model_readers import STEP_SUFFIXES
from mrfoundry.app.modulus_text import current_modulus_version
from mrfoundry.project import CastingModelRef, LoadedProject, ModulusRecord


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
    """Why a step is not done: not set (steps 3, 4, 5 and 9), not available yet or not tracked."""

    MOLD_TOP_NOT_SET = "mold_top_not_set"
    """PLAN section 8, step 3: the parting plane is measured along the mold top of step 2
    (``CastingModelRef.mold_orientation``), and the project stores no mold top."""
    ALLOY_NOT_SET = "alloy_not_set"
    """PLAN section 8, step 4: the project stores no alloy (``Project.alloy_id``)."""
    ANALYSIS_NEEDS_RERUN = "analysis_needs_rerun"
    """PLAN section 8, step 5: analyses are stored, but each of them ran on another model
    than the project's casting model or has no modulus of the current method version."""
    NEEDS_RISER_RULES = "needs_riser_rules"
    """PLAN section 8, step 6: the riser rules (modulus method, feeding distance, neck)."""
    NEEDS_GATING_RULES = "needs_gating_rules"
    """PLAN section 8, step 7: the gating rules (pour time, choke, gating ratios)."""
    NEEDS_RISERS_AND_GATING = "needs_risers_and_gating"
    """PLAN section 8, step 8: the yield is the balance of casting, risers and gating."""
    MODEL_NOT_STEP = "model_not_step"
    """PLAN section 8, step 9: the casting model is not a STEP file (an STL file, for
    example), so the project holds only a surface mesh and never a solid to export."""
    STEP_SOLID_NOT_STORED = "step_solid_not_stored"
    """PLAN section 8, step 9: the casting model is a STEP file, but its solid was not
    stored under ``cad/`` when the project was made, and the program stores it only then."""
    REPORT_NOT_STORED = "report_not_stored"
    """PLAN section 8, step 10: a report is generated on demand and not written into the
    ``.mrcast`` file, so the project cannot tell whether one was made."""


@dataclass(frozen=True)
class StepStatus:
    """State of one workflow step."""

    step: WorkflowStep
    state: StepState
    reason: StepReason | None = None
    """Set for ``NOT_AVAILABLE_YET`` and ``NOT_TRACKED``; for step 4 when it is
    ``NOT_SET``; for step 3 when it is ``NOT_SET`` because no mold top is set; for step 5
    when it is ``NOT_SET`` although analyses are stored; for step 9 when it is ``NOT_SET``
    and the project has a casting model. ``None`` otherwise."""


def _stored(done: bool) -> StepState:
    return StepState.DONE if done else StepState.NOT_SET


def _parting_reason(model: CastingModelRef | None) -> StepReason | None:
    """Why step 3 is not done: the mold top is not set (``None``: it is set)."""
    if model is None or model.mold_orientation is None:
        return StepReason.MOLD_TOP_NOT_SET
    return None


def _is_current_modulus(record: ModulusRecord | None) -> bool:
    """Whether an analysis stored a modulus value of the current method version."""
    return (
        record is not None
        and record.modulus_m is not None
        and record.version == current_modulus_version()
    )


def _has_current_analysis(loaded: LoadedProject) -> bool:
    """Whether a stored analysis ran on the current casting model with the current modulus.

    The model file is hashed only when an analysis passes the cheaper checks, and once.
    """
    model = loaded.project.casting_model
    if model is None:
        return False
    hashes = {
        record.input_model.sha256
        for record in loaded.project.analyses
        if record.input_model.path == model.path and _is_current_modulus(record.modulus)
    }
    content = loaded.files.get(model.path)
    if not hashes or content is None:
        return bool(hashes)
    return hashlib.sha256(content).hexdigest() in hashes


def _modulus_analysis_status(loaded: LoadedProject | None) -> StepStatus:
    """The status of step 5."""
    step = WorkflowStep.MODULUS_ANALYSIS
    if loaded is None or not loaded.project.analyses:
        return StepStatus(step, StepState.NOT_SET)
    if _has_current_analysis(loaded):
        return StepStatus(step, StepState.DONE)
    return StepStatus(step, StepState.NOT_SET, StepReason.ANALYSIS_NEEDS_RERUN)


def _step_export_reason(model: CastingModelRef | None) -> StepReason | None:
    """Why step 9 is not done, from the casting model (``None``: there is no model)."""
    if model is None:
        return None
    if PurePosixPath(model.path).suffix.lower() not in STEP_SUFFIXES:
        return StepReason.MODEL_NOT_STEP
    return StepReason.STEP_SOLID_NOT_STORED


def workflow_status(loaded: LoadedProject | None) -> list[StepStatus]:
    """The status of the ten workflow steps of PLAN.md section 8, in table order.

    ``loaded`` is the open project, or ``None`` when there is none (then every step the
    program can do is ``NOT_SET``). A step is ``DONE`` only when the project stores its
    result:

    1. Import: a casting model is stored (``Project.casting_model``).
    2. Orientation: the mold top is stored (``CastingModelRef.mold_orientation``).
    3. Parting: the parting plane is stored (``CastingModelRef.parting_plane``). While
       no mold top is stored (also without a casting model), the step is ``NOT_SET`` with
       the reason ``MOLD_TOP_NOT_SET``: the plane is measured along the mold top.
    4. Alloy and mold: an alloy is stored (``Project.alloy_id``, not blank). Otherwise the
       step is ``NOT_SET`` with the reason ``ALLOY_NOT_SET``. The mold is not stored in
       the project yet, so only the alloy counts.
    5. Modulus analysis: at least one stored analysis (``Project.analyses``) is current. It
       ran on the project's casting model: the same ``path``, and the SHA-256 of that file
       when ``LoadedProject.files`` holds it. It also has a modulus of the current method
       version (:func:`~mrfoundry.app.modulus_text.current_modulus_version`); an analysis
       stored without a modulus, or with an undefined one (``ModulusRecord.modulus_m`` is
       ``None``), does not count. When analyses are stored but none is current, the step is
       ``NOT_SET`` with the reason ``ANALYSIS_NEEDS_RERUN``.
    9. STEP: a STEP solid is stored under ``cad/``: ``LoadedProject.cad_files`` holds a
       name whose suffix is in ``STEP_SUFFIXES``, in any letter case. A file of another
       format there does not count: STEP export cannot use it. Otherwise, with a casting
       model, the step is ``NOT_SET`` with a reason why the project has no solid:
       ``MODEL_NOT_STEP`` when the model is not a STEP file, ``STEP_SOLID_NOT_STORED``
       when it is one but its solid was not stored. Both stay so for good: the program
       stores a solid only when a project is made from a STEP model.

    Steps 6, 7 and 8 are ``NOT_AVAILABLE_YET`` with a reason, whatever the project
    holds: the program lacks the rules for them. Step 10 is ``NOT_TRACKED``: the report
    is not stored in the project file, so no state is claimed for it.
    """
    model = loaded.project.casting_model if loaded is not None else None
    cad_files = loaded.cad_files if loaded is not None else {}
    alloy_id = loaded.project.alloy_id if loaded is not None else None
    alloy_set = alloy_id is not None and alloy_id.strip() != ""
    step_solid_stored = any(
        PurePosixPath(name).suffix.lower() in STEP_SUFFIXES for name in cad_files
    )
    parting_done = model is not None and model.parting_plane is not None
    return [
        StepStatus(WorkflowStep.IMPORT, _stored(model is not None)),
        StepStatus(
            WorkflowStep.ORIENTATION,
            _stored(model is not None and model.mold_orientation is not None),
        ),
        StepStatus(WorkflowStep.PARTING, StepState.DONE)
        if parting_done
        else StepStatus(WorkflowStep.PARTING, StepState.NOT_SET, _parting_reason(model)),
        StepStatus(
            WorkflowStep.ALLOY_AND_MOLD,
            _stored(alloy_set),
            None if alloy_set else StepReason.ALLOY_NOT_SET,
        ),
        _modulus_analysis_status(loaded),
        StepStatus(WorkflowStep.RISERS, StepState.NOT_AVAILABLE_YET, StepReason.NEEDS_RISER_RULES),
        StepStatus(WorkflowStep.GATING, StepState.NOT_AVAILABLE_YET, StepReason.NEEDS_GATING_RULES),
        StepStatus(
            WorkflowStep.YIELD,
            StepState.NOT_AVAILABLE_YET,
            StepReason.NEEDS_RISERS_AND_GATING,
        ),
        StepStatus(WorkflowStep.STEP_EXPORT, StepState.DONE)
        if step_solid_stored
        else StepStatus(WorkflowStep.STEP_EXPORT, StepState.NOT_SET, _step_export_reason(model)),
        StepStatus(WorkflowStep.REPORT, StepState.NOT_TRACKED, StepReason.REPORT_NOT_STORED),
    ]
