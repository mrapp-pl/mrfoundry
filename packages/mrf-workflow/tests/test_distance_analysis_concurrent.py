"""``run_distance_analysis`` keeps what another program stored while it calculated (#2201).

The analysis reads the project, calculates for a long time and saves. The tests write the file
from inside that window, through the stage reports of the run.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import (
    CorruptedProjectError,
    MoldOrientation,
    PartingPlane,
    Project,
    load_project,
    save_project,
)
from mrfoundry.workflow import (
    ANALYSIS_STEP_NAME,
    STAGE_DISTANCE_FIELD,
    STAGE_RESULTS_FILE,
    DistanceAnalysisRun,
    ProjectMismatchError,
    create_project_from_import,
    import_casting_model,
    run_distance_analysis,
)

STL_ONLY = ReaderRegistry([StlReader()])
CREATED = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
NOW = CREATED + timedelta(hours=1)
LATER = NOW + timedelta(minutes=5)
MM_PER_M = 1000.0
SPACING_M = 0.004
OTHER_SPACING_M = 0.003


def _project(tmp_path: Path, name: str, solid: t0.T0Solid) -> Path:
    stl = tmp_path / f"{name}.stl"
    mesh = solid.mesh.to_trimesh()
    mesh.vertices = mesh.vertices * MM_PER_M
    mesh.export(stl, file_type="stl")
    project = tmp_path / f"{name}.mrcast"
    create_project_from_import(
        import_casting_model(stl, "mm", registry=STL_ONLY, now=CREATED), project, now=CREATED
    )
    return project


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return _project(tmp_path, "plate", t0.plate(0.01, 0.06, 0.04))


def _analyze_while(
    project: Path,
    action: Callable[[], object],
    *,
    stage: str = STAGE_DISTANCE_FIELD,
    store_field: bool = True,
) -> DistanceAnalysisRun:
    """Analyze ``project`` and run ``action`` when ``stage`` of the analysis starts."""

    def act_at_stage(started: str) -> None:
        if started == stage:
            action()

    return run_distance_analysis(
        project,
        SPACING_M,
        store_field,
        registry=STL_ONLY,
        now=NOW,
        report_stage=act_at_stage,
    )


def _edit(project: Path, change: Callable[[Project], Project]) -> None:
    """Store a changed project in the file, as another program does."""
    loaded = load_project(project)
    changed = change(loaded.project).model_copy(update={"modified_at": LATER})
    save_project(changed, project, loaded.files, provenance=loaded.provenance)


def _set_mold(project: Project) -> Project:
    assert project.casting_model is not None
    model = project.casting_model.model_copy(
        update={
            "mold_orientation": MoldOrientation.from_axis("+x"),
            "parting_plane": PartingPlane(offset_m=0.02),
        }
    )
    return project.model_copy(update={"casting_model": model})


@pytest.mark.parametrize("stage", [STAGE_DISTANCE_FIELD, STAGE_RESULTS_FILE])
def test_an_analysis_stored_during_the_run_is_kept(project: Path, stage: str) -> None:
    others: list[DistanceAnalysisRun] = []

    def analyze_too() -> None:
        others.append(run_distance_analysis(project, OTHER_SPACING_M, registry=STL_ONLY, now=LATER))

    run = _analyze_while(project, analyze_too, stage=stage)

    (other,) = others
    stored = load_project(project)
    assert stored.project.analyses == [other.record, run.record]
    assert run.project == stored.project  # the returned project is the saved one
    # Both runs found no results file at the start; the names come from the file read again.
    first, second = "results/distance_field_001.npz", "results/distance_field_002.npz"
    assert (other.record.results_file, run.record.results_file) == (first, second)
    assert stored.files[first] == _field_bytes(other)
    assert stored.files[second] == _field_bytes(run)
    steps = [s for s in stored.provenance.steps if s.name == ANALYSIS_STEP_NAME]
    assert [(s.timestamp, s.outputs) for s in steps] == [(LATER, [first]), (NOW, [second])]
    assert stored.project.modified_at == LATER  # not set back to the start of the run


def test_an_analysis_sets_the_time_of_the_project(project: Path) -> None:
    assert load_project(project).project.modified_at == CREATED
    run_distance_analysis(project, SPACING_M, registry=STL_ONLY, now=NOW)
    stored = load_project(project).project
    assert (stored.created_at, stored.modified_at) == (CREATED, NOW)


def _field_bytes(run: DistanceAnalysisRun) -> bytes:
    """The results file of ``run`` as it is written, computed from its field in memory."""
    from mrfoundry.workflow.distance_analysis import _distance_field_npz

    return _distance_field_npz(run.analysis)


@pytest.mark.parametrize("store_field", [True, False])
def test_a_mold_setup_and_an_alloy_stored_during_the_run_are_kept(
    project: Path, store_field: bool
) -> None:
    def edit() -> None:
        _edit(project, _set_mold)
        _edit(project, lambda p: p.model_copy(update={"alloy_id": "fictitious_steel_a"}))

    run = _analyze_while(project, edit, store_field=store_field)

    stored = load_project(project).project
    assert stored.casting_model is not None
    assert stored.casting_model.mold_orientation == MoldOrientation.from_axis("+x")
    assert stored.casting_model.parting_plane == PartingPlane(offset_m=0.02)
    assert stored.alloy_id == "fictitious_steel_a"
    assert stored.analyses == [run.record]


def test_another_casting_model_in_the_file_is_not_overwritten(
    project: Path, tmp_path: Path
) -> None:
    other = _project(tmp_path, "other", t0.plate(0.02, 0.06, 0.04)).read_bytes()

    with pytest.raises(ProjectMismatchError, match="so the analysis was not stored"):
        _analyze_while(project, lambda: project.write_bytes(other))

    assert project.read_bytes() == other


def test_a_project_file_removed_during_the_run_is_not_created_again(project: Path) -> None:
    with pytest.raises(FileNotFoundError, match="so the analysis was not stored") as caught:
        _analyze_while(project, project.unlink)

    assert str(project) in str(caught.value)
    assert not project.exists()


@pytest.mark.parametrize("content", [b"", b"not a project"], ids=["empty", "damaged"])
def test_an_unreadable_project_file_is_left_as_it_is(project: Path, content: bytes) -> None:
    with pytest.raises(CorruptedProjectError):
        _analyze_while(project, lambda: project.write_bytes(content))

    assert project.read_bytes() == content


@pytest.mark.parametrize("now", [NOW, CREATED - timedelta(hours=1)], ids=["later", "earlier"])
def test_an_unchanged_file_gets_only_the_analysis_added(
    project: Path, tmp_path: Path, now: datetime
) -> None:
    before = load_project(project)

    run = run_distance_analysis(project, SPACING_M, registry=STL_ONLY, now=now)

    after = load_project(project)
    name = "results/distance_field_001.npz"
    expected = tmp_path / "expected.mrcast"
    save_project(
        before.project.model_copy(update={"analyses": [run.record], "modified_at": now}),
        expected,
        {**before.files, name: _field_bytes(run)},
        provenance=before.provenance.model_copy(
            update={
                "tool_versions": after.provenance.tool_versions,
                "steps": [*before.provenance.steps, after.provenance.steps[-1]],
            }
        ),
    )
    assert project.read_bytes() == expected.read_bytes()
