"""End-to-end tests of the ``mrf`` command line, run in a subprocess.

STL and STEP files are generated in ``tmp_path``; no CAD files are committed.
"""

import subprocess
import sys
from importlib import metadata
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.cad import make_box_with_cylinder, write_step
from mrfoundry.project import load_project

BLOCK_M = np.array([0.12, 0.08, 0.04])
CLI_TIMEOUT_S = 120


def _mrf(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mrfoundry.app.cli", *map(str, args)],
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_S,
        check=False,
    )


def _block_stl(path: Path, scale_to_unit: float, *, drop_face: bool = False) -> Path:
    block = trimesh.creation.box(extents=BLOCK_M)
    faces = block.faces[:-1] if drop_face else block.faces
    vertices = (np.asarray(block.vertices) + BLOCK_M / 2) * scale_to_unit
    trimesh.Trimesh(vertices, faces, process=False).export(path, file_type="stl")
    return path


def _size_line(stdout: str) -> list[float]:
    line = next(line for line in stdout.splitlines() if line.startswith("size: "))
    return [float(value) for value in line.removeprefix("size: ").removesuffix(" m").split(" x ")]


def test_cli_builds_the_registry_of_the_composition_root() -> None:
    from mrfoundry.app.cli import build_registry
    from mrfoundry.cad import StepReader
    from mrfoundry.geometry.model_readers import StlReader

    registry = build_registry()
    assert registry.suffixes == frozenset({".stl", ".step", ".stp"})
    assert isinstance(registry.reader_for("a.stl"), StlReader)
    assert isinstance(registry.reader_for("a.STP"), StepReader)
    # ADR 0008: no reader is discovered through package entry points.
    assert not metadata.entry_points(group="mrfoundry.geometry.readers")


def test_console_script_is_declared() -> None:
    scripts = metadata.entry_points(group="console_scripts")
    assert any(ep.name == "mrf" and ep.value == "mrfoundry.app.cli:main" for ep in scripts)


@pytest.mark.parametrize(("unit", "scale_to_unit"), [("mm", 1000.0), ("cm", 100.0), ("m", 1.0)])
def test_import_stl_with_unit_then_info(tmp_path: Path, unit: str, scale_to_unit: float) -> None:
    model = _block_stl(tmp_path / "block.stl", scale_to_unit)
    project = tmp_path / "block.mrcast"

    created = _mrf("import", model, "--unit", unit, "-o", project)

    assert created.returncode == 0, created.stderr
    assert created.stderr == ""
    assert _size_line(created.stdout) == pytest.approx(list(BLOCK_M), rel=1e-6)
    loaded = load_project(project)
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.original_units == unit

    info = _mrf("info", project)
    assert info.returncode == 0, info.stderr
    assert f"original unit: {unit}" in info.stdout
    assert "watertight: yes" in info.stdout
    assert _size_line(info.stdout) == pytest.approx(list(BLOCK_M), rel=1e-6)


def test_import_stl_defaults_to_mm_with_a_note(tmp_path: Path) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    result = _mrf("import", model, "-o", tmp_path / "block.mrcast")
    assert result.returncode == 0, result.stderr
    assert "assuming 'mm'" in result.stderr
    assert "source unit: mm" in result.stdout


def test_import_warns_on_implausible_size_and_open_surface(tmp_path: Path) -> None:
    model = _block_stl(tmp_path / "open.stl", 1000.0, drop_face=True)
    result = _mrf("import", model, "--unit", "m", "-o", tmp_path / "open.mrcast")
    assert result.returncode == 0, result.stderr
    assert "warning: the model's bounding-box diagonal" in result.stderr
    assert "warning: the surface is not watertight" in result.stderr
    assert "watertight: no" in result.stdout


def test_import_step_reads_the_unit_from_the_file(tmp_path: Path) -> None:
    model = tmp_path / "casting.step"
    write_step(make_box_with_cylinder(), model)
    project = tmp_path / "casting.mrcast"

    created = _mrf("import", model, "-o", project, "--name", "Casting 1")

    assert created.returncode == 0, created.stderr
    assert "source unit: mm" in created.stdout
    assert "watertight: yes" in created.stdout
    assert load_project(project).project.name == "Casting 1"
    info = _mrf("info", project)
    assert info.returncode == 0, info.stderr
    assert "reader: step" in info.stdout
    assert _size_line(info.stdout) == pytest.approx(_size_line(created.stdout), rel=1e-12)


def test_import_errors_exit_with_status_1(tmp_path: Path) -> None:
    missing = _mrf("import", tmp_path / "missing.stl", "-o", tmp_path / "x.mrcast")
    assert missing.returncode == 1
    assert missing.stderr.startswith("error: casting model file not found")

    unsupported = tmp_path / "model.obj"
    unsupported.write_text("v 0 0 0\n", encoding="ascii")
    result = _mrf("import", unsupported, "-o", tmp_path / "x.mrcast")
    assert result.returncode == 1
    assert "no reader for '.obj'" in result.stderr

    model = _block_stl(tmp_path / "block.stl", 1000.0)
    existing = tmp_path / "exists.mrcast"
    existing.write_bytes(b"")
    refused = _mrf("import", model, "-o", existing)
    assert refused.returncode == 1
    assert "already exists" in refused.stderr


def test_bad_unit_is_a_usage_error(tmp_path: Path) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    result = _mrf("import", model, "--unit", "ft", "-o", tmp_path / "x.mrcast")
    assert result.returncode == 2
    assert "invalid choice" in result.stderr


def test_info_on_a_damaged_project_fails_cleanly(tmp_path: Path) -> None:
    damaged = tmp_path / "damaged.mrcast"
    damaged.write_bytes(b"not a zip")
    result = _mrf("info", damaged)
    assert result.returncode == 1
    assert result.stderr.startswith("error:")


def _line(stdout: str, prefix: str) -> str:
    return next(line for line in stdout.splitlines() if line.startswith(prefix))


def _analyze_then_info(project: Path) -> tuple[str, str]:
    analyzed = _mrf("analyze", project)
    assert analyzed.returncode == 0, analyzed.stderr
    info = _mrf("info", project)
    assert info.returncode == 0, info.stderr
    return analyzed.stdout, info.stdout


def test_import_analyze_info_on_stl(tmp_path: Path) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    project = tmp_path / "block.mrcast"
    assert _mrf("import", model, "--unit", "mm", "-o", project).returncode == 0

    summary, info = _analyze_then_info(project)

    assert _line(summary, "analysis: ") == "analysis: mrfoundry.analysis.distance_field v2"
    assert _line(summary, "grid: ").endswith(" voxels")
    assert _line(summary, "spacing: ").endswith(" mm")
    assert _line(summary, "thinnest wall: ").startswith("thinnest wall: ")
    assert _line(summary, "warnings: ") == "warnings: 0"
    assert _line(summary, "results file: ") == "results file: results/distance_field_001.npz"
    assert "distance_field" in _line(summary, "timings: ")
    max_distance_mm = float(_line(summary, "max distance: ").split()[2])
    # Largest inscribed sphere of the 40 mm thick block: radius 20 mm, within one voxel.
    spacing_mm = max(float(v) for v in _line(summary, "spacing: ")[9:-3].split(" x "))
    assert abs(max_distance_mm - 20.0) <= spacing_mm
    assert "analyses: 1" in info
    assert "  results file: results/distance_field_001.npz" in info
    record = load_project(project).project.analyses[0]
    assert record.input_model.path == "input/block.stl"
    assert record.results_file == "results/distance_field_001.npz"


def test_import_analyze_info_on_step(tmp_path: Path) -> None:
    model = tmp_path / "casting.step"
    write_step(make_box_with_cylinder(), model)
    project = tmp_path / "casting.mrcast"
    assert _mrf("import", model, "-o", project).returncode == 0

    summary, info = _analyze_then_info(project)

    assert "analysis: mrfoundry.analysis.distance_field v2" in summary
    assert "analyses: 1" in info
    loaded = load_project(project)
    record = loaded.project.analyses[0]
    assert record.input_model.path == "input/casting.step"
    assert record.input_model.source_unit == "mm"
    assert record.results_file in loaded.files
    # The thinnest wall is the cylinder (40 mm), estimated after the grid refinement settled.
    wall = _line(summary, "thinnest wall: ")
    assert ", settled after " in wall
    wall_mm = float(wall.split()[2])
    spacing_mm = max(float(v) for v in _line(summary, "spacing: ")[9:-3].split(" x "))
    assert abs(wall_mm - 40.0) <= 2.0 * spacing_mm
    assert _line(summary, "warnings: ") == "warnings: 0"


def test_analyze_with_a_given_thinnest_wall(tmp_path: Path) -> None:
    model = tmp_path / "casting.step"
    write_step(make_box_with_cylinder(), model)
    project = tmp_path / "casting.mrcast"
    assert _mrf("import", model, "-o", project).returncode == 0

    analyzed = _mrf("analyze", project, "--thinnest-wall-mm", "40", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    assert _line(analyzed.stdout, "thinnest wall: ").startswith("thinnest wall: 40 mm (given, ")
    record = load_project(project).project.analyses[0]
    assert record.thinnest_wall_source == "given"
    assert record.thinnest_wall_m == pytest.approx(0.04, rel=1e-12)
    assert max(record.spacing_m) <= 0.01
    assert _mrf("analyze", project, "--thinnest-wall-mm", "0").returncode == 2


def test_analyze_hints_at_explicit_input_when_the_estimate_is_unreliable(tmp_path: Path) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    project = tmp_path / "block.mrcast"
    assert _mrf("import", model, "-o", project).returncode == 0

    analyzed = _mrf("analyze", project, "--spacing-mm", "15", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    assert "thinnest-wall estimate are unreliable" in analyzed.stderr
    assert "hint: give the thinnest wall with --thinnest-wall-mm" in analyzed.stderr


def test_analyze_with_spacing_and_no_field_warns_but_succeeds(tmp_path: Path) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    project = tmp_path / "block.mrcast"
    assert _mrf("import", model, "-o", project).returncode == 0

    analyzed = _mrf("analyze", project, "--spacing-mm", "15", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    assert "results file: none" in analyzed.stdout
    assert _line(analyzed.stdout, "warnings: ") == "warnings: 1"
    assert "warning: only" in analyzed.stderr
    second = _mrf("analyze", project, "--spacing-mm", "8")
    assert second.returncode == 0, second.stderr
    info = _mrf("info", project)
    assert "analyses: 2" in info.stdout
    analyses = load_project(project).project.analyses
    assert [a.results_file for a in analyses] == [None, "results/distance_field_001.npz"]


def test_analyze_errors(tmp_path: Path) -> None:
    missing = _mrf("analyze", tmp_path / "missing.mrcast")
    assert missing.returncode == 1
    assert missing.stderr.startswith("error: project file not found")

    damaged = tmp_path / "damaged.mrcast"
    damaged.write_bytes(b"not a zip")
    assert _mrf("analyze", damaged).returncode == 1

    model = _block_stl(tmp_path / "open.stl", 1000.0, drop_face=True)
    project = tmp_path / "open.mrcast"
    assert _mrf("import", model, "-o", project).returncode == 0
    open_surface = _mrf("analyze", project)
    assert open_surface.returncode == 1
    assert open_surface.stderr.splitlines()[-1].startswith("error:")
    assert load_project(project).project.analyses == []

    for bad in ("0", "-1", "nan", "abc"):
        result = _mrf("analyze", project, "--spacing-mm", bad)
        assert result.returncode == 2, bad
        assert "--spacing-mm" in result.stderr


def test_run_is_the_pipeline_entry_point_and_stores_the_analysis(tmp_path: Path) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    project = tmp_path / "block.mrcast"
    assert _mrf("import", model, "--unit", "mm", "-o", project).returncode == 0

    ran = _mrf("run", project)

    assert ran.returncode == 0, ran.stderr
    assert ran.stderr == ""
    assert _line(ran.stdout, "pipeline: ") == "pipeline: analysis"
    assert _line(ran.stdout, "ran ").endswith("block.mrcast")
    assert _line(ran.stdout, "analysis: ") == "analysis: mrfoundry.analysis.distance_field v2"
    assert _line(ran.stdout, "warnings: ") == "warnings: 0"
    assert _line(ran.stdout, "results file: ") == "results file: results/distance_field_001.npz"
    assert _line(ran.stdout, "total time: ").endswith(" s")
    loaded = load_project(project)
    assert len(loaded.project.analyses) == 1
    assert loaded.project.analyses[0].results_file in loaded.files


def test_run_stores_the_same_analysis_as_analyze(tmp_path: Path) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    records = []
    for command in ("analyze", "run"):
        project = tmp_path / f"{command}.mrcast"
        assert _mrf("import", model, "--unit", "mm", "-o", project).returncode == 0
        assert _mrf(command, project, "--thinnest-wall-mm", "40", "--no-field").returncode == 0
        records.append(load_project(project).project.analyses[0])
    analyzed, ran = records
    assert ran.name == analyzed.name
    assert ran.version == analyzed.version
    assert ran.spacing_m == analyzed.spacing_m
    assert ran.thinnest_wall_m == analyzed.thinnest_wall_m
    assert ran.max_distance_m == analyzed.max_distance_m
    assert ran.thinnest_wall_source == analyzed.thinnest_wall_source == "given"


def test_run_warnings_and_hint_go_to_stderr_and_keep_exit_code_0(tmp_path: Path) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    project = tmp_path / "block.mrcast"
    assert _mrf("import", model, "-o", project).returncode == 0

    ran = _mrf("run", project, "--spacing-mm", "15", "--no-field")

    assert ran.returncode == 0, ran.stderr
    assert "results file: none" in ran.stdout
    assert "warning: only" in ran.stderr
    assert "hint: give the thinnest wall with --thinnest-wall-mm" in ran.stderr


def test_run_errors_are_one_line_with_exit_code_1(tmp_path: Path) -> None:
    missing = _mrf("run", tmp_path / "missing.mrcast")
    assert missing.returncode == 1
    assert missing.stdout == ""
    assert missing.stderr.splitlines() == [
        f"error: project file not found: {tmp_path / 'missing.mrcast'}"
    ]

    damaged = tmp_path / "damaged.mrcast"
    damaged.write_bytes(b"not a zip")
    broken = _mrf("run", damaged)
    assert broken.returncode == 1
    assert len(broken.stderr.splitlines()) == 1
    assert broken.stderr.startswith("error:")

    model = _block_stl(tmp_path / "open.stl", 1000.0, drop_face=True)
    project = tmp_path / "open.mrcast"
    assert _mrf("import", model, "-o", project).returncode == 0
    open_surface = _mrf("run", project)
    assert open_surface.returncode == 1
    assert open_surface.stderr.splitlines()[-1].startswith("error:")
    assert load_project(project).project.analyses == []


def test_run_usage_errors_exit_with_status_2(tmp_path: Path) -> None:
    assert _mrf("run").returncode == 2
    for bad in ("0", "-1", "nan", "abc"):
        result = _mrf("run", tmp_path / "x.mrcast", "--spacing-mm", bad)
        assert result.returncode == 2, bad
        assert "--spacing-mm" in result.stderr
