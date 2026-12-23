"""``mrf hot-spots`` on small T0 projects (two cubes joined by a bar, a single cube)."""

import argparse
import io
from pathlib import Path

import pytest

from mrfoundry.app import cli
from mrfoundry.app.cli_hot_spots import _print_convergence_cost, _spacing, run_hot_spots
from mrfoundry.app.feeding_zone_rows import MISSING_ASCII, zone_rows
from mrfoundry.app.hot_spot_cost import convergence_check_cost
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
        "zone 1: position (22, 18, 18) mm, r = 20 mm, prominence -, V = 65.28 cm3, "
        "M = 6.338 mm, A cooling = 103 cm2, A contact = 0.64 cm2, k = 3.156, warnings: 0",
        "zone 2: position (98, 18, 18) mm, r = 20 mm, prominence 16 mm, V = 65.28 cm3, "
        "M = 6.338 mm, A cooling = 103 cm2, A contact = 0.64 cm2, k = 3.156, warnings: 0",
        "necks: 1",
        "neck: zones 1-2, radius 4 mm",
        "k = r / M is a number for comparison only, not a classification",
    ]
    # safe for the Windows console code pages; the folder of the project can have any name
    assert out.replace(str(dumbbell), "").isascii()
    assert dumbbell.read_bytes() == before  # nothing is stored


def test_numbers_are_the_ones_of_the_zone_table(dumbbell: Path) -> None:
    """The CLI prints the text of ``feeding_zone_rows`` (four significant digits)."""
    out = io.StringIO()
    args = argparse.Namespace(
        project=str(dumbbell),
        analysis=None,
        min_prominence_mm=None,
        convergence=False,
        riser_zone=None,
    )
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


# spacings as stored by `mrf analyze` for a 50 x 40 x 30 mm block (float32-rounded per
# axis, so the edges of a cubic voxel differ in the last bits): --spacing-mm 2 and 1.7
_STORED_CUBIC_2MM_M = (0.0020000000298023225, 0.0019999999552965165, 0.0019999999552965165)
_STORED_CUBIC_1_667MM_M = (0.0016666666915019354, 0.0016666666294137638, 0.0016666666294137638)


@pytest.mark.parametrize(
    ("spacing_m", "expected"),
    [(_STORED_CUBIC_2MM_M, "2"), (_STORED_CUBIC_1_667MM_M, "1.667")],
)
def test_spacing_of_a_stored_cubic_voxel_is_one_length(
    spacing_m: tuple[float, float, float], expected: str
) -> None:
    assert len(set(spacing_m)) > 1  # the edges are not equal floats
    assert _spacing(spacing_m) == expected


def test_spacing_of_an_anisotropic_voxel_prints_three_edges() -> None:
    assert _spacing((0.002, 0.0025, 0.0016666666294137638)) == "2 x 2.5 x 1.667"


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


def test_convergence_prints_h_and_half_h(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = dumbbell.read_bytes()
    assert cli.main(["hot-spots", str(dumbbell), "--convergence"]) == cli.EXIT_OK
    out = capsys.readouterr().out.splitlines()
    start = out.index("convergence: spacing h = 4 mm, h/2 = 2 mm")
    # values of an actual run on the dumbbell at 4 mm (the zone table above is unchanged)
    assert out[start:] == [
        "convergence: spacing h = 4 mm, h/2 = 2 mm",
        "hot spots: 2 at h, 2 at h/2, 2 matched",
        "match: zone 1 at h = zone 1 at h/2: position (22, 18, 18) mm -> (21, 19, 19) mm, "
        "shift 1.732 mm, offset 1.732 mm (limit 5.196 mm), r = 20 -> 20 mm",
        "match: zone 2 at h = zone 2 at h/2: position (98, 18, 18) mm -> (99, 19, 19) mm, "
        "shift 1.732 mm, offset 1.732 mm (limit 5.196 mm), r = 20 -> 20 mm",
        "largest shift 1.732 mm, largest offset 1.732 mm, limit 5.196 mm",
        "result: converged: every hot spot has a counterpart on the other grid and its "
        "position is within its offset limit (the shift can exceed the limit where the "
        "geometry does not fix one position)",
    ]
    assert "zones: 2" in out
    assert not any(line.startswith("feeding routes") for line in out)
    assert dumbbell.read_bytes() == before  # nothing is stored


def test_convergence_cost_note_only_from_the_size_the_window_asks() -> None:
    """Same threshold as the window's question (625 000 inside voxels at h)."""
    small = io.StringIO()
    _print_convergence_cost(convergence_check_cost(624_999), small)
    assert small.getvalue() == ""
    large = io.StringIO()
    _print_convergence_cost(convergence_check_cost(700_000), large)  # 700 000 x 977 B = 0.64 GiB
    assert large.getvalue() == (
        "note: the convergence check at h/2 runs on about 5 600 000 inside voxels "
        "(700 000 at h times 8); the whole check took about 6.1 to 22.6 s on the measurement "
        "computer for 1 million voxels at h and more; fewer voxels took less; memory "
        "estimate about 0.6 GiB (the highest measured use per voxel); the figures come from "
        "one computer only and are a rough guide\n"
    )


def test_riser_zone_prints_routes(dumbbell: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["hot-spots", str(dumbbell), "--riser-zone", "1"]) == cli.EXIT_OK
    captured = capsys.readouterr()
    out = captured.out.splitlines()
    start = out.index("feeding routes: riser zones 1")
    assert out[start:] == [
        "feeding routes: riser zones 1",
        "route: zone 2 to riser zone 1 via 2 -> 1, bottleneck radius 4 mm, max deficit 16 mm",
        "neck: zones 1-2, radius 4 mm, far peak zone 2 r = 20 mm, deficit 16 mm",
        "unfed zones: none",
    ]
    assert not any(line.startswith("convergence") for line in out)
    assert "Heuvers criterion" in captured.err  # the warning of the route goes to stderr
    assert captured.out.replace(str(dumbbell), "").isascii()  # the folder can have any name


def test_both_riser_zones_leave_no_route(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["hot-spots", str(dumbbell), "--riser-zone", "1", "--riser-zone", "2"])
    out = capsys.readouterr().out.splitlines()
    assert code == cli.EXIT_OK
    assert out[out.index("feeding routes: riser zones 1, 2") + 1] == "unfed zones: none"


@pytest.mark.parametrize("zone", ["0", "3", "-1"])
def test_riser_zone_outside_the_zones_is_a_usage_error(
    dumbbell: Path, capsys: pytest.CaptureFixture[str], zone: str
) -> None:
    code = cli.main(["hot-spots", str(dumbbell), "--riser-zone", zone, "--convergence"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_USAGE
    assert f"riser zone {zone} is not a zone label of the analysis (1 to 2)" in captured.err
    assert captured.out == ""  # checked before any output and before the convergence run


def test_riser_zone_must_be_a_whole_number(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["hot-spots", str(dumbbell), "--riser-zone", "x"])
    assert raised.value.code == cli.EXIT_USAGE
    assert "not a whole number" in capsys.readouterr().err


def test_calculation_error_of_the_routes_is_a_failure_not_a_usage_error(
    dumbbell: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise ValueError("calculation went wrong")

    monkeypatch.setattr("mrfoundry.app.feeding_zone_extras_job.feeding_routes", fail)
    code = cli.main(["hot-spots", str(dumbbell), "--riser-zone", "1"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    assert "calculation went wrong" in captured.err
    assert captured.out == ""
