"""Where a project stands in the casting engineer's eleven-step workflow.

The steps are the ten of PLAN.md section 8 ("Casting engineer's workflow") and the step
"Mesh", which comes right before the modulus analysis, so the steps from the modulus
analysis on have a number one higher than in that table. :func:`workflow_status` answers
one question for a loaded project: for each of the eleven steps, what does the project
file itself say?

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
from typing import TYPE_CHECKING

from mrfoundry.app.analysis_version_text import (
    analyzed_in_another_size,
    newer_analysis_version,
    old_distance_analysis_warnings,
    predates_grid_checks,
)
from mrfoundry.app.model_readers import STEP_SUFFIXES
from mrfoundry.app.modulus_text import current_modulus_version, newer_modulus_version
from mrfoundry.project import CastingModelRef, LoadedProject, ModulusRecord

if TYPE_CHECKING:
    from mrfoundry.workflow import ImportResult


class WorkflowStep(IntEnum):
    """The eleven steps, in order; the value is the step number the program shows."""

    IMPORT = 1
    ORIENTATION = 2
    PARTING = 3
    ALLOY_AND_MOLD = 4
    MESH = 5
    MODULUS_ANALYSIS = 6
    RISERS = 7
    GATING = 8
    YIELD = 9
    STEP_EXPORT = 10
    REPORT = 11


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
    """Why a step is not done: not set (steps 3, 4, 6, 10), not available yet or not tracked."""

    MOLD_TOP_NOT_SET = "mold_top_not_set"
    """Step 3: the parting plane is measured along the mold top of step 2
    (``CastingModelRef.mold_orientation``), and the project stores no mold top."""
    ALLOY_NOT_SET = "alloy_not_set"
    """Step 4: the project stores no alloy (``Project.alloy_id``)."""
    MESH_NOT_STORED = "mesh_not_stored"
    """Step 5: a voxel grid is generated on its own (``mrf mesh``) or inside an analysis, but
    not written into the ``.mrcast`` file as a mesh of its own, so the project cannot tell
    whether one was made."""
    ANALYSIS_NEEDS_RERUN = "analysis_needs_rerun"
    """Step 6: analyses are stored, but each of them ran on another model
    than the project's casting model or has no modulus of the current or a newer method version."""
    NEEDS_RISER_RULES = "needs_riser_rules"
    """Step 7: the riser rules (modulus method, feeding distance, neck)."""
    GATING_NOT_STORED = "gating_not_stored"
    """Step 8: a gating system is calculated in the window or with ``mrf gating``, but neither
    its inputs nor its result are written into the ``.mrcast`` file, so the project cannot
    tell whether one was calculated."""
    YIELD_NOT_STORED = "yield_not_stored"
    """Step 9: the yield is a value of the gating calculation of step 8, for the gating mass
    and the riser volumes entered there, and is not written into the ``.mrcast`` file either."""
    MODEL_NOT_STEP = "model_not_step"
    """Step 10: the casting model is not a STEP file (an STL file, for
    example), so the project holds only a surface mesh and never a solid to export."""
    STEP_SOLID_NOT_STORED = "step_solid_not_stored"
    """Step 10: the casting model is a STEP file, but its solid was not
    stored under ``cad/`` when the project was made, and the program stores it only then."""
    REPORT_NOT_STORED = "report_not_stored"
    """Step 11: a report is generated on demand and not written into the
    ``.mrcast`` file, so the project cannot tell whether one was made."""


@dataclass(frozen=True)
class StepStatus:
    """State of one workflow step."""

    step: WorkflowStep
    state: StepState
    reason: StepReason | None = None
    """Set for ``NOT_AVAILABLE_YET`` and ``NOT_TRACKED``; for step 4 when it is
    ``NOT_SET``; for step 3 when it is ``NOT_SET`` because no mold top is set; for step 6
    when it is ``NOT_SET`` although analyses are stored; for step 10 when it is ``NOT_SET``
    and the project has a casting model. ``None`` otherwise."""


def _stored(done: bool) -> StepState:
    return StepState.DONE if done else StepState.NOT_SET


def _parting_reason(model: CastingModelRef | None) -> StepReason | None:
    """Why step 3 is not done: the mold top is not set (``None``: it is set)."""
    if model is None or model.mold_orientation is None:
        return StepReason.MOLD_TOP_NOT_SET
    return None


def _is_current_modulus(record: ModulusRecord | None) -> bool:
    """Whether an analysis stored a modulus value of the current or a newer method version.

    Running the analysis again here would only add a value of an older method to a newer one.
    """
    return (
        record is not None
        and record.modulus_m is not None
        and (
            record.version == current_modulus_version() or newer_modulus_version(record) is not None
        )
    )


def current_analyses(loaded: LoadedProject) -> tuple[int, ...]:
    """The indices in ``Project.analyses`` of the analyses that make step 6 done.

    They ran on the current casting model with the current modulus (:func:`workflow_status`).
    The model file is hashed only when an analysis passes the cheaper checks, and once.
    """
    model = loaded.project.casting_model
    if model is None:
        return ()
    hashes = {
        index: record.input_model.sha256
        for index, record in enumerate(loaded.project.analyses)
        if record.input_model.path == model.path and _is_current_modulus(record.modulus)
    }
    content = loaded.files.get(model.path)
    if not hashes or content is None:
        return tuple(hashes)
    digest = hashlib.sha256(content).hexdigest()
    return tuple(index for index, sha256 in hashes.items() if sha256 == digest)


def current_field_analysis(
    loaded: LoadedProject, imported: "ImportResult | None" = None
) -> int | None:
    """The index of the analysis to use instead of an older one, or ``None``.

    The last of the :func:`current_analyses` that stored its distance field. One whose field would
    get a notice of its own, because another version of the distance analysis stored it, is no way
    out and does not count. With ``imported``, the model as it is read now, neither does one that
    was calculated in another size. An analysis that has all checks of the voxel grid is preferred
    to a later one without them (:func:`checked_field_analysis`).
    """
    unchecked: int | None = None
    for index in reversed(current_analyses(loaded)):
        record = loaded.project.analyses[index]
        if (
            record.results_file is not None
            and not old_distance_analysis_warnings(record)
            and newer_analysis_version(record) is None
            and analyzed_in_another_size(record, imported) is None
        ):
            if not predates_grid_checks(record):
                return index
            if unchecked is None:
                unchecked = index
    return unchecked


def checked_field_analysis(
    loaded: LoadedProject, imported: "ImportResult | None" = None
) -> int | None:
    """The :func:`current_field_analysis` when it has all checks of the voxel grid, or ``None``.

    Only such an analysis is a way out for one from before a check was added.
    """
    index = current_field_analysis(loaded, imported)
    if index is None or predates_grid_checks(loaded.project.analyses[index]):
        return None
    return index


def _modulus_analysis_status(loaded: LoadedProject | None) -> StepStatus:
    """The status of step 6."""
    step = WorkflowStep.MODULUS_ANALYSIS
    if loaded is None or not loaded.project.analyses:
        return StepStatus(step, StepState.NOT_SET)
    if current_analyses(loaded):
        return StepStatus(step, StepState.DONE)
    return StepStatus(step, StepState.NOT_SET, StepReason.ANALYSIS_NEEDS_RERUN)


def _step_export_reason(model: CastingModelRef | None) -> StepReason | None:
    """Why step 10 is not done, from the casting model (``None``: there is no model)."""
    if model is None:
        return None
    if PurePosixPath(model.path).suffix.lower() not in STEP_SUFFIXES:
        return StepReason.MODEL_NOT_STEP
    return StepReason.STEP_SOLID_NOT_STORED


def workflow_status(loaded: LoadedProject | None) -> list[StepStatus]:
    """The status of the eleven workflow steps, in step order.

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
    6. Modulus analysis: at least one stored analysis (``Project.analyses``) is current. It
       ran on the project's casting model: the same ``path``, and the SHA-256 of that file
       when ``LoadedProject.files`` holds it. It also has a modulus of the current method
       version (:func:`~mrfoundry.app.modulus_text.current_modulus_version`) or of a newer one,
       which a later version of the program stored; an analysis
       stored without a modulus, or with an undefined one (``ModulusRecord.modulus_m`` is
       ``None``), does not count. When analyses are stored but none is current, the step is
       ``NOT_SET`` with the reason ``ANALYSIS_NEEDS_RERUN``.
    10. STEP: a STEP solid is stored under ``cad/``: ``LoadedProject.cad_files`` holds a
       name whose suffix is in ``STEP_SUFFIXES``, in any letter case. A file of another
       format there does not count: STEP export cannot use it. Otherwise, with a casting
       model, the step is ``NOT_SET`` with a reason why the project has no solid:
       ``MODEL_NOT_STEP`` when the model is not a STEP file, ``STEP_SOLID_NOT_STORED``
       when it is one but its solid was not stored. Both stay so for good: the program
       stores a solid only when a project is made from a STEP model.

    Step 7 (risers) is ``NOT_AVAILABLE_YET`` with a reason, whatever the project holds: the
    program does not size the risers of a project. Steps 5 (mesh), 8 (gating), 9 (yield) and
    11 (report) are ``NOT_TRACKED`` with a reason: the project file stores neither a generated
    mesh, nor a gating calculation with its yield, nor a report, so no state is claimed for
    them. The grid values stored with an analysis belong to step 6 and do not count for step 5.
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
        StepStatus(WorkflowStep.MESH, StepState.NOT_TRACKED, StepReason.MESH_NOT_STORED),
        _modulus_analysis_status(loaded),
        StepStatus(WorkflowStep.RISERS, StepState.NOT_AVAILABLE_YET, StepReason.NEEDS_RISER_RULES),
        StepStatus(WorkflowStep.GATING, StepState.NOT_TRACKED, StepReason.GATING_NOT_STORED),
        StepStatus(WorkflowStep.YIELD, StepState.NOT_TRACKED, StepReason.YIELD_NOT_STORED),
        StepStatus(WorkflowStep.STEP_EXPORT, StepState.DONE)
        if step_solid_stored
        else StepStatus(WorkflowStep.STEP_EXPORT, StepState.NOT_SET, _step_export_reason(model)),
        StepStatus(WorkflowStep.REPORT, StepState.NOT_TRACKED, StepReason.REPORT_NOT_STORED),
    ]
