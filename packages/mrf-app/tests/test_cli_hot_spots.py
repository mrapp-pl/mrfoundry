"""``mrf hot-spots`` on small T0 projects (two cubes joined by a bar, a single cube)."""

import argparse
import io
from pathlib import Path

import pytest

from mrfoundry.app import cli
from mrfoundry.app.cli_hot_spots import run_hot_spots
from mrfoundry.app.feeding_zone_rows import MISSING_ASCII, zone_rows
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    analyze_hot_spots,
    import_casting_model_from_project,
    load_distance_field,
)

# Two 40 mm cubes joined by a 10 mm bar, in meters.
DUMBBELL = [
    ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
    ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04)),
    ((0.04, 0.015, 0.015), (0.08, 0.025, 0.025)),
]
CUBE = [((0.0, 0.0, 0.0), (0.04, 0.04, 0.04))]


def _project(folder: Path, boxes: list, name: str, *, field: bool = True) -> Path:  # type: ignore[type-arg]
    stl = folder / f"{name}.stl"
    boxes_union_mesh(boxes).export(stl, file_type="stl")
    project = folder / f"{name}.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    args = ["analyze", str(project), "--spacing-mm", "4"]
    if not field:
        args.append("--no-field")
    assert cli.main(args) == cli.EXIT_OK
    return project


@pytest.fixture(scope="module")
def dumbbell(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _project(tmp_path_factory.mktemp("hs"), DUMBBELL, "dumbbell")


def test_dumbbell_lists_two_zones_in_mm(dumbbell: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = dumbbell.read_bytes()
    code = cli.main(["hot-spots", str(dumbbell)])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "zones: 2" in out
    assert "zone 1:" in out
    assert "zone 2:" in out
    # the values of the example in docs/cli.md (the last line, the time, varies)
    assert out.splitlines()[:-1] == [
        f"hot spots of {dumbbell} (analysis 1, geometric method)",
        "min prominence: 6.928 mm",
        "zones: 2",
        "zone 1: position (18, 18, 18) mm, r = 20 mm, prominence -, V = 65.28 cm3, "
        "M = 6.338 mm, A cooling = 103 cm2, A contact = 0.64 cm2, k = 3.156, warnings: 0",
        "zone 2: position (102, 18, 18) mm, r = 20 mm, prominence 16 mm, V = 65.28 cm3, "
        "M = 6.338 mm, A cooling = 103 cm2, A contact = 0.64 cm2, k = 3.156, warnings: 0",
        "necks: 1",
        "neck: zones 1-2, radius 4 mm",
        "k = r / M is a number for comparison only, not a classification",
    ]
    assert out.isascii()  # safe for the Windows console code pages
    assert dumbbell.read_bytes() == before  # nothing is stored


def test_numbers_are_the_ones_of_the_zone_table(dumbbell: Path) -> None:
    """The CLI prints the text of ``feeding_zone_rows`` (four significant digits)."""
    out = io.StringIO()
    args = argparse.Namespace(project=str(dumbbell), analysis=None, min_prominence_mm=None)
    assert run_hot_spots(args, out, io.StringIO()) == 0
    loaded = load_project(dumbbell)
    field = load_distance_field(loaded, loaded.project.analyses[-1])
    mesh = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    rows = zone_rows(analyze_hot_spots(field, mesh).zones, missing=MISSING_ASCII)
    lines = [line for line in out.getvalue().splitlines() if line.startswith("zone ")]
    assert len(lines) == len(rows) == 2
    for line, row in zip(lines, rows, strict=True):
        assert f"({', '.join(row.position_mm)}) mm" in line
        assert f"V = {row.volume_cm3} cm3," in line
        assert f"M = {row.modulus_mm} mm," in line
        assert f"A cooling = {row.cooling_area_cm2} cm2," in line
        assert f"A contact = {row.contact_area_cm2} cm2," in line
        assert f"k = {row.shape_factor}," in line


def test_single_cube_has_one_zone(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = _project(tmp_path, CUBE, "cube")
    assert cli.main(["hot-spots", str(project), "--analysis", "1"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "zones: 1" in out
    assert "prominence -," in out  # the highest hot spot has no prominence


def test_project_without_field_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, CUBE, "nofield", field=False)
    capsys.readouterr()
    code = cli.main(["hot-spots", str(project)])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    assert "--no-field" in captured.err
    assert captured.out == ""


def test_project_without_analysis_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stl = tmp_path / "c.stl"
    boxes_union_mesh(CUBE).export(stl, file_type="stl")
    project = tmp_path / "c.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["hot-spots", str(project)]) == cli.EXIT_ERROR
    assert "no analysis" in capsys.readouterr().err


def test_analysis_number_out_of_range_is_an_error(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["hot-spots", str(dumbbell), "--analysis", "5"]) == cli.EXIT_ERROR
    assert "the project has 1 analysis, no analysis 5" in capsys.readouterr().err


def test_missing_project_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["hot-spots", str(tmp_path / "none.mrcast")]) == cli.EXIT_ERROR
    assert "not found" in capsys.readouterr().err


@pytest.mark.parametrize("bad", [["--min-prominence-mm", "-1"], ["--analysis", "0"]])
def test_invalid_options_exit_with_2(dumbbell: Path, bad: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["hot-spots", str(dumbbell), *bad])
    assert exc.value.code == cli.EXIT_USAGE


def test_large_prominence_leaves_one_zone(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["hot-spots", str(dumbbell), "--min-prominence-mm", "1000"]) == cli.EXIT_OK
    assert "zones: 1" in capsys.readouterr().out
