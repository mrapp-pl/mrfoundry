"""``mrf hot-spots`` on small T0 projects (two cubes joined by a bar, a single cube)."""

from pathlib import Path

import pytest

from mrfoundry.app import cli
from mrfoundry.geometry.t0 import boxes_union_mesh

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
    assert " mm" in out
    assert "cm3" in out
    assert "necks: 1" in out
    assert "comparison only" in out
    assert dumbbell.read_bytes() == before  # nothing is stored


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
    assert "no analysis 5" in capsys.readouterr().err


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
