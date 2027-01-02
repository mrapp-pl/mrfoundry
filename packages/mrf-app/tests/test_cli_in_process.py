"""The ``mrf`` command line called in-process through ``cli.main``.

``test_cli.py`` runs the CLI in a subprocess, which is the end-to-end check but is not seen
by a coverage run. These tests call :func:`mrfoundry.app.cli.main` directly on a small STL
block generated in ``tmp_path`` and check the printed text, the exit codes and the helpers
that format a stored analysis.
"""

import io
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli, cli_analysis
from mrfoundry.mesh.resolution import (
    GIVEN_WALL_ABOVE_EXTENT_QUANTITY,
    VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
)
from mrfoundry.project import AnalysisRecord, load_project

BLOCK_M = np.array([0.12, 0.08, 0.04])


def _block_stl(path: Path) -> Path:
    block = trimesh.creation.box(extents=BLOCK_M)
    vertices = np.asarray(block.vertices) + BLOCK_M / 2
    trimesh.Trimesh(vertices, block.faces, process=False).export(path, file_type="stl")
    return path


@pytest.fixture(scope="module")
def analyzed_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A project with one analysis (with a distance field), shared by the read-only tests."""
    folder = tmp_path_factory.mktemp("cli")
    stl = _block_stl(folder / "block.stl")
    project = folder / "block.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--thinnest-wall-mm", "40"]) == cli.EXIT_OK
    return project


def test_import_prints_the_model_in_mm_cm2_and_cm3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stl = _block_stl(tmp_path / "block.stl")
    project = tmp_path / "out.mrcast"
    code = cli.main(["import", str(stl), "--unit", "m", "--name", "My block", "-o", str(project)])
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK
    assert f"created {project}" in captured.out
    assert "project: My block" in captured.out
    assert "watertight: yes" in captured.out
    x_mm, y_mm, z_mm = (1000.0 * side_m for side_m in BLOCK_M)
    assert f"size: {x_mm:g} x {y_mm:g} x {z_mm:g} mm\n" in captured.out
    area_cm2 = 2.0 * (x_mm * y_mm + y_mm * z_mm + x_mm * z_mm) / 100.0
    assert f"surface area: {area_cm2:g} cm2\n" in captured.out
    assert f"volume: {x_mm * y_mm * z_mm / 1000.0:g} cm3\n" in captured.out
    assert captured.err == ""


def test_import_without_a_unit_assumes_mm_and_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stl = _block_stl(tmp_path / "block.stl")
    code = cli.main(["import", str(stl), "-o", str(tmp_path / "out.mrcast")])
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK
    assert "assuming 'mm'" in captured.err
    assert "source unit: mm" in captured.out


@pytest.mark.parametrize(
    ("unit_arguments", "source_unit"),
    [([], "mm, assumed"), (["--unit", "mm"], "mm"), (["--unit", "in"], "in")],
)
def test_info_says_that_the_unit_of_an_stl_was_assumed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    unit_arguments: list[str],
    source_unit: str,
) -> None:
    stl = _block_stl(tmp_path / "block.stl")
    project = tmp_path / "out.mrcast"
    assert cli.main(["import", str(stl), *unit_arguments, "-o", str(project)]) == cli.EXIT_OK
    capsys.readouterr()

    assert cli.main(["info", str(project)]) == cli.EXIT_OK

    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("source unit:")] == [
        f"source unit: {source_unit}"
    ]
    parameters = load_project(project).provenance.steps[0].parameters
    assert parameters.get("unit_assumed", False) is (not unit_arguments)


def test_import_withholds_the_volume_of_a_model_with_an_inverted_body(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #242, finding 2: a 100 mm cube and a separate 80 mm cube with inward normals. The
    # signed volume of the surface (488 cm3) is wrong and must not be printed as the volume.
    cube = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [0.1, 0.1, 0.1]])
    inverted = trimesh.creation.box(bounds=[[0.2, 0.0, 0.0], [0.28, 0.08, 0.08]])
    inverted = trimesh.Trimesh(inverted.vertices, inverted.faces[:, ::-1], process=False)
    stl = tmp_path / "mixed.stl"
    stl.write_bytes(trimesh.exchange.stl.export_stl(trimesh.util.concatenate([cube, inverted])))

    code = cli.main(["import", str(stl), "--unit", "m", "-o", str(tmp_path / "out.mrcast")])
    captured = capsys.readouterr()

    assert code == cli.EXIT_OK
    assert "warning: 1 of the 2 bodies (closed shells) of the surface has normals" in captured.err
    assert "watertight: yes" in captured.out
    assert "volume: not available (see the warnings)" in captured.out
    # Without the path of the temporary folder, which can contain any text.
    assert "488" not in captured.out.replace(str(tmp_path), "")


def test_import_refuses_to_overwrite_without_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stl = _block_stl(tmp_path / "block.stl")
    project = tmp_path / "out.mrcast"
    args = ["import", str(stl), "--unit", "m", "-o", str(project)]
    assert cli.main(args) == cli.EXIT_OK
    capsys.readouterr()
    assert cli.main(args) == cli.EXIT_ERROR
    assert "use --force" in capsys.readouterr().err
    assert cli.main([*args, "--force"]) == cli.EXIT_OK


def test_import_of_a_missing_file_is_one_error_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["import", str(tmp_path / "gone.stl"), "-o", str(tmp_path / "o.mrcast")])
    err = capsys.readouterr().err
    assert code == cli.EXIT_ERROR
    assert err.startswith("error: casting model file not found")
    assert len(err.strip().splitlines()) == 1


def test_import_of_a_folder_says_it_is_a_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = tmp_path / "model.stl"
    model.mkdir()
    output = tmp_path / "o.mrcast"
    code = cli.main(["import", str(model), "-o", str(output), "--unit", "mm"])
    err = capsys.readouterr().err
    assert code == cli.EXIT_ERROR
    assert err == f"error: casting model path is a folder, not a file: {model}\n"
    assert not output.exists()


def _not_a_regular_file(tmp_path: Path, kind: str) -> Path:
    model = tmp_path / "model.stl"
    try:
        if kind == "named pipe":
            if not hasattr(os, "mkfifo"):
                pytest.skip("os.mkfifo is not available on this platform")
            os.mkfifo(model)
        else:
            os.symlink(model, model)  # a link to itself: following it loops
    except OSError as error:  # for example Windows without the symlink privilege
        pytest.skip(f"cannot create the {kind}: {error}")
    return model


@pytest.mark.parametrize("kind", ["named pipe", "symbolic link loop"])
def test_import_of_a_path_that_is_not_a_regular_file_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    # Issue #1559: these paths exist, so "not found" was wrong.
    model = _not_a_regular_file(tmp_path, kind)
    output = tmp_path / "o.mrcast"
    code = cli.main(["import", str(model), "-o", str(output), "--unit", "mm"])
    err = capsys.readouterr().err
    assert code == cli.EXIT_ERROR
    assert err == f"error: casting model path is not a regular file: {model}\n"
    assert not output.exists()


def test_import_of_a_dangling_link_is_still_not_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = tmp_path / "model.stl"
    try:
        os.symlink(tmp_path / "deleted.stl", model)
    except OSError as error:  # for example Windows without the symlink privilege
        pytest.skip(f"cannot create a symbolic link: {error}")
    code = cli.main(["import", str(model), "-o", str(tmp_path / "o.mrcast"), "--unit", "mm"])
    err = capsys.readouterr().err
    assert code == cli.EXIT_ERROR
    assert err == f"error: casting model file not found: {model}\n"


def test_import_of_an_unsupported_suffix_is_an_error_not_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = tmp_path / "part.obj"
    model.write_text("o x\n", encoding="utf-8")
    code = cli.main(["import", str(model), "-o", str(tmp_path / "o.mrcast")])
    err = capsys.readouterr().err
    assert code == cli.EXIT_ERROR
    assert err.startswith("error: ")
    assert "Traceback" not in err


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "abc", ""])
def test_a_non_positive_or_non_finite_length_is_a_usage_error(
    value: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["analyze", str(tmp_path / "p.mrcast"), "--spacing-mm", value])
    assert exit_info.value.code == cli.EXIT_USAGE
    assert "--spacing-mm" in capsys.readouterr().err


def test_a_missing_command_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main([])
    assert exit_info.value.code == cli.EXIT_USAGE
    capsys.readouterr()


def test_analyze_of_a_missing_project_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["analyze", str(tmp_path / "gone.mrcast")])
    assert code == cli.EXIT_ERROR
    assert "project file not found" in capsys.readouterr().err


def test_analyze_prints_the_analysis_in_mm_and_stores_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stl = _block_stl(tmp_path / "block.stl")
    project = tmp_path / "block.mrcast"
    cli.main(["import", str(stl), "--unit", "m", "-o", str(project)])
    capsys.readouterr()
    code = cli.main(["analyze", str(project), "--thinnest-wall-mm", "40", "--no-field"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert f"analyzed {project}" in out
    assert "thinnest wall: 40 mm (given" in out
    assert "modulus: " in out
    assert "results file: none" in out  # --no-field stores no distance field
    assert "total time: " in out
    loaded = load_project(project)
    assert len(loaded.project.analyses) == 1
    assert loaded.project.analyses[0].thinnest_wall_m == pytest.approx(0.040)


def test_a_given_wall_thicker_than_the_model_is_a_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #327: a 400 mm wall on the 120 x 80 x 40 mm block gave a 4 x 3 x 3 grid, a wrong
    # distance field (max 40 mm on a 40 mm thick block) and "warnings: 0".
    block = trimesh.creation.box(extents=BLOCK_M * 1e3)
    vertices = np.asarray(block.vertices) + BLOCK_M * 1e3 / 2
    stl = tmp_path / "block.stl"
    trimesh.Trimesh(vertices, block.faces, process=False).export(stl, file_type="stl")
    project = tmp_path / "b.mrcast"
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(project)]) == cli.EXIT_OK
    capsys.readouterr()

    code = cli.main(["analyze", str(project), "--thinnest-wall-mm", "400", "--no-field"])

    captured = capsys.readouterr()
    assert code == cli.EXIT_OK
    count_line = next(ln for ln in captured.out.splitlines() if ln.startswith("warnings: "))
    assert int(count_line.removeprefix("warnings: ")) >= 1
    assert "thicker than the model" in captured.err
    record = load_project(project).project.analyses[0]
    quantities = {w.quantity for w in record.warnings}
    assert quantities & {
        VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
        GIVEN_WALL_ABOVE_EXTENT_QUANTITY,
    }


@pytest.mark.parametrize("command", ["analyze", "run"])
def test_analysis_over_the_size_limit_is_one_error_line_and_exit_1(
    command: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from functools import partial

    from mrfoundry.project import save_project
    from mrfoundry.workflow import distance_analysis

    stl = _block_stl(tmp_path / "block.stl")
    project = tmp_path / "block.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    before = project.read_bytes()
    capsys.readouterr()
    monkeypatch.setattr(
        distance_analysis, "save_project", partial(save_project, max_uncompressed_bytes=1_000)
    )

    code = cli.main([command, str(project), "--thinnest-wall-mm", "40"])

    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("error: the analysis finished, but its result is too large")
    assert "--spacing-mm" in lines[0]
    assert "e+" not in lines[0]
    assert project.read_bytes() == before


def test_info_prints_the_project_and_each_analysis(
    analyzed_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["info", str(analyzed_project)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "analyses: 1" in out
    assert "analysis 1:" in out
    assert "  analysis: " in out  # nested records are indented
    assert "scale to m: 1" in out
    assert "shape-factor comparison" in out


def test_info_of_a_project_without_a_model_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from mrfoundry.project import Project, save_project

    path = tmp_path / "empty.mrcast"
    now = datetime(2026, 1, 1, tzinfo=UTC)
    save_project(Project(name="Empty", created_at=now, modified_at=now), path, {})
    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "casting model: none" in out
    assert "analyses: 0" in out


def test_report_writes_html_and_refuses_to_overwrite(
    analyzed_project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "report.html"
    assert cli.main(["report", str(analyzed_project), "-o", str(output)]) == cli.EXIT_OK
    assert f"wrote {output}" in capsys.readouterr().out
    assert "<html" in output.read_text(encoding="utf-8").lower()
    assert cli.main(["report", str(analyzed_project), "-o", str(output)]) == cli.EXIT_ERROR
    assert "use --force" in capsys.readouterr().err
    assert cli.main(["report", str(analyzed_project), "-o", str(output), "--force"]) == cli.EXIT_OK


def test_an_unexpected_error_is_one_line_and_the_traceback_is_logged(
    analyzed_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def explode(*args: object, **kwargs: object) -> object:
        raise ZeroDivisionError("kaboom")

    monkeypatch.setattr(cli, "load_project", explode)
    assert cli.main(["info", str(analyzed_project)]) == cli.EXIT_ERROR
    err = capsys.readouterr().err
    assert "error: unexpected ZeroDivisionError: kaboom" in err
    assert "Traceback" not in err


def _record(project: Path) -> AnalysisRecord:
    return load_project(project).project.analyses[0]


def test_wall_text_shows_an_uncertainty_only_for_an_estimate(analyzed_project: Path) -> None:
    given = _record(analyzed_project)
    assert cli_analysis._wall_text(given) == "40 mm"
    estimated = given.model_copy(
        update={
            "thinnest_wall_m": 0.038,
            "thinnest_wall_source": "estimated",
            "thinnest_wall_uncertainty_m": 0.006,
        }
    )
    assert cli_analysis._wall_text(estimated) == "38 mm ± 6 mm"
    no_uncertainty = estimated.model_copy(update={"thinnest_wall_uncertainty_m": None})
    assert cli_analysis._wall_text(no_uncertainty) == "38 mm"


@pytest.mark.parametrize(
    ("wall_m", "uncertainty_m", "wall_line"),
    [
        (1e306, 0.006, "thinnest wall: inf mm (estimated"),
        (0.0384655, 1e306, "thinnest wall: 38.47 mm (estimated"),
    ],
    ids=["huge value", "huge uncertainty"],
)
def test_info_shows_an_estimate_too_large_for_millimeters_without_its_uncertainty(
    analyzed_project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    wall_m: float,
    uncertainty_m: float,
    wall_line: str,
) -> None:
    # Issue #1370: format_with_uncertainty_mm raised ValueError and `mrf info` stopped.
    from mrfoundry.project import save_project

    loaded = load_project(analyzed_project)
    record = loaded.project.analyses[0].model_copy(
        update={
            "thinnest_wall_m": wall_m,
            "thinnest_wall_source": "estimated",
            "thinnest_wall_uncertainty_m": uncertainty_m,
        }
    )
    path = tmp_path / "huge.mrcast"
    save_project(
        loaded.project.model_copy(update={"analyses": [record]}),
        path,
        loaded.files,
        provenance=loaded.provenance,
    )
    capsys.readouterr()
    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert captured.err == ""
    assert wall_line in captured.out
    assert "shape-factor comparison" in captured.out  # the output after the wall line


def test_modulus_text_when_the_analysis_predates_the_modulus(analyzed_project: Path) -> None:
    record = _record(analyzed_project).model_copy(update={"modulus": None})
    assert (
        cli_analysis._modulus_text(record)
        == "not computed (analysis stored before the modulus was added)"
    )
    assert cli_analysis._deviation_text(record) is None


def test_grid_shape_and_settled_text_tolerate_a_missing_or_odd_grid(
    analyzed_project: Path,
) -> None:
    record = _record(analyzed_project)

    def with_grid(grid: dict[str, Any]) -> AnalysisRecord:
        return record.model_copy(update={"grid": grid})

    assert cli_analysis._grid_shape(with_grid({"shape": [3, 4, 5]})) == "3 x 4 x 5"
    assert cli_analysis._grid_shape(with_grid({"shape": "3x4x5"})) == "unknown"
    assert cli_analysis._grid_shape(with_grid({"shape": [3, 4.5, 5]})) == "unknown"
    assert cli_analysis._grid_shape(with_grid({})) == "unknown"

    assert cli_analysis._settled_text(with_grid({})) == ""
    assert cli_analysis._settled_text(with_grid({"generation": {}})) == ""
    settled = {"generation": {"estimate_stable": True, "estimate_passes": [1, 2, 3]}}
    assert cli_analysis._settled_text(with_grid(settled)) == ", settled after 3 grid passes"
    unsettled = {"generation": {"estimate_stable": False, "estimate_passes": [1, 2]}}
    assert cli_analysis._settled_text(with_grid(unsettled)) == ", NOT settled after 2 grid passes"
    assert (
        cli_analysis._settled_text(with_grid({"generation": {"estimate_stable": False}}))
        == ", NOT settled after 0 grid passes"
    )


def test_a_second_automatic_grid_has_a_line_of_its_own(analyzed_project: Path) -> None:
    record = _record(analyzed_project)

    def printed(first_grid: Any) -> str:
        out = io.StringIO()
        grid = {**record.grid, "first_grid": first_grid}
        cli_analysis._print_analysis(record.model_copy(update={"grid": grid}), out, "")
        return out.getvalue()

    line = "finer grid: the hot spots were unclear on the first grid, with voxels of 1.5 mm\n"
    assert line in printed({"spacing_m": [0.0014, 0.0015, 0.0014]})
    unusable_records: list[Any] = [
        None,
        {},
        {"spacing_m": []},
        {"spacing_m": [0.001, "x", 0.001]},
    ]
    for unusable in unusable_records:
        assert "finer grid" not in printed(unusable)


def test_import_prints_a_small_volume_without_an_exponent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A part of 0.00004 cm3 is printed as a plain decimal, not as ``4e-05``."""
    extents_m = np.array([0.0004, 0.0004, 0.00025])
    block = trimesh.creation.box(extents=extents_m)
    stl = tmp_path / "small.stl"
    trimesh.Trimesh(np.asarray(block.vertices) + extents_m / 2, block.faces, process=False).export(
        stl, file_type="stl"
    )
    code = cli.main(["import", str(stl), "--unit", "m", "-o", str(tmp_path / "out.mrcast")])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "volume: 0.00004 cm3\n" in out
    assert "size: 0.4 x 0.4 x 0.25 mm\n" in out
    # Without the path of the temporary folder, which can contain "e-0" (issue #1825).
    assert "e-0" not in out.replace(str(tmp_path), "")


def test_deviation_text_never_shows_a_deviation_beyond_the_tolerance_as_it(
    analyzed_project: Path,
) -> None:
    # Issue #963: "+8.0 % ... tolerance 8 %" for a voxel volume 8.04 % above the model.
    record = _record(analyzed_project)
    assert record.modulus is not None
    reference = record.modulus.reference_volume_m3
    assert reference is not None
    for fraction, shown in ((0.0804, "+8.04"), (-0.0801, "-8.01"), (0.07996, "+7.996")):
        modulus = record.modulus.model_copy(update={"volume_m3": reference * (1.0 + fraction)})
        assert cli_analysis._deviation_text(record.model_copy(update={"modulus": modulus})) == (
            f"{shown} % from the model volume (the modulus carries this error; tolerance 8 %)"
        )
