"""``mrf set-mold`` keeps what another program stored in the project while it ran.

``mrf set-mold`` reads the project, computes the parting plane range from the casting model
and then saves. An analysis that ``mrf analyze`` or the desktop app stored in between must
survive the save, and a file that meanwhile holds another casting model must not be
overwritten.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TextIO

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli, cli_project_edit
from mrfoundry.project import LoadedProject, MoldOrientation, PartingPlane, load_project

BLOCK_M = np.array([0.12, 0.08, 0.04])
OTHER_BLOCK_M = np.array([0.10, 0.06, 0.03])

CheckRange = Callable[[LoadedProject, MoldOrientation, float, TextIO], float]


def _write_block(path: Path, extents_m: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    block = trimesh.creation.box(extents=extents_m)
    vertices = np.asarray(block.vertices) + extents_m / 2
    trimesh.Trimesh(vertices, block.faces, process=False).export(path, file_type="stl")
    return path


@pytest.fixture
def project(tmp_path: Path) -> Path:
    stl = _write_block(tmp_path / "block.stl", BLOCK_M)
    path = tmp_path / "block.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    return path


def _run_meanwhile(monkeypatch: pytest.MonkeyPatch, action: Callable[[], None]) -> None:
    """Run ``action`` after ``mrf set-mold`` read the project and before it saves."""
    original: CheckRange = cli_project_edit._check_parting_range

    def check_and_act(
        loaded: LoadedProject, orientation: MoldOrientation, offset_m: float, err: TextIO
    ) -> float:
        stored_m = original(loaded, orientation, offset_m, err)
        action()
        return stored_m

    monkeypatch.setattr(cli_project_edit, "_check_parting_range", check_and_act)


def test_an_analysis_stored_while_set_mold_ran_is_kept(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def analyze() -> None:
        assert cli.main(["analyze", str(project), "--spacing-mm", "15"]) == cli.EXIT_OK

    _run_meanwhile(monkeypatch, analyze)
    code = cli.main(["set-mold", str(project), "--top", "+z", "--parting-height", "20"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK, captured.err
    assert "updated" in captured.out

    after = load_project(project)
    assert len(after.project.analyses) == 1
    record = after.project.analyses[0]
    assert record.results_file is not None
    assert record.results_file in after.files
    assert any(record.results_file in step.outputs for step in after.provenance.steps)
    reference = after.project.casting_model
    assert reference is not None
    assert reference.mold_orientation == MoldOrientation.from_axis("+z")
    assert reference.parting_plane == PartingPlane(offset_m=0.02)


def test_another_casting_model_stored_meanwhile_is_an_error_and_is_kept(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    other_stl = _write_block(tmp_path / "other" / "block.stl", OTHER_BLOCK_M)
    replaced: list[LoadedProject] = []

    def replace_project() -> None:
        args = ["import", str(other_stl), "--unit", "m", "-o", str(project), "--force"]
        assert cli.main(args) == cli.EXIT_OK
        replaced.append(load_project(project))

    _run_meanwhile(monkeypatch, replace_project)
    code = cli.main(["set-mold", str(project), "--top", "+z", "--parting-height", "20"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    errors = [line for line in captured.err.splitlines() if line.startswith("error:")]
    assert len(errors) == 1
    assert "another casting model" in errors[0]
    assert "updated" not in captured.out.replace(str(project), "")
    assert load_project(project) == replaced[0]


def test_an_analysis_stored_while_only_the_top_was_set_is_kept(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    original = load_project
    calls: list[Path] = []

    def load_then_analyze(path: Path) -> LoadedProject:
        loaded = original(path)
        calls.append(path)
        if len(calls) == 1:
            assert cli.main(["analyze", str(project), "--spacing-mm", "15"]) == cli.EXIT_OK
        return loaded

    monkeypatch.setattr(cli_project_edit, "load_project", load_then_analyze)
    code = cli.main(["set-mold", str(project), "--top", "+x"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK, captured.err

    after = original(project)
    assert len(after.project.analyses) == 1
    reference = after.project.casting_model
    assert reference is not None
    assert reference.mold_orientation == MoldOrientation.from_axis("+x")
