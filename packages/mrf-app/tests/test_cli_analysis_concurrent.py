"""``mrf analyze`` and ``mrf run`` keep what another command stored meanwhile (#2201)."""

from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli, cli_analysis
from mrfoundry.project import MoldOrientation, load_project

BLOCK_M = (0.12, 0.08, 0.04)
OTHER_BLOCK_M = (0.10, 0.06, 0.03)


def _import_block(folder: Path, extents_m: tuple[float, float, float], project: Path) -> None:
    folder.mkdir()
    block = trimesh.creation.box(extents=np.array(extents_m))
    stl = folder / "block.stl"
    block.export(stl, file_type="stl")
    args = ["import", str(stl), "--unit", "m", "-o", str(project), "--force"]
    assert cli.main(args) == cli.EXIT_OK


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "block.mrcast"
    _import_block(tmp_path / "model", BLOCK_M, path)
    return path


def _during_the_calculation(monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]) -> None:
    """Run ``action`` once, when the next analysis names its first stage after reading."""
    pending = [action]

    def act(*_args: object) -> None:
        if pending:
            pending.pop()()

    monkeypatch.setattr(cli_analysis, "print_progress", act)


@pytest.mark.parametrize("command", ["analyze", "run"])
def test_two_analyses_and_a_mold_top_stored_together_are_all_kept(
    project: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    def other_commands() -> None:
        assert cli.main(["analyze", str(project), "--spacing-mm", "15"]) == cli.EXIT_OK
        assert cli.main(["set-mold", str(project), "--top", "+x"]) == cli.EXIT_OK

    _during_the_calculation(monkeypatch, other_commands)
    assert cli.main([command, str(project), "--spacing-mm", "10"]) == cli.EXIT_OK

    stored = load_project(project)
    names = [record.results_file for record in stored.project.analyses]
    assert names == ["results/distance_field_001.npz", "results/distance_field_002.npz"]
    assert set(names) <= set(stored.files)
    assert stored.project.casting_model is not None
    assert stored.project.casting_model.mold_orientation == MoldOrientation.from_axis("+x")


@pytest.mark.parametrize("command", ["analyze", "run"])
def test_a_project_replaced_meanwhile_is_an_error_and_stays_as_it_is(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    other = tmp_path / "other.mrcast"
    _import_block(tmp_path / "other", OTHER_BLOCK_M, other)
    capsys.readouterr()
    _during_the_calculation(monkeypatch, lambda: project.write_bytes(other.read_bytes()))

    assert cli.main([command, str(project), "--spacing-mm", "10"]) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: the project file was replaced by one with another")
    assert project.read_bytes() == other.read_bytes()
