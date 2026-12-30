"""End-to-end tests of the ``mrf`` command line, run in a subprocess.

STL and STEP files are generated in ``tmp_path``; no CAD files are committed.
"""

import functools
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import metadata
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.distance_analysis import ANALYSIS_NAME, ANALYSIS_VERSION
from mrfoundry.app.wall_text import format_length_mm, format_with_uncertainty_mm
from mrfoundry.cad import make_box_with_cylinder, write_step
from mrfoundry.project import AnalysisWarning, load_project

BLOCK_M = np.array([0.12, 0.08, 0.04])
CLI_TIMEOUT_S = 120


def _mrf(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mrfoundry.app.cli", *map(str, args)],
        capture_output=True,
        text=True,
        # The CLI writes UTF-8 when PYTHONIOENCODING says so (as some CI and
        # agent shells do) and the locale code page otherwise. Pin both sides
        # so the test does not depend on the ambient environment.
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=CLI_TIMEOUT_S,
        check=False,
    )


def _block_stl(path: Path, scale_to_unit: float, *, drop_face: bool = False) -> Path:
    block = trimesh.creation.box(extents=BLOCK_M)
    faces = block.faces[:-1] if drop_face else block.faces
    vertices = (np.asarray(block.vertices) + BLOCK_M / 2) * scale_to_unit
    trimesh.Trimesh(vertices, faces, process=False).export(path, file_type="stl")
    return path


def _write_casting_step(path: Path) -> None:
    write_step(make_box_with_cylinder(), path)


ProjectOf = Callable[..., Path]
"""``project_of(model file name, writer of the model, *options of mrf import)``."""


@pytest.fixture(scope="module")
def _imported_once(tmp_path_factory: pytest.TempPathFactory) -> ProjectOf:
    """The project of a model, imported by ``mrf import`` once for all tests of this file.

    A process of ``mrf`` takes about a second to start, and most tests need the same few
    projects only as their input. The file name stands for the model: one name, one model.
    """
    projects: dict[tuple[str, ...], tuple[Callable[[Path], object], Path]] = {}

    def imported(model_name: str, write_model: Callable[[Path], object], *options: str) -> Path:
        key = (model_name, *options)
        if key not in projects:
            folder = tmp_path_factory.mktemp("imported")
            model = folder / model_name
            write_model(model)
            project = model.with_suffix(".mrcast")
            done = _mrf("import", model, *options, "-o", project)
            assert done.returncode == 0, done.stderr
            projects[key] = (write_model, project)
        writer, project = projects[key]
        assert writer is write_model, f"two models have the name {model_name}"
        return project

    return imported


@pytest.fixture
def project_of(_imported_once: ProjectOf, tmp_path: Path) -> ProjectOf:
    """Like ``_imported_once``, but a copy in ``tmp_path`` that the test may change."""

    def copied(model_name: str, write_model: Callable[[Path], object], *options: str) -> Path:
        project = _imported_once(model_name, write_model, *options)
        return Path(shutil.copy(project, tmp_path / project.name))

    return copied


def _write_block_mm(path: Path) -> None:
    _block_stl(path, 1000.0)


def _write_open_block_mm(path: Path) -> None:
    _block_stl(path, 1000.0, drop_face=True)


def _size_line(stdout: str) -> list[float]:
    """The size in meters, from the line that gives it in millimeters."""
    line = next(line for line in stdout.splitlines() if line.startswith("size: "))
    sides_mm = line.removeprefix("size: ").removesuffix(" mm").split(" x ")
    return [float(side_mm) / 1000.0 for side_mm in sides_mm]


def test_cli_builds_the_registry_of_the_composition_root() -> None:
    from mrfoundry.app.cli import build_registry
    from mrfoundry.cad import StepReader
    from mrfoundry.geometry.model_readers import StlReader

    registry = build_registry()
    assert registry.suffixes == frozenset({".stl", ".step", ".stp"})
    assert isinstance(registry.reader_for("a.stl"), StlReader)
    # The STEP reader is a stand-in that loads mrfoundry.cad (OCP) only when it reads a file.
    step_reader = registry.reader_for("a.STP")
    assert step_reader.name == StepReader.name
    assert step_reader.suffixes == StepReader.suffixes
    assert step_reader.declares_units == StepReader.declares_units
    # ADR 0008: no reader is discovered through package entry points.
    assert not metadata.entry_points(group="mrfoundry.geometry.readers")


def test_console_script_is_declared() -> None:
    scripts = metadata.entry_points(group="console_scripts")
    assert any(ep.name == "mrf" and ep.value == "mrfoundry.app.cli_entry:main" for ep in scripts)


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
    assert "mold top: not set" in info.stdout
    assert "parting plane: not set" in info.stdout
    assert _size_line(info.stdout) == pytest.approx(list(BLOCK_M), rel=1e-6)


def test_info_prints_the_mold_top(project_of: ProjectOf) -> None:
    from mrfoundry.project import MoldOrientation, save_project

    project = project_of("block.stl", _write_block_mm)
    loaded = load_project(project)
    reference = loaded.project.casting_model
    assert reference is not None
    oriented = reference.model_copy(update={"mold_orientation": MoldOrientation.from_axis("-y")})
    updated = loaded.project.model_copy(update={"casting_model": oriented})
    save_project(updated, project, loaded.files, provenance=loaded.provenance)

    info = _mrf("info", project)

    assert info.returncode == 0, info.stderr
    assert "mold top: -y" in info.stdout
    assert "parting plane: not set" in info.stdout


def test_info_prints_the_parting_plane(project_of: ProjectOf) -> None:
    from mrfoundry.project import MoldOrientation, PartingPlane, save_project

    project = project_of("block.stl", _write_block_mm)
    loaded = load_project(project)
    reference = loaded.project.casting_model
    assert reference is not None
    parted = reference.model_copy(
        update={
            "mold_orientation": MoldOrientation.from_axis("+z"),
            "parting_plane": PartingPlane(offset_m=0.025),
        }
    )
    updated = loaded.project.model_copy(update={"casting_model": parted})
    save_project(updated, project, loaded.files, provenance=loaded.provenance)

    info = _mrf("info", project)

    assert info.returncode == 0, info.stderr
    assert "mold top: +z" in info.stdout
    assert "parting plane: 25 mm along the mold top (flat)" in info.stdout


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
    assert "unit_assumed" not in load_project(project).provenance.steps[0].parameters
    info = _mrf("info", project)
    assert info.returncode == 0, info.stderr
    assert "reader: step" in info.stdout
    assert "source unit: mm\n" in info.stdout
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


def test_import_analyze_info_on_stl(project_of: ProjectOf) -> None:
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")

    summary, info = _analyze_then_info(project)

    assert _line(summary, "analysis: ") == "analysis: mrfoundry.analysis.distance_field v7"
    assert _line(summary, "grid: ").endswith(" voxels")
    assert _line(summary, "spacing: ").endswith(" mm")
    assert _line(summary, "thinnest wall: ").startswith("thinnest wall: ")
    assert _line(summary, "warnings: ") == "warnings: 0"
    assert _line(summary, "results file: ") == "results file: results/distance_field_001.npz"
    assert "distance_field" in _line(summary, "timings: ")
    max_distance_mm = float(_line(summary, "max distance: ").split()[2])
    # Largest inscribed sphere of the 40 mm thick block, on any grid.
    assert max_distance_mm == 20.0
    # Beside it the largest value at a voxel center, within one voxel.
    spacing_mm = max(float(v) for v in _line(summary, "spacing: ")[9:-3].split(" x "))
    sampled_mm = float(_line(summary, "max distance: ").rpartition(": ")[2].split()[0])
    assert 20.0 - spacing_mm <= sampled_mm <= 20.0
    assert "analyses: 1" in info
    assert "  results file: results/distance_field_001.npz" in info
    # The block's faces lie on voxel faces, so V is exact: 120 x 80 x 40 mm gives
    # V = 384 cm3, A = 352 cm2 and M = V/A = 10.91 mm (the whole casting, ADR 0005).
    modulus_line = "modulus: 10.91 mm (V = 384 cm3, A = 352 cm2)"
    assert _line(summary, "modulus: ") == modulus_line
    assert f"  {modulus_line}" in info
    # How the volume was taken is always shown next to it. An exact one has no deviation, and no
    # surface is missing from A here.
    volume_line = "modulus volume: exact, from the part of every voxel that is metal"
    assert _line(summary, "modulus volume: ") == volume_line
    assert f"  {volume_line}" in info
    lines = summary.splitlines()
    assert lines.index(volume_line) == lines.index(modulus_line) + 1
    assert "modulus voxel volume deviation" not in summary + info
    assert "modulus interval" not in summary + info
    comparison = _line(summary, "shape-factor comparison")
    assert "(not the modulus)" in comparison
    record = load_project(project).project.analyses[0]
    r_mm = record.max_distance_m * 1000.0
    assert f"r/1 = {r_mm:.4g} mm (plate)" in comparison
    assert f"r/3 = {r_mm / 3:.4g} mm (sphere)" in comparison
    assert record.modulus is not None
    assert record.modulus.modulus_m == pytest.approx(0.384e-3 / 0.0352)
    assert record.input_model.path == "input/block.stl"
    assert record.results_file == "results/distance_field_001.npz"


def test_no_volume_method_when_no_voxel_lies_in_the_casting(tmp_path: Path) -> None:
    # Two 10 mm cubes 90 mm apart, the example of docs/cli.md: V = 0 is not an exact volume.
    left = trimesh.creation.box((10.0, 10.0, 10.0))
    right = left.copy()
    right.apply_translation((100.0, 0.0, 0.0))
    model = tmp_path / "gap.stl"
    cubes = trimesh.util.concatenate([left, right])
    assert isinstance(cubes, trimesh.Trimesh)
    cubes.export(model)
    project = tmp_path / "gap.mrcast"
    assert _mrf("import", model, "--unit", "mm", "-o", project).returncode == 0
    analyzed = _mrf("analyze", project, "--spacing-mm", "1000")
    assert analyzed.returncode == 0, analyzed.stderr
    assert "no voxel center lies inside the solid" in analyzed.stderr
    info = _mrf("info", project)
    assert info.returncode == 0, info.stderr
    report = tmp_path / "gap.html"
    assert _mrf("report", project, "-o", report).returncode == 0

    for text in (analyzed.stdout, info.stdout):
        assert "modulus: undefined (V = 0 cm3, A = 0 cm2)" in text
        assert "modulus volume:" not in text
        assert "exact" not in text
    html = report.read_text(encoding="utf-8")
    assert "<th>Modulus volume V</th>" in html
    assert "Modulus volume method" not in html


def test_info_on_an_analysis_stored_before_the_modulus(
    tmp_path: Path, project_of: ProjectOf
) -> None:
    project = project_of("block.stl", _write_block_mm)
    assert _mrf("analyze", project, "--no-field").returncode == 0
    older = tmp_path / "older.mrcast"
    with zipfile.ZipFile(project) as source, zipfile.ZipFile(older, "w") as out:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "project.json":
                document = json.loads(data)
                for entry in document["analyses"]:
                    del entry["modulus"]
                data = json.dumps(document).encode("utf-8")
            out.writestr(info, data)

    shown = _mrf("info", older)

    assert shown.returncode == 0, shown.stderr
    assert "  modulus: not computed (analysis stored before the modulus was added)" in shown.stdout


def test_import_analyze_info_on_step(project_of: ProjectOf) -> None:
    project = project_of("casting.step", _write_casting_step)

    summary, info = _analyze_then_info(project)

    assert "analysis: mrfoundry.analysis.distance_field v7" in summary
    assert "analyses: 1" in info
    loaded = load_project(project)
    record = loaded.project.analyses[0]
    assert record.input_model.path == "input/casting.step"
    assert record.input_model.source_unit == "mm"
    assert record.results_file in loaded.files
    # The thinnest wall is the cylinder (40 mm), estimated after the grid refinement settled.
    wall = _line(summary, "thinnest wall: ")
    assert ", settled after " in wall
    # An estimate is printed with its stated uncertainty, two voxels of the grid it was taken on.
    wall_mm = float(wall.split()[2])
    assert record.thinnest_wall_m is not None
    uncertainty_m = record.thinnest_wall_uncertainty_m
    assert uncertainty_m is not None
    grid: dict[str, Any] = dict(record.grid)
    (settled,) = [p for p in grid["generation"]["estimate_passes"] if p["selected"]]
    assert settled["spacing_m"] > max(record.spacing_m)
    assert uncertainty_m == pytest.approx(2.0 * settled["spacing_m"])
    assert f" on voxels of {format_length_mm(settled['spacing_m'])} mm, " in wall
    value, plus_minus = format_with_uncertainty_mm(record.thinnest_wall_m, uncertainty_m)
    assert wall.startswith(f"thinnest wall: {value} mm \u00b1 {plus_minus} mm (estimated, ")
    assert abs(wall_mm - 40.0) <= 2.0 * settled["spacing_m"] * 1000.0
    assert _line(summary, "warnings: ") == "warnings: 0"


def test_analyze_with_a_given_thinnest_wall(project_of: ProjectOf) -> None:
    project = project_of("casting.step", _write_casting_step)

    analyzed = _mrf("analyze", project, "--thinnest-wall-mm", "40", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    assert _line(analyzed.stdout, "thinnest wall: ").startswith("thinnest wall: 40 mm (given, ")
    record = load_project(project).project.analyses[0]
    assert record.thinnest_wall_source == "given"
    assert record.thinnest_wall_m == pytest.approx(0.04, rel=1e-12)
    assert max(record.spacing_m) <= 0.01
    assert _mrf("analyze", project, "--thinnest-wall-mm", "0").returncode == 2


MISSING_PART = "hint: part of the solid is missing from the voxel grid; "
FINER_SPACING_OR_WALL_INSTEAD = (
    "give a finer voxel spacing with --spacing-mm, or replace --spacing-mm with the thinnest "
    "wall in --thinnest-wall-mm"
)
ADD_SECTION_THICKNESS = (
    "if the thinner section or place matters, keep --spacing-mm and add its thickness with "
    "--thinnest-wall-mm"
)


def _hint(stderr: str) -> str:
    """The only ``hint:`` line of ``stderr``."""
    (hint,) = [line for line in stderr.splitlines() if line.startswith("hint:")]
    return hint


def _write_dumbbell_mm(path: Path) -> None:
    """Two 40 mm cubes joined by a 40 mm long bar of 10 x 10 mm (issue #2406)."""
    from mrfoundry.geometry import t0

    dumbbell = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
            ((0.04, 0.015, 0.015), (0.08, 0.025, 0.025)),
            ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04)),
        ]
    )
    trimesh.Trimesh(np.asarray(dumbbell.vertices) * 1000.0, dumbbell.faces, process=False).export(
        path, file_type="stl"
    )


def _write_cube_with_fin_mm(path: Path) -> None:
    """A 400 mm cube with a fin of 0.5 mm, between the voxel centers of a grid of 4 M cells."""
    from mrfoundry.geometry import t0

    fin = t0.boxes_union_mesh(
        [((0.0, 0.0, 0.0), (0.4, 0.4, 0.4)), ((0.4, 0.21, 0.0), (0.5, 0.2105, 0.4))]
    )
    trimesh.Trimesh(np.asarray(fin.vertices) * 1000.0, fin.faces, process=False).export(
        path, file_type="stl"
    )


@pytest.mark.parametrize("command", ["analyze", "run"])
def test_the_hint_does_not_advise_an_option_that_cannot_help(
    project_of: ProjectOf, command: str
) -> None:
    project = project_of("dumbbell.stl", _write_dumbbell_mm, "--unit", "mm")

    def hint(*options: str) -> str:
        done = _mrf(command, project, *options, "--no-field")
        assert done.returncode == 0, done.stderr
        return _hint(done.stderr)

    # Too few voxels across the estimated wall: the spacing was given already.
    assert hint("--spacing-mm", "4") == f"hint: {FINER_SPACING_OR_WALL_INSTEAD}"
    # Part of the solid is missing: only the given spacing decides the grid.
    assert hint("--spacing-mm", "500", "--thinnest-wall-mm", "10") == (
        MISSING_PART + "give a finer voxel spacing with --spacing-mm"
    )
    assert hint("--spacing-mm", "500") == MISSING_PART + FINER_SPACING_OR_WALL_INSTEAD
    # The thinnest wall was given, it is too large, and the grid that is refined for the hot spots
    # still misses the fin.
    project = project_of("fin.stl", _write_cube_with_fin_mm, "--unit", "mm")
    assert hint("--thinnest-wall-mm", "900") == (
        MISSING_PART + "give a finer voxel spacing with --spacing-mm or a smaller thinnest wall "
        "with --thinnest-wall-mm"
    )


def _write_stepped_cube_mm(path: Path, step_height_mm: float) -> None:
    """A 40 mm cube and a 10 x 40 mm step of the given height (issue #2635)."""
    from mrfoundry.geometry import t0

    stepped = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
            ((0.04, 0.0, 0.0), (0.05, 0.04, step_height_mm / 1000.0)),
        ]
    )
    trimesh.Trimesh(np.asarray(stepped.vertices) * 1000.0, stepped.faces, process=False).export(
        path, file_type="stl"
    )


def _write_grooved_block_mm(path: Path) -> None:
    """100 x 80 x 40 mm with a V groove 33 mm deep and 40 mm wide."""
    outline = [(50, 7), (30, 40), (0, 40), (0, 0), (100, 0), (100, 40), (70, 40)]
    n = len(outline)
    points = [(x, y, z) for z in (0.0, 80.0) for x, y in outline]
    faces = [(0, k + 1, k) for k in range(1, n - 1)]  # the root of the groove sees all corners
    faces += [(n, n + k, n + k + 1) for k in range(1, n - 1)]
    for k in range(n):
        m = (k + 1) % n
        faces += [(k, m, n + m), (k, n + m, n + k)]
    trimesh.Trimesh(points, faces, process=False).export(path, file_type="stl")


def _write_block_with_pore_mm(path: Path) -> None:
    """80 x 80 x 40 mm with a round pore of 3 mm, 2.2 mm below the top."""
    block = trimesh.creation.box((80.0, 80.0, 40.0))
    pore = trimesh.creation.icosphere(subdivisions=2, radius=1.5)
    pore.apply_translation((0.0, 0.0, 20.0 - 2.2 - 1.5))
    pore.invert()
    trimesh.Trimesh(
        *trimesh.util.append_faces([block.vertices, pore.vertices], [block.faces, pore.faces]),
        process=False,
    ).export(path, file_type="stl")


def _write_cube_with_a_30_mm_step(path: Path) -> None:
    _write_stepped_cube_mm(path, 30.0)


def _write_cube_with_a_10_mm_step(path: Path) -> None:
    _write_stepped_cube_mm(path, 10.0)


@pytest.mark.parametrize("command", ["analyze", "run"])
def test_the_hint_asks_for_the_thickness_of_a_section_next_to_a_thicker_one(
    project_of: ProjectOf, command: str
) -> None:
    project = project_of("step_30.stl", _write_cube_with_a_30_mm_step, "--unit", "mm")

    # Here a finer spacing does not remove the warning, so the hint does not ask for one.
    for spacing_mm in ("2", "0.8"):
        done = _mrf(command, project, "--spacing-mm", spacing_mm, "--no-field")
        assert done.returncode == 0, done.stderr
        assert done.stderr.count("warning:") == 1
        assert "next to a thicker one is not counted as a wall" in done.stderr
        assert _hint(done.stderr) == f"hint: {ADD_SECTION_THICKNESS}"

    # What the hint advises removes the warning.
    done = _mrf(command, project, "--spacing-mm", "2", "--thinnest-wall-mm", "30", "--no-field")
    assert done.returncode == 0, done.stderr
    assert "warning:" not in done.stderr
    assert "hint:" not in done.stderr


def test_too_few_voxels_across_the_section_keep_the_hint_at_a_finer_spacing(
    project_of: ProjectOf,
) -> None:
    import argparse
    import io

    from mrfoundry.app.cli_analysis import _print_analysis_notes

    # A step 10 mm high has fewer than 4 voxels of 3 mm across it: its thickness would not help.
    project = project_of("step_10.stl", _write_cube_with_a_10_mm_step, "--unit", "mm")
    done = _mrf("analyze", project, "--spacing-mm", "3", "--no-field")
    assert done.returncode == 0, done.stderr
    assert "the metal is only about 10 mm thick at " in done.stderr
    assert "which get fewer voxels across them than required" in done.stderr
    assert _hint(done.stderr) == f"hint: {FINER_SPACING_OR_WALL_INSTEAD}"

    # Without --spacing-mm there is no spacing to keep.
    err = io.StringIO()
    record = load_project(project).project.analyses[0]
    _print_analysis_notes(record, err, argparse.Namespace(spacing_mm=None))
    assert _hint(err.getvalue()) == (
        "hint: give the thinnest wall with --thinnest-wall-mm or the voxel spacing with "
        "--spacing-mm"
    )


def test_a_narrow_place_alone_is_answered_by_its_thickness(project_of: ProjectOf) -> None:
    """The pore leaves 2.2 mm of metal at one point, and the grid has 3.4 voxels across it."""
    project = project_of("pore.stl", _write_block_with_pore_mm, "--unit", "mm")
    done = _mrf("analyze", project, "--no-field")
    assert done.returncode == 0, done.stderr
    assert done.stderr.count("warning:") == 1
    assert "the metal is only about 2.2 mm thick at (0, 0, 18.9) mm" in done.stderr
    assert _hint(done.stderr) == (
        "hint: if that place matters, give its thickness with --thinnest-wall-mm"
    )
    done = _mrf("analyze", project, "--thinnest-wall-mm", "2.2", "--no-field")
    assert done.returncode == 0, done.stderr
    assert "warning:" not in done.stderr


@pytest.mark.parametrize(
    ("spacing_mm", "hint"), [("2", FINER_SPACING_OR_WALL_INSTEAD), ("1.6", ADD_SECTION_THICKNESS)]
)
def test_the_hint_about_a_narrow_place_asks_for_the_spacing_it_needs(
    project_of: ProjectOf, spacing_mm: str, hint: str
) -> None:
    """7 mm over a groove have 3.5 voxels of 2 mm, and 4.4 of 1.6 mm. Its thickness alone would
    leave the grid of 2 mm as it is."""
    project = project_of("groove.stl", _write_grooved_block_mm, "--unit", "mm")
    done = _mrf("analyze", project, "--spacing-mm", spacing_mm, "--no-field")
    assert done.returncode == 0, done.stderr
    assert "the metal is only about 7 mm thick at (" in done.stderr
    assert _hint(done.stderr) == f"hint: {hint}"


def test_a_resolved_section_does_not_hide_the_hint_about_a_narrow_place(
    project_of: ProjectOf,
) -> None:
    import argparse
    import io

    from mrfoundry.app.cli_analysis import _print_analysis_notes
    from mrfoundry.mesh.narrow_places import PLACE_RESOLVED
    from mrfoundry.mesh.resolution import HIDDEN_SECTION_QUANTITY, SECTION_RESOLVED

    project = project_of("pore.stl", _write_block_with_pore_mm, "--unit", "mm")
    done = _mrf("analyze", project, "--no-field")
    assert done.returncode == 0, done.stderr
    record = load_project(project).project.analyses[0]
    (place,) = record.warnings
    section = place.model_copy(
        update={"quantity": HIDDEN_SECTION_QUANTITY, "message": f"a section; {SECTION_RESOLVED}"}
    )

    def notes(*warnings: AnalysisWarning) -> str:
        err = io.StringIO()
        changed = record.model_copy(update={"warnings": list(warnings)})
        _print_analysis_notes(changed, err, argparse.Namespace(spacing_mm=None))
        return err.getvalue()

    fine = place.model_copy(update={"message": f"a place; {PLACE_RESOLVED}"})
    for resolved in ([section], [fine], [section, fine]):
        assert "hint:" not in notes(*resolved)
    hint = "hint: if that place matters, give its thickness with --thinnest-wall-mm"
    assert _hint(notes(section, place)) == _hint(notes(place)) == hint
    # One place is fine on the grid and the other one is not (issue #3143).
    assert _hint(notes(fine, place)) == _hint(notes(place, fine)) == hint


def test_analyze_states_the_largest_error_of_a_flat_wall(project_of: ProjectOf) -> None:
    from mrfoundry.geometry import t0

    def write_u_profile(path: Path) -> None:
        t0.boxes_union_mesh(
            (
                ((0.0, 0.0, 0.0), (80.0, 60.0, 12.0)),
                ((0.0, 0.0, 0.0), (9.0, 60.0, 50.0)),
                ((71.0, 0.0, 0.0), (80.0, 60.0, 50.0)),
            )
        ).export(path)

    # Issue #2480: 6 voxels of 1.6 mm make 9.6 mm of a wall 9 mm thick, and no warning says so.
    project = project_of("u_profile.stl", write_u_profile, "--unit", "mm")
    done = _mrf("analyze", project, "--spacing-mm", "1.6", "--no-field")
    assert done.returncode == 0, done.stderr
    title = "flat walls along the grid axes: "
    line = _line(done.stdout, title)
    assert line.startswith(
        f"{title}largest thickness error 6.7 %: the wall from x = 0 to 9 mm is too thick on the "
        "grid (9 mm thick, 9.6 mm on the grid = 6 voxels, area "
    )
    assert "; these walls make up about " in line
    assert line.endswith(
        " % of the surface; --spacing-mm 1 would leave no error on them, with 3.7 times as many "
        "voxels"
    )
    # The advice holds, and the line is not stored.
    done = _mrf("analyze", project, "--spacing-mm", "1", "--no-field")
    assert _line(done.stdout, title).startswith(
        f"{title}no thickness error on the grid; these walls make up about "
    )
    assert title not in _mrf("info", project).stdout


@pytest.mark.parametrize(
    ("gap_mm", "given_mm", "proposal"),
    [
        # Issue #3197: a grid of 5 mm fits the walls better, but joins the bodies. The given
        # spacings are those that the wall of 33 mm asks for.
        (2.0, "6.408", None),
        # Bodies that nearly touch on the grid, and a proposal of less than half the gap.
        (6.0, "5.714", "; --spacing-mm 2.962 would leave at most "),
    ],
)
def test_analyze_proposes_no_spacing_that_could_join_bodies(
    project_of: ProjectOf, gap_mm: float, given_mm: str, proposal: str | None
) -> None:
    def write_two_bodies(path: Path) -> None:
        casting = trimesh.creation.box(bounds=[(0, 0, 0), (60, 60, 33)])
        riser = trimesh.creation.box(bounds=[(10, 10, 33 + gap_mm), (50, 50, 71 + gap_mm)])
        joined = trimesh.util.concatenate([casting, riser])
        assert isinstance(joined, trimesh.Trimesh)
        joined.export(path)

    project = project_of(f"two_bodies_{gap_mm:g}.stl", write_two_bodies, "--unit", "mm")
    done = _mrf("analyze", project, "--spacing-mm", given_mm, "--no-field")
    assert done.returncode == 0, done.stderr
    assert "warning: separate bodies of the casting model nearly touch, 1 pair (0 " in done.stderr
    line = _line(done.stdout, "flat walls along the grid axes: ")
    assert line.startswith("flat walls along the grid axes: largest thickness error ")
    if proposal is None:
        assert line.endswith(" % of the surface")
    else:
        assert proposal in line


def test_the_lines_about_flat_walls_name_missing_walls_and_do_not_round_an_error_away() -> None:
    from mrfoundry.app.cli_analysis import _flat_walls_lines
    from mrfoundry.app.flat_walls_text import percent_text
    from mrfoundry.geometry import t0
    from mrfoundry.geometry.surface_mesh import SurfaceMesh
    from mrfoundry.mesh import generate_voxel_grid

    title = "flat walls along the grid axes: "

    def lines(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> list[str]:
        mesh = t0.boxes_union_mesh(boxes)
        surface = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
        return _flat_walls_lines(generate_voxel_grid(surface, 0.004).grid, surface, ())

    base = ((0.0, 0.0, 0.0), (0.08, 0.06, 0.02))
    first, second = lines(base, ((0.0402, 0.0, 0.0), (0.0409, 0.06, 0.06)))
    assert first.startswith(f"{title}no thickness error on the grid; these walls make up about ")
    assert second == (
        "flat walls missing on the grid: 1, the one with the largest area from x = 40.2 to 40.9 mm "
        "(0.7 mm thick, area 24 cm2)"
    )
    (line,) = lines(base, ((0.0, 0.0, 0.0), (0.020001, 0.06, 0.06)))
    assert "is too thin on the grid (20.001 mm thick, 20 mm on the grid = 5 voxels, " in line
    sphere = t0.sphere(0.03).mesh
    (line,) = _flat_walls_lines(generate_voxel_grid(sphere, 0.004).grid, sphere, ())
    assert line == f"{title}none found, so no thickness error is stated"
    assert [
        percent_text(0.0121, up=True),
        percent_text(0.0121),
        percent_text(0.121, up=True),
    ] == [
        "1.3",
        "1.2",
        "13",
    ]


def test_without_the_grid_options_the_hint_names_both(project_of: ProjectOf) -> None:
    import argparse
    import io

    from mrfoundry.app.cli_analysis import _print_analysis_notes

    project = project_of("dumbbell.stl", _write_dumbbell_mm, "--unit", "mm")
    # Coarse grids give the warnings; the records are then printed as if no option was given.
    for spacing_mm in ("500", "4"):
        done = _mrf("analyze", project, "--spacing-mm", spacing_mm, "--no-field")
        assert done.returncode == 0, done.stderr
    hints = []
    for record in load_project(project).project.analyses:
        err = io.StringIO()
        _print_analysis_notes(record, err, argparse.Namespace(spacing_mm=None))
        hints.append(_hint(err.getvalue()))
    assert hints == [
        MISSING_PART + "give a finer voxel spacing with --spacing-mm or the thinnest wall with "
        "--thinnest-wall-mm",
        "hint: give the thinnest wall with --thinnest-wall-mm or the voxel spacing with "
        "--spacing-mm",
    ]


def test_no_hint_advises_a_finer_spacing_when_the_cell_limit_set_the_grid(
    project_of: ProjectOf,
) -> None:
    import argparse
    import io

    from mrfoundry.app.cli_analysis import _print_analysis_notes
    from mrfoundry.mesh.fill_check import UNRESOLVED_GAP_QUANTITY, UNRESOLVED_SURFACE_QUANTITY
    from mrfoundry.mesh.generate import CELL_LIMIT_QUANTITY
    from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY
    from mrfoundry.project import AnalysisWarning

    project = project_of("dumbbell.stl", _write_dumbbell_mm, "--unit", "mm")
    done = _mrf("analyze", project, "--spacing-mm", "4", "--no-field")
    assert done.returncode == 0, done.stderr
    record = load_project(project).project.analyses[0]

    def hint(*quantities: str) -> str:
        warnings = [
            AnalysisWarning(code="out_of_range", message="-", quantity=quantity, value=1.0)
            for quantity in quantities
        ]
        err = io.StringIO()
        shown = record.model_copy(
            update={
                "warnings": warnings,
                "thinnest_wall_source": "estimated",
                "thinnest_wall_m": None,
            }
        )
        _print_analysis_notes(shown, err, argparse.Namespace(spacing_mm=None))
        return _hint(err.getvalue())

    limit = "the cell limit does not allow a finer voxel spacing for this model"
    for quantity in (UNRESOLVED_GAP_QUANTITY, UNRESOLVED_SURFACE_QUANTITY, NEAR_BODIES_QUANTITY):
        assert "--spacing-mm" in hint(quantity)
        at_limit = hint(CELL_LIMIT_QUANTITY, quantity)
        assert limit in at_limit
        assert "--spacing-mm" not in at_limit


def test_analyze_hints_at_explicit_input_when_the_estimate_is_unreliable(
    project_of: ProjectOf,
) -> None:
    project = project_of("block.stl", _write_block_mm)

    analyzed = _mrf("analyze", project, "--spacing-mm", "15", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    assert "thinnest-wall estimate are unreliable" in analyzed.stderr
    # The spacing was given, so the grid follows a thinnest wall only without --spacing-mm.
    assert _hint(analyzed.stderr) == f"hint: {FINER_SPACING_OR_WALL_INSTEAD}"


def test_analyze_hints_at_the_repair_of_an_unknown_orientation(tmp_path: Path) -> None:
    # Issue #2520: half of the casting block faces the wrong way, so the overlap is empty.
    block = trimesh.creation.box(bounds=[[0, 0, 0], [120, 80, 40]])
    riser = trimesh.creation.box(bounds=[[30, 10, 0], [90, 70, 120]])
    vertices = np.vstack([block.vertices, riser.vertices])
    faces = np.vstack([block.faces, riser.faces + len(block.vertices)])
    faces[:6] = faces[:6, ::-1]
    model = tmp_path / "block.stl"
    trimesh.Trimesh(vertices, faces, process=False).export(model, file_type="stl")
    project = tmp_path / "block.mrcast"
    assert _mrf("import", model, "-o", project).returncode == 0

    analyzed = _mrf("analyze", project, "--spacing-mm", "4", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    assert "warning: the voxel volume was not checked against the model" in analyzed.stderr
    (hint,) = [line for line in analyzed.stderr.splitlines() if line.startswith("hint:")]
    assert "repair the orientation of the triangles in CAD first" in hint
    assert "--spacing-mm" not in hint


def test_analyze_hints_at_a_finer_spacing_when_a_thin_wall_is_lost(tmp_path: Path) -> None:
    # A 2 mm fin on the block falls between the voxel centers of a 10 mm grid (issue #21).
    from mrfoundry.geometry import t0

    fin = t0.boxes_union_mesh(
        [((0.0, 0.0, 0.0), tuple(BLOCK_M)), ((0.0611, 0.0, 0.04), (0.0631, 0.08, 0.08))]
    )
    model = tmp_path / "fin.stl"
    trimesh.Trimesh(np.asarray(fin.vertices) * 1000.0, fin.faces, process=False).export(
        model, file_type="stl"
    )
    project = tmp_path / "fin.mrcast"
    assert _mrf("import", model, "-o", project).returncode == 0

    analyzed = _mrf("analyze", project, "--spacing-mm", "10", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    assert "warning: part of the solid is not resolved by the voxel grid" in analyzed.stderr
    assert "hint: part of the solid is missing from the voxel grid" in analyzed.stderr
    assert "--thinnest-wall-mm" in analyzed.stderr
    record = load_project(project).project.analyses[0]
    assert "unresolved_surface_fraction" in {w.quantity for w in record.warnings}


def _write_c_section_mm(path: Path, slot: float = 0.004) -> None:
    """Two 80 x 80 x 30 mm arms 4 mm apart, joined by a 20 mm back wall (``slot`` in meters)."""
    from mrfoundry.geometry import t0

    arm, size, back = 0.03, 0.08, 0.02
    top = arm + slot
    section = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (size, size, arm)),
            ((0.0, 0.0, top), (size, size, top + arm)),
            ((0.0, 0.0, 0.0), (back, size, top + arm)),
        ]
    )
    trimesh.Trimesh(np.asarray(section.vertices) * 1000.0, section.faces, process=False).export(
        path, file_type="stl"
    )


def test_a_closed_gap_is_not_determined_and_hints_only_at_the_spacing(
    project_of: ProjectOf,
) -> None:
    # On 8 mm voxels the slot is closed (finding 1 of the review of #306).
    project = project_of("c_section.stl", _write_c_section_mm)

    analyzed = _mrf("analyze", project, "--spacing-mm", "8", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    assert "thinnest wall: not determined" in analyzed.stdout
    assert "thinnest wall: not found" not in analyzed.stdout
    assert "warning: part of the solid is not resolved by the voxel grid" in analyzed.stderr
    assert "gaps narrower than a voxel" in analyzed.stderr
    assert "hint: a gap narrower than a voxel is closed" in analyzed.stderr
    assert "--spacing-mm" in analyzed.stderr
    assert "--thinnest-wall-mm" not in analyzed.stderr.split("hint:")[-1]
    record = load_project(project).project.analyses[0]
    assert "unresolved_gap_fraction" in {w.quantity for w in record.warnings}


def test_the_hint_about_a_closed_gap_rules_the_thinnest_wall_out_only_next_to_a_spacing(
    project_of: ProjectOf,
) -> None:
    """Issue #3236: without ``--spacing-mm`` a thin enough wall makes the grid finer."""
    project = project_of("narrow_slot.stl", functools.partial(_write_c_section_mm, slot=0.0007))

    def analyzed(*options: str) -> str:
        done = _mrf("analyze", project, *options, "--no-field")
        assert done.returncode == 0, done.stderr
        return done.stderr

    finer = (
        "hint: a gap narrower than a voxel is closed on the voxel grid; if it is real, give a "
        "finer voxel spacing with --spacing-mm"
    )
    bodies = "; if separate bodies touch there, join them in the CAD program"
    # 30 mm leave the grid of about 1 million cells, whose voxels of 0.75 mm close the slot. 1.6 mm
    # give voxels of 0.4 mm, which show it.
    assert _hint(analyzed("--thinnest-wall-mm", "30")) == finer + bodies
    assert "hint:" not in analyzed("--thinnest-wall-mm", "1.6")
    # Next to a given spacing the thinnest wall leaves the grid as it is.
    no_help = " (the thinnest wall does not change this)"
    assert _hint(analyzed("--spacing-mm", "8")) == finer + no_help + bodies
    both = analyzed("--spacing-mm", "8", "--thinnest-wall-mm", "30")
    assert _hint(both) == finer + no_help + bodies


def _open_housing_stl(path: Path) -> Path:
    """Open housing of 300 x 200 x 150 mm with 6 mm walls and a 100 mm boss (issue #21)."""
    from mrfoundry.geometry import t0

    w, d, h, t = 0.3, 0.2, 0.15, 0.006
    housing = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (w, d, t)),
            ((0.0, 0.0, 0.0), (t, d, h)),
            ((w - t, 0.0, 0.0), (w, d, h)),
            ((0.0, 0.0, 0.0), (w, t, h)),
            ((0.0, d - t, 0.0), (w, d, h)),
            ((0.1, 0.05, t), (0.2, 0.15, t + 0.1)),
        ]
    )
    trimesh.Trimesh(np.asarray(housing.vertices) * 1000.0, housing.faces, process=False).export(
        path, file_type="stl"
    )
    return path


def test_the_reason_for_no_thinnest_wall_is_the_gap_between_two_bodies(tmp_path: Path) -> None:
    # Two 40 mm cubes with a gap of 1 mm, turned by 30 degrees so that no grid plane lies in the
    # gap: voxels of 4 mm join them. No wall is lost, and the only warning names the two bodies.
    cubes = trimesh.util.concatenate(
        [trimesh.creation.box(bounds=[(x, 0.0, 0.0), (x + 40.0, 40.0, 40.0)]) for x in (0.0, 41.0)]
    )
    assert isinstance(cubes, trimesh.Trimesh)
    cos, sin = math.cos(math.radians(30.0)), math.sin(math.radians(30.0))
    turn = np.array([[cos, sin, 0.0], [-sin, cos, 0.0], [0.0, 0.0, 1.0]])
    model, project = tmp_path / "cubes.stl", tmp_path / "cubes.mrcast"
    trimesh.Trimesh(np.asarray(cubes.vertices) @ turn, cubes.faces, process=False).export(
        model, file_type="stl"
    )
    assert _mrf("import", model, "-o", project).returncode == 0

    analyzed = _mrf("analyze", project, "--spacing-mm", "4", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    line = "thinnest wall: not determined (separate bodies nearly touch)"
    assert _line(analyzed.stdout, "thinnest wall: ") == line
    assert _line(analyzed.stdout, "warnings: ") == "warnings: 1"
    assert "warning: separate bodies of the casting model nearly touch, 1 pair" in analyzed.stderr
    assert "not resolved" not in analyzed.stdout + analyzed.stderr
    assert f"  {line}" in _mrf("info", project).stdout.splitlines()
    assert line in _mrf("mesh", project, "--spacing-mm", "4").stdout.splitlines()


def test_no_thinnest_wall_is_printed_when_part_of_the_solid_is_lost(tmp_path: Path) -> None:
    # Wave-5 finding F3: on 15 mm voxels the 6 mm walls vanish; the estimate saw only the
    # boss and printed "90 mm ... 6 voxels across" as if valid.
    project = tmp_path / "housing.mrcast"
    model = _open_housing_stl(tmp_path / "housing.stl")
    assert _mrf("import", model, "-o", project).returncode == 0

    analyzed = _mrf("analyze", project, "--spacing-mm", "15", "--no-field")

    assert analyzed.returncode == 0, analyzed.stderr
    not_determined = "thinnest wall: not determined (part of the solid is not resolved)"
    assert _line(analyzed.stdout, "thinnest wall: ") == not_determined
    assert "voxels across" not in analyzed.stdout.replace(str(tmp_path), "")
    # The warnings are kept, with the hint at a finer spacing. The modulus of the whole
    # casting is computed on the same grid, so it warns too (rule 11): much of the casting
    # surface has no voxel near it. Its volume comes from the volume fractions, which have the
    # metal of the lost walls too, so there is no warning about the volume.
    assert _line(analyzed.stdout, "warnings: ") == "warnings: 3"
    assert analyzed.stderr.count("warning: part of the solid is not resolved") == 2
    assert "warning: the modulus is unreliable" not in analyzed.stderr
    # So no deviation is printed, which would read as if the modulus were right. The interval
    # starts at the modulus of the model.
    assert "modulus voxel volume deviation" not in analyzed.stdout
    assert "carries this error" not in analyzed.stdout + analyzed.stderr
    mesh = trimesh.load_mesh(model, process=False)
    exact = f"{mesh.volume / mesh.area:.4g} mm"  # the file is in millimeters
    modulus = _line(analyzed.stdout, "modulus: ").removeprefix("modulus: ").split(" (")[0]
    interval = _line(analyzed.stdout, "modulus interval: ")
    assert interval.startswith(f"modulus interval: {exact} to {modulus} (")
    assert interval.endswith("% of the casting surface has no voxel near it and is missing from A)")
    assert "warning: the modulus may be too large" in analyzed.stderr
    assert f"lies between V/(A+U) = {exact} and V/A = {modulus}" in analyzed.stderr
    assert "hint: part of the solid is missing from the voxel grid" in analyzed.stderr
    info = _mrf("info", project)
    assert info.returncode == 0, info.stderr
    assert f"  {not_determined}" in info.stdout.splitlines()
    record = load_project(project).project.analyses[0]
    assert record.thinnest_wall_source == "estimated"
    assert record.thinnest_wall_m is None
    assert record.voxels_across_thinnest_wall is None


def test_analyze_with_spacing_and_no_field_warns_but_succeeds(project_of: ProjectOf) -> None:
    project = project_of("block.stl", _write_block_mm)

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


def test_analyze_errors(tmp_path: Path, project_of: ProjectOf) -> None:
    missing = _mrf("analyze", tmp_path / "missing.mrcast")
    assert missing.returncode == 1
    assert missing.stderr.startswith("error: project file not found")

    damaged = tmp_path / "damaged.mrcast"
    damaged.write_bytes(b"not a zip")
    assert _mrf("analyze", damaged).returncode == 1

    project = project_of("open.stl", _write_open_block_mm)
    open_surface = _mrf("analyze", project)
    assert open_surface.returncode == 1
    assert open_surface.stderr.splitlines()[-1].startswith("error:")
    assert load_project(project).project.analyses == []

    for bad in ("0", "-1", "nan", "abc"):
        result = _mrf("analyze", project, "--spacing-mm", bad)
        assert result.returncode == 2, bad
        assert "--spacing-mm" in result.stderr


def test_run_is_the_pipeline_entry_point_and_stores_the_analysis(project_of: ProjectOf) -> None:
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")

    ran = _mrf("run", project)

    assert ran.returncode == 0, ran.stderr
    assert ran.stderr == ""
    assert _line(ran.stdout, "pipeline: ") == "pipeline: analysis"
    assert _line(ran.stdout, "ran ").endswith("block.mrcast")
    assert _line(ran.stdout, "analysis: ") == f"analysis: {ANALYSIS_NAME} v{ANALYSIS_VERSION}"
    assert _line(ran.stdout, "warnings: ") == "warnings: 0"
    assert _line(ran.stdout, "results file: ") == "results file: results/distance_field_001.npz"
    assert _line(ran.stdout, "total time: ").endswith(" s")
    loaded = load_project(project)
    assert len(loaded.project.analyses) == 1
    assert loaded.project.analyses[0].results_file in loaded.files


def test_run_stores_the_same_analysis_as_analyze(project_of: ProjectOf) -> None:
    records = []
    for command in ("analyze", "run"):
        project = project_of("block.stl", _write_block_mm, "--unit", "mm")  # a new copy
        assert _mrf(command, project, "--thinnest-wall-mm", "40", "--no-field").returncode == 0
        records.append(load_project(project).project.analyses[0])
    analyzed, ran = records
    assert ran.name == analyzed.name
    assert ran.version == analyzed.version
    assert ran.spacing_m == analyzed.spacing_m
    assert ran.thinnest_wall_m == analyzed.thinnest_wall_m
    assert ran.max_distance_m == analyzed.max_distance_m
    assert ran.thinnest_wall_source == analyzed.thinnest_wall_source == "given"


def test_run_warnings_and_hint_go_to_stderr_and_keep_exit_code_0(project_of: ProjectOf) -> None:
    project = project_of("block.stl", _write_block_mm)

    ran = _mrf("run", project, "--spacing-mm", "15", "--no-field")

    assert ran.returncode == 0, ran.stderr
    assert "results file: none" in ran.stdout
    assert "warning: only" in ran.stderr
    assert _hint(ran.stderr) == f"hint: {FINER_SPACING_OR_WALL_INSTEAD}"


def test_run_errors_are_one_line_with_exit_code_1(tmp_path: Path, project_of: ProjectOf) -> None:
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
    assert broken.stdout == ""
    assert len(broken.stderr.splitlines()) == 1
    assert broken.stderr.startswith("error:")

    project = project_of("open.stl", _write_open_block_mm)
    open_surface = _mrf("run", project)
    assert open_surface.returncode == 1
    assert open_surface.stderr.splitlines()[-1].startswith("error:")
    assert load_project(project).project.analyses == []


@contextmanager
def _unwritable(project: Path) -> Iterator[None]:
    """Make saving over ``project`` fail: read-only file on Windows, read-only folder on POSIX.

    Windows honours the read-only attribute of a file when it is replaced; POSIX replaces a
    read-only file in a writable folder, so there the folder is made read-only instead.
    """
    guarded = project if os.name == "nt" else project.parent
    original = stat.S_IMODE(guarded.stat().st_mode)
    os.chmod(guarded, stat.S_IREAD if os.name == "nt" else stat.S_IRUSR | stat.S_IXUSR)
    try:
        yield
    finally:
        os.chmod(guarded, original)


@pytest.mark.skipif(
    os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores folder permissions",
)
@pytest.mark.parametrize("command", ["analyze", "run"])
def test_unwritable_project_is_one_error_line_and_leaves_the_project_unchanged(
    project_of: ProjectOf, command: str
) -> None:
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")
    before = project.read_bytes()

    with _unwritable(project):
        result = _mrf(command, project, "--no-field")

    assert result.returncode == 1
    errors = [line for line in result.stderr.splitlines() if line.startswith("error:")]
    assert len(errors) == 1
    assert len(result.stderr.splitlines()) == 1
    assert project.read_bytes() == before
    assert load_project(project).project.analyses == []


def test_run_usage_errors_exit_with_status_2(tmp_path: Path) -> None:
    assert _mrf("run").returncode == 2
    for bad in ("0", "-1", "nan", "abc"):
        result = _mrf("run", tmp_path / "x.mrcast", "--spacing-mm", bad)
        assert result.returncode == 2, bad
        assert "--spacing-mm" in result.stderr


def test_report_writes_a_self_contained_html_file(tmp_path: Path, project_of: ProjectOf) -> None:
    import hashlib

    project = project_of("block.stl", _write_block_mm, "--unit", "mm")
    assert _mrf("analyze", project, "--spacing-mm", "15", "--no-field").returncode == 0
    output = tmp_path / "report.html"

    reported = _mrf("report", project, "-o", output)

    assert reported.returncode == 0, reported.stderr
    assert reported.stdout == f"wrote {output}\n"
    report = output.read_text(encoding="utf-8")
    assert report.startswith("<!DOCTYPE html>")
    assert "Analysis 1: mrfoundry.analysis.distance_field" in report
    assert "Warnings (1)" in report
    assert hashlib.sha256(project.read_bytes()).hexdigest() in report

    again = _mrf("report", project, "-o", output)
    assert again.returncode == 1
    assert "already exists" in again.stderr
    assert _mrf("report", project, "-o", output, "--force").returncode == 0


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_report_file_mode_follows_the_umask(tmp_path: Path, project_of: ProjectOf) -> None:
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")
    output = tmp_path / "report.html"

    assert _mrf("report", project, "-o", output).returncode == 0

    mask = os.umask(0)
    os.umask(mask)
    assert stat.S_IMODE(output.stat().st_mode) == 0o666 & ~mask


def test_report_errors_exit_with_one(tmp_path: Path) -> None:
    missing = _mrf("report", tmp_path / "nope.mrcast", "-o", tmp_path / "r.html")
    assert missing.returncode == 1
    assert "project file not found" in missing.stderr
    damaged = tmp_path / "bad.mrcast"
    damaged.write_bytes(b"not a zip")
    result = _mrf("report", damaged, "-o", tmp_path / "r.html")
    assert result.returncode == 1
    assert result.stderr.startswith("error: ")
    assert not (tmp_path / "r.html").exists()
    assert _mrf("report", damaged).returncode == 2


def test_report_refuses_to_overwrite_the_project_itself(
    tmp_path: Path, project_of: ProjectOf
) -> None:
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")
    before = project.read_bytes()

    for output in (project, tmp_path / "." / "block.mrcast"):
        result = _mrf("report", project, "-o", output, "--force")
        assert result.returncode == 1
        assert "must differ from the project file" in result.stderr
        assert project.read_bytes() == before
    assert _mrf("info", project).returncode == 0


def test_missing_output_folder_names_the_folder_not_a_temporary_file(
    tmp_path: Path, project_of: ProjectOf
) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")
    missing = tmp_path / "nodir"

    for args in (
        ("import", model, "--unit", "mm", "-o", missing / "p.mrcast"),
        ("report", project, "-o", missing / "r.html"),
        ("export-step", project, missing / "b.step"),
    ):
        result = _mrf(*args)
        assert result.returncode == 1, args
        assert result.stderr.strip() == f"error: output folder not found: {missing}", args
    assert not missing.exists()


def test_output_path_that_is_a_folder_is_reported_plainly(
    tmp_path: Path, project_of: ProjectOf
) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")
    folder = tmp_path / "outdir"
    folder.mkdir()

    for args in (
        ("import", model, "--unit", "mm", "-o", folder),
        ("report", project, "-o", folder, "--force"),
        ("export-step", project, folder),
    ):
        result = _mrf(*args)
        assert result.returncode == 1, args
        assert result.stderr.strip() == f"error: output path is a folder: {folder}", args
    assert list(folder.iterdir()) == []  # no temporary file was left behind


def test_empty_output_path_is_reported_as_no_file_given(
    tmp_path: Path, project_of: ProjectOf
) -> None:
    model = _block_stl(tmp_path / "block.stl", 1000.0)
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")

    for args in (
        ("import", model, "--unit", "mm", "-o", ""),
        ("report", project, "-o", ""),
        ("export-step", project, ""),
    ):
        result = _mrf(*args)
        assert result.returncode == 1, args
        assert result.stderr.strip() == "error: no output file given", args


def test_absurd_spacing_hint_does_not_mention_max_cells(project_of: ProjectOf) -> None:
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")

    result = _mrf("analyze", project, "--spacing-mm", "1e-307")

    assert result.returncode == 1
    assert "max_cells=" in result.stderr  # the reason is kept
    assert result.stderr.count("max_cells") == 1  # but not the advice to raise it
    assert result.stderr.strip().endswith("use a coarser --spacing-mm")


def test_huge_cell_count_is_printed_in_short_form(project_of: ProjectOf) -> None:
    # Issue #2204: the count was written in full, about 900 digits.
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")

    result = _mrf("analyze", project, "--spacing-mm", "1e-300")

    assert result.returncode == 1
    assert re.fullmatch(
        r"error: the grid would have \d(\.\d{1,5})?e\+\d+ cells, more than max_cells=100000000; "
        r"use a coarser --spacing-mm",
        result.stderr.strip(),
    ), result.stderr


def test_absurd_thinnest_wall_is_printed_in_exponent_form(project_of: ProjectOf) -> None:
    project = project_of("block.stl", _write_block_mm, "--unit", "mm")

    result = _mrf("analyze", project, "--thinnest-wall-mm", "1e308", "--no-field")

    assert result.returncode == 0, result.stderr
    line = next(ln for ln in result.stdout.splitlines() if ln.startswith("thinnest wall: "))
    assert line.startswith("thinnest wall: 1e+308 mm"), line
    assert len(line) < 100
