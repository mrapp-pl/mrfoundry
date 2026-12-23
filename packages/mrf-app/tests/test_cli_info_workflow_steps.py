"""The workflow step lines at the end of ``mrf info`` (one per step)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.workflow_status import StepStatus, WorkflowStep, workflow_status
from mrfoundry.project import LoadedProject, Project, load_project, save_project

BLOCK_M = np.array([0.12, 0.08, 0.04])
ALLOY = "fictitious_steel_a"
NOW = datetime(2026, 12, 7, tzinfo=UTC)
STEP_LINE_PREFIX = "workflow step "


def _expected_line(status: StepStatus) -> str:
    """The line the issue asks for, built from the status, independently of the CLI code."""
    reason = "" if status.reason is None else f" ({status.reason.value})"
    return (
        f"workflow step {int(status.step)} {status.step.name.lower()}: {status.state.value}{reason}"
    )


def _info(project: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    capsys.readouterr()
    assert cli.main(["info", str(project)]) == cli.EXIT_OK
    return capsys.readouterr().out.splitlines()


def _check_step_lines(lines: list[str], loaded: LoadedProject) -> None:
    statuses = workflow_status(loaded)
    assert len(statuses) == len(WorkflowStep) == 11
    step_lines = [line for line in lines if line.startswith(STEP_LINE_PREFIX)]
    # exactly eleven lines, the last eleven of the output, in step order
    assert step_lines == lines[-11:]
    assert step_lines == [_expected_line(status) for status in statuses]
    assert [int(status.step) for status in statuses] == list(range(1, 12))


@pytest.fixture
def fresh_project(tmp_path: Path) -> Path:
    """A project with nothing set: no casting model, no alloy, no analysis."""
    path = tmp_path / "fresh.mrcast"
    save_project(Project(name="fresh", created_at=NOW, modified_at=NOW), path, {})
    return path


@pytest.fixture
def set_up_project(tmp_path: Path) -> Path:
    """An STL model with a mold top and an alloy, but no parting plane and no analysis."""
    block = trimesh.creation.box(extents=BLOCK_M)
    vertices = np.asarray(block.vertices) + BLOCK_M / 2
    stl = tmp_path / "block.stl"
    trimesh.Trimesh(vertices, block.faces, process=False).export(stl, file_type="stl")
    path = tmp_path / "block.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    assert cli.main(["set-mold", str(path), "--top", "+z"]) == cli.EXIT_OK
    loaded = load_project(path)
    save_project(
        loaded.project.model_copy(update={"alloy_id": ALLOY}),
        path,
        loaded.files,
        provenance=loaded.provenance,
    )
    return path


def test_info_of_a_fresh_project_ends_with_the_eleven_step_lines(
    fresh_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = _info(fresh_project, capsys)

    _check_step_lines(lines, load_project(fresh_project))
    assert lines[-12] == "analyses: 0"
    assert lines[-11:] == [
        "workflow step 1 import: not_set",
        "workflow step 2 orientation: not_set",
        "workflow step 3 parting: not_set (mold_top_not_set)",
        "workflow step 4 alloy_and_mold: not_set (alloy_not_set)",
        "workflow step 5 mesh: not_tracked (mesh_not_stored)",
        "workflow step 6 modulus_analysis: not_set",
        "workflow step 7 risers: not_available_yet (needs_riser_rules)",
        "workflow step 8 gating: not_available_yet (needs_gating_rules)",
        "workflow step 9 yield: not_available_yet (needs_risers_and_gating)",
        "workflow step 10 step_export: not_set",
        "workflow step 11 report: not_tracked (report_not_stored)",
    ]


def test_info_of_a_project_with_model_mold_top_and_alloy(
    set_up_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = _info(set_up_project, capsys)

    loaded = load_project(set_up_project)
    _check_step_lines(lines, loaded)
    assert lines[-12] == "analyses: 0"
    assert f"alloy: {ALLOY}" in lines
    assert "mold top: +z" in lines
    assert lines[-11:-5] == [
        "workflow step 1 import: done",
        "workflow step 2 orientation: done",
        "workflow step 3 parting: not_set",
        "workflow step 4 alloy_and_mold: done",
        "workflow step 5 mesh: not_tracked (mesh_not_stored)",
        "workflow step 6 modulus_analysis: not_set",
    ]
    assert lines[-2] == "workflow step 10 step_export: not_set (model_not_step)"


def test_info_of_a_project_whose_analysis_ran_on_another_model(
    set_up_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["analyze", str(set_up_project)]) == cli.EXIT_OK
    assert "workflow step 6 modulus_analysis: done" in _info(set_up_project, capsys)

    loaded = load_project(set_up_project)
    record = loaded.project.analyses[0]
    other_model = record.input_model.model_copy(update={"sha256": "0" * 64})
    stale = record.model_copy(update={"input_model": other_model})
    save_project(
        loaded.project.model_copy(update={"analyses": [stale]}),
        set_up_project,
        loaded.files,
        provenance=loaded.provenance,
    )

    lines = _info(set_up_project, capsys)
    _check_step_lines(lines, load_project(set_up_project))
    assert "workflow step 6 modulus_analysis: not_set (analysis_needs_rerun)" in lines


def test_the_existing_info_output_is_unchanged(
    set_up_project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step lines are only appended: what came before them is the old output.

    The old output is ``mrf info`` with the step lines switched off.
    """
    lines = _info(set_up_project, capsys)
    monkeypatch.setattr(cli, "_print_workflow_steps", lambda _loaded, _out: None)
    without_steps = _info(set_up_project, capsys)

    assert lines[:-11] == without_steps
    assert not any(line.startswith(STEP_LINE_PREFIX) for line in without_steps)
    assert without_steps[0] == "project: block"
    assert without_steps[-1] == "analyses: 0"
