"""Tests for the convergence report tool ``tools/convergence_report.py``."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "convergence_report.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("convergence_report", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up in sys.modules while the module executes.
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def test_t0_report_prints_markdown_tables(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    tool = _load_tool()
    out = tmp_path / "study.json"
    status = tool.main(
        ["--t0-solids", "cube", "plate", "--voxel-mm", "8", "--out", str(out), "--check"]
    )
    assert status == 0
    text = capsys.readouterr().out
    assert "### Radius of the largest inscribed sphere" in text
    assert "### Volume" in text
    assert "### Resolution and timing" in text
    assert "| T0 cube | 7.692 | 4 | surface mesh | 50 | 50 | 50 |" in text
    # The 20 mm plate at h = 8 mm has fewer than 4 voxels across: the warning is shown.
    plate_h = next(line for line in text.splitlines() if line.startswith("| T0 plate | h |"))
    assert "at least 4 are needed" in plate_h
    record = json.loads(out.read_text(encoding="utf-8"))
    assert [r["case"] for r in record] == ["T0 cube", "T0 plate"]
    assert record[0]["study"]["coarse"]["grid"]["kind"] == "voxel_grid"


def test_mesh_file_report_uses_the_enclosed_volume(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from mrfoundry.geometry import t0

    path = tmp_path / "part.stl"
    # A 40 mm cube written in millimeters.
    t0.cube(40.0).mesh.to_trimesh().export(path)
    tool = _load_tool()
    assert tool.main([str(path), "--voxel-mm", "10"]) == 0
    text = capsys.readouterr().out
    assert "T0 cube" not in text
    assert "| part.stl | 10 | 5 | surface mesh | 64 | 64 | 64 |" in text
    assert "| part.stl | 10 | 5 | h/2 |" in text


@pytest.mark.parametrize(
    ("shift_mm", "inverted", "reference"),
    [(30.0, False, "h/2"), (60.0, True, "surface mesh | 128 | 128 | 128")],
    ids=["overlapping", "apart-one-inverted"],
)
def test_the_reference_of_two_bodies_is_the_metal_or_none(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    shift_mm: float,
    inverted: bool,
    reference: str,
) -> None:
    import trimesh

    first: trimesh.Trimesh = trimesh.creation.box((40.0, 40.0, 40.0))
    second = first.copy()
    second.apply_translation((shift_mm, 0.0, 0.0))
    if inverted:
        second.invert()
    path = tmp_path / "two.stl"
    both = trimesh.util.concatenate([first, second])
    assert isinstance(both, trimesh.Trimesh)
    both.export(path)
    assert _load_tool().main([str(path), "--voxel-mm", "10", "--check"]) == 0
    volumes = capsys.readouterr().out.split("### Volume")[1].split("###")[0]
    assert f"| two.stl | 10 | 5 | {reference} |" in volumes


def test_check_fails_when_an_error_does_not_decrease(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    from mrfoundry.analysis import convergence

    monkeypatch.setattr(
        convergence.ConvergenceQuantity, "error_decreased", property(lambda self: False)
    )
    assert tool.main(["--t0-solids", "cube", "--voxel-mm", "10", "--check"]) == 1
    assert "error did not decrease" in capsys.readouterr().err


def test_rejects_invalid_input(tmp_path: Path) -> None:
    tool = _load_tool()
    with pytest.raises(SystemExit, match="not found"):
        tool.main([str(tmp_path / "missing.stl")])
    with pytest.raises(SystemExit, match="thinner"):
        tool.main(["--t0", "--t0-size-mm", "10", "--t0-wall-mm", "20"])
    with pytest.raises(SystemExit, match="threads"):
        tool.main(["--threads", "0"])


@pytest.mark.parametrize(
    "t0_option",
    [["--t0-solids", "cube"], ["--t0-size-mm", "50"], ["--t0-wall-mm", "10"]],
)
def test_t0_options_with_a_mesh_file_need_t0(
    t0_option: list[str], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # Issue #1368: a T0 option given with a mesh file but without --t0 had no effect, no
    # message and exit code 0. It is a usage error now, raised before any study runs.
    from mrfoundry.geometry import t0

    path = tmp_path / "part.stl"
    t0.cube(40.0).mesh.to_trimesh().export(path)
    tool = _load_tool()
    with pytest.raises(SystemExit) as excinfo:
        tool.main([str(path), *t0_option, "--voxel-mm", "10", "--check"])
    assert excinfo.value.code == 2
    captured = capsys.readouterr()
    assert f"{t0_option[0]} needs --t0 when a mesh file is given" in captured.err
    assert captured.out == ""
    assert "running" not in captured.err


def test_t0_options_with_a_mesh_file_name_every_option(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = tmp_path / "part.stl"
    path.write_text("solid empty\nendsolid empty\n", encoding="utf-8")
    tool = _load_tool()
    with pytest.raises(SystemExit) as excinfo:
        tool.main([str(path), "--t0-size-mm", "50", "--t0-wall-mm", "10"])
    assert excinfo.value.code == 2
    assert "--t0-size-mm, --t0-wall-mm need --t0 when a mesh file is given" in (
        capsys.readouterr().err
    )


def test_t0_options_with_a_mesh_file_and_t0_run_both(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from mrfoundry.geometry import t0

    path = tmp_path / "part.stl"
    t0.cube(40.0).mesh.to_trimesh().export(path)
    tool = _load_tool()
    argv = [str(path), "--t0", "--t0-solids", "cube", "--t0-size-mm", "40", "--t0-wall-mm", "10"]
    assert tool.main([*argv, "--voxel-mm", "10"]) == 0
    text = capsys.readouterr().out
    assert "\n| T0 cube |" in text
    assert "\n| part.stl | 10 | 5 |" in text


def test_check_passes_when_both_grids_are_exact(capsys: pytest.CaptureFixture[str]) -> None:
    # Issue #26: with the symmetry planes on voxel centers the maximum distance of the
    # cube and the plate is exact on both grids up to the float32 rounding of the field.
    tool = _load_tool()
    assert tool.main(["--t0-solids", "cube", "plate", "--voxel-mm", "5", "--check"]) == 0
    captured = capsys.readouterr()
    assert "error did not decrease" not in captured.err
    assert "| T0 cube | 4.762 | 2.439 | surface mesh | 50 | 50 | 50 |" in captured.out
    assert "| surface mesh | 10 | 10 | 10 |" in captured.out
    assert "**no**" not in captured.out


def test_check_passes_on_every_t0_solid(capsys: pytest.CaptureFixture[str]) -> None:
    """The nightly command: the radius and the volume of no solid stop converging."""
    tool = _load_tool()
    assert tool.main(["--t0", "--check"]) == 0
    captured = capsys.readouterr()
    assert "pending" not in captured.err
    assert "**no**" not in captured.out


def test_refuses_an_h_half_grid_that_is_not_finer(capsys: pytest.CaptureFixture[str]) -> None:
    # A spacing larger than the cube: the grid generator shortens both spacings to the same
    # value, so the "study" would compare one grid with itself (issue #733).
    tool = _load_tool()
    with pytest.raises(SystemExit) as excinfo:
        tool.main(["--t0-solids", "cube", "--voxel-mm", "500"])
    message = str(excinfo.value.code)
    assert message.startswith("T0 cube: the grid at h/2")
    assert "is not finer than the grid at h" in message
    assert "\n" not in message
    assert capsys.readouterr().out == ""


def test_refinement_error_accepts_only_a_finer_grid() -> None:
    tool = _load_tool()
    coarse = (0.01, 0.01, 0.01)
    assert tool.refinement_error("c", coarse, (0.005, 0.005, 0.005)) is None
    assert tool.refinement_error("c", coarse, (0.005, 0.01, 0.01)) is None
    assert tool.refinement_error("c", coarse, coarse) is not None
    assert tool.refinement_error("c", coarse, (0.005, 0.02, 0.005)) is not None


def test_a_comparison_of_two_kinds_of_field_is_named_below_the_tables(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """At 2.5 mm the gap of 3 mm is below a voxel diagonal at h and above it at h/2."""
    import trimesh

    blocks = [trimesh.creation.box((20.0, 20.0, 20.0)) for _ in range(2)]
    blocks[1].apply_translation((23.0, 0.0, 0.0))
    path = tmp_path / "blocks.stl"
    trimesh.util.concatenate(blocks).export(path)  # type: ignore[no-untyped-call]
    out = tmp_path / "report.json"
    assert _load_tool().main([str(path), "--voxel-mm", "2.5", "--out", str(out)]) == 0
    (case,) = json.loads(out.read_text(encoding="utf-8"))
    assert [w["quantity"] for w in case["study"]["warnings"]] == ["distance_reference"]
    text = capsys.readouterr().out
    assert "Warnings about the comparison:" in text
    assert "- blocks.stl: the distance fields at h and h/2 are not measured the same way" in text
