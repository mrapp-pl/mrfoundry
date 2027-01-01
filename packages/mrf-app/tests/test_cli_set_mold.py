"""``mrf set-mold`` called in-process: the same fields the desktop app writes."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.project import PartingPlane, Project, load_project, save_project

BLOCK_M = np.array([0.12, 0.08, 0.04])


@pytest.fixture
def project(tmp_path: Path) -> Path:
    block = trimesh.creation.box(extents=BLOCK_M)
    vertices = np.asarray(block.vertices) + BLOCK_M / 2
    stl = tmp_path / "block.stl"
    trimesh.Trimesh(vertices, block.faces, process=False).export(stl, file_type="stl")
    path = tmp_path / "block.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    return path


def test_sets_top_and_parting_plane(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    loaded = load_project(project)
    old = datetime(2000, 1, 1, tzinfo=UTC)
    save_project(
        loaded.project.model_copy(update={"modified_at": old}),
        project,
        loaded.files,
        provenance=loaded.provenance,
    )
    before = load_project(project)
    assert before.project.modified_at == old
    code = cli.main(["set-mold", str(project), "--top", "+z", "--parting-height", "20"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK
    assert "mold top: +z" in captured.out
    assert "parting plane: 20 mm along the mold top (flat)" in captured.out
    after = load_project(project)
    reference = after.project.casting_model
    assert reference is not None
    assert reference.mold_orientation is not None
    assert reference.mold_orientation.axis == "+z"
    assert reference.parting_plane == PartingPlane(offset_m=0.02)
    assert after.provenance == before.provenance
    assert after.files == before.files
    assert after.project.modified_at > before.project.modified_at
    assert after.project.analyses == before.project.analyses


def test_another_top_removes_the_plane_with_a_note(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["set-mold", str(project), "--top", "+z", "--parting-height", "20"])
    capsys.readouterr()
    assert cli.main(["set-mold", str(project), "--top", "+x"]) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "parting plane was removed" in captured.err
    assert "parting plane: not set" in captured.out
    reference = load_project(project).project.casting_model
    assert reference is not None
    assert reference.parting_plane is None


def test_another_top_with_no_parting_plane_removes_the_plane_without_a_note(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["set-mold", str(project), "--top", "+z", "--parting-height", "20"])
    capsys.readouterr()
    args = ["set-mold", str(project), "--top", "+x", "--no-parting-plane"]
    assert cli.main(args) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "note:" not in captured.err
    assert "mold top: +x" in captured.out
    assert "parting plane: not set" in captured.out
    reference = load_project(project).project.casting_model
    assert reference is not None
    assert reference.mold_orientation is not None
    assert reference.mold_orientation.axis == "+x"
    assert reference.parting_plane is None


def test_another_top_with_a_height_places_the_plane_again_without_a_note(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["set-mold", str(project), "--top", "+z", "--parting-height", "20"])
    capsys.readouterr()
    assert cli.main(["set-mold", str(project), "--top", "+y", "--parting-height", "30"]) == 0
    captured = capsys.readouterr()
    assert "removed" not in captured.err
    assert "parting plane: 30 mm along the mold top (flat)" in captured.out
    reference = load_project(project).project.casting_model
    assert reference is not None
    assert reference.parting_plane == PartingPlane(offset_m=0.03)


def test_same_top_keeps_the_plane_and_the_file(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["set-mold", str(project), "--top", "+z", "--parting-height", "20"])
    capsys.readouterr()
    content = project.read_bytes()
    assert cli.main(["set-mold", str(project), "--top", "+z"]) == cli.EXIT_OK
    assert "unchanged" in capsys.readouterr().out
    assert project.read_bytes() == content


def test_negative_axis_range_is_measured_along_the_mold_top(project: Path) -> None:
    # Along -z the block spans -40 to 0 mm.
    assert cli.main(["set-mold", str(project), "--top=-z", "--parting-height=-20"]) == 0
    reference = load_project(project).project.casting_model
    assert reference is not None
    assert reference.parting_plane == PartingPlane(offset_m=-0.02)


@pytest.mark.parametrize(
    ("top", "height_mm", "edge_m"),
    [
        ("+x", "120", 0.12),
        ("+y", "80", 0.08),
        ("+z", "40", 0.04),
        ("+z", "0", 0.0),
        ("-z", "-40", -0.04),
        ("-x", "-120", -0.12),
    ],
)
def test_the_exact_model_edge_is_accepted_and_stored_as_the_true_edge(
    project: Path, top: str, height_mm: str, edge_m: float
) -> None:
    # The STL holds float32 vertices: 0.12 m is stored as 0.11999999731..., so a plain
    # comparison refuses 120 mm. The panel's spin box rounds its range and takes it.
    assert float(np.float32(0.12)) < 0.12
    args = ["set-mold", str(project), f"--top={top}", f"--parting-height={height_mm}"]
    assert cli.main(args) == cli.EXIT_OK
    reference = load_project(project).project.casting_model
    assert reference is not None
    assert reference.parting_plane is not None
    stored = reference.parting_plane.offset_m
    assert stored == pytest.approx(edge_m, abs=1e-6)
    # Clamped to the true range, never beyond the model.
    assert float(np.float32(min(edge_m, 0.0))) <= stored <= float(np.float32(max(edge_m, 0.0)))


def test_a_height_rounded_to_the_model_edge_gets_a_note(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["set-mold", str(project), "--top", "+x", "--parting-height", "120.004"]
    assert cli.main(args) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "note: the parting height 120.004 mm was adjusted to the model edge, 120 mm" in (
        captured.err
    )
    reference = load_project(project).project.casting_model
    assert reference is not None
    assert reference.parting_plane is not None
    assert reference.parting_plane.offset_m == pytest.approx(0.12, abs=1e-6)


def test_an_exact_height_gets_no_note(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["set-mold", str(project), "--top", "+x", "--parting-height", "120"]) == 0
    assert "note:" not in capsys.readouterr().err
    assert cli.main(["set-mold", str(project), "--top", "+x", "--parting-height", "50"]) == 0
    assert "note:" not in capsys.readouterr().err


def test_a_height_beyond_the_displayed_precision_is_still_refused(project: Path) -> None:
    assert cli.main(["set-mold", str(project), "--top", "+x", "--parting-height", "120.02"]) == 1


def test_no_parting_plane_removes_it(project: Path) -> None:
    cli.main(["set-mold", str(project), "--top", "+z", "--parting-height", "20"])
    assert cli.main(["set-mold", str(project), "--no-parting-plane"]) == cli.EXIT_OK
    reference = load_project(project).project.casting_model
    assert reference is not None
    assert reference.parting_plane is None
    assert reference.mold_orientation is not None


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--parting-height", "20"], "needs a mold top"),
        (["--top", "+z", "--parting-height", "41"], "outside the model along the mold top"),
        (["--top", "+z", "--parting-height", "-1"], "0 to 40 mm"),
    ],
)
def test_invalid_requests_are_errors_and_change_nothing(
    project: Path, capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    content = project.read_bytes()
    assert cli.main(["set-mold", str(project), *args]) == cli.EXIT_ERROR
    assert message in capsys.readouterr().err
    assert project.read_bytes() == content


@pytest.mark.parametrize(
    "args",
    [
        ["--top", "up"],
        ["--top", "+z", "--parting-height", "nan"],
        ["--top", "+z", "--parting-height", "abc"],
        ["--top", "+z", "--parting-height", "5", "--no-parting-plane"],
    ],
)
def test_bad_command_line_is_a_usage_error(project: Path, args: list[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["set-mold", str(project), *args])
    assert raised.value.code == cli.EXIT_USAGE


@pytest.mark.parametrize("exists", [True, False])
def test_no_option_is_a_usage_error_and_changes_nothing(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], exists: bool
) -> None:
    path = project if exists else tmp_path / "no.mrcast"
    content = project.read_bytes()
    capsys.readouterr()
    with pytest.raises(SystemExit) as raised:
        cli.main(["set-mold", str(path)])
    assert raised.value.code == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert lines[0].startswith("usage: mrf set-mold")
    assert [line for line in lines if "error:" in line] == [lines[-1]]
    assert lines[-1] == (
        "mrf set-mold: error: nothing to set: give --top, --parting-height or --no-parting-plane"
    )
    assert project.read_bytes() == content
    assert not (tmp_path / "no.mrcast").exists()


def test_missing_project_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["set-mold", str(tmp_path / "no.mrcast"), "--top", "+z"]) == cli.EXIT_ERROR
    assert capsys.readouterr().err.startswith("error:")


def _box_project(tmp_path: Path, capsys: pytest.CaptureFixture[str], top_mm: float) -> Path:
    """A 100 x 80 x 50 mm box moved so that its top is at z = ``top_mm``, as an STL."""
    box = trimesh.creation.box(extents=(100.0, 80.0, 50.0))
    box.apply_translation((0.0, 0.0, top_mm - 25.0))
    stl = tmp_path / "box.stl"
    box.export(stl, file_type="stl")
    path = tmp_path / "box.mrcast"
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(path)]) == cli.EXIT_OK
    capsys.readouterr()
    return path


def test_a_height_above_10_m_is_printed_with_the_decimals_of_the_panel(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _box_project(tmp_path, capsys, top_mm=12370.0)
    args = ["set-mold", str(path), "--top", "+z", "--parting-height", "12345.67"]
    assert cli.main(args) == cli.EXIT_OK
    line = "parting plane: 12345.67 mm along the mold top (flat)"
    assert line in capsys.readouterr().out.splitlines()
    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    assert line in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize(
    ("top_mm", "height_mm", "message"),
    [
        # At six significant digits both heights read 12370 mm.
        (
            12370.0,
            "12370.02",
            "height 12370.02 mm is outside the model along the mold top: 12320 to 12370 mm",
        ),
        # The top is 40.01499939 mm as float32; at six digits both read 40.015 mm.
        (
            40.015,
            "40.015",
            "height 40.02 mm is outside the model along the mold top: -9.98 to 40.01 mm",
        ),
    ],
)
def test_a_refused_height_never_reads_as_the_model_edge(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    top_mm: float,
    height_mm: str,
    message: str,
) -> None:
    path = _box_project(tmp_path, capsys, top_mm)
    args = ["set-mold", str(path), "--top", "+z", "--parting-height", height_mm]
    assert cli.main(args) == cli.EXIT_ERROR
    assert message in capsys.readouterr().err


def test_a_height_that_reads_as_the_edge_on_the_panel_gets_no_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Both heights are 12345.65 mm on the panel, but 12345.6 and 12345.7 mm at six digits.
    path = _box_project(tmp_path, capsys, top_mm=12345.6465)
    args = ["set-mold", str(path), "--top", "+z", "--parting-height", "12345.654"]
    assert cli.main(args) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "note:" not in captured.err
    assert "parting plane: 12345.65 mm along the mold top (flat)" in captured.out


def test_the_note_also_gives_the_edge_as_the_parting_plane_line_prints_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _box_project(tmp_path, capsys, top_mm=119.9951)
    args = ["set-mold", str(path), "--top", "+z", "--parting-height", "120"]
    assert cli.main(args) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [
        "note: the parting height 120 mm was adjusted to the model edge, 119.995 mm "
        "(shown as 120 mm)"
    ]
    assert "parting plane: 120 mm along the mold top (flat)" in captured.out


@pytest.mark.parametrize("height_mm", ["-0", "-1e-10"])
def test_a_negative_zero_height_gets_no_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], height_mm: str
) -> None:
    path = _box_project(tmp_path, capsys, top_mm=40.0)
    args = ["set-mold", str(path), "--top", "+z", f"--parting-height={height_mm}"]
    assert cli.main(args) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "note:" not in captured.err
    assert "parting plane: 0 mm along the mold top (flat)" in captured.out


def test_a_project_without_a_casting_model_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "empty.mrcast"
    created = datetime(2026, 1, 1, tzinfo=UTC)
    save_project(Project(name="empty", created_at=created, modified_at=created), path, {})
    before = path.read_bytes()
    assert cli.main(["set-mold", str(path), "--top", "+z"]) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"error: the project has no casting model: {path}\n"
    assert path.read_bytes() == before
