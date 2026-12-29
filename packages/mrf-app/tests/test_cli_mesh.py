"""``mrf mesh``: the printed figures, the surface files and the untouched project.

The model is the T0 plate (20 mm wall, 100 mm square), imported from an STL generated in
``tmp_path``; no CAD files are committed.
"""

import errno
import io
import os
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import pyvista
import trimesh

from mrfoundry.app import cli, cli_mesh, report_export
from mrfoundry.core.units import mm_to_m
from mrfoundry.geometry import t0
from mrfoundry.mesh import GeneratedVoxelGrid, generate_voxel_grid, voxel_boundary_surface
from mrfoundry.mesh.generate import PEAK_BYTES_PER_CELL
from mrfoundry.project import Project, save_project
from mrfoundry.workflow.distance_analysis import ANALYSIS_GRID_CELLS

_SIZE_M = mm_to_m(100.0)
_WALL_M = mm_to_m(20.0)

_FINER_FOR_HOT_SPOTS = "(finer than the thinnest wall needs, for the hot spots)"


def _run(*args: str | Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


def _rows(stdout: str) -> dict[str, str]:
    return dict(line.split(": ", 1) for line in stdout.splitlines())


def _import(folder: Path, mesh: trimesh.Trimesh, name: str = "plate") -> Path:
    model = folder / f"{name}.stl"
    mesh.export(model, file_type="stl")
    project = folder / f"{name}.mrcast"
    code, _, err = _run("import", model, "-o", project)
    assert code == 0, err
    return project


def _plate() -> trimesh.Trimesh:
    solid = t0.plate(_WALL_M, _SIZE_M, _SIZE_M).mesh
    return trimesh.Trimesh(solid.vertices_m * 1000.0, solid.faces, process=False)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return _import(tmp_path, _plate())


def test_rows_of_a_given_wall(project: Path) -> None:
    before = project.read_bytes()
    code, out, err = _run("mesh", project, "--thinnest-wall-mm", "20")
    assert code == 0, err
    assert err == ""
    rows = _rows(out)
    # The wall needs only 5 mm (20 mm / 4). The grid of the analysis has up to 1 million cells:
    # 165 x 165 x 33 voxels on 100 x 100 x 20 mm, plus one empty layer per side.
    assert rows["spacing (x, y, z)"] == "0.6061 x 0.6061 x 0.6061 mm"
    assert rows["requested spacing"].endswith(_FINER_FOR_HOT_SPOTS)
    assert rows["grid"] == "167 x 167 x 35 voxels"
    assert rows["cells"] == "976115"
    assert rows["inside voxels"] == "898425"
    assert rows["working memory per pass that grows with the grid"] == (
        f"at most {976115 * PEAK_BYTES_PER_CELL / 1e6:.3g} MB "
        f"(PEAK_BYTES_PER_CELL = {PEAK_BYTES_PER_CELL} bytes per cell)"
    )
    assert rows["thinnest wall"] == "20 mm (given)"
    assert rows["voxels across the thinnest wall"] == "33 (at least 4 needed)"
    assert rows["voxel volume"] == "200 cm3"
    assert rows["model volume"] == "200 cm3"
    assert rows["voxel volume deviation"] == "+0.0 %"
    assert rows["surface with no inside voxel nearby"] == "0 %"
    assert rows["surface with no outside voxel nearby"] == "0 %"
    assert rows["surface on too thin sections"] == "not measured"
    assert rows["located, no inside voxel nearby"].startswith("0 of ")
    assert rows["located, no outside voxel nearby"].startswith("0 of ")
    assert rows["located, too thin sections"] == "not measured"
    assert rows["automatic-spacing passes"] == "none (the thinnest wall was given)"
    assert rows["warnings"] == "0"
    assert project.read_bytes() == before


def test_rows_of_an_automatic_estimate(project: Path) -> None:
    before = project.read_bytes()
    code, out, err = _run("mesh", project)
    assert code == 0, err
    rows = _rows(out)
    assert rows["thinnest wall"].endswith("(estimated)")
    assert "±" in rows["thinnest wall"]
    assert rows["automatic-spacing passes"].endswith(", estimate settled")
    assert rows["requested spacing"].endswith(_FINER_FOR_HOT_SPOTS)
    assert rows["surface on too thin sections (below " + _thin_mm(rows) + " mm)"] == "0 %"
    assert rows["located, too thin sections"].startswith("0 of ")
    assert project.read_bytes() == before


def _thin_mm(rows: dict[str, str]) -> str:
    key = next(k for k in rows if k.startswith("surface on too thin sections"))
    return key.removeprefix("surface on too thin sections (below ").removesuffix(" mm)")


def test_a_coarse_spacing_prints_every_warning_and_located_counts(project: Path) -> None:
    code, out, err = _run("mesh", project, "--spacing-mm", "15")
    assert code == 0
    solid = t0.plate(_WALL_M, _SIZE_M, _SIZE_M).mesh
    generated = generate_voxel_grid(solid, mm_to_m(15.0), locate_quality=True)
    assert generated.warnings
    assert err.splitlines() == [f"warning: {w.message}" for w in generated.warnings]
    rows = _rows(out)
    assert rows["warnings"] == str(len(generated.warnings))
    assert rows["requested spacing"] == "15 mm (given)"
    assert rows["automatic-spacing passes"] == "none (the spacing was given)"
    located = generated.located_fill_check
    assert located is not None
    assert located.thin_section_hits is not None
    assert located.thin_section is not None
    assert rows["located, too thin sections"].startswith(f"{located.thin_section_hits.sum()} of ")
    assert rows["located, too thin sections"].endswith(f"on {located.thin_section.sum()} triangles")


@pytest.mark.parametrize("name", ["surface.stl", "surface.vtk", "SURFACE.STL"])
def test_surface_out(project: Path, name: str) -> None:
    output = project.parent / name
    before = project.read_bytes()
    code, out, err = _run("mesh", project, "--thinnest-wall-mm", "20", "--surface-out", output)
    assert code == 0, err
    generated = generate_voxel_grid(
        t0.plate(_WALL_M, _SIZE_M, _SIZE_M).mesh,
        thinnest_wall_m=_WALL_M,
        refine_to_cells=ANALYSIS_GRID_CELLS,
    )
    grid = generated.grid
    surface = voxel_boundary_surface(grid.mask, grid.origin_m, grid.spacing_m)
    assert out.splitlines()[-1] == (
        f"surface: {output} ({surface.triangle_count} triangles, vertices in mm)"
    )
    if output.suffix == ".vtk":
        poly = pyvista.read(output)
        assert isinstance(poly, pyvista.PolyData)
        assert poly.n_cells == surface.triangle_count
        points = np.asarray(poly.points)
    else:
        mesh = trimesh.load_mesh(output, file_type="stl")
        assert len(mesh.faces) == surface.triangle_count
        assert mesh.is_watertight
        points = np.asarray(mesh.vertices)
    np.testing.assert_allclose(np.ptp(points, axis=0), [100.0, 100.0, 20.0], rtol=1e-5)
    assert project.read_bytes() == before


def test_an_existing_surface_file_needs_force(project: Path) -> None:
    output = project.parent / "old.stl"
    output.write_bytes(b"keep me")
    code, out, err = _run("mesh", project, "--surface-out", output)
    assert (code, out) == (1, "")
    assert err == f"error: surface file already exists: {output} (use --force)\n"
    assert output.read_bytes() == b"keep me"
    code, _, err = _run("mesh", project, "--surface-out", output, "--force")
    assert code == 0, err
    assert output.read_bytes() != b"keep me"


def test_the_project_file_is_never_the_surface_file(tmp_path: Path) -> None:
    project = _import(tmp_path, _plate()).rename(tmp_path / "project.stl")
    before = project.read_bytes()
    code, _, err = _run("mesh", project, "--surface-out", project, "--force")
    assert code == 1
    assert err.startswith("error: the surface file must differ from the project file")
    assert project.read_bytes() == before


@pytest.mark.parametrize(
    "name", ["surface.obj", "surface", "missing-folder/surface.stl", "folder.stl"]
)
def test_a_bad_surface_path_is_one_error_line_and_exit_2(project: Path, name: str) -> None:
    (project.parent / "folder.stl").mkdir()
    code, out, err = _run("mesh", project, "--surface-out", project.parent / name)
    assert (code, out) == (2, "")
    assert err.startswith("error: ")
    assert len(err.splitlines()) == 1


def test_a_failed_surface_write_is_one_error_line_and_exit_2(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object) -> None:
        raise PermissionError(13, "Permission denied", "s.stl.tmp")

    monkeypatch.setattr(cli_mesh, "_write_surface", refuse)
    code, _, err = _run("mesh", project, "--surface-out", project.parent / "s.stl")
    assert code == 2
    output = project.parent / "s.stl"
    assert err == f"error: cannot write the surface to {output}: Permission denied\n"


def test_a_surface_link_into_a_missing_folder_names_the_reason_once(project: Path) -> None:
    output = project.parent / "s.stl"
    folder = project.parent / "missing"
    try:
        output.symlink_to(folder / "s.stl")
    except OSError as error:
        pytest.skip(f"cannot create symbolic links here: {error}")
    folder = Path(os.path.realpath(folder))
    code, _, err = _run("mesh", project, "--surface-out", output)
    assert code == 2
    assert err == (
        f"error: cannot write the surface to {output}: "
        f"the folder of its link target {str(folder)!r} does not exist\n"
    )
    assert output.is_symlink()


def test_a_surface_file_that_cannot_be_created_names_the_reason_once(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(folder: Path, *, prefix: str, suffix: str) -> tuple[int, str]:
        raise PermissionError(13, "Permission denied", str(folder / f"{prefix}0{suffix}"))

    # Only the creation of the temporary file fails; the write itself is the real one.
    monkeypatch.setattr(report_export, "create_temp_file", refuse)
    output = project.parent / "s.stl"
    code, _, err = _run("mesh", project, "--surface-out", output)
    assert code == 2
    assert err == (
        f"error: cannot write the surface to {output}: no file can be created in "
        f"its folder {str(project.parent)!r}: Permission denied\n"
    )
    assert not output.exists()


def test_a_full_disk_names_the_surface_once_and_no_report(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(_fd: int) -> None:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(os, "fsync", full)
    output = project.parent / "s.stl"
    before = sorted(project.parent.iterdir())
    code, _, err = _run("mesh", project, "--surface-out", output)
    assert code == 2
    assert err == f"error: cannot write the surface to {output}: {os.strerror(errno.ENOSPC)}\n"
    assert sorted(project.parent.iterdir()) == before


def _import_cube(folder: Path, corner_mm: tuple[float, float, float]) -> Path:
    """A project with a 1 mm cube; float32 holds its corners exactly at the offsets used."""
    corner = np.array(corner_mm)
    cube = trimesh.creation.box(bounds=np.stack([corner, corner + 1.0]))
    return _import(folder, cube, "cube")


@pytest.mark.parametrize(
    ("corner_mm", "axes"), [((1e6, 1e6, 1e6), "x, y, z"), ((0.0, -1e6, 0.0), "y")]
)
@pytest.mark.parametrize("existing", [False, True])
def test_an_stl_surface_with_merged_voxel_planes_is_refused(
    tmp_path: Path, corner_mm: tuple[float, float, float], axes: str, existing: bool
) -> None:
    # At 1e6 mm neighboring float32 numbers are 0.0625 mm apart, more than a 0.05 mm voxel.
    project = _import_cube(tmp_path, corner_mm)
    output = tmp_path / "far.stl"
    if existing:
        output.write_bytes(b"keep me")
    files = sorted(tmp_path.iterdir())
    code, out, err = _run(
        "mesh", project, "--spacing-mm", "0.05", "--surface-out", output, "--force"
    )
    assert code == 1
    assert "inside voxels" in _rows(out)
    assert "surface: " not in out
    errors = [line for line in err.splitlines() if not line.startswith("warning: ")]
    assert errors == [
        "error: the surface cannot be written as STL: the model lies so far from the origin "
        "that the float32 coordinates of an STL file would merge neighboring voxel planes "
        f"along {axes}; move the model nearer the origin or use a .vtk file, which stores "
        "more digits"
    ]
    assert sorted(tmp_path.iterdir()) == files
    if existing:
        assert output.read_bytes() == b"keep me"


@pytest.mark.parametrize(("name", "spacing_mm"), [("far.vtk", 0.05), ("far.stl", 0.125)])
def test_a_far_surface_that_keeps_every_voxel_plane_is_written(
    tmp_path: Path, name: str, spacing_mm: float
) -> None:
    project = _import_cube(tmp_path, (1e6, 1e6, 1e6))
    output = tmp_path / name
    code, _, err = _run("mesh", project, "--spacing-mm", str(spacing_mm), "--surface-out", output)
    assert code == 0, err
    surface = pyvista.read(output)
    assert isinstance(surface, pyvista.PolyData)
    planes = round(1.0 / spacing_mm) + 1
    points = np.asarray(surface.points)
    assert [len(np.unique(axis)) for axis in points.T] == [planes] * 3
    assert surface.n_cells == 6 * 2 * (planes - 1) ** 2


def test_no_inside_voxel_writes_no_surface(tmp_path: Path) -> None:
    # One 500 mm voxel around an L: its center, the center of the bounding box, is outside.
    solid = t0.l_junction(_WALL_M, _SIZE_M, _SIZE_M).mesh
    mesh = trimesh.Trimesh(solid.vertices_m * 1000.0, solid.faces, process=False)
    project = _import(tmp_path, mesh, "l_junction")
    output = tmp_path / "s.stl"
    code, out, err = _run("mesh", project, "--spacing-mm", "500", "--surface-out", output)
    assert _rows(out)["inside voxels"] == "0"
    assert code == 1
    assert err.splitlines()[-1].startswith("error: no voxel lies inside the solid")
    assert not output.exists()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["missing.mrcast"], "project file not found: "),
        (["--spacing-mm", "0.001"], "use a coarser --spacing-mm"),
    ],
)
def test_errors_are_one_line(project: Path, args: list[str], message: str) -> None:
    argv = args if args[0].endswith(".mrcast") else [str(project), *args]
    code, out, err = _run("mesh", *argv)
    assert (code, out) == (1, "")
    assert err.startswith("error: ")
    assert message in err
    assert "max_cells argument" not in err
    assert len(err.splitlines()) == 1


def test_an_unreadable_model_is_one_error_line(tmp_path: Path) -> None:
    open_mesh = _plate()
    open_mesh.update_faces(np.arange(len(open_mesh.faces) - 1))
    project = _import(tmp_path, open_mesh)
    code, out, err = _run("mesh", project)
    assert (code, out) == (1, "")
    errors = [line for line in err.splitlines() if line.startswith("error: ")]
    assert len(errors) == 1
    assert not any(line.startswith("Traceback") for line in err.splitlines())


def test_help_loads_no_model_libraries() -> None:
    probe = (
        "import contextlib, io, sys\n"
        "from mrfoundry.app import cli\n"
        "with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(SystemExit):\n"
        "    cli.main(['mesh', '--help'])\n"
        "print(','.join(m for m in ('trimesh', 'scipy') if m in sys.modules))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    )
    assert result.stdout.strip() == ""


def test_the_warning_count_includes_the_import_warnings(tmp_path: Path) -> None:
    mesh = _plate()
    mesh.invert()
    project = _import(tmp_path, mesh, "inverted")
    code, out, err = _run("mesh", project, "--thinnest-wall-mm", "20")
    assert code == 0, err
    printed = [line for line in err.splitlines() if line.startswith("warning: ")]
    assert printed
    assert _rows(out)["warnings"] == str(len(printed))


def test_a_grid_without_inside_voxels_has_no_wall_figures(tmp_path: Path) -> None:
    solid = t0.l_junction(_WALL_M, _SIZE_M, _SIZE_M).mesh
    mesh = trimesh.Trimesh(solid.vertices_m * 1000.0, solid.faces, process=False)
    project = _import(tmp_path, mesh, "l_junction")
    code, out, _ = _run("mesh", project, "--spacing-mm", "500")
    assert code == 0
    rows = _rows(out)
    assert rows["thinnest wall"].startswith(("not determined", "not found"))
    assert rows["voxels across the thinnest wall"] == "not determined (at least 4 needed)"


def test_the_grid_gets_the_analysis_thread_count(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[object] = []

    def spy(*args: Any, **kwargs: Any) -> GeneratedVoxelGrid:
        seen.append(kwargs["parallel"])
        return generate_voxel_grid(*args, **kwargs)

    monkeypatch.setattr("mrfoundry.mesh.generate_voxel_grid", spy)
    monkeypatch.setattr(cli_mesh, "analysis_threads", lambda: 3)
    code, _, err = _run("mesh", project)
    assert code == 0, err
    assert seen == [3]


def test_a_project_without_a_model_is_one_error_line(tmp_path: Path) -> None:
    project = tmp_path / "empty.mrcast"
    now = datetime(2026, 12, 1, tzinfo=UTC)
    save_project(Project(name="empty", created_at=now, modified_at=now), project, {})
    code, out, err = _run("mesh", project)
    assert (code, out) == (1, "")
    assert err == "error: project 'empty' has no casting model to mesh\n"
