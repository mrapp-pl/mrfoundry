"""Workflow step states read from what the project stores."""

import hashlib
from datetime import UTC, datetime
from typing import Any

import pytest

from mrfoundry.app.modulus_text import current_modulus_version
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
    ModulusRecord,
    MoldOrientation,
    PartingPlane,
    Project,
    Provenance,
)

NOW = datetime(2026, 12, 7, tzinfo=UTC)
MODEL_PATH = "input/part.stl"
MODEL_BYTES = b"solid part"
SHA256 = hashlib.sha256(MODEL_BYTES).hexdigest()
NOT_AVAILABLE = {7}
NOT_TRACKED = {5, 8, 9, 11}


def _modulus(version: str) -> ModulusRecord:
    return ModulusRecord(
        method="mrfoundry.analysis.modulus",
        version=version,
        modulus_m=0.01,
        volume_m3=1.0e-3,
        cooling_area_m2=0.1,
    )


def _analysis(
    *, path: str = MODEL_PATH, sha256: str = SHA256, modulus_version: str | None = None
) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="1",
        created_at=NOW,
        input_model=AnalysisInputRef(path=path, sha256=sha256, source_unit="mm", scale_to_m=1.0e-3),
        grid={},
        spacing_m=(0.001, 0.001, 0.001),
        max_distance_m=0.005,
        min_voxels_across_wall=4.0,
        modulus=_modulus(modulus_version or current_modulus_version()),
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


def test_eleven_steps_in_order() -> None:
    for loaded in (None, _loaded(), _loaded(model=True, analysis=True)):
        steps = [s.step for s in workflow_status(loaded)]
        assert steps == list(WorkflowStep)
        assert [int(s) for s in steps] == list(range(1, 12))


def test_no_project_has_nothing_done() -> None:
    states = _states(None)
    assert states == _states(_loaded())
    for number, state in states.items():
        if number in NOT_AVAILABLE:
            assert state is StepState.NOT_AVAILABLE_YET
        elif number in NOT_TRACKED:
            assert state is StepState.NOT_TRACKED
        else:
            assert state is StepState.NOT_SET


@pytest.mark.parametrize(
    ("kwargs", "done"),
    [
        ({"model": True}, {1}),
        ({"model": True, "orientation": True}, {1, 2}),
        ({"model": True, "orientation": True, "parting": True}, {1, 2, 3}),
        ({"model": True, "analysis": True}, {1, 6}),
        ({"model": True, "cad": True}, {1, 10}),
        (
            {"model": True, "orientation": True, "parting": True, "analysis": True, "cad": True},
            {1, 2, 3, 6, 10},
        ),
    ],
)
def test_done_only_for_what_the_project_stores(kwargs: dict[str, Any], done: set[int]) -> None:
    states = _states(_loaded(**kwargs))
    assert {n for n, state in states.items() if state is StepState.DONE} == done
    assert {n for n, s in states.items() if s is StepState.NOT_AVAILABLE_YET} == NOT_AVAILABLE
    assert {n for n, s in states.items() if s is StepState.NOT_TRACKED} == NOT_TRACKED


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


def test_the_mesh_step_comes_right_before_the_modulus_analysis() -> None:
    steps = [status.step for status in workflow_status(None)]
    assert steps[3:6] == [
        WorkflowStep.ALLOY_AND_MOLD,
        WorkflowStep.MESH,
        WorkflowStep.MODULUS_ANALYSIS,
    ]


def test_the_mesh_step_is_not_tracked_whatever_the_project_holds() -> None:
    everything = _loaded(
        model=True, orientation=True, parting=True, analysis=True, cad=True, alloy_id="AlSi7Mg"
    )
    for loaded in (None, _loaded(), _loaded(model=True), everything):
        assert workflow_status(loaded)[4] == StepStatus(
            WorkflowStep.MESH, StepState.NOT_TRACKED, StepReason.MESH_NOT_STORED
        )


def test_gating_and_yield_are_not_tracked_whatever_the_project_holds() -> None:
    everything = _loaded(
        model=True, orientation=True, parting=True, analysis=True, cad=True, alloy_id="AlSi7Mg"
    )
    for loaded in (None, _loaded(), _loaded(model=True), everything):
        assert workflow_status(loaded)[7:9] == [
            StepStatus(WorkflowStep.GATING, StepState.NOT_TRACKED, StepReason.GATING_NOT_STORED),
            StepStatus(WorkflowStep.YIELD, StepState.NOT_TRACKED, StepReason.YIELD_NOT_STORED),
        ]


def test_reasons_only_for_states_that_need_one() -> None:
    statuses = workflow_status(_loaded(model=True, analysis=True, cad=True))
    reasons = {int(s.step): s.reason for s in statuses}
    assert reasons[4] is StepReason.ALLOY_NOT_SET
    assert reasons[5] is StepReason.MESH_NOT_STORED
    assert reasons[7] is StepReason.NEEDS_RISER_RULES
    assert reasons[8] is StepReason.GATING_NOT_STORED
    assert reasons[9] is StepReason.YIELD_NOT_STORED
    assert reasons[11] is StepReason.REPORT_NOT_STORED
    assert reasons[3] is StepReason.MOLD_TOP_NOT_SET
    assert all(reasons[n] is None for n in (1, 2, 6, 10))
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
def test_a_model_that_is_not_step_gives_step_10_a_reason(model_path: str) -> None:
    status = workflow_status(_loaded(model=True, model_path=model_path))[9]
    assert status == StepStatus(
        WorkflowStep.STEP_EXPORT, StepState.NOT_SET, StepReason.MODEL_NOT_STEP
    )


@pytest.mark.parametrize("model_path", ["input/part.step", "input/part.stp", "input/part.STEP"])
def test_a_step_model_without_a_stored_solid_gives_step_10_a_reason(model_path: str) -> None:
    status = workflow_status(_loaded(model=True, model_path=model_path))[9]
    assert status == StepStatus(
        WorkflowStep.STEP_EXPORT, StepState.NOT_SET, StepReason.STEP_SOLID_NOT_STORED
    )


@pytest.mark.parametrize("model_path", ["input/part.stl", "input/part.step"])
def test_a_stored_solid_makes_step_10_done_without_a_reason(model_path: str) -> None:
    status = workflow_status(_loaded(model=True, cad=True, model_path=model_path))[9]
    assert status == StepStatus(WorkflowStep.STEP_EXPORT, StepState.DONE)


@pytest.mark.parametrize("cad_name", ["cad/part.STEP", "cad/part.Stp"])
def test_a_stored_solid_in_upper_case_makes_step_10_done(cad_name: str) -> None:
    status = workflow_status(_loaded(model=True, cad=True, cad_name=cad_name))[9]
    assert status == StepStatus(WorkflowStep.STEP_EXPORT, StepState.DONE)


@pytest.mark.parametrize(
    ("model_path", "reason"),
    [
        ("input/part.stl", StepReason.MODEL_NOT_STEP),
        ("input/part.step", StepReason.STEP_SOLID_NOT_STORED),
    ],
)
@pytest.mark.parametrize("cad_name", ["cad/box.brep", "cad/notes.txt", "cad/step"])
def test_a_non_step_file_under_cad_leaves_step_10_not_set(
    model_path: str, reason: StepReason, cad_name: str
) -> None:
    loaded = _loaded(model=True, cad=True, model_path=model_path, cad_name=cad_name)
    assert workflow_status(loaded)[9] == StepStatus(
        WorkflowStep.STEP_EXPORT, StepState.NOT_SET, reason
    )


def test_a_non_step_file_under_cad_without_a_model_has_no_reason() -> None:
    loaded = _loaded(cad=True, cad_name="cad/box.brep")
    assert workflow_status(loaded)[9] == StepStatus(WorkflowStep.STEP_EXPORT, StepState.NOT_SET)


def test_without_a_model_step_10_has_no_reason() -> None:
    for loaded in (None, _loaded()):
        assert workflow_status(loaded)[9] == StepStatus(WorkflowStep.STEP_EXPORT, StepState.NOT_SET)


OLD_VERSION = str(int(current_modulus_version()) - 1)
NEWER_VERSION = str(int(current_modulus_version()) + 1)
OTHER_SHA256 = hashlib.sha256(b"solid other").hexdigest()
STEP_6_DONE = StepStatus(WorkflowStep.MODULUS_ANALYSIS, StepState.DONE)
STEP_6_RERUN = StepStatus(
    WorkflowStep.MODULUS_ANALYSIS, StepState.NOT_SET, StepReason.ANALYSIS_NEEDS_RERUN
)


def _step_6(
    *analyses: AnalysisRecord, model: bool = True, files: dict[str, bytes] | None = None
) -> StepStatus:
    """Step 6 of a project with ``analyses``; by default the model file is stored."""
    base = _loaded(model=model)
    loaded = LoadedProject(
        project=base.project.model_copy(update={"analyses": list(analyses)}),
        provenance=base.provenance,
        files={MODEL_PATH: MODEL_BYTES} if files is None else files,
    )
    return workflow_status(loaded)[5]


@pytest.mark.parametrize("files", [None, {}], ids=["model file stored", "model file absent"])
def test_a_current_analysis_makes_step_6_done(files: dict[str, bytes] | None) -> None:
    assert _step_6(_analysis(), files=files) == STEP_6_DONE


@pytest.mark.parametrize("files", [None, {}], ids=["model file stored", "model file absent"])
@pytest.mark.parametrize(
    "modulus",
    [
        pytest.param(None, id="no modulus"),
        pytest.param(
            _modulus(current_modulus_version()).model_copy(update={"modulus_m": None}),
            id="undefined modulus",
        ),
        pytest.param(
            _modulus(NEWER_VERSION).model_copy(update={"modulus_m": None}),
            id="undefined modulus of a newer version",
        ),
    ],
)
def test_an_analysis_without_a_current_modulus_must_be_run_again(
    modulus: ModulusRecord | None, files: dict[str, bytes] | None
) -> None:
    analysis = _analysis().model_copy(update={"modulus": modulus})
    assert _step_6(analysis, files=files) == STEP_6_RERUN
    assert _step_6(analysis, _analysis(), files=files) == STEP_6_DONE


@pytest.mark.parametrize("files", [None, {}], ids=["model file stored", "model file absent"])
def test_a_modulus_of_a_newer_version_is_a_result_of_step_6(files: dict[str, bytes] | None) -> None:
    """Issue #2580: to run the analysis again would replace it by an older method."""
    assert _step_6(_analysis(modulus_version=NEWER_VERSION), files=files) == STEP_6_DONE


def test_a_modulus_of_a_newer_version_on_another_model_must_be_run_again() -> None:
    analysis = _analysis(modulus_version=NEWER_VERSION, sha256=OTHER_SHA256)
    assert _step_6(analysis) == STEP_6_RERUN


@pytest.mark.parametrize("files", [None, {}], ids=["model file stored", "model file absent"])
@pytest.mark.parametrize(
    "analysis",
    [
        pytest.param(_analysis(modulus_version=OLD_VERSION), id="outdated modulus"),
        pytest.param(_analysis(path="input/old.stl"), id="other model path"),
    ],
)
def test_a_stale_analysis_leaves_step_6_not_set_with_a_reason(
    analysis: AnalysisRecord, files: dict[str, bytes] | None
) -> None:
    assert _step_6(analysis, files=files) == STEP_6_RERUN


def test_an_analysis_of_other_content_at_the_model_path_must_be_run_again() -> None:
    assert _step_6(_analysis(sha256=OTHER_SHA256)) == STEP_6_RERUN


def test_an_analysis_without_a_casting_model_must_be_run_again() -> None:
    assert _step_6(_analysis(), model=False) == STEP_6_RERUN


def test_one_current_analysis_among_stale_ones_is_enough() -> None:
    old = _analysis(modulus_version=OLD_VERSION)
    other = _analysis(sha256=OTHER_SHA256)
    assert _step_6(old, _analysis(), other) == STEP_6_DONE
    # The right model in one analysis and the current method in another are not enough.
    assert _step_6(old, other) == STEP_6_RERUN


def test_without_analyses_step_6_has_no_reason() -> None:
    not_set = StepStatus(WorkflowStep.MODULUS_ANALYSIS, StepState.NOT_SET)
    assert _step_6() == not_set
    assert workflow_status(None)[5] == not_set


def test_status_is_a_value() -> None:
    assert workflow_status(None)[0] == StepStatus(WorkflowStep.IMPORT, StepState.NOT_SET)
