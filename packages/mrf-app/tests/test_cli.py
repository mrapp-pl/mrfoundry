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
