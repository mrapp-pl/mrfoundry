"""Workflow step states (PLAN.md section 8) read from what the project stores."""

from datetime import UTC, datetime
from typing import Any

import pytest

from mrfoundry.app.workflow_status import (
    StepReason,
    StepState,
    StepStatus,
    WorkflowStep,
    workflow_status,
)
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CastingModelRef,
    LoadedProject,
    MoldOrientation,
    PartingPlane,
    Project,
    Provenance,
)

NOW = datetime(2026, 12, 7, tzinfo=UTC)
SHA256 = "0" * 64
NOT_AVAILABLE = {6, 7, 8}


def _analysis() -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="1",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256=SHA256, source_unit="mm", scale_to_m=1.0e-3
        ),
        grid={},
        spacing_m=(0.001, 0.001, 0.001),
        max_distance_m=0.005,
        min_voxels_across_wall=4.0,
    )


def _loaded(
    *,
    model: bool = False,
    orientation: bool = False,
    parting: bool = False,
    analysis: bool = False,
    cad: bool = False,
    alloy_id: str | None = None,
    model_path: str = "input/part.stl",
    cad_name: str = "cad/part.step",
) -> LoadedProject:
    casting_model = None
    if model:
        casting_model = CastingModelRef(
            path=model_path,
            original_units="mm",
            scale_to_m=1.0e-3,
            mold_orientation=MoldOrientation.from_axis("+z") if orientation else None,
            parting_plane=PartingPlane(offset_m=0.01) if parting else None,
        )
    project = Project(
        name="p",
        casting_model=casting_model,
        alloy_id=alloy_id,
        created_at=NOW,
        modified_at=NOW,
        analyses=[_analysis()] if analysis else [],
    )
    files = {cad_name: b"x"} if cad else {}
    return LoadedProject(project=project, provenance=Provenance(), files=files)


def _states(loaded: LoadedProject | None) -> dict[int, StepState]:
    return {int(status.step): status.state for status in workflow_status(loaded)}


def test_ten_steps_in_table_order() -> None:
    for loaded in (None, _loaded(), _loaded(model=True, analysis=True)):
        steps = [s.step for s in workflow_status(loaded)]
        assert steps == list(WorkflowStep)
        assert [int(s) for s in steps] == list(range(1, 11))


def test_no_project_has_nothing_done() -> None:
    states = _states(None)
    assert states == _states(_loaded())
    for number, state in states.items():
        if number in NOT_AVAILABLE:
            assert state is StepState.NOT_AVAILABLE_YET
        elif number == 10:
            assert state is StepState.NOT_TRACKED
        else:
            assert state is StepState.NOT_SET


@pytest.mark.parametrize(
    ("kwargs", "done"),
    [
        ({"model": True}, {1}),
        ({"model": True, "orientation": True}, {1, 2}),
        ({"model": True, "orientation": True, "parting": True}, {1, 2, 3}),
        ({"model": True, "analysis": True}, {1, 5}),
        ({"model": True, "cad": True}, {1, 9}),
        (
            {"model": True, "orientation": True, "parting": True, "analysis": True, "cad": True},
            {1, 2, 3, 5, 9},
        ),
    ],
)
def test_done_only_for_what_the_project_stores(kwargs: dict[str, Any], done: set[int]) -> None:
    states = _states(_loaded(**kwargs))
    assert {n for n, state in states.items() if state is StepState.DONE} == done
    assert {n for n, s in states.items() if s is StepState.NOT_AVAILABLE_YET} == NOT_AVAILABLE
    assert states[10] is StepState.NOT_TRACKED


def test_a_stored_alloy_makes_step_4_done() -> None:
    status = workflow_status(_loaded(model=True, alloy_id="AlSi7Mg"))[3]
    assert status == StepStatus(WorkflowStep.ALLOY_AND_MOLD, StepState.DONE)


def test_alloy_alone_makes_only_step_4_done() -> None:
    states = _states(_loaded(alloy_id="AlSi7Mg"))
    assert {n for n, state in states.items() if state is StepState.DONE} == {4}


@pytest.mark.parametrize("alloy_id", [None, "", "  "])
def test_without_an_alloy_step_4_is_not_set_with_a_reason(alloy_id: str | None) -> None:
    status = workflow_status(_loaded(model=True, alloy_id=alloy_id))[3]
    assert status == StepStatus(
        WorkflowStep.ALLOY_AND_MOLD, StepState.NOT_SET, StepReason.ALLOY_NOT_SET
    )


def test_without_a_project_step_4_is_not_set_with_a_reason() -> None:
    assert workflow_status(None)[3].reason is StepReason.ALLOY_NOT_SET


def test_reasons_only_for_states_that_need_one() -> None:
    statuses = workflow_status(_loaded(model=True, analysis=True, cad=True))
    reasons = {int(s.step): s.reason for s in statuses}
    assert reasons[4] is StepReason.ALLOY_NOT_SET
    assert reasons[6] is StepReason.NEEDS_RISER_RULES
    assert reasons[7] is StepReason.NEEDS_GATING_RULES
    assert reasons[8] is StepReason.NEEDS_RISERS_AND_GATING
    assert reasons[10] is StepReason.REPORT_NOT_STORED
    assert reasons[3] is StepReason.MOLD_TOP_NOT_SET
    assert all(reasons[n] is None for n in (1, 2, 5, 9))
    with_alloy = workflow_status(_loaded(model=True, alloy_id="AlSi7Mg"))
    assert with_alloy[3].reason is None


@pytest.mark.parametrize("model", [False, True])
def test_without_a_mold_top_step_3_is_not_set_with_a_reason(model: bool) -> None:
    status = workflow_status(_loaded(model=model))[2]
    assert status == StepStatus(
        WorkflowStep.PARTING, StepState.NOT_SET, StepReason.MOLD_TOP_NOT_SET
    )


def test_without_a_project_step_3_is_not_set_with_a_reason() -> None:
    assert workflow_status(None)[2].reason is StepReason.MOLD_TOP_NOT_SET


def test_with_a_mold_top_step_3_is_not_set_without_a_reason() -> None:
    status = workflow_status(_loaded(model=True, orientation=True))[2]
    assert status == StepStatus(WorkflowStep.PARTING, StepState.NOT_SET)


def test_a_stored_parting_plane_makes_step_3_done_without_a_reason() -> None:
    status = workflow_status(_loaded(model=True, orientation=True, parting=True))[2]
    assert status == StepStatus(WorkflowStep.PARTING, StepState.DONE)


@pytest.mark.parametrize("model_path", ["input/part.stl", "input/part.STL", "input/part.obj"])
def test_a_model_that_is_not_step_gives_step_9_a_reason(model_path: str) -> None:
    status = workflow_status(_loaded(model=True, model_path=model_path))[8]
    assert status == StepStatus(
        WorkflowStep.STEP_EXPORT, StepState.NOT_SET, StepReason.MODEL_NOT_STEP
    )


@pytest.mark.parametrize("model_path", ["input/part.step", "input/part.stp", "input/part.STEP"])
def test_a_step_model_without_a_stored_solid_gives_step_9_a_reason(model_path: str) -> None:
    status = workflow_status(_loaded(model=True, model_path=model_path))[8]
    assert status == StepStatus(
        WorkflowStep.STEP_EXPORT, StepState.NOT_SET, StepReason.STEP_SOLID_NOT_STORED
    )


@pytest.mark.parametrize("model_path", ["input/part.stl", "input/part.step"])
def test_a_stored_solid_makes_step_9_done_without_a_reason(model_path: str) -> None:
    status = workflow_status(_loaded(model=True, cad=True, model_path=model_path))[8]
    assert status == StepStatus(WorkflowStep.STEP_EXPORT, StepState.DONE)


@pytest.mark.parametrize("cad_name", ["cad/part.STEP", "cad/part.Stp"])
def test_a_stored_solid_in_upper_case_makes_step_9_done(cad_name: str) -> None:
    status = workflow_status(_loaded(model=True, cad=True, cad_name=cad_name))[8]
    assert status == StepStatus(WorkflowStep.STEP_EXPORT, StepState.DONE)


@pytest.mark.parametrize(
    ("model_path", "reason"),
    [
        ("input/part.stl", StepReason.MODEL_NOT_STEP),
        ("input/part.step", StepReason.STEP_SOLID_NOT_STORED),
    ],
)
@pytest.mark.parametrize("cad_name", ["cad/box.brep", "cad/notes.txt", "cad/step"])
def test_a_non_step_file_under_cad_leaves_step_9_not_set(
    model_path: str, reason: StepReason, cad_name: str
) -> None:
    loaded = _loaded(model=True, cad=True, model_path=model_path, cad_name=cad_name)
    assert workflow_status(loaded)[8] == StepStatus(
        WorkflowStep.STEP_EXPORT, StepState.NOT_SET, reason
    )


def test_a_non_step_file_under_cad_without_a_model_has_no_reason() -> None:
    loaded = _loaded(cad=True, cad_name="cad/box.brep")
    assert workflow_status(loaded)[8] == StepStatus(WorkflowStep.STEP_EXPORT, StepState.NOT_SET)


def test_without_a_model_step_9_has_no_reason() -> None:
    for loaded in (None, _loaded()):
        assert workflow_status(loaded)[8] == StepStatus(WorkflowStep.STEP_EXPORT, StepState.NOT_SET)


def test_status_is_a_value() -> None:
    assert workflow_status(None)[0] == StepStatus(WorkflowStep.IMPORT, StepState.NOT_SET)
