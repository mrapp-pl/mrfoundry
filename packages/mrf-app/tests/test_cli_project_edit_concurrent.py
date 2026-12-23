"""``mrf set-mold`` and ``mrf set-alloy`` change only their own setting (#1987).

Both read the project, do slow work (import the casting model, load the materials) and save.
A setting that another program stored in between must survive, and the mold setup must stay
consistent when the mold top or the parting plane itself changed meanwhile. The tests write
the file from inside that window, as ``test_cli_set_mold_merge.py`` does.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli, cli_project_edit
from mrfoundry.project import LoadedProject, MoldOrientation, PartingPlane, load_project

REPO_ROOT = Path(__file__).resolve().parents[3]
PROFILE_A = REPO_ROOT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_a"
ALLOY = "fictitious_steel_a"
BLOCK_M = np.array([0.12, 0.08, 0.04])
OTHER_BLOCK_M = np.array([0.10, 0.06, 0.03])


def _import_block(folder: Path, extents_m: np.ndarray, project: Path) -> None:
    folder.mkdir()
    block = trimesh.creation.box(extents=extents_m)
    vertices = np.asarray(block.vertices) + extents_m / 2
    stl = folder / "block.stl"
    trimesh.Trimesh(vertices, block.faces, process=False).export(stl, file_type="stl")
    args = ["import", str(stl), "--unit", "m", "-o", str(project), "--force"]
    assert cli.main(args) == cli.EXIT_OK


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "block.mrcast"
    _import_block(tmp_path / "model", BLOCK_M, path)
    return path


def _set_mold(project: Path, *options: str) -> int:
    return cli.main(["set-mold", str(project), *options])


def _set_alloy(project: Path) -> int:
    return cli.main(["set-alloy", str(project), "--alloy", ALLOY, "--profile", str(PROFILE_A)])


def _after_first_read(monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]) -> None:
    """Run ``action`` once, right after the next command read the project for the first time."""
    original = load_project
    pending = [action]

    def load_then_act(path: Path) -> LoadedProject:
        loaded = original(path)
        if pending:
            pending.pop()()
        return loaded

    monkeypatch.setattr(cli_project_edit, "load_project", load_then_act)


def _mold(project: Path) -> tuple[MoldOrientation | None, PartingPlane | None]:
    reference = load_project(project).project.casting_model
    assert reference is not None
    return reference.mold_orientation, reference.parting_plane


@pytest.mark.parametrize(
    ("options", "plane"),
    [
        (("--top", "+x", "--parting-height", "20"), PartingPlane(offset_m=0.02)),
        (("--top", "+x"), None),
    ],
)
def test_an_alloy_stored_while_set_mold_ran_is_kept(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    options: tuple[str, ...],
    plane: PartingPlane | None,
) -> None:
    _after_first_read(monkeypatch, lambda: _set_alloy(project))
    assert _set_mold(project, *options) == cli.EXIT_OK
    assert load_project(project).project.alloy_id == ALLOY
    assert _mold(project) == (MoldOrientation.from_axis("+x"), plane)


def test_a_mold_setup_stored_while_set_alloy_ran_is_kept(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _after_first_read(
        monkeypatch, lambda: _set_mold(project, "--top", "+x", "--parting-height", "20")
    )
    assert _set_alloy(project) == cli.EXIT_OK
    assert load_project(project).project.alloy_id == ALLOY
    assert _mold(project) == (MoldOrientation.from_axis("+x"), PartingPlane(offset_m=0.02))


def test_a_height_checked_along_a_replaced_mold_top_is_refused(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _set_mold(project, "--top", "+z", "--parting-height", "10") == cli.EXIT_OK
    stored: list[LoadedProject] = []

    def change_top() -> None:
        assert _set_mold(project, "--top", "+x") == cli.EXIT_OK
        stored.append(load_project(project))
        capsys.readouterr()

    _after_first_read(monkeypatch, change_top)
    assert _set_mold(project, "--parting-height", "20") == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: the mold top in the file changed while")
    assert "from +z to +x" in captured.err
    assert load_project(project) == stored[0]


def test_a_height_with_its_own_mold_top_replaces_a_mold_top_stored_meanwhile(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _after_first_read(
        monkeypatch, lambda: _set_mold(project, "--top", "+x", "--parting-height", "100")
    )
    assert _set_mold(project, "--top", "+z", "--parting-height", "20") == cli.EXIT_OK
    assert _mold(project) == (MoldOrientation.from_axis("+z"), PartingPlane(offset_m=0.02))


def test_a_new_mold_top_removes_a_plane_stored_meanwhile_with_a_note(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _after_first_read(
        monkeypatch, lambda: _set_mold(project, "--top", "+z", "--parting-height", "10")
    )
    assert _set_mold(project, "--top", "+x") == cli.EXIT_OK
    assert "note: the parting plane was removed" in capsys.readouterr().err
    assert _mold(project) == (MoldOrientation.from_axis("+x"), None)


def test_the_same_mold_top_keeps_a_plane_stored_meanwhile(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _set_mold(project, "--top", "+z", "--parting-height", "10") == cli.EXIT_OK

    def change_mold() -> None:
        assert _set_mold(project, "--top", "+x", "--parting-height", "100") == cli.EXIT_OK
        capsys.readouterr()

    _after_first_read(monkeypatch, change_mold)
    assert _set_mold(project, "--top", "+x") == cli.EXIT_OK
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.startswith("unchanged ")
    assert _mold(project) == (MoldOrientation.from_axis("+x"), PartingPlane(offset_m=0.1))


def test_removing_the_plane_keeps_a_mold_top_stored_meanwhile(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _set_mold(project, "--top", "+z", "--parting-height", "10") == cli.EXIT_OK
    _after_first_read(
        monkeypatch, lambda: _set_mold(project, "--top", "+x", "--parting-height", "100")
    )
    assert _set_mold(project, "--no-parting-plane") == cli.EXIT_OK
    assert _mold(project) == (MoldOrientation.from_axis("+x"), None)


def test_a_height_that_was_stored_first_is_set_again_when_the_plane_changed(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _set_mold(project, "--top", "+z", "--parting-height", "20") == cli.EXIT_OK

    def move_plane() -> None:
        assert _set_mold(project, "--parting-height", "30") == cli.EXIT_OK
        capsys.readouterr()

    _after_first_read(monkeypatch, move_plane)
    assert _set_mold(project, "--parting-height", "20") == cli.EXIT_OK
    assert capsys.readouterr().out.startswith("updated ")
    assert _mold(project) == (MoldOrientation.from_axis("+z"), PartingPlane(offset_m=0.02))


def test_set_alloy_keeps_an_analysis_stored_meanwhile(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _after_first_read(
        monkeypatch, lambda: cli.main(["analyze", str(project), "--spacing-mm", "15"])
    )
    assert _set_alloy(project) == cli.EXIT_OK
    after = load_project(project)
    assert after.project.alloy_id == ALLOY
    assert len(after.project.analyses) == 1
    assert after.project.analyses[0].results_file in after.files


def test_set_alloy_refuses_another_casting_model_stored_meanwhile(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stored: list[LoadedProject] = []

    def replace_project() -> None:
        _import_block(tmp_path / "other", OTHER_BLOCK_M, project)
        stored.append(load_project(project))

    _after_first_read(monkeypatch, replace_project)
    assert _set_alloy(project) == cli.EXIT_ERROR
    assert "another casting model" in capsys.readouterr().err
    assert load_project(project) == stored[0]


def test_set_alloy_reads_the_project_before_the_materials(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The first read comes before the slow work, so its error is the one reported."""
    damaged = tmp_path / "damaged.mrcast"
    damaged.write_bytes(b"not a zip archive")
    missing = tmp_path / "no_such_profile"
    args = ["set-alloy", str(damaged), "--alloy", ALLOY, "--profile", str(missing)]
    assert cli.main(args) == cli.EXIT_ERROR
    err = capsys.readouterr().err
    assert "damaged.mrcast" in err
    assert "no_such_profile" not in err
